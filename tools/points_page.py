# -*- coding: utf-8 -*-
"""Red points of a level as one html page: the plan with the networks, every red point with its description.

Run outside Revit with Python 3:  points_page.py <level>.raw.json
The raw file is written in Revit by coordination/zone/points_read.py. When <level>.space.json lies beside it (space_read.py:
walls, slabs, ceilings, rooms of the links), the rooms, the walls and the entries into the rooms are added.
Beside it appear <level>.points.json (networks, points, joins) and <level>.points.html (the picture)."""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ZONE = os.path.join(HERE, "..", "Coordination.extension", "lib", "coordination", "zone")
GROUPS = [("fire", "Спринклер і пожежна", "#e07b00"), ("gas", "Газ", "#8a5cd6"), ("cold", "Холодна вода", "#1f77d0"),
          ("hot", "Гаряча вода", "#c2408f"), ("drain", "Каналізація і дренаж", "#7a5230"), ("air", "Повітропроводи", "#1a9a7a"),
          ("tray", "Лотки", "#6b7280"), ("other", "Решта", "#a0a0a0")]


def load_space(path, out, source):
    """Rooms, walls and entries, when the space of the level was read."""
    if not os.path.isfile(path):
        return None
    import space_net
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    space = space_net.Space(data)
    with open(source, encoding="utf-8") as f:
        elements = json.load(f)["elements"]
    out["entries"] = space.entries(out["lines"], elements)
    for p in out["points"]:
        p.update(space.where(p["p"]))
    out["rooms"] = [[r.title(), r.corridor, [[[round(v) for v in q] for q in ring] for ring in r.loops]] for r in space.rooms]
    low, high = data["z"]
    walls = []
    for b in data["boxes"]:
        if b["kind"] in ("wall", "column") and b["z"][0] < low + 2500 and b["z"][1] > low + 2700:   # stands through the ceiling space
            u, v = b["u"], (-b["u"][1], b["u"][0])
            ring = [[round(u[0] * s + v[0] * t), round(u[1] * s + v[1] * t)] for s, t in
                    ((b["s"][0], b["t"][0]), (b["s"][1], b["t"][0]), (b["s"][1], b["t"][1]), (b["s"][0], b["t"][1]))]
            hard = b["link"].startswith("S") or "CON" in b["type"].upper() or b["structural"]
            walls.append([ring, hard, b["z"][1] >= high - 700])
    out["walls"] = walls
    return space


def group_of(model, element):
    domain = element["cs"][0].dom
    if domain == "DomainHvac":
        return "air"
    if domain == "DomainCableTrayConduit":
        return "tray"
    if element["sys"] == "Gas":
        return "gas"
    return model.kind.get(element["sys"], "other")


def main(source):
    sys.path.insert(0, ZONE)
    import points_net as net
    base = source[:-len(".raw.json")]
    summary, model, out = net.build(source, base + ".points.json")
    space = load_space(base + ".space.json", out, source)
    if space:
        with open(base + ".points.json", "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False)
        summary["entries"] = len(out["entries"])
    by_net = {}
    for line in out["lines"]:
        by_net.setdefault(line["net"], group_of(model, model.elements[line["id"]]))
    systems = dict((n["net"], " / ".join(n["systems"])) for n in out["nets"])
    size = lambda v: "×".join("%g" % round(x) for x in v)
    lines = [[round(l["a"][0]), round(l["a"][1]), round(l["b"][0]), round(l["b"][1]), max(l["full"][:1] or [50]), by_net[l["net"]], l["net"]]
             for l in out["lines"]]
    low = out["z"][0]
    points = []
    for p in out["points"]:
        group = by_net.get(p["net"]) or group_of(model, model.elements[p["el"]])
        points.append([round(p["p"][0]), round(p["p"][1]), round(p["p"][2] - low), p["kind"], group, p["net"], systems.get(p["net"], ""),
                       size(p["size"]), p["ins"], size(p["full"]), p["what"], p["el"], p.get("joined", True), p.get("room", "")])
    for e in out.get("entries", []):
        points.append([round(e["p"][0]), round(e["p"][1]), round(e["p"][2] - low), "entry", by_net.get(e["net"], "other"), e["net"],
                       systems.get(e["net"], ""), "", 0, size(e["full"]), "з " + e["from"], e["line"], True, e["room"]])
    blue = [[round(b["p"][0]), round(b["p"][1]), round(b["p"][2] - low), by_net.get(b["net"], "other"), b["net"], b["el"], b["local"], b["feeds"],
             [[size(b[s]["size"]), size(b[s]["full"]), b[s]["points"]] for s in ("big", "small")], b["loop"], b["shape_only"]] for b in out["blue"]]
    joins = [[round(j["p"][0]), round(j["p"][1]), j["how"], j["sure"], j["ids"], j["gap"]] for j in out["joins"]]
    with open(os.path.join(HERE, "points_page.html"), encoding="utf-8") as f:
        page = f.read()
    data = json.dumps({"level": out["level"], "groups": GROUPS, "lines": lines, "points": points, "blue": blue, "joins": joins,
                       "rooms": out.get("rooms", []), "walls": out.get("walls", [])}, ensure_ascii=False)
    with open(base + ".points.html", "w", encoding="utf-8") as f:
        f.write(page.replace("/*DATA*/null", data.replace("</", "<\\/")))
    return summary


if __name__ == "__main__":
    print(main(sys.argv[1]))
