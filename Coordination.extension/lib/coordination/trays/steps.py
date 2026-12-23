# -*- coding: utf-8 -*-
"""Join Trays: joins groups of parallel cable trays where their height changes, all of them with the same bends.

Revit takes the bends from the type of each tray and the slope from the room it finds, so trays of one group get different
joints. Here one vertical bend, one radius, one angle and (when there is room) one place are used for every pair.

A pair: two straight horizontal trays on one line in plan, of one size, at different heights. If a joint is already there,
it is replaced. All pairs or none: when one pair can not be built at an angle, the next smaller angle is tried for all.
The types of the trays do not change (they are switched for a moment, because Revit takes the bend from the type)."""
import math

from pyrevit import forms, revit, script
from pyrevit.api import DB
from System.Collections.Generic import List

from coordination import check_ui as ui, config
from coordination.clash import core as gc
from coordination.pipes import join_ends
from coordination.trays import tees as T

TITLE = u"Join Trays"
SAME = gc.to_ft(0.5)
UP, DOWN = DB.BuiltInParameter.RBS_CURVETYPE_DEFAULT_ELBOWUP_PARAM, DB.BuiltInParameter.RBS_CURVETYPE_DEFAULT_ELBOWDOWN_PARAM


def settings():
    return config.load()["join_trays"]


def type_name(t):
    return t.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM).AsString()


# --- the bends to choose from --------------------------------------------------------------

class Bends(object):
    """The two vertical bends (up, down) that a tray type uses."""

    def __init__(self, symbols, donor):
        self.key = tuple(gc.id_int(s.Id) for s in symbols)
        self.donor = donor          # a tray type that has these bends
        self.used = 0               # how many of the selected trays have them in their type
        names = []
        for s in symbols:
            name = u"%s : %s" % (s.FamilyName, type_name(s))
            if name not in names:
                names.append(name)
        self.text = u" / ".join(names)


def _bends_of(doc, tray_type):
    symbols = []
    for bip in (UP, DOWN):
        p = tray_type.get_Parameter(bip)
        s = doc.GetElement(p.AsElementId()) if p is not None else None
        if not isinstance(s, DB.FamilySymbol):
            return None
        symbols.append(s)
    return Bends(symbols, tray_type.Id)


def bend_options(doc, trays):
    """All bends of the tray types of the model, the most used among the selected trays first (then the widest tray)."""
    found, width = {}, {}
    for tray in trays:
        b = _bends_of(doc, doc.GetElement(tray.GetTypeId()))
        if b is not None:
            found.setdefault(b.key, b).used += 1
            width[b.key] = max(width.get(b.key, 0), tray.Width)
    for t in DB.FilteredElementCollector(doc).OfClass(DB.Electrical.CableTrayType):
        b = _bends_of(doc, t)
        if b is not None:
            found.setdefault(b.key, b)
    return sorted(found.values(), key=lambda b: (-b.used, -width.get(b.key, 0), b.text))


# --- pairs ---------------------------------------------------------------------------------

class Pair(object):
    """a -> b along u. far_a, far_b: the ends that stay. Positions along u are measured from far_a."""

    def __init__(self, doc, a, b, u, ends_a, ends_b):
        self.a, self.b, self.u = a.Id, b.Id, u
        self.far_a, self.near_a = ends_a
        self.near_b, self.far_b = ends_b
        self.dz = self.near_b.Z - self.near_a.Z
        self.length = (self.far_b - self.far_a).DotProduct(u)
        self.mid = ((self.near_a - self.far_a).DotProduct(u) + (self.near_b - self.far_a).DotProduct(u)) / 2
        self.old = []          # ids of the joint that is there now
        self.at = None         # the place of the middle of the slope
        self.problem = None
        self.parts, self.clashes = [], []
        self.text = u"%.0fx%.0f, %s: %d ↔ %d, перепад %.0f мм" % (
            gc.to_mm(a.Width), gc.to_mm(a.Height), type_name(doc.GetElement(a.GetTypeId())),
            gc.id_int(a.Id), gc.id_int(b.Id), gc.to_mm(abs(self.dz)))


def _ends(tray):
    c = tray.Location.Curve
    return c.GetEndPoint(0), c.GetEndPoint(1)


def _flat(tray):
    if not isinstance(tray.Location, DB.LocationCurve) or not isinstance(tray.Location.Curve, DB.Line):
        return False
    a, b = _ends(tray)
    return abs(a.Z - b.Z) < SAME and a.DistanceTo(b) > SAME


def find_pairs(doc, trays, cfg):
    """(pairs, trays without a pair). The closest ends first; every tray is in one pair at most."""
    found = []
    for i, a in enumerate(trays):
        for b in trays[i + 1:]:
            p, q = _ends(a)
            u = (q - p).Normalize()
            r, s = _ends(b)
            if abs((s - r).Normalize().DotProduct(u)) < 0.99999:
                continue
            if (r + s - p - q).DotProduct(u) < 0:
                u = u.Negate()
            ends_a = sorted([p, q], key=lambda e: e.DotProduct(u))
            ends_b = sorted([r, s], key=lambda e: e.DotProduct(u))
            v = ends_b[0] - ends_a[1]
            gap = v.DotProduct(u)
            side = v - u.Multiply(gap)
            side = DB.XYZ(side.X, side.Y, 0).GetLength()
            if side <= gc.to_ft(cfg["side_mm"]) and abs(gap) <= gc.to_ft(cfg["gap_mm"]) and \
                    abs(v.Z) >= gc.to_ft(cfg["min_step_mm"]):
                found.append((abs(gap), a, b, u, ends_a, ends_b))
    used, pairs = set(), []
    for gap, a, b, u, ends_a, ends_b in sorted(found, key=lambda f: f[0]):
        if gc.id_int(a.Id) in used or gc.id_int(b.Id) in used:
            continue
        used |= set([gc.id_int(a.Id), gc.id_int(b.Id)])
        pair = Pair(doc, a, b, u, ends_a, ends_b)
        pair.problem = _blocked(doc, pair, a, b)
        pairs.append(pair)
    return pairs, [t for t in trays if gc.id_int(t.Id) not in used]


def _blocked(doc, pair, a, b):
    """Text of why the pair can not be joined, or None. Fills pair.old."""
    if abs(a.Width - b.Width) > SAME or abs(a.Height - b.Height) > SAME:
        return u"різний розмір лотків"
    if a.GetTypeId() != b.GetTypeId():
        return u"різний тип лотків"
    old = _joint_between(a, pair.near_a, b, pair.near_b)
    if old is None:
        return u"кінець уже з'єднаний з чимось іншим"
    pair.old = old
    for e in [a, b] + [doc.GetElement(i) for i in old]:
        if gc._workset_name(doc, e).strip().upper().endswith(u"DC"):
            return u"воркcет DC"
        if e.Pinned:
            return u"елемент %d закріплено (pin)" % gc.id_int(e.Id)
        if doc.IsWorkshared and DB.WorksharingUtils.GetCheckoutStatus(doc, e.Id) == DB.CheckoutStatus.OwnedByOtherUser:
            return u"елемент %d зайняв інший користувач" % gc.id_int(e.Id)
    return None


def _next(c):
    return [r for r in c.AllRefs if r.ConnectorType == DB.ConnectorType.End and r.Owner.Id != c.Owner.Id]


def _joint_between(a, near_a, b, near_b):
    """Ids of the parts that join the two ends now: [] when both are open, None when one goes somewhere else."""
    start, goal = T.near_conn(a, near_a), T.near_conn(b, near_b)
    if not start.IsConnected and not goal.IsConnected:
        return []
    ids, c = [], start
    for _ in range(12):
        refs = _next(c)
        if len(refs) != 1:
            return None
        c = refs[0]
        if c.Owner.Id == b.Id:
            return ids if c.Id == goal.Id else None
        ids.append(c.Owner.Id)
        rest = [k for k in join_ends._ends(c.Owner) if k.Id != c.Id]
        if len(rest) != 1:
            return None          # a tee: the joint feeds something else too
        c = rest[0]
    return None


def place(pairs, angle, common, cfg):
    """Sets pair.at for every pair: one line across the group when asked and possible. Returns True when all have room."""
    room = gc.to_ft(cfg["bend_room_mm"])
    spans = []
    for p in pairs:
        half = abs(p.dz) / math.tan(math.radians(angle)) / 2
        lo, hi = half + room, p.length - half - room
        if lo > hi:
            p.problem = u"замало місця: між дальніми кінцями %.0f мм, треба %.0f" % (gc.to_mm(p.length), gc.to_mm(2 * (half + room)))
            return False
        spans.append((lo, hi))
        p.at = min(max(p.mid, lo), hi)
    u = pairs[0].u
    if not common or any(abs(p.u.DotProduct(u)) < 0.99999 for p in pairs):
        return True
    line = []       # (lowest, highest, wanted) place along the common axis
    for p, (lo, hi) in zip(pairs, spans):
        sign, base = (1 if p.u.DotProduct(u) > 0 else -1), p.far_a.DotProduct(u)
        ends = sorted([base + sign * lo, base + sign * hi])
        line.append((ends[0], ends[1], base + sign * p.mid))
    wanted = sorted(l[2] for l in line)
    lo, hi = max(l[0] for l in line), min(l[1] for l in line)
    if wanted[-1] - wanted[0] > gc.to_ft(cfg["align_mm"]) or lo > hi:
        return True
    s = min(max(wanted[len(wanted) // 2], lo), hi)
    for p in pairs:
        p.at = abs(s - p.far_a.DotProduct(u))
    return True


# --- building ------------------------------------------------------------------------------

def _set_ends(tray, far, near):
    """Moves the near end of the tray; the direction of its line stays."""
    p, q = _ends(tray)
    first = p.DistanceTo(far) < q.DistanceTo(far)
    tray.Location.Curve = DB.Line.CreateBound(far, near) if first else DB.Line.CreateBound(near, far)


def _retype(trays, type_id):
    for t in trays:
        if t.GetTypeId() != type_id:
            t.ChangeTypeId(type_id)


def _build(doc, pair, bends, angle, cfg):
    """One pair, inside an open transaction. Returns the ids of the new parts: slope, bend, bend."""
    a, b = doc.GetElement(pair.a), doc.GetElement(pair.b)
    own = a.GetTypeId()
    if pair.old:
        doc.Delete(List[DB.ElementId](pair.old))
        doc.Regenerate()
    half = abs(pair.dz) / math.tan(math.radians(angle)) / 2
    low = pair.far_a + pair.u.Multiply(pair.at - half)
    line_b = pair.far_b - pair.u.Multiply(pair.length - pair.at - half)
    _set_ends(a, pair.far_a, low)
    _set_ends(b, pair.far_b, line_b)
    slope = T._copy(doc, a, low, line_b)
    _retype((a, b, slope), bends.donor)
    doc.Regenerate()
    fittings = []
    for tray, corner in ((a, low), (b, line_b)):
        f = doc.Create.NewElbowFitting(T.near_conn(slope, corner), T.near_conn(tray, corner))
        if gc.id_int(f.GetTypeId()) not in bends.key:
            f.ChangeTypeId(gc.make_id(bends.key[0]))
        radius = f.LookupParameter("Bend Radius")
        if cfg["bend_radius_mm"] and radius is not None and not radius.IsReadOnly:
            radius.Set(gc.to_ft(cfg["bend_radius_mm"]))
        fittings.append(f)
    doc.Regenerate()
    _retype((a, b, slope), own)
    doc.Regenerate()
    T._heal(doc, [a.Id, b.Id, slope.Id])
    for f in fittings:
        join_ends._same_workset(doc, f, a)
        join_ends.same_text(f, a, config.load()["zone_layout"]["same_text"])
    join_ends._same_workset(doc, slope, a)
    return [slope.Id] + [f.Id for f in fittings]


def _wrong(doc, pair, bends, before):
    """Reads the pair again: text of what is wrong, or None."""
    a, b = doc.GetElement(pair.a), doc.GetElement(pair.b)
    parts = [doc.GetElement(i) for i in pair.parts]
    if any(e is None for e in parts):
        return u"нова деталь зникла"
    if _joint_between(a, _near(a, pair.far_a), b, _near(b, pair.far_b)) != [parts[1].Id, parts[0].Id, parts[2].Id]:
        return u"кінці не з'єднані"
    if T.gaps(doc, [a.Id, b.Id] + pair.parts):
        return u"між деталями лишився зазор"
    if any(gc.id_int(f.GetTypeId()) not in bends.key for f in parts[1:]):
        return u"Revit поставив інше сімейство"
    if _state(doc, pair) != before:
        return u"змінився дальній кінець, тип або розмір лотка"
    return None


def _near(tray, far):
    p, q = _ends(tray)
    return q if p.DistanceTo(far) < q.DistanceTo(far) else p


def _state(doc, pair):
    """What must not change: type, size, far end and its connection."""
    out = []
    for i, far in ((pair.a, pair.far_a), (pair.b, pair.far_b)):
        e = doc.GetElement(i)
        c = T.near_conn(e, far)
        out.append((gc.id_int(e.GetTypeId()), round(gc.to_mm(e.Width)), round(gc.to_mm(e.Height)),
                    c.IsConnected, c.Origin.DistanceTo(far) < SAME))
    return out


def _solids_of(doc, ids):
    out = []
    for i in ids:
        out += T._solids(doc.GetElement(i))
    return out


def _neighbours(doc, pair):
    """The parts joined to the far ends: they touch the trays, that is no clash."""
    out = []
    for i, far in ((pair.a, pair.far_a), (pair.b, pair.far_b)):
        out += [gc.id_int(r.Owner.Id) for r in _next(T.near_conn(doc.GetElement(i), far))]
    return out


def _clashes(doc, pair, ids, obstacles):
    own = set([gc.id_int(i) for i in ids] + _neighbours(doc, pair))
    hard, soft = obstacles.clashes(doc, _solids_of(doc, ids), own)
    return hard + soft


def join(doc, pairs, bends, angles, common, cfg, links):
    """Joins all pairs, one undo step. Returns the angle used, or None (the model is as before, pair.problem says why)."""
    points = [p for pair in pairs for p in (pair.far_a, pair.near_a, pair.near_b, pair.far_b)]
    before = [_state(doc, p) for p in pairs]
    obstacles = T.Obstacles(doc, points, links)
    known = []       # what the trays already hit is not news
    for p in pairs:
        known.append(set((r[0], r[1]) for r in _clashes(doc, p, [p.a, p.b] + p.old, obstacles)))
    failed = []      # why the first angle did not work
    for angle in angles:
        for p in pairs:
            p.problem = None
        if not place(pairs, angle, common, cfg):
            break          # a smaller angle needs even more room
        group = DB.TransactionGroup(doc, TITLE)
        group.Start()
        try:
            for p, state in zip(pairs, before):
                _one(doc, p, bends, angle, cfg, state)
                if p.problem is not None:
                    break
            if all(p.problem is None for p in pairs):
                # new parts of all pairs, so that one pair is checked against the others too
                obstacles = T.Obstacles(doc, points, links)
                for p, old in zip(pairs, known):
                    p.clashes = [r for r in _clashes(doc, p, [p.a, p.b] + p.parts, obstacles) if (r[0], r[1]) not in old]
                group.Assimilate()
                return angle
        except Exception:
            group.RollBack()
            raise
        group.RollBack()
        failed = failed or [p.problem for p in pairs]
    if failed:
        for p, text in zip(pairs, failed):
            p.problem = text
    return None


def _one(doc, pair, bends, angle, cfg, state):
    t = DB.Transaction(doc, TITLE)
    t.Start()
    try:
        pair.parts = _build(doc, pair, bends, angle, cfg)
        ok, errors = T._commit(t)
        pair.problem = _wrong(doc, pair, bends, state) if ok else (u"; ".join(errors) or u"Revit відхилив зміну")
    except Exception as error:
        if t.HasStarted() and not t.HasEnded():
            t.RollBack()
        pair.problem = u"%s" % error


# --- the button ----------------------------------------------------------------------------

def main():
    doc, uidoc = revit.doc, revit.uidoc
    cfg = settings()
    trays = [e for e in [doc.GetElement(i) for i in uidoc.Selection.GetElementIds()]
             if isinstance(e, DB.Electrical.CableTray) and _flat(e)]
    if len(trays) < 2:
        forms.alert(u"Виділіть горизонтальні лотки з обох боків перепаду висоти (наприклад, 6 лотків для 3 пар) "
                    u"і натисніть кнопку ще раз.", title=TITLE)
        return
    pairs, alone = find_pairs(doc, trays, cfg)
    ready, bad = [p for p in pairs if p.problem is None], [p for p in pairs if p.problem is not None]
    notes = [u"%s — %s" % (p.text, p.problem) for p in bad] + \
            [u"лоток %d — без пари" % gc.id_int(t.Id) for t in alone]
    if not ready:
        forms.alert(u"Немає пар, які можна з'єднати.\n" + u"\n".join(notes), title=TITLE)
        return
    options = bend_options(doc, trays)
    if not options:
        forms.alert(u"У типах лотків цієї моделі не задано вертикальних поворотів.", title=TITLE)
        return
    window = ui.ChoiceWindow(TITLE)
    window.Content.Children[0].Content = u"З'єднати"
    hint = u"Усі пари разом або жодна, одна дія скасування (Undo). Наявні з'єднання цих пар буде замінено."
    if notes:
        hint += u"\nНе ввійшли: " + u"; ".join(notes)
    chosen = ui.Checks(window, u"Пари (%d)" % len(ready), [
        (i, p.text + (u", переробити" if p.old else u""), True) for i, p in enumerate(ready)], hint=hint)
    bend = ui.Choice(window, u"З'єднувач, один для всіх пар", [
        (b.key, b.text + (u" (у типах %d з %d лотків)" % (b.used, len(trays)) if b.used else u"")) for b in options],
        options[0].key, hint=u"Типи самих лотків не змінюються.")
    angle = ui.Choice(window, u"Кут нахилу", [(a, u"%g°" % a) for a in cfg["angles_deg"]], cfg["angles_deg"][0],
                      hint=u"Якщо не стає хоч одна пара, для всіх пробується наступний, менший кут.")
    where = ui.Choice(window, u"Місце перепаду", [(True, u"на одній лінії для всіх пар"), (False, u"посередині кожної пари")], True)
    config_links = script.get_config("AgentTools.JoinTrays")
    loaded = sorted(set(d.Title for d, _ in T.links_of(doc)))
    ticked = [t for t in config_links.get_option("links", []) if t in loaded] or loaded
    checked = ui.Checks(window, u"Перевірити колізії з лінками", [(t, t, t in ticked) for t in loaded],
                        hint=u"Сама модель перевіряється завжди. Колізії лише показуються в кінці, з'єднання вони не зупиняють.")
    window.check = lambda: None if chosen.keys else u"Позначте хоча б одну пару."
    if not window.ask():
        return
    work = [ready[i] for i in chosen.keys]
    bends = [b for b in options if b.key == bend.key][0]
    config_links.links = list(checked.keys)
    script.save_config()
    links = T.links_of(doc, checked.keys)
    used = join(doc, work, bends, [a for a in cfg["angles_deg"] if a <= angle.key], where.key, cfg, links)
    if used is None:
        forms.alert(u"Не вийшло, модель не змінено.\n" + u"\n".join(
            u"%s — %s" % (p.text, p.problem) for p in work if p.problem), title=TITLE)
        return
    uidoc.Selection.SetElementIds(List[DB.ElementId]([i for p in work for i in [p.a, p.b] + p.parts]))
    lines = [u"З'єднано пар: %d, перечитано з моделі." % len(work), u"З'єднувач: %s" % bends.text, u"Кут: %g°" % used]
    hits = sorted(set((r[0], r[2], r[1]) for p in work for r in p.clashes))
    lines.append(u"Нові колізії: " + u"; ".join(u"%s %s %d" % h for h in hits) if hits else u"Нових колізій немає.")
    lines.append(u"Перевірено з: модель, %s." % (
        u", ".join(d.Title for d, _ in links) or u"без лінків"))
    forms.alert(u"\n".join(lines), title=TITLE)
