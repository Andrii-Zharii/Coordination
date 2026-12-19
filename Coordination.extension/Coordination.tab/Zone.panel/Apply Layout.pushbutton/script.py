# -*- coding: utf-8 -*-
"""Apply Layout: builds a checked proposal for a corridor in the model (list of changes, trial run, apply; one Undo).
The logic is in coordination.zone (build_plan.py, build_model.py, build_window.py)."""
__persistentengine__ = True   # the floating list runs Revit actions after the script ends

from coordination.zone import build_window

build_window.main()
