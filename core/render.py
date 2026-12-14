"""Pictures of a plan for an AI assistant, drawn with numpy and Pillow only (what Lamina already ships).

An assistant reads several fixed views with labels on the picture far better than one free camera, so `views_png`
draws the assembled model from four named directions on one common scale, and `sheet_png` draws one cut sheet. Every
part carries its label in a white box, never colour alone: the axis triad has letters, the height ruler has numbers,
a part outline is a darker shade of its colour. `highlight` answers "where is R-1a?": those parts are coloured on top
of the rest, which turns grey and unlabelled. Only the MCP tools use this module; the page and the browser build do not.
"""
from __future__ import annotations
import functools
import io
from collections import namedtuple
import numpy as np
import trimesh
from PIL import Image, ImageDraw, ImageFont
from shapely.geometry import MultiPolygon, Polygon
from .solid import assembled

VIEW_NAMES = ("iso", "front", "right", "top")
# view -> (direction the camera looks along, screen-up vector, caption); model frame, Z up, mm
_VIEWS = {"iso": ((-1, 1, -0.8), (0, 0, 1), "iso"), "front": ((0, 1, 0), (0, 0, 1), "front (looking +Y)"),
          "right": ((-1, 0, 0), (0, 0, 1), "right (looking -X)"), "top": ((0, 0, -1), (0, 1, 0), "top (looking -Z)")}
OKABE_ITO = [(230, 159, 0), (86, 180, 233), (0, 158, 115), (240, 228, 66), (0, 114, 178), (213, 94, 0), (204, 121, 167)]
GREY = (190, 190, 190)
SS = 2                      # supersampling: parts are drawn at twice the size, then shrunk
TITLE_H = 30                # px above the pictures for the title line
FEATURE_ANGLE = np.radians(30)    # neighbouring faces bent more than this make an outline edge
SMALL_PX = 40               # a highlighted part smaller than this on screen gets its label beside it, on a leader line
_Scene = namedtuple("_Scene", "labels tris normals part edges edge_faces edge_part")


@functools.cache
def _font(size: int = 13):
    """A font that exists on this machine: Linux CI and Docker may have none of the named ones."""
    for name in ("DejaVuSans.ttf", "arial.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default(size=size)


def _nice(x: float) -> float:
    """The largest 1, 2 or 5 x 10^k that is at most x."""
    return max((m * 10 ** k for k in range(-1, 5) for m in (1, 2, 5) if m * 10 ** k <= x), default=x)


def _fit(text: str, width: float, font) -> str:
    while len(text) > 1 and font.getlength(text) > width:
        text = text[:-2] + "…"
    return text


def _png(img) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _check_highlight(plan, highlight) -> set:
    known = {pc["label"] for sl in plan["slices"] for pc in sl["pieces"]}
    if missing := set(highlight) - known:
        raise ValueError(f"no part labelled {', '.join(sorted(missing))}")
    return set(highlight)


def _colours(coloured):
    """One Okabe-Ito colour per coloured part, cycling; grey for the others (never colour alone: labels carry the meaning)."""
    base, k = [], 0
    for c in coloured:
        base.append(OKABE_ITO[k % len(OKABE_ITO)] if c else GREY)
        k += bool(c)
    return np.array(base, float)


# ---- labels and marks, shared by the views and the sheet --------------------------------------------------------

def _put_label(d, font, text, xy, taken, size_px, bounds) -> bool:
    """Draw `text` in a white box at xy. A small part (size_px under SMALL_PX) gets its box beside it with a leader
    line. False, nothing drawn, when every spot would cover a label already drawn or leave the picture."""
    x, y = xy
    offsets = [(0, 0)] if size_px >= SMALL_PX else [(34, -24), (-34, -24), (34, 24), (-34, 24), (0, -42), (0, 42)]
    for dx, dy in offsets:
        tb = d.textbbox((x + dx, y + dy), text, font=font, anchor="mm")
        box = (tb[0] - 2, tb[1] - 1, tb[2] + 2, tb[3] + 1)
        if box[0] < 0 or box[1] < 0 or box[2] > bounds[0] or box[3] > bounds[1]:
            continue
        if any(box[0] < t[2] and t[0] < box[2] and box[1] < t[3] and t[1] < box[3] for t in taken):
            continue
        if dx or dy:
            d.line([x, y, x + dx, y + dy], fill="black", width=1)
            d.ellipse([x - 2, y - 2, x + 2, y + 2], fill="black")
        d.rectangle(box, fill="white", outline="black")
        d.text((x + dx, y + dy), text, fill="black", font=font, anchor="mm")
        taken.append(box)
        return True
    return False


def _scale_bar(d, font, px_per_mm, right, y, max_px) -> float:
    """A bar of 1, 2 or 5 x 10^k mm, at most max_px long, ending at `right`; returns its length in mm."""
    mm = _nice(max_px / px_per_mm)
    L = mm * px_per_mm
    d.line([right - L, y, right, y], fill="black", width=3)
    d.text((right - L / 2, y - 12), f"{mm:g} mm", fill="black", font=font, anchor="mm")
    return mm


# ---- the assembled model ----------------------------------------------------------------------------------------

def _outline_edges(m: trimesh.Trimesh):
    """Edges worth drawing as a line: where neighbouring faces bend by more than FEATURE_ANGLE, and boundary edges.
    Returns the vertex pairs (E, 2) and, for each edge, the two faces it belongs to (E, 2; a boundary edge twice)."""
    sharp = m.face_adjacency_angles > FEATURE_ANGLE
    once = trimesh.grouping.group_rows(m.edges_sorted, require_count=1)
    faces = np.vstack([m.face_adjacency[sharp], np.repeat(m.edges_face[once][:, None], 2, axis=1)])
    return np.vstack([m.face_adjacency_edges[sharp], m.edges_sorted[once]]), faces


def _scene(plan) -> _Scene:
    """Every part's triangles and outline edges in one set of arrays, so a view is a few numpy operations."""
    meshes = [(pc["label"], assembled(plan, pc["label"])) for sl in plan["slices"] for pc in sl["pieces"]]
    meshes = [(lb, m) for lb, m in meshes if len(m.faces)]
    if not meshes:
        raise ValueError("the plan has no parts to draw")
    tris, normals, part, edges, edge_faces, edge_part = [], [], [], [], [], []
    n_faces = 0
    for i, (_, m) in enumerate(meshes):
        ev, ef = _outline_edges(m)
        tris.append(m.vertices[m.faces]); normals.append(m.face_normals); part.append(np.full(len(m.faces), i))
        edges.append(m.vertices[ev]); edge_faces.append(ef + n_faces); edge_part.append(np.full(len(ev), i))
        n_faces += len(m.faces)
    cat = np.concatenate
    return _Scene([lb for lb, _ in meshes], cat(tris), cat(normals), cat(part), cat(edges), cat(edge_faces), cat(edge_part))


def _basis(look, up):
    f = np.array(look, float); f /= np.linalg.norm(f)
    r = np.cross(f, up); r /= np.linalg.norm(r)
    return r, np.cross(r, f), f            # screen x, screen y, depth (away from the camera)


def _paint(d, tp, tc, td, ep, ec, ed):
    """Painter's algorithm, far to near: triangles tp (N,3,2) with colours tc and depths td, and outline lines ep
    (M,2,2) with colours ec and depths ed, each line sorted just after the faces it borders."""
    n = len(tp)
    polys, lines = tp.reshape(n, 6).tolist(), ep.reshape(len(ep), 4).tolist()
    tc, ec = [tuple(c) for c in tc.tolist()], [tuple(c) for c in ec.tolist()]
    # ponytail: painter's algorithm by mean depth; crossing parts (interlocked slots) can show a sliver wrong. A numpy
    # z-buffer fixes it if the pictures mislead.
    for i in np.argsort(-np.r_[td, ed], kind="stable").tolist():
        if i < n:
            d.polygon(polys[i], fill=tc[i], outline=tc[i])
        else:
            d.line(lines[i - n], fill=ec[i - n], width=SS)


def _z_ruler(d, font, y_of, lo, hi):
    """Height ticks at round numbers, labelled in mm, on the left edge."""
    step = _nice((hi - lo) / 4)
    d.line([6, y_of(lo), 6, y_of(hi)], fill="black", width=1)
    for z in np.arange(np.ceil(lo / step) * step, hi + 1e-9, step):
        y = y_of(z)
        d.line([6, y, 12, y], fill="black", width=1)
        d.text((15, y), f"{round(z, 6):g}", fill="black", font=font, anchor="lm")


def _draw_view(sc: _Scene, name, s, mid, cell, highlight, points):
    """One view as a cell x cell image. s = px per mm at supersampled size and mid = the model's centre on this view's
    screen axes: the caller gives both, so that all views of a picture share one scale. Returns (image, labels left
    out for overlap, scale bar in mm)."""
    look, up, caption = _VIEWS[name]
    r, u, f = _basis(look, up)
    big = cell * SS
    to_px = lambda P: np.c_[(P @ r - mid[0]) * s + big / 2, big / 2 - (P @ u - mid[1]) * s]   # noqa: E731
    light = -f + 0.4 * u; light /= np.linalg.norm(light)
    coloured = np.array([not highlight or lb in highlight for lb in sc.labels])
    base = _colours(coloured)
    tri_depth = sc.tris.mean(1) @ f
    # no back-face culling: the part meshes' caps do not all wind the same way
    tri_col = (base[sc.part] * (0.45 + 0.55 * np.abs(sc.normals @ light))[:, None]).astype(int)
    edge_col = (base[sc.edge_part] * 0.4).astype(int)       # an outline is a darker shade of the part's own colour
    edge_depth = np.minimum(tri_depth[sc.edge_faces[:, 0]], tri_depth[sc.edge_faces[:, 1]]) - 1e-3
    tri_px = to_px(sc.tris.reshape(-1, 3)).reshape(-1, 3, 2)
    edge_px = to_px(sc.edges.reshape(-1, 3)).reshape(-1, 2, 2)
    img = Image.new("RGB", (big, big), "white")
    for on in ((False, True) if highlight else (True,)):    # the grey parts first: a highlighted part is never covered by one
        t, e = coloured[sc.part] == on, coloured[sc.edge_part] == on
        _paint(ImageDraw.Draw(img), tri_px[t], tri_col[t], tri_depth[t], edge_px[e], edge_col[e], edge_depth[e])
    img = img.resize((cell, cell), Image.LANCZOS)
    d, font = ImageDraw.Draw(img), _font()
    taken, hidden = [], []
    for i in np.flatnonzero(coloured):                      # labels on top, each in a white box
        V = sc.tris[sc.part == i].reshape(-1, 3)
        xy = to_px(V[np.argmin(V @ f)][None])[0] / SS       # on the vertex nearest the camera: a ring's centroid is in its hole
        if not _put_label(d, font, sc.labels[i], xy, taken, float(np.ptp(to_px(V) / SS, axis=0).max()), (cell, cell)):
            hidden.append(sc.labels[i])
    d.text((8, 6), caption, fill="black", font=font)
    mm = _scale_bar(d, font, s / SS, cell - 30, cell - 30, 0.3 * cell)
    if hidden:
        d.text((cell - 8, 6), f"{len(hidden)} labels hidden (overlap)", fill="black", font=font, anchor="ra")
    if name in ("front", "right"):                          # seen level: in iso the height on screen is not Z alone
        _z_ruler(d, font, lambda z: to_px(np.array([[0.0, 0.0, z]]))[0, 1] / SS, sc.tris[..., 2].min(), sc.tris[..., 2].max())
    o = np.array([40, cell - 40])                           # axis triad: X, Y, Z as they point in this view, each lettered
    for letter, a in zip("XYZ", np.eye(3)):
        v = np.array([a @ r, -(a @ u)])
        if np.linalg.norm(v) > 0.15:
            e = o + 28 * v
            d.line([*o, *e], fill="black", width=2)
            d.text(tuple(e + 6 * v / np.linalg.norm(v)), letter, fill="black", font=font, anchor="mm")
        else:                                               # pointing at or away from the camera
            d.text(tuple(o), f"{letter}{'·' if a @ f < 0 else '×'}", fill="black", font=font, anchor="mm")
    for p in points:                                        # last, over everything
        x, y = to_px(np.array([p["xyz"]], float))[0] / SS
        text = str(p["name"])
        rad = max(11, font.getlength(text) / 2 + 5)
        d.ellipse([x - rad, y - rad, x + rad, y + rad], fill="white", outline="black", width=2)
        d.text((x, y), text, fill="black", font=font, anchor="mm")
    return img, hidden, mm


def views_png(plan, highlight=(), points=(), views=VIEW_NAMES, cell=512):
    """The assembled model as a PNG: `views` in a grid (1 view one cell, 2 side by side, 3 or 4 as 2 x 2) under a title
    line, all on one scale. highlight = part labels to colour (empty: every part coloured); points = [{"name": "P1",
    "xyz": [x, y, z]}] in the model frame, mm, drawn as numbered markers. Returns (png bytes, info) with info =
    {"views": [{"name", "hidden": labels left unlabelled because they would overlap}], "scale_mm", "frame", "size"}."""
    if bad := [v for v in views if v not in _VIEWS] or ([] if views else ["(none)"]):
        raise ValueError(f"unknown view {', '.join(bad)}; choose from {', '.join(VIEW_NAMES)}")
    highlight = _check_highlight(plan, highlight)
    sc = _scene(plan)
    V = sc.tris.reshape(-1, 3)
    axes = {v: _basis(*_VIEWS[v][:2]) for v in views}
    # one scale for every view: the widest or tallest extent of any of them fits 82 % of a cell
    s = 0.82 * cell * SS / max(np.ptp(V @ ax) for r, u, _ in axes.values() for ax in (r, u))
    cols, rows = (1 if len(views) == 1 else 2), (len(views) + 1) // 2
    out = Image.new("RGB", (cols * cell, rows * cell + TITLE_H), "white")
    d, font = ImageDraw.Draw(out), _font()
    infos = []
    for k, name in enumerate(views):
        r, u, _ = axes[name]
        mid = ((V @ r).max() + (V @ r).min()) / 2, ((V @ u).max() + (V @ u).min()) / 2
        img, hidden, mm = _draw_view(sc, name, s, mid, cell, highlight, points)
        x, y = (k % 2) * cell, (k // 2) * cell + TITLE_H
        out.paste(img, (x, y))
        d.rectangle([x, y, x + cell - 1, y + cell - 1], outline=(120, 120, 120))
        infos.append({"name": name, "hidden": hidden})
    size = V.max(0) - V.min(0)
    title = f"{len(sc.labels)} parts · model frame, mm, Z up · size {size[0]:.0f} × {size[1]:.0f} × {size[2]:.0f}"
    if highlight:
        title += f" · highlighted {', '.join(sorted(highlight))}"
    d.text((8, 8), _fit(title, cols * cell - 16, font), fill="black", font=font)
    return _png(out), {"views": infos, "scale_mm": mm, "frame": "model frame, mm, Z up", "size": [round(float(v), 1) for v in size]}


# ---- one cut sheet ----------------------------------------------------------------------------------------------

def sheet_png(plan, sheet, width=1024, highlight=()):
    """One cut sheet as a PNG: each piece's outline from piece["placed"] (sheet coordinates, y up), its label at a
    point inside it, the sheet rectangle, a scale bar and the title "sheet N of M". `sheet` counts from 0, as
    piece["place"][0] does. highlight as in views_png. Returns (png bytes, {"hidden": labels left unlabelled
    because they would overlap, "parts": every label on this sheet})."""
    highlight = _check_highlight(plan, highlight)
    W, H = plan["sheet"]
    n = plan["sheets"]
    if not 0 <= sheet < n:
        raise ValueError(f"sheet {sheet} does not exist: the plan has {n} (0 to {n - 1})")
    pieces = [pc for sl in plan["slices"] for pc in sl["pieces"] if pc["place"][0] == sheet and pc.get("placed")]
    margin = 12
    k = (width - 2 * margin) / W                            # px per mm
    height = int(TITLE_H + H * k + margin + 30)
    to_px = lambda ring: [((margin + x * k) * SS, (TITLE_H + (H - y) * k) * SS) for x, y in ring]   # noqa: E731
    img = Image.new("RGB", (width * SS, height * SS), "white")
    d = ImageDraw.Draw(img)
    d.rectangle(to_px([(0, H), (W, 0)]), fill=(246, 246, 246), outline="black", width=SS)
    coloured = [not highlight or pc["label"] in highlight for pc in pieces]
    base = _colours(coloured)
    # the biggest outline first: a part can be nested in another's hole, and that hole's fill would paint over it
    for pc, b in sorted(zip(pieces, base), key=lambda t: -max(Polygon(ext).area for ext, *_ in t[0]["placed"])):
        for ext, *holes in pc["placed"]:
            d.polygon(to_px(ext), fill=tuple(int(v) for v in b), outline=_dark(b), width=SS)
            for ring in holes:
                d.polygon(to_px(ring), fill=(246, 246, 246), outline=_dark(b), width=SS)
    img = img.resize((width, height), Image.LANCZOS)
    d, font = ImageDraw.Draw(img), _font()
    taken, hidden = [], []
    for pc, c in zip(pieces, coloured):
        if c:
            shape = max(MultiPolygon([Polygon(ext, holes) for ext, *holes in pc["placed"]]).geoms, key=lambda g: g.area)
            xy = to_px([shape.representative_point().coords[0]])[0]
            x0, y0, x1, y1 = shape.bounds
            if not _put_label(d, font, pc["label"], (xy[0] / SS, xy[1] / SS), taken, max(x1 - x0, y1 - y0) * k, (width, height)):
                hidden.append(pc["label"])
    title = f"sheet {sheet + 1} of {n} · {W:g} × {H:g} mm"
    if highlight:
        title += f" · highlighted {', '.join(sorted(highlight))}"
    d.text((8, 8), _fit(title, width - 16, font), fill="black", font=font)
    _scale_bar(d, font, k, width - margin, height - 12, 0.3 * width)
    if hidden:
        d.text((width - margin, 8), f"{len(hidden)} labels hidden (overlap)", fill="black", font=font, anchor="ra")
    return _png(img), {"hidden": hidden, "parts": [pc["label"] for pc in pieces]}


def _dark(base):
    return tuple(int(v * 0.4) for v in base)
