# -*- coding: utf-8 -*-
"""The space and the networks together (no Revit): the file of space_read.py + the points of points_net.py.

- every red point gets its room;
- a network that passes from a corridor into a room gets an ENTRY point right behind the wall, inside the room (user,
  2026-12-20: not 500 mm past it); an entry may be moved for now;
- heights at a place in plan: the top of the ceiling and the underside of the slab or a beam above.
Millimetres."""
import math

CORRIDOR = [u"מסדרון", u"corridor", u"corr.", u"מעבר"]    # as corridor_names in the settings
WALL_MM = 600      # a crossing from a corridor into a room is an entry when the corridor is this close (the wall between)
SAME_MM = 100      # two entries of one network into one room closer than this are one


def inside(p, ring):
    x, y, hit = p[0], p[1], False
    j = len(ring) - 1
    for i in range(len(ring)):
        (xi, yi), (xj, yj) = ring[i], ring[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            hit = not hit
        j = i
    return hit


def in_loops(p, loops):
    """Inside the outer outline and outside its holes: an odd number of the outlines holds the point."""
    return sum(1 for ring in loops if inside(p, ring)) % 2 == 1


def to_ring(p, ring):
    best = 1e18
    for i in range(len(ring)):
        a, b = ring[i - 1], ring[i]
        ab = (b[0] - a[0], b[1] - a[1])
        L = ab[0] ** 2 + ab[1] ** 2
        t = 0.0 if not L else max(0.0, min(1.0, ((p[0] - a[0]) * ab[0] + (p[1] - a[1]) * ab[1]) / L))
        best = min(best, math.hypot(p[0] - a[0] - ab[0] * t, p[1] - a[1] - ab[1] * t))
    return best


def cuts(a, b, ring):
    """Where the segment a-b crosses the outline, as parts of its length 0..1."""
    found = []
    d = (b[0] - a[0], b[1] - a[1])
    for i in range(len(ring)):
        p, q = ring[i - 1], ring[i]
        e = (q[0] - p[0], q[1] - p[1])
        den = d[0] * e[1] - d[1] * e[0]
        if abs(den) < 1e-9:
            continue
        w = (p[0] - a[0], p[1] - a[1])
        t = (w[0] * e[1] - w[1] * e[0]) / den
        u = (w[0] * d[1] - w[1] * d[0]) / den
        if 0 <= t <= 1 and 0 <= u <= 1:
            found.append(t)
    return found


def bridges(elements, lines):
    """The fittings and accessories as short lines from their middle to each end: the network passes the wall there too
    (the lines of the points file are the pipes / ducts only). A fitting takes the network of what it is joined to."""
    net = dict((l["id"], (l["net"], l["full"], l.get("cat", u""))) for l in lines)
    parts = [e for e in elements if e.get("at") and len(e.get("ends", [])) >= 2 and e["id"] not in net]
    for _ in range(6):            # through chains of fittings
        for e in parts:
            if e["id"] in net:
                continue
            for end in e["ends"]:
                hit = [net[i] for i, _k in end.get("to", []) if i in net]
                if hit:
                    net[e["id"]] = hit[0]
                    break
    found = []
    for e in parts:
        if e["id"] not in net:
            continue
        n, full, cat = net[e["id"]]
        for end in e["ends"]:
            found.append({"id": e["id"], "net": n, "a": e["at"], "b": end["p"], "full": full, "cat": cat})
    return found


class Room(object):
    def __init__(self, row, words):
        self.id, self.name, self.number, self.loops = row["id"], row["name"], row["number"], row["loops"]
        xs = [p[0] for ring in self.loops for p in ring]
        ys = [p[1] for ring in self.loops for p in ring]
        self.box = (min(xs), min(ys), max(xs), max(ys))
        self.corridor = any(w.lower() in self.name.lower() for w in words)

    def near(self, p, d=0.0):
        return self.box[0] - d <= p[0] <= self.box[2] + d and self.box[1] - d <= p[1] <= self.box[3] + d

    def holds(self, p):
        return self.near(p) and in_loops(p, self.loops)

    def title(self):
        return u"%s %s" % (self.number, self.name.replace(u"\u200f", u"").strip())


class Space(object):
    def __init__(self, data, words=None):
        self.low, self.high = data["z"]
        self.rooms = [Room(r, words or CORRIDOR) for r in data["rooms"] if abs(r["z"][0] - self.low) < 300]
        self.under = []      # (z, loops) of faces looking down above the floor: slabs, beams
        self.ceilings = []   # (z, loops) of tops of the ceilings of this floor
        for f in data["faces"]:
            for z, up, loops in f["faces"]:
                if f["kind"] in (u"slab", u"roof") and not up and self.low + 2000 < z < self.high + 1000:
                    self.under.append((z, loops, f["kind"], f["link"], f["id"]))
                if f["kind"] == u"ceiling" and up and self.low + 1500 < z < self.high:
                    self.ceilings.append((z, loops, f["id"]))
        self.boxes = data["boxes"]
        for b in self.boxes:
            if b["kind"] == u"beam" and self.low + 2000 < b["z"][0] < self.high + 500:
                u, v = b["u"], (-b["u"][1], b["u"][0])
                ring = [[u[0] * s + v[0] * t, u[1] * s + v[1] * t] for s, t in
                        ((b["s"][0], b["t"][0]), (b["s"][1], b["t"][0]), (b["s"][1], b["t"][1]), (b["s"][0], b["t"][1]))]
                self.under.append((b["z"][0], [ring], u"beam", b["link"], b["id"]))

    def room_at(self, p):
        for r in self.rooms:
            if r.holds(p):
                return r
        return None

    def ceiling_top(self, p):
        """The highest top of a ceiling under the place (Z1: which ceiling type it is does not matter)."""
        tops = [z for z, loops, _ in self.ceilings if in_loops(p, loops)]
        return max(tops) if tops else None

    def underside(self, p):
        """The lowest underside of a slab or a beam over the place, and what it is."""
        found = [(z, kind, link, i) for z, loops, kind, link, i in self.under if in_loops(p, loops)]
        return min(found) if found else None

    def entries(self, lines, elements=()):
        """Points where a network passes from a corridor into a room, right behind the wall."""
        corridors = [r for r in self.rooms if r.corridor]
        result = []
        for line in list(lines) + bridges(elements, lines):
            a, b = line["a"], line["b"]
            if not (self.low < min(a[2], b[2]) and max(a[2], b[2]) < self.high):
                continue
            for room in self.rooms:
                if room.corridor or not (room.near(a, 1) or room.near(b, 1) or self._passes(a, b, room)):
                    continue
                for ring in room.loops:
                    for t in cuts(a, b, ring):
                        p = [a[i] + (b[i] - a[i]) * t for i in range(3)]
                        near = [c for c in corridors if c.near(p, WALL_MM) and any(to_ring(p, r) <= WALL_MM for r in c.loops)]
                        if not near:
                            continue
                        d = [b[i] - a[i] for i in range(3)]
                        length = math.sqrt(sum(v * v for v in d)) or 1.0
                        step = [v / length * 5 for v in d]      # 5 mm to each side: which way goes into the room
                        into = [p[i] + step[i] for i in range(3)]
                        sign = 1 if room.holds(into) else -1
                        result.append({"kind": u"entry", "net": line["net"], "line": line["id"], "p": [round(v, 1) for v in p],
                                       "d": [round(sign * v / length, 4) for v in d], "full": line["full"], "room": room.title(),
                                       "room_id": room.id, "from": near[0].title(), "movable": True})
        return self._one_each(result)

    def _passes(self, a, b, room):
        x0, y0, x1, y1 = room.box
        return not (max(a[0], b[0]) < x0 or min(a[0], b[0]) > x1 or max(a[1], b[1]) < y0 or min(a[1], b[1]) > y1)

    def _one_each(self, rows):
        kept = []
        for row in rows:
            if not any(k["net"] == row["net"] and k["room_id"] == row["room_id"] and
                       math.sqrt(sum((k["p"][i] - row["p"][i]) ** 2 for i in range(3))) < SAME_MM for k in kept):
                kept.append(row)
        return kept

    def where(self, p):
        room = self.room_at(p)
        return {"room": room.title() if room else u"", "corridor": bool(room and room.corridor)}
