# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Marcel Farres and contributors. https://github.com/marcelfarres/lamina
"""Plaque: the model cut off at a flat back plate, and its slices standing on edge on that plate, held in it by teeth
that go through plate slots. A piece of a slice that does not reach the plate hangs from the slice beside it on
stacked's flat spacers, turned edge-on to whoever looks at the plaque."""
import copy
import itertools
import math
from collections import ChainMap
from dataclasses import dataclass, field, replace
from functools import partial

import numpy as np
import shapely
from shapely.affinity import scale
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import unary_union
from shapely.strtree import STRtree
from . import FIT_SIZE, Param, register
from .connectors import ABC_LOWER, Connectors, Layer, hole_mark, hole_of
from .stacked import Stacked
from ..model import Slice
from ..geometry import as_lines, as_multi, frame, frame_xy, rot_about, to_local, to_world
from ..labels import mark_box, mark_rot
from ..notch import interlock, relief, slot_polygon
from ..plate import SHAPES, plate_shape

BIG = 1e5
_S = {q.name: q for q in Stacked.params}
# stacked's connector settings as the plaque always uses them: flat spacers, three to a floating piece, their slots
# along the plate's normal so the spacer is seen edge-on from the front
FIXED = {"connect": "tab", "placement": "random", "n_points": 3, "dowel_shape": "round", "dowels": [], "lines": [], "spacer_dir": "y"}


@dataclass
class Frame:
    """The plate and the model's place on it."""
    Mp: np.ndarray          # the plate's frame: the model's up as its y, x to the right of someone looking at the plaque
    n_p: np.ndarray         # the plate's normal: out of the plate, toward the front
    up: np.ndarray
    z0: float               # the plate's front face, along n_p
    plate_t: float
    depth: np.ndarray       # every vertex of the model along n_p
    covered: object         # the model in front of the plate: what the slices are asked to cover


@dataclass
class Layout:
    """Where the slices stand, and what the teeth must keep clear of."""
    slices: list
    front: Polygon                                  # the part of each slice's frame in front of the plate (a fan's also outside its hole)
    hub: Polygon                                    # no tooth here
    wall: float                                     # the plate between two neighbours' slots
    clash: dict = field(default_factory=dict)       # crossed: slice → the stretches (from, to) of its foot where a slice of the other family stands
    fams: tuple = ()                                # crossed: the two families
    chain: bool = False                             # a piece that hangs from a neighbour holds the next one in turn (parallel, radial)
    cyclic: bool = False                            # the last slice is the first one's neighbour (a fan)
    ribs: list = field(default_factory=list)        # parallel, splayed: the ribs across the slices that keep them apart and at their angle
    clear: dict = field(default_factory=dict)       # slice → where its ribs stand: no spacer goes there
    spacers: object = None                          # where the spacers of the joins are made: (plaque, ctx, slices, holds, after) → their parts


def core_need(n, t, slot_offset):
    """The least radius of the hole in the middle of a fan of 2n half-slices of thickness t, where their inner corners meet."""
    return (t + slot_offset) / 2 / math.tan(math.pi / (2 * n)) + 0.5


def tooth_reach(n, t, slot_offset, min_feature):
    """How near the centre of a fan of 2n half-slices a tooth may be: its plate slot keeps min_feature from the next."""
    return (t + slot_offset + min_feature) / 2 / math.sin(math.pi / (2 * n)) + 0.5


def across(src, dst, pts, z=0.0):
    """Points (x, y) at height z in frame `src`, as x, y in frame `dst`."""
    return to_local(dst, to_world(src, pts, z))


def upright(sl, Mp, plate_t):
    """How a slice meets the plate: (how far it leans off the plate's normal, in radians; the height in the slice's own frame
    where its foot is cut, on the plate's front face, and for a leaning slice so much higher that the corner on the side it
    leans to stays out of the plate; the frame of its slots: the slice's own x, the plate's normal as y, 0 at the front
    face, on the line where the slice passes the middle of the plate)."""
    n_p, y = Mp[:3, 2], sl.M[:3, 1]; c = float(np.clip(y @ n_p, -1.0, 1.0)); lean = math.acos(c)
    mid = sl.M[:3, 3] + y * float((Mp[:3, 3] - sl.M[:3, 3]) @ n_p) / c    # on the slice, half way through the plate
    front = float((mid - sl.M[:3, 3]) @ y) + plate_t / 2 / c
    if lean < 1e-6 and abs(front) < 1e-6:
        return 0.0, 0.0, sl.M                                           # every layout but the splayed: upright, its 0 at the front face
    return lean, front + sl.thickness / 2 * math.tan(lean), frame_xy(mid + n_p * plate_t / 2, sl.M[:3, 0], n_p)


def rail_room(hr, mf):
    """The model's height one wall rail needs: its own, the way in under it (the drop of half a rail and 2 mm), a margin."""
    return 1.5 * hr + 2.0 + 2 * mf

def say(ctx, text):
    ctx.notes_extra = " · ".join(x for x in [ctx.notes_extra, text] if x)


def hang_floating(pieces, held, need, chain, cyclic=False):
    """Which pieces hang from which: a piece nothing holds hangs from a held piece of the slice before or after it, where the
    two overlap by `need` (mm²) or more. `pieces[i]` are the pieces of slice i, `held[i]` whether each is held. A piece that
    hangs is held for the next to hang from. `chain` is False where neighbours cannot hold one another (a fan's stand at an
    angle, a crossed piece is held by what crosses it). `cyclic`: the last slice and the first are neighbours too. Returns the
    new `held` and {index of the lower slice of a pair: the overlaps}, the last slice being the lower of a cyclic pair."""
    held = [list(h) for h in held]; joins = {}; changed = chain; n = len(pieces)
    while changed:
        changed = False
        for i in range(len(pieces)):
            for j, g in enumerate(pieces[i]):
                if held[i][j]:
                    continue
                for nb in dict.fromkeys(((i - 1) % n, (i + 1) % n) if cyclic and n > 2 else (i - 1, i + 1)):
                    over = [g.intersection(h) for h, ok in zip(pieces[nb], held[nb]) if ok] if 0 <= nb < n else []
                    over = max(over, key=lambda o: o.area, default=None)
                    if over is not None and over.area >= need:
                        held[i][j] = changed = True
                        joins.setdefault(nb if nb == i - 1 or (cyclic and n > 2 and nb == (i - 1) % n) else i, []).append(over)
                        break
    return held, joins


def unheld(slices, plates):
    """The pieces nothing holds once the spacers are in: no tooth in the plate (or hook on a rail: `plates` are their
    labels), and no chain of spacers to a piece that
    has one. `hang_floating` plans the joins on the overlaps; the spacer placer may find no room in one, and the piece
    planned to hang there holds to nothing, with whatever hangs from it (bugs/062). Returns [(slice, piece)]."""
    pieces = [(sl, g) for sl in slices for g in sl.raw.geoms]
    held, at = set(), {}                                        # at: a spacer's world point → the pieces it joins
    for k, (sl, g) in enumerate(pieces):
        for o, c, pt in sl.links:
            if c.intersects(g):
                held.add(k) if o in plates else at.setdefault(tuple(np.round(pt, 3)), []).append(k)
    near = {}
    for ks in at.values():
        for k in ks:
            near.setdefault(k, set()).update(ks)
    todo = list(held)
    while todo:
        for j in near.get(todo.pop(), ()):
            if j not in held:
                held.add(j); todo.append(j)
    return [q for k, q in enumerate(pieces) if k not in held]


def leave_out(lost, extra):
    """Take the pieces in `lost` out of their slices, with the slots and names of the spacers between them and the
    spacers themselves (nothing joins a lost piece to a held one). Returns the spacers that are left."""
    gone = set()
    for sl in {s.label: s for s, _ in lost}.values():
        dead = unary_union([g for s, g in lost if s is sl])
        sl.raw = as_multi(unary_union([g for g in sl.raw.geoms if not dead.contains(g.representative_point())]))
        gone |= {tuple(np.round(pt, 3)) for _, c, pt in sl.links if c.intersects(dead)}
        sl.cuts = [c for c in sl.cuts if not c.intersects(dead)]
        sl.links = [q for q in sl.links if not q[1].intersects(dead)]
        for k in [k for k, c in sl.cutkeys.items() if c.intersects(dead)]:
            del sl.cutkeys[k]; sl.cutnames.pop(k, None)
        sl.marks = [m for m in sl.marks if not dead.contains(Point(m[0], m[1]))]
    return [e for e in extra if tuple(np.round(e.M[:3, 3], 3)) not in gone]


def share_out(joins, need, mf, cyclic=0):
    """A piece in the middle of a chain takes spacers from both sides, and the first pair would spread its three over
    the whole piece and leave the second none. Where two joins share a piece they share it out: one much smaller
    than the other keeps its own area and the big one stays out of it; two of a size take a half each, along the
    longer side — even pairs the low half, odd pairs the high one — so each has one compact area for its three.
    `cyclic` is the number of slices of a fan, whose last join is beside its first. Returns {slice index: [(the area its
    spacers go in, the whole overlap)]}, the area empty where there is no room for a spacer."""
    out = {}
    for i, overs in joins.items():
        near = [c for k in (i - 1, i + 1) for c in joins.get(k % cyclic if cyclic else k, [])]
        for whole in overs:
            g = whole
            for c in [c for c in near if c.intersects(g)]:
                if c.area < g.area / 2:
                    g = g.difference(c.buffer(mf))
                elif c.area <= 2 * g.area:
                    x0, y0, x1, y1 = g.bounds; wide = x1 - x0 >= y1 - y0; xm, ym = (x0 + x1) / 2, (y0 + y1) / 2
                    g = g.intersection(box(*((x0, y0, xm, y1) if wide else (x0, y0, x1, ym)) if i % 2 == 0 else
                                           ((xm, y0, x1, y1) if wide else (x0, ym, x1, y1))))
            out.setdefault(i, []).append((as_multi(g if g.area >= need / 2 else Polygon()), as_multi(whole)))
    return out


def edge_seeds(parts):
    """The first spacer of a floating piece goes at its edge, not its middle: the next two then go as far from it
    and from each other as the piece allows, and the three hold a plane."""
    out = []
    for g in parts:
        c = np.array(g.centroid.coords[0]); xy = np.array(g.exterior.coords)
        far = xy[np.argmax(np.hypot(*(xy - c).T))]
        out.append(tuple(far + (c - far) * min(1.0, 0.3 / max(1e-9, np.hypot(*(c - far))))))   # a hair in from the room's edge
    return out


def size(g):
    return f"{g.bounds[2] - g.bounds[0]:.0f} × {g.bounds[3] - g.bounds[1]:.0f} mm"


def spread(a, b, p, turn, beside):
    """The teeth along a stretch a..b of a slice: [(centre, width)]. Each stretch gets `teeth` teeth or more (one every
    `tooth_spacing`), evenly spread; a tooth beside one of `beside` (from, to) moves clear of it, or is cut narrower."""
    mf = p["min_feature"]; wmin = max(mf, 2.0); tw = p["tooth_width"]; gap = mf + p["slot_offset"]; L = b - a
    n = max(p["teeth"], math.ceil(L / p["tooth_spacing"]) if p["tooth_spacing"] else 0)

    def width(n):                                                  # teeth take half the stretch at most
        return min(tw, L / (2 * n))

    while n > 1 and width(n) < wmin:
        n -= 1
    w = width(n) if n > 1 else min(tw, L)
    spots = []

    def free(c, ww):
        return (a + ww / 2 <= c <= b - ww / 2 and all(c + ww / 2 + gap <= lo or c - ww / 2 - gap >= hi for lo, hi in beside)
                and all(abs(c - c2) >= (ww + w2) / 2 + gap for c2, w2 in spots))

    for c in ([a + L * (i + 0.5 + turn) / n for i in range(n)] if w >= wmin else []):
        for ww in (w, wmin):                                       # narrower before nowhere
            near = sorted((q for lo, hi in beside for q in (lo - gap - ww / 2, hi + gap + ww / 2) if free(q, ww)), key=lambda q: abs(q - c))
            if free(c, ww) or near:
                spots.append((c if free(c, ww) else near[0], ww)); break
    return spots

def rounded(region, r):
    """`region` with its outer corners rounded to radius r, and bumps lower than half of it gone. A part too narrow for
    the radius is not removed, as a plain opening would: it gets half the radius, and so on down."""
    out = region.buffer(-r).buffer(r)
    low = out.buffer(r / 2)                                 # a square corner's sliver ends 0.41 r out; what goes further is a part
    lost = [g for g in as_multi(region.difference(out)).geoms if not g.difference(low).is_empty]
    if not lost:
        return out
    part = unary_union(lost)
    near = part.buffer(r).intersection(region)              # with what it stands on: only its free corners are rounded
    return unary_union([out, (rounded(near, r / 2) if r > 1 else near).intersection(part.buffer(0.01))])


def soften(region, edge, corners, keep):
    """A slice's outline smoothed. `edge`: every corner, inner and outer, gets that radius (the inner ones are the
    outer corners of what is not the slice). `corners`: the outer corners alone. What is nearer to the wall than `keep`
    stays as it was: the hooks are cut there."""
    x0, y0, x1, y1 = region.bounds
    out = region
    if edge > 0:
        frame = box(x0 - 4 * edge, y0 - 4 * edge, x1 + 4 * edge, y1 + 4 * edge)
        inner = frame.difference(rounded(frame.difference(out), edge)).intersection(box(x0, y0, x1, y1))   # without the frame's own rounded corners
        out = rounded(inner, edge)
    if corners > 0:
        out = rounded(out, corners)
    return as_multi(unary_union([out, region.intersection(box(x0 - 1, -1.0, x1 + 1, keep))]))


@register
class Plaque(Stacked):
    name = "plaque"
    title = "Plaque"
    description = ("The model cut off at a flat back plate, its slices standing on edge on the plate: each slice has teeth that go "
                   "through plate slots. `sink` sets how deep the model goes into the plate; what is behind the plate is left out. "
                   "Or, with no plate, upright slices that hang on rails screwed to a wall (`held by`).")
    legend = ("W-1 = the back plate · X-2 / Y-4 in a crossed plaque = the 2nd slice of the X family and the 4th of the Y family, "
              "which half-lap into each other · R-5 = the 5th half-slice of a radial fan, counted round from `angle` · X-3 = the 3rd slice across the plate, counted from the low end (Y- or Z- when the slices "
              "run that way): its teeth go into the row of plate slots under it · X-3a = spacer a between X-3 and X-4, which "
              "holds a piece of one of them that does not reach the plate · W-2 = a rib, across the slices: it goes into "
              "the plate first, and each slice slides down into the rib's slot and the plate")
    params = [
        Param("back", "choice", "-z", "The side of the model that goes against the plate: the plate is square to this axis and the "
              "model sticks out of it the other way", choices=["-z", "+z", "-y", "+y", "-x", "+x"], label="back of the model", section="Plate — the back plate the slices stand on"),
        Param("sink", "number", 0.0, "How far the model goes into the plate (mm), from its rearmost point: 0 = the model only touches "
              "the plate, more = more of its back is cut away. What is behind the plate's front face is left out", 0, 5000, 0.5, unit="mm", label="sink into plate"),
        Param("plate_thickness", "number", 0.0, "Thickness of the back plate's material (mm), which is also how long the teeth are: "
              "they end flush with the back of the plate. With rails: the thickness of one rail layer and of the stand-off spacers. "
              "0 = the same material as the slices", 0, 100, 0.05, unit="mm", label="plate thickness"),
        Param("hold", "choice", "plate", "What holds the slices: plate = a back plate, each slice with teeth through its slots · "
              "rails = comb rails screwed to a wall, for parallel slices that stand upright. Each slice has a hook for every rail: "
              "it goes to the wall half a rail high and drops into place, and gravity keeps it there",
              choices=["plate", "rails"], choice_labels={"plate": "back plate", "rails": "rails on a wall"}, label="held by"),
        Param("rails", "int", 2, "How many rails, spread evenly up the wall", 1, 12, 1, show_if=("hold", "rails")),
        Param("rail_height", "number", 40.0, "How high a rail is (mm). Its top half is a comb with one slot for each slice, and a "
              "slice drops half this height onto it", 10, 300, 1, unit="mm", show_if=("hold", "rails"), label="rail height"),
        Param("standoff", "number", 6.0, "How far a rail stands off the wall (mm): the room for the slices' hooks behind it. It is "
              "made of stand-off spacers cut from the rail's material, so it is rounded to whole ones", 1, 100, 0.5, unit="mm",
              show_if=("hold", "rails"), label="stand-off"),
        Param("rail_layers", "int", 1, "How many sheets make a rail, one on the other: 2 = a rail twice as thick, cut from the same "
              "sheet. The screws go through every layer", 1, 6, 1, show_if=("hold", "rails"), label="rail layers"),
        Param("screw_d", "number", 4.5, "Diameter of the screw holes in the rails and their stand-off spacers (mm). Every hole is midway "
              "between two slices, so no screw is behind a slice. 0 = no holes: the spacers are still made, and you drill the holes "
              "yourself (a stud wall: between two slices, where a stud is)", 0, 20, 0.1, unit="mm", show_if=("hold", "rails"), label="screw hole"),
        Param("screw_spacing", "number", 400.0, "The most distance between two screws along a rail (mm); less for a heavy wall. A screw is "
              "always between two slices: it goes into a wall plug, not into a stud by itself", 50, 3000, 10, unit="mm", show_if=("hold", "rails"), label="screw spacing"),
        Param("slab", "number", 0.0, "A flat slab behind the model, as wide and as high as the model (mm thick): every slice then "
              "runs the full height and reaches every rail. 0 = none: a relief with a solid back needs none", 0, 200, 1, unit="mm",
              show_if=("hold", "rails"), label="slab behind the model"),
        Param("soften_edge", "number", 0.0, "Smooths the outline of each slice (mm): every corner, inner and outer, gets this radius, "
              "and bumps and notches lower than half of it go. A part too narrow for the radius stays, with a smaller one. The hooks "
              "and the edge at the wall do not change. 0 = off", 0, 50, 0.5, unit="mm",
              show_if=("hold", "rails"), label="soften the edge"),
        Param("round_corners", "number", 0.0, "Rounds the outer corners of each slice with this radius (mm). The inner corners stay "
              "as they are. A part too narrow for the radius stays, with a smaller one. The hooks and the edge at the wall do not "
              "change. 0 = off", 0, 50, 0.5, unit="mm",
              show_if=("hold", "rails"), label="round outer corners"),
        Param("plate", "choice", "rounded", "The plate's outline: a shape fitted round the model, or silhouette = the model's own "
              "shadow on the plate, grown by the margin · file = a shape of your own, drawn in an SVG or DXF file",
              choices=SHAPES, choice_labels={"rounded": "rounded rectangle", "file": "file (SVG / DXF)"}, show_if=("hold", "plate"), label="plate shape"),
        Param("plate_file", "file", "", "The plate's outline from an SVG or DXF file: its largest closed shape is the plate, closed shapes "
              "inside it are cut out of the plate (a hanging hole, an ornament). The drawing is fitted round the model, keeping its "
              "proportions; place the model in it with plate scale, mirror, rotation and offset", show_if=("plate", "file"), label="plate file"),
        Param("plate_margin", "number", 20.0, "How far the plate reaches past the model all round (mm)", 0, 500, 1, unit="mm", show_if=("hold", "plate"), label="plate margin"),
        Param("plate_size", "vec2", [0, 0], "The plate's width and height (mm), in place of the fit round the model; 0 = automatic. "
              "One value keeps the shape's proportions", 0, 5000, 1, unit="mm", show_if=("hold", "plate"), label="plate size"),
        Param("plate_offset", "vec2", [0, 0], "Move the plate under the model (mm)", -5000, 5000, 1, unit="mm", show_if=("hold", "plate"), label="plate offset"),
        Param("plate_scale", "number", 100.0, "The plate's size as a percentage of its fit round the model: over 100 leaves more plate "
              "round the model, under 100 lets the model reach past it", 10, 500, 1, unit="", show_if=("hold", "plate"), label="plate scale (%)"),
        Param("plate_mirror", "bool", False, "Turn the plate's outline over, left to right: for a file drawn the other way round", show_if=("hold", "plate"), label="plate mirror"),
        Param("plate_rotation", "number", 0.0, "Turn the plate about its middle (deg)", -180, 180, 1, unit="deg", show_if=("hold", "plate"), label="plate rotation"),
        Param("layout", "choice", "parallel", "How the slices stand on the plate: parallel = side by side, one after another · "
              "splayed = side by side too, but they lean out, more and more toward both ends, like the pages of an open book (`splay`) · "
              "radial = a fan of half-slices round a centre (move it with `center`), their inner ends meeting round a small hole · "
              "crossed = two families at right angles, slotted into each other half way like an egg crate, both standing on the plate: "
              "one goes into the plate first (`first`), the other drops onto it from the front",
              choices=["parallel", "splayed", "radial", "crossed"], section="Slices — how the slices stand on the plate"),
        Param("axis", "choice", "x", "Slice direction (normal of the slices): one of the two axes that lie in the plate", choices=["x", "y", "z"],
              show_if=("layout", ["parallel", "splayed"])),
        Param("splay", "number", 25.0, "Splayed: how far the first and the last slice lean out from square to the plate (deg). The slices "
              "between them lean less, in even steps, and the middle one stands square. The slots in the plate get wider with the "
              "lean, so a steep one needs more space between the slices", 1, 60, 1, unit="deg", show_if=("layout", "splayed"), label="splay angle"),
        Param("ribs", "int", 2, "Ribs that stand on the plate across the slices, with a slot for each slice. They keep the slices apart "
              "and at their angle. Under a slice that does not reach the plate the rib rises to its lower edge and holds it there. "
              "Splayed slices always get them, parallel ones when a slice does not reach the plate. 0 = none", 0, 12, 1,
              show_if=("layout", ["parallel", "splayed"]), label="ribs"),
        Param("rib_height", "number", 20.0, "How far the ribs reach up into the slices (mm): from the plate, or from the lower edge of a "
              "slice that does not reach it. A higher rib holds more exactly. In a low slice the rib is lower too, so only its two "
              "ends can show", 5, 200, 1, unit="mm", show_if=("layout", ["parallel", "splayed"]), label="rib height"),
        Param("planes", "int", 12, "Radial: planes through the centre; each gives two half-slices", 2, 90, 1, show_if=("layout", "radial"), label="radial planes"),
        Param("angle", "number", 0.0, "Radial: turn the whole fan about its centre (deg) · crossed: turn the grid on the plate",
              -90, 90, 1, unit="deg", show_if=("layout", ["radial", "crossed"]), label="rotate layout"),
        Param("nx", "int", 8, "Crossed: slices of the X family (X-1, X-2 …)", 1, 200, 1, show_if=("layout", "crossed"), label="slices, X family"),
        Param("ny", "int", 8, "Crossed: slices of the Y family (Y-1, Y-2 …), square to the X family", 1, 200, 1, show_if=("layout", "crossed"), label="slices, Y family"),
        Param("first", "choice", "x", "Crossed: the family that goes into the plate first. Its slots open to the front, and the other "
              "family drops onto it one slice at a time, its slots open toward the plate. Put the family with fewer slices first "
              "(one long spine, say) and the many slide onto it", choices=["x", "y"], choice_labels={"x": "X family", "y": "Y family"},
              show_if=("layout", "crossed"), label="into the plate first"),
        Param("first_height", "number", 100.0, "Crossed: the height of the family that goes into the plate first, as a percentage "
              "of the model's height above the plate. Its top follows the model's shape, scaled down toward the plate: under 100 "
              "it is a low rail at the back that holds the other family, hardly seen from the front", 5, 100, 1, unit="%",
              show_if=("layout", "crossed"), label="first family height (%)"),
        Param("radius", "number", 0.0, "Radial: the radius of the hole in the middle of the fan, where the half-slices end (mm). "
              "0 = the least that lets them all fit round it; under that least their inner ends collide", 0, 500, 0.5, unit="mm",
              show_if=("layout", "radial"), label="center hole radius"),
        _S["distribution"],
        _S["count"],
        replace(_S["space"], default=3.0),
        _S["shift"],
        _S["surface"],
        Param("teeth", "int", 2, "The fewest teeth for each stretch of a slice that stands on the plate. A slice that meets the plate "
              "in two separate stretches gets this many in each", 2, 20, 1, show_if=("hold", "plate"), label="teeth per stretch", section="Joining — how the slices hold to the plate"),
        Param("tooth_width", "number", 10.0, "How wide a tooth is along its slice (mm); narrower where the stretch is short", 1, 200, 0.5, unit="mm", show_if=("hold", "plate"), label="tooth width"),
        Param("tooth_spacing", "number", 60.0, "The most distance between two teeth (mm): a long stretch gets more teeth than "
              "`teeth`, spread evenly. 0 = `teeth` only", 0, 2000, 1, unit="mm", show_if=("hold", "plate"), label="tooth spacing"),
        Param("floating", "choice", "join", "A piece of a slice that does not reach the plate: join = it hangs from the slice beside "
              "it on three flat spacers, and a piece no neighbour can hold is left out and listed in the notes · keep = nothing is "
              "left out, the piece stays with its error", choices=["join", "keep"], label="floating pieces"),
        replace(_S["dowel_d"], show_if=None, label="spacer width", help="Width of the flat spacers that hold floating pieces (mm)"),
        *[q for q in Stacked.params if q.name.startswith("spacing_")],
    ]
    hidden_common = ("notch_ratio", "notch_factor", "notch_angle", "tilt", "roll", "slot_marks")

    @staticmethod
    def fit_test(p):
        return True                     # its slices' teeth go through plate slots, whatever `connect` holds

    @staticmethod
    def fit(p):
        """The stand-in sunk to its middle: the job's sink is millimetres of its own model (the figure's 40 mm is the
        whole stand-in; 0 leaves a sphere touching the plate at a point, bug 060). Three slices, or 3 x 3. A radial
        fan's teeth fit the plate the same with four planes, and 36 keep every tooth 117 mm from the centre, past the
        stand-in (bug 086): four, and the stand-in grows past their ring. On rails: one rail, no higher than 40 mm (its
        slots fit the same at any height), on a block that holds the rail, its way in and the hook behind it."""
        if p["hold"] == "rails":
            hr, tr = min(p["rail_height"], 40.0), p["plate_thickness"] or p["thickness"]
            deep = max(1, round(p["standoff"] / tr)) * tr + p["rail_layers"] * tr + p["slot_offset"] / 2 + max(2 * p["min_feature"], tr)
            return {"rails": 1, "rail_height": hr, "slab": 0.0, "distribution": "count", "count": 3}, max(rail_room(hr, p["min_feature"]), deep) + 4.0
        room = FIT_SIZE + (2 * max(p["radius"], tooth_reach(4, p["thickness"], p["slot_offset"], p["min_feature"]))
                           if p["layout"] == "radial" else 0.0)
        return {"sink": room / 2, "distribution": "count", "count": min(p["count"], 3), "nx": 3, "ny": 3,
                "planes": min(p["planes"], 4)}, room          # crossed 2 x 2 and 4 x 4 crowd the plate slots at -0.1

    @staticmethod
    def stand_in(p, size):
        """On rails a block: a slice of a sphere is not as high near the wall as a rail and its way in."""
        import trimesh
        return trimesh.creation.box((size,) * 3) if p["hold"] == "rails" else Stacked.stand_in(p, size)

    def build(self, ctx):
        p = ctx.p
        if p["hold"] == "rails":                        # level rails, and the slices hang on them upright
            k = "xyz".index(p["back"][1]); upright = "xyz"[3 - k - (1 if k == 2 else 2)]
            if p["layout"] != "parallel" or p["axis"] != upright:
                e = f"rails hold parallel slices that stand upright: layout parallel, sliced along {upright}"
                ctx.errors.append(e)
                ctx.fixes.append({"error": e, "options": [{"title": f"parallel slices along {upright}", "set": {"layout": "parallel", "axis": upright}},
                                                          {"title": "hold them on a back plate", "set": {"hold": "plate"}}]})
                return []
        fr = self._frame(ctx)
        if fr is None:
            return []
        ctx.view["rods"] = []
        lay = {"splayed": self._splayed, "radial": self._fan, "crossed": self._crossed}.get(p["layout"], self._parallel)(ctx, fr)
        if lay is None:
            return []
        slices = self._sectioned(ctx, lay, fr)
        if not slices:
            return []
        foot = to_local(fr.Mp, ctx.mesh.vertices[fr.depth >= fr.z0 - 1e-9])     # the model in front of the plate, in the plate's x, y
        if p["hold"] == "rails":
            return self._on_rails(ctx, lay, slices, fr, foot)
        try:
            shape, said = plate_shape(p, foot, fr.covered, fr.Mp)
        except ValueError as err:
            e = f"plate file: {err}"
            ctx.errors.append(e)
            ctx.fixes.append({"error": e, "options": [{"title": "use a rounded rectangle", "set": {"plate": "rounded"}}]})
            return []
        say(ctx, said)
        plate = Slice("W-1", "W", fr.Mp, fr.plate_t); plate.raw = as_multi(shape)
        if p["layout"] in ("parallel", "splayed") and p["ribs"]:
            self._ribs(ctx, lay, slices, fr)
        pieces, held = self._teeth(ctx, lay, slices + lay.ribs, plate, shape, fr)
        for rib in reversed(lay.ribs):
            rib.raw = as_multi(unary_union(pieces.pop())); held.pop()
        if not plate.cuts:                              # no slice stands on the plate: there is nothing to hang the rest on
            self._nothing_stands(ctx)
            return []
        slices, extra = self._hang(ctx, lay, slices, pieces, held, fr.plate_t, (plate.label, *(rib.label for rib in lay.ribs)))
        return [plate] + lay.ribs + self.in_order(slices, extra)

    def _on_rails(self, ctx, lay, slices, fr, foot):
        """Rails in place of the plate: comb rails that stand off a wall on spacers, with a slot for every slice, and
        in every slice an L-shaped notch at each rail. The slice goes to the wall half a rail high, the rail passing
        into the foot of the L, and drops: the hook the notch leaves is then behind the rail, and the slice sits in the
        rail's slot. A screw hole goes through rail and spacers midway between two slices. Returns the parts, the rails
        and their spacers first: they go on the wall before any slice."""
        p = ctx.p; mf, so, hr, d = p["min_feature"], p["slot_offset"], p["rail_height"], p["screw_d"]
        tr = fr.plate_t; layers = max(1, round(p["standoff"] / tr)); g = layers * tr      # the stand-off is whole spacers
        nl = p["rail_layers"]                                   # a rail is this many sheets, one on the other
        v0, v1 = g - so / 2, g + nl * tr + so / 2               # the rail in a slice's frame, measured from the wall, with its clearance
        web = max(2 * mf, tr)                                   # what a notch leaves of the slice in front of it
        lift = hr / 2 + 2.0                                     # the way in under a rail: the drop, and 2 mm so the height need not be exact
        # the labels of this build (the Export tab, the assembly key): there is no plate, and nothing here stands in plate slots
        self.legend = ("W-1 = a wall rail, numbered from the lowest rail up; a long rail is made in pieces from left to right, and a rail "
                       "of several layers has a number for each layer, the layer nearest the wall first · W-1a = a stand-off spacer "
                       "of rail W-1, between that rail and the wall at a screw: the letters go from the left screw to the right, and at "
                       "one screw from the wall outward · X-3 = the 3rd slice across the wall, counted from the low end (Y- when the "
                       f"slices run that way) · A slice goes on from above: hold it {lift:g} mm above its place, push it to the wall, "
                       "and let it drop onto the rails")
        y0, y1 = foot[:, 1].min(), foot[:, 1].max()
        n = p["rails"]; pitch = (y1 - y0) / n; each = rail_room(hr, mf)
        if pitch < each:                                        # a rail, and under it the way in of the next one up
            most, plate = int((y1 - y0) // each), {"title": "hold them on a back plate", "set": {"hold": "plate"}}
            lower = math.floor((y1 - y0 - 2.0 - 2 * mf) / 1.5)      # rail_room the other way round: the rail that one fits with
            fits = ([{"title": f"{most} rail{'s' if most > 1 else ''}", "set": {"rails": most}}] if most else
                    [{"title": f"1 rail {lower} mm high", "set": {"rails": 1, "rail_height": float(lower)}}, plate] if lower >= 10 else [plate])
            e = (f"{n} rails {hr:g} mm high do not fit in the {y1 - y0:.0f} mm of the model's height: each needs "
                 f"{each:.0f} mm, its own height and the {lift:g} mm under it where the slice goes on")
            ctx.errors.append(e)
            ctx.fixes.append({"error": e, "options": fits})
            return []

        def flat(z):
            """The frame of a part that lies flat against the wall, its middle z along the plate's normal: x across the wall, y up it."""
            return frame_xy(fr.n_p * z, np.cross(fr.up, fr.n_p), fr.up)

        def span(a, b, lo, hi):
            return box(min(a, b), lo, max(a, b), hi)

        Mr = flat(fr.z0 + g + tr / 2)
        low = [y0 + (i + 0.5) * pitch - hr / 2 for i in range(n)]       # each rail's lower edge, counted from the bottom
        hooked = [[] for _ in low]                              # rail → (where along it, the slice, its notch, the rail's slot, where) of every hook
        pieces, held, thin = [], [], []
        for sl in slices:
            xr = float(to_local(Mr, [sl.M[:3, 3]])[0][0])
            if p["slab"] > 0:                                   # the frame stands `slab` behind the model (_frame): the slab fills that room
                (a, _), (b, _) = across(Mr, sl.M, [(xr, y0), (xr, y1)])
                sl.raw = as_multi(unary_union([sl.raw, span(a, b, 0.0, p["slab"] + 0.01)]))
            if p["soften_edge"] > 0 or p["round_corners"] > 0:
                sl.raw = soften(sl.raw, p["soften_edge"], p["round_corners"], v1 + web)
            parts = list(sl.raw.geoms); has = [False] * len(parts)
            for yb, on in zip(low, hooked):
                (ub, _), (ut, _) = across(Mr, sl.M, [(xr, yb), (xr, yb + hr)])     # the rail's lower and upper edge along the slice
                s = 1.0 if ut > ub else -1.0                    # which way along the slice is up
                top, way = ub + s * hr / 2, ub - s * lift       # the notch's upper end, on the rail's comb, and its lower end

                def whole(part, way=way, ub=ub, s=s):
                    """The piece is whole from the wall to `web` past the rail, over the rail's height and as far under
                    it as the way in goes: a piece that ends there has a step for its way in."""
                    a, _, b, _ = part.bounds
                    return part.buffer(1e-6).covers(span(min(max(way, a), b), ub + s * hr, 0.02, v1 + web))

                k = next((k for k, part in enumerate(parts) if whole(part)), None)
                if k is None:
                    thin.append(sl.label)
                    continue
                notch = [span(way, ub, -1.0, v1), span(way, top, v0, v1)]
                # A round bit leaves the notch's three inside corners round, and the square rail stops short of them:
                # the same relief as every other slot (`back` = down the notch, `side` = across it)
                for u, v, side in ((top, v0, 1.0), (top, v1, -1.0), (way, v1, -1.0)):
                    if rc := relief(np.array([u, v]), np.array([-s if u == top else s, 0.0]), np.array([0.0, side]), p):
                        notch.append(Point(*rc[0]).buffer(rc[1], 16))
                notch = unary_union(notch)
                slot = slot_polygon((xr, yb + hr + 1.0), (xr, yb + hr / 2), sl.thickness + so, p)      # mouth flare and relief as every slot
                pt = tuple(to_world(sl.M, [(ub + s * hr / 2, g + tr / 2)])[0])
                sl.cuts.append(notch); has[k] = True; on.append((xr, sl, notch, slot, pt))
            if any(has):
                sl.travel = tuple(-fr.up)                       # it drops onto the rails
            pieces.append(parts); held.append(has)
        need = math.ceil(v1 + web)
        slab = {"title": f"slab {need} mm behind the model", "set": {"slab": float(need)}}
        if not any(hooked):
            e = (f"nothing hangs on the rails: a slice's hook needs {need} mm of material from the wall, over the "
                 f"{hr:g} mm of each rail, and no slice has that — put a slab behind the model")
            ctx.errors.append(e)
            ctx.fixes.append({"error": e, "options": [slab, {"title": "hold them on a back plate", "set": {"hold": "plate"}}]})
            return []
        if bare := [str(i + 1) for i, on in enumerate(hooked) if not on]:
            w = (f"{len(bare)} of the {n} rails hold no slice and are left out (counted from the bottom: {', '.join(bare)}): no "
                 f"slice has {need} mm of material from the wall there")
            ctx.warnings.append(w); ctx.fixes.append({"error": w, "options": [slab]})
        # A rail longer than the sheet is made in pieces, each ending between two slices and with its own screws: a
        # puzzle joint would carry the wall on its tabs, and a screw could land on it
        longest = (p["sheet"][0] if p["grain"] else max(p["sheet"])) - 2 * p["sheet_margin"] if p["split"] else BIG     # with the grain a part is not turned
        out, rails, screws, edge, loose, widest, made = [], [], 0, max(2 * mf, 3.0), [], 0.0, 0
        runs, last = [], None
        for yb, on in zip(low, hooked):
            if not on:
                continue
            on.sort(key=lambda q: q[0])
            clear = [b[0] - a[0] - (a[1].thickness + b[1].thickness) / 2 - so for a, b in zip(on, on[1:])]     # between two slices
            # ponytail: pieces of as many slices each; slices spaced unevenly can leave one too long, and the sheet split takes it
            k = math.ceil((on[-1][0] - on[0][0] + 4 * edge) / longest) if min(clear, default=0.0) >= 2 * mf + 0.5 else 1
            per = math.ceil(len(on) / k)
            end = edge if k == 1 else min(edge, (min(clear) - 0.5) / 2)     # past a piece's outer slots: two pieces in a row do not touch
            runs += [(yb, on[i:i + per], clear[i:i + per - 1], end) for i in range(0, len(on), per)]
        for yb, on, clear, end in runs:
            made += 1; r = Slice(f"W-{made}", "W", Mr.copy(), tr); rails.append(r.label); out.append(r)
            (xa, a), (xb, b) = on[0][:2], on[-1][:2]
            r.raw = as_multi(box(xa - (a.thickness + so) / 2 - end, yb, xb + (b.thickness + so) / 2 + end, yb + hr))
            if last and last[0] == yb:                          # the next piece of the same rail: the wall joins the two
                pt = tuple(to_world(Mr, [((last[1].raw.bounds[2] + r.raw.bounds[0]) / 2, yb + hr / 2)])[0])
                last[1].links.append((r.label, last[1].raw, pt)); r.links.append((last[1].label, r.raw, pt))
            last = (yb, r)
            for _, sl, notch, slot, pt in on:
                r.cuts.append(slot); r.links.append((sl.label, slot, pt))
                sl.links.append((r.label, notch, pt)); sl.engages.append(r.label)
            # a screw goes midway between two slices where the gap takes its hole and a spacer, in the solid half of the rail
            gaps = [((a[0] + b[0]) / 2, c) for a, b, c in zip(on, on[1:], clear)]
            widest = max([widest, *clear])
            room = [q for q in gaps if q[1] >= d + 2 * mf + 1.0] if hr / 4 - d / 2 >= mf else []
            count = max(2, math.ceil((room[-1][0] - room[0][0]) / p["screw_spacing"]) + 1) if room else 0
            picks = sorted({min(room, key=lambda q, c=c: abs(q[0] - c)) for c in np.linspace(room[0][0], room[-1][0], count)}) if room else []
            if len(picks) < 2:
                loose.append(r.label)
            for j, (c, w) in enumerate(picks):
                hole = Point(c, yb + hr / 4).buffer(d / 2, 24)          # screw hole 0: empty, the spacers alone, to drill by hand
                r.cuts.append(hole)
                side = min(w - 1.0, hr)                         # a spacer fits between the two slices
                for k in range(layers):
                    i = j * layers + k
                    sp = Slice(f"{r.label}{ABC_LOWER[i % len(ABC_LOWER)] * (i // len(ABC_LOWER) + 1)}", "P", flat(fr.z0 + (k + 0.5) * tr), tr)
                    sp.raw = as_multi(box(c - side / 2, yb, c + side / 2, yb + hr)); sp.cuts.append(hole)
                    out.append(sp)
            screws += len(picks)
            for k in range(1, nl):                              # the rail's other layers: the same part again, further from the wall
                made += 1; c = Slice(f"W-{made}", "W", flat(fr.z0 + g + (k + 0.5) * tr), tr)
                c.raw, c.cuts = r.raw, list(r.cuts); out.append(c)
                pt = tuple(to_world(Mr, [((xa + xb) / 2, yb + hr / 2)])[0])
                r.links.append((c.label, r.raw, pt)); c.links.append((r.label, c.raw, pt))      # the screws join the layers
        if loose:                                               # a rail on one screw turns; with no spacer, nothing sets its stand-off
            fit = math.floor(2 * (min(widest - 2 * mf - 1.0, hr / 2 - 2 * mf) - 1e-6)) / 2     # the largest hole that has room, to 0.5 mm
            w = (f"{len(loose)} rail(s) have fewer than two places for a screw ({', '.join(loose)}): a {d:g} mm hole needs "
                 f"{d + 2 * mf + 1:.1f} mm between two slices and a rail {4 * (d / 2 + mf):.0f} mm high, at two places or more")
            ctx.warnings.append(w)
            options = [{"title": f"screw hole {fit:g} mm", "set": {"screw_d": fit}}] if 2 <= fit < d else []
            if hr / 4 - d / 2 >= mf and widest < d + 2 * mf + 1.0:     # the rail is high enough and every gap too narrow: slices further apart make the room
                gap = math.ceil(2 * (d + 2 * mf + 1.0 + so) - 1e-9) / 2
                options.append({"title": f"slices {gap:g} mm apart", "set": {"distribution": "distance", "space": gap}})
            if options:
                ctx.fixes.append({"error": w, "options": options})
        say(ctx, f"{n - len(bare)} rail(s) {hr:g} mm high" + (f" in {len(rails)} pieces" if len(rails) > n - len(bare) else "")
                 + (f", each {nl} layers of {tr:g} mm" if nl > 1 else "") + f", {g:g} mm off the wall"
                 + (f" on {layers} stand-off spacer{'s' if layers > 1 else ''} at each of {screws} " + ("screws" if d > 0 else "places, with no screw holes: "
                    "drill them through a spacer, between two slices") if screws else "")
                 + f"; +{'y' if p['back'][1] == 'z' else 'z'} of the model is up; a slice goes to the wall {lift:g} mm high and drops")
        ctx.view["screws"] = screws                             # the Export tab shares the wall's weight between them
        if thin := sorted(set(thin)):
            w = (f"{len(thin)} slice(s) have no hook at one rail or more: less than {need} mm of material from the wall there "
                 f"({', '.join(thin[:8])}{'…' if len(thin) > 8 else ''})")
            ctx.warnings.append(w); ctx.fixes.append({"error": w, "options": [slab]})
        slices, extra = self._hang(ctx, lay, slices, pieces, held, tr, tuple(rails))
        return out + self.in_order(slices, extra)

    @staticmethod
    def _frame(ctx):
        """The plate's frame and the model's place on it, or None (with the error said) when nothing stands on it."""
        p = ctx.p
        k = "xyz".index(p["back"][1]); ax = "xyz".index(p["axis"])
        n_p = ctx.ax[k] * (1.0 if p["back"][0] == "-" else -1.0)        # the plate's normal: out of the plate, toward the front
        if ax == k and p["layout"] in ("parallel", "splayed"):
            e = f"the slices stand on the plate, so their direction cannot be {p['axis']}, the axis the plate is square to"
            ctx.errors.append(e)
            ctx.fixes.append({"error": e, "options": [{"title": f"slice along {a}", "set": {"axis": a}} for a in "xyz" if a != p["axis"]]})
            return None
        plate_t = p["plate_thickness"] or p["thickness"]
        depth = ctx.mesh.vertices @ n_p
        z0 = float(depth.min()) + p["sink"]                             # the plate's front face
        if z0 >= depth.max() - 1e-6:
            ctx.errors.append(f"sink = {p['sink']:g} mm is the whole depth of the model ({np.ptp(depth):.0f} mm): nothing is left in front of the plate")
            return None
        if p["hold"] == "rails":
            z0 -= p["slab"]                                             # the wall: behind the slab, which fills the room between them
        ctx.view["clip"] = [(n_p * z0).tolist(), n_p.tolist()]
        up = ctx.ax[1] if k == 2 else ctx.ax[2]
        Mp = frame_xy(n_p * (z0 - plate_t / 2), np.cross(up, n_p), up)
        return Frame(Mp, n_p, up, z0, plate_t, depth, ctx.mesh.slice_plane(n_p * z0, n_p))

    @staticmethod
    def _nothing_stands(ctx):
        """The error when no slice reaches the plate with room for a tooth (bugs/060: the cow at sink 0 touches its
        plate with one hoof), and the settings that give the model a footprint: sunk half its depth, with its back as
        it is and with the side it is thinnest across, which turns its biggest outline to the front."""
        p = ctx.p; k = "xyz".index(p["back"][1])
        depth = [float(np.ptp(ctx.mesh.vertices @ a)) for a in ctx.ax]
        e = (f"nothing stands on the plate: at sink {p['sink']:g} mm no slice reaches it with room for a tooth, so every slice "
             f"would float — sink the model further into the plate, or put another side of it against the plate")
        opts = []
        for j in dict.fromkeys((int(np.argmin(depth)), k)):  # ponytail: half the depth, a relief cut through the middle; the least sink that stands would keep more
            back = p["back"][0] + "xyz"[j]; sink = float(round(depth[j] / 2))
            s = {"back": back, "sink": sink} if j != k else {"sink": sink}
            if p["layout"] in ("parallel", "splayed") and p["axis"] == "xyz"[j]:     # the slices cannot run along the plate's normal: across the model's length
                s["axis"] = "xyz"[max((a for a in range(3) if a != j), key=lambda a: depth[a])]
            opts.append({"title": (f"back of the model {back}, sink {sink:g} mm" if j != k else f"sink {sink:g} mm"), "set": s})
        ctx.errors.append(e)
        ctx.fixes.append({"error": e, "options": opts})

    def _parallel(self, ctx, fr):
        p = ctx.p; ax = "xyz".index(p["axis"]); normal = ctx.ax[ax]
        labels, pos, th, drawn = self.planes(ctx, ax)
        slices = []
        for lab, z, tk in zip(labels, pos, th):
            o = ctx.mid + normal * (z + ctx.override("offset", lab))
            slices.append(Layer(lab, "S", frame(o + fr.n_p * (fr.z0 - o @ fr.n_p), normal, up_hint=fr.n_p), tk))   # local y = height above the plate
        ctx.cover_r = self.cover_r(ctx, pos, drawn, ctx.ext[ax], len(slices))
        return Layout(slices, box(-BIG, 0, BIG, BIG), Polygon(), (min(np.diff(pos)) if len(pos) > 1 else BIG) - (p["thickness"] + p["slot_offset"]),
                      chain=True, spacers=Plaque._flat_spacers)

    def _splayed(self, ctx, fr):
        """Slices side by side, leaning: every plane goes through one line behind the plate, so no two meet in front of it.
        The first and the last, at their full lean, just touch the model's sides: over a base wider than all above it they
        stand at its edges, and further out where the model hangs over more than the lean reaches. The slices' places are
        read as angles round the line: even spacing gives even steps of lean, `space` apart in the middle and a little more
        toward the ends. The line is each slice's local x, and local y the distance from it: a point of one slice lies
        opposite the same (x, y) of the next, as the spacers need."""
        p = ctx.p; ax = "xyz".index(p["axis"]); normal = ctx.ax[ax]; top = math.radians(p["splay"])
        side, lean = fr.covered.vertices @ normal, (fr.covered.vertices @ fr.n_p - fr.z0) * math.tan(top)
        lo, hi = float((side + lean).min()), float((side - lean).max())
        if hi - lo < 4 * p["thickness"]:                                # a point, or a model that opens like the slices: its whole width
            lo, hi = float(ctx.mid @ normal) - ctx.ext[ax] / 2, float(ctx.mid @ normal) + ctx.ext[ax] / 2
        length = (hi - lo) * top / math.tan(top)                        # the stretch from foot to foot as an arc round the line
        labels, pos, th, drawn = self.planes(ctx, ax, length)
        if not len(pos):
            return None
        half = max(float(np.abs(pos).max()), 1e-6)
        deep = (hi - lo) * half / length / math.tan(top)                # the line, this far behind the plate's front face
        line = ctx.mid + normal * ((lo + hi) / 2 - ctx.mid @ normal) + fr.n_p * (fr.z0 - deep - ctx.mid @ fr.n_p)
        slices, feet, wide = [], [], 0.0
        for lab, z, tk in zip(labels, pos, th):
            a = float(np.clip((z + ctx.override("offset", lab)) / half * top, -math.radians(80), math.radians(80)))
            slices.append(Layer(lab, "S", frame(line, normal * math.cos(a) - fr.n_p * math.sin(a), up_hint=fr.n_p * math.cos(a) + normal * math.sin(a)), tk))
            feet.append(deep * math.tan(a)); wide = max(wide, tk / math.cos(a) + fr.plate_t * math.tan(abs(a)) + p["slot_offset"])
        tall = float(fr.depth.max()) - fr.z0
        ctx.cover_r = self.cover_r(ctx, pos, drawn, length, len(slices)) * (1 + tall / 2 / deep)      # the gaps open with the height: as wide as half way up
        return Layout(slices, box(-BIG, 0, BIG, BIG), Polygon(), (min(np.diff(sorted(feet))) if len(feet) > 1 else BIG) - wide,
                      chain=True, spacers=partial(Plaque._fan_spacers, out=1))

    def _ribs(self, ctx, lay, slices, fr):
        """Ribs across the slices, the spine that keeps them apart and at their angle. A rib is square to every slice (the
        splayed ones stand round a line, and it is square to that), so all its slots are cut straight through. It reaches
        `rib_height` up into each slice, less into a low one: from the plate, or from the slice's lower edge where that is
        higher. The two go half into each other, along the slice's own lean; a slice that only begins above the middle
        stands with its lower edge in the slot, and is not cut. Where slices are too low or begin too high the rib is made
        in pieces. Parallel slices that all reach the plate stand square in its slots and need none."""
        p = ctx.p; mf, so, n = p["min_feature"], p["slot_offset"], p["ribs"]; end = max(2 * mf, 3.0)
        feet = {s.label: upright(s, fr.Mp, fr.plate_t)[1] for s in slices}
        stand = [s.raw.intersects(LineString([(-BIG, feet[s.label] + 0.05), (BIG, feet[s.label] + 0.05)])) for s in slices]
        if not any(stand) or (p["layout"] == "parallel" and all(stand)):
            return                                                      # nothing on the plate: said by build
        O = slices[0].M[:3, 3]; along = slices[0].M[:3, 0]              # a point of the line, and the way it runs
        reach = (float(fr.depth.max()) - fr.z0) / 2                     # ponytail: a rib rises to a slice up to half the model's height, above that it would be a wall in the open

        def grip(sl, u, w=0.0):
            """How a rib in a slot w wide holds the slice at u: (how high its slot opens, where the slot ends, over the
            slice's foot), or None; and how low the slice comes in the rib's way (BIG: it is not there)."""
            y = feet[sl.label]; low = BIG; ends = []
            if w and not (way := sl.raw.intersection(box(u - w / 2, y, u + w / 2, BIG))).is_empty:
                low = way.bounds[1] - y
            for x in ((u - w / 2 - mf, u, u + w / 2 + mf) if w else (u,)):      # whole beside the slot too
                up = LineString([(x, y), (x, BIG)]).intersection(sl.raw)
                if up.is_empty:
                    return None, low
                ends.append(min((g.bounds[1] - y, g.bounds[3] - y) for g in as_lines(up).geoms))
            begins = max(q[0] for q in ends)
            into = min(p["rib_height"] / float(sl.M[:3, 1] @ fr.n_p), 0.6 * (min(q[1] for q in ends) - begins)); top = begins + into
            return ((top, max(top / 2, low - so / 2)) if into >= max(4.0, 2 * mf) and begins <= reach else None), low

        # where the ribs go: the stretch where at least half as many slices are held as at the best place, in n parts; in
        # the middle half of each part the place that holds the most, nearest its middle
        spans = [s.raw.bounds for s in slices if not s.raw.is_empty]
        us = np.linspace(min(q[0] for q in spans), max(q[2] for q in spans), 41)[1:-1]
        many = np.array([sum(grip(sl, u)[0] is not None for sl in slices) for u in us])
        a, b = us[many >= many.max() / 2][[0, -1]]
        for j in range(n if many.max() > 1 else 0):
            mid = a + (j + 0.5) * (b - a) / n; near = np.abs(us - mid) <= max((b - a) / n / 4, us[1] - us[0])
            good = us[near & (many == many[near].max())]; u = float(good[np.argmin(np.abs(good - mid))])
            t = ctx.thickness_of(f"W-{len(lay.ribs) + 2}"); w = t + so
            M = frame_xy(O + along * u + fr.n_p * (fr.z0 - O @ fr.n_p), np.cross(along, fr.n_p), fr.n_p)      # x across the slices, y = height over the plate
            runs, run, bare = [], [], []                                # bare: what stands beside a rib with no slot in it
            for sl in slices:
                held, low = grip(sl, u, w)
                if held:
                    run.append((sl, *held))
                    continue
                if low < BIG:
                    bare.append((sl, low))
                runs.append(run); run = []
            runs.append(run)
            for run in runs:
                if len(run) < 2:
                    continue
                rib = Layer(f"W-{len(lay.ribs) + 2}", "W", M.copy(), t); rib.travel = tuple(-fr.n_p)

                def at(sl, y, side=0.0, M=M, u=u):                      # a point of the slice at the rib, `side` off its middle, in the rib's frame
                    return to_local(M, to_world(sl.M, [(u, y)], side))[0]

                def right(sl, M=M):                                     # which face of the slice looks to the rib's +x
                    return 1.0 if sl.M[:3, 2] @ M[:3, 0] > 0 else -1.0

                def wall(sl, top, d, bare=bare, at=at, right=right):        # how far the rib goes past its last slice: to `end`, or clear of a slice beside it
                    own = (sl.thickness + so) / 2; room = [end]
                    for o, low in ((o, low) for o, low in bare if low < top + mf):
                        gap = [d * (at(o, feet[o.label] + v)[0] - at(sl, feet[sl.label] + v)[0]) for v in (min(low, top), top)]    # where that slice is
                        if min(gap) > 0:
                            room.append(min(gap) * float(sl.M[:3, 1] @ fr.n_p) - own - o.thickness / 2 - so - 0.2)
                    return d * right(sl) * (own + max(min(room), 0.0))

                run.sort(key=lambda q: at(q[0], feet[q[0].label])[0])
                (s0, t0, _), (s1, t1, _) = run[0], run[-1]
                e0, e1 = wall(s0, t0, -1), wall(s1, t1, 1)
                y0, y1 = feet[s0.label], feet[s1.label]
                # each wall between two slots ends flat, at the higher of the two: run from one to the other, its top was a
                # point that breaks where the slices begin at very different heights. It stands clear between them
                walls = [max(feet[a.label] + ta, feet[b.label] + tb) for (a, ta, _), (b, tb, _) in itertools.pairwise(run)]
                tops = [tuple(at(s0, y0 + t0, e0)), tuple(at(s0, y0 + t0)),
                        *[tuple(at(sl, y)) for (a, b), y in zip(itertools.pairwise(run), walls) for sl in (a[0], b[0])],
                        tuple(at(s1, y1 + t1)), tuple(at(s1, y1 + t1, e1))]
                lo, hi = at(s0, y0, e0)[0], at(s1, y1, e1)[0]
                rib.raw = as_multi(Polygon([(lo, 0.0), *tops, (hi, 0.0)]).buffer(0).intersection(box(-BIG, 0.0, BIG, BIG)))
                tall = float(rib.raw.bounds[3])
                for (sl, top, meet), beside in zip(run, map(max, [0.0, *walls], [*walls, 0.0])):
                    y = feet[sl.label]; half = y + meet; pt = tuple(to_world(sl.M, [(u, half)])[0])
                    if meet == top / 2:
                        mine = slot_polygon((u, y - 1.0), (u, half), w, p)                                      # open to the plate
                        sl.cuts.append(mine)
                    else:
                        mine = box(u - w / 2, half, u + w / 2, y + top)                                         # what of it is in the rib's slot
                    slot = slot_polygon(at(sl, y + top + tall), at(sl, half), sl.thickness + so, p)             # open to the front, past a rib that rises beside it
                    sl.links.append((rib.label, mine, pt)); sl.engages.append(rib.label)
                    rib.cuts.append(slot); rib.links.append((sl.label, slot, pt)); rib.engages.append(sl.label)
                    sl.slot_dirs[rib.label], rib.slot_dirs[sl.label] = tuple(-sl.M[:3, 1]), tuple(sl.M[:3, 1])
                    sl.travel = tuple(-sl.M[:3, 1])                     # down its own lean, onto the ribs and into the plate
                    lay.clash.setdefault(sl.label, []).append((u - w / 2, u + w / 2))
                    lay.clear.setdefault(sl.label, []).append(box(u - p["thickness"] - p["dowel_d"], -BIG, u + p["thickness"] + p["dowel_d"], max(y + top, beside) + mf))
                lay.ribs.append(rib)
        free = [s.label for s in slices if s.label not in lay.clash]
        if free and p["layout"] == "splayed":
            w = (f"{len(free)} slice(s) stand in no rib, and nothing holds their lean ({', '.join(free[:8])}{'…' if len(free) > 8 else ''}): "
                 f"they are too low or too short where the ribs stand")
            ctx.warnings.append(w)
            ctx.fixes.append({"error": w, "options": [{"title": f"{n + 1} ribs", "set": {"ribs": n + 1}},
                                                      {"title": f"splay angle {max(5, round(p['splay'] * 0.7))}°", "set": {"splay": float(max(5, round(p["splay"] * 0.7)))}}]})
    @staticmethod
    def _fan(ctx, fr):
        # 2 × planes half-slices, 180 / planes apart. Their inner corners meet where the chord between two
        # neighbours is one slice wide, and their plate slots keep a wall between them a little further out.
        p = ctx.p; n = p["planes"]
        # the planes' angles over half a turn: evenly, or as the spacing curve draws them (read in degrees, as radial's)
        drawn = ctx.spaced("spacing_curve", 180.0, n, periodic=True, unit="deg")
        turns = [180.0 * j / n for j in range(n)] if drawn is None else sorted(float(q) for q in drawn)
        n = len(turns)
        if not n:
            return None
        gaps = np.diff(turns + [turns[0] + 180.0])
        n_tight = 180.0 / float(gaps.min())                             # as many planes as would be this close all round: what the hole must fit
        least = core_need(n_tight, p["thickness"], p["slot_offset"])
        r = p["radius"] or least
        if r < least - 1e-6:
            e = f"radius = {r:g} mm: {2 * n} half-slices of {p['thickness']:g} mm need a hole of at least {least:.1f} mm radius, or their inner ends collide"
            ctx.errors.append(e)
            ctx.fixes.append({"error": e, "options": [{"title": f"radius {math.ceil(least * 2) / 2:g} mm", "set": {"radius": math.ceil(least * 2) / 2}},
                                                      {"title": "radius automatic", "set": {"radius": 0}}]})
            return None
        c = ctx.mid + fr.n_p * (fr.z0 - ctx.mid @ fr.n_p)               # the fan's centre, on the plate's front face
        slices = []
        for j in range(2 * n):
            a = math.radians(p["angle"] + turns[j % n] + 180.0 * (j // n))
            d = fr.Mp[:3, 0] * math.cos(a) + fr.Mp[:3, 1] * math.sin(a)   # the way this half-slice points: its local x
            lab = f"R-{j + 1}"
            slices.append(Layer(lab, "R", frame(c, np.cross(d, fr.n_p), up_hint=fr.n_p), ctx.thickness_of(lab)))
        hub = Point(*to_local(fr.Mp, [c])[0]).buffer(tooth_reach(n_tight, p["thickness"], p["slot_offset"], p["min_feature"]), 64)   # no tooth nearer the centre than this
        return Layout(slices, box(r, 0, BIG, BIG), hub, 0.0, chain=True, cyclic=True, spacers=Plaque._fan_spacers)

    @staticmethod
    def _crossed(ctx, fr):
        # Two families along the plate's own two directions, turned by `angle`. The one `first` names goes into the
        # plate first; the other drops onto it from the front, so its slots open toward the plate and the first one's away.
        p = ctx.p; slot_w = p["thickness"] + p["slot_offset"]
        R = rot_about(fr.n_p, p["angle"]); front = box(-BIG, 0, BIG, BIG)
        fams = []
        for name, e, n in (("X", R @ fr.Mp[:3, 0], p["nx"]), ("Y", R @ fr.Mp[:3, 1], p["ny"])):
            reach = (fr.covered.vertices - ctx.mid) @ e
            L = float(np.ptp(reach)); c = float(reach.min() + reach.max()) / 2
            fam = []
            drawn = ctx.spaced("spacing_curve", L, n)                   # one curve, read along each family's own direction
            for j, s in enumerate(ctx.positions(L, [p["thickness"]] * n) if drawn is None else [-L / 2 + q for q in drawn]):
                lab = f"{name}-{j + 1}"
                o = ctx.mid + e * (c + s + ctx.override("offset", lab))
                fam.append(Layer(lab, name, frame(o + fr.n_p * (fr.z0 - o @ fr.n_p), e, up_hint=fr.n_p), ctx.thickness_of(lab), clip=as_multi(front)))
            fams.append(ctx.keep(fam))
        if p["first"] == "y":
            fams.reverse()
        for sl in fams[0] + fams[1]:
            sl.travel = tuple(-fr.n_p)                                  # its teeth go into the plate: it can only move toward it
        # The family that drops on has its slots open at the plate: its teeth keep clear of where the first one stands.
        # The first family is whole down to the plate where they cross, so its teeth go under the crossings.
        clash = {sl.label: [(x - slot_w / 2, x + slot_w / 2) for x in (float((o.M[:3, 3] - sl.M[:3, 3]) @ sl.M[:3, 0]) for o in fams[0])]
                 for sl in fams[1]}
        ctx.cover_r = max(ctx.ext) / max(1, min(p["nx"], p["ny"])) / 2 + p["thickness"]
        return Layout(fams[0] + fams[1], front, Polygon(), BIG, clash, tuple(fams))     # in the order they go in: the build steps

    def _sectioned(self, ctx, lay, fr):
        """The layout's slices cut to the model in front of the plate, those left with nothing dropped, a crossed pair's slots notched."""
        slices = ctx.keep(lay.slices)
        self.profiles(ctx, slices)
        for sl in slices:
            sl.raw = as_multi(sl.raw.intersection(lay.front))
            if foot := upright(sl, fr.Mp, fr.plate_t)[1]:
                sl.raw = as_multi(sl.raw.intersection(box(-BIG, foot, BIG, BIG)))
        if lay.fams and ctx.p["first_height"] < 100:
            for sl in lay.fams[0]:                      # the first family's top follows the model, scaled down toward the plate
                sl.raw = as_multi(sl.raw.intersection(scale(sl.raw, 1.0, ctx.p["first_height"] / 100, origin=(0, 0))))
                sl.clip = sl.raw                        # its half-laps only as deep as it is high
        slices = [s for s in slices if not s.raw.is_empty]
        if slices and lay.fams:
            interlock([s for s in lay.fams[0] if s in slices], [s for s in lay.fams[1] if s in slices], ctx, a_open=tuple(fr.n_p), b_open=tuple(-fr.n_p))
        return slices

    def _teeth(self, ctx, lay, slices, plate, shape, fr):
        """The teeth of every piece that stands on the plate, in every stretch where it does: each piece with its teeth
        added, and whether each is held (by its teeth, or in a crossed plaque by a slice of the other family slotted through it).
        Two neighbours' slots side by side leave a wall of plate as wide as the gap between the slices. Up to twice
        the min feature that is a thin strip a tooth long, so every second slice's teeth sit a quarter step along,
        beside the gaps of the slice before; under the min feature it is no wall, and a tooth still beside one of
        the slice before is moved clear of it."""
        p = ctx.p; mf = p["min_feature"]
        close, tight = lay.wall <= 2 * mf, lay.wall < mf and p["layout"] != "radial"
        rim = shape.buffer(-mf).difference(lay.hub)                     # a tooth keeps a wall from the plate's edge
        ribs = {rib.label for rib in lay.ribs}                          # two of them hold a piece that has no foot
        pieces, held, short, owner, prev = [], [], [], [], []           # prev: the tooth spans of the slice before
        for i, sl in enumerate(slices):
            mine, has, here = [], [], []
            for g in sl.raw.geoms:
                tt = self.teeth(p, sl, g, rim, fr.Mp, fr.plate_t, (0.25 if i % 2 else -0.25) if close else 0.0,
                                (prev if tight and i and slices[i - 1].group == sl.group else []) + lay.clash.get(sl.label, []), short)
                here += [(t[0].bounds[0], t[0].bounds[2]) for t in tt]
                for tooth, slot, pt in tt:
                    sl.links.append((plate.label, tooth, pt)); plate.links.append((sl.label, slot, pt))
                    plate.cuts.append(slot); owner.append(sl.label)
                mine.append(unary_union([g, *[t[0] for t in tt]]) if tt else g); has.append(bool(tt) or any(g.intersects(c) for c in sl.cuts) or sum(g.intersects(c) for o, c, _ in sl.links if o in ribs) > 1)
            if here:
                sl.engages.append(plate.label)          # its teeth go into the plate's slots: it stands on the plate, crossed or not
            pieces.append(mine); held.append(has); prev = here
        if short:
            say(ctx, f"{len(short)} stretch(es) on the plate too short for {p['teeth']} teeth, "
                     f"given fewer ({', '.join(sorted(set(short))[:8])}): a narrower tooth width fits more")
        if msg := self.walls(plate.cuts, owner, mf):
            ctx.errors.append(msg)
        return pieces, held

    def _hang(self, ctx, lay, slices, pieces, held, plate_t, plates):
        """Floating pieces: each hangs from a piece beside it that is held, by the plate (or a rail: `plates` are their
        labels) or by its own neighbour, on spacers that the layout puts in the overlap. Returns the slices with their
        pieces and the spacers."""
        p = ctx.p; mf = p["min_feature"]; n = len(slices)
        base = "a rail" if p["hold"] == "rails" else "the plate"
        need = (p["dowel_d"] + 2 * mf) ** 2                             # an overlap with room for a spacer and its walls
        held, joins = hang_floating(pieces, held, need, lay.chain, lay.cyclic)
        joined = sum(len(v) for v in joins.values())
        holds = {slices[i].label: gs for i, gs in share_out(joins, need, mf, n * lay.cyclic).items()}   # slice → where its spacers go
        after = {sl.label: slices[(i + 1) % n].label for i, sl in enumerate(slices)}     # the slice a spacer from this one goes to
        for lab, gs in holds.items():
            ribs = unary_union([q for o in (lab, after[lab]) for q in lay.clear.get(o, [])])
            holds[lab] = [(as_multi(g.difference(ribs)), as_multi(w.difference(ribs))) for g, w in gs if not w.difference(ribs).is_empty]
        loose = [(sl.label, g) for sl, gs, hs in zip(slices, pieces, held) for g, ok in zip(gs, hs) if not ok]
        join = p["floating"] == "join"
        if join:
            pieces = [[g for g, ok in zip(gs, hs) if ok] for gs, hs in zip(pieces, held)]
        for sl, gs in zip(slices, pieces):
            sl.raw = as_multi(unary_union(gs)) if gs else as_multi(Polygon())
        slices = [s for s in slices if not s.raw.is_empty]
        slices, extra, lost = self._place_spacers(ctx, lay, slices, holds, after, plates) if holds else (slices, [], [])
        if lost and join:                                               # a join with no room for a spacer holds nothing
            extra = leave_out(lost, extra)
            loose += [(sl.label, g) for sl, g in lost]; joined -= len(lost)
            slices = [s for s in slices if not s.raw.is_empty]
        if loose and join:
            say(ctx, f"{len(loose)} floating piece(s) left out, no slice beside them can hold them: "
                     + ", ".join(f"{lab} ({size(g)})" for lab, g in loose[:12]) + ("…" if len(loose) > 12 else ""))
            by = {s.label: s for s in slices}                           # a piece big enough to matter is lost: the slice says so, not only the plan's notes
            for lab, g in loose:
                x0, y0, x1, y1 = g.bounds
                if lab in by and max(x1 - x0, y1 - y0) >= p["min_part"]:
                    by[lab].warnings.append(f"a piece of this slice ({size(g)}) is left out: it does not reach {base} and no slice beside it can hold it")
        if joined:
            say(ctx, f"{joined} floating piece(s) hang from the slice beside them on spacers")
        # A hanging piece on fewer than three spacers can turn or tilt on them. It is said on its slice, where the
        # person looks for what is wrong with a part, and once in the notes with every slice it concerns.
        few = []
        for sl in slices:
            for g in sl.raw.geoms if holds else []:
                n = sum(g.intersects(c) for c in sl.cuts)
                hooked = any(o in plates and c.intersects(g) for o, c, _ in sl.links)
                if g.bounds[1] > -plate_t / 2 and not hooked and 0 < n < 3:   # no tooth and no hook: it hangs
                    few.append(sl.label)
                    sl.warnings.append(f"a hanging piece of this slice has room for {n} spacer{'s' if n > 1 else ''}, not 3, and may turn or tilt: "
                                       f"use fewer slices or thinner material, or a smaller spacer width")
        few = sorted(set(few))
        if few:
            say(ctx, f"{len(few)} floating piece(s) had room for fewer than 3 spacers and may turn or tilt "
                     f"({', '.join(few[:8])}{'…' if len(few) > 8 else ''}): fewer slices or thinner material give them room, "
                     f"and so does a smaller spacer width")
        return slices, extra

    def _place_spacers(self, ctx, lay, slices, holds, after, plates):
        """The spacers of the joins in `holds`, and the pieces they leave unheld. Each join has a share of its overlap, so that
        neighbours leave each other room. A thin frame between three neighbours is shared out into bits too small for any
        spacer, and what hangs beyond it is lost with it (3DBenchy: the cabin's roof and the bow). Then the joins that got
        none are given their whole overlap, in a second try that counts if it holds more."""
        def lay_out(slices, areas):
            extra = lay.spacers(self, ctx, slices, areas, after)
            return slices, extra, unheld(slices, plates)

        fresh, said = copy.deepcopy(slices), ctx.notes_extra
        first = lay_out(slices, {lab: [g for g, _ in gs if not g.is_empty] for lab, gs in holds.items()})
        cuts = {s.label: unary_union(s.cuts) for s in slices}
        bare = {(lab, k) for lab, gs in holds.items() for k, (g, _) in enumerate(gs) if not cuts[lab].intersects(g)}
        if not first[2] or not bare:
            return first
        notes, ctx.notes_extra = ctx.notes_extra, said
        second = lay_out(fresh, {lab: [w if (lab, k) in bare else g for k, (g, w) in enumerate(gs)] for lab, gs in holds.items()})
        if sum(g.area for _, g in second[2]) < sum(g.area for _, g in first[2]):
            return second
        ctx.notes_extra = notes
        return first

    def _flat_spacers(self, ctx, slices, holds, after):
        """The parallel layout's spacers: stacked's connector placer, given the areas to hold."""
        # read through, not copied: a copy reads every setting, and then no later slice could take these parts as they are (plan.Params)
        return Connectors(ctx, slices, settings=ChainMap({}, FIXED, ctx.p), islands=lambda a, b: holds.get(a.label, []), seeds=edge_seeds,
                          side_step=0.0, typed=False).run()             # side_step 0: two joins that share a piece share its area out, so a spacer goes where it is put

    def _fan_spacers(self, ctx, slices, holds, after, out=0):
        """A fan's spacers, edge-on, and a splayed layout's: `out` is the local axis that leads away from the line the slices
        stand round (a fan's x, a splayed slice's y), r the distance along it and h the place along the line. Slice a and the next slice b stand alpha apart about the axis, so a point (r, h) of a lies
        opposite the same (r, h) of b. A spacer there is a flat part square to the plate, across the chord between the two
        mid-planes (2 r sin(alpha / 2) long), through a slot in each slice that is slanted alpha / 2 off square. Up to three
        go in each area: the first by its edge, each next as far from those as the area allows."""
        p = ctx.p; mf = p["min_feature"]; d = p["dowel_d"]; t = p["thickness"]; so = p["slot_offset"]
        by = {s.label: s for s in slices}; at = {s.label: i for i, s in enumerate(slices)}

        def rh(q):                                                      # (x, y) of a slice as (r, h), and back
            return tuple(q) if out == 0 else tuple(q)[::-1]

        def cut(r0, h0, r1, h1):
            return box(*rh((r0, h0)), *rh((r1, h1)))

        extra, named, wide, tilt = [], {}, 0, 0.0
        for a in slices:
            for area in holds.get(a.label, []):
                b = by[after[a.label]]
                alpha = math.acos(float(np.clip(a.M[:3, out] @ b.M[:3, out], -1, 1))); half = alpha / 2     # the real angle: a spacing curve makes it uneven
                k = 1 / math.cos(half); tabs = (a.thickness + b.thickness) / 2 * k                       # what the two slices take of the chord, to each side
                for s in (a, b):
                    if s.inner is None:
                        s.inner = s.raw.buffer(-mf)
                # room: where both pieces keep a full wall, and the chord is longer than the slices take of it
                room = area.intersection(a.inner).intersection(b.inner).intersection(cut((a.thickness + b.thickness) / (2 * math.sin(alpha)), -BIG, BIG, BIG))
                if room.is_empty:
                    continue
                x0, y0, x1, y1 = room.bounds; step = max(d / 4, math.sqrt(room.area) / 20)
                grid = np.stack(np.meshgrid(np.arange(x0, x1, step), np.arange(y0, y1, step)), -1).reshape(-1, 2)   # ponytail: a grid of candidate centres, a finer step if a tight area is missed
                q = [rh(c) for c in grid[shapely.contains_xy(room, grid[:, 0], grid[:, 1])]]
                seed = rh(edge_seeds([max(as_multi(room).geoms, key=lambda g: g.area)])[0])

                def spot(r, h, half=half, tabs=tabs, k=k, a=a, b=b):
                    """(the spacer's body length, its tab's width, its slot in a, its slot in b) at (r, h)."""
                    body = (2 * r - t) * math.sin(half) - tabs      # to the nearer face of each slice: its shoulders are flat, the slices are not
                    tw = d if body <= mf else 0.6 * d
                    return body, tw, [cut(r - w / 2, h - (tw + so) / 2, r + w / 2, h + (tw + so) / 2)
                                      for w in (t * k + s.thickness * math.tan(half) + so for s in (a, b))]

                mine = []
                while q and len(mine) < FIXED["n_points"]:
                    q.sort(key=lambda c, mine=mine, seed=seed: -min(math.dist(c, m) for m in mine) if mine else math.dist(c, seed))
                    while q:
                        r, h = q.pop(0)
                        body, tw, (ga, gb) = spot(r, h)
                        if all(s.inner.contains(g) and all(g.distance(c) >= mf for c in s.cuts) for s, g in ((a, ga), (b, gb))):
                            break
                    else:
                        break
                    mine.append((r, h))
                    pa, pb = to_world(a.M, [rh((r, h))])[0], to_world(b.M, [rh((r, h))])[0]
                    mid = (pa + pb) / 2; n = named.get(a.label, 0); named[a.label] = n + 1
                    name = f"{a.label}{ABC_LOWER[n % len(ABC_LOWER)] * (n // len(ABC_LOWER) + 1)}"
                    for s, g, o in ((a, ga, b), (b, gb, a)):
                        key = (round(r, 2), round(h, 2), a.label)
                        s.cuts.append(g); s.engages.append("tab"); s.links.append((o.label, g, tuple(mid)))
                        s.cutkeys[key] = g; s.cutnames[key] = name
                        for m in [m for m in s.marks if mark_box(*m[:3], p["font"], mark_rot(m)).distance(g) < 0.3]:   # a slot that lands on a mark moves the mark
                            s.marks.remove(m)
                            hole_mark(s, hole_of(s, m[2]), m[2], p["font"])
                        hole_mark(s, g, name.split("-", 1)[1], p["font"])
                    sp = Layer(name, "P", frame_xy(mid, a.M[:3, 1 - out], pb - pa), t)    # x along the line the slices stand round, y along the chord
                    L = 2 * r * math.sin(half) + tabs
                    strip = box(-tw / 2, -L / 2, tw / 2, L / 2)
                    sp.raw = as_multi(unary_union([strip, box(-d / 2, -body / 2, d / 2, body / 2)]) if body > mf else strip)
                    sp.pair = at[a.label]
                    extra.append(sp)
                if mine and alpha > math.radians(10):
                    wide += 1; tilt = max(tilt, math.degrees(half))
        if wide:
            say(ctx, f"{wide} floating piece(s) hang on spacers that stand {tilt:.0f}° off square in their slots and are loose there: "
                     + ("more slices stand closer in angle" if out else "more planes make the fan denser") + ", and the spacers stand squarer")
        return extra

    @staticmethod
    def teeth(p, sl, piece, rim, Mp, plate_t, turn, beside, short):
        """The teeth of one piece of a slice: (tooth in the slice's frame, its slot in the plate's frame, world point)
        for each. A stretch is where the piece stands on the plate, inside the plate's rim; `spread` puts the teeth along
        it. `turn` (± a quarter step) moves them all along, so that the teeth of two close neighbours do not sit side
        by side. `beside` are the teeth of the slice before this one, (from, to) along the slice, when the two are so
        close that slots side by side would touch: a tooth beside one of those moves along the slice by the least
        that clears it, a wall away, and is cut narrower where that is all that fits."""
        so = p["slot_offset"]; out = []
        x0, _, x1, _ = piece.bounds
        lean, foot, S = upright(sl, Mp, plate_t)                 # a leaning tooth crosses the plate at a slant: a wider slot
        ht = (sl.thickness / math.cos(lean) + plate_t * math.tan(lean) + so) / 2
        for seg in as_lines(piece.intersection(LineString([(x0 - 1, foot + 0.02), (x1 + 1, foot + 0.02)]))).geoms:
            on_plate = LineString(across(S, Mp, [c[:2] for c in seg.coords])).intersection(rim)
            for part in as_lines(on_plate).geoms:
                a, b = sorted(across(Mp, S, [c[:2] for c in part.coords])[:, 0])
                spots = spread(a, b, p, turn, beside)
                if spots and len(spots) < p["teeth"]:
                    short.append(sl.label)
                for c, w in spots:
                    hw = (w + so) / 2
                    edge = [(c - hw, -plate_t / 2), (c + hw, -plate_t / 2)]
                    slot = Polygon([*across(S, Mp, edge, -ht), *across(S, Mp, edge[::-1], ht)])
                    # A round bit leaves the slot's four corners round and the square tooth stops short of them: the
                    # same relief as every other slot, in (along the slice, across it) with the slot in -sx, -sz
                    rcs = [relief(np.array([c + sx * hw, sz * ht]), np.array([-sx, 0.0]), np.array([0.0, -sz]), p) for sx in (1, -1) for sz in (1, -1)]
                    if rcs[0]:
                        slot = unary_union([slot, *[Point(*across(S, Mp, [(u, -plate_t / 2)], v)[0]).buffer(R, 16) for (u, v), R in rcs]])
                    out.append((box(c - w / 2, foot - plate_t / math.cos(lean), c + w / 2, foot + 0.02), slot, tuple(to_world(S, [(c, -plate_t / 2)])[0])))
        return out

    @staticmethod
    def walls(slots, owner, mf):
        """Two plate slots with less than min_feature of plate between them: the plate would tear there, or fall into
        strips. The error to say, once, with the slices of the closest pair; None when there is none."""
        if len(slots) < 2:
            return None
        tree = STRtree(slots)
        a, b = tree.query(slots, predicate="dwithin", distance=mf - 1e-6)
        pairs = [(i, j) for i, j in zip(a, b) if i < j]
        if pairs:
            i, j = min(pairs, key=lambda q: slots[q[0]].distance(slots[q[1]]))
            return (f"{len(pairs)} pair(s) of plate slots are less than {mf:g} mm apart — the plate would break between them "
                    f"(closest: {owner[i]} and {owner[j]}, {slots[i].distance(slots[j]):.1f} mm): more space between the "
                    f"slices, fewer or narrower teeth, or a lower min_feature")
        return None
