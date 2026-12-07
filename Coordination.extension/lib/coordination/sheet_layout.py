# -*- coding: utf-8 -*-
"""Sheet Layout: viewports in rows, tight, with title lines as wide as the view.

The chosen viewports go left to right in order of their view names (00-01,
00-02, ...), a gap_mm apart, starting at the top-left corner of the title block
(margin_mm inside it). A row ends at the title block's right side or before
another viewport / schedule on the sheet, the next row starts under it. In a
row the view frames stand on one line, so their titles are in one line too.
The title of each one starts at the left side of the view frame and its line
is as long as the frame is wide. Detail numbers follow the order (1, 2, ...,
skipping numbers held by other viewports on the sheet).
"""
import re

from Autodesk.Revit import DB

MM = 304.8


def _natural(text):
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", text or u"")]


class Box(object):
    def __init__(self, x0, y0, x1, y1):
        self.x0, self.y0, self.x1, self.y1 = x0, y0, x1, y1

    @staticmethod
    def of_outline(o):
        return Box(o.MinimumPoint.X, o.MinimumPoint.Y, o.MaximumPoint.X, o.MaximumPoint.Y)

    @staticmethod
    def of_bbox(bb):
        return Box(bb.Min.X, bb.Min.Y, bb.Max.X, bb.Max.Y)

    def union(self, other):
        return Box(min(self.x0, other.x0), min(self.y0, other.y0), max(self.x1, other.x1), max(self.y1, other.y1))

    def hits(self, other, gap):
        return (self.x0 < other.x1 + gap and other.x0 < self.x1 + gap and
                self.y0 < other.y1 + gap and other.y0 < self.y1 + gap)


def settings_of(settings):
    s = settings.get("sheet_layout", {})
    return {"gap": s.get("gap_mm", 5) / MM, "margin": s.get("margin_mm", 25) / MM,
            "renumber": s.get("renumber_detail_numbers", True)}


def chosen_viewports(doc, sheet, selected_ids):
    """Selected viewports on the sheet; none selected -> all section viewports on it."""
    on_sheet = [doc.GetElement(i) for i in sheet.GetAllViewports()]
    picked = set(int(i.Value) for i in selected_ids)
    chosen = [vp for vp in on_sheet if int(vp.Id.Value) in picked]
    if not chosen:
        chosen = [vp for vp in on_sheet if doc.GetElement(vp.ViewId).ViewType == DB.ViewType.Section]
    chosen.sort(key=lambda vp: _natural(doc.GetElement(vp.ViewId).Name))
    return chosen


def _area(doc, sheet, margin):
    blocks = DB.FilteredElementCollector(doc, sheet.Id).OfCategory(DB.BuiltInCategory.OST_TitleBlocks).ToElements()
    boxes = [Box.of_bbox(b.get_BoundingBox(sheet)) for b in blocks if b.get_BoundingBox(sheet)]
    if not boxes:
        return None
    a = reduce(lambda p, q: p.union(q), boxes)
    return Box(a.x0 + margin, a.y0 + margin, a.x1 - margin, a.y1 - margin)


def _obstacles(doc, sheet, chosen_ids):
    found = []
    for vid in sheet.GetAllViewports():
        if int(vid.Value) in chosen_ids:
            continue
        vp = doc.GetElement(vid)
        box = Box.of_outline(vp.GetBoxOutline())
        try:
            box = box.union(Box.of_outline(vp.GetLabelOutline()))
        except Exception:
            pass
        found.append(box)
    for si in DB.FilteredElementCollector(doc, sheet.Id).OfClass(DB.ScheduleSheetInstance):
        if si.IsTitleblockRevisionSchedule:
            continue
        bb = si.get_BoundingBox(sheet)
        if bb:
            found.append(Box.of_bbox(bb))
    return found


def _set_titles(doc, chosen):
    """Title starts at the frame's left side, its line as long as the frame is wide.

    All titles get the same height under the frame: the one most of them have.
    """
    heights = {}
    for vp in chosen:
        key = round(vp.LabelOffset.Y * MM)
        heights[key] = heights.get(key, 0) + 1
    y = max(sorted(heights), key=lambda k: heights[k]) / MM
    for vp in chosen:
        o = vp.GetBoxOutline()
        vp.LabelOffset = DB.XYZ(0, y, 0)
        vp.LabelLineLength = o.MaximumPoint.X - o.MinimumPoint.X
    doc.Regenerate()
    # The title family's detail number sticks out left of its origin: shift the title right
    # by that much and shorten the line, so the whole title (number + line) spans the frame.
    for vp in chosen:
        o = vp.GetBoxOutline()
        overhang = o.MinimumPoint.X - vp.GetLabelOutline().MinimumPoint.X
        if overhang > 0:
            vp.LabelOffset = DB.XYZ(overhang, y, 0)
            vp.LabelLineLength = max(o.MaximumPoint.X - o.MinimumPoint.X - overhang, 1 / MM)
    doc.Regenerate()


def _footprints(chosen):
    """Frame + title of each viewport, relative to the frame's bottom-left corner."""
    result = []
    for vp in chosen:
        frame = Box.of_outline(vp.GetBoxOutline())
        whole = frame
        try:
            whole = frame.union(Box.of_outline(vp.GetLabelOutline()))
        except Exception:
            pass
        result.append((vp, frame, Box(whole.x0 - frame.x0, whole.y0 - frame.y0,
                                      whole.x1 - frame.x0, whole.y1 - frame.y0)))
    return result


def _renumber(doc, sheet, chosen):
    taken = set()
    chosen_ids = set(int(vp.Id.Value) for vp in chosen)
    for vid in sheet.GetAllViewports():
        if int(vid.Value) not in chosen_ids:
            p = doc.GetElement(vid).get_Parameter(DB.BuiltInParameter.VIEWPORT_DETAIL_NUMBER)
            taken.add(p.AsString())
    for vp in chosen:
        vp.get_Parameter(DB.BuiltInParameter.VIEWPORT_DETAIL_NUMBER).Set(u"tmp-%d" % int(vp.Id.Value))
    n = 0
    for vp in chosen:
        n += 1
        while str(n) in taken:
            n += 1
        vp.get_Parameter(DB.BuiltInParameter.VIEWPORT_DETAIL_NUMBER).Set(str(n))


def arrange(doc, sheet, chosen, settings):
    """Lay the chosen viewports out in rows. Call inside a transaction.

    Returns (rows, outside): the number of rows and the viewports that ended up
    below the title block.
    """
    cfg = settings_of(settings)
    gap = cfg["gap"]
    chosen_ids = set(int(vp.Id.Value) for vp in chosen)
    obstacles = _obstacles(doc, sheet, chosen_ids)
    _set_titles(doc, chosen)
    items = _footprints(chosen)

    area = _area(doc, sheet, cfg["margin"])
    if area is None:
        frames = [f for _, f, _ in items]
        area = reduce(lambda p, q: p.union(q), frames)
        area = Box(area.x0, area.y0 - 1e6, area.x0 + max(area.x1 - area.x0, sum(f.x1 - f.x0 for f in frames) / 3.0), area.y1)

    # One pitch for every row: the tallest frame + its title; frames stand on one line.
    above = max(f.y1 for _, _, f in items)
    below = -min(f.y0 for _, _, f in items)
    pitch = above + below

    rows, outside = 0, []
    top = area.y1
    i = 0
    while i < len(items):
        rows += 1
        base = top - above  # frames stand on this line
        x = area.x0
        placed_in_row = 0
        while i < len(items):
            vp, frame, rel = items[i]
            width = rel.x1 - rel.x0
            spot = None
            while True:
                cand = Box(x, base - below, x + width, top)
                if cand.x1 > area.x1 and placed_in_row:
                    break
                blocker = [o for o in obstacles if cand.hits(o, gap)]
                if not blocker:
                    spot = cand
                    break
                x = max(o.x1 for o in blocker) + gap
                if x + width > area.x1:
                    break
            if spot is None:
                break  # next row (a row blocked over its whole width stays empty)
            # frame's bottom-left goes to (spot.x0 - rel.x0, base)
            dx = (spot.x0 - rel.x0) - frame.x0
            dy = base - frame.y0
            vp.SetBoxCenter(vp.GetBoxCenter() + DB.XYZ(dx, dy, 0))
            if base - below < area.y0:
                outside.append(vp)
            x = spot.x1 + gap
            placed_in_row += 1
            i += 1
        top -= pitch + gap
        if rows > 500:
            outside.extend(vp for vp, _, _ in items[i:])
            break
    if cfg["renumber"]:
        _renumber(doc, sheet, chosen)
    return rows, outside
