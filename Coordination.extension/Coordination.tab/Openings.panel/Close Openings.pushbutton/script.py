# -*- coding: utf-8 -*-
"""Close Openings: read-only list of the new openings that are close to each other or to existing ones."""
from pyrevit import revit, forms, script

from coordination import openings_fill, openings_gap
from coordination.clash import core as gc

doc = revit.doc
path, data = openings_fill.latest_report(doc)
if data is None:
    forms.alert(u"Немає звіту з поставленими отворами. Спершу «Поставити бракуючі».", exitscript=True)
close = openings_fill.close_places(doc, data)
output = script.get_output()
output.set_title(u"Близькі отвори")
output.print_md(u"## Близькі отвори: {} місць".format(len(close)))
output.print_md(u"Зазор між отворами менше {:.0f} мм. Звіт: `{}`".format(
    openings_gap.settings()["close_gap_mm"], path))
output.print_table([[c["level"], c["text"], output.linkify([gc.make_id(v) for v in c["openings"]])] for c in close],
                   columns=[u"Рівень", u"Що", u"Показати"])
