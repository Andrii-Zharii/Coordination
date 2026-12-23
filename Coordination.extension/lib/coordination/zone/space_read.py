# -*- coding: utf-8 -*-
"""The space of a level (Revit, read only): walls, slabs, beams, columns, ceilings and rooms of the chosen links, as simple shapes.

A wall, a beam or a column is a box turned in plan: direction u, its extent along u (s) and across it (t), its height (z).
A slab or a ceiling: its flat faces looking up and down, each an outline with a height. A room: its outlines, name and number.
Millimetres, coordinates of the host model (the link transform is applied)."""
import io
import json
import math
import time

from pyrevit.api import DB

from coordination.clash import core as gc

BOXES = ((u"wall", DB.BuiltInCategory.OST_Walls), (u"beam", DB.BuiltInCategory.OST_StructuralFraming),
         (u"column", DB.BuiltInCategory.OST_StructuralColumns), (u"column", DB.BuiltInCategory.OST_Columns))
FACES = ((u"slab", DB.BuiltInCategory.OST_Floors), (u"ceiling", DB.BuiltInCategory.OST_Ceilings),
         (u"roof", DB.BuiltInCategory.OST_Roofs))


def _mm(v):
    return round(gc.to_mm(v), 1)


def _solids(element, transform):
    options = DB.Options()
    options.DetailLevel = DB.ViewDetailLevel.Fine
    found = []

    def walk(geometry, t):
        for g in geometry:
            if isinstance(g, DB.Solid) and g.Volume > 1e-6:
                found.append(DB.SolidUtils.CreateTransformed(g, t) if not t.IsIdentity else g)
            elif isinstance(g, DB.GeometryInstance):
                walk(g.GetInstanceGeometry(), t)
    geometry = element.get_Geometry(options)
    if geometry is not None:
        walk(geometry, transform)
    return found


def _points(solids):
    result = []
    for s in solids:
        for edge in s.Edges:
            result.extend(edge.Tessellate())
    return result


def _direction(element, transform):
    """The direction of the box in plan: along the wall / beam, the X of a column."""
    location = element.Location
    if isinstance(location, DB.LocationCurve):
        curve = location.Curve
        v = transform.OfVector(curve.GetEndPoint(1) - curve.GetEndPoint(0))
        return v, not isinstance(curve, DB.Line)
    if isinstance(element, DB.FamilyInstance):
        return transform.OfVector(element.GetTransform().BasisX), False
    return DB.XYZ.BasisX, False


def box(element, transform):
    solids = _solids(element, transform)
    points = _points(solids)
    if not points:
        return None
    v, curved = _direction(element, transform)
    length = math.hypot(v.X, v.Y)
    u = (v.X / length, v.Y / length) if length > 1e-9 else (1.0, 0.0)
    s = [p.X * u[0] + p.Y * u[1] for p in points]
    t = [-p.X * u[1] + p.Y * u[0] for p in points]
    z = [p.Z for p in points]
    row = {"u": [round(u[0], 6), round(u[1], 6)], "s": [_mm(min(s)), _mm(max(s))], "t": [_mm(min(t)), _mm(max(t))],
           "z": [_mm(min(z)), _mm(max(z))]}
    if curved:     # a curved wall: its outline in plan as points, the box alone would be too big
        curve = element.Location.Curve
        row["path"] = [[_mm(p.X), _mm(p.Y)] for p in (transform.OfPoint(q) for q in curve.Tessellate())]
        width = getattr(element, "Width", None)
        row["width"] = _mm(width) if width else None
    return row


def faces(element, transform):
    """Flat faces looking up or down: [z, up, outlines]. Sloped faces are counted only."""
    rows, sloped = [], 0
    for solid in _solids(element, transform):
        for face in solid.Faces:
            if not isinstance(face, DB.PlanarFace):
                sloped += 1
                continue
            n = face.FaceNormal
            if abs(n.Z) < 0.999:
                if abs(n.Z) > 0.05:
                    sloped += 1
                continue
            loops = []
            for loop in face.GetEdgesAsCurveLoops():
                ring = []
                for curve in loop:
                    pts = curve.Tessellate()
                    ring.extend([[_mm(p.X), _mm(p.Y)] for p in pts[:-1]])
                loops.append(ring)
            rows.append([_mm(face.Origin.Z), n.Z > 0, loops])
    return rows, sloped


def _type_name(link_doc, element):
    kind = link_doc.GetElement(element.GetTypeId())
    family = getattr(kind, "FamilyName", u"") or u""
    name = kind.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM) if kind is not None else None
    return u"%s %s" % (family, name.AsString() if name is not None else u"")


def _room(link_doc, room, transform):
    options = DB.SpatialElementBoundaryOptions()
    loops = []
    for loop in room.GetBoundarySegments(options) or []:
        ring = []
        for seg in loop:
            pts = seg.GetCurve().Tessellate()
            ring.extend([[_mm(p.X), _mm(p.Y)] for p in (transform.OfPoint(q) for q in pts[:-1])])
        loops.append(ring)
    if not loops:
        return None
    base = transform.OfPoint(DB.XYZ(0, 0, room.Level.ProjectElevation + room.BaseOffset)).Z
    name = room.get_Parameter(DB.BuiltInParameter.ROOM_NAME)
    return {"id": gc.id_int(room.Id), "name": name.AsString() if name else u"", "number": room.Number, "level": room.Level.Name,
            "z": [_mm(base), _mm(base + room.UnboundedHeight)], "loops": loops}


def read_level(doc, low_mm, high_mm, links, path, margin_mm=1500):
    """Everything of the named links between two heights (+ margin, so the slab above and below are in)."""
    started = time.time()
    low, high = gc.to_ft(low_mm - margin_mm), gc.to_ft(high_mm + margin_mm)
    out = {"model": doc.Title, "z": [low_mm, high_mm], "links": [], "boxes": [], "faces": [], "rooms": [], "failed": []}
    for instance in DB.FilteredElementCollector(doc).OfClass(DB.RevitLinkInstance):
        link_doc = instance.GetLinkDocument()
        if link_doc is None or not any(link_doc.Title.startswith(n) for n in links):
            continue
        transform = instance.GetTotalTransform()
        back = transform.Inverse
        far = 1.0e5
        corners = [back.OfPoint(DB.XYZ(x, y, z)) for x in (-far, far) for y in (-far, far) for z in (low, high)]
        outline = DB.Outline(DB.XYZ(min(p.X for p in corners), min(p.Y for p in corners), min(p.Z for p in corners)),
                             DB.XYZ(max(p.X for p in corners), max(p.Y for p in corners), max(p.Z for p in corners)))
        name = link_doc.Title
        out["links"].append({"name": name, "dz": _mm(transform.Origin.Z)})
        near = lambda bic: DB.FilteredElementCollector(link_doc).OfCategory(bic).WhereElementIsNotElementType().WherePasses(
            DB.BoundingBoxIntersectsFilter(outline))
        for kind, bic in BOXES:
            for e in near(bic):
                try:
                    row = box(e, transform)
                    if row:
                        bearing = e.get_Parameter(DB.BuiltInParameter.WALL_STRUCTURAL_SIGNIFICANT)
                        row.update({"kind": kind, "link": name, "id": gc.id_int(e.Id), "type": _type_name(link_doc, e),
                                    "structural": bool(bearing is not None and bearing.AsInteger())})
                        out["boxes"].append(row)
                except Exception as error:
                    out["failed"].append([name, gc.id_int(e.Id), u"%s" % error])
        for kind, bic in FACES:
            for e in near(bic):
                try:
                    rows, sloped = faces(e, transform)
                    if rows:
                        out["faces"].append({"kind": kind, "link": name, "id": gc.id_int(e.Id), "type": _type_name(link_doc, e),
                                             "faces": rows, "sloped": sloped})
                except Exception as error:
                    out["failed"].append([name, gc.id_int(e.Id), u"%s" % error])
        for room in near(DB.BuiltInCategory.OST_Rooms):
            try:
                row = _room(link_doc, room, transform)
                if row:
                    row["link"] = name
                    out["rooms"].append(row)
            except Exception as error:
                out["failed"].append([name, gc.id_int(room.Id), u"%s" % error])
    with io.open(path, "w", encoding="utf-8") as f:
        f.write(u"%s" % json.dumps(out, ensure_ascii=False))
    count = {}
    for r in out["boxes"] + out["faces"]:
        key = u"%s %s" % (r["link"], r["kind"])
        count[key] = count.get(key, 0) + 1
    return {"count": count, "rooms": len(out["rooms"]), "failed": out["failed"][:10], "failed_count": len(out["failed"]),
            "links": out["links"], "seconds": round(time.time() - started, 1)}
