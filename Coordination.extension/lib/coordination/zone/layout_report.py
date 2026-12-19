# -*- coding: utf-8 -*-
"""The report of a layout, decided (zone/exchange.py) or a draft (solve), and its files in cases/<model>/zone-layout:
<date>.md (to read), <date>_c1_seg01.svg (a drawing per segment: now / proposed), <date>.json (to open the list again).
Read-only: nothing in the model is changed.
"""
import io
import json
import os
from datetime import datetime

from coordination import config
from coordination.inventory import CASES_DIR, gc_safe
from coordination.zone import layout, layout_branches, layout_check

HOW = {u"stay": u"без змін", u"move": u"пересунути", u"resize": u"пересунути, плаский переріз", u"none": u"‼ немає місця"}
COLORS = {u"duct": u"#9ecae1", u"tray": u"#c7a27c", u"pipe": u"#e6754b"}


def settings():
    """The numbers of the rules Z1-Z5 (zone_rules) and of the layout (zone_layout) together."""
    everything = config.load()
    return dict(everything["zone_rules"], **everything["zone_layout"])


def solve(corridors, choices, title, cfg):
    """A draft made by the script alone, to compare a decision with. Returns the data (JSON-ready) of the report."""
    chosen = [u"%d" % i for i in choices["slab_links"]]
    data = {"model": title, "created": datetime.now().strftime("%Y-%m-%d %H:%M"), "choices": choices,
            "settings": cfg, "corridors": []}
    for c in corridors:
        faces = [f for key in chosen for f in c["slabs"].get(key, {"faces": []})["faces"]]
        first, cost = _variant(c, faces, chosen, cfg)
        data["corridors"].append(first)
        for _, main, changed, solved in layout.flat_variants(c, faces, cost, cfg):
            other, _ = _variant(changed, faces, chosen, cfg, main, solved)
            if len(other["lost"]) <= len(first["lost"]):   # one more variant is enough to choose from
                data["corridors"].append(other)
                break
    return data


def _variant(c, faces, chosen, cfg, flat_main=None, solved=None):
    """(one layout of a corridor with its branches and checks, its cost). flat_main: the duct whose branches are made
    flatter."""
    proposal = layout.propose(c, faces, cfg, solved)
    branches = layout_branches.build(c, proposal, cfg)
    title = u"%s — варіант 1: повітропроводи не чіпати" % c["title"] if flat_main is None else \
        u"%s — варіант 2: сплющити відводи «%s»" % (c["title"], flat_main["label"])
    return describe(c, faces, chosen, cfg, title, proposal, branches), proposal["cost"]


def describe(c, faces, chosen, cfg, title, proposal, branches):
    """The checks and everything the report needs about one layout of a corridor (JSON-ready)."""
    checks = layout_check.check(c, faces, proposal, branches, cfg)
    checks.insert(0, {"title": u"Плиту в обраних лінках знайдено", "ok": bool(faces), "rows": [],
                      "text": u", ".join(c["slabs"][k]["title"] for k in chosen if k in c["slabs"]) or u"ні"})
    checks += _other_slabs(c, chosen, proposal)
    flat = {}
    for o in c["obstacles"]:
        if o.get("flat") and o["flat"] is not True:
            flat.setdefault(u"%d" % o["id"], u"%s: %d×%d → %d×%d, верх лишається" % (
                (o["label"], o["flat"][0]) + tuple([o["flat"][0]] + o["flat"][1:])))
    changed = [dict((k, o[k]) for k in ("id", "label", "owner", "s0", "s1", "y0", "y1", "z0", "z1"))
               for o in c["obstacles"] if "flat" in o]
    return {
        "flat": flat, "changed": changed, "flat_own": sorted(set(
            i for m in c["mains"] if m["number"] in set(o["owner"] for o in changed)
            for i in m["ids"] + [e for b in m["branches"] for e in b["ids"]])), "ways": branches["ways"], "lost": branches["lost"],
        "rebuilt": sorted(set(i for w in branches["ways"] + branches["lost"] for i in w["ids"])),
        "title": title, "length": c["length"], "width": c["width"], "origin": c["origin"], "u": c["u"],
        "mains": [dict((k, m[k]) for k in ("number", "label")) for m in c["mains"]],
        "ids": dict((u"%d" % m["number"], [p["id"] for p in m["pieces"]]) for m in c["mains"]),
        "own": dict((u"%d" % m["number"], m["ids"]) for m in c["mains"]),
        "branches": dict((u"%d" % m["number"], len(m["branches"])) for m in c["mains"]),
        "segments": proposal["segments"], "one_lane": proposal["one_lane"], "checks": checks}


def _other_slabs(corridor, chosen, proposal):
    """A slab of a link that was not chosen may be lower (the architect's and the structural slab differ)."""
    result = []
    for key, slab in sorted(corridor["slabs"].items()):
        if key in chosen:
            continue
        rows, lower = [], 0
        for g in proposal["segments"]:
            s = (g["s0"] + g["s1"]) / 2.0
            found = [z for _, z in layout.heights(slab["faces"], s, g["width"], min) if z > g["ceiling"]]
            if not found or min(found) >= g["slab"] - 1:
                continue
            lower = max(lower, g["slab"] - min(found))
            for i in g["items"]:
                top = i["place"]["z"] + i["place"]["h"]
                if top > min(found) + 1.5:
                    rows.append(u"%s: вище цієї плити на %d мм (%.1f–%.1f м)" % (
                        i["label"], top - min(found), g["s0"] / 1000.0, g["s1"] / 1000.0))
        if lower:
            result.append({"title": u"Плита в лінку %s (не обраний) нижча на %d мм" % (slab["title"], lower),
                           "ok": not rows, "text": u"%d" % len(rows) if rows else u"пропозиція вміщається і під неї",
                           "rows": rows})
    return result


# ---------------------------------------------------------------- texts

def numbers(item):
    return u"+".join(u"%d" % n for n in item["numbers"])


def size(p):
    return u"%d×%d" % (round(p["w"]), round(p["h"]))


def where(p, segment):
    """Place of a service: from the wall of the corridor to its axis, bottom and top above the ceiling."""
    return u"%d; %d…%d" % (round(p["y"]), round(p["z"] - segment["ceiling"]),
                           round(p["z"] + p["h"] - segment["ceiling"]))


def change(item):
    """What to do with the service in words."""
    p = item["place"]
    if p["how"] in (u"stay", u"none"):
        return HOW[p["how"]]
    parts = []
    if abs(p["y"] - item["y"]) >= 1:
        parts.append(u"%+d мм убік" % round(p["y"] - item["y"]))
    if abs(p["z"] - item["z"]) >= 1:
        parts.append(u"%+d мм по висоті" % round(p["z"] - item["z"]))
    if p["how"] == u"resize":
        parts.append(u"переріз %s" % size(p))
    return u", ".join(parts)


def segment_text(g, number):
    moved = len([i for i in g["items"] if i["place"]["how"] in (u"move", u"resize")])
    lost = len([i for i in g["items"] if i["place"]["how"] == u"none"])
    return u"Сегмент %d: %.1f–%.1f м, стеля → плита %d мм, мереж %d, пересунути %d%s%s" % (
        number, g["s0"] / 1000.0, g["s1"] / 1000.0, g["slab"] - g["ceiling"], len(g["items"]), moved,
        u", ‼ без місця %d" % lost if lost else u"", u", відводи повітропроводів сплющити" if g["flat_branches"] else u"")


def main_rows(corridor):
    """[(main number, text)]: what happens to every main along the whole corridor."""
    result = []
    for m in corridor["mains"]:
        changes = []
        for g in corridor["segments"]:
            for i in g["items"]:
                if m["number"] in i["numbers"]:
                    text = change(i)
                    if not changes or changes[-1][0] != text:
                        changes.append([text, g["s0"], g["s1"]])
                    changes[-1][2] = g["s1"]
        moved = any(c[0] != HOW[u"stay"] for c in changes)
        text = u"; ".join(u"%s (%.1f–%.1f м)" % (c[0], c[1] / 1000.0, c[2] / 1000.0) for c in changes)
        if moved:
            text += u"; відводів переробити: %d" % corridor["branches"][u"%d" % m["number"]]
        result.append((m["number"], u"%d. %s: %s" % (m["number"], m["label"], text)))
    return result


MARK = {True: u"✔", False: u"❌", None: u"ℹ"}


def markdown(data, drawings):
    lines = [u"# Розкладка коридору — %s" % data["model"], u"",
             u"Дата: %s. Лише пропозиція, модель не змінювалась." % data["created"], u"",
             u"Як читати: «854; 150…225» — вісь за 854 мм від стіни коридору, низ 150 і верх 225 мм над стелею. "
             u"Розміри з ізоляцією. Метри — від початку коридору."]
    for number, c in enumerate(data["corridors"], 1):
        lines += [u"", u"## %s" % c["title"], u"",
                  u"Довжина %.1f м, ширина %d мм, сегментів %d." % (c["length"] / 1000.0, c["width"], len(c["segments"])),
                  u""] + ([c["reason"], u""] if c.get("reason") else []) + [u"### Що зробити з кожною мережею", u""]
        lines += [u"- %s" % text for _, text in main_rows(c)]
        if c["flat"]:
            lines += [u"", u"### Які відводи повітропроводів змінити", u""]
            texts = sorted(set(c["flat"].values()))
            lines += [u"- %s [%s]" % (t, u", ".join(sorted(i for i in c["flat"] if c["flat"][i] == t))) for t in texts]
        lines += [u"", u"### Перевірки", u""]
        for check in c["checks"]:
            lines.append(u"- %s %s: %s" % (MARK[check["ok"]], check["title"], check["text"]))
            lines += [u"  - %s" % r for r in check["rows"]]
        lines += [u"", u"### Нові відводи", u"",
                  u"Шлях: вісь за N мм від стіни коридору, у дужках висота осі над стелею.", u"",
                  u"| № | Відвід | Метр | Поворотів | Шлях |", u"|---|---|---|---|---|"]
        floor = c["segments"][0]["ceiling"]
        for w in sorted(c["ways"], key=lambda w: (w["main"], w["s"])):
            lines.append(u"| %d | %s [%s] | %.1f | %d | %s |" % (
                w["number"], w["label"], w["ids"][0], w["s"] / 1000.0, w["turns"],
                u" → ".join(u"%d (%d)" % (round(p[1]), round(p[2] - floor)) for p in w["points"])))
        lines += [u"", u"### Сегменти"]
        for k, g in enumerate(c["segments"], 1):
            lines += [u"", u"#### %s" % segment_text(g, k), u"", u"![сегмент %d](%s)" % (k, drawings[(number, k)]), u"",
                      u"| № | Мережа | Було | Стало | Розмір | Зміна |", u"|---|---|---|---|---|---|"]
            for i in g["items"]:
                p = i["place"]
                new = size(i) if size(i) == size(p) else u"%s → %s" % (size(i), size(p))
                lines.append(u"| %s | %s | %s | %s | %s | %s |" % (
                    numbers(i), i["label"], where(i, g), where(p, g) if p["how"] != u"none" else u"—", new, change(i)))
                if p["how"] == u"none":
                    lines[-1] += u" " + g["why"].get(u"%d" % i["numbers"][0], g["why"].get(i["numbers"][0], u""))
    return u"\n".join(lines) + u"\n"


# ---------------------------------------------------------------- the drawing

def _escape(text):
    return text.replace(u"&", u"&amp;").replace(u"<", u"&lt;").replace(u">", u"&gt;")


def _mixed(item):
    """The label with a left-to-right mark before the size, so a Hebrew system name does not turn the size round."""
    label, size_text = item["label"], item["size"]
    return label[:-len(size_text)] + u"\u200e" + size_text if size_text and label.endswith(size_text) else label


def svg(g, number):
    """The cross section of a segment: now on the left, proposed on the right, the list of the services under them."""
    scale, left, top, gap = 0.25, 50, 60, 70
    w, h = g["width"] * scale, (g["slab"] - g["ceiling"]) * scale
    wide, names = 2 * w + gap + 2 * left, top + h + 60
    tall = names + 20 * len(g["items"]) + 10
    out = [u'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" width="100%%" style="max-width:%dpx" '
           u'font-family="Segoe UI, Arial, sans-serif" font-size="12" fill="#222">' % (wide, tall, wide),
           u'<rect width="100%" height="100%" fill="#fff"/>',
           u'<text x="%d" y="22" font-size="14" font-weight="bold">%s</text>' % (left, _escape(segment_text(g, number)))]
    for title, x0, proposed in ((u"Зараз", left, False), (u"Пропозиція", left + w + gap, True)):
        out.append(u'<text x="%d" y="44" font-weight="bold">%s</text>' % (x0, title))
        out.append(u'<rect x="%d" y="%d" width="%d" height="8" fill="#999"/>' % (x0, top - 8, w))          # slab
        out.append(u'<rect x="%d" y="%d" width="%d" height="4" fill="#bbb"/>' % (x0, top + h, w))          # ceiling
        for x in (x0 - 5, x0 + w):                                                                          # walls
            out.append(u'<rect x="%d" y="%d" width="5" height="%d" fill="#ccc"/>' % (x, top - 8, h + 12))
        out.append(u'<clipPath id="c%d"><rect x="%d" y="%d" width="%d" height="%d"/></clipPath><g clip-path="url(#c%d)">' % (
            proposed, x0, top, w, h, proposed))
        for o in g["obstacles"]:
            out.append(u'<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s" fill-opacity="0.5"/>' % (
                x0 + o["y0"] * scale, top + (g["slab"] - o["z1"]) * scale, (o["y1"] - o["y0"]) * scale,
                (o["z1"] - o["z0"]) * scale, u"#e3e3e3" if o["kind"] == u"duct_branch" else u"#b5b5b5"))
        labels = []
        for i in g["items"]:
            p = i["place"] if proposed else i
            lost = proposed and p["how"] == u"none"
            x, y = x0 + (p["y"] - p["w"] / 2.0) * scale, top + (g["slab"] - p["z"] - p["h"]) * scale
            style = u'fill="%s" stroke="%s" stroke-width="%s"%s' % (
                COLORS[i["kind"]], u"#c00" if lost else u"#333", 2 if lost else 1,
                u' stroke-dasharray="4 3"' if lost else u"")
            pw, ph = p["w"] * scale, p["h"] * scale
            if i["kind"] == u"pipe":
                out.append(u'<ellipse cx="%.1f" cy="%.1f" rx="%.1f" ry="%.1f" %s/>' % (
                    x + pw / 2, y + ph / 2, pw / 2, ph / 2, style))
            else:
                out.append(u'<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" %s/>' % (x, y, pw, ph, style))
            labels.append([x + pw / 2, y + ph / 2 + 4 if i["kind"] != u"pipe" else y - 3, numbers(i), i["kind"]])
        out += [u'<text x="%.1f" y="%.1f" text-anchor="middle" font-size="11">%s</text>' % tuple(t[:3]) for t in labels]
        out.append(u"</g>")
        out.append(u'<text x="%d" y="%d" font-size="11" fill="#666">стіна 0 · ширина %d мм · від стелі до плити %d мм</text>' % (
            x0, top + h + 22, g["width"], g["slab"] - g["ceiling"]))
    for k, i in enumerate(g["items"]):
        out.append(u'<text x="%d" y="%d">%s — %s: %s</text>' % (
            left, names + 20 * k, numbers(i), _escape(_mixed(i)), _escape(change(i))))
    return u"\n".join(out + [u"</svg>"]) + u"\n"


# ---------------------------------------------------------------- files

def folder_of(title):
    return os.path.join(CASES_DIR, gc_safe(title), "zone-layout")


def last_report(title):
    folder = folder_of(title)
    names = sorted(n for n in os.listdir(folder) if n.endswith(".json")) if os.path.isdir(folder) else []
    return os.path.join(folder, names[-1]) if names else None


def load_report(path):
    with io.open(path, encoding="utf-8") as f:
        return json.loads(f.read())


def drawing_name(path, corridor, segment):
    return u"%s_c%d_seg%02d.svg" % (os.path.basename(path)[:-5].replace(u" ", u"_"), corridor, segment)


def save(data, folder=None):
    """Writes the files; returns the path of the .json."""
    folder = folder or folder_of(data["model"])
    if not os.path.isdir(folder):
        os.makedirs(folder)
    path = os.path.join(folder, data["created"].replace(u":", u"-") + u".json")
    drawings = {}
    for c, corridor in enumerate(data["corridors"], 1):
        for s, segment in enumerate(corridor["segments"], 1):
            drawings[(c, s)] = drawing_name(path, c, s)
            _write(os.path.join(folder, drawings[(c, s)]), svg(segment, s))
    _write(path[:-5] + u".md", markdown(data, drawings))
    _write(path, json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True))
    return path


def _write(path, text):
    with io.open(path, "w", encoding="utf-8") as f:
        f.write(u"%s" % text)
