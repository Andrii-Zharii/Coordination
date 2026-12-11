# -*- coding: utf-8 -*-
"""Fill Openings: places the missing openings and review boxes from the Missing Openings report."""
from pyrevit import revit, forms, script

from coordination import openings_gap, openings_fill
from coordination.clash import core as gc

doc = revit.doc

if not forms.alert(u"Поставити бракуючі отвори й куби на перегляд у моделі «{}»?".format(doc.Title),
                   yes=True, no=True):
    script.exit()

with forms.ProgressBar(title=u"Бракує отворів: мережі {value} з {max_value}", cancellable=False) as bar:
    data = openings_gap.build(doc, progress=lambda i, n: bar.update_progress(i + 1, n))
placed, failed = openings_fill.place_openings(doc, data)
ok, bad = openings_fill.check_openings(doc, placed)
data["placed_openings"] = [{"mep_id": r["mep_id"], "opening_id": v, "level": r["level"], "kind": r["kind"],
                            "size": r["planned"]["size"], "structure": r["structure"]} for r, v in placed]
clashes = openings_fill.navigator_clashes(doc, data, failed)
boxes = openings_fill.place_boxes(doc, clashes)
openings_fill.save_navigator(doc, data, clashes)
data["review_boxes"] = [{"name": gc.clash_name(i), "box_id": c["region"], "note": c["note"], "mep_id": c["a"]["id"]}
                        for i, c in enumerate(clashes)]
path = openings_gap.save(doc, data)

output = script.get_output()
output.set_title(u"Поставити бракуючі")
output.print_md(u"## Отворів поставлено: **{}**, на перегляд: **{}** місць".format(len(placed), boxes))
output.print_md(u"Самоперевірка (отвір на грані лінку і на місці проходу): {} з {} — {}".format(
    ok, len(placed), u"**усе на місці**" if not bad else u"**{} не на місці**".format(len(bad))))
if failed:
    output.print_md(u"Не поставились (пішли на перегляд): {}".format(len(failed)))
output.print_md(u"Місця на перегляд — у Clash Navigator: «Наступна» / «Попередня» / «Список».")
output.print_md(u"Звіт: `{}` — закомітьте й запуште його з GitHub Desktop.".format(path))
rows = [[gc.clash_name(i), c["note"], output.linkify(gc.make_id(c["a"]["id"]))] for i, c in enumerate(clashes)]
output.print_table(rows, columns=[u"Куб", u"Що перевірити", u"Мережа"])

close = openings_fill.close_places(doc, data)
if close:
    output.print_md(u"## Близькі отвори: {} місць (кнопка «Близькі отвори» покаже їх знову)".format(len(close)))
    output.print_table([[c["level"], c["text"], output.linkify([gc.make_id(v) for v in c["openings"]])] for c in close],
                       columns=[u"Рівень", u"Що", u"Показати"])
schedule, _ = openings_fill.create_schedule(doc)
output.print_md(u"Специфікація: **{}** (усі отвори з Comments «auto-…»).".format(schedule.Name))
