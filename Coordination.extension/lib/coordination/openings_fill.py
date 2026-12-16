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
        op.set_floor_marks(doc, [value for _, value in placed])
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


def place_boxes(doc, clashes, first=0, replace=True, remove=()):
    """One Clash Region box per doubtful place (workset Clash), Mark CLASH-nnn as in the navigator (numbered from
    first). With replace, boxes of an earlier run of this tool are deleted first; other Clash Region boxes are always
    kept, except the ids in remove. Returns the number placed."""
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
        if not replace:
            old = List[DB.ElementId]([gc.make_id(v) for v in remove if doc.GetElement(gc.make_id(v)) is not None])
        if old.Count:
            doc.Delete(old)
        if not symbol.IsActive:
            symbol.Activate()
        for index, clash in enumerate(clashes, first):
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


# ---------------------------------------------------------------- one place from the navigator («Opening Here»)

FITTING_KINDS = {int(DB.BuiltInCategory.OST_PipeFitting): u"pipe", int(DB.BuiltInCategory.OST_DuctFitting): u"duct",
                 int(DB.BuiltInCategory.OST_CableTrayFitting): u"tray"}
HERE_PREFIX = u"auto-here"
SEARCH_MM = 300.0       # a crossing counts when its middle is this close to the navigator box
AXIS_MM = 2000.0        # a fitting: each connector axis is followed this far both ways
MAX_DEPTH_MM = 1500.0   # deeper than this the network lies in the concrete (beams here are up to 1200 deep)
MAX_GROWTH = 2.0        # an opening more than twice the network (+200 mm) means it crosses too obliquely


def _category_value(element):
    return gc.id_int(element.Category.Id) if element.Category is not None else None


def _candidates(doc, mep):
    """[(axis line, kind, round diameter mm or None, width mm, height mm, width direction or None)]:
    the run itself for a pipe / duct / tray, each connector axis for a fitting (sized by the run behind it)."""
    kind = og._kind(mep)
    if kind is not None:
        line = mep.Location.Curve
        d, w, h = og._size(mep, kind)
        return [(line, kind, d, w, h, _width_direction(mep) if kind != u"pipe" else None)]
    fitting_kind = FITTING_KINDS.get(_category_value(mep))
    result = []
    manager = mep.MEPModel.ConnectorManager if getattr(mep, "MEPModel", None) is not None else None
    if fitting_kind is None or manager is None:
        return result
    reach = gc.to_ft(AXIS_MM)
    for connector in manager.Connectors:
        system = connector.CoordinateSystem
        z = system.BasisZ
        line = DB.Line.CreateBound(connector.Origin - z.Multiply(reach), connector.Origin + z.Multiply(reach))
        run = None
        for ref in connector.AllRefs:
            owner = ref.Owner
            if owner is not None and owner.Id != mep.Id and og._kind(owner) is not None:
                run = owner
        if run is not None:
            kind = og._kind(run)
            d, w, h = og._size(run, kind)
        else:
            kind = fitting_kind
            if connector.Shape == DB.ConnectorProfileType.Round:
                d = w = h = gc.to_mm(2 * connector.Radius)
            else:
                d, w, h = None, gc.to_mm(connector.Width), gc.to_mm(connector.Height)
        result.append((line, kind, d, w, h, system.BasisX if kind != u"pipe" else None))
    return result


def _section_points(p0, p1, direction, d_mm, w_mm, h_mm, width_dir):
    """Outline points of the network section at both ends of the crossing (host coordinates)."""
    e1 = width_dir - direction.Multiply(width_dir.DotProduct(direction)) if width_dir is not None else None
    if e1 is None or e1.GetLength() < 1e-6:
        e1 = direction.CrossProduct(DB.XYZ.BasisZ)
        if e1.GetLength() < 1e-6:
            e1 = direction.CrossProduct(DB.XYZ.BasisX)
    e1 = e1.Normalize()
    e2 = direction.CrossProduct(e1).Normalize()
    points = []
    for p in (p0, p1):
        if d_mm:
            r = gc.to_ft(d_mm / 2.0)
            for k in range(24):
                a = 2 * math.pi * k / 24
                points.append(p + e1.Multiply(r * math.cos(a)) + e2.Multiply(r * math.sin(a)))
        else:
            a, b = gc.to_ft(w_mm / 2.0), gc.to_ft(h_mm / 2.0)
            for sa in (-1, 1):
                for sb in (-1, 1):
                    points.append(p + e1.Multiply(sa * a) + e2.Multiply(sb * b))
    return points


def _thickness(solids, point, normal, fallback):
    """Length of concrete behind the face point, along -normal."""
    line = DB.Line.CreateBound(point + normal.Multiply(0.05), point - normal.Multiply(gc.to_ft(3000)))
    best = None
    for solid in solids:
        try:
            hits = solid.IntersectWithCurve(line, DB.SolidCurveIntersectionOptions())
        except Exception:
            continue
        for k in range(hits.SegmentCount):
            segment = hits.GetCurveSegment(k)
            start = segment.GetEndPoint(0)
            if start.DistanceTo(point) < 0.15 and (best is None or segment.Length > best):
                best = segment.Length
    return best or fallback


def plan_here(doc, clash, chosen=None):
    """The opening for one navigator place: the crossing of its network with its linked element nearest to the
    box, the entry face, and a size that covers the whole network inside the concrete (skewed too).
    chosen: the families the user picked (openings_place.Families), instead of those of the settings.
    Returns a dict, raises ValueError with the reason when there is nothing to place."""
    if clash.get("close"):
        raise ValueError(u"тут отвори вже стоять — це місце, щоб переглянути близькі отвори")
    sides = [clash["a"], clash["b"]]
    mep_side = [s for s in sides if s.get("link_id") is None]
    structure_side = [s for s in sides if s.get("link_id") is not None]
    if not mep_side or not structure_side:
        raise ValueError(u"тут немає пари «мережа моделі × елемент лінку»")
    mep = doc.GetElement(gc.make_id(mep_side[0]["id"]))
    link = doc.GetElement(gc.make_id(structure_side[0]["link_id"]))
    if mep is None or link is None or link.GetLinkDocument() is None:
        raise ValueError(u"мережі або лінку вже немає в моделі")
    element = link.GetLinkDocument().GetElement(gc.make_id(structure_side[0]["id"]))
    if element is None:
        raise ValueError(u"елемента лінку вже немає")
    solids = gc.element_solids(element, link.GetTotalTransform())
    box = gc.Box(DB.XYZ(*clash["min"]), DB.XYZ(*clash["max"])).expanded(gc.to_ft(SEARCH_MM))
    best = None
    for line, kind, d, w, h, width_dir in _candidates(doc, mep):
        for solid in solids:
            try:
                hits = solid.IntersectWithCurve(line, DB.SolidCurveIntersectionOptions())
            except Exception:
                continue
            for k in range(hits.SegmentCount):
                segment = hits.GetCurveSegment(k)
                p0, p1 = segment.GetEndPoint(0), segment.GetEndPoint(1)
                if not box.contains((p0 + p1) * 0.5) or p0.DistanceTo(p1) < 1e-3:
                    continue
                face = entry_face(link, element, p0, p1)
                if face is None:
                    continue
                direction = (p1 - p0).Normalize()
                square = abs(direction.DotProduct(face[2]))
                score = (round(square, 2), p0.DistanceTo(p1))
                if best is None or score > best[0]:
                    best = (score, p0, p1, face, kind, d, w, h, width_dir, direction)
    if best is None:
        raise ValueError(u"не знайшов, де мережа тут входить у бетон через пласку грань")
    _, p0, p1, (reference, face_point, normal), kind, d, w, h, width_dir, direction = best
    u = _reference_direction(normal, width_dir)
    v = normal.CrossProduct(u).Normalize()
    points = _section_points(p0, p1, direction, d, w, h, width_dir)
    coords = [((p - face_point).DotProduct(u), (p - face_point).DotProduct(v)) for p in points]
    cfg = og.settings()
    clearance = 2 * float(cfg["rect_clearance_mm"])
    plan = {"mep": mep, "link": link, "element": element, "reference": reference, "normal": normal,
            "ref_dir": u, "p0": p0, "p1": p1, "kind": kind,
            "angle_deg": math.degrees(math.acos(min(1.0, abs(direction.DotProduct(normal)))))}
    if d:   # round network: the circle around both end sections
        centre = ((p0 - face_point).DotProduct(u) + (p1 - face_point).DotProduct(u)) / 2.0, \
                 ((p0 - face_point).DotProduct(v) + (p1 - face_point).DotProduct(v)) / 2.0
        radius = max(math.hypot(a - centre[0], b - centre[1]) for a, b in coords)
        need = gc.to_mm(2 * radius)
        plan["centre"] = centre
        types = op.opening_types(doc, {"pipe_family": cfg["pipe_family"],
                                       "diameter_parameters": [u"Diameter", u"GeneralDiameter"]})
        if chosen is not None:
            types = chosen.round_types(kind)
        fitting = [(dd, s) for dd, s in types if dd > need + 0.5] if kind == u"pipe" or chosen is not None else []
        if fitting:
            plan.update(family=cfg["pipe_family"], symbol=fitting[0][1], size=u"Ø%.0f" % fitting[0][0], round=True)
        else:   # a round duct, or a pipe bigger than the biggest round type: a square opening
            side = og._round_up(need + clearance, float(cfg["rect_round_mm"]))
            family = cfg["tray_family"] if kind == u"tray" else cfg["duct_family"]
            plan.update(family=family, type=RECT_TYPES[u"tray" if kind == u"tray" else u"duct"],
                        size=u"%.0fx%.0f" % (side, side), width=side, height=side, round=False)
    else:
        a_lo, a_hi = min(a for a, _ in coords), max(a for a, _ in coords)
        b_lo, b_hi = min(b for _, b in coords), max(b for _, b in coords)
        plan["centre"] = ((a_lo + a_hi) / 2.0, (b_lo + b_hi) / 2.0)
        step = float(cfg["rect_round_mm"])
        width = og._round_up(gc.to_mm(a_hi - a_lo) + clearance, step)
        height = og._round_up(gc.to_mm(b_hi - b_lo) + clearance, step)
        family = cfg["tray_family"] if kind == u"tray" else cfg["duct_family"]
        plan.update(family=family, type=RECT_TYPES[u"tray" if kind == u"tray" else u"duct"],
                    size=u"%.0fx%.0f" % (width, height), width=width, height=height, round=False)
    if chosen is not None and not plan["round"]:
        plan["symbol"] = chosen.rect_symbol(kind)
        plan["family"] = plan["symbol"].FamilyName
    plan["point"] = face_point + u.Multiply(plan["centre"][0]) + v.Multiply(plan["centre"][1])
    fallback = abs((p1 - p0).DotProduct(normal))
    plan["depth"] = _thickness(solids, plan["point"], normal, fallback)
    # a network that lies in the concrete, or crosses it so obliquely the opening would be huge, is not
    # an opening place: say why instead
    if gc.to_mm(plan["depth"]) > MAX_DEPTH_MM:
        raise ValueError(u"мережа лежить у бетоні (понад %.0f мм углиб) — отвір тут не ставлю" % MAX_DEPTH_MM)
    network = max(d or 0, w or 0, h or 0)
    opening = max(float(x) for x in plan["size"].replace(u"Ø", u"").split(u"x"))
    if opening > MAX_GROWTH * network + 200:
        raise ValueError(u"мережа йде надто навскіс (%.0f°): отвір вийшов би %s для мережі %.0f мм"
                         % (plan["angle_deg"], plan["size"], network))
    return plan


def _place_planned(doc, plan, workset_id, comment):
    symbol = plan.get("symbol")
    if symbol is None:
        symbol = _symbols(doc).get((plan["family"], plan["type"]))
        if symbol is None:
            raise ValueError(u"немає типу %s : %s" % (plan["family"], plan["type"]))
    if not symbol.IsActive:
        symbol.Activate()
    instance = doc.Create.NewFamilyInstance(plan["reference"], plan["point"], plan["ref_dir"], symbol)
    if plan["round"]:
        _set(instance, u"H", plan["depth"])
    else:
        _set(instance, u"Width", gc.to_ft(plan["width"]))
        _set(instance, u"Highet", gc.to_ft(plan["height"]))
        _set(instance, u"Depth", plan["depth"])
    if workset_id is not None:
        instance.get_Parameter(DB.BuiltInParameter.ELEM_PARTITION_PARAM).Set(workset_id.IntegerValue)
    instance.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS).Set(comment[:250])
    return instance


def _check_here(doc, instance, plan):
    """None when the opening is on the linked face and holds the network where it is in the concrete."""
    if instance.HostFace is None:
        return u"отвір не на грані лінку"
    bb = instance.get_BoundingBox(None)
    if bb is None:
        return u"отвір без геометрії"
    box = gc.Box(bb.Min, bb.Max).expanded(gc.to_ft(20))
    if not (box.contains(plan["p0"]) and box.contains(plan["p1"])):
        return u"отвір не охоплює мережу в бетоні"
    return None


def _boxes_named(doc, name, clash):
    """Clash Region boxes of a navigator place: Mark = its name and around its box."""
    area = gc.Box(DB.XYZ(*clash["min"]), DB.XYZ(*clash["max"])).expanded(gc.to_ft(gc.REGION_MARGIN_MM + 50))
    found = []
    for instance in DB.FilteredElementCollector(doc).OfClass(DB.FamilyInstance):
        if instance.Symbol.FamilyName != gc.REGION_FAMILY:
            continue
        mark = instance.get_Parameter(DB.BuiltInParameter.ALL_MODEL_MARK)
        bb = instance.get_BoundingBox(None)
        if mark is not None and mark.AsString() == name and bb is not None and area.contains((bb.Min + bb.Max) * 0.5):
            found.append(instance.Id)
    return found


def place_here(doc):
    """«Opening Here»: an opening at the place the Clash Navigator shows now (each clash of a group), its Clash Region
    box deleted and the place marked done in the navigator. One undo step. Returns
    (name, [(plan, instance id)], [(clash, reason)], boxes deleted). Nothing changes when no opening fits."""
    results = gc.load_results()
    if not results or results.get("document") != doc.Title:
        raise ValueError(u"Навігатор зараз не для цієї моделі.")
    name, target, label = gc.current_item(results)
    if target is None:
        raise ValueError(u"Спершу відкрийте місце в Clash Navigator («Next» або «List»).")
    clashes = target.get("members") or [target]
    cfg = og.settings()
    placed, failed = [], []
    transaction = _start(doc, u"Отвір тут: %s" % name)
    try:
        workset_id = op._workset_id(doc, cfg["workset"]) if doc.IsWorkshared else None
        for clash in clashes:
            try:
                plan = plan_here(doc, clash)
                note = clash.get("note") or label
                instance = _place_planned(doc, plan, workset_id, u"%s %s, %s, %s #%d" % (
                    HERE_PREFIX, name, note, plan["mep"].Category.Name, gc.id_int(plan["mep"].Id)))
                doc.Regenerate()
                problem = _check_here(doc, instance, plan)
                if problem:
                    doc.Delete(instance.Id)
                    raise ValueError(problem)
                op.set_floor_marks(doc, [gc.id_int(instance.Id)])
                placed.append((plan, gc.id_int(instance.Id)))
            except Exception as error:
                failed.append((clash, u"%s" % error))
        deleted = 0
        if placed and not failed:
            from System.Collections.Generic import List
            ids = _boxes_named(doc, name, target)
            if ids:
                doc.Delete(List[DB.ElementId](ids))
            deleted = len(ids)
        if placed:
            transaction.Commit()
        else:
            transaction.RollBack()
    except Exception:
        transaction.RollBack()
        raise
    if placed and not failed:
        target["resolved"] = True
        target["openings"] = [value for _, value in placed]
        group = results["clashes"][results["current"]]
        if group is not target and all(m.get("resolved") for m in group.get("members") or []):
            group["resolved"] = True
        gc.save_results(results)
    return name, placed, failed, deleted


# ---------------------------------------------------------------- openings close together: places to review

def _element_box(doc, value, links_by_title, source):
    """Box (host coordinates) of an opening of the model (source host*) or of a linked model (source = its title)."""
    if source.startswith(u"host"):
        element = doc.GetElement(gc.make_id(value))
        bb = element.get_BoundingBox(None) if element is not None else None
        return gc.Box(bb.Min, bb.Max) if bb is not None else None
    link = links_by_title.get(source)
    if link is None:
        return None
    element = link.GetLinkDocument().GetElement(gc.make_id(value))
    bb = element.get_BoundingBox(None) if element is not None else None
    if bb is None:
        return None
    t = link.GetTotalTransform()
    return gc.Box.of_points([t.OfPoint(DB.XYZ(x, y, z)) for x in (bb.Min.X, bb.Max.X) for y in (bb.Min.Y, bb.Max.Y)
                             for z in (bb.Min.Z, bb.Max.Z)])


def _box_gap(a, b):
    dx = max(a.lo.X - b.hi.X, b.lo.X - a.hi.X, 0.0)
    dy = max(a.lo.Y - b.hi.Y, b.lo.Y - a.hi.Y, 0.0)
    dz = max(a.lo.Z - b.hi.Z, b.lo.Z - a.hi.Z, 0.0)
    return math.sqrt(dx * dx + dy * dy + dz * dz)


def _smallest_gap(doc, members, near, by_title):
    """Smallest clear distance (mm) between the boxes of the new openings of a place, and from them to the boxes
    of their existing neighbours; 0 when they touch or overlap. None when not measurable."""
    news = [b for b in (_element_box(doc, value, by_title, u"host") for _, value in members) if b is not None]
    olds = [b for b in (_element_box(doc, n["id"], by_title, n["source"]) for n in near) if b is not None]
    gaps = [_box_gap(news[i], news[j]) for i in range(len(news)) for j in range(i + 1, len(news))]
    gaps += [_box_gap(a, b) for a in news for b in olds]
    return gc.to_mm(min(gaps)) if gaps else None


def close_places(doc, data):
    """Places to review where the placed openings (data["placed_openings"]) are closer than cluster_gap_mm:
    one per group of new openings, one per new opening next to an existing one (when not in a group).
    Only places where the placed openings are closer than close_gap_mm (user, 2026-12-11).
    Openings deleted since are left out. Returns entries sorted by level: "openings" = ids in the model to show,
    "text", "level", and the box ("min", "max")."""
    gap = int(data["settings"]["cluster_gap_mm"])
    limit = float(og.settings().get("close_gap_mm", og.DEFAULTS["close_gap_mm"]))
    opening_of = dict((p["mep_id"], p["opening_id"]) for p in data.get("placed_openings", []))
    links = dict((gc.id_int(l.Id), l) for l in DB.FilteredElementCollector(doc).OfClass(DB.RevitLinkInstance))
    by_title = dict((l.GetLinkDocument().Title, l) for l in links.values() if l.GetLinkDocument() is not None)
    order = dict((l, i) for i, l in enumerate(data.get("level_order", [])))
    groups, single = {}, []
    for record in data["missing"]:
        value = opening_of.get(record["mep_id"])
        if value is None or doc.GetElement(gc.make_id(value)) is None:
            continue
        if record.get("cluster"):
            groups.setdefault(record["cluster"], []).append((record, value))
        elif record.get("near_existing"):
            single.append([(record, value)])
    entries = []
    for members in list(groups.values()) + single:
        near = [n for record, _ in members for n in record.get("near_existing", [])]
        if len(members) < 2 and not near:
            continue
        box = None
        for _, value in members:
            b = _element_box(doc, value, by_title, u"host")
            box = b if box is None else box.union(b)
        for n in near:
            b = _element_box(doc, n["id"], by_title, n["source"])
            if b is not None:
                box = box.union(b)
        clear = _smallest_gap(doc, members, near, by_title)
        if clear is None or clear >= limit:   # measured on the placed openings, not on the plan
            continue
        # the box: the new opening of a group or with the nearest neighbour first
        record, value = members[0]
        opening = doc.GetElement(gc.make_id(value))
        sizes = u", ".join(sorted(set(r["planned"]["size"] for r, _ in members)))
        between = u", зазор %.0f мм" % clear if clear is not None else u", ближче %d мм" % gap
        if len(members) > 1:
            note = u"%d %s %s%s" % (len(members), u"нові отвори" if len(members) < 5 else u"нових отворів",
                                  sizes, between)
            if near:
                note += u" + поруч із наявним"
        else:
            note = u"новий отвір %s біля наявного (%s)%s" % (sizes, u", ".join(sorted(set(
                u"модель" if n["source"].startswith(u"host") else n["source"] for n in near))), between)
        a = {"source": u"host", "link_id": None, "id": value, "category": opening.Category.Name,
             "type": op._type_name(opening.Symbol), "size": record["planned"]["size"], "workset": u"",
             "system": record.get("system", u""), "network": None}
        shown = []
        for v in [v for _, v in members] + [n["id"] for n in near if n["source"].startswith(u"host")]:
            if v not in shown:
                shown.append(v)
        highlight = shown + [r["mep_id"] for r, _ in members]
        entries.append({"a": a, "b": _side_structure(links[record["link_id"]], record),
                        "min": [box.lo.X, box.lo.Y, box.lo.Z], "max": [box.hi.X, box.hi.Y, box.hi.Z],
                        "depth_mm": 0, "volume_cm3": 0.0, "kind": u"through", "count": 1, "close": True,
                        "highlight": highlight, "openings": shown, "level": record["level"], "text": note,
                        "note": u"%s, %s" % (note, record["level"]),
                        "_order": (order.get(record["level"], 99), 0 if len(members) > 1 else 1)})
    entries.sort(key=lambda e: e["_order"])
    for e in entries:
        e.pop("_order")
    return entries


def latest_report(doc):
    """The newest Missing Openings report of this model that holds placed openings, or None."""
    import glob, json, io as _io, os
    folder = os.path.join(og.CASES_DIR, og.gc_safe(doc.Title), "openings-gap")
    for path in sorted(glob.glob(os.path.join(folder, "*.json")), reverse=True):
        with _io.open(path, encoding="utf-8") as f:
            data = json.loads(f.read())
        if data.get("placed_openings"):
            return path, data
    return None, None


def remove_close_places(doc):
    """Takes the close-openings places (an earlier version put them in the navigator) out of the Clash Navigator
    list and deletes their boxes. Returns (places removed, boxes deleted)."""
    results = gc.load_results()
    if not results or results.get("document") != doc.Title:
        return 0, 0
    close = [c for c in results["clashes"] if c.get("close")]
    ids = [gc.make_id(c["region"]) for c in close if c.get("region") and doc.GetElement(gc.make_id(c["region"]))]
    if ids:
        from System.Collections.Generic import List
        transaction = _start(doc, u"Близькі отвори: прибрати куби")
        try:
            doc.Delete(List[DB.ElementId](ids))
            transaction.Commit()
        except Exception:
            transaction.RollBack()
            raise
    if close:
        current = results["clashes"][results["current"]] if 0 <= results.get("current", -1) < len(results["clashes"]) else None
        results["clashes"] = [c for c in results["clashes"] if not c.get("close")]
        results["current"] = results["clashes"].index(current) if current in results["clashes"] else -1
        results["current_member"] = -1
        gc.save_results(results)
    return len(close), len(ids)


# ---------------------------------------------------------------- a schedule of the openings this tool placed

SCHEDULE_NAME = u"Нові отвори (auto)"
SCHEDULE_FIELDS = (   # (built-in parameter or shared parameter id of these families, column title)
    (DB.BuiltInParameter.ELEM_CATEGORY_PARAM, u"Категорія"),
    (DB.BuiltInParameter.ELEM_FAMILY_AND_TYPE_PARAM, u"Сімейство і тип"),
    (2418598, u"Reported Length"),      # shared, as in the project's own opening schedules
    (2418599, u"Reported Width"),
    (2418609, u"Diameter"),
    (DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS, u"Comments"),
    (DB.BuiltInParameter.ELEM_PARTITION_PARAM, u"Workset"),
)


def create_schedule(doc):
    """Multi-category schedule of the openings placed by Fill Openings / Opening Here (Comments start with
    "auto-"); an earlier one of the same name is replaced. Returns (schedule, missing column titles)."""
    from System.Collections.Generic import List
    transaction = _start(doc, u"Специфікація нових отворів")
    try:
        old = [v.Id for v in DB.FilteredElementCollector(doc).OfClass(DB.ViewSchedule) if v.Name == SCHEDULE_NAME]
        if old:
            doc.Delete(List[DB.ElementId](old))
        schedule = DB.ViewSchedule.CreateSchedule(doc, DB.ElementId.InvalidElementId)
        schedule.Name = SCHEDULE_NAME
        definition = schedule.Definition
        by_id = {}
        for field in definition.GetSchedulableFields():
            if field.FieldType == DB.ScheduleFieldType.Instance or field.FieldType == DB.ScheduleFieldType.ElementType:
                by_id.setdefault(gc.id_int(field.ParameterId), field)
        added, missing = {}, []
        for key, title in SCHEDULE_FIELDS:
            value = int(key)
            field = by_id.get(value)
            if field is None:
                missing.append(title)
                continue
            added[title] = definition.AddField(field)
            added[title].ColumnHeading = title
        comments = added.get(u"Comments")
        if comments is None:
            raise ValueError(u"у специфікації немає поля Comments")
        definition.AddFilter(DB.ScheduleFilter(comments.FieldId, DB.ScheduleFilterType.BeginsWith, u"auto-"))
        for title in (u"Категорія", u"Сімейство і тип"):
            if title in added:
                definition.AddSortGroupField(DB.ScheduleSortGroupField(added[title].FieldId))
        definition.IsItemized = True
        definition.ShowGrandTotal = True
        definition.ShowGrandTotalCount = True
        transaction.Commit()
    except Exception:
        transaction.RollBack()
        raise
    return schedule, missing
