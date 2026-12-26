"""The 3DBenchy in the techniques that suit it: a real, complex model (an open cabin, thin walls, a hollow funnel).
Bug 108. Folded, interlocked, bands and curve are not here: the open cabin leaves them too little to hold on to."""
from pathlib import Path

import pytest

from lamina3d.core.plan import build

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"
SIZE = {"size": [300, 0, 0], "thickness": 3}
# technique: (settings, share of the boat the parts must follow)
BENCHY = {
    "stacked": ({"thickness": 6}, 0.9),
    "plaque": ({"space": 6}, 0.88),
    "radial": ({"count": 6, "ring_count": 1, "offset": {"Z-1": -40.0}}, 0.9),
}


@pytest.mark.parametrize("mode", BENCHY)
def test_benchy_slices(mode):
    params, coverage = BENCHY[mode]
    plan = build(EXAMPLES / "benchy.stl", mode, {**SIZE, **params})
    assert plan["bbox"] == pytest.approx([300, 155, 240], abs=0.1)
    assert plan["counts"]["errors"] == 0
    assert plan["coverage"] >= coverage


def test_a_plaque_holds_the_roof_and_the_bow_that_do_not_reach_the_plate():
    """The cabin's roof and the bow hang from slice to slice, each a thin frame with up to three neighbours. Shared out between
    their spacers, the frame's area fell into bits with no room for one: 19 pieces were left out, up to 90 x 97 mm."""
    plan = build(EXAMPLES / "benchy.stl", "plaque", SIZE)
    assert plan["counts"]["errors"] == 0
    lost = [w for s in plan["slices"] for w in s["warnings"] if "is left out" in w]
    assert len(lost) <= 3, lost                                     # slivers and tips: 9 x 5, 66 x 1 and 18 x 19 mm
    assert plan["coverage"] >= 0.92
