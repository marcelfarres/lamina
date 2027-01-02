"""The insertion sweep: a part must be able to slide into its slot along the crossing line."""
import itertools
import pathlib

import numpy as np
import pytest

from lamina3d.core.plan import build
from lamina3d.core.solid import has_boolean, piece_mesh

ROOT = pathlib.Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "examples"
GRID = {"nx": 3, "ny": 3, "thickness": 3, "autofix": "off"}


def test_a_hollow_section_crossed_twice_cannot_be_assembled():
    """A tube on its side, sliced vertically: every crossing line goes through the top wall and the bottom wall.
    Half-lap slots meet on each wall, but the part's material on the other wall lies in the path — reported."""
    plan = build(EXAMPLES / "tube.stl", "interlocked", {**GRID, "rotate": [90, 0, 0]})
    blocked = [e for sl in plan["slices"] for e in sl["errors"] if "cannot slide into its slot" in e]
    assert blocked
    assert all("material is in its path" in e for e in blocked)


def test_a_hollow_section_is_blocked_in_every_material():
    """The tube's far wall puts 9 mm and more of material in the way: no sheet bends that aside or has it trimmed, not
    even the softest one the checks know."""
    from lamina3d.core.checks import FIT
    softest = max(FIT, key=lambda k: FIT[k][0])
    plan = build(EXAMPLES / "tube.stl", "interlocked", {**GRID, "rotate": [90, 0, 0], "material_kind": softest})
    assert [e for sl in plan["slices"] for e in sl["errors"] if "cannot slide into its slot" in e]


def test_the_material_sets_how_much_in_the_way_a_slice_gets_past(tmp_path):
    """A ring with a 5 mm wall puts 4 mm of material in each crossing slice's way: plywood is sanded that far, acrylic
    is not, and the error says what the material lets through."""
    import trimesh
    ring = tmp_path / "ring.stl"
    trimesh.creation.annulus(25, 30, 80, sections=96).export(ring)
    job = {**GRID, "rotate": [90, 0, 0]}
    blocked = lambda plan: [e for sl in plan["slices"] for e in sl["errors"] if "cannot slide into its slot" in e]   # noqa: E731
    assert not blocked(build(ring, "interlocked", {**job, "material_kind": "plywood"}))
    errs = blocked(build(ring, "interlocked", {**job, "material_kind": "acrylic"}))
    assert errs and all("acrylic lets 3 mm through" in e for e in errs)


def test_a_solid_section_slides_in():
    plan = build(EXAMPLES / "egg.stl", "interlocked", GRID)
    assert not [e for sl in plan["slices"] for e in sl["errors"] if "cannot slide" in e]
    assert plan["counts"]["errors"] == 0


def locked(plan):
    return [e for e in plan["errors"] if "in no order" in e]


@pytest.mark.parametrize("turned", [{"tilt": {"X-2": 20, "Y-2": 20}}, {"tilt": {"X-2": 20, "X-4": -15}, "roll": {"Y-2": 20}}])
def test_slices_turned_in_both_families_lock_the_grid(turned):
    """Every slot of a slice has to point one way for it to slide in. With slices turned in each family, some meet the
    other family on lines that are not parallel: every pair fits, and no order puts the grid together. It is said, and
    either fix offered makes it go together."""
    job = {"nx": 5, "ny": 5, "thickness": 3, "autofix": "off"}
    plan = build(EXAMPLES / "sphere.stl", "interlocked", {**job, **turned})
    said, = locked(plan)
    options = next(f["options"] for f in plan["fixes"] if f["error"] == said)
    assert len(options) == 2
    for o in options:
        edits = {k: {**turned.get(k, {}), **v} for k, v in o["set"].items()}
        again = build(EXAMPLES / "sphere.stl", "interlocked", {**job, **edits})
        assert not locked(again) and not again["counts"]["errors"], o["title"]


@pytest.mark.parametrize("turned", [{}, {"tilt": {"X-2": 20}}, {"tilt": {"X-2": 20, "X-4": -15}}, {"roll": {"X-2": 20, "Y-2": 20}},
                                    {"tilt": {"X-2": 20}, "roll": {"Y-2": 20}}])
def test_turned_slices_that_still_go_in_are_not_reported(turned):
    """A slice tilted alone still meets the whole other family on parallel lines, and a roll leaves every line along the
    assembly axis. One of each: the straight slices come off first, then the rest. Nothing is said."""
    assert not locked(build(EXAMPLES / "sphere.stl", "interlocked", {"nx": 5, "ny": 5, "thickness": 3, "autofix": "off", **turned}))


def slotted_overlaps(plan, every=False):
    """Pieces of two slices slotted into each other whose sheets overlap where they stand: [(piece, piece, mm³)]. Each
    piece is its outline extruded by its sheet, centred on its plane (as the assembled 3D model and its STL are). With
    `every`, pieces of any two slices, slotted or not."""
    import manifold3d as mf
    engaged = {frozenset((s["label"], o)) for s in plan["slices"] for o in s["engages"]}
    if every:
        engaged = {frozenset((a["label"], b["label"])) for a, b in itertools.combinations(plan["slices"], 2)}
    solids = []
    for s in plan["slices"]:
        for pc in s["pieces"]:
            m = piece_mesh(pc, s["thickness"])
            mesh = mf.Mesh(vert_properties=np.asarray(m.vertices, np.float32), tri_verts=np.asarray(m.faces, np.uint32))
            solids.append((s["label"], pc["label"], mf.Manifold(mesh), m.bounds))
    out = []
    for (sa, a, A, ba), (sb, b, B, bb) in itertools.combinations(solids, 2):
        if frozenset((sa, sb)) in engaged and np.all(ba[0] < bb[1]) and np.all(bb[0] < ba[1]):
            v = (A ^ B).volume()
            if v > 0.05:                                     # mm³: float dust where two faces touch
                out.append((a, b, round(v, 1)))
    return out


@pytest.mark.skipif(not has_boolean(), reason="needs manifold3d to intersect the pieces")
@pytest.mark.parametrize("mode, turn", [("bands", {"tilt": {"X-2": 20}}), ("interlocked", {"roll": {"X-2": 20}})])
def test_a_slot_at_an_angle_is_wide_enough_for_the_sheet_through_it(mode, turn):
    """Bug 085: a slice turned by hand crosses the others at 70°. A sheet crossing at an angle is wider across the
    slot than its thickness, so a slot cut as wide as the sheet left the two overlapping where they stand: the tilted
    sphere's band lattice had 12 pairs of pieces 3 to 11 mm³ into each other (12 pieces locked), the rolled
    interlocked slice 3 pairs of 110 to 158 mm³."""
    plan = build(EXAMPLES / "sphere.stl", mode, {"thickness": 3, "slot_offset": 0.1, "autofix": "off", **turn})
    assert slotted_overlaps(plan) == []
    assert plan["counts"]["errors"] == 0


@pytest.mark.parametrize("mode, key", [("bands", "tilt"), ("interlocked", "roll")])
def test_a_slice_crossing_flatter_than_45_degrees_sits_loose_and_under_20_is_an_error(mode, key):
    """Its slot is as wide as the sheet's shadow across it: at 40° 2.4 × the sheet, and the sheet in it is loose; at 15°
    7.6 × (22.8 mm for 3 mm), more of the slice than the slot holds. Square: neither."""
    said = {}
    for deg in (0, 50, 75):
        plan = build(EXAMPLES / "sphere.stl", mode, {"thickness": 3, "slot_offset": 0.1, "autofix": "off", key: {"X-2": deg}})
        said[deg] = [(f, w) for s in plan["slices"] for f in ("warnings", "errors") for w in s[f] if "its slot for it is" in w]
    assert said[0] == []
    assert said[50] and all(f == "warnings" and " at 40°" in w and "holds it loosely" in w for f, w in said[50]), said[50]
    assert said[75] and all(f == "errors" and " at 15°" in w and "22.8 mm wide" in w for f, w in said[75]), said[75]


@pytest.mark.skipif(not has_boolean(), reason="needs manifold3d to intersect the pieces")
def test_radial_half_slices_a_spacing_curve_crowds_still_clear_each_other_at_the_centre_hole():
    """Bug 092: berry's spacing curve lays its planes as close as 10.5°, and the centre hole was sized for ten planes
    spread evenly (18° apart, 25.7 mm). Two 3 mm sheets 10.5° apart clear each other only from 16.3 mm out: 10 pairs
    of half-slices stood 44 to 144 mm³ in each other. The hole is sized for the closest two now (33.6 mm); evenly
    spaced planes keep theirs."""
    from tests.test_presets import opened
    berry = opened("berry")[0]
    assert slotted_overlaps(berry, every=True) == []
    assert berry["core_d_min"] == pytest.approx(33.64, abs=0.01)
    assert berry["counts"]["errors"] == berry["counts"]["warnings"] == 0
    assert opened("sphere")[0]["core_d_min"] == pytest.approx(2 * (10 * 3.1 / np.pi + 3), abs=1e-9)   # 10 planes, even: as before


def _rolled_sphere():
    return build(EXAMPLES / "sphere.stl", "interlocked", {"thickness": 3, "slot_offset": 0.1, "autofix": "off", "roll": {"X-2": 20}})


def _gave(plan):
    return [n for n in plan["notes"] if "with no slot between them" in n]


@pytest.mark.skipif(not has_boolean(), reason="needs manifold3d to intersect the pieces")
@pytest.mark.parametrize("name, gave", [("horse", ["K2 for R-13", "R5-1 for R-18", "R-18 for K5"]),
                                        ("figure", ["Y-3 for X-6", "X-7 for Y-2", "Y-21 for X-7", "Y-16 for X-13"]),
                                        ("rolled sphere", ["Y-4 for X-2"])])
def test_crossing_slices_whose_sheets_meet_with_no_slot_between_them_give_way(name, gave):
    """Bug 089: a slot is cut where the line two slices' planes meet on runs through both. Near the surface their sheets
    can still meet where it does not: the line just misses one outline (the figure's crossed slices, an interlocked
    slice rolled by hand), or a curve's body rib and a branch's part meet end to end on their mid-planes. The horse
    had 3 such pairs (2 to 10 mm³ into each other), the figure 4, the rolled sphere 1, and no error. The one that loses
    less gives way, cut as a slot is, and the plan says which."""
    from tests.test_presets import opened
    plan = _rolled_sphere() if name == "rolled sphere" else opened(name)[0]
    assert slotted_overlaps(plan, every=True) == []
    assert plan["counts"]["errors"] == 0
    assert _gave(plan) and all(g in _gave(plan)[0] for g in gave), _gave(plan)


def test_sheets_that_pass_each_other_at_a_slant_are_not_cut():
    """The snowman's lobes are parted by a plane, and 6 pairs of their half-slices end at it at a slant. A band as wide
    as each sheet's shadow says they meet there; their sheets do not touch (0.0000 mm³). Nothing is cut."""
    from tests.test_presets import opened
    assert _gave(opened("snowman")[0]) == []


def test_a_part_that_would_lose_more_than_a_corner_is_not_cut_but_said():
    """berry's centre hole set by hand smaller than its closest half-slices need (26 mm for 33.6): neighbours stand in
    each other over 3 mm along the hole's edge, far more than a corner. No part is cut or lost: each is told which
    one it meets, beside the hole's own error."""
    from tests.test_presets import opened
    plan = opened("berry")[0]
    small = build(EXAMPLES / "berry.stl", "radial", {**plan["params"], "core_d": 26})
    said = [(s["label"], e) for s in small["slices"] for e in s["errors"] if "with no slot between them" in e]
    assert said and all("would have to come off one of them" in e for _, e in said), said
    assert small["counts"]["parts"] == plan["counts"]["parts"]
    assert _gave(small) == []
