# -*- coding: utf-8 -*-
"""Missing Openings (Openings panel): read-only report of where an MEP network of the model passes through
the concrete of the structural link without an opening.

Agreed rules (GRHL-DC-Kelvin-New, 2026-12-11):
  - structure = walls, floors, beams, columns of the structural link (GRHL-MAIN-S): all concrete; no foundations;
  - only crossings below the slab of the top level (01): levels B6..00;
  - networks = pipes, ducts, cable trays of the model, not on a workset whose name contains "DC";
  - an existing opening = an opening / sleeve family of the model or of the link GRHL-DC-MAIN whose box holds
    the crossing; openings of the model on a "DC" workset do not count (user, 2026-12-11);
  - round opening (pipe) = the smallest type of the pipe family whose diameter is larger than the pipe with
    insulation; rectangular (duct, tray) = size with insulation + clearance on every side;
  - openings closer than 100 mm to each other (or to an existing one) are reported as a cluster;
  - fittings in concrete and skewed crossings are reported, not planned.
Writes <repo>/cases/<model>/openings-gap/<date>.json. No model changes are made.
"""
import io
import json
import math
import os
from datetime import datetime

from pyrevit import DB

from coordination import config
from coordination import openings as op
from coordination.clash import core as gc
from coordination.inventory import CASES_DIR, Levels, gc_safe

DEFAULTS = {
    "structure_link": u"GRHL-MAIN-S",          # part of the linked document title
    "opening_links": [u"GRHL-DC-MAIN"],         # links whose openings count as existing
    "skip_workset_marker": u"DC",               # networks on such worksets need no openings
    "top_level": u"01",                         # crossings below this level only
    "pipe_family": u"Plb- Face Based - פתח למערכות עגול2",
    "duct_family": u"HVAC- Face Based - פתח למערכות מרובע2",
    "tray_family": u"Elec- Face Based - פתח למערכות מרובע1",
    "workset": u"Additional Openings",
    "rect_clearance_mm": 50.0,                  # on every side
    "rect_round_mm": 10.0,                      # rectangular sizes rounded up to this
    "cluster_gap_mm": 100.0,
    "close_gap_mm": 50.0,                       # placed openings closer than this are listed (user, 2026-12-11)
    "skew_deg": 5.0,
    "cover_tolerance_mm": 30.0,
    "count_host_dc_openings": False,            # openings of the model on a "DC" workset are not existing ones
}
STRUCTURE_BICS = (DB.BuiltInCategory.OST_Walls, DB.BuiltInCategory.OST_Floors,
                  DB.BuiltInCategory.OST_StructuralFraming, DB.BuiltInCategory.OST_StructuralColumns)
# foundations: nothing is done there (user, 2026-12-11)
CURVE_BICS = (DB.BuiltInCategory.OST_PipeCurves, DB.BuiltInCategory.OST_DuctCurves,
              DB.BuiltInCategory.OST_CableTray)
FITTING_BICS = (DB.BuiltInCategory.OST_PipeFitting, DB.BuiltInCategory.OST_DuctFitting,
                DB.BuiltInCategory.OST_CableTrayFitting, DB.BuiltInCategory.OST_PipeAccessory,
                DB.BuiltInCategory.OST_DuctAccessory)
OPENING_TEXT = (u"שרוול", u"פתח", u"-OP", u"OPENING")
CELL_FT = 10.0


def settings():
    cfg = dict(DEFAULTS)
    cfg.update(config.load().get("openings_gap", {}))
    return cfg


def _category_filter(bics):
    from System.Collections.Generic import List
    return DB.ElementMulticategoryFilter(List[DB.BuiltInCategory](list(bics)))


def _workset(doc, element):
    try:
        return doc.GetWorksetTable().GetWorkset(element.WorksetId).Name
    except Exception:
        return u""


def _type_name(doc, element):
    element_type = doc.GetElement(element.GetTypeId())
    if element_type is None:
        return u""
    param = element_type.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM)
    return (param.AsString() if param is not None else u"") or u""


def _double(element, bip):
    param = element.get_Parameter(bip)
    if param is not None and param.HasValue and param.StorageType == DB.StorageType.Double:
        return param.AsDouble()
    return 0.0


def _mm(ft):
    return round(gc.to_mm(ft), 1)


def _pt(p):
    return [_mm(p.X), _mm(p.Y), _mm(p.Z)]


def _is_opening_family(element):
    if not isinstance(element, DB.FamilyInstance):
        return False
    text = gc._family_text(element)
    return any(m.upper() in text for m in OPENING_TEXT)


# ---------------------------------------------------------------- structure of the link, indexed by cells

class Structure(object):
    def __init__(self, link, z_max, bics=STRUCTURE_BICS, accept=None):
        self.link = link
        self.doc = link.GetLinkDocument()
        self.transform = link.GetTotalTransform()
        self.items = []
        self.cells = {}
        collector = (DB.FilteredElementCollector(self.doc).WhereElementIsNotElementType()
                     .WherePasses(_category_filter(bics)))
        for element in collector:
            if element.Category is None or not gc.is_real(element) or (accept is not None and not accept(element)):
                continue
            solids = gc.element_solids(element, self.transform)
            if not solids:
                continue
            box = gc.solid_box(solids[0])
            for s in solids[1:]:
                box = box.union(gc.solid_box(s))
            if box.lo.Z > z_max:
                continue
            index = len(self.items)
            self.items.append({"element": element, "solids": solids, "box": box,
                               "category": element.Category.Name, "type": _type_name(self.doc, element),
                               "id": gc.id_int(element.Id), "thickness_mm": _mm(op.structure_thickness(element))})
            for cell in self._cells_of(box):
                self.cells.setdefault(cell, []).append(index)

    def _cells_of(self, box):
        for i in range(int(math.floor(box.lo.X / CELL_FT)), int(math.floor(box.hi.X / CELL_FT)) + 1):
            for j in range(int(math.floor(box.lo.Y / CELL_FT)), int(math.floor(box.hi.Y / CELL_FT)) + 1):
                yield (i, j)

    def near(self, box):
        seen = set()
        for cell in self._cells_of(box):
            for index in self.cells.get(cell, ()):
                if index not in seen:
                    seen.add(index)
                    if self.items[index]["box"].overlaps(box):
                        yield self.items[index]

    def normal(self, item, direction):
        """Unit vector the network should follow to cross the element square; None for columns."""
        element = item["element"]
        if isinstance(element, DB.Wall):
            return self.transform.OfVector(element.Orientation).Normalize()
        if item["category"] in (u"Floors", u"Structural Foundations"):
            return DB.XYZ.BasisZ
        if item["category"] == u"Structural Framing":
            location = element.Location
            if isinstance(location, DB.LocationCurve):
                curve = location.Curve
                axis = self.transform.OfVector(curve.GetEndPoint(1) - curve.GetEndPoint(0)).Normalize()
                # the best square direction: the network direction without its component along the beam;
                # a network within 30 degrees of the beam axis runs along it (angle about 90 -> "along")
                d = direction - axis.Multiply(direction.DotProduct(axis))
                if d.GetLength() < 0.5:
                    side = axis.CrossProduct(DB.XYZ.BasisZ)
                    return side.Normalize() if side.GetLength() > 1e-6 else DB.XYZ.BasisX
                return d.Normalize()
        return None


# ---------------------------------------------------------------- existing openings

def _opening_boxes(doc, transform, source, skip_marker, tolerance):
    result = []
    for instance in DB.FilteredElementCollector(doc).OfClass(DB.FamilyInstance):
        if not _is_opening_family(instance):
            continue
        bb = instance.get_BoundingBox(None)
        if bb is None:
            continue
        box = gc.Box(bb.Min, bb.Max)
        if transform is not None:
            box = gc.Box.of_points([transform.OfPoint(p) for p in box.corners()])
        workset = _workset(doc, instance)
        kind = source
        if source == u"host" and skip_marker.upper() in workset.upper():
            kind = u"host-DC"
        result.append({"box": box.expanded(tolerance), "raw": box, "source": kind, "id": gc.id_int(instance.Id),
                       "family": instance.Symbol.FamilyName, "workset": workset})
    return result


class OpeningIndex(object):
    def __init__(self, boxes):
        self.boxes = boxes
        self.cells = {}
        for index, entry in enumerate(boxes):
            box = entry["box"]
            for i in range(int(math.floor(box.lo.X / CELL_FT)), int(math.floor(box.hi.X / CELL_FT)) + 1):
                for j in range(int(math.floor(box.lo.Y / CELL_FT)), int(math.floor(box.hi.Y / CELL_FT)) + 1):
                    self.cells.setdefault((i, j), []).append(index)

    def around(self, point, radius=0.0):
        found = []
        for i in range(int(math.floor((point.X - radius) / CELL_FT)), int(math.floor((point.X + radius) / CELL_FT)) + 1):
            for j in range(int(math.floor((point.Y - radius) / CELL_FT)), int(math.floor((point.Y + radius) / CELL_FT)) + 1):
                for index in self.cells.get((i, j), ()):
                    if index not in found:
                        found.append(index)
        return [self.boxes[i] for i in found]

    def covering(self, points):
        for entry in self.around(points[0], 3.0):
            if any(entry["box"].contains(p) for p in points):
                return entry
        return None


def _box_distance(box, p):
    dx = max(box.lo.X - p.X, 0.0, p.X - box.hi.X)
    dy = max(box.lo.Y - p.Y, 0.0, p.Y - box.hi.Y)
    dz = max(box.lo.Z - p.Z, 0.0, p.Z - box.hi.Z)
    return math.sqrt(dx * dx + dy * dy + dz * dz)


# ---------------------------------------------------------------- networks

def _kind(element):
    if isinstance(element, DB.Plumbing.Pipe):
        return u"pipe"
    if isinstance(element, DB.Mechanical.Duct):
        return u"duct"
    if isinstance(element, DB.Electrical.CableTray):
        return u"tray"
    return None


def _size(element, kind):
    """(round diameter mm or None, width mm, height mm) with insulation."""
    insulation = _double(element, DB.BuiltInParameter.RBS_REFERENCE_INSULATION_THICKNESS)
    if kind == u"pipe":
        d = _double(element, DB.BuiltInParameter.RBS_PIPE_OUTER_DIAMETER) + 2 * insulation
        return gc.to_mm(d), gc.to_mm(d), gc.to_mm(d)
    if kind == u"duct":
        d = _double(element, DB.BuiltInParameter.RBS_CURVE_DIAMETER_PARAM)
        if d > 0:
            d = gc.to_mm(d + 2 * insulation)
            return d, d, d
        w = _double(element, DB.BuiltInParameter.RBS_CURVE_WIDTH_PARAM) + 2 * insulation
        h = _double(element, DB.BuiltInParameter.RBS_CURVE_HEIGHT_PARAM) + 2 * insulation
        return None, gc.to_mm(w), gc.to_mm(h)
    w = _double(element, DB.BuiltInParameter.RBS_CABLETRAY_WIDTH_PARAM)
    h = _double(element, DB.BuiltInParameter.RBS_CABLETRAY_HEIGHT_PARAM)
    return None, gc.to_mm(w), gc.to_mm(h)


def _system(element):
    for bip in (DB.BuiltInParameter.RBS_PIPING_SYSTEM_TYPE_PARAM, DB.BuiltInParameter.RBS_DUCT_SYSTEM_TYPE_PARAM):
        param = element.get_Parameter(bip)
        if param is not None and param.HasValue:
            return param.AsValueString() or u""
    param = element.LookupParameter(u"Service Type")
    return (param.AsString() or u"") if param is not None and param.HasValue else u""


def _round_up(value, step):
    return math.ceil(value / step - 1e-9) * step


def _planned(cfg, round_types, kind, diameter, width, height):
    """(family, type, size text, half extent mm) or a reason string when nothing fits."""
    if kind == u"pipe":
        for d, symbol in round_types:
            if d > diameter + 0.5:
                return {"family": cfg["pipe_family"], "type": op._type_name(symbol), "size": u"Ø%.0f" % d,
                        "half_mm": d / 2.0}
        return u"труба Ø%.0f більша за найбільший тип" % diameter
    c = 2 * float(cfg["rect_clearance_mm"])
    step = float(cfg["rect_round_mm"])
    w = _round_up(width + c, step)
    h = _round_up(height + c, step)
    family = cfg["duct_family"] if kind == u"duct" else cfg["tray_family"]
    return {"family": family, "type": u"", "size": u"%.0fx%.0f" % (w, h), "half_mm": max(w, h) / 2.0}


PROBLEMS = (u"крізь колону", u"лише зачіпає край", u"вздовж конструкції", u"навскіс", u"труба-гільза (система שרוול)",
            u"немає такого великого типу")


def _problem(cfg, item, record, plan, length, angle):
    """Why the crossing is reported instead of planned (one of PROBLEMS), or None."""
    if item["category"] == u"Structural Columns":
        return PROBLEMS[0]
    if length < gc.to_ft(30):
        return PROBLEMS[1]
    if angle is not None and angle > 60.0:
        return PROBLEMS[2]
    if angle is not None and angle > float(cfg["skew_deg"]):
        return PROBLEMS[3]
    if u"שרוול" in record["system"]:
        return PROBLEMS[4]
    if not isinstance(plan, dict):
        return PROBLEMS[5]
    return None


def _angle_deg(a, b):
    cos = abs(a.DotProduct(b))
    return math.degrees(math.acos(min(1.0, cos)))


# ---------------------------------------------------------------- the report

def build(doc, progress=None):
    cfg = settings()
    levels = Levels(doc)
    top = [e for e, n in levels.items if n == cfg["top_level"]]
    z_max = top[0] if top else 1e9
    z_cut = z_max - gc.to_ft(300)   # the slab of the top level belongs to the next stage (user, 2026-12-11)
    skip = cfg["skip_workset_marker"].upper()
    tolerance = gc.to_ft(cfg["cover_tolerance_mm"])

    structures = [Structure(link, z_max) for link in DB.FilteredElementCollector(doc).OfClass(DB.RevitLinkInstance)
                  if link.GetLinkDocument() is not None and cfg["structure_link"] in link.GetLinkDocument().Title]
    if not structures:
        raise ValueError(u"Structural link '%s' is not loaded." % cfg["structure_link"])

    host_boxes = _opening_boxes(doc, None, u"host", skip, tolerance)
    ignored_dc = len([b for b in host_boxes if b["source"] == u"host-DC"])
    boxes = [b for b in host_boxes if cfg["count_host_dc_openings"] or b["source"] != u"host-DC"]
    for link in DB.FilteredElementCollector(doc).OfClass(DB.RevitLinkInstance):
        link_doc = link.GetLinkDocument()
        if link_doc is not None and any(name in link_doc.Title for name in cfg["opening_links"]):
            boxes += _opening_boxes(link_doc, link.GetTotalTransform(), link_doc.Title, skip, tolerance)
    existing = OpeningIndex(boxes)
    round_types = op.opening_types(doc, {"pipe_family": cfg["pipe_family"],
                                         "diameter_parameters": [u"Diameter", u"GeneralDiameter"]})

    crossings, skipped_dc, along = [], 0, []
    curves = [e for e in DB.FilteredElementCollector(doc).WhereElementIsNotElementType()
              .WherePasses(_category_filter(CURVE_BICS))]
    for index, element in enumerate(curves):
        if progress is not None and index % 50 == 0:
            progress(index, len(curves))
        kind = _kind(element)
        location = element.Location
        if kind is None or not isinstance(location, DB.LocationCurve) or not isinstance(location.Curve, DB.Line):
            continue
        workset = _workset(doc, element)
        if skip in workset.upper():
            skipped_dc += 1
            continue
        line = location.Curve
        bb = element.get_BoundingBox(None)
        if bb is None or bb.Min.Z > z_max:
            continue
        box = gc.Box(bb.Min, bb.Max)
        direction = line.Direction
        diameter, width, height = _size(element, kind)
        for structure in structures:
            for item in structure.near(box):
                for solid in item["solids"]:
                    try:
                        hits = solid.IntersectWithCurve(line, DB.SolidCurveIntersectionOptions())
                    except Exception:
                        continue
                    for k in range(hits.SegmentCount):
                        segment = hits.GetCurveSegment(k)
                        p0, p1 = segment.GetEndPoint(0), segment.GetEndPoint(1)
                        mid = (p0 + p1) * 0.5
                        if mid.Z >= z_cut:
                            continue
                        length = p0.DistanceTo(p1)
                        normal = structure.normal(item, direction)
                        angle = _angle_deg(direction, normal) if normal is not None else None
                        record = {
                            "mep_id": gc.id_int(element.Id), "kind": kind, "category": element.Category.Name,
                            "system": _system(element), "workset": workset,
                            "size_mm": u"Ø%.0f" % diameter if diameter else u"%.0fx%.0f" % (width, height),
                            "structure": {"category": item["category"], "type": item["type"], "id": item["id"],
                                          "thickness_mm": item["thickness_mm"]},
                            "level": levels.at(mid.Z), "mid_mm": _pt(mid), "length_mm": _mm(length),
                            "p0_mm": _pt(p0), "p1_mm": _pt(p1), "link_id": gc.id_int(structure.link.Id),
                            "angle_deg": round(angle, 1) if angle is not None else None,
                        }
                        # a run inside the concrete (much longer than the element is thick) is not a crossing
                        thick = gc.to_ft(item["thickness_mm"] or 0)
                        if item["category"] in (u"Walls", u"Floors") and thick > 0 and length > 3 * thick + 1.0:
                            along.append(record)
                            continue
                        cover = existing.covering([mid, p0, p1])
                        if cover is not None:
                            record["covered_by"] = {"source": cover["source"], "id": cover["id"],
                                                    "family": cover["family"]}
                        else:
                            plan = _planned(cfg, round_types, kind, diameter, width, height)
                            if isinstance(plan, dict):
                                record["planned"] = plan
                            else:
                                record["problem_detail"] = plan
                            problem = _problem(cfg, item, record, plan, length, angle)
                            if problem:
                                record["problem"] = problem
                        record["_mid"] = mid
                        crossings.append(record)

    missing = [c for c in crossings if "covered_by" not in c]
    _clusters(cfg, missing, existing)
    fittings = _fittings_in_concrete(doc, structures, existing, skip, z_cut, levels)

    for c in crossings:
        c.pop("_mid", None)
    return {"model": doc.Title, "created": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "settings": cfg,
            "structure_links": [s.doc.Title for s in structures], "level_order": [n for e, n in levels.items],
            "existing_openings": _count(boxes, "source"), "ignored_host_dc_openings": ignored_dc,
            "networks_skipped_dc": skipped_dc,
            "summary": _summary(crossings, fittings, along),
            "missing": missing, "covered": [c for c in crossings if "covered_by" in c],
            "fittings_in_concrete": fittings, "along_structure": along}


def _clusters(cfg, missing, existing):
    gap = gc.to_ft(cfg["cluster_gap_mm"])
    planned = [c for c in missing if "planned" in c and "problem" not in c]
    parent = list(range(len(planned)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(planned)):
        a = planned[i]
        ra = gc.to_ft(a["planned"]["half_mm"])
        for j in range(i + 1, len(planned)):
            b = planned[j]
            if a["structure"]["id"] != b["structure"]["id"]:
                continue
            rb = gc.to_ft(b["planned"]["half_mm"])
            if a["_mid"].DistanceTo(b["_mid"]) - ra - rb < gap:
                parent[find(i)] = find(j)
        near = [e for e in existing.around(a["_mid"], 2.0) if _box_distance(e["raw"], a["_mid"]) - ra < gap]
        if near:
            a["near_existing"] = [{"source": e["source"], "id": e["id"]} for e in near[:4]]
    groups = {}
    for i in range(len(planned)):
        groups.setdefault(find(i), []).append(i)
    number = 0
    for members in sorted(groups.values(), key=lambda m: -len(m)):
        if len(members) < 2:
            continue
        number += 1
        for i in members:
            planned[i]["cluster"] = number


def _fittings_in_concrete(doc, structures, existing, skip, z_max, levels):
    result = []
    probe = gc.to_ft(30)
    for element in (DB.FilteredElementCollector(doc).WhereElementIsNotElementType()
                    .WherePasses(_category_filter(FITTING_BICS))):
        workset = _workset(doc, element)
        if skip in workset.upper():
            continue
        bb = element.get_BoundingBox(None)
        if bb is None or bb.Min.Z > z_max:
            continue
        center = (bb.Min + bb.Max) * 0.5
        box = gc.Box(center - DB.XYZ(probe, probe, probe), center + DB.XYZ(probe, probe, probe))
        for structure in structures:
            for item in structure.near(box):
                line = DB.Line.CreateBound(center - DB.XYZ(0, 0, probe), center + DB.XYZ(0, 0, probe))
                inside = False
                for solid in item["solids"]:
                    try:
                        if solid.IntersectWithCurve(line, DB.SolidCurveIntersectionOptions()).SegmentCount:
                            inside = True
                            break
                    except Exception:
                        continue
                if not inside or existing.covering([center]) is not None:
                    continue
                result.append({"id": gc.id_int(element.Id), "category": element.Category.Name,
                               "link_id": gc.id_int(structure.link.Id), "size_mm": _fitting_size(element),
                               "system": _system(element), "workset": workset, "level": levels.at(center.Z),
                               "structure": {"category": item["category"], "type": item["type"], "id": item["id"]},
                               "mid_mm": _pt(center)})
                break
    return result


def _fitting_size(element):
    param = element.get_Parameter(DB.BuiltInParameter.RBS_CALCULATED_SIZE)
    return (param.AsString() or u"") if param is not None and param.HasValue else u""


def _count(entries, key):
    result = {}
    for e in entries:
        result[e[key]] = result.get(e[key], 0) + 1
    return result


def _summary(crossings, fittings, along):
    def key(c):
        return u"%s | %s | %s" % (c["level"], c["kind"], c["structure"]["category"])
    missing = [c for c in crossings if "covered_by" not in c]
    return {
        "crossings": len(crossings),
        "covered_by": _count([dict(c, src=c["covered_by"]["source"]) for c in crossings if "covered_by" in c], "src"),
        "missing": len(missing),
        "missing_planned": len([c for c in missing if "planned" in c and "problem" not in c]),
        "missing_problem": _count([c for c in missing if "problem" in c], "problem"),
        "missing_in_clusters": len([c for c in missing if "cluster" in c]),
        "missing_near_existing": len([c for c in missing if "near_existing" in c]),
        "missing_by_level_kind_structure": _count([dict(c, k=key(c)) for c in missing], "k"),
        "fittings_in_concrete": len(fittings),
        "along_structure": len(along),
    }


def save(doc, data):
    folder = os.path.join(CASES_DIR, gc_safe(doc.Title), "openings-gap")
    if not os.path.isdir(folder):
        os.makedirs(folder)
    path = os.path.join(folder, datetime.now().strftime("%Y-%m-%d %H-%M") + ".json")
    with io.open(path, "w", encoding="utf-8") as f:
        f.write(u"%s" % json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True))
    return path
