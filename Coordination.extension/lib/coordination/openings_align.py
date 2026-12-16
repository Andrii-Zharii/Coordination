# -*- coding: utf-8 -*-
"""Openings that do not match the concrete they stand in: they stick out of the slab / wall or do not reach through it
(user, 2026-12-16). It happens when the structure of the link moved or changed its thickness after the opening was
placed: the opening keeps its old place, its «Elevation from Level» is read-only and «Offset from Host» moves nothing.

find()  - read-only: the openings of the level that differ from the concrete by more than concrete_fit_mm.
align() - makes the opening as deep as the concrete and puts it on its face, one undo step. Three ways, the mildest first:
          depth   : the host face is right, only the depth changes;
          plane   : the opening stands on its own reference plane, the plane moves;
          replace : the same opening is placed again on the concrete of today, with its parameters and tags
                    (new ID; dimensions to the old one are lost), because Revit cannot give an instance another host.
"""
from pyrevit import DB

from coordination import openings_fill as fill
from coordination import openings_gap as og
from coordination.clash import core as gc

# what a vertical (slab) and a horizontal (wall) opening can stand in
SLAB_BICS = (DB.BuiltInCategory.OST_Floors, DB.BuiltInCategory.OST_StructuralFoundation,
             DB.BuiltInCategory.OST_StructuralFraming)
WALL_BICS = (DB.BuiltInCategory.OST_Walls, DB.BuiltInCategory.OST_StructuralFraming,
             DB.BuiltInCategory.OST_StructuralColumns)
DEPTH_NAMES = (u"Depth", u"GeneralDepth", u"H")
REACH_MM = 2000.0        # concrete is looked for this far from the middle of the opening
RING_MM = 40.0           # the concrete is cut at the opening itself: looked for this far outside its edge
FACE_MM = 15.0           # families draw their body up to this far over the host face: that is not sticking out
MIN_OVERLAP = 0.3        # less of the opening in the concrete than this: it belongs to something else
WAYS = {u"depth": u"змінити глибину", u"plane": u"зсунути опорну площину",
        u"replace": u"поставити заново: новий ID, марки переносяться"}


def _axis(element):
    """(index of the axis, normal of the host face) or None for an opening that is not square to the axes."""
    n = element.GetTransform().BasisZ
    values = (n.X, n.Y, n.Z)
    k = max(range(3), key=lambda i: abs(values[i]))
    return (k, n) if abs(values[k]) > 0.999 else None


def _get(p, k):
    return (p.X, p.Y, p.Z)[k]


def _with(p, k, value):
    v = [p.X, p.Y, p.Z]
    v[k] = value
    return DB.XYZ(*v)


def _box(element):
    bb = element.get_BoundingBox(None)
    return gc.Box(bb.Min, bb.Max)


def _span(element, axis):
    """(low, high) of the opening along its axis, measured from the host face and not from the body drawn over it."""
    k, normal = axis
    box = _box(element)
    ends = [_get(box.lo, k), _get(box.hi, k)]
    host = 1 if _get(normal, k) > 0 else 0
    face = _get(element.GetTransform().Origin, k)
    if abs(face - ends[host]) <= gc.to_ft(FACE_MM):
        ends[host] = face
    return ends


def concrete(link, element, categories, max_mm, cache):
    """(low, high, linked element at the low end, at the high end): the concrete along the axis of the opening, or None.
    Of all the concrete there (also neighbours that touch, such as two slabs) the piece that fits the opening best.
    Longer than max_mm: the opening stands along a wall, that is not its thickness. cache: {linked id: solids} of one run."""
    axis = _axis(element)
    if axis is None:
        return None
    k = axis[0]
    box = _box(element)
    mid, reach = box.center(), gc.to_ft(REACH_MM)
    lo, hi = _span(element, axis)
    zone = gc.Box(_with(box.lo, k, _get(mid, k) - reach), _with(box.hi, k, _get(mid, k) + reach)).expanded(gc.to_ft(RING_MM))
    transform = link.GetTotalTransform()
    back = transform.Inverse
    a, b = back.OfPoint(zone.lo), back.OfPoint(zone.hi)
    outline = DB.Outline(DB.XYZ(min(a.X, b.X), min(a.Y, b.Y), min(a.Z, b.Z)),
                         DB.XYZ(max(a.X, b.X), max(a.Y, b.Y), max(a.Z, b.Z)))
    bodies = []
    for bic in (SLAB_BICS if k == 2 else WALL_BICS):
        if int(bic) not in categories:
            continue
        for linked in (DB.FilteredElementCollector(link.GetLinkDocument()).OfCategory(bic).WhereElementIsNotElementType()
                       .WherePasses(DB.BoundingBoxIntersectsFilter(outline))):
            if gc.is_real(linked):
                key = gc.id_int(linked.Id)
                if key not in cache:
                    cache[key] = gc.element_solids(linked, transform)
                bodies.append((linked, cache[key]))
    others = [i for i in range(3) if i != k]
    points = [mid]
    for i in others:
        for side in (box.lo, box.hi):
            out = gc.to_ft(RING_MM) * (1 if side is box.hi else -1)
            points.append(_with(mid, i, _get(side, i) + out))
    best = None
    for point in points:
        line = DB.Line.CreateBound(_with(point, k, _get(mid, k) - reach), _with(point, k, _get(mid, k) + reach))
        pieces = []
        for linked, solids in bodies:
            for solid in solids:
                try:
                    hits = solid.IntersectWithCurve(line, DB.SolidCurveIntersectionOptions())
                except Exception:
                    continue
                for n in range(hits.SegmentCount):
                    ends = sorted(_get(hits.GetCurveSegment(n).GetEndPoint(i), k) for i in (0, 1))
                    pieces.append((ends[0], ends[1], linked, linked))
        pieces.sort(key=lambda p: p[0])
        joined = []
        for p in pieces:   # neighbours that touch are one thickness too
            if joined and p[0] - joined[-1][1] < gc.to_ft(2):
                last = joined[-1]
                joined[-1] = (last[0], max(last[1], p[1]), last[2], p[3] if p[1] > last[1] else last[3])
            else:
                joined.append(p)
        for p in pieces + joined:
            common = min(hi, p[1]) - max(lo, p[0])
            if common < MIN_OVERLAP * (hi - lo) or gc.to_mm(p[1] - p[0]) > max_mm:
                continue
            fit = common / (max(hi, p[1]) - min(lo, p[0]))
            if best is None or fit > best[0] + 1e-6:
                best = (fit, p)
        if best is not None:   # the middle is enough, the ring only when there is a hole in the concrete
            break
    return best[1] if best is not None else None


def _way(element, piece, axis, tolerance):
    k, normal = axis
    host = 1 if _get(normal, k) > 0 else 0   # the end of the host face
    off = piece[host] - _span(element, axis)[host]
    if abs(off) <= tolerance:
        return u"depth", off
    if isinstance(element.Host, DB.ReferencePlane):
        return u"plane", off
    return u"replace", off


def _text(values):
    """values: mm the opening sticks out (+) or is short (-) at its two ends."""
    out = [v for v in values if v > 0.5]
    short = [-v for v in values if v < -0.5]
    parts = []
    if out:
        parts.append(u"виступає з бетону на %s мм" % u" і ".join(u"%.0f" % v for v in out))
    if short:
        parts.append(u"не доходить на %s мм" % u" і ".join(u"%.0f" % v for v in short))
    return u", ".join(parts)


def find(doc, link, openings, categories, record, cfg, progress=None):
    """Rows of the list. openings: openings_check.Opening; record(opening) -> the common fields of a row;
    categories: built-in categories of the link; cfg: settings of openings_check."""
    result, cache = [], {}
    bics = set(int(c) for c in categories)
    for number, opening in enumerate(openings):
        if progress is not None and number % 10 == 0:
            progress(number, len(openings))
        row = check(link, doc.GetElement(gc.make_id(opening.id)), bics, cfg, cache)
        if row is not None:
            result.append(dict(record(opening), **row))
    result.sort(key=lambda r: (r["doubtful"], -r["off_mm"]))   # the clear ones first
    return result



def check(link, element, bics, cfg, cache):
    """{note, off_mm, way, doubtful} when the opening differs from the concrete, else None (also without concrete)."""
    axis = _axis(element)
    piece = concrete(link, element, bics, cfg["max_concrete_mm"], cache) if axis is not None else None
    if piece is None:
        return None
    lo, hi = _span(element, axis)
    ends = (gc.to_mm(piece[0] - lo), gc.to_mm(hi - piece[1]))
    worst = max(abs(v) for v in ends)
    if worst <= cfg["concrete_fit_mm"]:
        return None
    way = _way(element, piece, axis, gc.to_ft(cfg["concrete_fit_mm"]))[0]
    return {"note": _text(ends), "off_mm": round(worst), "way": way, "doubtful": worst > cfg["concrete_doubt_mm"]}



# ---------------------------------------------------------------- changes the model

def _set_depth(element, value):
    for name in DEPTH_NAMES:
        param = element.LookupParameter(name)
        if param is not None and not param.IsReadOnly and param.StorageType == DB.StorageType.Double:
            param.Set(value)
            return
    raise ValueError(u"у родини «%s» немає параметра глибини" % element.Symbol.FamilyName)


def _on_plane(doc, plane):
    return [e for e in DB.FilteredElementCollector(doc).OfClass(DB.FamilyInstance)
            if isinstance(e.Host, DB.ReferencePlane) and e.Host.Id == plane.Id]


def neighbours(doc, element):
    """IDs of the other openings on the same reference plane: they move together with it."""
    if not isinstance(element.Host, DB.ReferencePlane):
        return []
    return [gc.id_int(e.Id) for e in _on_plane(doc, element.Host) if e.Id != element.Id]


def tags_and_dimensions(element):
    return (list(element.GetDependentElements(DB.ElementClassFilter(DB.IndependentTag))),
            list(element.GetDependentElements(DB.ElementClassFilter(DB.Dimension))))


def _replace(doc, link, old, piece, axis):
    """The same opening on the face of the concrete of today. Returns the new instance; the old one is deleted."""
    k, normal = axis
    box = _box(old)
    top = _get(normal, k) > 0
    start = _with(old.GetTransform().Origin, k, piece[1] if top else piece[0])
    end = _with(start, k, piece[0] if top else piece[1])
    face = fill.entry_face(link, piece[3] if top else piece[2], start, end)
    if face is None:
        raise ValueError(u"не знайшов пласкої грані бетону")
    if face[2].DotProduct(normal) < 0.99:
        raise ValueError(u"грань бетону повернута інакше, ніж отвір")
    new = doc.Create.NewFamilyInstance(face[0], start, old.GetTransform().BasisX, old.Symbol)
    skip = (int(DB.BuiltInParameter.ELEM_FAMILY_PARAM), int(DB.BuiltInParameter.ELEM_TYPE_PARAM),
            int(DB.BuiltInParameter.ELEM_FAMILY_AND_TYPE_PARAM), int(DB.BuiltInParameter.INSTANCE_ELEVATION_PARAM),
            int(DB.BuiltInParameter.INSTANCE_FREE_HOST_OFFSET_PARAM))
    for source in old.Parameters:
        if source.IsReadOnly or not source.HasValue or gc.id_int(source.Id) in skip:
            continue
        target = new.get_Parameter(source.Definition)
        if target is None or target.IsReadOnly:
            continue
        kind = source.StorageType
        value = (source.AsDouble() if kind == DB.StorageType.Double else source.AsInteger() if kind == DB.StorageType.Integer
                 else source.AsElementId() if kind == DB.StorageType.ElementId else source.AsString())
        try:
            target.Set(value)
        except Exception:
            pass   # the check of the box below tells when it matters
    tags = tags_and_dimensions(old)[0]
    doc.Regenerate()
    for tag_id in tags:
        tag = doc.GetElement(tag_id)
        copy = DB.IndependentTag.Create(doc, tag.GetTypeId(), tag.OwnerViewId, DB.Reference(new), tag.HasLeader,
                                        tag.TagOrientation, tag.TagHeadPosition)
        copy.TagHeadPosition = tag.TagHeadPosition
    doc.Delete(old.Id)
    return new


def _align_one(doc, link, element, bics, cfg, cache):
    """Returns the instance that stands there now."""
    axis = _axis(element)
    limit_mm = cfg["concrete_fit_mm"]
    piece = concrete(link, element, bics, cfg["max_concrete_mm"], cache) if axis is not None else None
    if piece is None:
        raise ValueError(u"тут немає бетону вибраного лінка")
    k = axis[0]
    before = _box(element)
    way, off = _way(element, piece, axis, gc.to_ft(limit_mm))
    if way == u"plane":
        for other in [doc.GetElement(gc.make_id(i)) for i in neighbours(doc, element)]:   # the plane may move only when all its openings need the same
            other_axis = _axis(other)
            other_piece = concrete(link, other, bics, cfg["max_concrete_mm"], cache) if other_axis is not None else None
            if other_piece is None or abs(_way(other, other_piece, other_axis, 0.0)[1] - off) > gc.to_ft(limit_mm):
                way = u"replace"
                break
    if way == u"plane":
        DB.ElementTransformUtils.MoveElement(doc, element.Host.Id, _with(DB.XYZ.Zero, k, off))
    if way == u"replace":
        element = _replace(doc, link, element, piece, axis)
    _set_depth(element, piece[1] - piece[0])
    doc.Regenerate()
    after = _box(element)
    for i in range(3):   # read back: on the concrete along the axis, at the same place and size across it
        want = (piece[0], piece[1]) if i == k else (_get(before.lo, i), _get(before.hi, i))
        now = _span(element, axis) if i == k else (_get(after.lo, i), _get(after.hi, i))
        slack = gc.to_ft(max(limit_mm, 2.0))
        if abs(now[0] - want[0]) > slack or abs(now[1] - want[1]) > slack:
            raise ValueError(u"після вирівнювання отвір стоїть не так, як розраховано")
    return element


def align(doc, link, ids, categories, cfg):
    """One undo step. Returns ({old id: id now}, {old id: reason})."""
    done, failed, cache = {}, {}, {}
    bics = set(int(c) for c in categories)
    transaction = fill._start(doc, u"Вирівняти отвори по бетону: %d" % len(ids))
    try:
        for value in ids:
            element = doc.GetElement(gc.make_id(value))
            if element is None:
                failed[value] = u"отвору вже немає"
                continue
            step = DB.SubTransaction(doc)
            step.Start()
            try:
                if check(link, element, bics, cfg, cache) is None:   # moved together with its plane
                    done[value] = value
                else:
                    done[value] = gc.id_int(_align_one(doc, link, element, bics, cfg, cache).Id)
                step.Commit()
            except Exception as error:
                step.RollBack()
                failed[value] = u"%s" % error
        if done:
            if transaction.Commit() != DB.TransactionStatus.Committed:
                raise ValueError(u"Revit не прийняв зміни")
        else:
            transaction.RollBack()
    except Exception:
        if transaction.HasStarted() and not transaction.HasEnded():
            transaction.RollBack()
        raise
    return done, failed
