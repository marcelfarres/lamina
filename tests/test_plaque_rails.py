"""Plaque on rails: real lamina3d.core.plan.build() runs on a relief made by lamina3d.core.pattern. Each slice has a hook for every
rail: it goes on above its place and drops, and then it cannot come off the wall or go further down. The checks move
the slice's real outline against the rail's real section, in a side view (distance from the wall, height up it)."""
import numpy as np
import pytest
from shapely.affinity import affine_transform, translate
from shapely.geometry import box

from lamina3d.core.pattern import field, solid
from lamina3d.core.plan import build
from tests.test_plaque import BASE, by_group, shape, stl

W, H = 300, 240
RAILS = {**BASE, "hold": "rails", "distribution": "count", "count": 16}
LIFT = 22.0                                                 # a 40 mm rail: the slice goes on half of it and 2 mm higher


def relief(tmp, back, name, depth=40):
    return stl(tmp, solid(field("dunes", W, H, depth=depth, base=back, scale=80, seed=4), W, H), name)


@pytest.fixture(scope="module")
def wall(tmp_path_factory):
    return relief(tmp_path_factory.mktemp("rails"), 25, "wall")


def side(s, rail):
    """The slice and the rail's material in the slice's plane, both as (distance from the wall, height up the wall)."""
    Ms, Mr = np.array(s["M"]), np.array(rail["M"])
    T = np.linalg.inv(Mr) @ Ms                              # the slice's frame → the rail's: its y is up the wall
    sl = affine_transform(shape(s), [0, 1, T[1, 0], T[1, 1], 0, T[1, 3]])
    x0 = T[0, 3]                                            # where the slice crosses the rail
    cut = shape(rail).intersection(box(x0 - s["thickness"] / 2, -1e5, x0 + s["thickness"] / 2, 1e5))
    (sec,) = [g for g in getattr(cut, "geoms", [cut]) if g.area > 1e-6]     # one piece: the comb's slot is open above it
    v = (np.linalg.inv(Ms) @ Mr @ [x0, 0, 0, 1])[1]         # the rail's mid-plane, from the wall
    return sl, box(v - rail["thickness"] / 2, sec.bounds[1], v + rail["thickness"] / 2, sec.bounds[3])


def over(sl, sec, away=0.0, up=0.0):
    return translate(sl, away, up).intersection(sec).area


@pytest.mark.parametrize("n,more", [(1, {}), (2, {}), (3, {}), (2, {"tool_d": 3.0}), (2, {"plate_thickness": 6, "standoff": 12})])
def test_every_slice_hooks_on_every_rail_goes_on_from_above_and_then_holds(wall, n, more):
    plan = build(wall, "plaque", {**RAILS, "rails": n, **more})
    assert plan["counts"]["errors"] == 0 and not [w for w in plan["warnings"] if "rail" in w or "hook" in w]
    rails, slices = by_group(plan, "W"), by_group(plan, "S")
    assert len(rails) == n and len(slices) == 16
    tr = more.get("plate_thickness", 3); g = more.get("standoff", 6)
    for r in rails:
        assert r["thickness"] == tr
        for s in slices:
            sl, sec = side(s, r)
            assert sec.bounds[0] == pytest.approx(g, abs=1e-6) and sec.bounds[2] == pytest.approx(g + tr, abs=1e-6)   # off the wall on its spacers
            assert sec.bounds[3] - sec.bounds[1] == pytest.approx(20, abs=0.01)     # the rail's solid lower half
            assert over(sl, sec) < 1e-6                                             # in place
            assert all(over(sl, sec, away, LIFT) < 1e-6 for away in (0, 3, g + tr, 40, 400))   # the way on: lifted, straight to the wall
            assert all(over(sl, sec, 0, up) < 1e-6 for up in np.linspace(0, LIFT, 12))       # and the drop
            assert over(sl, sec, away=1.0) > 15                                     # the hook behind the rail: it does not come off the wall
            assert over(sl, sec, up=-1.0) > 0.9 * tr                                # it sits on the rail: no further down
    assert any(f"{g:g} mm off the wall" in note and "+y of the model is up" in note for note in plan["notes"])


def test_screws_go_between_slices_through_the_rail_and_its_spacers_never_too_far_apart(wall):
    plan = build(wall, "plaque", {**RAILS, "rails": 2, "screw_d": 4, "screw_spacing": 100, "standoff": 9})
    rails, spacers, slices = by_group(plan, "W"), by_group(plan, "P"), by_group(plan, "S")
    assert plan["counts"]["errors"] == 0 and len(rails) == 2
    at = [np.linalg.inv(np.array(rails[0]["M"])) @ np.array(s["M"])[:, 3] for s in slices]     # each slice along the rail
    for r in rails:
        holes = [h for g in shape(r).geoms for h in g.interiors]
        xs = sorted(h.centroid.x for h in holes)
        assert len(holes) >= 2 and max(np.diff(xs)) <= 100 + W / 16        # a slice's pitch over: a screw is midway between two
        for h in holes:
            assert h.length == pytest.approx(np.pi * 4, rel=0.01)
            assert min(abs(h.centroid.x - a[0]) for a in at) >= 1.5 + 2 + 1.0   # clear of every slice: half of it, the hole, and a wall
            assert h.centroid.y - shape(r).bounds[1] == pytest.approx(10, abs=0.01)   # in the rail's solid half, under the comb
        mine = [q for q in spacers if q["label"].startswith(r["label"])]
        assert len(mine) == 3 * len(holes)                                   # 9 mm off the wall: three 3 mm spacers on every screw
        assert all(len(shape(q).geoms[0].interiors) == 1 for q in mine)
        assert sorted({round(float(np.array(q["M"])[:3, 3] @ np.array(q["M"])[:3, 2] - np.array(r["M"])[:3, 3] @ np.array(r["M"])[:3, 2]), 3)
                       for q in mine}) == [-9.0, -6.0, -3.0]                 # stacked from the wall to the rail's back
    assert any("3 stand-off spacers at each of" in note for note in plan["notes"])
    assert plan["screws"] == sum(len(g.interiors) for r in rails for g in shape(r).geoms) >= 4    # the number the page shares the weight by
    assert "screws" not in build(wall, "plaque", {**BASE, "back": "-z"})                          # a back plate hangs on no screws


def test_screw_hole_0_keeps_the_stand_off_spacers_and_says_to_drill(wall):
    """No screw holes (a stud wall: you drill where a stud is) must not leave the rail flat on the wall: the hooks need
    the stand-off. The spacers are made as with screws, whole, and the note says so."""
    with_holes, plan = (build(wall, "plaque", {**RAILS, "rails": 2, "screw_d": d}) for d in (4.5, 0))
    rails, spacers = by_group(plan, "W"), by_group(plan, "P")
    assert plan["counts"]["errors"] == 0 and not plan["warnings"], (plan["errors"], plan["warnings"])
    assert len(spacers) == len(by_group(with_holes, "P")) >= 4               # two places or more on each rail
    assert not any(g.interiors for q in (*rails, *spacers) for g in shape(q).geoms)
    assert any("with no screw holes: drill them" in note for note in plan["notes"]), plan["notes"]


def test_rails_that_do_not_fit_the_height_are_refused_with_the_number_that_does(wall):
    plan = build(wall, "plaque", {**RAILS, "rails": 6})                    # 240 mm: 40 for each rail and its way on (40 + 22 + 4)
    assert plan["counts"]["errors"] == 1 and "6 rails 40 mm high do not fit in the 240 mm" in plan["errors"][0]
    (fix,) = plan["fixes"]
    assert fix["options"][0]["set"] == {"rails": 3}
    again = build(wall, "plaque", {**RAILS, **fix["options"][0]["set"]})
    assert again["counts"]["errors"] == 0 and len(by_group(again, "W")) == 3


def test_a_thin_back_gets_no_hook_and_the_slab_goes_behind_the_model_not_into_it(tmp_path):
    thin = relief(tmp_path, 4, "thin", depth=6)                             # 10 mm at its deepest: a hook needs 13
    plan = build(thin, "plaque", {**RAILS, "rails": 2})
    assert plan["counts"]["errors"] == 1 and "nothing hangs on the rails" in plan["errors"][0] and not plan["slices"]
    fix = next(f for f in plan["fixes"] if f["error"] == plan["errors"][0])["options"][0]["set"]
    assert fix == {"slab": 13.0}                                             # 6 off the wall, a 3 mm rail, 4 mm in front of it
    again = build(thin, "plaque", {**RAILS, "rails": 2, **fix})
    assert again["counts"]["errors"] == 0 and len(by_group(again, "W")) == 2
    for s in by_group(again, "S"):
        g = shape(s)
        assert len(g.geoms) == 1 and g.bounds[1] == pytest.approx(0, abs=1e-6)
        assert g.bounds[3] > 13 + 4                                          # the whole relief is still in front of the slab
        assert all(over(*side(s, r), away=1.0) > 15 for r in by_group(again, "W"))
    deepest = max(shape(s).bounds[3] for s in by_group(again, "S"))
    assert deepest == pytest.approx(13 + 4 + 6, abs=0.5)                     # slab, back and the 6 mm of relief: nothing lost


def test_slices_too_thin_at_a_rail_are_a_warning_that_offers_the_slab(tmp_path):
    plan = build(relief(tmp_path, 4, "partly"), "plaque", {**RAILS, "rails": 2})    # deep enough only where the relief is high
    assert plan["counts"]["errors"] == 0
    (w,) = [w for w in plan["warnings"] if "have no hook at one rail or more: less than 13 mm of material from the wall" in w]
    assert next(f for f in plan["fixes"] if f["error"] == w)["options"][0]["set"] == {"slab": 13.0}


@pytest.mark.parametrize("wrong", [{"layout": "radial"}, {"layout": "crossed"}, {"axis": "y"}])
def test_rails_hold_only_upright_parallel_slices_and_the_fix_says_how(wall, wrong):
    plan = build(wall, "plaque", {**RAILS, **wrong})
    assert plan["counts"]["errors"] == 1 and "rails hold parallel slices that stand upright" in plan["errors"][0]
    (fix,) = plan["fixes"]
    assert [o["set"] for o in fix["options"]] == [{"layout": "parallel", "axis": "x"}, {"hold": "plate"}]


def test_a_rail_longer_than_the_sheet_is_made_in_pieces_that_each_have_their_own_screws(wall):
    plan = build(wall, "plaque", {**RAILS, "rails": 2, "split": True, "sheet": [280, 280]})
    rails, slices = by_group(plan, "W"), by_group(plan, "S")
    assert plan["counts"]["errors"] == 0 and len(rails) == 4               # two pieces in each of the two rows
    assert any("2 rail(s) 40 mm high in 4 pieces" in note for note in plan["notes"])
    rows = {}
    for r in rails:
        (g,) = shape(r).geoms                                               # whole: no puzzle joint carries the wall
        assert len(r["pieces"]) == 1 and g.bounds[2] - g.bounds[0] <= 280 and len(g.interiors) >= 2
        rows.setdefault(round(g.bounds[1]), []).append(g.bounds)
    for a, b in (sorted(row) for row in rows.values()):
        assert 0.4 < b[0] - a[2] < 12                                       # they end between the same two slices, and do not touch
    for s in slices:
        mine = [r for r in rails if r["label"] in s["engages"]]
        assert len(mine) == 2                                               # one piece in each row
        assert all(over(*side(s, r)) < 1e-6 and over(*side(s, r), away=1.0) > 15 for r in mine)


def test_a_screw_hole_with_no_room_between_the_slices_is_a_warning_with_the_size_that_fits(wall):
    plan = build(wall, "plaque", {**RAILS, "count": 24, "rails": 2, "screw_d": 8})     # 12.5 mm apart: 9.5 between two slices
    (w,) = [w for w in plan["warnings"] if "screw" in w]
    assert "2 rail(s) have fewer than two places for a screw (W-1, W-2)" in w and not by_group(plan, "P")
    fix = next(f for f in plan["fixes"] if f["error"] == w)["options"][0]["set"]
    assert 2 <= fix["screw_d"] < 8
    again = build(wall, "plaque", {**RAILS, "count": 24, "rails": 2, **fix})
    assert not [w for w in again["warnings"] if "screw" in w] and by_group(again, "P")


def test_slices_too_close_for_a_screw_get_the_gap_that_makes_room(wall):
    """Slices 3 mm apart (the technique's own spacing) leave no place for a 4.5 mm screw and its spacer, and no smaller
    hole fits: the warning offers the gap that does, and one click on it gives every rail its screws."""
    close = {**RAILS, "distribution": "distance", "space": 3, "rails": 2}
    plan = build(wall, "plaque", close)
    (w,) = [w for w in plan["warnings"] if "screw" in w]
    (fix,) = next(f for f in plan["fixes"] if f["error"] == w)["options"]
    assert fix["set"] == {"distribution": "distance", "space": 9.5} and "9.5 mm apart" in fix["title"]
    again = build(wall, "plaque", {**close, **fix["set"]})
    assert again["counts"]["errors"] == 0 and not [w for w in again["warnings"] if "screw" in w]
    for r in by_group(again, "W"):
        assert sum(len(g.interiors) for g in shape(r).geoms) >= 2


def test_wide_gaps_with_one_place_for_a_screw_do_not_get_the_gap_fix(wall):
    """Two slices leave one gap, which is one place for a screw: the rail is loose, and slices further apart do not help."""
    plan = build(wall, "plaque", {**RAILS, "count": 2, "rails": 2})
    (w,) = [w for w in plan["warnings"] if "screw" in w]
    offered = [o["title"] for f in plan["fixes"] if f["error"] == w for o in f["options"]]
    assert not [o for o in offered if "apart" in o], offered


def test_a_rail_of_two_layers_is_two_sheets_one_on_the_other_and_the_hook_takes_both(wall):
    plan = build(wall, "plaque", {**RAILS, "rails": 2, "rail_layers": 2})
    assert plan["counts"]["errors"] == 0 and plan["counts"]["warnings"] == 0, (plan["errors"], plan["warnings"])
    rails, slices = by_group(plan, "W"), by_group(plan, "S")
    assert len(rails) == 4 and all(r["thickness"] == 3 for r in rails)
    for back, front in zip(rails[::2], rails[1::2]):                        # each rail: the layer at the spacers, then the one on it
        assert shape(back).equals(shape(front)) and any(g.interiors for g in shape(back).geoms)     # the same part, the screw holes in line
        for s in slices:
            (sl, a), (_, b) = side(s, back), side(s, front)
            assert (a.bounds[0], a.bounds[2], b.bounds[2]) == pytest.approx((6, 9, 12), abs=1e-6)   # 6 mm off the wall, then 3 and 3
            for sec in (a, b):
                assert over(sl, sec) < 1e-6                                 # in place, clear of both layers
                assert all(over(sl, sec, away, LIFT) < 1e-6 for away in (0, 3, 12, 40, 400))      # the way on
                assert all(over(sl, sec, 0, up) < 1e-6 for up in np.linspace(0, LIFT, 12))        # and the drop
                assert over(sl, sec, up=-1.0) > 0.9 * 3                     # it sits on both layers
            assert over(sl, a, away=1.0) > 15                               # the hook is behind the layer nearest the wall
    assert len(by_group(plan, "P")) == len(by_group(build(wall, "plaque", {**RAILS, "rails": 2}), "P"))     # the spacers are the stand-off alone
    assert any("each 2 layers of 3 mm" in note for note in plan["notes"]), plan["notes"]


@pytest.mark.parametrize("more", [{"soften_edge": 4}, {"round_corners": 8}, {"soften_edge": 3, "round_corners": 6, "rail_layers": 2}])
def test_a_softened_outline_changes_the_front_of_a_slice_and_never_its_hooks(wall, more):
    plain, soft = (build(wall, "plaque", {**RAILS, "rails": 2, **m}) for m in ({"rail_layers": more.get("rail_layers", 1)}, more))
    assert soft["counts"]["errors"] == 0 and soft["counts"]["warnings"] == 0, (soft["errors"], soft["warnings"])
    assert [shape(r).wkt for r in by_group(soft, "W") + by_group(soft, "P")] == [shape(r).wkt for r in by_group(plain, "W") + by_group(plain, "P")]
    need = 6 + 3 * more.get("rail_layers", 1) + 4                           # stand-off, the rail, and the 4 mm left in front of it
    changed = 0
    for a, b in zip(by_group(plain, "S"), by_group(soft, "S"), strict=True):
        x0, _, x1, _ = shape(a).bounds
        band = box(x0 - 1, -1, x1 + 1, need)
        assert shape(a).intersection(band).symmetric_difference(shape(b).intersection(band)).area < 1e-6       # the wall edge and every hook
        changed += shape(a).symmetric_difference(shape(b)).area > 1.0
    assert changed >= 8                                                     # the dunes are smooth: what goes is the two ends of a front edge, on most slices


@pytest.mark.parametrize("more", [{"round_corners": 10}, {"soften_edge": 6}])
def test_rounding_takes_corners_off_and_never_a_part_too_narrow_for_the_radius(tmp_path, more):
    """A relief with square steps: columns 30 mm high, some narrower than twice the radius. A plain opening would remove
    those whole; here nothing goes but a corner, so every point of the slice as it was is close to the slice as it is."""
    h = field("dunes", W, H, depth=1, base=0, scale=45, seed=4)
    path = stl(tmp_path, solid(25 + 30 * (h > (h.min() + h.max()) / 2), W, H), "steps")
    plain, soft = (build(path, "plaque", {**RAILS, "rails": 2, **m}) for m in ({}, more))
    assert soft["counts"]["errors"] == 0 and soft["counts"]["warnings"] <= plain["counts"]["warnings"], soft["errors"]      # and it makes no piece of its own
    r = max(more.values()); narrow = 0
    for a, b in zip(by_group(plain, "S"), by_group(soft, "S"), strict=True):
        assert shape(a).difference(shape(b).buffer(0.6 * r)).area < 1e-6    # a square corner moves 0.41 of the radius
        assert shape(b).difference(shape(a).buffer(0.6 * r)).area < 1e-6    # and no notch is filled
        narrow += not shape(a).buffer(-r).buffer(1.6 * r).contains(shape(a))
    assert narrow >= 3                                                      # the relief does have such parts: a plain opening fails here


def test_the_assembly_key_of_a_wall_names_rails_and_spacers_says_where_each_is_and_how_a_slice_goes_on(wall):
    from lamina3d.core.export import key_text
    key = key_text(build(wall, "plaque", {**RAILS, "rails": 2})).splitlines()
    how = [ln for ln in key[:key.index(next(ln for ln in key if ln.startswith("Build order")))] if ln.startswith("  ")]
    assert not any("plate" in ln for ln in how), how                         # no back plate, no plate slots: there is none
    assert any("W-1 = a wall rail" in ln and "lowest rail" in ln for ln in how) and any("W-1a = a stand-off spacer" in ln for ln in how)
    assert any("hold it 22 mm above its place, push it to the wall" in ln for ln in how)
    rows = {ln.split()[1]: ln for ln in key if ln[:4].strip().isdigit()}
    assert "wall rail" in rows["W-1"] and "stand-off spacer" in rows["W-1a"] and " slice " in rows["X-1"] and "stacked" not in rows["X-1"]
    place = {k: tuple(int(v) for v in ln[ln.index("(") + 1:ln.index(")")].split(",")) for k, ln in rows.items()}
    assert place["W-2"][1] - place["W-1"][1] == H / 2 and place["W-1"][1] == -H / 4      # +y is up here: the lower rail first, the next one half the wall higher
    assert place["W-1a"][0] < place["W-1c"][0] and place["W-1a"][0] == place["W-1b"][0]  # two spacers on the left screw, the next screw to its right
    assert place["W-1a"][1] == place["W-1"][1]                                           # at their rail's height

@pytest.mark.parametrize("more", [{}, {"plate_thickness": 6, "standoff": 12, "rail_layers": 2}, {"rail_height": 120}])
def test_the_fit_test_of_a_wall_is_a_rail_with_slices_on_it(wall, more):
    from lamina3d.core.solid import fit_plan
    plan = build(wall, "plaque", {**RAILS, "rails": 1, **more})
    fit = fit_plan(plan, 0.2, plan["params"]["sheet"])
    assert fit["counts"]["errors"] == 0, fit["errors"]
    assert len(by_group(fit, "S")) == 3 and by_group(fit, "W")

@pytest.mark.parametrize("high,options", [(60, [{"rails": 1, "rail_height": 36.0}, {"hold": "plate"}]), (18, [{"hold": "plate"}])])
def test_a_relief_too_low_for_one_rail_gets_an_offer_that_works(tmp_path, high, options):
    low = stl(tmp_path, solid(field("dunes", W, high, depth=20, base=25, scale=80, seed=4), W, high), "low")
    plan = build(low, "plaque", {**RAILS, "rails": 2})
    offers = next(f for f in plan["fixes"] if "not fit in the" in f["error"])["options"]
    assert [o["set"] for o in offers] == options
    for o in offers:
        again = build(low, "plaque", {**RAILS, "rails": 2, **o["set"]})
        assert again["counts"]["errors"] == 0, again["errors"]

def test_a_rail_in_pieces_fits_along_the_grain(wall):
    """The grain runs one way on the sheet, so a rail is not turned to the sheet's longer side."""
    plan = build(wall, "plaque", {**RAILS, "rails": 1, "split": True, "grain": True, "sheet": [200, 600]})
    assert plan["counts"]["errors"] == 0, plan["errors"]
    room = 200 - 2 * plan["params"]["sheet_margin"]
    assert len(by_group(plan, "W")) > 1 and all(shape(s).bounds[2] - shape(s).bounds[0] <= room for s in by_group(plan, "W"))
