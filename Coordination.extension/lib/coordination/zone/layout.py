# -*- coding: utf-8 -*-
"""Corridor layout, step 2: places the mains of a corridor in its cross section. Plain numbers (mm), no Revit.

1. cells()  - the corridor is cut where the section changes: a main starts, ends or changes, a crossing duct, a device,
              the slab or the ceiling changes.
2. solve()  - one section: the mains get their places one by one (ducts, trays, sprinkler, water, gas). Each main has a few
              candidate places (where it is now, beside / under / over what is there); the cheapest variants are kept
              at each step (a beam search), so a bad first choice can still lose to another one. The pipes that move
              go to one level, as a group.
3. propose() - first one section with the obstacles of the whole corridor: what fits there fits everywhere, so every main
              gets one straight lane. A cell where the lanes do not fit is solved by itself, close to the lanes.
              Equal cells get the same solution. Neighbour cells with the same solution become one segment.
A rect is (y0, y1, z0, z1). A place is {"y" (centre), "z" (bottom), "w", "h", "how"}; how: stay / move / resize / none.
"""
import math


def overlap(a0, a1, b0, b1):
    return min(a1, b1) - max(a0, b0)


def rect(place):
    return (place["y"] - place["w"] / 2.0, place["y"] + place["w"] / 2.0, place["z"], place["z"] + place["h"])


def gaps(a, b):
    """Free space between two rects sideways and in height (negative: they overlap that way)."""
    return -overlap(a[0], a[1], b[0], b[1]), -overlap(a[2], a[3], b[2], b[3])


# ---------------------------------------------------------------- cells

def lines_of(main, cfg):
    """The pieces of a main joined over couplings: a new line starts only where the section changes."""
    result = []
    for p in main["pieces"]:
        p = dict(p)
        last = result[-1] if result else None
        if last is not None and p["s0"] - last["s1"] <= cfg["joint_mm"]:
            if all(abs(p[k] - last[k]) <= 5 for k in ("y", "z", "w", "h")):
                last["s1"] = max(last["s1"], p["s1"])
                continue
            middle = (last["s1"] + p["s0"]) / 2.0   # the transition between two sizes
            last["s1"] = p["s0"] = middle
        result.append(p)
    return result


def contains(polygon, p):
    inside = False
    for i in range(len(polygon)):
        (x1, y1), (x2, y2) = polygon[i - 1], polygon[i]
        if (y1 > p[1]) != (y2 > p[1]) and p[0] < x1 + (p[1] - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


def heights(faces, s, width, pick):
    """[(y, height)] every 50 mm across the corridor: pick (max / min) of the faces over / under that point."""
    result = []
    y = 25.0
    while y < width:
        found = [f["z"] for f in faces if contains(f["polygon"], (s, y))]
        if found:
            result.append((y, pick(found)))
        y += 50.0
    return result


def merge_trays(items, cfg):
    """Trays side by side are one bank and move together."""
    trays = sorted([i for i in items if i["kind"] == u"tray"], key=lambda i: i["y"])
    banks = []
    for t in trays:
        last = banks[-1] if banks else None
        if last is not None and gaps(rect(last), rect(t))[0] <= cfg["tray_bank_gap_mm"] and \
                gaps(rect(last), rect(t))[1] < 0:
            a, b = rect(last), rect(t)
            y0, y1, z0, z1 = min(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), max(a[3], b[3])
            last.update({"y": (y0 + y1) / 2.0, "z": z0, "w": y1 - y0, "h": z1 - z0,
                         "numbers": last["numbers"] + t["numbers"], "label": last["label"] + u" + " + t["size"]})
        else:
            banks.append(dict(t))
    return [i for i in items if i["kind"] != u"tray"] + banks


def order(item, cfg):
    """Ducts, trays, then pipes by pipe_order; in one group the bigger first. Not by the number of the main: it depends
    on the checked box."""
    group = 0 if item["kind"] == u"duct" else 1
    if item["kind"] == u"pipe":
        group = 2 + next((n for n, words in enumerate(cfg["pipe_order"])
                          if any(w.lower() in item["system"].lower() for w in words)), len(cfg["pipe_order"]))
    return group, -round(item["w"] * item["h"]), round(item["y"])


def cells(corridor, slab_faces, cfg):
    """The corridor cut into cells: {s0, s1, items (the mains), obstacles, ceiling, slab, width}."""
    lines = dict((m["number"], lines_of(m, cfg)) for m in corridor["mains"])
    cuts = [0.0, corridor["length"]]
    for pieces in lines.values():
        cuts += [v for p in pieces for v in (p["s0"], p["s1"])]
    cuts += [o[k] for o in corridor["obstacles"] for k in ("s0", "s1")]
    cuts += [p[0] for f in slab_faces + corridor["ceilings"] for p in f["polygon"]]
    kept = [0.0]
    for c in sorted(cuts):
        if c - kept[-1] >= cfg["min_segment_mm"] and corridor["length"] - c >= cfg["min_segment_mm"]:
            kept.append(c)
    kept.append(corridor["length"])
    result = []
    for s0, s1 in zip(kept, kept[1:]):
        items = []
        for m in corridor["mains"]:
            here = [p for p in lines[m["number"]] if overlap(p["s0"], p["s1"], s0, s1) > 1]
            if not here:
                continue
            p = max(here, key=lambda q: overlap(q["s0"], q["s1"], s0, s1))
            items.append({"numbers": [m["number"]], "label": m["label"], "system": m["system"], "size": p["size"],
                          "kind": {u"Ducts": u"duct", u"Cable Trays": u"tray"}.get(m["category"], u"pipe"),
                          "y": p["y"], "z": p["z"], "w": p["w"], "h": p["h"]})
        result.append(_cell(s0, s1, items, [o for o in corridor["obstacles"] if overlap(o["s0"], o["s1"], s0, s1) > 1],
                            corridor, slab_faces, cfg))
    return result


def _cell(s0, s1, items, obstacles, corridor, slab_faces, cfg):
    width, middle = corridor["width"], (s0 + s1) / 2.0
    ceiling = heights(corridor["ceilings"], middle, width, max)
    slab = heights(slab_faces, middle, width, min)
    floor = max(z for _, z in ceiling) if ceiling else corridor["z"][0]
    slab = [(y, z) for y, z in slab if z > floor]
    top = max(z for _, z in slab) if slab else corridor["z"][1]
    pipes = [i["numbers"][0] for i in items if i["kind"] == u"pipe"]
    # the drop of a pipe to a head is built again with its pipe: only its lower part is sure to stay
    stays = floor + cfg["ceiling_gap_min_mm"] - cfg["cross_gap_mm"] / 2.0
    obstacles = [dict(o, z1=min(o["z1"], stays)) if o["kind"] == u"riser" and o["owner"] in pipes and o["z0"] < stays else o
                 for o in obstacles]
    for y, z in slab:   # a beam or a lower slab over a part of the width
        if z < top - 1:
            obstacles.append({"kind": u"beam", "owner": None, "label": u"Балка / нижча плита", "id": None,
                              "y0": y - 25, "y1": y + 25, "z0": z, "z1": top})
    items = merge_trays(items, cfg)
    items.sort(key=lambda i: order(i, cfg))
    return {"s0": s0, "s1": s1, "items": items, "obstacles": obstacles, "ceiling": floor, "slab": top,
            "has_ceiling": bool(ceiling), "has_slab": bool(slab), "width": width}


# ---------------------------------------------------------------- one section

def free_corners(tray, cell, cfg):
    """Bottom corners (y, z) of a tray bank that are not by a wall: the side the electricians use."""
    y0, y1, z0, _ = rect(tray)
    return [(y, z0) for y, wall in ((y0, y0), (y1, cell["width"] - y1)) if wall > cfg["tray_wall_mm"]]


def alone(item, place, cell, cfg):
    """(cost, what is wrong) of a place by itself: walls, ceiling (Z1, Z5), slab, obstacles. wrong is a text or None."""
    cost, price = 0.0, cfg["cost"]
    y0, y1, z0, z1 = r = rect(place)
    still = place["how"] == u"stay"   # what is built already stands at the wall and the slab as it is
    wall = 0 if item["kind"] == u"tray" or still else cfg["wall_gap_mm"]
    if y0 < wall - 1 or y1 > cell["width"] - wall + 1:
        return cost, u"виходить за стіну"
    if z1 > cell["slab"] - (0 if still else cfg["slab_gap_mm"]) + 1:
        return cost, u"упирається в плиту"
    over = z0 - cell["ceiling"]
    if item["kind"] == u"tray":
        if over < cfg["below_tray_mm"] - 1:
            return cost, u"під лотком до стелі %d мм" % over
        if cell["slab"] - z1 < cfg["above_tray_parallel_mm"] - 1:   # the electricians lay the cables from above
            return cost, u"над лотком до плити %d мм" % (cell["slab"] - z1)
    elif over < cfg["ceiling_gap_mm"] - 1:
        if over >= cfg["ceiling_gap_min_mm"] - 1:
            cost += price["below_rule"]
        elif min(y0, cell["width"] - y1) <= cfg["side_tolerance_mm"] and over >= cfg["side_gap_min_mm"] - 1:
            cost += price["edge"]
        else:
            return cost, u"над стелею %d мм" % over
    for o in cell["obstacles"]:
        if o["owner"] in item["numbers"]:
            if not still and o["kind"] == u"riser" and \
                    5 < abs((o["y0"] + o["y1"]) / 2.0 - place["y"]) < cfg["min_offset_mm"]:
                cost += price["short_step"]   # its own drop to a head: hard to build with two elbows
            continue
        side, up = gaps(r, (o["y0"], o["y1"], o["z0"], o["z1"]))
        if max(side, up) < -5:   # 5 mm: noise of the model
            if still and item["kind"] != u"pipe" and o["kind"] != u"beam":
                cost += price["local"]   # it crosses already now: the branch goes round the duct / tray, not the other way
                continue
            return cost, u"перетинає: %s [%s]" % (o["label"], o["id"])
        if max(side, up) < cfg["cross_gap_mm"]:
            cost += price["touch"]
    return cost, None


def together(a, pa, b, pb, cell, cfg):
    """(cost, what is wrong) of two mains side by side: the gap (50), Z2-Z5."""
    ra, rb = rect(pa), rect(pb)
    side, up = gaps(ra, rb)
    if max(side, up) < cfg["parallel_gap_mm"] - 1:
        return 0.0, u"до «%s» %d мм" % (b["label"], max(side, up))
    for low, high in cfg.get("sides", []):   # wanted by the branches: this main nearer to the wall 0 than that one
        for one, two, p, q in ((a, b, pa, pb), (b, a, pb, pa)):
            if low in one["numbers"] and high in two["numbers"] and p["y"] > q["y"]:
                return 0.0, u"відводи не проходять повз «%s»" % b["label"]
    kinds = (a["kind"], b["kind"])
    if kinds == (u"pipe", u"pipe") and abs(pa["y"] - pb["y"]) < cfg["pair_distance_mm"] and abs(pa["z"] - pb["z"]) > 1:
        return 0.0, u"Z3: низ не на одному рівні з «%s»" % b["label"]
    if kinds == (u"pipe", u"pipe") and abs(pa["z"] - pb["z"]) > 1 and abs(pa["y"] - pb["y"]) < 2 * cfg["pair_distance_mm"]:
        return cfg["cost"]["level"], None   # a bit further apart: one level is still better
    if (a["kind"] == u"tray") == (b["kind"] == u"tray"):
        return 0.0, None
    tray, service = (pa, rb) if a["kind"] == u"tray" else (pb, ra)
    t = rect(tray)
    if side < 0:   # over or under the tray
        if service[2] >= t[3]:
            if up < cfg["above_tray_parallel_min_mm"] - 1:
                return 0.0, u"Z4: над лотком %d мм" % up
            return (cfg["cost"]["below_rule"] if up < cfg["above_tray_parallel_mm"] - 1 else 0.0), None
        if up < cfg["below_tray_mm"] - 1:
            return 0.0, u"Z5: під лотком %d мм" % up
    for y, z in free_corners(tray, cell, cfg):
        d = math.hypot(max(service[0] - y, 0, y - service[1]), max(service[2] - z, 0, z - service[3]))
        if d < cfg["tray_access_mm"] - 1:
            return 0.0, u"Z2: до кута лотка %d мм" % d
    return 0.0, None


def flatter(item, cfg):
    """Other sizes of a duct: lower, the same area, not flatter than duct_max_ratio."""
    result, h = [], item["h"] - 50
    while h >= 100:
        w = math.ceil(item["w"] * item["h"] / h / 50.0) * 50
        if w <= cfg["duct_max_ratio"] * h:
            result.append((w, h))
        h -= 50
    return result


def candidates(item, placed, cell, lane, resize, level, cfg):
    """The places to try: now, the lane, then beside / under / over the walls, the other mains and the obstacles."""
    now = {"y": item["y"], "z": item["z"], "w": item["w"], "h": item["h"], "how": u"stay"}
    result = [now]
    if item["kind"] != u"pipe" and not resize:   # ducts and trays move only when the pipes alone do not solve it
        return result
    gap, others = cfg["parallel_gap_mm"], [rect(p) for _, p in placed]
    blocks = [(o["y0"], o["y1"], o["z0"], o["z1"]) for o in cell["obstacles"] if o["owner"] not in item["numbers"]]
    blocks = sorted(set(tuple(round(v) for v in b) for b in blocks))
    sizes = [(item["w"], item["h"], u"move")]
    if resize and item["kind"] == u"duct":
        sizes += [(w, h, u"resize") for w, h in flatter(item, cfg)]
    for w, h, how in sizes:
        left = [cfg["wall_gap_mm"]] + [r[1] + gap for r in others] + [b[1] for b in blocks]
        right = [cell["width"] - cfg["wall_gap_mm"]] + [r[0] - gap for r in others] + [b[0] for b in blocks]
        for other, p in placed:
            if other["kind"] == u"tray":
                for y, _ in free_corners(p, cell, cfg):
                    left.append(y + cfg["tray_access_mm"])
                    right.append(y - cfg["tray_access_mm"])
        ys = [item["y"]] + [v + w / 2.0 for v in left] + [v - w / 2.0 for v in right]
        zs = [item["z"], cell["ceiling"] + cfg["ceiling_gap_mm"], cell["ceiling"] + cfg["ceiling_gap_min_mm"],
              cell["slab"] - cfg["slab_gap_mm"] - h] + [p["z"] for _, p in placed] + [b[2] - h for b in blocks]
        zs += [r[3] + (cfg["above_tray_parallel_mm"] if o["kind"] == u"tray" else gap) for (o, _), r in zip(placed, others)]
        zs += [r[2] - h - gap for r in others]
        if level is not None and item["kind"] == u"pipe":
            zs = [level]
        if lane is not None and lane["how"] != u"stay":
            ys.append(lane["y"])
            zs.append(lane["z"])
        reach = cfg["max_shift_mm"] if item["kind"] == u"pipe" else cell["width"]   # not to the other side
        ys = sorted(set(round(y, 1) for y in ys if 0 <= y - w / 2.0 and y + w / 2.0 <= cell["width"]
                        and abs(y - item["y"]) <= reach))
        zs = sorted(set(round(z, 1) for z in zs if cell["ceiling"] < z <= cell["slab"] - h + 1))
        result += [{"y": y, "z": z, "w": w, "h": h, "how": how} for y in ys for z in zs]
    return result


def price_of(item, place, lane, cfg):
    """What the change itself costs."""
    price, cost = cfg["cost"], 0.0
    if place["how"] != u"stay":
        cost += price[item["kind"]] + price["per_metre"] * (
            abs(place["y"] - item["y"]) + abs(place["z"] - item["z"])) / 1000.0
        if place["how"] == u"resize":
            cost += price["resize"]
    if lane is not None and not same_lane(item, place, lane):
        cost += price["off_lane"]
        if u"stay" not in (lane["how"], place["how"]):
            cost += price["off_lane_per_metre"] * (
                abs(place["y"] - lane["y"]) + abs(place["z"] - lane["z"])) / 1000.0
    return cost


def same_lane(item, place, lane):
    if lane["how"] in (u"stay", u"none") or place["how"] == u"stay":
        return lane["how"] == place["how"] or (abs(place["y"] - lane["y"]) < 1 and abs(place["z"] - lane["z"]) < 1)
    return abs(place["y"] - lane["y"]) < 1 and abs(place["z"] - lane["z"]) < 1


def solve(cell, lanes, cfg, resize=False):
    """[(item, place)] of the cheapest variant and its cost. lanes: {first number of the main: place} or {}.
    All pipes that move go to one level (Z3): every likely level is tried, then any mix of levels. With lanes the level
    is already known."""
    pipes = [i for i in cell["items"] if i["kind"] == u"pipe"]
    levels = [lanes[i["numbers"][0]]["z"] for i in pipes if lanes.get(i["numbers"][0], {}).get("how") == u"move"]
    if not levels:
        levels = [cell["ceiling"] + cfg["ceiling_gap_mm"], cell["ceiling"] + cfg["ceiling_gap_min_mm"]] + \
            [i["z"] for i in pipes]
    levels = sorted(set(round(z, 1) for z in levels if z - cell["ceiling"] >= cfg["ceiling_gap_min_mm"] - 1))
    best = None
    for level in levels + [None]:
        if level is None and best is not None and (resize or best[1] < cfg["cost"]["no_place"]):
            break   # the free mix only when one level does not work, and not when ducts may move too (too much to try)
        found = solve_at(cell, lanes, level, resize, cfg)
        if best is None or found[1] < best[1]:
            best = found
        if lanes and len(found[0]) == len(cell["items"]) and \
                all(same_lane(i, p, lanes.get(i["numbers"][0], p)) for i, p in found[0]):
            return found   # every main is in its lane
    return best


def solve_at(cell, lanes, level, resize, cfg):
    """The beam search with the moved pipes at one level (None: at any)."""
    states = [(0.0, [])]
    pairs, keys = {}, {}   # two places together are the same question in many variants too
    for item in cell["items"]:
        lane = lanes.get(item["numbers"][0])
        following = []
        checked = {}   # the place by itself is the same question in every variant
        for cost, placed in states:
            options = []
            tries = [(price_of(item, place, lane, cfg), n, place) for n, place in
                     enumerate(candidates(item, placed, cell, lane, resize, level, cfg))]
            for extra, _, place in sorted(tries):   # the cheapest changes first
                if len(options) >= cfg["beam_options"]:
                    break
                key = (place["y"], place["z"], place["w"], place["h"], place["how"] == u"stay")
                keys[id(place)] = (item["numbers"][0], key)
                if key not in checked:
                    checked[key] = alone(item, place, cell, cfg)
                more, wrong = checked[key]
                extra += more
                for other, p in placed:
                    if wrong is not None:
                        break
                    pair = (keys[id(place)], keys[id(p)])
                    if pair not in pairs:
                        pairs[pair] = together(item, place, other, p, cell, cfg)
                    more, wrong = pairs[pair]
                    extra += more
                if wrong is None:
                    options.append((cost + extra, placed + [(item, place)]))
            # no place: it stays where it is and is listed for a separate look; the next ones do not see it
            options.append((cost + cfg["cost"]["no_place"], placed))
            following += options
        following.sort(key=lambda o: o[0])
        states = following[:cfg["beam_tight"] if resize else cfg["beam"]]
    return states[0][1], states[0][0]


def in_lanes(cell, lanes, cfg):
    """[(item, place)] with every main in its lane, None when that does not fit this cell."""
    placed = []
    for item in cell["items"]:
        lane = lanes.get(item["numbers"][0])
        if lane is None:
            return None
        place = {"y": item["y"], "z": item["z"], "w": item["w"], "h": item["h"], "how": u"stay"}
        if lane["how"] != u"stay":
            place.update({"y": lane["y"], "z": lane["z"], "how": u"move"})
        if alone(item, place, cell, cfg)[1] is not None or \
                any(together(item, place, other, p, cell, cfg)[1] is not None for other, p in placed):
            return None
        placed.append((item, place))
    return placed


def solve_or_resize(cell, lanes, cfg):
    """Pipes first; ducts and trays move or get flatter (also the crossing branches) only when something has no place."""
    placed = in_lanes(cell, lanes, cfg)
    if placed is not None:
        return placed, 0.0, cell, False
    placed, cost = solve(cell, lanes, cfg)
    if cost < cfg["cost"]["no_place"]:
        return placed, cost, cell, False
    flat = dict(cell, obstacles=[_flat_branch(o, cfg) for o in cell["obstacles"]])
    placed2, cost2 = solve(flat, lanes, cfg, True)
    # counted in whole mains without a place: a flatter duct must really help
    if int(cost2 / cfg["cost"]["no_place"]) < int(cost / cfg["cost"]["no_place"]):
        return placed2, cost2, flat, True
    return placed, cost, cell, False


def _flat_branch(o, cfg):
    """A crossing duct branch made flatter: its bottom goes up, its top stays, the width along the corridor grows."""
    if o["kind"] != u"duct_branch":
        return o
    size = min(o["s1"] - o["s0"], o["z1"] - o["z0"])
    sizes = flatter({"w": size, "h": size}, cfg)
    if not sizes:
        return o
    w, h = sizes[-1]
    grow = (w - size) / 2.0
    return dict(o, z0=o["z0"] + size - h, s0=o["s0"] - grow, s1=o["s1"] + grow, flat=[size, w, h])


def flat_variants(corridor, slab_faces, now, cfg):
    """What is in the way most: [(how much cheaper than now the section gets, main, the corridor with the branches of
    this duct made flatter, its section solved)], the best first. Only what makes it better. now: cost of the proposal."""
    result = []
    for m in corridor["mains"]:
        if m["category"] != u"Ducts":
            continue
        changed = dict(corridor, obstacles=[_flat_branch(o, cfg) if o["owner"] == m["number"] else o
                                            for o in corridor["obstacles"]])
        if any("flat" in o for o in changed["obstacles"]):
            solved = solve(whole(cells(changed, slab_faces, cfg), cfg), {}, cfg)
            if now - solved[1] >= cfg["variant_gain"]:
                result.append((now - solved[1], m, changed, solved))
    return sorted(result, key=lambda r: -r[0])


# ---------------------------------------------------------------- the whole corridor

def whole(parts, cfg):
    """One section with everything of the corridor: the biggest envelope of every main, all the obstacles."""
    items = {}
    for cell in parts:
        for i in cell["items"]:
            key = i["numbers"][0]
            if key not in items:
                items[key] = dict(i)
                continue
            a, b = rect(items[key]), rect(i)
            y0, y1, z0, z1 = min(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), max(a[3], b[3])
            items[key].update({"y": (y0 + y1) / 2.0, "z": z0, "w": y1 - y0, "h": z1 - z0})
    seen, obstacles = set(), []
    for cell in parts:
        for o in cell["obstacles"]:
            key = (o["id"], round(o["y0"]), round(o["z0"]))
            if key not in seen:
                seen.add(key)
                obstacles.append(o)
    return dict(parts[0], items=sorted(items.values(), key=lambda i: order(i, cfg)),
                obstacles=obstacles, ceiling=max(c["ceiling"] for c in parts), slab=min(c["slab"] for c in parts))


def _signature(cell):
    """Equal for cells of the same shape (the same main and what is around it), to 5 mm."""
    def r(v):
        return int(round(v / 5.0))
    return (r(cell["ceiling"]), r(cell["slab"]),
            tuple((tuple(i["numbers"]), r(i["y"]), r(i["z"]), r(i["w"]), r(i["h"])) for i in cell["items"]),
            tuple(sorted(set((o["owner"], r(o["y0"]), r(o["y1"]), r(o["z0"]), r(o["z1"])) for o in cell["obstacles"]),
                         key=str)))


def propose(corridor, slab_faces, cfg, solved_whole=None):
    """{"segments": [...], "lanes": {number: place}, "one_lane": True when the lanes fit the whole corridor}."""
    parts = cells(corridor, slab_faces, cfg)
    placed, cost = solved_whole or solve(whole(parts, cfg), {}, cfg)
    lanes = dict((i["numbers"][0], p) for i, p in placed)
    known, solved = _solve_cells(parts, lanes, cfg)
    missing = set(i["numbers"][0] for c in parts for i in c["items"]) - set(lanes)
    if missing:   # no place free all the way: the lane is the place it has over the biggest length, with detours
        lanes.update(_usual(parts, solved, missing))
        known, solved = _solve_cells(parts, lanes, cfg)
    return {"segments": segments_of(parts, solved, cfg), "lanes": lanes, "cost": cost,
            "one_lane": cost < cfg["cost"]["no_place"], "shapes": len(known), "cells": len(parts)}


def segments_of(parts, solved, cfg):
    """The cells with the places of their mains, equal neighbours joined. solved: [([(item, place)], cost, cell, flat)]."""
    segments = []
    for cell, (placed, _, used, flat) in zip(parts, solved):
        # the places found in an equal cell, with the mains of this one
        places = dict((i["numbers"][0], p) for i, p in placed)
        segment = {"s0": cell["s0"], "s1": cell["s1"], "ceiling": cell["ceiling"], "slab": cell["slab"],
                   "has_ceiling": cell["has_ceiling"], "has_slab": cell["has_slab"], "width": cell["width"],
                   "obstacles": used["obstacles"], "flat_branches": flat,
                   "items": [dict(i, place=places.get(i["numbers"][0]) or dict(
                       y=i["y"], z=i["z"], w=i["w"], h=i["h"], how=u"none")) for i in cell["items"]]}
        segment["why"] = _why(segment, cfg)
        if segments and _same(segments[-1], segment):
            _join(segments[-1], segment)
        else:
            segments.append(segment)
    return segments


def _solve_cells(parts, lanes, cfg):
    known, solved = {}, []
    for cell in parts:
        key = _signature(cell)
        if key not in known:
            known[key] = solve_or_resize(cell, lanes, cfg)
        solved.append(known[key])
    return known, solved


def _usual(parts, solved, numbers):
    """{number: the place the main has over the biggest length of the corridor}."""
    lengths = {}
    for cell, (placed, _, _, _) in zip(parts, solved):
        for i, p in placed:
            if i["numbers"][0] in numbers:
                key = u"stay" if p["how"] == u"stay" else (round(p["y"] / 5.0), round(p["z"] / 5.0))
                found = lengths.setdefault(i["numbers"][0], {}).setdefault(key, [0.0, p])
                found[0] += cell["s1"] - cell["s0"]
    return dict((n, max(found.values(), key=lambda f: f[0])[1]) for n, found in lengths.items())


def _why(segment, cfg):
    """What is in the way of the mains without a place: {number: text}."""
    result = {}
    for i in segment["items"]:
        if i["place"]["how"] != u"none":
            continue
        _, wrong = alone(i, i["place"], segment, cfg)
        for other in segment["items"]:
            if wrong is None and other is not i:
                _, wrong = together(i, i["place"], other, other["place"], segment, cfg)
        result[i["numbers"][0]] = wrong or u"немає місця"
    return result


def _same(a, b):
    def key(s):
        return [(i["numbers"], [round(i[k]) for k in ("y", "z", "w", "h")], i["place"]["how"],
                 [round(i["place"][k]) for k in ("y", "z", "w", "h")]) for i in s["items"]]
    return key(a) == key(b) and abs(a["slab"] - b["slab"]) < 5 and abs(a["ceiling"] - b["ceiling"]) < 5


def _join(a, b):
    a["s1"] = b["s1"]
    a["obstacles"] = a["obstacles"] + [o for o in b["obstacles"] if o not in a["obstacles"]]
    a["why"].update(b["why"])
    a["flat_branches"] = a["flat_branches"] or b["flat_branches"]
