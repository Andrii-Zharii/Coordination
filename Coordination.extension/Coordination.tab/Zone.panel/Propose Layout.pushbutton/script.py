# -*- coding: utf-8 -*-
"""Propose Layout: a proposal of the cross section of a corridor (the model is not changed).
The logic is in coordination.zone (layout_*.py)."""
__persistentengine__ = True   # the floating list runs Revit actions after the script ends

from coordination.zone import layout_window

layout_window.main()
