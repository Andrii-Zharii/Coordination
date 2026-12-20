# -*- coding: utf-8 -*-
"""Join Open Ends: finds open ends of pipes, ducts, trays and conduits that lie close, face each other and are not connected,
shows the list and connects the chosen ones.

A pair: two open connectors of different elements, opposite directions, the gap (or overlap, as a pipe that goes too deep
into a sprinkler head) along the axis up to gap_mm, the shift across it up to shift_mm. How it is connected (the first way that passes the check):
  same size       the pipe end is stretched to the other connector and connected; two pipes get a union;
  other size      a transition (reducer) from the routing preferences of the pipe type.
After every pair the model is read again: both ends connected, no old connection lost, nothing else moved. Otherwise this
pair is undone and goes to the list of not connected. Elements on worksets with the DC suffix are only counted."""
from pyrevit import forms, revit
from pyrevit.api import DB

from coordination import check_ui as ui, config
from coordination.clash import core as gc
from coordination.openings_check import section_box

TITLE = u"Join Open Ends"
SAME = gc.to_ft(0.1)   # smaller gaps and size differences are zero


def settings():
    return config.load()["join_ends"]


def _ends(element):
    manager = gc._connector_manager(element)
    if manager is None:
        return []
    return [c for c in manager.Connectors if c.ConnectorType == DB.ConnectorType.End]


def _size(c):
    if c.Shape == DB.ConnectorProfileType.Round:
        return (2 * c.Radius,)
    if c.Shape in (DB.ConnectorProfileType.Rectangular, DB.ConnectorProfileType.Oval):
        return (c.Width, c.Height)
    return ()


def _same_size(a, b):
    a, b = _size(a), _size(b)
    return len(a) == len(b) and all(abs(x - y) <= SAME for x, y in zip(sorted(a), sorted(b)))


def _name(doc, element, c):
    system = element.get_Parameter(DB.BuiltInParameter.RBS_SYSTEM_NAME_PARAM)
    return u"%s %s %s [%d]" % (element.Category.Name, u"x".join(u"%.0f" % gc.to_mm(v) for v in _size(c)),
                               (system.AsString() if system else None) or u"", gc.id_int(element.Id))


class Pair(object):
    def __init__(self, doc, a, b, gap, shift):
        self.ids = (gc.id_int(a.Owner.Id), gc.id_int(b.Owner.Id))
        self.keys = ((self.ids[0], a.Id), (self.ids[1], b.Id))
        self.points = (a.Origin, b.Origin)
        self.gap, self.shift = gc.to_mm(gap), gc.to_mm(shift)
        self.dc = any(gc._workset_name(doc, c.Owner).strip().upper().endswith(u"DC") for c in (a, b))
        self.text = u"%s ↔ %s: %.0f мм" % (_name(doc, a.Owner, a), _name(doc, b.Owner, b), self.gap)
        if self.shift >= 1:
            self.text += u", вбік %.0f мм" % self.shift
        self.problem = None


def find(doc, box, cfg, only=None):
    """Pairs of open ends in the box, the closest first; every end is in one pair at most. only: element ids (one side)."""
    reach = gc.to_ft(cfg["gap_mm"])
    ends = []
    for e in DB.FilteredElementCollector(doc).WhereElementIsNotElementType().WherePasses(
            DB.BoundingBoxIntersectsFilter(box.to_outline())):
        if isinstance(e, (DB.MEPCurve, DB.FamilyInstance)):
            ends += [c for c in _ends(e) if not c.IsConnected and box.contains(c.Origin)]
    ends.sort(key=lambda c: c.Origin.X)
    found = []
    for i, a in enumerate(ends):
        for b in ends[i + 1:]:
            if b.Origin.X - a.Origin.X > reach:
                break
            if a.Owner.Id == b.Owner.Id or a.Domain != b.Domain or \
                    only and gc.id_int(a.Owner.Id) not in only and gc.id_int(b.Owner.Id) not in only:
                continue
            v, axis = b.Origin - a.Origin, a.CoordinateSystem.BasisZ
            along = v.DotProduct(axis)
            shift = (v - axis.Multiply(along)).GetLength()
            if axis.DotProduct(b.CoordinateSystem.BasisZ) < -0.999 and abs(along) <= reach and \
                    shift <= gc.to_ft(cfg["shift_mm"]) and _same_system(a, b):
                found.append((v.GetLength(), shift, a, b))
    used, pairs = set(), []
    for gap, shift, a, b in sorted(found, key=lambda f: f[0]):
        keys = set([(gc.id_int(a.Owner.Id), a.Id), (gc.id_int(b.Owner.Id), b.Id)])
        if not keys & used:
            used |= keys
            pairs.append(Pair(doc, a, b, gap, shift))
    return pairs


def _system_type(c):
    """System type (cold water, gas ...) of the owner, or None when it is in no system yet (an open sprinkler head)."""
    name = c.Owner.get_Parameter(DB.BuiltInParameter.RBS_SYSTEM_NAME_PARAM)
    if name is None or not name.AsString():
        return None
    for bip in (DB.BuiltInParameter.RBS_PIPING_SYSTEM_TYPE_PARAM, DB.BuiltInParameter.RBS_DUCT_SYSTEM_TYPE_PARAM):
        p = c.Owner.get_Parameter(bip)
        if p is not None and gc.id_int(p.AsElementId()) > 0:
            return gc.id_int(p.AsElementId())
    return None


def _same_system(a, b):
    a, b = _system_type(a), _system_type(b)
    return a is None or b is None or a == b


class _Failures(DB.IFailuresPreprocessor):
    """Warnings are dismissed, an error undoes the pair; its text goes to the report."""

    def __init__(self):
        self.errors = []

    def PreprocessFailures(self, accessor):
        for f in accessor.GetFailureMessages():
            if f.GetSeverity() == DB.FailureSeverity.Warning:
                accessor.DeleteWarning(f)
            else:
                self.errors.append(f.GetDescriptionText())
        return DB.FailureProcessingResult.ProceedWithRollBack if self.errors else DB.FailureProcessingResult.Continue


def _connector(doc, key):
    return [c for c in _ends(doc.GetElement(gc.make_id(key[0]))) if c.Id == key[1]][0]


def _stretch(a, b):
    """The end of the pipe a comes to the connector b."""
    line = a.Owner.Location.Curve
    p, q = line.GetEndPoint(0), line.GetEndPoint(1)
    if p.DistanceTo(a.Origin) < q.DistanceTo(a.Origin):
        a.Owner.Location.Curve = DB.Line.CreateBound(b.Origin, q)
    else:
        a.Owner.Location.Curve = DB.Line.CreateBound(p, b.Origin)


def _direct(doc, a, b):
    if a.Origin.DistanceTo(b.Origin) > SAME:
        if not isinstance(a.Owner, DB.MEPCurve):
            a, b = b, a
        if not isinstance(a.Owner, DB.MEPCurve):
            raise ValueError(u"між двома фітингами потрібен відрізок труби")
        _stretch(a, b)
        doc.Regenerate()
    a.ConnectTo(b)


def _union(doc, a, b):
    pipe = a.Owner
    _same_workset(doc, doc.Create.NewUnionFitting(a, b), pipe)


def _transition(doc, a, b):
    """A reducer between two sizes, on the workset of the pipe."""
    if not isinstance(a.Owner, DB.MEPCurve):
        a, b = b, a
    if not isinstance(b.Owner, DB.MEPCurve) and isinstance(a.Owner, DB.MEPCurve) and \
            a.Origin.DistanceTo(b.Origin) > SAME:
        _stretch(a, b)
        doc.Regenerate()
    pipe = a.Owner
    fitting = doc.Create.NewTransitionFitting(a, b)
    _same_workset(doc, fitting, pipe)


def _same_workset(doc, fitting, pipe):
    if doc.IsWorkshared and fitting is not None:
        fitting.get_Parameter(DB.BuiltInParameter.ELEM_PARTITION_PARAM).Set(pipe.WorksetId.IntegerValue)


def same_text(new, old, names):
    """The new part gets the description of the old one: the named text parameters that are filled there."""
    for name in names:
        source, target = old.LookupParameter(name), new.LookupParameter(name)
        if source is not None and target is not None and not target.IsReadOnly and source.AsString():
            target.Set(source.AsString())


def _ways(a, b):
    if not _same_size(a, b):
        return [_transition]
    if isinstance(a.Owner, DB.MEPCurve) and isinstance(b.Owner, DB.MEPCurve):
        return [_union]
    return [_direct]


def _state(doc, pair):
    """What must not change: the connected ends of both elements and of their neighbours, and where they are."""
    state, fixed = {}, {}
    for number in pair.ids:
        element = doc.GetElement(gc.make_id(number))
        for c in _ends(element):
            if not c.IsConnected:
                if not isinstance(element, DB.MEPCurve):
                    fixed[(number, c.Id)] = c.Origin   # a head or a fitting stays where it is
            else:
                state[(number, c.Id)] = c.Origin
                for r in c.AllRefs:
                    if r.ConnectorType == DB.ConnectorType.End and r.Owner.Id != c.Owner.Id:
                        for n in _ends(r.Owner):
                            if n.IsConnected:
                                state[(gc.id_int(r.Owner.Id), n.Id)] = n.Origin
    return state, fixed


def _wrong(doc, pair, before, limit):
    """Text of what is wrong after the pair was connected, or None."""
    if not all(_connector(doc, k).IsConnected for k in pair.keys):
        return u"кінці лишились відкритими"
    state, fixed = before
    for key, point in list(state.items()) + list(fixed.items()):
        c = _connector(doc, key)
        if key in state and not c.IsConnected:
            return u"розірвалось з'єднання елемента %d" % key[0]
        if c.Origin.DistanceTo(point) > limit:
            return u"зсунувся елемент %d" % key[0]
    return None


def join(doc, pairs, cfg):
    """Connects the pairs, one undo step. pair.problem stays None when it is connected."""
    group = DB.TransactionGroup(doc, TITLE)
    group.Start()
    try:
        for pair in pairs:
            _join(doc, pair, cfg)
        if [p for p in pairs if p.problem is None]:
            group.Assimilate()
        else:
            group.RollBack()
    except Exception:
        group.RollBack()
        raise


def _join(doc, pair, cfg):
    a, b = [_connector(doc, k) for k in pair.keys]
    if a.IsConnected or b.IsConnected:
        pair.problem = u"уже з'єднано"
        return
    for c in (a, b):
        if c.Owner.Pinned:
            pair.problem = u"елемент закріплено (pin)"
            return
        if doc.IsWorkshared and DB.WorksharingUtils.GetCheckoutStatus(doc, c.Owner.Id) == DB.CheckoutStatus.OwnedByOtherUser:
            pair.problem = u"елемент зайняв інший користувач"
            return
    before = _state(doc, pair)
    for way in _ways(a, b):
        failures = _Failures()
        t = DB.Transaction(doc, TITLE)
        t.Start()
        options = t.GetFailureHandlingOptions()
        options.SetFailuresPreprocessor(failures)
        options.SetClearAfterRollback(True)
        t.SetFailureHandlingOptions(options)
        try:
            way(doc, *[_connector(doc, k) for k in pair.keys])
            doc.Regenerate()
            pair.problem = _wrong(doc, pair, before, gc.to_ft(cfg["moved_mm"]))
        except Exception as error:
            pair.problem = u"%s" % error
        if pair.problem is not None:
            t.RollBack()
        elif t.Commit() != DB.TransactionStatus.Committed:
            pair.problem = u"; ".join(failures.errors) or u"Revit відхилив зміну"
        if pair.problem is None:
            pair.problem = _wrong(doc, pair, before, gc.to_ft(cfg["moved_mm"]))   # read again after the commit
            return


# --- windows -------------------------------------------------------------------------------

def _rows(doc, pairs):
    rows = []
    for p in pairs:
        text = p.text + (u" — %s" % p.problem if p.problem else u"")
        box = gc.Box.of_points(p.points).expanded(gc.to_ft(100))
        side = {"source": u"link", "link_id": -1, "id": 0, "category": u"", "type": u"", "size": u"", "workset": u"",
                "system": u"", "network": None}   # a link side: show_clash paints only "highlight"
        entry = {"a": side, "b": dict(side), "min": [box.lo.X, box.lo.Y, box.lo.Z], "max": [box.hi.X, box.hi.Y, box.hi.Z],
                 "highlight": list(p.ids)}
        rows.append((text, ui.show_place(doc.Title, entry, text, [])))
    return rows


def main():
    doc, uidoc = revit.doc, revit.uidoc
    cfg = settings()
    box = section_box(doc.ActiveView)
    if not box:
        forms.alert(u"Відкрийте 3D-вид з увімкненим section box навколо місця і натисніть кнопку ще раз.", title=TITLE)
        return
    pairs = find(doc, box, cfg)
    ready, dc = [p for p in pairs if not p.dc], [p for p in pairs if p.dc]
    if not ready:
        forms.alert(u"Роз'єднаних кінців поруч не знайдено.\nНа воркcетах DC: %d (їх не чіпаю)." % len(dc), title=TITLE)
        return
    window = ui.ChoiceWindow(TITLE)
    chosen = ui.Checks(window, u"З'єднати (%d)" % len(ready), [(i, p.text, True) for i, p in enumerate(ready)],
                       hint=u"Кінці дивляться один на одного, проміжок до %d мм. Одна дія скасування (Undo). "
                            u"На воркcетах DC є ще %d, їх не чіпаю." % (cfg["gap_mm"], len(dc)))
    window.check = lambda: None if chosen.keys else u"Позначте хоча б одну пару."
    if not window.ask():
        return
    work = [ready[i] for i in chosen.keys]
    join(doc, work, cfg)
    done, left = [p for p in work if p.problem is None], [p for p in work if p.problem is not None]
    ui.ResultWindow(TITLE, u"З'єднано %d з %d, перечитано з моделі. Скасувати: Undo." % (len(done), len(work)), [
        (u"З'єднано (%d)" % len(done), _rows(doc, done), []),
        (u"Не вийшло (%d)" % len(left), _rows(doc, left), []),
        (u"Воркcети DC, не чіпав (%d)" % len(dc), _rows(doc, dc), [])]).show()
