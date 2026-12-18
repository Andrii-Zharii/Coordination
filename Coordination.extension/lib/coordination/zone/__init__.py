# -*- coding: utf-8 -*-
"""Check Zone Rules (Zone panel): zoning of a place (corridor / room off the corridor / other), mains and branches,
and the corridor rules of docs/rules.md (Z1-Z6). Read-only: the model is not changed.

geometry - plain 2D / 3D math on tuples, no Revit (can be tested outside Revit)
zoning   - zones from the rooms (or ceilings, or scope boxes) of the architectural link, their kind, user overrides
runs     - MEP segments of the zone, straight runs, mains of the corridor and the branches that leave them
checks   - the rules Z1-Z6
report   - the whole check (build), its files in cases/<model>/zone-check, the texts of the rows
window   - the windows of the button
"""
