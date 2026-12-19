# -*- coding: utf-8 -*-
"""Join Open Ends: connects close open ends after the user confirms the list. The logic is in coordination.pipes.join_ends."""
__persistentengine__ = True   # the floating list runs Revit actions after the script ends

from coordination.pipes import join_ends

join_ends.main()
