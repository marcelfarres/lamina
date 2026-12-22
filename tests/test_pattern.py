"""Patterns: the height field has the size it was asked for, and its solid is closed and the right way out."""
import numpy as np
import pytest

from core.pattern import KINDS, field, relief, solid


@pytest.mark.parametrize("kind", KINDS)
def test_a_pattern_is_a_closed_solid_of_the_size_asked_for(kind):
    h = field(kind, 600, 400, depth=60, base=15, scale=120, seed=3)
    assert h.min() == pytest.approx(15) and h.max() == pytest.approx(75)
    m = solid(h, 600, 400)
    assert m.is_watertight and m.is_winding_consistent
    assert np.allclose(m.bounds, [[0, 0, 0], [600, 400, 75]])
    cell = 600 / (h.shape[1] - 1) * 400 / (h.shape[0] - 1)
    under = 2 * h[:-1, :-1] + h[:-1, 1:] + 2 * h[1:, 1:] + h[1:, :-1]         # each cell is two triangles on one diagonal
    assert m.volume == pytest.approx(under.sum() / 6 * cell, rel=1e-6)       # positive: the faces look outward


def test_the_seed_picks_the_pattern_and_the_same_seed_gives_it_again():
    a, b, c = (field("dunes", 300, 300, 40, seed=s) for s in (1, 1, 2))
    assert np.array_equal(a, b) and not np.allclose(a, c)


def test_a_drawn_pattern_repeats_every_tile_and_its_transition_is_as_wide_as_asked():
    ink = np.zeros((40, 40)); ink[:, 20:] = 1                       # the right half of the tile is ink
    h = relief(ink, 400, 200, depth=30, base=10, tile=200, cells=400)        # 1 mm cells, two repeats across
    assert h.min() == pytest.approx(10) and h.max() == pytest.approx(40)
    assert np.allclose(h[:, 50:150], h[:, 250:350])                 # the second repeat is the first again
    row = relief(ink, 400, 200, depth=30, base=10, tile=200, transition=24, cells=400)[100]
    rise = row[60:140]                                              # the slope from paper to ink at x = 100
    assert np.all(np.diff(rise) >= 0)
    assert np.argmax(rise > 37) - np.argmax(rise > 13) == pytest.approx(24, abs=2)     # 10 % to 90 % of the 30 mm


def test_an_unknown_pattern_is_refused_by_name():
    with pytest.raises(ValueError, match="unknown pattern spots"):
        field("spots", 100, 100, 10)
