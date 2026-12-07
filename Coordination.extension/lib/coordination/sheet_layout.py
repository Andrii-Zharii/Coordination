# -*- coding: utf-8 -*-
"""Sheet Layout: viewports in rows, tight, with title lines as wide as the view.

Views selected in the Project Browser are put on the open sheet first (with
the viewport type most viewports of the sheet have, or sheet_layout.viewport_type).
The chosen viewports go left to right in order of their view names (00-01,
00-02, ...), a gap apart (rows a row gap apart), from the top-left corner of the
title block (margin_mm inside it). Either a row ends at the title block's right
side or before another viewport / schedule on the sheet, or the views are split
into a given number of rows (the widest as narrow as possible) and the title
block's width parameter (L) is set so the sheet ends margin_mm left of them,
the rows standing just left of the other viewports. In a row the view frames
stand on one line and the row is as tall as it needs. The title of each view
(number + line) spans its frame, title_gap_mm under it. Detail numbers follow
the order (1, 2, ..., skipping numbers held by other viewports on the sheet).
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
    return {"gap": s.get("gap_mm", 5) / MM, "row_gap": s.get("row_gap_mm", s.get("gap_mm", 5)) / MM,
            "margin": s.get("margin_mm", 25) / MM, "title_gap": s.get("title_gap_mm", 2) / MM,
            "renumber": s.get("renumber_detail_numbers", True),
            "width_parameter": s.get("title_block_width_parameter", "L")}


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



def _row_layout(row, x0, top, gap, obstacles, x_limit):
    """x of each item of one row starting at x0, stepping over obstacles.

    Frames stand on one line under top (the row is as tall as it needs). Returns
    (xs, base, height), or None when the row does not fit before x_limit.
    """
    above = max(rel.y1 for _, _, rel in row)
    below = -min(rel.y0 for _, _, rel in row)
    base = top - above
    xs, x = [], x0
    for _, _, rel in row:
        width = rel.x1 - rel.x0
        while True:
            blocker = [o for o in obstacles if Box(x, base - below, x + width, top).hits(o, gap)]
            if not blocker:
                break
            x = max(o.x1 for o in blocker) + gap
        if x + width > x_limit + 1e-6 and (xs or x > x0 + 1e-6):
            return None
        xs.append(x)
        x += width + gap
    return xs, base, above + below


def _put(item, x, base):
    vp, frame, rel = item
    vp.SetBoxCenter(vp.GetBoxCenter() + DB.XYZ((x - rel.x0) - frame.x0, base - frame.y0, 0))


def _split(items, rows, gap):
    """Consecutive items into at most `rows` rows, the widest row as narrow as possible."""
    widths = [rel.x1 - rel.x0 for _, _, rel in items]

    def greedy(limit):
        groups, current, used = [], [], 0.0
        for item, w in zip(items, widths):
            need = w if not current else used + gap + w
            if current and need > limit + 1e-9:
                groups.append(current)
                current, need = [], w
            current.append(item)
            used = need
        if current:
            groups.append(current)
        return groups

    lo, hi = max(widths), sum(widths) + gap * (len(widths) - 1)
    for _ in range(60):
        mid = (lo + hi) / 2.0
        if len(greedy(mid)) <= rows:
            hi = mid
        else:
            lo = mid
    return greedy(hi)


def _width_parameter(doc, sheet, name):
    for tb in DB.FilteredElementCollector(doc, sheet.Id).OfCategory(DB.BuiltInCategory.OST_TitleBlocks):
        p = tb.LookupParameter(name) if name else None
        if p is not None and not p.IsReadOnly and p.StorageType == DB.StorageType.Double:
            return tb, p
    return None, None


def arrange(doc, sheet, chosen, settings, gap=None, row_gap=None, rows=0, fit_width=False):
    """Lay the chosen viewports out in rows. Call inside a transaction.

    rows = 0: rows fill the title block's width (stepping over other viewports).
    rows = N: the views are split into N rows (the widest as narrow as possible);
    with fit_width the title block's width parameter is set so the sheet ends
    margin_mm left of them, the rows standing just left of the other viewports.

    Returns a dict: rows, outside (viewports under the title block), overlaps
    (viewports on other things of the sheet), width (old, new) of the title block
    in mm or None.
    """
    cfg = settings_of(settings)
    gap = cfg["gap"] if gap is None else gap
    row_gap = cfg["row_gap"] if row_gap is None else row_gap
    chosen = sorted(chosen, key=lambda vp: _natural(view_name(doc, vp)))
    chosen_ids = set(int(vp.Id.Value) for vp in chosen)
    obstacles = _obstacles(doc, sheet, chosen_ids)
    _set_titles(doc, chosen, cfg["title_gap"])
    items = _footprints(chosen)
    result = {"rows": 0, "outside": [], "overlaps": [], "width": None}

    area = _area(doc, sheet, cfg["margin"])
    if area is None:
        frames = reduce(lambda p, q: p.union(q), [f for _, f, _ in items])
        area = Box(frames.x0, frames.y0 - 1e6, frames.x0 + sum(f.x1 - f.x0 for _, f, _ in items) / 3.0, frames.y1)

    placed = []   # (item, x, base, height)
    if rows and rows > 0:
        groups = _split(items, rows, gap)
        widths = [sum(rel.x1 - rel.x0 for _, _, rel in g) + gap * (len(g) - 1) for g in groups]
        heights = [max(rel.y1 for _, _, rel in g) - min(rel.y0 for _, _, rel in g) for g in groups]
        block_w = max(widths)
        block_h = sum(heights) + row_gap * (len(groups) - 1)
        left = area.x0
        tb, param = _width_parameter(doc, sheet, cfg["width_parameter"]) if fit_width else (None, None)
        if param is not None:
            band = Box(area.x0 - 1e6, area.y1 - block_h, area.x1, area.y1)
            right = min([o.x0 for o in obstacles if o.y0 < band.y1 and band.y0 < o.y1] + [area.x1 + gap])
            left = right - gap - block_w
            old = param.AsDouble()
            new = old - ((left - cfg["margin"]) - (area.x0 - cfg["margin"]))
            if new > 0 and abs(new - old) > 0.5 / MM:
                param.Set(new)
                doc.Regenerate()
                result["width"] = (old * MM, new * MM)
        top = area.y1
        for group, height in zip(groups, heights):
            laid = _row_layout(group, left, top, gap, [], 1e9)
            xs, base, _ = laid
            for item, x in zip(group, xs):
                placed.append((item, x, base, height))
            top -= height + row_gap
        result["rows"] = len(groups)
    else:
        top, i = area.y1, 0
        while i < len(items):
            j = i + 1
            laid = _row_layout(items[i:j], area.x0, top, gap, obstacles, area.x1)
            if laid is None:   # even one view does not fit here: go down past what blocks it
                vp, frame, rel = items[i]
                top -= (rel.y1 - rel.y0) + row_gap
                if top < area.y0 - 1e5 / MM:
                    break
                continue
            while j < len(items):
                more = _row_layout(items[i:j + 1], area.x0, top, gap, obstacles, area.x1)
                if more is None:
                    break
                laid, j = more, j + 1
            xs, base, height = laid
            for item, x in zip(items[i:j], xs):
                placed.append((item, x, base, height))
            top -= height + row_gap
            i = j
            result["rows"] += 1
        result["outside"].extend(vp for vp, _, _ in items[i:])

    for item, x, base, height in placed:
        _put(item, x, base)
        vp, _, rel = item
        box = Box(x, base + rel.y0, x + rel.x1 - rel.x0, base + rel.y1)
        if box.y0 < area.y0 - 1e-6:
            result["outside"].append(vp)
        elif any(box.hits(o, 0) for o in obstacles):
            result["overlaps"].append(vp)
    if cfg["renumber"]:
        _renumber(doc, sheet, chosen)
    return result
