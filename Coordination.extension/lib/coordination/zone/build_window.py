# -*- coding: utf-8 -*-
"""Windows of Apply Layout: choose a proposal (zone/exchange.py) and what to do with it:
  list    what will be changed; the model is not touched
  trial   everything is built and rolled back: shows what Revit can not join
  apply   the list is shown, the user confirms, then it is built, one Undo; rolled back when anything fails
The corridor is read again every time, so the plan fits the model as it is now."""
import io
import os
import re
from datetime import datetime

from pyrevit import forms, revit

from coordination import check_ui as ui
from coordination.clash import core as gc
from coordination.zone import build_model, build_plan, exchange, layout_data, layout_report, layout_window, window

TITLE = u"Apply Layout"
END = u".proposal.json"


def proposals(title):
    folder = exchange.folder_of(title)
    names = os.listdir(folder) if os.path.isdir(folder) else []
    return [os.path.join(folder, n) for n in sorted(names, reverse=True) if n.endswith(END)]


def data_of(path):
    """The data file a proposal was made from: the same date, else the newest before it."""
    folder, name = os.path.split(path)
    dates = sorted(n for n in os.listdir(folder) if n.endswith(u".data.json"))
    same = [n for n in dates if name.startswith(n[:-len(u".data.json")])]
    return os.path.join(folder, (same or dates)[-1]) if dates else None


def prepare(doc, path, cfg, progress):
    """Reads the corridor again, checks the proposal and makes the plan."""
    old, proposal = exchange.read(data_of(path)), exchange.read(path)
    number = proposal.get("corridor", 0)
    progress(u"Читаю коридор", 1, 4)
    corridors = layout_data.read(doc, old["choices"])
    was = old["corridors"][number]
    corridor = next((c for c in corridors if sum(abs(a - b) for a, b in zip(c["origin"], was["origin"])) < gc.to_ft(5) and
                     abs(c["length"] - was["length"]) < 5), None)
    if corridor is None:
        raise ValueError(u"Не знаходжу цей коридор у моделі: зберіть дані ще раз кнопкою Corridor Data.")
    proposal["corridor"] = 0
    progress(u"Перевіряю правила", 2, 4)
    report = exchange.check({"model": doc.Title, "choices": old["choices"], "corridors": [corridor]}, proposal, cfg)
    row, floor = report["corridors"][0], exchange.floor_of(corridor)
    place = build_model.Place(corridor, floor)
    elements = build_model.read_net(doc, build_model.start_ids(corridor, proposal), place, cfg["net_hops"])
    plan = build_plan.build(corridor, row, proposal, elements, floor, cfg)
    net = build_plan.Net(elements)
    progress(u"Звіряю з моделлю і лінками", 3, 4)
    clashes, walls = build_model.plan_clashes(doc, net, plan, place, old["choices"], cfg)
    failed = [u"%s: %s" % (k["title"], r) for k in row["checks"] if k["ok"] is False for r in k["rows"] or [k["text"]]]
    notes = [u"Прохід крізь стіну, перевірте отвір: %s" % w for w in walls]
    notes += [u"Разом із частинами зникнуть: %s (%d)" % kv for kv in sorted(build_model.lost_notes(doc, plan["delete"]).items())]
    return {"report": report, "corridor": row, "plan": plan, "net": net, "place": place, "notes": notes,
            "problems": plan["problems"] + [u"Клеш: " + c for c in clashes] + failed}


def summary(work):
    plan = work["plan"]
    return u"Видалити %d частин, пересунути %d, змінити довжину %d труб, накреслити %d нових і зробити %d з'єднань." % (
        len(plan["delete"]), len(set(i for m in plan["move"] for i in m["ids"])), len(plan["line"]), len(plan["draw"]),
        len(plan["join"]))


def save(doc, path, work, lines):
    """The list as a file next to the reports of the layouts."""
    folder = os.path.join(os.path.dirname(os.path.dirname(path)), "zone-layout")
    if not os.path.isdir(folder):
        os.makedirs(folder)
    name = os.path.join(folder, datetime.now().strftime("%Y-%m-%d %H-%M") + u".apply.md")
    with io.open(name, "w", encoding="utf-8") as f:
        f.write(u"# %s\n\n%s\n\n%s\n" % (work["corridor"]["title"], summary(work), u"\n".join(lines)))
    return name


def _rows(doc, work, texts):
    """Rows of a list: a double-click shows the parts named in the row, or the whole corridor."""
    data, c = work["report"], work["corridor"]
    rows = []
    for text in texts:
        ids = [int(i) for i in re.findall(r"\d{7,9}", text)]
        boxes = [e.get_BoundingBox(None) for e in [doc.GetElement(gc.make_id(i)) for i in ids] if e is not None]
        boxes = [b for b in boxes if b is not None]
        if boxes:
            box = gc.Box.of_points([p for b in boxes for p in (b.Min, b.Max)]).expanded(gc.to_ft(100))
            action = ui.show_place(data["model"], window.entry([box.lo.X, box.lo.Y, box.lo.Z], [box.hi.X, box.hi.Y, box.hi.Z],
                                                              ids), text, [data["choices"]["arch_link"]])
        else:
            g = c["segments"][0]
            action = layout_window._place(data, c, 0, c["length"], g["ceiling"], g["slab"], [], text)
        rows.append((text, action))
    return rows


def show(doc, info, work, tabs):
    ui.ResultWindow(TITLE, info, [(u"%s (%d)" % (name, len(texts)), _rows(doc, work, texts), [])
                                  for name, texts in tabs if texts]).show()


def main():
    doc = revit.doc
    files = proposals(doc.Title)
    if not files:
        forms.alert(u"Немає жодної пропозиції: спершу Corridor Data, потім попросіть Claude знайти варіанти.", title=TITLE)
        return
    chosen = ui.ChoiceWindow(TITLE)
    which = ui.Choice(chosen, u"Варіант", [(p, u"%s — %s" % (os.path.basename(p)[:-len(END)], exchange.read(p).get("title", u"")))
                                           for p in files], files[0])
    mode = ui.Choice(chosen, u"Що зробити", [
        ("list", u"Лише показати список змін"),
        ("trial", u"Пробний запуск: побудувати, перевірити і все відкотити"),
        ("apply", u"Застосувати до моделі (спершу список і підтвердження)")], "list",
        hint=u"Воркcети DC не чіпаю. Якщо хоч щось не вийде, модель лишиться як була.")
    if not chosen.ask():
        return
    path, mode, cfg = which.key, mode.key, layout_report.settings()
    with forms.ProgressBar(title=TITLE, cancellable=False) as bar:
        def progress(text, value, count):
            bar.title = u"%s — %s" % (TITLE, text)
            bar.update_progress(value, count)
        try:
            work = prepare(doc, path, cfg, progress)
        except ValueError as error:
            forms.alert(u"%s" % error, title=TITLE)
            return
    plan = work["plan"]
    todo = [(u"Що зміниться", plan["rows"]), (u"Зверніть увагу", work["notes"])]
    lines = [u"- " + t for _, texts in todo for t in texts]
    if work["problems"]:
        name = save(doc, path, work, [u"- НЕ МОЖНА: " + p for p in work["problems"]] + lines)
        show(doc, u"Цей варіант будувати не можна, модель не змінено.\n%s" % name, work,
             [(u"Що заважає", work["problems"])] + todo)
        return
    if mode == "list":
        name = save(doc, path, work, lines)
        show(doc, u"Модель не змінено. %s\n%s" % (summary(work), name), work, todo)
        return
    if not forms.alert(u"%s\n\n%s" % (summary(work), u"Пробний запуск: після перевірки все відкотиться." if mode == "trial" else
                                      u"Модель буде змінено. Скасувати можна одним Undo. Змінити модель?"),
                       title=TITLE, expanded=u"\n".join(plan["rows"] + work["notes"]), yes=True, no=True):
        return
    with forms.ProgressBar(title=TITLE, cancellable=False) as bar:
        def progress(text, value, count):
            bar.title = u"%s — %s" % (TITLE, text)
            bar.update_progress(value, count)
        result = build_model.run(doc, work["net"], plan, work["place"], cfg, mode == "trial", progress, work["report"]["choices"])
    info = u"Готово: модель змінено і перечитано, нових частин %d. Скасувати: Undo." % result["made"] if result["kept"] else \
        u"Пробний запуск відкочено, модель не змінено." if mode == "trial" else u"Не все вийшло, тому все відкочено: модель не змінено."
    outcome = [(u"Не вийшло", result["problems"]), (u"Нові клеші", result["clashes"]), (u"Інший тип фітинга", result["types"])]
    name = save(doc, path, work, [info, u""] + [u"- %s: %s" % (t, x) for t, xs in outcome for x in xs] + [u""] + lines)
    show(doc, u"%s\n%s" % (info, name), work, outcome + todo)
