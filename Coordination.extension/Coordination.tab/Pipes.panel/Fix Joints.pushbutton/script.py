# -*- coding: utf-8 -*-
"""Re-join detached sprinkler heads and pipe ends a few mm out of line, inside a zone:
the extents of the selection, the section box of a 3D view, or a rectangle drawn on a plan."""
from pyrevit import revit, DB, UI, forms, script

from coordination import config
from coordination.pipes import joints as J

doc = revit.doc
uidoc = revit.uidoc
view = doc.ActiveView
output = script.get_output()

selected = [doc.GetElement(i) for i in uidoc.Selection.GetElementIds()]
zone = None
if selected:
    zone = J.zone_of_elements(selected)
    source = u"габарит виділення (%d ел.)" % len(selected)
elif isinstance(view, DB.View3D) and view.IsSectionBoxActive:
    zone = J.zone_of_section_box(view)
    source = u"section box виду «%s»" % view.Name
elif isinstance(view, DB.ViewPlan) and view.GenLevel is not None:
    try:
        box = uidoc.Selection.PickBox(UI.Selection.PickBoxStyle.Enclosing, u"Fix Joints: покажіть рамкою зону")
    except Exception:
        script.exit()
    bottom, top = J.plan_heights(doc, view)
    zone = J.Zone(DB.XYZ(min(box.Min.X, box.Max.X), min(box.Min.Y, box.Max.Y), bottom),
                  DB.XYZ(max(box.Min.X, box.Max.X), max(box.Min.Y, box.Max.Y), top))
    source = u"рамка на плані «%s»" % view.Name
if zone is None:
    forms.alert(u"Покажіть зону: на плані — рамкою після натискання, у 3D-виді — section box, "
                u"або виділіть елементи і натисніть ще раз.", exitscript=True)

settings = config.load()
checker = J.clash_checker(doc)
fixes, notes = J.plan(doc, zone, settings, checker)
if not fixes:
    forms.alert(u"Зона: %s.\nНема чого з'єднувати.%s" % (
        source, (u"\n\n" + u"\n".join(notes[:15])) if notes else u""), exitscript=True)

message = u"Зона: %s.\nЗ'єднати %d місць?\n\n%s" % (source, len(fixes), u"\n".join(f.describe() for f in fixes[:12]))
if len(fixes) > 12:
    message += u"\n… ще %d" % (len(fixes) - 12)
if notes:
    message += u"\n\nНе чіпаю (%d):\n%s" % (len(notes), u"\n".join(notes[:8]))
if checker is None:
    message += u"\n\nКлеші нових елементів не перевіряються: немає налаштувань «Clash у зоні»."
if not forms.alert(message, yes=True, no=True):
    script.exit()

new_ids, failed, done = [], [], []
with revit.Transaction(u"Fix Joints"):
    for fix in fixes:
        sub = DB.SubTransaction(doc)
        sub.Start()
        try:
            made = fix.apply(doc)
            bad = J.loose(doc, made)
            if bad:
                raise ValueError(u"лишилися вільні з'єднання: %s" % u", ".join(str(i) for i in bad))
            sub.Commit()
            new_ids += made
            done.append(fix.describe())
        except Exception as error:
            if sub.GetStatus() == DB.TransactionStatus.Started:
                sub.RollBack()
            failed.append(u"%s — %s" % (fix.describe(), error))

output.print_md(u"## Fix Joints: %s" % source)
output.print_md(u"З'єднано: **%d** з %d." % (len(done), len(fixes)))
for text in done:
    output.print_md(u"- %s" % text)
for text in failed:
    output.print_md(u"- **Не вдалося:** %s" % text)
if notes:
    output.print_md(u"**Не чіпав, перевірте вручну (%d):**" % len(notes))
    for text in notes:
        output.print_md(u"- %s" % text)
if new_ids:
    revit.get_selection().set_to([DB.ElementId(i) for i in new_ids if doc.GetElement(DB.ElementId(i)) is not None])
