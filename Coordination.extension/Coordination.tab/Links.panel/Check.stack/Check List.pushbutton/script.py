# -*- coding: utf-8 -*-
"""Список кубів Copy Check останнього Copy from Link: оберіть куб, він відкриється у 3D-виді CLASH Navigator."""
from pyrevit import revit, forms, script

from coordination import link_copy as L

data = L.load_results()
if not data or not data.get("boxes"):
    forms.alert(u"Немає кубів Copy Check. Спершу запустіть «Copy from Link».", exitscript=True)
doc = revit.doc
labels = [L.box_label(b) + (u"" if L.box_exists(doc, b) else u"  [переглянуто: куб видалено]")
          for b in data["boxes"]]
current = data.get("current", -1)
if 0 <= current < len(labels):
    labels[current] = u"► " + labels[current]
choice = forms.SelectFromList.show(labels, multiselect=False, width=1100, button_name=u"Показати",
                                   title=u"Copy Check: %s (%s)" % (data.get("view", u""), data.get("created", u"")))
if choice is None:
    script.exit()
try:
    header, text = L.navigate(revit.uidoc, index=labels.index(choice))
except ValueError as error:
    forms.alert(unicode(error), exitscript=True)
forms.show_balloon(header, text)
