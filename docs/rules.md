# Coordination rules — learned from cases

> Draft. Each rule: what we saw, in which cases, and whether the team confirmed it.
> Status: **observed** (seen in data) → **confirmed** (team agreed) → **in tool**.

Sources so far (model GRHL-DC-Kelvin-New):
- single cases `cases/.../2026-11-16 17-03/CLASH-001…004`
- zone session `cases/.../sessions/2026-11-17 16-08` — grids 1–8 × A–L, level 01, −5000…0 mm;
  clashes **120 → 43** in ~1 day, 15 nodes, no node notes.

## R1. Gravity pipes move in plan, not in height — observed
Sewage (`ביוב`), AC condensate (`ניקוז מזגן`), balcony drain (`ניקוז מרפסת`) were shifted
**horizontally** (dx 200 mm in CLASH-002, dy 10 mm, 170 mm) with slope kept (~1%).
Elbows 45° were sometimes replaced by 90° in the shifted part.

## R2. Sprinklers: drop or shift the head with its branch — observed
- Head lowered **300 mm**, the 32 mm drop pipe extended by 300 mm (nodes 1, 2).
- Head shifted sideways **120 mm / 580 mm** with its branch (nodes 8, 15).
- Question: why exactly 300 mm down? (ceiling? deflector distance?)

## R3. Small local moves, round numbers — observed
Most moves are ≤ 200 mm and multiples of 10 mm: dz −80, dx +40, dy −80, dx +180,
dy −200 & dz −100, dz −30, dz −100, dx −200, dx +100 (most frequent first, zone session).
Matches the vision rule "local moves only".

## R4. Re-connect branches instead of bending around — observed
Several fixes deleted a branch tee/elbows and re-created the connection elsewhere with a
**45° tee + 45° elbow** (nodes 3, 5, 9: 160/50, 110/110, 90/50 drainage).
Question: why — shorter path, avoid an obstacle, keep the slope?

## R5. Escalate when the space itself is too small — observed
- CLASH-001: 500ø generator exhaust pipe does not fit inside the shaft designed by the architect.
- CLASH-003: a duct takes the whole space, other networks cannot pass.
→ Not a routing problem: goes to the list for contractors / architect.

## Sessions 2026-11-20 (zone grids 12–8 × A–L, levels B1 / 01)
- `10-28` (B1): 1 note, session not finished.
- `10-40` (01): clashes 198 → 191, 1 node, 2 notes.
- `11-58` (01): clashes **131 → 100**, 8 nodes, 11 notes (Zone Note).

## R6. Cable trays go tight side by side — observed + team note
"Trays are usually tight one next to another, without gaps" (10-28 #1). A tray shifted a few mm into a wall
was moved back tight to the wall and to the neighbouring tray.
→ Parallel trays touching side by side are **not** a clash; a tray overlapping another is.

## R7. Crossing cable trays → different elevations — observed + team note
Trays lying on each other / crossing at one level: split them to **different elevations at the crossing**
(11-58 #1, #4, #10; one tray moved dz +100 / −100 mm, nodes 6, 8).

## R8. Sprinkler branch moves as a whole — observed + team note
"Moved the whole sprinkler branch up, between the points where it changes height on both sides, because there
was room" (10-40 #2): 78 elements (pipes 32/50, fittings, 15 heads) all **dz +80 mm**.
Sideways: branch with heads dy −100, +100 mm, dx +290 mm (11-58 nodes 1, 2, 6).
→ The unit to move is the **branch between its height-change points**, heads included.

## R9. Pipes into a wall without an opening → missing opening — team note
Sewage 160 through concrete wall `INT-35 (Cn35)`: "missing opening in the wall" (11-58 #2);
tray through `INT-25 (Cn25)`: tray split by height + "opening needed in the wall" (#5).
→ MEP × concrete wall is usually not rerouted: it goes to the **openings list** for the architect/structure.

## R10. Not a clash: pipes that run inside walls — team note
- Roof drain 160 × linked drain fixture `Koltan 6"`: "these pipes must run in the wall" (10-40 #1).
- Roof drain 160 × floor `Str-25 (Cn)` of GRHL-A-T2: "not a clash, must be inside the walls" (11-58 #9).
→ Candidates to filter out automatically (to define: how to recognise "inside the wall").

## R13. No opening where the network runs inside one structure and only cuts another — confirmed 2026-12-16 (user), not in tool yet
Continues R10. The crossing exists only because of how the structure is modelled:
- the pipe runs **in a wall**, passes the slab, and goes on in the wall above / below (wall over and under the slab at
  that place): no opening in the slab. Example: BC-GCN-MAIN, B01, pipe 8396640 through slab 5279221 of S-GCN-MAIN;
- the mirror case: the pipe runs **in a slab**, cuts a wall, and goes on in the slab on the other side: no opening in the wall.

To add to the openings analysis (shared logic, `clash/core.py`, so Clash in Zone and Check Openings both get it). Until
then the user marks such places with «Отвір не потрібен» in Check Openings.

## R14. An opening a network passes is not a wrong one — confirmed 2026-12-16 (user), in tool
When a network has no opening and another opening stands close by, that opening is named as «probably shifted» only if
**no** network passes it. If one does, the opening serves that network. In Check Openings (`_near_openings`).

## R15. «סימון פתח ברצפה» only in slab openings — confirmed 2026-12-16 (user), in tool
The mark is on in an opening of a slab and off in a lying one (wall, beam, column). Every button that places openings
sets it (`openings.set_floor_marks`); Check Openings lists and corrects the wrong ones. Parameter names: setting
`openings.floor_mark_parameters`.

## Zone rules (corridor), 2026-12-18 — checked by *Check Zone Rules*
Given by the user in the thread of 2026-12-18 (in the Nesher L09 corridor report `cases/nesher-L09-corridor-check.md`
they are R1–R4). Numbered Z1–Z6 here so they do not mix with R1–R15 above. All numbers are in the settings
`zone_rules`; the values are still to be confirmed by the team.

### Z1. Longitudinal services ≥ 200 mm above the suspended ceiling — confirmed 2026-12-18 (user), in tool (check only)
Bottom of a corridor main at least **200 mm** (allowed **150**) above the top of the ceiling under it (access to the
ceiling, lights, diffusers). At the edge, by a corridor wall (within 300 mm), **50 mm** may be taken in extreme
cases (user, 2026-12-18). The tool lists 50–200 mm there as "below the rule" and less than 50 as "below the minimum"
(`side_tolerance_mm`, `side_gap_min_mm`).
The ceiling is the **highest top** of the ceilings of the link under the service; which ceiling type it is does not
matter (user, 2026-12-18).

### Z2. 200 mm access around the free corner of the outer tray — confirmed 2026-12-18 (user), in tool (check only)
No pipe or duct **running parallel to the tray** within **200 mm** of the free bottom corner of the outermost tray of a
bank that is not fixed to a wall (to lay cables in). Trays closer than 100 mm side by side are one bank.
A crossing pipe / duct and fittings that enter the zone at one spot are **no violation** (user, 2026-12-18). The tool
counts only parallel pieces at least 500 mm long along the tray (`tray_parallel_min_length_mm`).

### Z3. Close parallel pipes at one level — confirmed 2026-12-18 (user), in tool (check only)
Two parallel pipes close to each other (axes closer than **300 mm** in plan) are laid at **exactly one level of the
bottom of the pipe** (user, 2026-12-18: «виключно одна висота по низу труби»). The tool compares the bottoms in whole
mm, tolerance 0. Sloped pipes are left out.

### Z4. Services above trays — confirmed 2026-12-18 (user), in tool (check only)
Over a tray: a **parallel** service at least **200 mm** (allowed **150**) above it. A crossing service or a fitting may
pass closer at one spot (user, 2026-12-18); the earlier "crossing ≥ 100 mm" is off in the tool
(`above_tray_check_crossing` false).

### Z5. Free space under trays for hangers — confirmed 2026-12-18 (user), in tool (check only)
At least **200 mm** free under a tray, measured both to the **top of the ceiling** under it and to the **other services
running parallel** under the tray (user, 2026-12-18). Crossing services have nothing to do with this rule.

### Z6. Unification — confirmed 2026-12-18 (user), in tool (check only); the comparison below confirmed by the user
"What is done several times must be the same next time; three similar places built a bit differently must be unified."
**The same place** (user, 2026-12-18): branches going to the same devices by about the same path. The general shape
matters most: the number of pipes / ducts, fittings, accessories and other elements and their sizes; a difference of
heights (50 mm) is secondary.
**Grouping** (user, 2026-12-19; in tool): a group = the same system, real diameter, kind of room and **shape of the path**.
- Equal shapes are one group on any side of the corridor; quite different shapes are different groups, also in one network.
- The shape: where it ends (devices, open ends), the numbers of turns, rises, tees and accessories. How a branch leaves
  the main (straight up or at 45°) is no difference.
- Pipes from mains of different diameters (gas 25 and 40) are different networks, so different groups.
- All bathrooms (names with «רחצה») are one kind of room (`room_kinds`).
- Supply air is compared over the whole path, through the fan coil and flexible ducts to the grilles.
- A branch that differs a little stays in the group as a deviation (≠), its row says in what: no damper, a valve of
  another size, one more piece because it starts from a main of another size. Dampers and valves should be the same.
- The last branches of a main are marked «кінець головної»; the supply from the shaft stays in the list.
- The list is as in Clash in Zone: the group, under it every branch. A group with deviations is soft, else info.
**A branch:** a branch starts at a take-off of a main and ends where it does its work (a sprinkler in the room, the
taps and devices, the air terminals) or where the model ends (sprinklers and gas are cut at the room entry on purpose:
their continuation is on DC worksets — such a branch is complete). Where it parts after a fork and the parts **end in
different rooms**, each room is its own branch (the trunk before the fork belongs to both); passing over a room does not
split it. Inside one room it stays whole, through the devices (cold water into a heater and hot water out of it stay one
branch, as in Phoenix — user, 2026-12-18).
**The main goes on past the place:** the same system on its line (also smaller, down to 0.6 of its size) or turning
through an elbow at its size stays the main, also outside the corridor and the section box: a branch never takes a
piece of it (branch #22 of 2026-12-18 held a piece of the sprinkler main and four branches). Touching free ends
(≤ 20 mm) count as joined also with elements outside the box. The results of a wide and a narrow box around the same
corridor are the same for the branches both hold.
**Phoenix** (2026-12-18): the user's reference version, git tag `phoenix` (56be7b5); compare branch / Z6 changes
with it.

### Task of 2026-12-16 for floor 8 (document of the team, received 2026-12-20)
Standing rules for L08; L09 is corrected to them later. They are Z1-Z4 above, with these details:
- Z1: 200 mm over the ceiling for everything that runs along the corridor; at the side of the corridor slightly lower,
  as long as the tiles in the middle can be taken out. **Gas is better on one side of the corridor**, and must not block
  the way of other services into a room.
- Z2: 200 mm around the corner of the outer tray that is not fixed to a wall. Z3: close pairs of pipes at one level.
- Z4: parallel over trays 200 mm, at least 150 when there is no other way; **a crossing over trays down to 100 mm, preferably
  not less**. Decided 2026-12-20: 100 mm, see "Points and routes" below.
- Rooms are not coordinated for now (user, 2026-12-20): everything on L08 except the rooms.

### Decisions of 2026-12-18 (user)
- **Unification is more important than the smallest number of changes.**
- A pipe that is moved takes its opening with it (the opening is moved too).
- Zoning is the base: the tool must know the corridor (where all the networks run), the rooms off the corridor (where
  the networks enter from the corridor) and the other rooms / zones.
- A branch is joined to the corridor solution at its anchor: the first element at least 500 mm past the corridor wall.
- A branch is followed only to the end of the floor. A change of size on a main is not a branch: the main goes on.
  Elements that touch but are not connected in the model count as connected (the model is not always joined well).
- **Later (user, 2026-12-18, not now):** not connected networks must be fixable: a tool that connects them in the model.
  It must also recognise two networks that should be one even when the gap between them is bigger than a touch
  (a pipe / duct that stops short of its continuation), and offer to connect them.
- A new network may later appear in a place: the solution should leave room for it (how much — to decide).

### Layout of a corridor — decisions of 2026-12-19 (user), in tool (*Corridor Data* and its check, the model is not changed)
- **Open ends:** whatever lies close and is not connected must be connected (user, 2026-12-19; in tool: *Join Open Ends*).
  The cuts at worksets with the DC suffix are made on purpose: never join them (user, 2026-12-19).
- **Height at a DC cut:** the height of gas and of sprinkler at the cut beside a DC workset may be changed (user, 2026-12-20).
  Other networks: ask. For now the pipe on the DC side stays as it is, the two ends may stand at different heights
  (user, 2026-12-20: "for now so", understood as this option; to confirm).
- **Water into a room** (user, 2026-12-20; not in tool yet): its height at the room wall may be changed too. In the room it is joined to
  a device (tap, toilet, shower, heater), so for now the connection stays and the change of height is made in the room itself.
  Every such place goes to the list "Solve in the rooms" in `progress.md` and is solved when the rooms are coordinated.
- **Is a point fixed?** Such questions will come up often: ask the user, do not decide by yourself (user, 2026-12-20).
- **Who does what:** the Revit script collects and structures the data, Claude analyses them and finds the variants, the script
  checks them, the user chooses. Remodelling by the script comes later. Saving tokens: later, together.
- Goal: the tool remodels by itself later, maybe with a choice of variants. Now: a proposal that is easy to test. **Simplicity first.**
- **Straight mains** (user, 2026-12-19; *Apply Layout* builds them from a proposal, finding them is still by hand): as simple as possible. First try to keep a main on one straight line, and
  even at one height, also through the corridor's end wall. Do not bring it back to its old place inside the corridor.
- **The smaller pipe gives way** (user, 2026-12-19; not in tool yet): the smaller pipe is always the first one to change. When two pipes
  at one height cross, the smaller one gets the bypass, the bigger one stays straight.
- **Fewest crossings** (user, 2026-12-19; not in tool yet): among the possible ways take the one with the fewest crossings. Example L09:
  where two mains turn the same way, the one on the inner side turns first, then they do not cross.
- **How the user built the end of L09 by hand** (2026-12-19, observed, reasons to be confirmed): straight in plan; each big pipe changes its height
  once, still in the corridor before the wall, to the height of its riser or above the crossing pipes; behind the wall everything is flat.
  The big pipes (water 75, sprinkler 76) go up together and the two gas pipes stay at one height to their drops; the valve set at the
  sprinkler riser is not touched; a 25 branch goes over the water.
- **Unification comes first** (user, 2026-12-19: «головне уніфікація»; in tool for crossing ducts: the check of a proposal): typical places are changed all in the same way or not
  at all. Never change 2 of 5 typical branches, even when only those 2 are in the way. (L09: 2 of 5 Fresh Air dips were made 25x10: a mistake.)
- **The picture as a whole** (user, 2026-12-19): a whole pipe, also the bigger one, may go up when that avoids the clash, above all when it
  changes its height near by anyway. Pipes raised together get one height, 200 mm of distance is the aim. So "the smaller pipe gives way" is
  a preference, not a law. Where the height changes does not matter as long as nothing clashes.
- **Angles** (user, 2026-12-19): as the case needs. When two pipes can not be joined at 90° (the sprinkler family has no room for a small
  step), try a sloped piece.
- Valves at risers may be moved a little. Inside the given zone everything may be changed, ask when in doubt (user, 2026-12-19).
- Order of the systems: none is fixed, everything may give way; what counts is the simplest, most effective result that is easy to hang
  (user, 2026-12-19). There are no future networks to leave room for. The second water main of L09 stays at 63 mm.
- Open joints and wrong worksets should be put right too; tags and dimensions come later (user, 2026-12-19).
- **Network as points and lines** (user, 2026-12-19; not in tool yet): a point stands where something changes (size, direction, fork), lines
  join the points. **Red points** must be served whatever the way between them: where a network comes in and goes out, every sprinkler head,
  devices and risers of cold water. A sprinkler line may also just end. Red points of ducts and trays: see "Points and routes" below. Between red points any variant
  is allowed.
- **From room to room** (user, 2026-12-19; not in tool yet): a network is cut in thought at the border of two rooms and coordinated room by
  room. The cut is remembered, in the next room both sides are joined again; always look first whether they can stay at one height.
- A duct may change its size (same area, at most 1:3), but moving a pipe or going round with it comes first.
- Clearances count the insulation. Parallel services: 50 mm is enough. Crossing ones may touch when there is no other way.
- Ducts have the first right to the space under the slab. Trays need 200 mm free above them (the electricians lay the cables).
- **Order in the section** (user, 2026-12-20; not in tool yet): ducts at the very top. Trays better in the upper half of the space between
  ceiling and slab, with at least 150 mm (better 200) free under them for the hangers and at least 200 mm above them.
- **Ducts may move** sideways. Their **size changes only when it is the only way and it makes things much better**, with the same throughput
  (user, 2026-12-20; not in tool yet).
- **Trays stand tight together**, side by side without a gap, unless together they are wider than 600 (or 800) mm
  (user, 2026-12-21; `tray_bank_max_mm`, used in the layout outside Revit, not in the buttons yet).
- **Trays at a T junction** pass each other at different heights; a detour is allowed when there is no simpler way (user, 2026-12-20; not in tool yet).
- **Same description** (user, 2026-12-20; in tool: *Apply Layout*, *Split Tee*): a new part gets the Service Type and Comments of the part it
  replaces, so the description stays as it was.
- **Rooms** (user, 2026-12-20; not in tool yet):
  - Pipes better stay out of the service space of an indoor AC unit (PEFY), not only out of the unit.
  - The condensate drain of the AC units may move; its slope and its start point stay.
  - A duct that crosses a room at the height of the pipes is raised when there is room for it.
  - Water heater: in the family the cold inlet and the hot outlet are on one side, in reality they are on different sides.
    The open ends and the clashes there are ignored, the pipes are not joined to it.
  - Light fixture against anything (sprinkler, AC unit, duct, grille): not a clash to solve, ignored.
  - A pipe of a room is not led through another room. When it cannot pass the service space of the AC unit inside its own room,
    it stays as it is.
  - An inline valve is mounted with its handle down, so it may be turned freely when that removes a clash.
- **Pipes under pressure** (water, gas, sprinkler) go straight first of all: no steps and no turns wherever it is possible (user, 2026-12-20).
- Slab and beams come from the links the user chooses. The architect's and the structural slab may differ a little
  (L09 Nesher: 70 mm); the tool says so when a link that was not chosen has a lower slab.
- Devices and risers are fixed points: the pipe must reach them in the end.
- **No clashes in the proposal**, the branches included. When one element keeps a big area from being free, try to change
  that element (in tool: the crossing branches of one duct made flatter, as a second variant).
- Not decided by the user, choice of the tool: a pipe moves at most 1000 mm sideways (`max_shift_mm`); valves on pipe
  branches stay, and move along the branch only when it has no way otherwise; a main at the edge (50–150 over the ceiling by a wall) stays if moving it costs more.

### Points and routes — decisions of 2026-12-20 (user), not in tool yet
Where they differ from older words above, these count. Two stages, not mixed:
1. **Collect:** a script reads the model and gives the environment with its limits and the points in it (what must get where).
2. **Route:** the best ways between the points are searched outside Revit, from a clean sheet. The present routes do not matter:
   the model gives the data, and the result is compared with it.

**What is collected**
- **Red points.** Each has a description and its full size: diameter + insulation, or cross-section + insulation. Also: height, network,
  the points it must be joined to, the side the pipe comes from, movable or not.
  - Ducts: grilles, ventilation equipment, shafts, and where a duct enters or leaves the zone.
  - Cable trays: where they enter and leave the zone.
- **Blue points:** where the size of a network changes. Not fixed in place, but fixed in the order: size before and after, and which red
  points are fed behind it. Ducts and pipes alike.
- **The configuration of a network is not changed** (user, 2026-12-20): engineers design it, we only coordinate. The order of the branches,
  the size of every section and what it feeds stay: when the size changed after two sprinklers, it changes after the same two
  sprinklers in the new route. Anything else only in an extreme case, shown to the user.
- **Environment** as planes, not points: walls (concrete or block), underside of the slab, beams, columns, suspended ceiling.
- **Ducts and trays are networks** too, not obstacles. The size of a duct changes only when it really helps; its cross-section area stays
  (sides at most 1:3).
- Gravity pipes: the slope too.
- **Devices are joined to their networks** (user, 2026-12-20), above all when the pipe stands very close to them.
  Different systems are different networks (they are not joined).
- **Floor networks** (user, 2026-12-20): drains and sewage to the floor traps are not routed for now.
- **Slope of gravity pipes** (user, 2026-12-20): mostly 2 %; take it from each pipe in the model, not from a fixed number.
- **New crossing of a concrete wall** (user, 2026-12-20): allowed in this project (the opening goes to the openings list); in other projects
  it may be forbidden, so it is an option per project. Protected rooms (ממ"ד): the places of the crossings are always fixed.

**Zone and entries**
- A zone is a temporary step, later the whole floor is worked on at once: the script must not depend on the size of the zone.
- The point of entry into a room stands right behind the wall (not 500 mm past it).
- The entry may be moved for now. Later the user chooses: may move / may not.

**Which route is better**, in this order
1. No clashes: not open to discussion.
2. The rules: ideally all of them. Sometimes one may be broken; such places are shown as a list.
3. Simplicity: the fewest turns and changes of height, the shortest networks, pipes at one level of the bottom (easy to hang).

**Distances**
- Ducts go tight under the slab, no gap (measured here from the outside of the insulation).
- A crossing over a tray keeps 100 mm; closer only when there is no other way, and such places are listed.

## R11. Other resolutions — team notes
- Change the connection type so pipes do not enter the wall and the duct (11-58 #3: sewage × kitchen hood exhaust; fittings rebuilt).
- Route around the duct (11-58 #8: fire water 90 × fresh air duct 170x60).
- "Not a clash, a bad connection" (11-58 #6: condensate 50 × kitchen hood duct bend) — a modelling defect.
- Just move it out of the wall (11-58 #7: sprinkler 32 × column 100/100).

## R12. Three kinds of clashes — team decision 2026-11-23, in tool
- **networks** (MEP × MEP) — coordination, first in the report;
- **through structure** — MEP crosses a wall / slab / column / beam: an opening is needed (→ openings list, R9);
- **inside structure** — MEP runs along inside a slab / wall: usually intended (R10), last in the report, still shown.
Rule (updated 2026-11-26, team): **through only if the network enters on one side and leaves on the other side,
with no branch (and no end) inside**. A network with one end outside and the rest inside the slab/wall is *inside*.
Implemented by following connected elements inside the structure and counting where they leave it.
Added kind **touch**: cuts into one face and leaves on the same side (needs moving, not an opening).
Known limits: slabs with drops / variable thickness are measured over their whole thickness.

## Next tools (paused 2026-11-20, back to them later)
Proposed from R6–R9, order to be decided:
1. **Openings list (R9)** — *first version in tool 2026-11-26: Clash in Zone → "План отворів"* — all places where MEP passes a concrete wall/floor without an opening:
   table for the architect/structure (wall, network, size, elevation).
2. **Split crossing trays (R7)** — for a "Cable Trays x Cable Trays" group, raise/lower one tray ±100 mm at the crossing.
3. **Move a sprinkler branch (R8)** — find the branch between its height-change points and move it with the heads.
4. **Less noise (R6)** — do not report trays only touching side by side (minimum overlap > 0 mm).

## Notes on the tools
- Zone session grouping: changes closer than 0.3 m are merged, so in a dense corridor
  ~940 changed elements ended up in one node (node 10, 76 clashes). Grouping should also
  split by connected network and by equal displacement.
- Check settings use `min_depth` 0 mm: side-by-side contacts (trays, R6) are reported. A minimum overlap of
  a few mm would drop them.
- Pipe sizes changed label `mmר` → `ø` on many elements (pipe type changed). Probably the
  team's own pipe types replacing the contractor's — to confirm.
