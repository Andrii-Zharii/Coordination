# -*- coding: utf-8 -*-
"""Opening Here: an opening at the place the Clash Navigator shows now."""
from System.Collections.Generic import List
from pyrevit import revit, forms, DB

from coordination import openings_fill
from coordination.clash import core as gc

doc = revit.doc

try:
    name, placed, failed, deleted = openings_fill.place_here(doc)
except ValueError as error:
    forms.alert(u"{}".format(error), exitscript=True)

if placed:
    revit.uidoc.Selection.SetElementIds(List[DB.ElementId]([gc.make_id(value) for _, value in placed]))
lines = [u"{}: {} мм, глибина {:.0f} мм{}".format(
    plan["mep"].Category.Name, plan["size"], gc.to_mm(plan["depth"]),
    u", навскіс {:.0f}°".format(plan["angle_deg"]) if plan["angle_deg"] > 5 else u"") for plan, _ in placed]
if failed:
    lines += [u"НЕ поставлено: {}".format(reason) for _, reason in failed]
    lines.append(u"Місце лишається в навігаторі." if not placed else
                 u"Частину поставлено; місце лишається в навігаторі, куб на місці.")
    forms.alert(u"{} — {}".format(name, u"\n".join(lines)))
else:
    forms.show_balloon(u"Отвір тут: {}".format(name),
                       u"{}\nКуб прибрано: {}. Далі — «Наступна».".format(u"\n".join(lines), deleted))
