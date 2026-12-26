# Parity with Slicer for Fusion 360 + extras — status

Legend: ✅ done · 🟡 partial · ⬜ not started. Reference of the original: `original-slicer-reference.md`
(§numbers below refer to it).

## §1 Import / model
| Original | Status | Notes |
|---|---|---|
| STL / OBJ import | ✅ | anything trimesh loads (STL, OBJ, 3MF, PLY, OFF, GLB); broken meshes are auto-shrinkwrapped |
| `.3dmk` project files | ✅ | own format: **save** into the library and open from it, or export and import (`.lamina.json`: technique, every parameter, and the uploaded model embedded) |
| Fusion Team cloud open / save | — | not applicable (local tool) |
| Up-axis correction | ✅ | `up_axis` |
| CAD import (extra) | ✅ | STEP / BREP through CadQuery (`uv sync --extra cad`); IGES not supported (export STEP) |

## §2 Manufacturing settings
| Original | Status | Notes |
|---|---|---|
| Named presets: create (+), duplicate, delete (−) | ✅ | Sheet & fit tab → saved presets (material + sheet + fit), stored in the browser; pick to apply, + to save as, − to delete |
| Units | ✅ | mm / cm / in: one switch changes every length on the page at once — the parameter fields, the selection panel of the part being edited, the sheet headers, the stats, the parts table, the Export tab's own boxes, the planner's messages and fix buttons, and the help — and the cut files that follow are written in it without a re-slice. Lengths are stored in mm exactly as typed (1/16 in is 1.5875 mm) and only shown in the unit, with its own round steps; an exact inch fraction reads as one (1/16 in stock). DXF gets the unit; SVG/PDF/EPS carry physical size |
| Sheet length/width/thickness, standard presets, custom | ✅ | `sheet`, `thickness`; material + sheet presets |
| Slot Offset (fit) | ✅ | `slot_offset` |
| Tool Diameter → Dog Bone | ✅ | `tool_d`, `relief` = square / dogbone / tbone_h / tbone_v; applies to interlocked, curve and radial core slots |
| Object Size: Original Size button | ✅ | Model tab → original size |
| Object Size: uniform / per-axis | ✅ | `scale`, `size=[x,y,z]` (one value = uniform fit) |
| Modify Form: Hollow / Thicken / Shrinkwrap | ✅ | one pass on a signed distance field: `shrinkwrap` (grid pitch), `hollow` (wall), `thicken` (grow), `round` (opening + closing), all exact in mm; plus `smooth` (Taubin). Marching cubes on the field puts the surface where it really is, so a smooth model comes back smooth (measured on the blob: the angle between neighbouring faces at the 95th percentile is 4° against the model's 6°, the surface within 0.03 mm of the original; the binary voxel grid before gave 21° and 1.6 mm) |
| Kerf compensation (extra) | ✅ | `kerf` |

## §3 Construction techniques
| Original | Status | Notes |
|---|---|---|
| Slice Direction gizmo (any angle, reset) | ✅ | `rotate` (three angles) turns the whole model, `center` moves the slicing axis / grid; per-slice `tilt` / `roll`, `rotate_grid` on top; "original size" resets |
| Stacked Slices: direction, by count / by distance | ✅ | `axis`, `distribution`, `count`; plus `space` (empty space between slices) and `shift` (move every slice plane along the axis, to land one on a feature) |
| Stacked: dowels (diameter, 6 shapes) | ✅ | `connect=dowel`, 6 hole shapes; `connect=tab` = flat pegs, or tabbed spacers when `space` > 0 |
| Stacked: printed standoffs (extra) | ✅ | `connect=standoff`: laser-cut layers on 3D-printed posts, a body as long as each gap and a pin at each end (`shoulder`, `pin_fit`): half a layer deep in a hole two standoffs share, through and flush in a hole of its own, which is cut as a pentagon; the export and the print set add `3D-PRINT standoffs xN.3mf` (each standoff as two halves, flat side down, touching along one edge and joined there `standoff_hinge` high, to fold together: no supports) and a note; drawn in the 3D view, in the assembled STL and in both STEP files. Not yet: a size mark on the part, a choice of the flush shape |
| Stacked: ring slices (extra) | ✅ | `ring_slices`, `ring_wall`, `ring_caps`, per-slice `wall`: the section moved in by the wall in its own plane and the middle cut away; holes and islands get their own wall, stretches narrower than twice the wall stay solid, and the wall grows into a collar round each connector that needs more room (lamina3d/core/ring.py, shared with the band lattice); `max_length` cuts a ring across its wall with puzzle tabs, as it does one too big for the sheet (lamina3d/core/ringcut.py) |
| Band lattice (extra) | ✅ | `bands`: ring-shaped bands across any of x, y, z (`x`/`y`/`z`, `nx`/`ny`/`nz` or `spacing_x/y/z`), half-lapped at every stretch where two walls overlap on their crossing line. Assembly by family (`order`, auto = fewest cuts): each joint's slot opens outward in the band placed first and inward in the later one, through the rest of its wall along the line; a later band whose joints slide in different ways is cut between them (straight across the wall, or along the slots beside it) with a straight tongue along the way the later piece slides in, or a glued butt joint where none fits (`band_cuts`, per-band `cut_shift`), placed only where both pieces get past the earlier bands of the joints either side; where two joints are too close for that, a butt cut along one joint up to its slot, or — where both earlier bands box in the wall between the two slots — that corner cut off and glued in last; a joint solid right across the model slides the way of its neighbours on the same line, unless that way cuts a band apart; a band whose sheet runs along the wall of a band it crosses for more than 3¼ walls moves a little along its normal, up to a quarter of the spacing and never one placed by hand (`nudge`, named in the notes and on the band); `max_length` (along the band) and the sheet cut it further, the cuts spread evenly between the joints (puzzle tabs in the first family). Checks: shallow crossings, slots closer than min_feature, a band held at one place, and a slide-in check per piece (lamina3d/core/slidein.py: the order the pieces go in, and each piece that cannot, with what is in its way). Not yet: cuts placed or removed by clicking in the 3D view, and the piece order in the assembly key and the 3D view's steps |
| Stacked: dowel placement by clicking in 3D, Automatic, delete | ✅ | alt-click a part = add a point there, alt-click a point = remove; `placement` aligned / random per pair / along your 3D `lines`. Aligned dowels hold each layer from near its edge: how well is measured per piece (how far it reaches from its dowels' middle over their widest spacing, `dowel_leverage`), a layer the shared rods do not hold gets its own spread, and the Checks tab names the dowel that would hold a piece still bunched, with a button. Dowels you add come on top of `n_points` |
| Interlocked Slices: 2 families, counts, direction, rotate | ✅ | `nx`, `ny`, `up`, `rotate`, `distribution` |
| Interlocked: Notch Factor + Notch Angle + relief | ✅ | `notch_factor`, `notch_angle`, `relief` |
| Interlocked: drag individual slices | ✅ | click a part in the 3D view: its own handles sit on it — a yellow arrow along its normal, a green ring to tilt and a blue one to roll, both turning about the part's own middle (`pivot`) — or type `offset` / `tilt` / `roll`. Shift-drag and ctrl-drag still do the two rotations |
| Delete a slice (troubleshooting advice) | ✅ | select → delete (`skip`); crossing slices get no slot for it |
| Radial Slices: axis, count, 1st-axis density, notch factor | ✅ | half-slices around a movable axis (`center`, fan turned with `angle`) + horizontal ring slices (`ring_count` / `ring_spacing`, each movable with offset) with radial slots; `axes` gives a fan per lobe (one line each: where the axis sits, which way it points, the stretch its rings spread along); neighbouring lobes are parted by a flat plane between their axes (`B-1-2`: through the middle of the axes' closest points, facing centre to centre — the mitre between a snowman's balls, the plane across a dumbbell's neck; side-by-side axes face straight across so shortening one does not tilt it), a translucent part in the 3D view that the per-slice offset / tilt / roll move and turn; and the spine — the full plane through every axis, cut whole and slotted into every ring — is automatic from how the axes lie: on one line any number, on one plane exactly one (every fan turned to start on it), on no plane an error naming the fix. A ring slides onto the spine from its own side of the model. Every axis is drawn in the 3D view where it passes through the model and dragged whole or by either end — on the plane the other axes share while that plane faces the camera, freely when it is seen edge-on (the view you take to leave it on purpose); axes that end up on no plane get the error with a one-click fix that puts every end on the plane nearest to all of them. Alt-click the model adds a parallel axis there, `+` splits one in two, alt-click an axis removes it, and the single default axis is draggable before `axes` has ever been filled in. Spine ↔ ring slots are one slot for the whole crossing line (through-cut across a grazing chord, half-lapped where the closed end lies), reaching the sheet's own edge |
| Curve: draggable control points, distribution, notch factor | ✅ | drag a control point in the curve's plane (the mouse ray meets the plane, from any view); alt-click on the model adds one, alt-click a point removes it; the curve follows the body's centre across the plane and the ribs turn with it; the curve and its points are drawn on top in 3D, and typed in the `curve` table; `spines` interlock the ribs |
| Curve: branches (extra) | ✅ | `branches`: one straight line per leg, arm or tail, start to tip. Each gets ribs square to it (`R2-n`, at the body's rib spacing) and a spine of its own (`K2`) down the middle of the limb, holding the curve's direction there so the body ribs cross it square (a leg's lies parallel to the body spine, an arm's flat), with a tongue reaching back past the joint plane (`J-2`, movable and tiltable like any slice, and the branch's start moves with it) into the body, where it slots into the body ribs and stops short of the body spine. Each end of the tongue lies on the far face of the body rib nearest a rib pitch and a half from the joint, so no thin wall is left past its last slot. What a branch owns — past its joint, on its own side of the plane between it and its neighbour (radial's `B-i-j`), and no wider than its own sections plus a rib pitch — the body's parts leave out, and the legs no longer count toward how far the body ribs may turn. Either end can be typed first; parts and edits are numbered by table row. Shift+alt-click a hoof adds one (its joint lands inside the leg, not in the air between splayed legs), drag its ends, alt-click it to remove it (the later branches' edits are renumbered with them); a branch that starts past the body's ribs is an error naming the fix. Horse, 20 ribs, four legs, autofix on or off: 55 parts, no errors, coverage 93.9 %, every leg's centreline inside its spine. Bent branches and finding the limbs automatically are not done |
| Folded: Simplify Form | ✅ | `facet` (target average triangle edge, mm) |
| Folded: Optimize Panels (reduce panel vertices) | ⬜ | panel outlines keep every triangle vertex; harmless for laser cutting |
| Folded: Perforate | ✅ | `perforate` (dotted score lines) |
| Folded: printed living hinge | ✅ | `hinge`, `hinge_w`: printed panels get a V groove per fold, cut to the fold's angle, and mitred seam edges; example `fold_test` |
| Folded: fold slider | ✅ | the 3D view folds each panel from flat to the model about its own fold lines; the assembly video ends with it |
| Folded: windows | ✅ | `window`: a hole the shape of each face, the frame sized for folds and joints; example `fold_lamp` |
| Folded: seams in stiff sheet | ✅ | `edge_fit` inner: outward seam edges cut back by t · tan(bend / 2) so the inside edges meet |
| Folded: faces too small for the sheet | ✅ | `min_face` merges only the faces under a least height; offered as a fix on the press warning |
| Folded: score side | ✅ | `score_side`: inside (default; the net mirrored, scores and seam numbers inside the model) or outside; the sheet lies inside the surface; a warning when folds cannot close in the sheet thickness |
| Folded: Split Panels | ✅ | `separate` (every triangle cut alone) |
| Folded: unfolding quality | ✅ | strategies flat / strip / area / auto (best of several runs), joints sized to their triangles, tabs shown folded in 3D — see docs/folded-panels.md for the papers |
| Folded: Add / Remove seams by clicking an edge | ✅ | the `put a seam` tool of the 3D view: click an edge on the model or on a sheet to put a seam there, or drag along edges; click it again to give it back; the other seams are still chosen automatically (`seams`, kept by the two ends of each edge) |
| Folded: 10 joint types | ✅ | seam, tab, multitab, diamond, ticked, gear, tongue, puzzle, rivet, laced (+ loops, strip, rib) |
| Folded: score vs cut, yellow fold lines | ✅ | SCORE layer: solid mountain, dashed valley, dotted perforate |
| Folded: the material folds (extra) | ✅ | fold lines, and tabs or strips bending over a seam, in a sheet thicker than its material folds at are an error; one click cuts every face alone, joined by ribs |
| 3D Slices | ✅ | stacked with `surface=outer` (outline follows the surface through the slice) + pegs |
| Assembly Steps: play / scrub | ✅ | `steps` slider in the 3D view; `explode` slider; `section` slider (x / y / z plane, view only) |
| Assembly Steps: material look (cardboard, plywood, plastic) | ✅ | `look` select in the 3D view: by family, cardboard, paper, plywood, steel, brass, copper, plastic, foam |
| Reference sheets beside the 3D view, zoom | ✅ | cut sheets live under the 3D view; click one to open it full size |

## Extras (not in the original)
| Feature | Status | Notes |
|---|---|---|
| Plaque: slices standing on a back plate | ✅ | `plaque`: the model cut off at a plate (`back`, `sink`), slices side by side, in a radial fan or as two crossed families (`layout`, `planes`, `angle`, `radius`, `nx`, `ny`; `first` picks the family that goes into the plate first and gets teeth under the crossings, `first_height` scales it down to a rail that follows the model) with teeth through plate slots (`teeth`, `tooth_width`, `tooth_spacing`), the plate's own `plate_thickness` and outline (six shapes, the model's silhouette, or an SVG / DXF file read by `lamina3d/core/vector.py`, placed with `plate_scale`, `plate_mirror`, `plate_rotation`, `plate_offset`), floating pieces hung from the slice beside them on flat spacers. The spacing curve spreads every layout (read in degrees for the fan, one curve for both crossed families) and plate slots take the inside-corner `relief`. Floating pieces hang on spacers in the side-by-side layout and in the fan (each fan spacer as long as the chord at its radius, its slot wider for the slant; a note above 10° between neighbours), and the crossing slices hold them in a crossed plaque. Limit: a small piece in the middle of a chain shares its area between two joins and often takes one spacer for each, with a note |
| Per-slice material / thickness / position / angle | ✅ | `stock`, `thick`, `offset`, `tilt`, `roll` (3D view or JSON) |
| Asymmetric notch meeting point | ✅ | `notch_ratio` |
| Auto-split oversize parts + joint | ✅ | `split_joint`: puzzle tabs along the cut (`tab` width), or a butt joint with engraved marks on both pieces for a Domino or biscuit (`domino`) or for dowels drilled into the edge (`dowels`), spaced as the tabs |
| Physical checks | ✅ | see README |
| Cloth mode (every triangle separate, ≥ 2 holes per edge) | ✅ | folded `separate=true`, joint `laced` |
| Folded panels from an open surface | ✅ | a clothing pattern, a mask, a shell with a neck hole: in folded mode the mesh is never mended first (it is cut from the surface, so an open edge is the input and not a defect) — boundary edges stay open and carry no joints, and a hole in the surface stays a hole |
| Connecting strips | ✅ | joint `strip`: rounded strips with mirrored holes, fold angle on the label |
| Sheet-metal ribs | ✅ | joint `rib`: slots + angle ribs cut at the dihedral angle |
| Assembly collision simulation | ✅ | every slotted part is slid along its crossing line out through the slot's mouth; material of the slotted part left in that path (a hollow section crossed twice, a concave outline) is an error with fixes |
| Live update, dark UI, tooltips, tabs | ✅ | settings in folding sections with full names, a search box over the tabs, a mark on every changed setting, help that opens under a setting |
| Material / machine / stock-sheet presets | ✅ | 21 materials: thickness by gauge (steel's and stainless's own tables), ounce, point or fraction with mm and inch, sheet sizes per material, a density for the weight, and only the machines that can cut it; kerf / slot / relief per machine (CO2 laser, fiber laser, plasma, router, knife, by hand, 3D printer, and machines by name). PLA and PETG print the parts at full size: whole-layer thicknesses, print beds as sheets, 0.2 mm slot clearance |
| Weight | ✅ | Export tab: the parts as cut (net of holes and slots, each at its own thickness, a line per material and thickness), the sheets, the dowels and the assembled total, in g/kg or oz/lb; for a wall on rails, the average weight on each screw |
| Estimates | ✅ | Export tab: length to cut, score and engrave and the pierces, measured on the lines the cut files draw; machine time (cut and score at the cut speed, engraving at the engrave speed; no pierces or travel, so a lower bound) and cost (sheets × price) from speeds and a price typed in and kept in the browser; also in the zip's README.txt |
| 3D-printed parts at full size (extra) | ✅ | PLA / PETG, or 3D printer under What you make with, set **3D printed**: sheets are print beds, the page counts plates, the Export tab gives one 3MF per plate with the print's own slot offset |
| Holding bridges | ✅ | `bridges` per part, `bridge_width`: uncut stretches keep each part in the sheet; placed on straight edges away from corners and off every joint (notches and protrusions narrower than the joints, fold ends), found from the outline's shape since the plan keeps no joint positions; the gap is width + kerf. Placement after LaserSlicer's bridges.ts (GPL-3.0) |
| One-sheet strip | ✅ | `one_sheet`: everything on one sheet as wide as the stock and as long as it needs |
| View cube | ✅ | click a face of the cube in the 3D view for a flat view |
| Session kept by the server | ✅ | refresh, a new tab or another browser resumes the last slice |
| Project library | ✅ | **library** opens a page of your projects, a preview picture each, and the examples (read-only, with their own pictures; **pick an example…** on the Model tab opens them); **save** writes the project you are working on into it, with "● unsaved changes" beside the button until then; every revision is kept (**N revisions ▾** on a card), a bump takes the next free number, and a save onto another revision that is already there asks (replace, keep both, Cancel); kept in the browser (IndexedDB), or in Chrome and Edge in a folder you link (**link a folder**, **change folder**, **unlink**, **reconnect folder**), which then is the library (files dropped in appear) and whose name the folder line shows; **export all (.zip)** makes one zip, **import files…** takes project files and such zips; nothing goes to a server, and **Clear my data…** keeps it; a server started with `LAMINA_LIBRARY` (on in `docker-compose.yml`) keeps the library in its own folder instead, the same in every browser, and **move them to the server folder** moves the browser's projects in |
| AI assistant (MCP) | ✅ | **assistant** in the top bar pairs Claude Code or another MCP client with the open tab: it reads the plan, draws pictures of the model and the sheets, changes settings as undo steps, opens a model, and saves new versions. The person sends it parts, points and a note, and it points back. Local install and Docker (`LAMINA_MCP`), not the browser version |
| Identical pieces counted once | ✅ | the plan decides which pieces are the same part (same outline, any quarter turn, same stock): the Parts table lists each once with a quantity and its twins, the per-piece export writes one file named part, material, thickness, quantity (`Z-1 plywood x4`), quantity last and `x1` included, plus `cut-list.txt` with each part's width × height |
| Mirror images counted once | ✅ | `mirror_ok` (off by default): a part and its mirror image share one file, cut twice and one turned over — only for stock that is the same both sides; the cut list and the table (⇄) name the ones to turn over |
| Undo / redo | ✅ | Ctrl+Z / Ctrl+Y (or the ↶ ↷ buttons): one step per change that reaches the slicer, technique included; the model itself is not on the stack |
| Kerf test | ✅ | Export step 1: seven squares in seven square holes, each pair compensated for one kerf around the job's (0.05 mm steps for a laser, 0.25 for a plasma, never below 0); the snug pair names the kerf (`lamina3d/core/calibrate.py`, `/kerftest`). Not for a router, whose CAM program offsets the bit. The dowel-hole sizes are the fit test's own on a stacked job |
| Scale-check bar | ✅ | 10 cm or 4 in bar on the first sheet with room and as its own piece file, to cut and measure first |
| Kerf compensation toggle | ✅ | `compensate`, off by default: machines that compensate their own kerf must not be compensated twice |
| Solid output (STL of assembled model / single part) | ✅ | pure trimesh |
| Solid output as STEP (true solids for CAD, flat faces) | ✅ | `lamina3d/core/step.py` writes the text itself, no CAD kernel, so the browser build has it too |
| Test set | ✅ | 38 examples: 31 synthetic shapes (the dumbbell — two spheres on a neck — is the case for an axis per lobe) + 7 scanned (two heads, a horse statue, three animals, the bunny); regression matrix; unfold and pipeline tests |

## §4 Get Plans / export
| Original | Status |
|---|---|
| Summary stats (sheets, slices, parts) | ✅ plus sheet usage % and material area |
| Cut sheets view, click to magnify | ✅ |
| Non-uniform spacing | ✅ a spacing curve drawn in a graph under its tick for stacked, interlocked (one per family), radial (round the axis, periodic) and curve; the count kept or the spacings kept — not in the original |
| Part labels `Axis-Slice-Part` | ✅ engraved beside the part with a leader line, after the model's short name (`BUNN Z-3`, `short_name` sets it) so two models' parts are never mixed up; `label_model` turns that off; by default on the part where the whole label fits — a stacked layer only under the layer above (`hide_marks`), so the top layer is clean — else beside it in free space; `label_place` forces either, and *beside* nests every part with the room for its whole label |
| Automatic nesting | ✅ no-fit-polygon nesting on the part outlines after [Deepnest](https://github.com/Jack000/Deepnest) (min-rect angle plus quarter turns, lowest-left free point, parts slide into cavities and holes); a bounding-rectangle packer takes over above 150 parts, for speed |
| Colour coding blue / green / yellow / red | ✅ OUTER / INNER / SCORE layers, plus GUIDE (orange) for the next layer's outline engraved on a stacked slice (`next_outline`); parts with errors are drawn red in the UI (3D and sheet) |
| Small copy (extra) | ✅ scaled 3D-print set: one flat STL per part + plate, labels engraved (groove) or cut (hole) at a minimum letter height in printed mm, placed where the part is widest and off the slots, printable minimum thickness; a print slot offset in printed mm (a clearance is not a ratio); fit tests (the job's joints on a small stand-in at five slot offsets, marked) as cut files at 1:1 for the real material and as a print for the print; every zip carries the project file that reopens the job |
| PDF | ✅ multi-page (one sheet per page) |
| EPS | ✅ one per sheet, zipped |
| DXF with unit choice | ✅ |
| SVG (extra) | ✅ |
| Assembly key (extra) | ✅ `assembly-key.txt` beside the cut files: what this technique's labels mean, then every part with its centre, what it slots onto and the order the 3D view builds them in; a tickbox leaves it out of the zip |
| Assembly guide (extra) | ✅ Export tab, Build it: *assembly guide (printable)* builds in the page one card per build step, six to an A4 page: a 3D picture of the model as built so far (earlier parts grey with edge lines, the new part framed and numbered, striped where they hide it), the engraving (the code in puzzle mode), sheet, thickness, what it goes onto (for stacked, the layer below) and its cut outline with its size; opens in a new tab with a Print button and a link to save it as one HTML file (`lamina3d/web/static/js/guide.js`) |
| Puzzle mode (extra) | ✅ `label_style=code`: parts are engraved with a two-letter code that says nothing about where they go and the per-piece files are named after it, so the key is the only way back — seeded by the job, so a re-slice engraves the same codes |
| Assembly video (extra) | ✅ the steps slider played and recorded off the 3D canvas (`MediaRecorder`, the browser's own) as .webm — made in the page, nothing uploaded and nothing rendered twice |

## §5 Troubleshooting checks of the original
| Original | Status |
|---|---|
| Unconnected / floating pieces | ✅ region-level assembly connectivity (slots, connectors, glued contact): floating regions and separate groups are errors; `autofix=add` adds crossing slices whose section reaches the rest (interlocked), rings or spines, and never deletes a piece; one-click fixes add a slice, move, delete the group, round the model |
| Part too small / too narrow | ✅ `min_part`, `min_feature`, thin-neck erosion; thin tips and slivers warned about and cut off with `trim_thin` |
| Notches split a part | ✅ error: slots cut the part into loose regions |
| Parts exceed the sheet | ✅ error (rotation considered) or auto-split with puzzle tabs (or Domino / dowel marks, `split_joint`), placed only where a whole tab or mark fits (never clipped by a hole or the outline). A part over the sheet in *both* directions is cut the long way and then across; whatever still does not fit is named with the size that would, and keeps its sheet to itself instead of being nested over |
| Multiple / overlapping notches | ✅ warning: two slots overlap each other |
| Notch intersects a cavity | ✅ handled (one slot per in-material segment) |
| Puzzle / gear / rivet joints fail to fit | ✅ tabs that would overlap the panel are dropped with a warning; holes / slots that cross a fold are skipped and listed by seam |

## Next steps, in order

What makes more models buildable comes first; polish and speed after.

1. **Through-slots** where a crossing line meets the model twice (a leg and the body, the two walls of a hollow shape,
   the ears over a skull): each part half-laps only its deepest segment and is cut through on the others, the owner
   of each through-cut chosen so that no part is severed. Today the insertion check reports these crossings as
   unassemblable and the maker has to move or delete a slice; it is the one thing that stops interlocked and radial
   on most scanned animals and heads. Done for one pair so far: spine ↔ ring in radial (`cut_slots(…, through=True)`,
   one slot for the whole line, each part cut through on its own side of the closed end) — the general version is
   the same rule plus the severing check that decides which side takes the through-cut.
2. **Click-to-add / remove seams** in the folded 3D view (edge picking), and **Optimize Panels** (merge collinear
   panel edges, fewer vertices per outline).
3. **Folded panels**: simulated annealing / tabu search over the spanning tree, shape relaxation for single-patch
   unfolding (docs/folded-panels.md).
4. **Nesting, the quadratic half**: the no-fit polygons (after Deepnest, 2026-09-12) take the placed parts as convex
   pieces but the part on its way in as its hull, so it slides into a placed cavity or hole but does not wrap its own
   cavity around a placed bulge (a crescent in a crescent). The pieces-against-pieces version is one argument away in
   `lamina3d/core/nest.py` (`turned[r]` for `hull[r]`), at pieces × pieces rings per no-fit polygon; Deepnest's genetic
   search over the part order, and its merging of shared cut lines, were left out. Measured 2026-09-12 against the
   corner search it replaced: one sheet fewer on the snowman, the bowl and the folded pear (38 → 51 %, 25 → 33 %,
   14 → 21 % usage), the same sheets elsewhere; nesting time within 1.5× on every case (bunny 2.5 → 3.3 s, cow 3.4 →
   5.6 s) once parts with more than 16 pieces are nested by their hull.
5. **Speed**: the browser now runs within about 2× of the local version (README → How long a slice takes) and shows
   its progress per stage. Since 0.2.4 the prepared model and its preview are reused between changes that do not
   shape the model, and a new change stops the slice before it (in the browser by racing a fresh worker against it).
   Where the time goes (2026-10-09, every preset, `working-files/internal/tools/perf/benchmark.py`): nesting 32 %,
   placing slices and slots 25 %, checks 14 %, remeshing 11 %, loading 8 %. By caller (`perf/attribute.py`): the
   biggest single cost is `nest.spot`'s union of no-fit polygons, 9–29 % of a slice (cow_spot 29 %, bowl 22 %, horse
   20 %), rebuilt over every placed piece for every part, rotation and sheet tried; then ray casting for slots
   (`line_segments_in_mesh`, up to 27 % on horse, one ray per call). Tried and dropped: a snap grid on that union
   (2–4× slower, parts moved), trimesh's all-at-once plane cuts (no faster), the browser's sphere broad phase
   natively (60 % slower on the head). Next, in order:
   - **Nesting**: since 0.2.4 a part's four turns are tried side by side (GEOS releases the GIL: nesting −39 % over
     every preset natively, plans identical; the browser has no threads). Next, the algorithm: keep the no-fit union
     per sheet and rotation from one part to the next where the moving part is the same shape (identical parts come
     in runs), or search the free region bottom-up in bands and stop at the first one with room. Measure sheets and
     usage with `perf/nest_compare.py`.
   - **Rays**: cast a slot's rays in one call (trimesh takes many at once) instead of one call per ray.
   - **Browser start**: a fresh worker takes ~20 s even cached, 12 s of it installing Lamina's packages through
     micropip on every start; shipping them so the start skips that would shorten both a cancel and every first load.
   - Cache the section polygons of a slice frame between parameter changes that do not move the slices (slot width,
     notch ratio, sheet), so a fit tweak on a scan answers in a second.
6. **Touch**: the 3D view's drag / shift-drag / ctrl-drag editing has no touch equivalent; a tablet at the laser is
   a common place to use it.
7. **Stacked dowels, after 0.2.2's spread check:**
   - **A dowel you add rearranges the ones around it.** It goes straight through every layer it fits, and the
     layers below are planned again around it instead of carrying their rods on. Measured on the horse example
     (aligned, 3 mm square dowels): the Checks tab offers Z-4's 24 mm hoof one dowel that takes it from 2.17 to 1.0
     (two holes to three). Taking it does reach 1.01, but with 4–6 holes in the hoof, and 10 more rods in the stack
     (164 → 174). Four changes were tried in the placer: rank sets by the fewest new holes; top up past `n_points`
     only while a piece would be flagged (1.5); keep a suggested spot as far from the holes as the hole's own shape
     needs; aim the extra dowels at 1.5 instead of 0.8. Together they cut the hoof to 4 holes but broke what the
     0.8 target exists for: a 200 mm sphere layer came out at 1.12 (the test wants 1.0 or better, it was 2.2 before
     0.2.2), and the horse's ear fix gave 1.26 for a promised 1.0. The way through is probably a rule for when a
     dowel someone placed may move the automatic ones near it, at every layer it passes, and not a threshold.
     `tests/test_modify.py::test_a_bunched_piece_is_offered_the_dowel_that_holds_it` and
     `tests/ui/test_edit3d.py::test_the_dowel_the_spread_check_offers_lands_where_it_says` are the cases to keep passing,
     plus a hole count for the hoof.
   - **Tab connectors are not measured.** `connect=tab` uses the same placement, but the spread check only looks at
     dowels; pegs and spacers bunched in the middle of a big layer are not said.
   - **A thin ring is warned about, not helped.** A hollowed layer about 6 mm wide (the bunny's) holds a 6 mm dowel
     only at a bulge: the check says how thick the wall is and what the dowel needs, and there is no button. Placing
     dowels at the bulges farthest apart, or a smaller dowel for that layer alone, would be the next step.

Left out of the four features above, deliberately: the instructions are a text file (`assembly-key.txt`) with the
build order as a column (the printable assembly guide of 0.4.1 adds a numbered card per step with a 3D picture); the 3D-printed small copy still engraves real labels in puzzle
mode (that path is `lamina3d/core/solid.py`, not the cut files); every fan of a multi-axis radial job shares one `count`,
which is what makes neighbouring fans meet plane for plane; and axes on no single plane get no spine, because no
flat sheet passes through all of them (the job says so and names the fix). A lobe *between* two side-by-side
lobes (three balls on a neck) has no side of its own, so its rings reach the spine through a neighbour: the rings
near its axis go down the neck at no cost, and a ring out at the edge, whose path would cut the neighbour ball's cap
off the spine, stays off it: it is parted at the spine into two half rings, a slot's width apart, each held by its
own side's half-slices; only when no ring of a lobe can reach the spine does
the job say so. Its rings share the neighbours' lines, so they go on the spine first (a warning says the slots
overlap).

Tests to add next (the 0.2.4 coverage run, and the 2026-10-13 review of the suite): interlocked is the least covered
technique (47 % of `lamina3d/core/modes/interlocked.py`; no test measures a slot's width, depth or dogbone against the
thickness and slot offset, and `crossing_fix` / `hold` are never entered); the `lines` connector placement of stacked;
the fix options of the assembly checks and `check_collisions` on a hand-made overlap; a per-piece DXF and EPS parsed
back (only the sheet SVG and one DXF are parsed today); units other than mm in the DXF header and EPS; the CadQuery
import (needs the `cad` extra in CI). `tests/test_unfold.py`'s CASES table of real-mesh unfolds only runs by hand
(`python tests/test_unfold.py`), never under pytest: parametrize it. The suite has no `conftest.py`: `EXAMPLES`, the
`jobs` fixture and the piece / error flatteners are redefined per file.

