"""The pictures an assistant gets of a plan (lamina3d/core/render.py): decoded PNGs, the info beside them, and the speed."""
import io
import pathlib
import time

import numpy as np
import pytest
from PIL import Image
from shapely.geometry import MultiPolygon, Point, Polygon

from lamina3d.core.plan import build
from lamina3d.core.render import TITLE_H, VIEW_NAMES, on_sheet, sheet_png, views_png
from lamina3d.core.solid import assembled

EXAMPLES = pathlib.Path(__file__).resolve().parent.parent / "examples"
CELL = 256


def decode(png) -> np.ndarray:
    return np.asarray(Image.open(io.BytesIO(png)).convert("RGB")).astype(int)


def labels_of(plan):
    return [pc["label"] for sl in plan["slices"] for pc in sl["pieces"]]


@pytest.fixture(scope="module")
def plan():
    return build(EXAMPLES / "egg.stl", "interlocked", {"nx": 3, "ny": 3, "thickness": 3, "autofix": "off"})


@pytest.mark.parametrize("n, size", [(1, (CELL, CELL + TITLE_H)), (2, (2 * CELL, CELL + TITLE_H)),
                                     (3, (2 * CELL, 2 * CELL + TITLE_H)), (4, (2 * CELL, 2 * CELL + TITLE_H))])
def test_the_picture_has_one_cell_per_view_in_a_grid(plan, n, size):
    png, info = views_png(plan, views=VIEW_NAMES[:n], cell=CELL)
    assert Image.open(io.BytesIO(png)).size == size
    assert [v["name"] for v in info["views"]] == list(VIEW_NAMES[:n])
    assert info["frame"] == "model frame, mm, Z up" and len(info["size"]) == 3 and info["scale_mm"] > 0


def test_an_unknown_view_or_part_is_refused(plan):
    with pytest.raises(ValueError, match="unknown view back"):
        views_png(plan, views=("back",))
    with pytest.raises(ValueError, match="no part labelled NOPE"):
        views_png(plan, highlight=["NOPE"])
    with pytest.raises(ValueError, match="no part labelled NOPE"):
        sheet_png(plan, 0, highlight=["NOPE"])


def test_a_highlight_greys_the_others(plan):
    """With a highlight the other parts are grey: fewer coloured pixels than when every part is coloured."""
    def coloured(img):
        return int(((img.max(2) - img.min(2)) > 60).sum())
    every, _ = views_png(plan, views=("front",), cell=CELL)
    one, info = views_png(plan, highlight=labels_of(plan)[:1], views=("front",), cell=CELL)
    assert not np.array_equal(decode(every), decode(one))
    assert 0 < coloured(decode(one)) < coloured(decode(every))
    assert info["views"][0]["hidden"] == []


def test_a_point_is_drawn_where_it_is(plan):
    """A point at the middle of the model is a white marker with a ring at the middle of the front view."""
    bounds = np.array([assembled(plan, lb).bounds for lb in labels_of(plan)])     # (parts, min/max, xyz)
    lo, hi = bounds[:, 0].min(0), bounds[:, 1].max(0)
    without, _ = views_png(plan, views=("front",), cell=CELL)
    with_p, _ = views_png(plan, points=[{"name": "P1", "xyz": ((lo + hi) / 2).tolist()}], views=("front",), cell=CELL)
    diff = np.argwhere((decode(without) != decode(with_p)).any(2))
    assert len(diff)
    (y0, x0), (y1, x1) = diff.min(0), diff.max(0)
    assert abs((x0 + x1) / 2 - CELL / 2) <= 2 and abs((y0 + y1) / 2 - (TITLE_H + CELL / 2)) <= 2
    assert x1 - x0 < 40 and y1 - y0 < 40


def test_all_views_share_one_scale(plan):
    """The scale bar is the same length in px in every cell (one scale), so the front view is not blown up to fill its cell."""
    png, info = views_png(plan, cell=CELL)
    img = decode(png)
    bars = []
    for k in range(4):
        x, y = (k % 2) * CELL, (k // 2) * CELL + TITLE_H
        dark = np.r_[False, img[y + CELL - 30, x:x + CELL].max(1) < 40, False]      # the bar's row: its longest black run
        edges = np.flatnonzero(np.diff(dark.astype(int)))
        bars.append(int((edges[1::2] - edges[::2]).max()))
    assert len(set(bars)) == 1 and bars[0] > 20


def test_a_sheet_lists_the_parts_cut_on_it(plan):
    png, info = sheet_png(plan, 0, width=800)
    on_it = [pc["label"] for sl in plan["slices"] for pc in sl["pieces"] if pc["place"][0] == 0]
    assert info["parts"] == on_it and on_it
    assert set(info["hidden"]) <= set(on_it)
    W, H = plan["sheet"]
    img = decode(png)
    assert img.shape[1] == 800 and abs(img.shape[0] - (TITLE_H + (800 - 24) * H / W + 42)) <= 1
    assert ((img.max(2) - img.min(2)) > 60).any()      # the pieces are coloured
    with pytest.raises(ValueError, match="sheet 99 does not exist"):
        sheet_png(plan, 99)


def test_the_four_views_of_the_bunny_are_quick():
    """28 parts, about 13 k triangles, four views and a highlight: the budget for a tool call."""
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        bunny = build(EXAMPLES / "bunny.stl", "radial", {}, pathlib.Path(tmp, "plan"))
    labels = labels_of(bunny)
    t = time.perf_counter()
    png, info = views_png(bunny, highlight=labels[:3])
    assert time.perf_counter() - t < 3.0
    assert Image.open(io.BytesIO(png)).size == (1024, 1024 + TITLE_H)
    assert [v["name"] for v in info["views"]] == list(VIEW_NAMES)


def test_a_part_nested_in_a_hole_is_drawn():
    """The nester puts small parts in a ring's hole. The small one comes first in the plan here: the ring's hole, filled
    after it, must not paint over it."""
    square = lambda a, b: [[a, a], [b, a], [b, b], [a, b]]   # noqa: E731
    piece = lambda label, *rings: {"pieces": [{"label": label, "place": [0, 0, 0], "placed": [list(rings)]}]}   # noqa: E731
    nested = {"sheet": [100, 100], "sheets": 1, "slices": [piece("small", square(30, 70)), piece("ring", square(5, 95), square(15, 85))]}
    img = decode(sheet_png(nested, 0, width=400)[0])
    x, y = 12 + 35 * 3.76, TITLE_H + 65 * 3.76               # (35, 35) mm: on the small part, off its label
    pixel = img[int(y), int(x)]
    assert pixel.max() - pixel.min() > 60, f"the small part is not there: {pixel}"


def test_plates_that_cross_hide_each_other_where_each_is_in_front():
    """An X of two plates seen from above, one rising to the right and one to the left. Sorted from far to near as
    wholes (or by triangle), one was drawn over the other on both sides: jagged pieces of a plate behind the ribs."""
    import numpy as np
    from lamina3d.core.render import _nearest
    a, b, c, d = (5, 5), (95, 5), (95, 95), (5, 95)
    px = np.array([[a, b, c], [a, c, d]] * 2, float)
    up, down = [[0, 90, 90], [0, 90, 0]], [[90, 0, 0], [90, 0, 90]]            # depth at each corner
    shown = _nearest(px, np.array(up + down, float), np.array([[(5, 50), (95, 50)]], float), np.array([[80.0, 80.0]]), 100)
    plate = np.where(shown >= 0, shown // 2, -1)
    assert (plate[10:90, 10:48] == 0).all() and (plate[10:90, 53:90] == 1).all()   # and the line, behind both, is nowhere
    assert (plate[:4] == -1).all()


@pytest.mark.parametrize("mode, prm", [("radial", {}), ("folded", {"score_side": "outside"}), ("folded", {"score_side": "inside"})])
def test_a_point_of_the_model_lands_on_its_part_on_the_sheet(mode, prm):
    """Every facet's inside point, taken to the model and back to the sheet, is on the part's cut outline there; and the
    middle of a folded panel's edges lands where the plan says it lies."""
    plan = build(EXAMPLES / "cube.stl", mode, {"size": [80, 80, 80], "kerf": 0.2, "compensate": True, **prm})
    edges, seen = {e[0]: e[2:4] for e in plan.get("edges3d") or []}, 0
    for pc in (pc for sl in plan["slices"] for pc in sl["pieces"]):
        cut = MultiPolygon([Polygon(ext, holes) for ext, *holes in pc["placed"]])
        for fc in pc["facets"]:
            if "net" in fc or len(pc["facets"]) == 1:
                g = Polygon(fc["rings"][0][0], fc["rings"][0][1:]).representative_point()
                assert cut.buffer(0.01).contains(Point(on_sheet(pc, (np.array(fc["M"]) @ [g.x, g.y, 0, 1])[:3]))), pc["label"]
                seen += 1
        for k, x0, y0, x1, y1 in pc.get("edges", []):
            if sum(e[0] == k for e in pc["edges"]) == 1:      # a seam between two faces of one panel lies there twice
                got = on_sheet(pc, np.mean(edges[k], 0))
                assert np.hypot(*(got - np.array([x0 + x1, y0 + y1]) / 2)) < 3, (pc["label"], k)   # the model's edge: up to a sheet out from the panel
    assert seen and (mode != "folded" or edges)
