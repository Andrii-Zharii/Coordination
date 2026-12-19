# -*- coding: utf-8 -*-
"""Apply Layout, step 2: reads the connected elements for zone/build_plan.py, measures the plan against the model and builds it.
run() makes everything in one TransactionGroup (one Undo):
  1. the old joints of the parts that move come apart, the parts in the way are deleted, the rest moves, tees turn,
     pipes get their new ends, new pipes are drawn;
  2. every joint is made in its own transaction, so one that fails is reported and the others are still tried;
  3. the model is read again and compared with the plan.
A trial run is always rolled back. A real run is rolled back as well when anything failed, so the model is never half done."""
import math

from Autodesk.Revit.DB.Mechanical import Duct
from Autodesk.Revit.DB.Plumbing import Pipe
from System.Collections.Generic import List
from pyrevit.api import DB

from coordination.clash import core as gc
from coordination.pipes import join_ends
from coordination.zone import build_plan, layout_data

TITLE = u"Apply Layout"
PART = {"Elbow": u"Elbow", "Tee": u"Tee", "Transition": u"Transition"}


class Place(object):
    """mm of the corridor (s, y, height over the ceiling) <-> the model (feet)."""

    def __init__(self, corridor, floor):
        self.frame = layout_data.Frame.__new__(layout_data.Frame)
        self.frame.origin, self.frame.u, self.floor = tuple(corridor["origin"]), tuple(corridor["u"]), floor

    def mm(self, p):
        return list(self.frame.point((p.X, p.Y))) + [gc.to_mm(p.Z) - self.floor]

    def model(self, p):
        x, y = self.frame.model(p[0], p[1])
        return DB.XYZ(x, y, gc.to_ft(p[2] + self.floor))

    def direction(self, v):
        a, b = self.model([0.0, 0.0, 0.0]), self.model(v)
        return b - a

    def turned(self, d):
        u = self.frame.u
        return [d.X * u[0] + d.Y * u[1], d.Y * u[0] - d.X * u[1], d.Z]


# --- reading -------------------------------------------------------------------------------

def _size(c):
    return [round(gc.to_mm(v), 1) for v in join_ends._size(c)]


def _partners(c):
    return sorted(set(gc.id_int(r.Owner.Id) for r in c.AllRefs
                      if r.ConnectorType == DB.ConnectorType.End and r.Owner.Id != c.Owner.Id)) if c.IsConnected else []


def describe(doc, e, place):
    """One element as build_plan.Net wants it."""
    part = u""
    if isinstance(e, DB.FamilyInstance) and isinstance(e.MEPModel, DB.Mechanical.MechanicalFitting):
        part = PART.get(u"%s" % e.MEPModel.PartType, u"%s" % e.MEPModel.PartType)
    kind = doc.GetElement(e.GetTypeId())
    outer = e.get_Parameter(DB.BuiltInParameter.RBS_PIPE_OUTER_DIAMETER)
    own = DB.WorksharingUtils.GetCheckoutStatus(doc, e.Id) if doc.IsWorkshared else u""
    return {"cat": e.Category.Name, "type": DB.Element.Name.GetValue(e), "tid": gc.id_int(e.GetTypeId()),
            "fam": getattr(kind, "FamilyName", u""), "part": part, "ws": gc._workset_name(doc, e), "pin": e.Pinned,
            "own": u"%s" % own, "out": round(gc.to_mm(outer.AsDouble()), 1) if outer is not None else None,
            "ends": [{"k": c.Id, "p": place.mm(c.Origin), "d": place.turned(c.CoordinateSystem.BasisZ), "size": _size(c),
                      "to": _partners(c)} for c in join_ends._ends(e)]}


def read_net(doc, ids, place, hops):
    """The elements and everything connected to them, hops steps away."""
    result, front = {}, set(ids)
    for _ in range(hops + 1):
        following = set()
        for i in front:
            e = doc.GetElement(gc.make_id(i))
            if e is None or i in result or e.Category is None or gc._connector_manager(e) is None:
                continue
            result[i] = describe(doc, e, place)
            following |= set(t for end in result[i]["ends"] for t in end["to"])
        front = following - set(result)
    return result


def start_ids(corridor, proposal):
    ids = set()
    for m in corridor["mains"]:
        if u"%d" % m["number"] in proposal["mains"]:
            ids |= set(m["ids"]) | set(i for b in m["branches"] for i in b["ids"])
    for d in proposal.get("ducts", []):
        ids |= set(d["ids"]) | set(d["keep"])
    for ends in proposal.get("ends", {}).values():
        ids |= set(e["keep"] for e in ends.values())
    return ids


def lost_notes(doc, ids):
    """Tags and dimensions that Revit deletes together with the parts: {category: count}."""
    found, seen = {}, set(ids)
    for i in ids:
        for j in doc.GetElement(gc.make_id(i)).GetDependentElements(None):
            e = doc.GetElement(j)
            if gc.id_int(j) in seen or e is None or e.Category is None or \
                    e.Category.CategoryType != DB.CategoryType.Annotation or not e.ViewSpecific:
                continue
            seen.add(gc.id_int(j))
            found[e.Category.Name] = found.get(e.Category.Name, 0) + 1
    return found


# --- the plan against the model (read-only) ------------------------------------------------

def _bar(place, x, outside, less):
    """The body of a planned straight piece, thinner by the tolerance on each side."""
    if len(x["size"]) == 1:
        a, b = [p[:2] + [p[2] + place.floor] for p in (x["a"], x["b"])]
        return layout_data._tube(place.frame, a, b, outside.get(x["size"][0], x["size"][0]) - 2 * less)
    p, q = place.model(x["a"]), place.model(x["b"])
    axis = (q - p).Normalize()
    side = axis.CrossProduct(DB.XYZ.BasisZ).Normalize()
    up = side.CrossProduct(axis)
    w, h = [gc.to_ft(v / 2.0 - less) for v in x["size"]]
    corners = [p + side.Multiply(i * w) + up.Multiply(j * h) for i, j in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
    loop = DB.CurveLoop()
    for a, b in zip(corners, corners[1:] + corners[:1]):
        loop.Append(DB.Line.CreateBound(a, b))
    return DB.GeometryCreationUtilities.CreateExtrusionGeometry(List[DB.CurveLoop]([loop]), axis, p.DistanceTo(q))


def plan_clashes(doc, net, plan, place, choices, cfg):
    """(clashes, walls): planned pieces that go into something that stays, in the model or in the chosen links. walls: the
    end of a main that passes a wall, as it does now (a new opening may be needed). No transaction."""
    outside = build_plan.outside_sizes(net)
    touched = set(plan["delete"]) | set(int(i) for i in plan["line"]) | set(i for m in plan["move"] for i in m["ids"])
    places = [(doc, None, u"")]
    for link in gc.loaded_links(doc):
        if gc.id_int(link.Id) in [choices.get("arch_link")] + list(choices["slab_links"]):
            places.append((link.GetLinkDocument(), link.GetTotalTransform().Inverse, link.GetLinkDocument().Title + u": "))
    rows, walls = set(), set()
    for x in build_plan.bodies(net, plan):
        if build_plan.dist(x["a"], x["b"]) < 2:
            continue
        body = _bar(place, x, outside, cfg["clash_tolerance_mm"])
        for where, back, title in places:
            solid = body if back is None else DB.SolidUtils.CreateTransformed(body, back)
            box = gc.solid_box(solid)
            for e in DB.FilteredElementCollector(where).WhereElementIsNotElementType().WherePasses(
                    DB.BoundingBoxIntersectsFilter(DB.Outline(box.lo, box.hi))).WherePasses(
                    DB.ElementIntersectsSolidFilter(solid)):
                number = gc.id_int(e.Id)
                if e.Category is None or back is None and (
                        number in touched or layout_data._whole(e) in touched or number in x["touch"] or
                        layout_data._is_marker(where, e)) or not layout_data._common(e, solid):
                    continue
                wall = back is not None and gc.id_int(e.Category.Id) == int(DB.BuiltInCategory.OST_Walls)
                (walls if wall else rows).add(u"%s × %s%s [%d] (%.1f м)" % (x["name"], title, e.Category.Name, number, x["a"][0] / 1000.0))
    return sorted(rows), sorted(walls)


# --- building ------------------------------------------------------------------------------

def _step(doc, action):
    """Runs action in a transaction; returns the text of what went wrong, or None."""
    failures = join_ends._Failures()
    t = DB.Transaction(doc, TITLE)
    t.Start()
    options = t.GetFailureHandlingOptions()
    options.SetFailuresPreprocessor(failures)
    options.SetClearAfterRollback(True)
    t.SetFailureHandlingOptions(options)
    try:
        action()
        doc.Regenerate()
    except Exception as error:
        t.RollBack()
        return u"%s" % error
    if t.Commit() != DB.TransactionStatus.Committed:
        return u"; ".join(failures.errors) or u"Revit відхилив зміну"
    return None


def _set_end(element, old, new):
    """The end of a pipe or duct that is at old goes to new."""
    line = element.Location.Curve
    p, q = line.GetEndPoint(0), line.GetEndPoint(1)
    if p.DistanceTo(old) < q.DistanceTo(old):
        element.Location.Curve = DB.Line.CreateBound(new, q)
    else:
        element.Location.Curve = DB.Line.CreateBound(p, new)


class Builder(object):
    def __init__(self, doc, net, plan, place, cfg):
        self.doc, self.net, self.plan, self.place, self.cfg = doc, net, plan, place, cfg
        self.new, self.fittings, self.problems = [], [], []
        self.links = build_plan.links(net, plan)

    def element(self, i):
        return self.doc.GetElement(gc.make_id(i))

    def connector(self, end):
        """The connector of an end of the plan: [id, number] or ["new", pipe, 0 / 1]."""
        if end[0] != "new":
            return join_ends._connector(self.doc, (end[0], end[1]))
        pipe = self.doc.GetElement(self.new[end[1]])
        point = self.place.model(self.plan["draw"][end[1]]["b" if end[2] else "a"])
        return min(join_ends._ends(pipe), key=lambda c: c.Origin.DistanceTo(point))

    # 1 -----------------------------------------------------------------------

    def rearrange(self):
        doc, plan = self.doc, self.plan
        for a, ka, b, kb, state in self.links:
            if state:
                one, two = self.connector([a, ka]), self.connector([b, kb])
                if one.IsConnectedTo(two):
                    one.DisconnectFrom(two)
        if plan["delete"]:
            doc.Delete(List[DB.ElementId]([gc.make_id(i) for i in plan["delete"]]))
        for i in self.net.el:
            if i not in plan["delete"] and self.element(i) is None:
                raise ValueError(u"Revit видалив разом з іншими частинами і %d" % i)
        for m in plan["move"]:
            DB.ElementTransformUtils.MoveElements(doc, List[DB.ElementId]([gc.make_id(i) for i in m["ids"]]),
                                                  self.place.direction(m["by"]))
        doc.Regenerate()
        for t in plan["turn"]:
            centre = self.place.model(t["at"])
            one, two, axis = [self.place.direction(v) for v in (t["from"], t["to"], [1.0, 0.0, 0.0])]
            DB.ElementTransformUtils.RotateElement(doc, gc.make_id(t["id"]), DB.Line.CreateUnbound(centre, axis),
                                                   one.AngleOnPlaneTo(two, axis))
        for i, ends in plan["line"].items():
            element = self.element(int(i))
            line = element.Location.Curve
            points = [line.GetEndPoint(0), line.GetEndPoint(1)]
            for k, point in ends.items():
                old = self.connector([int(i), int(k)]).Origin
                points[0 if points[0].DistanceTo(old) < points[1].DistanceTo(old) else 1] = self.place.model(point)
            element.Location.Curve = DB.Line.CreateBound(*points)
        doc.Regenerate()
        for d in plan["draw"]:
            self.new.append(self.draw(d))

    def draw(self, d):
        like = self.element(d["like"])
        pipe = isinstance(like, Pipe)
        system = like.get_Parameter(DB.BuiltInParameter.RBS_PIPING_SYSTEM_TYPE_PARAM if pipe else
                                    DB.BuiltInParameter.RBS_DUCT_SYSTEM_TYPE_PARAM).AsElementId()
        made = (Pipe if pipe else Duct).Create(self.doc, system, like.GetTypeId(), like.ReferenceLevel.Id,
                                               self.place.model(d["a"]), self.place.model(d["b"]))
        P = DB.BuiltInParameter
        if pipe:
            made.get_Parameter(P.RBS_PIPE_DIAMETER_PARAM).Set(like.Diameter)
        else:
            made.get_Parameter(P.RBS_CURVE_WIDTH_PARAM).Set(gc.to_ft(d["size"][0]))
            made.get_Parameter(P.RBS_CURVE_HEIGHT_PARAM).Set(gc.to_ft(d["size"][1]))
        join_ends._same_workset(self.doc, made, like)
        return made.Id

    # 2 -----------------------------------------------------------------------

    def connect(self, a, b):
        one, two = self.connector(a), self.connector(b)
        if one.IsConnectedTo(two):
            return
        if one.Origin.DistanceTo(two.Origin) > gc.to_ft(self.cfg["pipe_min_mm"]):
            raise ValueError(u"між кінцями %.1f мм" % gc.to_mm(one.Origin.DistanceTo(two.Origin)))
        one.ConnectTo(two)

    def fitting(self, made, like, sample):
        join_ends._same_workset(self.doc, made, like)
        self.fittings.append((made.Id, sample))

    def elbow(self, j):
        one, two = self.connector(j["a"]), self.connector(j["b"])
        self.fitting(self.doc.Create.NewElbowFitting(one, two), one.Owner, j["sample"])

    def transition(self, j):
        one, two = self.connector(j["a"]), self.connector(j["b"])
        if not isinstance(one.Owner, DB.MEPCurve):
            one, two = two, one
        self.fitting(self.doc.Create.NewTransitionFitting(one, two), one.Owner, j["sample"])

    def change(self, j):
        """A transition of a chosen length between an old duct and the first new one. Revit makes it with the usual length,
        which needs more room than there is: so it is made further in, where both ducts are long for a moment, then set to
        its length, put in its place, and the ducts are stretched back to it."""
        doc, new, old = self.doc, self.connector(j["a"]), self.connector(j["b"])
        duct, kept, axis = new.Owner, old.Owner, old.CoordinateSystem.BasisZ
        near, corner = new.Origin, next(c for c in join_ends._ends(duct) if c.Id != new.Id).Origin
        end = old.Origin
        half, away = gc.to_ft(self.cfg["duct_transition_mm"] / 2.0), gc.to_ft(self.cfg["duct_room_mm"])
        _set_end(kept, end, end + axis.Multiply(away))
        _set_end(duct, corner, near + axis.Multiply(2 * away))
        _set_end(duct, near, near + axis.Multiply(away))
        doc.Regenerate()
        made = doc.Create.NewTransitionFitting(self.connector(j["b"]), next(
            c for c in join_ends._ends(duct) if c.Id == new.Id))
        doc.Regenerate()
        length = made.LookupParameter(self.cfg["duct_transition_param"])
        if length is not None and not length.IsReadOnly:
            length.Set(2 * half)
            doc.Regenerate()
        sides = {}
        for c in join_ends._ends(made):
            for r in list(c.AllRefs):
                if r.Owner.Id in (kept.Id, duct.Id):
                    sides[gc.id_int(r.Owner.Id)] = c.Id
                    c.DisconnectFrom(r)
        side = lambda e: join_ends._connector(doc, (gc.id_int(made.Id), sides[gc.id_int(e.Id)]))
        DB.ElementTransformUtils.MoveElement(doc, made.Id, end - axis.Multiply(half) - side(kept).Origin)
        doc.Regenerate()
        if abs((side(duct).Origin - side(kept).Origin).DotProduct(axis) - 2 * half) > gc.to_ft(1):
            raise ValueError(u"перехід не став довжиною %d мм" % self.cfg["duct_transition_mm"])
        _set_end(kept, self.connector(j["b"]).Origin, side(kept).Origin)
        mine = next(c for c in join_ends._ends(duct) if c.Id == new.Id)
        duct.Location.Curve = DB.Line.CreateBound(*(
            (side(duct).Origin, corner) if duct.Location.Curve.GetEndPoint(0).DistanceTo(mine.Origin) < gc.to_ft(1) else
            (corner, side(duct).Origin)))
        doc.Regenerate()
        side(kept).ConnectTo(self.connector(j["b"]))
        side(duct).ConnectTo(next(c for c in join_ends._ends(duct) if c.Id == new.Id))
        self.fitting(made, duct, None)

    def joints(self, progress=None):
        """Every joint on its own; first the old ones are closed again."""
        work = [(u"%d і %d" % (a, b), lambda a=a, ka=ka, b=b, kb=kb: self.connect([a, ka], [b, kb]))
                for a, ka, b, kb, state in self.links if state == 1]
        order = {u"connect": 0, u"change": 1, u"transition": 2, u"elbow": 3}
        ways = {u"connect": lambda j: self.connect(j["a"], j["b"]), u"change": self.change,
                u"transition": self.transition, u"elbow": self.elbow}
        for j in sorted(self.plan["join"], key=lambda j: order[j["how"]]):
            work.append((u"%s, %s" % (j["name"], {u"connect": u"з'єднання", u"change": u"перехід повітропроводу",
                                                  u"transition": u"перехід", u"elbow": u"коліно"}[j["how"]]),
                         lambda j=j: ways[j["how"]](j)))
        for n, (name, action) in enumerate(work):
            count = len(self.fittings)
            why = _step(self.doc, action)
            if why:
                del self.fittings[count:]
                self.problems.append(u"%s: %s" % (name, why))
            if progress is not None:
                progress(u"З'єднання", n + 1, len(work))

    # 3 -----------------------------------------------------------------------

    def verify(self):
        """Reads the model again: what is not as planned."""
        plan, net, limit = self.plan, self.net, self.cfg["moved_mm"]
        gone, by, turned = set(plan["delete"]), {}, set(t["id"] for t in plan["turn"])
        for m in plan["move"]:
            for i in m["ids"]:
                by[i] = build_plan.add(by.get(i, [0.0] * 3), m["by"])
        line = dict((int(i), dict((int(k), p) for k, p in v.items())) for i, v in plan["line"].items())
        rows = []
        for i in sorted(gone):
            if self.element(i) is not None:
                rows.append(u"%d мав зникнути, а він є" % i)
        for i, x in sorted(net.el.items()):
            if i in gone:
                continue
            e = self.element(i)
            if e is None:
                rows.append(u"%d зник" % i)
                continue
            now = describe(self.doc, e, self.place)
            if now["ws"] != x["ws"]:
                rows.append(u"%d змінив воркcет: %s → %s" % (i, x["ws"], now["ws"]))
            for c in x["ends"]:
                d = next((n for n in now["ends"] if n["k"] == c["k"]), None)
                if d is None:
                    rows.append(u"%d втратив кінець %d" % (i, c["k"]))
                    continue
                if c["to"] and not d["to"]:
                    rows.append(u"%d: відкритий кінець біля %.1f м" % (i, d["p"][0] / 1000.0))
                if d["size"] != c["size"]:
                    rows.append(u"%d змінив розмір: %s → %s" % (i, c["size"], d["size"]))
                if c["k"] in line.get(i, {}) or i in turned or not c["to"]:
                    continue      # a fitting shortens such an end; a turned tee is held by its joints
                off = build_plan.dist(d["p"], build_plan.add(c["p"], by.get(i, [0.0] * 3)))
                if off > limit:
                    rows.append(u"%d не там, де заплановано: %.1f мм" % (i, off))
        others = {}
        for made, like in [(m, d["like"]) for m, d in zip(self.new, plan["draw"])] + self.fittings:
            e = self.doc.GetElement(made)
            if e is None:
                rows.append(u"Нова частина %s зникла" % made)
                continue
            now = describe(self.doc, e, self.place)
            for c in now["ends"]:
                if not c["to"] and (len(now["ends"]) == 2 or isinstance(e, DB.MEPCurve)):
                    rows.append(u"Нова частина %d: відкритий кінець біля %.1f м" % (gc.id_int(made), c["p"][0] / 1000.0))
            if like in net.el and now["cat"].endswith(u"Fittings") and now["tid"] != net.el[like]["tid"]:
                key = u"%s: %s замість %s" % (now["cat"], now["fam"], net.el[like]["fam"])
                others[key] = others.get(key, 0) + 1
        self.other_types = [u"%s (%d)" % kv for kv in sorted(others.items())]
        return rows

    def real_clashes(self, known):
        """Pairs of bodies that go into each other now and did not before (known), without the neighbours in the network."""
        return sorted(v for k, v in self._pairs().items() if k not in known)

    def _pairs(self):
        doc, plan = self.doc, self.plan
        ids = set(int(i) for i in plan["line"]) | set(i for m in plan["move"] for i in m["ids"])
        ids |= set(gc.id_int(i) for i in self.new + [f for f, _ in self.fittings])
        result = {}
        for i in sorted(ids):
            e = self.element(i)
            if e is None:
                continue
            near, front = set([i]), [e]
            for _ in (0, 1, 2):      # up to two parts between them
                front = [self.element(t) for f in front for c in join_ends._ends(f) for t in _partners(c) if t not in near]
                near |= set(gc.id_int(f.Id) for f in front)
            solids = gc.element_solids(e)
            bb = e.get_BoundingBox(None)
            if not solids or bb is None:
                continue
            for o in DB.FilteredElementCollector(doc).WhereElementIsNotElementType().WherePasses(
                    DB.BoundingBoxIntersectsFilter(DB.Outline(bb.Min, bb.Max))).WherePasses(
                    DB.ElementIntersectsElementFilter(e)):
                n = layout_data._whole(o)
                if o.Category is None or n in near or gc.id_int(o.Id) in near or layout_data._is_marker(doc, o) or \
                        not any(layout_data._common(o, s) for s in solids):
                    continue
                result[tuple(sorted((i, n)))] = u"%s [%d] × %s [%d]" % (e.Category.Name, i, o.Category.Name, n)
        return result


def run(doc, net, plan, place, cfg, trial, progress=None):
    """{"problems", "clashes", "types", "made": count of new parts, "kept": the model was changed}."""
    builder = Builder(doc, net, plan, place, cfg)
    known = builder._pairs()
    group = DB.TransactionGroup(doc, TITLE)
    group.Start()
    result = {"problems": [], "clashes": [], "types": [], "made": 0, "kept": False}
    try:
        why = _step(doc, builder.rearrange)
        if why:
            result["problems"] = [u"Перестановка труб: %s" % why]
        else:
            builder.joints(progress)
            result["problems"] = builder.problems + builder.verify()
            result["clashes"] = builder.real_clashes(known)
            result["types"], result["made"] = builder.other_types, len(builder.new) + len(builder.fittings)
        if trial or result["problems"] or result["clashes"]:
            group.RollBack()
        else:
            result["kept"] = group.Assimilate() == DB.TransactionStatus.Committed
    except Exception:
        if group.HasStarted() and not group.HasEnded():
            group.RollBack()
        raise
    return result
