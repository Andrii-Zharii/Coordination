# -*- coding: utf-8 -*-
"""Does everything fit? (no Revit) Cross-section after cross-section of one corridor: what runs along it, and the room for it.

A cut goes across the corridor every STEP mm. In a cut: the free width (wall to wall), the free height (top of the ceiling ... underside
of the slab or a beam), and every service that runs along the corridor through the cut, with its full size (insulation included).
Then the services are laid out in the cut by the rules of the section (docs/rules.md, "Order in the section"), from a clean sheet:
ducts tight to the slab, trays side by side with free space over and under them, pipes at one bottom level (the gap over the ceiling),
each pipe where the least height is needed. need = the height the layout takes from the top of the ceiling; spare = free - need.
Twice: with the wanted gaps ("by the rules") and with the smallest allowed ones ("at the least").
fits = by the rules; tight = only at the least; no = not even then (the corridor needs a decision).
Gravity pipes are counted at their size, their slope is not counted yet. Services crossing the corridor are not in the cuts."""
import math

STEP = 500    # mm between two cuts
CELL = 10     # mm, the width is looked at in strips of this size


def numbers(settings):
    """The numbers of the check, from the settings (zone_rules, zone_layout, zoning)."""
    rules, layout_ = settings.get("zone_rules", {}), settings.get("zone_layout", {})
    return {"gap": layout_.get("parallel_gap_mm", 50), "wall": layout_.get("wall_gap_mm", 30), "slab": layout_.get("slab_gap_mm", 0),
            "ceiling": rules.get("ceiling_gap_mm", 200), "ceiling_min": rules.get("ceiling_gap_min_mm", 150),
            "over_tray": rules.get("above_tray_parallel_mm", 200), "over_tray_min": rules.get("above_tray_parallel_min_mm", 150),
            "under_tray": rules.get("below_tray_mm", 200), "under_tray_min": 150,
            "tray_bank": layout_.get("tray_bank_max_mm", 600),
            "tray_access": rules.get("tray_access_mm", 200), "tray_wall": rules.get("tray_wall_mm", 150),
            "width_max": settings.get("zoning", {}).get("corridor_max_width_mm", 4000)}


def kind(line):
    c = line["cat"]
    return "duct" if c.startswith("Duct") else "tray" if c.startswith("Cable") else "pipe"


def across(line):
    """Width in plan and height of the service: [d] round, [w, h] a duct or a tray."""
    f = line["full"]
    return (f[0], f[0]) if len(f) == 1 else (f[0], f[1])


def gap_after(before, what, w, n):
    """Free space before the next service that hangs from the slab; before = [kind, width of its tray bank so far].
    Trays stand tight together (user, 2026-12-21), unless the bank gets wider than tray_bank_max_mm."""
    if before is None:
        return 0.0, [what, w]
    if what == before[0] == "tray" and before[1] + w <= n["tray_bank"]:
        return 0.0, [what, before[1] + w]
    return n["gap"], [what, w]


def layout(items, width, n, least=False):
    """The best of a few orders across the width: (need, where), where = [kind, from, to, bottom, top, id].
    In _layout: what hangs from the slab has its depth under the slab, a pipe minus its height over the ceiling."""
    best = None
    for order in ("DT", "TD", "DTD"):
        found = _layout(items, width, n, order, least)
        if best is None or found[0] < best[0]:
            best = found
    return best


def _layout(items, width, n, order, least):
    gap = n["gap"]
    ceiling = n["ceiling_min"] if least else n["ceiling"]
    over, under = (n["over_tray_min"], n["under_tray_min"]) if least else (n["over_tray"], n["under_tray"])
    access = n["tray_access"]
    ducts = sorted([(across(l), l["id"]) for l in items if kind(l) == "duct"], key=lambda i: -i[0][0])
    trays = sorted([(across(l), l["id"]) for l in items if kind(l) == "tray"], key=lambda i: -i[0][0])
    pipes = sorted([(across(l), l["id"]) for l in items if kind(l) == "pipe"], key=lambda i: -i[0][0])
    if order == "DT":
        top = [("duct", d) for d in ducts] + [("tray", t) for t in trays]
    elif order == "TD":
        top = [("tray", t) for t in trays] + [("duct", d) for d in ducts]
    else:
        half = len(ducts) // 2
        top = [("duct", d) for d in ducts[:half]] + [("tray", t) for t in trays] + [("duct", d) for d in ducts[half:]]
    cells = int(width // CELL)
    depth = [0.0] * cells      # how deep under the slab the strip is taken by what hangs there
    under_it = [0.0] * cells   # how deep a pipe may come up in the strip: what hangs + its gap, tray_access near a tray corner
    where, x, need, before = [], 0.0, 0.0, None
    for what, ((w, h), i) in top:
        space, before = gap_after(before, what, w, n)
        x += space
        if x + w > width:          # no width left: the next layer, under the first one
            x, before = 0.0, [what, w]
        a, b = int(x // CELL), min(cells, int(math.ceil((x + w) / CELL)))
        lowest = max(depth[a:b] or [0.0])
        if what == "duct":
            t = lowest + (n["slab"] if lowest == 0 else gap)
            bottom, wanted = t + h, gap
            need = max(need, bottom + ceiling)                     # Z1: also a duct keeps the gap to the ceiling
        else:
            t = lowest + over
            bottom, wanted = t + h, under
            need = max(need, bottom + max(under, ceiling))        # Z5: free under the tray, to the ceiling too
        for k in range(a, b):
            depth[k] = bottom
            under_it[k] = max(under_it[k], bottom + wanted)
        if what == "tray":         # the free bottom corner: pipes keep tray_access from it, unless the tray stands at the wall
            side = int(access // CELL)
            near = []
            if x > n["tray_wall"]:
                near += range(max(0, a - side), a)
            if x + w < width - n["tray_wall"]:
                near += range(b, min(cells, b + side))
            for k in near:
                under_it[k] = max(under_it[k], bottom + access)
        where.append([what, round(x), round(x + w), bottom, t, i])
        x += w
    used = [False] * cells
    pad = int(gap // CELL)
    for (d, _), i in pipes:         # biggest first, each where it needs the least height
        span = int(math.ceil(d / CELL))
        best = None
        for a in range(0, cells - span + 1):
            if any(used[max(0, a - pad):min(cells, a + span + pad)]):
                continue
            h = max(under_it[a:a + span]) + d + ceiling
            if best is None or h < best[0]:
                best = (h, a)
        if best is None:           # no width left for this pipe
            return (1e9, where)
        h, a = best
        for k in range(a, a + span):
            used[k] = True
        where.append(["pipe", a * CELL, a * CELL + d, None, None, i])
        need = max(need, h)
    for row in where:              # heights over the top of the ceiling: what hangs from the slab is put there in check()
        if row[0] == "pipe":
            row[3], row[4] = -ceiling, -(ceiling + row[2] - row[1])
    return (need, where)


def intervals(room, axis, c):
    """Where the line x=c (axis 0) or y=c (axis 1) is inside the room: [(from, to)] along the other axis."""
    hits = []
    for ring in room.loops:
        for i in range(len(ring)):
            p, q = ring[i - 1], ring[i]
            if (p[axis] > c) != (q[axis] > c):
                t = (c - p[axis]) / (q[axis] - p[axis])
                hits.append(p[1 - axis] + (q[1 - axis] - p[1 - axis]) * t)
    hits.sort()
    return [(hits[i], hits[i + 1]) for i in range(0, len(hits) - 1, 2)]


def crossing(line, axis, c, lo, hi):
    """Where a service runs along the cut's normal and passes the cut: its place across, or None."""
    a, b = line["a"], line["b"]
    d = [b[i] - a[i] for i in range(3)]
    flat = math.hypot(d[0], d[1])
    if flat < 1 or abs(d[2]) > flat or abs(d[axis]) < 0.7 * flat:     # vertical, or not along the corridor here
        return None
    if (a[axis] - c) * (b[axis] - c) > 0:
        return None
    t = (c - a[axis]) / d[axis]
    s = a[1 - axis] + d[1 - axis] * t
    return s if lo <= s <= hi else None


def check(space, out, room_title, settings, step=STEP):
    n = numbers(settings)
    room = [r for r in space.rooms if r.title() == room_title or r.title().startswith(room_title + u" ")][0]
    x0, y0, x1, y1 = room.box
    lines = [l for l in out["lines"] if kind(l) in ("duct", "tray", "pipe")]
    cuts = []
    for axis, start, end in ((0, x0, x1), (1, y0, y1)):
        c = start + step / 2.0
        while c < end:
            for lo, hi in intervals(room, axis, c):
                if hi - lo > n["width_max"]:
                    continue
                mid = [c, (lo + hi) / 2.0] if axis == 0 else [(lo + hi) / 2.0, c]
                probes = [[c, lo + (hi - lo) * k / 6.0] if axis == 0 else [lo + (hi - lo) * k / 6.0, c] for k in range(1, 6)]
                tops = [space.ceiling_top(p) for p in probes]
                unders = [space.underside(p) for p in probes]
                if None in tops or None in unders:
                    continue
                top, under = max(tops), min(unders)
                items = []
                for l in lines:
                    s = crossing(l, axis, c, lo, hi)
                    if s is not None and top - 200 < min(l["a"][2], l["b"][2]) < under[0] + 200:
                        items.append(dict(l, at=round(s - lo)))
                width = hi - lo - 2 * n["wall"]
                free = under[0] - top
                rule, where = layout(items, width, n)
                least, _ = layout(items, width, n, least=True)
                verdict = "fits" if rule <= free else "tight" if least <= free else "no"
                cuts.append({"axis": axis, "c": round(c), "lo": round(lo), "hi": round(hi), "mid": [round(v) for v in mid],
                             "width": round(width), "ceiling": round(top - space.low), "under": round(under[0] - space.low),
                             "under_is": under[1], "free": round(free), "need": round(rule), "need_least": round(least),
                             "spare": round(free - rule), "spare_least": round(free - least), "verdict": verdict,
                             "where": [[r[0], r[1], r[2], round(-r[3]) if r[3] < 0 else round(free - r[3]),
                                        round(-r[4]) if r[4] < 0 else round(free - r[4]), r[5]] for r in where],
                             "items": [[kind(l), l["net"], l["full"], l["id"], l["at"],
                                        round(min(l["a"][2], l["b"][2]) - space.low)] for l in items]})
            c += step
    return cuts
