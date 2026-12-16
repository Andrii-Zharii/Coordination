# -*- coding: utf-8 -*-
"""Check Openings: missing, empty, duplicate and too small openings of one level, against a chosen structural link.
The windows are shared with Clash in Zone (coordination.check_ui), the crossings are found by its logic.
Nothing in the model changes except the CLASH Navigator 3D view (double-click a row)."""
__persistentengine__ = True

from pyrevit import revit, forms

from coordination import check_ui as ui
from coordination import openings_check as oc
from coordination.clash import core as gc
from coordination.inventory import Levels


def ask(doc):
    """The choices of the user (see openings_check.build), or None."""
    last = oc.load_choices(doc.Title)
    levels = [name for _, name in Levels(doc).items]
    counts = oc.count_openings(doc)
    worksets = sorted(set(workset for workset, _ in counts))
    level = last.get("level")
    if level not in levels:   # the level of the open plan
        view_level = getattr(doc.ActiveView, "GenLevel", None)
        level = view_level.Name if view_level is not None and view_level.Name in levels else levels[0]

    def on_level(name):
        return dict((w, u"{} ({})".format(w, counts.get((w, name), 0))) for w in worksets)

    window = ui.ChoiceWindow(u"Check Openings")
    level_box = ui.Choice(window, u"Де шукати: рівень (Schedule Level отворів)",
                          [(n, u"{}   ({} отв.)".format(n, sum(c for (_, l), c in counts.items() if l == n)))
                           for n in levels], level,
                          hint=u"Місця без отвору шукаю в конструкціях лінка, які мають цей рівень базовим.",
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

    def problem():
        if link_box.key is None:
            return u"Оберіть лінк конструкцій."
        if not network_box.keys or not category_box.keys or not workset_box.keys:
            return u"Позначте хоча б одну мережу, одну категорію лінка і один воркcет отворів."
        return None

    window.check = problem
    if not window.ask():
        return None
    return {"structure_link": link_box.key, "level": level_box.key, "categories": category_box.keys,
            "networks": network_box.keys, "worksets": workset_box.keys}


def show(data, path):
    choices = data["choices"]
    info = u"{}, рівень {}. Отворів зі Schedule Level {}: {} ({}). Мережі: {}.".format(
        data["structure"], choices["level"], choices["level"], data["openings"],
        u", ".join(u"{} {}".format(k, v) for k, v in sorted(data["openings_by_workset"].items())),
        u", ".join(choices["networks"]).lower())
    if not data["level_in_link"]:
        info += u" У лінку НЕМАЄ рівня на цій висоті: місця без отвору не знайдено."
    info += u"\nУ дужках [ ] — ID елементів. Звіт: {}".format(path)
    tabs = []
    for kind, title in oc.KINDS:
        rows = []
        for number, row in enumerate(data[kind], 1):
            text = u"{}. {}".format(number, oc.row_text(kind, row))
            rows.append((text, ui.show_place(data["model"], oc.entry(row), text, [choices["structure_link"]])))
        through = len([r for r in data[kind] if r.get("kind", u"through") == u"through"])
        rest = u" + {} у кінці списку".format(len(rows) - through) if through < len(rows) else u""
        tabs.append((u"{} ({}{})".format(title, through, rest), rows))
    ui.ResultWindow(u"Check Openings", info, tabs).show()


doc = revit.doc
choices = ask(doc)
if choices:
    oc.save_choices(doc.Title, choices)
    with forms.ProgressBar(title=u"Check Openings", cancellable=False) as bar:
        def progress(text, value, count):
            bar.title = u"Check Openings — {}: {} з {}".format(text, value, count)
            bar.update_progress(value, count)
        data = oc.build(doc, choices, progress)
    show(data, oc.save(data))
