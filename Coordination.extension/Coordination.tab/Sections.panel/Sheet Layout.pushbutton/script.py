# -*- coding: utf-8 -*-
"""Sheet Layout: put the views selected in the Project Browser on the open sheet and / or
lay its selected viewports out in rows, tight, title lines as wide as the views."""
from pyrevit import revit, DB, forms, script

from coordination import config
from coordination import sheet_layout as L

doc = revit.doc
sheet = revit.active_view
output = script.get_output()

if not isinstance(sheet, DB.ViewSheet):
    forms.alert(u"Відкрийте аркуш, виділіть види (на аркуші або в Project Browser) і натисніть ще раз.",
                exitscript=True)

settings = config.load()
selected = list(revit.uidoc.Selection.GetElementIds())
viewports, to_add, elsewhere = L.choose(doc, sheet, selected)
if not viewports and not to_add:
    text = u"Нема що розкладати: виділіть види на аркуші або в Project Browser."
    if elsewhere:
        text += u"\n\nВиділені види вже стоять на інших аркушах:\n" + u"\n".join(
            u"%s — аркуш %s" % (v.Name, n) for v, n in elsewhere[:30])
    forms.alert(text, exitscript=True)

cfg = settings.get("sheet_layout", {})
names = sorted([L.view_name(doc, vp) for vp in viewports] + [v.Name for v in to_add], key=L._natural)
parts = []
if to_add:
    parts.append(u"поставити на аркуш %d нов. вид(ів)" % len(to_add))
if viewports:
    parts.append(u"%s %d вид(ів) аркуша" % (u"разом з" if to_add else u"розкласти", len(viewports)))
message = (u"Аркуш %s «%s»: %s (%s … %s) — рядами впритул, проміжок %s мм, назви на ширину виду%s?") % (
    sheet.SheetNumber, sheet.Name, u" ".join(parts), names[0], names[-1], cfg.get("gap_mm", 5),
    u", номери на аркуші за порядком" if cfg.get("renumber_detail_numbers", True) else u"")
if not selected:
    message += u"\n\nНічого не виділено — беруться всі розрізи аркуша."
if elsewhere:
    message += u"\n\nПропущено (вже на інших аркушах): %d." % len(elsewhere)
if not forms.alert(message, yes=True, no=True):
    script.exit()

with revit.Transaction(u"Sheet Layout"):
    added = L.add_views(doc, sheet, to_add, settings)
    rows, outside = L.arrange(doc, sheet, viewports + added, settings)

output.print_md(u"## Sheet Layout: %s" % sheet.SheetNumber)
output.print_md(u"Поставлено на аркуш: **%d**, розкладено видів: **%d**, рядів: %d." % (
    len(added), len(viewports) + len(added), rows))
if outside:
    output.print_md(u"Не вмістилися в рамку аркуша (стоять нижче): %s" % output.linkify([vp.Id for vp in outside]))
for view, number in elsewhere:
    output.print_md(u"- %s: уже на аркуші %s, пропущено" % (view.Name, number))
