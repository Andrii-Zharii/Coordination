# -*- coding: utf-8 -*-
"""The corridor rules of Check Zone Rules (docs/rules.md, Z1-Z6). Every number comes from the settings (zone_rules).

Z1 above the ceiling : mains of the corridor at least ceiling_gap_mm (allowed ceiling_gap_min_mm) above the top of
                       the suspended ceiling under them; at the edge, by a corridor wall (side_tolerance_mm), side_gap_min_mm is
                       allowed in extreme cases (user, 2026-12-18): there 50..200 is "below the rule", not "below the minimum".
Z2 tray access       : no pipe / duct running parallel to the tray (over at least tray_parallel_min_length_mm) closer
                       than tray_access_mm to the free bottom corner of the outermost tray that is not fixed to a wall.
                       Crossings and fittings that enter the zone at one spot are no violation (user, 2026-12-18).
Z3 pipe pairs        : two parallel pipe mains closer than pair_distance_mm in plan (axis to axis) lie at exactly one
                       level of the bottom (user, 2026-12-18): the difference in whole mm must not exceed
                       pair_level_tolerance_mm (0); pair_level_by "bottom" (or "centre").
Z4 above trays       : over a tray, a parallel service (over at least tray_parallel_min_length_mm) at least
                       above_tray_parallel_mm (allowed above_tray_parallel_min_mm). Crossings and fittings may pass
                       closer at one spot (user, 2026-12-18); above_tray_check_crossing true checks them against
                       above_tray_cross_mm again.
Z5 under trays       : at least below_tray_mm free under a tray (hangers), both to the services running parallel under it
                       (over at least tray_parallel_min_length_mm; crossing ones have nothing to do with it) and to the
                       top of the ceiling under it (user, 2026-12-18).
Z6 unification       : branches of one system and size to the same kind of room (its name), built in different ways
                       (counts of pieces, fittings, accessories and other elements, sizes; heights are secondary).
A row: {"rule", "text", "ids", "lo", "hi" (feet, for the 3D view), "measured_mm", "required_mm", "severity"}.
severity: "hard" below the allowed minimum, "soft" between the minimum and the rule.
"""
from coordination.clash import core as gc
from coordination.zone import geometry as g
from coordination.zone import zoning
from coordination.zone.runs import SHORT, TRAY, Part, Segment

RULES = (
    (u"Z1", u"Над стелею"),
    (u"Z2", u"Доступ до лотка"),
    (u"Z3", u"Пари труб"),
    (u"Z4", u"Над лотками"),
    (u"Z5", u"Під лотками"),
    (u"Z6", u"Уніфікація відводів"),
)


def _mm(value):
    return int(round(gc.to_mm(value)))


def _row(rule, text, ids, lo, hi, measured=None, required=None, severity=u"soft"):
    return {"rule": rule, "text": text, "ids": list(ids), "lo": list(lo), "hi": list(hi),
            "measured_mm": measured, "required_mm": required, "severity": severity}


def _label(item):
    if isinstance(item, Segment):
        return u"%s %s %s" % (SHORT.get(item.category, item.category), item.system, item.size)
    return u"%s %s" % (item.category, item.system)


def _boxes_near(a_lo, a_hi, b_lo, b_hi, gap):
    return all(a_lo[k] - gap <= b_hi[k] and b_lo[k] <= a_hi[k] + gap for k in range(3))


def _union(boxes):
    lo = [min(b[0][k] for b in boxes) for k in range(3)]
    hi = [max(b[1][k] for b in boxes) for k in range(3)]
    return lo, hi


def corridor_trays(model, corridors):
    """[(tray segment, its corridor)]: horizontal trays with a piece inside a corridor."""
    result = []
    for s in model.segments():
        if s.category != TRAY or not s.horizontal or s.dir is None:
            continue
        for zone in corridors:
            if zone.z_lo <= s.mid()[2] <= zone.z_hi and g.inside_length(zone.polygon, s.p0, s.p1) > 0:
                result.append((s, zone))
                break
    return result


def services(model):
    """Everything of the place that is not a tray: pipes, ducts, conduits and their parts."""
    return [i for i in model.segments() + model.parts()
            if i is not None and not (isinstance(i, Segment) and i.category == TRAY)
            and not (isinstance(i, Part) and i.tray)]


# ---------------------------------------------------------------- Z1

def z1_ceiling(corridors, ceilings, cfg):
    rows = []
    want, least = gc.to_ft(cfg["ceiling_gap_mm"]), gc.to_ft(cfg["ceiling_gap_min_mm"])
    side_least = gc.to_ft(cfg["side_gap_min_mm"])
    side = gc.to_ft(cfg["side_tolerance_mm"])
    search = gc.to_ft(cfg["ceiling_search_mm"])
    for zone in corridors:
        for run in zone.mains:
            worst, bad, lost = None, [], []
            for s in run.segments:
                for t in (0.1, 0.5, 0.9):
                    p = s.at(t)
                    if not g.contains(zone.polygon, p):
                        continue
                    bottom = p[2] - s.half_h
                    ceiling = zoning.ceiling_below(ceilings, p, p[2], bottom - search)
                    if ceiling is None:
                        if s.id not in lost:
                            lost.append(s.id)
                        continue
                    gap = bottom - ceiling.z
                    by_wall = g.to_boundary(zone.polygon, p) - s.half_w <= side
                    need, low = (want, side_least) if by_wall else (want, least)
                    if gap < need:
                        if s.id not in bad:
                            bad.append(s.id)
                        if worst is None or gap - need < worst[0] - worst[1]:
                            worst = (gap, need, low, by_wall, ceiling.name)
            lo, hi = run.box()
            if worst is not None:
                gap, need, low, by_wall, name = worst
                text = u"%s — %s: низ над стелею %d мм, треба ≥ %d%s%s; стеля %s; сегментів: %d" % (
                    zone.title(), run.label(), _mm(gap), _mm(need),
                    u" (мін. %d)" % _mm(low) if low < need else u"", (u", крайній випадок (біля стіни)" if gap >= low else u", біля стіни") if by_wall else u"", name,
                    len(bad))
                rows.append(_row(u"Z1", text, bad, lo, hi, _mm(gap), _mm(need),
                                 u"hard" if gap < low else u"soft"))
            if lost and len(lost) == len(run.segments):
                rows.append(_row(u"Z1", u"%s — %s: стелі під мережею не знайдено (перевірте лінк і стелю)" % (
                    zone.title(), run.label()), lost, lo, hi, None, _mm(want), u"info"))
    return rows


# ---------------------------------------------------------------- Z2

def _has_neighbour(tray, side, trays, cfg):
    """True when another tray lies next to the tray on that side (a tray bank), at about the same height."""
    gap = gc.to_ft(cfg["tray_bank_gap_mm"])
    for other, _ in trays:
        if other is tray or g.angle_deg(tray.dir, other.dir) > cfg["axis_angle_deg"]:
            continue
        a, b = g.local(other.p0, tray.p0, tray.dir), g.local(other.p1, tray.p0, tray.dir)
        if g.overlap(0.0, tray.plan_length, a[0], b[0]) <= 0:
            continue
        across = (a[1] + b[1]) / 2.0
        if across * side <= 0 or abs(other.mid()[2] - tray.mid()[2]) > tray.half_h + other.half_h:
            continue
        if abs(across) - tray.half_w - other.half_w <= gap:
            return True
    return False


def _section(item, tray):
    """The item in the cross section of the tray: (along from, along to, across lo, across hi, z lo, z hi)."""
    if isinstance(item, Segment):
        a, b = g.local(item.p0, tray.p0, tray.dir), g.local(item.p1, tray.p0, tray.dir)
        across, z = (a[1] + b[1]) / 2.0, item.mid()[2]
        return (min(a[0], b[0]), max(a[0], b[0]), across - item.half_w, across + item.half_w,
                z - item.half_h, z + item.half_h)
    corners = [g.local((x, y), tray.p0, tray.dir) for x in (item.lo[0], item.hi[0]) for y in (item.lo[1], item.hi[1])]
    return (min(c[0] for c in corners), max(c[0] for c in corners), min(c[1] for c in corners),
            max(c[1] for c in corners), item.lo[2], item.hi[2])


def _parallel(item, tray, cfg):
    return isinstance(item, Segment) and item.horizontal and item.dir is not None and \
        g.angle_deg(item.dir, tray.dir) <= cfg["axis_angle_deg"]


def _corner_distance(item, tray, side, cfg):
    """Distance from the free bottom corner line of the tray to the item (feet), None when they do not meet along."""
    normal = (-tray.dir[1], tray.dir[0])
    if isinstance(item, Segment) and not _parallel(item, tray, cfg):
        offset = side * tray.half_w
        c0 = (tray.p0[0] + normal[0] * offset, tray.p0[1] + normal[1] * offset, tray.p0[2] - tray.half_h)
        c1 = (tray.p1[0] + normal[0] * offset, tray.p1[1] + normal[1] * offset, tray.p1[2] - tray.half_h)
        radius = item.half_w if item.round else min(item.half_w, item.half_h)
        return max(0.0, g.segments_distance(c0, c1, item.p0, item.p1) - radius)
    u0, u1, v0, v1, z0, z1 = _section(item, tray)
    if g.overlap(0.0, tray.plan_length, u0, u1) <= 0:
        return None
    middle = (max(0.0, u0) + min(tray.plan_length, u1)) / 2.0
    corner = (side * tray.half_w, tray.z_at(middle) - tray.half_h)
    if isinstance(item, Segment) and item.round:
        centre = ((v0 + v1) / 2.0, (z0 + z1) / 2.0)
        return max(0.0, g.length(g.sub(corner, centre)) - item.half_w)
    return g.rect_distance(corner, (v0, z0), (v1, z1))


def _along(item, tray):
    """Length of the item along the tray, in plan."""
    u0, u1 = _section(item, tray)[:2]
    return g.overlap(0.0, tray.plan_length, u0, u1)


def z2_access(trays, items, cfg):
    reach = gc.to_ft(cfg["tray_access_mm"])
    least = gc.to_ft(cfg["tray_parallel_min_length_mm"])
    at_wall = gc.to_ft(cfg["tray_wall_mm"])
    worst = {}
    for tray, zone in trays:
        normal = (-tray.dir[1], tray.dir[0])
        for side in (1, -1):
            if _has_neighbour(tray, side, trays, cfg):
                continue
            mid = tray.mid()
            edge = (mid[0] + normal[0] * side * tray.half_w, mid[1] + normal[1] * side * tray.half_w)
            if g.to_boundary(zone.polygon, edge) <= at_wall:   # this side is fixed to the wall
                continue
            for item in items:
                if not _boxes_near(tray.lo, tray.hi, item.lo, item.hi, reach):
                    continue
                if not _parallel(item, tray, cfg) or _along(item, tray) < least:   # crossings, fittings: allowed
                    continue
                d = _corner_distance(item, tray, side, cfg)
                if d is not None and d < reach and (item.id not in worst or d < worst[item.id][0]):
                    worst[item.id] = (d, item, tray, zone)
    rows = []
    for d, item, tray, zone in sorted(worst.values(), key=lambda w: w[0]):
        lo, hi = _union([(tray.lo, tray.hi), (item.lo, item.hi)])
        text = u"%s — %s: %d мм від вільного кута лотка %s [%d], треба ≥ %d" % (
            zone.title(), _label(item), _mm(d), tray.size, tray.id, _mm(reach))
        rows.append(_row(u"Z2", text, [item.id, tray.id], lo, hi, _mm(d), _mm(reach), u"hard"))
    return rows


# ---------------------------------------------------------------- Z3

def z3_pairs(corridors, cfg):
    near = gc.to_ft(cfg["pair_distance_mm"])
    tolerance = cfg["pair_level_tolerance_mm"]   # whole mm
    least = gc.to_ft(cfg["pair_overlap_mm"])
    steep = cfg["pair_max_slope_percent"] / 100.0
    by_bottom = cfg["pair_level_by"] == u"bottom"
    rows = []
    for zone in corridors:
        pipes = [r for r in zone.mains if r.category == u"Pipes" and r.slope() <= steep]
        for i, a in enumerate(pipes):
            for b in pipes[i + 1:]:
                if g.angle_deg(a.dir, b.dir) > cfg["axis_angle_deg"]:
                    continue
                together, biggest, closest, bad = 0.0, 0.0, None, set()
                for sa in a.segments:
                    for sb in b.segments:
                        p, q = g.local(sb.p0, sa.p0, sa.dir), g.local(sb.p1, sa.p0, sa.dir)
                        common = g.overlap(0.0, sa.plan_length, p[0], q[0])
                        apart = abs((p[1] + q[1]) / 2.0)
                        if common <= 0 or apart > near:
                            continue
                        middle = (max(0.0, min(p[0], q[0])) + min(sa.plan_length, max(p[0], q[0]))) / 2.0
                        za, zb = sa.z_at(middle), sb.mid()[2]
                        if by_bottom:
                            za, zb = za - sa.half_h, zb - sb.half_h
                        together += common
                        closest = apart if closest is None else min(closest, apart)
                        if _mm(abs(za - zb)) > tolerance:   # in whole mm: model noise below 0.5 mm is no difference
                            biggest = max(biggest, abs(za - zb))
                            bad.update([sa.id, sb.id])
                if together >= least and biggest > 0:
                    lo, hi = _union([a.box(), b.box()])
                    text = u"%s — %s ↔ %s: у плані %d мм, різниця висот (%s) %d мм, допуск %d; разом %.1f м" % (
                        zone.title(), a.label(), b.label(), _mm(closest), u"низ" if by_bottom else u"центр",
                        _mm(biggest), tolerance, gc.to_mm(together) / 1000.0)
                    rows.append(_row(u"Z3", text, sorted(bad), lo, hi, _mm(biggest), int(tolerance), u"soft"))
    return rows


# ---------------------------------------------------------------- Z4, Z5

def _vertical_gap(item, tray, cfg):
    """(above, gap, parallel): where the item is against the tray when it lies over / under the tray in plan, else None."""
    half = tray.half_w
    if isinstance(item, Segment):
        a, b = g.local(item.p0, tray.p0, tray.dir), g.local(item.p1, tray.p0, tray.dir)
        part = g.clip_strip(a, b, tray.plan_length, half + item.half_w)
        if part is None:
            return None
        zs = [item.at(t)[2] for t in part]
        bottom, top = min(zs) - item.half_h, max(zs) + item.half_h
        along = (a[0] + (b[0] - a[0]) * (part[0] + part[1]) / 2.0)
    else:
        u0, u1, v0, v1, bottom, top = _section(item, tray)
        if g.overlap(0.0, tray.plan_length, u0, u1) <= 0 or v1 < -half or v0 > half:
            return None
        along = (max(0.0, u0) + min(tray.plan_length, u1)) / 2.0
    centre = tray.z_at(along)
    if (bottom + top) / 2.0 >= centre:
        return True, bottom - (centre + tray.half_h), _parallel(item, tray, cfg)
    return False, (centre - tray.half_h) - top, _parallel(item, tray, cfg)


def z5_ceiling(trays, ceilings, cfg):
    """Z5 to the ceiling: at least below_tray_mm between the bottom of a tray and the top of the ceiling under it."""
    under = gc.to_ft(cfg["below_tray_mm"])
    search = gc.to_ft(cfg["ceiling_search_mm"])
    rows = []
    for tray, zone in trays:
        worst = None
        for t in (0.1, 0.5, 0.9):
            p = tray.at(t)
            bottom = p[2] - tray.half_h
            ceiling = zoning.ceiling_below(ceilings, p, p[2], bottom - search)
            if ceiling is not None and bottom - ceiling.z < under and (worst is None or bottom - ceiling.z < worst[0]):
                worst = (bottom - ceiling.z, ceiling.name)
        if worst is not None:
            text = u"%s — лоток %s [%d] над стелею %s: зазор %d мм, треба ≥ %d (місце для підвісів)" % (
                zone.title(), tray.size, tray.id, worst[1], _mm(worst[0]), _mm(under))
            rows.append(_row(u"Z5", text, [tray.id], tray.lo, tray.hi, _mm(worst[0]), _mm(under), u"hard"))
    return rows


def z4_z5_trays(trays, items, cfg):
    over_par, over_par_min = gc.to_ft(cfg["above_tray_parallel_mm"]), gc.to_ft(cfg["above_tray_parallel_min_mm"])
    over_cross, under = gc.to_ft(cfg["above_tray_cross_mm"]), gc.to_ft(cfg["below_tray_mm"])
    reach = max(over_par, over_cross, under)
    least = gc.to_ft(cfg["tray_parallel_min_length_mm"])
    worst = {}
    for tray, zone in trays:
        for item in items:
            if not _boxes_near(tray.lo, tray.hi, item.lo, item.hi, reach):
                continue
            found = _vertical_gap(item, tray, cfg)
            if found is None:
                continue
            above, gap, parallel = found
            if above and not cfg["above_tray_check_crossing"] and (not parallel or _along(item, tray) < least):
                continue   # a crossing or a fitting may pass closer at one spot
            if not above and (not parallel or _along(item, tray) < least):
                continue   # Z5 is about services along the tray only (user, 2026-12-18)
            if above:
                rule, need, low = (u"Z4",) + ((over_par, over_par_min) if parallel else (over_cross, over_cross))
            else:
                rule, need, low = u"Z5", under, under
            if gap < need:
                key = (rule, item.id)
                if key not in worst or gap - need < worst[key][0] - worst[key][1]:
                    worst[key] = (gap, need, low, parallel, item, tray, zone)
    rows = []
    for (rule, _), (gap, need, low, parallel, item, tray, zone) in sorted(worst.items(), key=lambda w: w[1][0]):
        lo, hi = _union([(tray.lo, tray.hi), (item.lo, item.hi)])
        if rule == u"Z4":
            how = u"паралельно" if parallel else u"поперек"
            text = u"%s — %s над лотком %s [%d] %s: зазор %d мм, треба ≥ %d%s" % (
                zone.title(), _label(item), tray.size, tray.id, how, _mm(gap), _mm(need),
                u" (мін. %d)" % _mm(low) if low < need else u"")
        else:
            text = u"%s — %s під лотком %s [%d]: зазор %d мм, треба ≥ %d (місце для підвісів)" % (
                zone.title(), _label(item), tray.size, tray.id, _mm(gap), _mm(need))
        if gap < 0:
            text += u"; перетинає лоток"
        rows.append(_row(rule, text, [item.id, tray.id], lo, hi, _mm(gap), _mm(need),
                         u"hard" if gap < low else u"soft"))
    return rows


# ---------------------------------------------------------------- Z6

def z6_unify(branches, model, cfg):
    """Groups of branches of one system and size going to the same kind of room (its name), built in different ways.
    A way is what the branch is built of (user, 2026-12-18): numbers of straight pieces, fittings, accessories and
    other elements, and its sizes in order. Heights against the main are secondary: shown, they make no new way.
    One row per group, its ways listed in it, the most frequent first (soft). A group built in one way but at
    different heights is listed too, as info."""
    step = cfg["unify_height_step_mm"]
    groups = {}
    for branch in branches:
        where = branch.target.name if branch.target is not None else u"без кімнати"
        groups.setdefault((branch.category, branch.system, branch.size, where), []).append(branch)
    rows = []
    for key, members in sorted(groups.items()):
        if len(members) < cfg["unify_min_group"]:
            continue
        ways = {}
        for branch in members:
            ways.setdefault(branch.path, []).append(branch)
        if len(ways) < 2 and len(set(b.heights for b in members)) < 2:
            continue
        ordered = sorted(ways.items(), key=lambda w: (-len(w[1]), w[0]))
        texts, ids = [], []
        for place, (path, same) in enumerate(ordered):
            pieces, fittings, accessories, others, sizes = path
            levels = {}
            for b in same:
                levels.setdefault(b.heights, []).append(b.number)
            texts.append(u"%s) прямих %d, фітингів %d, арматури %d, інших %d; розміри %s — відводів %d%s; "
                         u"висоти від головної, мм: %s" % (
                             chr(ord(u"A") + place) if place < 26 else place + 1, pieces, fittings, accessories, others,
                             u" → ".join(sizes) or u"—", len(same), u" (найчастіший)" if place == 0 and len(ordered) > 1
                             else u"",
                             u" | ".join(u"%s [%s]" % (u" → ".join(u"%+d" % (v * step) for v in h) or u"—",
                                                       u", ".join(u"%d" % n for n in numbers))
                                         for h, numbers in sorted(levels.items(), key=lambda l: -len(l[1])))))
            part = [i for b in same for i in b.ids]   # the whole branches
            ids = ids + part if place == 0 else part + ids
        boxes = [(model.item(i).lo, model.item(i).hi) for i in ids if model.item(i) is not None]
        lo, hi = _union(boxes) if boxes else ([0, 0, 0], [0, 0, 0])
        text = u"Група %d: %s %s %s → %s — відводів %d, варіантів %d: %s" % (
            len(rows) + 1, SHORT.get(key[0], key[0]), key[1], key[2], key[3], len(members), len(ordered),
            u"; ".join(texts))
        rows.append(_row(u"Z6", text, ids, lo, hi, None, None, u"soft" if len(ordered) > 1 else u"info"))
    return rows
