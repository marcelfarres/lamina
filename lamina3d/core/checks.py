# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Marcel Farres and contributors. https://github.com/marcelfarres/lamina
"""Physical-world checks on the finished 2D geometry. Errors = will not work; warnings = look at it.
Every message says what is wrong AND what to do about it; `suggest_fixes` turns the common ones into one-click options."""
from __future__ import annotations
import copy
import math
from collections import Counter

import numpy as np
import shapely
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union
from shapely.strtree import STRtree

from .model import Issue, LOOSE, kind_of
from .slidein import Part, solve
from .geometry import (crossings, dowel_leverage, each, hole_reach, into, layer_gap, min_dims, plane_plane_line, rect_along,
                       sheet_shadow, thin_spots, to_local, to_world)

HELD_GROUPS = ("X", "Y", "Z", "R", "C", "W")     # regions in these groups must be held by a slot / dowel / the core ("W" = a plaque's back plate)
STRUCTURAL = ("X", "Y", "Z", "R", "C", "S")  # take part in the assembly-connectivity check (panels, pegs, strips, ribs do not)
CONNECTED = STRUCTURAL + ("W",)         # … and a plaque's back plate does too; it is not a plane through the model, so it gets no section treatment
LEVERAGE_WARN = 1.5    # placement aims for 0.8 (geometry.LEVERAGE_OK); past this a piece's far edge visibly wanders
# How each material takes a slotted assembly: (mm of material in a slice's way in that can still be got past — bent
# aside or trimmed with a knife in a soft sheet, sanded or filed in a hard one; the thinnest finger of material between
# two slots, as a share of the sheet's thickness). Up to 8 mm: the tube example's far walls (9 and 14 mm in the way)
# block in every material. A material not listed takes the plywood figures, which were the only ones before.
# ponytail: rules of thumb like folded's SQUISH and FOLDS, to be corrected by what gets built. Cardboard's finger is
# 1 × the sheet, as plywood (Marcel, bug 079): at 2 × the radial and curve examples warned on every ring they open with.
FIT = {"paper": (8, 2), "card": (8, 2), "fabric": (8, 2), "cardboard": (8, 1), "EVA foam": (8, 2), "foam board": (8, 2),
       "greyboard": (8, 2), "balsa": (8, 2), "leather": (8, 1), "polypropylene": (8, 1),
       "plywood": (6, 1), "PETG": (6, 1), "basswood": (6, 1.5), "mdf": (4, 1.5), "PLA": (4, 1.5), "acrylic": (3, 1.5),
       "steel": (2, 0.5), "stainless steel": (2, 0.5), "aluminium": (2, 0.5), "brass": (2, 0.5), "copper": (2, 0.5)}
SHALLOW = 45    # degrees: a sheet crossing flatter than this needs a slot over 2.4 × its thickness (geometry.sheet_shadow)
TOO_FLAT = 20   # … and flatter than this over 5.5 ×: the slot takes more of the slice than it holds (2°: 172 mm)


def flag_flat_slot(a, b):
    """a's slot for b, where the two cross flatter than SHALLOW degrees (a slice tilted or rolled by hand): a warning,
    and under TOO_FLAT an error, on a, once. The slot is as wide as b's sheet is across a's: right for b to pass, but
    it holds b loosely, and nearly flat it cuts a apart."""
    deg = math.degrees(math.acos(min(1.0, abs(float(a.M[:3, 2] @ b.M[:3, 2])))))
    if deg >= SHALLOW:
        return
    out, what = (a.errors, "too flat to slot") if deg < TOO_FLAT else (a.warnings, "holds it loosely")
    msg = (f"crosses {b.label} at {deg:.0f}°: its slot for it is {sheet_shadow(a, b):.1f} mm wide for the {b.thickness:g} mm "
           f"sheet and {what} — turn one of them back toward square (tilt / roll), or delete one")
    if msg not in out:                                      # a band lattice pair meets at several joints
        out.append(msg)


def fit_of(p, sl):
    """The name of what the slice is cut from (its own material, else the job's) and its FIT figures (the plywood ones
    for a material not listed)."""
    kind = dict(p.get("stock_kind") or {}).get(sl.stock, sl.stock) or p.get("material_kind") or p.get("material") or ""
    return kind, FIT.get(kind, FIT["plywood"])


def check_slice(sl, p, glued=False):
    """`glued`: a stacked layer that touches a neighbour (see touching), so glue holds an island of it."""
    mf, mp = p["min_feature"], p["min_part"]
    if sl.profile is None or sl.profile.is_empty:
        sl.errors.append("empty — plane does not hit material"); return
    raw_n = len(sl.raw.geoms)
    regions = list(sl.profile.geoms)
    if len(regions) > raw_n:
        what = "holes" if sl.group in ("F", "J", "P") else "slots"
        sl.errors.append(Issue(f"{what} cut the part into {len(regions)} loose regions (was {raw_n}) — move this slice a little (offset), "
                               f"lower the notch ratio, use fewer crossing slices, or make the connection holes smaller", "cut-apart"))
    for i, reg in enumerate(regions):
        if sl.springy:
            continue
        tag = f"region {i + 1}" if len(regions) > 1 else "part"
        small, large = min_dims(reg)
        glued_island = sl.group == "S" and len(regions) > 1        # stacked islands (ears, horns) are kept: glue them carefully
        # a stacked spacer or peg is drawn at the connector's size: the model's thickness and rounding never reach it
        spacer = "it is drawn at the connector's size: use a bigger dowel_d" if sl.group == "P" else None
        if large < mp:
            (sl.warnings if glued_island else sl.errors).append(Issue(f"{tag} too small ({small:.1f}×{large:.1f} mm < {mp} mm) — {'a tiny glued island: fiddly to handle, round / thicken the model to merge it' if glued_island else 'too small to cut and handle: delete it, enlarge the model, or lower min_part'}", "size"))
        elif small < mf:
            (sl.warnings if glued_island else sl.errors).append(Issue(f"{tag} too thin ({small:.1f} mm < {mf} mm) — it would break: {spacer or 'thicken / round the model, use thicker material, or delete it'}", "size"))
        # tips and slivers: a point where the plane meets the surface at a grazing angle, a wall left between a slot
        # and the edge — thinner than the min feature and long, they snap at the cutter or in the hand
        # (a sectioned part with `trim_thin` on has had them cut off already; what is left is a bridge, reported below)
        trims = sl.group in STRUCTURAL
        thin = [] if trims and p.get("trim_thin") else thin_spots(reg, mf)
        if thin:
            longest = max(min_dims(q)[1] for q in thin)
            sl.warnings.append(Issue(f"{tag} has {len(thin)} thin spot(s) — a tip or sliver thinner than the material can take for {longest:.0f} mm, which would break off: "
                                     + ("trim thin spots (the part ends blunt there), move the slice (offset), or thicken / round the model" if trims
                                        else spacer or "thicken / round the model, or lower min_feature"), "thin-spot"))
        # thin necks: erode by half the min feature; anything that vanishes or fragments is fragile
        eroded = reg.buffer(-mf / 2)
        if eroded.is_empty:
            (sl.warnings if glued_island else sl.errors).append(Issue(f"{tag} thinner than {mf} mm everywhere — it would break: {spacer or 'thicken / round the model or lower min_feature'}", "size"))
        elif eroded.geom_type == "MultiPolygon" and len(eroded.geoms) > 1:
            sl.warnings.append(Issue(f"{tag} has a bridge thinner than {mf} mm (splits into {len(eroded.geoms)} pieces when eroded) — fragile: thicken / round the model, "
                                     f"move the slice (offset), or accept and handle with care", "bridge"))
        # engagement: a region must be held by something (a slot, a dowel, the core) unless it is the only region of a stacked slice
        if sl.group in HELD_GROUPS or (sl.group == "S" and len(regions) > 1):
            held = any(reg.intersects(c) for c in sl.cuts) or any(reg.intersects(g) for _, g, _ in sl.links)   # a plaque's tooth is a link, not a cut
            if not held and sl.group != "S":
                sl.errors.append(Issue(f"{tag} floats — no slot or dowel holds it: add a crossing slice through it, move this slice, or delete it", "floats", region=i))
            elif not held and not glued:                 # stacked with a gap: nothing touches, so an island without a connector hangs in the air
                # a standoff's body is the hole and a shoulder all round: at a 2 mm dowel the shoulder is most of it (bug 083)
                smaller = "a smaller standoff shoulder or dowel" if p.get("connect") == "standoff" else "a smaller dowel"
                sl.errors.append(Issue(f"{tag} floats — nothing holds it across the gap: add a connection point inside it (alt-click), use {smaller}"
                                       + (", or set the gap to 0 and glue it" if space_closes(p) else ""), "gap", region=i))
            elif not held and not _outlined(sl, reg):
                sl.warnings.append(Issue(f"{tag} is a separate island — glued to its neighbours only, with no dowel / peg through it and nothing that "
                                         f"shows where it goes: engrave the next layer outline, or add a connection point inside it", "island"))
        if sl.group == "S" and p.get("connect") in ("dowel", "standoff"):
            _spread_warning(sl, reg, tag, p)
    if sl.group in ("X", "Y", "Z") and not sl.engages:
        sl.errors.append(Issue("no crossing slice — this slice touches nothing: add a slice of the other family through it, move it toward the centre, or delete it", "no-crossing"))
    # hole wall check: a closed cut (hole, slot, dowel) must leave at least min_feature of material to the outline
    if sl.cuts:
        inner = sl.raw.buffer(-(mf - 1e-3))     # a hole placed exactly min_feature in is not "closer than" it
        for c in sl.cuts:
            if sl.raw.contains(c) and not inner.contains(c):
                sl.warnings.append(Issue(f"a hole sits closer than {mf} mm to the outline (thin wall may tear) — move the connection point inward, use a smaller dowel, or accept", "hole-wall"))
                break
    # fingers: the material left between the slots of two crossing slices side by side. Narrower than the material
    # takes (about the sheet's thickness in plywood, more in a brittle or soft sheet), a finger snaps or crushes when
    # the crossing slice is pushed in, though it is wider than min_feature. Two slots of one crossing slice end to end
    # (its line passes the model twice) leave no finger: that is not one. Every family slotted into another has
    # them: a radial core ring between its half-slices' slots too (stacked layers carry dowel holes, not slots)
    kind, (_, share) = fit_of(p, sl)
    least = share * sl.thickness
    owner = {id(c): lab for lab, c, _ in sl.links}                  # each slot's crossing slice
    if sl.group in ("X", "Y", "Z", "R", "C") and len(sl.cuts) > 1:
        a, b = STRtree(sl.cuts).query(sl.cuts, predicate="dwithin", distance=least - 1e-6)
        two = lambda i, j: {owner.get(id(sl.cuts[i])), owner.get(id(sl.cuts[j]))}   # noqa: E731
        widths = [d for i, j in zip(a, b) if i < j and len(two(i, j) - {None}) == 2
                  and (d := sl.cuts[i].distance(sl.cuts[j])) > 1e-6
                  and sl.raw.contains(shapely.shortest_line(sl.cuts[i], sl.cuts[j]).interpolate(0.5, normalized=True))]
        if widths:
            need = f"{least:g} mm" + (f", {share:g} × the {sl.thickness:g} mm sheet" if share != 1 else " = the sheet's thickness")
            sl.warnings.append(Issue(f"{len(widths)} finger(s) between slots are thinner than {kind or 'the material'} can take "
                                     f"({min(widths):.1f} mm < {need}) and may break when the crossing slices go in: put the "
                                     f"crossing slices farther apart (fewer of them, or a bigger gap), or use thinner material"))
    # Slicer's "multiple / overlapping notches on one part": two cuts crossing each other inside the material
    inside = [c for c in sl.cuts if sl.raw.intersects(c)]
    if len(inside) > 1:
        tree = STRtree(inside)
        for i, a in enumerate(inside):
            if any(j > i and a.intersection(inside[j]).intersection(sl.raw).area > 0.25 for j in tree.query(a)):
                sl.warnings.append("two slots / holes overlap each other (the connection is weakened) — fewer connection points, move the slice (offset), change the angle, or delete one slice")
                break


def touching(slices):
    """The pairs of neighbouring stacked layers with nothing between them, by where the layers really are: glue holds
    these. A count or a spacing curve spreads the layers apart whatever `space` says (bug 087)."""
    stack = [s for s in slices if s.group == "S" and s.profile is not None and not s.profile.is_empty]
    return [(a, b) for a, b in zip(stack, stack[1:]) if layer_gap(a, b) == 0]


CONNECT_FIXES = [{"title": "hold the stack with dowels", "set": {"connect": "dowel"}},
                 {"title": "hold the stack with pegs and spacers", "set": {"connect": "tab"}}]


def space_closes(p):
    """Whether setting `space` to 0 closes the stack: there is one, and the layers are laid one after another by
    distance, not spread by a count or a curve."""
    return p.get("space", 0) > 0 and p.get("distribution", "distance") == "distance" and not p.get("spacing_vary")


def _outlined(sl, reg):
    """A stacked island with no dowel through it is still put in place when the next layer outline is engraved: its own
    outline on the layer below, or the outline of the layer above on it. Glue then holds it, as it holds every layer."""
    return any(reg.intersects(q) for q in sl.outlined) or any(st == "guide" and reg.intersects(ln) for st, ln in sl.lines)


def _spread_warning(sl, reg, tag, p):
    """Two dowels bunched in the middle of a big piece locate it, but let its edge swing (reported: a 200 mm layer of a
    sphere held by two dowels 46 mm apart). One connector is a hinge someone asked for (n_points 1). Said only with
    the dowel that cures it: a piece too small for two of these dowels to sit farther apart (a horse's 25 mm hoof,
    held 1.6) has nothing better to be offered, and every smaller dowel only moved the flag."""
    mf = p["min_feature"]
    outline = Polygon(reg.exterior)
    pts = [(c.centroid.x, c.centroid.y) for c in sl.cuts if outline.contains(c.centroid)]
    lev = dowel_leverage(reg, pts)
    if len(pts) < 2 or lev <= LEVERAGE_WARN:
        return
    d = p["dowel_d"] + p["slot_offset"]
    # where the placer can cut a rod through this piece and a neighbour, a hair inside (spots are rounded)
    room = shapely.union_all(sl.dowel_room).intersection(reg).buffer(-0.2)
    spots = [tuple(q) for q in shapely.get_coordinates(room) if min(np.hypot(q[0] - r[0], q[1] - r[1]) for r in pts) > d + mf]
    best = min(spots, key=lambda q: dowel_leverage(reg, pts + [q]), default=None)
    # the piece before its holes: a thin ring (a hollowed bunny's 5 mm wall) is wide enough for a dowel and its walls
    # only at a bulge or two. Long enough to matter too: five of those widths across, or it is a small piece (a
    # horse's 12 mm-wide hoof is narrow as well, and no wall would spread its dowels)
    body = max(sl.raw.geoms, key=lambda g: g.intersection(reg).area)
    need = 2 * (hole_reach(d, p["dowel_shape"]) + mf)
    across = 2 * shapely.minimum_bounding_radius(reg)
    said = f"{tag} ({reg.area / 100:.0f} cm², {across:.0f} mm across) is held by " \
           f"{len(pts)} dowels bunched together — its far edge can shift {lev:.1f}× the play in their holes"
    if best and dowel_leverage(reg, pts + [best]) <= LEVERAGE_WARN:
        sl.warnings.append(Issue(
            f"{said}. It needs one more, nearer its edge: a dowel at ({best[0]:.1f} mm, {best[1]:.1f} mm) brings that to "
            f"{dowel_leverage(reg, pts + [best]):.1f}× "
            + {"aligned": "(alt-click there, or the fix below)", "lines": "(alt-click there for a line up through it)"}
            .get(p.get("placement"), "(set placement to aligned to place your own)"),
            "bunched", spot=(round(best[0], 1), round(best[1], 1))))      # the spot as the sentence gives it, to the tenth
    elif across >= 5 * need and body.buffer(-need / 2).area < 0.1 * body.area:
        sl.warnings.append(
            f"{said}, and no dowel fits farther out: its wall is about {2 * body.area / body.length:.0f} mm, a "
            f"{p['dowel_d']:g} mm dowel needs {need:.0f} mm with its walls — a thicker wall (less hollow, or "
            f"thicken the model), or accept it and line this layer up by eye")      # no spot to add: no fix, so a plain sentence


def check_insertion(slices, p):
    """Slide every slotted part into place and look for what blocks it. A part crossing another can only travel
    along their crossing line, in through the slot's mouth; so in the slotted part's plane, sweep the crossing
    part's remaining material along that line out through the mouth — whatever material of the slotted part lies
    in the path (the second wall of a hollow section the line crosses twice, a concave outline that closes over the
    mouth) makes the assembly physically impossible, however good the slots look on paper."""
    by = {s.label: s for s in slices}
    step = {s.label: i for i, s in enumerate(slices)}               # the build order: the steps the 3D view plays
    for a in slices:
        kind, (give, _) = fit_of(p, a)                              # what of the path its material lets a slice get past
        if a.profile is None or a.profile.is_empty:
            continue
        for lb, o in a.slot_dirs.items():
            b = by.get(lb)
            if b is not None:
                flag_flat_slot(a, b)
            if b is None or b.profile is None or b.profile.is_empty:
                continue
            # b goes in after a, along the one way it can move (a plaque's slice: toward the plate): it enters a's slot
            # through the mouth, so that slot must open toward where b comes from
            if b.travel is not None and step[lb] > step[a.label] and np.dot(o, b.travel) > -0.5:
                b.errors.append(Issue(f"{b.label} cannot be put in: it goes in after {a.label}, but the slot in {a.label} opens away "
                                      f"from where {b.label} comes from — the slices that go in first need their slots open toward the "
                                      f"ones that come after them"))
                continue
            ln = plane_plane_line(a.M, b.M)
            if ln is None:
                continue
            p0, d = ln; o = np.asarray(o)
            x0, y0, x1, y1 = a.profile.bounds; big = 4 * max(x1 - x0, y1 - y0, 1.0)
            hit = LineString(to_local(b.M, [p0 - d * big, p0 + d * big])).intersection(b.profile)
            strips = []
            for g in shapely.get_parts(hit):
                if g.geom_type != "LineString" or g.length < 0.3:
                    continue
                c = np.asarray(g.coords); w = to_world(b.M, [c[0], c[-1]])
                w = w[np.argsort(w @ o)]                       # far end first: the sweep runs from it, through the near end, out
                far, out = to_local(a.M, [w[0], w[1] + o * big])
                strips.append(rect_along(far, out, sheet_shadow(a, b)))
            if not strips:
                continue
            # on a grid: a slot just as wide as the path shares its edges, and the plain overlay then gave the whole path as blocked
            blocked = shapely.intersection(a.profile, unary_union(strips), grid_size=1e-6)
            if blocked.area > give * b.thickness:         # a lip at the mouth is bent aside, trimmed or sanded; a wall is not
                a.errors.append(Issue(f"{b.label} cannot slide into its slot: {a.label}'s material is in its path ({blocked.area / b.thickness:.0f} mm of it, "
                                      f"{kind or 'the material'} lets {give:g} mm through) — "
                                      f"the crossing line meets {a.label} twice (a hollow or concave section): move {b.label} (offset), lower the notch ratio, or delete {b.label}",
                                      "blocked", other=b.label))


def check_order(slices, p, ctx):
    """Two crossing families whose slices each fit, pair by pair, and still go together in no order: a slice slides in
    along the lines it crosses the others on, so those must be parallel. Turn slices in both families and they are not.
    The pieces are taken apart one by one (slidein.solve, as a band lattice is); a piece that never comes out could
    never go in. What a material lets past (FIT) is let past here too. One error for the whole grid, not one per slice:
    any of them could be the one left over. Its fixes stand one family straight again, which always frees it."""
    sl = [s for s in slices if s.profile is not None and not s.profile.is_empty]
    if any(kind_of(e) in ("blocked", "collide") for s in sl for e in s.errors):
        return                                                      # already said not to go together, with fixes of its own
    by = {s.label: s for s in sl}
    way = {}                                                        # (slice, other) → the line they cross on, in the world
    for a in sl:
        for lb in a.slot_dirs:
            if lb in by and (ln := plane_plane_line(a.M, by[lb].M)):
                way[a.label, lb] = ln[1]
    lines = np.array(list(way.values()))
    if not len(lines) or (np.abs(lines @ lines[0]) > 1 - 1e-9).all():
        return                                                      # every slot runs one way: the second family drops on the first
    parts = []
    for a in sl:
        for g in a.profile.geoms:
            ds = [way[a.label, lb] @ a.M[:3, :2] for lb, cut, _ in a.links if (a.label, lb) in way and g.intersects(cut)]
            ds += [sum(d if d @ ds[0] > 0 else -d for d in ds) / len(ds)] if ds else []   # between two slots a little apart, a soft sheet passes both
            moves = list({tuple(np.round(v, 3)): v for d in ds for v in (d, -d)}.values())
            if moves:                                               # a piece in no slot is an error of its own
                parts.append(Part(a.label, a, g, moves, False))
    room = lambda part, other: fit_of(p, part.band)[1][0] * other.band.thickness   # noqa: E731 — as check_insertion has it
    if not solve(parts, ctx.span, max(0.0, -p["slot_offset"]), room, on_line=True)[1]:
        return
    turned = [[s.label for s in sl if s.group == fam and any(dict(p[k]).get(s.label) for k in ("tilt", "roll"))] for fam in ("X", "Y")]
    e = (f"the slices fit together in no order: with {', '.join(turned[0] + turned[1])} turned (tilt / roll), the slots of a slice point "
         "different ways and it can slide into only some of them — reset the tilt / roll of one family")
    ctx.errors.append(e)
    ctx.fixes.append({"error": e, "options": [{"title": f"reset tilt / roll of {', '.join(labels)}",
                                               "set": {k: dict.fromkeys(labels, 0) for k in ("tilt", "roll")}} for labels in turned if labels]})


def check_plan(slices, p, mesh=None, span=None):
    """Every check on freshly built slices; what the technique already said on a slice stays."""
    stack = [s.label for s in slices if s.group == "S"]
    glued = {s.label for pair in touching(slices) for s in pair} if len(stack) > 1 else set(stack)   # a lone layer stands apart from nothing
    for sl, (errors, warnings) in zip(slices, each(lambda sl: _checked(sl, p, sl.label in glued), slices)):
        sl.errors.extend(errors); sl.warnings.extend(warnings)
    check_insertion(slices, p)
    check_assembly(slices, p)
    if mesh is not None:
        check_collisions(slices, mesh, span or 4 * max(mesh.extents))
    errs = sum(len(s.errors) for s in slices); warns = sum(len(s.warnings) for s in slices)
    return errs, warns


def _checked(sl, p, glued):
    """What check_slice finds on `sl`, as (errors, warnings). It reads that slice alone, so the slices are checked side
    by side, each on a copy with lists of its own: the findings are added to the slices in slice order, as before."""
    own = copy.copy(sl); own.errors, own.warnings = [], []
    check_slice(own, p, glued)
    return own.errors, own.warnings


def _line_meets_both(a, b):
    """False when the line where a's and b's planes meet passes more than 1 µm from a's or b's outline: no point of it
    is inside both, so the pair cannot collide and its ray (the costly part of the check) need not be cast."""
    ln = plane_plane_line(a.M, b.M)
    if ln is None:
        return True                                       # crossings() answers None for it; leave that to it
    for s in (a, b):
        p, q = to_local(s.M, [ln[0], ln[0] + ln[1]])
        far = LineString([p - (q - p) * 1e6, p + (q - p) * 1e6])   # the whole line in s's frame (the cast is not bounded by the model)
        if not shapely.dwithin(far, s.profile, 1e-6):
            return False
    return True


def check_collisions(slices, mesh, span):
    """Two slices of the same family that cross inside the model (tilt / offset edits) have no slot for each other:
    they would physically collide. Crossing families are joined by slots and are fine."""
    groups = {}
    for s in slices:
        if s.group in ("X", "Y", "Z", "S", "R", "C") and s.profile is not None:
            groups.setdefault(s.group, []).append(s)
    for members in groups.values():
        pairs = [(a, b) for i, a in enumerate(members) for b in members[i + 1:] if _line_meets_both(a, b)]
        for (a, b), cr in zip(pairs, crossings(mesh, span, [(a.M, b.M) for a, b in pairs])):   # every pair's line cast at once
            if cr is None:
                continue
            p0, d, segs = cr
            for s_in, s_out in segs:
                m = p0 + d * (s_in + s_out) / 2
                la, lb = to_local(a.M, [m])[0], to_local(b.M, [m])[0]
                if a.profile.contains(Point(la)) and b.profile.contains(Point(lb)):
                    for x, y in ((a, b), (b, a)):
                        x.errors.append(Issue(f"crosses {y.label} inside the model and nothing joins them (they collide) — reduce the tilt / offset, move one, or delete one", "collide", other=y.label))
                    break


# ---------------------------------------------------------------- assembly connectivity
def check_assembly(slices, p):
    """Every structural region must reach the main assembly through slots, connectors or glued contact.
    Nodes = (slice, region); edges = a slot / connector shared by two regions (matched by its world point), or two
    glued stacked regions that overlap. Disconnected groups get an error with fixes (add slices / delete)."""
    struct = [s for s in slices if s.group in CONNECTED and s.profile is not None and not s.profile.is_empty]
    if len(struct) < 2:
        return
    idx = {s.label: i for i, s in enumerate(struct)}
    nodes = [(i, r) for i, s in enumerate(struct) for r in range(len(s.profile.geoms))]
    nid = {n: k for k, n in enumerate(nodes)}; edges = []
    # slots and connectors: link a's regions touching cut A with b's regions touching cut B when A and B are the same connection
    for i, a in enumerate(struct):
        for lb, cut_a, pt in a.links:
            if lb not in idx:
                continue
            j = idx[lb]; b = struct[j]
            match = [(cb, pb) for (la, cb, pb) in b.links if la == a.label and np.linalg.norm(np.subtract(pb, pt)) < 1.0]
            ra = [r for r, reg in enumerate(a.profile.geoms) if reg.intersects(cut_a)]
            for cb, _ in match or []:
                rb = [r for r, reg in enumerate(b.profile.geoms) if reg.intersects(cb)]
                edges += [(nid[(i, x)], nid[(j, y)]) for x in ra for y in rb]
    # glued contact between consecutive stacked slices (same group S, neighbouring in the stack order) — only where
    # they touch: across a gap, the connectors are the only thing joining them
    for a, b in touching(struct):
        i, j = idx[a.label], idx[b.label]
        rb_local = [into(a.M, b.M, reg) for reg in b.profile.geoms]
        for x, ra in enumerate(a.profile.geoms):
            for y, rb in enumerate(rb_local):
                if ra.intersection(rb).area > p["min_feature"] ** 2:
                    edges.append((nid[(i, x)], nid[(j, y)]))
    graph = coo_matrix((np.ones(len(edges)), tuple(zip(*edges))), shape=(len(nodes), len(nodes))) if edges else coo_matrix((len(nodes), len(nodes)))
    comps = {}
    for n, k in zip(nodes, connected_components(graph, directed=False)[1]):
        comps.setdefault(k, []).append(n)
    if len(comps) < 2:
        return
    main = max(comps.values(), key=lambda c: sum(struct[i].profile.geoms[r].area for i, r in c))
    for comp in comps.values():
        if comp is main:
            continue
        labels = sorted({struct[i].label for i, _ in comp})
        for i, r in comp:
            s = struct[i]; many = len(s.profile.geoms) > 1
            s.errors.append(Issue(f"{f'region {r + 1} ' if many else ''}is not connected to the main assembly (separate group: {', '.join(labels)}) — nothing joins it to the rest: "
                                  f"add crossing slices / connection points through it, or delete it",
                                  "not-connected", group=labels, **({"region": r} if many else {})))


def swinging(slices):
    """{label: how many of the slice's pieces cross only one other slice}: all the slots of such a piece lie on one
    line, so it can turn round that line like a page. A piece that crosses none is an error of its own."""
    here = {s.label for s in slices}
    return Counter(s.label for s in slices for reg in s.profile.geoms
                   if len({lb for lb, cut, _ in s.links if lb in here and reg.intersects(cut)}) == 1)


def _loose(sl, ctx, mode):
    """Each error saying a region of `sl` is held by nothing (kinds LOOSE), with the technique's fix that puts a
    crossing slice through that region's middle, or None. An error that names no region speaks of the first."""
    for e in sl.errors:
        if kind_of(e) in LOOSE:
            regs = list(sl.profile.geoms); r = e.about.get("region", 0)
            c = regs[r].centroid if r < len(regs) else None
            yield e, mode.crossing_fix(ctx, sl, to_world(sl.M, [(c.x, c.y)])[0]) if c else None


def crossing_suggestions(slices, ctx, mode):
    """Parameter changes that would add a crossing slice through every floating / disconnected region (autofix = add):
    the technique's own `hold` when it has one, else its crossing_fix through each region's middle."""
    sets = mode.hold(slices, ctx)
    if sets is not None:
        return sets
    return [fx["set"] for sl in slices for _, fx in _loose(sl, ctx, mode) if fx]


def suggest_fixes(slices, p, ctx, mode):
    """Per error, concrete parameter changes the UI can apply with one click."""
    fix = lambda title, **s: {"title": title, "set": s}
    rnd = lambda mm, why="": fix(f"round the model {mm} mm" + (f" ({why})" if why else ""), round=mm)
    notch = [fix("notch ratio 0.35", notch_ratio=0.35), fix("notch ratio 0.65", notch_ratio=0.65)]
    glue = [fix("gap 0 (touching, glued)", space=0)] if space_closes(p) else []   # at gap 0 already, or with a count or a curve, it moves no layer
    d6 = max(2.0, p.get("dowel_d", 6) * 0.6)                      # the smaller connector on offer, never under 2 mm
    smaller = fix(f"smaller connectors ({d6:g} mm)", dowel_d=round(d6, 1))
    unheld = CONNECT_FIXES if p.get("connect") == "none" else []     # a stack of layers apart with no connectors: add them
    move = lambda lb, by: fix(f"move {lb} {'−' if by < 0 else ''}{abs(by):g} mm", offset={lb: round(dict(p["offset"]).get(lb, 0.0) + by, 1)})
    for sl in slices:
        sl.fixes = []
        t = sl.thickness
        # A layer of a stack is the model at that height: take it out and the model has a slot missing through it and
        # the layers above sit wrong. So a stacked layer is never offered for deletion — the fixes that keep it are.
        stack = sl.group == "S"
        def delete(lb, title=None, stack=stack):
            return [] if stack else [fix(title or f"delete {lb}", skip=[lb] if isinstance(lb, str) else lb)]
        toward = float(np.sign(np.dot(ctx.mid - sl.M[:3, 3], sl.M[:3, 2])) or 1.0)   # toward the centre along the normal
        off = dict(p["offset"]).get(sl.label, 0.0)
        grow = fix(f"grow {sl.label}'s outline {p['min_feature'] / 2:g} mm (bridges become ≥ {p['min_feature']:g} mm)", grow={sl.label: p["min_feature"] / 2})
        loose = dict(_loose(sl, ctx, mode))
        for e in sl.errors:
            opts = []; kind = kind_of(e)
            if kind in LOOSE:
                opts += [loose[e]] if loose[e] else []
                step = max(5.0, 0.1 * max(ctx.ext))
                opts.append(fix(f"move {sl.label} {step:.0f} mm toward the centre", offset={sl.label: round(off + toward * step, 1)}))
                if kind == "not-connected":
                    grp = e.about["group"]
                    opts += delete(grp, f"delete the group ({len(grp)} parts)") + [rnd(3, "merges thin gaps")]
                    if stack:                          # keep the layer, join it instead: glue the stack or thin the pegs
                        opts += [*glue, smaller, *unheld]
                elif kind == "gap":                    # a stacked island the dowel does not fit in
                    opts += [smaller, *glue, *unheld]
                else:
                    opts += delete(sl.label)
            elif kind == "blocked":
                other = e.about["other"]
                opts += [move(other, 2 * t), move(other, -2 * t), *notch, *delete(other)]
            elif kind == "cut-apart":
                opts += [move(sl.label, 2 * t), move(sl.label, -2 * t)]
                if mode.name in ("interlocked", "curve", "radial"):
                    opts += notch
                opts += delete(sl.label)
            elif sl.group == "P" and kind == "size":
                # a tab spacer is 0.6 of the connector wide (a peg, with no gap, all of it): the size whose narrowest
                # part keeps the wall, to the next half millimetre. Growing it alone would no longer fit its slots.
                gap = p.get("space", 0) if getattr(sl, "gap", None) is None else sl.gap   # a plaque's spacer: by the setting
                d = math.ceil(2 * (p["min_feature"] / (0.6 if gap > 0 else 1) + 1)) / 2
                if d > p.get("dowel_d", 6):
                    opts.append(fix(f"bigger connectors ({d:g} mm)", dowel_d=d))
            elif kind == "size":
                opts += [grow, *delete(sl.label), fix("thicken the model 2 mm", thicken=2), rnd(2)]
            elif kind == "collide":
                other = e.about["other"]
                opts += [fix(f"reset tilt / roll / offset of {sl.label}", tilt={sl.label: 0}, roll={sl.label: 0}, offset={sl.label: 0}), *delete(other)]
            if opts:
                sl.fixes.append({"error": e, "options": opts})
        for w in sl.warnings:                          # warnings worth a one-click fix as well
            opts = []; kind = kind_of(w)
            if kind == "bridge":
                opts = [grow, rnd(2)]
            elif kind == "thin-spot" and sl.group in STRUCTURAL:
                # the trim first: one click, every part, and done — a move or a grow is a change to the model that a
                # second click repeats, and the thin spot may still be there afterwards
                step = max(5.0, 0.1 * max(ctx.ext))
                opts = [fix("trim thin spots off every part", trim_thin=True), grow,
                        fix(f"move {sl.label} {step:.0f} mm toward the centre", offset={sl.label: round(off + toward * step, 1)})]
            elif kind == "island":
                opts = [fix("engrave the next layer outline", next_outline=True), rnd(3, "merges it into the body")]
                if mode.name == "stacked" and p.get("connect") == "none":
                    opts.append(fix("hold the stack with pegs", connect="tab"))
            elif kind == "hole-wall":
                # the setting that sizes this part's holes: a joint's hole on folded panels, the dowel everywhere else
                key, d = ("hole_d", p.get("hole_d", 2.5)) if mode.name == "folded" else ("dowel_d", p.get("dowel_d", 6))
                small = round(max(0.5 if key == "hole_d" else 2.0, d * 0.6), 1)
                opts = [fix(f"smaller {'holes' if key == 'hole_d' else 'connectors'} ({small:g} mm)", **{key: small})]
            elif kind == "bunched" and p.get("placement") == "aligned":
                # each coordinate with its mm, so the page's units switch turns the spot into inches with the rest
                x, y = w.about["spot"]
                opts = [fix(f"add a dowel at ({x:g} mm, {y:g} mm)", dowels=[*map(list, p["dowels"]), [x, y]])]
            elif kind == "press" and w.about["cut_back"]:
                # the cut-back takes up to 0.4 of a face's height: a face under 2.5 × the sheet (more at a sharp seam) is too small for it
                opts = [fix(f"merge the faces under {4 * t:g} mm into their neighbours", min_face=round(4 * t, 1)),
                        fix(f"bigger triangles (facet {(p.get('facet') or 10) * 1.5:g} mm)", facet=round((p.get("facet") or 10) * 1.5, 1))]
            elif kind == "no-joint":
                opts = [fix(f"bigger triangles (facet {p.get('facet', 15) * 1.5:g} mm)", facet=round(p.get("facet", 15) * 1.5, 1)),
                        fix("smaller joints", hole_d=round(max(1.0, p.get("hole_d", 2.5) * 0.7), 1), inset=round(max(1.0, p.get("inset", 4) * 0.7), 1))]
            if opts:
                sl.fixes.append({"error": w, "options": opts})
