# -*- coding: utf-8 -*-
"""Fill Openings (Openings panel): acts on the Missing Openings report (openings_gap.build).

Agreed with the user (2026-12-11):
  - every planned crossing gets its own opening, also in clusters and next to an existing opening
    (the user reviews them by hand); the opening is hosted on the face of the linked wall / slab / beam
    where the network enters it; depth = length of the network inside the concrete; workset
    "Additional Openings"; Comments "auto-gap ..." so they can be found;
  - the doubtful places (only touches an edge, sleeve modelled as a pipe, no type that big, skewed,
    through a column, fitting in concrete) get a Clash Region box on the workset Clash, and they become
    the list of the Clash Navigator (Next / Previous / List), replacing the last clash check there;
  - runs inside the concrete ("along the structure") are left for later; foundations: nothing.
Changes the model: openings in one undo step, boxes in another.
"""
import math
from datetime import datetime

from pyrevit import DB

from coordination import openings as op
from coordination import openings_gap as og
from coordination.clash import core as gc

MARKED_PROBLEMS = (u"крізь колону", u"лише зачіпає край", u"навскіс", u"труба-гільза (система שרוול)",
                   u"немає такого великого типу")
RECT_TYPES = {u"duct": u"HVAC- Face Based - פתח למערכות מרובע 2",
              u"tray": u"Elec- Face Based - פתח למערכות מרובע 2"}
COMMENT_PREFIX = u"auto-gap"
BOX_HALF_MM = 150.0     # box around a fitting
BOX_COMMENT = u"Отвори:"  # Comments of the review boxes this tool puts


def _xyz(mm):
    return DB.XYZ(gc.to_ft(mm[0]), gc.to_ft(mm[1]), gc.to_ft(mm[2]))


class _Quiet(DB.IFailuresPreprocessor):
    """Drops warnings (e.g. 'opening does not cut') so a long placement is not stopped by dialogs."""

    def PreprocessFailures(self, accessor):
        for message in accessor.GetFailureMessages():
            if message.GetSeverity() == DB.FailureSeverity.Warning:
                accessor.DeleteWarning(message)
        return DB.FailureProcessingResult.Continue


def _start(doc, name):
    transaction = DB.Transaction(doc, name)
    options = transaction.GetFailureHandlingOptions()
    options.SetFailuresPreprocessor(_Quiet())
    transaction.SetFailureHandlingOptions(options)
    transaction.Start()
    return transaction


# ---------------------------------------------------------------- the face of the linked element

def _planar_faces(element):
    """(face for geometry in link coordinates, reference usable for hosting) of a linked element."""
    options = DB.Options()
    options.ComputeReferences = True
    options.DetailLevel = DB.ViewDetailLevel.Fine
    result = []
    for g in element.get_Geometry(options):
        if isinstance(g, DB.Solid) and g.Volume > 0:
            for face in g.Faces:
                if isinstance(face, DB.PlanarFace) and face.Reference is not None:
                    result.append((face, DB.Transform.Identity, face.Reference))
        elif isinstance(g, DB.GeometryInstance):
            transform = g.Transform
            for s in g.GetSymbolGeometry():
                if isinstance(s, DB.Solid) and s.Volume > 0:
                    for face in s.Faces:
                        if isinstance(face, DB.PlanarFace) and face.Reference is not None:
                            result.append((face, transform, face.Reference))
    return result


def entry_face(link, element, p0, p1):
    """(link reference, point on the face in host coordinates, outward normal in host coordinates) of the face
    of the linked element the segment p0 -> p1 (host coordinates) enters through, or None."""
    to_link = link.GetTotalTransform().Inverse
    a, b = to_link.OfPoint(p0), to_link.OfPoint(p1)
    d = (b - a).Normalize()
    best = None
    for face, transform, reference in _planar_faces(element):
        inverse = transform.Inverse
        la, ld = inverse.OfPoint(a), inverse.OfVector(d)
        n = face.FaceNormal
        denom = ld.DotProduct(n)
        if abs(denom) < 0.2:
            continue
        t = (face.Origin - la).DotProduct(n) / denom
        point = la + ld.Multiply(t)
        projected = face.Project(point)
        if projected is None or projected.Distance > gc.to_ft(2):
            continue
        if best is None or abs(t) < abs(best[0]):
            best = (t, reference, transform.OfPoint(point), transform.OfVector(n))
    if best is None:
        return None
    to_host = link.GetTotalTransform()
    return (best[1].CreateLinkReference(link), to_host.OfPoint(best[2]), to_host.OfVector(best[3]).Normalize())


# ---------------------------------------------------------------- openings

def _symbols(doc):
    found = {}
    for symbol in DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol):
        found[(symbol.FamilyName, op._type_name(symbol))] = symbol
    return found


def _width_direction(mep):
    """Direction of the duct / tray width (connector X axis), host coordinates."""
    try:
        for connector in mep.ConnectorManager.Connectors:
            return connector.CoordinateSystem.BasisX
    except Exception:
        pass
    return None


def _reference_direction(normal, wanted):
    if wanted is not None:
        d = wanted - normal.Multiply(wanted.DotProduct(normal))
        if d.GetLength() > 1e-3:
            return d.Normalize()
    d = normal.CrossProduct(DB.XYZ.BasisZ)
    if d.GetLength() < 1e-3:
        d = DB.XYZ.BasisX
    return d.Normalize()


def _set(instance, name, value_ft):
    param = instance.LookupParameter(name)
    if param is None or param.IsReadOnly:
        return False
    param.Set(value_ft)
    return True


def place_openings(doc, data):
    """Places an opening for every planned crossing of the report. Returns (placed, errors):
    placed = [(record, instance id)], errors = [(record, text)]."""
    cfg = data["settings"]
    symbols = _symbols(doc)
    links = dict((gc.id_int(l.Id), l) for l in DB.FilteredElementCollector(doc).OfClass(DB.RevitLinkInstance))
    items = [c for c in data["missing"] if "planned" in c and "problem" not in c]
    placed, errors = [], []
    transaction = _start(doc, u"Бракує отворів: отвори")
    try:
        workset_id = op._workset_id(doc, cfg["workset"]) if doc.IsWorkshared else None
        for number, record in enumerate(items, 1):
            try:
                plan = record["planned"]
                key = (plan["family"], plan["type"] or RECT_TYPES.get(record["kind"], u""))
                symbol = symbols.get(key)
                if symbol is None:
                    raise ValueError(u"немає типу %s : %s" % key)
                link = links[record["link_id"]]
                element = link.GetLinkDocument().GetElement(gc.make_id(record["structure"]["id"]))
                p0, p1 = _xyz(record["p0_mm"]), _xyz(record["p1_mm"])
                face = entry_face(link, element, p0, p1)
                if face is None:
                    raise ValueError(u"не знайдено пласку грань на осі мережі")
                reference, point, normal = face
                mep = doc.GetElement(gc.make_id(record["mep_id"]))
                wanted = _width_direction(mep) if record["kind"] != u"pipe" else None
                if not symbol.IsActive:
                    symbol.Activate()
                instance = doc.Create.NewFamilyInstance(reference, point, _reference_direction(normal, wanted), symbol)
                depth = gc.to_ft(record["length_mm"])
                if record["kind"] == u"pipe":
                    _set(instance, u"H", depth)
                else:
                    w, h = [float(v) for v in plan["size"].split(u"x")]
                    _set(instance, u"Width", gc.to_ft(w))
                    _set(instance, u"Highet", gc.to_ft(h))
                    _set(instance, u"Depth", depth)
                if workset_id is not None:
                    instance.get_Parameter(DB.BuiltInParameter.ELEM_PARTITION_PARAM).Set(workset_id.IntegerValue)
                comments = instance.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
                comments.Set(u"%s %03d, %s #%d" % (COMMENT_PREFIX, number, record["category"], record["mep_id"]))
                placed.append((record, gc.id_int(instance.Id)))
            except Exception as error:
                errors.append((record, u"%s" % error))
        # self-check before commit: an opening that is not where the network crosses is taken out again
        # and its place goes to the review list instead
        doc.Regenerate()
        ok, bad = check_openings(doc, placed)
        if bad:
            from System.Collections.Generic import List
            doc.Delete(List[DB.ElementId]([gc.make_id(value) for _, value, _ in bad]))
            bad_ids = set(value for _, value, _ in bad)
            placed = [(r, v) for r, v in placed if v not in bad_ids]
            errors += [(r, text) for r, _, text in bad]
        transaction.Commit()
    except Exception:
        transaction.RollBack()
        raise
    return placed, errors


def check_openings(doc, placed):
    """Read-back: every placed opening exists, is hosted on a linked face and its box holds the middle of
    its crossing. Returns (ok count, [(record, instance id, problem)])."""
    bad = []
    tolerance = gc.to_ft(20)
    for record, value in placed:
        instance = doc.GetElement(gc.make_id(value))
        if instance is None:
            bad.append((record, value, u"немає в моделі"))
            continue
        if instance.HostFace is None:
            bad.append((record, value, u"не на грані лінку"))
            continue
        bb = instance.get_BoundingBox(None)
        mid = (_xyz(record["p0_mm"]) + _xyz(record["p1_mm"])) * 0.5
        if bb is None or not gc.Box(bb.Min, bb.Max).expanded(tolerance).contains(mid):
            bad.append((record, value, u"отвір не на місці проходу"))
    return len(placed) - len(bad), bad


# ---------------------------------------------------------------- doubtful places: boxes + navigator

def _side_mep(doc, record):
    element = doc.GetElement(gc.make_id(record.get("mep_id", record.get("id"))))
    workset = og._workset(doc, element) if element is not None else record.get("workset", u"")
    return {"source": u"host", "link_id": None, "id": record.get("mep_id", record.get("id")),
            "category": record["category"], "type": og._type_name(doc, element) if element is not None else u"",
            "size": record.get("size_mm", u""), "workset": workset, "system": record.get("system", u""),
            "network": None}


def _side_structure(link, record):
    return {"source": link.Name, "link_id": gc.id_int(link.Id), "id": record["structure"]["id"],
            "category": record["structure"]["category"], "type": record["structure"]["type"], "size": u"",
            "workset": u"", "system": u"LINK:" + record["structure"]["category"], "network": None}


def doubtful(data, failed=()):
    """(note, record, is fitting) of every place to review, sorted by level; failed = [(record, reason)] of
    openings that could not be placed."""
    order = dict((l, i) for i, l in enumerate(data.get("level_order", [])))
    result = []
    for record in data["missing"]:
        if record.get("problem") in MARKED_PROBLEMS:
            note = record["problem"]
            if record["problem"] == u"навскіс" and record.get("angle_deg") is not None:
                note = u"навскіс %.0f°" % record["angle_deg"]
            if record.get("problem_detail"):
                note = record["problem_detail"]
            result.append((note, record, False))
    for record in data["fittings_in_concrete"]:
        result.append((u"фітинг у бетоні", record, True))
    for record, reason in failed:
        result.append((u"отвір не поставився: %s" % reason, record, False))
    result.sort(key=lambda x: (order.get(x[1]["level"], 99), x[0]))
    return result


def navigator_clashes(doc, data, failed=()):
    links = dict((gc.id_int(l.Id), l) for l in DB.FilteredElementCollector(doc).OfClass(DB.RevitLinkInstance))
    clashes = []
    for note, record, fitting in doubtful(data, failed):
        link = links[record["link_id"]]
        if fitting:
            c = _xyz(record["mid_mm"])
            h = gc.to_ft(BOX_HALF_MM)
            lo, hi = c - DB.XYZ(h, h, h), c + DB.XYZ(h, h, h)
            depth = 0
        else:
            a, b = _xyz(record["p0_mm"]), _xyz(record["p1_mm"])
            size = [float(v) for v in record["size_mm"].replace(u"Ø", u"").split(u"x")]
            h = gc.to_ft(max(size) / 2.0)
            lo = DB.XYZ(min(a.X, b.X) - h, min(a.Y, b.Y) - h, min(a.Z, b.Z) - h)
            hi = DB.XYZ(max(a.X, b.X) + h, max(a.Y, b.Y) + h, max(a.Z, b.Z) + h)
            depth = int(round(record["length_mm"]))
        clashes.append({"a": _side_mep(doc, record), "b": _side_structure(link, record),
                        "min": [lo.X, lo.Y, lo.Z], "max": [hi.X, hi.Y, hi.Z], "depth_mm": depth,
                        "volume_cm3": 0.0, "kind": u"through", "count": 1, "note": u"%s, %s" % (note, record["level"])})
    return clashes


def place_boxes(doc, clashes):
    """One Clash Region box per doubtful place (workset Clash), Mark CLASH-nnn as in the navigator.
    Boxes of an earlier run of this tool are deleted; other Clash Region boxes are kept. Returns the number placed."""
    symbol = gc._region_symbol(doc)
    levels = list(DB.FilteredElementCollector(doc).OfClass(DB.Level))
    transaction = _start(doc, u"Бракує отворів: місця на перегляд")
    try:
        workset_id = gc._region_workset(doc)
        # boxes of an earlier run of this tool go first (only those: Comments start with BOX_COMMENT)
        from System.Collections.Generic import List
        old = List[DB.ElementId]()
        for instance in DB.FilteredElementCollector(doc).OfClass(DB.FamilyInstance):
            if instance.Symbol.FamilyName != gc.REGION_FAMILY:
                continue
            comments = instance.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
            if comments is not None and (comments.AsString() or u"").startswith(BOX_COMMENT):
                old.Add(instance.Id)
        if old.Count:
            doc.Delete(old)
        if not symbol.IsActive:
            symbol.Activate()
        for index, clash in enumerate(clashes):
            gc._new_region(doc, symbol, levels, workset_id, gc.to_ft(gc.REGION_MARGIN_MM), gc.clash_name(index),
                           clash, u"%s %s" % (BOX_COMMENT, gc.clash_label(index, clash)))
        transaction.Commit()
    except Exception:
        transaction.RollBack()
        raise
    return len(clashes)


def save_navigator(doc, data, clashes):
    links = [gc.id_int(l.Id) for l in DB.FilteredElementCollector(doc).OfClass(DB.RevitLinkInstance)
             if l.GetLinkDocument() is not None and
             any(name in l.GetLinkDocument().Title for name in [data["settings"]["structure_link"]] +
                 list(data["settings"]["opening_links"]))]
    gc.save_results({"document": doc.Title, "created": datetime.now().strftime("%Y-%m-%d %H:%M"),
                     "zone": u"Бракує отворів: місця на перегляд", "links": links, "clashes": clashes,
                     "current": -1})
