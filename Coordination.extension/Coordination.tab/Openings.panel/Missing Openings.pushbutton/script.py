# -*- coding: utf-8 -*-
"""Missing Openings: read-only report of MEP crossings of linked concrete without an opening."""
from pyrevit import revit, forms, script

from coordination import openings_gap
from coordination.clash import core as gc

doc = revit.doc

with forms.ProgressBar(title=u"Missing Openings: мережі {value} з {max_value}", cancellable=False) as bar:
    data = openings_gap.build(doc, progress=lambda i, n: bar.update_progress(i + 1, n))
path = openings_gap.save(doc, data)
s = data["summary"]

output = script.get_output()
output.set_title(u"Missing Openings")
output.print_md(u"## Збережено\n`{}`\n\nЗакомітьте й запуште цей файл з GitHub Desktop.".format(path))
output.print_md(u"Проходів крізь бетон: **{}**, з отвором: {}, без отвору: **{}** — з них до постановки **{}**, "
                u"у групах ближче 100 мм: {}, біля наявного отвору: {}. Фітингів у бетоні: {}.".format(
                    s["crossings"], sum(s["covered_by"].values()), s["missing"], s["missing_planned"],
                    s["missing_in_clusters"], s["missing_near_existing"], s["fittings_in_concrete"]))
output.print_md(u"### Чим закриті наявні проходи")
output.print_table(sorted(s["covered_by"].items()), columns=[u"Джерело отвору", u"Шт."])
output.print_md(u"### Без отвору, але не до постановки")
output.print_table(sorted(s["missing_problem"].items(), key=lambda x: -x[1]), columns=[u"Причина", u"Шт."])
rows = []
for c in data["missing"]:
    if "planned" in c and "problem" not in c:
        rows.append([c["level"], c["category"], c["system"], c["size_mm"], c["planned"]["size"],
                     u"{} {}".format(c["structure"]["category"], c["structure"]["type"]),
                     c.get("cluster", u""), output.linkify(gc.make_id(c["mep_id"]))])
rows.sort(key=lambda r: (r[0], r[1]))
output.print_md(u"### До постановки")
output.print_table(rows, columns=[u"Рівень", u"Категорія", u"Система", u"Розмір", u"Отвір", u"Конструкція",
                                  u"Група", u"Елемент"])
