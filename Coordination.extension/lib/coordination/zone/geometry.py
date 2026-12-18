# -*- coding: utf-8 -*-
"""Plain geometry on tuples for Check Zone Rules. No Revit here, so it can be tested outside Revit.

A polygon is a list of (x, y) points (closed implicitly). Points in 3D are (x, y, z). Units are whatever comes in
(the zone code passes feet).
"""
import math


def sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def length(a):
    return math.sqrt(dot(a, a))


def unit2(a):
    """Unit vector of the plan part of a, or None when it is (almost) vertical."""
    d = math.hypot(a[0], a[1])
    if d < 1e-9:
        return None
    return (a[0] / d, a[1] / d)


def angle_deg(u, v):
    """Angle between two plan directions without their sense, 0..90 degrees."""
    c = abs(u[0] * v[0] + u[1] * v[1])
    return math.degrees(math.acos(min(1.0, c)))


def area(polygon):
    s = 0.0
    for i in range(len(polygon)):
        x1, y1 = polygon[i]
        x2, y2 = polygon[(i + 1) % len(polygon)]
        s += x1 * y2 - x2 * y1
    return abs(s) / 2.0


def perimeter(polygon):
    return sum(math.hypot(polygon[(i + 1) % len(polygon)][0] - polygon[i][0],
                          polygon[(i + 1) % len(polygon)][1] - polygon[i][1]) for i in range(len(polygon)))


def width(polygon):
    """Typical width of a long narrow shape: 2 * area / perimeter (exact for a long rectangle, works for an L too)."""
    p = perimeter(polygon)
    return 2.0 * area(polygon) / p if p > 0 else 0.0


def edges(polygon):
    return [(polygon[i], polygon[(i + 1) % len(polygon)]) for i in range(len(polygon))]


def contains(polygon, p):
    """True when the plan point p is inside the polygon (ray casting)."""
    x, y = p[0], p[1]
    inside = False
    for (x1, y1), (x2, y2) in edges(polygon):
        if (y1 > y) != (y2 > y):
            cross = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if x < cross:
                inside = not inside
    return inside


def point_segment(p, a, b):
    """Plan distance from the point p to the segment a-b."""
    d = (b[0] - a[0], b[1] - a[1])
    n = d[0] * d[0] + d[1] * d[1]
    t = 0.0 if n < 1e-12 else max(0.0, min(1.0, ((p[0] - a[0]) * d[0] + (p[1] - a[1]) * d[1]) / n))
    return math.hypot(p[0] - a[0] - t * d[0], p[1] - a[1] - t * d[1])


def to_boundary(polygon, p):
    """Plan distance from the point p to the outline of the polygon (inside or outside)."""
    return min(point_segment(p, a, b) for a, b in edges(polygon))


def outside_by(polygon, p):
    """How far the point p is outside the polygon; 0 when inside."""
    return 0.0 if contains(polygon, p) else to_boundary(polygon, p)


def polygon_gap(a, b):
    """Plan distance between two polygons; 0 when they touch or overlap."""
    if any(contains(b, p) for p in a) or any(contains(a, p) for p in b):
        return 0.0
    return min(min(to_boundary(b, p) for p in a), min(to_boundary(a, p) for p in b))


def simplify(polygon, tolerance_deg=2.0, min_step=1e-6):
    """The polygon without repeated points and without points where the outline goes on straight
    (a wall split into several boundary pieces becomes one edge)."""
    points = []
    for p in polygon:
        if not points or math.hypot(p[0] - points[-1][0], p[1] - points[-1][1]) > min_step:
            points.append((p[0], p[1]))
    if len(points) > 1 and math.hypot(points[0][0] - points[-1][0], points[0][1] - points[-1][1]) <= min_step:
        points.pop()
    changed = True
    while changed and len(points) > 3:
        changed = False
        for i in range(len(points)):
            a, b, c = points[i - 1], points[i], points[(i + 1) % len(points)]
            u, v = unit2(sub(b, a)), unit2(sub(c, b))
            if u is None or v is None or (angle_deg(u, v) <= tolerance_deg and u[0] * v[0] + u[1] * v[1] > 0):
                points.pop(i)
                changed = True
                break
    return points


def clip_rect(polygon, lo, hi):
    """The part of the polygon inside the plan rectangle lo-hi (Sutherland-Hodgman); [] when nothing is inside."""
    points = list(polygon)
    for k, bound, keep_above in ((0, lo[0], True), (0, hi[0], False), (1, lo[1], True), (1, hi[1], False)):
        if not points:
            break
        inside = (lambda p: p[k] >= bound) if keep_above else (lambda p: p[k] <= bound)
        result = []
        for i in range(len(points)):
            a, b = points[i - 1], points[i]
            if inside(b) != inside(a):
                t = (bound - a[k]) / (b[k] - a[k])
                result.append((a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])))
            if inside(b):
                result.append(b)
        points = result
    return points


def share_inside(polygon, lo, hi):
    """Part (0..1) of the area of the polygon inside the plan rectangle lo-hi."""
    whole = area(polygon)
    part = clip_rect(polygon, lo, hi)
    return area(part) / whole if whole > 0 and len(part) >= 3 else 0.0


def long_directions(polygon, min_length):
    """Plan directions of the edges at least min_length long (the long walls of a corridor)."""
    result = []
    for a, b in edges(polygon):
        if math.hypot(b[0] - a[0], b[1] - a[1]) >= min_length:
            result.append(unit2(sub(b, a)))
    return result


def longest_direction(polygon):
    a, b = max(edges(polygon), key=lambda e: math.hypot(e[1][0] - e[0][0], e[1][1] - e[0][1]))
    return unit2(sub(b, a))


def inside_length(polygon, p0, p1):
    """Plan length of the segment p0-p1 that lies inside the polygon."""
    ts = [0.0, 1.0]
    d = (p1[0] - p0[0], p1[1] - p0[1])
    for (x1, y1), (x2, y2) in edges(polygon):
        e = (x2 - x1, y2 - y1)
        den = d[0] * e[1] - d[1] * e[0]
        if abs(den) < 1e-12:
            continue
        t = ((x1 - p0[0]) * e[1] - (y1 - p0[1]) * e[0]) / den
        s = ((x1 - p0[0]) * d[1] - (y1 - p0[1]) * d[0]) / den
        if 0.0 < t < 1.0 and 0.0 <= s <= 1.0:
            ts.append(t)
    ts.sort()
    total = 0.0
    for t0, t1 in zip(ts, ts[1:]):
        mid = (p0[0] + d[0] * (t0 + t1) / 2.0, p0[1] + d[1] * (t0 + t1) / 2.0)
        if contains(polygon, mid):
            total += (t1 - t0)
    return total * math.hypot(d[0], d[1])


def local(p, origin, u):
    """(along, across) coordinates of the plan point p in the frame origin + direction u."""
    x, y = p[0] - origin[0], p[1] - origin[1]
    return (x * u[0] + y * u[1], -x * u[1] + y * u[0])


def clip_strip(a, b, length_, half):
    """Part (t0, t1) of the local segment a-b (along, across) inside the strip 0 <= along <= length_, |across| <= half;
    None when it misses the strip."""
    t0, t1 = 0.0, 1.0
    for k, lo, hi in ((0, 0.0, length_), (1, -half, half)):
        d = b[k] - a[k]
        if abs(d) < 1e-12:
            if a[k] < lo or a[k] > hi:
                return None
            continue
        r0, r1 = (lo - a[k]) / d, (hi - a[k]) / d
        t0, t1 = max(t0, min(r0, r1)), min(t1, max(r0, r1))
        if t0 > t1:
            return None
    return (t0, t1)


def rect_distance(p, lo, hi):
    """2D distance from the point p to the rectangle lo-hi (0 inside)."""
    dx = max(lo[0] - p[0], 0.0, p[0] - hi[0])
    dy = max(lo[1] - p[1], 0.0, p[1] - hi[1])
    return math.hypot(dx, dy)


def segments_distance(p1, q1, p2, q2):
    """Shortest 3D distance between the segments p1-q1 and p2-q2."""
    d1, d2, r = sub(q1, p1), sub(q2, p2), sub(p1, p2)
    a, e, f = dot(d1, d1), dot(d2, d2), dot(d2, r)
    if a < 1e-12 and e < 1e-12:
        return length(r)
    if a < 1e-12:
        s, t = 0.0, max(0.0, min(1.0, f / e))
    else:
        c = dot(d1, r)
        if e < 1e-12:
            s, t = max(0.0, min(1.0, -c / a)), 0.0
        else:
            b = dot(d1, d2)
            den = a * e - b * b
            s = max(0.0, min(1.0, (b * f - c * e) / den)) if den > 1e-12 else 0.0
            t = (b * s + f) / e
            if t < 0.0:
                s, t = max(0.0, min(1.0, -c / a)), 0.0
            elif t > 1.0:
                s, t = max(0.0, min(1.0, (b - c) / a)), 1.0
    c1 = tuple(p + s * d for p, d in zip(p1, d1))
    c2 = tuple(p + t * d for p, d in zip(p2, d2))
    return length(sub(c1, c2))


def overlap(a0, a1, b0, b1):
    """Length of the common part of the intervals a0-a1 and b0-b1 (ends in any order)."""
    return max(0.0, min(max(a0, a1), max(b0, b1)) - max(min(a0, a1), min(b0, b1)))
