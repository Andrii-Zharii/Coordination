# -*- coding: utf-8 -*-
"""Windows of Corridor Data: the choices, then the data of the corridor are written for Claude (zone/exchange.py); or
the last checked proposal as a floating list (segments, mains, checks). Double-click a row: the
place in the CLASH Navigator 3D view (the only thing that changes). The buttons open the drawing and the report."""
import os

from pyrevit import forms, revit

from coordination import check_ui as ui
from coordination.clash import core as gc
from coordination.openings_check import section_box
from coordination.zone import exchange, layout_report, report, runs, window

TITLE = u"Corridor Data"


def ask(doc, uidoc):
    """The choices of the user, or None. The last ones (also of Check Zone Rules) are offered."""
    last = report.load_choices(doc.Title)
    box = section_box(doc.ActiveView)
    path = layout_report.last_report(doc.Title)
    places = []
    if box:
        places.append((u"box", u"Section box виду «%s»" % doc.ActiveView.Name))
    if last.get("box"):
        places.append((u"last", u"Місце останнього запуску (X %d…%d, Y %d…%d мм)" % (
            last["box"][0][0], last["box"][1][0], last["box"][0][1], last["box"][1][1])))
    if not places:
        forms.alert(u"Відкрийте 3D-вид з увімкненим section box навколо коридору і натисніть кнопку ще раз.",
                    title=TITLE)
        return None
    links = [(gc.id_int(l.Id), gc.link_display_name(l)) for l in gc.loaded_links(doc)]
    if not links:
        forms.alert(u"Немає завантажених лінків: кімнати, стелю і плиту беру з них.", title=TITLE)
        return None
    chosen = ui.ChoiceWindow(TITLE)
    place = ui.Choice(chosen, u"Де", places, places[0][0],
                      hint=u"Модель не змінюю: збираю дані коридору у файл, за ним Claude шукає варіанти.")
    arch = ui.Choice(chosen, u"Архітектурний лінк (кімнати і стелі)", links,
                     last.get("arch_link") if last.get("arch_link") in [k for k, _ in links] else links[0][0])
    slabs = ui.Checks(chosen, u"Плита і балки з лінків", [
        (k, title, k in last.get("slab_links", [last.get("arch_link")])) for k, title in links],
        hint=u"Якщо обрано кілька, беру нижчу плиту. Якщо в іншому лінку плита нижча, скажу про це у перевірках.")
    networks = ui.Checks(chosen, u"Мережі", [(name, title, name in last.get("networks", [n[1] for n in runs.NETWORKS]))
                                             for title, name, _, _ in runs.NETWORKS])
    chosen.check = lambda: u"Позначте хоча б одну мережу." if not networks.keys else \
        u"Позначте лінк з плитою." if not slabs.keys else None
    if path:
        chosen.offer_reopen(u"Відкрити останню перевірену пропозицію (%s)" % os.path.basename(path)[:-5])
    if not chosen.ask() and not chosen.reopened:
        return None
    if chosen.reopened:
        return {"reopen": path}
    return {"reopen": None, "box": window._mm_box(box) if place.key == u"box" else last["box"], "selection": [],
            "arch_link": arch.key, "slab_links": slabs.keys, "networks": networks.keys}


def _place(data, corridor, s0, s1, z0, z1, ids, text):
    """Action of a row: shows the stretch s0..s1 of the corridor in 3D."""
    (ox, oy), u = corridor["origin"], corridor["u"]
    points = []
    for s in (gc.to_ft(s0), gc.to_ft(s1)):
        for y in (0.0, gc.to_ft(corridor["width"])):
            points.append((ox + s * u[0] - y * u[1], oy + s * u[1] + y * u[0]))
    lo = [min(p[0] for p in points), min(p[1] for p in points), gc.to_ft(z0)]
    hi = [max(p[0] for p in points), max(p[1] for p in points), gc.to_ft(z1)]
    return ui.show_place(data["model"], window.entry(lo, hi, ids), text, [data["choices"]["arch_link"]])


def make_tabs(data, path):
    folder = os.path.dirname(path)
    segments, drawings, mains, checks = [], [], [], []
    for number, c in enumerate(data["corridors"], 1):
        low, high = c["segments"][0]["ceiling"], c["segments"][0]["slab"]
        for k, g in enumerate(c["segments"], 1):
            ids = [e for i in g["items"] for n in i["numbers"] if i["place"]["how"] != u"stay"
                   for e in c["ids"][u"%d" % n]]
            text = u"%s — %s" % (c["title"], layout_report.segment_text(g, k))
            segments.append((text, _place(data, c, g["s0"], g["s1"], g["ceiling"], g["slab"], ids, text)))
            drawings.append(os.path.join(folder, layout_report.drawing_name(path, number, k)))
        for n, text in layout_report.main_rows(c):
            mains.append((text, _place(data, c, 0, c["length"], low, high, c["ids"][u"%d" % n], text)))
        for check in c["checks"]:
            for text in [u"%s %s: %s" % (layout_report.MARK[check["ok"]], check["title"], check["text"])] + \
                    [u"        %s" % r for r in check["rows"]]:
                checks.append((text, _place(data, c, 0, c["length"], low, high, [], text)))

    def open_drawing(uidoc, rows):
        os.startfile(drawings[rows[0]])
        return u"Схему відкрито: %s" % drawings[rows[0]], {}

    def open_report(uidoc, rows):
        os.startfile(path[:-5] + u".md")
        return u"Звіт відкрито.", {}

    return [(u"Сегменти (%d)" % len(segments), segments, [ui.Tool(u"Схема розрізу", open_drawing),
                                                          ui.Tool(u"Відкрити звіт", open_report)]),
            (u"Мережі: що зробити (%d)" % len(mains), mains, []),
            (u"Перевірки (%d)" % len(checks), checks, [])]


def info_text(data, path):
    checks = [x for c in data["corridors"] for x in c["checks"]]
    bad = [x["title"] for x in checks if x["ok"] is False]
    return u"Пропозиція %s, модель не змінено. Коридорів %d, сегментів %d.\nПеревірки: %s\nЗвіт: %s" % (
        data["created"], len(data["corridors"]), sum(len(c["segments"]) for c in data["corridors"]),
        u"❌ " + u"; ".join(bad) if bad else u"✔ усі %d пройдено" % len([x for x in checks if x["ok"]]),
        path[:-5] + u".md")


def main():
    doc, uidoc = revit.doc, revit.uidoc
    choices = ask(doc, uidoc)
    if not choices:
        return
    path = choices.pop("reopen")
    if path:
        data = layout_report.load_report(path)
        ui.ResultWindow(TITLE, info_text(data, path), make_tabs(data, path)).show()
        return
    report.save_choices(doc.Title, dict(report.load_choices(doc.Title), **choices))
    with forms.ProgressBar(title=TITLE, cancellable=False) as bar:
        def progress(text, value, count):
            bar.title = u"%s — %s" % (TITLE, text)
            bar.update_progress(value, count)
        path = exchange.collect(doc, choices, progress)
    if path is None:
        forms.alert(u"У цьому місці немає коридору з головними мережами. Перевірте зони кнопкою Check Zone Rules.",
                    title=TITLE)
        return
    if forms.alert(u"Дані зібрано, модель не змінено.\n\n%s\n\nТепер попросіть Claude знайти варіанти для цього коридору."
                   u"\n\nВідкрити картинку спільних висот?" % path, title=TITLE, warn_icon=False, yes=True, no=True):
        os.startfile(path[:-5] + u".heights.html")
