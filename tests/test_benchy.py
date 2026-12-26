"""The 3DBenchy in every technique: a real, complex model (an open cabin, thin walls, a hollow funnel). Bug 108."""
from pathlib import Path

import pytest

from core.plan import MODES, build

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"
SIZE = {"size": [300, 0, 0], "thickness": 3}
# technique: (settings, errors allowed, share of the boat the parts must follow)
BENCHY = {
    "stacked": ({"thickness": 6}, 0, 0.9),
    "plaque": ({}, 0, 0.75),
    "folded": ({"thickness": 1, "joint": "tab", "facet": 30, "min_face": 10}, 0, 0.75),
    "radial": ({"count": 6, "ring_count": 1, "offset": {"Z-1": -40.0}}, 0, 0.9),
    "interlocked": ({"nx": 5, "ny": 1, "rotate_grid": 45, "notch_ratio": 0.35, "skip": ["X-3", "X-4"]}, 0, 0.65),
    # the open cabin is in the way of these two: a ring or a spine that crosses it has walls in its path. The page
    # says so; the numbers here may only go down.
    "bands": ({"z": False, "nx": 4, "ny": 1, "ring_wall": 24, "offset": {"X-2": 12}}, 1, 0.9),
    "curve": ({"count": 6, "plane": "xy", "skip": ["R-4"]}, 4, 0.7),
}


def test_every_technique_has_a_benchy():
    assert set(BENCHY) == set(MODES)


@pytest.mark.parametrize("mode", BENCHY)
def test_benchy_slices(mode):
    params, errors, coverage = BENCHY[mode]
    plan = build(EXAMPLES / "benchy.stl", mode, {**SIZE, **params})
    assert plan["bbox"] == pytest.approx([300, 155, 240], abs=0.1)
    assert plan["counts"]["errors"] <= errors
    assert plan["coverage"] >= coverage
