# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Marcel Farres and contributors. https://github.com/marcelfarres/lamina
"""Labels and marks: the room an engraved text takes, where it fits on a part, and where every part's label goes
on its sheet — on the part, or beside it with a leader line."""
from __future__ import annotations
import functools
import math
import numpy as np
import shapely
import shapely.affinity
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import nearest_points, unary_union
from shapely.strtree import STRtree
from .geometry import as_multi, each, min_rect_angle, robust



# A printed part with no room for its number carries it on a tag beside it (lamina3d/core/solid.py, print_tag): a chip one layer
# high with the number raised on it, joined to the part by a thin line, to read and snap off. A printed job is nested
# with room for the tag where it will go (lamina3d/core/nest.py).
TAG_FONT = 4.0      # mm, the least a tag's letters are: bold strokes 0.64 mm, wider than one line of a 0.4 mm nozzle
TAG_PAD = 1.0       # mm of chip round the letters
TAG_CLEAR = 1.5     # mm from a tag to every part but its own: its line is that long at least, and PETG does not fuse across it
PRINT_MARK = 5.0    # mm, a seam number on a printed panel: bold strokes 1.0 mm wide (0.75 at 4 mm), two lines of a 0.4 mm nozzle
COARSE = 0.05       # mm: the label fit's erosion runs on the outline thinned to this (Douglas-Peucker), a few hundred points for 2400; the exact check stays on the true outline, so a label never crosses an edge, but may sit a little off the roomiest spot. More mm = faster, labels move more
LOOKS = 12          # spots a label's search tries on after the first ones hold a hole: most parts with room show it by then
TURNED = str.maketrans("69", "96")   # 0, 1 and 8 turned upside down are themselves, in the stroke font and in Arial Bold


def seam_text(j) -> str:
    """A seam number as engraved: a dot after it when, turned upside down along its edge, it reads as another number
    (6 and 9, 16 and 91, 68 and 89, 18 and 81), as Pepakura marks them. 69, 96, 88 and 8 read the same both ways, and
    60 turned reads 09, which no seam is: none of these gets a dot."""
    s = str(j); t = s[::-1].translate(TURNED)
    return s + "." if set(s) <= set("01689") and t != s and t[0] != "0" else s


def tag_room(text, font):
    """The room a printed tag takes with its clearance, (w, h) upright. The stroke font's label box is wider than the
    bold printed letters at the same height (X-20 at 4 mm: 18.4 against 11.2 mm), so it holds the tag's letters too."""
    f = max(font, TAG_FONT)
    return label_box(text, f)[0] + 2 * TAG_CLEAR, f + 2 * (TAG_PAD + TAG_CLEAR)


def label_box(text, font):
    """The room an engraved label takes at `font` mm (the height of a capital): (w, h) — the stroke font's own width
    with a millimetre either side, never under 6 mm, and 1.4 capitals, which holds the descenders. The sheet
    placement and the per-piece export size a label the same way through this."""
    from .font import width
    return max(6.0, width(text, font) + 2), font * 1.4


def mark_box(x, y, text, font, rot=0.0):
    """The room a small engraved mark (a seam or dowel number, at 0.6 of the font) takes, centred on (x, y) and turned
    `rot` degrees — the mark's own turn in its part's frame; a mark on a nested part is turned by the placement too.
    `rot` None, a mark that reads upright on its sheet and is not nested yet: the room it takes at any turn."""
    if rot is None:
        w, h = (lambda b: (b[2] - b[0], b[3] - b[1]))(mark_box(0.0, 0.0, text, font).bounds)
        return Point(x, y).buffer(math.hypot(w, h) / 2, 8)
    # boxed once and kept, by the numbers' own bits (0.0 and -0.0 are two keys): a slice's marks are boxed again for
    # every new mark placed on it (lamina3d/core/modes/connectors.py), tens of thousands of boxes on a stacked model
    return _mark_box(float(x).hex(), float(y).hex(), text, float(font).hex(), float(rot).hex())


@functools.lru_cache(maxsize=4096)
def _mark_box(x, y, text, font, rot):
    from .font import width
    x, y, font, rot = map(float.fromhex, (x, y, font, rot))
    s = font * 0.6
    b = box(x - (width(text, s) + 0.6) / 2, y - s * 0.7, x + (width(text, s) + 0.6) / 2, y + s * 0.7)
    return shapely.affinity.rotate(b, rot, origin=(x, y)) if rot else b


def mark_rot(m):
    """A mark's own turn, 0 for the three-value marks. None: the mark reads upright on its sheet, and the nesting gives
    it the turn that undoes its part's (lamina3d/core/nest.py, _put)."""
    return (None if m[3] is None else float(m[3])) if len(m) > 3 else 0.0


def mark_size(m, font):
    """A mark's own font size: a seam number shrunk to fit a short edge carries it as a fifth value; `font` else."""
    return float(m[4]) if len(m) > 4 else font


SLOT_ROOM = 0.6     # mm from a slot mark's turn-proof room to the slot it names
SLOT_NEARER = 2.0   # mm nearer the slot it names than any other slot of the part, centre to slot


KEEP_CLEAR = ("orient", "joint")   # the styles of the lines a label keeps clear of: the arrows, a split's joint marks


def slot_marks(region, slots, runs, marks, font, cover=None, along=False):
    """The marks a part carries beside its slots, so the parts that go into them are found: of the first run in `runs`
    ([[(partner, text), …], …], each in the order its parts go in) that has a slot on `region` (the part's outline,
    its own frame), the first two and the last slot it has: the first two say where to begin and which way to go, the
    last where that run ends. `slots` ({partner: [slot polygons]}) are the part's cuts.
    Each mark (x, y, text, None, size) reads upright on its sheet (the nesting turns it: mark_rot), at the label's
    height or, with no room for that, at a mark's; a slot with no room beside it gets none. `along` (a band's wall,
    narrower than an upright mark at any turn): with no room for it upright, the mark reads along the wall instead,
    beside the slot (x, y, text, rot, size), and turns with its part on the sheet as a seam number does."""
    held = {q: [g for g in gs if region.distance(g) < 0.05] for q, gs in slots.items()}   # the slots of each part on this piece
    run = next((r for r in ([(q, t) for q, t in run if held.get(q, [])] for run in runs) if r), [])
    room = as_multi(region if cover is None else region.intersection(cover)).buffer(-0.3)
    if not run or room.is_empty:   # nothing to number, or a sliver with no room for a letter
        return []
    out, keep = [], [mark_box(*m[:3], mark_size(m, font), mark_rot(m)) for m in marks]
    tries = [(font / 0.6, False), (font, False)] + ([(font / 0.6, True), (font, True)] if along else [])
    closed, shell = None, unary_union([Polygon(g.exterior) for g in as_multi(room.buffer(0.3)).geoms])   # the outline, holes filled
    for q, t in dict.fromkeys(run[:2] + run[-1:]):
        others = shapely.GeometryCollection([g for o in slots if o != q for g in held[o]])   # the part's other slots, measured as one
        for size, turned in tries:                     # a mark is engraved at 0.6 of its size: the label's height, else a mark's;
            # beside its first slot, else its next (a band's ring meets each band of another family at two joints)
            if turned and closed is None:              # the outline with its notches filled, and `room` made quick to test
                closed = as_multi(room.buffer(2.5).buffer(-2.5)); shapely.prepare(room)
            found = (_along(room, closed, g, others, t, size, keep) if turned else _beside(room, shell, g, others, t, size, keep) for g in held.get(q, []))
            if m := next(filter(None, found), None):
                out.append(m); keep.append(mark_box(*m[:3], size, m[3]))
                break
    return out


def _beside(room, shell, slot, others, text, size, keep):
    """A mark of `text` beside `slot`, nearest its mouth (the end that opens past the part's edge), else on the slot's
    line just past its closed end (a crowded ring's slots leave no room between them, its middle does), with room for
    it at any turn on `room`, clear of `keep`, and nearer `slot` than any of the `others` by SLOT_NEARER, so it reads
    as that slot's → (x, y, text, None, size), or None. `shell`: the outline of `room` grown back 0.3 mm, holes filled."""
    c = list(slot.minimum_rotated_rectangle.exterior.coords)[:4]
    sides = sorted(((c[i], c[(i + 1) % 4]) for i in range(4)), key=lambda e: math.dist(*e))   # the two ends, then the two walls
    ends = [((a[0] + b[0]) / 2, (a[1] + b[1]) / 2) for a, b in sides[:2]]
    half = math.dist(*sides[0]) / 2
    depth = lambda e: (1 if shell.contains(Point(e)) else -1) * shell.boundary.distance(Point(e))   # noqa: E731  how far inside the outline
    mouth, end = sorted(ends, key=depth)               # the mouth opens past the edge, the closed end lies deep inside
    L = math.dist(mouth, end)
    dx, dy = (end[0] - mouth[0]) / L, (end[1] - mouth[1]) / L
    disc = mark_box(0.0, 0.0, text, size, None)
    r = disc.bounds[2]
    spots = [(0.5 * k, s * (half + SLOT_ROOM + r), SLOT_NEARER) for k in range(int(L / 0.5) + 1) for s in (1, -1)]   # from the mouth inward, either side
    spots += [(L + SLOT_ROOM + r + 0.5 * k, 0.0, 0.0) for k in range(int(4 * r) + 1)]   # then past the closed end: on its line, nearer is enough
    for k in range(0, len(spots), 64):                 # 64 spots at a time, in order (a slot metres long on a scaled model has thousands)
        t, off, nearer = np.array(spots[k:k + 64]).T
        x, y = mouth[0] + dx * t - dy * off, mouth[1] + dy * t + dx * off
        if (i := _first_fit(room, shapely.get_coordinates(disc)[None], x, y, slot, others, nearer, keep)) is not None:
            return (float(x[i]), float(y[i]), text, None, size)
    return None


def _first_fit(room, ring, x, y, slot, others, nearer, keep):
    """The first of the spots (x[i], y[i]) where a box with corners `ring` (around 0, 0: one for all, or one per spot)
    moved there lies on `room`, clear of `keep`, and
    is nearer `slot` than any of `others` (one collection) by `nearer` (centre to slot) → i, or None. The spots that
    fail a test are dropped before the next: few get as far as the distances."""
    i = np.arange(len(x))
    b = shapely.polygons(ring + np.stack([x, y], 1)[:, None])
    for test in [lambda b: shapely.covers(room, b)] + [lambda b, m=m: shapely.disjoint(b, m) for m in keep]:
        ok = test(b); i, b = i[ok], b[ok]
        if not i.size:
            return None
    if not others.is_empty:                            # the nearest of them farther than `slot` by `nearer`
        c = shapely.points(x[i], y[i])
        i = i[shapely.distance(c, others) > shapely.distance(c, slot) + np.broadcast_to(nearer, x.shape)[i]]
    return int(i[0]) if i.size else None


def _along(room, closed, slot, others, text, size, keep):
    """A mark of `text` that reads along a narrow wall beside `slot` (a band's notch, often as deep as it is wide, so
    it is placed by the wall, not by the slot's own axis): stepped along the wall's edge nearest the slot on `closed`
    (the outline with its notches filled: else the edge nearest is the slot's own side), either way from the slot and
    across the wall, and turned to that edge where it sits (a ring's wall curves), with room for it on `room`, clear of
    `keep`, and nearer `slot` than any of the `others` by SLOT_NEARER → (x, y, text, rot, size), or None."""
    p = slot.centroid
    edges = [q for g in closed.geoms for q in (g.exterior, *g.interiors)]
    if not edges:
        return None
    edge = min(edges, key=lambda q: q.distance(p))
    L, s0 = edge.length, edge.project(p)
    if L < 1e-6:
        return None

    def frames(q):                                     # the points on the edge `q` along it from the slot, and their tangents
        e = shapely.get_coordinates(shapely.line_interpolate_point(edge, (s0 + q[:, None] + np.array([0.0, -1.0, 1.0])) % L)).reshape(-1, 3, 2)
        t = e[:, 2] - e[:, 1]; n = np.hypot(t[:, 0], t[:, 1]); ok = n > 1e-6
        return e[ok, 0], t[ok, 0] / n[ok], t[ok, 1] / n[ok]

    e0, tx0, ty0 = frames(np.zeros(1))
    if not len(e0):
        return None
    h0 = (p.x - e0[0, 0]) * -ty0[0] + (p.y - e0[0, 1]) * tx0[0]   # the slot's middle, across the wall from its edge
    along = [(edge.project(Point(c)) - s0 + L / 2) % L - L / 2 for c in shapely.get_coordinates(slot)]
    w = (lambda q: q[2] - q[0])(mark_box(0.0, 0.0, text, size).bounds)
    # nearest the slot first, either side of it; at each, across the wall (the slot's middle need not be the wall's)
    e, tx, ty = frames(np.array([s * ((max(along) if s > 0 else -min(along)) + SLOT_ROOM + w / 2 + 0.5 * k)
                                 for k in range(int(2 * w) + 1) for s in (1, -1)]))
    rot = (np.degrees(np.arctan2(ty, tx)) + 90) % 180 - 90       # never upside down in the part's frame
    dep = h0 + np.array([0.0, 1.0, -1.0, 2.0, -2.0, 3.0, -3.0, 4.0, -4.0])
    x, y = (e[:, :1] - dep * ty[:, None]).ravel(), (e[:, 1:] + dep * tx[:, None]).ravel()
    c0, (co, si) = shapely.get_coordinates(mark_box(0.0, 0.0, text, size)), (np.cos(np.radians(rot))[:, None], np.sin(np.radians(rot))[:, None])
    ring = np.repeat(np.stack([c0[:, 0] * co - c0[:, 1] * si, c0[:, 0] * si + c0[:, 1] * co], -1), len(dep), axis=0)   # each box turned to its wall
    if (i := _first_fit(room, ring, x, y, slot, others, SLOT_NEARER, keep)) is None:
        return None
    return (float(x[i]), float(y[i]), text, float(rot[i // len(dep)]), size)


def label_rect(x, y, rot, w, h):
    """A w × h label's box, centred on (x, y) and turned `rot` degrees, as the sheet carries it."""
    return shapely.affinity.rotate(box(x - w / 2, y - h / 2, x + w / 2, y + h / 2), rot, origin=(x, y))


def fit_block(region, w, h, angles=(0, 90)):
    """Centre and turn of a w × h block lying wholly inside `region` (holes respected), or None. For each turn the
    region is laid flat along it and eroded by the block — the region overlapped with itself moved by each corner and
    each edge middle of the block, a quick stand-in for the exact erosion — and the roomiest spot of what is left
    (the centre of its largest inscribed circle) is checked exactly, then the next ones (_look_on)."""
    return _fit_block(as_multi(region), {}, w, h, angles)


def _fit_block(region, laid, w, h, angles):
    """fit_block on a MultiPolygon, its turns kept in `laid` ({angle: (turned region, its bounds, its coarse copy)}, and
    _spine_fits's eroded copies) for the next size."""
    if region.is_empty:
        return None
    for ang in angles:
        if ang not in laid:
            R = shapely.affinity.rotate(region, -ang, origin=(0, 0)) if ang else region
            # Douglas-Peucker, not the topology-preserving simplifier (it fails in the browser build's GEOS); a shape that
            # comes out invalid or empty keeps its full outline: slower, never wrong
            C = R.simplify(COARSE, preserve_topology=False)
            C = as_multi(C) if C.is_valid and not C.is_empty else R
            laid[ang] = R, R.bounds, C
        R, (x0, y0, x1, y1), C = laid[ang]
        if x1 - x0 < w - 1e-6 or y1 - y0 < h - 1e-6:
            continue        # narrower or lower than the block this way: by the third overlap below it comes out empty
        if not _spine_fits(laid, ang, w, h):
            continue
        E = C
        for dx, dy in ((w / 2, h / 2), (-w / 2, h / 2), (w / 2, -h / 2), (-w / 2, -h / 2), (w / 2, 0), (-w / 2, 0), (0, h / 2), (0, -h / 2)):
            # as one-element arrays: shapely 2.2 overlays a lone geometry with the GIL held, an array with it let go,
            # and this overlay is most of a label's fit — the parts of a sheet are fitted side by side (place_labels)
            E = robust(lambda a, b: shapely.intersection([a], [b])[0], E, _moved(C, dx, dy))
            if E is None or E.is_empty:
                break
        if E is None:
            continue
        for piece in sorted(as_multi(E).geoms, key=lambda q: -q.area):
            disc = robust(lambda q: shapely.maximum_inscribed_circle(q, 0.5), piece)
            for cx, cy in ([disc.coords[0]] if disc is not None else []) + [piece.representative_point().coords[0]]:
                if R.covers(box(cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)):
                    return _turned(cx, cy, ang)
        if spot := _look_on(R, as_multi(E), w, h):
            return _turned(*spot, ang)
    return None


def _turned(x, y, ang):
    """A block's centre on the region laid flat along `ang`, as (x, y, turn) on the region itself."""
    x, y = shapely.affinity.rotate(Point(x, y), ang, origin=(0, 0)).coords[0] if ang else (x, y)
    return float(x), float(y), float(ang)


def _look_on(R, E, w, h):
    """The centre of a w × h block on R among the centres E, where the first spots tried hold a hole or a slot that lies
    between the corners and edge middles E was made with; None when LOOKS tries find none. A spot refused rules out
    more than itself: a point p under the block that is off R is off R for every block that lies over p, and their
    centres are the block's own box round p. That box is cut out of E, so no spot that fits is ever lost."""
    for _ in range(LOOKS):
        if E is None or E.is_empty:
            return None
        piece = max(E.geoms, key=lambda q: q.area)
        disc = robust(lambda q: shapely.maximum_inscribed_circle(q, 0.5), piece)
        x, y = (disc if disc is not None else piece.representative_point()).coords[0]
        block = box(x - w / 2, y - h / 2, x + w / 2, y + h / 2)
        if R.covers(block):
            return x, y
        off = robust(lambda a, b: as_multi(a.difference(b)), block, R)
        if off is None or off.is_empty:
            return None
        p = max(off.geoms, key=lambda q: q.area).representative_point()
        E = robust(lambda a, b: as_multi(a.difference(b)), E, box(p.x - w / 2, p.y - h / 2, p.x + w / 2, p.y + h / 2))
    return None


def _moved(g, dx, dy):
    """`g` moved by (dx, dy): shapely.affinity.translate's coordinates, without its matrix."""
    return shapely.transform(g, lambda c: c + (dx, dy))


def _spine_fits(laid, ang, w, h):
    """False when no w × h block turned `ang` fits anywhere on the region laid in `laid`. A block that fits holds a disc
    of half its shorter side centred on every point of its spine (its middle line, |w − h| long), so the region eroded
    by that disc holds the whole spine: some piece of it reaches as far along the spine, and it holds the spine's
    middle and both ends — a projection and one overlap of the small eroded region instead of eight of the outline.
    One erosion for all the turns, of the coarse outline of the first turn tried (within COARSE of the true one), kept
    in `laid`; eroded by COARSE and 2 % less, as the buffer's arcs are chords: a block that fits always passes, and one
    that passes is still fitted and checked as before. In doubt (the engine throws): True."""
    r = min(w, h) / 2
    if ("eroded", r) not in laid:
        laid["eroded", r] = ang, robust(lambda g: as_multi(shapely.buffer([g], COARSE - 0.98 * r)[0]), laid[ang][2])   # an array: the GIL let go
    turned, D = laid["eroded", r]
    if D is None or D.is_empty:
        return D is None
    s, a = abs(w - h) / 2, math.radians(ang - turned + (0 if w >= h else 90))
    dx, dy = s * math.cos(a), s * math.sin(a)
    xy, k = shapely.get_coordinates(shapely.get_exterior_ring(shapely.get_parts(D)), return_index=True)
    along, first = xy @ (math.cos(a), math.sin(a)), np.flatnonzero(np.diff(k, prepend=-1))
    if (np.maximum.reduceat(along, first) - np.minimum.reduceat(along, first)).max() < 2 * s:
        return False
    ends = robust(lambda p, q: shapely.intersection([p], [q])[0], D, _moved(D, dx, dy))
    return ends is None or robust(lambda p, q: bool(shapely.intersects([p], [q])[0]), ends, _moved(D, -dx, -dy), default=True)


def fit_on_part(region, cover, w, h, marks=(), angles=(0, 90), room=0.0):
    """Where a w × h label fits whole on a part's material with `room` to spare all round — only inside `cover` when
    the part has one (a stacked layer: under the layer glued on top, which hides it) — clear of its holes and of the
    marks and arrows (boxes) already engraved on it, at the first of `angles` that holds it. None when it fits
    nowhere: a label crammed against the edge of a small part is better off beside it."""
    return _fitter(region, cover, marks, angles)(w, h, room)


def _fitter(region, cover, marks=(), angles=(0, 90)):
    """fit_on_part on one part for label after label, as fit(w, h, room): what may carry a label (the material inside
    the cover, clear of the marks) and its turns are worked out for the first and kept for the rest — place_labels
    tries up to six sizes on a part. Kept apart for the region as given and for the precision-snapped copy robust()
    tries when the geometry engine throws on it, and only once whole, so a size fails or retries as it did alone."""
    kept = {}
    def fit(r, w, h):
        k = r is region
        if k not in kept:
            on = as_multi(r if cover is None else r.intersection(cover))
            if marks:
                on = robust(lambda a, b: as_multi(a.difference(b)), on, unary_union([m.buffer(0.5) for m in marks]), default=on)
            kept[k] = on, {}
        return _fit_block(*kept[k], w, h, angles)
    return lambda w, h, room=0.0: robust(lambda r: fit(r, w + 2 * room, h + 2 * room), region, default=None)


def widest_spot(region):
    return robust(lambda r: _widest_spot(r), region, default=(0.0, 0.0, 0.0))


def _widest_spot(region):
    """The spot on a part with the most clearance all round — the centre of its largest inscribed circle: where a
    label that fits nowhere whole is still put, overrunning the outline, for the maker to trim rather than left off."""
    region = as_multi(region)
    if region.is_empty:
        return (0.0, 0.0, 0.0)
    discs = [d for d in (robust(lambda q: shapely.maximum_inscribed_circle(q, 0.5), g) for g in region.geoms) if d is not None]
    if not discs:
        return (0.0, 0.0, 0.0)
    best = max(discs, key=lambda c: c.length)
    return (float(best.coords[0][0]), float(best.coords[0][1]), 0.0)


def orient_arrows(region, longest=8.0, keep=()):
    return robust(lambda r: _orient_arrows(r, longest, keep), region, default=[])


def _orient_arrows(region, longest=8.0, keep=()):
    """Two arrows at a part's widest spot, on the LABEL layer: one up its frame's y, one shorter to the right along
    x, so every part of a model carries the same two directions and the engraved face is known to be the front. As
    (style, LineString) lines, shaft and head each, sized to the clearance there, clear of `keep` (the marks already
    engraved, as boxes); none on a part too small to hold a legible pair."""
    region = as_multi(region)
    if keep:
        region = robust(lambda a, b: as_multi(a.difference(b)), region, unary_union([k.buffer(0.6) for k in keep]), default=region)
    if region.is_empty:
        return []
    discs = [d for d in (robust(lambda q: shapely.maximum_inscribed_circle(q, 0.5), g) for g in region.geoms) if d is not None]
    if not discs:
        return []
    disc = max(discs, key=lambda c: c.length)
    (cx, cy), r = disc.coords[0], disc.length
    L = min(longest, 0.6 * r)                   # well inside the clearance: on a small part the arrows must not read as its edge
    if L < 3.0:
        return []
    out = []
    for dx, dy, length in ((0, 1, L), (1, 0, 0.65 * L)):
        tx, ty = cx + dx * length, cy + dy * length                      # the tip
        h = 0.3 * length; px, py = -dy, dx                                  # the head's half-width, across the shaft
        out.append(("orient", LineString([(cx, cy), (tx, ty)])))
        out.append(("orient", LineString([(tx - dx * h - px * h * 0.6, ty - dy * h - py * h * 0.6), (tx, ty), (tx - dx * h + px * h * 0.6, ty - dy * h + py * h * 0.6)])))
    return out


def label_angles(region):
    """The turns to try a label on a part at: upright, a quarter turn, and along the part's long side and across it
    when that side is not already square to the sheet."""
    long = -min_rect_angle(region) % 180
    if long > 90:
        long -= 180                                           # never upside down
    return (0, 90) if min(abs(long) % 90, 90 - abs(long) % 90) < 5 else (0, 90, round(long, 1), round(long + 90 if long < 0 else long - 90, 1))


def label_beside(part, w, h, turn=0.0):
    """Where a w x h label goes beside `part`, in the part's own frame: (x, y, rotation). It rests 0.8 mm off the
    outline on one of the four sides of the part turned by `turn`, in a hollow of the outline where one holds it: the
    spot that makes the box round the two smallest, so the room the nester keeps for it costs the least sheet."""
    best = None
    for side in (0, 180, 90, 270):
        g = shapely.affinity.rotate(part, turn + side, origin=(0, 0))
        x0, y0, x1, y1 = g.bounds
        slack = max(0.0, (x1 - x0 - w) / 2)
        for i in (0, -1, 1, -2, 2, -3, 3, -4, 4) if slack else (0,):       # the middle first: it wins a tie
            x = (x0 + x1) / 2 + slack * i / 4
            under = g.intersection(box(x - w / 2, y0, x + w / 2, y1))
            if under.is_empty:
                continue
            y = under.bounds[3] + 0.8 + h / 2
            area = max(x1 - x0, w) * (max(y1, y + h / 2) - y0)
            if best is None or area < best[0] - 1e-6:
                best = (area, shapely.affinity.rotate(Point(x, y), -(turn + side), origin=(0, 0)), -(turn + side))
    return best[1].x, best[1].y, best[2]


def place_labels(sh, font, tag="", place="part"):
    """Every part's label. `place` = "part": on the part itself where the whole label fits on its material — on a
    stacked layer only where the layer glued on top hides it (`placed_cover`) — upright or turned along the part,
    clear of its marks and arrows, else beside the part in free space, with a leader line to its outline; "beside":
    always beside, in the room the nester kept for it (`label_room`); "on": always on the part, but for a
    stacked layer with nothing over it (the top layer). Free space is space inside the sheet margin that no part (at the nesting gap), no earlier label and no leader line crosses, searched
    outward from the part's outline, above it first. A label with no room at the job's font is tried smaller, down to
    half, before it is put on the part's widest spot anyway, past its outline if it must, for the maker to trim in the
    laser software — counted (`crowded`) so the plan can say so. The one thing that never happens is a part coming
    out with no label at all."""
    text = lambda pc, short=False: f"{tag} {pc.engraved}" if tag and not short else pc.engraved   # `tag`: the model's short name first
    sizes = [font * sc for sc in (1.0, 0.8, 0.65)]
    # what may be engraved, best first: the full label at the font or a little under, then — a small part — the
    # part's name alone, without the model's short name, which the assembly key allows for
    forms = [(size, False) for size in sizes[:2]] + ([(size, True) for size in sizes[:2]] if tag else []) + [(sizes[2], False)] + ([(sizes[2], True)] if tag else [])

    def on_part(pc):
        """(spot, size, short) of pc's label on the part itself, spot None when it goes beside. It reads pc alone —
        not the sheet's outlines, not the labels placed before it — so a sheet's parts are fitted side by side."""
        keep = [mark_box(*m[:3], mark_size(m, font), mark_rot(m) + pc.place[3]) for m in pc.placed_marks] \
            + [ln.buffer(0.8) for s, ln in pc.placed_lines if s in KEEP_CLEAR]
        fit = _fitter(pc.placed, pc.placed_cover, keep, label_angles(pc.placed))
        for size, short in forms:                                 # down to two thirds of the font: a peg's name along the peg
            w, h = label_box(text(pc, short), size)
            if spot := fit(w, h, room=0.0 if place == "on" else min(2.0, 0.3 * size)):
                return spot, size, short
        if place == "on":                                           # the widest spot of what may be engraved
            on = pc.placed if pc.placed_cover is None else as_multi(pc.placed.intersection(pc.placed_cover))
            if not on.is_empty:
                return widest_spot(on), *forms[-1]
        return None, None, None

    for g in sh.placed:
        shapely.prepare(g)
    tree = STRtree(sh.placed)
    taken, kept = [], set()
    for k, pc in enumerate(sh.pieces if place == "beside" else ()):      # the kept rooms first: a search could take one
        if pc.label_room:
            x, y, rot, w, h = pc.label_room
            turn, dx, dy = pc.moved
            at = shapely.affinity.translate(shapely.affinity.rotate(Point(x, y), turn, origin=(0, 0)), dx, dy)
            spot = at.x, at.y, 90 - round(90 - rot - turn, 6) % 180          # never upside down: over -90, up to 90
            rect = label_rect(*spot, w, h)
            if box(0, 0, sh.W, sh.H).covers(rect):                       # not so beside a part that fills its sheet (nest._oversize)
                pc.label_pos, pc.leader = spot, tuple((q.x, q.y) for q in nearest_points(rect, pc.placed))
                pc.label_size, pc.label_short, pc.crowded = font, False, False
                taken.append(rect); kept.add(k)
    fits = each(on_part, sh.pieces) if place != "beside" else [(None, None, None)] * len(sh.pieces)
    for k, (pc, (spot, size, short)) in enumerate(zip(sh.pieces, fits)):   # in order: beside a part depends on those before
        if k in kept:
            continue
        pc.crowded = False
        if spot:
            pc.label_pos, pc.leader, pc.label_size, pc.label_short = spot, None, size, short
            taken.append(label_rect(*spot, *label_box(text(pc, short), size)))
            continue
        # beside the part: the nearest free spot wins, a smaller or shorter label close by over a full one far away;
        # then free space anywhere on the sheet with a line across whatever lies between, rather than on a part the
        # label would overrun, where it reads as part of the cut
        boxes = [(size, short, *label_box(text(pc, short), size)) for size, short in forms]
        found = beside(k, pc, boxes, sh, tree, taken) or beside(k, pc, boxes[2:], sh, tree, taken, across=True)
        if found:
            (pc.label_pos, pc.leader, rect), (pc.label_size, pc.label_short) = found[:3], found[3]
            taken.append(rect)
        else:                                                       # nowhere at all: the widest spot, counted
            size, short = forms[-1]
            pc.label_pos, pc.leader, pc.label_size, pc.label_short, pc.crowded = widest_spot(pc.placed), None, size, short, True
            taken.append(label_rect(*pc.label_pos, *label_box(text(pc, short), size)))


def beside(k, pc, boxes, sh, tree, taken, across=False, toward=None):
    """A free spot for a label beside part k, at the first of `boxes` — (size, short, w, h), best first — that has one
    on the nearest ring: ((x, y, rot), leader, rect, (size, short)) or None. Candidates lie on rings round the part's nested
    outline at growing distances, above the part first, the label upright or on its side, its near edge on the ring;
    a candidate is free when its box lies inside the sheet margin and touches no part, no label placed before it,
    and the leader from it to the part's own outline crosses no other part — unless `across`, the last resort, which
    lets the leader run over other parts and searches the whole sheet. `toward`, a point: the candidates nearest it
    first instead (a printed seam number's tag beside its seam, lamina3d.core.solid)."""
    part = pc.placed.simplify(0.5)                          # the real outline: the nesting one may hold the room reserved for this label
    W, H, m = sh.W, sh.H, sh.margin
    x0, y0, x1, y1 = pc.placed.bounds; cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    for d in (0.8, 2.0, 3.5, 6.0, 10.0, 15.0, 22.0, 32.0, 45.0, 60.0, 85.0, 120.0) + ((170.0, 240.0, 340.0) if across else ()):
        pts = []
        for ring in (g.exterior for g in as_multi(part.buffer(d, join_style=1)).geoms):
            n = max(12, int(ring.length / max(4.0, min(h for *_, h in boxes) / 2)))
            pts += [ring.interpolate(i / n, normalized=True) for i in range(n)]
        pts.sort(key=lambda q: abs((math.degrees(math.atan2(q.y - cy, q.x - cx)) - 90 + 180) % 360 - 180))   # above first, below last
        if toward is not None:
            pts.sort(key=toward.distance)
        for size, short, w, h in boxes:
            for p in pts:
                q = nearest_points(pc.placed, p)[0]                                   # where the leader lands: the part's own outline
                nx, ny = p.x - q.x, p.y - q.y; L = math.hypot(nx, ny)
                if L < 1e-6:
                    continue
                nx, ny = nx / L, ny / L
                for rot in (0, 90):
                    bw, bh = (w, h) if rot == 0 else (h, w)
                    reach = abs(nx) * bw / 2 + abs(ny) * bh / 2                     # the box's near edge sits on the ring
                    lx, ly = p.x + nx * reach, p.y + ny * reach
                    rect = box(lx - bw / 2, ly - bh / 2, lx + bw / 2, ly + bh / 2)
                    rx0, ry0, rx1, ry1 = rect.bounds
                    mm = 0.0 if across else m                       # the last resort may use the margin band, as the title does
                    if rx0 < mm or ry0 < mm or rx1 > W - mm or ry1 > H - mm:
                        continue
                    if rect.intersects(pc.placed) or any(i != k and sh.placed[i].intersects(rect) for i in tree.query(rect)) or any(rect.intersects(t) for t in taken):
                        continue
                    line = LineString([(lx, ly), (q.x, q.y)])
                    if not across and any(i != k and sh.placed[i].intersects(line) for i in tree.query(line)):
                        continue
                    start = rect.exterior.intersection(line)                           # the leader leaves the label at its edge
                    start = start.geoms[0] if start.geom_type.startswith("Multi") else start
                    sx, sy = start.coords[0] if not start.is_empty else (lx, ly)
                    return (lx, ly, rot), ((sx, sy), (q.x, q.y)), rect, (size, short)
    return None
