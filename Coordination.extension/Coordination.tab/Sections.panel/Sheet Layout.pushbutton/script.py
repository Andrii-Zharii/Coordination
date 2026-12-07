# -*- coding: utf-8 -*-
"""Sheet Layout: put the views selected in the Project Browser on the open sheet and / or
lay its selected viewports out in rows, tight, title lines as wide as the views."""
import io
import json
import os

from pyrevit import revit, DB, forms, script
from rpw.ui.forms import FlexForm, Label, TextBox, CheckBox, Separator, Button

from coordination import config
from coordination import sheet_layout as L

doc = revit.doc
sheet = revit.active_view
output = script.get_output()
LAST_PATH = os.path.join(config.USER_DIR, "sheet_layout_last.json")

if not isinstance(sheet, DB.ViewSheet):
    forms.alert(u"Відкрийте аркуш, виділіть види (на аркуші або в Project Browser) і натисніть ще раз.",
                exitscript=True)

settings = config.load()
cfg = settings.get("sheet_layout", {})
selected = list(revit.uidoc.Selection.GetElementIds())
viewports, to_add, elsewhere = L.choose(doc, sheet, selected)
if not viewports and not to_add:
    text = u"Нема що розкладати: виділіть види на аркуші або в Project Browser."
    if elsewhere:
        text += u"\n\nВиділені види вже стоять на інших аркушах:\n" + u"\n".join(
            u"%s — аркуш %s" % (v.Name, n) for v, n in elsewhere[:30])
    forms.alert(text, exitscript=True)


def _last():
    values = {"gap": cfg.get("gap_mm", 5), "row_gap": cfg.get("row_gap_mm", cfg.get("gap_mm", 5)),
              "rows": 0, "fit": True}
    try:
        with io.open(LAST_PATH, "r", encoding="utf-8") as f:
            values.update(json.load(f))
    except Exception:
        pass
    return values


def _number(text, default):
    try:
        return float(unicode(text).replace(u",", u".").strip())
    except Exception:
        return default


names = sorted([L.view_name(doc, vp) for vp in viewports] + [v.Name for v in to_add], key=L._natural)
what = []
if to_add:
    what.append(u"поставити на аркуш: %d" % len(to_add))
if viewports:
    what.append(u"уже на аркуші: %d" % len(viewports))
if not selected:
    what.append(u"нічого не виділено — усі розрізи аркуша")
if elsewhere:
    what.append(u"пропущено (на інших аркушах): %d" % len(elsewhere))
_, width_param = L._width_parameter(doc, sheet, cfg.get("title_block_width_parameter", "L"))

last = _last()
components = [
    Label(u"Аркуш %s: %s … %s (%s)" % (sheet.SheetNumber, names[0], names[-1], u"; ".join(what))),
    Separator(),
    Label(u"Проміжок між видами, мм:"), TextBox("gap", default=str(last["gap"])),
    Label(u"Проміжок між рядами, мм:"), TextBox("row_gap", default=str(last["row_gap"])),
    Label(u"Кількість рядів (0 — скільки вміститься в ширину аркуша):"), TextBox("rows", default=str(int(last["rows"]))),
]
if width_param is not None:
    components.append(CheckBox("fit", u"Підігнати ширину аркуша (%s) під ряди" % cfg.get("title_block_width_parameter", "L"),
                               default=bool(last["fit"])))
components += [Separator(), Button(u"Розкласти")]
form = FlexForm(u"Sheet Layout", components)
if not form.show():
    script.exit()

values = form.values
gap = max(_number(values.get("gap"), last["gap"]), 0)
row_gap = max(_number(values.get("row_gap"), last["row_gap"]), 0)
rows = max(int(_number(values.get("rows"), 0)), 0)
fit = bool(values.get("fit", False)) and rows > 0
try:
    with io.open(LAST_PATH, "w", encoding="utf-8") as f:
        f.write(unicode(json.dumps({"gap": gap, "row_gap": row_gap, "rows": rows,
                                    "fit": bool(values.get("fit", last["fit"]))})))
except Exception:
    pass

with revit.Transaction(u"Sheet Layout"):
    added = L.add_views(doc, sheet, to_add, settings)
    result = L.arrange(doc, sheet, viewports + added, settings, gap=gap / L.MM, row_gap=row_gap / L.MM,
                       rows=rows, fit_width=fit)

output.print_md(u"## Sheet Layout: %s" % sheet.SheetNumber)
output.print_md(u"Поставлено на аркуш: **%d**, розкладено видів: **%d**, рядів: %d (проміжки %g / %g мм)." % (
    len(added), len(viewports) + len(added), result["rows"], gap, row_gap))
if result["width"]:
    old, new = result["width"]
    output.print_md(u"Ширина аркуша (%s): %.0f → %.0f мм." % (cfg.get("title_block_width_parameter", "L"), old, new))
if result["outside"]:
    output.print_md(u"Не вмістилися в рамку аркуша (стоять нижче): %s" % output.linkify([vp.Id for vp in result["outside"]]))
if result["overlaps"]:
    output.print_md(u"Заходять на інші види аркуша — перевірте: %s" % output.linkify([vp.Id for vp in result["overlaps"]]))
for view, number in elsewhere:
    output.print_md(u"- %s: уже на аркуші %s, пропущено" % (view.Name, number))
