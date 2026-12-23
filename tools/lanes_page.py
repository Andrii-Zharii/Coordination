# -*- coding: utf-8 -*-
"""Lanes of the mains of one corridor, now and from a clean sheet (no Revit). After fit_page.py.

    python lanes_page.py <level>.points.json <level>.raw.json "<level> corridor <number> fit.json"

Writes "... lanes.html" beside the fit file: for each straight part of the corridor the order of the mains across as it is now and as
coordination/zone/lanes.py proposes it, and how many branches need a step in height to pass another main of the same band."""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
LIB = os.path.join(os.path.dirname(HERE), "Coordination.extension", "lib")
sys.path[:0] = [os.path.join(LIB, "coordination", "zone"), LIB, HERE]

from coordination import config   # noqa: E402
import lanes                      # noqa: E402
import fit_page                   # noqa: E402

KIND = {"duct": u"повітропровід", "tray": u"лоток", "pipe": u"труба"}


def rows_of(result, runs):
    rows = []
    for i in result[1]:
        a, b, r, bottom, top = result[2][i]
        name = u"%s %s" % (r["system"] or KIND[r["kind"]], u"×".join(u"%g" % v for v in ([r["w"], r["h"]] if r["kind"] != "pipe" else [r["w"]])))
        rows.append([r["kind"], a, b, bottom, top, u"%s, відгалужень %d" % (name, len(r["branches"]))])
    return rows


def table(result, runs, title):
    out = [u"<table><tr><th colspan=5>%s</th></tr><tr><th>Що</th><th>Від стіни, мм</th><th>Низ над стелею, мм</th><th>Відгалужень</th><th>Зі сходинкою</th></tr>" % title]
    steps = {}
    for i, j, room in lanes.crossings(result[1], result[2])[1]:
        steps.setdefault(i, set()).add(room)
    for i in sorted(result[1], key=lambda k: (result[2][k][0], -result[2][k][3])):
        a, b, r, bottom, top = result[2][i]
        out.append(u"<tr><td>%s</td><td>%d</td><td>%d</td><td>%d</td><td>%d</td></tr>" % (
            fit_page.esc(u"%s %s" % (r["system"] or KIND[r["kind"]], u"×".join(u"%g" % v for v in ([r["w"], r["h"]] if r["kind"] != "pipe" else [r["w"]])))),
            a, bottom, len(r["branches"]), len(steps.get(i, ()))))
    out.append(u"</table>")
    return u"".join(out)


def main(points_path, raw_path, fit_path):
    with open(points_path, encoding="utf-8") as f:
        out = json.load(f)
    with open(raw_path, encoding="utf-8") as f:
        system_of = dict((e["id"], e.get("sys") or u"") for e in json.load(f)["elements"])
    with open(fit_path, encoding="utf-8") as f:
        cuts = json.load(f)
    number = os.path.basename(fit_path).split(u" corridor ")[1].split(u" ")[0]
    entries = [e for e in out["entries"] if e["from"].split(u" ")[0] == number]
    found = lanes.plan(cuts, entries, system_of, config.load())
    blocks, total = [], [0, 0, 0]
    for k, a in enumerate(found):
        c = a["arm"][0]
        where = u"уздовж Y" if c["axis"] == 1 else u"уздовж X"
        cut = dict(c, width=a["width"], free=a["free"], under=c["ceiling"] + a["free"])
        now_s, new_s = a["now"][0], a["new"][0] if a["new"] else (None, None)
        branches = sum(len(r["branches"]) for r in a["runs"])
        total[0] += branches
        total[1] += now_s[0]
        total[2] += new_s[0] if new_s[0] is not None else 0
        blocks.append(u"<h3>Частина %d (%s): ширина %d мм, під плитою %d мм, магістралей %d, відгалужень до кімнат %d</h3>" % (
            k + 1, where, a["width"], a["free"], len(a["runs"]), branches))
        blocks.append(u"<p>Відгалужень, яким треба сходинка через іншу магістраль: зараз <b>%d</b>, з чистого аркуша <b>%s</b>.</p>" % (
            now_s[0], new_s[0] if new_s[0] is not None else u"не влазить"))
        blocks.append(u'<div class="row">%s%s</div>' % (fit_page.section(cut, rows_of(a["now"], a["runs"]), u"Зараз у моделі", {}),
                                                       fit_page.section(cut, rows_of(a["new"], a["runs"]), u"З чистого аркуша", {}) if a["new"] else u""))
        blocks.append(u'<div class="row">%s%s</div>' % (table(a["now"], a["runs"], u"Зараз"), table(a["new"], a["runs"], u"З чистого аркуша") if a["new"] else u""))
    html = u"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>Коридор %s: смуги магістралей</title>
<style>body{font-family:Segoe UI,Arial;margin:20px;color:#222}.row{display:flex;gap:30px;flex-wrap:wrap;align-items:flex-start}
table{border-collapse:collapse;font-size:12px;margin:8px 0 24px}td,th{border:1px solid #ddd;padding:3px 7px;text-align:right}td:first-child{text-align:left}</style>
</head><body><h2>Коридор %s: смуги магістралей</h2>
<p>Кожна магістраль іде своєю смугою вздовж усієї частини коридору: повітропроводи під плитою, лотки з 200 мм над ними, труби на одному
низу за 200 мм над стелею. Відгалуження до входу в кімнату, яке перетинає магістраль того самого ярусу, потребує сходинки по висоті.
Порядок смуг з чистого аркуша вибрано так, щоб таких відгалужень було найменше.</p>
<p>Разом відгалужень %d, зі сходинкою: зараз <b>%d</b>, з чистого аркуша <b>%d</b>.</p>%s</body></html>""" % (
        number, number, total[0], total[1], total[2], u"".join(blocks))
    path = fit_path[:-len(u" fit.json")] + u" lanes.html"
    with open(path, "w", encoding="utf-8") as f:
        f.write(html)
    return path, total


if __name__ == "__main__":
    print(main(sys.argv[1], sys.argv[2], sys.argv[3]))
