# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Marcel Farres and contributors. https://github.com/marcelfarres/lamina
"""Cutting a ring into pieces: across its wall, from the outline to the inner edge, each cut a line with a puzzle tab —
or, for a band's piece that slides in, a straight tongue along the way it slides.

Shared by the band lattice (a locked band's cuts, and pieces too long) and stacked ring slices (pieces too long).
The length of a piece is measured along the band — the stretch of its outline it takes — and a piece that does not
fit the sheet is always cut further, whatever the limit, so a ring never reaches the sheet-sized strip cuts of
lamina3d/core/split.py, which cut across the hollow. Each cut is placed clear of the slice's own cuts (slots, dowel holes) by
`min_feature`, as near as it can to where it should be, and with a tab where one fits."""
from __future__ import annotations
import math

import numpy as np
from shapely.geometry import LineString, Polygon
from shapely.ops import nearest_points, unary_union

from .geometry import as_multi
from .labels import mark_box, mark_rot, mark_size
from .split import MAX_PIECES, NECK, fits_rotated, give_way, joint_marks, min_tab, tab

CUT_W = 0.1                       # the width of the line a ring is cut apart along: the puzzle joint's own fit is the kerf's
STEP = 0.5                        # mm along the outline between the places a cut is tried
CLEAR = 3.0                       # a cut's tab needs this many tab widths of outline from the next cut


def tongue(c, u, a, w):
    """A straight tongue on the cut along u at c, pointing along a: its sides parallel to a, `w` wide square to a and
    `w` long — no wider at its head than at its root, so a piece slides onto it along a, where a round head only
    mates pressed in from above, and a band's piece cannot be: its slots hold it in its plane."""
    b = np.array([-a[1], a[0]]); h = w / 2 / abs(float(u @ b))
    r0, r1 = c - u * h - a * 0.01, c + u * h - a * 0.01
    return Polygon([r0, r1, r1 + a * w, r0 + a * w])


def cut_line(E, I, p, sl, mf, joint=None):
    """The line a ring is cut along from its outline at E to its inner edge at I, with a puzzle tab halfway, and
    whether the tab fit — or (None, False) where the cut would run into one of the slice's cuts or marks. With `joint` the tab
    is a straight tongue instead, along the axis joint(e, i) gives for this cut, or none (a butt cut) where it gives
    None; where it gives True a butt cut is all it asks for (whether the tab fit: None, nothing to look further for),
    and where it gives False no cut at all: a band's pieces could not slide in past a cut that way."""
    e, i = np.array([E.x, E.y]), np.array([I.x, I.y]); L = float(np.linalg.norm(i - e)); u = (i - e) / L
    straight = LineString([e - u * 1.0, i + u * 1.0])
    # the slice's holes and its engraved marks (dowel numbers): a cut through a number would split it between pieces
    cuts = [*sl.cuts, *(mark_box(*m[:3], mark_size(m, p["font"]), mark_rot(m)) for m in sl.marks)]
    if any(straight.distance(c) < mf for c in cuts):   # a distance, not a buffer per cut: 200 bands tried 800 000 of them
        return None, False
    a = None if joint is None else joint(e, i)           # after: a band's joint sweeps pieces, the dearer test
    if a is False:
        return None, False
    if a is True:
        return straight.buffer(CUT_W / 2, cap_style=2), None
    # a router's tab is wide enough for its bit to cut the socket's neck; a tongue has no neck, its socket is as wide
    bit = p["tool_d"]; need = min_tab(bit) * (1 if joint is None else NECK)
    w = min(max(p["tab"], need), L / 1.6); parts, tabbed = [straight], False
    if w >= max(2.0, need) and (joint is None or a is not None):
        c = (e + i) / 2
        t = tab(c[0], c[1], tuple(u), w, w * 1.2, 1) if joint is None else tongue(c, u, a, w)
        if sl.profile.contains(t.buffer(w * 0.25)) and not any(t.distance(cc) < mf for cc in cuts):
            parts, tabbed = [straight.difference(t), t.exterior.difference(straight.buffer(0.03, cap_style=2))], True
            if bit > 0:   # the piece the tab goes into gives way at its inside corners (bug 095), cut away with the line
                dx, dy = np.array(t.centroid.coords[0]) - c   # its own piece: the ring across the line (+ is to the left)
                parts.append(give_way(t, sl.profile.intersection(straight.buffer(-w if u[0] * dy - u[1] * dx > 0 else w, single_sided=True)), bit))
    return unary_union(parts).buffer(CUT_W / 2, cap_style=2), tabbed


def marked(sl, p, joint):
    """shorten's `joint` for butt cuts with joint marks: a cut only where its marks keep min_feature from the slice's
    holes and slots (a mark across a dowel hole next to the cut came apart in three)."""
    def clear(e, i):
        c, u = (e + i) / 2, (i - e) / np.linalg.norm(i - e)
        m = unary_union([ln for _, ln in joint_marks(c[0], c[1], u, joint)])
        return not any(m.distance(h) < p["min_feature"] for h in sl.cuts)
    return clear


def cut_marks(cut, joint):
    """split.joint_marks at the middle of a butt cut across a ring's wall, read off the thin strip the cut takes out."""
    (x0, y0), (x1, y1), (x2, y2) = cut.minimum_rotated_rectangle.exterior.coords[:3]
    ax, ay = max((x1 - x0, y1 - y0), (x2 - x1, y2 - y1), key=lambda v: math.hypot(*v))   # its length, not its width
    n, c = math.hypot(ax, ay), cut.centroid
    return joint_marks(c.x, c.y, (ax / n, ay / n), joint)


def across(E, v, edge):
    """Where a line from E, along ±v, first meets `edge` (more than a hair away), or None."""
    n = float(np.linalg.norm(v))
    if n < 1e-9:
        return None
    v = np.asarray(v) / n; e = np.array([E.x, E.y]); best = None
    for sgn in (1, -1):
        hit = LineString([e + sgn * v * 0.05, e + sgn * v * 1e4]).intersection(edge)
        for q in ([hit] if hit.geom_type == "Point" else list(getattr(hit, "geoms", []))):
            if q.geom_type == "Point" and (best is None or E.distance(q) < E.distance(best)):
                best = q
    return best


class Ring:
    """One component of a slice's ring and the cuts made in it so far: [(arclength on its outline, line, tabbed)].
    A cut ends on a hollow the ring goes round wherever one can, the nearest where it has two (a figure eight, the
    bunny's band Y-3): one that ends on a small hole in the wall (the head's Z-22, an 8 mm one) parts nothing on its
    own (bug 093). On a small hole only where no cut reaches a hollow: a bump around one."""
    def __init__(self, comp):
        self.comp, self.ext, self.L = comp, comp.exterior, comp.exterior.length
        self.holes = unary_union([LineString(r.coords) for r in comp.interiors])
        area = [Polygon(r).area for r in comp.interiors]
        # ponytail: a hollow is a hole a quarter the size of the largest at least; a measure of the wall around each
        # hole would tell a hollow from a hole in the wall better, if a model ever needs it
        hollows = [LineString(r.coords) for r, a in zip(comp.interiors, area) if a >= max(area) / 4]
        self.edges = [unary_union(hollows)] + [self.holes] * (len(hollows) < len(area)) if area else [self.holes]
        self.one_hollow = len(hollows) == 1
        self.cuts = []

    def ends(self, t, slants=(), edge=None):
        """Where a cut from the outline at arclength t can end: the nearest point of the inner `edge` (the hollows
        unless said), and that edge along each of `slants`; a solid stretch, with no inner edge, is cut straight
        across to the far side."""
        E = self.ext.interpolate(t % self.L)
        if self.holes.is_empty:
            a, b = self.ext.interpolate((t - 0.5) % self.L), self.ext.interpolate((t + 0.5) % self.L)
            return E, [across(E, (-(b.y - a.y), b.x - a.x), self.ext)]
        edge = edge or self.edges[0]
        return E, [nearest_points(E, edge)[1]] + [across(E, v, edge) for v in slants]

    def place(self, tries, sl, p, slants=(), joint=None):
        """The first of `tries` (arclengths, best first) where a cut and its tab fit, else the first where a plain cut
        fits: (t, line, tabbed), or None. `joint` as cut_line takes it; a butt cut it asks for ends the search. A cut
        clears the ring's other cuts as it clears the slots: two that met at the inner edge cut a speck of a piece
        off between them (the head's Z-3, a straight cut and a slanted one)."""
        mf = p["min_feature"]
        for edge in self.edges:                              # the hollows; a small hole only where no cut reaches one
            best = None
            for t in tries:
                E, ends = self.ends(t, slants, edge)
                for I in ends:
                    if I is None or E.distance(I) < 1e-6:
                        continue
                    line, tabbed = cut_line(E, I, p, sl, mf, joint)
                    if line is not None and any(line.distance(c[1]) < mf for c in self.cuts):
                        continue
                    if line is not None and (tabbed is not False or best is None):
                        best = (t, line, tabbed)
                        if tabbed is not False:
                            return best
            if best:
                return best
        return None

    def stretches(self):
        """The stretches of outline between neighbouring cuts, as (from, to) arclength, `to` past `from`; one closed
        stretch, the whole outline, while there is at most one cut. Which piece each is in: `_pieces`."""
        ts = sorted(c[0] % self.L for c in self.cuts)
        if len(ts) < 2:
            return [(ts[0] if ts else 0.0, (ts[0] if ts else 0.0) + self.L)]
        return [(ts[i], ts[i + 1] if i + 1 < len(ts) else ts[0] + self.L) for i in range(len(ts))]


def _between(a, b, n):
    """n arclengths spread from a to b, sorted from the middle out."""
    mid = (a + b) / 2
    return sorted((a + (b - a) * k / max(1, n - 1) for k in range(n)), key=lambda t: abs(t - mid))


def shorten(sl, p, limit, rings, geom, joint=None):
    """Cut every piece of `rings` longer than `limit` along the outline (0 = no limit), or too big for the sheet, into
    pieces that are neither, the cuts spread evenly between the ones already made. `geom` is the slice as cut so far,
    `joint` as cut_line takes it; returns (geom, cuts made, of them with no tab, pieces still too long or too big)."""
    sheet, margin, grain = p["sheet"], p["sheet_margin"], p["grain"]
    gap = CLEAR * p["tab"]
    made = plain = stuck = 0
    for rg in rings:
        if rg.holes.is_empty and fits_rotated(rg.comp, sheet, margin, grain) and not rg.cuts:
            continue                                             # solid, and no length to it: a plate, left whole
        # a ring many sheets round is a wrong setting, not a puzzle (as split.py says of a strip): a ring takes more
        # pieces than a strip does, so four times as many
        n = math.ceil(rg.L / max(1e-3, min(limit or math.inf, max(sheet) - 2 * margin)))   # a sheet all margin: no room at all
        if n > 4 * MAX_PIECES:
            sl.errors.append(f"a ring {rg.L:.0f} mm round would be cut into {n} pieces: use a bigger sheet"
                             + (" or a longer `max_length`" if limit else "") + ", a smaller model, or fewer, larger parts")
            continue
        todo, done = None, set()
        over = lambda piece, spans: (limit > 0 and sum(b - a for a, b in spans) > limit, not fits_rotated(piece, sheet, margin, grain))
        for _ in range(200):
            todo = None
            for piece, spans in _pieces(rg, geom):
                long, big = over(piece, spans)
                left = [s for s in spans if (round(s[0], 3), round(s[1], 3)) not in done]
                if (long or big) and left:
                    a, b = max(left, key=lambda s: s[1] - s[0])  # its longest stretch: the rest may be a bump's flanks
                    todo = (a, b, long)
                    break
            if todo is None:
                break
            a, b, long = todo
            closed = len(rg.cuts) < 2
            arc = b - a
            k = max(2, math.ceil(arc / limit)) if long else 2
            near = []
            if closed and not rg.cuts:
                # the first cut of a closed ring: anywhere — the even spread starts from wherever it lands
                tries = [a + rg.L * i / int(rg.L / STEP) for i in range(int(rg.L / STEP))]
            else:
                # nearest the even spread first, anywhere that keeps the piece before it within the limit: a window
                # only as wide as the slack in the spread closed to a single point on a band that needs its full count
                # (2400 mm round at 100 mm: 24 pieces of exactly 100), and one slot there left the band whole
                target = a + arc / k
                # room for a tab beside each cut; a stretch too short for that (under 2 × CLEAR tab widths: 48 mm at
                # the default tab, against a limit of 40) gets a plain cut, which only needs min_feature of room
                for room in (gap, p["min_feature"]):
                    lo, hi = a + room, min(b - room, a + limit) if long else b - room
                    if hi > lo:
                        break
                tries = _between(lo, hi, min(1600, int((hi - lo) / STEP) + 1)) if hi > lo else []
                tries.sort(key=lambda t: abs(t - target))
                # a tab is worth a little way, not a stub of a piece: near the spread first, tab or not, then the rest
                near = [t for t in tries if abs(t - target) <= arc / (4 * k)]
                tries = near + tries[len(near):]
            got = rg.place(near, sl, p, joint=joint) if not (closed and not rg.cuts) and near else None
            got = got or rg.place(tries, sl, p, joint=joint)
            if got is None and rg.cuts:
                # nowhere within the limit: anywhere in the stretch, so it is at least shorter, and cut again after
                room = gap if b - a > 2 * gap else p["min_feature"]
                wide = _between(a + room, b - room, min(1600, int((b - a - 2 * room) / STEP) + 1)) if b - a > 2 * room else []
                got = rg.place(sorted(wide, key=lambda t: abs(t - (a + limit if long else (a + b) / 2))), sl, p, joint=joint)
            if got is None:
                done.add((round(a, 3), round(b, 3)))         # another stretch of the same piece may still take a cut
                continue
            rg.cuts.append(got)
            geom = as_multi(geom.difference(got[1]))
            made += 1; plain += not got[2]
        if todo or done:                                     # a piece left too long or too big, counted once
            stuck += sum(any(over(*pc)) for pc in _pieces(rg, geom))
    return geom, made, plain, stuck


def _pieces(rg, geom):
    """The ring's pieces as cut so far, each with the stretches of its outline between neighbouring cuts. A piece is
    not always one stretch: a cut that ends on a small hole in the wall parts nothing until a second one reaches the
    hole, and the two stretches beside it, or a bump's two flanks, stay one piece (bug 093). Only a ring round one
    hollow is grouped so: there every cut that reaches the hollow parts it. A solid strip's stretches each stand alone
    (a cut across it meets the outline twice: grouped, the bunny's band Z-3 was cut to 6 mm slivers), and so do a
    figure eight's (grouped, the bunny's band Y-3 lost slivers and kept its 180 mm piece)."""
    near = [g for g in as_multi(geom).geoms if g.intersects(rg.comp)] or list(as_multi(geom).geoms)
    out = {}
    for a, b in rg.stretches():
        at = rg.ext.interpolate(((a + b) / 2) % rg.L)
        j = min(range(len(near)), key=lambda k: near[k].distance(at))
        out.setdefault(j if rg.one_hollow else (a, b), (near[j], []))[1].append((a, b))
    return list(out.values())
