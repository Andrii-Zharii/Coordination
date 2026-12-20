# -*- coding: utf-8 -*-
"""Common heights: the corridor in a few lines (the user's idea of points with data, 2026-12-20; docs/ideas.md).

A task = one pipe main and one side it must reach (wall 0, the other wall, the heads). For every branch of a task: at
which heights does its pipe go level from the main to its point, free of everything that stands there (with its valve)?
The heights free for all the branches of a task are one band: main and points in the same band = no turn, only the points
= one turn, the points outside = the pipe has to go around something. Pipes are measured with insulation.
Works on the data of Corridor Data (layout_data.read), no Revit here. All numbers in mm, heights over the ceiling.
Not seen: branches of other networks, fittings at the main."""
from coordination.zone import layout

SIDES = {0: u"вниз або до голівок", -1: u"до стіни 0", 1: u"до другої стіни"}


def free(lo, hi, taken):
    """[lo, hi] without the open intervals of taken: [(a, b), ...] from low to high."""
    result, x = [], lo
    for a, b in sorted(taken):
        if a > x:
            result.append((x, min(a, hi)))
        x = max(x, b)
        if x > hi:
            return [p for p in result if p[1] >= p[0]]
    return [p for p in result + [(x, hi)] if p[1] >= p[0]]


def meet(a, b):
    return [(max(p[0], q[0]), min(p[1], q[1])) for p in a for q in b if max(p[0], q[0]) <= min(p[1], q[1])]


def inside(z, bands):
    return any(a - 1 <= z <= b + 1 for a, b in bands)


def _at(main, s, cfg, floor):
    """Axis (y, z) and size of a main at the place s."""
    lines = layout.lines_of(main, cfg)
    p = min(lines, key=lambda q: max(q["s0"] - s, s - q["s1"], 0))
    return {"y": p["y"], "z": p["z"] + p["h"] / 2.0 - floor, "w": p["w"], "h": p["h"],
            "here": p["s0"] - p["w"] <= s <= p["s1"] + p["w"]}


def _goal(branch, width, floor, main_y, near):
    """(side, y, z) of the point a branch must reach; None when it is not clear."""
    if branch["entry"]:
        return -1 if branch["entry"][1] < width / 2.0 else 1, branch["entry"][1], branch["entry"][2] - floor
    parts = branch["parts"]
    if not parts:
        return None
    for p in parts:              # it ends at a wall, the rest of it is another pipe behind a cut
        middle = (p["z0"] + p["z1"]) / 2.0 - floor
        if p["kind"] == u"segment" and not p["vertical"]:
            if p["y0"] < near:
                return -1, 0.0, middle
            if p["y1"] > width - near:
                return 1, width, middle
    drops = [p for p in parts if p["vertical"]]
    if drops:
        p = min(drops, key=lambda d: d["z0"])
        return 0, (p["y0"] + p["y1"]) / 2.0, p["z0"] - floor
    return None


def _valve(branch, floor):
    """Bodies of the valves of a branch: (y0, y1, below, above the axis of the pipe)."""
    result = []
    pipes = [p for p in branch["parts"] if p["kind"] == u"segment" and not p["vertical"]]
    for v in branch["parts"]:
        if v["kind"] != u"accessory" or not pipes:
            continue
        pipe = min(pipes, key=lambda p: max(p["y0"] - v["y1"], v["y0"] - p["y1"], 0) + abs((p["z0"] + p["z1"] - v["z0"] - v["z1"]) / 2.0))
        axis = (pipe["z0"] + pipe["z1"]) / 2.0
        if v["z0"] - 1 <= axis <= v["z1"] + 1:
            result.append((v["y0"], v["y1"], axis - v["z0"], v["z1"] - axis, v["s0"], v["s1"]))
    return result


def _top(corridor, choices, floor, s, y0, y1):
    """The lowest chosen slab or beam over the line of a branch."""
    heights = [f["z"] - floor for key, slab in corridor["slabs"].items() if int(key) in choices["slab_links"]
               for f in slab["faces"] if f["z"] > floor
               and any(layout.contains(f["polygon"], (s, y0 + (y1 - y0) * k / 10.0)) for k in range(1, 10))]
    return min(heights) if heights else corridor["z"][1] - floor


def _things(corridor, main, cfg, floor, s, reach):
    """What stands at the place s: [(y0, y1, z0, z1, name)], without the network itself."""
    result = []
    for o in corridor["obstacles"]:
        if o["owner"] == main["number"] or o["s1"] <= s - reach or o["s0"] >= s + reach:
            continue
        result.append((o["y0"], o["y1"], o["z0"] - floor, o["z1"] - floor, o["label"]))
    for m in corridor["mains"]:
        if m["number"] == main["number"]:
            continue
        p = _at(m, s, cfg, floor)
        if p["here"]:
            result.append((p["y"] - p["w"] / 2.0, p["y"] + p["w"] / 2.0, p["z"] - p["h"] / 2.0, p["z"] + p["h"] / 2.0, m["label"]))
    return result


def measure(corridor, choices, cfg):
    """[{main, name, side, axis, points: [{s, z, room, free, number}], band, level, turns, blocked}] of one corridor."""
    floor = max([c["z"] for c in corridor["ceilings"]] or [corridor["z"][0]])
    width, gap, tasks = corridor["width"], cfg["height_gap_mm"], {}
    for main in corridor["mains"]:
        if main["category"] != u"Pipes":
            continue
        for b in main["branches"]:
            axis = _at(main, b["s"], cfg, floor)
            goal = _goal(b, width, floor, axis["y"], cfg["wall_near_mm"])
            if goal is None:
                continue
            side, y, z = goal
            r, lo, hi = b["d"] / 2.0, min(axis["y"], y), max(axis["y"], y)
            top = _top(corridor, choices, floor, b["s"], lo, hi)
            taken = [(o[2] - r - gap, o[3] + r + gap, o[4]) for o in _things(corridor, main, cfg, floor, b["s"], r + gap)
                     if o[0] - gap < hi and o[1] + gap > lo]
            for v in _valve(b, floor):
                taken += [(o[2] - v[3] - gap, o[3] + v[2] + gap, o[4]) for o in
                          _things(corridor, main, cfg, floor, (v[4] + v[5]) / 2.0, (v[5] - v[4]) / 2.0)
                          if o[0] < v[1] and o[1] > v[0]]
            tasks.setdefault((main["number"], side), {"main": main["number"], "name": main["label"], "side": side,
                                                      "axis": axis["z"], "points": []})["points"].append(
                {"s": b["s"], "z": z, "room": b["target"], "number": b["number"], "taken": taken,
                 "free": free(r + gap, top - r, [t[:2] for t in taken])})
    return [_task(tasks[key], cfg["small_step_mm"]) for key in sorted(tasks)]


def missed(corridor, tasks):
    """The pipe branches whose point was not found, in words; they are in no task."""
    known = set((t["main"], p["number"]) for t in tasks for p in t["points"])
    left = [u"%d. %s на %.1f м" % (m["number"], b["label"], b["s"] / 1000.0) for m in corridor["mains"]
            if m["category"] == u"Pipes" for b in m["branches"] if (m["number"], b["number"]) not in known]
    return u"Точку не знайдено, подивіться самі: %s" % u"; ".join(left) if left else u"Точки всіх відводів знайдено."


def _task(task, step):
    """Adds the band common to the most points, and what stands in the way of the others."""
    points = sorted(task["points"], key=lambda p: p["s"])
    tries = sorted(set(round((a + b) / 2.0, 1) for p in points for a, b in _cells(points) if inside((a + b) / 2.0, p["free"])))
    most = max([sum(1 for p in points if inside(z, p["free"])) for z in tries] or [0])
    group, best = [], None
    for z in tries:                    # of the heights that suit the most points, the one nearest to the points of today
        members = [p for p in points if inside(z, p["free"])]
        if len(members) == most:
            far = sum(abs(z - p["z"]) for p in members)
            if best is None or far < best:
                group, best = members, far
    band = group[0]["free"] if group else []
    for p in group[1:]:
        band = meet(band, p["free"])
    task["band"] = [(a, b) for a, b in band if b - a >= 1]
    task["points"], task["alike"] = points, len(group)
    task["others"] = [{"s": p["s"], "why": sorted(set(t[2] for t in p["taken"]
                       if any(t[0] < b and t[1] > a for a, b in task["band"])))} for p in points if p not in group]
    task["text"] = _text(task, group, step)
    return task


def _turns(task, group, step):
    """One turn at the main, or two fittings of 45 degrees when the step of the height is too small for one."""
    middle = sum(p["z"] for p in group) / float(len(group))
    a, b = min(task["band"], key=lambda q: max(q[0] - middle, middle - q[1], 0))      # the band where the points are today
    return u"досить 1 повороту" if max(b - task["axis"], task["axis"] - a) >= step else u"малий зсув: 2 фітинги 45°"


def _cells(points):
    edges = sorted(set(e for p in points for band in p["free"] for e in band))
    return [(a, b) for a, b in zip(edges, edges[1:])]


def _text(task, group, step):
    if not group:
        return u"рівного шляху немає"
    n, total = len(group), len(task["points"])
    who = u"для всіх" if n == total else u"для %d з %d точок" % (n, total)
    off = [p for p in group if not inside(p["z"], task["band"])]
    around = [p for p in off if not inside(p["z"], p["free"])]        # not even level at its own height
    if task["side"] == 0:
        off, around = [], []
        result = u"рівно %s, в кінці вниз" % who
    else:
        result = u"рівно на висоті головної %s" % who if inside(task["axis"], task["band"]) else \
            u"одна висота %s, %s" % (who, _turns(task, group, step))
    if off:
        result += u"; зараз на іншій висоті точок: %d" % len(off)
    if around:
        result += u", з них з обходом: %d" % len(around)
    for o in task["others"]:
        result += u"; на %.1f м заважає: %s" % (o["s"] / 1000.0, u", ".join(o["why"]) or u"низ плити або стеля")
    return result


# ---------------------------------------------------------------- the page

COLORS = (u"#2563eb", u"#dc2626", u"#d97706", u"#92400e", u"#7c3aed", u"#0f766e", u"#be185d", u"#475569")
PAGE = u"""<!DOCTYPE html><html lang="uk"><head><meta charset="utf-8"><title>%s</title><style>
body{font:15px/1.35 Segoe UI,Arial,sans-serif;margin:24px 32px;color:#111;max-width:1100px}h1{font-size:25px;margin:0 0 4px}
h2{font-size:18px;margin:22px 0 4px}table{border-collapse:collapse;width:100%%}td,th{border-bottom:1px solid #d5dae1;
padding:6px 8px;text-align:left}th{font-size:13px;color:#475569}small{color:#475569}i{display:inline-block;margin:0 5px 0 14px;
vertical-align:-2px}</style></head><body><h1>%s</h1>
<small>Зелена смуга: на цій висоті труба йде рівно від головної до точки, однаково для всіх точок рядка. З ізоляцією і кранами.
Відводи інших мереж і тіла фітингів не враховано. Модель не змінено.</small><br><small>
<i style="width:22px;height:12px;background:#4ade80"></i>вільно<i style="width:22px;height:12px;background:#e2e8f0"></i>зайнято
<i style="width:4px;height:16px;background:#2563eb"></i>висота головної<i style="width:11px;height:11px;border-radius:9px;
background:#111"></i>висота точок зараз</small>%s</body></html>"""


def _escape(text):
    return (u"%s" % text).replace(u"&", u"&amp;").replace(u"<", u"&lt;").replace(u">", u"&gt;")


def _bar(task, top, color):
    k = 520.0 / top
    out = [u'<svg width="530" height="38"><rect x="0" y="11" width="520" height="16" fill="#e2e8f0"/>']
    for a, b in task["band"]:
        out.append(u'<rect x="%.1f" y="11" width="%.1f" height="16" fill="#4ade80"/>' % (a * k, max(1.5, (b - a) * k)))
    out.append(u'<rect x="%.1f" y="3" width="4" height="32" fill="%s"/>' % (task["axis"] * k - 2, color))
    for z in sorted(set(int(round(p["z"])) for p in task["points"])):
        out.append(u'<circle cx="%.1f" cy="19" r="5.5" fill="#111" stroke="#fff" stroke-width="1.5"/>' % min(520, max(5, z * k)))
    return u"".join(out) + u"</svg>"


def html(title, rows):
    """rows: [(title of the corridor, tasks, what missed() says)]"""
    body = []
    for name, tasks, note in rows:
        top = max([100] + [b + 60 for t in tasks for p in t["points"] for a, b in p["free"]] + [p["z"] + 40 for t in tasks for p in t["points"]])
        marks = u"".join(u'<text x="%.0f" y="12" text-anchor="%s" font-size="12" fill="#475569">%d</text>' % (
            z * 520.0 / top, u"middle" if z else u"start", z) for z in range(0, int(top), 100))
        numbers = sorted(set(t["main"] for t in tasks))
        body.append(u"<h2>%s</h2><table><tr><th>Завдання</th><th>Висота над стелею, мм<br><svg width=\"530\" height=\"16\">%s</svg>"
                    u"</th><th>Що це означає</th></tr>" % (_escape(name), marks))
        for t in tasks:
            body.append(u"<tr><td><b>%d. %s</b><br><small>%s, точок %d</small></td><td>%s</td><td>%s</td></tr>" % (
                t["main"], _escape(t["name"]), SIDES[t["side"]], len(t["points"]),
                _bar(t, float(top), COLORS[numbers.index(t["main"]) % len(COLORS)]), _escape(t["text"])))
        body.append(u"</table><p><small>%s</small></p>" % _escape(note))
    return PAGE % (_escape(title), _escape(title), u"\n".join(body))


def lines(tasks):
    """The same for the .md that people and Claude read."""
    result = [u"", u"| Завдання | Точок | Спільні висоти | Головна | Точки зараз | Що це означає |", u"|---|---|---|---|---|---|"]
    for t in tasks:
        result.append(u"| %d. %s, %s | %d | %s | %d | %s | %s |" % (
            t["main"], t["name"], SIDES[t["side"]], len(t["points"]), u", ".join(u"%d-%d" % b for b in t["band"]) or u"немає",
            round(t["axis"]), u", ".join(u"%d" % z for z in sorted(set(int(round(p["z"])) for p in t["points"]))), t["text"]))
    return result
