# -*- coding: utf-8 -*-
"""Copy from Link: re-copy a workset's elements of one floor from a link.

THE FLOOR (e.g. B1) is found from the slabs of a chosen link (structure):
  - floor slabs = floors / foundation slabs whose top is near the plan's level
    (from slab_top_below_level_mm under it to slab_top_above_level_mm over it);
  - bottom of the floor = bottom of those slabs right under the element
    (any thickness: 200, 500, 1000 mm);
  - ceiling = bottom of the slabs of the next level right over the element
    (that slab belongs to the floor above); the next level is the first one up
    whose slabs are in the structure link - a stray level with no slabs is skipped;
  - where there is no slab, the level itself is the limit ("no slab" box).
Optionally only inside the plan's crop box.

OR THE SECTION BOX of a 3D view (SectionBoxZone): its area in plan and its height are the
limits instead of the slabs, possibly several floors; no structure link is needed.

WHAT IS DONE (one undo step):
  1. Host elements of the workset (PL) that go into the floor are deleted.
  2. Link elements that go into the floor are copied onto that workset.
  3. Risers - vertical pipes going below the floor's bottom AND above its
     ceiling - are not deleted and not copied. A link riser with no host
     riser near it is a new riser: it is copied.
  4. "Disconnect from the network" errors are resolved; free ends that meet a
     kept host riser are connected again.
  5. Questionable places get a "Copy Check" box (Generic Model family, loaded
     by the user) on workset Clash, Mark COPY-001..., reason in Comments:
     crosses the floor limit on one side, not connected, riser moved, riser
     missing in the link, new riser inserted, duplicate, no slab.
     A box is small: at most SPOT each way from the problem spot (where the
     element crosses the limit), merged with its neighbours only up to MAX_BOX.
     Old boxes of this floor (and area) are deleted first.
     View cameras and elements bigger than MAX_ELEMENT are ignored.
  6. The boxes are saved for the navigator (Previous / List / Next).

Not touched: annotations and other view-specific elements, links, imports,
rooms/areas, levels/grids. Settings: section "copy_from_link".
"""
import io
import json
import math
import os
import datetime

import clr
from pyrevit.api import DB
from System.Collections.Generic import List

from coordination import config as settings_file

MM = 1 / 304.8
VERTICAL = math.sin(math.radians(85))   # |dz| / length above this = vertical
TOL = 10 * MM                           # beyond a limit by more = crosses it
INSIDE = 10 * MM                        # an element must go this deep into the floor
MOVED = 5 * MM                          # host vs link riser: plan shift reported
MATCH = 1000 * MM                       # search radius to pair host and link risers
JOIN = 2 * MM                           # free ends this close are connected again
DUP_AXIS = 10 * MM                      # duplicates: axes closer than this
CLUSTER = 300 * MM                      # boxes of one reason closer than this are merged...
MAX_BOX = 2000 * MM                     # ...while the merged box stays within this size
SPOT = 500 * MM                         # a box spans at most this each way from the spot
MAX_ELEMENT = 200000 * MM               # bigger elements (view cameras, broken families) are ignored
MIN_STOREY = 1000 * MM                  # a level above must be at least this much higher
CEILING_LEVELS = 4                      # how many levels above are tried for the ceiling slabs
CEILING_SHARE = 0.25                    # their slabs must cover this share of the floor slabs
FAR = 1.0e5                             # feet: no crop box = no limit in plan

DEFAULTS = {
    "slab_top_below_level_mm": 500,
    "slab_top_above_level_mm": 300,
    "box_family": u"Copy Check",
    "box_workset": u"Clash",
    "box_mark": u"COPY",
    "box_margin_mm": 200,
}

REASONS = {
    "edge": u"виходить за межу поверху з одного боку",
    "unconnected": u"не з'єдналось",
    "riser_moved": u"стояк зсунутий",
    "riser_missing": u"стояка немає в лінку",
    "riser_new": u"новий стояк вставлено",
    "duplicate": u"дублікат",
    "no_slab": u"немає плити",
}

RESULTS_FILE = os.path.join(settings_file.USER_DIR, "copy_check.json")

SKIP_CATEGORIES = set(int(c) for c in (
    DB.BuiltInCategory.OST_PipeInsulations, DB.BuiltInCategory.OST_DuctInsulations,
    DB.BuiltInCategory.OST_DuctLinings, DB.BuiltInCategory.OST_Cameras))
CURVE_CATEGORIES = set(int(c) for c in (
    DB.BuiltInCategory.OST_PipeCurves, DB.BuiltInCategory.OST_DuctCurves,
    DB.BuiltInCategory.OST_Conduit, DB.BuiltInCategory.OST_CableTray))


def idv(element_id):
    """Plain Python int of an ElementId (Revit 2024+ .Value is a .NET Int64 that json cannot write)."""
    value = getattr(element_id, "Value", None)
    return int(element_id.IntegerValue if value is None else value)


def settings():
    cfg = dict(DEFAULTS)
    cfg.update(settings_file.load().get("copy_from_link", {}))
    return cfg


# --- elements ----------------------------------------------------------------------

def _is_model_element(e):
    if e is None or isinstance(e, DB.ElementType):
        return False
    if isinstance(e, (DB.RevitLinkInstance, DB.ImportInstance, DB.SpatialElement,
                      DB.Level, DB.Grid, DB.View, DB.MEPSystem, DB.BasePoint, DB.InternalOrigin)):
        return False                    # base points / internal origin cannot be copied
    if e.OwnerViewId != DB.ElementId.InvalidElementId:
        return False                    # annotation / view-specific
    cat = e.Category
    if cat is None or cat.CategoryType != DB.CategoryType.Model:
        return False
    if idv(cat.Id) in SKIP_CATEGORIES:
        return False                    # insulation goes with its host
    if isinstance(e, DB.FamilyInstance) and e.SuperComponent is not None:
        return False                    # nested part: goes with its parent
    bb = e.get_BoundingBox(None)
    if bb is None:
        return False
    size = bb.Max - bb.Min
    return max(size.X, size.Y, size.Z) <= MAX_ELEMENT


def host_box(e, tr=None):
    """(min, max) of the element's bounding box in host coordinates."""
    bb = e.get_BoundingBox(None)
    if bb is None:
        return None
    if tr is None:
        return bb.Min, bb.Max
    pts = [tr.OfPoint(DB.XYZ(x, y, z)) for x in (bb.Min.X, bb.Max.X)
           for y in (bb.Min.Y, bb.Max.Y) for z in (bb.Min.Z, bb.Max.Z)]
    return (DB.XYZ(min(p.X for p in pts), min(p.Y for p in pts), min(p.Z for p in pts)),
            DB.XYZ(max(p.X for p in pts), max(p.Y for p in pts), max(p.Z for p in pts)))


def _candidates(doc, lo, hi, tr=None):
    """Model elements of `doc` whose box touches the host-coordinate box lo..hi."""
    corners = [DB.XYZ(x, y, z) for x in (lo.X, hi.X) for y in (lo.Y, hi.Y) for z in (lo.Z, hi.Z)]
    if tr is not None:
        inv = tr.Inverse
        corners = [inv.OfPoint(p) for p in corners]
    outline = DB.Outline(
        DB.XYZ(min(p.X for p in corners), min(p.Y for p in corners), min(p.Z for p in corners)),
        DB.XYZ(max(p.X for p in corners), max(p.Y for p in corners), max(p.Z for p in corners)))
    return [e for e in (DB.FilteredElementCollector(doc)
                        .WherePasses(DB.BoundingBoxIntersectsFilter(outline))
                        .WhereElementIsNotElementType())
            if _is_model_element(e)]


def _conns(e):
    try:
        if isinstance(e, DB.MEPCurve):
            return list(e.ConnectorManager.Connectors)
        mm = getattr(e, "MEPModel", None)
        if mm is not None and mm.ConnectorManager is not None:
            return list(mm.ConnectorManager.Connectors)
    except Exception:
        pass
    return []


def _physical(c):
    try:
        return c.ConnectorType != DB.ConnectorType.Logical
    except Exception:
        return False


def _vertical(e):
    if not isinstance(e, DB.MEPCurve):
        return False
    loc = e.Location
    if not isinstance(loc, DB.LocationCurve) or not isinstance(loc.Curve, DB.Line):
        return False
    a, b = loc.Curve.GetEndPoint(0), loc.Curve.GetEndPoint(1)
    length = a.DistanceTo(b)
    return length > 1e-6 and abs(b.Z - a.Z) / length >= VERTICAL


def _size_mm(e):
    for bip in (DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM, DB.BuiltInParameter.RBS_CURVE_DIAMETER_PARAM,
                DB.BuiltInParameter.RBS_CONDUIT_DIAMETER_PARAM, DB.BuiltInParameter.RBS_CURVE_WIDTH_PARAM):
        p = e.get_Parameter(bip)
        if p is not None and p.HasValue and p.AsDouble() > 0:
            return int(round(p.AsDouble() / MM))
    return 0


def system_name(e):
    for bip in (DB.BuiltInParameter.RBS_SYSTEM_NAME_PARAM, DB.BuiltInParameter.RBS_PIPING_SYSTEM_TYPE_PARAM,
                DB.BuiltInParameter.RBS_DUCT_SYSTEM_TYPE_PARAM):
        p = e.get_Parameter(bip)
        if p is not None and p.HasValue:
            t = p.AsString() or p.AsValueString()
            if t:
                return t
    return e.Category.Name if e.Category is not None else u""


# --- slabs and the floor ---------------------------------------------------------------

class Slab(object):
    """A floor / foundation slab of the structure link, in host coordinates."""

    def __init__(self, e, tr):
        self.e = e
        self.tr = tr
        self.inv = tr.Inverse
        self.lo, self.hi = host_box(e, tr)
        self.faces = []
        if isinstance(e, DB.HostObject):
            try:
                for ref in DB.HostObjectUtils.GetBottomFaces(e):
                    f = e.GetGeometryObjectFromReference(ref)
                    if isinstance(f, DB.Face):
                        self.faces.append(f)
            except Exception:
                self.faces = []

    @property
    def thickness_mm(self):
        return (self.hi.Z - self.lo.Z) / MM

    def bottom_at(self, x, y):
        """Z of the slab's bottom right at (x, y), or None when the slab is not there."""
        if not (self.lo.X <= x <= self.hi.X and self.lo.Y <= y <= self.hi.Y):
            return None
        if not self.faces:
            return self.lo.Z
        a = self.inv.OfPoint(DB.XYZ(x, y, self.hi.Z + 1.0))
        b = self.inv.OfPoint(DB.XYZ(x, y, self.lo.Z - 1.0))
        try:
            line = DB.Line.CreateBound(a, b)
        except Exception:
            return None
        zs = []
        for f in self.faces:
            arr = clr.Reference[DB.IntersectionResultArray]()
            try:
                res = f.Intersect(line, arr)
            except Exception:
                continue
            if res == DB.SetComparisonResult.Overlap and arr.Value is not None:
                for ir in arr.Value:
                    zs.append(self.tr.OfPoint(ir.XYZPoint).Z)
        return min(zs) if zs else None


def collect_slabs(link, z_lo, z_hi):
    """Slabs of `link` whose top is between z_lo and z_hi (host coordinates)."""
    if link is None:
        return []
    ld = link.GetLinkDocument()
    tr = link.GetTotalTransform()
    out = []
    for bic in (DB.BuiltInCategory.OST_Floors, DB.BuiltInCategory.OST_StructuralFoundation):
        for e in DB.FilteredElementCollector(ld).OfCategory(bic).WhereElementIsNotElementType():
            box = host_box(e, tr)
            if box is None or not (z_lo <= box[1].Z <= z_hi):
                continue
            out.append(Slab(e, tr))
    return out


def _plan_area(slabs):
    return sum((s.hi.X - s.lo.X) * (s.hi.Y - s.lo.Y) for s in slabs)


class Floor(object):
    """Limits of the floor of `level`, found from the slabs of `slab_link`.

    The ceiling is the next level up whose slabs really are in the structure link
    (covering at least CEILING_SHARE of this floor's slabs). A level with no slabs
    of its own, e.g. a stray level between two floors, is skipped (`skipped`)."""

    def __init__(self, doc, level, slab_link, cfg, xy=None):
        self.level = level
        self.z0 = level.ProjectElevation
        self.below = cfg["slab_top_below_level_mm"] * MM
        self.above = cfg["slab_top_above_level_mm"] * MM
        self.own = collect_slabs(slab_link, self.z0 - self.below, self.z0 + self.above)
        self.up_level, self.z1, self.up, self.skipped = self._ceiling(doc, slab_link)
        self.xy = xy
        self._cache = {}

    def _ceiling(self, doc, slab_link):
        above = sorted([l for l in DB.FilteredElementCollector(doc).OfClass(DB.Level)
                        if l.ProjectElevation > self.z0 + MIN_STOREY], key=lambda l: l.ProjectElevation)
        if not above:
            return None, self.z0 + 4000 * MM, [], []
        if slab_link is None:
            return above[0], above[0].ProjectElevation, [], []
        need = CEILING_SHARE * _plan_area(self.own)
        skipped = []
        for lvl in above[:CEILING_LEVELS]:
            z = lvl.ProjectElevation
            slabs = collect_slabs(slab_link, z - self.below, z + self.above)
            if slabs and _plan_area(slabs) >= need:
                return lvl, z, slabs, skipped
            skipped.append(lvl)
        z = above[0].ProjectElevation
        return above[0], z, collect_slabs(slab_link, z - self.below, z + self.above), []

    def limits(self, x, y):
        """(bottom, ceiling, no slab below, no slab above) at (x, y)."""
        key = (round(x, 2), round(y, 2))
        if key in self._cache:
            return self._cache[key]
        bottoms = [z for z in (s.bottom_at(x, y) for s in self.own) if z is not None]
        ceilings = [z for z in (s.bottom_at(x, y) for s in self.up) if z is not None]
        res = (min(bottoms) if bottoms else self.z0, min(ceilings) if ceilings else self.z1,
               not bottoms, not ceilings)
        self._cache[key] = res
        return res

    def search_box(self):
        """Host box that holds everything that can belong to the floor."""
        zlo = min([s.lo.Z for s in self.own] + [self.z0]) - TOL
        zhi = self.z1 + self.above
        x0, y0, x1, y1 = self.xy if self.xy else (-FAR, -FAR, FAR, FAR)
        return DB.XYZ(x0, y0, zlo), DB.XYZ(x1, y1, zhi)

    def in_plan(self, x, y):
        """Is the plan point (host coordinates) inside the zone's area (the crop box, if any)?"""
        return not self.xy or (self.xy[0] <= x <= self.xy[2] and self.xy[1] <= y <= self.xy[3])

    def contains(self, point):
        """Is the host point inside the zone (for old Copy Check boxes)?"""
        lo, hi = self.search_box()
        return (lo.X <= point.X <= hi.X and lo.Y <= point.Y <= hi.Y and lo.Z <= point.Z <= hi.Z
                and self.in_plan(point.X, point.Y))

    def classify(self, e, tr=None):
        """None (not on this floor) or dict: kind ('in', 'edge', 'riser'), box, no_slab."""
        box = host_box(e, tr)
        if box is None:
            return None
        lo, hi = box
        x, y = (lo.X + hi.X) / 2.0, (lo.Y + hi.Y) / 2.0
        if not self.in_plan(x, y):
            return None
        bottom, ceiling, no_below, no_above = self.limits(x, y)
        overlap = min(hi.Z, ceiling) - max(lo.Z, bottom)
        mid = (lo.Z + hi.Z) / 2.0
        if not (overlap > INSIDE or (hi.Z - lo.Z < 2 * INSIDE and bottom <= mid <= ceiling)):
            return None
        out_below = lo.Z < bottom - TOL
        out_above = hi.Z > ceiling + TOL
        if out_below and out_above and _vertical(e):
            kind = "riser"
        elif out_below or out_above:
            kind = "edge"
        else:
            kind = "in"
        slab_below = no_below and lo.Z < self.z0 + INSIDE
        slab_above = no_above and hi.Z > self.z1 - self.below
        return {"kind": kind, "box": box, "no_slab": slab_below or slab_above,
                "edge_spot": _spot_on(e, tr, box, bottom if out_below else ceiling),
                "slab_spot": _spot_on(e, tr, box, lo.Z if slab_below else hi.Z)}


class SectionBoxZone(Floor):
    """The zone is the section box of a 3D view: its area in plan (also when turned) and its height.
    The box's bottom and top are the limits instead of the slabs, so it can span several floors.
    An element belongs to it when the centre of its extents is inside the box in plan and it goes
    INSIDE deep into the height; crossing the bottom / top = 'edge' (Copy Check cube), through both
    and vertical = riser (kept, as on a floor)."""

    def __init__(self, doc, view):
        if not isinstance(view, DB.View3D) or not view.IsSectionBoxActive:
            raise ValueError(u"Section box цього 3D-виду вимкнено.")
        sb = view.GetSectionBox()
        self.transform = sb.Transform          # Revit turns a section box about the vertical only
        self.inverse = sb.Transform.Inverse
        self.box_min, self.box_max = sb.Min, sb.Max
        corners = [sb.Transform.OfPoint(DB.XYZ(x, y, z)) for x in (sb.Min.X, sb.Max.X)
                   for y in (sb.Min.Y, sb.Max.Y) for z in (sb.Min.Z, sb.Max.Z)]
        self.lo = DB.XYZ(min(p.X for p in corners), min(p.Y for p in corners), min(p.Z for p in corners))
        self.hi = DB.XYZ(max(p.X for p in corners), max(p.Y for p in corners), max(p.Z for p in corners))
        self.z0, self.z1 = self.lo.Z, self.hi.Z
        self.xy = (self.lo.X, self.lo.Y, self.hi.X, self.hi.Y)
        self.below = self.above = 0.0
        self.own, self.up, self.skipped = [], [], []
        levels = list(DB.FilteredElementCollector(doc).OfClass(DB.Level))
        self.level = _level_below(levels, self.z0) if levels else None
        self.up_level = None
        self.levels_inside = sorted([l for l in levels if self.z0 <= l.ProjectElevation <= self.z1],
                                    key=lambda l: l.ProjectElevation)
        self._cache = {}

    def limits(self, x, y):
        return self.z0, self.z1, False, False

    def search_box(self):
        return self.lo, self.hi

    def in_plan(self, x, y):
        p = self.inverse.OfPoint(DB.XYZ(x, y, 0.0))   # turned about the vertical: Z does not matter
        return (self.box_min.X <= p.X <= self.box_max.X and self.box_min.Y <= p.Y <= self.box_max.Y)


def _spot_on(e, tr, box, z):
    """Point of the element at height z: where its axis meets z, or its middle at z."""
    lo, hi = box
    loc = e.Location
    if isinstance(loc, DB.LocationCurve):
        try:
            a, b = loc.Curve.GetEndPoint(0), loc.Curve.GetEndPoint(1)
            if tr is not None:
                a, b = tr.OfPoint(a), tr.OfPoint(b)
            if abs(b.Z - a.Z) > 1e-6:
                t = max(0.0, min(1.0, (z - a.Z) / (b.Z - a.Z)))
                return a + (b - a) * t
            m = (a + b) * 0.5
            return DB.XYZ(m.X, m.Y, min(max(z, lo.Z), hi.Z))
        except Exception:
            pass
    return DB.XYZ((lo.X + hi.X) / 2.0, (lo.Y + hi.Y) / 2.0, min(max(z, lo.Z), hi.Z))


def spot_box(lo, hi, spot=None):
    """The part of lo..hi within SPOT of the spot (default: the middle) - a small box at the problem."""
    if spot is None:
        spot = (lo + hi) * 0.5
    return (DB.XYZ(max(lo.X, spot.X - SPOT), max(lo.Y, spot.Y - SPOT), max(lo.Z, spot.Z - SPOT)),
            DB.XYZ(min(hi.X, spot.X + SPOT), min(hi.Y, spot.Y + SPOT), min(hi.Z, spot.Z + SPOT)))


# --- risers ------------------------------------------------------------------------------

class Riser(object):
    def __init__(self, e, box):
        self.id = e.Id
        self.x = (box[0].X + box[1].X) / 2.0
        self.y = (box[0].Y + box[1].Y) / 2.0
        self.zmin, self.zmax = box[0].Z, box[1].Z
        self.box = box
        self.size = _size_mm(e)
        self.system = system_name(e)

    def text(self):
        return (u"%s ø%d" % (self.system, self.size)) if self.size else self.system


def compare_risers(host_risers, link_risers):
    """[(kind, host riser or None, link riser or None, shift mm)];
    kind: 'same', 'moved', 'only_host', 'only_link'."""
    out = []
    used = set()
    for h in host_risers:
        best, dist = None, None
        for k, l in enumerate(link_risers):
            if k in used or l.zmax < h.zmin or l.zmin > h.zmax:
                continue
            d = math.hypot(l.x - h.x, l.y - h.y)
            if d < MATCH and (dist is None or d < dist):
                best, dist = k, d
        if best is None:
            out.append(("only_host", h, None, None))
            continue
        used.add(best)
        out.append(("moved" if dist > MOVED else "same", h, link_risers[best], dist / MM))
    for k, l in enumerate(link_risers):
        if k not in used:
            out.append(("only_link", None, l, None))
    return out


# --- plan -------------------------------------------------------------------------------

def plan(doc, floor, workset, link):
    """What will be done. Returns a dict (see keys below)."""
    lo, hi = floor.search_box()
    tr = link.GetTotalTransform()
    ld = link.GetLinkDocument()

    delete, borrowed, host_risers = [], [], []
    for e in _candidates(doc, lo, hi):
        if e.WorksetId != workset.Id:
            continue
        c = floor.classify(e)
        if c is None:
            continue
        if c["kind"] == "riser":
            host_risers.append(Riser(e, c["box"]))
            continue
        try:
            other = DB.WorksharingUtils.GetCheckoutStatus(doc, e.Id) == DB.CheckoutStatus.OwnedByOtherUser
        except Exception:
            other = False
        (borrowed if other else delete).append(e.Id)

    copy, link_risers, edge, no_slab = [], [], [], []
    for e in _candidates(ld, lo, hi, tr):
        c = floor.classify(e, tr)
        if c is None:
            continue
        if c["kind"] == "riser":
            link_risers.append(Riser(e, c["box"]))
            continue
        copy.append(e.Id)
        if c["kind"] == "edge":
            edge.append((e.Id, spot_box(c["box"][0], c["box"][1], c["edge_spot"]), system_name(e)))
        if c["no_slab"]:
            no_slab.append((e.Id, spot_box(c["box"][0], c["box"][1], c["slab_spot"]), system_name(e)))

    compare = compare_risers(host_risers, link_risers)
    new_risers = [l for kind, h, l, d in compare if kind == "only_link"]
    copy += [r.id for r in new_risers]

    # Insulation / lining of the copied link elements goes with them.
    copied = set(idv(i) for i in copy)
    for i in list(copy):
        for getter in (DB.InsulationLiningBase.GetInsulationIds, DB.InsulationLiningBase.GetLiningIds):
            try:
                for iid in getter(ld, i):
                    if idv(iid) not in copied:
                        copied.add(idv(iid))
                        copy.append(iid)
            except Exception:
                pass

    # Link connections that leave the copied set: these ends must be connected again.
    open_ends = []
    for i in copy:
        e = ld.GetElement(i)
        for c in _conns(e):
            if not _physical(c):
                continue
            try:
                if not c.IsConnected:
                    continue
                refs = list(c.AllRefs)
            except Exception:
                continue
            for r in refs:
                o = r.Owner
                if o is None or o.Id == e.Id or isinstance(o, DB.MEPSystem) or not _physical(r):
                    continue
                if idv(o.Id) not in copied:
                    open_ends.append((tr.OfPoint(c.Origin), system_name(e)))
                    break

    return {
        "delete": delete, "borrowed": borrowed, "copy": copy,
        "host_risers": host_risers, "link_risers": link_risers, "compare": compare,
        "new_risers": new_risers, "edge": edge, "no_slab": no_slab, "open_ends": open_ends,
        "transform": tr,
    }


# --- transactions ------------------------------------------------------------------------

class _UseHostTypes(DB.IDuplicateTypeNamesHandler):
    def OnDuplicateTypeNamesFound(self, args):
        return DB.DuplicateTypeAction.UseDestinationTypes


class _Failures(DB.IFailuresPreprocessor):
    """Warnings are dismissed; errors Revit can resolve itself (e.g. 'disconnect
    the family from the network') are resolved; others roll back."""

    def __init__(self):
        self.errors = []
        self.resolved = 0

    def PreprocessFailures(self, fa):
        bad = False
        resolved = False
        for f in fa.GetFailureMessages():
            if f.GetSeverity() == DB.FailureSeverity.Warning:
                fa.DeleteWarning(f)
            elif f.HasResolutions():
                fa.ResolveFailure(f)
                self.resolved += 1
                resolved = True
            else:
                self.errors.append(f.GetDescriptionText())
                bad = True
        if bad:
            return DB.FailureProcessingResult.ProceedWithRollBack
        if resolved:
            return DB.FailureProcessingResult.ProceedWithCommit
        return DB.FailureProcessingResult.Continue


def _commit(t):
    fp = _Failures()
    o = t.GetFailureHandlingOptions()
    o.SetFailuresPreprocessor(fp)
    o.SetClearAfterRollback(True)
    t.SetFailureHandlingOptions(o)
    ok = t.Commit() == DB.TransactionStatus.Committed
    return ok, fp.errors, fp.resolved


def _free_connectors(doc, ids):
    out = []
    for i in ids:
        e = doc.GetElement(i)
        if e is None:
            continue
        for c in _conns(e):
            try:
                if _physical(c) and not c.IsConnected:
                    out.append((e, c))
            except Exception:
                pass
    return out


def _rejoin(doc, new_ids, kept_ids):
    """Connect free ends of new elements to free ends of kept risers at the same point."""
    targets = _free_connectors(doc, kept_ids)
    joined = 0
    if not targets:
        return joined
    for e, c in _free_connectors(doc, new_ids):
        for owner, h in targets:
            try:
                if h.IsConnected or c.IsConnected or c.Origin.DistanceTo(h.Origin) > JOIN:
                    continue
            except Exception:
                continue
            if isinstance(owner, DB.MEPCurve) and isinstance(e, DB.MEPCurve):
                continue            # two pipe ends need a fitting between them
            try:
                c.ConnectTo(h)
                joined += 1
                break
            except Exception:
                pass
    return joined


def _line(e):
    loc = e.Location
    if isinstance(loc, DB.LocationCurve) and isinstance(loc.Curve, DB.Line):
        return loc.Curve
    return None


def _duplicates(doc, new_ids):
    """New straight MEP curves lying on an old host curve (same axis, overlapping)."""
    new_set = set(idv(i) for i in new_ids)
    out = []
    for i in new_ids:
        e = doc.GetElement(i)
        if e is None or e.Category is None or idv(e.Category.Id) not in CURVE_CATEGORIES:
            continue
        ln = _line(e)
        bb = e.get_BoundingBox(None)
        if ln is None or bb is None:
            continue
        d = ln.Direction
        a = ln.GetEndPoint(0)
        flt = DB.BoundingBoxIntersectsFilter(DB.Outline(bb.Min, bb.Max))
        for o in DB.FilteredElementCollector(doc).WherePasses(flt).WhereElementIsNotElementType():
            if idv(o.Id) in new_set or o.Category is None or idv(o.Category.Id) not in CURVE_CATEGORIES:
                continue
            ol = _line(o)
            if ol is None or abs(ol.Direction.DotProduct(d)) < 0.999:
                continue
            w = ol.GetEndPoint(0) - a
            off = (w - d.Multiply(w.DotProduct(d))).GetLength()
            if off > DUP_AXIS:
                continue
            s0 = (ol.GetEndPoint(0) - a).DotProduct(d)
            s1 = (ol.GetEndPoint(1) - a).DotProduct(d)
            if max(s0, s1) - INSIDE > 0 and min(s0, s1) + INSIDE < ln.Length:
                out.append((e.Id, o.Id, (bb.Min, bb.Max), system_name(e)))
                break
    return out


def start(doc):
    """Open the transaction group of one run (one undo step)."""
    group = DB.TransactionGroup(doc, "Copy from Link")
    group.Start()
    return group


def run(doc, p, link, workset):
    """Delete, copy, rejoin - inside an open transaction group (see start).
    Returns dict: new_ids, errors, step, disconnected, joined,
    unconnected [(point, system)], duplicates. On errors the caller rolls back."""
    res = {"new_ids": [], "errors": [], "step": None, "disconnected": 0, "joined": 0,
           "unconnected": [], "duplicates": []}
    table = doc.GetWorksetTable()
    old_active = table.GetActiveWorksetId()
    table.SetActiveWorksetId(workset.Id)
    t = None
    try:
        if p["delete"]:
            t = DB.Transaction(doc, "Delete old")
            t.Start()
            doc.Delete(List[DB.ElementId](p["delete"]))
            ok, errors, _ = _commit(t)
            if not ok:
                res.update(step=u"видалення", errors=errors or [u"Revit не дав видалити"])
                return res
        if p["copy"]:
            t = DB.Transaction(doc, "Copy from link")
            t.Start()
            opts = DB.CopyPasteOptions()
            opts.SetDuplicateTypeNamesHandler(_UseHostTypes())
            new_ids = list(DB.ElementTransformUtils.CopyElements(
                link.GetLinkDocument(), List[DB.ElementId](p["copy"]), doc, p["transform"], opts))
            for i in new_ids:
                e = doc.GetElement(i)
                if e is None or e.WorksetId == workset.Id:
                    continue
                prm = e.get_Parameter(DB.BuiltInParameter.ELEM_PARTITION_PARAM)
                if prm is not None and not prm.IsReadOnly:
                    prm.Set(idv(workset.Id))
            ok, errors, resolved = _commit(t)
            if not ok:
                res.update(step=u"вставка", errors=errors or [u"Revit не дав вставити"])
                return res
            res["disconnected"] = resolved
            res["new_ids"] = [i for i in new_ids if doc.GetElement(i) is not None]
        kept = [r.id for r in p["host_risers"]]
        if res["new_ids"] and kept:
            t = DB.Transaction(doc, "Rejoin risers")
            t.Start()
            joined = _rejoin(doc, res["new_ids"], kept)
            ok, errors, _ = _commit(t)
            if ok:
                res["joined"] = joined
        # Ends that were connected in the link and are still free now.
        free = _free_connectors(doc, res["new_ids"])
        for point, system in p["open_ends"]:
            for e, c in free:
                if c.Origin.DistanceTo(point) <= JOIN and not c.IsConnected:
                    res["unconnected"].append((point, system))
                    break
        res["duplicates"] = _duplicates(doc, res["new_ids"])
        return res
    except Exception as ex:
        if t is not None and t.HasStarted() and not t.HasEnded():
            t.RollBack()
        res.update(step=u"виконання", errors=[u"%s" % ex])
        return res
    finally:
        try:
            table.SetActiveWorksetId(old_active)
        except Exception:
            pass


# --- Copy Check boxes ---------------------------------------------------------------------

def box_symbol(doc, cfg):
    for s in DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol):
        if s.FamilyName == cfg["box_family"]:
            return s
    return None


def _cluster(items):
    """items [(reason, lo, hi, text, element ids)] -> merged by reason when close."""
    out = []
    for reason, lo, hi, text, ids in items:
        for c in out:
            if c["reason"] != reason:
                continue
            if not (lo.X - CLUSTER <= c["hi"].X and hi.X + CLUSTER >= c["lo"].X and
                    lo.Y - CLUSTER <= c["hi"].Y and hi.Y + CLUSTER >= c["lo"].Y and
                    lo.Z - CLUSTER <= c["hi"].Z and hi.Z + CLUSTER >= c["lo"].Z):
                continue
            mlo = DB.XYZ(min(c["lo"].X, lo.X), min(c["lo"].Y, lo.Y), min(c["lo"].Z, lo.Z))
            mhi = DB.XYZ(max(c["hi"].X, hi.X), max(c["hi"].Y, hi.Y), max(c["hi"].Z, hi.Z))
            size = mhi - mlo
            if max(size.X, size.Y, size.Z) <= MAX_BOX:
                c["lo"], c["hi"] = mlo, mhi
                if text and text not in c["texts"]:
                    c["texts"].append(text)
                c["ids"] += [i for i in ids if i not in c["ids"]]
                c["count"] += 1
                break
        else:
            out.append({"reason": reason, "lo": lo, "hi": hi, "texts": [text] if text else [],
                        "ids": list(ids), "count": 1})
    return out


def collect_boxes(p, res, new_ids_near):
    """Questionable places as box dicts. new_ids_near(lo, hi) -> host ids of new elements there."""
    items = []
    for i, box, text in p["edge"]:
        items.append(("edge", box[0], box[1], text, []))
    for i, box, text in p["no_slab"]:
        items.append(("no_slab", box[0], box[1], text, []))
    for kind, h, l, d in p["compare"]:
        if kind == "moved":
            lo = DB.XYZ(min(h.box[0].X, l.box[0].X), min(h.box[0].Y, l.box[0].Y), max(h.box[0].Z, l.box[0].Z))
            hi = DB.XYZ(max(h.box[1].X, l.box[1].X), max(h.box[1].Y, l.box[1].Y), min(h.box[1].Z, l.box[1].Z))
            if hi.Z <= lo.Z:
                lo, hi = DB.XYZ(lo.X, lo.Y, h.box[0].Z), DB.XYZ(hi.X, hi.Y, h.box[1].Z)
            lo, hi = spot_box(lo, hi)
            items.append(("riser_moved", lo, hi, u"%s, %.0f мм" % (h.text(), d), [idv(h.id)]))
        elif kind == "only_host":
            lo, hi = spot_box(h.box[0], h.box[1])
            items.append(("riser_missing", lo, hi, h.text(), [idv(h.id)]))
        elif kind == "only_link":
            lo, hi = spot_box(l.box[0], l.box[1])
            items.append(("riser_new", lo, hi, l.text(), new_ids_near(l.box[0], l.box[1])))
    for point, text in res["unconnected"]:
        items.append(("unconnected", point, point, text, new_ids_near(point, point)))
    for new_id, old_id, box, text in res["duplicates"]:
        lo, hi = spot_box(box[0], box[1])
        items.append(("duplicate", lo, hi, text, [idv(new_id), idv(old_id)]))
    return _cluster(items)


def _workset_id(doc, name):
    for w in DB.FilteredWorksetCollector(doc).OfKind(DB.WorksetKind.UserWorkset):
        if w.Name == name:
            return w.Id
    return DB.Workset.Create(doc, name).Id


def _level_below(levels, z):
    below = [l for l in levels if l.ProjectElevation <= z + 1e-6]
    if below:
        return max(below, key=lambda l: l.ProjectElevation)
    return min(levels, key=lambda l: l.ProjectElevation)


def place_boxes(doc, floor, boxes, cfg):
    """Delete old Copy Check boxes of this floor (area), place the new ones.
    Run inside the open transaction group. Returns (placed, deleted); raises on errors."""
    symbol = box_symbol(doc, cfg)
    margin = cfg["box_margin_mm"] * MM
    levels = list(DB.FilteredElementCollector(doc).OfClass(DB.Level))
    t = DB.Transaction(doc, "Copy Check boxes")
    t.Start()
    try:
        ws_id = _workset_id(doc, cfg["box_workset"])
        old = List[DB.ElementId]()
        for inst in DB.FilteredElementCollector(doc).OfClass(DB.FamilyInstance):
            if inst.Symbol.FamilyName != cfg["box_family"]:
                continue
            bb = inst.get_BoundingBox(None)
            if bb is None:
                continue
            if floor.contains((bb.Min + bb.Max) * 0.5):
                old.Add(inst.Id)
        if old.Count:
            doc.Delete(old)
        if not symbol.IsActive:
            symbol.Activate()
        for n, b in enumerate(boxes):
            bl = b["lo"] - DB.XYZ(margin, margin, margin)
            bh = b["hi"] + DB.XYZ(margin, margin, margin)
            centre = (bl + bh) * 0.5
            size = bh - bl
            level = _level_below(levels, centre.Z)
            inst = doc.Create.NewFamilyInstance(DB.XYZ(centre.X, centre.Y, level.ProjectElevation), symbol,
                                                level, DB.Structure.StructuralType.NonStructural)
            inst.get_Parameter(DB.BuiltInParameter.ELEM_PARTITION_PARAM).Set(idv(ws_id))
            inst.get_Parameter(DB.BuiltInParameter.INSTANCE_ELEVATION_PARAM).Set(centre.Z - level.ProjectElevation)
            for name, value in ((u"Width", size.X), (u"Length", size.Y), (u"Height", size.Z)):
                prm = inst.LookupParameter(name)
                if prm is not None and not prm.IsReadOnly:
                    prm.Set(value)
            b["name"] = u"%s-%03d" % (cfg["box_mark"], n + 1)
            b["comment"] = u"%s: %s" % (REASONS[b["reason"]], u", ".join(b["texts"][:3]))
            if b["count"] > 1:
                b["comment"] += u" (%d місць)" % b["count"]
            inst.get_Parameter(DB.BuiltInParameter.ALL_MODEL_MARK).Set(b["name"])
            inst.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS).Set(b["comment"][:250])
            b["box_id"] = idv(inst.Id)
            b["lo"], b["hi"] = bl, bh
    except Exception:
        if t.HasStarted() and not t.HasEnded():
            t.RollBack()
        raise
    ok, errors, _ = _commit(t)
    if not ok:
        raise Exception(u"; ".join(errors[:3]) or u"Revit не дав поставити куби")
    return len(boxes), old.Count


def new_ids_finder(doc, new_ids):
    """Function (lo, hi) -> id values of new elements whose box touches lo..hi (+300 mm)."""
    boxes = []
    for i in new_ids:
        e = doc.GetElement(i)
        bb = e.get_BoundingBox(None) if e is not None else None
        if bb is not None:
            boxes.append((idv(i), bb.Min, bb.Max))
    pad = 300 * MM

    def find(lo, hi):
        return [i for i, a, b in boxes
                if a.X <= hi.X + pad and b.X >= lo.X - pad and a.Y <= hi.Y + pad and b.Y >= lo.Y - pad
                and a.Z <= hi.Z + pad and b.Z >= lo.Z - pad][:50]
    return find


# --- results for the navigator -------------------------------------------------------------

def save_results(doc, view, boxes, link_ids):
    data = {
        "document": doc.Title,
        "view": view.Name,
        "created": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "links": link_ids,
        "current": -1,
        "highlighted": [],
        "boxes": [{"name": b["name"], "reason": b["reason"], "comment": b["comment"],
                   "box_id": b["box_id"], "ids": b["ids"],
                   "min": [b["lo"].X, b["lo"].Y, b["lo"].Z], "max": [b["hi"].X, b["hi"].Y, b["hi"].Z]}
                  for b in boxes],
    }
    _write(data)


def _write(data):
    text = json.dumps(data, ensure_ascii=False, indent=1)
    if not os.path.isdir(settings_file.USER_DIR):
        os.makedirs(settings_file.USER_DIR)
    with io.open(RESULTS_FILE, "w", encoding="utf-8") as f:
        f.write(u"%s" % text)


def load_results():
    if not os.path.isfile(RESULTS_FILE):
        return None
    try:
        with io.open(RESULTS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except ValueError:
        return None


def box_label(b):
    return u"%s  %s" % (b["name"], b["comment"])


def navigate(uidoc, step=None, index=None):
    """Show the next / previous / given Copy Check box in the CLASH Navigator 3D view."""
    from coordination.clash import core as gc
    data = load_results()
    if not data or not data.get("boxes"):
        raise ValueError(u"Немає кубів Copy Check. Спершу запустіть «Copy from Link».")
    if data.get("document") != uidoc.Document.Title:
        raise ValueError(u"Останній Copy from Link робили в моделі «%s»." % data.get("document"))
    boxes = data["boxes"]
    doc = uidoc.Document
    if index is None:
        # ◀ / ▶ skip the spots whose box the user has already deleted (reviewed);
        # Check List still opens any spot by index.
        step = step or 1
        current = data.get("current", -1)
        if current < 0 and step < 0:
            current = 0
        index = None
        for k in range(1, len(boxes) + 1):
            i = (current + step * k) % len(boxes)
            if box_exists(doc, boxes[i]):
                index = i
                break
        if index is None:
            raise ValueError(u"Усі куби Copy Check уже видалені — усі місця переглянуто.\n"
                             u"Видалені місця можна відкрити через Check List.")
    b = boxes[index]
    ids = [b["box_id"]] + [i for i in b["ids"] if i != b["box_id"]]
    ids = [i for i in ids if doc.GetElement(DB.ElementId(i)) is not None]
    fake = {"min": b["min"], "max": b["max"],
            "members": [{"a": {"link_id": None, "id": i}, "b": {"link_id": None, "id": i}} for i in ids]}
    previous = [i for i in data.get("highlighted", []) if doc.GetElement(DB.ElementId(i)) is not None]
    data["highlighted"] = gc.show_clash(uidoc, fake, previous, data.get("links") or [], margin_mm=500.0)
    data["current"] = index
    _write(data)
    left = len([x for x in boxes if box_exists(doc, x)])
    note = u"" if box_exists(doc, b) else u"  [куб видалено]"
    return (u"%s  (%d з %d, лишилось кубів: %d)%s" % (b["name"], index + 1, len(boxes), left, note),
            b["comment"])


def box_exists(doc, b):
    """True while the Copy Check box of this spot is still in the model (not yet reviewed)."""
    return doc.GetElement(DB.ElementId(b["box_id"])) is not None


# --- links and worksets ----------------------------------------------------------------

def loaded_links(doc):
    """[(name, link instance)] of loaded links; the name is unique."""
    out = []
    seen = {}
    for li in DB.FilteredElementCollector(doc).OfClass(DB.RevitLinkInstance):
        ld = li.GetLinkDocument()
        if ld is None:
            continue
        name = ld.Title
        seen[name] = seen.get(name, 0) + 1
        if seen[name] > 1:
            name = u"%s (%d)" % (name, seen[name])
        out.append((name, li))
    return out


def user_worksets(doc):
    return list(DB.FilteredWorksetCollector(doc).OfKind(DB.WorksetKind.UserWorkset))


def workset_by_name(doc, name):
    for w in user_worksets(doc):
        if w.Name == name:
            return w
    return None


def crop_xy(view):
    """(xmin, ymin, xmax, ymax) of the plan's crop box, or None when it is off."""
    if not view.CropBoxActive:
        return None
    box = view.CropBox
    pts = [box.Transform.OfPoint(DB.XYZ(x, y, box.Min.Z))
           for x in (box.Min.X, box.Max.X) for y in (box.Min.Y, box.Max.Y)]
    return (min(p.X for p in pts), min(p.Y for p in pts), max(p.X for p in pts), max(p.Y for p in pts))
