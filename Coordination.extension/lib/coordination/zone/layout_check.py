# -*- coding: utf-8 -*-
"""Corridor layout, step 3: checks the proposal with other code than the one that made it (zone/layout.py).

The corridor is cut every STEP mm and measured again from what was read in Revit. check() returns a list of
{"title", "ok" (True / False / None: only to know), "text", "rows"}. No Revit here.
"""
import math

STEP = 50.0
T = 1.5   # mm, rounding


def _box(p):
    return [p["y"] - p["w"] / 2.0, p["y"] + p["w"] / 2.0, p["z"], p["z"] + p["h"]]


def _inside(polygon, s, y):
    hit = False
    for (x1, y1), (x2, y2) in zip(polygon, polygon[1:] + polygon[:1]):
        if (y1 > y) != (y2 > y) and s < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            hit = not hit
    return hit


def _face(faces, s, y0, y1, pick):
    zs = [f["z"] for f in faces for k in range(5) if _inside(f["polygon"], s, y0 + 1 + (y1 - y0 - 2) * k / 4.0)]
    return pick(zs) if zs else None


class Rows(object):
    """What was found along the corridor: one row per text, with the stretch s0..s1 and the worst value."""

    def __init__(self):
        self.found = {}

    def add(self, text, s, value=None):
        row = self.found.setdefault(text, [s, s, value])
        row[0], row[1] = min(row[0], s), max(row[1], s)
        if value is not None:
            row[2] = min(row[2], value)

    def texts(self):
        return [u"%s%s (%.1f–%.1f м)" % (t, u": %d мм" % round(v) if v is not None else u"", a / 1000.0, b / 1000.0)
                for t, (a, b, v) in sorted(self.found.items(), key=lambda i: (i[1][0], i[0]))]


def _result(title, rows, good, only_info=False):
    texts = rows.texts() if isinstance(rows, Rows) else list(rows)
    return {"title": title, "ok": None if only_info and texts else not texts,
            "text": good if not texts else u"%d" % len(texts), "rows": texts}


def _sections(proposal, length):
    """[(s, segment)] every STEP mm."""
    result, s = [], STEP / 2.0
    while s < length:
        result.append((s, next(g for g in proposal["segments"] if g["s0"] <= s <= g["s1"])))
        s += STEP
    return result


def check(corridor, slab_faces, proposal, branches, cfg):
    sections = _sections(proposal, corridor["length"])
    everything = corridor   # the drops that are built again are checked with the new branches
    rebuilt = set(i for w in branches["ways"] for i in w["ids"])
    corridor = dict(corridor, obstacles=[o for o in corridor["obstacles"] if o["id"] not in rebuilt])
    rules = dict((k, Rows()) for k in (u"Z1", u"Z2", u"Z3", u"Z4", u"Z5", u"gap"))
    norm, shell, hits, local, lost = Rows(), Rows(), Rows(), Rows(), Rows()
    for s, g in sections:
        items = [(i, _box(i["place"])) for i in g["items"] if i["place"]["how"] != u"none"]
        for i in g["items"]:
            if i["place"]["how"] == u"none":
                lost.add(u"%s: %s" % (i["label"], g["why"].get(i["numbers"][0], u"")), s)
        for i, b in items:
            _one(corridor, slab_faces, cfg, s, i, b, rules, norm, shell, hits, local)
        for n, (i, b) in enumerate(items):
            for j, c in items[n + 1:]:
                _two(corridor, cfg, s, i, b, j, c, rules, norm)
    result = [_result(u"Кожна мережа має місце", lost, u"усі мають місце")]
    for key, title in ((u"Z1", u"Z1: над стелею ≥ %d (мін. %d, біля стіни %d)" % (
            cfg["ceiling_gap_mm"], cfg["ceiling_gap_min_mm"], cfg["side_gap_min_mm"])),
                       (u"Z2", u"Z2: до вільного кута лотка ≥ %d" % cfg["tray_access_mm"]),
                       (u"Z3", u"Z3: труби ближче %d мають один низ" % cfg["pair_distance_mm"]),
                       (u"Z4", u"Z4: над лотком ≥ %d (мін. %d), до плити ≥ %d" % (
                           cfg["above_tray_parallel_mm"], cfg["above_tray_parallel_min_mm"],
                           cfg["above_tray_parallel_mm"])),
                       (u"Z5", u"Z5: під лотком ≥ %d" % cfg["below_tray_mm"]),
                       (u"gap", u"Між паралельними з ізоляцією ≥ %d" % cfg["parallel_gap_mm"])):
        result.append(_result(title, rules[key], u"порушень немає, %d перерізів" % len(sections)))
    result.append(_result(u"До відома: у межах мінімуму, але нижче норми", norm, u"немає", True))
    result.append(_result(u"Усе між стелею, плитою і стінами коридору", shell, u"усе всередині"))
    result.append(_result(u"Головні не перетинають пристрої, стояки, відводи повітропроводів", hits, u"перетинів немає"))
    result.append(_result(u"Клеші, які є вже зараз і лишаються (повітропровід / лоток не рухається)", local, u"немає"))
    result += _branches(everything, slab_faces, proposal, branches, cfg)
    result += _lanes(corridor, proposal, cfg)
    result.append(_same_segments(corridor, proposal))
    return result


def _one(corridor, slab_faces, cfg, s, item, b, rules, norm, shell, hits, local):
    """One main: ceiling, slab, walls, what crosses the corridor."""
    name, tray, stays = item["label"], item["kind"] == u"tray", item["place"]["how"] == u"stay"
    ceiling = _face(corridor["ceilings"], s, b[0], b[1], max)
    slab = _face(slab_faces, s, b[0], b[1], min)
    wall = min(b[0], corridor["width"] - b[1])
    if ceiling is not None:
        over = b[2] - ceiling
        if over < 0:
            shell.add(u"%s нижче стелі" % name, s, over)
        if tray:
            if over < cfg["below_tray_mm"] - T:
                rules[u"Z5"].add(u"%s: до стелі" % name, s, over)
        elif over < cfg["ceiling_gap_mm"] - T:
            edge = wall <= cfg["side_tolerance_mm"]
            if over < (cfg["side_gap_min_mm"] if edge else cfg["ceiling_gap_min_mm"]) - T:
                rules[u"Z1"].add(u"%s: низ над стелею" % name, s, over)
            else:
                norm.add(u"%s: низ над стелею%s" % (name, u", біля стіни" if edge else u""), s, over)
    if slab is not None:
        if b[3] > slab + T:
            shell.add(u"%s вище низу плити / балки на" % name, s, b[3] - slab)
        if tray and slab - b[3] < cfg["above_tray_parallel_mm"] - T:
            rules[u"Z4"].add(u"%s: від лотка до плити" % name, s, slab - b[3])
    if wall < -T:
        shell.add(u"%s за стіною коридору" % name, s, wall)
    for o in corridor["obstacles"]:
        if not o["s0"] <= s <= o["s1"] or o["owner"] in item["numbers"]:
            continue
        dy, dz = min(b[1], o["y1"]) - max(b[0], o["y0"]), min(b[3], o["z1"]) - max(b[2], o["z0"])
        if dy > 5 and dz > 5:
            rows = local if stays and item["kind"] != u"pipe" else hits
            rows.add(u"%s × %s [%s]" % (name, o["label"], o["id"]), s)
        elif not stays and -min(dy, dz) < cfg["cross_gap_mm"] - T:
            norm.add(u"%s: до поперечного %s [%s]" % (name, o["label"], o["id"]), s, max(0, -min(dy, dz)))


def _two(corridor, cfg, s, i, b, j, c, rules, norm):
    """Two mains in one section."""
    names = u"%s ↔ %s" % (i["label"], j["label"])
    dy, dz = max(b[0] - c[1], c[0] - b[1]), max(b[2] - c[3], c[2] - b[3])
    clear = math.hypot(max(dy, 0), max(dz, 0)) if dy > 0 and dz > 0 else max(dy, dz)
    if clear < cfg["parallel_gap_mm"] - T:
        rules[u"gap"].add(names, s, clear)
    if i["kind"] == j["kind"] == u"pipe":
        if abs(i["place"]["y"] - j["place"]["y"]) < cfg["pair_distance_mm"] and abs(b[2] - c[2]) > T:
            rules[u"Z3"].add(names, s, abs(b[2] - c[2]))
        return
    if (i["kind"] == u"tray") == (j["kind"] == u"tray"):
        return
    t, v = (b, c) if i["kind"] == u"tray" else (c, b)
    if dy < 0 and v[2] >= t[3]:
        if dz < cfg["above_tray_parallel_min_mm"] - T:
            rules[u"Z4"].add(names, s, dz)
        elif dz < cfg["above_tray_parallel_mm"] - T:
            norm.add(u"%s: над лотком" % names, s, dz)
    elif dy < 0 and dz < cfg["below_tray_mm"] - T:
        rules[u"Z5"].add(names, s, dz)
    for y, free in ((t[0], t[0]), (t[1], corridor["width"] - t[1])):
        if free > cfg["tray_wall_mm"]:
            near = (min(max(y, v[0]), v[1]), min(max(t[2], v[2]), v[3]))   # the nearest point of the service
            d = math.hypot(near[0] - y, near[1] - t[2])
            if d < cfg["tray_access_mm"] - T:
                rules[u"Z2"].add(names, s, d)


# ---------------------------------------------------------------- branches

def _samples(points):
    """Points every 10 mm along a leg or the axis of a branch."""
    result = []
    for a, b in zip(points, points[1:]):
        count = max(1, int(sum(abs(p - q) for p, q in zip(a, b)) / 10))
        result += [tuple(p + (q - p) * k / float(count) for p, q in zip(a, b)) for k in range(count + 1)]
    return result


def _to_box(p, box):
    d = [max(box[lo] - v, 0, v - box[hi]) for v, (lo, hi) in zip(p, (("s0", "s1"), ("y0", "y1"), ("z0", "z1")))]
    return math.sqrt(sum(v * v for v in d))


def _apart(a, b):
    """Free space between two boxes."""
    return max(max(a[lo] - b[hi], b[lo] - a[hi]) for lo, hi in (("s0", "s1"), ("y0", "y1"), ("z0", "z1")))


def _hull(a, b, r):
    """The box round a leg."""
    return dict((k, v) for n, (lo, hi) in enumerate((("s0", "s1"), ("y0", "y1"), ("z0", "z1")))
                for k, v in ((lo, min(a[n], b[n]) - r), (hi, max(a[n], b[n]) + r)))


def _branches(corridor, slab_faces, proposal, branches, cfg):
    """Every new branch against the mains, devices, ducts, the other branches, the ceiling and the slab. Measured along its
    round axis, not by the boxes it was placed with."""
    rebuilt = set(i for m in corridor["mains"] if m["category"] == u"Pipes" for b in m["branches"] for i in b["ids"])
    around = [dict(o, main=o["owner"]) for o in corridor["obstacles"] if o["id"] not in rebuilt]
    around += [dict(o, main=None) for o in branches["fixed"]]
    for g in proposal["segments"]:
        for i in g["items"]:
            b = _box(i["place"])
            around.append({"s0": g["s0"], "s1": g["s1"], "y0": b[0], "y1": b[1], "z0": b[2], "z1": b[3],
                           "label": i["label"], "id": None, "numbers": i["numbers"]})
    clashes, shell, close = [], [], []
    far = cfg["cross_gap_mm"] + T   # what is further is of no interest
    axes = [(w, [(_hull(a, b, w["d"] / 2.0), _samples([a, b])) for a, b in zip(w["points"], w["points"][1:])])
            for w in branches["ways"]]
    for n, (w, axis) in enumerate(axes):
        name, r = u"відвід %d, %s [%s]" % (w["number"], w["label"], w["ids"][0]), w["d"] / 2.0
        where = u" (%.1f м)" % (w["s"] / 1000.0)
        s0, s1 = min(h["s0"] for h, _ in axis) - 100, max(h["s1"] for h, _ in axis) + 100
        for o in around:
            if o["s1"] < s0 or o["s0"] > s1 or w["main"] in o.get("numbers", []):
                continue
            d = min([far] + [_to_box(p, o) - r for hull, points in axis if _apart(hull, o) < far for p in points])
            d = min([d] + [_apart(v, o) for v in w["valves"]])   # the valve is a box too
            text = u"%s × %s%s%s" % (name, o["label"], u" [%s]" % o["id"] if o["id"] else u"", where)
            if d < -T:
                clashes.append(u"%s: %d мм" % (text, -d))
            elif d < cfg["cross_gap_mm"] - T:
                close.append(u"%s: %d мм" % (text, max(0, d)))
        for other, axis2 in axes[n + 1:]:
            if abs(other["s"] - w["s"]) > 600 or set(other["ids"]) & set(w["ids"]):
                continue
            d = min([far] + [math.sqrt((p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2 + (p[2] - q[2]) ** 2) - r - other["d"] / 2.0
                             for h1, one in axis for h2, two in axis2 if _apart(h1, h2) < far for p in one for q in two])
            text = u"%s × відвід %d, %s%s" % (name, other["number"], other["label"], where)
            if d < -T:
                clashes.append(u"%s: %d мм" % (text, -d))
            elif d < cfg["cross_gap_mm"] - T:
                close.append(u"%s: %d мм" % (text, max(0, d)))
        for s, y, z in [p for _, points in axis for p in points[::10] + points[-1:]]:
            ceiling = _face(corridor["ceilings"], s, y - 2, y + 2, max)
            slab = _face(slab_faces, s, y - 2, y + 2, min)
            if ceiling is not None and z - r < ceiling - T or slab is not None and z + r > slab + T:
                shell.append(u"%s: виходить за стелю / плиту%s" % (name, where))
                break
    lost = [u"відвід %d, %s [%s]: %s (%.1f м)" % (w["number"], w["label"], w["ids"][0], w["why"], w["s"] / 1000.0)
            for w in branches["lost"]]
    valves = [u"відвід %d, %s [%s]: кран на %d мм ближче до головної" % (w["number"], w["label"], w["ids"][0], w["valve"])
              for w in branches["ways"] if w["valve"]]
    near, ducts = [], []
    for m in corridor["mains"]:
        for b in m["branches"]:
            segment = next((g for g in proposal["segments"] if g["s0"] <= b["s"] <= g["s1"]), None)
            if segment is None or not _moved(segment, m["number"]):
                continue
            if m["category"] != u"Pipes":
                ducts.append(u"відвід %d, %s [%s]" % (b["number"], b["label"], b["ids"][0]))
            elif not b["entry"]:
                near += _short_steps(corridor, segment, m, b, cfg)
    return [_result(u"Кожен відвід пересунутих труб має шлях до своєї точки", lost, u"мають усі %d" % len(branches["ways"])),
            _result(u"Нові відводи без клешів: з мережами, пристроями і між собою", clashes, u"клешів немає"),
            _result(u"Нові відводи між стелею і плитою", shell, u"усі всередині"),
            _result(u"До відома: новий відвід ближче %d мм до чогось" % cfg["cross_gap_mm"], close, u"немає", True),
            _result(u"До відома: крани, які треба посунути вздовж відводу", valves, u"немає", True),
            _result(u"До відома: короткий бічний крок від головної до пристрою в коридорі (< %d мм)" %
                    cfg["min_offset_mm"], near, u"немає", True),
            _result(u"Відводи пересунутих повітропроводів треба переробити", ducts, u"повітропроводи не рухаються", True)]


def _moved(segment, number):
    item = next((i for i in segment["items"] if number in i["numbers"]), None)
    return item is not None and item["place"]["how"] in (u"move", u"resize")


def _short_steps(corridor, segment, main, branch, cfg):
    """Drops of the branch to devices: a small side step between the main and the drop is hard to build."""
    item = next(i for i in segment["items"] if main["number"] in i["numbers"])
    result = []
    for o in corridor["obstacles"]:
        if o["id"] in branch["ids"] and o["kind"] == u"riser":
            step = abs((o["y0"] + o["y1"]) / 2.0 - item["place"]["y"])
            if 5 < step < cfg["min_offset_mm"]:
                result.append(u"%s [%d]: %d мм від нової осі головної (%.1f м)" % (
                    o["label"], o["id"], step, o["s0"] / 1000.0))
    return result


# ---------------------------------------------------------------- along the corridor

def _lanes(corridor, proposal, cfg):
    """Steps of the moved mains (against where they are now): between segments (is there room for them) and at the ends of the corridor."""
    steps, tight, ends = [], [], []
    for m in corridor["mains"]:
        path = []   # [s0, s1, dy, dz] of the main against where it is now
        for g in proposal["segments"]:
            item = next((i for i in g["items"] if m["number"] in i["numbers"]), None)
            if item is None:
                continue
            p = item["place"]
            shift = (round(p["y"] - item["y"]), round(p["z"] - item["z"])) if p["how"] != u"none" else (0, 0)
            # a reducer that keeps the bottom flat (half the change of the size) is no step
            flat = 10 + abs(path[-1][3]["h"] - item["h"]) / 2.0 if path else 0
            if path and path[-1][1] >= g["s0"] - 1 and all(abs(a - b) <= flat for a, b in zip(path[-1][2], shift)):
                path[-1][1] = g["s1"]
            else:
                path.append([g["s0"], g["s1"], shift, item])
        for a, b in zip(path, path[1:]):
            size = math.hypot(a[2][0] - b[2][0], a[2][1] - b[2][1])
            text = u"%s на %.1f м: крок %d мм" % (m["label"], b[0] / 1000.0, size)
            steps.append(text)
            need = size + 3 * max(b[3]["w"], b[3]["h"])   # 45 degrees and two elbows
            if min(a[1] - a[0], b[1] - b[0]) < need:
                tight.append(u"%s, треба %d мм довжини" % (text, need))
        for path_end, beyond, where in ((path[0], m["pieces"][0]["s0"] < -STEP, u"на початку") if path else (None, False, u""),
                                        (path[-1], max(p["s1"] for p in m["pieces"]) > corridor["length"] + STEP,
                                         u"у кінці") if path else (None, False, u"")):
            if beyond and path_end[2] != (0, 0):
                ends.append(u"%s %s коридору: %+d мм убік, %+d мм по висоті" % (
                    m["label"], where, path_end[2][0], path_end[2][1]))
    return [_result(u"Кожна головна в одній лінії вздовж коридору", steps, u"переходів 0"),
            _result(u"Для переходів вистачає довжини", tight, u"так"),
            _result(u"До відома: на межі коридору головна повертається на старе місце", ends, u"немає", True)]


def _same_segments(corridor, proposal):
    """Segments with the same mains, sizes, crossings, slab and ceiling must have the same proposal."""
    known, different, shapes = {}, Rows(), set()
    for g in proposal["segments"]:
        crossing = sorted(set((o["kind"], round(o["y0"], -1), round(o["y1"], -1), round(o["z0"], -1), round(o["z1"], -1))
                              for o in corridor["obstacles"] if o["s0"] < g["s1"] and o["s1"] > g["s0"]))
        shape = repr((g["slab"], g["ceiling"], [(i["numbers"], round(i["y"]), round(i["z"]), round(i["w"]),
                                                 round(i["h"])) for i in g["items"]], crossing))
        places = [(i["label"], [round(i["place"][k]) for k in ("y", "z", "w", "h")]) for i in g["items"]]
        shapes.add(shape)
        if known.setdefault(shape, places) != places:
            different.add(u"такий самий сегмент є в іншому місці, а пропозиція інша", g["s0"])
    return _result(u"Однакові сегменти вирішено однаково", different, u"сегментів %d, різних форм %d" % (
        len(proposal["segments"]), len(shapes)))
