# -*- coding: utf-8 -*-
"""Model Inventory (Openings panel): a read-only description of the model for planning the openings.

Writes <repo>/cases/<model>/inventory/<date>.json (commit and push it with GitHub Desktop) with:
  - levels, worksets, links (loaded or not);
  - every family that is or may be an opening / sleeve (opening markers in the name, or any Generic Model
    family), with its types, their length parameters, and per instance: workset, level, host (linked wall /
    slab and its type), size of the box, Comments / Mark, and the MEP elements of the model that pass through it;
  - openings cut in the model and in the links (Opening elements, shafts, opening families inside links);
  - structure of every link by category and type (count per level), marked concrete / block / steel / other;
  - view templates and view filters (to see what the structural template shows).
No model changes are made.
"""
import io
import json
import os
from collections import defaultdict
from datetime import datetime

import System
from pyrevit import DB

from coordination import config
from coordination.clash import core as gc

REPO_DIR = os.path.dirname(config.EXTENSION_DIR)
CASES_DIR = os.path.join(REPO_DIR, "cases")

MEP_CATEGORIES = (
    DB.BuiltInCategory.OST_PipeCurves, DB.BuiltInCategory.OST_PipeFitting, DB.BuiltInCategory.OST_PipeAccessory,
    DB.BuiltInCategory.OST_DuctCurves, DB.BuiltInCategory.OST_DuctFitting, DB.BuiltInCategory.OST_DuctAccessory,
    DB.BuiltInCategory.OST_CableTray, DB.BuiltInCategory.OST_CableTrayFitting,
    DB.BuiltInCategory.OST_Conduit, DB.BuiltInCategory.OST_ConduitFitting,
    DB.BuiltInCategory.OST_FlexPipeCurves, DB.BuiltInCategory.OST_FlexDuctCurves,
    DB.BuiltInCategory.OST_Sprinklers,
)
STRUCTURE_CATEGORIES = (
    DB.BuiltInCategory.OST_Walls, DB.BuiltInCategory.OST_Floors, DB.BuiltInCategory.OST_StructuralFraming,
    DB.BuiltInCategory.OST_StructuralColumns, DB.BuiltInCategory.OST_Columns,
    DB.BuiltInCategory.OST_StructuralFoundation, DB.BuiltInCategory.OST_Roofs,
)
# Category names whose families are possible opening / sleeve families even without a marker in the name.
CANDIDATE_CATEGORIES = (u"Generic Models", u"Pipe Accessories", u"Duct Accessories", u"Specialty Equipment",
                        u"Structural Connections", u"Mechanical Equipment")
EXTRA_MARKERS = (u"OPENING", u"SLEEVE", u"VOID", u"HOLE", u"PENETRATION", u"פתח", u"שרוול", u"חור", u"-OP",
                 u"ОТВІР", u"ОТВЕРСТ", u"ГІЛЬЗ")
SAMPLE_INSTANCES = 15       # instances listed in full per family type (all are counted)
PASS_LIMIT = 6              # MEP elements listed per instance


# ---------------------------------------------------------------- small helpers

def _mm(value):
    return round(gc.to_mm(value), 1)


def _name(element):
    try:
        return element.Name
    except Exception:
        return u""


def _type_name(doc, element):
    element_type = doc.GetElement(element.GetTypeId())
    if element_type is None:
        return u""
    param = element_type.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM)
    return (param.AsString() if param is not None else _name(element_type)) or u""


def _family_name(doc, element):
    if isinstance(element, DB.FamilyInstance):
        return element.Symbol.FamilyName
    element_type = doc.GetElement(element.GetTypeId())
    if element_type is not None:
        param = element_type.get_Parameter(DB.BuiltInParameter.SYMBOL_FAMILY_NAME_PARAM)
        if param is not None and param.AsString():
            return param.AsString()
    return u""


def _workset(doc, element):
    if not doc.IsWorkshared:
        return u""
    try:
        return doc.GetWorksetTable().GetWorkset(element.WorksetId).Name
    except Exception:
        return u""


def _string_param(element, bip):
    param = element.get_Parameter(bip)
    if param is None or not param.HasValue:
        return u""
    return param.AsString() or param.AsValueString() or u""


def _length_params(element):
    """{name: mm} of the length parameters of an element or type."""
    values = {}
    for param in element.Parameters:
        try:
            if param.StorageType != DB.StorageType.Double or not param.HasValue:
                continue
            if param.Definition.GetDataType() != DB.SpecTypeId.Length:
                continue
            values[param.Definition.Name] = _mm(param.AsDouble())
        except Exception:
            continue
    return values


def _other_params(element):
    """{name: text} of the text / integer / yes-no parameters (no built-in noise), for type identification."""
    values = {}
    for param in element.Parameters:
        try:
            if not param.HasValue or param.StorageType not in (DB.StorageType.String, DB.StorageType.Integer):
                continue
            if param.Definition.BuiltInParameter != DB.BuiltInParameter.INVALID:
                continue
            text = param.AsString() if param.StorageType == DB.StorageType.String else param.AsValueString()
            if text:
                values[param.Definition.Name] = text
        except Exception:
            continue
    return values


def _bbox(element, transform=None):
    bb = element.get_BoundingBox(None)
    if bb is None:
        return None
    if transform is None:
        return gc.Box(bb.Min, bb.Max)
    corners = [transform.OfPoint(DB.XYZ(x, y, z)) for x in (bb.Min.X, bb.Max.X)
               for y in (bb.Min.Y, bb.Max.Y) for z in (bb.Min.Z, bb.Max.Z)]
    return gc.Box.of_points(corners)


class Levels(object):
    """Levels of the host model, to name the level of any height."""

    def __init__(self, doc):
        # ProjectElevation = internal coordinates, the same as element boxes (Elevation may count from the survey point)
        self.items = sorted(((lv.ProjectElevation, lv.Name) for lv in DB.FilteredElementCollector(doc).OfClass(DB.Level)),
                            key=lambda x: x[0])

    def at(self, z):
        """Name of the highest level at or below z (+300 mm tolerance), else the lowest."""
        name = self.items[0][1] if self.items else u""
        for elevation, level_name in self.items:
            if elevation <= z + gc.to_ft(300):
                name = level_name
        return name

    def as_json(self):
        return [{"name": n, "elevation_mm": _mm(e)} for e, n in self.items]


def classify_structure(category, type_name, cfg):
    """concrete / block / steel / other, by the type name (team keywords in settings 'sections.concrete')."""
    text = (type_name or u"").lower()
    concrete = cfg.get("concrete", {})
    if any(k in text for k in concrete.get("wall_exclude_keywords", [u"(bb", u"block", u"בלוק"])):
        return u"block"
    if any(k in text for k in concrete.get("steel_keywords", [])):
        return u"steel"
    if any(k in text for k in concrete.get("wall_keywords", [u"(cn", u"concrete", u"בטון"])) or u"str-" in text:
        return u"concrete"
    if category in (u"Structural Framing", u"Structural Columns", u"Structural Foundations"):
        return u"concrete?"      # structural families are concrete here unless named as steel
    return u"other"


# ---------------------------------------------------------------- sections of the inventory

def links_info(doc):
    result = []
    for link in DB.FilteredElementCollector(doc).OfClass(DB.RevitLinkInstance):
        link_doc = link.GetLinkDocument()
        transform = link.GetTotalTransform()
        result.append({
            "instance": link.Name, "id": gc.id_int(link.Id), "workset": _workset(doc, link),
            "loaded": link_doc is not None, "title": link_doc.Title if link_doc is not None else None,
            "origin_mm": [_mm(transform.Origin.X), _mm(transform.Origin.Y), _mm(transform.Origin.Z)],
        })
    return result


def _host_info(doc, instance):
    """Where an opening instance is hosted: linked element (link, category, type, id), host element, or none."""
    info = {"kind": u"none"}
    try:
        host = instance.Host
    except Exception:
        host = None
    if host is None:
        level = doc.GetElement(instance.LevelId) if instance.LevelId != DB.ElementId.InvalidElementId else None
        if level is not None:
            info = {"kind": u"level", "name": level.Name}
        return info
    if isinstance(host, DB.RevitLinkInstance):
        info = {"kind": u"link", "link": host.Name}
        try:
            reference = instance.HostFace
            link_doc = host.GetLinkDocument()
            if reference is not None and link_doc is not None:
                linked = link_doc.GetElement(reference.LinkedElementId)
                if linked is not None:
                    info.update({"category": linked.Category.Name if linked.Category else u"",
                                 "type": _type_name(link_doc, linked), "id": gc.id_int(linked.Id)})
        except Exception:
            pass
        return info
    if isinstance(host, DB.Level):
        return {"kind": u"level", "name": host.Name}
    return {"kind": u"element", "category": host.Category.Name if host.Category else u"",
            "type": _type_name(doc, host), "id": gc.id_int(host.Id)}


def _mep_size(element):
    for bip in (DB.BuiltInParameter.RBS_CALCULATED_SIZE, DB.BuiltInParameter.RBS_PIPE_OUTER_DIAMETER):
        param = element.get_Parameter(bip)
        if param is not None and param.HasValue:
            return param.AsString() or param.AsValueString() or u""
    return u""


def _mep_system(element):
    for bip in (DB.BuiltInParameter.RBS_PIPING_SYSTEM_TYPE_PARAM, DB.BuiltInParameter.RBS_DUCT_SYSTEM_TYPE_PARAM):
        param = element.get_Parameter(bip)
        if param is not None and param.HasValue:
            return param.AsValueString() or u""
    param = element.LookupParameter(u"Service Type")
    if param is not None and param.HasValue:
        return param.AsString() or u""
    return u""


def _passing_mep(doc, instance, mep_filter):
    """MEP elements of the host model whose box overlaps the opening's box: [(category, system, size, id)]."""
    bb = instance.get_BoundingBox(None)
    if bb is None:
        return []
    outline = DB.Outline(bb.Min, bb.Max)
    collector = (DB.FilteredElementCollector(doc).WhereElementIsNotElementType()
                 .WherePasses(mep_filter).WherePasses(DB.BoundingBoxIntersectsFilter(outline)))
    result = []
    for element in collector:
        if element.Id == instance.Id:
            continue
        result.append((element.Category.Name, _mep_system(element), _mep_size(element), gc.id_int(element.Id)))
    return result


def _looks_like_opening(text):
    upper = text.upper()
    return any(m.upper() in upper for m in EXTRA_MARKERS + gc.OPENING_MARKERS)


def opening_families(doc, levels, progress=None):
    """Families that are or may be openings: {family: {...types: {...instances}}}."""
    mep_filter = DB.ElementMulticategoryFilter(_category_list(MEP_CATEGORIES))
    families = {}

    # every loaded family of the candidate categories, or with an opening marker in any category
    for symbol in DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol):
        category = symbol.Category.Name if symbol.Category else u""
        family_name = symbol.FamilyName
        name_param = symbol.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM)
        type_name = (name_param.AsString() if name_param is not None else u"") or _name(symbol)
        marked = _looks_like_opening(u"%s %s" % (family_name, type_name))
        if category not in CANDIDATE_CATEGORIES and not marked:
            continue
        family = families.setdefault(family_name, {
            "category": category, "marked_as_opening": False, "recognised_by_clash_check": False,
            "placement": u"", "types": {}, "instances": 0})
        family["marked_as_opening"] = family["marked_as_opening"] or marked
        family["recognised_by_clash_check"] = family["recognised_by_clash_check"] or any(
            m in u"%s %s" % (family_name.upper(), type_name.upper()) for m in gc.OPENING_MARKERS)
        try:
            family["placement"] = u"%s" % symbol.Family.FamilyPlacementType
        except Exception:
            pass
        family["types"][type_name] = {"type_id": gc.id_int(symbol.Id), "length_parameters": _length_params(symbol),
                                      "parameters": _other_params(symbol), "count": 0, "worksets": {}, "levels": {},
                                      "hosts": {}, "passing": {}, "passing_sizes": {}, "empty": 0, "samples": []}

    instances = [i for i in DB.FilteredElementCollector(doc).OfClass(DB.FamilyInstance)
                 if i.Symbol.FamilyName in families]
    for index, instance in enumerate(instances):
        if progress is not None:
            progress(index, len(instances))
        family = families[instance.Symbol.FamilyName]
        type_name = _type_name(doc, instance)
        entry = family["types"].get(type_name)
        if entry is None:
            continue
        family["instances"] += 1
        entry["count"] += 1
        workset = _workset(doc, instance)
        entry["worksets"][workset] = entry["worksets"].get(workset, 0) + 1
        box = _bbox(instance)
        level = levels.at(box.lo.Z) if box is not None else u""
        entry["levels"][level] = entry["levels"].get(level, 0) + 1
        host = _host_info(doc, instance)
        host_key = u"%s: %s %s" % (host.get("kind"), host.get("category", host.get("name", u"")), host.get("type", u""))
        entry["hosts"][host_key.strip()] = entry["hosts"].get(host_key.strip(), 0) + 1
        passing = _passing_mep(doc, instance, mep_filter)
        if not passing:
            entry["empty"] += 1
        for category, system, size, _ in passing:
            key = u"%s | %s" % (category, system)
            entry["passing"][key] = entry["passing"].get(key, 0) + 1
            size_key = u"%s %s" % (category, size)
            entry["passing_sizes"][size_key] = entry["passing_sizes"].get(size_key, 0) + 1
        if len(entry["samples"]) < SAMPLE_INSTANCES:
            entry["samples"].append({
                "id": gc.id_int(instance.Id), "workset": workset, "level": level, "host": host,
                "box_mm": [_mm(box.hi.X - box.lo.X), _mm(box.hi.Y - box.lo.Y), _mm(box.hi.Z - box.lo.Z)]
                if box is not None else None,
                "z_bottom_mm": _mm(box.lo.Z) if box is not None else None,
                "length_parameters": _length_params(instance),
                "comments": _string_param(instance, DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS),
                "mark": _string_param(instance, DB.BuiltInParameter.ALL_MODEL_MARK),
                "passing": [list(p) for p in passing[:PASS_LIMIT]], "passing_count": len(passing),
            })
    return families


def _category_list(bics):
    from System.Collections.Generic import List
    return List[DB.BuiltInCategory](list(bics))


def cut_openings(doc, levels, transform=None):
    """Opening elements (wall / floor openings, shafts) of a document: counts by kind and level."""
    result = defaultdict(int)
    for opening in DB.FilteredElementCollector(doc).OfClass(DB.Opening):
        box = _bbox(opening, transform)
        category = opening.Category.Name if opening.Category else u"Opening"
        host = opening.Host
        host_text = u"%s %s" % (host.Category.Name if host is not None and host.Category else u"",
                                _type_name(doc, host) if host is not None else u"")
        key = u"%s | %s | %s" % (category, host_text.strip(), levels.at(box.lo.Z) if box is not None else u"")
        result[key] += 1
    return dict(result)


def link_structure(link, levels, cfg):
    """Structure of a loaded link by category / type / level, with the concrete classification, and the
    opening families and Opening elements inside it."""
    link_doc = link.GetLinkDocument()
    transform = link.GetTotalTransform()
    categories = DB.ElementMulticategoryFilter(_category_list(STRUCTURE_CATEGORIES))
    by_type = {}
    for element in (DB.FilteredElementCollector(link_doc).WhereElementIsNotElementType().WherePasses(categories)):
        if element.Category is None or not gc.is_real(element):
            continue
        category = element.Category.Name
        type_name = _type_name(link_doc, element)
        key = u"%s | %s" % (category, type_name)
        entry = by_type.setdefault(key, {"category": category, "type": type_name, "family": _family_name(link_doc, element),
                                         "class": classify_structure(category, type_name, cfg.get("sections", {})),
                                         "ignored_by_clash_check": gc.is_ignored(element),
                                         "thickness_mm": None, "count": 0, "levels": {}, "worksets": {}})
        entry["count"] += 1
        if entry["thickness_mm"] is None:
            if isinstance(element, DB.Wall):
                entry["thickness_mm"] = _mm(element.Width)
            else:
                for bip in (DB.BuiltInParameter.FLOOR_ATTR_THICKNESS_PARAM, DB.BuiltInParameter.STRUCTURAL_FOUNDATION_THICKNESS):
                    param = element.get_Parameter(bip)
                    if param is not None and param.HasValue and param.AsDouble() > 0:
                        entry["thickness_mm"] = _mm(param.AsDouble())
                        break
        box = _bbox(element, transform)
        level = levels.at(box.lo.Z) if box is not None else u""
        entry["levels"][level] = entry["levels"].get(level, 0) + 1
        workset = _workset(link_doc, element)
        entry["worksets"][workset] = entry["worksets"].get(workset, 0) + 1
        # materials of the first element (structural material / layers) help to tell concrete from block
        if "materials" not in entry:
            try:
                entry["materials"] = sorted(set(link_doc.GetElement(m).Name for m in element.GetMaterialIds(False)))[:6]
            except Exception:
                entry["materials"] = []

    families = defaultdict(int)
    for instance in DB.FilteredElementCollector(link_doc).OfClass(DB.FamilyInstance):
        text = u"%s %s" % (instance.Symbol.FamilyName, _type_name(link_doc, instance))
        if _looks_like_opening(text):
            box = _bbox(instance, transform)
            key = u"%s | %s | %s" % (instance.Category.Name if instance.Category else u"", text,
                                     levels.at(box.lo.Z) if box is not None else u"")
            families[key] += 1
    return {"structure": sorted(by_type.values(), key=lambda e: (e["category"], -e["count"])),
            "opening_families": dict(families), "cut_openings": cut_openings(link_doc, levels, transform)}


def mep_by_level(doc, levels):
    """Count of MEP elements by level, category and workset (where the networks are)."""
    result = {}
    collector = (DB.FilteredElementCollector(doc).WhereElementIsNotElementType()
                 .WherePasses(DB.ElementMulticategoryFilter(_category_list(MEP_CATEGORIES))))
    for element in collector:
        box = _bbox(element)
        if box is None:
            continue
        level = levels.at(box.lo.Z)
        key = u"%s | %s" % (element.Category.Name, _workset(doc, element))
        result.setdefault(level, {})
        result[level][key] = result[level].get(key, 0) + 1
    return result


def _parameter_name(doc, parameter_id):
    value = gc.id_int(parameter_id)
    if value < 0:
        try:
            return DB.LabelUtils.GetLabelFor(System.Enum.ToObject(DB.BuiltInParameter, value))
        except Exception:
            return u"%d" % value
    element = doc.GetElement(parameter_id)
    return element.Name if element is not None else u"%d" % value


def _rule_text(doc, rule):
    try:
        inner, prefix = rule, u""
        if isinstance(rule, DB.FilterInverseRule):
            inner, prefix = rule.GetInnerRule(), u"NOT "
        evaluator = u""
        try:
            evaluator = inner.GetEvaluator().GetType().Name.replace(u"Filter", u"")
        except Exception:
            pass
        value = u""
        for attr in ("RuleString", "RuleValue"):
            if hasattr(inner, attr):
                value = u"%s" % getattr(inner, attr)
                break
        return u"%s%s %s %s" % (prefix, _parameter_name(doc, inner.GetRuleParameter()), evaluator, value)
    except Exception as error:
        return u"? %s" % error


def _filter_rules(doc, element_filter):
    texts = []
    if isinstance(element_filter, DB.ElementLogicalFilter):
        texts.append(u"[%s]" % element_filter.GetType().Name)
        for inner in element_filter.GetFilters():
            texts.extend(_filter_rules(doc, inner))
    elif isinstance(element_filter, DB.ElementParameterFilter):
        for rule in element_filter.GetRules():
            texts.append(_rule_text(doc, rule))
    return texts


def view_filters(doc):
    result = []
    for parameter_filter in DB.FilteredElementCollector(doc).OfClass(DB.ParameterFilterElement):
        try:
            categories = [DB.Category.GetCategory(doc, c).Name for c in parameter_filter.GetCategories()
                          if DB.Category.GetCategory(doc, c) is not None]
        except Exception:
            categories = []
        try:
            rules = _filter_rules(doc, parameter_filter.GetElementFilter())
        except Exception:
            rules = []
        result.append({"name": parameter_filter.Name, "categories": categories, "rules": rules})
    return result


def view_templates(doc):
    result = []
    for view in DB.FilteredElementCollector(doc).OfClass(DB.View):
        if not view.IsTemplate:
            continue
        filters = []
        try:
            for filter_id in view.GetFilters():
                element = doc.GetElement(filter_id)
                filters.append({"name": element.Name, "visible": view.GetFilterVisibility(filter_id)})
        except Exception:
            pass
        result.append({"name": view.Name, "type": u"%s" % view.ViewType, "filters": filters})
    return result


def build(doc, progress=None):
    cfg = config.load()
    levels = Levels(doc)
    worksets = []
    if doc.IsWorkshared:
        worksets = sorted(w.Name for w in DB.FilteredWorksetCollector(doc).OfKind(DB.WorksetKind.UserWorkset))
    data = {
        "model": doc.Title, "created": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "revit": doc.Application.VersionNumber,
        "levels": levels.as_json(), "worksets": worksets, "links": links_info(doc),
        "opening_markers_of_clash_check": list(gc.OPENING_MARKERS),
        "settings_openings": cfg.get("openings", {}),
        "opening_families": opening_families(doc, levels, progress),
        "cut_openings_in_model": cut_openings(doc, levels),
        "mep_by_level": mep_by_level(doc, levels),
        "view_templates": view_templates(doc), "view_filters": view_filters(doc),
        "link_structure": {},
    }
    for link in DB.FilteredElementCollector(doc).OfClass(DB.RevitLinkInstance):
        if link.GetLinkDocument() is None:
            continue
        try:
            data["link_structure"][link.Name] = link_structure(link, levels, cfg)
        except Exception as error:
            data["link_structure"][link.Name] = {"error": u"%s" % error}
    return data


def save(doc, data):
    folder = os.path.join(CASES_DIR, gc_safe(doc.Title), "inventory")
    if not os.path.isdir(folder):
        os.makedirs(folder)
    path = os.path.join(folder, datetime.now().strftime("%Y-%m-%d %H-%M") + ".json")
    with io.open(path, "w", encoding="utf-8") as f:
        f.write(u"%s" % json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True))
    return path


def gc_safe(text):
    import re
    text = re.sub(u"[\\\\/:*?\"<>|]+", u"_", text or u"model")
    return text.strip(u" ._") or u"model"
