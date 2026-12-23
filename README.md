# Coordination

pyRevit tools for MEP/BIM coordination in Revit 2025–2026: rule checks, rerouting helpers,
sections and sheets. Product vision and requirements: [docs/vision.md](docs/vision.md).

## Install (once)

1. Install [pyRevit](https://github.com/pyrevitlabs/pyRevit/releases) 5+ (tested target: 7.0).
2. Clone this repository with GitHub Desktop: **File → Clone repository → Andrii-Zharii/Coordination**.
   Remember the local folder, e.g. `C:\Users\<you>\Documents\GitHub\Coordination`.
3. In Revit: **pyRevit tab → Settings → Custom Extension Directories → Add folder**,
   choose the repository folder (the one that contains `Coordination.extension`).
4. **Save Settings and Reload**. A new **Coordination** tab appears in the ribbon.

## Update

1. GitHub Desktop: **Fetch origin → Pull origin**.
2. Revit: **pyRevit tab → Reload**.

## Tools

### Rules panel

| Button | What it does |
|---|---|
| **Check Floor** | Open a floor plan of the level, click. Checks pipes, ducts, cable trays and conduits whose reference level is that level: bottom below ceiling height, top too close to the slab/beam above (linked models included), gravity pipes with too low slope. Results are clickable; "Select all" selects the elements in Revit. |
| **Fix Worksets** | Open a floor plan, click. Every network of the floor (elements joined through connectors: pipes, fittings, accessories, sprinklers, ducts, terminals, trays, conduits) gets its main workset — the one most of its elements are on (at least 60%). Elements on another workset are listed and, after you confirm, moved to the main one, with their insulation. Not touched: `-DC` worksets, equipment and plumbing fixtures (they join different networks), elements borrowed by someone else, networks without a clear majority (listed for a manual check). One undo step. |
| **Rules Settings** | Opens your rules file (`%APPDATA%\Coordination\settings.json`) in the text editor. Distances are in mm. **Shift+Click** resets it to defaults. |

**Clearance to structure** is detected by casting rays upward in the default 3D view `{3D}`:
linked structural/architectural models must be visible there and its section box must not cut the floor.

### Cases panel

Records how each clash was handled — the examples the rerouting tools are built from. Details: [docs/cases.md](docs/cases.md).

| Button | What it does |
|---|---|
| **Start Zone** | Start of a work session in the zone of the last *Clash in Zone*: snapshot of all MEP in the zone and the clash list. Then fix freely, in any order. |
| **Finish Zone** | Snapshot and clash check again. Changes are found automatically and grouped into nodes; each node is selected and you add one short note (why). Report: per node — changes, resolved and new clashes; remaining clashes. |
| **Start Zone / Zone Note / Finish Zone** | Record a whole work session in the zone. **Zone Note** — a short note any time during the session (what you did and why), saved with a screenshot. |
| **Before** | Screenshot of the active view + data of the current clash (from the navigator), the whole straight runs of its elements and the MEP around it. Without a current clash — the selected elements. |
| **After** | After you fixed it: screenshot + data again, your short note, and the list of changes. Status *resolved*. |
| **Skip** | *Not a clash* or *Escalate* (needs discussion with the contractors) + your note and a screenshot. |

Cases are saved in `cases/` inside the repository — commit and push them with GitHub Desktop at the end of the day.
Notes can be recorded by **voice** in any language (button *Record voice*); they are transcribed later.

### Openings panel

| Button | What it does |
|---|---|
| **Place Openings** | After *Clash in Zone* (best: *План отворів*), for the current group or all groups: every pass of a straight pipe through a linked wall / slab without an opening gets the round opening family `פתח למערכות עגול` (smallest type the pipe fits in: type diameter parameter, else inches in the type name), hosted on the face of the linked wall / slab where the pipe axis crosses it, workset **Openings**, depth = thickness when the family has a depth parameter. Shows the list first; Clash Region boxes stay. Settings: `openings` in the rules file. Electrical / mechanical openings: later. |
| **Model Inventory** | Read-only. Writes `cases/<model>/inventory/<date>.json`: opening and sleeve families (types, length parameters, worksets, levels, what they are hosted on, which pipes / ducts / trays pass through them), openings and opening families inside the links, link structure by category / type / level (concrete / block / steel), levels, worksets, view templates and filters. Commit and push the file: it is what the openings work is planned from. |
| **Check Openings** | For any project. The check changes only the CLASH Navigator 3D view; **«Поставити отвір»** under the list changes the model. One window (the same design as *Clash in Zone*) asks for the level (or **the section box of the active 3D view**: everything in the box, of any level; it is chosen by default when such a view is open; a new opening then gets as Schedule Level the base level of the linked wall / slab, else the opening level at or below it), the networks to check, the structural link, what to check in it (walls, floors, beams, columns, foundations) and the worksets of the openings (only openings on the ticked worksets count; where an opening of another workset stands, the place is listed as missing with that opening named); networks and openings are always those of the model; the choices are remembered per model. What a crossing, a pass and an existing opening are comes from the code of **Clash in Zone**, with its «not a clash» list; own rules are only where to search and the empty openings. Then a floating list with eight tabs: **no opening** (passes through the structure first; at the end those that only touch it or stay inside it; pieces of one system in one place are one row; an opening within 500 mm that no network passes is named, probably shifted), **opening without a network** (no network of the model passes), **duplicates** (also: inside a bigger one, partly overlapping), **too small or shifted** (the network sticks out of the opening by more than 5 mm), **not fitting the concrete** (sticks out of the slab / wall or does not reach through it by more than 5 mm), **floor mark** (the parameter «סימון פתח ברצפה» is on in a wall / beam / column opening or off in a slab one; «Виправити позначку» sets the selected rows right, Ctrl+A = all), **without Schedule Level** (whole model), **opening not needed** (marked by the user here or with *Not a Clash*). Double-click a row (or «Показати» / «Наступний») shows the place; for a missing opening the line below also says what would be placed. **«Поставити отвір»** places the opening for the selected row, one undo step: the family chosen in the window per kind of network (by default the most used one in the model), on the face of the linked concrete, size and depth by the rules of Opening Here, the chosen workset, Schedule Level = the checked level, Comments "auto-check …". It asks first when the place is not a clear one (an opening stands close by, a beam or column, not through). Several rows (Ctrl / Shift): shows the list with sizes, asks once, and leaves out the unclear ones. An opening that does not hold its network is not left in the model. **«Отвір не потрібен»** moves the selected rows to the last tab, where «Повернути в перевірку» brings them back; they go to the shared «not a clash» list (`cases/<model>/ignored.json`, reason «Отвір тут не потрібен»), so neither Check Openings nor *Clash in Zone* shows the place as a problem again. **«Вирівняти по бетону»** (tab «Не по бетону») makes the selected openings as deep as the concrete and puts them on its face, after a list and one question, one undo step: changes the depth, or moves the opening's own reference plane (ID and tags stay), or, when Revit cannot move it, places the same opening again (new ID, tags and parameters copied, dimensions to the old one are lost). Differences over 100 mm are aligned only one at a time. Code: `lib/coordination/openings_align.py`. **«Відкрити останній список»** in the first window opens the list of the last check again without checking; the rows placed from it keep their ✚. Code: `lib/coordination/openings_place.py`. An opening belongs to the level by its Schedule Level, not by height. A place without an opening belongs to the base level of the linked element it is in, matched with the model level at the same height (an element taller than 9 m: the level at or below the place). Openings and networks on "DC" worksets are left out. Where the link's concrete is already cut there is no crossing, so such a place is not reported. Report: `cases/<model>/openings-check/<date>.json`. Settings key `openings_check` (defaults in `lib/coordination/openings_check.py`). |
| **Missing Openings** | Read-only. Writes `cases/<model>/openings-gap/<date>.json`: where pipes, ducts and cable trays of the model (not on "DC" worksets) cross the concrete of the structural link (GRHL-MAIN-S, below the slab of level 01; foundations are left out) without an opening of the model or of GRHL-DC-MAIN; the planned opening for each (round: the smallest pipe-family type larger than the pipe with insulation; rectangular: +50 mm on every side), clusters closer than 100 mm, and apart: skewed / along the structure / through a column / fittings in concrete. Settings key `openings_gap`. |
| **Fill Openings** | Changes the model. Runs the Missing Openings check and places an opening in every planned crossing, one per network, also in clusters and beside existing openings. The opening is hosted on the face of the linked concrete where the network enters it, with depth equal to the length inside the concrete. It goes on workset "Additional Openings" with Comments "auto-gap …". Before committing, it removes any opening that does not sit at its crossing and sends that place to review. The doubtful places get a Clash Region box on workset Clash and become the Clash Navigator list (Next / Previous / List), with the reason in the label. These are: only touches an edge, sleeve system, no type that big, skewed, through a column, fitting in concrete, opening not placed. It (re)creates the multi-category schedule "Нові отвори (auto)" of all openings whose Comments start with "auto-" (Reported Length / Reported Width as in the project's opening schedules, Diameter, Comments, workset). Then it lists the placed openings closer than 50 mm to each other or to an existing opening (as Close Openings does). Boxes from an earlier run of this button are replaced; other boxes are kept. Runs along the inside of a wall or slab are left for later. |
| **Opening Here** | Changes the model. Places an opening at the place the Clash Navigator shows now (one per network of a group) by the Fill Openings rules: same families, hosted on the entry face of the linked concrete, workset "Additional Openings", Comments "auto-here …". The size covers the network everywhere inside the concrete, so a skewed crossing gets a bigger opening. A pipe bigger than the biggest round type gets a square opening. A fitting gets the opening on the axis of the run that leaves it. After the self-check (on the linked face, holds the network) it deletes that place's Clash Region and marks the place done, so Next skips it. It changes nothing and says why when the network lies in the concrete (deeper than 1500 mm) or crosses so obliquely that the opening would be over twice the network + 200 mm. |
| **Close Openings** | Changes only the CLASH Navigator 3D view. A floating list from the newest openings-gap report of the model: the places where the openings placed by Fill Openings are closer than 50 mm (`close_gap_mm`) to each other or to an existing opening, measured between the openings themselves. One row per group, with level, sizes and gap. Double-click a row: the CLASH Navigator view frames the place with a section box and the openings and their networks are selected and coloured, as in the navigator; seen rows get a tick. |

### Clash panel

| Button | What it does |
|---|---|
| **Clash in Zone** | One window with all the choices (the same design as *Check Openings*). The zone: — **a rectangle picked on a floor plan** (like a selection box), **4 grids**, **the whole level**, or — when elements are selected before the click — **the selected elements**
(only clashes of those elements with the chosen worksets / links, around each of them; no level, heights or categories
asked) — then a level, a height range (mm), host worksets, the categories to check, links and their categories, and a minimum overlap. Finds clashes of your elements (pipes, cable trays… by default) with each other and with the chosen links. Elements joined into one MEP network, sleeves/openings and link-vs-link pairs are not clashes; each of your elements is listed once. Shows a floating list with a tab per kind of clash (double-click a row: the place in 3D, as with List) and puts a **Clash Region** box (Generic Model family, must be loaded) around each clash on workset **Clash** (created if missing); **ARC clash** is ticked for clashes with linked walls, floors, beams and columns. |
| **Previous / List / Next** | Open the previous, chosen or next clash of the last check in your own 3D view `CLASH Navigator - <user>`: section box around the clash, only the checked links visible, scope boxes hidden, your elements selected and painted red. |

Clash settings and the last results are kept in `%APPDATA%\pyRevit\GRHL Clash\`. Code: `lib/coordination/clash/core.py`.
The windows of *Clash in Zone* and *Check Openings* are one module, `lib/coordination/check_ui.py`: change the look there and both change.

### Zone panel

| Button | What it does |
|---|---|
| **Check Zone Rules** | Read-only, for any project (only the CLASH Navigator 3D view changes when a row is shown). Open a 3D view with a **section box** around the place (a corridor with the rooms off it) or **select elements** (e.g. a scope box of the zone), click. One window (the same design as *Check Openings*): the place, the architectural link, the networks (pipes, ducts, cable trays; conduits optional). **Zones**: the rooms of the link (else its ceilings, else the selected scope boxes, else the whole place) — *corridor* (its name has a word of `corridor_names`, Hebrew «מסדרון» too, or many long parallel runs along its walls and narrow), *room off the corridor* (next to a corridor), *other*. In the tab «Зони» select zones and press a kind to change it: the choice is kept in `cases/<model>/zones.json` and the check runs again. **Mains**: straight runs (joined through fittings) along the corridor walls, at least 3 m inside it. **Branches**: what leaves a main, followed through the connections; the **anchor** is the first element 500 mm past the corridor wall (`entry_zone_mm`). **Rules** (docs/rules.md, Z1–Z6, numbers in the settings `zone_rules`): Z1 mains ≥ 200 mm (min. 150) above the top of the ceiling, at the edge by a wall 50 in extreme cases; Z2 no parallel pipe / duct within 200 mm of the free bottom corner of the outer tray not fixed to a wall (crossings and fittings allowed); Z3 parallel pipe mains closer than 300 mm at exactly one bottom level; Z4 parallel services over trays ≥ 200 (min. 150), crossings allowed; Z5 ≥ 200 mm free under trays, to the ceiling and to the parallel services under them; Z6 branches of one system, real diameter, kind of room and path shape are one group, under it every branch as a row of its own; ≠ = a deviation, with the difference in words (turns, rises, tees, a missing damper, a valve of another size, another main). The main goes on past the place (its line, its size), a branch never holds a piece of it; a branch splits where it ends in different rooms. Floating list: tabs «Зони», «Головні», «Відводи» and one per rule, ‼ = below the allowed minimum, Show / Next / double-click. The window and the report show a self-check. Report: `cases/<model>/zone-check/<date>.md` (+ `.json` to open the list again). Code: `lib/coordination/zone/`. |
| **Corridor Data** | Read-only. The script collects, Claude decides, the script checks, the user chooses. Open a 3D view with a **section box** around a corridor, click, choose the architectural link (rooms, ceilings) and the links with the slab and beams (about 1 minute). Writes `cases/<model>/zone-export/<date>.json` (short, about 20 KB for an 18 m corridor: mains, branches, crossing ducts, devices, lights, ceiling, slab, rules), `.md` (a summary for people), `.heights.html` (common heights: one row per pipe main and side, the heights at which all its branches go level, with insulation and valves; the window offers to open it). A corridor that turns or forks (L, T) is read arm by arm, every arm as its own corridor and `.data.json` (everything read, for the check). Claude reads the short file and writes a proposal (`<date>.<name>.proposal.json`: places of the mains, new pieces of crossing ducts, ways of branches; the script finds the ways not given). `exchange.check()` measures it: rules Z1–Z5 every 50 mm, 50 mm between parallel services, every branch reaches its point, no clashes, also with the real bodies of the model and the chosen links. Report: `cases/<model>/zone-layout/<date>.md` with an `.svg` per segment; the first window opens the last one as a list (segments, mains, checks). Code: `lib/coordination/zone/exchange.py`, `layout_*.py`. |
| **Apply Layout** | Builds a checked proposal of *Corridor Data* in the model. Choose the proposal and what to do: **only the list** of changes; a **trial run** (everything is built, checked and rolled back); **apply** (the list, then a confirmation; one Undo). The corridor is read and checked again first (about 3 minutes). The straight pipes and tees of a main stay the same elements and move together; both ends go back to their old place; branches are drawn again up to the old pipe at the wall or the head, so valves, wall pipes and heads stay; crossing ducts get the new size between two transitions. Afterwards the model is read and compared with the plan (joints, places, sizes, worksets, new clashes); if anything fails, all is rolled back. DC worksets, pinned parts and parts of other users are never touched. Outside the corridor the proposal lists its steps itself (`reroute`: move, turn a tee, straight on, new way); used on L09 (2026-12-19). The proposal needs `ends` (ways of the mains back) and, for ducts, `path`, `size`, `keep`; see `zone/exchange.py`. List: `cases/<model>/zone-layout/<date>.apply.md`. First used on L09 of BC-GCN-MAIN (2026-12-19) through MCP; the window was not opened yet. Code: `zone/build_plan.py` (the plan, no Revit), `build_model.py`, `build_window.py`. |

**Refresh Group**: re-checks only the group open in the navigator (clash check with the last settings in
its area, +300 mm). Resolved clashes and their Clash Region boxes disappear; an empty group is marked *resolved* and
Next / Previous skip it. Other clashes found in that spot are reported, not added.

**Not a Clash**: marks the group open in the navigator (or the clash picked in the List) with a reason —
not a clash / connection or modelling problem (someone else's question) / intended / other — and a comment. Its boxes
are removed and Next / Previous skip it. A later **Clash in Zone** that finds it again puts it last, as «НЕ КОЛІЗІЯ»
groups with the reason, who and when: in a separate tab, at the end of the **List** and with Clash Region boxes
(Comments start with «НЕ КОЛІЗІЯ»), but Next / Previous, Start Zone and Place Openings leave them out. Refresh on such
a group re-checks it as it is. The list is shared with the team: `cases/<model>/ignored.json` (commit and push it). **Shift+Click**: restore clashes.

**Palette**: a small floating window over Revit — Previous / Next group, Refresh the group, a Zone Note
field and Not a clash with a reason. Drag it anywhere; it stays open until closed. Alternatives without it: right-click any button →
*Add to Quick Access Toolbar*, or assign keyboard shortcuts (View → User Interface → Keyboard Shortcuts).

**What to analyse** (first choice of Clash in Zone): *everything*, *only networks × networks*, or
**openings plan** — only MEP elements passing **through** walls / slabs / beams / columns. A pass inside a sleeve or
opening of your model (`שרוול`, `פתח`, `-OP`, or the word `Opening` except in fittings, accessories, doors and windows) is fine and listed separately; every remaining pass is a **missing
opening** (grouped, with Clash Region boxes, navigator, Refresh, Not a clash as usual). Openings cut in the linked
walls/slabs leave no intersection at all, so those passes do not appear.

**Kinds of clashes**, reported in this order: **networks** (MEP × MEP — coordination), **touches structure**
(an MEP element cuts into one face of a wall / slab and leaves on the same side — move it), **through structure**
(needs an opening) and **inside structure** (usually intended). Through vs inside is decided by where the network
leaves the structure: following the clashing element through connected elements while they are inside the
structure — *through* only when it leaves on both sides, with no end, terminal or branch inside; otherwise *inside*.
The thickness of the structure is measured on its solid (slabs: vertically; walls: across; beams/columns: across
their axis). If it cannot be measured, the angle rule is used (perpendicular → through, parallel → inside).

Elements of one connected MEP network are never checked against each other. A nested part of a fitting (e.g. the
grooved couplings built into Victaulic tees and elbows) counts as its fitting, so it is not a clash with that fitting,
its other couplings or the pipes the fitting is joined to.

**Clash groups.** The check no longer hides repeated clashes; it groups them (a group never mixes kinds). Clashes join one group when
they are between the same pair of networks (System Type; insulation counts as its pipe/duct; all cable trays
are one network; linked elements by category) and their centres are within **1 m** — or within **4 m** when
one side is the same linked element or the same connected MEP network (a pipe through three trays side by
side; several sprinkler branches touching the same pipe). The report lists each group and, under it, its
clashes (1.1, 1.2 …). **Clash Region**: one box per clash, Mark `CLASH-001.3` (or `CLASH-002` for a group of one).
**Next / Previous** step through groups; **List**: pick a group, then the whole group or one of its clashes.
Cases record what the navigator shows (a group or one clash). Distances: `group_near_mm` / `group_far_mm` in `%APPDATA%\pyRevit\GRHL Clash\settings.json`.

### Trays panel

| Button | What it does |
|---|---|
| **Join Trays** | Joins a group of parallel cable trays where their **height changes** (no crossing; for crossings use Split Tee), all of them with the same bends. Select the straight trays on both sides, for example 6 trays for 3 pairs of different widths, and click. Pairs are found by themselves: one line in plan, one size and type, different heights. One window: the pairs, the bend family for all of them (default: the one most of the selected trays have in their type), the angle (45, 30, 20, 15 degrees), the place of the slopes (on one line across the group, or in the middle of each pair) and the links to check. A joint that is already there is replaced. All pairs or none: when one does not fit, a smaller angle is tried for all. Tray types do not change. Every pair is read again (connected, no gaps, the chosen family, far ends in place) and new clashes are listed. One undo step. Settings: `join_trays`. Code: `lib/coordination/trays/steps.py`. |
| **Split Tee** | Select the tees or trays of a T-junction of 2–3 parallel cable tray mains whose branches cross each other. Every main gets its own tier around its tee (one stays put); moved branches ramp back to their old height. Shows the variants checked for clashes (✔ ok, ⚠ soft clashes with other services, ✖ concrete) with a section sketch, and applies the one you pick. Rules: not below 2300 mm from the level, not into concrete, all new and changed elements on workset **EL**. |
| **Split Tee Links** | Choose the links Split Tee checks for clashes (the host model is always checked; concrete is searched only in the chosen links). |

Code: `lib/coordination/trays/tees.py` (logic) and `tee_ui.py` (window).

### Pipes panel

| Button | What it does |
|---|---|
| **Move Set** | Select the pipe (duct, cable tray, conduit) you want to move, click and choose *horizontal* or *vertical* move. Everything that moves together with it is selected: pipes, fittings, accessories, branches. In a 3D view the section box is fitted around them (+0.5 m, along the pipe in plan); in other views the view zooms to them. |
| **Join Open Ends** | Connects pipes, ducts, fittings and sprinkler heads that lie close but are not connected. Open a 3D view with a **section box**, click: the window lists the pairs of open ends that face each other (gap or overlap up to 60 mm, shift up to 2 mm, the same system), untick what must stay open. Two pipes get a union, different sizes a reducer, otherwise the pipe end is stretched to the other part. Every pair is read again: both ends connected, no old connection lost, nothing else moved; otherwise it is undone and listed. One undo step. Worksets with the DC suffix are only counted. Settings: `join_ends`. Code: `lib/coordination/pipes/join_ends.py`. |

**Move Set rules** (team decisions 2026-11-23). From the selected pipe the connected network is followed through connectors in
all directions, branches of tees and taps included. Every pipe reached is compared with the selected one:

- *vertical move* — its slope must be the same. A riser, a 45° offset or another slope is where the network changes height:
  that pipe stretches, so it is not selected, but the fitting before it is. A horizontal branch off a tee rises too, with
  everything behind it, up to its own height changes.
- *horizontal move* (left, right, forward, back — no matter) — its direction in plan must be the same. Any turn in plan,
  a perpendicular branch or a riser stops the network there.
- Any deviation counts, 5° or 90° alike (tolerance `angle_tolerance_deg` 0.1° for modelling noise; slopes 1 % = 0.57°).
- Fittings and accessories move with the network. Flexible pipes and ducts stretch. Equipment stops it and is not selected.
- Sprinkler heads, air terminals and the short drops to them (steep pipes / flex, up to `drop_max_elements` 8 elements,
  ending only in terminals): the button asks every time whether they move too.

Settings: section `move_set` of the rules file.

Code: `lib/coordination/pipes/move_set.py`.

### Links panel

| Button | What it does |
|---|---|
| **Copy from Link** | Open a floor plan (or a 3D view with a section box), click. Re-copies the floor's elements of workset **PL** from the **PL link**: the old ones are deleted, the link's are pasted on workset PL (one undo step; if Revit refuses, nothing is changed). |
| **Check ◀ / Check List / Check ▶** | Previous / chosen / next **Copy Check** box of the last run in the `CLASH Navigator` 3D view (section box around it, the box and its elements selected and painted). Delete a box once its spot is reviewed: ◀ / ▶ skip spots whose box is deleted, Check List still opens them (marked as reviewed). |

**The floor** (e.g. B1) is found from the slabs of the **structure link** chosen in the button: floors and foundation
slabs whose top is near the level (from 500 mm under it to 300 mm over it — `slab_top_below_level_mm`,
`slab_top_above_level_mm`). Bottom of the floor = bottom of those slabs **right under each element** (200, 500 or
1000 mm thick — as modelled); ceiling = bottom of the next level's slabs right over the element (that slab belongs
to the floor above). The next level is the first one up whose slabs are in the structure link (covering at least a
quarter of this floor's slabs): a stray level with no slabs between two floors is skipped and named in the report.
Where there is no slab, the level is the limit. If the plan has a crop box on, the button asks: whole floor or only
the crop box. View cameras of the link (category Cameras) and elements bigger than 200 m are ignored.

**From a 3D view with a section box**: the zone is the box itself — its area in plan (also when turned) and its
height, from its bottom to its top, across several floors if it spans them; slabs and the structure link are not used.
An element is in the zone when the centre of its extents is inside the box in plan and it goes at least 10 mm into
the box's height. Elements crossing the box's bottom or top are re-copied and get a Copy Check cube; vertical risers
going through both are kept, as on a floor. Old Copy Check cubes inside the box are replaced.

**Rules**
- Everything of workset PL that goes into the floor is deleted; everything of the link that goes into it is copied.
- **Risers** — vertical pipes going below the floor's bottom **and** above its ceiling — are not deleted and not copied.
  A link riser with no model riser near it is **new**: it is copied.
- Elements crossing a floor limit on one side only are copied.
- Branches that were connected to the link's risers are connected to the model's risers where the ends meet.

**Copy Check boxes** — family `Copy Check` (Generic Model, instance parameters Width / Length / Height; make it as a
copy of Clash Region and load it), workset **Clash**, Mark `COPY-001…`, the reason in Comments. Placed where: an element
crosses the floor limit on one side, a connection from the link stayed free, a riser moved (model vs link), a riser
is missing in the link, a new riser was inserted, a pasted pipe lies on an old one (duplicate), there is no slab.
A box is small — at most 0.5 m each way from the problem spot (where the element crosses the limit) plus 200 mm
margin; boxes of one reason closer than 300 mm are merged only while the result stays within 2 m. A new run deletes
the old boxes of that floor. The clash check ignores them.
The list is in the pyRevit report and in Check List.

The first run asks the workset, the network link and the structure link (remembered); **Shift+Click** to choose others.
Settings: section `copy_from_link` of the rules file. Code: `lib/coordination/link_copy.py`.

### Sections panel

| Button | What it does |
|---|---|
| **Place Sections** | Open a floor plan of the level, click, type how many sections (default 30). Creates cross sections of the main networks, most important first, and reports what each one shows and which runs are left without a section. If the level already has sections `00-NN`, new ones get the next numbers and what the old ones show is not repeated. |

How it chooses (rules: [docs/vision.md](docs/vision.md) section 4.0; settings: section `sections` of the rules file):

1. **Networks.** Horizontal pipes, ducts, cable trays of the floor (between the level and the next level, `-DC` worksets left out).
   *Main* networks only: pipes from 50 mm, sprinkler pipes from 80 mm (mains, not branches), ducts from 200 mm, all cable trays.
   Main pieces that continue each other in a straight line at the same height (through couplings, tees) form a **run**.
2. **Height changes.** From each run end the connected network (through fittings and short or sloped pieces) is followed;
   if it goes on in another run of the same system at another height (≥ 50 mm, sprinklers ≥ 300 mm), that is a height change.
   Neighbouring changes of the same system (parallel trays dropping together) count as one. A slope is not a change.
3. **Candidates.** Along every run every 1.5 m, away from its fittings: a line **across** the run, looking up or right on the plan.
   The line always follows the grid axes exactly (the axis closest to the run), never the pipe's own direction —
   a pipe drawn 0.1° off the grid does not give a skewed section.
   **Wall to wall:** on each side the line goes to the first **room wall** of any kind (or concrete column / beam) if it is within 7 m
   of the last network, and ends 50 mm past its outer face (touching walls, e.g. cladding on concrete, count as one; a wall the pipe itself
   runs in bounds the side where the wall is). So a section covers the room or corridor its networks run in.
   A room wall stands on the floor and the networks do not pass over it: partitions up to a suspended ceiling, gypsum boxes and
   linings hanging among the networks (e.g. `AR_01_Int_GypsBrd` at 3.2–5.7 m in GRHL-INT-MAIN) do not end a section.
   A concrete wall hanging from the slab above counts as a beam.
   No wall within 7 m: it ends 600 mm after the networks. If both ends reach a wall but one side is empty for more
   than 2 m, that side ends 600 mm after the networks instead (no long empty stretch just to reach a second wall).
   **Width economy:** a side also ends at a wall crossed inside the section if beyond it there is at most one network
   weighing ≤ 20 % of the section (not twice as wide for one more small pipe). Concrete (preferred at least on one side): wall types with
   `(Cn` / `Concrete` (not `(Bb`), ≥ 150 mm; structural columns; beams of 400 mm+ hanging under the slab above.
4. **Choice.** One by one, the line that adds the most not shown yet: each run (weight: gravity 3 > ducts, trays 2 > pressure pipes 1.5 >
   sprinklers 0.6, × size (at most ×1.5) × length), each height change near the line (within 3 m) and each place where a network
   **appears** in the bundle or leaves it (a run end that is not a height change: tee, riser, turn) near the line (0.5 × the run),
   plus 0.3 for every main network in the cut — sections that show many networks together win.
   Concrete at both ends ×1, one ×0.75, none ×0.3; small pipes and fittings in the cut lower the score; a line cutting a main network
   lengthwise is never taken, nor a line running inside **any** wall or concrete beam or along its face
   (closer than 100 mm for more than 100 mm).
   Crossing a wall or ending at its edge is fine. Two sections closer than 1.5 m that overlap by more than half are duplicates.
   A section must cut at least 3 main networks. **Spread:** each section already chosen within 8 m divides the value of
   one more there by (1 + 0.3 × count), so sections are spread over the floor instead of piling up in one part.
5. **View.** Type `חתך לגיליון`, template `Electra_Section KN`, 1:25, names `00-01…` from top right (Hebrew order).
   Height: level −150 mm to the top of the slab above (top faces of the linked floors at the section) +150 mm.
   Depth: **300 mm** (what the team sets), shorter only before a **fragment** of a main network in front of the cut —
   a horizontal main pipe / duct / tray running along the section, visible over 0.5 m but less than half of the section
   (a piece after a turn). Fittings, takeoffs, valves, risers, sprinkler heads and a main running along the whole section may appear.

Code: `lib/coordination/sections/` (`floor.py` runs and height changes, `concrete.py`, `placement.py`, `views.py`).

**Annotate Sections** — select section views in the Project Browser (or open one) and click. Annotates only what the
section **cuts** (pipes, ducts, cable trays, conduits through the cut plane), not what is seen beyond (team rules 2026-11-22):

| Dimension | From → through → to |
|---|---|
| Floor to ceiling (vertical) | level of the floor → bottom of a concrete beam cut by the section (if any) → underside of the slab above (linked) |
| Pipes (horizontal) | extreme concrete on the left → centres of all cut round objects (pipes, round ducts, conduits) → extreme concrete on the right; a block wall only if it is the outermost and there is no concrete on that side |
| Trays and rectangular ducts (horizontal) | concrete → left and right edges of each object (shows widths) → concrete |
| Trays and rectangular ducts (vertical) | floor → bottom and top of each object (objects at one height once) → ceiling |
| Pipes (vertical) | floor → centres → ceiling, one chain per group of pipes along the section (up to 3) |

A sloped pipe (cut at an angle) gets a cross of detail lines (`<Thin Lines>`, arms 1.2 × diameter) at its centre and the
dimensions use it; cable trays and rectangular ducts get an outline of detail lines. Dimension type by the section's scale:
`dimension_type_by_scale` (1:50 → `Diagonal -1.5mm Arial RED`), other scales `dimension_type` (`Diagonal - 2.5mm Arial RED`);
a section whose type is missing in the model is skipped and reported (nothing drawn on it).
Outlines of ducts and pipes go round their insulation. Every dimension is made on its own: when Revit refuses a chain
("dimension references are or have become invalid" — seen with the underside of a linked slab in a vertical chain), it is
built reference by reference and the refused ones are left out (listed in the report). Each section is done on its own, so
an error in one no longer undoes the others; the whole run is still one undo step.
Which sections: the ones selected in the Project Browser, or the open section — the button does not pick them itself, and
running it twice on a section adds a second set.
Tags (1:50): pipes `M_Pipe Size Inch_Type : 1.5 1 decimal`, trays `M_Cable Tray Size+Type Tag : 1.5+Service Type`,
ducts `M_Duct Size_Type Tag : 1.5`; free leader end at the centre of the object, the leader straight down to the middle
of the text (each tag is measured: pipe tags start their text at the insertion point). Sloped pipes: their tag families turn
the text along the pipe, so (as the team did on 00-01) the leader goes down-right to an elbow and the tag stands next to it.
Placing dimensions and tags neatly (no overlaps) is the next step. Code: `lib/coordination/sections/annotate.py`.

**Tag Plan** — open a plan (or a ceiling plan) and click. One size tag (1.5 types from `plan_tags.tag_types`) **with a
leader** per straight *run* of pipes, ducts and cable trays: segments joined through fittings that keep the direction in
plan, the size and the system — so a pipe with three bends gets about three or four tags. Not tagged: risers, sprinkler
networks (`skip_system_types`), runs shorter than `min_run_mm` (3 m), a run of the same system and size as a tagged run
within `same_tag_radius_mm` (12 m) (parallel pieces, the same pipe after a jog), runs that already have a tag (running it
again only adds missing ones). The tag goes on the longest segment of the run with a **free-end leader** straight and
perpendicular to the element: the text box is centred on the normal through the leader end. Its place is tried at five
points along the segment and at 6 / 10 / 15 mm (on paper) on both sides; the one that overlaps no other tag / text and
the fewest elements wins.
Tags that could not be placed fully free are listed. Code: `lib/coordination/plan_tags.py`.

**Sheet Layout** — open a sheet, select viewports on it and / or views in the Project Browser (nothing selected = all
sections of the sheet) and click. Views selected in the Project Browser are **put on the sheet** first, with the
viewport type most viewports of the sheet have (or `viewport_type`); views already on another sheet are skipped and
listed. A dialog asks for the **gap between views**, the **gap between rows** (mm) and the **number of rows**; it
remembers the last values. With a number of rows the views are split into that many rows (the widest as narrow as
possible) and, if ticked, the title block's width parameter (`title_block_width_parameter`, `L`) is set so the sheet
ends `margin_mm` left of the rows, which stand just left of the other viewports (e.g. the plan). With 0 rows they go
in rows left to right **by view name** (00-01, 00-02, …), starting at the top-left of the title block (`margin_mm`
inside it), each `gap_mm` (5 mm) from the next counting its title; a row ends at the title block's right side or before
another viewport / schedule of the sheet and the next row starts under it. In a row the view frames stand on one line.
Each title (detail number + line) **spans the view frame exactly** and stands `title_gap_mm` (2 mm) under it, so it
covers nothing in the view. Detail numbers follow the order (1, 2, …, skipping numbers other viewports of the sheet hold;
`renumber_detail_numbers`). Views that do not fit in the title block are listed. Settings: `sheet_layout`. Code:
`lib/coordination/sheet_layout.py`.

## Repository layout

```
Coordination.extension/
  Coordination.tab/        ribbon tab (panels → buttons, one script.py per button)
  lib/coordination/        shared code used by all buttons
  config/                  default rules (default_settings.json)
docs/                      vision, requirements, decisions
```

Code runs on pyRevit's IronPython 2.7 engine: no f-strings or Python-3-only syntax.
