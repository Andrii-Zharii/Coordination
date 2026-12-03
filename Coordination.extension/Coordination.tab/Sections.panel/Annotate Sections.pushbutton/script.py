# -*- coding: utf-8 -*-
"""Annotate section views: dimensions, crosses / outlines and tags of what the section cuts.
Select section views in the Project Browser (or open one) and click."""
from pyrevit import revit, DB, forms, script

from coordination import config
from coordination.sections import annotate

doc = revit.doc
uidoc = revit.uidoc
output = script.get_output()

views = []
for element_id in uidoc.Selection.GetElementIds():
    element = doc.GetElement(element_id)
    if isinstance(element, DB.ViewSection) and not element.IsTemplate:
        views.append(element)
if not views and isinstance(revit.active_view, DB.ViewSection):
    views = [revit.active_view]
if not views:
    forms.alert("Select section views in the Project Browser, or open a section, and click again.",
                exitscript=True)

settings = config.load()
levels = sorted(DB.FilteredElementCollector(doc).OfClass(DB.Level), key=lambda l: l.ProjectElevation)


def level_of(view):
    """The level the section stands on: the highest level not above its bottom + 1 m."""
    frame = annotate.Frame(view)
    best = levels[0]
    for level in levels:
        if level.ProjectElevation <= frame.z_bottom + 3.3:
            best = level
    return best


rows = []
skipped = []
del annotate.DROPPED[:]
# one undo step; every section (and every dimension inside it) commits on its own, so a dimension
# Revit refuses ("references are or have become invalid") no longer undoes the other sections
group = DB.TransactionGroup(doc, "Annotate Sections")
group.Start()
for view in views:
    one = DB.TransactionGroup(doc, view.Name)
    one.Start()
    try:
        result = annotate.annotate(doc, view, level_of(view), settings)
        one.Assimilate()
    except Exception as error:
        one.RollBack()
        skipped.append(u"%s: %s" % (view.Name, error))
        continue
    rows.append([output.linkify(view.Id, view.Name), "1:%d" % view.Scale,
                 annotate.dimension_type_name(settings["sections"]["annotation"], view.Scale),
                 str(len(result["cuts"])), str(len(result["dimensions"])), str(len(result["tags"])),
                 str(result["helpers"])])
group.Assimilate()
output.print_md("# Annotate Sections")
output.print_table(table_data=rows, columns=["Section", "Scale", "Dimension type", "Cut objects", "Dimensions",
                                             "Tags", "Helper lines"])
for text in skipped:
    output.print_md(u"- **Не анотовано** %s" % text)
if annotate.DROPPED:
    views_dropped = sorted(set(name for name, _ in annotate.DROPPED))
    output.print_md(u"Revit не прийняв у розмірах %d посилань (їх пропущено, решта розміру стоїть): %s" % (
        len(annotate.DROPPED), u", ".join(views_dropped)))
output.print_md("*Placing the dimensions and tags neatly is not done yet: move them by hand for now.*")
