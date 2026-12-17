# -*- coding: utf-8 -*-
"""Check Openings (Openings panel): read-only check of the openings of the model against a structural link.

The user picks the link, the level and the structure categories, so it works in any project.
The crossing of a network with the concrete, its kind (through / touches / inside) and "the opening is there" are found
by Clash in Zone (gc.find_clashes), so the two tools share one logic (user, 2026-12-16).
Only the structure comes from the link; the networks are always those of the model (user, 2026-12-16).
Lists:
  - missing   : a network of the model passes the structure and no opening holds it;
  - empty     : no network of the model passes the opening;
  - duplicate : two openings in the same place (one covers most of the other);
  - small     : the axis of the network is in the opening, but its body (with insulation) sticks out.
  - unfit     : the opening sticks out of the concrete or does not reach through it (openings_align);
  - mark      : the floor mark is on in a wall opening or off in a slab opening (openings.floor_mark);
  - no_level  : openings of the whole model without a Schedule Level, they belong to no floor.
Instead of a level the user may pick the section box of the active 3D view (user, 2026-12-17): then everything in
the box counts, whatever its level (BoxZone); a new opening gets the level at or below it as Schedule Level.
What belongs to the level (user, 2026-12-16: by Schedule Level, not by heights, because floors step and some are
double height):
  - an opening: its Schedule Level;
  - a place without an opening has no Schedule Level, so the base level of the linked wall / slab / beam / column
    it is in, matched with the level of the model at the same height. An element taller than tall_structure_mm
    stands through several floors: there the level is the highest one at or below the place.
Only openings on the chosen worksets count. A place where only an opening of another workset stands is reported as
missing, and that opening is named.
Openings and networks on worksets with "DC" in the name are left out (networks there still count as passing).
"""
import io
import json
import os
from datetime import datetime

from pyrevit import DB

from coordination import config
from coordination import openings as op
from coordination import openings_align
from coordination import openings_gap as og
from coordination.clash import core as gc
from coordination.inventory import CASES_DIR, MEP_CATEGORIES, Levels, gc_safe

DEFAULTS = {
    "level_match_mm": 300.0,         # a level of the link is the level of the model this close in height
    "tall_structure_mm": 9000.0,     # taller than this: the element stands through several floors
    "min_overlap_mm": 10.0,          # shallower contacts with the concrete are dropped, as in Clash in Zone
    "duplicate_share": 0.8,          # part of the smaller opening covered by the other one: a duplicate
    "overlap_share": 0.1,            # less than duplicate_share but more than this: openings overlap
    "small_tolerance_mm": 5.0,       # the network may stick out of the opening this much
    "near_opening_mm": 500.0,        # an opening no network passes, this close to the place: probably shifted
    "same_place_mm": 300.0,          # pieces of one system this close in one structure element: one place
    "concrete_fit_mm": 5.0,          # an opening may differ from the concrete this much along its axis
    "concrete_doubt_mm": 100.0,      # differs by more: aligned only one by one, after a look
    "max_concrete_mm": 1500.0,       # longer concrete along the opening: a wall lengthwise, not a thickness
    "skip_workset_marker": u"DC",
}
CATEGORIES = (
    (u"Стіни", DB.BuiltInCategory.OST_Walls, True),
    (u"Плити", DB.BuiltInCategory.OST_Floors, True),
    (u"Балки", DB.BuiltInCategory.OST_StructuralFraming, True),
    (u"Колони", DB.BuiltInCategory.OST_StructuralColumns, True),
    (u"Фундаменти", DB.BuiltInCategory.OST_StructuralFoundation, False),
)
# the networks of the model that are checked: the only choice here that Clash in Zone makes in its own window
NETWORKS = (
    (u"Труби", (DB.BuiltInCategory.OST_PipeCurves, DB.BuiltInCategory.OST_FlexPipeCurves)),
    (u"Повітропроводи", (DB.BuiltInCategory.OST_DuctCurves, DB.BuiltInCategory.OST_FlexDuctCurves)),
    (u"Лотки й кондуїти", (DB.BuiltInCategory.OST_CableTray, DB.BuiltInCategory.OST_Conduit)),
    (u"Фітинги й арматура", (DB.BuiltInCategory.OST_PipeFitting, DB.BuiltInCategory.OST_PipeAccessory,
                             DB.BuiltInCategory.OST_DuctFitting, DB.BuiltInCategory.OST_DuctAccessory,
                             DB.BuiltInCategory.OST_CableTrayFitting, DB.BuiltInCategory.OST_ConduitFitting)),
)
BASE_LEVEL = (DB.BuiltInParameter.WALL_BASE_CONSTRAINT, DB.BuiltInParameter.FAMILY_BASE_LEVEL_PARAM,
              DB.BuiltInParameter.INSTANCE_REFERENCE_LEVEL_PARAM, DB.BuiltInParameter.SCHEDULE_LEVEL_PARAM,
              DB.BuiltInParameter.LEVEL_PARAM)
KINDS = ((u"missing", u"Бракує отвору"), (u"empty", u"Отвір без мережі"), (u"duplicate", u"Дублікати"),
         (u"small", u"Отвір замалий або зміщений"),
         (u"unfit", u"Не по бетону"), (u"mark", u"Позначка плити"), (u"no_level", u"Без Schedule Level"))
CHOICES_PATH = os.path.join(config.USER_DIR, "check_openings.json")   # last choices of the window, per model


def settings():
    cfg = dict(DEFAULTS)
    cfg.update(config.load().get("openings_check", {}))
    return cfg


def structure_bics(choices):
    return [bic for title, bic, _ in CATEGORIES if title in choices["categories"]]


def load_choices(title):
    if not os.path.isfile(CHOICES_PATH):
        return {}
    with io.open(CHOICES_PATH, encoding="utf-8") as f:
        return json.loads(f.read()).get(title, {})


def save_choices(title, choices):
    everything = {}
    if os.path.isfile(CHOICES_PATH):
        with io.open(CHOICES_PATH, encoding="utf-8") as f:
            everything = json.loads(f.read())
    everything[title] = choices
    if not os.path.isdir(config.USER_DIR):
        os.makedirs(config.USER_DIR)
    with io.open(CHOICES_PATH, "w", encoding="utf-8") as f:
        f.write(u"%s" % json.dumps(everything, ensure_ascii=False, indent=1))


# ---------------------------------------------------------------- geometry

def _xyz(p):
    return (p.X, p.Y, p.Z)


def _clip(p0, p1, lo, hi):
    """True when the segment p0-p1 goes through the box lo-hi (tuples)."""
    t0, t1 = 0.0, 1.0
    for k in range(3):
        d = p1[k] - p0[k]
        if abs(d) < 1e-9:
            if p0[k] < lo[k] or p0[k] > hi[k]:
                return False
            continue
        a, b = (lo[k] - p0[k]) / d, (hi[k] - p0[k]) / d
        t0, t1 = max(t0, min(a, b)), min(t1, max(a, b))
        if t0 > t1:
            return False
    return True


def _volume(size):
    return size[0] * size[1] * size[2]


def schedule_level(doc, element):
    """Name of the Schedule Level of an opening, or None."""
    param = element.get_Parameter(DB.BuiltInParameter.INSTANCE_SCHEDULE_ONLY_LEVEL_PARAM)
    level = doc.GetElement(param.AsElementId()) if param is not None else None
    return level.Name if level is not None else None


class Opening(object):
    """An opening of the model: raw box, axis (0/1/2 = the direction a network passes), size across it."""

    def __init__(self, doc, element, box):
        self.id = gc.id_int(element.Id)
        self.box = box
        self.lo, self.hi = _xyz(box.lo), _xyz(box.hi)
        normal = _xyz(element.GetTransform().BasisZ)   # face based families: Z = normal of the host face
        self.axis = max(range(3), key=lambda k: abs(normal[k]))
        self.slab = self.axis == 2
        self.across = sorted(gc.to_mm(self.hi[k] - self.lo[k]) for k in range(3) if k != self.axis)
        self.family = element.Symbol.FamilyName
        self.type = og._type_name(doc, element)
        self.workset = og._workset(doc, element)
        self.level = schedule_level(doc, element)

    def size_text(self):
        return u"%.0fx%.0f" % tuple(self.across)

    def z(self):
        return (self.lo[2] + self.hi[2]) / 2.0


class Floor(object):
    """The chosen level, and which linked structure belongs to it."""

    def __init__(self, doc, link, name, cfg):
        self.name = name
        levels = Levels(doc).items
        self.z = dict((n, e) for e, n in levels)[name]
        self.link_doc = link.GetLinkDocument()
        self.lift = link.GetTotalTransform().Origin.Z
        self.tall = gc.to_ft(cfg["tall_structure_mm"])
        match = gc.to_ft(cfg["level_match_mm"])
        self.link_levels = []   # (height in the model, id in the link, name of the level of the model or None)
        for level in DB.FilteredElementCollector(self.link_doc).OfClass(DB.Level):
            z = level.ProjectElevation + self.lift
            gap, near = min((abs(e - z), n) for e, n in levels)
            self.link_levels.append((z, gc.id_int(level.Id), near if gap <= match else None))
        self.link_levels.sort()
        self.in_link = any(n == name for _, _, n in self.link_levels)

    def place(self, z):
        """Height over the chosen level in metres: "B01 +3.26"."""
        return u"%s %+.2f" % (self.name, gc.to_mm(z - self.z) / 1000.0)

    def level_of(self, item, point):
        """Schedule Level of a new opening at the point in the linked element item."""
        return self.name

    def has(self, opening):
        return opening.level == self.name

    def _base(self, element):
        """Name of the base level of a linked element, u"" when it has none."""
        for bip in BASE_LEVEL:
            param = element.get_Parameter(bip)
            if param is None or param.StorageType != DB.StorageType.ElementId:
                continue
            value = gc.id_int(param.AsElementId())
            for _, level_id, name in self.link_levels:
                if level_id == value:
                    return name or u"-"
        return u""

    def _by_height(self, bb):
        return not bb or bb.Max.Z - bb.Min.Z > self.tall

    def accepts(self, element):
        """Quick test before the geometry is read: may the element hold places of this level?"""
        base = self._base(element)
        return base == self.name or base == u"" or self._by_height(element.get_BoundingBox(None))

    def holds(self, item, point):
        z = point.Z
        base = self._base(item.element)
        if base and item.box.hi.Z - item.box.lo.Z <= self.tall:
            return base == self.name
        below = [n for e, _, n in self.link_levels if e <= z + gc.to_ft(300)]
        return bool(below) and below[-1] == self.name


BOX = u"__box__"   # the "level" of the choices when the check runs in a section box


def section_box(view):
    """(low, high) corners of the section box of a 3D view in model coordinates (the box around it when it is turned),
    or None."""
    if not isinstance(view, DB.View3D) or not view.IsSectionBoxActive:
        return None
    box = view.GetSectionBox()
    corners = [box.Transform.OfPoint(DB.XYZ(x, y, z)) for x in (box.Min.X, box.Max.X)
               for y in (box.Min.Y, box.Max.Y) for z in (box.Min.Z, box.Max.Z)]
    return gc.Box.of_points(corners)


class BoxZone(Floor):
    """A section box instead of a level: everything in it, of any level."""

    def __init__(self, doc, link, box_mm, cfg, used):
        """used: names of the levels the openings of the model have as Schedule Level; the place of a row and the
        Schedule Level of a new opening are counted from them (a model may hold levels of other buildings too)."""
        Floor.__init__(self, doc, link, Levels(doc).items[0][1], cfg)
        self.box = gc.Box(DB.XYZ(*[gc.to_ft(v) for v in box_mm[0]]), DB.XYZ(*[gc.to_ft(v) for v in box_mm[1]]))
        self.levels = Levels(doc)
        if any(n in used for _, n in self.levels.items):
            self.levels.items = [(e, n) for e, n in self.levels.items if n in used]
        self.name = u"Section box"
        self.in_link = True
        self.to_link = link.GetTotalTransform()

    def place(self, z, name=None):
        name = name or self.levels.at(z)
        return u"%s %+.2f" % (name, gc.to_mm(z - dict((n, e) for e, n in self.levels.items)[name]) / 1000.0)

    def level_of(self, item, point):
        """As the team does it: the base level of the linked wall / slab (a slab is the floor of the level above it),
        else the level at or below the point."""
        base = self._base(item.element)
        if base in dict((n, e) for e, n in self.levels.items) and item.box.hi.Z - item.box.lo.Z <= self.tall:
            return base
        return self.levels.at(point.Z)

    def has(self, opening):
        return self.box.contains(opening.box.center())

    def accepts(self, element):
        bb = element.get_BoundingBox(None)
        if bb is None:
            return False
        box = gc.Box.of_points([self.to_link.OfPoint(p) for p in gc.Box(bb.Min, bb.Max).corners()])
        return all(box.lo[k] <= self.box.hi[k] and box.hi[k] >= self.box.lo[k] for k in range(3))

    def holds(self, item, point):
        return self.box.contains(point)


def model_openings(doc, skip):
    result = []
    for element in DB.FilteredElementCollector(doc).OfClass(DB.FamilyInstance):
        if not og._is_opening_family(element) or element.Category is None:
            continue
        # inspection openings of pipes and the like are fittings, annotation symbols have no model box
        if gc.id_int(element.Category.Id) == int(DB.BuiltInCategory.OST_PipeFitting) or \
                element.Category.CategoryType != DB.CategoryType.Model:
            continue
        bb = element.get_BoundingBox(None)
        if bb is None:
            continue
        opening = Opening(doc, element, gc.Box(bb.Min, bb.Max))
        if skip not in opening.workset.upper():
            result.append(opening)
    return result


def count_openings(doc):
    """{(workset, Schedule Level name or None): number of openings}, for the window."""
    return og._count([{"k": (o.workset, o.level)}
                      for o in model_openings(doc, settings()["skip_workset_marker"].upper())], "k")


# ---------------------------------------------------------------- 1. networks without an opening, small openings

def _names(doc, bics):
    return set(DB.Category.GetCategory(doc, bic).Name for bic in bics)


def _items(doc, link, floor, choices, skip):
    """(networks of the model, structure of the link that may belong to the level, the box around them).
    Collected by Clash in Zone (gc.collect): the same elements are left out, the same solids are compared."""
    source = gc.Source(doc, link)
    names = _names(doc, [bic for title, bic, _ in CATEGORIES if title in choices["categories"]])
    area = None
    for element in DB.FilteredElementCollector(source.doc).WhereElementIsNotElementType().WherePasses(
            og._category_filter([bic for title, bic, _ in CATEGORIES if title in choices["categories"]])):
        bb = element.get_BoundingBox(None)
        if bb is None or not floor.accepts(element):
            continue
        box = gc.Box.of_points([source.transform.OfPoint(p) for p in gc.Box(bb.Min, bb.Max).corners()])
        area = box if area is None else area.union(box)
    if area is None:
        return [], [], None
    area = area.expanded(1.0)
    structure = [i for i in gc.collect(source, area, categories=names) if floor.accepts(i.element)]
    if not structure:
        return [], [], area
    worksets = None
    if doc.IsWorkshared:
        worksets = set(w.Name for w in DB.FilteredWorksetCollector(doc).OfKind(DB.WorksetKind.UserWorkset)
                       if skip not in w.Name.upper())
    networks = gc.collect(gc.Source(doc), area, worksets=worksets,
                          categories=_names(doc, [b for title, bics in NETWORKS if title in choices["networks"]
                                                  for b in bics]), near=[i.box for i in structure])
    return networks, structure, area


def _crossings(doc, link, openings, others, floor, choices, cfg, progress):
    """(missing, small, number of crossings, number of structure elements, ids of the openings a network passes).
    Everything about a crossing comes from Clash in Zone (gc.find_clashes): where it is, its kind (through / touch /
    inside), "the opening is there" (the middle of the crossing is in it) and the «Не колізія» list.
    others: openings on the worksets that were not chosen, only named."""
    networks, structure, area = _items(doc, link, floor, choices, cfg["skip_workset_marker"].upper())
    if not networks:
        return [], [], 0, len(structure), set()
    stats = {}
    found = gc.find_clashes(networks + structure, area, min_depth_mm=float(cfg["min_overlap_mm"]), progress=progress,
                            openings=[o.box for o in openings], stats=stats, analysis=u"structure")
    found, marked = gc.split_ignored(doc, found)
    by_id = dict((gc.id_int(i.element.Id), i) for i in networks)
    concrete_by_id = dict((gc.id_int(i.element.Id), i) for i in structure)
    missing, small, total, held = [], [], 0, set()
    for clash in found + marked + stats.get("opening_passes", []):
        mep, concrete = (clash["a"], clash["b"]) if clash["a"]["link_id"] is None else (clash["b"], clash["a"])
        network, wall = by_id[mep["id"]], concrete_by_id[concrete["id"]]
        box = gc.Box(DB.XYZ(*clash["min"]), DB.XYZ(*clash["max"]))
        mid = box.center()
        if not floor.holds(wall, mid):
            continue
        total += 1
        angle = _angle(network, wall)
        kind = og._kind(network.element)
        diameter, width, height = og._size(network.element, kind) if kind else (None, None, None)
        size = mep["size"]
        if kind:
            size = u"Ø%.0f" % diameter if diameter else u"%.0fx%.0f" % (width, height)
        level = floor.level_of(wall, mid)
        record = {"mep_id": mep["id"], "category": mep["category"], "system": og._system(network.element),
                  "network": mep["network"], "workset": mep["workset"], "kind": clash.get("kind", u"through"),
                  "size": size, "link_id": concrete["link_id"], "schedule_level": level,
                  "level": floor.place(mid.Z, level) if isinstance(floor, BoxZone) else floor.place(mid.Z),
                  "structure": {"category": concrete["category"], "type": concrete["type"], "id": concrete["id"]},
                  "p0": _xyz(box.lo), "p1": _xyz(box.hi)}
        if "kind" in clash:   # find_clashes returned it as a clash: no opening holds it
            record["note"] = _note(record["kind"], concrete["category"], angle)
            if "ignore" in clash:
                record["ignored"] = True   # shown apart, see pieces()
            other = _holding(others, mid)
            if other:
                record["other_id"], record["other_workset"] = other[0].id, other[0].workset
            missing.append(record)
            continue
        around = _holding(openings, mid)
        held.update(o.id for o in around)
        if not around or not kind or angle is None or angle > 5.0:   # clear only on a straight, square crossing
            continue
        bb = network.element.get_BoundingBox(None)
        out = min((_sticks_out(o, mid, bb, diameter, width, height), o.id, o.size_text()) for o in around)
        if out[0] > float(cfg["small_tolerance_mm"]):
            record["out_mm"], record["opening_id"], record["opening_size"] = out
            same = [s for s in small if s["mep_id"] == record["mep_id"] and s["opening_id"] == out[1]]
            if not same:   # a double wall is crossed twice through one opening
                small.append(record)
            elif same[0]["out_mm"] < out[0]:
                same[0].update(record)
    _near_openings(doc, missing, openings, held, float(cfg["near_opening_mm"]))
    return _same_places(missing, float(cfg["same_place_mm"])), small, total, len(structure), held


def _angle(network, wall):
    """Degrees between a straight network and the square direction through a wall or slab; None when unknown."""
    shape, axis = gc._structure_axis(wall)
    direction = gc._mep_direction(network)
    if shape != u"plane" or direction is None:
        return None
    return og._angle_deg(direction, axis.Normalize())


def _holding(openings, point):
    """Openings that hold the point, with the tolerance of Clash in Zone."""
    tolerance = gc.to_ft(gc.OPENING_TOLERANCE_MM)
    return [o for o in openings if o.box.expanded(tolerance).contains(point)]


def _sticks_out(opening, mid, bb, diameter, width, height):
    """How far (mm) the body of a square crossing sticks out of the opening; 0 = it is inside."""
    out = 0.0
    for k in range(3):
        if k == opening.axis:
            continue
        if diameter:
            half = diameter / 2.0
        elif opening.slab:   # vertical duct or tray: its own box shows how it is turned
            half = gc.to_mm(_xyz(bb.Max)[k] - _xyz(bb.Min)[k]) / 2.0
        else:
            half = (height if k == 2 else width) / 2.0
        m = _xyz(mid)[k]
        out = max(out, half - gc.to_mm(m - opening.lo[k]), half - gc.to_mm(opening.hi[k] - m))
    return round(out, 0)


def _distance_mm(opening, point):
    return gc.to_mm(sum(max(opening.lo[k] - point[k], 0.0, point[k] - opening.hi[k]) ** 2 for k in range(3)) ** 0.5)


def _near_openings(doc, records, openings, held, limit):
    """Names the closest opening when it may be this network's opening in a wrong place. An opening that any network
    passes serves that network, so it is never named (user, 2026-12-16). held: openings a crossing was found in."""
    mep_filter = og._category_filter(MEP_CATEGORIES)
    used = dict((value, True) for value in held)   # {opening id: a network passes it}
    for record in records:
        mid = [(record["p0"][k] + record["p1"][k]) / 2.0 for k in range(3)]
        near = sorted((_distance_mm(o, mid), o.id, o) for o in openings)
        for distance, value, opening in near:
            if distance > limit:
                break
            if value not in used:
                used[value] = _passing(doc, opening, mep_filter)[0] == u"axis"
            if not used[value]:
                record["near_id"], record["near_mm"] = value, int(round(distance))
                break


def _one_network(a, b):
    return a["network"] == b["network"] or (a["system"] != u"" and a["system"] == b["system"])


def _same_places(records, limit):
    """Pieces of one system that pass one structure element close to each other (a pipe with elbows in a slab)
    are one place; the other pieces are kept in "more_ids"."""
    def gap(a, b):
        return gc.to_mm(sum(max(a["p0"][k] - b["p1"][k], b["p0"][k] - a["p1"][k], 0.0) ** 2 for k in range(3)) ** 0.5)

    places = []
    for r in records:
        joined = [g for g in places if _one_network(g[0], r) and g[0]["kind"] == r["kind"] and
                  g[0].get("ignored") == r.get("ignored") and
                  g[0]["structure"]["id"] == r["structure"]["id"] and any(gap(r, m) <= limit for m in g)]
        for g in joined:
            places.remove(g)
        places.append([m for g in joined for m in g] + [r])
    result = []
    for g in places:
        g.sort(key=lambda m: m["note"] != u"")   # a plain crossing first: it names the place
        first = dict(g[0], more_ids=sorted(set(m["mep_id"] for m in g[1:]) - set([g[0]["mep_id"]])))
        for m in g:
            if "near_id" in m and m["near_mm"] < first.get("near_mm", 1e9):
                first["near_id"], first["near_mm"] = m["near_id"], m["near_mm"]
            if "other_id" in m and "other_id" not in first:
                first["other_id"], first["other_workset"] = m["other_id"], m["other_workset"]
        ends = [m[p] for m in g for p in ("p0", "p1")]
        first["p0"] = [min(p[k] for p in ends) for k in range(3)]
        first["p1"] = [max(p[k] for p in ends) for k in range(3)]
        result.append(first)
    # through the structure first, what only touches it or runs inside it at the end
    order = (u"through", u"touch", u"inside")
    result.sort(key=lambda m: (order.index(m["kind"]), m["note"] != u"",
                               m["structure"]["category"], m["p0"][2]))
    return result


def _note(kind, category, angle):
    if kind == u"inside":
        return u"не наскрізь: іде всередині бетону"
    if kind == u"touch":
        return u"не наскрізь: лише зачіпає бетон"
    if category == u"Structural Columns":
        return u"крізь колону"
    if angle is not None and angle > 5.0:
        return u"навскіс %.0f°" % angle
    return u""


# ---------------------------------------------------------------- 2. openings without a network

def _passing(doc, opening, mep_filter):
    """("axis" | "edge" | None, id) - how the networks of the model meet the opening."""
    near = DB.BoundingBoxIntersectsFilter(DB.Outline(opening.box.lo, opening.box.hi))
    edge = None
    for element in (DB.FilteredElementCollector(doc).WhereElementIsNotElementType()
                    .WherePasses(mep_filter).WherePasses(near)):
        if og._is_opening_family(element):
            continue
        location = element.Location
        if isinstance(location, DB.LocationCurve) and isinstance(location.Curve, DB.Line):
            p0, p1 = _xyz(location.Curve.GetEndPoint(0)), _xyz(location.Curve.GetEndPoint(1))
            if _clip(p0, p1, opening.lo, opening.hi):
                return u"axis", gc.id_int(element.Id)
            kind = og._kind(element)
            half = gc.to_ft(max(og._size(element, kind)[1:]) / 2.0) if kind else 0.0
            if _clip(p0, p1, [v - half for v in opening.lo], [v + half for v in opening.hi]):
                edge = edge or gc.id_int(element.Id)
            continue
        bb = element.get_BoundingBox(None)   # fittings, accessories, flexible pieces: by the middle of the box
        if opening.box.contains((bb.Min + bb.Max) * 0.5):
            return u"axis", gc.id_int(element.Id)
        edge = edge or gc.id_int(element.Id)
    return (u"edge", edge) if edge else (None, None)


def _empty(doc, openings, held, zone, progress):
    """held: openings a crossing was found in, they are not empty."""
    mep_filter = og._category_filter(MEP_CATEGORIES)
    result = []
    for number, opening in enumerate(openings):
        if progress is not None and number % 10 == 0:
            progress(number, len(openings))
        if opening.id in held:
            continue
        how, value = _passing(doc, opening, mep_filter)
        if how != u"axis":
            note = u"мережа лише зачіпає край: %d" % value if how else u"жодної мережі"
            result.append(dict(_opening_record(opening, zone), note=note, edge_ids=[value] if how else []))
    return result


def _opening_record(opening, zone):
    return {"opening_id": opening.id, "family": opening.family, "type": opening.type, "workset": opening.workset,
            "size": opening.size_text(), "level": zone.place(opening.z()), "in": u"плита" if opening.slab else u"стіна",
            "p0": opening.lo, "p1": opening.hi}


# ---------------------------------------------------------------- 3. duplicates

def _duplicates(openings, chosen, zone, cfg):
    """Pairs with at least one opening of the chosen ones: the other may have another Schedule Level or none."""
    result = []
    ordered = sorted(openings, key=lambda o: o.lo[0])
    for i, a in enumerate(ordered):
        for b in ordered[i + 1:]:
            if b.lo[0] > a.hi[0]:
                break
            common = [min(a.hi[k], b.hi[k]) - max(a.lo[k], b.lo[k]) for k in range(3)]
            if min(common) <= gc.to_ft(5) or a.axis != b.axis or not (a.id in chosen or b.id in chosen):
                continue
            # compared across the passing direction: the depths of two families often differ
            share = 1.0
            for k in range(3):
                if k != a.axis:
                    share *= common[k]
            areas = []
            for o in (a, b):
                area = 1.0
                for k in range(3):
                    if k != o.axis:
                        area *= o.hi[k] - o.lo[k]
                areas.append(area)
            share /= min(areas)
            if share < float(cfg["overlap_share"]):
                continue
            big, less = (a, b) if areas[0] >= areas[1] else (b, a)
            same = share >= float(cfg["duplicate_share"])
            result.append(dict(_opening_record(less, zone), other_id=big.id, other_size=big.size_text(),
                               other_workset=big.workset, other_family=big.family, schedule_levels=[less.level, big.level], share=round(share, 2),
                               note=(u"дублікат" if min(areas) > 0.8 * max(areas) else u"усередині більшого")
                               if same else u"накладаються частково",
                               p0=[min(a.lo[k], b.lo[k]) for k in range(3)],
                               p1=[max(a.hi[k], b.hi[k]) for k in range(3)]))
    return result


# ---------------------------------------------------------------- the check

def build(doc, choices, progress=None):
    """choices: structure_link (instance id), level (name), worksets (names, of the openings), categories (titles of CATEGORIES),
    networks (titles of NETWORKS).
    progress(step text, value, max)."""
    cfg = settings()
    link = doc.GetElement(gc.make_id(choices["structure_link"]))
    if not choices["categories"] or not choices["networks"] or link is None or link.GetLinkDocument() is None:
        raise ValueError(u"Оберіть завантажений лінк конструкцій і хоча б одну категорію конструкцій і мереж.")

    found = model_openings(doc, cfg["skip_workset_marker"].upper())
    zone = BoxZone(doc, link, choices["box"], cfg, set(o.level for o in found)) if choices["level"] == BOX else \
        Floor(doc, link, choices["level"], cfg)

    def step(text):
        return (lambda i, n: progress(text, i, n)) if progress is not None else None

    everything = [o for o in found if o.workset in choices["worksets"]]
    other_openings = [o for o in found if o.workset not in choices["worksets"]]
    # an opening is checked when its structure category is chosen: slab openings with slabs, the others with the rest
    slabs = any(t in choices["categories"] for t in (u"Плити", u"Фундаменти"))
    others = any(t in choices["categories"] for t in (u"Стіни", u"Балки", u"Колони"))
    wanted = [o for o in everything if (slabs if o.slab else others)]
    openings = [o for o in wanted if zone.has(o)]
    no_level = [_opening_record(o, zone) for o in sorted(wanted, key=lambda o: o.z())
                if o.level is None and (choices["level"] != BOX or zone.has(o))]

    missing, small, total, elements, held = _crossings(doc, link, everything, other_openings, zone, choices, cfg,
                                                       step(u"Мережі"))
    empty = _empty(doc, openings, held, zone, step(u"Отвори"))
    duplicate = _duplicates(wanted, set(o.id for o in openings), zone, cfg)
    unfit = openings_align.find(doc, link, openings, structure_bics(choices), lambda o: _opening_record(o, zone), cfg,
                                step(u"Глибина отворів"))
    marks = []
    for opening in openings:
        mark = op.floor_mark(doc.GetElement(gc.make_id(opening.id)))
        if mark is not None and bool(mark[0].AsInteger()) != mark[1]:
            marks.append(dict(_opening_record(opening, zone), name=mark[0].Definition.Name, must=mark[1]))
    return {"model": doc.Title, "created": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "choices": choices,
            "structure": link.GetLinkDocument().Title, "settings": cfg,
            "openings": len(openings), "openings_by_workset": og._count([{"w": o.workset} for o in openings], "w"),
            "level_in_link": zone.in_link, "crossings": total, "structure_elements": elements,
            "missing": missing, "empty": empty, "duplicate": duplicate, "small": small, "unfit": unfit, "mark": marks,
            "no_level": no_level}


def _folder(title):
    return os.path.join(CASES_DIR, gc_safe(title), "openings-check")


def last_report(title):
    """Path of the newest report of the model, or None."""
    folder = _folder(title)
    names = sorted(n for n in os.listdir(folder) if n.endswith(".json")) if os.path.isdir(folder) else []
    return os.path.join(folder, names[-1]) if names else None


def load_report(path):
    with io.open(path, "r", encoding="utf-8") as f:
        return json.loads(f.read())


def save(data, path=None):
    """path: the report to write again (openings were placed from its list); without it, a new report."""
    if path is None:
        folder = _folder(data["model"])
        if not os.path.isdir(folder):
            os.makedirs(folder)
        path = os.path.join(folder, datetime.now().strftime("%Y-%m-%d %H-%M") + ".json")
    with io.open(path, "w", encoding="utf-8") as f:
        f.write(u"%s" % json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True))
    return path


# ---------------------------------------------------------------- rows of the window

def row_text(kind, r):
    if kind == u"missing":
        text = u"%s  %s %s  →  %s %s" % (r["level"], r["category"], r["size"], r["structure"]["category"],
                                         r["structure"]["type"])
        if r["note"]:
            text += u"  (%s)" % r["note"]
        if r.get("other_id"):
            text += u"  — тут є отвір [%d] на воркcеті %s" % (r["other_id"], r["other_workset"])
        elif r.get("near_id"):
            text += u"  — поруч отвір [%d], за %d мм" % (r["near_id"], r["near_mm"])
        return text + u"   [%s]" % u", ".join(u"%d" % v for v in [r["mep_id"]] + r["more_ids"])
    if kind == u"empty":
        return u"%s  %s %s  %s, %s  —  %s   [%d]" % (r["level"], r["in"], r["size"], r["type"], r["workset"],
                                                    r["note"], r["opening_id"])
    if kind == u"unfit":
        return u"%s  %s %s  %s, %s  —  %s%s   [%d]" % (r["level"], r["in"], r["size"], r["type"], r["workset"], r["note"],
                                                      u"  (перегляньте)" if r["doubtful"] else u"", r["opening_id"])
    if kind == u"mark":
        return u"%s  %s %s  %s, %s  —  %s   [%d]" % (
            r["level"], r["in"], r["size"], r["type"], r["workset"],
            u"позначки плити немає, а має бути" if r["must"] else u"зайва позначка плити", r["opening_id"])
    if kind == u"no_level":
        return u"%s  %s %s  %s, %s   [%d]" % (r["level"], r["in"], r["size"], r["type"], r["workset"], r["opening_id"])
    if kind == u"duplicate":
        a, b = [v or u"немає" for v in r["schedule_levels"]]
        other = u"" if a == b else u"   (різний Schedule Level: %s / %s)" % (a, b)
        return u"%s  %s  %s (%s) [%d]  ↔  %s (%s) [%d]%s" % (
            r["level"], r["note"], r["size"], r["workset"], r["opening_id"], r["other_size"], r["other_workset"],
            r["other_id"], other)
    return u"%s  %s %s  в отворі %s, виступає на %.0f мм   [%d] в [%d]" % (
        r["level"], r["category"], r["size"], r["opening_size"], r["out_mm"], r["mep_id"], r["opening_id"])


def pieces(doc, r):
    """A row of "missing" as clashes of Clash in Zone, one per piece of the network: for its 'not a clash' list."""
    concrete = {"source": u"лінк", "link_id": r["link_id"], "id": r["structure"]["id"], "network": None, "size": u"",
                "category": r["structure"]["category"], "type": r["structure"]["type"], "workset": u"", "system": u""}
    result = []
    for value in [r["mep_id"]] + r["more_ids"]:
        element = doc.GetElement(gc.make_id(value))
        category = element.Category.Name if element is not None and element.Category is not None else r["category"]
        network = {"source": u"Модель", "link_id": None, "id": value, "network": r["network"], "category": category,
                   "size": r["size"] if value == r["mep_id"] else u"", "type": u"", "workset": r["workset"],
                   "system": r["system"]}
        result.append({"a": network, "b": concrete, "kind": r["kind"], "min": r["p0"], "max": r["p1"]})
    return result


def dismissed(doc, rows):
    """[True / False] per row of "missing": marked «Отвір не потрібен» / «Не колізія», now and not when checked."""
    keys = gc.ignored_keys(doc)
    return [all(gc.clash_key(c) in keys for c in pieces(doc, r)) for r in rows]


def entry(r):
    """The place as a clash of the navigator (gc.show_clash)."""
    ids = [r[k] for k in ("opening_id", "other_id", "mep_id", "near_id") if r.get(k)]
    ids += list(r.get("edge_ids", [])) + list(r.get("more_ids", []))
    lo = [min(r["p0"][k], r["p1"][k]) for k in range(3)]
    hi = [max(r["p0"][k], r["p1"][k]) for k in range(3)]
    side = {"source": u"host", "link_id": None, "id": ids[0], "category": u"", "type": u"", "size": u"",
            "workset": u"", "system": u"", "network": None}
    return {"a": side, "b": dict(side), "min": lo, "max": hi, "highlight": ids}
