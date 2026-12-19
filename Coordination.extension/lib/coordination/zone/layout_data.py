# -*- coding: utf-8 -*-
"""Propose Layout, step 1: reads one corridor from Revit into plain numbers (mm) for zone/layout.py. Read-only.

The frame of the corridor: s - along it, y - across it from its wall (0 .. width), z - model height.
mains     - the services along the corridor: straight pieces {s0, s1, y (centre), z (bottom), w, h} with insulation
obstacles - boxes {s0, s1, y0, y1, z0, z1, kind, owner, id, label}: what a main must go around
            device (heads, terminals, equipment, dampers), riser (a drop to a device, a riser of another network),
            duct_branch, other (a service joined to no main). owner: number of the main it belongs to.
            Pipe branches are no obstacles: they are rebuilt with their main up to the anchor in the room.
slabs     - bottom faces of floors and beams of the links, ceilings - top faces: {polygon, z}
"""
from pyrevit import DB

from coordination.clash import core as gc
from coordination.zone import checks, report, runs, zoning
from coordination.zone import geometry as g

STRUCTURE = (DB.BuiltInCategory.OST_Floors, DB.BuiltInCategory.OST_StructuralFraming)


def _mm(value):
    return round(gc.to_mm(value), 1)


class Frame(object):
    """Model coordinates (feet) -> along / across the corridor (mm)."""

    def __init__(self, polygon):
        u = g.longest_direction(polygon)
        if u[0] < -1e-6 or (abs(u[0]) <= 1e-6 and u[1] < 0):
            u = (-u[0], -u[1])
        self.u = u
        self.origin = (0.0, 0.0)
        points = [g.local(p, self.origin, u) for p in polygon]
        s0, y0 = min(p[0] for p in points), min(p[1] for p in points)
        self.origin = (s0 * u[0] - y0 * u[1], s0 * u[1] + y0 * u[0])

    def point(self, p):
        along, across = g.local(p, self.origin, self.u)
        return _mm(along), _mm(across)

    def model(self, s, y):
        """Back to the model (feet)."""
        s, y = gc.to_ft(s), gc.to_ft(y)
        return (self.origin[0] + s * self.u[0] - y * self.u[1], self.origin[1] + s * self.u[1] + y * self.u[0])


def _box(item, frame):
    """Box of a segment / part in the frame: s0, s1, y0, y1, z0, z1 (mm)."""
    if isinstance(item, runs.Segment):
        points = [frame.point(item.p0), frame.point(item.p1)]
        z0, z1 = _mm(min(item.p0[2], item.p1[2])), _mm(max(item.p0[2], item.p1[2]))
        w, h = _mm(item.half_w), _mm(item.half_h)
        if item.dir is None:   # vertical
            ds, dy, dz = w, w, 0.0
        else:
            c, s = g.dot(item.dir, frame.u), item.dir[0] * frame.u[1] - item.dir[1] * frame.u[0]
            ds, dy, dz = abs(s) * w, abs(c) * w, h
    else:
        points = [frame.point((x, y)) for x in (item.lo[0], item.hi[0]) for y in (item.lo[1], item.hi[1])]
        z0, z1, ds, dy, dz = _mm(item.lo[2]), _mm(item.hi[2]), 0.0, 0.0, 0.0
    return {"s0": min(p[0] for p in points) - ds, "s1": max(p[0] for p in points) + ds,
            "y0": min(p[1] for p in points) - dy, "y1": max(p[1] for p in points) + dy, "z0": z0 - dz, "z1": z1 + dz}


def _body(model, part, frame):
    """The box of the real body of a fitting / device: the box of its family may be much bigger (a diffuser with its
    symbol reaches 900 mm further than its body)."""
    solids = [gc.solid_box(s) for s in gc.element_solids(model.doc.GetElement(gc.make_id(part.id)))]
    if not solids:
        return _box(part, frame)
    whole = solids[0]
    for s in solids[1:]:
        whole = whole.union(s)
    points = [frame.point((p.X, p.Y)) for p in whole.corners()]
    return {"s0": min(p[0] for p in points), "s1": max(p[0] for p in points), "y0": min(p[1] for p in points),
            "y1": max(p[1] for p in points), "z0": _mm(whole.lo.Z), "z1": _mm(whole.hi.Z)}


def _slices(item, frame):
    """Boxes of the pieces (about 50 mm) of an inclined segment: its whole box would be much bigger than it. None for
    a horizontal, vertical or any other element."""
    if not isinstance(item, runs.Segment) or item.horizontal or item.dir is None:
        return None
    count = max(1, int(_mm(item.plan_length) / 50))
    if count == 1:
        return None
    run, rise = item.plan_length, abs(item.p1[2] - item.p0[2])
    thick = _mm(item.half_h) * (run * run + rise * rise) ** 0.5 / run   # half its height measured straight up
    c = abs(g.dot(item.dir, frame.u))
    w = _mm(item.half_w)
    result = []
    for n in range(count):
        a, b = item.at(float(n) / count), item.at(float(n + 1) / count)
        (s0, y0), (s1, y1) = frame.point(a), frame.point(b)
        ds, dy = (1 - c * c) ** 0.5 * w, c * w
        result.append({"s0": min(s0, s1) - ds, "s1": max(s0, s1) + ds, "y0": min(y0, y1) - dy, "y1": max(y0, y1) + dy,
                       "z0": _mm(min(a[2], b[2])) - thick, "z1": _mm(max(a[2], b[2])) + thick})
    return result


def _main(run, frame, branches):
    pieces = []
    for s in run.segments:
        b = _box(s, frame)
        a, c = frame.point(s.p0), frame.point(s.p1)
        pieces.append({"id": s.id, "s0": min(a[0], c[0]), "s1": max(a[0], c[0]), "y": (a[1] + c[1]) / 2.0,
                       "z": round((b["z0"] + b["z1"]) / 2.0 - _mm(s.half_h), 1),
                       "w": 2 * _mm(s.half_w), "h": 2 * _mm(s.half_h), "size": s.size})
    return {"number": run.number, "category": run.category, "system": run.system, "label": run.label(),
            "pieces": sorted(pieces, key=lambda p: p["s0"]),
            "branches": [b for b in branches if b["main"] == run.number]}


def _entry(model, branch, frame, width):
    """[s, y, z]: where the branch goes through the corridor wall now. This point stays. None: it ends inside."""
    for i in branch.ids:
        item = model.item(i)
        if not isinstance(item, runs.Segment):
            continue
        a, b = frame.point(item.p0), frame.point(item.p1)
        for wall in (0.0, width):
            if (a[1] - wall) * (b[1] - wall) < 0:
                t = (wall - a[1]) / (b[1] - a[1])
                return [a[0] + t * (b[0] - a[0]), wall, _mm(item.at(t)[2])]
    return None


def _branches(model, found, frame, width):
    """Where each branch leaves its main and to which side: {main, number, s, d (mm, its height), side (1 / -1 / 0),
    entry (the point in the wall), anchor (the point in the room)}."""
    result = []
    for branch in found:
        item = next((model.item(i) for i in branch.ids if isinstance(model.item(i), runs.Segment)), None)
        if item is None:
            continue
        far = max((frame.point(p)[1] for i in branch.ids for p in model.item(i).ends()),
                  key=lambda y: max(-y, y - width))
        result.append({"main": branch.main.number, "number": branch.number, "s": frame.point(item.p0)[0],
                       "entry": _entry(model, branch, frame, width), "label": branch.label(),
                       "d": 2 * _mm(item.half_h), "ids": branch.ids,
                       "target": branch.target.title() if branch.target is not None else None,
                       "anchor": list(frame.point(branch.anchor_point)) + [_mm(branch.anchor_point[2])]
                       if branch.anchor_point else None, "side": -1 if far < 0 else 1 if far > width else 0})
    return result


def _kind(item, devices, domain):
    """The kind of an obstacle, None for what is rebuilt with its main (pipe branches)."""
    if isinstance(item, runs.Part) and item.kind == u"other":
        return u"device"
    if domain == u"Ducts":
        return u"device" if isinstance(item, runs.Part) and item.kind == u"accessory" else u"duct_branch"
    if isinstance(item, runs.Segment) and not item.horizontal:
        p = item.mid()
        if any(d.domain == domain and d.lo[0] <= p[0] <= d.hi[0] and d.lo[1] <= p[1] <= d.hi[1] for d in devices):
            return u"riser"   # the drop to a device stays where the device is
    return None


def _inside(box, length, width):
    return box["s1"] > 0 and box["s0"] < length and box["y1"] > 0 and box["y0"] < width


def _obstacles(model, mains, found, frame, length, width):
    in_mains = set()
    for run in mains:
        in_mains |= run.all_ids() | run.continuation
    owner = {}
    for branch in found:
        for i in branch.ids:
            owner.setdefault(i, branch.main.number)
    items = model.segments() + model.parts()
    devices = [i for i in items if isinstance(i, runs.Part) and i.kind == u"other"]
    result = []
    for item in items:
        if item.id in in_mains:
            continue
        if item.id in owner:
            kind = _kind(item, devices, item.domain)
        else:
            kind = u"riser" if isinstance(item, runs.Segment) and not item.horizontal else u"other"
        if kind is None:
            continue
        box = _box(item, frame)
        if not _inside(box, length, width):
            continue
        if isinstance(item, runs.Part):
            box = _body(model, item, frame)
            if not _inside(box, length, width):
                continue
        for piece in _slices(item, frame) or [box]:
            result.append(dict(piece, kind=kind, owner=owner.get(item.id), id=item.id, label=checks._label(item)))
    return result


def _faces(link, box, frame):
    """Bottom faces of the floors and beams of a link over the corridor: [{polygon (s, y), z}]."""
    transform = link.GetTotalTransform()
    result = []
    for category in STRUCTURE:
        for element in DB.FilteredElementCollector(link.GetLinkDocument()).OfCategory(category) \
                .WhereElementIsNotElementType().WherePasses(DB.BoundingBoxIntersectsFilter(box.to_outline(transform))):
            for solid in gc.element_solids(element, transform):
                for face in solid.Faces:
                    if not isinstance(face, DB.PlanarFace) or face.FaceNormal.Z > -0.9 or \
                            not box.lo.Z <= face.Origin.Z <= box.hi.Z:
                        continue
                    loops = [zoning._loop(list(loop)) for loop in face.GetEdgesAsCurveLoops()]
                    outline = max([p for p in loops if len(p) >= 3], key=g.area)
                    result.append({"polygon": [frame.point(p) for p in outline], "z": _mm(face.Origin.Z)})
    return result


def read(doc, choices, progress=None):
    """choices: as for Check Zone Rules (box, arch_link, networks) + slab_links. Returns a list, one per corridor."""
    cfg = report.settings()
    area = report.area_of(choices)
    link = doc.GetElement(gc.make_id(choices["arch_link"])) if choices.get("arch_link") else None

    def step(text, value):
        if progress is not None:
            progress(text, value, 4)

    step(u"Мережі", 1)
    model = runs.Model(doc, area, choices["networks"], cfg)
    all_runs = runs.build_runs(model, cfg)
    step(u"Зони, головні й відводи", 2)
    zones, ceilings, _ = report._zones(doc, link, area, choices, cfg)
    zoning.classify(zones, lambda z: runs.long_runs(z, all_runs, cfg), zoning.load_overrides(doc.Title), cfg)
    mains = runs.assign_mains([z for z in zones if z.kind == zoning.CORRIDOR], all_runs, cfg)
    found = runs.find_branches(model, mains, zones, cfg, report.rooms_around(link, area, cfg))
    step(u"Плита, балки, стеля", 3)
    result = []
    for zone in [z for z in zones if z.mains]:
        frame = Frame(zone.polygon)
        points = [frame.point(p) for p in zone.polygon]
        length, width = max(p[0] for p in points), max(p[1] for p in points)
        branches = _branches(model, found, frame, width)
        lo, hi = zone.box()
        box = gc.Box(DB.XYZ(lo[0], lo[1], lo[2] + gc.to_ft(1500)), DB.XYZ(hi[0], hi[1], hi[2] + gc.to_ft(1000)))
        slabs = {}
        for li in gc.loaded_links(doc):
            faces = _faces(li, box, frame)
            if faces:
                slabs[u"%d" % gc.id_int(li.Id)] = {"title": li.GetLinkDocument().Title, "faces": faces}
        mine = [r for r in mains if r.zone is zone]
        result.append({
            "title": zone.title(), "length": length, "width": width, "polygon": points,
            "origin": list(frame.origin), "u": list(frame.u), "z": [_mm(zone.z_lo), _mm(zone.z_hi)],
            "mains": [_main(r, frame, branches) for r in mine],
            "obstacles": _obstacles(model, mine, found, frame, length, width),
            "ceilings": [{"polygon": [frame.point(p) for p in c.polygon], "z": _mm(c.z)} for c in ceilings
                         if zone.z_lo <= c.z <= zone.z_hi and g.polygon_gap(c.polygon, zone.polygon) <= 0],
            "slabs": slabs})
    return result
