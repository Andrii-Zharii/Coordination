# -*- coding: utf-8 -*-
"""Fix Joints: re-join badly connected pipes and sprinkler heads inside a zone.

The zone is a box (a rectangle drawn on a plan with the plan's view range, the section box of a
3D view, or the extents of the selection). Only the host model is changed.

0. Head beside its own drop (checked first) - a head with a free up / down connector and a vertical
   pipe of its system ending at it, joined to the network at its far end (that end within
   drop_shift_mm of the head in plan, the free end within drop_gap_mm of the connector's height).
   The pipe stays, strictly vertical through its joined end; the head moves across onto it (its
   height kept), the pipe's free end goes to the head's connector and they are joined.

1. Detached sprinkler head - a head that is not joined to a network: alone, or with a short stub,
   an orphan tee or a nipple hanging on it (its whole connected group has at most DETACHED_MAX
   elements). The pipe it belongs to stays where it is; the head comes to it:
   - the main = a pipe of the same system type (any size), across the head's branch direction,
     whose axis passes within head_main_distance_mm of the head in plan; two different pipes there,
     none, or a pipe that ends before the head -> reported, nothing changed;
   - the head moves across the pipe onto its axis line (its place along the pipe is kept);
   - height: the absolute level of the connected heads on the same pipe nearby (the nearest
     ones); lower when the slab / beam above is lower there (keeping the smallest gap those heads
     have); higher when the nipple from the tee would be shorter than min_nipple_mm;
   - a tee is cut into the pipe under the head (family from the pipe type's routing preferences)
     or the fitting already there is used, and one straight pipe joins it to the head;
   - the stubs, orphan fittings and nipples on that line are deleted;
   - if the new head / pipe clashes with another network (the last 'Clash у зоні' settings), the
     head is tried a little lower and a little along the pipe; if nothing works the place is
     reported and left unchanged.

2. Offset ends - two free connectors of the same size facing each other, out of line by up to
   align_offset_mm and at most align_gap_mm apart: the smaller side (its run up to the next bend,
   Move Set, heads included) is moved onto the other's axis - pipes stay straight - and the ends
   are joined (pipe + pipe: a union from the routing preferences; pipe + fitting: directly).

plan() only reads the model; each fix's apply() changes it (call inside a transaction).
"""
from System.Collections.Generic import List
from pyrevit.api import DB

from coordination import mep
from coordination.pipes import move_set

MM = 1.0 / 304.8
PARALLEL = 0.999
ACROSS = 0.05                 # |cos| below this: the pipe runs across the branch direction
DETACHED_MAX = 8              # a head's connected group up to this size is "detached"
STRUCTURE = (DB.BuiltInCategory.OST_Floors, DB.BuiltInCategory.OST_StructuralFraming,
             DB.BuiltInCategory.OST_StructuralFoundation)


# --- small helpers ------------------------------------------------------------------------

def _id(element):
    return mep.element_id_value(element.Id)


def _el(doc, i):
    return doc.GetElement(DB.ElementId(i))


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


def _all_neighbours(element):
    out = []
    for c in ends(element):
        out += _neighbours(c, element)
    return out


def _direction(connector):
    return connector.CoordinateSystem.BasisZ


def _diameter(connector):
    """Diameter of a round connector; -1 for rectangular / oval ones (ducts, trays)."""
    if connector.Shape != DB.ConnectorProfileType.Round:
        return -1.0
    return connector.Radius * 2.0


def _system_type(element):
    p = element.get_Parameter(DB.BuiltInParameter.RBS_PIPING_SYSTEM_TYPE_PARAM)
    return p.AsElementId() if p is not None and p.HasValue else DB.ElementId.InvalidElementId


def _classification(doc, pipe):
    """System classification name of a pipe's system type, e.g. 'FireProtectWet'."""
    st = doc.GetElement(_system_type(pipe))
    return str(st.SystemClassification) if st is not None else u""


def _same_system(doc, head, conn, pipe):
    """The pipe belongs to the head's system: the same System Type, or - for a head that is not
    joined yet (no system type) - the same classification as its connector (fire protection)."""
    stype = _system_type(head)
    if stype != DB.ElementId.InvalidElementId:
        return _system_type(pipe) == stype
    wanted = str(conn.PipeSystemType)
    got = _classification(doc, pipe)
    if wanted.startswith("FireProtect") or wanted in ("UndefinedSystemType", "Global", "OtherPipe"):
        return got.startswith("FireProtect")
    return got == wanted


def _is_head(element):
    return element.Category is not None and \
        element.Category.Id.IntegerValue == int(DB.BuiltInCategory.OST_Sprinklers)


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


def _box(points, pad):
    return DB.BoundingBoxIntersectsFilter(DB.Outline(
        DB.XYZ(min(p.X for p in points) - pad, min(p.Y for p in points) - pad, min(p.Z for p in points) - pad),
        DB.XYZ(max(p.X for p in points) + pad, max(p.Y for p in points) + pad, max(p.Z for p in points) + pad)))


def _near(element, point):
    return min(ends(element), key=lambda c: c.Origin.DistanceTo(point))


def _move(doc, ids, vector):
    if vector.GetLength() > 0.01 * MM and ids:
        DB.ElementTransformUtils.MoveElements(doc, List[DB.ElementId]([DB.ElementId(i) for i in ids]), vector)
        doc.Regenerate()


def _new_pipe(doc, like, start, end, diameter):
    pipe = DB.Plumbing.Pipe.Create(doc, _system_type(like), like.PipeType.Id, like.ReferenceLevel.Id, start, end)
    pipe.get_Parameter(DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM).Set(diameter)
    pipe.get_Parameter(DB.BuiltInParameter.ELEM_PARTITION_PARAM).Set(like.WorksetId.IntegerValue)
    return pipe


def _set_end(pipe, connector_origin, new_point):
    """Moves the pipe end that is at connector_origin to new_point (the other end stays)."""
    curve = pipe.Location.Curve
    a, b = curve.GetEndPoint(0), curve.GetEndPoint(1)
    if a.DistanceTo(connector_origin) < b.DistanceTo(connector_origin):
        pipe.Location.Curve = DB.Line.CreateBound(new_point, b)
    else:
        pipe.Location.Curve = DB.Line.CreateBound(a, new_point)


class Zone(object):
    """Axis-aligned box in host coordinates (feet)."""

    def __init__(self, lo, hi):
        self.lo = lo
        self.hi = hi

    def contains(self, p):
        return (self.lo.X <= p.X <= self.hi.X and self.lo.Y <= p.Y <= self.hi.Y and
                self.lo.Z <= p.Z <= self.hi.Z)

    def filter(self):
        return DB.BoundingBoxIntersectsFilter(DB.Outline(self.lo, self.hi))


class Ceilings(object):
    """Bottom of the structure (slabs, beams) above a point, from the loaded links."""

    def __init__(self, doc):
        self.links = []
        for link in DB.FilteredElementCollector(doc).OfClass(DB.RevitLinkInstance):
            ldoc = link.GetLinkDocument()
            if ldoc is not None:
                self.links.append((ldoc, link.GetTotalTransform()))

    def above(self, point):
        best = None
        for ldoc, t in self.links:
            lp = t.Inverse.OfPoint(point)
            column = DB.BoundingBoxIntersectsFilter(DB.Outline(DB.XYZ(lp.X - 0.01, lp.Y - 0.01, lp.Z),
                                                               DB.XYZ(lp.X + 0.01, lp.Y + 0.01, lp.Z + 15.0)))
            for bic in STRUCTURE:
                for e in DB.FilteredElementCollector(ldoc).OfCategory(bic).WhereElementIsNotElementType().WherePasses(column):
                    bb = e.get_BoundingBox(None)
                    if bb is None or bb.Min.Z < lp.Z:
                        continue
                    z = t.OfPoint(DB.XYZ(lp.X, lp.Y, bb.Min.Z)).Z
                    if best is None or z < best:
                        best = z
        return best


# --- 0. heads beside their own drop -----------------------------------------------------------

class DropFix(object):
    """A head with a free connector and its own vertical pipe (drop) whose free end is at the head,
    joined to the network at its far end. The pipe stays (made strictly vertical over / under its far
    end), the head moves across - its height is kept - and the pipe end goes to its connector."""

    def __init__(self, head, pipe, free_origin, fixed, shift, ctx):
        self.head = head
        self.pipe = pipe
        self.free_origin = free_origin    # the pipe's free end (at the head)
        self.fixed = fixed                # the pipe's joined end: the drop's axis goes through it
        self.ctx = ctx
        self.ids = set([_id(head), _id(pipe)])
        conn = ends(head)[0]
        size = u""
        if abs(_diameter(conn) - pipe.Diameter) > 1 * MM:
            size = u", Ø труби %.0f / зрошувача %.0f" % (pipe.Diameter / MM, _diameter(conn) / MM)
        self.text = u"зрошувач %d → своя вертикальна труба %d: зсув %.0f мм, кінець труби %+.0f мм%s" % (
            _id(head), _id(pipe), shift / MM, (conn.Origin.Z - free_origin.Z) / MM, size)

    def describe(self):
        return self.text

    def apply(self, doc):
        conn = ends(self.head)[0]
        if conn.IsConnected:
            raise ValueError(u"зрошувач уже з'єднаний")
        free = [c for c in ends(self.pipe) if not c.IsConnected]
        if not free:
            raise ValueError(u"у труби %d немає вільного кінця" % _id(self.pipe))
        # the head across, onto the vertical through the pipe's joined end; its height stays
        _move(doc, [_id(self.head)], DB.XYZ(self.fixed.X - conn.Origin.X, self.fixed.Y - conn.Origin.Y, 0))
        conn = ends(self.head)[0]
        target = DB.XYZ(self.fixed.X, self.fixed.Y, conn.Origin.Z)
        # the pipe from its joined end straight down / up to the head's connector
        _set_end(self.pipe, min(free, key=lambda c: c.Origin.DistanceTo(conn.Origin)).Origin, target)
        doc.Regenerate()
        end = _near(self.pipe, target)
        if end.IsConnected or end.Origin.DistanceTo(conn.Origin) > 0.5 * MM:
            raise ValueError(u"кінець труби %d не став на з'єднувач зрошувача" % _id(self.pipe))
        end.ConnectTo(conn)
        doc.Regenerate()
        if not conn.IsConnected:
            raise ValueError(u"Revit не з'єднав трубу %d зі зрошувачем %d" % (_id(self.pipe), _id(self.head)))
        made = [_id(self.head), _id(self.pipe)]
        hits = self.ctx["clashes"](doc, made)
        if hits:
            self.text += u"; увага, клеш з %s" % u", ".join(hits[:3])
        return made


def _plan_drops(doc, zone, cfg, notes):
    """Heads with a free vertical connector and a vertical pipe of their system ending at them."""
    shift_max, gap_max = cfg["drop_shift"], cfg["drop_gap"]
    found = []                            # (distance, head, pipe, free end, joined end)
    heads = DB.FilteredElementCollector(doc).OfCategory(DB.BuiltInCategory.OST_Sprinklers) \
        .WhereElementIsNotElementType().WherePasses(zone.filter())
    for head in heads:
        if not zone.contains(head.Location.Point):
            continue
        cs = ends(head)
        if len(cs) != 1 or cs[0].IsConnected:
            continue
        conn = cs[0]
        cdir = _direction(conn)           # out of the head, towards its pipe
        if abs(cdir.Z) < PARALLEL:
            continue                      # sidewall heads: not a vertical drop
        p = conn.Origin
        flt = _box([p, p + cdir * (gap_max + 1.0)], shift_max + gap_max)
        options = []
        for pipe in DB.FilteredElementCollector(doc).OfClass(DB.Plumbing.Pipe).WherePasses(flt):
            curve = pipe.Location.Curve
            if not isinstance(curve, DB.Line) or not _same_system(doc, head, conn, pipe):
                continue
            pe = ends(pipe)
            free = [c for c in pe if not c.IsConnected]
            if len(pe) != 2 or len(free) != 1:
                continue                  # joined at both ends, or a loose piece
            e = free[0].Origin
            f = [c for c in pe if c.IsConnected][0].Origin
            if (f - e).Normalize().DotProduct(cdir) < cfg["drop_steep"]:
                continue                  # not a drop going away from the head
            if f.Z * cdir.Z - p.Z * cdir.Z < cfg["min_nipple"]:
                continue                  # its joined end is not beyond the head's connector
            shift = DB.XYZ(f.X - p.X, f.Y - p.Y, 0).GetLength()
            if shift > shift_max or DB.XYZ(e.X - p.X, e.Y - p.Y, 0).GetLength() > shift_max:
                continue
            if abs(e.Z - p.Z) > gap_max:
                continue
            options.append((shift + abs(e.Z - p.Z), head, pipe, e, f))
        options.sort(key=lambda x: x[0])
        if len(options) > 1 and options[1][0] - options[0][0] < cfg["tol"]:
            notes.append(u"зрошувач %d: біля нього дві вертикальні труби (%d і %d) — не зрозуміло, яка його" % (
                _id(head), _id(options[0][2]), _id(options[1][2])))
            found.append((-1, head, None, None, None))      # reported: the other cases leave it alone
            continue
        found += options
    fixes, heads_taken, pipes_taken, skipped = [], set(), set(), set()
    for dist, head, pipe, e, f in sorted(found, key=lambda x: x[0]):
        if pipe is None:
            skipped.add(_id(head))
            continue
        if _id(head) in heads_taken or _id(head) in skipped or _id(pipe) in pipes_taken:
            continue
        shift = DB.XYZ(f.X - ends(head)[0].Origin.X, f.Y - ends(head)[0].Origin.Y, 0).GetLength()
        fixes.append(DropFix(head, pipe, e, f, shift, cfg))
        heads_taken.add(_id(head))
        pipes_taken.add(_id(pipe))
    return fixes, heads_taken | skipped


# --- 1. detached heads -------------------------------------------------------------------

def _group(head):
    """The elements joined to the head (itself included), or None when it is part of a network."""
    seen = {_id(head): head}
    queue = [head]
    while queue:
        e = queue.pop()
        for o in _all_neighbours(e):
            if _id(o) in seen:
                continue
            seen[_id(o)] = o
            if len(seen) > DETACHED_MAX:
                return None
            queue.append(o)
    return seen


def _branch_offset(main, axis_point, bdir):
    """How far from the pipe axis a tee's branch connector sits (from tees already on this pipe)."""
    for c in ends(main):
        for other in _neighbours(c, main):
            parts = split_run(other) if isinstance(other, DB.FamilyInstance) else None
            if parts is not None and len(parts[1]) == 1 and _direction(parts[1][0]).DotProduct(bdir) > PARALLEL:
                run = parts[0][0]
                return (parts[1][0].Origin - run.Origin).DotProduct(bdir)
    return main.Diameter / 2.0 + 25 * MM


def _fitting_on(main, point, bdir, tol):
    """A fitting joined to an end of the main whose branch starts on the line point + t * bdir."""
    for c in ends(main):
        for other in _neighbours(c, main):
            if not isinstance(other, DB.FamilyInstance):
                continue
            parts = split_run(other)
            if parts is None or len(parts[1]) != 1:
                continue
            ob = parts[1][0]
            if _direction(ob).DotProduct(bdir) > PARALLEL and _line_distance(ob.Origin, point, bdir)[0] <= tol:
                return other
    return None


class HeadFix(object):
    """A detached head and the pipe it is joined to."""

    def __init__(self, head, main, axis_point, axis_dir, bdir, target_loc, branch_d, existing, junk, ctx, why):
        self.head = head
        self.main = main
        self.axis_point = axis_point      # on the main's axis under / over the head
        self.axis_dir = axis_dir
        self.bdir = bdir                  # from the pipe to the head
        self.target_loc = target_loc      # new head location point
        self.branch_d = branch_d
        self.existing = existing          # fitting already on the main with its branch on the line
        self.junk = junk                  # ids to delete (stubs, orphan fittings, nipples)
        self.ctx = ctx
        self.ids = set([_id(head)]) | set(junk)
        move = target_loc - head.Location.Point
        how = u"наявний трійник %d" % _id(existing) if existing is not None else u"новий трійник"
        self.text = u"зрошувач %d → труба %d (%s): зсув %.0f мм, відмітка %+.0f мм%s%s" % (
            _id(head), _id(main), how, (move - bdir * move.DotProduct(bdir)).GetLength() / MM,
            move.DotProduct(bdir) / MM, (u", " + why) if why else u"",
            (u", видалити %d зайвих" % len(junk)) if junk else u"")

    def describe(self):
        return self.text

    def _build(self, doc, lift, slide):
        """Joins the head with it moved by lift (along the branch) and slide (along the pipe)."""
        like = self.main
        doc.Delete(List[DB.ElementId]([DB.ElementId(i) for i in self.junk if _el(doc, i) is not None]))
        doc.Regenerate()
        axis = self.axis_point + self.axis_dir * slide
        loc = self.target_loc + self.bdir * lift + self.axis_dir * slide
        _move(doc, [_id(self.head)], loc - self.head.Location.Point)
        head_conn = ends(self.head)[0]
        # the connector exactly onto the branch line
        dist, along = _line_distance(head_conn.Origin, axis, self.bdir)
        _move(doc, [_id(self.head)], axis + self.bdir * along - head_conn.Origin)
        head_conn = ends(self.head)[0]
        made = []
        if self.existing is not None and slide == 0:
            start = split_run(self.existing)[1][0].Origin
            branch = _new_pipe(doc, like, start, head_conn.Origin, self.branch_d)
            doc.Regenerate()
            _near(branch, start).ConnectTo(_near(self.existing, start))
            made.append(_id(branch))
        else:
            main = _piece_at(doc, self.main, axis)
            branch = _new_pipe(doc, like, axis, head_conn.Origin, self.branch_d)
            other = doc.GetElement(DB.Plumbing.PlumbingUtils.BreakCurve(doc, main.Id, axis))
            doc.Regenerate()
            tee = doc.Create.NewTeeFitting(_near(main, axis), _near(other, axis), _near(branch, axis))
            doc.Regenerate()
            p = tee.get_Parameter(DB.BuiltInParameter.ELEM_PARTITION_PARAM)
            if p is not None and not p.IsReadOnly:
                p.Set(like.WorksetId.IntegerValue)
            made += [_id(branch), _id(tee)]
            self.tee_family = tee.Symbol.Family.Name
        _near(branch, head_conn.Origin).ConnectTo(head_conn)
        doc.Regenerate()
        made.append(_id(self.head))
        bad = loose(doc, made)
        if bad:
            raise ValueError(u"лишилися вільні з'єднання: %s" % u", ".join(str(i) for i in bad))
        return made

    def apply(self, doc):
        attempts = [(0, 0)]
        step = self.ctx["step"]
        for k in (1, 2):
            attempts.append((-k * step, 0))
            if self.existing is None:      # the tee already there cannot slide
                attempts += [(0, k * 2 * step), (0, -k * 2 * step)]
        last = None
        for lift, slide in attempts:
            sub = DB.SubTransaction(doc)
            sub.Start()
            try:
                if lift and not self._lift_ok(lift):
                    raise ValueError(u"патрубок не влазить")
                made = self._build(doc, lift, slide)
                hits = self.ctx["clashes"](doc, made)
                if hits:
                    raise ValueError(u"клеш з %s" % u", ".join(hits[:3]))
                sub.Commit()
                if lift or slide:
                    self.text += u"; через клеш зрошувач %s" % (
                        (u"опущено на %.0f мм" % (-lift / MM)) if lift else (u"зсунуто вздовж труби на %.0f мм" % (slide / MM)))
                if getattr(self, "tee_family", None):
                    self.text += u" [%s]" % self.tee_family
                return made
            except Exception as error:
                if sub.GetStatus() == DB.TransactionStatus.Started:
                    sub.RollBack()
                last = error
        raise ValueError(u"не вдалося малими зсувами: %s" % last)

    def _lift_ok(self, lift):
        """A lift (negative = towards the pipe) keeps the minimal nipple."""
        conn_along = self.ctx["conn_along"] + lift
        return conn_along >= self.ctx["branch_offset"] + self.ctx["min_nipple"]


def _piece_at(doc, main, point):
    """The piece of the (possibly already cut) main whose segment holds point, away from its ends."""
    def holds(pipe):
        curve = pipe.Location.Curve
        dist, along = _line_distance(point, curve.GetEndPoint(0), curve.Direction)
        return dist < 1 * MM and pipe.Diameter < along < curve.Length - pipe.Diameter
    if main.IsValidObject and holds(main):
        return main
    for pipe in DB.FilteredElementCollector(doc).OfClass(DB.Plumbing.Pipe).WherePasses(_box([point], main.Diameter)):
        if abs(pipe.Diameter - main.Diameter) < 1 * MM and holds(pipe):
            return pipe
    raise ValueError(u"під зрошувачем немає місця для трійника на трубі")


def _branch_junk(doc, start, direction, length, d, tol, keep):
    """Pipes of the branch size lying on the branch segment, and fittings joined to nothing near it."""
    junk = set()
    end = start + direction * length
    flt = _box([start, end], tol)
    for pipe in DB.FilteredElementCollector(doc).OfClass(DB.Plumbing.Pipe).WherePasses(flt):
        if _id(pipe) in keep or pipe.Diameter > d + 1 * MM:
            continue
        curve = pipe.Location.Curve
        ok = True
        for k in (0, 1):
            dist, along = _line_distance(curve.GetEndPoint(k), start, direction)
            if dist > tol or along < -tol or along > length + tol:
                ok = False
        if ok and not [o for o in _all_neighbours(pipe) if _id(o) not in keep and not isinstance(o, DB.FamilyInstance)]:
            junk.add(_id(pipe))
    fittings = DB.FilteredElementCollector(doc).OfCategory(DB.BuiltInCategory.OST_PipeFitting) \
        .WhereElementIsNotElementType().WherePasses(flt)
    for f in fittings:
        if f.SuperComponent is not None or _id(f) in keep:
            continue
        if ends(f) and not [c for c in ends(f) if c.IsConnected]:
            junk.add(_id(f))
    return junk


def _neighbour_heads(doc, main_line, axis_dir, bdir, around, tol, skip):
    """Joined heads on the same pipe line nearby: [(distance along the pipe, head)], nearest first."""
    reach = 10.0 / 0.3048
    flt = _box([around - axis_dir * reach, around + axis_dir * reach], 2.0)
    out = []
    for h in DB.FilteredElementCollector(doc).OfCategory(DB.BuiltInCategory.OST_Sprinklers) \
            .WhereElementIsNotElementType().WherePasses(flt):
        if _id(h) in skip:
            continue
        cs = ends(h)
        if not cs or not cs[0].IsConnected or _direction(cs[0]).DotProduct(bdir) > -PARALLEL:
            continue
        if _group(h) is not None:
            continue                      # detached itself (with a stub): not a reference
        v = cs[0].Origin - main_line
        along = v.DotProduct(axis_dir)
        side = v - axis_dir * along
        lateral = (side - bdir * side.DotProduct(bdir)).GetLength()
        if lateral <= tol:
            out.append((abs(along - (around - main_line).DotProduct(axis_dir)), h))
    out.sort(key=lambda x: x[0])
    return out


def _plan_heads(doc, zone, cfg, notes, ceilings, skip=()):
    fixes, taken = [], set(skip)
    heads = DB.FilteredElementCollector(doc).OfCategory(DB.BuiltInCategory.OST_Sprinklers) \
        .WhereElementIsNotElementType().WherePasses(zone.filter())
    for head in heads:
        if _id(head) in taken or not zone.contains(head.Location.Point):
            continue
        cs = ends(head)
        if len(cs) != 1:
            continue
        group = _group(head)
        if group is None:
            continue                      # joined to a network
        conn = cs[0]
        bdir = -_direction(conn)          # from the pipe to the head
        p = conn.Origin
        d_branch = _diameter(conn)
        # pipes across the branch direction near the head
        lines = []
        dist_max = cfg["main_distance"]
        flt = _box([p, p - bdir * 2.0], dist_max + 0.5)
        for pipe in DB.FilteredElementCollector(doc).OfClass(DB.Plumbing.Pipe).WherePasses(flt):
            if _id(pipe) in group:
                continue
            if not _same_system(doc, head, conn, pipe):
                continue
            curve = pipe.Location.Curve
            if not isinstance(curve, DB.Line) or abs(curve.Direction.DotProduct(bdir)) > ACROSS:
                continue
            o, axis = curve.GetEndPoint(0), curve.Direction
            v = p - o
            along = v.DotProduct(axis)
            side = v - axis * along
            height = side.DotProduct(bdir)                       # head above the pipe (along the branch)
            lateral = (side - bdir * height).GetLength()
            if lateral > dist_max or height <= 0:
                continue
            lines.append((lateral, pipe, o, axis, along, curve.Length, height))
        # pieces of one straight pipe count once
        distinct = []
        for ln in sorted(lines, key=lambda x: x[0]):
            same = [x for x in distinct if abs(x[3].DotProduct(ln[3])) > PARALLEL and
                    _line_distance(ln[2], x[2], x[3])[0] < 2 * MM]
            if same:
                same[0][7].append(ln)
            else:
                distinct.append(list(ln) + [[ln]])
        if not distinct:
            notes.append(u"зрошувач %d: у межах %.0f мм немає труби, до якої його приєднати" % (_id(head), dist_max / MM))
            continue
        if len(distinct) > 1:
            notes.append(u"зрошувач %d: поруч дві труби (%d і %d) — не зрозуміло, до якої приєднувати" % (
                _id(head), _id(distinct[0][1]), _id(distinct[1][1])))
            continue
        pieces = distinct[0][7]
        lateral, main, o, axis, along, length, height = pieces[0][:7]
        axis_point = o + axis * along             # under / over the head on the pipe's axis line
        main_line = o
        # the tee: one already there with its branch on this line, or a new one in the piece under the head
        existing = None
        for x in pieces:
            existing = existing or _fitting_on(x[1], axis_point, bdir, cfg["tol"])
        if existing is None:
            inside = [x for x in pieces if 0 <= x[4] <= x[5]]
            if not inside:
                notes.append(u"зрошувач %d: труба %d закінчується раніше, ніж доходить до нього" % (
                    _id(head), _id(pieces[0][1])))
                continue
            lateral, main, o, axis, along, length, height = inside[0][:7]
            if along < 2 * main.Diameter or along > length - 2 * main.Diameter:
                notes.append(u"зрошувач %d: під ним біля кінця труби %d немає місця для трійника" % (
                    _id(head), _id(main)))
                continue
        offset = _branch_offset(main, axis_point, bdir) if existing is None else \
            (split_run(existing)[1][0].Origin - axis_point).DotProduct(bdir)
        # height: as the joined heads nearby on this pipe
        loc = head.Location.Point
        conn_off = p - loc                                   # connector relative to the location point
        why = []
        near = _neighbour_heads(doc, main_line, axis, bdir, axis_point, dist_max, taken | set(group.keys()))
        level = loc.DotProduct(bdir)
        if near:
            levels = sorted(h.Location.Point.DotProduct(bdir) for _, h in near[:3])
            level = levels[len(levels) // 2]
            why.append(u"висота як у зрошувачів %s" % u", ".join(str(_id(h)) for _, h in near[:3]))
        # across onto the axis, at that level
        across = (loc - axis_point) - axis * (loc - axis_point).DotProduct(axis)
        across = across - bdir * across.DotProduct(bdir)
        target = loc - across + bdir * (level - loc.DotProduct(bdir))
        # the nipple must fit
        conn_along = (target + conn_off - axis_point).DotProduct(bdir)
        need = offset + cfg["min_nipple"] - conn_along
        if need > 0.5 * MM:
            if need > cfg["max_raise"]:
                notes.append(u"зрошувач %d: треба підняти на %.0f мм, дозволено до %.0f мм" % (
                    _id(head), need / MM, cfg["max_raise"] / MM))
                continue
            target = target + bdir * need
            conn_along += need
            why.append(u"піднято на %.0f мм, щоб влазив патрубок" % (need / MM))
        # not into the slab / beam above (upright heads)
        if bdir.Z > 0.7:
            # measured from the head's insertion point: the families' boxes are not the real head
            ceiling = ceilings.above(target + conn_off)
            if ceiling is not None:
                gap = cfg["slab_gap"]
                gaps = []
                for _, h in near[:3]:
                    c2 = ceilings.above(ends(h)[0].Origin)
                    if c2 is not None:
                        gaps.append(c2 - h.Location.Point.Z)
                if gaps:
                    gap = max(min(gaps), 0.0)
                top = target.Z
                if top > ceiling - gap:
                    drop = top - (ceiling - gap)
                    if conn_along - drop < offset + cfg["min_nipple"]:
                        notes.append(u"зрошувач %d: між трубою %d і плитою / балкою над ним не вміщається" % (
                            _id(head), _id(main)))
                        continue
                    target = target - bdir * drop
                    conn_along -= drop
                    why.append(u"опущено на %.0f мм під плиту" % (drop / MM))
        span = max(conn_along, 0.0) + cfg["tol"]
        keep = set(_id(x[1]) for x in pieces)
        if existing is not None:
            keep.add(_id(existing))
        junk = set(group.keys()) - set([_id(head)])
        junk |= _branch_junk(doc, axis_point - bdir * cfg["tol"], bdir, span + cfg["tol"], d_branch, cfg["tol"],
                             keep | set([_id(head)]))
        ctx = dict(cfg)
        ctx["conn_along"] = conn_along
        ctx["branch_offset"] = offset
        fixes.append(HeadFix(head, main, axis_point, axis, bdir, target, d_branch, existing, junk, ctx,
                             u"; ".join(why)))
        taken.add(_id(head))
    return fixes


# --- 2. offset ends ------------------------------------------------------------------------

class OffsetFix(object):
    """A pipe end and the connector it should meet, a few mm out of line."""

    def __init__(self, pipe, other, other_origin, lateral, gap, settings):
        self.pipe = pipe
        self.other = other
        self.other_origin = other_origin
        self.lateral = lateral        # move that puts the pipe end on the other's axis
        self.gap = gap
        self.settings = settings
        kind = u"трубою" if isinstance(other, DB.Plumbing.Pipe) else u"фітингом"
        self.text = u"труба %d зміщена на %.1f мм від з'єднання з %s %d (зазор %.0f мм)" % (
            _id(pipe), lateral.GetLength() / MM, kind, _id(other), gap / MM)
        self.ids = set([_id(pipe), _id(other)])

    def describe(self):
        return self.text

    def _run(self, pipe, vector):
        """[(ids, part)]: what moves with pipe for the vertical and the horizontal part of vector."""
        groups = []
        for mode, part in (("vertical", DB.XYZ(0, 0, vector.Z)), ("horizontal", DB.XYZ(vector.X, vector.Y, 0))):
            if part.GetLength() <= 0.01 * MM:
                continue
            result = move_set.collect([pipe], mode, self.settings)
            ids = set(result.moving.keys()) | set(result.terminals.keys()) | set(_id(e) for e in result.drop_elements())
            groups.append((ids, part))
        return groups

    def apply(self, doc):
        pipe, other, vector = self.pipe, self.other, self.lateral
        groups = self._run(pipe, vector)
        if isinstance(other, DB.Plumbing.Pipe):
            # the smaller side moves; the main stays
            others = self._run(other, -vector)
            if sum(len(g[0]) for g in others) < sum(len(g[0]) for g in groups):
                pipe, other, groups = other, pipe, others
        for ids, _ in groups:
            if _id(other) in ids:
                raise ValueError(u"труби %d і %d в одній мережі до найближчого повороту — зсув не допоможе"
                                 % (_id(pipe), _id(other)))
        for ids, part in groups:
            _move(doc, ids, part)
        free_other = [c for c in ends(other) if not c.IsConnected]
        free_pipe = [c for c in ends(pipe) if not c.IsConnected]
        if not free_other or not free_pipe:
            raise ValueError(u"з'єднувач уже зайнятий")
        target, end = min(((a, b) for a in free_other for b in free_pipe),
                          key=lambda ab: ab[0].Origin.DistanceTo(ab[1].Origin))
        _set_end(pipe, end.Origin, target.Origin)
        doc.Regenerate()
        end = _near(pipe, target.Origin)
        if isinstance(other, DB.Plumbing.Pipe):
            union = doc.Create.NewUnionFitting(end, target)
            doc.Regenerate()
            return [_id(union)]
        end.ConnectTo(target)
        doc.Regenerate()
        if not end.IsConnected:
            raise ValueError(u"Revit не з'єднав трубу %d з елементом %d" % (_id(pipe), _id(other)))
        return []


def _plan_offsets(doc, zone, cfg, settings, taken):
    fixes, pairs = [], set()
    for pipe in DB.FilteredElementCollector(doc).OfClass(DB.Plumbing.Pipe).WherePasses(zone.filter()):
        if _id(pipe) in taken:
            continue
        for end in ends(pipe):
            if end.IsConnected or not zone.contains(end.Origin):
                continue
            d, edir, o = _diameter(end), _direction(end), end.Origin
            best = None
            for other in DB.FilteredElementCollector(doc).WherePasses(_box([o], cfg["gap"] + d)).WhereElementIsNotElementType():
                if other.Id == pipe.Id or _id(other) in taken or _is_head(other):
                    continue
                if not (isinstance(other, DB.MEPCurve) or isinstance(other, DB.FamilyInstance)):
                    continue
                if isinstance(other, DB.FamilyInstance) and other.SuperComponent is not None:
                    continue
                for c in ends(other):
                    if c.IsConnected or abs(_diameter(c) - d) > 1 * MM or c.Domain != end.Domain:
                        continue
                    if _direction(c).DotProduct(edir) > -PARALLEL:
                        continue
                    lateral, gap = _line_distance(c.Origin, o, edir)
                    if lateral > cfg["offset"] or abs(gap) > cfg["gap"]:
                        continue
                    if best is None or lateral + abs(gap) < best[0]:
                        v = c.Origin - o
                        best = (lateral + abs(gap), other, c.Origin, v - edir * v.DotProduct(edir), gap)
            if best is None:
                continue
            _, other, origin, lateral, gap = best
            key = tuple(sorted((_id(pipe), _id(other))))
            if key in pairs:
                continue
            pairs.add(key)
            fixes.append(OffsetFix(pipe, other, origin, lateral, gap, settings))
    return fixes


# --- entry points -------------------------------------------------------------------------

def _cfg(settings):
    cfg = (settings or {}).get("fix_joints", {})
    return {
        "tol": float(cfg.get("align_tolerance_mm", 40)) * MM,
        "main_distance": float(cfg.get("head_main_distance_mm", 150)) * MM,
        "min_nipple": float(cfg.get("min_nipple_mm", 10)) * MM,
        "max_raise": float(cfg.get("max_raise_mm", 150)) * MM,
        "slab_gap": float(cfg.get("slab_gap_mm", 25)) * MM,
        "step": float(cfg.get("clash_step_mm", 25)) * MM,
        "offset": float(cfg.get("align_offset_mm", 5)) * MM,
        "gap": float(cfg.get("align_gap_mm", 100)) * MM,
        "drop_shift": float(cfg.get("drop_shift_mm", 150)) * MM,
        "drop_gap": float(cfg.get("drop_gap_mm", 300)) * MM,
        "drop_steep": 0.98,           # a drop: within ~11 degrees of the head's connector direction
    }


def plan(doc, zone, settings=None, clashes=None):
    """Fixes inside the zone. clashes(doc, ids) -> [text] checks new elements against other networks.
    Returns (fixes, notes)."""
    cfg = _cfg(settings)
    cfg["clashes"] = clashes or (lambda d, ids: [])
    notes = []
    fixes, heads = _plan_drops(doc, zone, cfg, notes)
    fixes += _plan_heads(doc, zone, cfg, notes, Ceilings(doc), heads)
    taken = set()
    for f in fixes:
        taken |= f.ids
    fixes += _plan_offsets(doc, zone, cfg, settings, taken)
    return fixes, notes


def loose(doc, ids):
    """Ids among ids (still in the model) with a free connector."""
    out = []
    for i in ids:
        e = _el(doc, i)
        if e is not None and any(not c.IsConnected for c in ends(e)):
            out.append(i)
    return out


# --- zone and clash check for the button ------------------------------------------------------

def zone_of_elements(elements, pad_mm=150):
    pts = []
    for e in elements:
        bb = e.get_BoundingBox(None)
        if bb is not None:
            pts += [bb.Min, bb.Max]
    if not pts:
        return None
    pad = pad_mm * MM
    return Zone(DB.XYZ(min(p.X for p in pts) - pad, min(p.Y for p in pts) - pad, min(p.Z for p in pts) - pad),
                DB.XYZ(max(p.X for p in pts) + pad, max(p.Y for p in pts) + pad, max(p.Z for p in pts) + pad))


def zone_of_section_box(view):
    box = view.GetSectionBox()
    t = box.Transform
    pts = [t.OfPoint(DB.XYZ(x, y, z)) for x in (box.Min.X, box.Max.X)
           for y in (box.Min.Y, box.Max.Y) for z in (box.Min.Z, box.Max.Z)]
    return Zone(DB.XYZ(min(p.X for p in pts), min(p.Y for p in pts), min(p.Z for p in pts)),
                DB.XYZ(max(p.X for p in pts), max(p.Y for p in pts), max(p.Z for p in pts)))


def plan_heights(doc, view):
    """(bottom, top) of a plan's view range in host coordinates (feet)."""
    vr = view.GetViewRange()

    def z(plane, fallback):
        level_id = vr.GetLevelId(plane)
        level = doc.GetElement(level_id) if level_id != DB.ElementId.InvalidElementId else None
        if level is None:
            return fallback
        return level.ProjectElevation + vr.GetOffset(plane)
    base = view.GenLevel.ProjectElevation
    bottom = z(DB.PlanViewPlane.ViewDepthPlane, z(DB.PlanViewPlane.BottomClipPlane, base - 1.0))
    top = z(DB.PlanViewPlane.TopClipPlane, base + 5000 * MM)
    return min(bottom, top), max(bottom, top)


def clash_checker(doc):
    """clashes(doc, ids): the last 'Clash у зоні' check around the new elements, hits that involve them."""
    from coordination.clash import core as gc
    settings = gc.load_settings()
    if not settings or not settings.get("worksets"):
        return None

    def check(d, ids):
        els = [_el(d, i) for i in ids]
        zone = zone_of_elements([e for e in els if e is not None], 50)
        if zone is None:
            return []
        hits = []
        for c in gc._check_area(d, settings, gc.Box(zone.lo, zone.hi)):
            sides = [c["a"], c["b"]]
            if any(s.get("link_id") is None and s["id"] in ids for s in sides):
                other = [s for s in sides if not (s.get("link_id") is None and s["id"] in ids)]
                if other:
                    hits.append(u"%s %s" % (other[0].get("category", u""), other[0].get("system", u"")))
        return hits
    return check
