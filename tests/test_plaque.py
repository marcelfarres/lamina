"""Plaque: real lamina3d.core.plan.build() runs. The slices stand on the back plate with teeth through plate slots, the model
behind the plate is left out, and a piece that does not reach the plate hangs from the slice beside it or is left out."""
import itertools
import pathlib

import numpy as np
import pytest
import trimesh
from shapely.geometry import MultiPolygon, Polygon

from lamina3d.core.modes.plaque import SHAPES, core_need
from lamina3d.core.plan import build

EXAMPLES = pathlib.Path(__file__).resolve().parents[1] / "examples"
BASE = {"thickness": 3, "space": 3, "autofix": "off", "split": False, "sheet": [1000, 1000]}


def stl(tmp_path, mesh, name="m"):
    path = tmp_path / f"{name}.stl"
    mesh.export(path)
    return path


def shape(piece_or_slice):
    pcs = piece_or_slice.get("pieces", [piece_or_slice])
    return MultiPolygon([Polygon(r[0], r[1:]) for pc in pcs for r in pc["kerfed"]])


def teeth_of(piece_or_slice):
    """What of the slice lies below the plate's front face: its teeth."""
    return shape(piece_or_slice).intersection(Polygon([(-1e4, -10), (1e4, -10), (1e4, -0.01), (-1e4, -0.01)]))


def by_group(plan, g):
    return [s for s in plan["slices"] if s["group"] == g]


@pytest.fixture(scope="module")
def ball(tmp_path_factory):
    return stl(tmp_path_factory.mktemp("plaque"), trimesh.creation.icosphere(4, 50.0), "ball")


def test_every_slice_stands_on_the_plate_with_teeth_as_long_as_the_plate_is_thick(ball):
    plan = build(ball, "plaque", {**BASE, "sink": 50, "plate_thickness": 5, "plate": "circle"})
    assert plan["counts"]["errors"] == 0
    (plate,), slices = by_group(plan, "W"), by_group(plan, "S")
    assert plate["thickness"] == 5 and all(s["thickness"] == 3 for s in slices)
    assert len(slices) >= 10 and not by_group(plan, "P")           # a half ball has no floating piece: no spacers
    teeth = 0
    for s in slices:
        g = shape(s)
        assert g.bounds[1] == pytest.approx(-5, abs=1e-6)           # the teeth end flush with the back of the plate
        below = teeth_of(s)
        n = len(getattr(below, "geoms", [below]))
        assert n >= 2, f"{s['label']} has {n} tooth"
        teeth += n
    assert sum(len(p.interiors) for p in shape(plate).geoms) == teeth      # one plate slot for every tooth
    # nothing of the model behind the plate: the ball is 100 deep, half of it is left
    assert max(shape(s).bounds[3] for s in slices) == pytest.approx(50, abs=1.0)
    assert plan["coverage"] > 0.9


def test_teeth_are_spread_evenly_and_a_long_stretch_gets_more_of_them(ball):
    plan = build(ball, "plaque", {**BASE, "sink": 50, "tooth_spacing": 20, "tooth_width": 6})
    mid = max(by_group(plan, "S"), key=lambda s: s["extents"][0])   # the slice through the middle: about 100 mm on the plate
    below = teeth_of(mid)
    xs = sorted(g.centroid.x for g in below.geoms)
    assert len(xs) >= 5
    assert np.ptp(np.diff(xs)) < 1e-3                               # the same step between every two teeth


@pytest.mark.parametrize("kind", [s for s in SHAPES if s != "file"])
def test_every_plate_shape_holds_the_model(ball, kind):
    plan = build(ball, "plaque", {**BASE, "sink": 50, "plate": kind, "plate_margin": 15})
    assert plan["counts"]["errors"] == 0
    plate = shape(by_group(plan, "W")[0])
    x0, y0, x1, y1 = plate.bounds
    assert x1 - x0 >= 100 + 2 * 15 - 1 and y1 - y0 >= 100 + 2 * 15 - 1     # the 100 mm ball and the margin all round


def test_plate_size_rotation_and_offset_place_the_plate(ball):
    plan = build(ball, "plaque", {**BASE, "sink": 50, "plate": "rectangle", "plate_size": [200, 120], "plate_offset": [10, 0]})
    plate = by_group(plan, "W")[0]
    assert plate["extents"] == pytest.approx([200, 120], abs=0.01)
    assert shape(plate).bounds[0] == pytest.approx(-90, abs=0.01)   # moved 10 mm along the plate's x


STAR = ('<svg xmlns="http://www.w3.org/2000/svg" width="200mm" height="100mm" viewBox="0 0 200 100">'
        '<path d="M0 0 H200 V100 H0 Z"/><circle cx="20" cy="15" r="5"/><text x="5" y="5">hi</text></svg>')


def test_the_plate_can_be_a_shape_drawn_in_a_file_fitted_round_the_model_and_placed(ball):
    plan = build(ball, "plaque", {**BASE, "sink": 50, "plate": "file", "plate_file": STAR, "plate_margin": 10})
    assert plan["counts"]["errors"] == 0, plan["errors"]
    plate = shape(by_group(plan, "W")[0])
    x0, y0, x1, y1 = plate.bounds                                   # a 2 : 1 drawing round a 100 mm ball and 10 mm of margin
    assert (x1 - x0, y1 - y0) == pytest.approx((240, 120), abs=0.5) and (x0 + x1) / 2 == pytest.approx(0, abs=0.5)
    hole = max((Polygon(r) for r in plate.geoms[0].interiors), key=lambda q: q.area)     # the drawing's own cut-out, top left
    assert hole.area == pytest.approx(3.14159 * 6 ** 2, rel=0.03) and hole.centroid.x < -80 and hole.centroid.y > 30
    assert any("text ignored" in n for n in plan["notes"])
    turned = build(ball, "plaque", {**BASE, "sink": 50, "plate": "file", "plate_file": STAR, "plate_margin": 10,
                                    "plate_mirror": True, "plate_scale": 150, "plate_offset": [20, 0]})
    t = shape(by_group(turned, "W")[0])
    assert t.bounds[2] - t.bounds[0] == pytest.approx(360, abs=0.5) and (t.bounds[0] + t.bounds[2]) / 2 == pytest.approx(20, abs=0.5)
    assert max((Polygon(r) for r in t.geoms[0].interiors), key=lambda q: q.area).centroid.x > 100      # mirrored: the cut-out is on the right


def test_a_file_plate_with_no_file_or_no_outline_says_so_and_offers_a_shape(ball):
    for text, word in (("", "no file chosen"), ("<svg xmlns='http://www.w3.org/2000/svg'><line x1='0' y1='0' x2='5' y2='5'/></svg>", "no closed outline"), ("junk", "not an SVG or DXF")):
        plan = build(ball, "plaque", {**BASE, "plate": "file", "plate_file": text})
        assert plan["counts"]["slices"] == 0 and word in plan["errors"][0]
        assert plan["fixes"][0]["options"][0]["set"] == {"plate": "rounded"}


def mushroom(extra=None):
    """A stem on the plate with a wide cap above it: slices beside the stem cut the cap only, which reaches no plate."""
    stem = trimesh.creation.box([12, 60, 30]); stem.apply_translation([0, 0, 15])
    cap = trimesh.creation.box([48, 60, 30]); cap.apply_translation([0, 0, 45])
    m = trimesh.boolean.union([stem, cap])
    return trimesh.util.concatenate([m, extra]) if extra is not None else m


def test_a_piece_that_does_not_reach_the_plate_hangs_from_the_slice_beside_it(tmp_path):
    plan = build(stl(tmp_path, mushroom()), "plaque", {**BASE, "dowel_d": 8, "ribs": 0})
    assert plan["counts"]["errors"] == 0, [s["errors"] for s in plan["slices"]]
    slices, spacers = by_group(plan, "S"), by_group(plan, "P")
    assert len(slices) == 8                                         # 48 mm of cap at 3 + 3 mm
    floating = [s for s in slices if shape(s).bounds[1] > 1]        # no tooth: it stands on nothing
    assert len(floating) == 6 and spacers
    for s in floating:                                              # each hangs on three spacers to the slice toward the stem,
        holes = [Polygon(r).centroid for p in shape(s).geoms for r in p.interiors]
        assert len(holes) >= 3
        a, b, c = max(((a, b, c) for a in holes for b in holes for c in holes), key=lambda t: Polygon(t).area)
        assert Polygon([a, b, c]).area > 50                         # … not in one line: three points hold a plane
    assert not any("fewer than 3" in n for n in plan["notes"])
    # a spacer's slot runs along the plate's normal (the slice's y): seen from the front, the spacer shows its edge
    hole = Polygon(shape(floating[0]).geoms[0].interiors[0])
    assert hole.bounds[3] - hole.bounds[1] > hole.bounds[2] - hole.bounds[0]
    # and no spacer slot breaks out of its slice
    for s in slices:
        for p in shape(s).geoms:
            assert all(Polygon(p.exterior).buffer(-1.9).contains(Polygon(r)) for r in p.interiors)


def test_a_piece_no_neighbour_can_hold_is_left_out_and_said_or_kept_with_its_error(tmp_path):
    far = trimesh.creation.box([10, 10, 6]); far.apply_translation([60, 0, 50])      # in the air, beside nothing
    path = stl(tmp_path, mushroom(far))
    plan = build(path, "plaque", {**BASE, "dowel_d": 5})
    assert plan["counts"]["errors"] == 0
    assert any("left out" in n for n in plan["notes"])
    assert max(float(np.array(s["M"])[0, 3]) for s in by_group(plan, "S")) < 30       # no slice out where the far box is
    kept = build(path, "plaque", {**BASE, "dowel_d": 5, "floating": "keep"})
    assert kept["counts"]["errors"] > 0 and not any("left out" in n for n in kept["notes"])


@pytest.mark.parametrize("job, hangs, gone", [({"back": "-y", "sink": 53}, "X-49", "X-50"), ({"sink": 94}, "X-74", "X-75")], ids=["side", "deep"])
def test_a_piece_planned_to_hang_where_no_spacer_fits_is_left_out_and_said(job, hangs, gone):
    """The cow at 1 mm, sunk as the "nothing stands on the plate" error offers. A join between two pieces is planned on
    their overlap, but the spacer placer can find no room in it, and the piece held to nothing: "region 2 floats", "not
    connected". With `floating = join` such pieces are left out and said, as the setting promises (bugs/062), and so are the
    spacers between them. A join whose share of the overlap is too small gets the whole of it first: `hangs` was lost so."""
    plan = build("examples/cow.stl", "plaque", {"rotate": [90, 0, 0], "thickness": 1, **job})
    assert plan["counts"]["errors"] == 0, [(s["label"], s["errors"]) for s in plan["slices"] if s["errors"]]
    by = {s["label"]: s for s in plan["slices"]}
    lower = f"X-{int(hangs[2:]) - 1}"
    assert f"{lower}a" in by and not any("is left out" in w for w in by[hangs]["warnings"])      # on a spacer from the slice before
    assert not [lab for lab in by if lab.rstrip("abcdefghijklmnopqrstuvwxyz") == hangs and lab != hangs]   # no spacer to the lost one
    assert gone not in by or any("is left out" in w for w in by[gone]["warnings"])


def test_a_model_that_only_touches_the_plate_says_so_and_offers_a_sink_that_stands(tmp_path):
    """A rounded back at sink 0 touches the plate at a point: no slice reaches it with room for a tooth (bugs/060: the
    cow picked as a Plaque gave the plate alone, "W-1 floats", 100 pieces left out). The build stops with an error that
    says so and offers the model sunk half its depth: its thinnest side to the plate, or its back as it is. Both stand."""
    egg = trimesh.creation.icosphere(3, 1.0)
    egg.apply_scale((60, 30, 40))                                   # 120 long, 60 deep, 80 high: thinnest across y
    path = stl(tmp_path, egg, "egg")
    plan = build(path, "plaque", BASE)
    assert plan["counts"]["parts"] == 0 and len(plan["errors"]) == 1 and "nothing stands on the plate" in plan["errors"][0]
    (fix,) = plan["fixes"]
    assert [o["set"] for o in fix["options"]] == [{"back": "-y", "sink": 30.0}, {"sink": 40.0}]
    for o in fix["options"]:
        fixed = build(path, "plaque", {**BASE, **o["set"]})
        assert fixed["counts"]["errors"] == 0 and fixed["counts"]["parts"] > 5, (o["title"], fixed["errors"])


def test_a_radial_fan_stands_round_a_hole_with_teeth_under_every_half_slice(ball):
    plan = build(ball, "plaque", {**BASE, "layout": "radial", "planes": 8, "sink": 50, "plate": "circle"})
    assert plan["counts"]["errors"] == 0, plan["errors"]
    fan = by_group(plan, "R")
    assert len(fan) == 16 and not by_group(plan, "S")               # 8 planes, two half-slices each
    least = core_need(8, 3, 0)                                      # where two neighbours' inner corners would meet
    for s in fan:
        g = shape(s)
        assert g.bounds[0] >= least - 1e-3                          # every half-slice ends outside the hole (the plan rounds to 0.001 mm)
        below = teeth_of(s)
        assert len(getattr(below, "geoms", [below])) >= 2
    turns = sorted(round(float(np.degrees(np.arctan2(np.array(s["M"])[1, 0], np.array(s["M"])[0, 0]))) % 360, 3) for s in fan)
    assert np.allclose(np.diff(turns), 22.5)                        # evenly round the centre
    plate = shape(by_group(plan, "W")[0])
    assert len(plate.geoms) == 1 and sum(len(p.interiors) for p in plate.geoms) >= 32      # one piece, a slot for every tooth


def test_a_hole_too_small_for_the_fan_is_an_error_with_the_radius_that_fits(ball):
    plan = build(ball, "plaque", {**BASE, "layout": "radial", "planes": 8, "sink": 50, "radius": 2})
    assert plan["counts"]["slices"] == 0 and "collide" in plan["errors"][0]
    r = plan["fixes"][0]["options"][0]["set"]["radius"]
    assert build(ball, "plaque", {**BASE, "layout": "radial", "planes": 8, "sink": 50, "radius": r})["counts"]["errors"] == 0


def test_the_drop_example_is_one_body_and_slices_clean_as_a_fan():
    from lamina3d.core.testmodels import droplet
    assert droplet().body_count == 1                                # rings, column and bulb: nothing in the air
    plan = build("examples/droplet.stl", "plaque", {**BASE, "layout": "radial", "planes": 36, "angle": 1, "plate": "circle"})
    assert plan["counts"]["errors"] == 0 and plan["counts"]["warnings"] == 0
    assert len(by_group(plan, "R")) == 72


def test_crossed_slices_half_lap_into_each_other_and_both_families_stand_on_the_plate(ball):
    plan = build(ball, "plaque", {**BASE, "layout": "crossed", "nx": 4, "ny": 5, "sink": 50, "plate": "circle"})
    assert plan["counts"]["errors"] == 0, [s["errors"] for s in plan["slices"]]
    xs, ys = by_group(plan, "X"), by_group(plan, "Y")
    assert (len(xs), len(ys)) == (4, 5)
    for s in xs + ys:
        assert set(s["engages"]) - {"W-1"}, s["label"]             # every slice is slotted onto the other family
        teeth = teeth_of(s)
        assert len(getattr(teeth, "geoms", [teeth])) >= 2
    # the first family's slots open to the front, the second's to the plate: it drops on from the front
    top = lambda s: shape(s).bounds[3]                              # noqa: E731
    mid_x = max(xs, key=top)
    solid = lambda s: Polygon(max(shape(s).geoms, key=lambda q: q.area).exterior)   # noqa: E731
    assert solid(mid_x).area - shape(mid_x).area < 1                # slots are notches in the outline, not holes
    # no tooth where a slice of the other family stands: every plate slot is clear of the other family's lines
    plate = shape(by_group(plan, "W")[0])
    slots = [Polygon(r) for p in plate.geoms for r in p.interiors]
    assert len(slots) >= 2 * 9 and all(a.distance(b) >= 2 - 1e-6 for i, a in enumerate(slots) for b in slots[i + 1:])


def closed(s):
    return shape(s).buffer(3, join_style="mitre").buffer(-3, join_style="mitre")


def notches(s):
    """The slots cut into a slice's outline, above the plate: what closing the outline over a slot's width adds."""
    cut = closed(s).difference(shape(s)).intersection(Polygon([(-1e4, 0), (1e4, 0), (1e4, 1e4), (-1e4, 1e4)]))
    return [g for g in getattr(cut, "geoms", [cut]) if g.area > 1]


def test_crossed_y_family_goes_into_the_plate_first_and_its_teeth_go_under_the_crossings(ball):
    """One long Y spine and many X ribs: with `first` = y the spine goes in first, its slots open to the front, and the
    ribs drop onto it with their slots open toward the plate. The spine is whole at the plate where the ribs cross it,
    so its teeth are as wide as asked, not cut down to fit between the ribs."""
    p = {**BASE, "layout": "crossed", "nx": 12, "ny": 1, "sink": 50, "plate": "circle", "tooth_width": 15, "tooth_spacing": 0}
    flipped, today = build(ball, "plaque", {**p, "first": "y"}), build(ball, "plaque", p)
    assert flipped["counts"]["errors"] == 0 and today["counts"]["errors"] == 0
    for plan, y_open_front in ((flipped, True), (today, False)):
        (y,) = by_group(plan, "Y")
        for g in notches(y):
            assert (g.bounds[1] > 1) == y_open_front, g.bounds        # open to the front: the slot stops short of the plate
        for x in by_group(plan, "X"):
            for g in notches(x):
                assert (g.bounds[1] < 0.5) == y_open_front, (x["label"], g.bounds)
    teeth = lambda plan: teeth_of(by_group(plan, "Y")[0])          # noqa: E731
    widths = lambda plan: [g.bounds[2] - g.bounds[0] for g in getattr(teeth(plan), "geoms", [teeth(plan)])]   # noqa: E731
    assert max(widths(flipped)) == pytest.approx(15, abs=0.1)
    assert teeth(today).is_empty or max(widths(today)) < 8         # first = x: the ribs, 8 mm apart, stand where its teeth would go


def test_the_first_family_can_be_a_low_rail_that_follows_the_models_shape(ball):
    """`first_height` scales the first family down toward the plate: its top follows the model at that share of the
    height everywhere along it, and the half-laps are only as deep as the rail is high."""
    p = {**BASE, "layout": "crossed", "nx": 12, "ny": 1, "sink": 50, "plate": "circle", "first": "y"}
    full, low = build(ball, "plaque", p), build(ball, "plaque", {**p, "first_height": 40})
    assert low["counts"]["errors"] == 0, low["errors"]
    (yf,), (yl,) = by_group(full, "Y"), by_group(low, "Y")

    def height(s, x):
        return closed(s).intersection(Polygon([(x - 0.05, 0), (x + 0.05, 0), (x + 0.05, 1e4), (x - 0.05, 1e4)])).bounds[3]
    for x in (-35, -15, 5, 25):                                     # beside the ribs' slots, near the ends and the middle
        assert height(yl, x) == pytest.approx(0.4 * height(yf, x), abs=0.5), x
    top = shape(yl).bounds[3]
    for x in by_group(low, "X"):
        assert set(x["engages"]) - {"W-1"} and all(g.bounds[3] < top for g in notches(x)), x["label"]


@pytest.mark.parametrize("first", ["x", "y"])
def test_the_build_steps_put_in_the_plate_then_the_first_family_then_the_other(ball, first):
    """The 3D view plays the parts in the plan's order: the plate, the family that goes in first, then the one that
    drops onto it. The other way round, a slice would have to pass through the slots of the ones already in."""
    plan = build(ball, "plaque", {**BASE, "layout": "crossed", "nx": 4, "ny": 3, "sink": 50, "plate": "circle", "first": first})
    assert plan["counts"]["errors"] == 0
    other = "y" if first == "x" else "x"
    groups = [s["group"] for s in plan["slices"]]
    assert groups == ["W"] + [first.upper()] * groups.count(first.upper()) + [other.upper()] * groups.count(other.upper())


def test_a_slice_that_cannot_go_in_in_the_build_order_is_an_error(ball, monkeypatch):
    """A layout that puts the slices in the wrong order (the family whose slots open toward the plate first, so the other
    must pass through solid material to reach the plate) fails the check: the plan can not be cut as it is."""
    from lamina3d.core.modes.plaque import Plaque
    crossed = Plaque._crossed

    def wrong_order(ctx, fr):
        lay = crossed(ctx, fr)
        lay.slices = list(lay.fams[1]) + list(lay.fams[0])
        return lay
    monkeypatch.setattr(Plaque, "_crossed", staticmethod(wrong_order))
    plan = build(ball, "plaque", {**BASE, "layout": "crossed", "nx": 4, "ny": 3, "sink": 50, "plate": "circle", "first": "y"})
    errs = [e for s in plan["slices"] for e in s["errors"] if "cannot be put in" in e]
    assert errs and all(s["label"].startswith("Y-") for s in plan["slices"] if any("cannot be put in" in e for e in s["errors"]))


@pytest.mark.parametrize("lift", [0, 12])
def test_a_crossed_slice_on_its_own_teeth_is_held_and_one_off_the_plate_is_an_error(tmp_path, lift):
    """A ball and a block beside it: the one Y slice runs through the ball and misses the block, so the X slice through
    the block crosses nothing. Standing on the plate on its own teeth it is held, as every slice of a parallel plaque
    (bugs/059: the cow's tail rib X-20 said it touches nothing). Lifted off the plate it has no teeth and floats."""
    block = trimesh.creation.box((16, 16, 16), trimesh.transformations.translation_matrix((70, 40, lift)))
    path = stl(tmp_path, trimesh.util.concatenate([trimesh.creation.icosphere(3, 40.0), block]), "ball_and_block")
    plan = build(path, "plaque", {**BASE, "layout": "crossed", "nx": 5, "ny": 1, "sink": 40, "plate": "circle", "floating": "keep"})
    alone = [s for s in by_group(plan, "X") if not set(s["engages"]) - {"W-1"}]
    assert [s["label"] for s in alone] == ["X-5"], [(s["label"], s["engages"]) for s in by_group(plan, "X")]
    errs = alone[0]["errors"]
    if lift:
        assert alone[0]["engages"] == [] and any("touches nothing" in e for e in errs) and any("floats" in e for e in errs), errs
    else:
        assert alone[0]["engages"] == ["W-1"] and errs == [] and plan["counts"]["errors"] == 0, errs


def test_fingers_between_slots_thinner_than_the_material_are_a_warning(ball):
    """A spine with many ribs close together is a comb: the material between two of its slots, narrower than the sheet
    is thick, snaps when the ribs go in. The part says so, with the width; ribs farther apart leave no such finger."""
    p = {**BASE, "layout": "crossed", "ny": 1, "sink": 50, "plate": "circle", "first": "y"}
    finger = lambda plan: [w for w in by_group(plan, "Y")[0]["warnings"] if "finger" in w]   # noqa: E731
    close, apart = build(ball, "plaque", {**p, "nx": 20}), build(ball, "plaque", {**p, "nx": 10})
    (w,) = finger(close)
    assert "thinner than the material can take" in w and "< 3 mm = the sheet's thickness" in w
    assert not finger(apart)


@pytest.mark.parametrize("material, warns", [("plywood", False), ("cardboard", False), ("acrylic", True), ("greyboard", True)])
def test_the_material_sets_the_thinnest_finger(ball, material, warns):
    """14 ribs leave 4.1 mm fingers in the 3 mm spine: plywood and cardboard take that (1 × the sheet; cardboard since
    bug 079), brittle acrylic wants 1.5 × (4.5 mm) and soft greyboard 2 × (6 mm) — the material picked on the Sheet tab
    decides."""
    plan = build(ball, "plaque", {**BASE, "layout": "crossed", "nx": 14, "ny": 1, "sink": 50, "plate": "circle", "first": "y",
                                  "material_kind": material})
    w = [e for e in by_group(plan, "Y")[0]["warnings"] if "finger" in e]
    assert bool(w) == warns
    if warns:
        assert f"thinner than {material} can take" in w[0] and "× the 3 mm sheet" in w[0]


def test_two_slots_of_one_crossing_slice_end_to_end_are_no_finger():
    """The cow's ribs cross the spine twice where the line leaves the body and comes back (the neck): two slots of one
    rib end to end, a hair apart. That hair is no finger between two ribs, and spacing the ribs out would not help."""
    plan = build("tests/data/cow.stl", "plaque", {"back": "-y", "sink": 50, "layout": "crossed", "nx": 34, "ny": 1, "first": "y"})
    assert not [w for w in by_group(plan, "Y")[0]["warnings"] if "finger" in w]


def test_a_plaque_preset_names_its_own_gap_between_side_by_side_slices():
    """The page keeps a setting by name when the technique changes, and stacked's `space` is 0: a plaque example that
    left `space` to its default opened with touching slices, twice as many as it was made for."""
    import json
    import pathlib
    presets = json.loads(pathlib.Path("examples/presets.json").read_text(encoding="utf-8"))
    for name, pre in presets.items():
        if name != "_" and pre["mode"] == "plaque" and pre["params"].get("layout", "parallel") == "parallel":
            assert "space" in pre["params"], name


def test_the_spacing_curve_spreads_a_fan_and_the_crossed_families(ball):
    curve = {"spacing_vary": True, "spacing_curve": [[0, 5], [0.5, 30], [1, 5]], "spacing_min": 3, "spacing_max": 40}
    fan = build(ball, "plaque", {**BASE, "layout": "radial", "planes": 8, "sink": 50, **curve})
    assert fan["counts"]["errors"] == 0, fan["errors"]
    rs = by_group(fan, "R")
    assert len(rs) == 16
    turns = sorted(float(np.degrees(np.arctan2(np.array(s["M"])[1, 0], np.array(s["M"])[0, 0]))) % 360 for s in rs)
    steps = np.diff(turns)
    assert steps.max() > 2 * steps.min()                            # close where the curve is low, wide where it is high
    even = build(ball, "plaque", {**BASE, "layout": "radial", "planes": 8, "sink": 50})
    assert min(shape(s).bounds[0] for s in rs) > min(shape(s).bounds[0] for s in by_group(even, "R"))   # closer planes need a wider hole
    grid = build(ball, "plaque", {**BASE, "layout": "crossed", "nx": 6, "ny": 6, "sink": 50, **curve})
    assert grid["counts"]["errors"] == 0, [s["errors"] for s in grid["slices"]]
    xs = sorted(float(np.array(s["M"])[0, 3]) for s in by_group(grid, "X"))
    assert len(xs) == 6 and np.ptp(np.diff(xs)) > 3                 # no longer evenly spread


def test_slices_cannot_run_along_the_axis_the_plate_is_square_to(ball):
    plan = build(ball, "plaque", {**BASE, "back": "-z", "axis": "z"})
    assert plan["counts"]["slices"] == 0 and plan["errors"]
    assert {o["set"]["axis"] for o in plan["fixes"][0]["options"]} == {"x", "y"}


def test_touching_slices_keep_a_wall_between_their_plate_slots(ball):
    plan = build(ball, "plaque", {**BASE, "space": 0, "sink": 50})
    assert not any("plate slots" in e for e in plan["errors"]), plan["errors"]
    plate = shape(by_group(plan, "W")[0])
    assert len(plate.geoms) == 1                                    # the plate is still one piece


def helix(balls=36):
    """A base disc on the plate and a ramp of balls climbing round the axis from angle 0 (height 6) to 70 degrees (height 46):
    each half-slice of a fan between those angles cuts the ramp as a blob in the air, the first one joined to the base."""
    base = trimesh.creation.cylinder(radius=60, height=6, sections=64); base.apply_translation([0, 0, 3])
    parts = [base]
    for k in range(balls):
        f = k / (balls - 1); a = np.radians(70 * f)
        b = trimesh.creation.icosphere(3, 9.0); b.apply_translation([32 * np.cos(a), 32 * np.sin(a), 6 + 40 * f]); parts.append(b)
    return trimesh.boolean.union(parts)


FAN = {"layout": "radial", "planes": 18, "back": "-z", "thickness": 3, "dowel_d": 5, "plate": "circle", "sink": 3}   # sink 3: the first ball dips 3 mm below the base


@pytest.fixture(scope="module")
def ramp(tmp_path_factory):
    return stl(tmp_path_factory.mktemp("ramp"), helix(), "ramp")


@pytest.fixture(scope="module")
def ramp_plan(ramp):
    return build(ramp, "plaque", {**BASE, **FAN})


def holes_of(s):
    return [Polygon(r) for p in shape(s).geoms for r in p.interiors]


def blob_holes(plan):
    """The slots in the pieces that hang in the air: a piece with no tooth."""
    return [Polygon(r) for s in by_group(plan, "R") for p in shape(s).geoms if p.bounds[1] > -0.01 for r in p.interiors]


def test_a_fans_floating_pieces_hang_on_edge_on_spacers(ramp_plan):
    plan = ramp_plan
    assert plan["counts"]["errors"] == 0, plan["errors"]
    assert by_group(plan, "P") and blob_holes(plan)
    assert not any("left out" in n for n in plan["notes"])
    assert not any("not connected" in e or "floats" in e for s in plan["slices"] for e in s["errors"])


def test_a_fan_spacer_is_as_long_as_the_chord_and_square_to_the_plate(ramp_plan):
    plan = ramp_plan; half = np.radians(5)                          # 18 planes: the half-slices stand 10 degrees apart
    by = {s["label"]: s for s in by_group(plan, "R")}
    for sp in by_group(plan, "P"):
        assert abs(np.array(sp["M"])[2][2]) < 1e-6                  # its normal is square to the plate's normal (back = -z)
        lower = by[sp["label"].rstrip("abcdefghjklmnpqrstuvwxyz")]
        x0, y0, x1, y1 = shape(sp).bounds
        long = max(x1 - x0, y1 - y0)
        want = [2 * h.centroid.x * np.sin(half) + 3 / np.cos(half) for h in holes_of(lower)]    # a slot's r: the chord there, and what the slices take of it
        assert any(abs(long - w) < 0.05 for w in want), (sp["label"], long, want)


def test_a_fan_slot_is_slanted_wide_and_as_tall_as_the_tab(ramp_plan):
    holes = blob_holes(ramp_plan)
    assert holes
    for h in holes:
        x0, y0, x1, y1 = h.bounds
        assert x1 - x0 == pytest.approx(3 / np.cos(np.radians(5)) + 3 * np.tan(np.radians(5)), abs=0.02)   # along r: the spacer passes at 5 degrees off square
        assert min(abs(y1 - y0 - tab) for tab in (0.6 * 5, 5)) < 0.02     # along the height: the tab, 0.6 of the spacer width, or a whole peg where the chord is no longer than the slices
    assert any(h.bounds[3] - h.bounds[1] > h.bounds[2] - h.bounds[0] for h in holes)      # a peg's slot is taller than wide


def test_every_fan_slot_keeps_a_wall_and_three_spacers_do_not_stand_in_a_line(ramp_plan):
    for s in by_group(ramp_plan, "R"):
        for p in shape(s).geoms:
            assert all(Polygon(p.exterior).buffer(-1.9).contains(Polygon(r)) for r in p.interiors), s["label"]
            holes = [Polygon(r).centroid for r in p.interiors]
            if len(holes) >= 3:
                a, b, c = max(((a, b, c) for a in holes for b in holes for c in holes), key=lambda t: Polygon(t).area)
                assert Polygon([a, b, c]).area > 5, s["label"]
    # these blobs are small and shared between two joins: most have room for fewer than 3, and the note names them
    note = next(n for n in ramp_plan["notes"] if "fewer than 3" in n)
    assert "fewer slices or thinner material" in note
    short = [s for s in by_group(ramp_plan, "R") if any("not 3, and may turn or tilt" in w for w in s["warnings"])]
    assert short and all(s["label"] in note for s in short)         # each such slice carries the warning, and the note names it
    assert all("fewer slices or thinner material" in w for s in short for w in s["warnings"] if "spacer" in w)
    assert "R-5" in note


def test_a_wide_fan_says_its_spacers_stand_off_square(ramp):
    plan = build(ramp, "plaque", {**BASE, **FAN, "planes": 8})
    assert by_group(plan, "P"), plan["errors"]
    assert any("off square" in n and "more planes" in n for n in plan["notes"])
    assert not any("off square" in n for n in build(ramp, "plaque", {**BASE, **FAN})["notes"])


def test_keeping_floating_pieces_in_a_fan_leaves_none_out(ramp, tmp_path):
    ball = trimesh.creation.icosphere(2, 9.0); ball.apply_translation([-32 * np.cos(np.radians(20)), -32 * np.sin(np.radians(20)), 40])   # in the air at 200 degrees: no slice beside it holds it
    path = stl(tmp_path, trimesh.util.concatenate([helix(), ball]), "far")
    assert any("left out" in n for n in build(path, "plaque", {**BASE, **FAN})["notes"])
    plan = build(path, "plaque", {**BASE, **FAN, "floating": "keep"})
    assert not any("left out" in n for n in plan["notes"])
    assert any("floats" in e for s in plan["slices"] for e in s["errors"])           # kept with its error; the ramp's own spacers are as before
    assert len(by_group(plan, "P")) == len(by_group(build(ramp, "plaque", {**BASE, **FAN}), "P"))


def test_a_left_out_piece_big_enough_to_matter_is_a_warning_on_its_slice(tmp_path):
    far = trimesh.creation.box([10, 10, 6]); far.apply_translation([0, 50, 50])      # beside the cap in the same slices as the stem: no neighbour holds it
    plan = build(stl(tmp_path, mushroom(far)), "plaque", {**BASE, "dowel_d": 5})
    assert any("left out" in n for n in plan["notes"])
    warned = [w for s in by_group(plan, "S") for w in s["warnings"] if "is left out" in w]
    assert warned and all("10 × 6 mm" in w and "no slice beside it can hold it" in w for w in warned)


def overlaps(plan):
    """The pairs of parts that take the same room, as solids where they stand: (label, label, mm³)."""
    parts = {}
    for s in plan["slices"]:
        M = np.array(s["M"], float).reshape(4, 4)
        parts[s["label"]] = trimesh.util.concatenate([
            trimesh.creation.extrude_polygon(g, s["thickness"], transform=M @ trimesh.transformations.translation_matrix([0, 0, -s["thickness"] / 2]))
            for g in shape(s).geoms])
    out = []
    for (a, A), (b, B) in itertools.combinations(parts.items(), 2):
        if (A.bounds[0] < B.bounds[1]).all() and (B.bounds[0] < A.bounds[1]).all():
            both = trimesh.boolean.intersection([A, B], engine="manifold")
            if not both.is_empty and both.volume > 0.05:
                out.append((a, b, round(both.volume, 2)))
    return out


@pytest.mark.parametrize("splay, plate_t, space", [(40, 3, 6), (60, 6, 14)])
def test_splayed_slices_lean_out_evenly_round_one_line_and_fit_their_slots(ball, splay, plate_t, space):
    plan = build(ball, "plaque", {**BASE, "layout": "splayed", "splay": splay, "plate_thickness": plate_t, "space": space, "sink": 50, "kerf": 0})
    assert plan["counts"]["errors"] == 0, plan["errors"]
    slices = by_group(plan, "S")
    Ms = [np.array(s["M"], float).reshape(4, 4) for s in slices]
    lean = np.degrees([np.arctan2(M[0, 1], M[2, 1]) for M in Ms])      # sliced along x on a plate square to z
    assert lean[-1] == pytest.approx(splay, abs=0.01) and lean[0] == pytest.approx(-splay, abs=0.01)
    assert np.ptp(np.diff(lean)) < 1e-3
    assert np.ptp([M[0, 3] for M in Ms]) < 1e-3 and np.ptp([M[2, 3] for M in Ms]) < 1e-3      # one line, behind the plate
    assert all("W-1" in s["engages"] for s in slices)               # every one of them has a tooth in the plate
    assert overlaps(plan) == []


def test_ribs_hold_every_splayed_slice_at_its_own_angle(ball):
    """A slot in the plate lets a leaning slice flop: two ribs across the slices hold the lean, each slot cut at its slice's angle."""
    p = {**BASE, "layout": "splayed", "splay": 25, "space": 6, "sink": 50, "kerf": 0}
    plan = build(ball, "plaque", p)
    assert plan["counts"]["errors"] == 0, plan["errors"]
    ribs, slices = by_group(plan, "W")[1:], by_group(plan, "S")
    order = [s["label"] for s in plan["slices"]]
    assert len(ribs) == 2 and max(order.index(r["label"]) for r in ribs) < order.index(slices[0]["label"])     # on the plate before any slice
    high = [s for s in slices if s["extents"][1] > 10]             # the end ones are slivers, too low for a slot
    assert len(high) >= len(slices) - 2
    for s in high:
        assert {"W-2", "W-3", "W-1"} <= set(s["engages"]), s["label"]
    low = [s["label"] for s in slices if s not in high]
    assert any("stand in no rib" in str(w) and low[0] in str(w) for w in plan["warnings"])
    for r in ribs:                                                  # square to every slice, so each slot is cut straight through
        n = np.array(r["M"], float).reshape(4, 4)[:3, 2]
        assert all(abs(n @ np.array(s["M"], float).reshape(4, 4)[:3, 2]) < 1e-5 for s in slices)
    assert overlaps(plan) == []
    assert len(by_group(build(ball, "plaque", {**p, "ribs": 0}), "W")) == 1


@pytest.mark.parametrize("layout", [{"layout": "splayed", "space": 8}, {"layout": "radial", "planes": 6}])
def test_spacers_between_slices_at_an_angle_do_not_cut_into_them(tmp_path, layout):
    """A ring on a bar: away from the bar the ring floats, and hangs on spacers. A spacer's shoulders are flat and the slices
    it stands between are not parallel: made as long as the middle of the gap, its corners went into them."""
    bar = trimesh.creation.box((40, 130, 40) if layout["layout"] == "splayed" else (130, 20, 40))
    ring = trimesh.creation.annulus(35, 65, 30); ring.apply_translation([0, 0, 30])
    plan = build(stl(tmp_path, trimesh.boolean.union([bar, ring], engine="manifold"), "ring"), "plaque", {**BASE, **layout, "sink": 0, "kerf": 0})
    assert plan["counts"]["errors"] == 0, plan["errors"]
    assert len(by_group(plan, "P")) >= 2
    assert overlaps(plan) == []


def test_ribs_stand_under_the_slices_that_reach_the_plate_when_others_do_not(tmp_path):
    """A table: its outer slices float and hang on spacers. They have no foot, and a slice with no foot took every rib away."""
    foot = trimesh.creation.box((60, 80, 40)); top = trimesh.creation.box((200, 80, 30)); top.apply_translation([0, 0, 34])
    plan = build(stl(tmp_path, trimesh.boolean.union([foot, top], engine="manifold"), "table"), "plaque",
                 {**BASE, "layout": "splayed", "splay": 15, "space": 8, "sink": 0, "kerf": 0})
    assert plan["counts"]["errors"] == 0, plan["errors"]
    assert any("W-1" not in s["engages"] for s in by_group(plan, "S"))
    assert len(by_group(plan, "W")[1:]) == 2 and by_group(plan, "P")
    assert overlaps(plan) == []


@pytest.mark.parametrize("wide, space", [(95, 5), (95, 2), (70, 2)])
def test_a_rib_also_holds_the_slices_a_flared_hull_lifts_off_the_plate(tmp_path, wide, space):
    """A hull that opens wider than the slices lean: the outer slices begin above the plate, inside the rib's height. Each
    stands with its lower edge in the ribs' slots; without one it cut into the end of the rib."""
    hull = trimesh.convex.convex_hull([(x, y, z) for z, w in ((0, 40), (60, wide)) for x in (-w, w) for y in (-60, 60)])
    plan = build(stl(tmp_path, hull, "hull"), "plaque", {**BASE, "layout": "splayed", "splay": 25, "space": space, "sink": 0, "kerf": 0})
    assert plan["counts"]["errors"] == 0, plan["errors"]
    lifted = [s for s in by_group(plan, "S") if "W-1" not in s["engages"] and "W-2" in s["engages"]]
    assert lifted and all("W-3" in s["engages"] for s in lifted)
    assert overlaps(plan) == []


def test_ribs_hold_whole_slices_that_do_not_reach_the_plate_and_no_spacer_is_left(tmp_path):
    """The cap's slices begin 30 mm over the plate: the ribs rise to their lower edges, so nothing hangs. Over a block whose
    slices all stand on the plate there is nothing to hold, and no rib."""
    plan = build(stl(tmp_path, mushroom()), "plaque", {**BASE, "kerf": 0})
    assert plan["counts"]["errors"] == 0, plan["errors"]
    ribs, slices = by_group(plan, "W")[1:], by_group(plan, "S")
    assert len(ribs) == 2 and all(s["label"] in r["engages"] for s in slices for r in ribs)
    assert not by_group(plan, "P")
    assert overlaps(plan) == []
    block = build(stl(tmp_path, trimesh.creation.box((60, 60, 40)), "block"), "plaque", {**BASE, "sink": 0})
    assert len(by_group(block, "W")) == 1 and not by_group(block, "P")


def test_a_rib_stays_whole_where_the_model_touches_the_plate_beside_it(tmp_path):
    """The model touches the plate on one side of a rib only: a slot down to the lowest edge there cut the rib apart."""
    grooves = [trimesh.creation.box((200, 16, 2.0), trimesh.transformations.translation_matrix((0, y, -20))) for y in (-23, 37)]
    block = trimesh.boolean.difference([trimesh.creation.box((80, 120, 40)), *grooves])
    plan = build(stl(tmp_path, block, "block"), "plaque", {**BASE, "layout": "splayed", "splay": 25, "space": 5, "sink": 0})
    assert plan["counts"]["errors"] == 0, plan["errors"]
    assert len(by_group(plan, "W")[1:]) == 2 and all(len(s["engages"]) > 2 for s in by_group(plan, "W")[1:])
    assert overlaps(plan) == []


def test_the_walls_of_a_rib_end_flat_where_the_model_rises_steeply():
    """The Sherman: beside the hull the slices begin much higher than on it. The top of a rib ran from slot to slot in a
    straight line, so a wall there ended in a point that breaks off. It ends flat, at the higher of its two slots."""
    plan = build(EXAMPLES / "sherman.stl", "plaque", {**BASE, "layout": "splayed", "splay": 18, "back": "-z", "axis": "y",
                                                      "distribution": "distance", "sink": 0, "ribs": 2, "rib_height": 14})
    ribs = by_group(plan, "W")[1:]
    assert plan["counts"]["errors"] == 0 and max(len(r["engages"]) for r in ribs) > 5, plan["errors"]
    assert [w for r in ribs for w in r["warnings"] if "thin" in str(w)] == []
    assert overlaps(plan) == []


def test_a_slice_in_a_slot_just_as_wide_slides_in(tmp_path):
    """No kerf and no clearance: the slot's edges are the edges of the slice's path. The overlay of the two gave the whole
    path as blocked (GEOS 3.14), and the slice was said not to slide in."""
    hull = trimesh.convex.convex_hull([(x, y, z) for z, w in ((0, 40), (60, 75)) for x in (-w, w) for y in (-60, 60)])
    plan = build(stl(tmp_path, hull, "hull"), "plaque", {**BASE, "layout": "splayed", "splay": 25, "space": 2, "sink": 0, "kerf": 0})
    assert plan["counts"]["errors"] == 0, plan["errors"]
