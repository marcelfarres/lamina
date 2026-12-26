"""Patterns: the height field has the size it was asked for, and its solid is closed and the right way out."""
import numpy as np
import pytest

from lamina3d.core.pattern import KINDS, field, solid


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


def test_an_unknown_pattern_is_refused_by_name():
    with pytest.raises(ValueError, match="unknown pattern spots"):
        field("spots", 100, 100, 10)
