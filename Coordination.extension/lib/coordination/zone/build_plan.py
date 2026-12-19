# -*- coding: utf-8 -*-
"""Apply Layout, step 1: from a checked proposal to the exact list of changes. Plain numbers (mm, the frame of the corridor:
s along, y across, z over the ceiling), no Revit, so the plan is checked before the model is touched.

net: {id: {cat, part, size, tid, ends: [{k, t, p, d, size, to}], ...}} read by zone/build_model.py.
How a pipe main is moved:
  its straight pipes and tees stay the same elements and move together; a tee turns to the side its branch leaves now;
  a route (a branch, or an end of the main that goes back to its old place) keeps the old pipe that lies on its last leg and
  everything behind it (valve, wall, device): only its inner end moves; what is between goes, new pipes are drawn.
The plan:
  delete [ids]     move [{ids, by}]     turn [{id, at, from, to}]     line {pipe id: {end: point}}
  draw [{like, size, a, b}]             join [{a, b, how}]: how = connect / elbow / transition / change (of a duct)
  an end is [element id, connector number], or ["new", number of the drawn pipe, 0 / 1]
Outside the corridor a proposal lists its steps itself ("reroute", see _reroute).
bodies() and crossings() measure the planned pieces against each other, links() finds the old joints to put together again.
"""
import math

NEAR = 3.0      # mm: the same axis
BEND = 2.0      # mm: a kept pipe may not be raised or lowered by more without moving what is behind it


def add(a, b, k=1.0):
    return [p + k * q for p, q in zip(a, b)]


def sub(a, b):
    return [p - q for p, q in zip(a, b)]


def dot(a, b):
    return sum(p * q for p, q in zip(a, b))


def length(a):
    return math.sqrt(dot(a, a))


def unit(a):
    n = length(a)
    return [p / n for p in a]


def dist(a, b):
    return length(sub(a, b))


class Net(object):
    """The connected elements as they are now."""

    def __init__(self, elements):
        self.el = dict((int(i), x) for i, x in elements.items())

    def ends(self, i):
        return self.el[i]["ends"]

    def end(self, i, k):
        return next(e for e in self.ends(i) if e["k"] == k)

    def curve(self, i):
        return self.el[i]["cat"] in (u"Pipes", u"Ducts")

    def next_to(self, i):
        return [(e["k"], t) for e in self.ends(i) for t in e["to"] if t in self.el]

    def link(self, a, b):
        """Connector numbers of a and b that are joined."""
        ka = next((e for e in self.ends(a) if b in e["to"]), None)
        back = [e for e in self.ends(b) if a in e["to"]]
        if ka is None or not back:
            return None
        return ka["k"], min(back, key=lambda e: dist(e["p"], ka["p"]))["k"]

    def way(self, start, goal, blocked=()):
        """Shortest chain of elements from start to goal (a function of the id, or an id)."""
        done = goal if callable(goal) else lambda i: i == goal
        before, front = {start: None}, [start]
        while front:
            following = []
            for i in front:
                if i != start and done(i):
                    chain = [i]
                    while before[chain[-1]] is not None:
                        chain.append(before[chain[-1]])
                    return chain[::-1]
                for _, t in self.next_to(i):
                    if t not in before and t not in blocked:
                        before[t] = i
                        following.append(t)
            front = following
        return None

    def bend(self, tid, size, short=True):
        """Centre radius of the shortest (or longest) elbow of this size in use with this type of pipe, and an element that
        shows it: (radius, id)."""
        found = []
        for i, x in self.el.items():
            if x["part"] != u"Elbow" or len(x["ends"]) != 2:
                continue
            a, b = x["ends"]
            if a["size"] != size or not any(self.el[t]["tid"] == tid for _, t in self.next_to(i) if self.curve(t)):
                continue
            angle = math.acos(max(-1.0, min(1.0, -dot(a["d"], b["d"]))))
            if angle > 0.5:
                found.append((round(dist(a["p"], b["p"]) / (2 * math.cos(angle / 2)) / math.tan(angle / 2), 1), i))
        return (min(found) if short else max(found)) if found else None

    def reducer(self, one, two, short=True):
        """The shortest (or longest) transition between two sizes in use: (length, id)."""
        found = [(round(dist(x["ends"][0]["p"], x["ends"][1]["p"]), 1), i) for i, x in self.el.items()
                 if x["part"] == u"Transition" and len(x["ends"]) == 2 and
                 sorted(e["size"] for e in x["ends"]) == sorted([one, two])]
        return (min(found) if short else max(found)) if found else None


class Plan(object):
    def __init__(self, net):
        self.net = net
        self.delete, self.move, self.turn, self.line, self.draw, self.join = [], [], [], {}, [], []
        self.rows, self.problems = [], []
        self.by = {}      # id: how far it moves
        self.roots = []   # parts that stay; what hung on them must still hang on them afterwards

    def shift(self, ids, by):
        ids = sorted(ids)
        self.move.append({"ids": ids, "by": by})
        for i in ids:
            self.by[i] = add(self.by.get(i, [0.0, 0.0, 0.0]), by)

    def at(self, i, k):
        """Where this connector is after the moves."""
        if i in self.line and k in self.line[i]:
            return self.line[i][k]
        return add(self.net.end(i, k)["p"], self.by.get(i, [0.0, 0.0, 0.0]))

    def stretch(self, i, k, point):
        self.line.setdefault(i, {})[k] = list(point)

    def as_dict(self):
        return {"delete": sorted(set(self.delete)), "move": self.move, "turn": self.turn, "line": self.line,
                "draw": self.draw, "join": self.join, "rows": self.rows, "problems": self.problems,
                "roots": self.roots}


def _route(plan, name, start, points, keep, like, cfg):
    """Takes the long (welded) fittings when they have room on the whole way, else the short ones; the model has both."""
    for short in (False, True):
        mark = len(plan.draw), len(plan.join), len(plan.problems)
        _way(plan, name, start, points, keep, like, cfg, short)
        if len(plan.problems) == mark[2] or short:
            return
        del plan.draw[mark[0]:], plan.join[mark[1]:], plan.problems[mark[2]:]


def _way(plan, name, start, points, keep, like, cfg, short):
    """Draws the way from the connector start = (id, k, point, direction, size) through the corners to the kept pipe
    keep = (id, k): its inner end comes to the last corner. The old parts between are deleted by the caller.
    start["pipe"]: the start is an old pipe of the same size (p = its far end), it is stretched to the first corner."""
    net = plan.net
    size = net.end(keep[0], keep[1])["size"]
    tid = net.el[like]["tid"]
    far = next(e for e in net.ends(keep[0]) if e["k"] != keep[1])
    end = plan.at(keep[0], far["k"])
    corners = [list(p) for p in points]
    nodes = [start["p"]] + corners + [end]
    legs = [sub(b, a) for a, b in zip(nodes, nodes[1:])]
    bend = net.bend(tid, size, short)
    room = []
    for a, b in zip(legs, legs[1:]):
        angle = math.acos(max(-1.0, min(1.0, dot(unit(a), unit(b)))))
        if angle < 0.02:
            plan.problems.append(u"%s: зайвий кут у шляху" % name)
        if bend is None:
            plan.problems.append(u"%s: у моделі немає коліна такого розміру за зразок" % name)
            return
        room.append(bend[0] * math.tan(angle / 2))
    first = 0.0
    if start["size"] != size:
        cut = net.reducer(start["size"], size, short)
        if cut is None:
            plan.problems.append(u"%s: немає переходу %s → %s за зразок" % (name, start["size"], size))
            return
        first = cut[0]
    for n, leg in enumerate(legs):
        need = (first if n == 0 else room[n - 1]) + (room[n] if n < len(room) else 0.0) + cfg["pipe_min_mm"]
        if length(leg) < need:
            plan.problems.append(u"%s: відрізок %d має %d мм, а коліна і трійник займають %d" % (
                name, n + 1, length(leg), math.ceil(need)))
    if abs(dot(unit(legs[0]), start["d"]) - 1) > 1e-4:
        plan.problems.append(u"%s: виходить не туди, куди дивиться трійник" % name)
    old = sub(far["p"], net.end(keep[0], keep[1])["p"])
    if abs(dot(unit(old), unit(legs[-1])) - 1) > 1e-4:
        plan.problems.append(u"%s: останній відрізок не збігається зі старою трубою %d" % (name, keep[0]))
    plan.stretch(keep[0], keep[1], nodes[-2])
    how = u"connect" if start["size"] == size else u"transition"
    before, drawn = [start["id"], start["k"]], list(zip(nodes[:-2], nodes[1:-1]))
    if start.get("pipe"):
        plan.stretch(start["id"], start["k"], nodes[1])
        how, drawn = u"elbow", drawn[1:]
    for a, b in drawn:
        number = len(plan.draw)
        plan.draw.append({"like": like, "size": size, "a": list(a), "b": list(b), "name": name})
        plan.join.append({"a": ["new", number, 0], "b": before, "how": how, "name": name,
                          "sample": _sample(net, how, tid, size, start["size"], short)})
        before, how = ["new", number, 1], u"elbow"
    plan.join.append({"a": [keep[0], keep[1]], "b": before, "how": how, "name": name,
                      "sample": _sample(net, how, tid, size, start["size"], short)})


def _sample(net, how, tid, size, other, short=False):
    """An element whose family and type the new fitting takes."""
    found = net.bend(tid, size, short) if how == u"elbow" else net.reducer(other, size, short) if how in (u"transition", u"change") else None
    return found[1] if found else None


def _run_ends(net, tee):
    """(the two connectors along the main, the one to the branch)."""
    ends = net.ends(tee)
    run = [e for e in ends if abs(abs(e["d"][0]) - 1) < 1e-3]
    out = [e for e in ends if e not in run and e["to"]]
    return sorted(run, key=lambda e: e["d"][0]), out[0] if len(out) == 1 else None


def _keeper(net, chain_from, blocked, corner, outward):
    """The first old pipe from the main that lies on the last leg: its outer end is further out than the corner.
    Returns (id, inner connector), or None."""
    seen, front = set(blocked), [(chain_from, None)]
    while front:
        following = []
        for i, came in front:
            if i in seen:
                continue
            seen.add(i)
            if net.curve(i) and len(net.ends(i)) == 2:
                inner, outer = sorted(net.ends(i), key=lambda e: came in e["to"] if came else bool(set(e["to"]) & set(blocked)),
                                      reverse=True)
                off = sub(outer["p"], corner)
                along = dot(off, outward)
                across = sub(off, [along * q for q in outward])
                flat = abs(outward[2]) < 0.5
                if dot(sub(outer["p"], inner["p"]), outward) > 0.99 * dist(outer["p"], inner["p"]) and along > 5 and \
                        abs(across[0]) <= NEAR and abs(across[1]) <= NEAR and (not flat or abs(across[2]) <= 10):
                    return i, inner["k"]
            following += [(t, i) for _, t in net.next_to(i)]
        front = following if len(seen) < 60 else []
    return None


def _behind(net, keep, before):
    """The elements behind a kept pipe up to the first vertical pipe: ([ids], (vertical pipe, its upper end))."""
    ids, last, i = [keep], before, keep
    while True:
        following = [t for _, t in net.next_to(i) if t != last and t not in ids]
        if len(following) != 1:
            return ids, None
        last, i = i, following[0]
        if net.curve(i) and abs(net.ends(i)[0]["d"][2]) > 0.9:
            return ids, (i, net.link(last, i)[1])
        ids.append(i)


def _main(plan, number, main, place, ways, ends, cfg):
    net, name = plan.net, main["label"]
    ids = set(main["ids"])
    mine = [w for w in ways if w["main"] == number]
    roots = {}
    for b in main["branches"]:
        if b["number"] in [w["number"] for w in mine]:
            tee, first = next(((t, i) for i in b["ids"] if i in net.el for _, t in net.next_to(i) if t in ids), (None, None))
            roots[b["number"]] = (tee, first)
    hubs = [w for w in mine if net.curve(roots[w["number"]][0])]      # several branches from one riser at the end of the main
    mine = [w for w in mine if w not in hubs]
    tees = sorted(set(roots[w["number"]][0] for w in mine), key=lambda t: net.ends(t)[0]["p"][0])
    axis = _run_ends(net, tees[0])[0][0]["p"]
    by = [0.0, place["y"] - axis[1], place["z"] - axis[2]]
    group = set()
    for a, b in zip(tees, tees[1:]):
        group |= set(net.way(a, b, blocked=set(net.el) - ids))
    riser = None
    if hubs:
        riser = _hub(plan, tees[0], roots[hubs[0]["number"]], hubs, ids)
        group |= set(riser["carry"])
    plan.shift(group | set(tees), by)
    plan.rows.append(u"%s: %d труб і трійників пересунути на %+d мм убік, %+d мм по висоті" % (
        name, len(group | set(tees)), round(by[1]), round(by[2])))
    if riser:
        _raise_hub(plan, riser, by, name)

    used = [w for w in sorted(mine, key=lambda w: w["points"][0][0])]
    for tee, w in zip(tees, used):     # in the order along the main, so no tee goes past another
        run, out = _run_ends(net, tee)
        here = plan.at(tee, run[0]["k"])
        middle = out["p"][0]                     # the main is not always cut in the middle of its tee
        ds = w["points"][0][0] - middle
        off = [0.0, place["y"] - here[1], place["z"] - here[2]]      # a tee may stand some mm off the axis of its main
        ds = ds if abs(ds) > 0.6 else 0.0
        if ds or length(off) > 0.1:
            plan.shift([tee], [ds, off[1], off[2]])
            for e in run:
                for t in e["to"]:
                    if t in group and net.curve(t):
                        plan.stretch(t, net.link(tee, t)[1], plan.at(tee, e["k"]))
                        plan.join.append({"a": [tee, e["k"]], "b": [t, net.link(tee, t)[1]], "how": u"connect",
                                          "name": name, "sample": None})
            plan.rows.append(u"%s: трійник %d посунути вздовж труби на %+d мм" % (name, tee, round(ds)) if ds else
                             u"%s: трійник %d поставити на вісь труби (був на %.1f мм збоку)" % (name, tee, length(off)))
        centre = [w["points"][0][0], place["y"], place["z"]]
        to = unit(sub(w["points"][1], w["points"][0]))
        reach = dist(out["p"], [middle, run[0]["p"][1], run[0]["p"][2]])
        if dist(out["d"], to) > 1e-3:
            plan.turn.append({"id": tee, "at": centre, "from": out["d"], "to": to})
        _branch(plan, w, roots[w["number"]], ids, {"id": tee, "k": out["k"], "p": add(centre, to, reach), "d": to,
                                                  "size": out["size"]}, out["size"], cfg)
    for side, tee, sign in ((u"start", tees[0], -1), (u"end", tees[-1], 1)):
        if side not in ends:
            continue
        e = next(x for x in _run_ends(net, tee)[0] if x["d"][0] * sign > 0)
        keep = ends[side]["keep"]
        chain = net.way(tee, keep, blocked=set(net.el) - ids - set([keep]))
        if chain is None:
            plan.problems.append(u"%s: кінець не веде до труби %d" % (name, keep))
            continue
        gone = [i for i in chain[1:-1]]
        plan.delete += gone
        last = ends[side]["points"][-1]
        inner = net.link(chain[-2], keep)[1]
        plan.rows.append(u"%s, %s: повернути на старе місце біля %.1f м, прибрати %d частин" % (
            name, u"початок" if side == u"start" else u"кінець", last[0] / 1000.0, len(gone)))
        _route(plan, u"%s, %s" % (name, u"початок" if side == u"start" else u"кінець"),
               {"id": tee, "k": e["k"], "p": plan.at(tee, e["k"]), "d": e["d"], "size": e["size"]},
               ends[side]["points"], (keep, inner), keep, cfg)


def _branch(plan, w, root, mains, start, tee_size, cfg):
    net, name = plan.net, u"відвід %d, %s" % (w["number"], w["label"])
    tee, first = root
    points = [list(p) for p in w["points"]]
    outward = unit(sub(points[-1], points[-2]))
    keep = _keeper(net, first, mains, points[-2], outward)
    corners = points[1:-1]
    if keep is None and not w["to_wall"]:                      # straight to the drop of a head
        outward = [0.0, 0.0, -1.0]
        keep = _keeper(net, first, mains, points[-1], outward)
        corners = points[1:]
        if len(corners) == 1:
            corners[0][2] = points[0][2]                       # the drop starts where the main is
    if keep is None:
        plan.problems.append(u"%s: не знайдено стару трубу на останньому відрізку" % name)
        return
    chain = net.way(first, keep[0], blocked=mains) if first != keep[0] else [first]
    plan.delete += chain[:-1]
    rise = points[-1][2] - net.end(*keep)["p"][2]
    if abs(outward[2]) < 0.5 and abs(rise) > 0.6:
        ids, drop = _behind(net, keep[0], chain[-2] if len(chain) > 1 else tee)
        if drop is None:
            plan.problems.append(u"%s: труба в стіні на %d мм не на тій висоті" % (name, round(rise)))
            return
        plan.shift(ids, [0.0, 0.0, rise])
        plan.stretch(drop[0], drop[1], plan.at(ids[-1], net.link(ids[-1], drop[0])[0]))
        plan.join.append({"a": [ids[-1], net.link(ids[-1], drop[0])[0]], "b": [drop[0], drop[1]], "how": u"connect",
                          "name": name, "sample": None})
        plan.rows.append(u"%s: кран і труба за ним на %+d мм по висоті" % (name, round(rise)))
    for c in corners[-1:]:                                      # exactly on the axis of the old pipe (parts of a mm)
        p = plan.at(*keep)
        for n in (0, 1, 2):
            if abs(outward[n]) < 0.5 and abs(c[n] - p[n]) <= BEND:
                c[n] = p[n]
    if len(corners) > 1:
        for a, b in zip(corners[::-1], corners[-2::-1]):
            for n in (0, 1, 2):
                if abs(a[n] - b[n]) <= BEND:
                    b[n] = a[n]
    if not corners:
        start = dict(start)
        p = plan.at(*keep)
        if dist(p[:1] + p[2:], start["p"][:1] + start["p"][2:]) > BEND:
            plan.problems.append(u"%s: пряма труба не на осі трійника" % name)
    if w.get("valve"):
        _valve(plan, name, keep, outward, w["valve"])
    plan.rows.append(u"%s: прокласти наново від трійника до труби %d, колін %d, прибрати %d частин" % (
        name, keep[0], len(corners), len(chain) - 1))
    if not corners:
        net_size = net.end(*keep)["size"]
        how = u"connect" if net_size == tee_size else u"transition"
        plan.stretch(keep[0], keep[1], start["p"])
        plan.join.append({"a": list(keep), "b": [start["id"], start["k"]], "how": how, "name": name,
                          "sample": _sample(net, how, net.el[keep[0]]["tid"], net_size, tee_size)})
        return
    _route(plan, name, start, corners, keep, keep[0], cfg)


def _valve(plan, name, keep, outward, step):
    """The valve behind the kept pipe goes towards the main, the pipes before and behind it are stretched."""
    net = plan.net
    ids, last, i = [], None, keep[0]
    k = next(e["k"] for e in net.ends(i) if e["k"] != keep[1])
    while True:
        following = [t for t in net.end(i, k)["to"] if t in net.el] if last is None else \
            [t for _, t in net.next_to(i) if t != last]
        if len(following) != 1:
            plan.problems.append(u"%s: за краном немає труби" % name)
            return
        last, i = i, following[0]
        if net.curve(i):
            break
        ids.append(i)
    plan.shift(ids, [-step * v for v in outward])
    for pipe, part in ((keep[0], ids[0]), (i, ids[-1])):
        kp, ko = net.link(pipe, part)
        plan.stretch(pipe, kp, plan.at(part, ko))
    plan.rows.append(u"%s: кран %s на %d мм ближче до головної труби" % (
        name, u", ".join(u"%d" % x for x in ids if net.el[x]["cat"] == u"Pipe Accessories"), step))


def _hub(plan, tee, root, hubs, ids):
    """Branches that leave through one riser with a tee on top: {carry: moves with the main, riser, hub, arms}."""
    net = plan.net
    pipe, first = root
    is_hub = lambda i: net.el[i]["part"] == u"Tee"
    chain = [pipe] + net.way(first, is_hub, blocked=ids)
    inner = net.way(tee, pipe, blocked=set(net.el) - ids)
    hub, riser = chain[-1], chain[-2]
    return {"carry": inner[1:] + chain[1:-2], "riser": riser, "hub": hub, "below": chain[-3], "level": hubs[0]["points"][1][2],
            "arms": [t for _, t in net.next_to(hub) if t != riser], "ways": hubs}


def _raise_hub(plan, riser, by, name):
    net = plan.net
    hub, pipe = riser["hub"], riser["riser"]
    plan.shift([hub], [0.0, by[1], 0.0])
    for other in (riser["below"], hub):
        ko, kp = net.link(other, pipe)
        plan.stretch(pipe, kp, plan.at(other, ko))
        plan.join.append({"a": [other, ko], "b": [pipe, kp], "how": u"connect", "name": name, "sample": None})
    for arm in riser["arms"]:
        kh, ka = net.link(hub, arm)
        plan.stretch(arm, ka, plan.at(hub, kh))
        plan.join.append({"a": [hub, kh], "b": [arm, ka], "how": u"connect", "name": name, "sample": None})
    plan.rows.append(u"%s: стояк на початку з трійником %d іде разом з трубою (відводи %s)" % (
        name, hub, u", ".join(u"%d" % w["number"] for w in riser["ways"])))


def _duct(plan, change, cfg):
    """A crossing duct gets a new size and a new way between its two old ends."""
    net, name, s = plan.net, change["what"], float(change["s"])
    left, right = change["keep"]
    chain = net.way(left, right)
    plan.delete += chain[1:-1]
    size = [float(v) for v in change["size"]]
    ends = []
    for keep, other in ((left, chain[1]), (right, chain[-2])):
        k = net.link(keep, other)[0]
        ends.append((keep, k, net.end(keep, k)))
    nodes = [[s, float(y), float(z)] for y, z in change["path"]]
    nodes[0][2], nodes[-1][2] = ends[0][2]["p"][2], ends[1][2]["p"][2]
    tid, bend = net.el[left]["tid"], None
    old = ends[0][2]["size"]
    bend = net.bend(tid, old)
    radius = bend[0] - old[1] / 2.0 + size[1] / 2.0           # the same inner radius
    cut, joint = cfg["duct_transition_mm"] / 2.0, []           # the transition stands with its middle at the end of the path
    for a, b, c in zip(nodes, nodes[1:], nodes[2:]):
        u, v = unit(sub(b, a)), unit(sub(c, b))
        joint.append(radius * math.tan(math.acos(max(-1.0, min(1.0, dot(u, v)))) / 2))
    before = None
    for n, (a, b) in enumerate(zip(nodes, nodes[1:])):
        need = (joint[n - 1] if n else 0.0) + (joint[n] if n < len(joint) else 0.0) + cfg["pipe_min_mm"]
        if n in (0, len(nodes) - 2):
            need += cut
        if dist(a, b) < need:
            plan.problems.append(u"%s: відрізок %d має %d мм, треба %d" % (name, n + 1, dist(a, b), math.ceil(need)))
        number = len(plan.draw)
        plan.draw.append({"like": left, "size": size, "a": list(a), "b": list(b), "name": name})
        if before is not None:
            plan.join.append({"a": ["new", number, 0], "b": before, "how": u"elbow", "name": name, "sample": bend[1]})
        before = ["new", number, 1]
    first = len(plan.draw) - len(nodes) + 1
    for (keep, k, e), new, node in ((ends[0], ["new", first, 0], nodes[0]), (ends[1], before, nodes[-1])):
        node = [e["p"][0], node[1], node[2]]                  # the transition may also step aside
        plan.stretch(keep, k, node)
        far = next(x for x in net.ends(keep) if x["k"] != k)
        if dot(sub(node, far["p"]), e["d"]) < cut + cfg["pipe_min_mm"]:
            plan.problems.append(u"%s: стара частина %d закоротка" % (name, keep))
        plan.join.append({"a": new, "b": [keep, k], "how": u"change", "name": name, "sample": None})
    plan.rows.append(u"%s: прибрати %d частин, накреслити %d відрізки %d×%d" % (
        name, len(chain) - 2, len(nodes) - 1, size[0], size[1]))


def _reroute(plan, steps, cfg):
    """Changes that the proposal lists one by one, for mains behind the wall. Steps, in this order:
      {"do": "move", "ids", "by"}                    parts that stay together
      {"do": "turn", "id", "branch": the part now on the branch of the tee, "to": direction}
      {"do": "straight", "from": pipe, "to": part}   the pipe goes straight on to the part, what was between is deleted
      {"do": "way", "from": part, "points", "to": pipe, "cut": point}   new pipes through the corners to the old pipe; what was
                                                     between is deleted; cut: where a pipe ends and the smaller size begins
    "samples" of a step: ids of a typical branch near by, when the changed one has no fittings of the wanted size to copy.
    Then every pipe between parts that moved differently gets the length it needs (only along its own axis)."""
    net = plan.net
    for s in steps:
        if s["do"] == "move":
            plan.shift(s["ids"], s["by"])
        elif s["do"] == "turn":
            k = net.link(s["id"], s["branch"])[0]
            run = [e for e in net.ends(s["id"]) if e["k"] != k and e["to"]]
            e = net.end(s["id"], k)
            middle = plan.at(s["id"], run[0]["k"])
            plan.turn.append({"id": s["id"], "at": middle, "from": e["d"], "to": s["to"], "axis": run[0]["d"]})
    for s in steps:
        if s["do"] not in ("straight", "way"):
            if s["do"] in ("move", "turn"):
                plan.rows.append(u"%s: %s" % (s["name"], u"повернути трійник %d" % s["id"] if s["do"] == "turn" else
                                 u"пересунути %d частин на %s мм (вздовж, убік, вгору)" % (
                                     len(s["ids"]), u" / ".join(u"%+d" % round(v) for v in s["by"]))))
            continue
        name, first, last = s["name"], s["from"], s["to"]
        chain = net.way(first, last)
        if chain is None:
            plan.problems.append(u"%s: %d і %d не з'єднані" % (name, first, last))
            continue
        plan.delete += chain[1:-1]
        plan.roots.append(first)
        k = net.link(first, chain[1])[0]
        inner = net.link(chain[-2], last)[1]
        if s["do"] == "straight":
            goal, far = _where(plan, last, inner), next(plan.at(first, e["k"]) for e in net.ends(first) if e["k"] != k)
            if _aside(sub(goal, far), net.end(first, k)["d"]) > cfg["straight_mm"]:
                plan.problems.append(u"%s: %d не на осі труби %d" % (name, last, first))
            plan.stretch(first, k, goal)
            plan.join.append({"a": [last, inner], "b": [first, k], "how": u"connect", "name": name, "sample": None})
            plan.rows.append(u"%s: труба %d іде прямо до %d, прибрати %d частин" % (name, first, last, len(chain) - 2))
            continue
        e = net.end(first, k)
        turned = next((t for t in plan.turn if t["id"] == first), None)
        start = {"id": first, "k": k, "size": e["size"], "p": _where(plan, first, k),
                 "d": turned["to"] if turned and dist(e["d"], turned["from"]) < 1e-3 else e["d"]}
        if net.curve(first) and "cut" in s:
            start["p"] = list(s["cut"])
            plan.stretch(first, k, s["cut"])
        elif net.curve(first):
            start["p"], start["pipe"] = next(plan.at(first, x["k"]) for x in net.ends(first) if x["k"] != k), True
        corners = _snapped([list(p) for p in s["points"]], start, plan.at(last, inner), net.end(last, inner)["d"])
        plan.rows.append(u"%s: нова труба від %d до %d, колін %d, прибрати %d частин" % (
            name, first, last, len(corners), len(chain) - 2))
        _route(plan, name, start, corners, (last, inner), last, cfg)
    used = set(tuple(e) for j in plan.join for e in (j["a"], j["b"]) if e[0] != "new")
    for a in sorted(net.el):
        for b in sorted(set(t for _, t in net.next_to(a))):
            if a > b or a in plan.delete or b in plan.delete or net.link(a, b) is None:
                continue
            ka, kb = net.link(a, b)
            if (a, ka) in used or (b, kb) in used:
                continue
            gap = sub(sub(_where(plan, b, kb), _where(plan, a, ka)), sub(net.end(b, kb)["p"], net.end(a, ka)["p"]))
            if length(gap) < 0.05:
                continue
            pipe, k, goal = (a, ka, _where(plan, b, kb)) if net.curve(a) else (b, kb, _where(plan, a, ka))
            far = next((plan.at(pipe, e["k"]) for e in net.ends(pipe) if e["k"] != k), None) if net.curve(pipe) else None
            if far is None or _aside(gap, net.end(pipe, k)["d"]) > cfg["straight_mm"]:
                plan.problems.append(u"%d і %d розійдуться, а труби між ними немає" % (a, b))
            elif dot(sub(goal, far), net.end(pipe, k)["d"]) < cfg["pipe_min_mm"]:
                plan.problems.append(u"Для труби %d між сусідами немає місця" % pipe)
            else:
                plan.stretch(pipe, k, goal)


def _aside(v, axis):
    return length(sub(v, [dot(v, axis) * q for q in axis]))


def _snapped(corners, start, goal, axis):
    """The corners exactly on the axes of what they join (they are given in round mm)."""
    for c, p, d in ((corners[0], start["p"], start["d"]), (corners[-1], goal, axis)):
        for n in (0, 1, 2):
            if abs(d[n]) < 0.5 and abs(c[n] - p[n]) <= BEND:
                c[n] = p[n]
    for a, b in zip(corners[::-1], corners[-2::-1]):
        for n in (0, 1, 2):
            if abs(a[n] - b[n]) <= BEND and not (b is corners[0] and abs(start["d"][n]) < 0.5):
                b[n] = a[n]
    return corners


def links(net, plan):
    """Old joints between parts that stay: [(a, ka, b, kb, state)]: 0 nothing happens, 1 they come apart while the parts are
    moved and are joined again, 2 they come apart for good (a new way is drawn between them)."""
    other = {}
    for j in plan["join"]:
        if j["a"][0] != "new" and j["b"][0] != "new" and j["how"] == u"connect":
            continue
        for e in (j["a"], j["b"]):
            if e[0] != "new":
                other[tuple(e)] = True
    gone, result = set(plan["delete"]), []
    by, line = {}, dict((int(i), v) for i, v in plan["line"].items())
    for m in plan["move"]:
        for i in m["ids"]:
            by[i] = add(by.get(i, [0.0, 0.0, 0.0]), m["by"])
    turned = set(t["id"] for t in plan["turn"])
    for a in sorted(net.el):
        for e in net.ends(a):
            for b in e["to"]:
                if b not in net.el or a > b or a in gone or b in gone or net.link(a, b) is None:
                    continue
                ka, kb = net.link(a, b)
                if ka != e["k"]:
                    continue
                moved = dist(by.get(a, [0.0] * 3), by.get(b, [0.0] * 3)) > 0.01 or a in turned or b in turned or \
                    ka in line.get(a, {}) or kb in line.get(b, {})
                if (a, ka) in other or (b, kb) in other:
                    result.append((a, ka, b, kb, 2))
                elif moved or a in by or b in by or a in line or b in line:
                    result.append((a, ka, b, kb, 1 if moved else 0))
    return result


def bodies(net, plan):
    """The straight pieces as they will be: [{"name", "ids", "a", "b", "size", "touch": what they are joined to}].
    Of an old pipe that only gets longer: the new length; a shorter one takes no new place."""
    by, line, result = {}, dict((int(i), v) for i, v in plan["line"].items()), []
    for m in plan["move"]:
        for i in m["ids"]:
            by[i] = add(by.get(i, [0.0, 0.0, 0.0]), m["by"])
    joined = {}
    for j in plan["join"]:
        a, b = [(u"new", e[1]) if e[0] == "new" else e[0] for e in (j["a"], j["b"])]
        joined.setdefault(a, set()).add(b)
        joined.setdefault(b, set()).add(a)
    for a, _, b, _, state in links(net, plan):
        if state == 2:
            continue
        joined.setdefault(a, set()).add(b)
        joined.setdefault(b, set()).add(a)
    for n, d in enumerate(plan["draw"]):
        result.append({"key": (u"new", n), "name": d["name"], "a": d["a"], "b": d["b"], "size": d["size"]})
    turned = dict((t["id"], t) for t in plan["turn"])
    for i in sorted(set(by) | set(line)):
        x, step = net.el[i], by.get(i, [0.0] * 3)
        name = u"%s [%d]" % (x["type"], i)
        ends = x["ends"] if net.curve(i) else [e for e in x["ends"] if e["to"]]     # a family may have unused ones
        if net.curve(i):
            old = [add(e["p"], step) for e in ends]
            new = [line.get(i, {}).get(e["k"], p) for e, p in zip(ends, old)]
            if length(step) > 0.01:
                result.append({"key": i, "name": name, "a": new[0], "b": new[1], "size": ends[0]["size"]})
                continue
            for n in (0, 1):
                if dot(sub(new[n], old[n]), sub(old[n], old[1 - n])) > 0.01:
                    result.append({"key": i, "name": name, "a": old[n], "b": new[n], "size": ends[0]["size"]})
        elif len(ends) > 1:
            t = turned.get(i)
            middle = t["at"] if t else [sum(add(e["p"], step)[n] for e in ends) / len(ends) for n in (0, 1, 2)]
            for e in ends:
                p = add(e["p"], step)
                if t and dist(e["d"], t["from"]) < 1e-3:
                    p = add(t["at"], t["to"], abs(dot(sub(p, t["at"]), t["from"])))
                if dist(p, middle) > 1:
                    result.append({"key": i, "name": name, "a": middle, "b": p, "size": e["size"]})
    for x in result:
        x["touch"] = joined.get(x["key"], set())
    return result


def _apart(p, q, r, s):
    """Distance between the segments pq and rs."""
    d1, d2, w = sub(q, p), sub(s, r), sub(p, r)
    a, e, f, c, b = dot(d1, d1), dot(d2, d2), dot(d2, w), dot(d1, w), dot(d1, d2)
    down = a * e - b * b
    t1 = min(1.0, max(0.0, (b * f - c * e) / down)) if down > 1e-6 * a * e else 0.0
    t2 = (b * t1 + f) / e
    if not 0 <= t2 <= 1:
        t2 = min(1.0, max(0.0, t2))
        t1 = min(1.0, max(0.0, (b * t2 - c) / a))
    return dist(add(p, d1, t1), add(r, d2, t2))


def crossings(parts, outside, limit):
    """Pairs of the new pieces whose bodies go into each other; parts of one branch, joined one after another, are left out."""
    half = lambda x: outside.get(x["size"][0], x["size"][0]) / 2.0 if len(x["size"]) == 1 else min(x["size"]) / 2.0
    near = {}
    for x in parts:
        near.setdefault(x["key"], set()).update(x["touch"])
    found = {}
    for n, x in enumerate(parts):
        for y in parts[n + 1:]:
            a, b = x["key"], y["key"]
            if a == b or b in near[a] or a in near[b] or near[a] & near[b] or \
                    any(near.get(t, set()) & near[b] for t in near[a]):      # up to two fittings between them
                continue
            d = _apart(x["a"], x["b"], y["a"], y["b"]) - half(x) - half(y)
            if d < -limit:
                key = u"%s × %s" % tuple(sorted([x["name"], y["name"]]))
                found[key] = min(found.get(key, 0), d)
    return [u"%s: %d мм" % (k, -v) for k, v in sorted(found.items())]


def build(corridor, row, proposal, elements, floor, cfg):
    """row: the corridor of the report of exchange.check(). Returns the plan; it must have no problems to be applied."""
    net = Net(elements)
    plan = Plan(net)
    ways = [dict(w, points=[[p[0], p[1], p[2] - floor] for p in w["points"]]) for w in row["ways"]]
    for w in ways:                                                # to a head: level, a drop of some mm is made by its own pipe
        if not w["to_wall"] and len(w["points"]) == 2 and abs(w["points"][1][2] - w["points"][0][2]) <= cfg["min_offset_mm"]:
            w["points"][1][2] = w["points"][0][2]
    if row["lost"]:
        plan.problems.append(u"Відводи без шляху: %s" % u", ".join(u"%d" % w["number"] for w in row["lost"]))
    for key, wanted in sorted(proposal["mains"].items(), key=lambda m: int(m[0])):
        main = next(m for m in corridor["mains"] if m["number"] == int(key))
        if isinstance(wanted, list) or main["category"] != u"Pipes" or "w" in wanted:
            plan.problems.append(u"%s: кнопка вміє рухати лише труби на одній осі" % main["label"])
            continue
        missing = [i for i in main["ids"] if i not in net.el]
        if missing:
            plan.problems.append(u"%s: частин уже немає в моделі: %s" % (main["label"], missing))
            continue
        place = {"y": float(wanted["y"]), "z": wanted["z"] + main["pieces"][0]["h"] / 2.0}
        _main(plan, main["number"], main, place, ways, proposal.get("ends", {}).get(key, {}), cfg)
    for change in proposal.get("ducts", []):
        _duct(plan, change, cfg)
    _reroute(plan, proposal.get("reroute", []), cfg)
    twice = set(plan.delete) & (set(plan.by) | set(plan.line))
    if twice:
        plan.problems.append(u"Ті самі частини і рухаються, і видаляються: %s" % sorted(twice))
    for i in sorted(set(plan.delete) | set(plan.by) | set(plan.line)):
        x = net.el[i]
        if x["ws"].strip().upper().endswith(u"DC"):
            plan.problems.append(u"%d на воркcеті %s, його не чіпаю" % (i, x["ws"]))
        if i in plan.delete and x["cat"] not in (u"Pipes", u"Ducts", u"Pipe Fittings", u"Duct Fittings"):
            plan.problems.append(u"%d (%s) не можна видаляти: це не труба і не фітинг" % (i, x["cat"]))
        if x["pin"]:
            plan.problems.append(u"%d закріплено (pin)" % i)
        if x["own"] == u"OwnedByOtherUser":
            plan.problems.append(u"%d зайняв інший користувач" % i)
    result = plan.as_dict()
    for a, ka, b, kb, state in links(net, result):
        if state == 2:
            continue
        gap = dist(_where(plan, a, ka), _where(plan, b, kb))
        was = dist(net.end(a, ka)["p"], net.end(b, kb)["p"])
        if gap > was + 0.2:
            result["problems"].append(u"%d і %d розійдуться на %.1f мм" % (a, b, gap))
    result["problems"] += [u"Клеш у самому плані: " + t for t in
                           crossings(bodies(net, result), outside_sizes(net), cfg["clash_tolerance_mm"])]
    return result


def outside_sizes(net):
    """Outer diameter by nominal size, from the pipes that were read (the largest, of all the pipe types)."""
    result = {}
    for x in net.el.values():
        if x["cat"] == u"Pipes" and x.get("out"):
            size = x["ends"][0]["size"][0]
            result[size] = max(result.get(size, 0.0), x["out"])
    return result


def _where(plan, i, k):
    """The connector after everything, also of a tee that was turned."""
    e = plan.net.end(i, k)
    for t in plan.turn:
        if t["id"] == i and dist(e["d"], t["from"]) < 1e-3:
            return add(t["at"], t["to"], abs(dot(sub(plan.at(i, k), t["at"]), t["from"])))
    return plan.at(i, k)
