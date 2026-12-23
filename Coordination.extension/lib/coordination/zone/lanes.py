# -*- coding: utf-8 -*-
"""Lanes of the mains along a corridor, from a clean sheet (no Revit). Step 3 of the route search, first part.

An arm = a straight part of the corridor (the cuts of space_fit.py with the same direction and walls). A run = one main along an arm:
one system of one network at one place across (its size = the biggest along the arm). Each run gets a lane: a place across the arm
and a band in height (docs/rules.md "Order in the section"): ducts tight to the slab, trays under the slab with free space over them,
pipes at one bottom level over the ceiling. A pressure pipe stays in its lane along the whole arm (straight, user 2026-12-20).

A branch goes from its run across the arm to its entry in the wall. Where it passes a lane of the same band (a pipe over a pipe,
a duct by a duct) or a duct branch passes a tray, it needs a step in height: a "crossing". The order of the lanes across is chosen
so that the crossings are fewest and everything fits in the height of the arm. The same count is made for the lanes as they are now."""
import itertools
import math

import space_fit as sf

BAND = {"duct": 0, "tray": 1, "pipe": 2}
SAME_RUN_MM = 150      # items of one system and network closer than this across are one run


def arms(cuts):
    found = {}
    for c in cuts:
        key = (c["axis"], int(round(c["lo"] / 100.0)), int(round(c["hi"] / 100.0)))
        found.setdefault(key, []).append(c)
    return [sorted(v, key=lambda c: c["c"]) for v in found.values()]


def runs_of(arm, system_of):
    """The mains of an arm: [{kind, net, system, at (now), bottom (now), w, h, ids, from, to}]."""
    runs = []
    for c in arm:
        for kind, net, full, i, at, z in c["items"]:
            system = system_of.get(i, u"")
            w, h = (full[0], full[0]) if len(full) == 1 else (full[0], full[1])
            near = [r for r in runs if r["kind"] == kind and r["net"] == net and r["system"] == system and abs(r["at"] - at) <= SAME_RUN_MM]
            if near:
                r = near[0]
                r["w"], r["h"] = max(r["w"], w), max(r["h"], h)
                r["ids"].add(i)
                r["from"], r["to"] = min(r["from"], c["c"]), max(r["to"], c["c"])
                r["n"] += 1
            else:
                runs.append({"kind": kind, "net": net, "system": system, "at": at, "bottom": z - c["ceiling"], "w": w, "h": h,
                             "ids": set([i]), "from": c["c"], "to": c["c"], "n": 1, "branches": []})
    return [r for r in runs if r["n"] >= 2]      # a piece seen in one cut only is not a main


def attach(arm, runs, entries, system_of):
    """Each entry of the corridor goes to the nearest run of its network (and system, when it is known) on this arm."""
    c0 = arm[0]
    axis, lo, hi = c0["axis"], c0["lo"], c0["hi"]
    start, end = arm[0]["c"] - sf.STEP, arm[-1]["c"] + sf.STEP
    for e in entries:
        along, across = (e["p"][0], e["p"][1]) if axis == 0 else (e["p"][1], e["p"][0])
        if not (start <= along <= end and lo - 400 <= across <= hi + 400):
            continue
        side = 0 if across - lo < hi - across else 1
        if min(across - lo, hi - across) > 400:      # not at a long wall: the end of the arm, no crossing
            continue
        system = system_of.get(e["line"], u"")
        mine = [r for r in runs if r["net"] == e["net"] and r["from"] - sf.STEP <= along <= r["to"] + sf.STEP]
        same = [r for r in mine if r["system"] == system] or mine
        if same:
            same.sort(key=lambda r: abs(r["at"] - (across - lo)))
            same[0]["branches"].append({"side": side, "along": along, "room": e["room"], "p": e["p"]})


def crossings(order, places):
    """(branches that need a step in height, lanes they pass), and the rows [run, other run, room]."""
    steps, count, rows = 0, 0, []
    for i in order:
        r = places[i][2]
        for b in r["branches"]:
            a0, a1 = places[i][0], places[i][1]
            before = count
            for j in order:
                if j == i:
                    continue
                s = places[j][2]
                b0, b1 = places[j][0], places[j][1]
                between = b1 <= a0 if b["side"] == 0 else b0 >= a1
                if not between or not (s["from"] - sf.STEP <= b["along"] <= s["to"] + sf.STEP):
                    continue
                if BAND[s["kind"]] == BAND[r["kind"]] or (r["kind"] == "duct" and s["kind"] == "tray"):
                    count += 1
                    rows.append([i, j, b["room"]])
            steps += count > before
    return (steps, count), rows


def place(order, runs, width, free, n):
    """Lanes in this order across: ducts and trays hang from the slab side by side, pipes at the bottom level, each pipe at the
    first place (in the order) where it fits under what hangs. Returns {index: (from, to, run, bottom, top)} or None."""
    gap, cells = n["gap"], int(width // sf.CELL)
    depth, under_it = [0.0] * cells, [0.0] * cells
    places, x, before = {}, 0.0, None
    for i in [k for k in order if runs[k]["kind"] != "pipe"]:
        r = runs[i]
        space, before = sf.gap_after(before, r["kind"], r["w"], n)
        x += space
        if x + r["w"] > width:
            return None
        a, b = int(x // sf.CELL), min(cells, int(math.ceil((x + r["w"]) / sf.CELL)))
        top = n["slab"] if r["kind"] == "duct" else n["over_tray"]
        bottom = top + r["h"]
        need = bottom + (n["ceiling"] if r["kind"] == "duct" else max(n["under_tray"], n["ceiling"]))
        if need > free:
            return None
        for k in range(a, b):
            depth[k] = bottom
            under_it[k] = bottom + (gap if r["kind"] == "duct" else n["under_tray"])
        if r["kind"] == "tray":
            side = int(n["tray_access"] // sf.CELL)
            near = []
            if x > n["tray_wall"]:
                near += range(max(0, a - side), a)
            if x + r["w"] < width - n["tray_wall"]:
                near += range(b, min(cells, b + side))
            for k in near:
                under_it[k] = max(under_it[k], bottom + n["tray_access"])
        places[i] = (x, x + r["w"], r, free - bottom, free - top)
        x += r["w"]
    x = 0.0
    for i in [k for k in order if runs[k]["kind"] == "pipe"]:
        r = runs[i]
        span = int(math.ceil(r["w"] / sf.CELL))
        a = int(math.ceil(x / sf.CELL))
        while a + span <= cells and max(under_it[a:a + span]) + r["w"] + n["ceiling"] > free:
            a += 1
        if a + span > cells:
            return None
        places[i] = (a * sf.CELL, a * sf.CELL + r["w"], r, n["ceiling"], n["ceiling"] + r["h"])
        x = a * sf.CELL + r["w"] + gap
    return places


def together(order, runs, n):
    """The trays stand in one row, nothing between them (only a bank wider than tray_bank_max_mm may be split)."""
    at = [k for k, i in enumerate(order) if runs[i]["kind"] == "tray"]
    return sum(runs[order[k]]["w"] for k in at) > n["tray_bank"] or not at or at[-1] - at[0] == len(at) - 1


def best(runs, width, free, n, tries=4000):
    """The order across with the fewest crossings that fits. Ducts and trays: every order; pipes: from the order by the side of
    their branches, then swaps of two while it gets better."""
    pref = []
    for i, r in enumerate(runs):
        sides = [b["side"] for b in r["branches"]]
        pref.append((sum(sides) / float(len(sides)) if sides else 0.5, -r["w"]))
    hang = [i for i, r in enumerate(runs) if r["kind"] != "pipe"]
    pipes = sorted([i for i, r in enumerate(runs) if r["kind"] == "pipe"], key=lambda i: pref[i])
    found = None
    hang_orders = list(itertools.permutations(hang)) if len(hang) <= 7 else [tuple(sorted(hang, key=lambda i: pref[i]))]
    for top in hang_orders:
        if not together(top, runs, n):
            continue
        order = list(top) + pipes
        places = place(order, runs, width, free, n)
        if places is None:
            continue
        score = crossings(order, places)[0]
        if found is None or score < found[0]:
            found = (score, order, places)
    if found is None:
        return None
    score, order, places = found
    better = True
    while better and tries > 0:          # swap two pipes (or two hanging lanes) while the crossings get fewer
        better = False
        for a in range(len(order)):
            for b in range(a + 1, len(order)):
                if (runs[order[a]]["kind"] == "pipe") != (runs[order[b]]["kind"] == "pipe"):
                    continue
                tries -= 1
                trial = list(order)
                trial[a], trial[b] = trial[b], trial[a]
                p = place(trial, runs, width, free, n) if together([i for i in trial if i in hang], runs, n) else None
                if p is None:
                    continue
                s = crossings(trial, p)[0]
                if s < score:
                    score, order, places, better = s, trial, p, True
    return score, order, places


def now(runs):
    """The lanes as they are in the model: the order across by the place now."""
    order = sorted(range(len(runs)), key=lambda i: runs[i]["at"])
    places = dict((i, (runs[i]["at"] - runs[i]["w"] / 2.0, runs[i]["at"] + runs[i]["w"] / 2.0, runs[i],
                       runs[i]["bottom"], runs[i]["bottom"] + runs[i]["h"])) for i in order)
    return crossings(order, places)[0], order, places


def plan(cuts, entries, system_of, settings):
    """For each arm: the runs, the lanes now and from a clean sheet, the crossings of both."""
    n = sf.numbers(settings)
    result = []
    for arm in arms(cuts):
        runs = runs_of(arm, system_of)
        attach(arm, runs, entries, system_of)
        width, free = min(c["width"] for c in arm), min(c["free"] for c in arm)
        new = best(runs, width, free, n)
        old = now(runs)
        result.append({"arm": arm, "runs": runs, "width": width, "free": free, "new": new, "now": old,
                       "new_rows": crossings(new[1], new[2])[1] if new else [], "now_rows": crossings(old[1], old[2])[1]})
    return result
