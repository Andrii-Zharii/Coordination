# -*- coding: utf-8 -*-
"""Networks to points, step 1 (Revit, read only): every MEP element of a level as plain data in a json file.

An element = what it is (category, family, size, insulation, system, workset) and its ends: where, which way they look,
their size and what they are connected to. Finding the points and joining the broken networks is done from the file,
without Revit (points_net.py). Millimetres, internal origin of the model."""
import io
import json
import time

from pyrevit.api import DB

from coordination.clash import core as gc


def _mm(p):
    return [round(gc.to_mm(v), 1) for v in (p.X, p.Y, p.Z)]


def _size(c):
    if c.Shape == DB.ConnectorProfileType.Round:
        return [round(gc.to_mm(2 * c.Radius), 1)]
    if c.Shape in (DB.ConnectorProfileType.Rectangular, DB.ConnectorProfileType.Oval):
        return [round(gc.to_mm(c.Width), 1), round(gc.to_mm(c.Height), 1)]
    return []


def _purpose(c):
    """What the connector is for (DomesticColdWater, Sanitary, SupplyAir ...): tells the cold tap of a basin from the hot one."""
    try:
        if c.Domain == DB.Domain.DomainPiping:
            return u"%s" % c.PipeSystemType
        if c.Domain == DB.Domain.DomainHvac:
            return u"%s" % c.DuctSystemType
    except Exception:
        pass
    return u""


def _end(element, c):
    """One connector: a real end (E) or a place on the side of a duct / pipe where a tap sits (C)."""
    frame = c.CoordinateSystem
    joined = []
    if c.IsConnected:
        for r in c.AllRefs:
            if r.ConnectorType in (DB.ConnectorType.End, DB.ConnectorType.Curve) and r.Owner.Id != element.Id \
                    and not isinstance(r.Owner, DB.MEPSystem):
                joined.append([gc.id_int(r.Owner.Id), r.Id])
    return {"k": c.Id, "t": u"E" if c.ConnectorType == DB.ConnectorType.End else u"C", "p": _mm(c.Origin),
            "d": [round(v, 4) for v in (frame.BasisZ.X, frame.BasisZ.Y, frame.BasisZ.Z)],
            "x": [round(v, 4) for v in (frame.BasisX.X, frame.BasisX.Y, frame.BasisX.Z)],
            "dom": u"%s" % c.Domain, "for": _purpose(c), "size": _size(c), "to": joined}


def _text(element, bip):
    p = element.get_Parameter(bip)
    return (p.AsString() or p.AsValueString() or u"") if p is not None and p.HasValue else u""


def _top(element):
    """The family this one is nested in (the outermost): a coupling belongs to its elbow."""
    while getattr(element, "SuperComponent", None) is not None:
        element = element.SuperComponent
    return gc.id_int(element.Id)


def _insulation(doc):
    """Host id -> thickness, mm. Only the outer insulation makes the size bigger, the inner lining does not."""
    result = {}
    for kind in (DB.Plumbing.PipeInsulation, DB.Mechanical.DuctInsulation):
        for e in DB.FilteredElementCollector(doc).OfClass(kind):
            host = gc.id_int(e.HostElementId)
            result[host] = max(result.get(host, 0), round(gc.to_mm(e.Thickness), 1))
    return result


def describe(doc, e, insulation):
    manager = gc._connector_manager(e)
    number = gc.id_int(e.Id)
    box = e.get_BoundingBox(None)
    kind = doc.GetElement(e.GetTypeId())
    d = {"id": number, "cat": e.Category.Name, "cid": gc.id_int(e.Category.Id), "fam": getattr(kind, "FamilyName", u"") or u"",
         "type": e.Name, "ws": gc._workset_name(doc, e), "top": _top(e),
         "sys": gc._system_type_name(e), "net": _text(e, DB.BuiltInParameter.RBS_SYSTEM_NAME_PARAM),
         "cls": _text(e, DB.BuiltInParameter.RBS_SYSTEM_CLASSIFICATION_PARAM), "ins": insulation.get(number, 0),
         "ends": [_end(e, c) for c in manager.Connectors
                  if c.ConnectorType in (DB.ConnectorType.End, DB.ConnectorType.Curve)] if manager is not None else []}
    if box is not None:
        d["box"] = _mm(box.Min) + _mm(box.Max)
    if isinstance(e, DB.MEPCurve) and isinstance(e.Location, DB.LocationCurve):
        curve = e.Location.Curve
        d["line"] = [_mm(curve.GetEndPoint(0)), _mm(curve.GetEndPoint(1))]
        outer = e.get_Parameter(DB.BuiltInParameter.RBS_PIPE_OUTER_DIAMETER)
        if outer is not None and outer.HasValue:
            d["out"] = round(gc.to_mm(outer.AsDouble()), 1)
    elif isinstance(e, DB.FamilyInstance):
        if isinstance(e.MEPModel, DB.Mechanical.MechanicalFitting):
            d["part"] = u"%s" % e.MEPModel.PartType
        if isinstance(e.Location, DB.LocationPoint):
            d["at"] = _mm(e.Location.Point)
    return d


def read_level(doc, name, path):
    """Every element with connectors between the level and the next one up (those that only reach into it too) -> json."""
    started = time.time()
    levels = sorted(DB.FilteredElementCollector(doc).OfClass(DB.Level), key=lambda v: v.ProjectElevation)
    low = [v for v in levels if v.Name == name][0]
    # the next level of the same building part: at least 2 m higher
    high = [v for v in levels if v.ProjectElevation > low.ProjectElevation + gc.to_ft(2000)][0]
    far = 1.0e5
    outline = DB.Outline(DB.XYZ(-far, -far, low.ProjectElevation), DB.XYZ(far, far, high.ProjectElevation))
    insulation = _insulation(doc)
    elements, failed = [], []
    for e in DB.FilteredElementCollector(doc).WhereElementIsNotElementType().WherePasses(
            DB.BoundingBoxIntersectsFilter(outline)):
        if e.Category is None or isinstance(e, DB.InsulationLiningBase) or \
                not isinstance(e, (DB.MEPCurve, DB.FamilyInstance)) or gc._connector_manager(e) is None:
            continue
        try:
            elements.append(describe(doc, e, insulation))
        except Exception as error:
            failed.append([gc.id_int(e.Id), u"%s" % error])
    data = {"model": doc.Title, "level": low.Name, "next": high.Name, "z": [round(gc.to_mm(low.ProjectElevation), 1),
            round(gc.to_mm(high.ProjectElevation), 1)], "elements": elements, "failed": failed}
    with io.open(path, "w", encoding="utf-8") as f:
        f.write(u"%s" % json.dumps(data, ensure_ascii=False))
    return {"elements": len(elements), "failed": failed[:10], "failed_count": len(failed), "levels": [low.Name, high.Name],
            "z": data["z"], "seconds": round(time.time() - started, 1)}
