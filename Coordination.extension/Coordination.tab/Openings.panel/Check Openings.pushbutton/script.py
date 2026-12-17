# -*- coding: utf-8 -*-
"""Check Openings: missing, empty, duplicate and too small openings of one level, against a chosen structural link.
The windows are shared with Clash in Zone (coordination.check_ui), the crossings are found by its logic.
The check changes nothing in the model except the CLASH Navigator 3D view (double-click a row).
«Поставити отвір» under the list of missing openings places them for the selected rows (coordination.openings_place).
«Вирівняти по бетону» fits openings to the slab / wall they stand in (coordination.openings_align)."""
__persistentengine__ = True

import os

from System.Collections.Generic import List
from pyrevit import revit, forms, DB

from coordination import check_ui as ui
from coordination import openings_align as al
from coordination import openings_check as oc
from coordination import openings_place as op
from coordination.clash import core as gc
from coordination.inventory import Levels


def ask(doc):
    """The choices of the user (see openings_check.build), or None."""
    last = oc.load_choices(doc.Title)
    levels = [name for _, name in Levels(doc).items]
    counts = oc.count_openings(doc)
    worksets = sorted(set(workset for workset, _ in counts))
    box = oc.section_box(doc.ActiveView)
    level = last.get("level")
    if box:   # a 3D view with a section box is open: check the box
        level = oc.BOX
    if level not in levels and not (level == oc.BOX and box):   # the level of the open plan
        view_level = getattr(doc.ActiveView, "GenLevel", None)
        level = view_level.Name if view_level is not None and view_level.Name in levels else levels[0]

    places = [(n, u"{}   ({} отв.)".format(n, sum(c for (_, l), c in counts.items() if l == n))) for n in levels]
    if box:
        size = u" x ".join(u"%.1f" % (gc.to_mm(box.hi[k] - box.lo[k]) / 1000.0) for k in range(3))
        places.insert(0, (oc.BOX, u"Section box виду «{}» ({} м): усе в ньому, будь-якого рівня".format(
            doc.ActiveView.Name, size)))
        inside = og_count([o for o in oc.model_openings(doc, oc.settings()["skip_workset_marker"].upper())
                           if box.contains(o.box.center())])

    def on_level(name):
        if name == oc.BOX:
            return dict((w, u"{} ({} у боксі)".format(w, inside.get(w, 0))) for w in worksets)
        return dict((w, u"{} ({})".format(w, counts.get((w, name), 0))) for w in worksets)

    window = ui.ChoiceWindow(u"Check Openings")
    level_box = ui.Choice(window, u"Де шукати: рівень (Schedule Level отворів) або section box", places, level,
                          hint=u"Рівень: місця без отвору шукаю в конструкціях лінка, які мають цей рівень базовим. "
                               u"Section box є у списку, коли відкрито 3D-вид з увімкненим боксом.",
                          changed=lambda: workset_box.set_texts(on_level(level_box.key)))
    network_box = ui.Checks(window, u"Мережі (з цієї моделі)",
                            [(t, t, t in last.get("networks", [t])) for t, _ in oc.NETWORKS])
    link_box = ui.Choice(window, u"Лінк конструкцій",
                         [(gc.id_int(l.Id), gc.link_display_name(l)) for l in gc.loaded_links(doc)],
                         last.get("structure_link"))
    category_box = ui.Checks(window, u"Категорії елементів у лінку",
                             [(t, t, t in last["categories"] if "categories" in last else on)
                              for t, _, on in oc.CATEGORIES])
    texts = on_level(level)
    workset_box = ui.Checks(window, u"Воркcети отворів (отворів на рівні)",
                            [(w, texts[w], w in last.get("worksets", worksets)) for w in worksets],
                            hint=u"Рахую лише отвори позначених воркcетів. Якщо отвір є, але на іншому воркcеті, "
                                 u"місце буде у списку «Бракує отвору» з його ID.")

    found = op.families(doc)
    remembered = last.get("families", {})
    family_boxes = {}
    for kind, title, _, _ in op.KINDS:
        suitable, default = op.offered(found, kind)
        names = [f.name for f in suitable]
        family_boxes[kind] = ui.Choice(window, title + u" (родина для «Поставити отвір»)",
                                       [(f.name, u"{}   ({} у моделі)".format(f.name, f.count)) for f in suitable],
                                       remembered[kind] if remembered.get(kind) in names
                                       else default.name if default is not None else None)
    new_worksets = sorted(w.Name for w in DB.FilteredWorksetCollector(doc).OfKind(DB.WorksetKind.UserWorkset)
                          if u"DC" not in w.Name.upper())
    usual = op.op.settings().get("workset", u"Openings")
    if usual not in new_worksets and worksets:
        usual = max(worksets, key=lambda w: sum(c for (name, _), c in counts.items() if name == w))
    new_box = ui.Choice(window, u"Воркcет нових отворів", [(w, w) for w in new_worksets], last.get("new_workset", usual))

    def problem():
        if link_box.key is None:
            return u"Оберіть лінк конструкцій."
        if not network_box.keys or not category_box.keys or not workset_box.keys:
            return u"Позначте хоча б одну мережу, одну категорію лінка і один воркcет отворів."
        if new_box.key in worksets and new_box.key not in workset_box.keys:
            return u"Воркcет нових отворів ({}) не позначено у «Воркcети отворів»: перевірка їх не побачить.".format(
                new_box.key)
        return None

    window.check = problem
    report = oc.last_report(doc.Title)
    if report:
        window.offer_reopen(u"Відкрити останній список ({})".format(os.path.basename(report)[:-5]))
    accepted = window.ask()
    if not accepted and not window.reopened:
        return None
    return {"reopen": report if window.reopened else None, "structure_link": link_box.key, "level": level_box.key,
            "box": [[round(gc.to_mm(v), 1) for v in (p.X, p.Y, p.Z)] for p in (box.lo, box.hi)] if box else None,
            "categories": category_box.keys, "networks": network_box.keys, "worksets": workset_box.keys,
            "new_workset": new_box.key, "families": dict((kind, box.key) for kind, box in family_boxes.items())}


def og_count(openings):
    """{workset: number of openings}."""
    result = {}
    for opening in openings:
        result[opening.workset] = result.get(opening.workset, 0) + 1
    return result


def show_missing(data, row, text):
    """Double-click on a missing opening: the place in 3D, and what «Поставити отвір» would place there."""
    show_place = ui.show_place(data["model"], oc.entry(row), text, [data["choices"]["structure_link"]])

    def run(uidoc):
        status = show_place(uidoc)
        if status != text:   # another model is active
            return status
        try:
            chosen = op.Families(uidoc.Document, data["choices"]["families"])
            return status + u"\nОтвір: " + u"; ".join(op.text(p) for p in op.plans(uidoc.Document, row, chosen))
        except ValueError as error:
            return status + u"\nОтвір автоматично не поставити: {}.".format(error)
    return run


def placing_tool(data, path, order):
    """The button «Поставити отвір» under the list of missing openings. order: number of the row at every position."""
    # {row number: ids of the openings placed}, kept in the report for the next time the list is opened
    done = dict((int(n), ids) for n, ids in data.get("placed", {}).items())

    def run(uidoc, positions):
        doc = uidoc.Document
        if doc.Title != data["model"]:
            return u"Цей список для моделі {}. Зробіть її активною.".format(data["model"]), {}
        numbers = [order[p] for p in positions]
        rows = [(n, data["missing"][n]) for n in numbers]
        standing = [n for n, _ in rows if any(doc.GetElement(gc.make_id(i)) is not None for i in done.get(n, []))]
        rows = [(n, r) for n, r in rows if n not in standing]   # after Undo the opening can be placed again
        if not rows:
            return u"Тут отвір уже поставлено.", {}
        doubtful = [(n, op.warning(r)) for n, r in rows if op.warning(r)]
        if len(rows) == 1 and doubtful:
            if not forms.alert(u"Рядок {}: {}.\n\nПоставити отвір?".format(rows[0][0] + 1, doubtful[0][1]),
                               yes=True, no=True):
                return u"Отвір не поставлено.", {}
        elif len(rows) > 1:   # several at once: only the clear places, after a look at the list
            skip = set(n for n, _ in doubtful)
            rows = [(n, r) for n, r in rows if n not in skip]
            chosen = op.Families(doc, data["choices"]["families"])
            lines, ready = [], []
            for n, r in rows:
                try:
                    lines.append(u"{}. {}".format(n + 1, u"; ".join(op.text(p) for p in op.plans(doc, r, chosen))))
                    ready.append((n, r))
                except ValueError as error:
                    doubtful.append((n, u"{}".format(error)))
            rows = ready
            left = u"\n".join(u"{}. {}".format(n + 1, why) for n, why in sorted(doubtful))
            if not rows:
                return u"Жодного місця не можна поставити без перегляду:\n" + left, {}
            if not forms.alert(u"Поставити отвори: {} на воркcет {}?".format(len(rows), data["choices"]["new_workset"]),
                               sub_msg=u"\n".join(lines), yes=True, no=True,
                               expanded=u"Не ставлю, перегляньте по одному:\n" + left if left else None):
                return u"Отвори не поставлено.", {}
        if len(rows) == 1:   # the view first, so that one Undo takes back the opening
            show_missing(data, rows[0][1], u"")(uidoc)
        placed, failed = op.place(doc, rows, data["choices"])
        done.update(placed)
        if placed:
            data["placed"] = dict((u"%d" % n, i) for n, i in done.items())
            oc.save(data, path)
        ids = [i for n in sorted(placed) for i in placed[n]]
        if ids:
            uidoc.Selection.SetElementIds(List[DB.ElementId]([gc.make_id(i) for i in ids]))
        status = u"Поставлено отворів: {} [{}]. Скасувати: Ctrl+Z.".format(len(ids), u", ".join(str(i) for i in ids)) \
            if ids else u"Отвір не поставлено."
        for n, why in sorted(failed.items()):
            status += u"\nРядок {}: {}.".format(n + 1, why)
        return status, dict((order.index(n), u"✚ ") for n in placed)
    return ui.Tool(u"Поставити отвір", run)


def dismissing_tool(data, order, refresh, back):
    """«Отвір не потрібен»: the place goes to the 'not a clash' list of Clash in Zone, so no check shows it as missing.
    back: the opposite button, «Повернути в перевірку»."""
    def run(uidoc, positions):
        doc = uidoc.Document
        if doc.Title != data["model"]:
            return u"Цей список для моделі {}. Зробіть її активною.".format(data["model"]), {}
        for number in [order[p] for p in positions]:
            row = data["missing"][number]
            clashes = oc.pieces(doc, row)
            if back:
                gc.unignore(doc, [gc.clash_key(c) for c in clashes])
            else:
                gc.ignore_clashes(doc, clashes, u"no_opening", u"", u"Check Openings", oc.row_text(u"missing", row))
        refresh(doc)
        return (u"Повернуто у «Бракує отвору»: {}." if back else
                u"Отвір не потрібен, місць: {}. Вони в останній вкладці, там їх можна повернути.").format(len(positions)), {}
    return ui.Tool(u"Повернути в перевірку" if back else u"Отвір не потрібен", run)


def standing_row(doc, row):
    """The row with the ID that is in the model now: an aligned opening may have a new one, Undo brings the old back."""
    for value in (row.get("new_id"), row["opening_id"]):
        if value and doc.GetElement(gc.make_id(value)) is not None:
            return dict(row, opening_id=value)
    return None


def show_unfit(data, row, text):
    def run(uidoc):
        now = standing_row(uidoc.Document, row) if uidoc.Document.Title == data["model"] else row
        if now is None:
            return u"Цього отвору вже немає в моделі."
        return ui.show_place(data["model"], oc.entry(now), text, [data["choices"]["structure_link"]])(uidoc)
    return run


def aligning_tool(data, path):
    """«Вирівняти по бетону» under the openings that do not match the concrete."""
    def run(uidoc, positions):
        doc = uidoc.Document
        if doc.Title != data["model"]:
            return u"Цей список для моделі {}. Зробіть її активною.".format(data["model"]), {}
        link = doc.GetElement(gc.make_id(data["choices"]["structure_link"]))
        if link is None or link.GetLinkDocument() is None:
            return u"Лінк конструкцій не завантажено.", {}
        cfg, bics, cache = oc.settings(), oc.structure_bics(data["choices"]), {}
        keys = set(int(b) for b in bics)
        lines, ready, left, lost = [], {}, [], 0
        for n in positions:
            row = standing_row(doc, data["unfit"][n])
            element = doc.GetElement(gc.make_id(row["opening_id"])) if row is not None else None
            fresh = al.check(link, element, keys, cfg, cache) if element is not None else None   # as it is now
            if fresh is None:
                left.append(u"{}. уже гаразд або отвору немає".format(n + 1))
            elif fresh["doubtful"] and len(positions) > 1:
                left.append(u"{}. {}: велика різниця, вирівнюйте окремо".format(n + 1, fresh["note"]))
            else:
                ready[row["opening_id"]] = n
                lines.append(u"{}. [{}] {}: {}".format(n + 1, row["opening_id"], fresh["note"], al.WAYS[fresh["way"]]))
                others = al.neighbours(doc, element) if fresh["way"] == u"plane" else []
                if others:
                    lines.append(u"     на тій самій площині, зсунуться разом: {}".format(u", ".join(str(i) for i in others)))
                if fresh["way"] == u"replace":
                    lost += len(al.tags_and_dimensions(element)[1])
        if not ready:
            return u"Нічого вирівнювати:\n" + u"\n".join(left), {}
        if lost:
            lines.append(u"Розміри (dimensions), прив'язані до замінених отворів, зникнуть: {}.".format(lost))
        if not forms.alert(u"Вирівняти отвори по бетону: {}?".format(len(ready)), sub_msg=u"\n".join(lines), yes=True,
                           no=True, expanded=u"Не чіпаю:\n" + u"\n".join(left) if left else None):
            return u"Отвори не змінено.", {}
        done, failed = al.align(doc, link, sorted(ready), bics, cfg)
        for old, new in done.items():
            data["unfit"][ready[old]]["new_id"] = new
        if done:
            oc.save(data, path)
            uidoc.Selection.SetElementIds(List[DB.ElementId]([gc.make_id(i) for i in done.values()]))
        status = u"Вирівняно отворів: {}. Скасувати: Ctrl+Z.".format(len(done))
        for old, why in sorted(failed.items()):
            status += u"\nРядок {}: {}.".format(ready[old] + 1, why)
        return status, dict((ready[old], u"✚ ") for old in done)
    return ui.Tool(u"Вирівняти по бетону", run)


def marking_tool(data):
    """«Виправити позначку»: the floor mark on in slabs only."""
    def run(uidoc, positions):
        doc = uidoc.Document
        if doc.Title != data["model"]:
            return u"Цей список для моделі {}. Зробіть її активною.".format(data["model"]), {}
        rows = dict((data["mark"][n]["opening_id"], n) for n in positions)
        lines = [u"{}. {}".format(n + 1, oc.row_text(u"mark", data["mark"][n])) for n in positions]
        if not forms.alert(u"Виправити «{}» в отворах: {}?".format(data["mark"][positions[0]]["name"], len(rows)),
                           sub_msg=u"У плиті позначка буде, у стіні, балці й колоні ні.",
                           expanded=u"\n".join(lines), yes=True, no=True):
            return u"Отвори не змінено.", {}
        with revit.Transaction(u"Позначка плити в отворах: {}".format(len(rows)), doc=doc):
            changed = op.op.set_floor_marks(doc, sorted(rows))
        good = []   # read back
        for value in rows:
            element = doc.GetElement(gc.make_id(value))
            mark = op.op.floor_mark(element) if element is not None else None
            if mark is not None and bool(mark[0].AsInteger()) == mark[1]:
                good.append(value)
        status = u"Виправлено отворів: {}. Скасувати: Ctrl+Z.".format(len(changed))
        if len(good) < len(rows):
            status += u"\nНе вдалося: {}.".format(u", ".join(str(v) for v in sorted(set(rows) - set(good))))
        return status, dict((rows[v], u"✚ ") for v in good)
    return ui.Tool(u"Виправити позначку", run)


def aligned(doc, data):
    """Numbers of the rows aligned from this list and not undone."""
    link = doc.GetElement(gc.make_id(data["choices"]["structure_link"]))
    if link is None or link.GetLinkDocument() is None:
        return set()
    keys, cfg, cache, result = set(int(b) for b in oc.structure_bics(data["choices"])), oc.settings(), {}, set()
    for n, row in enumerate(data.get("unfit", [])):
        element = doc.GetElement(gc.make_id(row["new_id"])) if row.get("new_id") else None
        if element is not None and al.check(link, element, keys, cfg, cache) is None:
            result.add(n)
    return result


def make_tabs(doc, data, path, refresh):
    link = [data["choices"]["structure_link"]]
    standing = set(int(n) for n, ids in data.get("placed", {}).items()   # placed from this list, and not undone
                   if any(doc.GetElement(gc.make_id(i)) is not None for i in ids))
    away = oc.dismissed(doc, data["missing"])

    def missing_rows(order):
        rows = []
        for n in order:
            text = u"{}. {}".format(n + 1, oc.row_text(u"missing", data["missing"][n]))
            rows.append((u"✚ " + text if n in standing else text, show_missing(data, data["missing"][n], text)))
        return rows

    tabs = []
    for kind, title in oc.KINDS:
        if kind == u"missing":
            order = [n for n, gone in enumerate(away) if not gone]
            through = len([n for n in order if data[kind][n]["kind"] == u"through"])
            rest = u" + {} у кінці списку".format(len(order) - through) if through < len(order) else u""
            tabs.append((u"{} ({}{})".format(title, through, rest), missing_rows(order),
                         [placing_tool(data, path, order), dismissing_tool(data, order, refresh, False)]))
            continue
        if kind not in data:   # a list saved before this check existed
            tabs.append((title + u" (запустіть перевірку)", [], []))
            continue
        if kind == u"unfit":
            good, rows = aligned(doc, data), []
            for n, row in enumerate(data[kind]):
                text = u"{}. {}".format(n + 1, oc.row_text(kind, row))
                rows.append((u"✚ " + text if n in good else text, show_unfit(data, row, text)))
            tabs.append((u"{} ({})".format(title, len(rows)), rows, [aligning_tool(data, path)]))
            continue
        rows = []
        for number, row in enumerate(data[kind], 1):
            text = u"{}. {}".format(number, oc.row_text(kind, row))
            rows.append((text, ui.show_place(data["model"], oc.entry(row), text, link)))
        tabs.append((u"{} ({})".format(title, len(rows)), rows, [marking_tool(data)] if kind == u"mark" else []))
    order = [n for n, gone in enumerate(away) if gone]
    tabs.append((u"Отвір не потрібен ({})".format(len(order)), missing_rows(order),
                 [dismissing_tool(data, order, refresh, True)]))
    return tabs


def show(doc, data, path):
    choices = data["choices"]
    where = u"рівень {}. Отворів зі Schedule Level {}".format(choices["level"], choices["level"]) \
        if choices["level"] != oc.BOX else u"section box {} … {} мм. Отворів у боксі".format(*choices["box"])
    info = u"Перевірка {}. {}, {}: {} ({}). Мережі: {}.".format(
        data["created"][:16], data["structure"], where, data["openings"],
        u", ".join(u"{} {}".format(k, v) for k, v in sorted(data["openings_by_workset"].items())),
        u", ".join(choices["networks"]).lower())
    if not data["level_in_link"]:
        info += u" У лінку НЕМАЄ рівня на цій висоті: місця без отвору не знайдено."
    info += u"\nУ дужках [ ] — ID елементів. Звіт: {}".format(path)

    def refresh(doc):
        window.fill(make_tabs(doc, data, path, refresh))

    window = ui.ResultWindow(u"Check Openings", info, make_tabs(doc, data, path, refresh))
    window.show()


doc = revit.doc
choices = ask(doc)
if choices and choices["reopen"]:
    data = oc.load_report(choices["reopen"])
    for key in ("families", "new_workset"):   # what to place: as in the window now
        data["choices"][key] = choices[key]
    show(doc, data, choices["reopen"])
elif choices:
    del choices["reopen"]
    oc.save_choices(doc.Title, choices)
    with forms.ProgressBar(title=u"Check Openings", cancellable=False) as bar:
        def progress(text, value, count):
            bar.title = u"Check Openings — {}: {} з {}".format(text, value, count)
            bar.update_progress(value, count)
        data = oc.build(doc, choices, progress)
    show(doc, data, oc.save(data))
