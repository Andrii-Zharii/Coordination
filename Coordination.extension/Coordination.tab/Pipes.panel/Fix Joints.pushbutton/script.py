# -*- coding: utf-8 -*-
"""Re-join badly connected fittings of the current clash (or of the selection)."""
from pyrevit import revit, DB, forms, script

from coordination import config
from coordination.clash import core as gc
from coordination.pipes import joints as J

doc = revit.doc
uidoc = revit.uidoc
output = script.get_output()

ids = [J.mep.element_id_value(i) for i in uidoc.Selection.GetElementIds()]
source = u"виділення"
results = gc.load_results()
if not ids and results and results.get("document") == doc.Title and 0 <= results.get("current", -1) < len(results["clashes"]):
    group = results["clashes"][results["current"]]
    for m in group.get("members") or [group]:
        for side in ("a", "b"):
            if m[side].get("link_id") is None:
                ids.append(m[side]["id"])
    source = u"поточний клеш %s" % gc.clash_name(results["current"])
if not ids:
    forms.alert(u"Відкрийте клеш у навігаторі (Наступна / Список) або виділіть фітинги і натисніть ще раз.",
                exitscript=True)

settings = config.load()
fixes, notes = J.plan(doc, sorted(set(ids)), settings)
if not fixes:
    forms.alert(u"Тут нема чого перез'єднувати (%s).\n\n%s" % (source, u"\n".join(notes) or
                u"Трійників-сиріт (вільні обидва кінці магістралі) не знайдено."), exitscript=True)

message = u"%s: перез'єднати %d місць?\n\n%s" % (source, len(fixes), u"\n".join(f.describe() for f in fixes[:15]))
if len(fixes) > 15:
    message += u"\n…"
if notes:
    message += u"\n\nПропущено:\n" + u"\n".join(notes[:10])
if not forms.alert(message, yes=True, no=True):
    script.exit()

new_ids, failed = [], []
with revit.Transaction(u"Fix Joints"):
    for fix in fixes:
        sub = DB.SubTransaction(doc)
        sub.Start()
        try:
            made = J.apply(doc, fix)
            bad = J.loose(doc, made)
            if bad:
                raise ValueError(u"лишилися вільні з'єднання: %s" % u", ".join(str(i) for i in bad))
            sub.Commit()
            new_ids += made
        except Exception as error:
            if sub.GetStatus() == DB.TransactionStatus.Started:
                sub.RollBack()
            failed.append(u"%s — %s" % (fix.describe(), error))

output.print_md(u"## Fix Joints: %s" % source)
output.print_md(u"Перез'єднано: **%d** з %d." % (len(fixes) - len(failed), len(fixes)))
for text in failed:
    output.print_md(u"- **Не вдалося:** %s" % text)
for text in notes:
    output.print_md(u"- Пропущено: %s" % text)
if new_ids:
    revit.get_selection().set_to([DB.ElementId(i) for i in new_ids])
    output.print_md(u"Нові елементи (виділені): %s" % output.linkify([DB.ElementId(i) for i in new_ids[:200]]))
output.print_md(u"Щоб оновити клеш у навігаторі, натисніть **Refresh**.")
