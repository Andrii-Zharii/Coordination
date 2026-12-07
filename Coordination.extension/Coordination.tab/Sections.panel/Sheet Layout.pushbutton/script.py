# -*- coding: utf-8 -*-
"""Sheet Layout: the chosen viewports in rows, tight, title lines as wide as the views."""
from pyrevit import revit, DB, forms, script

from coordination import config
from coordination import sheet_layout as L

doc = revit.doc
sheet = revit.active_view
output = script.get_output()

if not isinstance(sheet, DB.ViewSheet):
    forms.alert(u"Відкрийте аркуш, виділіть на ньому види і натисніть ще раз.", exitscript=True)

settings = config.load()
selected = revit.uidoc.Selection.GetElementIds()
chosen = L.chosen_viewports(doc, sheet, selected)
if not chosen:
    forms.alert(u"На аркуші нема виділених видів і нема розрізів.", exitscript=True)

cfg = settings.get("sheet_layout", {})
names = [doc.GetElement(vp.ViewId).Name for vp in chosen]
what = u"виділені види" if any(int(vp.Id.Value) in set(int(i.Value) for i in selected) for vp in chosen) \
    else u"усі розрізи аркуша (нічого не виділено)"
message = (u"Аркуш %s «%s»: розкласти %s — %d шт. (%s … %s) рядами впритул, проміжок %s мм, "
           u"лінії назв на ширину виду%s?") % (
    sheet.SheetNumber, sheet.Name, what, len(chosen), names[0], names[-1], cfg.get("gap_mm", 5),
    u", номери на аркуші за порядком" if cfg.get("renumber_detail_numbers", True) else u"")
if not forms.alert(message, yes=True, no=True):
    script.exit()

with revit.Transaction(u"Sheet Layout"):
    rows, outside = L.arrange(doc, sheet, chosen, settings)

output.print_md(u"## Sheet Layout: %s" % sheet.SheetNumber)
output.print_md(u"Розкладено видів: **%d**, рядів: %d." % (len(chosen), rows))
if outside:
    output.print_md(u"Не вмістилися в рамку аркуша (стоять нижче): %s" % output.linkify([vp.Id for vp in outside]))
