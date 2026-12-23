# -*- coding: utf-8 -*-
"""Independent check of the routes of route_zone.py (nothing of Router.cs is used here): bodies, clashes, rules, configuration.

  python route_check.py <routes.json>"""
import json
import math
import sys


def bodies(net):
    """Boxes of all straight pieces: {"box": [6], "axis", "child", "parent", "full"}. Level = top of a duct, bottom of a pipe / tray."""
    rows = []
    for e in net["edges"]:
        w, h = e["full"][0], e["full"][-1]
        path = e["path"]
        for i in range(1, len(path)):
            a, b = path[i - 1], path[i]
            axis = max(range(3), key=lambda k: abs(a[k] - b[k]))
            low, high = [min(a[k], b[k]) for k in range(3)], [max(a[k], b[k]) for k in range(3)]
            if axis == 2:
                near = path[i - 2] if i > 1 else path[i + 1] if i + 1 < len(path) else None
                along_y = near is not None and max(abs(near[1] - a[1]), abs(near[1] - b[1])) > 0.1
                ex, ey = (w / 2, h / 2) if along_y else (h / 2, w / 2)
            else:
                ex, ey = (0, w / 2) if axis == 0 else (w / 2, 0)
            box = [low[0] - ex, low[1] - ey, low[2] - (h if net["kind"] == "duct" else 0),
                   high[0] + ex, high[1] + ey, high[2] + (0 if net["kind"] == "duct" else h)]
            rows.append({"box": box, "axis": axis, "child": e["child"], "parent": e["parent"], "full": e["full"], "mm": high[axis] - low[axis]})
    return rows


def overlap(a, b):
    return [min(a[k + 3], b[k + 3]) - max(a[k], b[k]) for k in range(3)]


def main(path):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    p, nets, low = data["params"], data["nets"], data["low"]
    all_ = [bodies(n) for n in nets]
    report = {"clash": [], "gap": [], "tray": [], "low": [], "broken": [], "steps": [], "moved": [], "fixed": []}
    for i, one in enumerate(all_):
        for a in one:
            over = a["box"][2] - data["ceiling"]
            if a["axis"] < 2 and a["mm"] > 300 and over < p["ceiling"] - 1:
                report["low"].append((i, a["child"], [round((a["box"][k] + a["box"][k + 3]) / 2) for k in range(3)], round(over), round(a["mm"])))
        for a in one:
            for box in data["fixed"]:
                if min(overlap(a["box"], box)) > 1:
                    report["fixed"].append((i, a["child"], [round(v) for v in a["box"]]))
        for j in range(i + 1, len(all_)):
            for a in one:
                for b in all_[j]:
                    o = overlap(a["box"], b["box"])
                    where = (i, a["child"], j, b["child"], [round((max(a["box"][k], b["box"][k]) + min(a["box"][k + 3], b["box"][k + 3])) / 2) for k in range(3)])
                    if min(o) > 1:
                        report["clash"].append(where + (round(min(o)),))
                        continue
                    kinds = (nets[i]["kind"], nets[j]["kind"])
                    if a["axis"] == b["axis"] < 2 and o[a["axis"]] > 100:
                        side, up = -o[1 - a["axis"]], -o[2]
                        if kinds == ("tray", "tray") and side <= 1:
                            continue
                        if side < 0 and "tray" in kinds:
                            above = a if a["box"][2] > b["box"][2] else b
                            tray_under = (nets[i] if above is b else nets[j])["kind"] == "tray"
                            if up < (p["over_tray"] if tray_under else p["under_tray"]) - 1:
                                report["tray"].append(where + (round(up), round(o[a["axis"]])))
                        elif max(side, up) < p["gap"] - 1:
                            report["gap"].append(where + (round(max(side, up)), round(o[a["axis"]])))
    turns = 0
    for i, n in enumerate(nets):
        ends = {}
        for e in n["edges"]:
            path_ = e["path"]
            if not path_:
                report["broken"].append((i, e["child"], "no way"))
                continue
            ends.setdefault(e["parent"], []).append(path_[0])
            ends.setdefault(e["child"], []).append(path_[-1])
            turns += max(0, len(path_) - 2)
            for k in range(1, len(path_)):
                if abs(path_[k][2] - path_[k - 1][2]) > 1:
                    report["steps"].append((i, e["child"], [round(v) for v in path_[k]], round(path_[k][2] - path_[k - 1][2])))
        for node, places in ends.items():
            if any(math.dist(places[0], q) > 1 for q in places):
                report["broken"].append((i, node, "ends do not meet"))
            a = n["nodes"].get(str(node))
            if len(places) == 1 and a:
                e = [e for e in n["edges"] if node in (e["child"], e["parent"])][0]
                z = places[0][2] + (-e["full"][-1] / 2 if n["kind"] == "duct" else e["full"][-1] / 2)
                d = [places[0][0] - a["p"][0], places[0][1] - a["p"][1], z - a["p"][2]]
                if a["way"][2] == 0 and (math.hypot(d[0], d[1]) > 60 or abs(d[2]) > 20):
                    report["moved"].append((i, node, round(math.hypot(d[0], d[1])), round(d[2])))
    print("turns inside sections", turns, "length m", round(sum(b["mm"] for r in all_ for b in r) / 1000))
    for k, rows in report.items():
        print("==", k, len(rows))
        for r in rows[:60 if k != "steps" else 100]:
            print("  ", r)
    return report


if __name__ == "__main__":
    main(sys.argv[1])
