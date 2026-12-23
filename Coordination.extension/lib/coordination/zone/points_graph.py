# -*- coding: utf-8 -*-
"""Networks to points, step 3 (no Revit): the configuration of the networks, which a new route must keep.

The networks of points_net.py as a graph: nodes (red points, forks, changes of size) and sections between them, every section
with its size. A BLUE point is a change of size: its place may move, but it must divide the red points of the network in the
same two groups, each with its size. "feeds" names the side it feeds when only the other side has a riser; else it is None:
the direction is not known, and the two groups are enough to keep the configuration. "local": a change right before one
single point (the neck of a grille, the connection of a device)."""
import math

from points_net import dist, dot, sub

SIZE_MM = 2.0
SAME_ROUND = 0.05    # 76.2 and 80, 38.1 and 40 are one size, written in inches and in mm


def area(size):
    return math.pi * size[0] ** 2 / 4 if len(size) == 1 else size[0] * size[1] if len(size) == 2 else 0


def same(a, b):
    if len(a) == 1 and len(b) == 1:
        return abs(a[0] - b[0]) <= max(SIZE_MM, SAME_ROUND * max(a[0], b[0]))
    return len(a) == len(b) and all(abs(x - y) <= SIZE_MM for x, y in zip(sorted(a), sorted(b)))


class Graph(object):
    def __init__(self, model, points):
        self.model, self.points = model, points
        self.next = {}          # node -> {other node: section data}
        self.where = {}         # node -> place
        self.red = {}           # node -> numbers of its red points
        self._stops = {}        # pipe / duct -> places along it where something is joined
        self._links()
        self._lines()
        for a, b in self._joined:
            self._edge(self._node(*a), self._node(*b), None)

    # --- building ---------------------------------------------------------------------

    def _along(self, e, p):
        a, b = e["line"]
        axis = sub(b, a)
        length = math.sqrt(dot(axis, axis))
        return round(max(0.0, min(length, dot(sub(p, a), axis) / length)), 0) if length else 0.0

    def _links(self):
        """What is joined to what, and the places on the pipes where it happens (a tap sits in the middle of a duct)."""
        ends = dict(((c.e["id"], c.k), c) for c in self.model.ends)
        self._joined = []

        def spot(c, p=None):
            if c.e.get("line"):
                t = self._along(c.e, p or c.p)
                self._stops.setdefault(c.e["id"], set()).add(t)
                return c.e, t, None
            return c.e, None, c
        for c in self.model.ends:
            for i, k in c.to:
                other = ends.get((i, k))
                if other is not None and (c.e["id"], c.k) < (i, k):
                    self._joined.append((spot(c), spot(other)))
            top = self.model.elements.get(c.e["top"])
            if top is not None and top is not c.e and not c.device and not top["cs"][0].device:
                self._joined.append((spot(c), spot(top["cs"][0])))
        for a, b, e in self.model.mended:
            self._joined.append((spot(a), spot(b) if b is not None else spot(e["cs"][0], a.p)))
        self._red_spots = []
        for n, p in enumerate(self.points):
            c = ends[(p["el"], p["k"])]
            self._red_spots.append((n, spot(c, p["p"])))

    def _lines(self):
        for i, e in self.model.elements.items():
            if not e.get("line"):
                continue
            stops = sorted(self._stops.get(i, set()) | set([0.0, self._along(e, e["line"][1])]))
            size = e["cs"][0].size
            for a, b in zip(stops, stops[1:]):
                self._edge((i, a), (i, b), {"size": size, "full": self.model._full(e, size), "mm": b - a, "ids": [i]})
        for n, s in self._red_spots:
            self.red.setdefault(self._node(*s), []).append(n)

    def _node(self, e, t, c):
        if t is not None:
            node = (e["id"], t)
            a, b = e["line"]
            length = dist(a, b) or 1.0
            place = tuple(a[i] + (b[i] - a[i]) * t / length for i in range(3))
        else:
            node = (e["id"], u"%s" % c.k if c.device else u"")
            place = c.p if c.device else tuple(e.get("at") or c.p)
        self.next.setdefault(node, {})
        self.where.setdefault(node, place)
        return node

    def _edge(self, a, b, data):
        if a != b:
            for x, y in ((a, b), (b, a)):
                self.next.setdefault(x, {})
                if data or y not in self.next[x]:
                    self.next[x][y] = data
                if x not in self.where:
                    e = self.model.elements[x[0]]
                    self._node(e, x[1], None)

    # --- blue points ------------------------------------------------------------------

    def _beyond(self, start, node):
        """Red points reached from start without passing the node, and whether one comes back to the node (a loop)."""
        seen, stack, found, back = set([start, node]), [start], set(), 0
        while stack:
            current = stack.pop()
            found.update(self.red.get(current, ()))
            for other in self.next.get(current, {}):
                if other == node and current != start:
                    back += 1
                if other not in seen:
                    seen.add(other)
                    stack.append(other)
        return sorted(found), back > 0

    def blue(self):
        joined = {}
        for a, b in self._joined:
            for x, y in ((a, b), (b, a)):
                joined.setdefault((x[0]["id"], x[2].k if x[2] is not None else x[1]), []).append(self._node(*y))
        result = []
        for e in self.model.elements.values():
            if e.get("line") or e["cs"][0].device:
                continue
            ports = [c for c in e["cs"] if (e["id"], c.k) in joined or c in self.model.open]
            pairs = [ports] if len(ports) == 2 else [(a, b) for i, a in enumerate(ports) for b in ports[i + 1:] if dot(a.d, b.d) < -0.9]
            for a, b in pairs:
                if a.size and b.size and not same(a.size, b.size):
                    node = self._node(e, None, a)
                    self._add(result, node, e, [(c.size, joined.get((e["id"], c.k), [])) for c in (a, b)])
        for a, b, e in self.model.mended:        # two pipes of different size joined without a reducer
            if b is not None and a.e.get("line") and b.e.get("line") and not same(a.size, b.size):
                x, y = self._node(a.e, self._along(a.e, a.p), None), self._node(b.e, self._along(b.e, b.p), None)
                one, loop = self._beyond(x, y)
                two, _ = self._beyond(y, x)
                self._write(result, x, a.e, [(a.size, one, loop, a.e), (b.size, two, loop, b.e)])
        return result

    def _add(self, result, node, e, sides):
        rows = []
        for size, starts in sides:
            found, loop, pipe = set(), False, None
            for start in starts:
                numbers, back = self._beyond(start, node)
                found.update(numbers)
                loop = loop or back
                pipe = pipe or self._pipe(start, node, size)
            rows.append((size, sorted(found), loop, pipe))
        self._write(result, node, e, rows)

    def _pipe(self, node, before, size):
        """The first pipe / duct of this size on that side: it gives the full size with the insulation."""
        for _ in range(6):
            e = self.model.elements[node[0]]
            if e.get("line"):
                return e if same(e["cs"][0].size, size) else None
            others = [n for n in self.next[node] if n != before]
            if len(others) != 1:
                return None
            node, before = others[0], node
        return None

    def _write(self, result, node, e, rows):
        rows = sorted(rows, key=lambda r: -area(r[0]))
        shape = len(rows[0][0]) != len(rows[1][0]) and abs(area(rows[0][0]) - area(rows[1][0])) < 0.25 * area(rows[0][0])
        if not self.model.low <= self.where[node][2] <= self.model.high:
            return
        risers = [any(self.points[n]["kind"] == u"floor" for n in r[1]) for r in rows]
        loop = rows[0][2] or rows[1][2]
        feeds = None if loop or risers[0] == risers[1] else u"small" if risers[0] else u"big"
        result.append({"kind": u"size", "node": node, "el": e["id"], "p": [round(v, 1) for v in self.where[node]],
                       "net": self.model.groups.root(e["cs"][0].node), "shape_only": shape, "loop": loop, "feeds": feeds,
                       "local": not loop and min(len(r[1]) for r in rows) <= 1,
                       "big": {"size": rows[0][0], "full": self.model._full(rows[0][3], rows[0][0]) if rows[0][3] else rows[0][0],
                               "points": rows[0][1]},
                       "small": {"size": rows[1][0], "full": self.model._full(rows[1][3], rows[1][0]) if rows[1][3] else rows[1][0],
                                 "points": rows[1][1]}})

    # --- sections ---------------------------------------------------------------------

    def sections(self, blue):
        """The graph without the nodes where nothing happens: turns and joints disappear, red points, forks and sizes stay."""
        keep = set(self.red) | set(b["node"] for b in blue) | set(n for n, o in self.next.items() if len(o) != 2)
        numbers, nodes, rows, done = {}, [], [], set()
        for node in sorted(keep, key=lambda n: (n[0], u"%s" % n[1])):
            numbers[node] = len(nodes)
            nodes.append({"p": [round(v, 1) for v in self.where[node]], "red": self.red.get(node, []), "ways": len(self.next.get(node, {}))})
        for b in blue:
            nodes[numbers[b["node"]]]["blue"] = True
        for node in keep:
            for first in self.next.get(node, {}):
                row = {"from": numbers[node], "mm": 0.0, "size": None, "full": None, "ids": []}
                before, current, data = node, first, self.next[node][first]
                path = [node]
                while True:
                    path.append(current)
                    if data:
                        row["mm"] += data["mm"]
                        row["ids"] += [i for i in data["ids"] if i not in row["ids"]]
                        if row["size"] is None:
                            row["size"], row["full"] = data["size"], data["full"]
                        elif not same(row["size"], data["size"]):
                            row["mixed"] = True
                        elif max(data["full"]) > max(row["full"]):     # one size written in inches and in mm: the bigger counts
                            row["size"], row["full"] = data["size"], data["full"]
                    if current in keep:
                        break
                    following = [n for n in self.next[current] if n != before][0]
                    data = self.next[current][following]
                    before, current = current, following
                key = min(tuple(path), tuple(reversed(path)), key=repr)
                if key not in done:
                    done.add(key)
                    row["to"] = numbers[current]
                    rows.append(row)
        return nodes, rows
