# -*- coding: utf-8 -*-
"""Z6 of Check Zone Rules: branches that do the same job by the same path are one group; inside it every branch.

First apart: the network, system, size (real diameter, not the size text), for pipes also the diameter of the main (the
gas mains 25 and 40 are different networks) and the kind of room (room_kinds).
Shape - the path: where it ends (devices, open ends by size), accessories, tees, turns to the side, turns up / down, and
        for a single line how many bends come before its longest piece. NOT a part of it: how the branch leaves the main
        (tap, wye, straight up or at 45 degrees), reducers, the number of straight pieces.
Way   - branches of one shape: the numbers are equal (unify_tolerance_share 0; more lets turns and tees differ a bit).
Group - a way of at least unify_min_group branches. Equal shapes are one group on any side of the corridor, different
        shapes are not (user, 2026-12-19). A lone way near a group (unify_near_share, to the same side) joins it as a
        deviation, with the difference in words; a way far from all is a group of its own.
Notes - small differences of one branch (a piece more, size of a valve): "≠" in its row. Heights are only shown.
"""
from pyrevit import DB

from coordination.clash import core as gc
from coordination.zone import geometry as g
from coordination.zone import runs


class Shape(object):
    """ends: {text: number} of devices and open ends; valves: {size: number}; turns, rises, tees: numbers;
    before: bends before the longest straight piece (None for a branch that forks)."""

    def __init__(self):
        self.ends, self.valves = {}, {}
        self.turns = self.rises = self.tees = self.accessories = 0
        self.straights = self.fittings = 0
        self.before = None
        self.pieces = []           # lengths of the straight pieces, mm
        self.start = u""           # size of the main where the branch leaves it
        self.side = None           # (axis, +1 / -1): where it goes from the main in plan
        self.shared = False        # a riser common with another branch
        self.end_of_main = False   # the last fitting of the main, where it parts into two branches

    def fixed(self):
        """What must be equal inside one way."""
        return tuple(sorted(self.ends.items())), self.accessories, self.before, self.shared

    def bends(self):
        return self.turns, self.rises, self.tees

    def as_json(self):
        return dict((k, getattr(self, k)) for k in (
            "ends", "valves", "turns", "rises", "tees", "accessories", "straights", "fittings", "before", "pieces", "start",
            "shared", "end_of_main"))


def _directions(model, value, inside):
    """Directions of the connectors of a fitting used by the branch (all of them when it has only two)."""
    manager = gc._connector_manager(model.doc.GetElement(gc.make_id(value)))
    used, every = [], []
    for connector in manager.Connectors if manager is not None else []:
        try:
            if connector.ConnectorType == DB.ConnectorType.Logical:
                continue
            z = connector.CoordinateSystem.BasisZ
            owners = set(gc.id_int(ref.Owner.Id) for ref in connector.AllRefs) if connector.IsConnected else set()
        except Exception:
            continue
        every.append((z.X, z.Y, z.Z))
        if owners & inside:
            used.append((z.X, z.Y, z.Z))
    return every if len(every) <= 2 else used


def _free_ends(model, branch):
    """[(size, vertical)] of the open ends of the pipes where nothing of the branch goes on."""
    items = [model.item(i) for i in branch.ids]
    found = []
    for item in items:
        if not isinstance(item, runs.Segment) or item.category != u"Pipes":
            continue
        for p in item.open:
            if not any(other is not item and runs.body_distance(other, p) <= model.tolerance for other in items):
                found.append((item.size, not item.horizontal))
    return found


def _add(counts, key):
    counts[key] = counts.get(key, 0) + 1


def _accessory_name(item, cfg):
    """A damper / valve in words (accessory_names), else the family name; a valve with its size."""
    name = next((title for word, title in cfg["accessory_names"] if word.lower() in item.title.lower()), item.title)
    sizes = sorted(set(item.size.split(u"-")))   # "15x15-15x15" is 15x15
    return u"%s %s" % (name, u"-".join(sizes)) if item.size else name


def _side(model, branch):
    """(axis, sign): the direction in plan from the main to the farthest end of the branch."""
    main = branch.main.segments[0]
    best = (0.0, 0.0)
    for p in [p for i in branch.ids for p in model.item(i).ends()]:
        along = g.local(p, main.p0, main.dir)[0]
        away = (p[0] - main.p0[0] - main.dir[0] * along, p[1] - main.p0[1] - main.dir[1] * along)
        if g.length(away) > g.length(best):
            best = away
    axis = 0 if abs(best[0]) > abs(best[1]) else 1
    return axis, 1 if best[axis] > 0 else -1


def shape_of(model, branch, used, cfg):
    """used: {id: number of branches that hold it}."""
    shape = Shape()
    inside = set(branch.ids) | branch.main.all_ids() | branch.main.continuation
    shared = [i for i in branch.ids if used[i] > 1]
    shape.end_of_main = bool(shared) and shared[0] == branch.ids[0]
    shape.shared = len(shared) > 1
    mains = [model.item(i) for i in sorted(model.near(branch.ids[0])) if i in branch.main.ids]
    shape.start = mains[0].size if mains else u""
    longest = 0.0
    for place, i in enumerate(branch.ids):
        item = model.item(i)
        if isinstance(item, runs.Segment):
            shape.straights += 1
            size = g.length(g.sub(item.p1, item.p0))
            shape.pieces.append(int(round(gc.to_mm(size))))
            if size > longest:
                longest, shape.before = size, shape.turns + shape.rises
        elif item.kind == u"accessory":
            shape.accessories += 1
            _add(shape.valves, _accessory_name(item, cfg))
        elif item.kind == u"other":
            _add(shape.ends, item.title)
        elif item.kind == u"fitting":
            shape.fittings += 1
            if place == 0:
                continue   # how it leaves the main is no difference
            ways = _directions(model, i, inside)
            if len(ways) > 2:
                shape.tees += len(ways) - 2   # a cross is two tees in one
            elif len(ways) == 2 and g.dot(ways[0], ways[1]) > -0.98:   # not straight through: a bend
                if max(abs(ways[0][2]), abs(ways[1][2])) > 0.1:
                    shape.rises += 1
                else:
                    shape.turns += 1
    for size, vertical in _free_ends(model, branch):
        _add(shape.ends, u"%s %s" % (size, u"опуск" if vertical else u"обрив"))
    shape.side = _side(model, branch)
    if shape.tees or sum(shape.ends.values()) > 1:
        shape.before = None
    return shape


def room_kind(name, cfg):
    """The kind of the room: the first word of a line of room_kinds its name holds, else the name itself."""
    for words in cfg["room_kinds"]:
        if any(w.lower() in name.lower() for w in words):
            return words[0]
    return name


def _key(branch, cfg):
    where = room_kind(branch.target.name, cfg) if branch.target is not None else u"у коридорі"
    return branch.category, branch.system, branch.size, branch.main.size if branch.category == u"Pipes" else u"", where


def _apart(a, b):
    """How many turns and tees two shapes differ by."""
    return sum(abs(x - y) for x, y in zip(a.bends(), b.bends()))


def ways_of(members, cfg):
    """[[branch]]: branches of one shape together, the most frequent first."""
    exact = {}
    for b in members:
        exact.setdefault((b.shape.fixed(), b.shape.bends()), []).append(b)
    ways = []
    for _, same in sorted(exact.items(), key=lambda e: (-len(e[1]), e[1][0].number)):
        for way in ways:
            a, b = way[0].shape, same[0].shape
            if a.fixed() == b.fixed() and _apart(a, b) <= int(cfg["unify_tolerance_share"] * sum(a.bends())):
                way.extend(same)
                break
        else:
            ways.append(list(same))
    return sorted(ways, key=lambda w: (-len(w), w[0].number))


def _near(shape, group, cfg):
    """How far a lone way is from a group (0..1 of their bends), None when it is another path."""
    typical = group[0][0].shape
    if set(shape.ends) != set(typical.ends):
        return None
    if _apart(shape, typical) and shape.side not in [b.shape.side for way in group for b in way]:
        return None
    most = max(sum(shape.bends()), sum(typical.bends()))
    share = _apart(shape, typical) / float(most) if most else 0.0
    return share if share <= cfg["unify_near_share"] else None


def groups_of(members, cfg):
    """[[way]]: the groups, each one its typical way and the ways that deviate from it a little."""
    groups = []
    for way in ways_of(members, cfg):
        shape = way[0].shape
        found = [(near, place) for place, near in enumerate(_near(shape, group, cfg) for group in groups)
                 if near is not None]
        own = len(way) >= cfg["unify_min_group"] and not shape.shared   # repeated: a solution of its own
        if found and not own:
            groups[min(found)[1]].append(way)
        else:
            groups.append([way])
    return groups


def _counts(counts):
    return u", ".join(u"%s ×%d" % (k, n) if n > 1 else k for k, n in sorted(counts.items())) or u"—"


def shape_text(shape):
    return u"поворотів убік %d, змін висоти %d, трійників %d, арматури %d; кінці: %s" % (
        shape.turns, shape.rises, shape.tees, shape.accessories, _counts(shape.ends))


def _minus(a, b):
    """What a has more than b."""
    return dict((k, n - b.get(k, 0)) for k, n in a.items() if n > b.get(k, 0))


def _common(values, every=()):
    """The most frequent value; when two are equally frequent, the one more frequent in every."""
    return max(sorted(set(values)), key=lambda v: (values.count(v), list(every).count(v)))


def _valves(branches):
    return [tuple(sorted(b.shape.valves.items())) for b in branches]


def differences(branch, way, everyone, cfg):
    """What is different from the typical way of the group (everyone), in words."""
    shape, typical = branch.shape, way[0].shape
    parts = []
    if branch not in way:
        for title, a, b in ((u"поворотів убік", shape.turns, typical.turns),
                            (u"змін висоти", shape.rises, typical.rises), (u"трійників", shape.tees, typical.tees)):
            if a != b:
                parts.append(u"%s %d замість %d" % (title, a, b))
        for key in sorted(set(shape.ends) | set(typical.ends)):
            a, b = shape.ends.get(key, 0), typical.ends.get(key, 0)
            if a != b:
                parts.append(u"%s: %d замість %d" % (key, a, b))
        if shape.shared:
            parts.append(u"кінець головної, стояк спільний з іншим відводом")
        if shape.before != typical.before and not parts:
            parts.append(u"інший порядок шляху")
    valves = dict(_common(_valves(way), _valves(everyone)))
    lost, more = _minus(valves, shape.valves), _minus(shape.valves, valves)
    if lost and more:
        parts.append(u"%s, у решти %s" % (_counts(more), _counts(lost)))
    elif lost:
        parts.append(u"немає: %s" % _counts(lost))
    elif more:
        parts.append(u"зайве: %s" % _counts(more))
    if shape.before is not None and not parts:   # a single line: every piece counts
        count = _common([b.shape.straights for b in way])
        if shape.straights != count:
            parts.append(u"прямих шматків %d замість %d (їх довжини %s мм)" % (
                shape.straights, count, u", ".join(u"%d" % p for p in shape.pieces)))
            starts = sorted(set(b.shape.start for b in way if b is not branch))
            if shape.start not in starts:
                parts.append(u"починається від головної %s, а не %s" % (shape.start, u" / ".join(starts)))
    return u"; ".join(parts)


def _box(model, branches):
    boxes = [(model.item(i).lo, model.item(i).hi) for b in branches for i in b.ids]
    return [min(b[0][k] for b in boxes) for k in range(3)], [max(b[1][k] for b in boxes) for k in range(3)]


def _member(model, branch, way, everyone, cfg):
    """One branch of a group as a row of its own."""
    s = branch.shape
    step = cfg["unify_height_step_mm"]
    other = differences(branch, way, everyone, cfg)
    text = u"Відвід %d (від головної %d) → %s; прямих %d, фітингів %d (поворотів убік %d, змін висоти %d, трійників %d), " \
           u"арматури %d; висоти, мм: %s" % (
        branch.number, branch.main.number, branch.target.title() if branch.target is not None else u"у коридорі",
        s.straights, s.fittings, s.turns, s.rises, s.tees, s.accessories,
        u" → ".join(u"%+d" % (v * step) for v in branch.heights) or u"—")
    if s.end_of_main and not s.shared:
        text += u"; кінець головної"
    if other:
        text = u"≠ %s; ВІДМІННІСТЬ: %s" % (text, other)
    lo, hi = _box(model, [branch])
    return {"text": text, "ids": list(branch.ids), "lo": lo, "hi": hi, "number": branch.number, "different": bool(other)}


def rows(branches, model, cfg):
    """Rows of Z6: {text, ids, lo, hi, severity, members}; every branch is a member of exactly one row."""
    used, sorts = {}, {}
    for branch in branches:
        for i in branch.ids:
            _add(used, i)
    for branch in branches:
        branch.shape = shape_of(model, branch, used, cfg)
        sorts.setdefault(_key(branch, cfg), []).append(branch)
    result, single = [], []
    for key, members in sorted(sorts.items()):
        category, system, size, main_size, where = key
        for ways in groups_of(members, cfg):
            everyone = [b for way in ways for b in way]
            if len(everyone) < cfg["unify_min_group"]:
                single.extend(everyone)
                continue
            listed = [_member(model, b, ways[0], everyone, cfg) for b in everyone]
            listed.sort(key=lambda m: m["different"])
            different = len([m for m in listed if m["different"]])
            exact = len(set(b.shape.bends() for b in ways[0])) == 1
            text = u"Група %d: %s %s %s%s → %s — відводів %d, %s. Шлях: %s" % (
                len(result) + 1, runs.SHORT.get(category, category), system, size,
                u" від головної %s" % main_size if main_size else u"", where, len(everyone),
                u"відрізняються %d" % different if different else u"усі однакові" if exact else
                u"приблизно однакові (допуск %d%%)" % round(100 * cfg["unify_tolerance_share"]), shape_text(ways[0][0].shape))
            lo, hi = _box(model, everyone)
            result.append({"text": text, "ids": [i for b in everyone for i in b.ids], "lo": lo, "hi": hi,
                           "severity": u"soft" if different else u"info", "members": listed})
    if single:
        lo, hi = _box(model, single)
        listed = []
        for b in single:
            row = _member(model, b, [b], [b], cfg)
            row["text"] = u"%s: %s" % (b.label(), row["text"])
            listed.append(row)
        result.append({"text": u"Без пари: відводів %d — схожих на них немає" % len(single),
                       "ids": [i for b in single for i in b.ids], "lo": lo, "hi": hi, "severity": u"info",
                       "members": listed})
    return result
