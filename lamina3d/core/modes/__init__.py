# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Marcel Farres and contributors. https://github.com/marcelfarres/lamina
"""Construction-technique plug-ins.

To add a mode: create lamina3d/core/modes/<name>.py with a subclass of Mode, decorate it with @register.
It declares its parameters (rendered automatically by the CLI and the web UI) and returns Slice objects
with frames + cuts (or a ready-made profile for synthetic parts such as pegs, spacers, strips, ribs, panels).
Everything downstream (sections, checks, splitting, packing, export, 3D data) is shared.
"""
from __future__ import annotations
import importlib, pkgutil
from dataclasses import dataclass, field
import numpy as np
from ..geometry import frame, rot_about

REGISTRY: dict[str, type[Mode]] = {}
FIT_SIZE = 40.0                       # mm across the fit test's stand-in (Mode.fit, solid.fit_plan), unless the technique needs more
MAX_SLICES = 500                      # the count slider's ceiling, and the ceiling for by-distance slicing too

# Param.type → what the UI renders
#   number | int | choice | bool | text
#   file          a file picked in the form, kept as its text (an SVG or DXF outline)   value: the file's text
#   vec2 / vec3   two / three number boxes                      value: [x, y(, z)]
#   points        table of 2D points (+ alt-click in the 3D view) value: [[x, y], …]
#   lines3        table of 3D lines start→end                   value: [[[x,y,z],[x,y,z]], …]
#   map           per-slice numbers (edited from the 3D view)   value: {label: number}
#   labels        list of slice labels (chips)                  value: [label, …]
#   chips         list of numbers or labels                   value: [v, …]
#   edges         edges of the model, picked in the 3D view or on a sheet   value: [[[x,y,z],[x,y,z]], …] the two ends of each
#   curve         the spacing curve, drawn in the graph under its tick     value: [[t, s], …] t 0..1, s mm or deg
#   faces         faces of the model, picked in the 3D view         value: [[[x,y,z],[x,y,z],[x,y,z]], …] each one's triangle, in the model file's coordinates
#   facesets      groups of faces, picked in the 3D view         value: [[triangle, …], …] a list of `faces` values
#   names         a name per slice, picked in the 3D view         value: {label: name}
#   color         a colour box                                  value: "#rrggbb"
LIST_TYPES = ("vec2", "vec3", "points", "lines3", "map", "names", "labels", "chips", "curve", "edges", "faces", "facesets")


@dataclass
class Param:
    name: str
    type: str
    default: object
    help: str = ""
    min: float | None = None
    max: float | None = None
    step: float | None = None
    choices: list = field(default_factory=list)
    advanced: bool = False    # shown only when the form is on "all" (ALL_ONLY below), or when it is not at its default
    group: str = "technique"  # UI tab: model | technique | sheet | fit | checks | slices
    unit: str = ""            # "mm" → converted to the UI unit (cm / in); "deg"
    show_if: tuple | None = None   # (other param name, value or list of values) → field only shown when it matches
    label: str = ""           # what the form calls it; "" = the name with spaces
    section: str = ""         # a heading within its group, "Title — the line under it": shown where the section changes
    choice_labels: dict = field(default_factory=dict)   # choice value → what the list shows; the value itself is what is stored

    def coerce(self, v):
        if v is None or v == "":
            return self.default
        if self.type in ("number", "int"):
            v = float(v)
            if self.min is not None and self.max is not None:     # the slider's range holds for the API too: no million-slice request
                v = min(max(v, self.min), self.max)
            return int(v) if self.type == "int" else v
        if self.type == "bool": return v if isinstance(v, bool) else str(v).lower() in ("1", "true", "yes", "on")
        if self.type in LIST_TYPES:
            if isinstance(v, (list, tuple, dict)): return v
            import json; return json.loads(v)
        return v


def P(name, type, default, help="", min=None, max=None, step=None, **kw):
    return Param(name, type, default, help, min, max, step, **kw)


def spacing_params(what, curves, lo, hi, unit="mm", count="count"):
    """The parameters of a drawn spacing curve, for a technique whose slices are spread along an axis: the switch, the
    curve(s) — (name, label, default points) each, drawn in the graph under the tick — the range the graph shows,
    and whether the count or the curve is what is kept. `what`: what is spread (slices, ribs, planes)."""
    u = "°" if unit == "deg" else "mm"
    out = [P("spacing_vary", "bool", False, f"Vary the spacing of the {what} along the way: draw the distance between neighbours against the "
             "position in the graph that opens below — dense where the shape changes fast, sparse where it does not. The curve between "
             "the points never overshoots them. Off = evenly spread", label="vary the spacing",
             section="Spacing — vary the distance between neighbours along the model")]
    for name, label, default in curves:
        out.append(P(name, "curve", default, f"The spacing of the {label}: control points (position 0…1 along the way, spacing in {u}), "
                     "drawn in the graph: drag a point, double-click the line to add one, or use the buttons", show_if=("spacing_vary", True), label=label))
    out += [P("spacing_fix", "choice", "count", f"count = `{count}` is kept and the drawn spacings are scaled to span the model, so what is drawn "
              f"is their proportion; curve = the spacings are cut as drawn and the number of {what} follows", choices=["count", "curve"],
              show_if=("spacing_vary", True), label="keep", choice_labels={"count": f"the count ({count})", "curve": "the spacings as drawn"}),
            P("spacing_min", "number", lo, f"The least spacing the curve can draw ({u}): the graph's bottom", 0.1, 10000, 0.5, unit=unit, show_if=("spacing_vary", True), label="spacing from"),
            P("spacing_max", "number", hi, f"The most spacing the curve can draw ({u}): the graph's top", 0.2, 10000, 0.5, unit=unit, show_if=("spacing_vary", True), label="spacing to")]
    return out


# parameters shared by every mode
VOXELS = (". Remeshes the model on a grid no finer than its size allows (the note after slicing gives it): curves stay "
          "curves and the value acts exactly, but detail finer than the grid is lost. All four at 0 keeps the model "
          "exactly as drawn")
COMMON: list[Param] = [
    # -- model
    P("up_axis", "choice", "z", "Which axis of the imported file points up (Y-up files from Blender/Maya: pick y)", choices=["z", "y", "x"], group="model", section="Orientation — which way the model stands"),
    P("rotate", "vec3", [0, 0, 0], "Rotate the whole model about x, y, z (deg) before slicing — re-align it or slice at an angle", -180, 180, 5, group="model", unit="deg", label="rotate the model"),
    P("scale", "number", 1.0, "Uniform scale factor, applied on top of `size` when one is set (size 30 in at scale 0.8 = 24 in)", 0.001, 1000, 0.01, group="model", section="Size — how big the model is"),
    P("size", "vec3", [0, 0, 0], "Target size x, y, z (mm); 0 = keep the original; one value = uniform fit to that size. `scale` multiplies it", 0, 10000, 1, group="model", unit="mm", label="model size"),
    P("shrinkwrap", "number", 0.0, "Modify form: remesh the model at this resolution (mm); rounds off small details and closes holes. 0 = off (auto-on for broken meshes)" + VOXELS, 0, 50, 0.1, group="model", unit="mm", section="Modify — change the shape before slicing"),
    P("hollow", "number", 0.0, "Modify form: keep only a wall of this thickness (mm) — saves material. 0 = solid" + VOXELS, 0, 100, 0.5, group="model", unit="mm"),
    P("thicken", "number", 0.0, "Modify form: grow the model outward by this much (mm) so thin features survive cutting. 0 = off" + VOXELS, 0, 50, 0.5, group="model", unit="mm"),
    P("round", "number", 0.0, "Modify form: remove features thinner than this (mm), bridge gaps narrower than it and round the corners off (morphological opening + closing with a ball of this diameter). 0 = off" + VOXELS, 0, 50, 0.5, group="model", unit="mm"),
    P("smooth", "int", 0, "Modify form: smoothing passes (Taubin, volume-preserving) that soften pointy vertices and noise. 0 = off, 5–20 typical", 0, 100, 1, group="model"),
    # -- sheet / material
    P("units", "choice", "mm", "Units for the DXF export and for the numbers in this form", choices=["mm", "cm", "in"], group="sheet", section="Sheet — the material and its size"),
    P("thickness", "number", 1.5, "Material thickness (mm). Paper 0.3 mm, card 1 mm, cardboard 3 mm, steel 1–2 mm, plywood 3–6 mm", 0.05, 100, 0.05, group="sheet", unit="mm"),
    P("sheet", "vec2", [600, 400], "Sheet size width, height (mm)", 10, 5000, 1, group="sheet", unit="mm", label="sheet size"),
    P("printed", "bool", False, "3D printed, not cut: each sheet is one build plate (the sheet size is the printer's bed), "
      "and the print set on the Export tab comes out as one 3MF per plate at full size instead of cut files. Set by "
      "choosing 3D printer under What you make with (Sheet & fit), or PLA or PETG as the material", group="sheet", label="3D printed"),
    P("scale_check", "bool", True, "Add a calibration bar to every export — 10 cm, or 4 in when the units are inches — to cut first and measure before committing to the whole set", group="sheet", label="calibration bar"),
    P("sheet_margin", "number", 5, "Keep-out from the sheet edge (mm)", 0, 100, 0.5, group="sheet", unit="mm", label="sheet edge margin", section="Layout — how the parts sit on the sheet"),
    P("gap", "number", 3, "Gap between parts on the sheet (mm)", 0, 50, 0.5, group="sheet", unit="mm", label="gap between parts"),
    P("grain", "bool", False, "Keep the grain: every part is laid on the sheet as it stands in its own frame, or upside down, "
      "never turned sideways, so the wood grain runs the same way through all of them. Lay the stock with its grain along "
      "the sheet's width (the first sheet size). Parts pack less tightly; one that only fits turned is split, or flagged",
      group="sheet", label="keep the grain"),
    P("one_sheet", "bool", False, "Ignore the sheet height: every part goes on one sheet as wide as the sheet and as long as it needs to be, to be cut apart at the machine", group="sheet", label="one long sheet"),
    P("mirror_ok", "bool", False, "Count a part and its mirror image as the same part: it is cut once and the copies are turned over, which merges left/right pairs into one file. Only for stock that is the same both sides and either way up — no print, laminate, brushed grain or one-sided film — and the engraved label reads backwards on a turned-over part. The cut list and the Parts table name the ones to turn over", group="sheet", label="merge mirrored parts"),
    P("split", "bool", True, "Split parts that do not fit the sheet, joined as `split joint` says", group="sheet", label="split big parts"),
    P("split_joint", "choice", "tabs", "How the pieces of a split part (or a cut ring slice) join. tabs = puzzle tabs. "
      "domino = a straight joint with a line engraved across it on both pieces at each joint: centre a Domino or biscuit "
      "jointer on the line. dowels = the same line, and a short bar across it near the edge: drill each dowel into the "
      "edge there. The marks are on the GUIDE layer. Glue the joint", choices=["tabs", "domino", "dowels"], group="sheet",
      label="split joint"),
    P("tab", "number", 8, "Puzzle-tab width for splits (mm). With a CNC router, about twice the bit diameter at least: a narrower tab is made wider, and the part says so", 2, 50, 0.5, group="sheet", unit="mm", label="split tab width"),
    P("joint_spacing", "number", 100, "How far apart the joint marks are, in mm. They are spaced equally along each joint, about this far apart, "
      "and every joint gets at least one", 20, 500, 5, group="sheet", unit="mm", show_if=("split_joint", ["domino", "dowels"]),
      label="joint mark spacing"),
    P("bridges", "number", 0, "Holding bridges per part: short stretches of each outline left uncut, so the part stays in the "
      "sheet while the rest is cut (it cannot drop through the bed or tilt up into the head) and is snapped out by hand "
      "afterwards. They sit on straight edges, spread evenly, never on a slot, a tab or the end of a fold. 0 = off; 2 holds "
      "a small part, 3 or 4 a big or heavy one; an outline too short for them gets fewer", 0, 8, 1, group="sheet",
      show_if=("printed", False), label="holding bridges",
      section="Holding bridges — keep each part in the sheet until you break it out"),
    P("bridge_width", "number", 0.5, "Material left standing in each bridge, after the kerf (mm): the gap in the cut is this "
      "plus the kerf. 0.3–0.5 for 3 mm plywood or card holds the part and snaps by hand; wider holds better and needs more "
      "sanding", 0.1, 5, 0.1, group="sheet", unit="mm", show_if=("bridges", [1, 2, 3, 4, 5, 6, 7, 8]), label="bridge width"),
    P("labels", "bool", True, "Engrave part labels (LABEL layer): beside each part with a leader line, or on the part itself — see `labels on the parts`", group="sheet", label="engrave labels", section="Labels — what is engraved on each part"),
    P("label_model", "bool", True, "Engrave the model's short name before each label (BUNN Z-3): two models have the same part names, "
      "and parts cut together would otherwise get mixed up. The project name when it has one. Off for a longer label's room "
      "beside small parts", group="sheet", show_if=("labels", True), label="model name in labels"),
    P("short_name", "text", "", "The short name engraved before each label, up to 4 letters or digits (HS Y-12). Blank = the initials of the "
      "project's or the model's name, or the first four letters of a one-word name (bunny → BUNN). The assembly key says what it stands for",
      group="sheet", show_if=("label_model", True), label="short name"),
    P("label_style", "choice", "position", "What the engraved label says. position = where the part belongs (Z-3, R-2a, P-7) · "
      "code = a short code that gives nothing away, for a puzzle: the app, the Parts list and the 3D view still show the real "
      "labels, and assembly-key.txt in the export maps code → part. Leave that file out of the zip and the puzzle stays a puzzle",
      choices=["position", "code"], group="sheet", show_if=("labels", True), label="label style"),
    P("label_place", "choice", "part", "Where each label is engraved. part = on the part itself where the whole label fits on "
      "its material (a stacked layer with `hide engravings`: only where the layer glued on top hides it), "
      "beside it with a line pointing at it where it does not · beside = always beside the part, on the waste, with room "
      "kept for the whole label, so no name is engraved on a part (the small numbers at slots and dowels stay) · on = always on the part, on its widest spot, past its outline when it must: trim those in your "
      "laser software (a stacked top layer, which nothing covers, still beside). However placed, no part comes out without its "
      "label", choices=["part", "beside", "on"], group="sheet",
      show_if=("labels", True), label="labels go"),
    P("orient_mark", "bool", False, "Engrave two small arrows at the middle of every part (LABEL layer, with the labels): a long one up the "
      "part's frame and a short one to its right, the same two directions on every part of the model, so a part turned on the sheet "
      "or laid face down is seen at once — the engraved face is the front. Labels keep clear of them. A stacked layer with "
      "`hide engravings` gets them under the layer above, the top layer none", group="sheet", label="orientation arrows"),
    P("slot_marks", "bool", True, "Engrave beside a part's slots the names of the parts that go into them: the first two and the "
      "last of each family it crosses (radial: of the half-slices on one side of every ring, 1a, 2a and 8a on a fan of 8). "
      "They show where to start, which way to go, and where to stop. A slot with no room beside it gets no mark. "
      "Off = no slot marks", group="sheet", label="slot marks"),
    P("font", "number", 4.0, "Height of a capital letter in the engraved labels (mm). Single-stroke lettering: the laser draws each letter as one line, not the two edges of a filled one. A printed job: the printed numbers, in bold; a part too small for its number carries it on a tag beside it", 1, 30, 0.5, group="sheet", unit="mm", label="label letter height"),
    # -- fit: three things that are easy to take for one. Only the kerf is switched by `compensate`; the slot fit and the
    # corners always apply, and the form says so in each section's line (reported: "if compensate is off, it feels like
    # none of the parameters below apply")
    P("compensate", "bool", False, "Off (the default): the files are drawn at the parts' exact size. Right when your laser or "
      "CAM software applies its own kerf offset (LightBurn's kerf offset, a CAM tool path's offset), and for a knife or a "
      "printer, which have none. On: Lamina grows every outline and shrinks every hole and slot by half the kerf below, so "
      "the parts come out true from a machine that cuts on the line. Never both, or the parts shrink twice. Only the kerf "
      "depends on this: slot offset and corner relief always apply", group="fit", label="compensate kerf",
      section="Kerf — the width the beam or bit burns away. Only the kerf is switched on and off here: slot fit and corners always apply"),
    P("kerf", "number", 0.0, "How wide the cut is (mm): what the beam, plasma or bit removes. Measure it: cut a 20 mm square, "
      "measure it, kerf = 20 − what you measured. Typical: CO2 laser 0.1–0.2, diode 0.1–0.15, fiber 0.2, plasma 1–2, a CNC "
      "router about its bit's diameter. Each edge moves by half of it", 0, 5, 0.01, group="fit", unit="mm",
      show_if=("compensate", True), label="kerf"),
    P("slot_offset", "number", 0.0, "How much wider than the material every slot, hole and socket is cut (mm): + looser, − "
      "tighter, a press fit. Sheet is rarely its nominal thickness (3 mm plywood is often 2.7–3.2), so cut the fit test "
      "first (Export tab, step 1) and set the offset of the joint that slides together snug. It is the one number that "
      "decides whether the model holds (Slicer for Fusion 360: Slot Offset)", -2, 2, 0.01, group="fit", unit="mm",
      label="slot offset (fit)", section="Slot fit — how snug the joints are. Always applied"),
    P("notch_ratio", "number", 0.5, "Where two crossing slices meet: each gets a slot to that point. 0.5 = each cut half way, "
      "the usual; 0.7 = the first family's slot goes 70 % of the way and the other's 30 %. Move it when one family's slots "
      "leave a part too thin", 0.05, 0.95, 0.05, group="fit", label="slot depth split"),
    P("notch_factor", "number", 0.0, "Open each slot's mouth into a funnel, so parts find their slot as you push them together: "
      "the extra width at the opening, as a fraction of the slot's width. 0 = straight slots, the cleanest look; 0.2–0.5 "
      "helps with stiff material and many crossings", 0, 2, 0.05, group="fit", label="slot mouth flare"),
    P("notch_angle", "number", 45, "How steep that funnel is (deg), when the mouth is flared", 10, 80, 5, group="fit", unit="deg",
      label="flare angle"),
    P("relief", "choice", "square", "A round bit cannot cut a sharp inside corner: it leaves a curve the size of the bit, and "
      "the part that slots in stops short of the bottom. A relief cuts a little more at each inside corner so it seats. "
      "None suits lasers, knives and printers, whose corners are sharp. Dogbone notches into the corner diagonally, the "
      "usual one; T-bone along or across puts the notch along the slot or across it, hidden from one side. Needs the "
      "tool diameter", choices=["square", "dogbone", "tbone_h", "tbone_v"], group="fit", label="inside-corner relief",
      choice_labels={"square": "none (laser, knife, printer)", "dogbone": "dogbone", "tbone_h": "T-bone along the slot",
                     "tbone_v": "T-bone across the slot"},
      section="Inside corners — for a CNC router or plasma. Always applied"),
    P("tool_d", "number", 0.0, "The bit's diameter (mm), for the relief above: each notch is this wide. It also shapes "
      "the puzzle tabs of split parts: the piece each tab goes into is cut back where the bit rounds a corner, so the two "
      "pieces go together as cut, and a tab is about twice the bit wide at least. 0 = no relief, whatever is picked above",
      0, 20, 0.1, group="fit", unit="mm", label="bit diameter"),
    P("margin", "number", 0, "Stacked / by-distance: keep the stack this far inside the model's end faces (mm), 0 = the stack is as tall as the model · Curve: keep the rib's ends this far in, 0 = one thickness", 0, 50, 0.1, group="technique", unit="mm", label="end margin", section="Position — where the slicing sits on the model"),
    # -- slicing frame + per-slice edits (also driven by the 3D view)
    P("center", "vec3", [0, 0, 0], "Move the slicing centre / axis (mm) away from the model's bounding-box centre", -5000, 5000, 1, group="technique", unit="mm", section="Position — where the slicing sits on the model"),
    P("skip", "labels", [], "Deleted slices (3D view: select → delete). Crossing slices get no slot for them", group="slices"),
    P("offset", "map", {}, "Move a slice along its normal (mm)", group="slices", unit="mm"),
    P("tilt", "map", {}, "Rotate a slice about its in-plane x axis (deg)", group="slices", unit="deg"),
    P("roll", "map", {}, "Rotate a slice about its in-plane y axis (deg)", group="slices", unit="deg"),
    P("thick", "map", {}, "Per-slice thickness override (mm), for mixing materials", group="slices", unit="mm"),
    P("stock", "names", {}, "Per-slice material, when a slice is cut from something else than the job's: it gets sheets of its own. "
      "Click a slice in the 3D view to pick it", group="slices", label="material"),
    P("grow", "map", {}, "Grow a slice's outline by this much (mm) — the bridge-thinner fix: thin necks get 2× this wider, the rest is a hair bigger than the model", group="slices", unit="mm"),
    # Placed by the 3D view, never typed: the world point a tilted / rolled slice turns about — its own middle, which
    # only the drawn part knows. Absent, a slice turns about its frame origin, as it always did.
    P("pivot", "map", {}, "Where a tilted slice turns: the part's own middle, set when you drag its rings", group="hidden"),
    P("project", "text", "", "Project name (printed on every sheet)", group="hidden"),
    # The form's own stock picker fills this; the planner only carries it so the cut files say what they are cut from.
    P("material", "text", "", "What the sheet is (cardboard, plywood, steel …) — named in every cut file", group="hidden"),
    P("material_kind", "text", "", "The built-in material a material of your own was made from (its name for a built-in one): "
      "what the physical checks go by, such as whether it folds", group="hidden"),
    P("stock_kind", "names", {}, "The same for the materials of your own among the slices' (`stock`): name -> built-in name", group="hidden"),
    P("model_name", "text", "", "The model's file name as it was uploaded (set by the server), engraved before every label", group="hidden"),
    P("rev", "text", "1.0", "Revision major.minor (printed on every sheet)", group="hidden"),
    P("brief", "text", "", "What the project is for, in the person's words: an assistant reads it (lamina3d/web/mcp.py), the slicer does not", group="hidden", label="what this project is for"),
    # -- sheet fitting + checks
    P("autofix", "choice", "add", "add = hold what nothing holds the way this technique holds things (crossing slices, rings, spines; up to 2 rounds, the one with the fewest errors is kept, a loose part counting double); off = report only. Nothing of the model is ever taken away: what still cannot work stays, with its error and the fixes to click, deleting among them. Everything done is listed in the report", choices=["add", "off"], group="checks", label="auto-fix"),
    P("min_feature", "number", 2.0, "Check: minimum wall / feature width (mm)", 0.1, 50, 0.1, group="checks", unit="mm", label="minimum feature width"),
    P("min_part", "number", 6.0, "Check: parts smaller than this (mm) in both directions are flagged", 0.5, 100, 0.5, group="checks", unit="mm", label="minimum part size"),
    P("trim_thin", "bool", False, "Cut off what is too thin for too long to survive the cutter or the hand — thinner than min_feature for twice that length, or a spike under 1.5 × min_feature for four times it: the sharp point of a slice that meets the surface at a grazing angle, the wall left between a slot and the edge. The part ends blunt there, a little short of the model; off, each such spot is a warning on its part", group="checks", label="trim thin spots"),
]


# The settings the form shows only on "all": fine adjustment, shape changes before slicing, label and layout details,
# router corners. Everything else is basic: how many slices, what joins them, the sheet, the thickness, the kerf and
# the slot fit. One table, so a setting moves between the two by moving its name. "common" is every tab but Technique.
ALL_ONLY = {k: v.split() for k, v in {
    "common": "shrinkwrap thicken round smooth scale_check sheet_margin gap grain one_sheet mirror_ok split tab "
              "label_model short_name label_style orient_mark font notch_factor notch_angle "
              "margin center min_part trim_thin",
    "stacked": "shift surface next_outline next_outline_offset dowel_shape spacer_dir pin_fit standoff_hinge spacing_fix",
    "radial": "axes angle spine spacing_fix",
    "curve": "branches spacing_fix",
    "interlocked": "rotate_grid extra_x extra_y spacing_fix",
    "bands": "order band_cuts nudge",
    "folded": "min_face separate strategy max_faces inset spacing tab_h tab_angle snap_h click_post click_deep rib_w rib_thick edge_fit score_side",   # the hinge settings show only on a printed job, and there they are needed
    "plaque": "sink plate_size plate_offset plate_scale plate_mirror plate_rotation angle radius shift surface teeth "
              "tooth_width tooth_spacing dowel_d spacing_fix",
}.items()}
for _p in COMMON:
    _p.advanced = _p.name in ALL_ONLY["common"]


class Mode:
    name: str = ""
    title: str = ""
    description: str = ""
    legend: str = ""                   # what this mode's part labels mean — shown in the Export tab, written into
    params: list[Param] = []           # assembly-key.txt beside the cut files, and the only key in puzzle mode
    hidden_common: tuple = ()          # common params that make no sense for this mode
    surface: bool = False              # cut from the model's surface, not its volume: an open edge is the input, not a defect
    rank: int = 0                      # where the page lists it: higher goes later
    marks_along: bool = False          # a slot mark with no room upright may read along the part's wall (labels.slot_marks)

    def build(self, ctx) -> list:
        raise NotImplementedError

    def crossing_fix(self, ctx, sl, point):
        """Optional: how to add a slice that would hold `point` (world) in slice `sl` → fix dict or None."""
        return None

    def hold(self, slices, ctx):
        """Optional: auto-fix's parameter changes that hold every loose group at once, seeing the whole plan → list of
        sets, or None to add crossing_fix's slice through each loose region instead."""
        return None

    def guide_outlines(self, ctx, slices):
        """Optional: lines the technique engraves once the outlines are final — grown, slivers shed, slots and holes
        taken out of `profile` — such as stacked's next-layer guide. `slices` are the kept ones, in order."""
        return None

    def cut(self, ctx, sl):
        """Optional: the pieces `sl` is cut into before nesting (a band lattice's locked bands, rejoined by
        tongues) → a list of polygons, or None for the usual: split when it does not fit the sheet, else one per island."""
        return None

    def laid(self, ctx, slices, pieces, notes, tag):
        """Optional: a last word once the parts are nested and each label's place is known (stacked: the dowel marks)."""

    @staticmethod
    def fit(p) -> tuple[dict, float]:
        """Optional: what a fit test of this technique needs (solid.fit_plan) → the changes to the job's parameters
        `p` that leave the few slices its joints show on, and the least the stand-in may be across (mm) to hold
        them; 0 = the usual small one."""
        return {}, 0.0

    @staticmethod
    def stand_in(p, size):
        """Optional: the shape the fit test is cut from (solid.fit_plan), `size` mm across → a mesh. A sphere."""
        import trimesh
        return trimesh.creation.icosphere(3, size / 2)

    @staticmethod
    def fit_test(p) -> bool:
        """Has the job a joint whose fit the slot offset sets (a slot, a hole, a socket)? False = a fit test would
        show nothing, and the Export tab leaves its step out (a glued paper lamp got 1,100 parts of it)."""
        return True

    @classmethod
    def all_params(cls) -> list[Param]:
        return COMMON + cls.params

    @classmethod
    def schema(cls):
        return {"name": cls.name, "title": cls.title, "description": cls.description, "legend": cls.legend,
                "params": [p.__dict__ for p in cls.params],
                "common": [p.__dict__ for p in COMMON if p.name not in cls.hidden_common]}


def family_marks(slices):
    """Slot marks for families that cross (interlocked, bands): every slice marks, per other family it crosses, beside
    the slots the first two and the last of that family go into, by their full labels ("1" alone does not say which
    family). The families as `slices` lists them, in build order; each family's slices in position order."""
    fams = {}
    for s in slices:
        fams.setdefault(s.group, []).append(s)
    for s in slices:
        s.slot_marks = [[[(o.label, o.label) for o in f]] for g, f in fams.items() if g != s.group]


def register(cls):
    REGISTRY[cls.name] = cls           # the class: every build makes its own instance (plan.build)
    for p in cls.params:
        p.advanced = p.name in ALL_ONLY.get(cls.name, ())
    return cls


def load_all():
    for m in pkgutil.iter_modules(__path__):
        importlib.import_module(f"{__name__}.{m.name}")
    # the page lists the techniques in this order: by `rank`, then as imported
    for name in sorted(REGISTRY, key=lambda n: REGISTRY[n].rank):
        REGISTRY[name] = REGISTRY.pop(name)
    return REGISTRY


def view_defaults():
    """What a technique can hand the 3D view, at its default: a fresh dict for every Ctx (a list one build appends to must not
    reach the next). The keys are the plan's own: build() merges the dict into the plan, so a technique that hands the view one
    more thing sets one more key here in its own file and plan.py stays as it is."""
    return {
        "left_out": [],           # where a connector that was asked for found no room: [x,y,z] each, marked in the 3D view
        "rods": [],               # dowel rods for the 3D view and the key: [[x0,y0,z0],[x1,y1,z1],d,section [[x,y]…] in the slice's x/y,slice x axis,name (Z-3a),from slice,to slice]
        "standoffs": None,        # stacked: the printed standoffs, {pin, flush, body: sections [[x,y]…], items: [{name, lo, hi, gap, pins [into lo, into hi], flush [is its lo pin, its hi pin a flush one], at (the foot, on lo's top face), x, z}]}
        "curve3d": None,          # curve: the spine, for the 3D view
        "curve_pts": None,        # curve: its control points with the third coordinate, drawn and dragged in 3D
        "axes3d": None,           # radial's fan axes, curve's branches: drawn and dragged in 3D
        "bounds3d": [],           # the planes between lobes or at a branch's joint, moved and tilted like slices
        "core_d_min": None,       # radial: the smallest core the half-slices allow
        "spacing": [],            # the drawn spacing curves' outcome, for the graph: [{param, positions, length, unit, scale}]
        "steps": None,            # band lattice: the step each piece that slides in goes in at, {label: n}; a locked piece has none
        "edges3d": None,          # folded: [k, fold | seam | chosen, end, end, way out] per edge, drawn and picked to choose the seams
        "faces3d": None,          # folded: {v: corners, f: [a, b, c] per face, adj: [face, face] per edge (numbered as edges3d), removed: how many faces are off}, selected and removed in the 3D view
        "frame": None,            # folded: the 4 × 4 from the model file's coordinates to the plan's mm; the removed faces are kept in the file's
        "clip": None,             # plaque: [point, normal] of the plate's front face — the 3D view shows the model in front of it only, and coverage is measured on that
    }


def drawn(p, param, length, count, periodic=False):
    """(positions, scale) the drawn spacing curve `param` gives along `length` (spacing.spaced), or None when the
    spacing is even. Ctx.spaced lays the slices by it; a technique's fit test reads it without a model."""
    if not p.get("spacing_vary"):
        return None
    from ..spacing import spaced
    return spaced(p[param] or [], length, p["spacing_min"], max(p["spacing_max"], p["spacing_min"] + 1e-6),
                  count if p["spacing_fix"] == "count" else None, periodic, MAX_SLICES + 1)   # one past: exactly the cap fits


class Ctx:
    """What a mode gets: the centred mesh, the slicing frame (world axes, centre shifted by `center`), extents,
    coerced params and small helpers. Modes use ctx.ax[i] as axes and ctx.mid + ctx.ax[i]*s as origins."""
    def __init__(self, mesh, params):
        self.mesh = mesh
        self.ax = [e for e in np.eye(3)]
        self.mid = np.asarray(params.get("center") or [0, 0, 0], float)
        self.ext = mesh.extents
        self.sized = np.asarray(mesh.metadata.get("sized_extents", self.ext), float)   # before modify form grew it
        self.span = float(np.linalg.norm(self.ext)) * 2
        self.p = params
        self.errors = []          # mode-level errors (bad parameter combinations)
        self.fixes = []           # … and their one-click fixes
        self.warnings = []        # what the technique left out that was asked for (a note is for what needs no action)
        self.notes_extra = ""     # what the technique wants said in the plan's notes
        self.cover_r = None       # how far across its plane a part counts as covering the surface (plan.coverage); None = a default
        self.cover_skip = None    # triangles (n × 3 × 3, mm) where the parts are not meant to cover the model (folded: the removed faces)
        self.view = view_defaults()  # what the technique hands the 3D view, merged into the plan as is: set ctx.view[key]

    def override(self, key, label, default=0.0):
        return float(dict(self.p[key]).get(label, default))

    def keep(self, slices):
        """Drop slices the user deleted (`skip`), before slots are computed against them."""
        return [s for s in slices if s.label not in set(self.p["skip"])]

    def thickness_of(self, label):
        return self.override("thick", label, self.p["thickness"])

    def spaced(self, param, length, count, periodic=False, unit="mm"):
        """Positions from the drawn spacing curve `param` along `length` (0 at the start), or None when the spacing is
        even: `count` of them with `spacing_fix` = count, else as many as the curve gives (up to MAX_SLICES). What
        it gave goes to the plan, for the graph's ticks and the note about the scale."""
        p = self.p
        got = drawn(p, param, length, count, periodic)
        if got is None:
            return None
        pos, k = got
        self.view["spacing"].append({"param": param, "positions": [round(float(q), 3) for q in pos], "length": float(length), "unit": unit, "scale": round(float(k), 4)})
        if p["spacing_fix"] != "count" and len(pos) > MAX_SLICES:    # more than the cap with model left over: stop, as count_by_thickness does
            self.errors.append(f"the spacing curve lays {MAX_SLICES} slices along {length:.0f} mm of model and does not reach its end — more "
                               f"than can be cut. A model this big is usually a units slip (lifesize, or saved in centimetres): set `size` to "
                               f"the real size, or raise the curve's spacing")
            return []
        if abs(k - 1) > 0.5 and p["spacing_fix"] == "count":
            self.notes_extra = " · ".join(x for x in [self.notes_extra, f"spacing curve ({param}): the count and the drawn spacings disagree — "
                                                      f"the curve is scaled {k:.2f}× to fit {len(pos)}; change the count or the curve"] if x)
        return pos

    def frame(self, label, origin, normal, up_hint=(0, 0, 1)):
        """Slice frame with the user's per-slice edits applied: offset along the normal, tilt/roll about the in-plane
        axes. A plane turns about `pivot` when the 3D view has said where the part's own middle is — without one it
        turns about its frame origin, which for a radial half-slice sits out on the fan axis and swings the part
        across the model instead of tilting it where it stands."""
        M = frame(origin, normal, up_hint)
        M[:3, 3] += M[:3, 2] * self.override("offset", label)
        tilt, roll = self.override("tilt", label), self.override("roll", label)
        if tilt or roll:
            R = rot_about(M[:3, 1], roll) @ rot_about(M[:3, 0], tilt)
            M[:3, :3] = R @ M[:3, :3]
            c = dict(self.p.get("pivot") or {}).get(label)
            if c is not None:
                c = np.asarray(c, float)
                M[:3, 3] = c + R @ (M[:3, 3] - c)
        return M

    def positions(self, length, thicknesses):
        """N slice centres over `length` (centred on 0): one per equal bin, like Slicer's "by count", so the end
        slices sit a half-spacing inside the model where there is still material to cross."""
        n = len(thicknesses)
        return [-length / 2 + length * (i + 0.5) / n for i in range(n)]

    def stacked_positions(self, length, thicknesses, gap=0.0):
        """Centre of each slice = cumulative thickness (+ gap between slices), the stack centred on the model so the
        part of a layer that does not fit is shared by both ends instead of all missing from the top."""
        room = length - 2 * self.p["margin"]; z = 0.0; out = []
        for t in thicknesses:
            if z + t > room + 0.01 * t:                 # as count_by_thickness counts them
                break
            out.append(z + t / 2); z += t + gap
        lo = -room / 2 + (room - max(0.0, z - gap)) / 2
        return [lo + c for c in out]

    def count_by_thickness(self, length, t, gap=0.0, axis=None):
        """Slices that fit along `length` one thickness (+ gap) apart — never more than the count slider allows: a
        metre of paper slices is a wrong setting, and every slice is a section, checks and a part to nest."""
        room = length - 2 * self.p["margin"]
        # a hundredth of a layer short is a layer: 3DBenchy at 300 mm is 239.996 mm tall, 160 layers of 1.5 mm less the
        # last digit of its file, and lost one, with 0.75 mm of the model bare at each end (bug 108)
        n = max(1, int((room + gap + 0.01 * t) // (t + gap)))
        if n > MAX_SLICES:
            # Not capped and carried on: a lifesize model (3.5 m of bear at 3 mm) was cut into the 500 and split over
            # hundreds of sheets, a quarter of an hour before the error could be read (034). Stopped here instead,
            # before a single section is taken, with the scale that holds the cap: a scale, not a size, so it is the
            # same whichever way the model is turned, and measured on the length before thicken / round grew it,
            # which they add again after the scale.
            grown = float(self.ext[axis] - self.sized[axis]) if axis is not None else 0.0
            want = MAX_SLICES * (t + gap) - gap - 0.01 + 2 * self.p["margin"]        # the length that holds MAX_SLICES layers
            f = (want - grown) / (length - grown)
            e = (f"{n} slices of {t:g} mm along {room:.0f} mm of model — more than the {MAX_SLICES} that can be cut. A model "
                 f"this big is usually a units slip (lifesize, or saved in centimetres): set `size` to the real size, "
                 f"or use thicker material, more space, or `count`")
            self.errors.append(e)
            self.fixes.append({"error": e, "options": [{"title": f"scale the model to {f:.0%} ({want:.0f} mm along the stack: {MAX_SLICES} layers)",
                                                        "set": {"scale": round(self.p["scale"] * f, 4)}}]})
            return 0
        return n
