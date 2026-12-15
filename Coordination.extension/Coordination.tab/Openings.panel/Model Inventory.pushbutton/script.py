# -*- coding: utf-8 -*-
"""Model Inventory: read-only description of the openings, links and structure, saved to cases/<model>/inventory/."""
from pyrevit import revit, forms, script

from coordination import inventory

doc = revit.doc

with forms.ProgressBar(title=u"Інвентаризація: отвори {value} з {max_value}", cancellable=False) as bar:
    data = inventory.build(doc, progress=lambda i, n: bar.update_progress(i + 1, n) if i % 25 == 0 else None)
path = inventory.save(doc, data)

output = script.get_output()
output.set_title(u"Інвентаризація моделі")
output.print_md(u"## Збережено\n`{}`\n\nЗакомітьте й запуште цей файл з GitHub Desktop.".format(path))
output.print_md(u"### Сімейства отворів / гільз (кандидати)")
rows = []
for name, family in sorted(data["opening_families"].items(), key=lambda x: -x[1]["instances"]):
    for type_name, entry in sorted(family["types"].items(), key=lambda x: -x[1]["count"]):
        passing = sorted(entry["passing"].items(), key=lambda x: -x[1])[:3]
        rows.append([family["category"], name, type_name, entry["count"],
                     u", ".join(u"{} ({})".format(k, v) for k, v in sorted(entry["worksets"].items())),
                     u", ".join(u"{} ({})".format(k, v) for k, v in passing), entry["empty"]])
output.print_table(rows, columns=[u"Категорія", u"Сімейство", u"Тип", u"Шт.", u"Воркcети",
                                  u"Що проходить", u"Порожніх"])
output.print_md(u"### Лінки")
output.print_table([[l["instance"], l["title"] or u"не завантажений", l["workset"]] for l in data["links"]],
                   columns=[u"Лінк", u"Документ", u"Воркcет"])
output.print_md(u"Рівнів: {}, воркcетів: {}, шаблонів видів: {}, фільтрів: {}.".format(
    len(data["levels"]), len(data["worksets"]), len(data["view_templates"]), len(data["view_filters"])))
