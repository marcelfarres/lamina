# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Marcel Farres and contributors. https://github.com/marcelfarres/lamina
"""Slots where one slice family crosses another.

For a crossing pair (A gets the slot, B passes through it) the A∩B line is cast against the mesh; every
in-mesh segment (limited to where both slices actually have material — half-slices are clipped) becomes one slot
in A, open toward A's insertion side, reaching `ratio` of the segment from that side. B gets the complementary
slot (1 − ratio) from the other side, so the two always meet. Where two crossing sheets still meet with no slot
between them (near the surface, past the line), one gives way (`give_way`).
"""
from __future__ import annotations
import math
import numpy as np
import shapely
from shapely.geometry import Polygon, LineString
from shapely.ops import unary_union
from .geometry import as_multi, crossings, plane_plane_line, sheet_shadow, to_local, to_world, rect_along, circle
from .model import Issue

RELIEF_ROOM = 0.05   # mm on the radius: a relief exactly the bit's size leaves the bit no room, and CAM skips it
GIVE_STEP = 0.2      # mm along the line between the cuts across it that measure two sheets' overlap
GIVE_SAMPLES = 200   # at most, along one stretch: a long shallow one (a crowded fan) is measured coarser, not for seconds
GIVE_FLOOR = 0.05    # mm³: two sheets this little into each other only touch (float dust where their faces meet)
GIVE_MAX = 40.0      # mm²: the most a part gives way. The examples need 16 at most (a rolled interlocked slice's corner);
                     # more is no corner but part of the piece (berry's crowded hub before bug 092: 240 to 460), so said


def relief(corner, back, side, p):
    """The relief circle of a slot's inside corner as (centre, radius), or None (no bit, or square corners). `back` and
    `side` are unit vectors from the corner into the slot: toward its mouth, and across it. The circle passes through
    the corner and is RELIEF_ROOM wider than the bit, so a bit of `tool_d` rolls into it. Its centre steps from the
    corner on the diagonal (dogbone), along the slot (tbone_h: it notches the side wall) or across it (tbone_v: it
    notches past the slot's end)."""
    if p["tool_d"] <= 0 or p["relief"] == "square":
        return None
    R = p["tool_d"] / 2 + RELIEF_ROOM
    step = {"dogbone": (back + side) / math.sqrt(2), "tbone_h": back}.get(p["relief"], side)
    return corner + step * R, R


def slot_polygon(a_open, a_end, width, p) -> Polygon:
    """Slot in local 2D from the (overshot) open end `a_open` to the closed end `a_end`, with mouth flare and relief."""
    base = rect_along(a_open, a_end, width)
    parts = [base]
    d = np.asarray(a_end) - np.asarray(a_open); L = np.linalg.norm(d)
    if L < 1e-9:
        return base
    d = d / L; n = np.array([-d[1], d[0]])
    flare = p["notch_factor"] * width
    if flare > 0:
        depth = flare / math.tan(math.radians(p["notch_angle"]))
        mouth = np.asarray(a_open); inner = mouth + d * depth
        parts.append(Polygon([mouth + n * (width / 2 + flare), mouth - n * (width / 2 + flare),
                              inner - n * width / 2, inner + n * width / 2]))
    for s in (1, -1):
        rc = relief(np.asarray(a_end) + n * s * width / 2, -d, -n * s, p)
        if rc:
            parts.append(circle(rc[0], 2 * rc[1]))
    return unary_union(parts)


def _clip_segments(segments, p0, d, slices):
    """Keep only the parts of the (s_in, s_out) intervals that lie inside every clipped slice's `clip` polygon."""
    for sl in slices:
        if sl.clip is None:
            continue
        out = []
        for s_in, s_out in segments:
            a, b = to_local(sl.M, [p0 + d * s_in, p0 + d * s_out])
            hit = LineString([a, b]).intersection(sl.clip)
            for ln in shapely.get_parts(hit):
                if ln.is_empty or ln.geom_type != "LineString":
                    continue
                c = np.asarray(ln.coords)
                t0 = np.linalg.norm(c[0] - a) / max(np.linalg.norm(b - a), 1e-9)
                t1 = np.linalg.norm(c[-1] - a) / max(np.linalg.norm(b - a), 1e-9)
                lo, hi = sorted((s_in + (s_out - s_in) * t0, s_in + (s_out - s_in) * t1))
                if hi - lo > 0.3:
                    out.append((lo, hi))
        segments = out
    return segments


def cut_slots(a, b, ctx, open_toward, ratio, through=False, crossing=None):
    """Add to slice `a` the slots where slice `b` crosses it — one per in-mesh segment of the crossing line. With
    `through` (a spine and a ring: one sheet each along the line) it is one slot for the whole line instead, from
    a's own edge on the open side across every segment to the closed end — cut through where the line leaves the
    material and comes back (a chord grazing a neck), half-lapped in the segment that holds the closed end. One
    half-lap per segment is a slot no part can slide past, and a slot that stops at the lobe boundary while the
    sheet's material goes on is a slit inside it that nothing slides into. `crossing` is the pair's line from
    `geometry.crossings` cast toward `open_toward`, when the caller cast many at once."""
    p = ctx.p
    cr = crossings(ctx.mesh, ctx.span, [(a.M, b.M)], [open_toward])[0] if crossing is None else crossing
    if cr is None:
        return
    p0, d, segs = cr
    width = sheet_shadow(a, b) + p["slot_offset"]
    made = 0
    pieces = _clip_segments(segs, p0, d, (a, b))
    spans, edge = pieces, None
    if through and pieces:
        spans = [(min(s for s, _ in pieces), max(e for _, e in pieces))]
        edge = max(e for _, e in _clip_segments(segs, p0, d, (a,)))
    for s_in, s_out in spans:
        # d points toward the open side; the open end is s_out, closed end is s_out - ratio*length
        length = s_out - s_in
        sc = s_out - ratio * length
        closed = p0 + d * sc
        opening = p0 + d * ((s_out if edge is None else edge) + 1.0 + width)   # overshoot past the surface so the slot is open
        a_open, a_end = to_local(a.M, [opening, closed])
        cut = slot_polygon(a_open, a_end, width, p)
        a.cuts.append(cut)
        # who this slot is for + where (world) → connectivity check: the piece of material that holds the closed end
        hold = min(pieces, key=lambda m: 0.0 if m[0] <= sc <= m[1] else min(abs(sc - m[0]), abs(sc - m[1])))
        a.links.append((b.label, cut, tuple(p0 + d * (hold[0] + hold[1]) / 2)))
        made += 1
    if made:
        a.engages.append(b.label)
        a.slot_dirs[b.label] = tuple(d)          # checks.check_insertion slides b out this way and looks for what blocks it


def interlock(family_a, family_b, ctx, a_open=(0, 0, 1), b_open=(0, 0, -1), ratio=None):
    """Slot two families into each other. Family A opens toward a_open (inserted from there) and takes `ratio`."""
    ratio = ctx.p["notch_ratio"] if ratio is None else ratio
    cuts = [(a, b, a_open, ratio) for a in family_a for b in family_b] + [(b, a, b_open, 1.0 - ratio) for a in family_a for b in family_b]
    lines = crossings(ctx.mesh, ctx.span, [(x.M, y.M) for x, y, _, _ in cuts], [t for _, _, t, _ in cuts])   # every line cast at once
    for (x, y, toward, rt), cr in zip(cuts, lines):
        if cr:
            cut_slots(x, y, ctx, toward, rt, crossing=cr)


GIVE_GROUPS = ("X", "Y", "Z", "R", "C")   # the slotted families; stacked layers lie side by side, they do not cross


def _line_in(sl, p0, d):
    """The crossing line in `sl`'s own coordinates: a point on it and its unit direction."""
    a, b = to_local(sl.M, [p0, p0 + d])
    return a, b - a


def _near_line(sl, other, p0, d):
    """The stretches (s0, s1) along d where `sl` has material within `other`'s sheet's shadow on `sl`'s plane: where
    the two sheets can meet at all."""
    a, e = _line_in(sl, p0, d)
    band = sl.profile.intersection(rect_along(a - e * 1e5, a + e * 1e5, sheet_shadow(sl, other)))
    out = []
    for g in shapely.get_parts(band):
        if not g.is_empty and g.area > 1e-9:
            s = (np.asarray(g.exterior.coords) - a) @ e
            out.append((float(s.min()), float(s.max())))
    return out


def _across(sl, other, p0, d, s):
    """`sl`'s material on the line across it through the point s along d, within `other`'s sheet's shadow: its
    stretches as (w0, w1), and that line's direction in the world."""
    a, e = _line_in(sl, p0, d)
    c, n = a + e * s, np.array([-e[1], e[0]])
    half = sheet_shadow(sl, other) / 2
    hit = LineString([c - n * half, c + n * half]).intersection(sl.profile)
    spans = [tuple(sorted(float((q - c) @ n) for q in np.asarray(g.coords)[[0, -1]])) for g in shapely.get_parts(hit)
             if g.geom_type == "LineString" and not g.is_empty]
    w0, w1 = to_world(sl.M, [c, c + n])
    return spans, w1 - w0


def sheets_meet(a, b, p0, d, lo, hi):
    """Where the sheets of a and b (each its outline as thick as its sheet) overlap along the line their planes meet
    on, from s = lo to hi: (overlap in mm³, from s, to s), or None. Cut across the line every GIVE_STEP (at most
    GIVE_SAMPLES times): there a's sheet is rectangles (its material by its thickness), b's parallelograms (b's,
    slanted as b stands to a), in one plane square to the line; their common area, summed along the line, is the
    volume. Exact across the line at any angle. A band as wide as the shadow on each plane is not: at a slant it says
    two sheets meet where they pass each other (the snowman's lobes)."""
    na, nb = a.M[:3, 2], b.M[:3, 2]
    ta, tb = a.thickness / 2, b.thickness / 2
    n = max(1, min(GIVE_SAMPLES, math.ceil((hi - lo) / GIVE_STEP)))
    step = (hi - lo) / n
    vol, at = 0.0, []
    for s in lo + step * (np.arange(n) + 0.5):
        sa, ua = _across(a, b, p0, d, s)
        sb, ub = _across(b, a, p0, d, s)
        if not sa or not sb:
            continue
        E = np.array([ua, na])                                 # the plane square to the line: a's across and a's normal
        U, N = E @ ub, E @ nb
        A = unary_union([Polygon([(w0, -ta), (w1, -ta), (w1, ta), (w0, ta)]) for w0, w1 in sa])
        B = unary_union([Polygon([U * w0 - N * tb, U * w1 - N * tb, U * w1 + N * tb, U * w0 + N * tb]) for w0, w1 in sb])
        area = A.intersection(B).area
        if area > 1e-9:
            vol += area * step; at.append(s)
    return (vol, at[0] - step, at[-1] + step) if vol > GIVE_FLOOR else None   # a step on: it starts or ends between two cuts


def give_way(slices, p):
    """Two crossing slices with no slot between them whose sheets still meet (bug 089): near the surface, where the
    line their planes meet on just misses one outline (a graze), or where a technique parts the two on their
    mid-planes and each sheet's half-thickness reaches past it (a curve's body rib and a branch's). A slot is cut only
    where that line runs through both. Here one of them gives way: the other's sheet comes out of it, as wide as a slot
    (the sheet's shadow + slot offset) over the stretch where they meet, out of the one that loses less. A cut over
    GIVE_MAX, or one that would cut a part in two or away, is not made: an error names the pair instead. Returns the
    cuts made: [(the part that gave way, the other, mm² taken off)]."""
    sl = [s for s in slices if s.group in GIVE_GROUPS and s.profile is not None and not s.profile.is_empty]
    boxes, made = [], []
    for s in sl:                                               # each sheet's box in the world, its thickness included
        x0, y0, x1, y1 = s.profile.bounds
        c = to_world(s.M, [(x0, y0), (x1, y0), (x0, y1), (x1, y1)])
        c = np.vstack([c + s.M[:3, 2] * s.thickness / 2, c - s.M[:3, 2] * s.thickness / 2])
        boxes.append((c.min(0), c.max(0)))
    for i, a in enumerate(sl):
        for j in range(i + 1, len(sl)):
            b = sl[j]
            if b.label in a.engages or a.label in b.engages:
                continue
            if np.any(boxes[i][0] > boxes[j][1]) or np.any(boxes[j][0] > boxes[i][1]):
                continue
            ln = plane_plane_line(a.M, b.M)
            if ln is None:
                continue
            p0, d = ln
            stretches = [(max(a0, b0), min(a1, b1)) for a0, a1 in _near_line(a, b, p0, d) for b0, b1 in _near_line(b, a, p0, d)]
            met = [m for lo, hi in stretches if hi > lo and (m := sheets_meet(a, b, p0, d, lo, hi))]
            if met and (cut := _give(a, b, p0, d, met, p)):
                made.append(cut)
    return made


def _give(a, b, p0, d, met, p):
    """Cut b's sheet out of a, or a's out of b, whichever loses less, and return (that part, the other, mm²); or say
    why neither can, and return None."""
    so = p["slot_offset"]
    options = []
    for x, y in ((a, b), (b, a)):
        e0, e1 = _line_in(x, p0, d)
        cut = unary_union([rect_along(e0 + e1 * (s0 - so), e0 + e1 * (s1 + so), sheet_shadow(x, y) + so)
                           for _, s0, s1 in met])
        options.append((x.profile.intersection(cut).area, x, cut, as_multi(x.profile.difference(cut))))
    for area, x, cut, left in sorted(options, key=lambda o: o[0]):
        if area <= GIVE_MAX and len(left.geoms) == len(x.profile.geoms):
            x.profile = left; x.cuts.append(cut)
            return x.label, (b if x is a else a).label, area
    vol, area = sum(m[0] for m in met), min(o[0] for o in options)
    for x, y in ((a, b), (b, a)):
        x.errors.append(Issue(f"meets {y.label} near the surface with no slot between them: their sheets overlap ({vol:.1f} mm³), "
                              f"and {area:.0f} mm² would have to come off one of them — move one (offset) or delete one",
                              "collide", other=y.label))
