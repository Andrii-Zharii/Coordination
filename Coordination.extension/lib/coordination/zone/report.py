# -*- coding: utf-8 -*-
"""The whole Check Zone Rules: build(doc, choices) -> data (JSON-ready), and its files in cases/<model>/zone-check:
<date>.json (to open the list again) and <date>.md (to read).
Read-only: nothing in the model is changed. The self-check of the result is in data["self_check"].
"""
import io
import json
import os
from datetime import datetime

from pyrevit import DB

from coordination import config
from coordination.clash import core as gc
from coordination.inventory import CASES_DIR, gc_safe
from coordination.zone import checks, runs, zoning

CHOICES_PATH = os.path.join(config.USER_DIR, "check_zone_rules.json")   # last choices of the window, per model


def settings():
    return config.load()["zone_rules"]


def load_choices(title):
    if not os.path.isfile(CHOICES_PATH):
        return {}
    with io.open(CHOICES_PATH, encoding="utf-8") as f:
        return json.loads(f.read()).get(title, {})


def save_choices(title, choices):
    everything = {}
    if os.path.isfile(CHOICES_PATH):
        with io.open(CHOICES_PATH, encoding="utf-8") as f:
            everything = json.loads(f.read())
    everything[title] = choices
    if not os.path.isdir(config.USER_DIR):
        os.makedirs(config.USER_DIR)
    with io.open(CHOICES_PATH, "w", encoding="utf-8") as f:
        f.write(u"%s" % json.dumps(everything, ensure_ascii=False, indent=1))


def area_of(choices):
    """The checked place as gc.Box (feet) from choices["box"] (mm)."""
    lo, hi = choices["box"]
    return gc.Box(DB.XYZ(*[gc.to_ft(v) for v in lo]), DB.XYZ(*[gc.to_ft(v) for v in hi]))


def rooms_around(link, area, cfg):
    """Rooms of the link around the place (branch_room_margin_mm wider in plan): where a branch goes even when its
    room is outside the place. None without a link."""
    if link is None:
        return None
    margin = gc.to_ft(cfg["branch_room_margin_mm"])
    wider = gc.Box(DB.XYZ(area.lo.X - margin, area.lo.Y - margin, area.lo.Z),
                   DB.XYZ(area.hi.X + margin, area.hi.Y + margin, area.hi.Z))
    return zoning.rooms(link, wider, cfg) or None


def _zones(doc, link, area, choices, cfg):
    """(zones, ceilings, where the zones come from)."""
    found_ceilings = zoning.ceilings(link, area, cfg) if link is not None else []
    if link is not None:
        zones = zoning.rooms(link, area, cfg)
        if zones:
            return zones, found_ceilings, u"кімнати лінка"
        zones = zoning.ceiling_zones(found_ceilings, area, cfg)
        if zones:
            return zones, found_ceilings, u"стелі лінка (кімнат немає)"
    zones = zoning.scope_zones(doc, choices.get("selection", []))
    if zones:
        return zones, found_ceilings, u"виділені scope box"
    return [zoning.area_zone(area)], found_ceilings, u"усе місце перевірки — одна зона"


def build(doc, choices, progress=None):
    """choices: box ([lo, hi] mm), selection (ids), arch_link (instance id or None), networks (our category names).
    progress(text, value, count)."""
    cfg = settings()
    area = area_of(choices)
    link = doc.GetElement(gc.make_id(choices["arch_link"])) if choices.get("arch_link") else None
    if link is not None and link.GetLinkDocument() is None:
        link = None

    def step(text, value):
        if progress is not None:
            progress(text, value, 6)

    step(u"Мережі", 1)
    model = runs.Model(doc, area, choices["networks"], cfg)
    all_runs = runs.build_runs(model, cfg)
    step(u"Зони", 2)
    zones, ceilings, zones_from = _zones(doc, link, area, choices, cfg)
    zoning.classify(zones, lambda z: runs.long_runs(z, all_runs, cfg), zoning.load_overrides(doc.Title), cfg)
    corridors = [z for z in zones if z.kind == zoning.CORRIDOR]
    step(u"Головні й відводи", 3)
    mains = runs.assign_mains(corridors, all_runs, cfg)
    branches = runs.find_branches(model, mains, zones, cfg, rooms_around(link, area, cfg))
    step(u"Правила Z1-Z3", 4)
    trays = checks.corridor_trays(model, corridors)
    items = checks.services(model)
    rows = checks.z1_ceiling(corridors, ceilings, cfg) + checks.z2_access(trays, items, cfg) + \
        checks.z3_pairs(corridors, cfg)
    step(u"Правила Z4-Z6", 5)
    rows += checks.z4_z5_trays(trays, items, cfg) + checks.z5_ceiling(trays, ceilings, cfg) + \
        checks.z6_unify(branches, model, cfg)
    step(u"Самоперевірка", 6)
    data = {"model": doc.Title, "created": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "choices": choices,
            "settings": cfg, "link": link.GetLinkDocument().Title if link is not None else None,
            "zones_from": zones_from, "zones": [z.as_json() for z in zones],
            "ceilings": len(ceilings), "segments": len(model.segments()), "parts": len(model.parts()),
            "runs": len(all_runs), "mains": [_main_json(r) for r in mains],
            "branches": [_branch_json(b, model) for b in branches], "trays": len(trays), "rows": rows}
    data["self_check"] = self_check(doc, data)
    return data


def _main_json(run):
    lo, hi = run.box()
    return {"number": run.number, "label": run.label(), "zone": run.zone.title(), "zone_key": run.zone.key,
            "length_m": round(gc.to_mm(run.length) / 1000.0, 1), "z_mm": round(gc.to_mm(run.z)),
            "ids": run.ids, "joints": run.joints, "continuation": sorted(run.continuation), "lo": lo, "hi": hi}


def _branch_json(branch, model):
    boxes = [(model.item(i).lo, model.item(i).hi) for i in branch.ids if model.item(i) is not None]
    lo = [min(b[0][k] for b in boxes) for k in range(3)]
    hi = [max(b[1][k] for b in boxes) for k in range(3)]
    return {"number": branch.number, "main": branch.main.number, "label": branch.label(),
            "target": branch.target.title() if branch.target is not None else None,
            "target_kind": branch.target.kind if branch.target is not None else None,
            "anchor": branch.anchor, "anchor_mm": round(branch.anchor_mm) if branch.anchor_mm is not None else None,
            "anchor_point_mm": [round(gc.to_mm(v)) for v in branch.anchor_point] if branch.anchor_point else None,
            "pattern": [list(branch.pattern[0]), branch.pattern[1]],
            "shape": branch.shape.as_json() if branch.shape is not None else None, "heights": list(branch.heights),
            "ids": branch.ids, "lo": lo, "hi": hi}


def self_check(doc, data):
    """Checks the result against itself and the model; [(text, ok)]. Shown in the window and in the report."""
    result = []
    ids = set(i for r in data["rows"] for i in r["ids"])
    missing = [i for i in ids if doc.GetElement(gc.make_id(i)) is None]
    result.append((u"елементи рядків є в моделі (%d)" % len(ids), not missing))
    corridor_keys = set(z["key"] for z in data["zones"] if z["kind"] == zoning.CORRIDOR)
    result.append((u"кожна головна лежить у коридорі", all(m["zone_key"] in corridor_keys for m in data["mains"])))
    in_mains = set(i for m in data["mains"] for i in m["ids"] + m["joints"])
    result.append((u"відводи не містять елементів головних",
                   not any(i in in_mains for b in data["branches"] for i in b["ids"])))
    if data["branches"]:
        grouped = sorted(m["number"] for r in data["rows"] for m in r.get("members", []))
        result.append((u"кожен відвід є в Z6 рівно один раз (%d)" % len(grouped),
                       grouped == sorted(b["number"] for b in data["branches"])))
    known = set(r for r, _ in checks.RULES)
    result.append((u"рядки мають відоме правило і висоти в мм",
                   all(r["rule"] in known and (r["measured_mm"] is None or isinstance(r["measured_mm"], int))
                       for r in data["rows"])))
    return [{"text": t, "ok": ok} for t, ok in result]


# ---------------------------------------------------------------- files

def _folder(title):
    return os.path.join(CASES_DIR, gc_safe(title), "zone-check")


def last_report(title):
    folder = _folder(title)
    names = sorted(n for n in os.listdir(folder) if n.endswith(".json")) if os.path.isdir(folder) else []
    return os.path.join(folder, names[-1]) if names else None


def load_report(path):
    with io.open(path, "r", encoding="utf-8") as f:
        return json.loads(f.read())


def save(data, path=None):
    """Writes <date>.json and <date>.md; path: the .json to write again. Returns the path of the .json."""
    if path is None:
        folder = _folder(data["model"])
        if not os.path.isdir(folder):
            os.makedirs(folder)
        path = os.path.join(folder, datetime.now().strftime("%Y-%m-%d %H-%M") + ".json")
    with io.open(path, "w", encoding="utf-8") as f:
        f.write(u"%s" % json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True))
    with io.open(path[:-5] + ".md", "w", encoding="utf-8") as f:
        f.write(markdown(data))
    return path


SEVERITY = {u"hard": u"нижче мінімуму", u"soft": u"нижче норми", u"info": u"до відома"}


def zone_text(z):
    text = u"%s — %s" % (zoning.KIND_TITLES[z["kind"]], z["title"])
    if z["overridden"]:
        text += u"  (вибрано вручну; сам знайшов би: %s)" % zoning.KIND_TITLES[z["auto"]]
    else:
        text += u"  (%s)" % z["reason"]
    if z["kind"] == zoning.CORRIDOR:
        text += u"; ширина %d мм, головних %d" % (z["width_mm"], len(z["mains"]))
    return text


def main_text(m, branches):
    count = len([b for b in branches if b["main"] == m["number"]])
    return u"Головна %d — %s: %s м, висота осі %d мм, відводів %d" % (
        m["number"], m["label"], m["length_m"], m["z_mm"], count)


def branch_text(b, cfg):
    step = cfg["unify_height_step_mm"]
    target = b["target"] or u"у межах коридору"
    anchor = u"опорна точка [%d] за %d мм від стіни коридору" % (b["anchor"], b["anchor_mm"]) if b["anchor"] else \
        u"опорної точки немає (не виходить за %d мм від стіни)" % cfg["entry_zone_mm"]
    heights = u" → ".join(u"%+d" % (h * step) for h in b["pattern"][0]) or u"—"
    return u"Відвід %d від головної %d — %s → %s; %s; висоти %s мм" % (
        b["number"], b["main"], b["label"], target, anchor, heights)


def markdown(data):
    cfg = data["settings"]
    lines = [u"# Check Zone Rules — %s" % data["model"], u"",
             u"Дата: %s. Лише аналіз, модель не змінювалась." % data["created"],
             u"Місце: box %s … %s мм. Архітектурний лінк: %s. Зони: %s." % (
                 data["choices"]["box"][0], data["choices"]["box"][1], data["link"] or u"немає", data["zones_from"]),
             u"Мереж: сегментів %d, фітингів і арматури %d, прямих ліній %d, лотків у коридорах %d, стель %d." % (
                 data["segments"], data["parts"], data["runs"], data["trays"], data["ceilings"]),
             u"", u"## Самоперевірка", u""]
    lines += [u"- %s %s" % (u"✔" if c["ok"] else u"❌", c["text"]) for c in data["self_check"]]
    lines += [u"", u"## Зони", u""] + [u"- %s" % zone_text(z) for z in data["zones"]]
    lines += [u"", u"## Головні", u""] + [u"- %s" % main_text(m, data["branches"]) for m in data["mains"]]
    lines += [u"", u"## Відводи", u""] + [u"- %s" % branch_text(b, cfg) for b in data["branches"]]
    for rule, title in checks.RULES:
        rows = [r for r in data["rows"] if r["rule"] == rule]
        lines += [u"", u"## %s %s (%d)" % (rule, title, len(rows)), u""]
        for r in rows:
            # a group of Z6: its branches under it, each one with its own elements
            members = r.get("members")
            lines.append(u"- [%s] %s%s" % (SEVERITY.get(r["severity"], r["severity"]), r["text"], u"" if members else
                                           u"   [%s]" % u", ".join(u"%d" % i for i in r["ids"][:40])))
            lines += [u"  - %s   [%s]" % (m["text"], u", ".join(u"%d" % i for i in m["ids"][:40]))
                      for m in members or []]
    lines += [u"", u"Налаштування (zone_rules): " + u", ".join(
        u"%s=%s" % (k, v) for k, v in sorted(cfg.items()) if not k.startswith(u"_") and not isinstance(v, list))]
    return u"\n".join(lines) + u"\n"
