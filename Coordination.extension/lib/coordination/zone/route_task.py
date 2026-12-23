# -*- coding: utf-8 -*-
"""The task of the route search for one zone (no Revit): what must be joined to what, inside which space.

The networks of the floor (points_net.py, points_graph.py) are cut by the limits of the zone: its outline (walls), the top of the
ceiling and the underside of the slab. Where a network passes a limit stands a TERMINAL: an entry into a room, an exit to the next
corridor, a drop through the ceiling (sprinkler head, grille), a riser. Inside the zone every network is a tree: terminals, forks
and sections with their sizes. The tree is the configuration the engineers designed: it is kept, only the way of the sections is free."""
import math

import points_net as net
from points_graph import Graph, area, same
from space_net import in_loops

CAP = 400.0      # mm, a shorter dead end is a cap
KIND = {u"Pipes": u"pipe", u"Ducts": u"duct", u"Cable Trays": u"tray", u"Flex Ducts": u"duct", u"Flex Pipes": u"pipe",
        u"Conduits": u"pipe"}


class Zone(object):
    def __init__(self, space, number):
        self.space = space
        self.room = [r for r in space.rooms if r.number == number][0]
        self._z = {}

    def limits(self, p):
        """Top of the ceiling and underside of the slab over the place (read once per 50 mm)."""
        key = (int(p[0] // 50), int(p[1] // 50))
        if key not in self._z:
            q = (key[0] * 50 + 25.0, key[1] * 50 + 25.0)
            top, under = self.space.ceiling_top(q), self.space.underside(q)
            self._z[key] = (top if top is not None else self.space.low, under[0] if under else self.space.high)
        return self._z[key]

    def side(self, p):
        """in / wall / ceiling / slab"""
        if not (self.room.near(p) and in_loops(p, self.room.loops)):
            return u"wall"
        low, high = self.limits(p)
        return u"ceiling" if p[2] < low else u"slab" if p[2] > high else u"in"


def space_loops(loops):
    return lambda p: in_loops(p, loops)


def between(a, b, t):
    return tuple(a[i] + (b[i] - a[i]) * t for i in range(3))


def cut(zone, a, b, step=10.0):
    """The parts of a-b inside the zone: [(from, to, why it ends, why it begins)] in 0..1."""
    n = max(1, int(net.dist(a, b) // step))
    parts, start, why = [], None, None
    last = None
    for i in range(n + 1):
        t = float(i) / n
        s = zone.side(between(a, b, t))
        if s == u"in" and start is None:
            start, why = t, last
        elif s != u"in" and start is not None:
            parts.append((start, float(i - 1) / n, why, s))
            start = None
        if s != u"in":
            last = s
    if start is not None:
        parts.append((start, 1.0, why, None))
    return parts


def beyond(graph, a, b):
    """The size of a joint that stands in the wall: the one of the pipe / duct right behind it."""
    for start, before in ((b, a), (a, b)):
        node = start
        for _ in range(8):
            ways = [(n, d) for n, d in graph.next[node].items() if n != before]
            if len(ways) != 1:
                break
            if ways[0][1]:
                return ways[0][1]["size"], ways[0][1]["full"]
            before, node = node, ways[0][0]
    return None, None


def trees(model, graph, zone):
    """The networks inside the zone: [{nodes: [{p, end}], edges: [{a, b, size, full, kind, ids}]}]; end = None for a fork."""
    nodes, edges, index = [], [], {}

    def node(key, p, end=None):
        if key not in index:
            index[key] = len(nodes)
            nodes.append({"p": tuple(p), "end": end, "red": None})
        elif end:
            nodes[index[key]]["end"] = end
        return index[key]
    done = set()
    for a in graph.next:
        for b, data in graph.next[a].items():
            key = tuple(sorted([a, b], key=repr))
            if key in done:
                continue
            done.add(key)
            pa, pb = graph.where[a], graph.where[b]
            if not (zone.room.near(pa, 10) or zone.room.near(pb, 10) or
                    zone.room.near([(pa[i] + pb[i]) / 2.0 for i in range(3)], abs(pa[0] - pb[0]) + abs(pa[1] - pb[1]))):
                continue
            for n, (s, t, begin, stop) in enumerate(cut(zone, pa, pb)):
                x = node((a,), pa) if begin is None else node((key, n, 0), between(pa, pb, s), begin)
                y = node((b,), pb) if stop is None else node((key, n, 1), between(pa, pb, t), stop)
                if x != y:
                    e = model.elements[a[0]] if data else None
                    size, full = (data["size"], data["full"]) if data else beyond(graph, a, b) if begin or stop else (None, None)
                    edges.append({"a": x, "b": y, "size": size, "full": full,
                                  "kind": KIND.get(e["cat"]) if e else None, "sys": e["sys"] if e else None,
                                  "ids": list(data["ids"]) if data else [], "mm": net.dist(nodes[x]["p"], nodes[y]["p"])})
    for key, i in index.items():
        if len(key) == 1 and graph.red.get(key[0]):
            nodes[i]["red"] = graph.red[key[0]]
    return _split(nodes, edges)


def _split(nodes, edges):
    near = {}
    for n, e in enumerate(edges):
        near.setdefault(e["a"], []).append(n)
        near.setdefault(e["b"], []).append(n)
    seen, result = set(), []
    for start in near:
        if start in seen:
            continue
        own, stack, used = [], [start], set()
        seen.add(start)
        while stack:
            i = stack.pop()
            own.append(i)
            for n in near[i]:
                used.add(n)
                other = edges[n]["b"] if edges[n]["a"] == i else edges[n]["a"]
                if other not in seen:
                    seen.add(other)
                    stack.append(other)
        result.append(_simplify(dict((i, nodes[i]) for i in own), [edges[n] for n in used]))
    return result


def _simplify(nodes, edges):
    """Turns, joints and reducers disappear: what stays are terminals, forks and changes of size between them."""
    edges = [dict(e) for e in edges]
    systems = sorted(set(e["sys"] for e in edges if e["sys"]))
    kinds = [e["kind"] for e in edges if e["kind"]]
    changed = True
    while changed:
        changed = False
        near = {}
        for e in edges:
            near.setdefault(e["a"], []).append(e)
            near.setdefault(e["b"], []).append(e)
        for i, own in near.items():
            n = nodes[i]
            if n["end"] or n["red"]:
                continue
            if len(own) == 1:                       # a spare end of a fitting, a cap
                if own[0]["size"] is None or own[0]["mm"] < CAP:
                    edges.remove(own[0])
                    changed = True
                    break
                continue
            if len(own) != 2:
                continue
            x, y = own
            if x["size"] and y["size"] and not same(x["size"], y["size"]):
                continue
            big = x if not y["size"] or x["size"] and max(x["full"]) >= max(y["full"]) else y
            a = x["b"] if x["a"] == i else x["a"]
            b = y["b"] if y["a"] == i else y["a"]
            edges.remove(x)
            edges.remove(y)
            if a != b:
                edges.append({"a": a, "b": b, "size": big["size"], "full": big["full"], "kind": big["kind"], "sys": big["sys"] or x["sys"] or y["sys"],
                              "ids": x["ids"] + y["ids"], "mm": x["mm"] + y["mm"]})
            changed = True
            break
    # two forks right beside each other without a pipe between (a tap on a tee) are one place
    keep = set(e["a"] for e in edges) | set(e["b"] for e in edges)
    return {"systems": systems, "kind": max(set(kinds), key=kinds.count) if kinds else None,
            "nodes": dict((i, nodes[i]) for i in keep), "edges": edges}


def load(raw, space, number):
    """Model, graph and trees of a zone; raw = the data of points_read.py, space = space_net.Space."""
    model = net.Model(raw)
    model.mend()
    points = model.points()
    graph = Graph(model, points)
    zone = Zone(space, number)
    return model, graph, points, zone, trees(model, graph, zone)
