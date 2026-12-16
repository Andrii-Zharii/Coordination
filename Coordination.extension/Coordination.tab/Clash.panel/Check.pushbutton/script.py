# -*- coding: utf-8 -*-
"""Шукає колізії в зоні і в діапазоні висот від рівня: між елементами обраних воркcетів моделі та з обраними лінками.
Вікна спільні з Check Openings (coordination.check_ui)."""
__persistentengine__ = True

from datetime import datetime

from pyrevit import revit, DB, forms, script

from coordination import check_ui as ui
from coordination.clash import core as gc

doc = revit.doc
settings = gc.load_settings()
selected = gc.selection_ids(doc, revit.uidoc.Selection.GetElementIds())

ZONES = [(u"rect", u"Прямокутник на плані (вкажете після «Перевірити»)"), (u"grids", u"4 осі"),
         (u"level", u"Весь поверх")]
KIND_TABS = {u"mep": u"Мережі × мережі", u"touch": u"Зачіпає конструкцію", u"through": u"Крізь конструкцію",
             u"inside": u"Всередині конструкції"}


def ask():
    """All the choices of the check in one window. Returns them as a dict, or None."""
    levels = sorted(DB.FilteredElementCollector(doc).OfClass(DB.Level), key=lambda l: l.ProjectElevation)
    grids = sorted(g.Name for g in DB.FilteredElementCollector(doc).OfClass(DB.Grid))
    worksets = sorted(w.Name for w in DB.FilteredWorksetCollector(doc).OfKind(DB.WorksetKind.UserWorkset))
    links = dict((gc.link_display_name(l), l) for l in gc.loaded_links(doc))
    in_link = {}   # {link name: its categories}, read when the link is ticked
    zones = ([(u"selected", u"Виділені елементи (%d)" % len(selected))] if selected else []) + ZONES
    remembered = settings.get("link_categories")

    def link_categories(names, ticked):
        found = set()
        for name in names:
            if name not in in_link:
                in_link[name] = gc.document_categories(links[name].GetLinkDocument())
            found.update(in_link[name])
        return [(c, c, c in ticked) for c in sorted(found)]

    window = ui.ChoiceWindow(u"Clash in Zone")
    analysis = ui.Choice(window, u"Що аналізувати", gc.ANALYSES, settings.get("analysis", u"all"))

    def zone_changed():
        mode = zone.key
        grid_box.show(mode == u"grids")
        for block in (level, heights, focus):   # a selection brings its own zone and elements
            block.show(mode != u"selected")

    zone = ui.Choice(window, u"Де шукати: зона", zones,
                     u"selected" if selected else settings.get("zone_mode", u"grids"), changed=zone_changed)
    grid_box = ui.Checks(window, u"Осі: 2 в одному напрямку і 2 в іншому",
                         [(g, g, g in settings.get("grids", [])) for g in grids])
    level = ui.Choice(window, u"Рівень", [(l.Name, l.Name) for l in levels], settings.get("level"),
                      hint=u"Для прямокутника береться рівень відкритого плану.")
    heights = ui.Field(window, u"Висота від рівня, мм: низ і верх через пробіл", settings.get("heights", u"-1500 0"))
    ticked_focus = settings.get("focus", gc.DEFAULT_FOCUS_CATEGORIES)
    focus = ui.Checks(window, u"Мережі (з цієї моделі): що перевіряти",
                      [(c, c, c in ticked_focus) for c in gc.document_categories(doc)])
    workset_box = ui.Checks(window, u"Воркcети моделі",
                            [(w, w, w in settings.get("worksets", [u"EL", u"ME", u"PL"])) for w in worksets])

    def links_changed():
        ticked = set(category_box.keys)
        shown = set(key for key, _ in category_box.boxes)
        default = remembered if remembered is not None else gc.DEFAULT_LINK_CATEGORIES
        ticked.update(c for c in default if c not in shown)   # categories that appear now come with their default
        category_box.set_items(link_categories(link_box.keys, ticked))
        category_box.show(bool(link_box.keys))

    ticked_links = [n for n in settings.get("links", []) if n in links]
    link_box = ui.Checks(window, u"Лінки (можна жодного)", [(n, n, n in ticked_links) for n in sorted(links)],
                         changed=links_changed)
    category_box = ui.Checks(window, u"Категорії елементів у лінках",
                             link_categories(ticked_links, remembered if remembered is not None
                                             else gc.DEFAULT_LINK_CATEGORIES))
    category_box.show(bool(ticked_links))
    depth = ui.Field(window, u"Мінімальне заходження, мм", u"%g" % settings.get("min_depth", 10),
                     hint=u"Менші перетини (дотики фітингів) ігноруються.")
    zone_changed()

    def problem():
        mode = zone.key
        if mode is None or analysis.key is None:
            return u"Оберіть, що аналізувати і де шукати."
        if mode == u"grids" and len(grid_box.keys) != 4:
            return u"Потрібно рівно 4 осі."
        if mode == u"rect" and not isinstance(revit.active_view, DB.ViewPlan):
            return u"Відкрийте план поверху: прямокутник вказується на плані."
        if mode != u"selected":
            values = heights.numbers(2)
            if level.key is None or values is None or values[0] >= values[1]:
                return u"Оберіть рівень і введіть два числа висоти: низ, тоді верх."
            if not focus.keys:
                return u"Не обрано жодної категорії мереж."
            if not workset_box.keys and not link_box.keys:
                return u"Не обрано ні воркcетів, ні лінків."
        if depth.numbers(1) is None:
            return u"Мінімальне заходження — одне число."
        return None

    window.check = problem
    if not window.ask():
        return None
    return {"analysis": analysis.key, "zone_mode": zone.key, "grids": grid_box.keys, "level": level.key,
            "heights": u"%g %g" % tuple(heights.numbers(2)) if zone.key != u"selected" else None,
            "worksets": workset_box.keys, "focus": focus.keys, "links": link_box.keys,
            "link_categories": category_box.keys, "min_depth": depth.numbers(1)[0],
            "link_items": [links[n] for n in link_box.keys]}


def pick_rectangle():
    from Autodesk.Revit.UI.Selection import PickBoxStyle
    try:
        box = revit.uidoc.Selection.PickBox(PickBoxStyle.Directional,
                                            u"Вкажіть зону перевірки: два протилежні кути прямокутника")
    except Exception:
        script.exit()
    rect = [min(box.Min.X, box.Max.X), min(box.Min.Y, box.Max.Y), max(box.Min.X, box.Max.X), max(box.Min.Y, box.Max.Y)]
    if rect[2] - rect[0] < gc.to_ft(500) or rect[3] - rect[1] < gc.to_ft(500):
        forms.alert(u"Прямокутник замалий.", exitscript=True)
    return rect


choices = ask()
if choices is None:
    script.exit()
SELECTION = choices["zone_mode"] == u"selected"
analysis = choices["analysis"]
OPENINGS = analysis == u"openings"

zone_settings = {}
try:
    if SELECTION:
        zone, zone_text = gc.zone_of_elements(doc, selected)
    else:
        zone_settings = {"zone_mode": choices["zone_mode"], "level": choices["level"], "heights": choices["heights"]}
        if choices["zone_mode"] == u"rect":
            zone_settings["zone_rect"] = pick_rectangle()
            if revit.active_view.GenLevel is not None:
                zone_settings["level"] = revit.active_view.GenLevel.Name
        if choices["zone_mode"] == u"grids":
            zone_settings["grids"] = choices["grids"]
        merged = dict(settings)
        merged.update(zone_settings)
        zone, zone_text = gc.zone_from_settings(doc, merged)
except (ValueError, KeyError) as error:
    forms.alert(unicode(error), exitscript=True)

picked_ws = set(choices["worksets"])
focus = None if SELECTION else set(choices["focus"])   # for a selection the selected elements are what is checked
min_depth = choices["min_depth"]
settings.update(zone_settings)   # empty for a selection: the last zone stays for the next zone check
settings.update({"analysis": analysis, "worksets": sorted(picked_ws), "links": choices["links"], "min_depth": min_depth})
if focus is not None:
    settings["focus"] = sorted(focus)
if choices["links"]:
    settings["link_categories"] = sorted(choices["link_categories"])
gc.save_settings(settings)

host = gc.Source(doc)
with forms.ProgressBar(title=u"Пошук колізій... ({value} з {max_value})") as bar:
    near = gc.element_boxes(doc, selected) if SELECTION else None
    if SELECTION:   # the selected elements whatever their workset, and the chosen worksets around them
        items = [i for i in gc.collect(host, zone, near=near)
                 if i.workset in picked_ws or gc.id_int(i.element.Id) in selected]
    else:
        items = gc.collect(host, zone, worksets=picked_ws) if picked_ws else []
    for link in choices["link_items"]:
        items += gc.collect(gc.Source(doc, link), zone, categories=set(choices["link_categories"]), near=near)
    stats = {}
    found = gc.find_clashes(items, zone, min_depth_mm=min_depth, progress=bar.update_progress, focus=focus,
                            openings=gc.opening_boxes(host, zone), stats=stats, analysis=analysis,
                            only=selected if SELECTION else None)
    found, ignored_found = gc.split_ignored(doc, found)
    near_mm = settings.get("group_near_mm", gc.GROUP_NEAR_MM)
    far_mm = settings.get("group_far_mm", gc.GROUP_FAR_MM)
    clashes = gc.group_clashes(found, near_mm, far_mm)
    # the ones on the «не колізія» list go last: in the List and with boxes, skipped by Next / Previous
    ignored_groups = gc.mark_ignored_groups(gc.group_clashes(ignored_found, near_mm, far_mm))

region_error = None
placed = deleted = 0
try:
    placed, deleted = gc.place_regions(doc, clashes + ignored_groups, zone)
except Exception as error:
    region_error = unicode(error)

created = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
link_ids = [gc.id_int(l.Id) for l in choices["link_items"]]
gc.save_results({
    "document": doc.Title,
    "created": created,
    "zone": zone_text,
    "links": link_ids,
    "clashes": clashes + ignored_groups,
    "current": -1,
})


def rows(chosen):
    """A row per group, then (for groups of several clashes) a row per clash: 1.1, 1.2 ..."""
    result = []
    for index, group in enumerate(clashes + ignored_groups):
        if not chosen(group):
            continue
        result.append((gc.clash_label(index, group), ui.show_group(doc.Title, created, index)))
        members = group.get("members") or []
        if len(members) > 1:
            for number, member in enumerate(members):
                result.append((u"        " + gc.member_label(index, number, member),
                               ui.show_group(doc.Title, created, index, number)))
    return result


info = u"{}. Зона: {}.".format(dict(gc.ANALYSES)[analysis], zone_text)
info += u" Груп: {}, колізій: {}. Перевірено елементів: {}. Проходів крізь отвори й гільзи (не колізії): {}.".format(
    len(clashes), len(found), len(items), stats["in_openings"])
info += u"\nПеревіряється: {}. Воркcети: {}. Лінки: {}. Мінімальне заходження: {:g} мм. Версія коду: {}.".format(
    u"виділені елементи ({})".format(len(selected)) if SELECTION else u", ".join(sorted(focus)),
    u", ".join(sorted(picked_ws)) or u"-", u", ".join(choices["links"]) or u"-", min_depth, gc.code_version())
if region_error:
    info += u"\nБокси Clash Region не поставлено: {}".format(region_error)
else:
    info += u"\nБокси Clash Region: поставлено {}, старих у цій зоні видалено {}. Next / Previous — по групах.".format(
        placed, deleted)

tabs = []
for kind in gc.KIND_ORDER:
    groups = [g for g in clashes if g.get("kind", u"mep") == kind]
    if groups:
        title = u"Бракує отвору" if OPENINGS and kind == u"through" else KIND_TABS[kind]
        tabs.append((u"{} ({})".format(title, len(groups)),
                     rows(lambda g, kind=kind: not g.get("ignored") and g.get("kind", u"mep") == kind), None))
if ignored_groups:
    tabs.append((u"Не колізія ({})".format(len(ignored_groups)), rows(lambda g: g.get("ignored")), None))
passes = stats.get("opening_passes", []) if OPENINGS else []
if passes:
    tabs.append((u"З отвором — в порядку ({})".format(len(passes)), [
        (text, ui.show_place(doc.Title, p, text, link_ids)) for p, text in
        ((p, u"{}. {}  x  {}".format(n, gc.short_side(p["a"]), gc.short_side(p["b"]))) for n, p in enumerate(passes, 1))], None))
if tabs:
    ui.ResultWindow(u"План отворів" if OPENINGS else u"Clash in Zone", info, tabs).show()
else:
    forms.alert(u"Проходів без отвору не знайдено." if OPENINGS else u"Колізій не знайдено.", sub_msg=info)
