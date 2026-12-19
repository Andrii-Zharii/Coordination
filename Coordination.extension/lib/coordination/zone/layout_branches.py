# -*- coding: utf-8 -*-
"""Corridor layout, step 4: a new way for every pipe branch of a moved main, without clashes. Plain numbers (mm), no Revit.

A branch keeps its place along the corridor and ends where it ends now: at its point in the wall, or at its drop to a
device inside the corridor. Between them it goes straight across, up / down at most twice:
    side exit: main - across - up or down - across            top exit: main - up - across - up or down - across
When it can not go straight (two branches at one place of the main), it leaves the main a bit aside and steps along the
corridor before its end. Points are (s, y, z). Valves keep their place. Branches are placed one by one; a branch without a way goes first in the next round.
A body is a box {s0, s1, y0, y1, z0, z1, label, id}.
"""
from coordination.zone import layout

SLANT = 10.0   # mm: a difference of height a straight branch takes over its length without elbows
AXES = (("s0", "s1"), ("y0", "y1"), ("z0", "z1"))


def segment_at(proposal, s):
    return next((g for g in proposal["segments"] if g["s0"] <= s <= g["s1"]), None)


def place_of(segment, number):
    item = next((i for i in segment["items"] if number in i["numbers"]), None)
    return item["place"] if item is not None else None


def jobs(corridor, proposal):
    """(the branches to rebuild, the bodies of the branches that stay)."""
    moving, fixed = [], []
    for m in corridor["mains"]:
        for b in m["branches"]:
            segment = segment_at(proposal, (b["entry"] or [b["s"]])[0])
            place = place_of(segment, m["number"]) if segment else None
            if m["category"] != u"Pipes":
                continue   # duct branches are obstacles already
            if place is None or place["how"] in (u"stay", u"none"):
                fixed += b["parts"]
            elif b["parts"]:
                moving.append(dict(b, place=place, segment=segment, target=_target(b, place)))
    return moving, fixed


def _target(b, place):
    """{s, y, z, free}: the end that stays. free: a drop to a device, the height where it starts may change."""
    if b["entry"]:
        return {"s": b["entry"][0], "y": b["entry"][1], "z": b["entry"][2], "free": False}
    drops = [p for p in b["parts"] if p["vertical"] and p["z0"] < place["z"]]
    if not drops:
        return None
    p = min(drops, key=lambda d: d["z0"])
    level = [q for q in b["parts"] if q["kind"] == u"segment" and not q["vertical"]]
    z = (level[-1]["z0"] + level[-1]["z1"]) / 2.0 if level else place["z"] + place["h"] / 2.0
    return {"s": (p["s0"] + p["s1"]) / 2.0, "y": (p["y0"] + p["y1"]) / 2.0, "z": z, "free": True, "down": p["z0"]}


def legs_of(points):
    return [(a, b) for a, b in zip(points, points[1:]) if sum(abs(p - q) for p, q in zip(a, b)) > 1]


def _leg(one, two, r, elbow_one, elbow_two):
    """The box of one leg; at an elbow it reaches r further, for the corner."""
    box = {}
    for k, (lo, hi) in enumerate(AXES):
        a, b = one[k], two[k]
        if abs(a - b) <= SLANT:
            box[lo], box[hi] = min(a, b) - r, max(a, b) + r
        else:
            at_a, at_b = r if elbow_one else 0.0, r if elbow_two else 0.0
            box[lo], box[hi] = (a - at_a, b + at_b) if a < b else (b - at_b, a + at_a)
    return box


def bodies(b, points):
    """Boxes of the legs of a way [(s, y, z), ...], with its valves and the drop."""
    legs = legs_of(points)
    result = [_leg(one, two, b["d"] / 2.0, n > 0, n < len(legs) - 1) for n, (one, two) in enumerate(legs)]
    return _named(b, result + _ends(b, points[-1]))


def _named(b, boxes):
    return [dict(x, label=b["label"], id=b["ids"][0], number=b["number"]) for x in boxes]


def _ends(b, end):
    """The valves and the drop of a way that ends at this point."""
    r, result = b["d"] / 2.0, []
    s, y, z = end
    if b["target"]["free"]:
        result.append({"s0": s - r, "s1": s + r, "y0": y - r, "y1": y + r, "z0": b["target"]["down"], "z1": z})
    for v in b["parts"]:
        if v["kind"] == u"accessory":
            result.append(dict(((k, v[k] + (z - b["target"]["z"] if k[0] == "z" else 0)) for pair in AXES for k in pair),
                               valve=True))
    return result


def aside(b, flat, cfg):
    """The same ways leaving the main a bit aside, with a step along the corridor in the last leg."""
    s, leg = b["target"]["s"], cfg["branch_leg_ratio"] * b["d"]
    tees = [t for t in [b["s"]] + [s + k * cfg["branch_aside_mm"] for k in (-1, 1, -2, 2)] if abs(t - s) >= leg]
    result = []
    for price, w in flat:
        (y0, z0), (y1, z1) = w[-2:]
        side = 1 if y1 > y0 else -1
        for y in (y1 - side * leg, y1 - side * 4 * leg, y0 + side * leg):
            if min(abs(y - y0), abs(y - y1)) < leg - 1 or (y - y0) * (y1 - y) <= 0:
                continue
            result += [(price + 2 + abs(t - s) / 1000.0, [(t, a, c) for a, c in w[:-1]] + [(t, y, z1), (s, y, z1), (s, y1, z1)])
                       for t in tees]
    return sorted(result, key=lambda r: (r[0], r[1]))


def ways(b, blocks, cfg):
    """Every way to try, the simplest first: [(price, points)]. Elbows are tried right past the edges of the blocks."""
    place, t, g = b["place"], b["target"], b["segment"]
    y0, z0 = place["y"], place["z"] + place["h"] / 2.0
    leg = cfg["branch_leg_ratio"] * b["d"]     # between two elbows
    out = place["h"] / 2.0 + leg               # from the axis of the main to the first elbow
    side = 1 if t["y"] > y0 else -1
    valves = [v for v in b["parts"] if v["kind"] == u"accessory"]
    far = min([abs(t["y"] - y0)] + [(v["y0"] - y0 if side > 0 else y0 - v["y1"]) for v in valves])
    r = b["d"] / 2.0
    gaps = [r, r + cfg["cross_gap_mm"]]
    near = place["w"] / 2.0 + leg
    turns = [y0 + side * near, y0 + side * (far - leg / 2.0)]
    turns += [v for o in blocks for k in gaps for v in (o["y0"] - k, o["y1"] + k)]
    turns = sorted(set(round(v) for v in turns if near - 1 <= side * (v - y0) <= far - leg / 2.0 + 1))
    low, high = g["ceiling"] + r, g["slab"] - r
    levels = [z0, z0 + out, t["z"] + leg, t["z"] - leg] + [v for o in blocks for k in gaps for v in (o["z0"] - k, o["z1"] + k)]
    levels = [t["z"]] + sorted(set(round(v) for v in levels if low <= v <= high))
    result = []
    ends = [(t["z"], 0)] + ([(z, abs(z - t["z"]) / 100.0 + 1) for z in levels[1:]] if t["free"] else [])
    for zt, extra in ends:
        if abs(zt - z0) <= SLANT:
            result.append((extra + abs(zt - z0) / 100.0, [(y0, z0), (t["y"], zt)]))
        elif abs(zt - z0) >= out and zt > z0:
            result.append((extra + 1, [(y0, z0), (y0, zt), (t["y"], zt)]))
        if abs(zt - z0) >= leg:
            result += [(extra + 2, [(y0, z0), (y, z0), (y, zt), (t["y"], zt)]) for y in turns]
        if extra:
            continue
        for level in levels[1:]:
            if level - z0 >= out and abs(level - zt) >= leg:
                price = 3 + abs(level - zt) / 1000.0
                result += [(price, [(y0, z0), (y0, level), (y, level), (y, zt), (t["y"], zt)]) for y in turns]
    result = [(p, w) for p, w in result if abs(w[0][0] - t["y"]) < 5 or abs(w[0][0] - t["y"]) >= leg]
    result.sort(key=lambda r: (r[0], r[1]))
    return result


def _around(b, proposal, corridor, fixed, cfg):
    """Bodies a branch must not go into: the other mains, devices, drops, duct branches, the branches that stay."""
    s, r = b["target"]["s"], 2 * cfg["branch_aside_mm"] + b["d"]
    result = []
    for g in proposal["segments"]:
        if g["s1"] < s - r or g["s0"] > s + r:
            continue
        for i in g["items"]:
            if b["main"] not in i["numbers"]:
                y0, y1, z0, z1 = layout.rect(i["place"])
                result.append({"s0": g["s0"], "s1": g["s1"], "y0": y0, "y1": y1, "z0": z0, "z1": z1,
                               "label": i["label"], "id": None})
    moved = set(i for m in corridor["mains"] for x in m["branches"] for i in x["ids"] if m["category"] == u"Pipes")
    result += [o for o in corridor["obstacles"] if o["id"] not in moved]
    result += fixed
    return [o for o in result if o["s0"] < s + r and o["s1"] > s - r]


def _related(a, b):
    """Branches that leave the main through the same tee are one network."""
    return bool(set(a["ids"]) & set(b["ids"]))


def route(b, around, placed, cfg):
    """(the branch, points, None) of the cheapest way without a clash, or (the branch, None, what stops it). Its valve is
    moved along the branch, towards the main, only when there is no way with the valve where it is."""
    points, why = _route(b, around, placed, cfg)
    if points is None and b["entry"] and any(p["kind"] == u"accessory" for p in b["parts"]):
        for step in cfg["valve_steps_mm"]:
            moved = _valve_moved(b, step)
            points, _ = _route(moved, around, placed, cfg)
            if points is not None:
                return moved, points, None
    return b, points, why


def _valve_moved(b, step):
    """The branch with its valve closer to the main."""
    back = -1 if b["target"]["y"] > b["place"]["y"] else 1
    return dict(b, valve=step, parts=[dict(p, y0=p["y0"] + back * step, y1=p["y1"] + back * step)
                                      if p["kind"] == u"accessory" else p for p in b["parts"]])


def _route(b, around, placed, cfg):
    others = around + [x for other, w in placed if not _related(other, b) for x in bodies(other, w)]
    reach = b["d"] / 2.0 + cfg["cross_gap_mm"]
    valves = [v for v in b["parts"] if v["kind"] == u"accessory"]
    s0 = min([b["target"]["s"] - reach] + [v["s0"] for v in valves])
    s1 = max([b["target"]["s"] + reach] + [v["s1"] for v in valves])
    everything = others
    others = [o for o in others if o["s0"] < s1 and o["s1"] > s0]
    flat = ways(b, others, cfg)
    s = b["target"]["s"]
    points, why = _cheapest(b, [(p, [(s, y, z) for y, z in w]) for p, w in flat], others, cfg)
    if points is None and not b["target"]["free"]:
        points = _cheapest(b, aside(b, flat, cfg), everything, cfg)[0]
    return points, None if points else why


def _cheapest(b, tries, others, cfg):
    """The cheapest of the ways [(price, points), the simplest first] that goes into nothing. The ways share many legs:
    each leg is measured once."""
    blocks = [(o["s0"], o["s1"], o["y0"], o["y1"], o["z0"], o["z1"], o) for o in others]
    limit, r, known = -cfg["clash_tolerance_mm"], b["d"] / 2.0, {}

    def nearest(boxes):
        """(free space to the nearest block, that block); stops at the first clash."""
        best, name = 1000.0, None
        for x in boxes:
            s0, s1, y0, y1, z0, z1 = x["s0"], x["s1"], x["y0"], x["y1"], x["z0"], x["z1"]
            for c in blocks:
                d = max(c[0] - s1, s0 - c[1], c[2] - y1, y0 - c[3], c[4] - z1, z0 - c[5])
                if d < best:
                    best, name = d, c[6]
                    if d < limit:
                        return best, name
        return best, name

    best, why = None, {}
    for price, points in tries:
        if best is not None and price >= best[0]:
            break
        legs = legs_of(points)
        parts = [(one, two, n > 0, n < len(legs) - 1) for n, (one, two) in enumerate(legs)] + [points[-1]]
        near, name = 1000.0, None
        for key in parts:
            if key not in known:
                known[key] = nearest([_leg(key[0], key[1], r, key[2], key[3])] if len(key) == 4 else _ends(b, key))
            if known[key][0] < near:
                near, name = known[key]
            if near < limit:
                break
        if near < limit:
            text = u"%s%s" % (name["label"], u" [%s]" % name["id"] if name["id"] else u"")
            why[text] = why.get(text, 0) + 1
            continue
        price += max(0.0, cfg["cross_gap_mm"] - near) / cfg["cross_gap_mm"]   # touching is allowed, a gap is better
        if best is None or price < best[0]:
            best = (price, points)
    if best is None:
        return None, max(sorted(why), key=lambda k: why[k]) if why else u"мало місця для колін"
    return best[1], None


def build(corridor, proposal, cfg, given=None, valves=None):
    """given: {branch number: [(s, y, z), ...]} ways that are decided already, the others go round them;
    valves: {branch number: mm} how far the valve of such a branch moves towards the main.
    {"ways": [...], "lost": [...], "fixed": bodies of the branches that stay}."""
    moving, fixed = jobs(corridor, proposal)
    lost = [(b, u"не знайдено точку, де він закінчується") for b in moving if b["target"] is None]
    given = given or {}
    unknown = set(given) - set(b["number"] for b in moving if b["target"])
    if unknown:
        raise ValueError(u"No such branch of a moved pipe: %s" % sorted(unknown))
    valves = valves or {}
    decided = [(_valve_moved(b, valves[b["number"]]) if b["number"] in valves else b, given[b["number"]])
               for b in moving if b["number"] in given]
    todo = sorted([b for b in moving if b["target"] and b["number"] not in given], key=lambda b: (-b["d"], b["target"]["s"], b["number"]))
    around = dict((b["number"], _around(b, proposal, corridor, fixed, cfg)) for b in todo)
    best = None
    for _ in range(cfg["branch_rounds"]):
        placed, failed = list(decided), []
        for b in todo:
            near = [(o, w) for o, w in placed if abs(o["target"]["s"] - b["target"]["s"]) < 1500]
            b, points, why = route(b, around[b["number"]], near, cfg)
            if points is None:
                failed.append((b, why))
            else:
                placed.append((b, points))
        if best is None or len(failed) < len(best[1]):
            best = (placed, failed)
        if not failed:
            break
        first = [b["number"] for b, _ in failed]
        todo.sort(key=lambda b: b["number"] not in first)
    return {"ways": [_row(b, w) for b, w in best[0]], "lost": [dict(_row(b, []), why=why) for b, why in best[1] + lost],
            "fixed": fixed}


def _row(b, points):
    return {"number": b["number"], "main": b["main"], "label": b["label"], "ids": b["ids"], "d": b["d"],
            "s": (b["target"] or b)["s"], "points": [list(p) for p in points],
            "turns": max(0, len(legs_of(points)) - 1), "to_wall": bool(b["entry"]), "valve": b.get("valve", 0),
            "valves": [x for x in bodies(b, points) if x.get("valve")] if points else []}
