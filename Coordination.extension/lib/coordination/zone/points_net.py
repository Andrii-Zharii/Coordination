# -*- coding: utf-8 -*-
"""Networks to points, step 2 (no Revit): the file of points_read.py -> networks, red points and broken places.

1. Elements joined in the model make pieces of networks. Equipment and plumbing fixtures end a network (cold water does not
   go on into hot water through a heater): every connector of theirs is an end of its own.
2. Broken networks: an open end looks for its continuation. Nothing is changed in the model, the join exists only here.
   Every join says how it was found and how sure it is:
     sure    touch  two ends that face each other, up to gap_mm apart, on one axis
     sure    body   the end stands in the side of another pipe / duct (a tee that was not modelled)
     likely  side   two ends that face each other but are shifted, or overlap more
     likely  double two ends in one place that look the same way (a pipe drawn over a fitting)
     likely  corner the axes of two ends meet close by (an elbow is missing)
     likely  piece  two ends on one axis with a piece missing between them
     likely  device an end stops beside a connector of a device
     to check loop  the ends touch, but they are in one network already: not joined, a ring would appear
   Different systems are never joined; where they touch, the place goes to "suspect".
3. Red points: heads, connectors of devices, terminals, outlets low in the rooms, places where a network leaves
   the floor, and the ends that stay open over the ceiling.
Millimetres."""
import io
import json
import math

LIMITS = {"gap_mm": 60, "overlap_mm": 100, "axis_mm": 5, "side_mm": 60, "double_mm": 10, "skew_mm": 15, "corner_mm": 150, "piece_mm": 600, "device_mm": 130, "body_mm": 10,
          "outlet_mm": 2000, "slab_mm": 400}
DOMAINS = (u"DomainPiping", u"DomainHvac", u"DomainCableTrayConduit")
ENDS_NET = (u"Plumbing Fixtures", u"Mechanical Equipment")          # a network does not go through them
DEVICES = ENDS_NET + (u"Sprinklers", u"Air Terminals")
KINDS = {u"DomesticColdWater": u"cold", u"DomesticHotWater": u"hot", u"Sanitary": u"drain", u"Vent": u"drain",
         u"FireProtectWet": u"fire", u"FireProtectDry": u"fire", u"FireProtectPreaction": u"fire", u"FireProtectOther": u"fire"}
CLASSES = {u"Domestic Cold Water": u"cold", u"Domestic Hot Water": u"hot", u"Sanitary": u"drain", u"Vent": u"drain",
           u"Fire Protection Wet": u"fire", u"Fire Protection Dry": u"fire", u"Fire Protection Other": u"fire"}


def sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def move(p, d, t):
    return (p[0] + d[0] * t, p[1] + d[1] * t, p[2] + d[2] * t)


def dist(a, b):
    v = sub(a, b)
    return math.sqrt(dot(v, v))


class End(object):
    def __init__(self, element, c):
        self.e, self.k, self.p, self.d, self.size = element, c["k"], tuple(c["p"]), tuple(c["d"]), c["size"]
        self.dom, self.use, self.to = c["dom"], c.get("for", u""), c["to"]
        self.device = element["cat"] in DEVICES
        self.node = (element["id"], c["k"]) if element["cat"] in ENDS_NET else element["id"]
        self.join = None


class Groups(object):
    """Pieces of networks; every piece knows its systems."""

    def __init__(self):
        self.parent, self.systems = {}, {}

    def add(self, node, system):
        self.parent[node] = node
        self.systems[node] = set([system]) if system else set()

    def root(self, node):
        while self.parent[node] != node:
            self.parent[node] = self.parent[self.parent[node]]
            node = self.parent[node]
        return node

    def join(self, a, b):
        a, b = self.root(a), self.root(b)
        if a != b:
            self.parent[b] = a
            self.systems[a] |= self.systems.pop(b)

    def fit(self, a, b):
        """Both pieces are of one system, or one of them has none yet."""
        a, b = self.systems[self.root(a)], self.systems[self.root(b)]
        return not a or not b or bool(a & b)


class Grid(object):
    """Finds what is close without comparing everything with everything."""

    def __init__(self, cell):
        self.cell, self.map = float(cell), {}

    def _index(self, p):
        return tuple(int(math.floor(v / self.cell)) for v in p)

    def add(self, p, item):
        self.map.setdefault(self._index(p), []).append(item)

    def near(self, p):
        i, j, k = self._index(p)
        for x in (i - 1, i, i + 1):
            for y in (j - 1, j, j + 1):
                for z in (k - 1, k, k + 1):
                    for item in self.map.get((x, y, z), ()):
                        yield item


class Model(object):
    def __init__(self, data, limits=None):
        self.low, self.high = data["z"]
        self.limits = dict(LIMITS, **(limits or {}))
        self.elements, self.ends, self.groups = {}, [], Groups()
        for e in data["elements"]:
            cs = [End(e, c) for c in e["ends"] if c["dom"] in DOMAINS]
            if cs:
                e["cs"] = cs
                self.elements[e["id"]] = e
                self.ends += cs
        self.kind = self._kinds()
        for c in self.ends:
            if c.node not in self.groups.parent:
                self.groups.add(c.node, u"" if c.e["cat"] in ENDS_NET else c.e["sys"])
        nodes = dict(((c.e["id"], c.k), c.node) for c in self.ends)
        for c in self.ends:
            for other, k in c.to:
                if (other, k) in nodes:
                    self.groups.join(c.node, nodes[(other, k)])
        for e in self.elements.values():     # a coupling nested in an elbow belongs to the elbow
            top = self.elements.get(e["top"])
            if top is not None and top is not e and e["cat"] not in ENDS_NET and top["cat"] not in ENDS_NET:
                self.groups.join(top["cs"][0].node, e["cs"][0].node)
        self.open = self._open_ends()
        self.joins, self.suspects, self.mended = [], [], []

    def _kinds(self):
        """System type -> cold / hot / drain / fire, by what most of its elements say."""
        count = {}
        for e in self.elements.values():
            if e["sys"] and e["cls"] in CLASSES:
                row = count.setdefault(e["sys"], {})
                row[e["cls"]] = row.get(e["cls"], 0) + 1
        return dict((s, CLASSES[max(row, key=row.get)]) for s, row in count.items())

    def _real(self, c):
        """An open connector that can be joined; those on the side of a pipe are only places for taps."""
        return [x for x in c.e["ends"] if x["k"] == c.k][0]["t"] == u"E"

    def _open_ends(self):
        """Some families have spare connectors on top of a real one (a tee with 5 connectors): they are no ends."""
        result = []
        for e in self.elements.values():
            taken = [c for c in e["cs"] if c.to]
            for c in e["cs"]:
                if c.to or not self._real(c):
                    continue
                if e["cat"] not in ENDS_NET and any(dist(c.p, t.p) < 1 and dot(c.d, t.d) > 0.99 for t in taken):
                    continue
                taken.append(c)
                result.append(c)
        return result

    # --- broken networks ---------------------------------------------------------------

    def _allowed(self, a, b):
        if a.e["id"] == b.e["id"] or a.dom != b.dom or a.e["top"] == b.e["top"]:
            return False
        return self._uses_fit(a, b) and self._uses_fit(b, a)

    def _uses_fit(self, device, pipe):
        """A cold connector of a basin takes no drain."""
        want = KINDS.get(device.use) if device.e["cat"] in ENDS_NET else None
        if want is None:
            return True
        names = self.groups.systems[self.groups.root(pipe.node)]
        have = set(self.kind.get(n) for n in names) - set([None])
        return not have or want in have

    def _pair(self, a, b):
        """(cost, how, sure) of joining two open ends, or None."""
        m = self.limits
        v = sub(b.p, a.p)
        far = math.sqrt(dot(v, v))
        face = dot(a.d, b.d)
        along = dot(v, a.d)
        shift = math.sqrt(max(0.0, far * far - along * along))
        same = sorted(a.size) == sorted(b.size)
        if face < -0.99:
            if abs(along) <= m["gap_mm"] and shift <= m["axis_mm"]:
                return abs(along) + 2 * shift, u"touch", True
            if -m["overlap_mm"] <= along <= m["gap_mm"] and shift <= m["side_mm"]:
                return 40 + abs(along) + 2 * shift, u"side", False
            if same and m["gap_mm"] < along <= m["piece_mm"] and shift <= m["axis_mm"] and not (a.device and b.device):
                return 200 + along, u"piece", False
        elif face > 0.99 and far <= m["double_mm"]:
            return 60 + far, u"double", False
        elif abs(face) < 0.95 and not (a.device and b.device):
            w = 1 - face * face
            t = (along + dot(sub(a.p, b.p), b.d) * face) / w         # where the two axes come closest
            s = (dot(sub(a.p, b.p), b.d) + along * face) / w
            if -2 * m["skew_mm"] <= t <= m["corner_mm"] and -2 * m["skew_mm"] <= s <= m["corner_mm"] and \
                    dist(move(a.p, a.d, t), move(b.p, b.d, s)) <= m["skew_mm"]:
                return 100 + abs(t) + abs(s), u"corner", False
        if a.device != b.device and far <= m["device_mm"]:
            return 150 + far, u"device", False
        return None

    def _in_body(self, c, e):
        """How far the end stands from the axis of a pipe / duct it runs into, or None."""
        a, b = e["line"]
        axis = sub(b, a)
        length = math.sqrt(dot(axis, axis))
        if length < 1:
            return None
        u = (axis[0] / length, axis[1] / length, axis[2] / length)
        if abs(dot(u, c.d)) > 0.8:
            return None
        v = sub(c.p, a)
        t = dot(v, u)
        if not 5 < t < length - 5:
            return None
        off = sub(v, (u[0] * t, u[1] * t, u[2] * t))
        own = e["cs"][0]
        if len(own.size) == 2:
            x = [k for k in e["ends"] if k["k"] == own.k][0]["x"]
            y = (u[1] * x[2] - u[2] * x[1], u[2] * x[0] - u[0] * x[2], u[0] * x[1] - u[1] * x[0])
            inside = abs(dot(off, x)) <= own.size[0] / 2.0 + self.limits["body_mm"] and \
                abs(dot(off, y)) <= own.size[1] / 2.0 + self.limits["body_mm"]
        else:
            inside = dist(off, (0, 0, 0)) <= (e.get("out") or (own.size or [0])[0]) / 2.0 + self.limits["body_mm"]
        return dist(off, (0, 0, 0)) if inside else None

    def mend(self):
        """Joins the broken networks, the surest and closest first. One open end is used once."""
        found = []
        reach = max(self.limits[k] for k in ("piece_mm", "corner_mm", "device_mm"))
        grid = Grid(reach)
        for n, c in enumerate(self.open):
            grid.add(c.p, (n, c))
        for n, a in enumerate(self.open):
            for m, b in grid.near(a.p):
                if m > n and self._allowed(a, b):
                    pair = self._pair(a, b)
                    if pair:
                        found.append((pair[0], n, m, pair[1], pair[2], a, b, None))
        bodies = Grid(1000)
        for e in self.elements.values():
            if e.get("line"):
                a, b = e["line"]
                steps = int(dist(a, b) // 900) + 1
                for i in range(steps + 1):
                    bodies.add(move(a, sub(b, a), float(i) / steps), e)
        for n, c in enumerate(self.open):
            seen = set()
            for e in bodies.near(c.p):
                if e["id"] in seen or e["id"] == c.e["id"] or e["cs"][0].dom != c.dom or c.dom == u"DomainCableTrayConduit":
                    continue
                seen.add(e["id"])
                off = self._in_body(c, e)
                if off is not None and self._allowed(c, e["cs"][0]):
                    found.append((30 + off / 10.0, n, -1, u"body", True, c, None, e))
        for cost, _, _, how, sure, a, b, e in sorted(found, key=lambda f: f[:3]):
            if a.join or b is not None and b.join:
                continue
            other = b.node if b is not None else e["cs"][0].node
            oid = b.e["id"] if b is not None else e["id"]
            one = self.groups.root(a.node) == self.groups.root(other)
            if one and how in (u"piece", u"device"):
                continue
            if not self.groups.fit(a.node, other):
                if sure:
                    self.suspects.append({"ids": [a.e["id"], oid], "p": a.p, "how": how, "systems": [
                        sorted(self.groups.systems[self.groups.root(x)]) for x in (a.node, other)]})
                continue
            row = {"how": how, "sure": sure, "ids": [a.e["id"], oid], "p": a.p, "q": b.p if b is not None else a.p,
                   "gap": round(dist(a.p, b.p), 1) if b is not None else 0}
            a.join = row
            if b is not None:
                b.join = row
            self.groups.join(a.node, other)
            self.joins.append(row)
            if one:      # the two ends are in one network already: joining them would make a ring, so the place is only shown
                row["how"], row["sure"] = u"loop", False
            else:
                self.mended.append((a, b, e))

    # --- red points --------------------------------------------------------------------

    def _pipe_at(self, c):
        """The pipe / duct that comes to this connector (over a fitting at most): it carries the size and the insulation."""
        ids = [i for i, _ in c.to] + ([i for i in c.join["ids"] if i != c.e["id"]] if c.join else [])
        for i in ids:
            e = self.elements.get(i)
            if e is not None and e.get("line"):
                return e
        for i in ids:
            for o in self.elements.get(i, {"cs": []})["cs"]:
                for j, _ in o.to:
                    e = self.elements.get(j)
                    if e is not None and e.get("line") and o.size == c.size:
                        return e
        return None

    def _full(self, e, size):
        """Full size: outer diameter or cross-section with the insulation on both sides."""
        base = [e["out"]] if e.get("out") and len(size) == 1 else size
        return [round(v + 2 * e["ins"], 1) for v in base]

    def _point(self, c, kind, p, d, movable):
        own = c.e if c.e.get("line") else self._pipe_at(c)
        size = own["cs"][0].size if own is not None else c.size
        return {"net": self.groups.root(c.node), "kind": kind, "el": c.e["id"], "k": c.k, "what": u"%s: %s" % (c.e["fam"], c.e["type"]),
                "cat": c.e["cat"], "ws": c.e["ws"], "for": c.use, "p": [round(v, 1) for v in p], "d": d, "size": size,
                "ins": own["ins"] if own is not None else 0, "full": self._full(own, size) if own is not None else size,
                "pipe": own["id"] if own is not None else None, "movable": movable}

    def _end_kind(self, c):
        """An open end low in the room is an outlet (tap, gas socket, drain of a basin), one that looks into the slab goes to the
        other floor; what ends in the space over the ceiling is an entry / exit of the network, or a place that is not finished."""
        if c.d[2] > 0.9 and self.high - c.p[2] <= self.limits["slab_mm"] or c.d[2] < -0.9 and c.p[2] - self.low <= 1:
            return u"floor"
        return u"outlet" if c.p[2] - self.low < self.limits["outlet_mm"] else u"end"

    def points(self):
        result = []
        left = set(c for c in self.open if not c.join)
        inside = lambda p: self.low <= p[2] <= self.high
        for c in self.ends:
            e = c.e
            if c.device and inside(c.p):
                if self._real(c):
                    joined = bool(c.to or c.join)
                    point = self._point(c, u"head" if e["cat"] == u"Sprinklers" else u"terminal" if e["cat"] == u"Air Terminals"
                                        else u"device", c.p, c.d, False)
                    point["joined"] = joined
                    result.append(point)
            elif c in left and inside(c.p):
                kind = self._end_kind(c)
                result.append(self._point(c, kind, c.p, c.d, kind == u"end"))
            elif not c.device and inside(c.p) and any(i not in self.elements for i, _ in c.to):
                result.append(self._point(c, u"floor", c.p, c.d, False))
        for e in self.elements.values():         # a pipe that goes through the floor or the ceiling slab
            if not e.get("line"):
                continue
            a, b = e["line"]
            if a[2] > b[2]:
                a, b = b, a
            for z, d in ((self.low, (0, 0, -1)), (self.high, (0, 0, 1))):
                if a[2] < z < b[2]:
                    t = (z - a[2]) / (b[2] - a[2])
                    result.append(self._point(e["cs"][0], u"floor", move(a, sub(b, a), t), d, False))
        return result

    def lines(self):
        """Straight pieces inside the floor, for the picture and to compare the new routes with."""
        rows = []
        for e in self.elements.values():
            if e.get("line") and min(e["line"][0][2], e["line"][1][2]) < self.high and max(e["line"][0][2], e["line"][1][2]) > self.low:
                rows.append({"id": e["id"], "net": self.groups.root(e["cs"][0].node), "cat": e["cat"], "a": e["line"][0],
                             "b": e["line"][1], "full": self._full(e, e["cs"][0].size)})
        return rows


def _count(rows, key):
    result = {}
    for r in rows:
        result[r[key]] = result.get(r[key], 0) + 1
    return result


def build(source, target, limits=None):
    with io.open(source, "r", encoding="utf-8") as f:
        data = json.loads(f.read())
    model = Model(data, limits)
    before = len(model.groups.systems)
    was_open = len(model.open)
    model.mend()
    points, lines = model.points(), model.lines()
    from points_graph import Graph      # here, because points_graph itself needs this module
    graph = Graph(model, points)
    blue = graph.blue()
    nodes, sections = graph.sections(blue)
    for b in blue:
        del b["node"]
    numbers = {}
    for row in sorted(points, key=lambda r: (r["p"][0], r["p"][1])) + lines + blue:
        root = row["net"]
        if root not in numbers:
            numbers[root] = len(numbers) + 1
        row["net"] = numbers[root]
    nets = []
    for root, n in sorted(numbers.items(), key=lambda i: i[1]):
        own = [p for p in points if p["net"] == n]
        nets.append({"net": n, "systems": sorted(model.groups.systems[root]), "points": _count(own, "kind"),
                     "lines": len([1 for l in lines if l["net"] == n])})
    out = {"model": data["model"], "level": data["level"], "z": data["z"], "limits": model.limits, "nets": nets, "points": points,
           "blue": blue, "nodes": nodes, "sections": sections, "lines": lines, "joins": model.joins, "suspects": model.suspects}
    with io.open(target, "w", encoding="utf-8") as f:
        f.write(u"%s" % json.dumps(out, ensure_ascii=False))
    return {"pieces_before": before, "pieces_after": len(model.groups.systems), "open_before": was_open,
            "open_after": len([c for c in model.open if not c.join]), "joins": _count(model.joins, "how"),
            "suspects": len(model.suspects), "blue": len(blue), "sections": len(sections), "points": _count(points, "kind"), "nets": len(nets)}, model, out
