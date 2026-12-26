# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Marcel Farres and contributors. https://github.com/marcelfarres/lamina
"""Frames, sections and ray casts. Everything 2D is a shapely (Multi)Polygon in a slice's local frame."""
from __future__ import annotations
import functools, math, sys
from concurrent.futures import ThreadPoolExecutor
import numpy as np
import shapely
from shapely.errors import GEOSException
import shapely.affinity
import trimesh
from shapely.geometry import Polygon, MultiPolygon, Point, LineString, MultiLineString
from shapely.ops import unary_union

try:
    import rtree  # noqa: F401 — trimesh's ray broad phase. Decided once: asking trimesh on every cast makes it compute
    HAVE_RTREE = True   # the bounds of every triangle before it finds out (0.15 s a cast on a 280k-face head, never cached)
except ImportError:                                       # the browser build has none
    HAVE_RTREE = False

# Jobs that change nothing another job reads — a part's turns on a sheet (lamina3d/core/nest.py), each part's label on the part
# itself (lamina3d/core/labels.py), each slice's own checks (lamina3d/core/checks.py) — run side by side: their time is GEOS calls, and
# shapely lets the GIL go in those (not on a lone geometry's overlay: see _fit_block in lamina3d/core/labels.py). `each` is map:
# the results in order, a job's exception raised at its own place. One pool for them all, shared by the builds a server
# runs at once, so a job must never wait on `each` itself: it would wait for a thread it holds. Four threads: a part's
# four turns; on a busy 6-core machine six fitted labels and checked slices 0–11 % faster than four (bunny,
# horse_statue, fold_lantern), and a server may slice twice at once on the same four. The browser build has no threads.
each = map if sys.platform == "emscripten" else ThreadPoolExecutor(4, thread_name_prefix="lamina").map


def frame(origin, normal, up_hint=(0, 0, 1)) -> np.ndarray:
    """4x4 local->world. Local z = normal; local y = up_hint projected onto the plane; local x = y × z."""
    n = np.asarray(normal, float); n = n / np.linalg.norm(n)
    up = np.asarray(up_hint, float)
    if abs(np.dot(up, n)) > 0.999:
        up = np.array([0.0, 1, 0]) if abs(n[1]) < 0.9 else np.array([1.0, 0, 0])
    v = up - np.dot(up, n) * n; v /= np.linalg.norm(v)
    u = np.cross(v, n)
    M = np.eye(4); M[:3, 0] = u; M[:3, 1] = v; M[:3, 2] = n; M[:3, 3] = origin
    return M


def frame_xy(origin, x_axis, y_axis) -> np.ndarray:
    """4x4 from explicit in-plane axes (orthonormalised)."""
    u = np.asarray(x_axis, float); u = u / np.linalg.norm(u)
    v = np.asarray(y_axis, float); v = v - np.dot(v, u) * u; v = v / np.linalg.norm(v)
    M = np.eye(4); M[:3, 0] = u; M[:3, 1] = v; M[:3, 2] = np.cross(u, v); M[:3, 3] = origin
    return M


def rot_about(axis, deg) -> np.ndarray:
    return trimesh.transformations.rotation_matrix(math.radians(deg), axis)[:3, :3]


def to_local(M, pts, z=False) -> np.ndarray:
    """World points in M's frame: x, y on the slice (and its z, with `z`)."""
    pts = np.atleast_2d(np.asarray(pts, float))
    p = np.c_[pts, np.ones(len(pts))]
    return (np.linalg.inv(M) @ p.T).T[:, :3 if z else 2]


def to_world(M, pts2d, z=0.0) -> np.ndarray:
    pts2d = np.atleast_2d(np.asarray(pts2d, float))
    p = np.c_[pts2d, np.full(len(pts2d), z), np.ones(len(pts2d))]
    return (M @ p.T).T[:, :3]


def into(a_M, b_M, geom):
    """Geometry in b's local plane → a's local plane (both z = 0; exact for parallel frames, close enough for small tilts)."""
    T = np.linalg.inv(a_M) @ b_M
    return shapely.affinity.affine_transform(geom, [T[0, 0], T[0, 1], T[1, 0], T[1, 1], T[0, 3], T[1, 3]])


TOUCH = 0.1        # mm: a gap under this counts as touching (glued): a count rarely fills the length to the hundredth


def layer_gap(a, b):
    """The empty space between two parallel slices, from where they really are: the distance between their planes less
    half of each thickness, 0 where they touch, overlap or stand closer than TOUCH. Not the `space` setting: a count or
    a spacing curve spreads the layers whatever it says."""
    gap = round(abs(float(np.dot(b.M[:3, 3] - a.M[:3, 3], a.M[:3, 2]))) - (a.thickness + b.thickness) / 2, 3)
    return gap if gap >= TOUCH else 0.0


def min_dims(poly):
    """Side lengths of the minimum rotated bounding rectangle (w, h), sorted: the hull measured across each of its own
    edge directions, keeping the smallest box. Not GEOS's minimum_rotated_rectangle, which comes back as a flat line
    when the hull has several points on one straight edge (slot corners on a slanted side do that) — a 120 × 660 mm
    part measured 0.0 × 125, failed as "too thin" and was never split to fit the sheet."""
    hull = poly.convex_hull
    if hull.geom_type != "Polygon":                        # a point or a line: no width
        return 0.0, float(hull.length)
    h = np.asarray(hull.exterior.coords)
    e = np.diff(h, axis=0); e = e[np.hypot(*e.T) > 1e-12]; e /= np.hypot(*e.T)[:, None]
    w, t = np.ptp(h @ e.T, axis=0), np.ptp(h @ np.c_[-e[:, 1], e[:, 0]].T, axis=0)
    k = int(np.argmin(w * t))
    return tuple(sorted((float(w[k]), float(t[k]))))


def min_rect_angle(geom):
    """The turn (degrees) that lays the long side of GEOS's minimum rotated rectangle along x: a starting angle for
    nesting and for a label along a part. Where that rectangle degenerates to a line (see min_dims) 0 is as good a
    start as any, so this does not go through min_dims."""
    r = geom.minimum_rotated_rectangle
    if r.geom_type != "Polygon":
        return 0.0
    c = np.asarray(r.exterior.coords); e = c[1:] - c[:-1]
    i = int(np.argmax(np.hypot(e[:, 0], e[:, 1])))
    return -math.degrees(math.atan2(e[i, 1], e[i, 0]))


def closed(mesh):
    """Whether the surface has no open edge: every edge is walked as often one way as the other, so every cut through it
    is closed loops. Weaker than `is_watertight`, which wants each edge used exactly twice: a solid that touches itself
    along an edge has edges used 4 or 6 times and is as closed (3DBenchy has 29 places like that, bug 108)."""
    if mesh.is_watertight:
        return True
    a, b = mesh.edges.T.astype(np.int64); n = len(mesh.vertices)
    ids, at = np.unique(np.r_[a * n + b, b * n + a], return_inverse=True)
    there, back = np.split(at.ravel(), 2)
    return len(ids) > 0 and bool((np.bincount(there, minlength=len(ids)) == np.bincount(back, minlength=len(ids))).all())


def even_odd(polys):
    """Rings sorted into faces and holes the even-odd way: a ring inside a ring is a hole, one inside that a face
    again — the symmetric difference of them all (a glyph's counters, a section's loops where there is no rtree to
    sort them). An invalid ring (a contour touching itself) is mended first."""
    return functools.reduce(lambda a, b: a.symmetric_difference(b), (g if g.is_valid else g.buffer(0) for g in polys))


# How far (mm) a section outline may move to drop points: the one place that trades fidelity for points. Every later
# step (slots, dowels, checks, nesting, labels, the plan sent to the page, the cut files) pays per point, and a laser's
# kerf (0.1-0.2 mm) and a hobby machine's positioning (about 0.05 mm) cannot reproduce finer detail. A circle of radius
# r keeps a chord every 2*sqrt(2*r*tol) mm.
SECTION_TOLERANCE = 0.02


def _section_faces(sec, M):
    """A section's closed outlines as one geometry in local 2D, None where it has none."""
    if sec is None or len(sec.entities) == 0:
        return None
    path2d, _ = sec.to_2D(to_2D=np.linalg.inv(M))
    try:
        polys = list(path2d.polygons_full)
    except ImportError:                                   # trimesh sorts loops into holes with rtree; the browser build
        loops = [p for p in path2d.polygons_closed if p is not None and p.area > 1e-6]   # has none: even-odd fill is the same
        polys = [even_odd(loops)] if loops else []
    polys = [p for p in polys if p.is_valid and p.area > 1e-6]
    return unary_union(polys) if polys else None


def _touching_faces(mesh, M):
    """The section of a mesh that touches itself, None where it has none. Where two walls lie on each other the cut runs
    along the same line twice, with its points in different places, and tracing loops through it takes a wrong turn (two
    boxes side by side lost 3 % of a layer). So nothing is traced: the lines cut the plane into cells, and a cell is
    material where a ray from it crosses the lines an odd number of times. A wall there twice counts twice, and is gone."""
    from trimesh.intersections import mesh_plane
    seg = mesh_plane(mesh, M[:3, 2], M[:3, 3])
    if not len(seg):
        return None
    seg = np.round(to_local(M, seg.reshape(-1, 3)).reshape(-1, 2, 2), 6)
    seg = seg[(seg[:, 0] != seg[:, 1]).any(axis=1)]
    cells = shapely.get_parts(shapely.polygonize(shapely.get_parts(shapely.union_all(shapely.linestrings(seg)))))
    (x0, y0), (x1, y1) = seg[:, 0].T, seg[:, 1].T
    inside = []
    for c in cells[shapely.area(cells) > 1e-6]:
        p = c.representative_point()
        at = np.flatnonzero((y0 > p.y) != (y1 > p.y))
        if (x0[at] + (p.y - y0[at]) * (x1[at] - x0[at]) / (y1[at] - y0[at]) > p.x).sum() % 2:
            inside.append(c)
    return unary_union(inside) if inside else None


def section_polygons(mesh: trimesh.Trimesh, M: np.ndarray) -> MultiPolygon:
    """Cross-section of the mesh on the local z=0 plane of M, as polygons (with holes) in local 2D."""
    sec = mesh.section(plane_origin=M[:3, 3], plane_normal=M[:3, 2])
    faces = _section_faces if mesh.is_watertight or not closed(mesh) else lambda _, at: _touching_faces(mesh, at)
    out = faces(sec, M)
    if sec is not None and not all(e.closed for e in sec.entities):
        # A plane through the mesh's own corners (a fan on a turned model) finds them to one side or the other by the last
        # digit an STL keeps, and the outline comes apart: the rib was "does not hit material" (bug 100). Cut a hair
        # beside, where no corner is. Only where the first cut lost material: a plane that just touches a hole's wall
        # (a torus) has loose ends too, and both its halves.
        beside = M.copy(); beside[:3, 3] += 1e-3 * M[:3, 2]
        again = faces(mesh.section(plane_origin=beside[:3, 3], plane_normal=M[:3, 2]), beside)
        if again is not None and (out is None or again.area > 1.001 * out.area):
            out = again
    if out is None:
        return MultiPolygon()
    # A flat wall is two triangles, and the plane crossing their diagonal leaves a point on the straight edge — at a
    # different place on every layer. The same cube with a hole came out as 100 outlines alike in shape and unlike in
    # points, and intersecting them for the stack's aligned dowels kept every point of every layer: 393,370 vertices,
    # and the job never got past "placing slices" (reported). Off they come, within SECTION_TOLERANCE. Douglas-Peucker,
    # not the topology-preserving simplify, which reads uninitialised memory in the browser's GEOS 3.12.
    lean = out.simplify(SECTION_TOLERANCE, preserve_topology=False)
    return as_multi(lean if lean.is_valid and not lean.is_empty else out)


def as_multi(g) -> MultiPolygon:
    if g is None or g.is_empty:
        return MultiPolygon()
    if isinstance(g, Polygon):
        return MultiPolygon([g])
    if isinstance(g, MultiPolygon):
        return g
    return MultiPolygon([p for p in shapely.get_parts(g) if isinstance(p, Polygon)])


def as_lines(g) -> MultiLineString:
    if g is None or g.is_empty:
        return MultiLineString()
    if isinstance(g, LineString):
        return MultiLineString([g])
    if isinstance(g, MultiLineString):
        return g
    return MultiLineString([l for l in shapely.get_parts(g) if isinstance(l, LineString)])


def robust(op, *geoms, default=None):
    """`op(*geoms)`, and when the geometry engine throws — the browser build's GEOS now and then reports
    "orientationIndex encountered NaN/Inf" from an overlay or an inscribed circle on a perfectly finite outline, where
    the desktop's never does — the same once more on precision-snapped copies (the snapping overlay is the robust
    one), else `default`: a label that goes beside its part, a thin spot not reported, beats a model that will not slice."""
    try:
        return op(*geoms)
    except GEOSException:
        try:
            return op(*[shapely.set_precision(q, 1e-6) for q in geoms])
        except GEOSException:
            return default


def lines_in_mesh(mesh, lines, span) -> list[list[tuple[float, float]]]:
    """For each line (p0, d): its inside-segments (s_in, s_out) against the mesh, s along d from p0. One cast for all
    the lines: trimesh's bookkeeping per call cost about as much as the ray itself, and a slice casts hundreds — one
    per slot and one per pair of a family in the collision check."""
    if not lines:
        return []
    D = np.asarray([d for _, d in lines], float); D /= np.linalg.norm(D, axis=1)[:, None]
    P = np.asarray([p for p, _ in lines], float); O = P - D * span
    from trimesh.ray.ray_triangle import ray_triangle_id
    if HAVE_RTREE:
        # rtree broad phase, cached on the mesh. Every hit: mesh.ray's own calls keep one of two walls at one spot
        tri, ray, locs = ray_triangle_id(mesh.triangles, O, D, triangles_normal=mesh.face_normals, tree=mesh.triangles_tree, multiple_hits=True)
    else:                                                 # the browser build: a broad phase of our own — only the triangles
        from types import SimpleNamespace                 # whose bounding sphere the line passes through are tested
        cache = mesh.metadata.setdefault("lamina_spheres", {})
        if "c" not in cache:                              # once per mesh
            tri = mesh.triangles; c = tri.mean(1)
            cache.update(c=c, r2=(np.linalg.norm(tri - c[:, None], axis=2).max(1) + 1e-6) ** 2)
        locs, ray, tri = [], [], []
        for k in range(len(lines)):
            v = cache["c"] - O[k]; t = v @ D[k]
            near = np.flatnonzero(np.einsum("ij,ij->i", v, v) - t * t <= cache["r2"])   # squared distance to the line
            tree = SimpleNamespace(bounds=mesh.bounds, intersection=lambda b, near=near: near)
            face, _, hit = ray_triangle_id(mesh.triangles, O[k:k + 1], D[k:k + 1], triangles_normal=mesh.face_normals, tree=tree, multiple_hits=True)
            locs += list(hit); ray += [k] * len(hit); tri += list(face)
    locs, ray = np.asarray(locs, float).reshape(-1, 3), np.asarray(ray, int)   # no hit at all comes back shaped (0,)
    tri = np.asarray(tri, int); touches = not mesh.is_watertight and closed(mesh); out = []
    for k in range(len(lines)):
        at = np.flatnonzero(ray == k); s = (locs[at] - P[k]) @ D[k]
        order = np.argsort(s, kind="stable"); s = s[order]
        first = np.r_[True, np.diff(s) > 1e-6] if len(s) else np.zeros(0, bool)
        if touches and len(s):                        # where it leaves one solid and enters the next at one spot is no wall
            way = np.sign(mesh.face_normals[tri[at[order]]] @ D[k]); spot = np.cumsum(first) - 1
            first &= (np.maximum.reduceat(way, np.flatnonzero(first)) == np.minimum.reduceat(way, np.flatnonzero(first)))[spot]
        s = s[first]
        if len(s) % 2:
            s = s[:-1]
        out.append([(float(s[i]), float(s[i + 1])) for i in range(0, len(s), 2) if s[i + 1] - s[i] > 0.3])
    return out


def crossings(mesh, span, frames, toward=None):
    """For each pair of slice frames (Ma, Mb): the line their planes meet on and where it runs inside the model,
    (p0, d, [(s_in, s_out) …]) — or None where the planes are parallel. With `toward`, a direction per pair, d is
    turned to point that way (a slot's open side) and the cast runs along it: a ray grazing an edge hits an odd
    number of times and the last hit is the one dropped, so the direction has to be the one the caller means."""
    lines = [plane_plane_line(Ma, Mb) for Ma, Mb in frames]
    if toward is not None:
        lines = [None if ln is None else (ln[0], -ln[1] if np.dot(ln[1], t) < 0 else ln[1]) for ln, t in zip(lines, toward)]
    segs = iter(lines_in_mesh(mesh, [ln for ln in lines if ln is not None], span))
    return [None if ln is None else (ln[0], ln[1], next(segs)) for ln in lines]


def plane_plane_line(Ma, Mb):
    """Intersection line (p0, d) of the z=0 planes of frames Ma, Mb; None if parallel."""
    na, nb = Ma[:3, 2], Mb[:3, 2]
    d = np.cross(na, nb)
    if np.linalg.norm(d) < 1e-6:
        return None
    d = d / np.linalg.norm(d)
    A = np.vstack([na, nb, d]); b = np.array([na @ Ma[:3, 3], nb @ Mb[:3, 3], 0.0])
    return np.linalg.solve(A, b), d


def sheet_shadow(a, b, squeeze=0.0):
    """How wide slice b's sheet is across slice a's plane, through all of a's sheet: the width a slot cut square through
    a must have for b to pass. Where they meet square, b's thickness. At an angle, b crosses a's slab as a slanted strip
    whose shadow on a's plane is (t_b + t_a·|cos|) / sin wide, centred on the line the planes meet on (bug 085).
    `squeeze` is taken off both sheets (a press fit asked for). Parallel planes never meet: not asked. Within 0.06° of
    square (a snowman's rings on a spine through two balls) it is under 0.003 mm wider: taken as square."""
    c = abs(float(a.M[:3, 2] @ b.M[:3, 2]))
    if c < 1e-3:
        return b.thickness - squeeze
    return (b.thickness - squeeze + (a.thickness - squeeze) * c) / math.sqrt(1 - c * c)


def rect_along(a, b, width) -> Polygon:
    """Rectangle of `width` centred on the segment a->b (2D)."""
    return LineString([a, b]).buffer(width / 2, cap_style=2)


def circle(c, d) -> Polygon:
    return Point(c).buffer(d / 2, quad_segs=24)


def dowel(c, d, shape="round") -> Polygon:
    """Dowel hole of size d at c. Shapes follow Slicer: round, square, pencil (hexagon), cross, hslot, vslot."""
    x, y = c; r = d / 2
    if shape == "square":
        return Polygon([(x - r, y - r), (x + r, y - r), (x + r, y + r), (x - r, y + r)])
    if shape == "pencil":
        return Polygon([(x + r * math.cos(a), y + r * math.sin(a)) for a in np.arange(6) * math.pi / 3])
    if shape == "pentagon":         # d across: from a flat (at the bottom) to the middle is d / 2, as a square's
        R = r / math.cos(math.pi / 5)
        return Polygon([(x + R * math.cos(a), y + R * math.sin(a)) for a in math.pi / 2 + np.arange(5) * 2 * math.pi / 5])
    if shape == "cross":
        w = d / 3
        return unary_union([rect_along((x - r, y), (x + r, y), w), rect_along((x, y - r), (x, y + r), w)])
    if shape == "hslot":
        return LineString([(x - r, y), (x + r, y)]).buffer(r / 2)
    if shape == "vslot":
        return LineString([(x, y - r), (x, y + r)]).buffer(r / 2)
    return circle(c, d)


def hole_reach(d, shape="round") -> float:
    """How far a dowel hole reaches from its centre: d/2 round, 0.71 d at a square's corner, 0.75 d at a slot's end."""
    return max(math.hypot(x, y) for x, y in dowel((0, 0), d, shape).exterior.coords)


LEVERAGE_OK = 0.8         # dowels that hold a piece: its far edge moves less than the play in their holes. 1.0 let
                           # rods carried up from a smaller layer stand in for three around the edge of a disc (0.69)


def dowel_leverage(piece, pts) -> float:
    """How well the dowels through a piece hold it: the farthest the piece reaches from their middle, over the widest
    spacing between two of them. The play in the holes lets the piece turn by about play / spacing, which its far edge
    feels × that reach — so this is how many times the holes' play the far edge can shift. Two dowels 46 mm apart in
    the middle of a 200 mm disc: 2.2. The same two near its edges: 0.55; three around near the edge: 0.64. One dowel
    is a hinge: inf. (The farthest point of a polygon from a point is one of its vertices, so the exterior is exact.)"""
    q = np.asarray(pts, float).reshape(-1, 2)
    if len(q) < 2:
        return math.inf
    spacing = np.linalg.norm(q[:, None] - q[None], axis=2).max()
    reach = np.linalg.norm(np.asarray(piece.exterior.coords) - q.mean(0), axis=1).max()
    return float(reach / spacing)


def poly_coords(mp: MultiPolygon) -> list:
    """[[exterior, hole, hole...], ...] as plain lists for JSON (bulk coordinate extraction: panels have 100s of holes)."""
    out = []
    for p in mp.geoms:
        rings = shapely.get_rings(p)
        coords = np.round(shapely.get_coordinates(rings), 4)
        parts = np.split(coords, np.cumsum(shapely.get_num_coordinates(rings))[:-1])
        out.append([r[:-1].tolist() for r in parts])
    return out


def line_coords(ml) -> list:
    return [list(map(list, np.round(np.asarray(l.coords), 4))) for l in as_lines(ml).geoms]


def thin_spots(region, mf):
    return robust(lambda r: _thin_spots(r, mf), region, default=[])


def _thin_spots(region, mf):
    """The parts of `region` too thin for too long to survive the cutter or the hand — the point of a slice that
    meets the surface at a grazing angle, a wall left between a slot and the edge — as polygons: what an opening
    (erode, then dilate) takes off, kept where it runs long enough to matter. Two sizes: thinner than `mf` for 2 × `mf`,
    or thinner than 1.5 × `mf` for 4 × `mf` and at least three times as long as wide (a spike, not the scalloped edge
    of a scanned model, whose every shallow wave the wider opening takes a shaving off). A square or 45° corner loses
    less than that and is not one. A bridge thinner than `mf` between two bodies is also among them; `trim_thin`
    leaves those alone (see there)."""
    out = []
    for w, length, ratio in ((mf, 2 * mf, 0.0), (1.5 * mf, 4 * mf, 3.0)):
        thin = robust(lambda q, half=w / 2: q.difference(q.buffer(-half).buffer(half + 0.05)), region)
        if thin is None:
            continue
        for piece in as_multi(thin).geoms:
            a, b = min_dims(piece)
            if piece.area > 0.1 * w * w and b >= length and b >= ratio * a and not any(piece.intersects(q) for q in out):   # one spot, not one per size
                out.append(piece)
    return out


def trim_thin(region, mf):
    return robust(lambda r: _trim_thin(r, mf), region, default=(region, 0))


def _trim_thin(region, mf):
    """`region` with its thin tips and slivers cut off — a blunt end where the point was, a slot open to the edge
    where the wall beside it was — and how many went. A thin spot whose removal would split the region (a bridge)
    stays: that is a part in two pieces, which the check reports as such."""
    n = 0
    for piece in thin_spots(region, mf):
        cut = robust(lambda a, b: as_multi(a.difference(b)), region, piece.buffer(0.02, join_style=2))
        if cut is not None and len(cut.geoms) == len(region.geoms) and not cut.is_empty:
            region = cut; n += 1
    return region, n


def facet_polys(pc):
    """Every flat polygon of a piece (holes included) with the frame that places it in the assembly, and its own
    thickness where that is not the part's (a folded panel's thin printed tab), else None."""
    for fc in pc["facets"]:
        M = np.array(fc["M"])
        for rings in fc["rings"]:
            poly = Polygon(rings[0], rings[1:])
            for g in shapely.get_parts(poly if poly.is_valid else poly.buffer(0)):
                if not g.is_empty:
                    yield g, M, fc.get("t")
