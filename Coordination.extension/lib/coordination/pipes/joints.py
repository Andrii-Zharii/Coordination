# -*- coding: utf-8 -*-
"""Fix Joints: re-join badly connected fittings of one pipe network.

Handled now: an *orphan outlet* - a tee / mechanical-T outlet whose two run connectors are not
connected to anything, left next to (or a little off) the main pipe it was on, usually after the
main was moved. Its branch belonged to a sprinkler head straight along the branch direction.

For every orphan:
- the main = a pipe of the run size, parallel, whose axis passes within align_tolerance_mm of it;
- the head = a sprinkler whose connector lies on the branch line (within the tolerance), up to
  head_reach_mm away;
- if the main already has a fitting there with a branch the same way (a duplicate, also when the
  orphan floats on the free end of a nipple from it), the branch is rebuilt from that fitting;
  otherwise a tee is cut into the main (family from the pipe type's routing preferences) and the
  head keeps its offset from the orphan;
- one straight pipe of the branch size joins the tee to the head (the head is moved onto the line,
  a few mm at most); the orphan and the stubs / nipples on the branch line are deleted.

plan() only reads the model; apply() changes it (call inside a transaction).
"""
from System.Collections.Generic import List
from pyrevit.api import DB

from coordination import mep

MM = 1.0 / 304.8
PARALLEL = 0.999


def _id(element):
    return mep.element_id_value(element.Id)


def _manager(element):
    if isinstance(element, DB.MEPCurve):
        return element.ConnectorManager
    if isinstance(element, DB.FamilyInstance) and element.MEPModel is not None:
        return element.MEPModel.ConnectorManager
    return None


def ends(element):
    manager = _manager(element)
    if manager is None:
        return []
    return [c for c in manager.Connectors if c.ConnectorType == DB.ConnectorType.End]


def _neighbours(connector, element):
    if not connector.IsConnected:
        return []
    return [r.Owner for r in connector.AllRefs
            if r.Owner is not None and r.Owner.Id != element.Id and not isinstance(r.Owner, DB.MEPSystem)]


def _direction(connector):
    return connector.CoordinateSystem.BasisZ


def _diameter(connector):
    return connector.Radius * 2.0


def _top(element):
    while isinstance(element, DB.FamilyInstance) and element.SuperComponent is not None:
        element = element.SuperComponent
    return element


def _system_type(element):
    p = element.get_Parameter(DB.BuiltInParameter.RBS_PIPING_SYSTEM_TYPE_PARAM)
    return p.AsElementId() if p is not None and p.HasValue else DB.ElementId.InvalidElementId


def split_run(fitting):
    """(run connectors (2), branch connectors) of a tee-like fitting, or None."""
    cs = ends(fitting)
    if len(cs) < 3:
        return None
    for i in range(len(cs)):
        for j in range(i + 1, len(cs)):
            a, b = cs[i], cs[j]
            if abs(_diameter(a) - _diameter(b)) < 1 * MM and _direction(a).DotProduct(_direction(b)) < -PARALLEL:
                return [a, b], [c for k, c in enumerate(cs) if k not in (i, j)]
    return None


def _line_distance(point, origin, direction):
    v = point - origin
    along = v.DotProduct(direction)
    return (v - direction * along).GetLength(), along


class Fix(object):
    """One orphan fitting and how it is re-joined."""

    def __init__(self, orphan, main, point, branch_dir, branch_d, head, head_conn, existing, junk, shift=None):
        self.shift = shift            # move of the head with the orphan onto the main (insert case)
        self.orphan = orphan          # fitting to delete
        self.main = main              # pipe to cut (insert) or None (existing fitting is used)
        self.point = point            # branch start on the main axis
        self.branch_dir = branch_dir
        self.branch_d = branch_d
        self.head = head
        self.head_conn = head_conn
        self.existing = existing      # fitting already on the main with a free branch, or None
        self.junk = junk              # ids of stubs / nipples on the branch line to delete
        how = u"гілка від наявного трійника %d" % _id(existing) if existing is not None \
            else u"новий трійник у трубі %d" % _id(main)
        self.text = u"трійник-сирота %d → %s, труба до зрошувача %d" % (_id(orphan), how, _id(head))

    def describe(self):
        return self.text


def _main_pipe(doc, fitting, run, tol):
    """The pipe of the run size the orphan sits on, and the point on its axis."""
    origin = fitting.Location.Point
    axis = _direction(run[0])
    d = _diameter(run[0])
    reach = DB.XYZ(tol + d, tol + d, tol + d)
    box = DB.BoundingBoxIntersectsFilter(DB.Outline(origin - reach, origin + reach))
    best = None
    for pipe in DB.FilteredElementCollector(doc).OfClass(DB.Plumbing.Pipe).WherePasses(box):
        if abs(pipe.Diameter - d) > 1 * MM:
            continue
        curve = pipe.Location.Curve
        if not isinstance(curve, DB.Line) or abs(curve.Direction.DotProduct(axis)) < PARALLEL:
            continue
        dist, along = _line_distance(origin, curve.GetEndPoint(0), curve.Direction)
        if dist > tol or along < -d or along > curve.Length + d:
            continue
        if best is None or dist < best[0]:
            best = (dist, pipe, curve.GetEndPoint(0) + curve.Direction * along, along, curve.Length)
    return best


def _head_on_line(doc, start, direction, tol, reach, skip):
    """Nearest sprinkler whose connector is on the line start + t * direction (0 < t <= reach)."""
    far = start + direction * reach
    lo = DB.XYZ(min(start.X, far.X) - tol, min(start.Y, far.Y) - tol, min(start.Z, far.Z) - tol)
    hi = DB.XYZ(max(start.X, far.X) + tol, max(start.Y, far.Y) + tol, max(start.Z, far.Z) + tol)
    best = None
    collector = (DB.FilteredElementCollector(doc).OfCategory(DB.BuiltInCategory.OST_Sprinklers)
                 .WhereElementIsNotElementType().WherePasses(DB.BoundingBoxIntersectsFilter(DB.Outline(lo, hi))))
    for head in collector:
        if _id(head) in skip:
            continue
        for c in ends(head):
            dist, along = _line_distance(c.Origin, start, direction)
            if dist <= tol and 0 < along <= reach and (best is None or along < best[0]):
                best = (along, head, c)
    return best


def _branch_junk(doc, start, direction, length, d, tol, keep):
    """Pipes of the branch size and small fittings lying on the branch segment (old nipples, stubs)."""
    junk = set()
    lo_pt, hi_pt = start, start + direction * length
    lo = DB.XYZ(min(lo_pt.X, hi_pt.X) - tol, min(lo_pt.Y, hi_pt.Y) - tol, min(lo_pt.Z, hi_pt.Z) - tol)
    hi = DB.XYZ(max(lo_pt.X, hi_pt.X) + tol, max(lo_pt.Y, hi_pt.Y) + tol, max(lo_pt.Z, hi_pt.Z) + tol)
    flt = DB.BoundingBoxIntersectsFilter(DB.Outline(lo, hi))
    for pipe in DB.FilteredElementCollector(doc).OfClass(DB.Plumbing.Pipe).WherePasses(flt):
        if _id(pipe) in keep or pipe.Diameter > d + 1 * MM:
            continue
        curve = pipe.Location.Curve
        ok = True
        for k in (0, 1):
            dist, along = _line_distance(curve.GetEndPoint(k), start, direction)
            if dist > tol or along < -tol or along > length + tol:
                ok = False
        if ok:
            junk.add(_id(pipe))
    return junk


def plan(doc, ids, settings=None):
    """Fixes for the orphan fittings among ids (pipes, fittings, nested parts). Returns (fixes, notes)."""
    cfg = (settings or {}).get("fix_joints", {})
    tol = float(cfg.get("align_tolerance_mm", 40)) * MM
    reach = float(cfg.get("head_reach_mm", 1500)) * MM
    fixes, notes, seen = [], [], set()
    for i in ids:
        element = doc.GetElement(DB.ElementId(i))
        if element is None:
            continue
        element = _top(element)
        if _id(element) in seen or not isinstance(element, DB.FamilyInstance):
            continue
        seen.add(_id(element))
        parts = split_run(element)
        if parts is None:
            continue
        run, branches = parts
        if any(c.IsConnected for c in run) or len(branches) != 1:
            continue
        branch = branches[0]
        bdir = _direction(branch)
        origin = element.Location.Point
        main, existing, shift = None, None, None
        found = _main_pipe(doc, element, run, tol)
        if found is not None:
            _, main, point, along, length = found
            existing = _fitting_on(main, point, bdir, tol, element)
            if existing is None:
                if along < 2 * main.Diameter or along > length - 2 * main.Diameter:
                    notes.append(u"трійник-сирота %d: надто близько до кінця труби %d" % (_id(element), _id(main)))
                    continue
                shift = point - origin          # the orphan's place on the main; the head keeps its offset
        else:
            existing = _fitting_below(doc, element, bdir, _diameter(branch), tol)
            if existing is None:
                notes.append(u"трійник-сирота %d: поруч немає ні труби його розміру, ні патрубка під ним"
                             % _id(element))
                continue
        branch_start = point if existing is None else split_run(existing)[1][0].Origin
        head = _head_on_line(doc, branch_start, bdir, tol, reach, seen)
        if head is None:
            notes.append(u"трійник-сирота %d: на лінії відгалуження немає зрошувача" % _id(element))
            continue
        _, head_el, head_conn = head
        span = (head_conn.Origin - branch_start).DotProduct(bdir)
        keep = set([_id(main)]) if main is not None else set()
        junk = _branch_junk(doc, branch_start - bdir * tol, bdir, span + 2 * tol, _diameter(branch), tol, keep)
        fixes.append(Fix(element, None if existing is not None else main, branch_start, bdir, _diameter(branch),
                          head_el, head_conn, existing, junk, shift))
        seen.add(_id(head_el))
    return fixes, notes


def _fitting_on(main, point, bdir, tol, orphan):
    """A fitting joined to an end of the main whose branch starts on the branch line at point."""
    for c in ends(main):
        for other in _neighbours(c, main):
            if not isinstance(other, DB.FamilyInstance) or other.Id == orphan.Id:
                continue
            parts = split_run(other)
            if parts is None or len(parts[1]) != 1:
                continue
            ob = parts[1][0]
            if _direction(ob).DotProduct(bdir) > PARALLEL and _line_distance(ob.Origin, point, bdir)[0] <= tol:
                return other
    return None


def _fitting_below(doc, orphan, bdir, d, tol):
    """The orphan floats on the free end of a nipple: the fitting at the nipple's other end."""
    origin = orphan.Location.Point
    reach = DB.XYZ(tol + d, tol + d, tol + d)
    box = DB.BoundingBoxIntersectsFilter(DB.Outline(origin - reach, origin + reach))
    for pipe in DB.FilteredElementCollector(doc).OfClass(DB.Plumbing.Pipe).WherePasses(box):
        if abs(pipe.Diameter - d) > 1 * MM:
            continue
        curve = pipe.Location.Curve
        if not isinstance(curve, DB.Line) or abs(curve.Direction.DotProduct(bdir)) < PARALLEL:
            continue
        free = [c for c in ends(pipe) if not c.IsConnected and c.Origin.DistanceTo(origin) <= tol + d]
        if not free:
            continue
        for c in ends(pipe):
            for other in _neighbours(c, pipe):
                parts = split_run(other) if isinstance(other, DB.FamilyInstance) else None
                if parts is not None and len(parts[1]) == 1 and \
                        _direction(parts[1][0]).DotProduct(bdir) > PARALLEL:
                    return other
    return None


def _new_pipe(doc, like, start, end, diameter):
    pipe = DB.Plumbing.Pipe.Create(doc, _system_type(like), like.PipeType.Id, like.ReferenceLevel.Id, start, end)
    pipe.get_Parameter(DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM).Set(diameter)
    pipe.get_Parameter(DB.BuiltInParameter.ELEM_PARTITION_PARAM).Set(like.WorksetId.IntegerValue)
    return pipe


def _piece_at(doc, main, point):
    """The piece of the (possibly already cut) main whose segment holds point."""
    def holds(pipe):
        curve = pipe.Location.Curve
        dist, along = _line_distance(point, curve.GetEndPoint(0), curve.Direction)
        return dist < 1 * MM and 0 < along < curve.Length
    if main.IsValidObject and holds(main):
        return main
    reach = DB.XYZ(main.Diameter, main.Diameter, main.Diameter)
    box = DB.BoundingBoxIntersectsFilter(DB.Outline(point - reach, point + reach))
    for pipe in DB.FilteredElementCollector(doc).OfClass(DB.Plumbing.Pipe).WherePasses(box):
        if abs(pipe.Diameter - main.Diameter) < 1 * MM and holds(pipe):
            return pipe
    raise ValueError(u"труба під трійником-сиротою вже не проходить через точку вставки")


def _near(element, point):
    return min(ends(element), key=lambda c: c.Origin.DistanceTo(point))


def apply(doc, fix):
    """Re-joins one orphan. Returns the ids of the new elements."""
    like = fix.main
    if like is None:   # the main the existing fitting sits on (its widest pipe)
        like = max([o for c in ends(fix.existing) for o in _neighbours(c, fix.existing)
                    if isinstance(o, DB.Plumbing.Pipe)], key=lambda p: p.Diameter)
    delete = set(fix.junk) | set([_id(fix.orphan)])
    doc.Delete(List[DB.ElementId]([DB.ElementId(i) for i in delete if doc.GetElement(DB.ElementId(i)) is not None]))
    doc.Regenerate()
    # head: with the orphan onto the main (insert), then exactly onto the branch line
    if fix.shift is not None and fix.shift.GetLength() > 0.01 * MM:
        DB.ElementTransformUtils.MoveElement(doc, fix.head.Id, fix.shift)
        doc.Regenerate()
    target = _near(fix.head, fix.point + fix.branch_dir * 1.0).Origin
    dist, along = _line_distance(target, fix.point, fix.branch_dir)
    on_line = fix.point + fix.branch_dir * along
    if dist > 0.01 * MM:
        DB.ElementTransformUtils.MoveElement(doc, fix.head.Id, on_line - target)
        doc.Regenerate()
    head_conn = _near(fix.head, on_line)
    branch = _new_pipe(doc, like, fix.point, head_conn.Origin, fix.branch_d)
    doc.Regenerate()
    _near(branch, head_conn.Origin).ConnectTo(head_conn)
    new = [_id(branch)]
    if fix.existing is not None:
        _near(branch, fix.point).ConnectTo(_near(fix.existing, fix.point))
    else:
        main = _piece_at(doc, fix.main, fix.point)   # an earlier fix may have cut this main already
        other = doc.GetElement(DB.Plumbing.PlumbingUtils.BreakCurve(doc, main.Id, fix.point))
        doc.Regenerate()
        fix.main = main
        # the tee family comes from the pipe type's routing preferences (changing the family of an
        # MEP fitting afterwards is an error in Revit)
        tee = doc.Create.NewTeeFitting(_near(fix.main, fix.point), _near(other, fix.point), _near(branch, fix.point))
        doc.Regenerate()
        fix.text += u" [%s]" % tee.Symbol.Family.Name
        p = tee.get_Parameter(DB.BuiltInParameter.ELEM_PARTITION_PARAM)
        if p is not None and not p.IsReadOnly:
            p.Set(like.WorksetId.IntegerValue)
        new += [_id(other), _id(tee)]
    return new


def loose(doc, ids):
    """Ids among ids (still in the model) with a free connector."""
    out = []
    for i in ids:
        e = doc.GetElement(DB.ElementId(i))
        if e is not None and any(not c.IsConnected for c in ends(e)):
            out.append(i)
    return out
