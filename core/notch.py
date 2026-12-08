"""Slots where one slice family crosses another.

For a crossing pair (A gets the slot, B passes through it) the A∩B line is cast against the mesh; every
in-mesh segment (limited to where both slices actually have material — half-slices are clipped) becomes one slot
in A, open toward A's insertion side, reaching `ratio` of the segment from that side. B gets the complementary
slot (1 − ratio) from the other side, so the two always meet.
"""
from __future__ import annotations
import math
import numpy as np
import shapely
from shapely.geometry import Polygon, LineString
from shapely.ops import unary_union
from .geometry import crossings, sheet_shadow, to_local, rect_along, circle

RELIEF_ROOM = 0.05   # mm on the radius: a relief exactly the bit's size leaves the bit no room, and CAM skips it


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
