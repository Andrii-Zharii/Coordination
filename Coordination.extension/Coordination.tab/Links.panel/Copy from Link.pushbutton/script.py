# -*- coding: utf-8 -*-
"""Відкрийте план поверху і натисніть. Межі поверху — за плитами лінка конструкцій: від низу плити підлоги до низу плити над поверхом. Або відкрийте 3D-вид із section box: межі — сам box (план і висота). Видаляє елементи поверху на ворксеті PL і копіює їх заново з лінка PL. Стояки не чіпає. Спірні місця позначає кубами Copy Check. Shift+Click — вибрати інші лінки або ворксет."""
from pyrevit import revit, DB, forms, script, EXEC_PARAMS
from coordination import link_copy as L

doc = revit.doc
view = revit.active_view
output = script.get_output()
config = script.get_config("Coordination.CopyFromLink")
cfg = L.settings()
NO_SLAB_LINK = u"— без лінка конструкцій (межі = рівні) —"

if not doc.IsWorkshared:
    forms.alert(u"У цій моделі немає ворксетів.", exitscript=True)
BOX = isinstance(view, DB.View3D)   # zone = the section box of this 3D view
if BOX and not view.IsSectionBoxActive:
    forms.alert(u"У цього 3D-виду вимкнено Section Box. Увімкніть його і підтягніть до зони, яку треба оновити.",
                exitscript=True)
if not BOX and (not isinstance(view, DB.ViewPlan) or view.GenLevel is None):
    forms.alert(u"Відкрийте план поверху або 3D-вид із section box, де треба оновити елементи.", exitscript=True)
if L.box_symbol(doc, cfg) is None:
    forms.alert(u"У моделі немає сімейства «%s» для кубів спірних місць.\n\n"
                u"Створіть його (наприклад, копію Clash Region з іншою назвою і тими самими "
                u"параметрами Width, Length, Height) і завантажте в модель." % cfg["box_family"],
                exitscript=True)

links = L.loaded_links(doc)
if not links:
    forms.alert(u"У моделі немає завантажених лінків.", exitscript=True)
by_name = dict(links)
titles = sorted(by_name)


def ordered(words):
    first = [t for t in titles if any(w in t.upper() for w in words)]
    return first + [t for t in titles if t not in first]


# Remembered choice; Shift+Click or anything missing asks again.
ws_name = config.get_option("workset", "PL")
link_name = config.get_option("link", "")
slab_name = config.get_option("slab_link", "")
workset = L.workset_by_name(doc, ws_name)
if (EXEC_PARAMS.config_mode or workset is None or link_name not in by_name
        or (slab_name not in by_name and slab_name != NO_SLAB_LINK)):
    names = sorted(w.Name for w in L.user_worksets(doc))
    if ws_name in names:
        names = [ws_name] + [n for n in names if n != ws_name]
    pick = forms.SelectFromList.show(names, title=u"Елементи якого ворксету оновити?", button_name=u"Далі")
    if not pick:
        script.exit()
    ws_name = pick
    workset = L.workset_by_name(doc, ws_name)
    pick = forms.SelectFromList.show(ordered([ws_name.upper()]), title=u"З якого лінка копіювати мережі?",
                                     button_name=u"Далі")
    if not pick:
        script.exit()
    link_name = pick
    pick = forms.SelectFromList.show(ordered([u"STR", u"CON", u"KON", u"S-", u"קונ"]) + [NO_SLAB_LINK],
                                     title=u"З якого лінка брати плити (конструкції)?", button_name=u"Вибрати")
    if not pick:
        script.exit()
    slab_name = pick
    config.set_option("workset", ws_name)
    config.set_option("link", link_name)
    config.set_option("slab_link", slab_name)
    script.save_config()

link = by_name[link_name]
slab_link = by_name.get(slab_name)

xy = None
if not BOX and view.CropBoxActive:
    WHOLE, CROP = u"Весь поверх", u"Лише в межах crop box"
    choice = forms.CommandSwitchWindow.show([WHOLE, CROP], message=u"Яку частину поверху оновити?")
    if not choice:
        script.exit()
    if choice == CROP:
        xy = L.crop_xy(view)

if BOX:
    floor = L.SectionBoxZone(doc, view)
    level = floor.level
else:
    level = view.GenLevel
    floor = L.Floor(doc, level, slab_link, cfg, xy)
p = L.plan(doc, floor, workset, link)


def mm(z):
    return z * 304.8


def box_text():
    """'section box: висота −2350…7350 мм, рівні B01, L00 (у плані 12.3 × 8.0 м)'."""
    lo, hi = floor.search_box()
    inside = u", ".join(l.Name for l in floor.levels_inside) or u"—"
    return u"section box: висота %.0f…%.0f мм, рівні всередині: %s, у плані %.1f × %.1f м" % (
        mm(floor.z0), mm(floor.z1), inside, (floor.box_max.X - floor.box_min.X) * 0.3048,
        (floor.box_max.Y - floor.box_min.Y) * 0.3048)


def slabs_text(slabs):
    if not slabs:
        return u"не знайдено — межа за рівнем"
    t = [s.thickness_mm for s in slabs]
    return u"%d шт., товщина %.0f–%.0f мм" % (len(slabs), min(t), max(t))


output.print_md(u"## Copy from Link: %s" % view.Name)
up_name = floor.up_level.Name if floor.up_level is not None else u"—"
if BOX:
    output.print_md(u"Ворксет **%s**, мережі з лінка **%s**, зона — %s. Межі — низ і верх section box "
                    u"(плити не використовуються). Елемент у зоні, якщо центр його габариту в межах box у плані." % (
                        ws_name, link_name, box_text()))
else:
    output.print_md(u"Ворксет **%s**, мережі з лінка **%s**, плити з лінка **%s**%s." % (
        ws_name, link_name, slab_name, u", лише crop box" if xy else u", весь поверх"))
    output.print_md(u"Плити підлоги %s: %s. Плити над поверхом (стеля, рівень %s): %s. "
                    u"Шукаю плити з верхом від −%d до +%d мм від рівня (Rules Settings, `copy_from_link`)." % (
                        level.Name, slabs_text(floor.own), up_name, slabs_text(floor.up),
                        cfg["slab_top_below_level_mm"], cfg["slab_top_above_level_mm"]))
if floor.skipped:
    output.print_md(u"Пропущено рівні без плит у лінку конструкцій: %s." % u", ".join(
        u"«%s» (%+.0f мм)" % (l.Name, l.ProjectElevation * 304.8) for l in floor.skipped))
output.print_md(u"Видалити (старі): **%d**. Скопіювати з лінка (нові): **%d**." % (len(p["delete"]), len(p["copy"])))
output.print_md(u"Стояки (виходять і нижче плити підлоги, і вище стелі) не чіпаються: у моделі %d, у лінку %d; "
                u"нових стояків з лінка буде вставлено: %d." % (
                    len(p["host_risers"]), len(p["link_risers"]), len(p["new_risers"])))
if p["borrowed"]:
    output.print_md(u"**Зайняті іншим користувачем, не будуть видалені (%d):** %s" % (
        len(p["borrowed"]), output.linkify(p["borrowed"][:200])))

if not p["delete"] and not p["copy"]:
    forms.alert(u"У %s немає ні елементів %s, ні елементів лінка %s." % (
        u"section box" if BOX else u"на поверсі", ws_name, link_name), exitscript=True)

moved = len([c for c in p["compare"] if c[0] == "moved"])
missing = len([c for c in p["compare"] if c[0] == "only_host"])
where = (u"Зона: section box, висота %.0f…%.0f мм" % (mm(floor.z0), mm(floor.z1)) if BOX else
         u"Поверх %s → стеля %s%s" % (level.Name, up_name, u" (crop box)" if xy else u""))
msg = (u"%s\n\n1. Видалити старі елементи %s: %d\n2. Скопіювати з лінка %s: %d\n\n"
       u"Стояки не чіпаються (у моделі %d). Нових стояків з лінка: %d, зсунутих: %d, немає в лінку: %d.\n"
       u"Спірні місця позначаться кубами «%s»." % (
           where, ws_name, len(p["delete"]), link_name, len(p["copy"]),
           len(p["host_risers"]), len(p["new_risers"]), moved, missing, cfg["box_family"]))
if not BOX and (not floor.own or not floor.up):
    msg += u"\n\nУВАГА: плити %s не знайдено — межа взята за рівнем." % (
        u"підлоги" if not floor.own else u"стелі")
if p["borrowed"]:
    msg += u"\n\n%d елементів зайняті іншим користувачем і залишаться." % len(p["borrowed"])
msg += u"\n\nПродовжити?"
if not forms.alert(msg, yes=True, no=True):
    script.exit()

group = L.start(doc)
res = L.run(doc, p, link, workset)
if res["errors"]:
    group.RollBack()
    output.print_md(u"**Не виконано (крок: %s), модель не змінено:**" % res["step"])
    for e in sorted(set(res["errors"]))[:10]:
        output.print_md(u"- %s" % e)
    forms.alert(u"Не виконано на кроці «%s», модель не змінено:\n%s" % (
        res["step"], u"\n".join(sorted(set(res["errors"]))[:5])), exitscript=True)

boxes = L.collect_boxes(p, res, L.new_ids_finder(doc, res["new_ids"]))
try:
    placed, removed = L.place_boxes(doc, floor, boxes, cfg)
except Exception as ex:
    group.RollBack()
    forms.alert(u"Не вдалося поставити куби «%s», модель не змінено:\n%s" % (cfg["box_family"], ex),
                exitscript=True)
group.Assimilate()

link_ids = [L.idv(link.Id)] + ([L.idv(slab_link.Id)] if slab_link is not None else [])
try:
    L.save_results(doc, view, boxes, link_ids)
except Exception as ex:
    output.print_md(u"**Список кубів для навігатора не збережено:** %s" % ex)

new_ids = res["new_ids"]
if new_ids:
    revit.get_selection().set_to(new_ids)
output.print_md(u"### Готово: видалено %d, вставлено %d %s" % (
    len(p["delete"]), len(new_ids), output.linkify(new_ids[:200])))
if res["disconnected"]:
    output.print_md(u"Від'єднано від стояків лінка: %d; знову приєднано до стояків моделі: %d." % (
        res["disconnected"], res["joined"]))
output.print_md(u"### Куби «%s»: %d (старих видалено: %d)" % (cfg["box_family"], placed, removed))
if boxes:
    rows = [[b["name"], b["comment"], output.linkify([DB.ElementId(b["box_id"])] +
                                                     [DB.ElementId(i) for i in b["ids"][:20]])]
            for b in boxes]
    output.print_table(rows, columns=[u"Куб", u"Причина", u"Показати"])
    output.print_md(u"Переглядати по черзі: кнопки **Check ◀ / Check List / Check ▶** на панелі Links.")
forms.alert(u"Готово.\nВидалено старих: %d\nВставлено з %s: %d (виділені)\nКубів «%s»: %d — список у звіті, "
            u"перегляд кнопками Check ◀ / ▶." % (len(p["delete"]), link_name, len(new_ids),
                                                cfg["box_family"], placed))
