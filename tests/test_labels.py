"""The label fit's quick rejection (lamina3d/core/labels.py, _spine_fits) never turns away a block that fits."""
import numpy as np
import shapely
import shapely.affinity
from shapely.geometry import Point, box

from lamina3d.core.labels import _fit_block, _spine_fits, fit_block, label_rect, slot_marks


def _fits_somewhere(R, w, h, step=0.2):
    """A w × h block wholly on R at some centre of a fine grid: the exact test fit_block ends with, tried everywhere."""
    x0, y0, x1, y1 = R.bounds
    X, Y = (a.ravel() for a in np.meshgrid(np.arange(x0 + w / 2, x1 - w / 2 + 1e-9, step), np.arange(y0 + h / 2, y1 - h / 2 + 1e-9, step)))
    return bool(len(X)) and bool(shapely.covers(R, shapely.box(X - w / 2, Y - h / 2, X + w / 2, Y + h / 2)).any())


def test_spine_rejects_only_blocks_that_fit_nowhere():
    # a plate with a hole and a bite out of one side, as a stacked layer is with its dowel holes and the layer above
    plate = box(0, 0, 40, 14).difference(Point(20, 7).buffer(2.0)).difference(box(30, 9, 34, 14))
    rejected = 0
    for ang in (0, 90, 30.5):
        region = shapely.MultiPolygon([shapely.affinity.rotate(plate, ang, origin=(0, 0))])
        for w, h in [(16, 4.0), (39.9, 4.95), (4.95, 13.9), (16.8, 6.4), (24, 4.5), (12, 6.0), (6.0, 6.8), (10, 13.0),
                     (20, 7.0), (30, 6.0), (14, 9.0)]:
            for first in ((ang,), (0, ang)):                    # the region eroded at this turn, or at the upright one
                laid = {}
                for a in first:
                    _fit_block(region, laid, w, h, (a,))        # lays the turns out as the fit does
                fits, kept = _fits_somewhere(laid[ang][0], w, h), _spine_fits(laid, ang, w, h)
                assert kept or not fits, (ang, w, h, first)
                rejected += not kept
    assert rejected                                          # and it does turn some away


def test_a_small_hole_between_the_tested_points_does_not_end_the_search():
    """The block's corners and edge middles can all be on the part while a small hole lies under the block: the search
    goes on from there to a spot that is clear, and still says None when there is none."""
    w, h, plate = 16, 6.0, box(0, 0, 60, 12)
    turn = lambda g, a: shapely.affinity.rotate(g, a, origin=(0, 0))
    dots = lambda *xy: shapely.union_all([Point(p).buffer(0.6) for p in xy])
    for ang in (0, 30.5):
        some = turn(plate.difference(dots((9, 6), (22, 6), (35, 5), (42.8, 6.5))), ang)   # clear from x = 43.4 on: 0.6 mm to spare
        x, y, rot = fit_block(some, w, h, (ang,))
        assert some.covers(shapely.affinity.scale(label_rect(x, y, rot, w, h), 0.9999, 0.9999))
        full = turn(plate.difference(dots(*[(x, 6) for x in range(4, 60, 13)])), ang)       # a hole every 13 mm along the middle: 16 mm fits nowhere
        assert not _fits_somewhere(turn(full, -ang), w, h)
        assert fit_block(full, w, h, (ang,)) is None


def test_a_sliver_gets_no_slot_number_instead_of_an_error():
    """The 3DBenchy as bands had a strip under 0.6 mm wide: no room for a letter, and the slice stopped (bug 108)."""
    strip, slot = box(0, 0, 50, 0.5), box(20, -1, 23, 0.3)
    assert slot_marks(strip, {"X-1": [slot]}, [[("X-1", "1")]], [], 4.0) == []
