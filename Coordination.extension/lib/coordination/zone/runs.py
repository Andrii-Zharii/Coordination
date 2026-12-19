# -*- coding: utf-8 -*-
"""MEP of the checked place for Check Zone Rules: segments, straight runs, mains of the corridor, branches.

Segment - a straight pipe / duct / cable tray / conduit of the model: axis, outer size (with insulation if asked).
Part    - a fitting, accessory or terminal: its box.
Run     - straight segments joined end to end (directly or through up to two fittings / accessories), parallel and
          on one line, of one system: one "line" of a network along the corridor. A change of size (a transition
          that keeps one side flat) stays in the run (user, 2026-12-18).
Main    - a run in a corridor, along one of its long walls, at least main_min_length_mm inside the corridor.
Branch  - what leaves a main (through a tee, a tap or an elbow at its end): the connected elements followed from the
          main until another main, the end of the floor (the height of the corridor zone) or branch_max_elements.
          A fitting that only joins mains (a transition) is no branch. The continuation of a main past the place (the
          same system and size, on its line through tees, or turning through elbows) stays the main: a branch never
          holds a piece of a main. Where the found elements part after a fork into different rooms, each room gets
          its own branch (the trunk before the fork belongs to each); inside one room the branch stays whole
          (cold water -> heater -> hot water is one branch) (user, 2026-12-18). Its anchor is the first element (by connection order)
          that is at least entry_zone_mm past the corridor wall: the point where the corridor solution meets the room.
Elements whose free ends touch another element of the same kind of network (closer than loose_join_mm) count as
connected: the model is not always joined well (user, 2026-12-18).
Worksets with skip_workset_marker in the name are left out (their content is not coordinated).
"""
import math

from System.Collections.Generic import List

from pyrevit import DB

from coordination import mep
from coordination.clash import core as gc
from coordination.zone import geometry as g

# (title in the window, our category name, straight category, parts of the same network)
NETWORKS = (
    (u"Труби", u"Pipes", DB.BuiltInCategory.OST_PipeCurves,
     (DB.BuiltInCategory.OST_PipeFitting, DB.BuiltInCategory.OST_PipeAccessory, DB.BuiltInCategory.OST_Sprinklers,
      DB.BuiltInCategory.OST_PlumbingFixtures)),
    (u"Повітропроводи", u"Ducts", DB.BuiltInCategory.OST_DuctCurves,
     (DB.BuiltInCategory.OST_DuctFitting, DB.BuiltInCategory.OST_DuctAccessory, DB.BuiltInCategory.OST_DuctTerminal,
      DB.BuiltInCategory.OST_FlexDuctCurves)),
    (u"Лотки", u"Cable Trays", DB.BuiltInCategory.OST_CableTray, (DB.BuiltInCategory.OST_CableTrayFitting,)),
    (u"Кондуїти", u"Conduits", DB.BuiltInCategory.OST_Conduit, (DB.BuiltInCategory.OST_ConduitFitting,)),
)
DOMAIN = dict((int(bic), name) for _, name, straight, parts in NETWORKS for bic in (straight,) + parts)
FITTINGS = set(int(b) for b in (DB.BuiltInCategory.OST_PipeFitting, DB.BuiltInCategory.OST_DuctFitting,
                                 DB.BuiltInCategory.OST_CableTrayFitting, DB.BuiltInCategory.OST_ConduitFitting))
ACCESSORIES = set(int(b) for b in (DB.BuiltInCategory.OST_PipeAccessory, DB.BuiltInCategory.OST_DuctAccessory))
SHORT = {u"Pipes": u"Труба", u"Ducts": u"Повітропровід", u"Cable Trays": u"Лоток", u"Conduits": u"Кондуїт"}
TRAY = u"Cable Trays"
FLEX = set(int(b) for b in (DB.BuiltInCategory.OST_FlexDuctCurves, DB.BuiltInCategory.OST_FlexPipeCurves))


def _double(element, bip):
    param = element.get_Parameter(bip)
    return param.AsDouble() if param is not None and param.HasValue else 0.0


def _size_text(element):
    param = element.get_Parameter(DB.BuiltInParameter.RBS_CALCULATED_SIZE)
    return (param.AsString() if param is not None else u"") or u""


def _pipe_size(element):
    """The nominal diameter of a pipe in mm. Not the size text: it may be rounded to cm (40 mm = "4 cm", 25 = "3 cm")."""
    return u"%dø" % int(round(gc.to_mm(_double(element, DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM))))


def _connector_size(element):
    """The biggest round connector of an accessory in mm, else its size text."""
    manager = gc._connector_manager(element)
    radii = []
    for connector in manager.Connectors if manager is not None else []:
        try:
            radii.append(connector.Radius)   # only a round connector has it
        except Exception:
            continue
    return u"%dø" % int(round(gc.to_mm(2 * max(radii)))) if radii else _size_text(element)


class Segment(object):
    """A straight MEP element. Points are (x, y, z) in feet; half_w / half_h: half of the outer width / height."""

    def __init__(self, doc, element, cfg):
        line = element.Location.Curve
        a, b = line.GetEndPoint(0), line.GetEndPoint(1)
        self.id = gc.id_int(element.Id)
        self.category = mep.category_name(element)
        self.p0, self.p1 = (a.X, a.Y, a.Z), (b.X, b.Y, b.Z)
        self.plan_length = math.hypot(b.X - a.X, b.Y - a.Y)
        self.dir = g.unit2(g.sub(self.p1, self.p0))
        self.horizontal = mep.angle_from_horizontal_deg(element) <= cfg["horizontal_max_deg"]
        self.system = mep.system_name(element)
        self.size = _pipe_size(element) if self.category == u"Pipes" else _size_text(element)
        self.workset = gc._workset_name(doc, element)
        height = mep.vertical_size(element)
        if self.category == u"Pipes":
            across = _double(element, DB.BuiltInParameter.RBS_PIPE_OUTER_DIAMETER)
        elif self.category == TRAY:
            across = _double(element, DB.BuiltInParameter.RBS_CABLETRAY_WIDTH_PARAM)
        elif self.category == u"Conduits":
            across = _double(element, DB.BuiltInParameter.RBS_CONDUIT_OUTER_DIAM_PARAM)
        else:
            across = _double(element, DB.BuiltInParameter.RBS_CURVE_WIDTH_PARAM) or \
                _double(element, DB.BuiltInParameter.RBS_CURVE_DIAMETER_PARAM)
        self.round = self.category in (u"Pipes", u"Conduits") or \
            (self.category == u"Ducts" and _double(element, DB.BuiltInParameter.RBS_CURVE_DIAMETER_PARAM) > 0)
        insulation = 0.0
        if cfg["with_insulation"] and self.category in (u"Pipes", u"Ducts"):
            insulation = _double(element, DB.BuiltInParameter.RBS_REFERENCE_INSULATION_THICKNESS)
        self.half_w = (across or height) / 2.0 + insulation
        self.half_h = height / 2.0 + insulation
        r = max(self.half_w, self.half_h)
        self.lo = tuple(min(self.p0[k], self.p1[k]) - r for k in range(3))
        self.hi = tuple(max(self.p0[k], self.p1[k]) + r for k in range(3))

    def at(self, t):
        return tuple(a + t * (b - a) for a, b in zip(self.p0, self.p1))

    def z_at(self, along):
        """Height of the axis at the plan distance along from p0 (straight on past the ends)."""
        if self.plan_length < 1e-9:
            return (self.p0[2] + self.p1[2]) / 2.0
        return self.p0[2] + (self.p1[2] - self.p0[2]) * along / self.plan_length

    def slope(self):
        return abs(self.p1[2] - self.p0[2]) / self.plan_length if self.plan_length > 1e-9 else 1.0

    def mid(self):
        return self.at(0.5)

    def ends(self):
        return [self.p0, self.p1]


class Part(object):
    """A fitting, accessory or terminal: its box (feet)."""

    def __init__(self, doc, element):
        bb = element.get_BoundingBox(None)
        self.id = gc.id_int(element.Id)
        self.category = element.Category.Name if element.Category is not None else u""
        self.lo = (bb.Min.X, bb.Min.Y, bb.Min.Z)
        self.hi = (bb.Max.X, bb.Max.Y, bb.Max.Z)
        self.system = mep.system_name(element)
        self.domain = DOMAIN.get(gc.id_int(element.Category.Id)) if element.Category is not None else None
        self.tray = gc.id_int(element.Category.Id) == int(DB.BuiltInCategory.OST_CableTrayFitting) \
            if element.Category is not None else False
        number = gc.id_int(element.Category.Id) if element.Category is not None else 0
        self.kind = u"fitting" if number in FITTINGS else u"accessory" if number in ACCESSORIES else \
            u"flex" if number in FLEX else u"other"
        self.size = _connector_size(element) if self.kind == u"accessory" else u""
        family = getattr(element, "Symbol", None)
        self.title = family.FamilyName if family is not None else self.category

    def mid(self):
        return tuple((a + b) / 2.0 for a, b in zip(self.lo, self.hi))

    def ends(self):
        return [self.mid()]


def _open_ends(element):
    """Points of the connectors of the element that are not connected."""
    manager = gc._connector_manager(element)
    result = []
    if manager is None:
        return result
    for connector in manager.Connectors:
        try:
            if connector.ConnectorType == DB.ConnectorType.Logical or connector.IsConnected:
                continue
            o = connector.Origin
            result.append((o.X, o.Y, o.Z))
        except Exception:
            continue
    return result


def body_distance(item, p):
    """Distance from the point to the body of a segment (its axis minus half its size) or to the box of a part."""
    if isinstance(item, Segment):
        return max(0.0, g.segments_distance(item.p0, item.p1, p, p) - max(item.half_w, item.half_h))
    return g.length(tuple(max(item.lo[k] - p[k], 0.0, p[k] - item.hi[k]) for k in range(3)))


def loose_neighbours(item, candidates, tolerance):
    """Ids of the candidates of the same kind of network touching the item at a free end (its or theirs)."""
    found = set()
    for other in candidates:
        if other is None or other is item or other.domain != item.domain or not (item.open or other.open):
            continue
        if any(item.lo[k] - tolerance > other.hi[k] or other.lo[k] - tolerance > item.hi[k] for k in range(3)):
            continue
        if any(body_distance(other, p) <= tolerance for p in item.open) or \
                any(body_distance(item, q) <= tolerance for q in other.open):
            found.add(other.id)
    return found


def _neighbours(element):
    """Ids of the elements physically connected to the element."""
    manager = gc._connector_manager(element)
    found = set()
    if manager is None:
        return found
    for connector in manager.Connectors:
        try:
            if connector.ConnectorType == DB.ConnectorType.Logical or not connector.IsConnected:
                continue
            for ref in connector.AllRefs:
                owner = ref.Owner
                if owner is not None and owner.Id != element.Id and ref.ConnectorType != DB.ConnectorType.Logical \
                        and isinstance(owner, (DB.MEPCurve, DB.FamilyInstance)):
                    found.add(gc.id_int(owner.Id))
        except Exception:
            continue
    return found


class Model(object):
    """The MEP of the place and lazy access to connected elements outside it (a branch may leave the place)."""

    def __init__(self, doc, area, categories, cfg):
        self.doc = doc
        self.cfg = cfg
        self.items = {}
        self._near = {}
        self._joined = {}     # id: ids really connected to it (not only touching)
        self._found_by = {}   # id: ids of the elements whose free ends touch it
        self.loose = []   # items with free ends
        self.tolerance = gc.to_ft(cfg["loose_join_mm"])
        self.skip = cfg["skip_workset_marker"].upper()
        chosen = [n for n in NETWORKS if n[1] in categories]
        self._kinds = DB.ElementMulticategoryFilter(List[DB.BuiltInCategory](
            [bic for _, _, straight, parts in chosen for bic in (straight,) + parts]))
        outline = DB.BoundingBoxIntersectsFilter(area.to_outline())
        for _, _, straight, parts in chosen:
            for bic in (straight,) + parts:
                for element in DB.FilteredElementCollector(doc).OfCategory(bic).WhereElementIsNotElementType() \
                        .WherePasses(outline):
                    self.item(gc.id_int(element.Id), element)
        self.inside = set(i for i, found in self.items.items() if found is not None)   # the place itself

    def item(self, value, element=None):
        """Segment / Part of the element id, None for anything else (or on a skipped workset)."""
        if value in self.items:
            return self.items[value]
        element = element or self.doc.GetElement(gc.make_id(value))
        found = None
        if element is not None and element.Category is not None and gc.is_real(element) and \
                self.skip not in gc._workset_name(self.doc, element).upper():
            try:
                if isinstance(element, DB.MEPCurve) and isinstance(element.Location, DB.LocationCurve) and \
                        mep.category_name(element) is not None:
                    found = Segment(self.doc, element, self.cfg)
                elif isinstance(element, (DB.FamilyInstance, DB.Mechanical.FlexDuct)) and \
                        element.get_BoundingBox(None) is not None:
                    found = Part(self.doc, element)
            except Exception:
                found = None
        if found is not None:
            if isinstance(found, Segment):
                found.domain = found.category
            found.open = _open_ends(element)
            if found.open:
                self.loose.append(found)
        self.items[value] = found
        return found

    def near(self, value):
        """Ids connected to the element, also through free ends that touch (loose_join_mm)."""
        if value not in self._near:
            element = self.doc.GetElement(gc.make_id(value))
            found = _neighbours(element) if element is not None else set()
            self._joined[value] = set(found)
            item = self.item(value)
            if item is not None and self.tolerance > 0:
                # a free end looks around in the model (also outside the place); a closed element only among
                # the loaded elements with free ends, and gets those that found it
                candidates = self._around(item) if item.open else list(self.loose)
                loose = loose_neighbours(item, candidates, self.tolerance)
                found |= loose | self._found_by.get(value, set())
                for n in loose:
                    self._found_by.setdefault(n, set()).add(value)
                    if n in self._near:
                        self._near[n].add(value)
            self._near[value] = found
        return self._near[value]

    def joined(self, value):
        """Ids really connected to the element."""
        self.near(value)
        return self._joined[value]

    def _around(self, item):
        """Items of the chosen networks whose boxes come within loose_join_mm of the item, also outside the place
        (a branch may leave it): loaded from the model."""
        t = self.tolerance
        box = DB.Outline(DB.XYZ(item.lo[0] - t, item.lo[1] - t, item.lo[2] - t),
                         DB.XYZ(item.hi[0] + t, item.hi[1] + t, item.hi[2] + t))
        found = []
        for element in DB.FilteredElementCollector(self.doc).WherePasses(self._kinds) \
                .WhereElementIsNotElementType().WherePasses(DB.BoundingBoxIntersectsFilter(box)):
            other = self.item(gc.id_int(element.Id), element)
            if other is not None:
                found.append(other)
        return found

    def segments(self):
        """The segments of the place (not those loaded from outside it for branches)."""
        return [self.items[i] for i in sorted(self.inside) if isinstance(self.items[i], Segment)]

    def parts(self):
        """Without flex ducts: they only lead a branch to its terminal, the rules do not check them."""
        return [self.items[i] for i in sorted(self.inside)
                if isinstance(self.items[i], Part) and self.items[i].kind != u"flex"]


# ---------------------------------------------------------------- straight runs

class Run(object):
    def __init__(self, number, segments, joints):
        self.number = number
        self.segments = sorted(segments, key=lambda s: -s.plan_length)
        self.joints = joints   # ids of the fittings / accessories between its segments
        longest = self.segments[0]
        self.category = longest.category
        self.system = longest.system
        self.size = longest.size
        self.dir = longest.dir
        self.length = sum(s.plan_length for s in segments)
        self.z = longest.mid()[2]
        self.ids = [s.id for s in self.segments]
        self.zone = None   # the corridor of a main
        self.continuation = set()   # ids of the main past its run (outside the place), see extend_main

    def all_ids(self):
        return set(self.ids) | set(self.joints)

    def label(self):
        return u"%s %s %s" % (SHORT.get(self.category, self.category), self.system, self.size)

    def slope(self):
        return max(s.slope() for s in self.segments)

    def box(self):
        lo = [min(s.lo[k] for s in self.segments) for k in range(3)]
        hi = [max(s.hi[k] for s in self.segments) for k in range(3)]
        return lo, hi


def _joined_segments(model, start, hops):
    """[(segment, ids of the parts between)] joined to the element start directly or through up to hops parts."""
    result = []
    stack = [(n, []) for n in model.near(start)]
    seen = set([start])
    while stack:
        current, via = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        item = model.item(current)
        if isinstance(item, Segment):
            result.append((item, via))
        elif item is not None and len(via) < hops:
            for n in model.near(current):
                if n not in seen:
                    stack.append((n, via + [current]))
    return result


def _in_line(a, b, cfg):
    """True when the segment b goes on the line of the segment a (parallel, little offset sideways and in height)."""
    if a.category != b.category or a.system != b.system or a.dir is None or b.dir is None:
        return False
    if g.angle_deg(a.dir, b.dir) > cfg["axis_angle_deg"]:
        return False
    along, across = g.local(b.mid(), a.p0, a.dir)
    limit = gc.to_ft(cfg["run_offset_mm"])
    # a transition to another size may keep one side flat: the axis moves by half the difference of the sizes
    return abs(across) <= limit + abs(a.half_w - b.half_w) and \
        abs(a.z_at(along) - b.mid()[2]) <= limit + abs(a.half_h - b.half_h)


def build_runs(model, cfg):
    segments = dict((s.id, s) for s in model.segments() if s.horizontal and s.dir is not None)
    parent = dict((i, i) for i in segments)
    joints = {}

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for s in segments.values():
        for other, via in _joined_segments(model, s.id, 2):
            if other.id in segments and _in_line(s, other, cfg):
                a, b = root(s.id), root(other.id)
                if a != b:
                    parent[b] = a
                joints.setdefault(s.id, set()).update(via)
    groups = {}
    for i in segments:
        groups.setdefault(root(i), []).append(i)
    runs = []
    for members in sorted(groups.values(), key=lambda m: -sum(segments[i].plan_length for i in m)):
        via = set()
        for i in members:
            via |= joints.get(i, set())
        runs.append(Run(len(runs) + 1, [segments[i] for i in members], sorted(via)))
    return runs


def long_runs(zone, runs, cfg):
    """[(run, plan length inside the zone)] of the runs along a long wall of the zone, long enough to be mains."""
    least = gc.to_ft(cfg["main_min_length_mm"])
    directions = g.long_directions(zone.polygon, gc.to_ft(cfg["wall_min_length_mm"])) or \
        [g.longest_direction(zone.polygon)]
    lo, hi = zone.box()
    result = []
    for run in runs:
        if not zone.z_lo <= run.z <= zone.z_hi:
            continue
        run_lo, run_hi = run.box()
        if run_hi[0] < lo[0] or run_lo[0] > hi[0] or run_hi[1] < lo[1] or run_lo[1] > hi[1]:   # far in plan
            continue
        if min(g.angle_deg(run.dir, d) for d in directions) > cfg["axis_angle_deg"]:
            continue
        inside = sum(g.inside_length(zone.polygon, s.p0, s.p1) for s in run.segments)
        if inside >= least:
            result.append((run, inside))
    return result


def assign_mains(corridors, runs, cfg):
    """Every long run along a corridor becomes a main of the corridor it lies in most."""
    best = {}
    for zone in corridors:
        for run, inside in long_runs(zone, runs, cfg):
            if run.number not in best or inside > best[run.number][1]:
                best[run.number] = (zone, inside)
    for zone in corridors:
        zone.mains = []
    for run in runs:
        if run.number in best:
            run.zone = best[run.number][0]
            run.zone.mains.append(run)
    return [run for run in runs if run.zone is not None]


# ---------------------------------------------------------------- branches

class Branch(object):
    def __init__(self, number, main, ids, model):
        self.number = number
        self.main = main
        self.ids = ids   # in connection order from the main
        curves = [model.item(i) for i in ids if isinstance(model.item(i), Segment)]
        first = curves[0] if curves else None
        self.category = first.category if first is not None else main.category
        self.system = first.system if first is not None else main.system
        self.size = first.size if first is not None else u""
        self.target = None       # zone the branch goes to
        self.anchor = None       # id of the anchor element
        self.anchor_point = None
        self.anchor_mm = None    # how far past the corridor wall
        self.pattern = ()
        self.shape = None        # unify.Shape: what its path is built of (Z6)
        self.heights = ()        # heights of its horizontal pieces against the main (Z6, secondary)

    def label(self):
        return u"%s %s %s" % (SHORT.get(self.category, self.category), self.system, self.size)


def _trunk_like(item, ref, share):
    """A segment that can go on a main: the same network and system, about the main's size."""
    return isinstance(item, Segment) and item.category == ref.category and item.system == ref.system and \
        max(item.half_w, item.half_h) >= share * max(ref.half_w, ref.half_h)


def keep_item(item, keep):
    return item is not None and keep(item)


def extend_main(model, run, keep, cfg):
    """Ids of the continuation of the main past its run (outside the place or the corridor): segments of the same
    system on its line (also smaller, down to main_continue_inline_share of its size: a main gets smaller to its
    end), or turning through an elbow at about its size (main_continue_size_share). The fittings between them too.
    A branch never takes them (user, 2026-12-18)."""
    ref = run.segments[0]
    share = cfg["main_continue_size_share"]
    inline = cfg["main_continue_inline_share"]
    trunk, found = set(run.ids), set()
    frontier = list(run.ids)
    while frontier and len(found) < cfg["branch_max_elements"]:
        current = frontier.pop()
        here = model.item(current)
        for n in sorted(model.near(current)):
            if n in trunk or n in found or n in run.joints:
                continue
            item = model.item(n)
            if item is None or not keep(item):
                continue
            if isinstance(item, Segment):   # joined directly (or loosely)
                if _trunk_like(item, ref, inline) and _in_line(here, item, cfg):
                    found.add(n)
                    frontier.append(n)
                continue
            others = [m for m in model.near(n) if m != current and m not in trunk and m not in found]
            two_way = len(model.near(n)) <= 2
            nxt = [m for m in others if keep_item(model.item(m), keep) and
                   ((_in_line(here, model.item(m), cfg) and _trunk_like(model.item(m), ref, inline)) or
                    (two_way and _trunk_like(model.item(m), ref, share)))]
            if nxt:
                found.add(n)
                found.update(nxt)
                frontier.extend(nxt)
    return found


def split_by_room(ids, parent, room):
    """Pieces of one walk, one per room its elements reach. ids: in walk order; parent: {id: id reached from};
    room: {id: room key} of the elements in a room. The trunk before the fork belongs to every piece; an element that
    reaches no room goes with the room of the nearest element above it that reaches one room (else the first)."""
    children = {}
    for i in ids:
        if parent.get(i) is not None:
            children.setdefault(parent[i], []).append(i)
    below = {}
    for i in reversed(ids):
        rooms = set([room[i]]) if i in room else set()
        for c in children.get(i, []):
            rooms |= below.get(c, set())
        below[i] = rooms
    everything = set()
    for i in ids:
        everything |= below[i]
    if len(everything) < 2:
        return [list(ids)]
    pieces = []
    for key in sorted(everything):
        piece = []
        for i in ids:
            if key in below[i]:
                piece.append(i)
            elif not below[i]:
                up = parent.get(i)
                while up is not None and up in below and not below[up]:
                    up = parent.get(up)
                owner = below.get(up) if up is not None else None
                if owner and (owner == set([key]) or (len(owner) > 1 and key == sorted(owner)[0])):
                    piece.append(i)
        pieces.append(piece)
    return pieces


def _walk(model, seed, stop, limit, keep=None):
    """(ids reached from seed through connections in order, {id: the id it was reached from}),
    not entering stop nor items keep(item) refuses. Real connections go first; an element that only touches is entered
    when they are used up, so a short piece is not jumped over (it would look like an end of its own)."""
    order, seen, queue, parent = [], set([seed]), [seed], {seed: None}
    touching = []   # (id, the element it touches)
    while (queue or touching) and len(order) < limit:
        if not queue:
            # first from an element with a free end: that is where the model is not joined; a closed one only lies near
            place = next((k for k, (_, c) in enumerate(touching) if model.item(c).open), 0)
            n, current = touching.pop(place)
            if n not in seen:
                seen.add(n)
                parent[n] = current
                queue.append(n)
            continue
        current = queue.pop(0)
        item = model.item(current)
        if item is None or (keep is not None and not keep(item)):
            continue
        order.append(current)
        joined = model.joined(current)
        for n in sorted(model.near(current)):
            if n in seen or n in stop:
                continue
            if n not in joined:
                touching.append((n, current))
                continue
            seen.add(n)
            parent[n] = current
            queue.append(n)
    return order, parent


def find_branches(model, mains, zones, cfg, rooms=None):
    """Branches of all mains. zones: all zones (for the target of a branch); rooms: the rooms around the place
    (also those outside it) to tell where a branch goes and to split it by room; zones when not given."""
    from coordination.zone import zoning
    rooms = rooms or zones
    entry = gc.to_ft(cfg["entry_zone_mm"])
    step = gc.to_ft(cfg["unify_height_step_mm"])
    keeps = {}
    stop = set()
    for run in mains:
        corridor = run.zone

        def on_floor(item, zone=corridor):   # the branch ends at the end of the floor (user, 2026-12-18)
            return zone.z_lo <= item.mid()[2] <= zone.z_hi

        keeps[run.number] = on_floor
        stop |= run.all_ids()
    for run in mains:
        run.continuation = extend_main(model, run, keeps[run.number], cfg)
        stop |= run.continuation
    branches, taken = [], set()
    for run in mains:
        corridor = run.zone
        for own in sorted(run.all_ids()):
            for seed in sorted(model.near(own)):
                if seed in stop or seed in taken or model.item(seed) is None:
                    continue
                found, parent = _walk(model, seed, stop, cfg["branch_max_elements"], keeps[run.number])
                if not found:
                    continue
                taken.update(found)
                if _only_joint(model, found, stop):
                    continue
                where = _rooms_of(model, found, corridor, rooms)
                # a room splits the branch only where a part of it ends there, not where it passes through
                ends = set(found) - set(parent[i] for i in found if parent.get(i) is not None)
                for ids in split_by_room(found, parent, dict((i, k) for i, k in where.items() if i in ends)):
                    branches.append(_branch(model, len(branches) + 1, run, ids, corridor, zones, rooms, where,
                                            entry, step))
    return branches


def _rooms_of(model, ids, corridor, rooms):
    """{id: key of the room} of the elements whose ends (and middle) are mostly in one room outside the corridor."""
    from coordination.zone import zoning
    result = {}
    for i in ids:
        item = model.item(i)
        keys = []
        for p in list(item.ends()) + [item.mid()]:
            if g.outside_by(corridor.polygon, p) > 0:
                room = zoning.zone_of(rooms, p, skip=corridor)
                if room is not None and room.key != corridor.key:
                    keys.append(room.key)
        if keys:
            result[i] = max(sorted(set(keys)), key=keys.count)
    return result


def _branch(model, number, run, ids, corridor, zones, rooms, where, entry, step):
    """A branch of the elements ids (walk order): its target room, anchor, pattern and heights."""
    from coordination.zone import zoning
    branch = Branch(number, run, ids, model)
    counts, by_key = {}, {}
    for i in ids:
        if i in where:
            counts[where[i]] = counts.get(where[i], 0) + 1
        item = model.item(i)
        for p in item.ends():
            out = g.outside_by(corridor.polygon, p)
            if out > 0 and branch.anchor is None and out >= entry:
                branch.anchor, branch.anchor_point, branch.anchor_mm = i, p, gc.to_mm(out)
    for room in rooms:
        by_key[room.key] = room
    if not counts:   # cut before the room (its continuation not modelled yet): the room its free end heads into
        for key in _heading(model, ids, corridor, rooms):
            counts[key] = counts.get(key, 0) + 1
    if counts:
        key = max(sorted(counts), key=lambda k: counts[k])
        # the zone of the place when the room is one of them (it has its kind), else the room around
        branch.target = next((z for z in zones if z.key == key), None) or by_key.get(key)
    branch.pattern = _pattern(model, branch, run, step)
    branch.heights = _heights(model, branch, run, step)
    return branch


def _heading(model, ids, corridor, rooms):
    """Keys of the rooms the free ends of the branch's straight pieces point into (cut_end_probe_mm further on)."""
    from coordination.zone import zoning
    probe = gc.to_ft(getattr(model, "cfg", {}).get("cut_end_probe_mm", 800))
    found = []
    for i in ids:
        item = model.item(i)
        if not isinstance(item, Segment):
            continue
        for p in getattr(item, "open", None) or []:
            other = item.p0 if g.length(g.sub(item.p1, p)) < g.length(g.sub(item.p0, p)) else item.p1
            d = g.sub(p, other)
            size = g.length(d)
            if size <= 0:
                continue
            q = tuple(p[k] + d[k] / size * probe for k in range(3))
            room = zoning.zone_of(rooms, q, skip=corridor)
            if room is not None and room.key != corridor.key:
                found.append(room.key)
    return found


def _heights(model, branch, main, step):
    """Heights of the horizontal pieces of the branch against the main (rounded to step), in order."""
    heights = []
    for i in branch.ids:
        item = model.item(i)
        if isinstance(item, Segment) and item.horizontal and step > 0:
            dz = int(round((item.mid()[2] - main.z) / step))
            if not heights or heights[-1] != dz:
                heights.append(dz)
    return tuple(heights)


def _only_joint(model, ids, stop):
    """True when the found elements are only fittings between mains (a transition), not a branch."""
    if any(isinstance(model.item(i), Segment) for i in ids):
        return False
    touching = set()
    for i in ids:
        touching |= model.near(i) & stop
    return len(touching) >= 2


def _pattern(model, branch, main, step):
    """How the branch leaves the main, up to its anchor: the heights of its horizontal pieces against the main
    (rounded to step) in order, and the number of rises / drops between them."""
    heights, rises = [], 0
    for i in branch.ids:
        item = model.item(i)
        if isinstance(item, Segment):
            if item.horizontal:
                dz = int(round((item.mid()[2] - main.z) / step)) if step > 0 else 0
                if not heights or heights[-1] != dz:
                    heights.append(dz)
            else:
                rises += 1
        if i == branch.anchor:
            break
    return (tuple(heights[:4]), rises)
