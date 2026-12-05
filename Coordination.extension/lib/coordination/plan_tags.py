# -*- coding: utf-8 -*-
"""Tag Plan: a few size tags on a floor plan - enough to read every run, not more.

What is tagged: pipes, ducts and cable trays visible in the plan (inside its crop), not risers
(steeper than 45 degrees), not the system types in plan_tags.skip_system_types (sprinklers), not
worksets ending with sections.exclude_workset_suffix.

How many: one tag per *run* - a straight stretch of one network between two bends: segments
joined through fittings (tees along the main, couplings) that keep the same direction in plan, the
same size and the same system. A run shorter than plan_tags.min_run_mm gets none; a run that
already has a tag in the view gets none (running the button again only adds the missing ones).

Where: the tag is put on the longest segment of the run, always with a leader (free end on the
element). For each tag the head is tried at a few points along the segment and at a few distances
on both sides; the place whose text box overlaps no other tag / text and the fewest MEP elements
is taken (tags placed earlier count as obstacles).
"""
import math

from Autodesk.Revit import DB

from coordination import mep
from coordination.units import mm_to_ft

CATEGORIES = [
    (DB.BuiltInCategory.OST_PipeCurves, "Pipes"),
    (DB.BuiltInCategory.OST_DuctCurves, "Ducts"),
    (DB.BuiltInCategory.OST_CableTray, "Cable Trays"),
]
PARALLEL = math.sin(math.radians(2.0))


def _name(element):
    try:
        return DB.Element.Name.GetValue(element)
    except Exception:
        return element.Name


def _system_type_name(element):
    for bip in (DB.BuiltInParameter.RBS_PIPING_SYSTEM_TYPE_PARAM, DB.BuiltInParameter.RBS_DUCT_SYSTEM_TYPE_PARAM):
        p = element.get_Parameter(bip)
        if p is not None and p.HasValue:
            return p.AsValueString() or u""
    return u""


def _size(element):
    p = element.get_Parameter(DB.BuiltInParameter.RBS_CALCULATED_SIZE)
    return p.AsString() if p is not None and p.HasValue else u""


def _connectors(element):
    manager = None
    if isinstance(element, DB.MEPCurve):
        manager = element.ConnectorManager
    elif isinstance(element, DB.FamilyInstance) and element.MEPModel is not None:
        manager = element.MEPModel.ConnectorManager
    if manager is None:
        return []
    return [c for c in manager.Connectors if c.ConnectorType == DB.ConnectorType.End]


def _neighbours(element):
    out = []
    for c in _connectors(element):
        if not c.IsConnected:
            continue
        for r in c.AllRefs:
            o = r.Owner
            if o is not None and o.Id != element.Id and not isinstance(o, DB.MEPSystem):
                out.append(o)
    return out


class Crop(object):
    """The plan's crop region in its own XY (or everything when the crop is off)."""

    def __init__(self, view):
        self.on = view.CropBoxActive
        box = view.CropBox
        self.t = box.Transform
        self.inv = self.t.Inverse
        self.lo = (box.Min.X, box.Min.Y)
        self.hi = (box.Max.X, box.Max.Y)

    def clip(self, p, q):
        """The part of the segment p-q (model XYZ) inside the crop, as model points, or None."""
        if not self.on:
            return p, q
        a, b = self.inv.OfPoint(p), self.inv.OfPoint(q)
        t0, t1 = 0.0, 1.0
        dx, dy = b.X - a.X, b.Y - a.Y
        for pp, qq in ((-dx, a.X - self.lo[0]), (dx, self.hi[0] - a.X), (-dy, a.Y - self.lo[1]), (dy, self.hi[1] - a.Y)):
            if abs(pp) < 1e-12:
                if qq < 0:
                    return None
                continue
            r = qq / pp
            if pp < 0:
                t0 = max(t0, r)
            else:
                t1 = min(t1, r)
            if t0 > t1:
                return None
        return p + (q - p) * t0, p + (q - p) * t1


class Segment(object):
    def __init__(self, element, cat, p, q, half):
        self.element = element
        self.id = mep.element_id_value(element.Id)
        self.cat = cat
        self.p = p
        self.q = q
        d = q - p
        self.length = math.hypot(d.X, d.Y)
        self.dir = (d.X / self.length, d.Y / self.length) if self.length > 1e-9 else (1.0, 0.0)
        self.half = half
        self.size = _size(element)
        self.system = _system_type_name(element) if cat != "Cable Trays" else u"Cable Trays"


def _half_width(element):
    from coordination.sections.floor import cross_size
    w, _ = cross_size(element)
    return (w or 0.0) / 2.0


def collect(doc, view, settings):
    """Visible straight segments to tag, and all of them as obstacles."""
    cfg = settings.get("plan_tags", {})
    skip_types = set(cfg.get("skip_system_types", []))
    suffix = settings.get("sections", {}).get("exclude_workset_suffix") or u""
    table = doc.GetWorksetTable() if doc.IsWorkshared else None
    crop = Crop(view)
    taggable, obstacles = [], []
    for bic, cat in CATEGORIES:
        for e in DB.FilteredElementCollector(doc, view.Id).OfCategory(bic).WhereElementIsNotElementType():
            line = mep.location_line(e)
            if not isinstance(line, DB.Line):
                continue
            p, q = line.GetEndPoint(0), line.GetEndPoint(1)
            dxy = math.hypot(q.X - p.X, q.Y - p.Y)
            if dxy < abs(q.Z - p.Z) or dxy < 1e-6:
                continue                                    # riser
            part = crop.clip(p, q)
            if part is None:
                continue
            seg = Segment(e, cat, part[0], part[1], _half_width(e))
            if seg.length < mm_to_ft(1):
                continue
            obstacles.append(seg)
            if table is not None and suffix and table.GetWorkset(e.WorksetId).Name.endswith(suffix):
                continue
            if seg.system in skip_types:
                continue
            taggable.append(seg)
    return taggable, obstacles


def runs(segments):
    """Groups of segments joined through fittings in one straight line, same size and system."""
    by_id = dict((s.id, s) for s in segments)
    parent = dict((s.id, s.id) for s in segments)

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def same_line(a, b):
        cross = a.dir[0] * b.dir[1] - a.dir[1] * b.dir[0]
        if abs(cross) > PARALLEL or a.size != b.size or a.system != b.system:
            return False
        mx, my = (b.p.X + b.q.X) / 2.0 - a.p.X, (b.p.Y + b.q.Y) / 2.0 - a.p.Y
        lateral = abs(mx * a.dir[1] - my * a.dir[0])
        return lateral <= max(a.half, b.half, mm_to_ft(50))

    for s in segments:
        for n in _neighbours(s.element):
            others = [n] if isinstance(n, DB.MEPCurve) else \
                [m for m in _neighbours(n) if isinstance(m, DB.MEPCurve) and m.Id != s.element.Id]
            for o in others:
                oid = mep.element_id_value(o.Id)
                if oid in by_id and same_line(s, by_id[oid]):
                    parent[find(s.id)] = find(oid)
    groups = {}
    for s in segments:
        groups.setdefault(find(s.id), []).append(s)
    return list(groups.values())


class Grid(object):
    """Obstacles in square cells for quick lookups: segments and boxes in plan."""

    def __init__(self, cell):
        self.cell = cell
        self.cells = {}

    def _keys(self, x0, y0, x1, y1):
        for i in range(int(math.floor(x0 / self.cell)), int(math.floor(x1 / self.cell)) + 1):
            for j in range(int(math.floor(y0 / self.cell)), int(math.floor(y1 / self.cell)) + 1):
                yield (i, j)

    def add(self, item, x0, y0, x1, y1):
        for k in self._keys(x0, y0, x1, y1):
            self.cells.setdefault(k, []).append(item)

    def near(self, x0, y0, x1, y1):
        seen = set()
        for k in self._keys(x0, y0, x1, y1):
            for item in self.cells.get(k, ()):
                if id(item) not in seen:
                    seen.add(id(item))
                    yield item


def _segment_hits_box(seg, box):
    """True if the segment (with its half width) crosses the box (x0, y0, x1, y1)."""
    x0, y0, x1, y1 = box[0] - seg.half, box[1] - seg.half, box[2] + seg.half, box[3] + seg.half
    ax, ay = seg.p.X, seg.p.Y
    dx, dy = seg.q.X - ax, seg.q.Y - ay
    t0, t1 = 0.0, 1.0
    for pp, qq in ((-dx, ax - x0), (dx, x1 - ax), (-dy, ay - y0), (dy, y1 - ay)):
        if abs(pp) < 1e-12:
            if qq < 0:
                return False
            continue
        r = qq / pp
        if pp < 0:
            t0 = max(t0, r)
        else:
            t1 = min(t1, r)
        if t0 > t1:
            return False
    return True


def _boxes_overlap(a, b):
    return not (a[2] < b[0] or a[0] > b[2] or a[3] < b[1] or a[1] > b[3])


def _line_hits_box(p, q, box):
    class _S(object):
        pass
    s = _S()
    s.p, s.q, s.half = p, q, 0.0
    return _segment_hits_box(s, box)


def _tag_symbols(doc, cfg):
    out = {}
    for cat, spec in cfg.get("tag_types", {}).items():
        for s in DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol):
            if s.Category is not None and s.Category.Name == spec[0] and s.FamilyName == spec[1] and _name(s) == spec[2]:
                out[cat] = s
                break
    return out


def tagged_ids(doc, view):
    ids = set()
    for t in DB.FilteredElementCollector(doc, view.Id).OfClass(DB.IndependentTag):
        try:
            for e in t.GetTaggedLocalElementIds():
                ids.add(mep.element_id_value(e))
        except Exception:
            pass
    return ids


def annotation_boxes(doc, view):
    """Boxes of the tags and text notes already in the view."""
    out = []
    for cls in (DB.IndependentTag, DB.TextNote):
        for e in DB.FilteredElementCollector(doc, view.Id).OfClass(cls):
            bb = e.get_BoundingBox(view)
            if bb is not None:
                out.append((bb.Min.X, bb.Min.Y, bb.Max.X, bb.Max.Y))
    return out


def plan(doc, view, settings):
    """(runs to tag, notes): every run as (segment to tag, run length)."""
    cfg = settings.get("plan_tags", {})
    taggable, obstacles = collect(doc, view, settings)
    done = tagged_ids(doc, view)
    min_run = mm_to_ft(cfg.get("min_run_mm", 3000))
    radius = mm_to_ft(cfg.get("same_tag_radius_mm", 12000))
    chosen, short, already, repeated = [], 0, 0, 0
    tagged_keys = []          # (system, size, middle) of runs that have a tag (old or new)
    candidates = []
    for group in runs(taggable):
        seg = max(group, key=lambda s: s.length)
        mid = ((seg.p.X + seg.q.X) / 2.0, (seg.p.Y + seg.q.Y) / 2.0)
        if any(s.id in done for s in group):
            already += 1
            tagged_keys.append((seg.system, seg.size, mid))
            continue
        length = sum(s.length for s in group)
        if length < min_run:
            short += 1
            continue
        candidates.append((seg, length, mid))
    # longest first; a run of the same system and size as one already tagged nearby is not tagged
    # again (parallel pieces, the same pipe after a short jog): the tag nearby already says it
    for seg, length, mid in sorted(candidates, key=lambda x: -x[1]):
        if radius > 0 and any(k[0] == seg.system and k[1] == seg.size and
                              math.hypot(k[2][0] - mid[0], k[2][1] - mid[1]) < radius for k in tagged_keys):
            repeated += 1
            continue
        tagged_keys.append((seg.system, seg.size, mid))
        chosen.append((seg, length))
    return chosen, obstacles, {"already": already, "short": short, "repeated": repeated}


def place(doc, view, chosen, obstacles, settings):
    """Creates the tags (inside a transaction). Returns (tags, problems)."""
    cfg = settings.get("plan_tags", {})
    symbols = _tag_symbols(doc, cfg)
    scale = view.Scale
    paper = lambda mm: mm_to_ft(mm) * scale
    grid = Grid(paper(20))
    for s in obstacles:
        grid.add(("mep", s), min(s.p.X, s.q.X) - s.half, min(s.p.Y, s.q.Y) - s.half,
                 max(s.p.X, s.q.X) + s.half, max(s.p.Y, s.q.Y) + s.half)
    for b in annotation_boxes(doc, view):
        grid.add(("box", b), *b)
    # 1. create every tag without a leader at its segment, measure the text boxes at once
    made = []
    problems = []
    for seg, _ in chosen:
        symbol = symbols.get(seg.cat)
        if symbol is None:
            problems.append(u"немає типу марки для %s" % seg.cat)
            continue
        mid = seg.p + (seg.q - seg.p) * 0.5
        try:
            tag = DB.IndependentTag.Create(doc, symbol.Id, view.Id, DB.Reference(seg.element), False,
                                           DB.TagOrientation.Horizontal, mid)
        except Exception as error:
            problems.append(u"%d: %s" % (seg.id, error))
            continue
        made.append((seg, tag, mid))
    doc.Regenerate()
    sizes = []
    for seg, tag, mid in made:
        bb = tag.get_BoundingBox(view)
        head = tag.TagHeadPosition
        if bb is None:
            sizes.append((-paper(5), -paper(1), paper(5), paper(1)))
        else:
            sizes.append((bb.Min.X - head.X, bb.Min.Y - head.Y, bb.Max.X - head.X, bb.Max.Y - head.Y))
    # 2. choose a place for each, the longest runs first. The text box is centred on the normal to
    # the element through the leader end, so the leader is straight and perpendicular to it.
    fractions = [0.5, 0.35, 0.65, 0.2, 0.8]
    distances = [paper(d) for d in cfg.get("leader_lengths_mm", [6, 10, 15])]
    tags = []
    for (seg, tag, mid), rel in zip(made, sizes):
        best = None
        nx, ny = -seg.dir[1], seg.dir[0]
        w, h = rel[2] - rel[0], rel[3] - rel[1]
        rcx, rcy = (rel[0] + rel[2]) / 2.0, (rel[1] + rel[3]) / 2.0       # box centre from the head
        half_n = abs(nx) * w / 2.0 + abs(ny) * h / 2.0                    # half the box across the element
        for f in fractions:
            end = seg.p + (seg.q - seg.p) * f
            for dist in distances:
                for side in (1, -1):
                    reach = seg.half + dist + half_n
                    cx, cy = end.X + nx * side * reach, end.Y + ny * side * reach
                    hx, hy = cx - rcx, cy - rcy
                    box = (cx - w / 2.0, cy - h / 2.0, cx + w / 2.0, cy + h / 2.0)
                    score = dist / paper(1) * 0.2 + abs(f - 0.5) * 2
                    for kind, item in grid.near(*box):
                        if kind == "box":
                            if _boxes_overlap(box, item):
                                score += 100
                        elif _segment_hits_box(item, box):
                            score += 10 if item is not seg else 30
                    cx, cy = (box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0
                    for kind, item in grid.near(min(end.X, cx), min(end.Y, cy), max(end.X, cx), max(end.Y, cy)):
                        if kind == "box" and _line_hits_box(end, DB.XYZ(cx, cy, end.Z), item):
                            score += 20
                    if best is None or score < best[0]:
                        best = (score, end, DB.XYZ(hx, hy, end.Z), box)
        score, end, head, box = best
        ref = DB.Reference(seg.element)
        tag.HasLeader = True
        tag.LeaderEndCondition = DB.LeaderEndCondition.Free
        try:
            tag.SetLeaderEnd(ref, end)
        except Exception:
            tag.LeaderEnd = end
        tag.TagHeadPosition = head
        grid.add(("box", box), *box)
        tags.append((tag, score))
    return tags, problems
