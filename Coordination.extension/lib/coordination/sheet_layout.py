# -*- coding: utf-8 -*-
"""Sheet Layout: viewports in rows, tight, with title lines as wide as the view.

Views selected in the Project Browser are put on the open sheet first (with
the viewport type most viewports of the sheet have, or sheet_layout.viewport_type).
The chosen viewports go left to right in order of their view names (00-01,
00-02, ...), a gap_mm apart, starting at the top-left corner of the title block
(margin_mm inside it). A row ends at the title block's right side or before
another viewport / schedule on the sheet, the next row starts under it. In a
row the view frames stand on one line, so their titles are in one line too.
The title of each one starts at the left side of the view frame and its line
is as long as the frame is wide; it stands title_gap_mm under the frame. Detail numbers follow the order (1, 2, ...,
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
            "title_gap": s.get("title_gap_mm", 2) / MM,
            "renumber": s.get("renumber_detail_numbers", True)}


def view_name(doc, vp):
    return doc.GetElement(vp.ViewId).Name


def choose(doc, sheet, selected_ids):
    """What to lay out, from the selection (viewports on the sheet and / or views in the Project Browser).

    Returns (viewports, to_add, elsewhere): viewports of the sheet to arrange; views
    to put on the sheet first; [(view, sheet number)] of views that cannot be put on it
    (already on another sheet). Nothing selected -> all section viewports of the sheet.
    """
    on_sheet = dict((int(doc.GetElement(i).ViewId.Value), doc.GetElement(i)) for i in sheet.GetAllViewports())
    sheet_of = {}
    for vp in DB.FilteredElementCollector(doc).OfClass(DB.Viewport):
        sheet_of[int(vp.ViewId.Value)] = doc.GetElement(vp.SheetId)
    viewports, to_add, elsewhere, seen = [], [], [], set()
    for element_id in selected_ids:
        e = doc.GetElement(element_id)
        if isinstance(e, DB.Viewport) and e.SheetId == sheet.Id:
            view_id = int(e.ViewId.Value)
        elif isinstance(e, DB.View) and not isinstance(e, DB.ViewSheet) and not e.IsTemplate:
            view_id = int(e.Id.Value)
        else:
            continue
        if view_id in seen:
            continue
        seen.add(view_id)
        if view_id in on_sheet:
            viewports.append(on_sheet[view_id])
        elif DB.Viewport.CanAddViewToSheet(doc, sheet.Id, DB.ElementId(view_id)):
            to_add.append(doc.GetElement(DB.ElementId(view_id)))
        else:
            other = sheet_of.get(view_id)
            elsewhere.append((doc.GetElement(DB.ElementId(view_id)), other.SheetNumber if other else u"?"))
    if not seen:
        viewports = [vp for vp in on_sheet.values() if doc.GetElement(vp.ViewId).ViewType == DB.ViewType.Section]
    to_add.sort(key=lambda v: _natural(v.Name))
    elsewhere.sort(key=lambda p: _natural(p[0].Name))
    return viewports, to_add, elsewhere


def _viewport_type(doc, sheet, settings):
    """The viewport type for new viewports: sheet_layout.viewport_type if set, else the one
    most viewports of this sheet have, else the one most section viewports of the model have."""
    wanted = settings.get("sheet_layout", {}).get("viewport_type")
    on_sheet, sections = {}, {}
    for vp in DB.FilteredElementCollector(doc).OfClass(DB.Viewport):
        type_id = vp.GetTypeId()
        if wanted:
            t = doc.GetElement(type_id)
            if t is not None and t.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM).AsString() == wanted:
                return type_id
        key = int(type_id.Value)
        if vp.SheetId == sheet.Id:
            on_sheet[key] = on_sheet.get(key, 0) + 1
        view = doc.GetElement(vp.ViewId)
        if view is not None and view.ViewType == DB.ViewType.Section:
            sections[key] = sections.get(key, 0) + 1
    counts = on_sheet or sections
    if not counts:
        return None
    return DB.ElementId(max(sorted(counts), key=lambda k: counts[k]))


def add_views(doc, sheet, views, settings):
    """Put the views on the sheet (anywhere: arrange() places them). Call inside a transaction."""
    blocks = DB.FilteredElementCollector(doc, sheet.Id).OfCategory(DB.BuiltInCategory.OST_TitleBlocks).ToElements()
    bb = blocks[0].get_BoundingBox(sheet) if blocks else None
    point = (bb.Min + bb.Max) * 0.5 if bb else DB.XYZ(0, 0, 0)
    type_id = _viewport_type(doc, sheet, settings)
    added = []
    for view in views:
        vp = DB.Viewport.Create(doc, sheet.Id, view.Id, point)
        if type_id is not None and vp.GetTypeId() != type_id:
            vp.ChangeTypeId(type_id)
        added.append(vp)
    doc.Regenerate()
    return added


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


def _set_titles(doc, chosen, title_gap):
    """The whole title (number + line) spans the frame, title_gap under it.

    The title family's detail number sticks out left of its origin and its text
    above it: measured once with offset 0, then the title is shifted right by the
    overhang (the line shortened by as much) and down to title_gap under the frame.
    """
    for vp in chosen:
        o = vp.GetBoxOutline()
        vp.LabelOffset = DB.XYZ(0, 0, 0)
        vp.LabelLineLength = o.MaximumPoint.X - o.MinimumPoint.X
    doc.Regenerate()
    for vp in chosen:
        o = vp.GetBoxOutline()
        label = vp.GetLabelOutline()
        overhang = max(o.MinimumPoint.X - label.MinimumPoint.X, 0)
        down = (o.MinimumPoint.Y - title_gap) - label.MaximumPoint.Y
        vp.LabelOffset = DB.XYZ(overhang, down, 0)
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
    chosen = sorted(chosen, key=lambda vp: _natural(view_name(doc, vp)))
    chosen_ids = set(int(vp.Id.Value) for vp in chosen)
    obstacles = _obstacles(doc, sheet, chosen_ids)
    _set_titles(doc, chosen, cfg["title_gap"])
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
