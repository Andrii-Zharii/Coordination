# -*- coding: utf-8 -*-
"""Does everything fit in one corridor? A page from the files of points_page.py and space_read.py (no Revit).

    python fit_page.py <level>.points.json <level>.space.json "<room number or title>"

Beside the points file appear "<level> corridor <number> fit.json" and "... fit.html": the plan of the corridor with the cuts
(green = fits by the rules, amber = only with the smallest gaps, red = does not fit) and two cross-sections: as it is in the model
now and laid out from a clean sheet by coordination/zone/space_fit.py."""
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
LIB = os.path.join(os.path.dirname(HERE), "Coordination.extension", "lib")
sys.path[:0] = [os.path.join(LIB, "coordination", "zone"), LIB]

from coordination import config   # noqa: E402
import space_fit as sf            # noqa: E402
import space_net as sn            # noqa: E402

COLOR = {"duct": "#1a9a7a", "tray": "#6b7280", "pipe": "#e07b00"}
VERDICT = {"fits": "#2e9e4f", "tight": "#e0a800", "no": "#d62b2b"}
WORDS = {"fits": u"влазить за правилами", "tight": u"лише з найменшими відступами", "no": u"не влазить"}


def esc(t):
    return (u"%s" % t).replace(u"&", u"&amp;").replace(u"<", u"&lt;")


def section(cut, rows, title, systems):
    """A cross-section: width across, height over the top of the ceiling; rows = [kind, from, to, bottom, top, label]."""
    k = 0.32
    w, h = cut["width"] * k + 80, cut["free"] * k + 90
    s = [u'<svg width="%d" height="%d" font-size="11" font-family="Segoe UI,Arial">' % (w, h)]
    x0, y0 = 40, 30 + cut["free"] * k
    s.append(u'<text x="0" y="14" font-weight="600">%s</text>' % esc(title))
    s.append(u'<rect x="%d" y="30" width="%d" height="%d" fill="#f4f5f7" stroke="#999"/>' % (x0, cut["width"] * k, cut["free"] * k))
    s.append(u'<rect x="%d" y="%d" width="%d" height="8" fill="#d8c48a"/>' % (x0, y0, cut["width"] * k))
    s.append(u'<rect x="%d" y="22" width="%d" height="8" fill="#9aa0a8"/>' % (x0, cut["width"] * k))
    s.append(u'<text x="0" y="%d">+%d</text><text x="0" y="34">+%d</text>' % (y0 + 4, cut["ceiling"], cut["under"]))
    for what, a, b, bottom, top, label in rows:
        if what == "pipe":
            d = (b - a) * k
            s.append(u'<circle cx="%.1f" cy="%.1f" r="%.1f" fill="%s"><title>%s</title></circle>' % (
                x0 + (a + b) / 2.0 * k, y0 - (bottom + (b - a) / 2.0) * k, d / 2.0, COLOR[what], esc(label)))
        else:
            s.append(u'<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s" opacity="0.9"><title>%s</title></rect>' % (
                x0 + a * k, y0 - top * k, (b - a) * k, (top - bottom) * k, COLOR[what], esc(label)))
    s.append(u"</svg>")
    return u"".join(s)


def main(points_path, space_path, room):
    with open(points_path, encoding="utf-8") as f:
        out = json.load(f)
    with open(space_path, encoding="utf-8") as f:
        space = sn.Space(json.load(f))
    systems = dict((n["net"], u"/".join(n["systems"]) or u"(без системи)") for n in out["nets"])
    cuts = sf.check(space, out, room, config.load())
    corridor = [r for r in space.rooms if r.title() == room or r.title().startswith(room + u" ")][0]
    number = corridor.number
    base = os.path.join(os.path.dirname(os.path.abspath(points_path)), u"%s corridor %s fit" % (out["level"], number))
    with open(base + ".json", "w", encoding="utf-8") as f:
        json.dump(cuts, f, ensure_ascii=False)

    x0, y0, x1, y1 = corridor.box
    pad = 1500
    k = 800.0 / max(x1 - x0 + 2 * pad, y1 - y0 + 2 * pad)
    X = lambda v: (v - x0 + pad) * k
    Y = lambda v: (y1 + pad - v) * k
    plan = [u'<svg width="%d" height="%d">' % (X(x1 + pad), Y(y0 - pad))]
    for title, is_corridor, loops in [(r.title(), r.corridor, r.loops) for r in space.rooms if r.near(corridor.box[:2], 30000)]:
        for ring in loops:
            plan.append(u'<polygon points="%s" fill="%s" stroke="#ccc"/>' % (
                u" ".join(u"%.1f,%.1f" % (X(p[0]), Y(p[1])) for p in ring), u"#fbf1c4" if title == corridor.title() else u"none"))
    for b in [b for b in out.get("walls", [])]:
        ring = b[0]
        if all(not corridor.near(p, pad) for p in ring):
            continue
        plan.append(u'<polygon points="%s" fill="%s"/>' % (u" ".join(u"%.1f,%.1f" % (X(p[0]), Y(p[1])) for p in ring),
                                                           u"#2b2f36" if b[1] else u"#9aa0a8"))
    for l in out["lines"]:
        if corridor.near(l["a"], pad) or corridor.near(l["b"], pad):
            kind = sf.kind(l)
            plan.append(u'<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s" stroke-width="%.1f" opacity="0.35"/>' % (
                X(l["a"][0]), Y(l["a"][1]), X(l["b"][0]), Y(l["b"][1]), COLOR[kind], max(1.0, sf.across(l)[0] * k)))
    for c in cuts:
        if c["axis"] == 0:
            a, b = (c["c"], c["lo"]), (c["c"], c["hi"])
        else:
            a, b = (c["lo"], c["c"]), (c["hi"], c["c"])
        plan.append(u'<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s" stroke-width="3"><title>%s</title></line>' % (
            X(a[0]), Y(a[1]), X(b[0]), Y(b[1]), VERDICT[c["verdict"]],
            esc(u"Вільно %d, треба %d (найменше %d), запас %d мм" % (c["free"], c["need"], c["need_least"], c["spare"]))))
    for e in out.get("entries", []):
        if e["from"] == corridor.title():
            plan.append(u'<circle cx="%.1f" cy="%.1f" r="4" fill="none" stroke="#e01010" stroke-width="2"/>' % (X(e["p"][0]), Y(e["p"][1])))
    plan.append(u"</svg>")

    tight = sorted(cuts, key=lambda c: c["spare"])
    shown, seen = [], set()
    for c in tight:              # the tightest cut of each free height
        if c["free"] not in seen and c["items"]:
            seen.add(c["free"])
            shown.append(c)
    blocks = []
    for c in shown[:2]:
        now = []
        for kind, net, full, i, at, z in c["items"]:
            w, h = (full[0], full[0]) if len(full) == 1 else (full[0], full[1])
            bottom = z - c["ceiling"]
            now.append([kind, at - w / 2.0 - 30, at + w / 2.0 - 30, bottom, bottom + h, u"%s %s, ID %s" % (systems[net], u"×".join(u"%g" % v for v in full), i)])
        label = dict((i, u"%s %s, ID %s" % (systems[net], u"×".join(u"%g" % v for v in full), i)) for kind, net, full, i, at, z in c["items"])
        new = [[r[0], r[1], r[2], r[3], r[4], label.get(r[5], r[5])] for r in c["where"]]
        place = u"x = %d" % c["c"] if c["axis"] == 0 else u"y = %d" % c["c"]
        blocks.append(u'<h3>Переріз %s: вільно %d мм, треба %d мм, запас %d мм</h3><div class="row" style="gap:20px">%s%s</div>' % (
            place, c["free"], c["need"], c["spare"], section(c, now, u"Зараз у моделі", systems),
            section(c, new, u"З чистого аркуша, за правилами", systems)))
    count = dict((v, sum(1 for c in cuts if c["verdict"] == v)) for v in VERDICT)
    html = u"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>Коридор %s: чи все влазить</title>
<style>body{font-family:Segoe UI,Arial;margin:20px;color:#222}.row{display:flex;gap:40px;flex-wrap:wrap}.k span{display:inline-block;width:14px;height:4px;margin:0 6px 3px 14px}</style>
</head><body><h2>Коридор %s: чи все влазить (%d перерізів через %d мм)</h2>
<p class="k"><span style="background:#2e9e4f"></span>%s: %d<span style="background:#e0a800"></span>%s: %d<span style="background:#d62b2b"></span>%s: %d</p>
<p>Повітропроводи під плитою, лотки з місцем над і під ними, труби на одному низу, %s.</p>
<div class="row"><div>%s</div><div style="max-width:900px">%s</div></div></body></html>""" % (
        number, number, len(cuts), sf.STEP, WORDS["fits"], count["fits"], WORDS["tight"], count["tight"], WORDS["no"], count["no"],
        u"над стелею не менше 200 мм", u"".join(plan), u"".join(blocks))
    with open(base + ".html", "w", encoding="utf-8") as f:
        f.write(html)
    return base, count


if __name__ == "__main__":
    print(main(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else u"68"))
