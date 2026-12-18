# -*- coding: utf-8 -*-
"""Zones of Check Zone Rules: where the corridor is, which rooms are off it, what is something else.

Where the zones come from (the first that gives any):
  1. rooms of the architectural link (boundary, name, number, level);
  2. ceilings of the link, one zone per ceiling;
  3. scope boxes selected before the click;
  4. the whole checked place as one zone.
The kind of a zone:
  - corridor: its name has a word of corridor_names (Hebrew "מסדרון" too), or by the networks: at least
    corridor_min_mains long runs along its long walls and it is narrow (width <= corridor_max_width_mm);
  - room: next to a corridor (plan gap <= adjacent_mm, a wall between them); the networks enter it from the corridor;
  - other: everything else.
The user may change the kind in the list; that choice is kept in cases/<model>/zones.json and wins next time.
Ceilings of the link are also read for the rule Z1 (services above the ceiling): the top faces of every ceiling.
"""
import io
import json
import os
from datetime import datetime

from pyrevit import DB

from coordination.clash import core as gc
from coordination.inventory import CASES_DIR, gc_safe
from coordination.zone import geometry as g

CORRIDOR, ROOM, OTHER = u"corridor", u"room", u"other"
KINDS = (CORRIDOR, ROOM, OTHER)
KIND_TITLES = {CORRIDOR: u"Коридор", ROOM: u"Кімната від коридору", OTHER: u"Інше"}
SOURCE_TITLES = {u"room": u"кімната", u"ceiling": u"стеля", u"scope": u"scope box", u"area": u"місце перевірки"}


class Zone(object):
    """polygon: plan outline in model coordinates (feet); z_lo..z_hi: the height it covers (floor to next level)."""

    def __init__(self, key, source, name, number, level, polygon, z_lo, z_hi, element_id=None):
        self.key = key
        self.source = source
        self.name = name or u""
        self.number = number or u""
        self.level = level or u""
        self.polygon = g.simplify(polygon)
        self.z_lo = z_lo
        self.z_hi = z_hi
        self.element_id = element_id
        self.kind = OTHER
        self.auto = OTHER
        self.reason = u""
        self.overridden = False
        self.mains = []        # runs.Run, filled for corridors
        self.long_runs = 0     # long runs along the walls, for the kind by networks

    def holds(self, p):
        return self.z_lo <= p[2] <= self.z_hi and g.contains(self.polygon, p)

    def title(self):
        text = u" ".join(t for t in (self.number, self.name) if t) or SOURCE_TITLES.get(self.source, u"")
        return u"%s (%s)" % (text, self.level) if self.level else text

    def box(self):
        xs, ys = [p[0] for p in self.polygon], [p[1] for p in self.polygon]
        return [min(xs), min(ys), self.z_lo], [max(xs), max(ys), self.z_hi]

    def as_json(self):
        lo, hi = self.box()
        return {"key": self.key, "source": self.source, "name": self.name, "number": self.number, "level": self.level,
                "title": self.title(), "kind": self.kind, "auto": self.auto, "reason": self.reason,
                "overridden": self.overridden, "element_id": self.element_id, "lo": lo, "hi": hi,
                "width_mm": round(gc.to_mm(g.width(self.polygon))), "area_m2": round(
                    g.area(self.polygon) * 0.09290304, 1), "mains": [run.number for run in self.mains]}


class Ceiling(object):
    """The top face of a linked ceiling: plan outline and height (feet)."""

    def __init__(self, element_id, name, polygon, z):
        self.id = element_id
        self.name = name
        self.polygon = polygon
        self.z = z


def _loop(curves, transform=None):
    points = []
    for curve in curves:
        for p in list(curve.Tessellate())[:-1]:
            q = transform.OfPoint(p) if transform is not None else p
            points.append((q.X, q.Y))
    return points


def _type_name(doc, element):
    element_type = doc.GetElement(element.GetTypeId())
    param = element_type.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM) if element_type is not None else None
    return (param.AsString() if param is not None else u"") or u""


def _text(element, bip):
    param = element.get_Parameter(bip)
    return (param.AsString() if param is not None else u"") or u""


def _overlaps(lo, hi, area, least_mm, polygon=None, share=0.0):
    """True when the zone is enough in the area (user, 2026-12-18):
    - in height: at least least_mm of it (or half the height of the area), so a section box that starts a few cm
      under the floor does not bring in the rooms of the floor below;
    - in plan: at least share of the area of its outline (polygon), so a room the box only touches is left out."""
    if hi[0] < area.lo.X or lo[0] > area.hi.X or hi[1] < area.lo.Y or lo[1] > area.hi.Y:
        return False
    common = min(hi[2], area.hi.Z) - max(lo[2], area.lo.Z)
    if common < min(gc.to_ft(least_mm), (area.hi.Z - area.lo.Z) / 2.0):
        return False
    return polygon is None or g.share_inside(polygon, (area.lo.X, area.lo.Y), (area.hi.X, area.hi.Y)) >= share


def rooms(link, area, cfg):
    """Zones of the placed rooms of the link that reach into the area (gc.Box)."""
    link_doc = link.GetLinkDocument()
    transform = link.GetTotalTransform()
    lift = transform.Origin.Z
    heights = sorted(level.ProjectElevation for level in DB.FilteredElementCollector(link_doc).OfClass(DB.Level))
    options = DB.SpatialElementBoundaryOptions()
    result = []
    for room in DB.FilteredElementCollector(link_doc).OfCategory(DB.BuiltInCategory.OST_Rooms) \
            .WhereElementIsNotElementType():
        if room.Area <= 0:   # not placed or not enclosed
            continue
        bb = room.get_BoundingBox(None)
        loops = room.GetBoundarySegments(options)
        if bb is None or loops is None:
            continue
        polygons = [_loop([s.GetCurve() for s in loop], transform) for loop in loops]
        polygons = [p for p in polygons if len(p) >= 3]
        if not polygons:
            continue
        polygon = max(polygons, key=g.area)   # the outline, without the holes (columns, shafts)
        floor = room.Level.ProjectElevation if room.Level is not None else bb.Min.Z
        above = [z for z in heights if z > floor + gc.to_ft(cfg["next_level_min_mm"])]
        top = max(min(above) if above else floor + gc.to_ft(cfg["storey_mm"]), bb.Max.Z)
        zone = Zone(u"room:" + room.UniqueId, u"room", _text(room, DB.BuiltInParameter.ROOM_NAME),
                    _text(room, DB.BuiltInParameter.ROOM_NUMBER), room.Level.Name if room.Level is not None else u"",
                    polygon, floor + lift, top + lift, gc.id_int(room.Id))
        lo, hi = zone.box()
        # a corridor (by name) is kept even when the box holds only a piece of it: it is what is checked
        corridor = any(w.lower() in zone.name.lower() for w in cfg["corridor_names"] if w)
        if _overlaps(lo, hi, area, cfg["zone_min_height_mm"], zone.polygon,
                     0.0 if corridor else cfg["zone_min_plan_share"]):
            result.append(zone)
    return result


def ceilings(link, area, cfg):
    """Top faces of the ceilings of the link in the area, a bit lower than it (the ceiling is under the networks)."""
    link_doc = link.GetLinkDocument()
    transform = link.GetTotalTransform()
    deeper = gc.Box(area.lo - DB.XYZ(0, 0, gc.to_ft(cfg["ceiling_search_mm"])), area.hi)
    result = []
    for element in DB.FilteredElementCollector(link_doc).OfCategory(DB.BuiltInCategory.OST_Ceilings) \
            .WhereElementIsNotElementType().WherePasses(DB.BoundingBoxIntersectsFilter(deeper.to_outline(transform))):
        name = _type_name(link_doc, element)
        for solid in gc.element_solids(element, transform):
            for face in solid.Faces:
                if not isinstance(face, DB.PlanarFace) or face.FaceNormal.Z < 0.9:
                    continue
                polygons = [_loop(list(loop)) for loop in face.GetEdgesAsCurveLoops()]
                polygons = [p for p in polygons if len(p) >= 3]
                if polygons:
                    result.append(Ceiling(gc.id_int(element.Id), name, max(polygons, key=g.area), face.Origin.Z))
    return result


def ceiling_below(found, p, top, lowest):
    """The highest ceiling under the plan point p with its top between lowest and top (feet), or None.
    top is the centre of the element, so a pipe that sinks into the ceiling still finds it."""
    best = None
    for ceiling in found:
        if lowest <= ceiling.z <= top and g.contains(ceiling.polygon, p) and (best is None or ceiling.z > best.z):
            best = ceiling
    return best


def ceiling_zones(found, area, cfg):
    """Fallback without rooms: one zone per ceiling face big enough."""
    least = cfg["min_zone_area_m2"] / 0.09290304
    result = []
    for number, ceiling in enumerate(found):
        if g.area(ceiling.polygon) < least:
            continue
        result.append(Zone(u"ceiling:%d:%d" % (ceiling.id, number), u"ceiling", ceiling.name, u"", u"",
                           ceiling.polygon, ceiling.z, max(area.hi.Z, ceiling.z + gc.to_ft(cfg["storey_mm"])),
                           ceiling.id))
    return result


def scope_zones(doc, ids):
    """Fallback: the selected scope boxes, each one a zone (its box in plan)."""
    result = []
    for value in ids:
        element = doc.GetElement(gc.make_id(value))
        if element is None or element.Category is None or \
                gc.id_int(element.Category.Id) != int(DB.BuiltInCategory.OST_VolumeOfInterest):
            continue
        bb = element.get_BoundingBox(None)
        if bb is None:
            continue
        polygon = [(bb.Min.X, bb.Min.Y), (bb.Max.X, bb.Min.Y), (bb.Max.X, bb.Max.Y), (bb.Min.X, bb.Max.Y)]
        result.append(Zone(u"scope:" + element.UniqueId, u"scope", element.Name, u"", u"", polygon, bb.Min.Z, bb.Max.Z,
                           value))
    return result


def area_zone(area):
    polygon = [(area.lo.X, area.lo.Y), (area.hi.X, area.lo.Y), (area.hi.X, area.hi.Y), (area.lo.X, area.hi.Y)]
    return Zone(u"area", u"area", u"", u"", u"", polygon, area.lo.Z, area.hi.Z)


def classify(zones, long_runs, overrides, cfg):
    """Sets kind, auto (what the tool thinks) and reason of every zone.
    long_runs(zone) -> [(run, length inside)]: long runs along the walls of the zone (runs.long_runs)."""
    words = [w.lower() for w in cfg["corridor_names"] if w]
    narrow = gc.to_ft(cfg["corridor_max_width_mm"])
    for zone in zones:
        found = long_runs(zone)
        zone.long_runs = len(found)
        hit = [w for w in words if w in zone.name.lower()]
        if hit:
            zone.auto, zone.reason = CORRIDOR, u"за назвою («%s»)" % hit[0]
        elif len(found) >= cfg["corridor_min_mains"] and g.width(zone.polygon) <= narrow:
            zone.auto, zone.reason = CORRIDOR, u"за мережами: довгих паралельних ліній %d, ширина %d мм" % (
                len(found), gc.to_mm(g.width(zone.polygon)))
        zone.kind = overrides.get(zone.key, zone.auto)
    corridors = [z for z in zones if z.kind == CORRIDOR]
    near = gc.to_ft(cfg["adjacent_mm"])
    for zone in zones:
        if zone.auto != CORRIDOR:
            close = [c for c in corridors if c is not zone and c.z_lo < zone.z_hi and zone.z_lo < c.z_hi
                     and g.polygon_gap(zone.polygon, c.polygon) <= near]
            if close:
                zone.auto, zone.reason = ROOM, u"поруч з коридором %s" % close[0].title()
            else:
                zone.reason = u"не коридор і не поруч з коридором"
        zone.kind = overrides.get(zone.key, zone.auto)
        zone.overridden = zone.key in overrides and overrides[zone.key] != zone.auto


def zone_of(zones, p, skip=None):
    """The zone that holds the point, the smallest one when they overlap; None outside all."""
    inside = [z for z in zones if z is not skip and z.holds(p)]
    return min(inside, key=lambda z: g.area(z.polygon)) if inside else None


# ---------------------------------------------------------------- the user's choices of the kind

def overrides_path(title):
    return os.path.join(CASES_DIR, gc_safe(title), "zones.json")


def load_overrides(title):
    """{zone key: kind} set by the user."""
    path = overrides_path(title)
    if not os.path.isfile(path):
        return {}
    with io.open(path, encoding="utf-8") as f:
        return dict((k, v["kind"]) for k, v in json.loads(f.read()).get("zones", {}).items())


def save_override(title, zone, kind):
    """zone: as_json of the zone; kind None: back to what the tool finds itself."""
    path = overrides_path(title)
    everything = {"zones": {}}
    if os.path.isfile(path):
        with io.open(path, encoding="utf-8") as f:
            everything = json.loads(f.read())
    if kind is None:
        everything["zones"].pop(zone["key"], None)
    else:
        everything["zones"][zone["key"]] = {"kind": kind, "title": zone["title"], "auto": zone["auto"],
                                            "set": datetime.now().strftime("%Y-%m-%d %H:%M")}
    if not os.path.isdir(os.path.dirname(path)):
        os.makedirs(os.path.dirname(path))
    with io.open(path, "w", encoding="utf-8") as f:
        f.write(u"%s" % json.dumps(everything, ensure_ascii=False, indent=1, sort_keys=True))
