# -*- coding: utf-8 -*-
"""Corridor Data: collects the data of a corridor for Claude (the model is not changed).
The logic is in coordination.zone (exchange.py, layout_*.py)."""
__persistentengine__ = True   # the floating list runs Revit actions after the script ends

from coordination.zone import layout_window

layout_window.main()
