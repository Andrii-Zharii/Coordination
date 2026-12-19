# -*- coding: utf-8 -*-
"""Windows of Check Zone Rules: the choices (coordination.check_ui.ChoiceWindow) and the floating list with a tab per
rule (check_ui.ResultWindow). Double-click a row: the place in the CLASH Navigator 3D view (the only thing that changes,
as in Check Openings). In the tab of the zones the user sets the kind of the selected zones; the choice is kept in
cases/<model>/zones.json and the check runs again at once.
"""
import os

from pyrevit import forms, revit

from coordination import check_ui as ui
from coordination.clash import core as gc
from coordination.openings_check import section_box
from coordination.zone import checks, report, runs, zoning

TITLE = u"Check Zone Rules"
MARKS = {u"hard": u"‼ ", u"soft": u"", u"info": u"· "}


def _mm_box(box):
    return [[round(gc.to_mm(v), 1) for v in (p.X, p.Y, p.Z)] for p in (box.lo, box.hi)]


def ask(doc, uidoc):
    """The choices of the user, or None."""
    last = report.load_choices(doc.Title)
    cfg = report.settings()
    box = section_box(doc.ActiveView)
    selected = sorted(gc.selection_ids(doc, uidoc.Selection.GetElementIds()))
    places = []
    if box:
        size = u" x ".join(u"%.1f" % (gc.to_mm(box.hi[k] - box.lo[k]) / 1000.0) for k in range(3))
        places.append((u"box", u"Section box виду «%s» (%s м)" % (doc.ActiveView.Name, size)))
    if selected:
        places.append((u"selection", u"Виділені елементи: %d (+%d мм навколо)" % (
            len(selected), cfg["selection_margin_mm"])))
    if not places:
        forms.alert(u"Відкрийте 3D-вид з увімкненим section box навколо коридору або виділіть елементи "
                    u"(наприклад, scope box зони) і натисніть кнопку ще раз.", title=TITLE)
        return None

    window = ui.ChoiceWindow(TITLE)
    place_box = ui.Choice(window, u"Де перевіряти", places, last.get("place") if last.get("place") in
                          [k for k, _ in places] else places[0][0],
                          hint=u"Перевіряю все, що в цьому місці. Модель не змінюю (лише 3D-вид CLASH Navigator, "
                               u"коли показую рядок).")
    links = gc.loaded_links(doc)
    link_box = ui.Choice(window, u"Архітектурний лінк (кімнати і стелі)",
                         [(0, u"немає — зони без кімнат")] +
                         [(gc.id_int(l.Id), gc.link_display_name(l)) for l in links],
                         last.get("arch_link") or 0,
                         hint=u"Кімнати дають зони (коридор, кімнати від нього), стелі — висоту для правила Z1. "
                              u"Без кімнат зони беру зі стель лінка, потім з виділених scope box.")
    network_box = ui.Checks(window, u"Мережі (з цієї моделі, без воркcетів з «%s»)" % cfg["skip_workset_marker"],
                            [(name, title, name in last["networks"] if "networks" in last else
                              (name != u"Conduits" or cfg["include_conduits"]))
                             for title, name, _, _ in runs.NETWORKS])

    def problem():
        if not network_box.keys:
            return u"Позначте хоча б одну мережу."
        return None

    window.check = problem
    path = report.last_report(doc.Title)
    if path:
        window.offer_reopen(u"Відкрити останній список (%s)" % os.path.basename(path)[:-5])
    accepted = window.ask()
    if not accepted and not window.reopened:
        return None
    if place_box.key == u"box":
        area = box
    else:
        try:
            area, _ = gc.zone_of_elements(doc, selected, cfg["selection_margin_mm"])
        except ValueError as error:
            forms.alert(u"%s" % error, title=TITLE)
            return None
    return {"reopen": path if window.reopened else None, "place": place_box.key, "box": _mm_box(area),
            "selection": selected if place_box.key == u"selection" else [],
            "arch_link": link_box.key or None, "networks": network_box.keys}


def entry(lo, hi, ids, limit=500):
    """A place as a clash of the navigator (gc.show_clash): the box and the host elements to paint."""
    side = {"source": u"link", "link_id": -1, "id": 0, "category": u"", "type": u"", "size": u"", "workset": u"",
            "system": u"", "network": None}   # a link side: show_clash paints only "highlight"
    return {"a": side, "b": dict(side), "min": list(lo), "max": list(hi), "highlight": list(ids)[:limit]}


def kind_tool(state, kind):
    """A button under the zones: the selected zones get this kind (None: what the tool finds itself), check again."""
    def run(uidoc, positions):
        doc = uidoc.Document
        data = state["data"]
        if doc.Title != data["model"]:
            return u"Цей список для моделі %s. Зробіть її активною." % data["model"], {}
        for p in positions:
            zoning.save_override(doc.Title, data["zones"][p], kind)
        state["data"] = report.build(doc, data["choices"])
        state["path"] = report.save(state["data"])
        state["refresh"]()
        return u"Тип зон змінено (%d), перевірку повторено. Збережено в %s" % (
            len(positions), zoning.overrides_path(doc.Title)), {}
    return ui.Tool(zoning.KIND_TITLES[kind] if kind else u"Як визначить сам", run)


def make_tabs(state):
    data = state["data"]
    cfg = data["settings"]
    links = [data["choices"]["arch_link"]] if data["choices"].get("arch_link") else []

    def action(text, lo, hi, ids):
        return ui.show_place(data["model"], entry(lo, hi, ids), text, links)

    by_zone = {}
    for m in data["mains"]:
        by_zone.setdefault(m["zone_key"], []).extend(m["ids"])
    rows = [(report.zone_text(z), action(report.zone_text(z), z["lo"], z["hi"], by_zone.get(z["key"], [])))
            for z in data["zones"]]
    tabs = [(u"Зони (%d)" % len(rows), rows,
             [kind_tool(state, k) for k in zoning.KINDS] + [kind_tool(state, None)])]
    rows = [(report.main_text(m, data["branches"]), action(report.main_text(m, data["branches"]), m["lo"], m["hi"],
                                                           m["ids"] + m["joints"])) for m in data["mains"]]
    tabs.append((u"Головні (%d)" % len(rows), rows, []))
    rows = [(report.branch_text(b, cfg), action(report.branch_text(b, cfg), b["lo"], b["hi"],
                                                 ([b["anchor"]] if b["anchor"] else []) + b["ids"]))
            for b in data["branches"]]
    tabs.append((u"Відводи (%d)" % len(rows), rows, []))
    for rule, title in checks.RULES:
        found = [r for r in data["rows"] if r["rule"] == rule]
        rows = []
        for number, r in enumerate(found, 1):
            text = u"%d. %s%s   [%s]" % (number, MARKS.get(r["severity"], u""), r["text"],
                                         u", ".join(u"%d" % i for i in r["ids"][:12]) +
                                         (u", …" if len(r["ids"]) > 12 else u""))
            rows.append((text, action(text, r["lo"], r["hi"], r["ids"])))
            for m in r.get("members", []):   # as in Clash in Zone: the group, under it every branch
                text = u"      %d.  %s" % (number, m["text"])
                rows.append((text, action(text, m["lo"], m["hi"], m["ids"])))
        hard = len([r for r in found if r["severity"] == u"hard"])
        tabs.append((u"%s %s (%d%s)" % (rule, title, len(found), u", ‼ %d" % hard if hard else u""), rows, []))
    return tabs


def info_text(data, path):
    checked = data["self_check"]
    bad = [c["text"] for c in checked if not c["ok"]]
    text = u"Перевірка %s. Лінк: %s. Зони: %s. Коридорів %d, головних %d, відводів %d, лотків у коридорах %d. " \
           u"Мережі: %s." % (
               data["created"][:16], data["link"] or u"немає", data["zones_from"],
               len([z for z in data["zones"] if z["kind"] == zoning.CORRIDOR]), len(data["mains"]),
               len(data["branches"]), data["trays"], u", ".join(data["choices"]["networks"]))
    text += u"\nСамоперевірка: " + (u"✔ усе гаразд" if not bad else u"❌ " + u"; ".join(bad))
    text += u"\n‼ — нижче дозволеного мінімуму. У дужках [ ] — ID елементів. Звіт: %s" % (path[:-5] + u".md")
    return text


def show(data, path):
    state = {"data": data, "path": path}

    def refresh():
        window.info.Text = info_text(state["data"], state["path"])
        window.fill(make_tabs(state))

    state["refresh"] = refresh
    window = ui.ResultWindow(TITLE, info_text(data, path), make_tabs(state))
    window.show()


def main():
    doc, uidoc = revit.doc, revit.uidoc
    choices = ask(doc, uidoc)
    if not choices:
        return
    if choices["reopen"]:
        show(report.load_report(choices["reopen"]), choices["reopen"])
        return
    del choices["reopen"]
    report.save_choices(doc.Title, choices)
    with forms.ProgressBar(title=TITLE, cancellable=False) as bar:
        def progress(text, value, count):
            bar.title = u"%s — %s" % (TITLE, text)
            bar.update_progress(value, count)
        data = report.build(doc, choices, progress)
    show(data, report.save(data))
