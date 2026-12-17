# -*- coding: utf-8 -*-
"""Places the openings picked in the list of Check Openings (user, 2026-12-16: right from the list, automatically).

Where the opening goes and how big it is comes from «Opening Here» (openings_fill.plan_here): the face of the linked
concrete where the network enters it, a size that covers the whole network inside, depth = thickness there.
Own here: the families and the workset are chosen in the window of Check Openings (nothing is tied to a project),
the Schedule Level is the checked level, and several rows are placed at once.
One click = one undo step.
"""
from pyrevit import DB

from coordination import openings as op
from coordination import openings_fill as fill
from coordination import openings_gap as og
from coordination.clash import core as gc

# kinds of networks: key, title, category of the opening families usually used for them, families to offer
KINDS = ((u"pipe", u"Отвір для труб", DB.BuiltInCategory.OST_PlumbingFixtures, u"round"),
         (u"duct", u"Отвір для повітропроводів", DB.BuiltInCategory.OST_MechanicalEquipment, u"rect"),
         (u"tray", u"Отвір для лотків", DB.BuiltInCategory.OST_ElectricalFixtures, u"rect"))
ROUND_WORDS = (u"עגול", u"ROUND")
RECT_WORDS = (u"מרובע", u"RECT")
# instance parameters of the opening families met so far; the first one the family has is used
PARAMETERS = {u"width": (u"Width", u"b"), u"height": (u"Highet", u"Height", u"h")}
DEPTH = {True: (u"H", u"Depth"), False: (u"Depth",)}   # round family (H is its depth), rectangular family
COMMENT = u"auto-check"


def _diameter_names():
    return list(op.settings().get("diameter_parameters", [])) + [u"Diameter", u"GeneralDiameter"]


class Family(object):
    """An opening family that can be placed on a face."""

    def __init__(self, name, symbols, used):
        self.name = name
        self.category = gc.id_int(symbols[0].Category.Id)
        self.diameters = sorted(((op.symbol_diameter_mm(s, _diameter_names()), s) for s in symbols),
                                key=lambda x: x[0] or 0)
        text = name.upper()
        self.round = any(w in text for w in ROUND_WORDS)
        self.rect = any(w in text for w in RECT_WORDS)
        if not self.round and not self.rect:   # the name does not tell: offered for both
            self.round = self.rect = True
        self.round = self.round and any(d for d, _ in self.diameters)   # a round one has a type per diameter
        counts = [(used.get(gc.id_int(s.Id), 0), s) for s in symbols]
        self.count = sum(n for n, _ in counts)
        self.symbol = max(counts, key=lambda x: x[0])[1]   # its most used type


def families(doc):
    """The opening families of the model that are placed on a face, the most used first."""
    by_name = {}
    for symbol in DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol):
        if symbol.Category is None or symbol.Category.CategoryType != DB.CategoryType.Model:
            continue
        if not gc.is_opening_name((u"%s %s" % (symbol.FamilyName, op._type_name(symbol))).upper(), symbol.Category):
            continue
        if symbol.Family.FamilyPlacementType == DB.FamilyPlacementType.WorkPlaneBased:
            by_name.setdefault(symbol.FamilyName, []).append(symbol)
    used = {}   # {type id: instances}
    categories = dict((gc.id_int(s[0].Category.Id), s[0].Category.Id) for s in by_name.values())
    for category in categories.values():
        for element in DB.FilteredElementCollector(doc).OfCategoryId(category).OfClass(DB.FamilyInstance):
            value = gc.id_int(element.GetTypeId())
            used[value] = used.get(value, 0) + 1
    result = [Family(name, symbols, used) for name, symbols in by_name.items()]
    return sorted(result, key=lambda f: (-f.count, f.name))


def offered(found, kind):
    """(families for this kind of network, the default one): of its own category and the most used."""
    _, _, category, shape = [k for k in KINDS if k[0] == kind][0]
    suitable = [f for f in found if getattr(f, shape)]
    own = [f for f in suitable if f.category == int(category)]
    return suitable, (own or suitable or [None])[0]


class Families(object):
    """The chosen families, as plan_here asks for them. names: {"pipe" / "duct" / "tray": family name}."""

    def __init__(self, doc, names):
        by_name = dict((f.name, f) for f in families(doc))
        self.by_kind = dict((kind, by_name.get(name)) for kind, name in names.items())

    def round_types(self, kind):
        family = self.by_kind.get(kind)
        if family is None or not family.round:
            return []
        return [(d, s) for d, s in family.diameters if d]

    def rect_symbol(self, kind):
        for key in (kind, u"duct", u"tray"):   # a pipe bigger than the biggest round type: a square opening
            family = self.by_kind.get(key)
            if family is not None and family.rect:
                return family.symbol
        raise ValueError(u"не вибрано прямокутної родини отворів для цієї мережі")


def _clash(row, mep_id):
    host = {"link_id": None, "id": mep_id}
    return {"a": host, "b": {"link_id": row["link_id"], "id": row["structure"]["id"]}, "min": row["p0"], "max": row["p1"]}


def plans(doc, row, chosen):
    """[plan] of a row: one opening, and one more for every piece of the place the first does not cover."""
    result, reason = [], None
    for mep_id in [row["mep_id"]] + row["more_ids"]:
        try:
            plan = fill.plan_here(doc, _clash(row, mep_id), chosen)
        except ValueError as error:
            reason = reason or u"%s" % error
            continue
        if not any(_covers(p, plan) for p in result):
            result.append(plan)
    if not result:
        raise ValueError(reason)
    return result


def _covers(plan, other):
    """True when the opening of plan also holds the network of the other plan on the same face."""
    if plan["normal"].DotProduct(other["normal"]) ** 2 < 0.99:
        return False
    u = plan["ref_dir"]
    v = plan["normal"].CrossProduct(u).Normalize()
    half = [gc.to_ft(float(x)) / 2 for x in plan["size"].replace(u"Ø", u"").split(u"x")]
    half = half if len(half) == 2 else half * 2
    need = [gc.to_ft(float(x)) / 2 for x in other["size"].replace(u"Ø", u"").split(u"x")]
    need = need if len(need) == 2 else need * 2
    away = other["point"] - plan["point"]
    tolerance = gc.to_ft(20)
    return abs(away.DotProduct(u)) + need[0] <= half[0] + tolerance and \
        abs(away.DotProduct(v)) + need[1] <= half[1] + tolerance


def text(plan):
    skew = u", навскіс %.0f°" % plan["angle_deg"] if plan["angle_deg"] > 5 else u""
    return u"%s, глибина %.0f мм%s" % (plan["size"], gc.to_mm(plan["depth"]), skew)


def warning(row):
    """Why this place needs a look before an opening is placed, or None."""
    if row["kind"] != u"through":
        return row["note"] or u"не наскрізь"
    if row.get("other_id"):
        return u"тут уже є отвір [%d] на воркcеті %s" % (row["other_id"], row["other_workset"])
    if row.get("near_id"):
        return u"поруч уже є отвір [%d], за %d мм: можливо, його треба пересунути" % (row["near_id"], row["near_mm"])
    if row["structure"]["category"] in (u"Structural Framing", u"Structural Columns"):
        return u"це балка або колона: отвір треба погодити з конструктором"
    return None


def _set(instance, names, value_ft):
    for name in names:
        if fill._set(instance, name, value_ft):
            return
    raise ValueError(u"у родини «%s» немає параметра %s" % (instance.Symbol.FamilyName, u" / ".join(names)))


def _size(instance, plan, turned):
    if plan["round"]:
        return   # the type has the diameter
    width, height = gc.to_ft(plan["width"]), gc.to_ft(plan["height"])
    if turned:
        width, height = height, width
    _set(instance, PARAMETERS[u"width"], width)
    _set(instance, PARAMETERS[u"height"], height)


def _place(doc, plan, workset_id, level_id, comment):
    symbol = plan["symbol"]
    if not symbol.IsActive:
        symbol.Activate()
    instance = doc.Create.NewFamilyInstance(plan["reference"], plan["point"], plan["ref_dir"], symbol)
    _set(instance, DEPTH[plan["round"]], plan["depth"])
    problem = None
    for turned in ((False,) if plan["round"] else (False, True)):   # a family may have its width along the other axis
        _size(instance, plan, turned)
        doc.Regenerate()
        problem = fill._check_here(doc, instance, plan) or _wrong_size(instance, plan)
        if problem is None:
            break
    if problem is not None:
        raise ValueError(problem)
    level = instance.get_Parameter(DB.BuiltInParameter.INSTANCE_SCHEDULE_ONLY_LEVEL_PARAM)
    if level is None or level.IsReadOnly or not level.Set(level_id):
        raise ValueError(u"не вдалося записати Schedule Level")
    if workset_id is not None:
        instance.get_Parameter(DB.BuiltInParameter.ELEM_PARTITION_PARAM).Set(workset_id.IntegerValue)
    instance.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS).Set(comment)
    op.set_floor_marks(doc, [gc.id_int(instance.Id)])
    return instance


def _wrong_size(instance, plan):
    """The width of the opening must lie along the width of the network."""
    if plan["round"] or plan["width"] == plan["height"]:
        return None
    u = plan["ref_dir"]
    if max(abs(u.X), abs(u.Y), abs(u.Z)) < 0.99:
        return None   # turned in the plan: its box does not show the size
    bb = instance.get_BoundingBox(None)
    along = abs((bb.Max - bb.Min).DotProduct(u))
    if abs(gc.to_mm(along) - plan["width"]) > 20:
        return u"розмір отвору вийшов не такий, як розраховано"
    return None


def place(doc, rows, choices):
    """rows: [(row number, row of the list "missing")]. One undo step.
    Returns ({row number: [opening ids]}, {row number: reason}). An opening that fails its check is not left behind."""
    chosen = Families(doc, choices["families"])
    levels = dict((l.Name, l) for l in DB.FilteredElementCollector(doc).OfClass(DB.Level))
    placed, failed = {}, {}
    transaction = fill._start(doc, u"Поставити отвір: %d" % len(rows))
    try:
        workset_id = op._workset_id(doc, choices["new_workset"]) if doc.IsWorkshared else None
        for number, row in rows:
            step = DB.SubTransaction(doc)
            step.Start()
            try:
                level = levels[row.get("schedule_level", choices["level"])]   # checked in a section box: its own level
                ids = []
                for plan in plans(doc, row, chosen):
                    comment = u"%s %s, %s #%d" % (COMMENT, level.Name, plan["mep"].Category.Name,
                                                  gc.id_int(plan["mep"].Id))
                    ids.append(gc.id_int(_place(doc, plan, workset_id, level.Id, comment).Id))
                step.Commit()
                placed[number] = ids
            except Exception as error:
                step.RollBack()
                failed[number] = u"%s" % error
        if placed:
            if transaction.Commit() != DB.TransactionStatus.Committed:
                raise ValueError(u"Revit не прийняв отвори")
        else:
            transaction.RollBack()
    except Exception:
        if transaction.HasStarted() and not transaction.HasEnded():
            transaction.RollBack()
        raise
    return placed, failed
