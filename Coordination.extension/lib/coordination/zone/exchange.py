# -*- coding: utf-8 -*-
"""Revit collects, Claude decides, the script checks (the user's decision of 2026-12-19). The files of one corridor in
cases/<model>/zone-export:
    <date>.json        what Claude reads: short, whole mm, one line per element
    <date>.md          the same in a few lines, for people
    <date>.heights.html   the common heights of the branches of every pipe (zone/heights.py), for people
    <date>.data.json   everything that was read, only for the check
    <date>.<name>.proposal.json   what Claude decided; check() measures it and writes a report like zone/layout_report.py

A proposal (heights over the ceiling, y from the wall 0, the numbers of the export):
    {"title": "...", "reason": "...",
     "mains": {"5": {"y": axis, "z": bottom}}             also "w", "h" (a duct), or a list of these with "s0", "s1"
     "ducts": [{"ids": [...], "what": "in words", "boxes": [[s0, s1, y0, y1, z0, z1], ...]}]   pieces of crossing ducts
                                                          that go, and the new ones in their place; or, to be built by
                                                          Apply Layout: "size": [w, h], "s", "path": [[y, z], ...] (axis),
                                                          "keep": [left, right] (the old ducts at both ends)
     "ends": {"5": {"start" / "end": {"keep": id of the old pipe, "points": [[s, y, z], ...]}}}   the way of a main from
                                                          its last tee back to its old place, for Apply Layout
     "branches": {"17": [[s, y, z], ...]}                 the axis of a branch; the others get the simplest free way
     "valves": {"32": 50}}                                the valve of such a branch goes this much towards the main
No Revit here, except in collect() and the last step of check().
"""
import io
import json
import os
from datetime import datetime

from coordination.inventory import CASES_DIR, gc_safe
from coordination.zone import heights, layout, layout_branches, layout_report

RULES = ("ceiling_gap_mm", "ceiling_gap_min_mm", "side_gap_min_mm", "side_tolerance_mm", "tray_access_mm", "tray_wall_mm",
         "pair_distance_mm", "above_tray_parallel_mm", "above_tray_parallel_min_mm", "below_tray_mm", "parallel_gap_mm",
         "cross_gap_mm", "duct_max_ratio", "branch_leg_ratio", "min_offset_mm")


def folder_of(title):
    return os.path.join(CASES_DIR, gc_safe(title), "zone-export")


def collect(doc, choices, progress=None):
    """Reads the corridor and writes the files; returns the path of the short one, None without a corridor."""
    from coordination.zone import layout_data
    corridors = layout_data.read(doc, choices, progress)
    return write(corridors, choices, doc.Title, layout_report.settings()) if corridors else None


def write(corridors, choices, title, cfg, folder=None):
    folder = folder or folder_of(title)
    if not os.path.isdir(folder):
        os.makedirs(folder)
    base = os.path.join(folder, datetime.now().strftime("%Y-%m-%d %H-%M"))
    short = [brief(c, choices, cfg) for c in corridors]
    _write(base + u".data.json", json.dumps({"model": title, "choices": choices, "corridors": corridors}, ensure_ascii=False))
    _write(base + u".json", u"[\n%s\n]\n" % u",\n".join(_lines(b) for b in short))
    tasks = []
    for c in corridors:
        found = heights.measure(c, choices, cfg)
        tasks.append((c["title"], found, heights.missed(c, found)))
    _write(base + u".md", summary(title, short) + u"".join(u"\n## Спільні висоти: %s\n%s\n\n%s\n" % (
        name, u"\n".join(heights.lines(t)), note) for name, t, note in tasks))
    _write(base + u".heights.html", heights.html(u"Спільні висоти: %s" % title, tasks))
    return base + u".json"


def _write(path, text):
    with io.open(path, "w", encoding="utf-8") as f:
        f.write(u"%s" % text)


def read(path):
    with io.open(path, encoding="utf-8") as f:
        return json.loads(f.read())


def _lines(b):
    """JSON with one line per element, so it is short and still readable."""
    def dump(v):
        return json.dumps(v, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    parts = []
    for key in ("about", "rules", "slab", "mains", "ducts", "fixed", "branches"):
        v = b[key]
        body = u"[\n  %s\n ]" % u",\n  ".join(dump(x) for x in v) if isinstance(v, list) else dump(v)
        parts.append(u' "%s": %s' % (key, body))
    return u"{\n%s\n}" % u",\n".join(parts)


# ---------------------------------------------------------------- the short export

def floor_of(corridor):
    return max([c["z"] for c in corridor["ceilings"]] or [corridor["z"][0]])


def _merged(pieces):
    """[[y0, y1, z0, z1]] without repeats: the slices of a slanted piece as one box."""
    result = {}
    for p in pieces:
        b = result.setdefault(p["id"], dict(p))
        for lo, hi in (("s0", "s1"), ("y0", "y1"), ("z0", "z1")):
            b[lo], b[hi] = min(b[lo], p[lo]), max(b[hi], p[hi])
    return sorted(result.values(), key=lambda p: (p["s0"], p["y0"]))


def brief(corridor, choices, cfg):
    floor = floor_of(corridor)

    def n(v):
        return int(round(v))

    def box(o):
        return [n(o["s0"]), n(o["s1"]), n(o["y0"]), n(o["y1"]), n(o["z0"] - floor), n(o["z1"] - floor)]

    slab = []
    for key, s in sorted(corridor["slabs"].items()):
        over = sorted(set(n(f["z"] - floor) for f in s["faces"] if f["z"] > floor))
        slab.append({"link": s["title"], "chosen": int(key) in choices["slab_links"], "bottoms": over})
    mains = []
    for m in corridor["mains"]:
        lines = [[n(p["s0"]), n(p["s1"]), n(p["y"]), n(p["z"] - floor), n(p["w"]), n(p["h"])]
                 for p in layout.lines_of(m, cfg)]
        mains.append({"n": m["number"], "name": m["label"], "kind": m["category"], "s0_s1_y_z_w_h": lines,
                      "branches": len(m["branches"])})
    everything = _merged(corridor["obstacles"])
    width = corridor["width"]
    ducts = [{"id": o["id"], "main": o["owner"], "box": box(o)} for o in everything
             if o["kind"] == u"duct_branch" and o["y1"] > 0 and o["y0"] < width]
    fixed = [{"id": o["id"], "what": o["label"], "kind": o["kind"], "main": o["owner"], "box": box(o)} for o in everything
             if o["kind"] != u"duct_branch" and o["z1"] > floor + 1]
    branches = []
    for m in corridor["mains"]:
        if m["category"] != u"Pipes":
            continue
        for b in m["branches"]:
            if not b["parts"]:
                continue
            row = {"n": b["number"], "main": m["number"], "name": b["label"], "d": n(b["d"]), "s": n(b["s"]),
                   "to": b["target"], "id": b["ids"][0]}
            if b["entry"]:
                row["wall_s_y_z"] = [n(b["entry"][0]), n(b["entry"][1]), n(b["entry"][2] - floor)]
            else:
                drops = [p for p in b["parts"] if p["vertical"]]
                if drops:
                    p = min(drops, key=lambda d: d["z0"])
                    row["drop_s_y"] = [n((p["s0"] + p["s1"]) / 2.0), n((p["y0"] + p["y1"]) / 2.0)]
            valves = [p for p in b["parts"] if p["kind"] == u"accessory"]
            if valves:
                row["valve"] = box(valves[0])
            branches.append(row)
    return {"about": {"corridor": corridor["title"], "length": n(corridor["length"]), "width": n(width),
                      "units": u"mm; s along, y across from the wall 0, z over the ceiling; box = s0,s1,y0,y1,z0,z1; "
                               u"z of a main = its bottom, y = its axis; sizes with insulation"},
            "rules": dict((k, cfg[k]) for k in RULES), "slab": slab, "mains": mains, "ducts": ducts, "fixed": fixed,
            "branches": branches}


def summary(title, short):
    lines = [u"# Дані коридору — %s" % title, u"", u"Зібрано з моделі, модель не змінювалась. Висоти — над стелею, мм."]
    for b in short:
        a = b["about"]
        lines += [u"", u"## %s" % a["corridor"], u"",
                  u"Довжина %.1f м, ширина %d мм. Низ плити: %s." % (
                      a["length"] / 1000.0, a["width"], u"; ".join(
                          u"%s %s%s" % (s["link"], u" / ".join(u"%d" % z for z in s["bottoms"]),
                                        u"" if s["chosen"] else u" (не обрано)") for s in b["slab"])),
                  u"", u"| № | Мережа | Вісь від стіни | Низ | Розмір | Відводів |", u"|---|---|---|---|---|---|"]
        for m in b["mains"]:
            p = max(m["s0_s1_y_z_w_h"], key=lambda q: q[1] - q[0])
            lines.append(u"| %d | %s | %d | %d | %d×%d | %d |" % (m["n"], m["name"], p[2], p[3], p[4], p[5], m["branches"]))
        lines += [u"", u"Поперечних частин повітропроводів: %d. Фіксованих пристроїв і стояків: %d. Відводів труб: %d." % (
            len(b["ducts"]), len(b["fixed"]), len(b["branches"]))]
    return u"\n".join(lines) + u"\n"


# ---------------------------------------------------------------- a proposal

def duct_boxes(change):
    """Boxes of a duct given by its axis: {"s", "path": [[y, z], ...], "size": [w, h]}; a slanted leg in pieces of 10 mm."""
    w, h = [v / 2.0 for v in change["size"]]
    s, result = change["s"], []
    for (y0, z0), (y1, z1) in zip(change["path"], change["path"][1:]):
        count = 1 if z0 == z1 else max(1, int(abs(y1 - y0) / 10))
        thick = h * ((y1 - y0) ** 2 + (z1 - z0) ** 2) ** 0.5 / abs(y1 - y0)     # half the height measured straight up
        for n in range(count):
            a, b = float(n) / count, float(n + 1) / count
            za, zb = z0 + a * (z1 - z0), z0 + b * (z1 - z0)
            result.append([s - w, s + w, y0 + a * (y1 - y0), y0 + b * (y1 - y0), min(za, zb) - thick, max(za, zb) + thick])
    return result


def apply_ducts(corridor, changes):
    """The corridor with the new pieces of crossing ducts in place of the old ones."""
    old = dict((o["id"], o) for o in corridor["obstacles"] if o["kind"] == u"duct_branch")
    gone, new, floor = set(), [], floor_of(corridor)
    for c in changes:
        unknown = [i for i in c["ids"] if i not in old]
        if unknown:
            raise ValueError(u"Not a crossing duct of this corridor: %s" % unknown)
        gone |= set(c["ids"])
        first = old[c["ids"][0]]
        for s0, s1, y0, y1, z0, z1 in c.get("boxes") or duct_boxes(c):
            new.append({"id": first["id"], "owner": first["owner"], "label": first["label"], "kind": u"duct_branch",
                        "s0": float(s0), "s1": float(s1), "y0": float(y0), "y1": float(y1), "z0": floor + z0, "z1": floor + z1,
                        "flat": True})
    return dict(corridor, obstacles=[o for o in corridor["obstacles"] if o["id"] not in gone] + new)


def placed(corridor, faces, mains, cfg):
    """The proposal of layout.propose() with the places that were decided."""
    floor = floor_of(corridor)
    parts = layout.cells(corridor, faces, cfg)
    solved = []
    for cell in parts:
        row = []
        for i in cell["items"]:
            place = {"y": i["y"], "z": i["z"], "w": i["w"], "h": i["h"], "how": u"stay"}
            wanted = next((mains[u"%d" % k] for k in i["numbers"] if u"%d" % k in mains), None)
            if isinstance(wanted, list):
                middle = (cell["s0"] + cell["s1"]) / 2.0
                wanted = next((w for w in wanted if w["s0"] <= middle <= w["s1"]), None)
            if wanted is not None:
                w, h = wanted.get("w", i["w"]), wanted.get("h", i["h"])
                place = {"y": float(wanted["y"]), "z": floor + wanted["z"], "w": w, "h": h,
                         "how": u"move" if (w, h) == (i["w"], i["h"]) else u"resize"}
            row.append((i, place))
        solved.append((row, 0.0, cell, False))
    return {"segments": layout.segments_of(parts, solved, cfg), "one_lane": True}


def typical_ducts(corridor, changes):
    """Unification (the user's main rule): duct branches of one main, one size and one side are typical; all of them get a
    new size, or none. Returns the rows of the check."""
    twins = {}
    for m in corridor["mains"]:
        for b in m["branches"]:
            twins.setdefault((m["number"], b["label"], b["side"]), []).append(b)
    changed, rows = set(i for c in changes for i in c["ids"]), []
    for (_, label, side), branches in sorted(twins.items()):
        done = [b for b in branches if changed & set(b["ids"])]
        if side and done and len(done) < len(branches):
            rows.append(u"%s: змінено лише %d з %d типових (%s м), без змін: %s м" % (
                label, len(done), len(branches), u", ".join(u"%.1f" % (b["s"] / 1000.0) for b in done),
                u", ".join(u"%.1f" % (b["s"] / 1000.0) for b in branches if b not in done)))
    return rows


def check(data, proposal, cfg, doc=None):
    """The report (see layout_report.py) of a proposal: {"corridors": [...]}. doc: also against the real bodies."""
    chosen = [u"%d" % i for i in data["choices"]["slab_links"]]
    report = {"model": data["model"], "created": datetime.now().strftime("%Y-%m-%d %H:%M"), "choices": data["choices"],
              "settings": cfg, "corridors": []}
    corridor = data["corridors"][proposal.get("corridor", 0)]
    faces = [f for key in chosen for f in corridor["slabs"].get(key, {"faces": []})["faces"]]
    changed = apply_ducts(corridor, proposal.get("ducts", []))
    layout_ = placed(changed, faces, proposal["mains"], cfg)
    floor = floor_of(corridor)
    given = dict((int(k), [(p[0], p[1], p[2] + floor) for p in points])
                 for k, points in proposal.get("branches", {}).items())
    branches = layout_branches.build(changed, layout_, cfg, given,
                                     dict((int(k), v) for k, v in proposal.get("valves", {}).items()))
    row = layout_report.describe(changed, faces, chosen, cfg, u"%s — %s" % (corridor["title"], proposal["title"]),
                                 layout_, branches)
    row["reason"] = proposal.get("reason", u"")
    row["flat"] = dict((u"%d" % i, d["what"]) for d in proposal.get("ducts", []) for i in d["ids"])
    if proposal.get("ducts"):
        rows = typical_ducts(corridor, proposal["ducts"])
        row["checks"].append({"title": u"Типові відводи повітропроводів змінено однаково", "ok": not rows, "rows": rows,
                              "text": u"%d" % len(rows) if rows else u"усі або жодного"})
    if doc is not None:
        from coordination.zone import layout_data
        row["checks"].append(layout_data.model_clashes(doc, row, data["choices"], cfg))
    report["corridors"].append(row)
    return report


def result_text(report):
    """The outcome in a few lines, for Claude: what failed with all its rows, the rest as one line."""
    lines = []
    for c in report["corridors"]:
        lines.append(u"%s: відводів %d, без шляху %d, поворотів %d" % (
            c["title"], len(c["ways"]), len(c["lost"]), sum(w["turns"] for w in c["ways"])))
        good = [k["title"] for k in c["checks"] if k["ok"]]
        lines.append(u"OK %d з %d" % (len(good), len([k for k in c["checks"] if k["ok"] is not None])))
        for k in c["checks"]:
            if k["ok"] is False:
                lines.append(u"FAIL %s: %s" % (k["title"], k["text"]))
                lines += [u"    " + r for r in k["rows"]]
            elif k["ok"] is None:
                lines.append(u"info %s: %s" % (k["title"], k["text"]))
    return u"\n".join(lines)
