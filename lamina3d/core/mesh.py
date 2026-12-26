# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Marcel Farres and contributors. https://github.com/marcelfarres/lamina
"""The model as every later stage sees it: loaded, sized, turned, mended, modified, and kept for the next slice."""
from __future__ import annotations
import math
import pathlib
import numpy as np
import trimesh
from .geometry import closed
from .progress import progress
from .remesh import modify_form, moved_note

CAD_SUFFIXES = {".step", ".stp", ".brep", ".iges", ".igs"}
SQUARE_MIN, SQUARE_MAX = 0.5, 15.0   # degrees off square that square_up offers to take back


def load_cad(path) -> trimesh.Trimesh:
    """STEP / IGES / BREP via CadQuery (optional extra):  uv sync --extra cad"""
    try:
        import cadquery as cq
    except ImportError:
        raise RuntimeError("CAD import needs CadQuery: run `uv sync --extra cad` (STL/OBJ/3MF/PLY/OFF/GLB need nothing extra)") from None
    suf = pathlib.Path(path).suffix.lower()
    if suf in (".iges", ".igs"):
        raise RuntimeError("IGES is not supported — export STEP (or STL) from your CAD instead")
    shape = cq.importers.importStep(str(path)) if suf in (".step", ".stp") else cq.Workplane().add(cq.importers.importBrep(str(path)))
    solids = shape.solids().vals() or shape.vals()
    meshes = []
    for s in solids:
        verts, tris = s.tessellate(0.05, 0.2)
        meshes.append(trimesh.Trimesh([v.toTuple() for v in verts], tris))
    return trimesh.util.concatenate(meshes)


def cluster(m, cell):
    """Vertex clustering (Rossignac–Borrel): every vertex snaps to the mean of its grid cell and faces that fold flat
    go. Panels come out a little more angular than with quadric decimation, but it is plain numpy — the browser
    build, which has no fast-simplification wheel, decimates with this."""
    _, inv = np.unique(np.floor(m.vertices / cell).astype(np.int64), axis=0, return_inverse=True); inv = inv.ravel()
    v = np.zeros((inv.max() + 1, 3)); np.add.at(v, inv, m.vertices); v /= np.bincount(inv)[:, None]
    f = inv[m.faces]; f = f[(f[:, 0] != f[:, 1]) & (f[:, 1] != f[:, 2]) & (f[:, 0] != f[:, 2])]
    out = trimesh.Trimesh(v, f, process=True); out.update_faces(out.unique_faces())
    return out


def simplify(mesh, target):
    """Fewer faces, same shape: `target` of them, by quadric decimation, or where there is no wheel for that (the
    browser build) by vertex clustering. Folded panels are unfolded from it; the mesh every section is cut from and
    the one the preview ships are decimated by it too, since half a million faces put the browser's heap under
    enough pressure to hand GEOS a NaN."""
    m = mesh.copy()
    if target and len(m.faces) > target:
        try:
            import fast_simplification
            pts, faces = fast_simplification.simplify(np.asarray(m.vertices, np.float32), np.asarray(m.faces, np.int32), target_count=int(target))
            m = trimesh.Trimesh(pts, faces, process=True)
        except ImportError:
            m = cluster(m, math.sqrt(m.area / (0.433 * target)))   # a cell per target-sized equilateral triangle
    m.merge_vertices()
    m.update_faces(m.nondegenerate_faces()); m.remove_unreferenced_vertices()
    trimesh.repair.fix_normals(m)
    return m


GLTF_SUFFIXES = {".glb", ".gltf"}
GLTF_TO_MM = np.array([[1000, 0, 0, 0], [0, 0, -1000, 0], [0, 1000, 0, 0], [0, 0, 0, 1.0]])
MESH_PARAMS = ("up_axis", "rotate", "size", "scale", "shrinkwrap", "hollow", "thicken", "round", "smooth")   # all _prepare reads
_last = None   # [key, mesh, notes, {name: what was worked out from it}]: the model as last prepared


SHARP = 2 * math.atan(0.25)    # 28°: a corner this sharp is thinner than min_feature for twice its length, a thin tip
SHARP_HEIGHT = 2.0              # a sharp face is merged while its height is under this × min_face: a long sliver keeps the shape


def merge_small(mesh, least, rounds=40):
    """The faces too small to work with merged into their neighbours, the rest of the model left as it is: a face whose
    least height is under `least` (mm), or whose sharpest corner is under SHARP, has its shortest edge closed up to its
    middle, the smallest faces first, round after round until none is left (or `rounds` rounds). The shortest edge is
    the one facing the sharpest corner, so closing it takes the corner away. A long, sharp face passed the height test
    and ended a panel in a thin tip (the lion head's last four warnings, bug 045). Where a bigger facet size would
    coarsen the whole model, this touches only the slivers, the sharp faces and the small faces.
    ponytail: the shortest edge, whatever it is; a flat wide triangle with no short edge is pulled out of shape
    rather than removed, and an edge on the rim of an open surface moves that rim."""
    m = mesh
    for _ in range(rounds):
        tri = m.triangles
        edge = np.linalg.norm(tri - np.roll(tri, -1, axis=1), axis=2)        # edge i runs from corner i to corner i + 1
        height = 2 * m.area_faces / np.maximum(edge.max(1), 1e-12)
        small = np.nonzero((height < least) | ((m.face_angles.min(1) < SHARP) & (height < SHARP_HEIGHT * least)))[0]
        if not len(small):
            break
        v = np.array(m.vertices); to = np.arange(len(v)); taken = np.zeros(len(v), bool)
        for f in small[np.argsort(height[small])]:
            i = int(edge[f].argmin()); a, b = int(m.faces[f][i]), int(m.faces[f][(i + 1) % 3])
            if taken[a] or taken[b]:                                        # one closing per corner in a round
                continue
            taken[[a, b]] = True; v[a] = (v[a] + v[b]) / 2; to[b] = a
        faces = to[m.faces]
        faces = faces[(faces[:, 0] != faces[:, 1]) & (faces[:, 1] != faces[:, 2]) & (faces[:, 0] != faces[:, 2])]
        if len(faces) < 4:                                                  # nothing left to be a model: keep the last one that was
            break
        m = trimesh.Trimesh(v, faces, process=True)
        m.update_faces(m.unique_faces()); m.update_faces(m.nondegenerate_faces()); m.remove_unreferenced_vertices()
    if m is not mesh:
        trimesh.repair.fix_normals(m)
    return m


def _ears(pts):
    """The triangles [(i, j, k), …] that fill the simple polygon `pts` (n × 2, counter-clockwise) with every corner
    used, by ear clipping, or None when it cannot be filled (it crosses itself)."""
    def side(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    idx, out = list(range(len(pts))), []
    while len(idx) > 3:
        for q in range(len(idx)):
            i, j, k = idx[q - 1], idx[q], idx[(q + 1) % len(idx)]
            a, b, c = pts[i], pts[j], pts[k]
            if side(a, b, c) <= 1e-9:                         # a corner that turns in, or three in a line: no ear
                continue
            if any(m not in (i, j, k) and min(side(a, b, pts[m]), side(b, c, pts[m]), side(c, a, pts[m])) >= -1e-12 for m in idx):
                continue                                      # another corner lies in it
            out.append((i, j, k)); del idx[q]
            break
        else:
            return None
    return out + [tuple(idx)] if side(*pts[idx]) > 1e-9 else None


def flatten(mesh, pick):
    """The faces `pick` (a bool per face) made one flat face: the corners on their rim are moved onto the plane that
    fits the faces best, the corners inside go, and the rim is filled again with triangles in that plane. The faces
    next to them follow their moved corners. Returns (the new mesh, the faces of `mesh` that went: a bool per face),
    or (None, why not). The flat face's triangles are the new mesh's last faces; the faces that stay keep their order.
    ponytail: one plane through whatever is picked; half a ball becomes a disc. That is the user's choice to make."""
    if pick.sum() < 2:
        return None, "fewer than two faces are there now"
    # Found again by their place on a mesh made with another facet size, the faces come back ragged: a face in the
    # middle not found, a stray one found beside them. The biggest piece is taken, with what it encloses.
    adj = mesh.face_adjacency

    def pieces(which):
        return sorted(trimesh.graph.connected_components(adj[which[adj].all(1)], nodes=np.nonzero(which)[0]), key=len)
    pick = np.isin(np.arange(len(pick)), pieces(pick)[-1])
    for island in pieces(~pick)[:-1]:
        pick[island] = True
    faces = mesh.faces[pick]
    e = np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]])      # directed, as the faces wind
    _, inv, count = np.unique(np.sort(e, axis=1), axis=0, return_inverse=True, return_counts=True)
    rim = e[count[inv.ravel()] == 1]
    after = {int(a): int(b) for a, b in rim}
    loop = [int(rim[0, 0])] if len(rim) else []
    while loop and after[loop[-1]] != loop[0] and len(loop) <= len(rim):
        loop.append(after[loop[-1]])
    if len(loop) < 3 or len(after) != len(rim) or len(loop) != len(rim):
        return None, "they are not one piece with one rim (several pieces, a hole in the middle, or the whole model)"
    area = mesh.area_faces[pick]
    n = (mesh.face_normals[pick] * area[:, None]).sum(0); n /= np.linalg.norm(n) or 1.0
    if (mesh.face_normals[pick] @ n).min() < 0.05:
        return None, "they turn more than a quarter turn away from each other"
    o = (mesh.triangles_center[pick] * area[:, None]).sum(0) / area.sum()
    v = np.array(mesh.vertices)
    v[loop] -= ((v[loop] - o) @ n)[:, None] * n
    u = np.cross(n, [1.0, 0, 0] if abs(n[0]) < 0.9 else [0, 1.0, 0]); u /= np.linalg.norm(u)
    tris = _ears(np.c_[(v[loop] - o) @ u, (v[loop] - o) @ np.cross(n, u)])
    if tris is None:
        return None, "their rim crosses itself when it is laid flat"
    new = trimesh.Trimesh(v, np.r_[mesh.faces[~pick], np.asarray(loop)[np.asarray(tris)]], process=False)
    new.remove_unreferenced_vertices()
    new.metadata.update(mesh.metadata)
    return new, pick


def load_mesh(path, params, notes=None, surface=False):
    """The model as every later stage sees it. The last one is kept: a new project name, a sheet, a thickness reslices
    without loading and remeshing it again (a second or more of every slice, many more in the browser). `surface`:
    the technique cuts the surface itself (Mode.surface), so an open edge is kept, not mended.
    ponytail: one model kept, so two server clients take turns missing it; key it per client if that ever shows."""
    global _last
    path = pathlib.Path(path)
    progress("loading the model", 0.02)
    st = path.stat()
    key = (str(path.resolve()), st.st_size, st.st_mtime_ns, surface, repr([params.get(k) for k in MESH_PARAMS]))
    hit = _last                                     # read once: another request thread may replace it meanwhile
    if not hit or hit[0] != key:
        said = []
        hit = _last = [key, _prepare(path, params, said, surface), said, {}]
    if notes is not None:
        notes.extend(hit[2])
    mesh = hit[1].copy()
    mesh.metadata["lamina_key"] = key              # which prepared model it is a copy of, for reuse()
    return mesh


def kept(mesh):
    """What is kept with the prepared model `mesh` is a copy of, by name (the preview, the square-up offer, the parts
    plan.build made from it): its dict, or a new one kept nowhere once another model has taken its place."""
    hit = _last                                     # read once: another request thread may replace it meanwhile
    return hit[3] if hit and hit[0] == mesh.metadata.get("lamina_key") else {}


def reuse(mesh, name, make):
    """`make(mesh)`, worked out once per prepared model and kept with it: the preview the 3D view shows (7 s of every
    slice in the browser), the square-up offer (half a second). Anything else is made fresh."""
    store = kept(mesh)
    if name not in store:
        store[name] = make(mesh)
    return store[name]


def _clean(mesh, surface):
    """Vertices merged and the faces that hold nothing dropped, in place. A triangle with a repeated corner goes. Of the
    faces that lie on each other, those wound opposite ways cancel out — the wall where two touching solids meet,
    which encloses nothing — and of those wound alike one stays. A needle of a triangle, thinner than can be measured,
    stays while the surface is closed: its long edges are two different edges, and without it the surface is torn along
    it (3DBenchy lost 11 of them, was read as open, and came out as a coarse remesh up to 16 mm off, bug 108)."""
    mesh.merge_vertices()
    f = mesh.faces
    mesh.update_faces((f[:, 0] != f[:, 1]) & (f[:, 1] != f[:, 2]) & (f[:, 2] != f[:, 0]))
    f = mesh.faces
    _, same = np.unique(np.sort(f, axis=1), axis=0, return_inverse=True); same = same.ravel()
    way = np.where((f[:, 0] < f[:, 1]) ^ (f[:, 1] < f[:, 2]) ^ (f[:, 2] < f[:, 0]), 1, -1)     # which way round its corners run
    net = np.bincount(same, weights=way)[same]
    if surface or not net.any():                      # a sheet with two sides, front on back: one of them is the sheet
        mesh.update_faces(mesh.unique_faces())
    elif len(same) > same.max() + 1:
        most = np.flatnonzero(way * net > 0)          # wound the way most of the faces at that place are: the first of them
        mesh.update_faces(most[np.unique(same[most], return_index=True)[1]])
    if not closed(mesh):
        mesh.update_faces(mesh.nondegenerate_faces())


def _prepare(path, params, notes, surface):
    mesh = load_cad(path) if path.suffix.lower() in CAD_SUFFIXES else trimesh.load(path, force="mesh")
    # `size` is the model's own, along the file's axes, and is applied before any turn: aimed at the world axes after
    # the turn, as it used to be, a bear made 500 mm tall and then stood up along x was 500 mm long and half as big
    # again (034). The page shows and takes the numbers along the view's axes and keeps them on the model's.
    frame = np.eye(4)                                 # the file's coordinates → the model's: every scale, turn and move below

    def move(T):
        nonlocal frame
        mesh.apply_transform(T); frame = T @ frame

    def scale(s):
        move(np.diag([*(np.ones(3) * s), 1.0]))
    if path.suffix.lower() in GLTF_SUFFIXES:          # glTF is in metres with y up, by its specification: mm, z up here
        move(GLTF_TO_MM)
        if max(mesh.extents) > 10_000:
            notes.append(f"the model is {max(mesh.extents) / 1000:.3g} m across: a GLB file is read in metres, and this "
                         "one was probably saved in mm. Set size to its real size")
    size = params.get("size") or []
    if any(size):
        tgt = np.array([s if s else 0 for s in (list(size) + [0, 0, 0])[:3]], float)
        ext = mesh.extents
        if (tgt > 0).sum() == 1:                      # one value → uniform
            i = int(np.argmax(tgt)); scale(tgt[i] / ext[i])
        else:
            scale([tgt[i] / ext[i] if tgt[i] > 0 else 1 for i in range(3)])
    if params["scale"] != 1:                          # multiplies the target size when one is set
        scale(params["scale"])
    if params["up_axis"] != "z":
        src = "xyz".index(params["up_axis"])
        move(trimesh.geometry.align_vectors(np.eye(3)[src], [0, 0, 1]))
    rot = params.get("rotate") or [0, 0, 0]
    if any(rot):
        move(trimesh.transformations.euler_matrix(*np.radians(rot[:3]), "sxyz"))
    if max(mesh.extents) < 5:                         # Blender writes metres: a 100 mm cube arrives 0.1 mm across
        notes.append(f"the model is only {max(mesh.extents):.3g} mm across — saved in metres or centimetres? Set size "
                     "to its real size in mm (100 mm cube: size 100)")
    # Folded panels are cut from the surface itself, so an open edge is the input and not a defect: a clothing
    # pattern, a mask, a shell with a neck hole is panelled around its boundary. Mending first closed exactly those
    # into solids — the decision has to come before the repair, not after it fails: that is `surface`.
    # vertices merged and duplicate faces dropped for every model: a surface exported twice over itself is watertight
    # and even-odd reads it as empty, so it has to become one surface before anything asks what is inside it
    tight = closed(mesh)
    _clean(mesh, surface)
    if not closed(mesh) and not surface:              # a union that left a seam, a scan with a hole: mend before anything drastic
        trimesh.repair.fill_holes(mesh)
    if not mesh.is_winding_consistent:                # a patch wound the wrong way: turned, so that inside is one thing
        trimesh.repair.fix_normals(mesh)
    if not tight and closed(mesh):
        notes.append("mesh was not watertight: mended (vertices merged, duplicate faces dropped, holes filled) and sliced as modelled")
    if surface and not closed(mesh):
        notes.append("open surface (not a closed solid): panelled as it is — its boundary edges stay open and carry "
                     "no joints, and a hole in the surface stays a hole")
    auto = not closed(mesh) and not surface and not params["shrinkwrap"]
    sized = mesh.extents.copy()                       # before modify form grows it: what a scale acts on (the cap's fix)
    before, first = mesh, len(notes)
    if params["shrinkwrap"] or params["hollow"] or params["thicken"] or params["round"] or auto:
        if auto:                                      # the finest grid, and smoothed: a scan's noise goes with its holes
            notes.append("mesh is not watertight and could not be mended — remeshed on a fine grid and smoothed (set shrinkwrap to choose the resolution)")
        progress("modify form: remeshing", 0.06)
        mesh = modify_form(mesh, params, notes, fine=auto)
    if params["smooth"] or auto:                      # Taubin: a volume-preserving Laplacian, so pointy vertices soften and nothing shrinks
        progress("smoothing", 0.16)
        mesh = mesh.copy(); trimesh.smoothing.filter_taubin(mesh, iterations=int(params["smooth"] or 10))
    if mesh is not before:                            # modify form or smooth changed the surface: say how far
        moved = moved_note(before, mesh, both=not params["hollow"])
        if len(notes) > first:
            notes[-1] += "; " + moved
        else:
            notes.append("smoothing: " + moved)
    move(trimesh.transformations.translation_matrix(-mesh.bounds.mean(0)))
    mesh.metadata["sized_extents"] = sized
    # what the user marks on the model and keeps by its place (the removed faces of a folded model) is kept in the file's
    # coordinates and brought here with this, so it follows the model when its size or its rotation changes
    mesh.metadata["frame"] = frame
    return mesh


def square_up(mesh, rot):
    """The `rotate` that puts a boxy model's flat faces back on the axes, and how many degrees off it sits — or None.
    A box a few degrees off square (a slider at 85 instead of 90, a CAD export that came out tilted) stacks as a
    staircase and reads as "not my cube". Only for models that are mostly flat faces on their own box: an organic
    shape has no square to return to, and a model turned further than SQUARE_MAX was turned on purpose."""
    to_box, _ = trimesh.bounds.oriented_bounds(mesh)
    R = to_box[:3, :3]
    P = np.zeros((3, 3))                                 # the quarter turns that bring the box closest to how it sits now
    for i, row in enumerate(R.T):
        j = int(np.argmax(np.abs(row))); P[i, j] = np.sign(row[j])
    Q = P @ R
    off = float(np.degrees(np.arccos(np.clip((np.trace(Q) - 1) / 2, -1, 1))))
    if not SQUARE_MIN < off <= SQUARE_MAX or np.linalg.det(P) < 0:
        return None
    flat = (np.abs(mesh.face_normals @ Q.T).max(1) > np.cos(np.radians(1))) @ mesh.area_faces / mesh.area
    if flat < 0.5:
        return None
    M = Q @ trimesh.transformations.euler_matrix(*np.radians((list(rot or []) + [0, 0, 0])[:3]), "sxyz")[:3, :3]
    R4 = np.eye(4); R4[:3, :3] = M
    return [round(float(np.degrees(a)), 1) + 0.0 for a in trimesh.transformations.euler_from_matrix(R4, "sxyz")], off
