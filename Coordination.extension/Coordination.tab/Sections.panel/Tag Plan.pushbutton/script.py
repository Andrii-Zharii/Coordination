# -*- coding: utf-8 -*-
"""Tag Plan: one size tag with a leader per straight run of pipes, ducts and cable trays on the open plan."""
from pyrevit import revit, DB, forms, script

from coordination import config
from coordination import plan_tags as P

doc = revit.doc
view = revit.active_view
output = script.get_output()

if not isinstance(view, DB.ViewPlan) or view.IsTemplate:
    forms.alert(u"Відкрийте план і натисніть ще раз.", exitscript=True)

settings = config.load()
chosen, obstacles, info = P.plan(doc, view, settings)
if not chosen:
    forms.alert(u"Нема що маркувати: ділянок з марками вже %d, коротших за %d мм — %d." % (
        info["already"], settings.get("plan_tags", {}).get("min_run_mm", 1000), info["short"]), exitscript=True)

counts = {}
for seg, _ in chosen:
    counts[seg.cat] = counts.get(seg.cat, 0) + 1
message = (u"План «%s» (1:%d): поставити %d марок?\n\n%s\n\nПропущено: з маркою вже %d; коротші за %d мм %d; "
           u"та сама система й розмір, що й марка поруч, %d.") % (
    view.Name, view.Scale, len(chosen), u"\n".join(u"%s: %d" % kv for kv in sorted(counts.items())),
    info["already"], settings.get("plan_tags", {}).get("min_run_mm", 3000), info["short"], info.get("repeated", 0))
if not forms.alert(message, yes=True, no=True):
    script.exit()

with revit.Transaction(u"Tag Plan"):
    tags, problems = P.place(doc, view, chosen, obstacles, settings)

clean = len([1 for _, score in tags if score < 10])
output.print_md(u"## Tag Plan: %s" % view.Name)
output.print_md(u"Поставлено марок: **%d** (%s). Без накладань: %d, з накладаннями — перевірте: %d." % (
    len(tags), u", ".join(u"%s %d" % kv for kv in sorted(counts.items())), clean, len(tags) - clean))
crowded = [t for t, score in tags if score >= 10]
if crowded:
    output.print_md(u"Марки, які не вдалося поставити зовсім вільно: %s" % output.linkify([t.Id for t in crowded[:200]]))
for text in problems[:20]:
    output.print_md(u"- %s" % text)
