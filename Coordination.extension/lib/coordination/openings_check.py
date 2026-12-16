# -*- coding: utf-8 -*-
"""Check Openings (Openings panel): read-only check of the openings of the model against a structural link.

The user picks the link, the level and the structure categories, so it works in any project.
Lists:
  - missing   : a network of the model passes the structure and no opening holds it;
  - empty     : no network passes the opening, neither of the model nor of the chosen links;
  - duplicate : two openings in the same place (one covers most of the other);
  - small     : the axis of the network is in the opening, but its body (with insulation) sticks out.
  - no_level  : openings of the whole model without a Schedule Level, they belong to no floor.
What belongs to the level (user, 2026-12-16: by Schedule Level, not by heights, because floors step and some are
double height):
  - an opening: its Schedule Level;
  - a place without an opening has no Schedule Level, so the base level of the linked wall / slab / beam / column
    it is in, matched with the level of the model at the same height. An element taller than tall_structure_mm
    stands through several floors: there the level is the highest one at or below the place.
Openings and networks on worksets with "DC" in the name are left out (networks there still count as passing).
"""
import io
import json
import os
from datetime import datetime

from pyrevit import DB

from coordination import config
from coordination import openings_gap as og
from coordination.clash import core as gc
from coordination.inventory import CASES_DIR, MEP_CATEGORIES, Levels, gc_safe

DEFAULTS = {
    "level_match_mm": 300.0,         # a level of the link is the level of the model this close in height
    "tall_structure_mm": 9000.0,     # taller than this: the element stands through several floors
    "cover_tolerance_mm": 30.0,      # the network axis may be this far outside the opening
    "duplicate_share": 0.8,          # part of the smaller opening covered by the other one: a duplicate
    "overlap_share": 0.1,            # less than duplicate_share but more than this: openings overlap
    "small_tolerance_mm": 5.0,       # the network may stick out of the opening this much
    "near_opening_mm": 500.0,        # no opening on the network, but one this close: probably shifted
    "same_place_mm": 300.0,          # pieces of one system this close in one structure element: one place
    "skip_workset_marker": u"DC",
}
CATEGORIES = (
    (u"Стіни", DB.BuiltInCategory.OST_Walls, True),
    (u"Плити", DB.BuiltInCategory.OST_Floors, True),
    (u"Балки", DB.BuiltInCategory.OST_StructuralFraming, True),
    (u"Колони", DB.BuiltInCategory.OST_StructuralColumns, True),
    (u"Фундаменти", DB.BuiltInCategory.OST_StructuralFoundation, False),
)
SLABS = (u"Floors", u"Structural Foundations")
BASE_LEVEL = (DB.BuiltInParameter.WALL_BASE_CONSTRAINT, DB.BuiltInParameter.FAMILY_BASE_LEVEL_PARAM,
              DB.BuiltInParameter.INSTANCE_REFERENCE_LEVEL_PARAM, DB.BuiltInParameter.SCHEDULE_LEVEL_PARAM,
              DB.BuiltInParameter.LEVEL_PARAM)
KINDS = ((u"missing", u"Бракує отвору"), (u"empty", u"Отвір без мережі"), (u"duplicate", u"Дублікати"),
         (u"small", u"Отвір замалий або зміщений"), (u"no_level", u"Без Schedule Level"))
CHOICES_PATH = os.path.join(config.USER_DIR, "check_openings.json")   # last choices of the window, per model


def settings():
    cfg = dict(DEFAULTS)
    cfg.update(config.load().get("openings_check", {}))
    return cfg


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


def has_networks(link):
    """True when the linked model holds pipes, ducts or trays (ticked in the window the first time)."""
    return (DB.FilteredElementCollector(link.GetLinkDocument()).WhereElementIsNotElementType()
            .WherePasses(og._category_filter(og.CURVE_BICS)).FirstElementId() != DB.ElementId.InvalidElementId)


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

    def holds(self, item, z):
        base = self._base(item["element"])
        if base and item["box"].hi.Z - item["box"].lo.Z <= self.tall:
            return base == self.name
        below = [n for e, _, n in self.link_levels if e <= z + gc.to_ft(300)]
        return bool(below) and below[-1] == self.name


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


def count_by_level(doc):
    """{Schedule Level name or None: number of openings}, for the window."""
    return og._count([{"l": o.level} for o in model_openings(doc, settings()["skip_workset_marker"].upper())], "l")


# ---------------------------------------------------------------- 1. networks without an opening, small openings

def _crossings(doc, structures, openings, zone, cfg, progress):
    skip = cfg["skip_workset_marker"].upper()
    index = og.OpeningIndex([{"box": o.box.expanded(gc.to_ft(cfg["cover_tolerance_mm"])), "raw": o.box, "opening": o,
                              "source": u"host", "id": o.id} for o in openings])
    missing, small, total = [], [], 0
    items = [item for s in structures for item in s.items]
    if not items:
        return missing, small, total
    z_min, z_max = min(i["box"].lo.Z for i in items), max(i["box"].hi.Z for i in items)
    curves = list(DB.FilteredElementCollector(doc).WhereElementIsNotElementType()
                  .WherePasses(og._category_filter(og.CURVE_BICS)))
    for number, element in enumerate(curves):
        if progress is not None and number % 200 == 0:
            progress(number, len(curves))
        kind = og._kind(element)
        location = element.Location
        if kind is None or not isinstance(location, DB.LocationCurve) or not isinstance(location.Curve, DB.Line):
            continue
        bb = element.get_BoundingBox(None)
        if bb is None or bb.Min.Z > z_max or bb.Max.Z < z_min:
            continue
        if skip in og._workset(doc, element).upper():
            continue
        line = location.Curve
        box = gc.Box(bb.Min, bb.Max)
        diameter, width, height = og._size(element, kind)
        for structure in structures:
            for item in structure.near(box):
                pieces = []
                for solid in item["solids"]:
                    try:
                        hits = solid.IntersectWithCurve(line, DB.SolidCurveIntersectionOptions())
                    except Exception:
                        continue
                    for k in range(hits.SegmentCount):
                        segment = hits.GetCurveSegment(k)
                        pieces.append((segment.GetEndPoint(0), segment.GetEndPoint(1)))
                for p0, p1 in pieces:
                    mid = (p0 + p1) * 0.5
                    if not zone.holds(item, mid.Z):
                        continue
                    total += 1
                    length = p0.DistanceTo(p1)
                    normal = structure.normal(item, line.Direction)
                    angle = og._angle_deg(line.Direction, normal) if normal is not None else None
                    thick = gc.to_ft(item["thickness_mm"] or 0)
                    around = [e for e in index.around(mid, 3.0) if any(e["box"].contains(p) for p in (mid, p0, p1))]
                    record = {"mep_id": gc.id_int(element.Id), "category": element.Category.Name,
                              "system": og._system(element), "workset": og._workset(doc, element),
                              "size": u"Ø%.0f" % diameter if diameter else u"%.0fx%.0f" % (width, height),
                              "structure": {"category": item["category"], "type": item["type"], "id": item["id"]},
                              "link_id": gc.id_int(structure.link.Id), "level": zone.place(mid.Z),
                              "p0": _xyz(p0), "p1": _xyz(p1)}
                    if not around:
                        record["note"] = _note(item, length, thick, angle)
                        _near_opening(record, openings, _xyz(mid), float(cfg["near_opening_mm"]))
                        missing.append(record)
                    elif angle is None or angle <= 5.0:   # the size across is only clear on a square crossing
                        out = min((_sticks_out(e["opening"], mid, bb, diameter, width, height), e["opening"].id,
                                   e["opening"].size_text()) for e in around)
                        if out[0] > float(cfg["small_tolerance_mm"]):
                            record["out_mm"], record["opening_id"], record["opening_size"] = out
                            same = [s for s in small if s["mep_id"] == record["mep_id"] and s["opening_id"] == out[1]]
                            if not same:   # a double wall is crossed twice through one opening
                                small.append(record)
                            elif same[0]["out_mm"] < out[0]:
                                same[0].update(record)
    return _same_places(missing, float(cfg["same_place_mm"])), small, total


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


def _near_opening(record, openings, point, limit):
    """The closest opening, when it is near enough to be this network's opening in a wrong place."""
    if not openings:
        return
    distance, value = min((_distance_mm(o, point), o.id) for o in openings)
    if distance <= limit:
        record["near_id"], record["near_mm"] = value, int(round(distance))


def _same_places(records, limit):
    """Pieces of one system that pass one structure element close to each other (a pipe with elbows in a slab)
    are one place; the other pieces are kept in "more_ids"."""
    def gap(a, b):
        return min(gc.to_mm(sum((a[p][k] - b[q][k]) ** 2 for k in range(3)) ** 0.5)
                   for p in ("p0", "p1") for q in ("p0", "p1"))

    places = []
    for r in records:
        joined = [g for g in places if g[0]["system"] and g[0]["system"] == r["system"] and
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
        ends = [m[p] for m in g for p in ("p0", "p1")]
        first["p0"] = [min(p[k] for p in ends) for k in range(3)]
        first["p1"] = [max(p[k] for p in ends) for k in range(3)]
        result.append(first)
    result.sort(key=lambda m: (m["note"] != u"", m["structure"]["category"], m["p0"][2]))
    return result


def _note(item, length, thick, angle):
    if item["category"] == u"Structural Columns":
        return u"крізь колону"
    if length < gc.to_ft(30):
        return u"лише зачіпає край"
    if item["category"] in (u"Walls", u"Floors") and thick > 0 and length > 3 * thick + 1.0:
        return u"іде вздовж конструкції"
    if angle is not None and angle > 5.0:
        return u"навскіс %.0f°" % angle
    return u""


# ---------------------------------------------------------------- 2. openings without a network

def _passing(source, opening, mep_filter):
    """("axis" | "edge" | None, id, text) - how the networks of the source meet the opening."""
    back = source.transform.Inverse if source.transform is not None else None
    corners = opening.box.corners()
    local = gc.Box.of_points([back.OfPoint(p) for p in corners]) if back is not None else opening.box
    near = DB.BoundingBoxIntersectsFilter(DB.Outline(local.lo, local.hi))
    edge = None
    for element in (DB.FilteredElementCollector(source.doc).WhereElementIsNotElementType()
                    .WherePasses(mep_filter).WherePasses(near)):
        if og._is_opening_family(element):
            continue
        location = element.Location
        if isinstance(location, DB.LocationCurve) and isinstance(location.Curve, DB.Line):
            ends = [location.Curve.GetEndPoint(0), location.Curve.GetEndPoint(1)]
            if source.transform is not None:
                ends = [source.transform.OfPoint(p) for p in ends]
            if _clip(_xyz(ends[0]), _xyz(ends[1]), opening.lo, opening.hi):
                return u"axis", gc.id_int(element.Id)
            kind = og._kind(element)
            half = gc.to_ft(max(og._size(element, kind)[1:]) / 2.0) if kind else 0.0
            if _clip(_xyz(ends[0]), _xyz(ends[1]), [v - half for v in opening.lo], [v + half for v in opening.hi]):
                edge = edge or gc.id_int(element.Id)
            continue
        bb = element.get_BoundingBox(None)   # fittings, accessories, flexible pieces: by the middle of the box
        center = (bb.Min + bb.Max) * 0.5
        if source.transform is not None:
            center = source.transform.OfPoint(center)
        if opening.box.contains(center):
            return u"axis", gc.id_int(element.Id)
        edge = edge or gc.id_int(element.Id)
    return (u"edge", edge) if edge else (None, None)


def _empty(doc, openings, sources, zone, progress):
    mep_filter = og._category_filter(MEP_CATEGORIES)
    result, by_link = [], 0
    for number, opening in enumerate(openings):
        if progress is not None and number % 10 == 0:
            progress(number, len(openings))
        edges = []
        for source in sources:
            how, value = _passing(source, opening, mep_filter)
            if how == u"axis":
                by_link += 1 if source.link is not None else 0
                break
            if how == u"edge":
                edges.append((source, value))
        else:
            note = u"жодної мережі"
            if edges:
                source, value = edges[0]
                note = u"мережа лише зачіпає край: %s %d" % (source.name, value)
            result.append(dict(_opening_record(opening, zone), note=note,
                               edge_ids=[v for s, v in edges if s.link is None]))
    return result, by_link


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
    """choices: structure_link (instance id), level (name), categories (titles of CATEGORIES),
    network_links (instance ids). progress(step text, value, max)."""
    cfg = settings()
    bics = [bic for title, bic, _ in CATEGORIES if title in choices["categories"]]
    link = doc.GetElement(gc.make_id(choices["structure_link"]))
    if not bics or link is None or link.GetLinkDocument() is None:
        raise ValueError(u"Оберіть завантажений лінк конструкцій і хоча б одну категорію.")

    zone = Floor(doc, link, choices["level"], cfg)

    def step(text):
        return (lambda i, n: progress(text, i, n)) if progress is not None else None

    structures = [og.Structure(link, 1e9, bics, zone.accepts)]
    everything = model_openings(doc, cfg["skip_workset_marker"].upper())
    # an opening is checked when its structure category is chosen: slab openings with slabs, the others with the rest
    slabs = any(t in choices["categories"] for t in (u"Плити", u"Фундаменти"))
    others = any(t in choices["categories"] for t in (u"Стіни", u"Балки", u"Колони"))
    wanted = [o for o in everything if (slabs if o.slab else others)]
    openings = [o for o in wanted if o.level == zone.name]
    no_level = [_opening_record(o, zone) for o in sorted(wanted, key=lambda o: o.z()) if o.level is None]

    missing, small, total = _crossings(doc, structures, everything, zone, cfg, step(u"Мережі"))
    sources = [gc.Source(doc)] + [gc.Source(doc, l) for l in gc.loaded_links(doc)
                                  if gc.id_int(l.Id) in choices["network_links"]]
    empty, by_link = _empty(doc, openings, sources, zone, step(u"Отвори"))
    duplicate = _duplicates(wanted, set(o.id for o in openings), zone, cfg)
    not_loaded = [l.Name.split(u" : ")[0] for l in DB.FilteredElementCollector(doc).OfClass(DB.RevitLinkInstance)
                  if l.GetLinkDocument() is None]
    return {"model": doc.Title, "links_not_loaded": sorted(set(not_loaded)), "created": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "choices": choices,
            "structure": link.GetLinkDocument().Title, "networks": [s.name for s in sources], "settings": cfg,
            "openings": len(openings), "openings_by_workset": og._count([{"w": o.workset} for o in openings], "w"),
            "level_in_link": zone.in_link, "crossings": total, "structure_elements": len(structures[0].items),
            "only_link_network": by_link,
            "missing": missing, "empty": empty, "duplicate": duplicate, "small": small, "no_level": no_level}


def save(data):
    folder = os.path.join(CASES_DIR, gc_safe(data["model"]), "openings-check")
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
        if r.get("near_id"):
            text += u"  — поруч отвір [%d], за %d мм" % (r["near_id"], r["near_mm"])
        return text + u"   [%s]" % u", ".join(u"%d" % v for v in [r["mep_id"]] + r["more_ids"])
    if kind == u"empty":
        return u"%s  %s %s  %s, %s  —  %s   [%d]" % (r["level"], r["in"], r["size"], r["type"], r["workset"],
                                                    r["note"], r["opening_id"])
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


def entry(r):
    """The place as a clash of the navigator (gc.show_clash)."""
    ids = [r[k] for k in ("opening_id", "other_id", "mep_id", "near_id") if r.get(k)]
    ids += list(r.get("edge_ids", [])) + list(r.get("more_ids", []))
    lo = [min(r["p0"][k], r["p1"][k]) for k in range(3)]
    hi = [max(r["p0"][k], r["p1"][k]) for k in range(3)]
    side = {"source": u"host", "link_id": None, "id": ids[0], "category": u"", "type": u"", "size": u"",
            "workset": u"", "system": u"", "network": None}
    return {"a": side, "b": dict(side), "min": lo, "max": hi, "highlight": ids}
