# -*- coding: utf-8 -*-
"""Free routes for all networks of one zone, outside Revit.

  python route_zone.py <raw.json> <space.json> <room number> <out.json> [router.exe]

The networks come from the model (points_read.py, space_read.py), route_task.py cuts them by the limits of the zone into trees of
fixed points; Router.cs searches the ways of all of them in one space. Nothing of the present routes goes into the search."""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
LIB = os.path.join(HERE, "..", "Coordination.extension", "lib", "coordination", "zone")
sys.path.insert(0, LIB)
import route_task                                # noqa: E402
import space_net                                 # noqa: E402

KINDS = {"duct": 0, "tray": 1, "pipe": 2}


def settings():
    with open(os.path.join(HERE, "..", "Coordination.extension", "config", "default_settings.json"), encoding="utf-8") as f:
        return json.load(f)


def params(s):
    r, l, z = s["zone_rules"], s["zone_layout"], s["zone_route"]
    p = dict((k[:-3] if k.endswith("_mm") else k, v) for k, v in z.items() if not k.startswith("_"))
    p.update({"move_cost": 1, "along": z["grid_mm"] / 2.0 + 2, "gap": l["parallel_gap_mm"], "cross_gap": l["cross_gap_mm"],
              "wall_gap": l["wall_gap_mm"], "ceiling": r.get("ceiling_gap_mm", 200), "ceiling_min": r.get("ceiling_gap_min_mm", 150),
              "over_tray": r.get("above_tray_parallel_mm", 200), "over_tray_min": r.get("above_tray_parallel_min_mm", 150),
              "under_tray": r.get("below_tray_mm", 200), "tray_cross": r.get("above_tray_mm", 100)})
    return p


def normal(zone, p):
    """The way out of the zone through the nearest wall: (nx, ny)."""
    for far in range(20, 200, 20):
        for d in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            q = (p[0] + d[0] * far, p[1] + d[1] * far, p[2])
            if zone.side(q) == "wall":
                return d
    return (0, 0)


def rooted(tree):
    """Sections from the leaves to the root (the biggest end), forks with at most two branches."""
    near = {}
    for e in tree["edges"]:
        near.setdefault(e["a"], []).append(e)
        near.setdefault(e["b"], []).append(e)
    leaves = [i for i in near if len(near[i]) == 1]
    size = lambda i: (route_task.area(near[i][0]["full"] or [0]), near[i][0]["mm"], -i)
    root = max(leaves, key=size)
    rows, stack, extra = [], [(root, None)], max(near) + 1
    while stack:
        node, before = stack.pop()
        kids = [e for e in near[node] if e is not before]
        hang = node
        for n, e in enumerate(kids):
            child = e["b"] if e["a"] == node else e["a"]
            if len(kids) - n > 2 or (n and len(kids) > 2 and len(kids) - n == 2):
                rows.append((child, hang, e))
                rows.append((extra, hang, before))          # one more fork right after this one
                tree["nodes"][extra] = {"p": tree["nodes"][node]["p"], "end": None, "red": None}
                hang, extra = extra, extra + 1
            else:
                rows.append((child, hang, e))
            stack.append((child, e))
    return root, rows


def bundle(trees, most):
    """Cable trays that go the same way are one body, tight side by side (user, 2026-12-21), unless wider than most."""
    trays = [t for t in trees if t["kind"] == "tray"]
    others = [t for t in trees if t["kind"] != "tray"]
    groups = []
    for t in trays:
        size = max((e["full"] for e in t["edges"]), key=route_task.area)
        ends = sorted(tuple(n["p"]) for n in t["nodes"].values() if n["end"] or n["red"])
        for g in groups:
            near = [min(ends, key=lambda q: route_task.net.dist(p, q)) for p in g["ends"][0]]
            if len(ends) == len(near) == len(set(near)) and sum(s[0] for s in g["sizes"]) + size[0] <= most and \
                    all(route_task.net.dist(p, q) < 1.5 * most for p, q in zip(g["ends"][0], near)):
                g["ends"].append(near)
                g["sizes"].append(size)
                break
        else:
            groups.append({"tree": t, "ends": [ends], "sizes": [size]})
    for g in groups:
        t, full = g["tree"], [sum(s[0] for s in g["sizes"]), max(s[1] for s in g["sizes"])]
        for i, p in enumerate(g["ends"][0]):
            node = [n for n in t["nodes"].values() if tuple(n["p"]) == p][0]
            row = [e[i] for e in g["ends"]]
            node["p"] = tuple((min(q[k] for q in row) + max(q[k] for q in row)) / 2 for k in range(3))
        for e in t["edges"]:
            e["full"] = full
        t["trays"] = [s[0] for s in g["sizes"]]
        others.append(t)
    return others


def write(path, zone, trees, points, p, boxes):
    x0, y0, x1, y1 = zone.room.box
    g, step = p["grid"], p["level"]
    xs = [g * i for i in range(int(x0 // g), int(x1 // g) + 2)]
    ys = [g * i for i in range(int(y0 // g), int(y1 // g) + 2)]
    cols = []
    for i, x in enumerate(xs):
        for j, y in enumerate(ys):
            if zone.room.near((x, y)) and route_task.in_loops((x, y), zone.room.loops):
                low, high = zone.limits((x, y))
                cols.append((i, j, low, high))
    tops = sorted(c[2] for c in cols)
    usual = tops[len(tops) // 2]                     # a strip without a ceiling (a door, a joint) gets the usual height
    cols = [(i, j, usual if low < usual - 1000 else low, high) for i, j, low, high in cols]
    low, high = min(c[2] for c in cols), max(c[3] for c in cols)
    zs = [low + step * i for i in range(int((high - low) // step) + 1)]
    out = ["P %s %s" % (k, v) for k, v in p.items()]
    out += ["X " + " ".join(map(str, xs)), "Y " + " ".join(map(str, ys))]
    out += ["Z %d " % k + " ".join("%.1f" % z for z in zs) for k in range(3)]
    out += ["R " + " ".join("%.1f %.1f" % (q[0], q[1]) for q in ring) for ring in zone.room.loops]
    out.append("C " + " ".join("%d %d %.1f %.1f" % c for c in cols))
    out += ["F " + " ".join("%.1f" % v for v in b) for b in boxes]
    grid = [(xs[c[0]], ys[c[1]]) for c in cols]
    for n, t in enumerate(trees):
        root, rows = rooted(t)
        t["root"], t["rows"] = root, rows
        out.append("N %d %d %d" % (n, KINDS[t["kind"]], root))
        ids = set([root]) | set(r[0] for r in rows)
        joins = set(r[1] for r in rows)
        for i in sorted(ids):
            a = t["nodes"][i]
            leaf = i == root or i not in joins
            q, d, kind = a["p"], (0, 0, 0), 0
            if leaf:
                kind = 1
                red = [points[r] for r in a["red"] or []]
                if a["end"] in ("ceiling", "slab") or red and red[0]["kind"] in ("terminal", "head", "device"):
                    d = (0, 0, 1 if a["end"] == "slab" else -1)
                elif red:                                # an end inside the zone: the way it looks
                    v = red[0]["d"]
                    k = max(range(3), key=lambda m: abs(v[m]))
                    d = tuple((1 if v[k] > 0 else -1) if m == k else 0 for m in range(3))
                else:
                    d = normal(zone, q) + (0,)
                x, y = min(grid, key=lambda c: abs(c[0] - q[0]) + abs(c[1] - q[1]))
                q = (x if d[0] or d[2] else q[0], y if d[1] or d[2] else q[1], q[2])
            a["way"] = d
            out.append("T %d %d %.1f %.1f %.1f %d %d %d" % ((i, kind) + tuple(q) + d))
        for child, parent, e in rows:
            f = e["full"]
            out.append("E %d %d %.1f %.1f" % (child, parent, f[0], f[0] if len(f) == 1 else f[1]))
    with open(path, "w") as f:
        f.write("\n".join(out))
    return usual


def main(raw, space, number, target, exe):
    with open(raw, encoding="utf-8") as f:
        raw = json.load(f)
    with open(space, encoding="utf-8") as f:
        space = space_net.Space(json.load(f))
    p = params(settings())
    model, graph, points, zone, trees = route_task.load(raw, space, number)
    trees = [t for t in trees if t["edges"]]
    for t in trees:                                  # a joint without a size gets the one of its neighbour
        for e in t["edges"]:
            if not e["full"]:
                own = [o for o in t["edges"] if o["full"] and set((o["a"], o["b"])) & set((e["a"], e["b"]))]
                e["size"], e["full"] = min(((o["size"], o["full"]) for o in own), key=lambda s: route_task.area(s[1]))
                e["guess"] = True
                print("size taken from the neighbour:", t["systems"], e["full"], t["nodes"][e["b"]]["p"])
    trees = bundle(trees, settings()["zone_layout"].get("tray_bank_max_mm", 600))
    order = {"tray": 0, "duct": 1, "pipe": 2}        # what bends hardest goes first
    trees.sort(key=lambda t: (order[t["kind"]], -max(route_task.area(e["full"]) for e in t["edges"])))
    ends = set(points[r]["el"] for t in trees for n in t["nodes"].values() for r in n["red"] or [])
    boxes, fixed = [], []
    for e in raw["elements"]:                        # devices that hang over the ceiling stay where they are
        b = e.get("box")
        if b and e["cat"] in ("Mechanical Equipment", "Electrical Equipment", "Air Terminals", "Plumbing Fixtures") and e["id"] not in ends:
            mid = [(b[i] + b[i + 3]) / 2 for i in range(3)]
            if zone.room.holds(mid) and b[5] > zone.limits(mid)[0]:
                boxes.append(b)
                fixed.append(e["id"])
    task, result = target + ".task.txt", target + ".way.txt"
    ceiling = write(task, zone, trees, points, p, boxes)
    if exe != "-":                                   # "-": only read the result that is there
        subprocess.check_call([exe, task, result, str(int(p["rounds"]))])
    ways = {}
    with open(result) as f:
        for line in f:
            v = line.split()
            ways[(int(v[0]), int(v[1]))] = [[float(c) for c in v[i:i + 3]] for i in range(3, len(v), 3)]
    out = {"zone": number, "low": space.low, "ceiling": ceiling, "params": p, "fixed": boxes, "loops": zone.room.loops, "nets": []}
    for n, t in enumerate(trees):
        out["nets"].append({"kind": t["kind"], "systems": t["systems"], "trays": t.get("trays"), "root": t["root"],
                            "nodes": dict((str(i), {"p": a["p"], "end": a["end"], "way": a.get("way")}) for i, a in t["nodes"].items()),
                            "edges": [{"child": c, "parent": q, "full": e["full"], "size": e["size"], "guess": e.get("guess", False),
                                       "path": ways.get((n, c), [])} for c, q, e in t["rows"]]})
    with open(target, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)


if __name__ == "__main__":
    a = sys.argv[1:]
    main(a[0], a[1], a[2], a[3], a[4] if len(a) > 4 else os.path.join(HERE, "router", "router.exe"))
