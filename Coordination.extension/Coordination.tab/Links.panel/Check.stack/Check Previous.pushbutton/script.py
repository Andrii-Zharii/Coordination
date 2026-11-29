# -*- coding: utf-8 -*-
"""Попередній куб Copy Check останнього Copy from Link у 3D-виді CLASH Navigator."""
from pyrevit import revit, forms

from coordination import link_copy as L

try:
    header, text = L.navigate(revit.uidoc, step=-1)
except ValueError as error:
    forms.alert(unicode(error), exitscript=True)
forms.show_balloon(header, text)
