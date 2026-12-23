# -*- coding: utf-8 -*-
"""Picture of the routes of route_zone.py: plan from above, and the same networks as they are in the model.

  python route_page.py <routes.json> <points.json> <page.html>"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import route_check  # noqa: E402
import route_zone  # noqa: F401  (adds the library to the path)
import route_task

COLOR = {"Fresh Air": "#1f77b4", "Exhaust Air": "#2ca02c", "Smoke": "#555555", "tray": "#a020a0", "Gas": "#d4a200",
         "ספרינקלר": "#d62728", "מים קרים": "#17a2c8", "כיבוי אש": "#ff5fa2"}
LETTER = {"ספרינקלר": "спринклер", "מים קרים": "холодна вода", "כיבוי אש": "пожежна вода", "Gas": "газ", "Fresh Air": "Fresh Air",
          "Exhaust Air": "Exhaust Air", "Smoke": "Smoke", "tray": "лотки"}


def group(kind, systems):
    if kind == "tray":
        return "tray"
    for s in systems:
        for k in COLOR:
            if s.startswith(k):
                return k
    return "tray"


def plan(boxes, loops, ends, frame, title, clashes):
    """boxes: [(group, box, z for the order, text)]"""
    x0, y0, x1, y1 = frame
    k = 0.1
    out = ['<h2>%s</h2><svg viewBox="0 0 %d %d" width="%d">' % (title, (x1 - x0) * k, (y1 - y0) * k, (x1 - x0) * k)]
    X, Y = lambda x: (x - x0) * k, lambda y: (y1 - y) * k
    for ring in loops:
        out.append('<path d="M%s Z" fill="#fafafa" stroke="#000" stroke-width="3"/>' % " L".join("%.1f %.1f" % (X(p[0]), Y(p[1])) for p in ring))
    for g, b, z, text in sorted(boxes, key=lambda r: r[2]):
        out.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s" fill-opacity="0.55" stroke="%s" stroke-width="0.8"><title>%s</title></rect>'
                   % (X(b[0]), Y(b[4]), max(1, (b[3] - b[0]) * k), max(1, (b[4] - b[1]) * k), COLOR[g], COLOR[g], text))
    for p in ends:
        out.append('<circle cx="%.1f" cy="%.1f" r="4" fill="#e00" stroke="#fff"/>' % (X(p[0]), Y(p[1])))
    for p in clashes:
        out.append('<circle cx="%.1f" cy="%.1f" r="14" fill="none" stroke="#e00" stroke-width="3"/>' % (X(p[0]), Y(p[1])))
    return "\n".join(out + ["</svg>"])


def main(source, points, page):
    with open(source, encoding="utf-8") as f:
        data = json.load(f)
    with open(points, encoding="utf-8") as f:
        now = json.load(f)
    low = [[(b["box"][k] + b["box"][k + 3]) / 2 for k in range(3)] for n in data["nets"] for b in route_check.bodies(n)
           if b["axis"] < 2 and b["mm"] > 300 and b["box"][2] - data["ceiling"] < data["params"]["ceiling_min"] - 1]
    now_nets = dict((n["net"], (n["systems"] or [""])[0]) for n in now["nets"])
    xs, ys = [p[0] for r in data["loops"] for p in r], [p[1] for r in data["loops"] for p in r]
    frame = (min(xs) - 300, min(ys) - 300, max(xs) + 300, max(ys) + 300)
    new, ends = [], []
    for n in data["nets"]:
        g = group(n["kind"], n["systems"])
        for b in route_check.bodies(n):
            size = "x".join("%g" % v for v in b["full"])
            new.append((g, b["box"], b["box"][5], "%s %s, низ +%d" % (LETTER[g], size, b["box"][2] - data["low"])))
        sons = [e["parent"] for e in n["edges"]] + [e["child"] for e in n["edges"]]
        for e in n["edges"]:
            for node, p in ((e["parent"], e["path"][:1]), (e["child"], e["path"][-1:])):
                if p and sons.count(node) == 1:
                    ends.append(p[0])
    # as in the model: straight pieces of the same networks (fittings are not drawn)
    old = []
    room = route_task.space_loops(data["loops"])
    for l in now["lines"]:
        a, b = l["a"], l["b"]
        mid = [(a[k] + b[k]) / 2 for k in range(3)]
        if not (room(mid) or room(a) or room(b)) or not data["low"] + 2500 < mid[2] < data["low"] + 3500:
            continue
        g = group("tray" if l["cat"].startswith("Cable") else "x", [now_nets.get(l["net"], "")])
        if g == "tray" and not l["cat"].startswith("Cable"):
            continue
        w, h = l["full"][0] / 2, l["full"][-1] / 2
        axis = max(range(3), key=lambda k: abs(a[k] - b[k]))
        e = [w, w, h]
        e[axis] = 0
        box = [min(a[k], b[k]) - e[k] for k in range(3)] + [max(a[k], b[k]) + e[k] for k in range(3)]
        old.append((g, box, box[5], ""))
    legend = " ".join('<span style="color:%s">■ %s</span>' % (COLOR[k], LETTER[k]) for k in COLOR)
    html = ['<!doctype html><meta charset="utf-8"><style>body{font:22px Arial;margin:20px}svg{display:block}</style>',
            "<p>%s <span style='color:#e00'>● точка входу &nbsp; ◯ порушене правило</span></p>" % legend,
            plan(new, data["loops"], ends, frame, "Вільний маршрут між точками", low),
            plan(old, data["loops"], [], frame, "Зараз у моделі (без фітингів)", [])]
    with open(page, "w", encoding="utf-8") as f:
        f.write("\n".join(html))


if __name__ == "__main__":
    main(*sys.argv[1:4])
