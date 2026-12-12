"""The label fit's quick rejection (core/labels.py, _spine_fits) never turns away a block that fits."""
import numpy as np
import shapely
import shapely.affinity
from shapely.geometry import Point, box

from core.labels import _fit_block, _spine_fits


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
