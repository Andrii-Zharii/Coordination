# -*- coding: utf-8 -*-
"""Check Zone Rules: zoning of a place (corridor / rooms off it / other), mains and branches, corridor rules Z1-Z6.
Read-only; the logic is in coordination.zone."""
__persistentengine__ = True   # the floating list runs Revit actions after the script ends

from coordination.zone import window

window.main()
