"""Real lamina3d.core.plan.build() runs across all five construction modes on tiny examples (autofix="off", so
nothing is silently added or removed behind the test's back): the slice count matches exactly what the
mode's own parameters ask for, and a shape with no reason to fail comes back with zero errors.
"""
import json
import pathlib
import re
import time

import numpy as np
import pytest
import trimesh

from lamina3d.core.modes.folded import JOINTS, closes_at
from lamina3d.core.plan import build

ROOT = pathlib.Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "examples"
COW = ROOT / "tests" / "data" / "cow.stl"    # the detailed cow the folded bugs were found on; examples/cow.stl is a low-poly one since bug 045

# (model, mode, params, expected slice count)
MODE_CASES = [
    ("cube", "stacked", {"distribution": "count", "count": 6}, 6),
    ("cube", "interlocked", {"nx": 3, "ny": 4}, 3 + 4),
    ("cylinder", "radial", {"count": 5, "ring_count": 3}, 2 * 5 + 3),
    ("cube", "curve", {"count": 6, "spines": 1}, 6 + 1),
]


@pytest.mark.parametrize("model, mode, params, expected", MODE_CASES, ids=[c[1] for c in MODE_CASES])
def test_slice_count_matches_params_and_clean(model, mode, params, expected):
    plan = build(EXAMPLES / f"{model}.stl", mode, {**params, "autofix": "off"})
    assert plan["counts"]["slices"] == expected
    assert plan["counts"]["errors"] == 0


def test_folded_separate_panel_count_equals_face_count():
    """separate=True + facet=0 (no decimation) makes every triangle its own panel — panel count is
    exactly the mesh's own face count, folded's version of "the count the params ask for"."""
    mesh = trimesh.load(EXAMPLES / "cube.stl", force="mesh")
    plan = build(EXAMPLES / "cube.stl", "folded", {"facet": 0, "separate": True, "joint": "laced", "autofix": "off"})
    panels = [s for s in plan["slices"] if s["group"] == "F"]
    assert len(panels) == len(mesh.faces)
    assert plan["counts"]["errors"] == 0


def test_folded_facet_zero_is_still_capped(monkeypatch):
    """facet=0 ("keep every triangle") used to make target_faces return 0, which skipped the face-count guard and
    sent the whole mesh into the unfolder — a scanned model then never came back. The cap is on the face count
    itself now, so it fires whichever way the count was asked for. Lowered here so the cube trips it."""
    from lamina3d.core.modes import folded
    monkeypatch.setattr(folded, "MAX_FACES", 8)                  # cube.stl has 12 faces
    plan = build(EXAMPLES / "cube.stl", "folded", {"facet": 0, "autofix": "off"})
    assert any("this can unfold" in e for e in plan["errors"])
    assert [s for s in plan["slices"] if s["group"] == "F"]      # degraded to a preview, did not stall or crash


def test_radial_several_axes_are_tied_together_by_a_spine():
    """A fan per lobe — the snowman's three balls — with one spine through every axis. The spine is cut whole, runs
    the height of the model and every ring slots onto it: that is what stops one lobe coming off the next. The fan
    plane the spine lies on is not cut a second time as half-slices, so each axis keeps 2 × (count − 1) of them."""
    h = float(trimesh.load(EXAMPLES / "snowman.stl", force="mesh").extents[2])
    axes = [[[0, 0, -h / 2], [0, 0, -h / 6]], [[0, 0, -h / 6], [0, 0, h / 6]], [[0, 0, h / 6], [0, 0, h / 2]]]
    plan = build(EXAMPLES / "snowman.stl", "radial",
                 {"axes": axes, "count": 4, "spine": 1, "ring_count": 2, "thickness": 3, "autofix": "off"})
    for i in (1, 2, 3):
        assert len([s for s in plan["slices"] if s["label"].startswith(f"R{i}-")]) == 2 * (4 - 1)
    spine = [s for s in plan["slices"] if s["label"] == "SP-1"]
    assert len(spine) == 1
    tall = max(pc["bbox"][3] - pc["bbox"][1] for pc in spine[0]["pieces"])
    assert tall > 0.9 * h                                  # one part through all three balls, not one per ball
    rings = [s for s in plan["slices"] if s["label"].startswith("Z-")]
    assert len(rings) == 3 * 2
    assert all("SP-1" in s["engages"] for s in rings)

    # the 3D view draws and drags the axes the plan actually used, so they have to come back with it
    assert len(plan["axes3d"]) == len(axes)
    for got, want in zip(plan["axes3d"], axes):
        assert all(abs(a - b) < 1e-6 for end, w in zip(got, want) for a, b in zip(end, w))
    plain = build(EXAMPLES / "snowman.stl", "radial", {"count": 4, "ring_count": 2, "autofix": "off"})
    assert len(plain["axes3d"]) == 1              # the single default axis is draggable before `axes` is filled in


def world_pts(s):
    """Every outline point of a slice's pieces, in world coordinates."""
    out = []
    for pc in s["pieces"]:
        for fc in pc["facets"]:
            M = np.array(fc["M"])
            for region in fc["rings"]:
                for ring in region:
                    pts = np.array(ring)
                    out.append((M @ np.c_[pts, np.zeros(len(pts)), np.ones(len(pts))].T).T[:, :3])
    return np.concatenate(out)


def test_radial_axes_side_by_side_each_keep_to_their_own_lobe():
    """The dumbbell: an axis through each ball, parallel, across the neck. Each axis owns the part of the model
    nearest to it, so every ring and half-slice of one ball stops at the middle of the neck, nothing of one ball is
    slotted onto anything of the other, the spine — automatic, since there are two axes — is one part through both,
    and every ring is on it. Clean with the checks on and autofix off."""
    axes = [[[-72, 0, -108], [72, 0, -108]], [[-72, 0, 108], [72, 0, 108]]]
    plan = build(EXAMPLES / "dumbbell.stl", "radial", {"axes": axes, "count": 8, "ring_count": 4, "thickness": 3, "autofix": "off"})
    assert plan["counts"]["errors"] == 0 and plan["counts"]["warnings"] == 0
    by = {s["label"]: s for s in plan["slices"]}
    lobe = lambda s: np.sign(s["M"][2][3])                        # rings and half-slices sit on their axis: z = ±108
    for s in plan["slices"]:
        if s["label"] == "SP-1":
            continue
        assert (world_pts(s)[:, 2] * lobe(s) >= -3).all(), s["label"]      # nothing past the neck's middle (a hair of clearance)
        assert all(e == "SP-1" or lobe(by[e]) == lobe(s) for e in s["engages"]), s["label"]
    spine = by["SP-1"]
    assert len(spine["pieces"]) == 1 and np.ptp(world_pts(spine)[:, 2]) > 0.9 * 360
    assert all("SP-1" in s["engages"] for s in plan["slices"] if s["label"].startswith("Z-"))


def test_radial_axes_meeting_at_an_angle_share_the_plane_they_lie_in():
    """A snowman with an axis per ball, each tilted to its ball and meeting the next at the waist — not parallel,
    but on one plane: that plane is the spine, every fan starts on it, and the lobes meet along the surface halfway
    between their axes. Clean with autofix off."""
    axes = [[[6, 0, -171], [15, 0, -21]], [[15, 0, -21], [33, 0, 84]], [[33, 0, 84], [42, 0, 171]]]
    plan = build(EXAMPLES / "snowman.stl", "radial", {"axes": axes, "count": 4, "ring_count": 2, "thickness": 3, "autofix": "off"})
    assert plan["counts"]["errors"] == 0
    assert [s["label"] for s in plan["slices"] if s["label"].startswith("SP-")] == ["SP-1"]
    for i in (1, 2, 3):
        assert len([s for s in plan["slices"] if s["label"].startswith(f"R{i}-")]) == 2 * (4 - 1)
    assert all("SP-1" in s["engages"] for s in plan["slices"] if s["label"].startswith("Z-"))


def test_radial_axes_at_right_angles_work_and_the_fix_keeps_them_on_their_lobes():
    """The dumbbell with its axes at right angles: across the lower ball along x, up the upper ball along z. They
    share the plane y = 0, so it slices clean with one spine through both. Turn the upper one to y and no plane
    holds both; the one-click fix keeps each axis on its own ball (centre and length unchanged) and turns it back
    into a common plane — exactly the layout above, clean again. The fix used to project the ends onto the best-fit
    plane, which collapsed the x axis to a point."""
    base = {"count": 8, "ring_count": 4, "thickness": 3, "autofix": "off"}
    good = [[[-72, 0, -108], [72, 0, -108]], [[0, 0, 36], [0, 0, 180]]]
    plan = build(EXAMPLES / "dumbbell.stl", "radial", {**base, "axes": good})
    assert plan["counts"]["errors"] == 0 and plan["counts"]["warnings"] == 0
    assert [s["label"] for s in plan["slices"] if s["label"].startswith("SP-")] == ["SP-1"]
    skew = build(EXAMPLES / "dumbbell.stl", "radial", {**base, "axes": [good[0], [[0, -72, 108], [0, 72, 108]]]})
    fixed = skew["fixes"][0]["options"][0]["set"]["axes"]
    for (a, b), (c, d) in zip(fixed, good):                               # exactly the working layout, end for end
        assert np.allclose(a, c, atol=0.5) and np.allclose(b, d, atol=0.5), (fixed, good)
        assert abs(float(np.linalg.norm(np.subtract(b, a))) - 144) < 0.5  # every axis keeps its length
    assert np.allclose(np.mean(fixed[1], axis=0), [0, 0, 108], atol=0.5)  # …and stays on its ball
    again = build(EXAMPLES / "dumbbell.stl", "radial", {**base, "axes": fixed})
    assert again["counts"]["errors"] == 0 and again["counts"]["warnings"] == 0


def test_radial_a_lobe_between_two_others_reaches_the_spine_through_the_neck(tmp_path):
    """Three balls on a neck, a parallel axis through each: the middle ball's rings have no side of their own and
    reach the spine through a neighbour. Its rings near the axis go down the neck at no cost; its edge rings would
    have to cut the neighbour's cap off the spine, so they stay off it and are held by their own half-slices. The
    spine stays one piece, every lobe is on it — this used to report the spine cut into three loose regions. The edge
    rings were whole disks the spine ran across, their sheets in each other (bug 089); now each is parted at the
    spine into two half rings a slot's width apart, one each side of it (bug 094)."""
    from trimesh.creation import icosphere, cylinder
    m = trimesh.boolean.union([icosphere(4, 70).apply_translation([0, 0, z]) for z in (-160, 0, 160)]
                              + [cylinder(radius=28, height=320, sections=64)])
    path = tmp_path / "triple.stl"; m.export(path)
    axes = [[[-70, 0, z], [70, 0, z]] for z in (-160, 0, 160)]
    plan = build(path, "radial", {"axes": axes, "count": 8, "ring_count": 4, "thickness": 3, "autofix": "off"})
    assert plan["counts"]["errors"] == 0, [f"{s['label']}: {e}" for s in plan["slices"] for e in s["errors"]][:3]
    spine = next(s for s in plan["slices"] if s["label"] == "SP-1")
    assert len(spine["pieces"]) == 1
    rings = {s["label"]: s for s in plan["slices"] if s["label"].startswith("Z-")}
    for lab in ("Z-5", "Z-8"):                                  # the spine plane is y = 0: one half each side of it
        sides = sorted(np.sign(world_pts({"pieces": [pc]})[:, 1].mean()) for pc in rings[lab]["pieces"])
        assert sides == [-1, 1], (lab, [pc["label"] for pc in rings[lab]["pieces"]])
    from tests.test_assembly import slotted_overlaps
    assert not [o for o in slotted_overlaps(plan, every=True) if "SP-1" in o[:2]]   # nothing in the spine's sheet
    on = {l for l, s in rings.items() if "SP-1" in s["engages"]}
    lobe = lambda l: (int(l[2:]) - 1) // 4                        # four rings per axis, numbered straight through
    assert {lobe(l) for l in on} == {0, 1, 2}                    # every ball tied to the spine
    assert on >= {"Z-6", "Z-7"} and not on & {"Z-5", "Z-8"}       # the middle ball: inner rings on, edge rings off


def test_radial_axes_on_no_single_plane_are_refused_with_a_fix():
    """No flat sheet passes through skew axes, so nothing could join one fan to the next: an error, and a one-click
    fix that puts every axis end on the plane nearest to all of them — applying it gives a plan with a spine."""
    axes = [[[0, 0, -80], [0, 0, 0]], [[-40, 30, 60], [40, 30, 60]]]
    plan = build(EXAMPLES / "snowman.stl", "radial", {"axes": axes, "count": 4, "ring_count": 2, "autofix": "off"})
    assert any("not on one plane" in e for e in plan["errors"])
    assert not [s for s in plan["slices"] if s["label"].startswith("SP-")]
    fix = plan["fixes"][0]["options"][0]
    flat = build(EXAMPLES / "snowman.stl", "radial", {"axes": fix["set"]["axes"], "count": 4, "ring_count": 2, "autofix": "off"})
    assert not any("plane" in e for e in flat["errors"])
    assert [s["label"] for s in flat["slices"] if s["label"].startswith("SP-")] == ["SP-1"]


def test_radial_lobes_meet_at_a_flat_plane_you_can_move():
    """Neighbouring lobes are parted by a flat plane between their axes — through the middle of the axes' closest
    points, facing centre to centre — carried in the plan as B-1-2 so the 3D view can show it and the per-slice
    offset moves it: raised 25 mm, the lower ball's half-slices reach 25 mm higher."""
    axes = [[[0.7, -2, -168], [0.7, -2, -5.7]], [[16.8, 3.6, -5.7], [16.8, 3.6, 97.6]], [[36.6, 10.4, 97.6], [36.6, 10.4, 168]]]
    base = {"axes": axes, "count": 6, "ring_count": 3, "thickness": 3, "autofix": "off"}
    plan = build(EXAMPLES / "snowman.stl", "radial", base)
    labels = [b["label"] for b in plan["bounds3d"]]
    assert labels == ["B-1-2", "B-2-3"]                             # the plane between the first and last ball would sit inside the middle one
    M = np.array(plan["bounds3d"][0]["M"])
    assert abs(M[2, 3] + 5.7) < 1e-6 and M[2, 2] > 0.98               # at the waist, facing up the stack
    top = lambda p: max(world_pts(s)[:, 2].max() for s in p["slices"] if s["label"].startswith("R1-"))
    raised = build(EXAMPLES / "snowman.stl", "radial", {**base, "offset": {"B-1-2": 25}})
    assert abs((top(raised) - top(plan)) - 25) < 1.5
    assert raised["counts"]["errors"] == 0


def test_radial_spine_slot_reaches_the_spines_edge_past_a_lobe():
    """Three vertical axes side by side up a leaning snowman (the bundled preset): at the height of a middle ring the
    spine's material runs on past that ring's lobe. Its slot for the ring has to run on to the spine's own edge —
    stopped at the lobe boundary it is a slit inside the sheet, and the insertion check refuses it."""
    axes = [[[0.7, -2, -168], [0.7, -2, -5.7]], [[16.8, 3.6, -5.7], [16.8, 3.6, 97.6]], [[36.6, 10.4, 97.6], [36.6, 10.4, 168]]]
    plan = build(EXAMPLES / "snowman.stl", "radial", {"axes": axes, "count": 6, "ring_count": 3, "thickness": 3, "autofix": "off"})
    assert plan["counts"]["errors"] == 0, [f"{s['label']}: {e}" for s in plan["slices"] for e in s["errors"]][:3]
    assert all("SP-1" in s["engages"] for s in plan["slices"] if s["label"].startswith("Z-"))


def _slot_marks_checked(plan, radial=True, along=False, exact=False):
    """Every slot mark of a plan, checked against the slots as found from the parts it names (their outlines where
    they meet this part's plane, in this part's frame): on its own piece, nearer the slot of the part it names than
    any other, within reach of it, and upright on the sheet, or, with `along` (a band's wall too narrow for that),
    reading along the wall. A piece with slots has marks (with `along`, a small piece may have no room). Radial: the rings carry the half-slices' labels
    without the fan's prefix, the half-slices none. Grids and bands (`radial` False): every part carries the full
    labels of the parts of the other families it crosses, of each family the first two and the last it holds; with
    `exact`, all of them. Returns {piece label: [mark texts]}."""
    import shapely
    from shapely.geometry import LineString, Point, Polygon
    from lamina3d.core.labels import mark_box
    area = lambda pcs: shapely.union_all([Polygon(r[0], r[1:]) for pc in pcs for r in pc["kerfed"]])   # noqa: E731
    name = (lambda lab: lab.split("-", 1)[1]) if radial else (lambda lab: lab)   # noqa: E731

    def seat(half, ring):
        H, R = np.asarray(half["M"]), np.asarray(ring["M"])
        a = H[:3, :2].T @ R[:3, 2]; c = R[:3, 2] @ (R[:3, 3] - H[:3, 3])            # the ring's plane in the half's frame: a·q = c
        p0, d = a * c / (a @ a), np.array([-a[1], a[0]]) / np.linalg.norm(a)
        on = area(half["pieces"]).intersection(LineString([p0 - 1e4 * d, p0 + 1e4 * d]))
        return shapely.transform(on, lambda q: (q @ H[:3, :2].T + H[:3, 3] - R[:3, 3]) @ R[:3, :2])

    by = {s["label"]: s for s in plan["slices"]}
    named = (lambda s, h: h.startswith("R")) if radial else (lambda s, h: by[h]["group"] != s["group"])   # noqa: E731
    fams = list(dict.fromkeys(s["group"] for s in plan["slices"]))
    out = {}
    for ring in [s for s in plan["slices"] if s["label"].startswith("Z-")] if radial else plan["slices"]:
        seats = {h: seat(by[h], ring) for h in ring["engages"] if h in by and named(ring, h)}
        for pc in ring["pieces"]:
            g = area([pc])
            out[pc["label"]] = [m[2] for m in pc["kerfed_marks"] if m[2] in map(name, seats)]
            held = [h for h in seats if g.distance(seats[h]) < 0.5]
            assert out[pc["label"]] or not held or along, pc["label"]   # a narrow wall: a small corner piece may have no room
            if not radial:                              # per family it crosses: the first two and the last it holds
                runs = [[s["label"] for s in plan["slices"] if s["group"] == f and s["label"] in held] for f in fams]
                want = {h for r in runs for h in r[:2] + r[-1:]}
                assert set(out[pc["label"]]) <= want and (not exact or set(out[pc["label"]]) == want), (pc["label"], out[pc["label"]], want)
            for m, pm in zip(pc["kerfed_marks"], pc["marks"]):
                if m[2] not in map(name, seats):
                    continue
                at = Point(m[:2])
                near = min(seats, key=lambda h: seats[h].distance(at))
                # beside the slot, or on a crowded ring on its line past the closed end: at most 0.6 mm + 3 radii of the
                # mark's turn-proof room from the slot's end, and the slot's half-width and corner relief from the half-slice
                reach = 0.6 + 3 * mark_box(0.0, 0.0, m[2], m[4], None).bounds[2] + 2
                assert g.contains(at) and name(near) == m[2] and seats[near].distance(at) < reach, (pc["label"], m[2], near)
                if abs((pm[3] + pc["place"][3] + 180) % 360 - 180) < 0.01:
                    continue                            # upright on the sheet
                # else along the wall: its text along the nearest edge of the part with its notches closed
                closed = g.buffer(2.5).buffer(-2.5)
                edge = min((r for p in getattr(closed, "geoms", [closed]) for r in (p.exterior, *p.interiors)), key=lambda r: r.distance(at))
                s = edge.project(at); a, b = edge.interpolate(s - 1), edge.interpolate(s + 1)
                t = np.radians(pm[3])
                assert along and abs(np.cos(t) * (b.y - a.y) - np.sin(t) * (b.x - a.x)) / a.distance(b) < 0.2, (pc["label"], m[2], pm[3])
    if radial:
        assert not [m for h in by.values() if h["label"].startswith("R") for pc in h["pieces"] for m in pc["marks"]]
    return out


@pytest.mark.parametrize("example, first, second, last", [("sphere", "1a", "2a", "10a"), ("blob", "1a", "2a", "8a")])
def test_radial_builds_half_slice_1a_then_the_rings_and_marks_where_the_half_slices_start_and_end(example, first, second, last):
    """The guide, the steps slider and the build video go in the plan's order (bug 096). A ring's slots open outward and
    a half-slice's toward the axis, so with one axis the half-slice 1a goes first, every ring slides onto it, then the
    other half-slices slide in from outside. Every ring carries the names of the first two half-slices (1a, 2a: where to
    start and which way round) beside the slots they go into, and of the last one on that side (8a on the blob), each
    in its cut file. With the setting off, or with puzzle labels (whose codes tell no order), there are none."""
    from lamina3d.core.export import items_for_sheet, texts
    params = json.loads((ROOT / "examples" / "presets.json").read_text(encoding="utf-8"))[example]["params"]
    plan = build(EXAMPLES / f"{example}.stl", "radial", params)
    order = [s["label"] for s in plan["slices"]]
    rings = [s for s in plan["slices"] if s["label"].startswith("Z-")]
    halves = [s for s in plan["slices"] if s["label"].startswith("R-")]
    n = len(rings)
    assert rings and halves and order[0] == f"R-{first}" and all(o.startswith("Z-") for o in order[1:1 + n]), order
    assert all(o.startswith("R-") for o in order[1 + n:]) and len(order) == 1 + n + len(halves) - 1, order
    marks = _slot_marks_checked(plan)
    for pc in (pc for s in rings for pc in s["pieces"]):
        assert sorted(marks[pc["label"]]) == sorted([first, second, last]), (pc["label"], marks[pc["label"]])
        assert {first, second, last} <= {t for t, _, _ in texts(items_for_sheet(plan, pc["place"][0]), plan["params"]["font"])}
    for change in ({"slot_marks": False}, {"label_style": "code"}):
        other = build(EXAMPLES / f"{example}.stl", "radial", {**params, **change})
        assert not [m for s in other["slices"] for pc in s["pieces"] for m in pc["marks"] if s["label"].startswith("Z-")], change


def test_radial_slot_marks_on_split_rings_and_half_rings(tmp_path):
    """A ring cut in pieces to fit the sheet, and rings parted at the spine into two half rings (bug 094), mark on each
    piece the first two and the last slot that piece has: a half ring on the "b" side marks its "b" slots."""
    params = json.loads((ROOT / "examples" / "presets.json").read_text(encoding="utf-8"))["sphere"]["params"]
    split = _slot_marks_checked(build(EXAMPLES / "sphere.stl", "radial", {**params, "sheet": [120, 120]}))
    assert len([k for k in split if k.startswith("Z-2-")]) == 4 and all(split[k] for k in split if k.startswith("Z-2-")), split
    balls = [trimesh.creation.icosphere(4, 70).apply_translation([0, 0, z]) for z in (-160, 0, 160)]
    path = tmp_path / "triple.stl"
    trimesh.boolean.union(balls + [trimesh.creation.cylinder(radius=28, height=320, sections=64)]).export(path)
    axes = [[[-70, 0, z], [70, 0, z]] for z in (-160, 0, 160)]
    halves = _slot_marks_checked(build(path, "radial", {"axes": axes, "count": 8, "ring_count": 4, "thickness": 3, "autofix": "off"}))
    assert sorted(map(sorted, (halves["Z-5-1"], halves["Z-5-2"]))) == [["2a", "3a", "8a"], ["2b", "3b", "8b"]], halves


def _in_cut_files(plan, marks):
    """Every piece's slot marks are in its sheet's cut file."""
    from lamina3d.core.export import items_for_sheet, texts
    on = {}
    for pc in (pc for s in plan["slices"] for pc in s["pieces"]):
        sheet = pc["place"][0]
        if sheet not in on:
            on[sheet] = {t for t, _, _ in texts(items_for_sheet(plan, sheet), plan["params"]["font"])}
        assert set(marks[pc["label"]]) <= on[sheet], (pc["label"], marks[pc["label"]])


def _no_slot_marks(model, mode, params):
    for change in ({"slot_marks": False}, {"label_style": "code"}):
        other = build(model, mode, {**params, **change})
        assert not [m for s in other["slices"] for pc in s["pieces"] for m in pc["marks"] if m[2] in s["engages"]], change


def test_interlocked_slot_marks_name_the_other_family_beside_its_slots():
    """Each slice of a grid carries, beside its slots, the full labels of the first two and the last slice of the
    other family it crosses: on the 1st family (in first) where the 2nd goes, on the 2nd which way round it goes on.
    Upright on the sheet, in the cut file; none with the setting off or with puzzle labels."""
    params = json.loads((ROOT / "examples" / "presets.json").read_text(encoding="utf-8"))["torus"]["params"]
    plan = build(EXAMPLES / "torus.stl", "interlocked", params)
    marks = _slot_marks_checked(plan, radial=False, exact=True)
    first = plan["slices"][0]
    assert first["group"] == "X" and marks[first["pieces"][0]["label"]], marks
    assert all(m.startswith("Y-") for s in plan["slices"] if s["group"] == "X" for pc in s["pieces"] for m in marks[pc["label"]])
    assert all(m.startswith("X-") for s in plan["slices"] if s["group"] == "Y" for pc in s["pieces"] for m in marks[pc["label"]])
    assert sum(map(len, marks.values())) == 64          # 24 parts, every slot it names has room
    _in_cut_files(plan, marks)
    _no_slot_marks(EXAMPLES / "torus.stl", "interlocked", params)


@pytest.mark.parametrize("model, params, along", [
    ("cube.stl", {"autofix": "off", "thickness": 4, "nx": 3, "ny": 3, "nz": 3, "ring_wall": 12}, False),   # room upright
    ("sphere.stl", {}, True),                           # the 8 mm wall: an upright "Y-1" takes 8.6 mm at any turn
])
def test_band_slot_marks_name_the_bands_of_every_other_family(model, params, along):
    """Each band, and each piece of a cut band, carries beside its slots the full labels of the first two and the last
    band it crosses of every other family. A 12 mm wall holds them upright; on the default 8 mm wall they read along
    the wall where an upright one has no room."""
    plan = build(EXAMPLES / model, "bands", params)
    marks = _slot_marks_checked(plan, radial=False, along=along, exact=not along)
    turned = [m for s in plan["slices"] for pc in s["pieces"] for m in pc["marks"] if m[2] in s["engages"]
              and abs((m[3] + pc["place"][3] + 180) % 360 - 180) >= 0.01]
    assert bool(turned) == along
    placed = sum(map(len, marks.values()))
    assert placed == 81 if not along else placed >= 80, placed   # the sphere: 84 of 100, the 16 lost on corner pieces with one slot
    assert sorted(marks["X-2"]) == ["Y-1", "Y-2", "Y-4", "Z-1", "Z-2", "Z-4"] if along else marks["X-2"], marks["X-2"]
    _in_cut_files(plan, marks)
    _no_slot_marks(EXAMPLES / model, "bands", params)


def test_folded_panels_keep_an_open_surface_instead_of_closing_it(tmp_path):
    """A clothing pattern, a mask, a shell with a neck hole is the input for folded panels, not a broken solid.
    Mending ran before anything looked at the mesh and closed exactly these into solids; now the surface is panelled
    as it is, every triangle of it surviving."""
    ball = trimesh.creation.icosphere(subdivisions=2, radius=40)
    open_mesh = trimesh.Trimesh(ball.vertices, ball.faces[ball.triangles_center[:, 2] <= 25], process=True)
    assert not open_mesh.is_watertight
    path = tmp_path / "open.stl"
    open_mesh.export(path)

    plan = build(path, "folded", {"facet": 0, "joint": "laced", "autofix": "off"})
    assert any("open surface" in n for n in plan["notes"])
    assert not any("remesh" in n for n in plan["notes"])
    assert plan["counts"]["faces"] == len(open_mesh.faces)      # nothing was filled in behind the panels' back
    assert [s for s in plan["slices"] if s["group"] == "F"]


def test_size_then_scale_multiply():
    """size sets the target, scale multiplies it: asked for 30 mm across at scale 0.5, the model comes out 15 mm."""
    plan = build(EXAMPLES / "cube.stl", "stacked", {"distribution": "count", "count": 3, "size": [30, 0, 0], "scale": 0.5, "autofix": "off"})
    assert abs(plan["bbox"][0] - 15) < 1e-6


def test_stacked_cube_is_a_whole_cube_and_a_tilted_one_is_offered_square(tmp_path):
    """Reported: a 100 mm cube stacked from 4 mm stock came out as 23 layers, 92 mm, all of the missing height at the
    top — and the reporter's rotate x = 85 turned it into a staircase with nothing saying so. A cube now stacks as
    tall as it is, centred, and one sitting a few degrees off square carries a note with the rotate that squares it."""
    stl = tmp_path / "cube100.stl"
    trimesh.creation.box([100, 100, 100]).export(stl)
    params = {"axis": "y", "thickness": 4, "connect": "none", "autofix": "off"}
    plan = build(stl, "stacked", params)
    ys = [sl["M"][1][3] for sl in plan["slices"]]
    assert plan["counts"]["slices"] == 25 and abs(min(ys) + max(ys)) < 1e-6 and plan["coverage"] > 0.99
    assert not plan["square"]
    tilted = build(stl, "stacked", {**params, "rotate": [85, 0, 0]})
    assert tilted["square"] == {"rotate": [90.0, 0.0, 0.0], "off": 5.0}
    assert build(stl, "stacked", {**params, "rotate": tilted["square"]["rotate"]})["coverage"] > 0.99


@pytest.mark.parametrize("joint", ["rivet", "laced", "strip"])
def test_folded_holes_keep_the_wall_the_check_asks_for(joint):
    """Reported on the wedge: P-1 'a hole sits closer than 2 mm to the outline', and its one-click fix set dowel_d,
    which folded never reads. The panel holes were placed half a min_feature from the edge while the check asks for
    a whole one, a hole exactly min_feature in was counted as closer, and a strip's end holes sat in its rounded cap
    at 0.47 mm. Every hole now keeps the full wall, so the warning has nothing to report."""
    plan = build(EXAMPLES / "wedge.stl", "folded", {"thickness": 1, "facet": 0, "joint": joint, "autofix": "off"})
    assert not [w for s in plan["slices"] for w in s["warnings"] if "closer than" in w]
    assert sum(1 for s in plan["slices"] if s["group"] == "F" for _ in s["pieces"]) >= 1


@pytest.mark.parametrize("joint", [j for j in JOINTS if j not in ("snap", "click")])     # snap and click are for printed panels: a cut sheet gets an error (tests/test_snap.py)
def test_folded_tabs_stay_on_their_panel(joint):
    """Found by the release's media run on Linux: the ticked joint's ticks touch the panel only along its edge, and
    rounding put their base a hair outside it, so each tick came off as a 5 × 6 mm piece of its own (9 errors on the
    landing page's 90 mm cube; none on Windows). Every joint's tabs are one piece with the net."""
    plan = build(EXAMPLES / "cube.stl", "folded", {"size": [90, 0, 0], "joint": joint, "facet": 0, "inset": 6, "spacing": 30,
                                                   "thickness": 1, "autofix": "off"})
    assert plan["counts"]["errors"] == 0, [e for s in plan["slices"] for e in s["errors"]][:3]


def test_one_sheet_nests_everything_on_one_strip():
    """one_sheet ignores the sheet height: one sheet as wide as asked and as long as it needs, nothing split."""
    params = {"nx": 6, "ny": 5, "sheet": [200, 120], "autofix": "off"}
    many = build(EXAMPLES / "egg.stl", "interlocked", params)
    one = build(EXAMPLES / "egg.stl", "interlocked", {**params, "one_sheet": True})
    assert many["sheets"] > 1 and one["sheets"] == 1
    assert one["sheet"][0] == 200 and one["sheet"][1] > 120
    assert one["counts"]["parts"] == one["counts"]["slices"]
    assert one["params"]["sheet"] == [200, 120]                     # the user's sheet is reported back untouched


def test_build_is_deterministic():
    """Same model and params, same plan JSON: the coverage sampler is seeded, nothing else draws randomness.
    The stage timing is the one thing in a plan that is allowed to differ between two runs, and with it which stages
    the second run took from the first."""
    params = {"nx": 4, "ny": 3, "autofix": "off"}
    p1 = build(EXAMPLES / "egg.stl", "interlocked", params); p1.pop("timing", None); p1.pop("reused", None)
    p2 = build(EXAMPLES / "egg.stl", "interlocked", params); p2.pop("timing", None); p2.pop("reused", None)
    assert json.dumps(p1, sort_keys=True) == json.dumps(p2, sort_keys=True)


def test_folded_panels_in_a_material_that_does_not_fold_say_so_and_offer_ribs():
    """Asked for: folded panels took 3 mm plywood without a word, though plywood cracks along a score where cardboard
    folds. Fold lines (or tabs that fold over the seam) in a material too thick to fold are an error, with a fix that
    folds nothing: every face its own panel, joined by ribs. A material of your own is checked as its base kind."""
    job = {"thickness": 3, "joint": "tab", "facet": 15, "autofix": "off"}
    fold_err = lambda plan: [e for e in plan["errors"] if "fold(s) in" in e]         # noqa: E731
    ply = build(EXAMPLES / "cube.stl", "folded", {**job, "material": "plywood"})
    assert fold_err(ply) and "does not fold" in fold_err(ply)[0], ply["errors"]
    fix = ply["fixes"][0]["options"][0]["set"]
    assert fix["separate"] is True and fix["joint"] == "rib" and fix["facet"] > job["facet"]   # 15 mm: 1995 faces, over the cap
    fixed = build(EXAMPLES / "cube.stl", "folded", {**job, "material": "plywood", **fix})
    assert not fixed["errors"], fixed["errors"]                                      # the fix leads to no other error
    assert not fold_err(build(EXAMPLES / "cube.stl", "folded", {**job, "material": "cardboard"}))
    mine = build(EXAMPLES / "cube.stl", "folded", {**job, "material": "my birch ply", "material_kind": "plywood"})
    assert fold_err(mine) and "plywood" in fold_err(mine)[0]


def test_folded_sheet_lies_inside_the_surface_with_its_scores_on_the_inside():
    """Asked for: the seams showed on the outside. The panels were centred on the model's surface, half a sheet proud,
    with a notch on the outside of every fold, and the net was laid out seen from outside, so the scores and numbers
    were engraved on the outside face. Now the outer face lies on the surface and, by default, the net is mirrored so
    the inside face is up on the cutter: a cube's convex folds are valley lines seen from there."""
    from lamina3d.core.solid import assembled
    job = {"thickness": 3, "material": "cardboard", "facet": 0, "joint": "seam", "autofix": "off"}
    plan = build(EXAMPLES / "cube.stl", "folded", job)
    assert np.allclose(assembled(plan).bounds, [[-90] * 3, [90] * 3], atol=1e-3)    # not grown by half a sheet
    folds = lambda plan: {s for sl in plan["slices"] if sl["group"] == "F" for pc in sl["pieces"] for s, _ in pc["kerfed_lines"]}   # noqa: E731
    assert folds(plan) == {"dashed"}
    assert folds(build(EXAMPLES / "cube.stl", "folded", {**job, "score_side": "outside"})) == {"solid"}


def test_folded_says_when_the_sheet_is_too_thick_to_fold_round_the_curve():
    """A sheet folded by θ gives up t·tan(θ/2) of the inside of the bend on each side of the fold: round a 5 mm
    radius a 1.5 mm sheet closes, an 8 mm one cannot (a curve needs a radius bigger than the sheet)."""
    job = {"size": [10, 0, 0], "material": "fabric", "facet": 2, "joint": "seam", "autofix": "off"}
    closes = lambda t: not [w for sl in build(EXAMPLES / "sphere.stl", "folded", {**job, "thickness": t})["slices"]   # noqa: E731
                            for w in sl["warnings"] if "cannot close" in w]
    assert closes(1.5) and not closes(8)


def test_folded_panels_printed_get_a_groove_at_every_fold_down_to_the_hinge_skin(tmp_path):
    """Asked for: print the panels thick and still fold them. PETG does not fold along a score, but printed it can
    carry a V groove at every fold, cut to the fold's own angle, with a thin skin left as the hinge. The bundled
    fold_test opens that way: no error, and under the middle of a groove the printed part is the skin and no more."""
    from lamina3d.core.solid import proto_set
    pr = json.loads((EXAMPLES / "presets.json").read_text(encoding="utf-8"))["fold_test"]
    job = {**pr["params"], "material_kind": "PETG", "autofix": "off"}
    plan = build(EXAMPLES / "fold_test.stl", "folded", job)
    assert not plan["errors"] and plan["counts"]["errors"] == 0
    sl = plan["slices"][0]; pc = sl["pieces"][0]
    stops = lambda grooves: {round(np.degrees(closes_at(g["wide"], sl["thickness"] - g["skin"]))) for g in grooves}   # noqa: E731  the fold at which the walls meet
    bends = stops(pc["grooves"])
    assert {45, 90, 104} <= bends                                       # each groove opened to its own fold
    assert True in {g["top"] for g in pc["grooves"]}                            # mountain folds are grooved from the face up on the bed
    assert sum(len(fc.get("bevel", [])) for fc in pc["facets"]) == len(pc["grooves"]) + sum(1 for fc in pc["facets"] if fc.get("hinge") and fc["hinge"][7])   # the 3D view draws every groove: a fold on both its faces
    proto_set(plan, tmp_path, labels="none")
    part = trimesh.load(tmp_path / "P-1.stl")
    # closed: no edge with a face on one side only (two grooves that touch share an edge between four faces)
    assert (np.unique(part.edges_sorted, axis=0, return_counts=True)[1] % 2 == 0).all() and part.volume > 0
    x0 = min(x for r in pc["kerfed"] for x, _ in r[0]); y0 = min(y for r in pc["kerfed"] for _, y in r[0])
    g = max((g for g in pc["grooves"] if g["top"]), key=lambda g: np.hypot(g["b"][0] - g["a"][0], g["b"][1] - g["a"][1]))
    a, b = np.array(g["a"]), np.array(g["b"])
    mid = (a + b) / 2 - [x0, y0]; along = b - a
    sec = part.section(plane_origin=[*mid, 0], plane_normal=[*along, 0]).vertices
    under = sec[np.linalg.norm(sec[:, :2] - mid, axis=1) < g["land"] / 2 + 0.01]
    assert np.isclose(under[:, 2].max(), job["hinge"], atol=0.02) and np.isclose(under[:, 2].min(), 0, atol=1e-3)
    assert "does not fold" in build(EXAMPLES / "fold_test.stl", "folded", {**job, "hinge": 0})["errors"][0]
    tight = build(EXAMPLES / "fold_test.stl", "folded", {**job, "hinge_stop": -5})["slices"][0]["pieces"][0]["grooves"]
    assert stops(tight) >= {40, 85, 99}   # every fold stops 5° sooner


@pytest.mark.parametrize("model", ["fold_test", "bracket", "cube"])
def test_folded_net_never_lays_a_face_against_one_it_does_not_join(model):
    """Reported from a print: a wall folded down into the notch of an L-shaped face landed with its far side exactly on
    the notch's other edge. The outline joined the two along that line, so the wall was held on two sides and could
    not fold (and a cut file lost the cut). In a net, two faces lie edge to edge only where they join on the model."""
    from shapely.geometry import Polygon
    from lamina3d.core.modes.folded import simplify
    from lamina3d.core.unfold import unfold, contact
    mesh = simplify(trimesh.load(EXAMPLES / f"{model}.stl", force="mesh"), 0)
    _, _, panels, _ = unfold(mesh, False, 0, (315, 310), "auto")
    joined = {(int(a), int(b)) for a, b in mesh.face_adjacency} | {(int(b), int(a)) for a, b in mesh.face_adjacency}
    for pn in panels:
        tris = {f: Polygon(pn.tri[f]) for f in pn.faces}
        for i, f in enumerate(pn.faces):
            fat = tris[f].buffer(0.01)
            for g in pn.faces[i + 1:]:
                if (f, g) not in joined:
                    shared = [pn.tri[g][list(mesh.faces[g]).index(v)] for v in mesh.faces[g] if v in mesh.faces[f]]
                    assert contact(tris[g], fat, shared) <= 1.0, (model, f, g)


def test_folded_printed_glue_tabs_are_flaps_of_the_skin():
    """A glue tab as thick as a printed sheet would fold into the panel it glues to. Printed, a tab keeps only the
    hinge skin: a thin flap on a mitred seam, shown on the outside of the panel it folds onto."""
    from lamina3d.core.solid import proto_set
    pr = json.loads((EXAMPLES / "presets.json").read_text(encoding="utf-8"))["fold_test"]
    plan = build(EXAMPLES / "fold_test.stl", "folded", {**pr["params"], "material_kind": "PETG", "joint": "tab", "tab_h": 8, "autofix": "off"})
    assert plan["counts"]["errors"] == 0
    pc = plan["slices"][0]["pieces"][0]
    assert len(pc["thin"]) >= 10 and pc["thin_t"] == 0.4
    assert all(len(poly) == 1 for poly in pc["kerfed"])                    # no tab touches the panel or another tab: that would close a hole and hold it on two sides
    assert sum(1 for fc in pc["facets"] if fc.get("t") == 0.4) == len(pc["thin"])        # the 3D view draws them thin
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        proto_set(plan, d, labels="none")
        part = trimesh.load(pathlib.Path(d) / "P-1.stl")
    assert part.body_count == 1                                            # every tab still hangs on its panel
    x0 = min(x for r in pc["kerfed"] for x, _ in r[0]); y0 = min(y for r in pc["kerfed"] for _, y in r[0])
    for rings in pc["thin"]:
        mid = np.mean(rings[0], axis=0) - [x0, y0]
        near = part.vertices[np.linalg.norm(part.vertices[:, :2] - mid, axis=1) < 2.5]
        assert len(near) == 0 or near[:, 2].max() < 0.41                    # nothing above the skin inside a tab


def test_folded_stiff_panels_meet_at_their_inside_edges():
    """Asked for: in metal or wood the panels did not go together. Two square-cut panels that both reach the model's
    edge share the corner on every outward seam, and stiff sheet has nowhere to go. Each seam edge is cut back by
    t × tan(bend / 2): on a cube in 6 mm sheet that is 6 mm off every side of every face."""
    job = {"thickness": 6, "material": "plywood", "facet": 0, "separate": True, "joint": "laced", "autofix": "off", "sheet": [1200, 800]}
    side = lambda fit: max(build(EXAMPLES / "cube.stl", "folded", {**job, "edge_fit": fit})["slices"][0]["extents"])   # noqa: E731
    assert np.isclose(side("outer"), 180, atol=0.05) and np.isclose(side("inner"), 168, atol=0.05)


def colliding_pairs(plan):
    """Pairs of folded panels whose solids share volume (over 0.5 mm³): each facet one sheet deep, as the 3D view and
    the STL have it, intersected with every facet of every other panel."""
    import manifold3d as m3
    from shapely.geometry import Polygon
    from shapely.geometry.polygon import orient
    solids = []
    for i, sl in enumerate(plan["slices"]):
        for fc in sl["pieces"][0]["facets"] if sl["group"] == "F" else []:
            for rings in fc["rings"]:
                ring = np.asarray(orient(Polygon(rings[0]), 1).exterior.coords)[:-1]
                t = sl["thickness"]
                solids.append((i, m3.Manifold.extrude(m3.CrossSection([ring]), t).translate([0, 0, -t / 2]).transform(np.array(fc["M"])[:3, :4])))
    return sum(1 for a, (i, x) in enumerate(solids) for j, y in solids[a + 1:] if i != j and (x ^ y).volume() > 0.5)


@pytest.mark.parametrize("model", ["cube", "pyramid", "fold_test"])
def test_folded_stiff_panels_do_not_share_space(model):
    """The proof that stiff panels go together: in 3 mm steel, every face its own panel, no two panels occupy the same
    space with `edge fit` inner or through, where with outer (both edges on the model's edge) every seam collides."""
    job = {"thickness": 3, "material": "steel", "facet": 0, "separate": True, "joint": "laced", "autofix": "off", "sheet": [3000, 2000], "printed": False}
    pairs = lambda fit: colliding_pairs(build(EXAMPLES / f"{model}.stl", "folded", {**job, "edge_fit": fit}))   # noqa: E731
    assert pairs("outer") > 10
    assert pairs("inner") == 0 and pairs("through") == 0


def test_folded_says_when_the_model_is_thinner_than_two_sheets(tmp_path):
    """The sheet lies inside the surface. A plate 4 mm thick has no room for a 3 mm sheet under each of its two big
    faces: those panels are told so. In 1 mm sheet there is room."""
    path = tmp_path / "plate.stl"; trimesh.creation.box([100, 80, 4]).export(path)
    job = {"facet": 0, "separate": True, "joint": "seam", "autofix": "off", "material": "plywood", "sheet": [600, 400]}
    thin = lambda t: [w for sl in build(path, "folded", {**job, "thickness": t})["slices"] for w in sl["warnings"] if "thinner than two sheets" in w]   # noqa: E731
    assert len(thin(3)) == 4 and "down to 4.0 mm" in thin(3)[0]            # the two big faces, two triangles each
    assert not thin(1)


@pytest.mark.parametrize("joint", ["laced", "rib", "tab"])
@pytest.mark.parametrize("material", [{}, {"material": "cardboard", "material_kind": "cardboard"}], ids=["unnamed", "cardboard"])
def test_folded_soft_sheet_is_not_cut_back_at_its_seams(joint, material):
    """Found by the release's media run: the landing page's cow in 1 mm card, laced, came back with 9 errors where
    0.3.2 had none. Cut back at every seam like stiff sheet, its small panels fell under the minimum part size. Card
    crushes at a seam, so it is cut as before; and a rib too small to handle is left out, not cut as a bad part."""
    plan = build(COW, "folded", {"rotate": [90, 0, 0], "joint": joint, "facet": 15, "strategy": "area", "thickness": 1, **material})
    errs = [f"{sl['label']}: {e}" for sl in plan["slices"] for e in sl["errors"]] + plan["errors"]
    assert not errs, errs[:3]


@pytest.mark.parametrize("joint", ["laced", "rib"])
def test_folded_cut_back_never_makes_a_panel_too_small(joint):
    """The same cow in 1 mm steel: cut back at its seams, some small panels fell under the minimum part and feature
    sizes (7 errors). The cut-back is never what makes a panel too small: such a panel keeps its edges and warns how
    far it presses into its neighbours."""
    plan = build(COW, "folded", {"rotate": [90, 0, 0], "joint": joint, "facet": 15, "strategy": "area", "thickness": 1,
                                                 "material": "steel", "material_kind": "steel"})
    errs = [f"{sl['label']}: {e}" for sl in plan["slices"] for e in sl["errors"]] + plan["errors"]
    assert not errs, errs[:3]
    assert any("press up to" in w for sl in plan["slices"] for w in sl["warnings"])


def test_folded_net_keeps_room_for_its_tabs():
    """Bug 045: the cow example opened with 40 of its 217 seams reduced to a plain seam. The net was grown with no
    room for the glue flaps, so a tab landed on its own panel from either side. It also had a "joints made smaller"
    line on every panel, for a hole and an inset a tab does not have. Each free edge now keeps its flap's room while
    the net grows, and only the sizes a joint uses count as made smaller."""
    plan = build(COW, "folded", {"rotate": [90, 0, 0], "joint": "tab", "facet": 15, "strategy": "area", "thickness": 1})
    warns = [w for sl in plan["slices"] for w in sl["warnings"]]
    assert sum("reduced to a plain seam" in w for w in warns) <= 5
    assert not any("made smaller than asked" in w for w in warns)
    assert plan["counts"]["errors"] == 0


def test_folded_coverage_is_the_same_in_any_sheet():
    """Bug 045: a surface point counted as covered within one sheet thickness of a panel, so the same 19 panels of the
    cow read 83 % in 1 mm card and 99 % in 3 mm. A panel is the middle of its sheet, half a sheet in from the
    surface, and a flat triangle lies off a curve by a share of its edge: that is the reach, whatever the card."""
    job = {"rotate": [90, 0, 0], "joint": "laced", "facet": 15, "strategy": "area", "material": "cardboard", "material_kind": "cardboard"}
    thin, thick = (build(COW, "folded", {**job, "thickness": t})["coverage"] for t in (1, 3))
    assert abs(thin - thick) < 0.02 and thin > 0.95

def test_folded_merges_only_the_faces_too_small_for_the_sheet():
    """Asked for: a fix for faces too small to cut back that does not coarsen the whole model. `min_face` closes up the
    faces under that height and leaves the rest: on the cow, no face is left under it, most of the model's faces
    stay, and the press warning offers it. Bug 045: a sharp face over that height passed and ended a panel in a thin
    tip (the lion head's last four warnings); a face with a corner under 28° is closed up too, up to twice the height.
    The decimated cow is full of such slivers, so about half its faces go (only the small ones went, 60 % stayed)."""
    from lamina3d.core.mesh import SHARP, SHARP_HEIGHT, merge_small, simplify
    from lamina3d.core.modes.folded import target_faces
    mesh = trimesh.load(COW, force="mesh")
    coarse = simplify(mesh, target_faces(mesh, 15))
    height = lambda m: 2 * m.area_faces / np.linalg.norm(m.triangles - np.roll(m.triangles, -1, axis=1), axis=2).max(1)   # noqa: E731
    sharp = lambda m: (m.face_angles.min(1) < SHARP) & (height(m) < SHARP_HEIGHT * 4)   # noqa: E731
    assert (height(coarse) < 4).any() and (sharp(coarse) & (height(coarse) >= 4)).any()   # sharp faces the height lets through
    merged = merge_small(coarse, 4)
    assert not (height(merged) < 4).any() and not sharp(merged).any() and len(merged.faces) > 0.45 * len(coarse.faces)
    job = {"rotate": [90, 0, 0], "joint": "laced", "facet": 15, "strategy": "area", "thickness": 1, "material": "steel", "material_kind": "steel"}
    plan = build(COW, "folded", job)
    offers = [o for sl in plan["slices"] for f in sl["fixes"] if "press up to" in f["error"] for o in f["options"]]
    assert any(o["set"].get("min_face") == 4 for o in offers)
    fixed = build(COW, "folded", {**job, "min_face": 4})
    pressed = lambda q: sum(1 for sl in q["slices"] for w in sl["warnings"] if "press up to" in w)   # noqa: E731
    assert fixed["counts"]["errors"] == 0 and pressed(fixed) < pressed(plan)


def test_folded_says_when_stiff_panels_still_press_into_each_other():
    """A seam edge that is not cut back (a tab joint keeps its edge, or `edge fit` outer) presses t × tan(bend / 2) into
    the next panel. Steel gives nothing, so the panel says so; cardboard crushes that much; cut back, nothing is left."""
    job = {"thickness": 3, "facet": 0, "separate": True, "autofix": "off", "sheet": [1200, 800]}
    pressed = lambda **kw: [w for sl in build(EXAMPLES / "cube.stl", "folded", {**job, **kw})["slices"] for w in sl["warnings"] if "press up to" in w]   # noqa: E731
    steel = pressed(material="steel", joint="laced", edge_fit="outer")
    assert len(steel) == 12 and "press up to 3.0 mm" in steel[0]
    assert not pressed(material="steel", joint="laced")                          # edge fit inner, the default
    assert not pressed(material="cardboard", joint="laced", edge_fit="outer")


def test_folded_lamp_has_a_window_in_its_faces_and_unfolds_flat():
    """The bundled lamp shade: `window` opens its faces and leaves a frame the grooves fit in (no warning), and the
    hinges the 3D view folds it by lay every face of a panel in the plane of the panel's first face at fold 0."""
    pr = json.loads((EXAMPLES / "presets.json").read_text(encoding="utf-8"))["fold_lamp"]
    plan = build(EXAMPLES / "fold_lamp.stl", "folded", {**pr["params"], "material_kind": "PETG", "autofix": "off"})
    assert plan["counts"]["errors"] == 0 and plan["counts"]["warnings"] == 0
    pc = max((sl["pieces"][0] for sl in plan["slices"]), key=lambda pc: len(pc["facets"]))
    assert sum(len(poly) - 1 for poly in pc["kerfed"]) == len(pc["facets"]) > 20    # windows: a hole in the net for every face
    assert {g["top"] for g in pc["grooves"]} == {True, False}                      # valley folds are grooved from the other face

    def turn(h, s):                                                        # as the page's applyFold builds it
        p, d, u = np.array(h[1:4]), np.array(h[4:7]), (1 - s) * h[7]
        K = np.array([[0, -d[2], d[1]], [d[2], 0, -d[0]], [-d[1], d[0], 0]])
        R = np.eye(3) + np.sin(u) * K + (1 - np.cos(u)) * K @ K
        M = np.eye(4); M[:3, :3] = R; M[:3, 3] = p - R @ p
        return M
    D, normals = [], []
    for fc in pc["facets"]:
        h = fc.get("hinge")
        D.append(D[h[0]] @ turn(h, 0) if h else np.eye(4))
        normals.append(D[-1][:3, :3] @ np.array(fc["M"])[:3, 2])
    assert sum(1 for fc in pc["facets"] if fc.get("hinge")) == len(pc["facets"]) - 1
    assert np.allclose(normals, normals[0], atol=1e-3)                       # flat: every face looks the same way


# the horse example as it opens: its body curve, a branch down each leg from where it leaves the body to the hoof, and
# the head's branch (the last)
HORSE = {"size": [0, 300, 0], "thicken": 1, "round": 2, "thickness": 3, "slot_offset": 0.1, "plane": "yz", "count": 20, "spines": 1}
HORSE_EXAMPLE = json.loads((EXAMPLES / "presets.json").read_text(encoding="utf-8"))["horse"]["params"]
HORSE_CURVE, BRANCHES, HEAD = HORSE_EXAMPLE["curve"], HORSE_EXAMPLE["branches"][:-1], HORSE_EXAMPLE["branches"][-1]
# each leg's centreline, measured on the model: a leg bends, its branch is one straight line from body to hoof
LEGS = [[[-2.0, 46.6, -33], [-2.3, 47.8, -61], [-3.7, 49.2, -81], [-3.6, 54.9, -101], [-5.2, 64.5, -128]],
        [[40.5, 36.8, -33], [44.5, 30.7, -61], [47.1, 23.6, -81], [48.6, 19.9, -101], [49.0, 25.8, -125]],
        [[-2.8, -100.1, -11], [-2.8, -120.4, -41], [-3.8, -133.5, -69], [-4.1, -139.7, -97], [-5.0, -134.2, -125]],
        [[52.0, -83.1, -15], [50.7, -95.5, -45], [52.1, -104.1, -69], [52.9, -110.4, -97], [54.9, -101.0, -125]]]


def test_curve_branches_hold_every_leg_of_the_horse():
    """A branch per leg: its ribs square to the leg and a spine of its own down the middle of it, reaching back into
    the body and slotted into the body ribs. Measured on the cut parts: every 2 mm along each leg's centreline lies
    in a branch spine (within 6 mm of its plane, within 2 mm of its outline), each leg keeps its ribs, nothing is in
    error and the model is still covered."""
    from shapely.geometry import Point, Polygon
    from shapely.ops import unary_union
    plan = build(EXAMPLES / "horse.stl", "curve", {**HORSE, "curve": HORSE_CURVE, "branches": BRANCHES + [HEAD], "autofix": "add"})
    assert plan["counts"]["errors"] == 0, [(s["label"], s["errors"]) for s in plan["slices"] if s["errors"]] + plan["errors"]
    assert plan["coverage"] >= 0.9
    spines = [(np.array(s["M"]), unary_union([Polygon(r[0], r[1:]) for pc in s["pieces"] for r in pc["kerfed"]]))
              for s in plan["slices"] if s["label"][0] == "K" and s["label"][1:2].isdigit()]
    for i, leg in enumerate(LEGS, 1):
        C = np.array(leg)
        X = np.concatenate([np.linspace(a, b, max(2, int(np.linalg.norm(b - a) // 2)), endpoint=False) for a, b in zip(C, C[1:])])
        held = np.zeros(len(X), bool)
        for M, g in spines:
            L = (np.c_[X, np.ones(len(X))] @ np.linalg.inv(M).T)[:, :3]
            held |= (np.abs(L[:, 2]) < 6) & np.array([g.distance(Point(x)) < 2 for x in L[:, :2]])
        assert held.mean() >= 0.95, f"leg {i}: {held.mean():.0%} of it in a branch spine"
        assert len([s for s in plan["slices"] if s["label"].startswith(f"R{i}-")]) >= 5
    assert len(plan["axes3d"]) == 5 and {b["label"] for b in plan["bounds3d"]} >= {"J-1", "J-2", "J-3", "J-4", "J-5"}


def test_curve_head_turned_aside_is_a_branch_of_its_own(tmp_path):
    """The horse example turns its head to one side, where the flat body spine does not reach. In 0.3.3 one body rib
    took the whole head as a slab, edge-on from the side the head faces (a fifth of its outline). As a branch it has
    ribs square to it and a spine down its middle, slotted into two neck ribs so it does not hang on one joint, and
    from that side its parts fill the head's outline."""
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    from lamina3d.core.solid import piece_mesh
    pr = json.loads((EXAMPLES / "presets.json").read_text(encoding="utf-8"))["horse"]
    plan = build(EXAMPLES / "horse.stl", "curve", {**pr["params"], "slot_offset": 0.1}, mesh_out=tmp_path / "model.stl")
    assert plan["counts"]["errors"] == 0
    by = {s["label"]: s for s in plan["slices"]}
    head = len(pr["params"]["branches"])                                    # the head is the last branch
    assert len([lab for lab in by if lab.startswith(f"R{head}-")]) >= 5
    assert len([x for x in by[f"K{head}"]["engages"] if x.startswith("R-")]) >= 2

    def outline(meshes):                     # the head, past y = 112, seen from -x: its outline on the y-z plane
        cut = [m.slice_plane([0, 112, 0], [0, 1, 0]) for m in meshes if m.vertices[:, 1].max() > 112]
        return unary_union([g for m in cut for t in m.vertices[m.faces][:, :, 1:] if (g := Polygon(t)).area > 1e-6])
    model = outline([trimesh.load(tmp_path / "model.stl")])
    parts = outline([piece_mesh(pc, s["thickness"]) for s in plan["slices"] for pc in s["pieces"]])
    assert model.intersection(parts).area / model.union(parts).area > 0.8


def test_curve_branch_past_the_ribs_is_an_error():
    """The landing page's shorter curve stops before the hind legs: the third branch's spine meets no body rib, so
    nothing holds the leg on — said, not cut as a loose leg. The fourth starts further forward and its tongue
    still reaches R-1."""
    plan = build(EXAMPLES / "horse.stl", "curve", {**HORSE, "curve": [[-85, 22], [-30, 32], [25, 30], [55, 55], [90, 74]],
                                                    "branches": BRANCHES, "autofix": "off"})
    assert [e[:8] for e in plan["errors"]] == ["branch 3"], plan["errors"]


def test_curve_branch_follows_its_joint_and_either_end_can_come_first():
    """J-1 moved 15 mm down the leg takes branch 1's start with it — its ribs and spine stay one assembly, not a
    tongue on its own with every rib floating — and a branch typed hoof first is the same branch, not a joint at the
    hoof that hands the whole body to the leg."""
    plan = build(EXAMPLES / "horse.stl", "curve", {**HORSE, "curve": HORSE_CURVE, "autofix": "off", "offset": {"J-1": 15},
                                                    "branches": [BRANCHES[0][::-1]] + BRANCHES[1:] + [HEAD]})
    assert plan["counts"]["errors"] == 0, [(s["label"], s["errors"]) for s in plan["slices"] if s["errors"]] + plan["errors"]
    assert plan["coverage"] >= 0.9
    assert len([s for s in plan["slices"] if s["label"].startswith("R1-")]) >= 5


def test_curve_branch_takes_its_limb_and_no_more(tmp_path):
    """A box body along y with an arm straight out of its side and a leg down and out at a slant, a branch each.
    The body keeps everything the branches' parts do not take: a rib far from both limbs is as big as with no
    branches (past J alone, the arm took a 4 mm slab off every rib). The arm's spine lies flat, so the body ribs
    cross it and hold it — square to the curve plane, it was parallel to them and held by nothing — and the leg's
    slanted spine stops short of the body spine instead of crossing it unslotted."""
    import trimesh
    T = trimesh.util.concatenate([trimesh.creation.box([40, 200, 40]), trimesh.creation.box([80, 30, 30]).apply_translation([60, 0, 0]),
                                  trimesh.creation.cylinder(12, segment=[[5, 60, -5], [60, 60, -75]])])
    sh = -T.bounds.mean(0); T.apply_translation(sh); T.export(tmp_path / "t.stl")
    base = {"plane": "yz", "count": 12, "spines": 1, "thickness": 3, "curve": [[-95, sh[2]], [95, sh[2]]], "autofix": "off", "shrinkwrap": 2}
    area = lambda p: {s["label"]: sum(pc["area"] for pc in s["pieces"]) for s in p["slices"]}
    bare = build(tmp_path / "t.stl", "curve", base)
    # R2-1, the leg's rib at the joint, grazes the body's corner: on its plane it would meet K2 twice, which 2 mm either way clears
    plan = build(tmp_path / "t.stl", "curve", {**base, "offset": {"R2-1": 2}, "branches": [[(np.add(q, sh)).tolist() for q in seg]
                                                                    for seg in ([[15, 0, 0], [100, 0, 0]], [[14, 60, -15], [58, 60, -72]])]})
    assert plan["counts"]["errors"] == 0 and not plan["errors"], [(s["label"], s["errors"]) for s in plan["slices"] if s["errors"]] + plan["errors"]
    assert plan["coverage"] >= 0.9
    for lab in ("R-1", "R-2", "R-3"):
        assert abs(area(plan)[lab] - area(bare)[lab]) < 1, (lab, area(plan)[lab], area(bare)[lab])
    by = {s["label"]: s for s in plan["slices"]}
    assert abs(np.array(by["K1"]["M"])[:3, 2] @ [0, 0, 1]) > 0.99                          # the arm's spine lies flat
    assert sum(x.startswith("R-") for x in by["K1"]["engages"]) >= 2 and sum(x.startswith("R-") for x in by["K2"]["engages"]) >= 2
    K = np.array(by["K-1"]["M"]); side = (world_pts(by["K2"]) - K[:3, 3]) @ K[:3, 2]      # K2's outline against K-1's plane
    assert (side > 3).all() or (side < -3).all(), (side.min(), side.max())


def slim_neck(tmp_path):
    """A deep block (120 mm), a slim bar (30 mm) out of it along y, and the bar turning 60° up at its far end: a neck
    that bends a long way from the chest. Model-centred, and the curve through its middle."""
    import trimesh
    riser = trimesh.creation.box([40, 30, 110])
    riser.apply_transform(trimesh.transformations.rotation_matrix(np.radians(-30), [1, 0, 0])).apply_translation([0, 97.5, 47.6])
    T = trimesh.util.concatenate([trimesh.creation.box([40, 100, 120]).apply_translation([0, -100, 0]), trimesh.creation.box([40, 140, 30]), riser])
    sh = -T.bounds.mean(0); T.apply_translation(sh); T.export(tmp_path / "neck.stl")
    return tmp_path / "neck.stl", [[y + sh[1], z + sh[2]] for y, z in [[-140, 0], [-60, 0], [40, 0], [70, 5], [97, 48], [122, 92]]]


def test_curve_ribs_turn_with_a_slim_neck_however_deep_the_chest(tmp_path):
    """Two neighbouring ribs meet on the inside of a bend, so how far they may turn depends on how far the material
    reaches there. One reach for the whole model let the 120 mm block hold back the ribs of the 30 mm bar bending
    far from it: on the riser they stood at 4° to 47°, never square to its 60°. Measured where the ribs meet, the
    riser's ribs stand square to it, and still nothing collides."""
    model, curve = slim_neck(tmp_path)
    plan = build(model, "curve", {"plane": "yz", "count": 22, "spines": 1, "thickness": 3, "curve": curve, "autofix": "off", "shrinkwrap": 2})
    assert plan["counts"]["errors"] == 0, [(s["label"], s["errors"]) for s in plan["slices"] if s["errors"]] + plan["errors"]
    normals = [np.array(s["M"])[:3, 2] for s in plan["slices"] if s["label"].startswith("R-")]
    riser = [np.degrees(np.arctan2(n[2], n[1])) for n in normals[-5:]]     # the rib normal's angle in the y-z plane
    assert np.allclose(riser, 60, atol=3), riser


def test_curve_rib_keeps_its_spine_where_the_curve_runs_past_it():
    """The horse as 0.3.3 shipped it (bug 049): its curve runs on into the head, turned aside where the flat body
    spine does not reach, and the head has no branch. Square to the curve, the last rib met no spine and floated
    (3 errors; with auto-fix, 2 blocked slots among the slices it added). The one reach for the whole model had held
    it back by chance. It turns no further than keeps it on the spine. And the hind leg's tongue, ending a fixed pitch
    and a half from its joint, kept a 1.5 mm bridge past R-3's slot once R-3 leaned more: it ends on a rib's face."""
    curve_033 = [[-119, 11], [-89, 18], [-59, 23], [-14, 10], [16, 13], [50, 22], [76, 47], [91, 76], [106, 89], [136, 83]]
    plan = build(EXAMPLES / "horse.stl", "curve", {**HORSE, "curve": curve_033, "branches": BRANCHES, "autofix": "off"})
    assert plan["counts"]["errors"] == 0, [(s["label"], s["errors"]) for s in plan["slices"] if s["errors"]] + plan["errors"]
    assert "K-1" in [s for s in plan["slices"] if s["label"].startswith("R-")][-1]["engages"]
    assert not [(s["label"], w) for s in plan["slices"] for w in s["warnings"] if "bridge" in w]


def test_a_turned_interlocked_grid_reaches_the_corners():
    """`rotate_grid` 45 on the cube: along each family's normal the cube is its diagonal long, 1.41 times the box, so
    the outer slices sit out past where the box's length would have put them, and the corners get a slice."""
    plan = build(EXAMPLES / "cube.stl", "interlocked", {"nx": 3, "ny": 3, "rotate_grid": 45, "autofix": "off"})
    mid = np.array(plan["mid"])
    for fam in ("X", "Y"):
        Ms = [np.array(s["M"]) for s in plan["slices"] if s["group"] == fam]
        reach = max(abs(float((M[:3, 3] - mid) @ M[:3, 2])) for M in Ms)
        assert reach > 70, (fam, reach)                                      # 180 / 2 · 1.41 · (2 / 3) ≈ 85; over the box: 60


def test_a_slice_auto_fix_adds_does_not_renumber_the_ones_after_it():
    """An extra first-family slice placed before X-2 is numbered after the family (X-5 on a family of 4): X-2, X-3
    and X-4 keep their labels and their positions, so an offset, tilt or skip keyed by label stays on its slice."""
    base = {"nx": 4, "ny": 2, "autofix": "off"}
    plain = build(EXAMPLES / "cube.stl", "interlocked", base)
    at = lambda plan, lab: np.array(next(s for s in plan["slices"] if s["label"] == lab)["M"])[:3, 3]
    x2 = float((at(plain, "X-2") - np.array(plain["mid"])) @ np.array([1, 0, 0]))
    added = build(EXAMPLES / "cube.stl", "interlocked", {**base, "extra_x": [x2 - 20]})
    assert sorted(s["label"] for s in added["slices"] if s["group"] == "X") == ["X-1", "X-2", "X-3", "X-4", "X-5"]
    for lab in ("X-2", "X-3", "X-4"):
        assert np.allclose(at(plain, lab), at(added, lab)), lab
    assert abs(float((at(added, "X-5") - np.array(added["mid"])) @ np.array([1, 0, 0])) - (x2 - 20)) < 1e-6


@pytest.mark.parametrize("model", ["cow", "tube"])
def test_autofix_adds_interlocked_slices_a_full_wall_from_the_others(model):
    """Found by the validation sweep: auto-fix added interlocked slices 1.6 mm from a slice of their own family (two
    3 mm sheets in one place), then, once it learned to keep apart, still 4.5 mm away: 1.3 mm of material between
    their slots in every crossing slice. Each added slice now keeps the thickness, the slot offset and the minimum wall
    from every other slice of its family."""
    job = {"thickness": 3, "slot_offset": 0.2, "min_feature": 2.0, "kerf": 0.15}
    plan = build(COW if model == "cow" else EXAMPLES / f"{model}.stl", "interlocked", job)
    need = job["thickness"] + job["slot_offset"] + job["min_feature"]
    mid, added = np.array(plan["mid"]), 0
    for fam, key in (("X", "extra_x"), ("Y", "extra_y")):
        Ms = [np.array(s["M"]) for s in plan["slices"] if s["group"] == fam]
        d = sorted(float((M[:3, 3] - mid) @ Ms[0][:3, 2]) for M in Ms)
        for x in plan["params_used"].get(key, []):
            added += 1
            gaps = [abs(q - x) for q in d if abs(q - x) > 1e-3]
            assert min(gaps) >= need - 0.05, f"{fam} slice added at {x} mm, {min(gaps):.1f} mm from another"
    assert added, "this model needs auto-fix's slices; the test means nothing without them"


def test_connectors_are_named_after_their_lower_slice_and_marked_beside_their_holes():
    """A dowel is Z-3a: the lower of the two slices it joins and a letter, marked 3a beside its hole on both slices,
    so every hole on a slice says which rod it takes — a number below the slice's own, the rod from below; its own
    number, the rod going up. A straight rod through several slices keeps the name of the slice it starts from; with
    tab connectors the peg is the connector and carries the name as its part label. The assembly key lists every
    rod with its two ends."""
    from lamina3d.core.export import key_text
    plan = build(EXAMPLES / "egg.stl", "stacked", {"distribution": "count", "count": 5, "placement": "random", "n_points": 2, "autofix": "off",
                                                   "hide_marks": False})   # every mark: where hiding leaves them is the next test's

    assert [r[5] for r in plan["rods"]] == ["Z-1a", "Z-1b", "Z-2a", "Z-2b", "Z-3a", "Z-3b", "Z-4a", "Z-4b"]
    by = {sl["label"]: sl for sl in plan["slices"]}
    marks = lambda sl: [m[2] for pc in sl["pieces"] for m in pc["marks"]]
    for _, _, _, _, _, name, lo, hi in plan["rods"]:
        assert all(name.split("-", 1)[1] in marks(by[s]) for s in (lo, hi)), name
    for sl in plan["slices"]:                                                      # every hole marked, once
        holes = sum(len(region) - 1 for pc in sl["pieces"] for region in pc["placed"])
        assert holes == len(marks(sl)) == len(set(marks(sl))), (sl["label"], marks(sl))
    assert marks(by["Z-3"]) == ["2a", "2b", "3a", "3b"]
    key = key_text(plan)
    assert "Z-3a      Z-3       Z-4" in key and "Dowels" in key

    plan = build(EXAMPLES / "cube.stl", "stacked", {"distribution": "count", "count": 4, "autofix": "off"})   # aligned: two rods, the whole stack
    assert {r[5] for r in plan["rods"]} == {"Z-1a", "Z-1b"}
    *lower, top = plan["slices"]
    assert all(marks(sl) == ["1a", "1b"] for sl in lower) and marks(top) == []   # the top layer is clean (hide_marks)
    assert "Z-1a      Z-1       Z-4" in key_text(plan)

    plan = build(EXAMPLES / "egg.stl", "stacked", {"distribution": "count", "count": 4, "connect": "tab", "space": 4, "dowel_d": 6, "autofix": "off"})
    pegs = [sl["label"] for sl in plan["slices"] if sl["group"] == "P"]
    assert pegs[:2] == ["Z-1a", "Z-1b"] and all(sl["label"].startswith("Z-") for sl in plan["slices"])
    assert marks(next(sl for sl in plan["slices"] if sl["label"] == "Z-1")) == ["1a", "1b"]


def test_hole_marks_tick_marks_only_the_holes_whose_dowel_goes_up():
    """`hole_marks` tick: on a part that carries its label, one stroke beside each hole whose dowel goes into the next
    layer and nothing beside the holes the dowels from below fill. A part whose label goes beside it keeps its numbers.
    The holes and dowels are the same either way, and numbers stay the default."""
    from lamina3d.core.export import key_text
    params = {"distribution": "count", "count": 5, "placement": "random", "n_points": 2, "autofix": "off", "hide_marks": False}
    plain = build(EXAMPLES / "egg.stl", "stacked", params)
    num, tick = (build(EXAMPLES / "egg.stl", "stacked", {**params, "hole_marks": m}) for m in ("number", "tick"))
    marks = lambda pc: [m[2] for m in pc["marks"]]   # noqa: E731
    pieces = lambda plan: [pc for sl in plan["slices"] for pc in sl["pieces"]]   # noqa: E731
    assert plain["params"]["hole_marks"] == "number" and pieces(plain) == pieces(num)
    assert tick["rods"] == num["rods"]
    labelled = 0
    for sl in tick["slices"]:
        up = sum(r[6] == sl["label"] for r in tick["rods"])
        for pc, was in zip(sl["pieces"], next(s for s in num["slices"] if s["label"] == sl["label"])["pieces"]):
            if pc["label_pos"] and not pc["leader"]:
                labelled += 1
                assert marks(pc) == ["-"] * up, (pc["label"], marks(pc))
            else:
                assert marks(pc) == marks(was), pc["label"]
    assert labelled >= 4
    assert "Hole marks are ticks here" in key_text(tick) and "Hole marks are ticks" not in key_text(num)


def test_hole_marks_tick_keeps_the_numbers_on_every_part_whose_label_goes_beside_it():
    """With every label beside its part on the sheet, a tick would leave the parts with nothing that names their layer
    once out of the sheet: every part keeps its numbers, where numbers put them."""
    params = {"distribution": "count", "count": 5, "placement": "random", "n_points": 2, "autofix": "off", "label_place": "beside"}
    num, tick = (build(EXAMPLES / "egg.stl", "stacked", {**params, "hole_marks": m}) for m in ("number", "tick"))
    got = lambda plan: [(pc["label"], pc["marks"], pc["kerfed_marks"]) for sl in plan["slices"] for pc in sl["pieces"]]   # noqa: E731
    assert any(m for _, m, _ in got(num)) and got(tick) == got(num)


def test_a_job_of_many_hole_numbers_suggests_ticks_and_its_button_sets_them():
    """Past MANY_NUMBERS dowel numbers a note says how many there are and about how much of the engraving ticks would
    save on this job, with a one-click fix that sets them. Under it there is no note. The fix is a note's, not a
    warning: the job is fine as it is."""
    import re
    from lamina3d.core.modes.stacked import MANY_NUMBERS
    many = {"distribution": "count", "count": 30, "placement": "random", "n_points": 6, "autofix": "off"}
    plan = build(EXAMPLES / "cube.stl", "stacked", many)
    numbers = sum(len(pc["marks"]) for sl in plan["slices"] for pc in sl["pieces"])
    note = [n for n in plan["notes"] if "hole numbers to engrave" in n]
    assert numbers > MANY_NUMBERS and len(note) == 1 and note[0].startswith(f"{numbers} hole numbers to engrave"), note
    pct = int(re.search(r"by about (\d+)%", note[0]).group(1))
    assert 20 < pct < 90 and plan["counts"]["warnings"] == 0
    assert [f["options"] for f in plan["fixes"] if f["error"] == note[0]] == [[{"title": "hole marks: tick", "set": {"hole_marks": "tick"}}]]
    fixed = build(EXAMPLES / "cube.stl", "stacked", {**many, "hole_marks": "tick"})   # what the button sets
    assert not [n for n in fixed["notes"] if "hole numbers" in n]
    assert "-" in {m[2] for sl in fixed["slices"] for pc in sl["pieces"] for m in pc["marks"]}
    few = build(EXAMPLES / "cube.stl", "stacked", {**many, "count": 12, "n_points": 8})
    assert sum(len(pc["marks"]) for sl in few["slices"] for pc in sl["pieces"]) <= MANY_NUMBERS
    assert not [n for n in few["notes"] if "hole numbers" in n]


def test_a_pair_with_more_connectors_than_letters_doubles_them_up():
    """A torus sliced across its ring: two islands per layer, 20 connectors each, 40 between one pair of slices. The
    letters skip i and o, 24 of them; the 25th was looked up as if there were 26 and the slice crashed (031). After
    z the letters double: Z-1aa, Z-1bb …, every name on the pair its own, none with an i or an o."""
    plan = build(EXAMPLES / "torus.stl", "stacked", {"size": [200, 200, 200], "axis": "x", "distribution": "count", "count": 3,
                                                     "placement": "random", "n_points": 20, "dowel_d": 3, "autofix": "off"})
    lo = plan["rods"][0][6]                                                        # X-1: sliced along x
    letters = [r[5][len(lo):] for r in plan["rods"] if r[6] == lo]
    assert len(letters) > 24 and len(set(letters)) == len(letters), letters
    assert "z" in letters and "aa" in letters and not any(c in s for s in letters for c in "io"), letters


def test_folded_seam_numbers_sit_on_material_clear_of_cuts_and_folds_and_tabs_fold_at_their_base():
    """A seam number is only engraved where the whole of it lies on the panel (or its tab), clear of the cut edges,
    the fold lines and the other numbers; a hinge is scored across each tab's base alone, never along the seam under
    a cut. A seam with no room for its number says so in the panel's warnings instead of engraving it over a fold."""
    from shapely.geometry import LineString, MultiPolygon, Polygon
    from lamina3d.core.labels import mark_box
    plan = build(EXAMPLES / "cube.stl", "folded", {"size": [90, 0, 0], "joint": "ticked", "facet": 0, "inset": 6, "spacing": 30,
                                                   "thickness": 1, "autofix": "off"})
    font = plan["params"]["font"]
    seen, numbers = 0, set()
    for sl in plan["slices"]:
        for pc in sl["pieces"]:
            geom = MultiPolygon([Polygon(r[0], r[1:]) for r in pc["placed"]])
            lines = [(s, LineString(pts)) for s, pts in pc["lines"]]
            boxes = [mark_box(x, y, t, font, rot) for x, y, t, rot in pc["marks"]]
            for b in boxes:
                assert geom.buffer(-0.25).covers(b)                                   # on the material, off the edge
                assert all(not b.intersects(ln) for _, ln in lines)                   # across no fold line
            assert all(not a.intersects(b) for i, a in enumerate(boxes) for b in boxes[i + 1:])
            for _, ln in lines:
                assert geom.buffer(0.05).covers(ln) and ln.intersection(geom.boundary).length < 0.5   # inside, not along a cut
            seen += len(boxes); numbers |= {t for _, _, t, _ in pc["marks"]}
    left_off = sum(int(w.split()[0]) for sl in plan["slices"] for w in sl["warnings"] if "seam number(s) left off" in w)
    assert len(numbers) >= 7 and seen + left_off == 2 * len(numbers)                     # every seam numbered on both sides, or counted


@pytest.mark.parametrize("joint", ["laced", "tab"])
def test_the_warning_names_the_seams_with_no_number_on_either_side(joint):
    """"The other side of each seam still carries it" was said without a look at the other side: the laced egg has
    seams with no number at all (bugs/102). What the panels say is checked against the numbers really engraved."""
    plan = build(EXAMPLES / "egg.stl", "folded", {"material": "card", "joint": joint, "autofix": "off"})
    engraved = {m[2].rstrip(".") for sl in plan["slices"] for pc in sl["pieces"] for m in pc["marks"]}
    bare = {str(j) for j in range(1, int(plan["notes"][0].split()[-2]) + 1)} - engraved
    said = [w for sl in plan["slices"] for w in sl["warnings"] if "seam number(s) left off" in w]
    none = [re.search(r"(\d+) of them have no number on either side \(seams ([\d, ]+)", w) for w in said]
    assert bare and all((m is None) == ("the other side of each seam still carries it" in w) for m, w in zip(none, said))
    counts = [int(m[1]) for m in none if m]
    assert max(counts) <= len(bare) <= sum(counts)                           # one between two panels is told on both
    assert all(set(re.findall(r"\d+", m[2])) <= bare for m in none if m)


@pytest.mark.timeout(120)
def test_a_dense_net_numbers_its_seams_in_seconds_not_minutes():
    """A rounded-off model folds into a net whose panels each carry hundreds of seam numbers to keep apart: the cube
    thickened by 50 took 155–175 s before 0.3.0 shipped (15 s in 0.2.5), testing each spot against every number,
    cut and fold one by one (bugs/028); about 38 s since. The numbers are all still placed: 779 for its 467 seams
    (1340 while the 346 edges inside its flat faces still counted as seams, bugs/039)."""
    plan = build(EXAMPLES / "cube.stl", "folded", {"thickness": 6, "thicken": 50})
    marks = [m for sl in plan["slices"] for pc in sl["pieces"] for m in pc["marks"]]
    assert len(marks) > 700 and all(m[2].rstrip(".").isdigit() for m in marks)


def test_orientation_arrows_are_two_lines_inside_every_part_clear_of_its_marks():
    """`orient_mark` engraves two arrows at the middle of each part, the same two directions on every part, inside the
    material and touching no dowel number — but on the stack's top layer, which nothing covers; off, a part carries none."""
    from shapely.geometry import LineString, MultiPolygon, Polygon
    from lamina3d.core.labels import mark_box
    params = {"distribution": "count", "count": 3, "autofix": "off", "connect": "dowel"}
    on = build(EXAMPLES / "cube.stl", "stacked", {**params, "orient_mark": True})
    off = build(EXAMPLES / "cube.stl", "stacked", params)
    assert not [s for sl in off["slices"] for pc in sl["pieces"] for s, _ in pc["lines"] if s == "orient"]
    font = on["params"]["font"]
    for sl in on["slices"]:
        for pc in sl["pieces"]:
            geom = MultiPolygon([Polygon(r[0], r[1:]) for r in pc["placed"]])
            arrows = [LineString(pts) for s, pts in pc["lines"] if s == "orient"]
            assert len(arrows) == (0 if sl is on["slices"][-1] else 4), sl["label"]   # two arrows: a shaft and a head each
            for a in arrows:
                assert geom.buffer(-0.3).covers(a)
                assert all(not a.intersects(mark_box(x, y, t, font, rot)) for x, y, t, rot in pc["marks"])


def test_a_dowel_number_on_a_ring_slice_lies_on_its_wall():
    """Bug 051: ring slices place their dowels while each slice is still a wide ring, then cut it back to its wall. A
    dowel number placed in the wide ring hung over the hollow, up to 81 % of it off the part at a 4 mm wall, with
    `hide_marks` off and on every fit coupon of a ring stack. Every number lies whole on its part."""
    from shapely.geometry import MultiPolygon, Polygon
    from lamina3d.core.labels import mark_box
    plan = build(EXAMPLES / "egg.stl", "stacked", {"ring_slices": True, "ring_wall": 4, "hide_marks": False, "autofix": "off"})
    font = plan["params"]["font"]
    numbers = [(pc["label"], MultiPolygon([Polygon(r[0], r[1:]) for r in pc["kerfed"]]).buffer(0.01), mark_box(x, y, t, font, r))
               for sl in plan["slices"] for pc in sl["pieces"] for x, y, t, r in pc["kerfed_marks"]]
    assert len(numbers) > 20
    assert all(part.covers(box) for _, part, box in numbers), [lab for lab, part, box in numbers if not part.covers(box)][:6]


def test_a_stack_hides_every_engraving_under_the_layer_above():
    """`hide_marks`, on by default: everything engraved on a stacked layer — its label, its orientation arrows, its dowel
    numbers — lies under the outline of the layer glued on top of it, so the glued pyramid shows none of it, and the
    top layer is clean: its label beside it on the sheet, no groove in its print. Off, the top layer is engraved."""
    from shapely import affinity
    from shapely.geometry import LineString, Polygon
    from shapely.ops import unary_union
    from lamina3d.core.export import label_on_part
    from lamina3d.core.labels import label_box, label_rect, mark_box
    from lamina3d.core.solid import has_boolean, proto_part
    params = {"distribution": "count", "count": 6, "autofix": "off", "orient_mark": True}
    plan = build(EXAMPLES / "pyramid.stl", "stacked", params)
    layers = [sl for sl in plan["slices"] if sl["group"] == "S"]
    font, tag = plan["params"]["font"], plan["label_tag"]
    world = lambda sl, g: affinity.affine_transform(g, [*np.array(sl["M"])[:2, :2].ravel(), *np.array(sl["M"])[:2, 3]])  # noqa: E731
    on_parts = 0
    for a, b in zip(layers, [*layers[1:], None]):
        above = None if b is None else unary_union([world(b, Polygon(poly[0])) for pc in b["pieces"] for poly in pc["kerfed"]])  # rods fill its holes
        for pc in a["pieces"]:
            text = pc["label"] if pc["label_short"] or not tag else f"{tag} {pc['label']}"
            label = label_on_part(pc)
            engraved = [LineString(pts) for s, pts in pc["kerfed_lines"] if s == "orient"] \
                + [mark_box(x, y, t, font, r) for x, y, t, r in pc["kerfed_marks"]] \
                + ([label_rect(*label, *label_box(text, pc["label_size"]))] if label else [])
            if above is None:
                assert not engraved and pc["leader"], pc["label"]         # the top layer: nothing on it, its name beside it
            else:
                assert all(above.covers(world(a, g)) for g in engraved), pc["label"]
                on_parts += label is not None
    assert on_parts >= 3                                                  # the lower layers still carry their names

    top, low = layers[-1]["pieces"][0], layers[0]["pieces"][0]
    for pc, sl, grooved in ((top, layers[-1], False), (low, layers[0], True)):
        mesh, labeled, _, _ = proto_part(pc, sl["thickness"], 1.0, "groove", 5.0, 1.2)
        solid = sum(Polygon(r[0], r[1:]).area for r in pc["kerfed"]) * sl["thickness"]
        assert labeled == grooved, pc["label"]                             # the clean top layer has no label on it: its number goes on a tag (bug 061)
        if has_boolean():
            assert (mesh.volume < solid - 1) == grooved, pc["label"]

    off = build(EXAMPLES / "cube.stl", "stacked", {**params, "count": 3, "hide_marks": False})   # a top big enough to hold them
    top = off["slices"][-1]["pieces"][0]
    assert [s for s, _ in top["kerfed_lines"] if s == "orient"] and top["kerfed_marks"] and top["leader"] is None


def test_stacked_shift_moves_every_slice_plane_and_keeps_the_model_covered():
    """`shift` moves every slice plane along the axis by the same amount, so one slice can be put on a feature of
    the model. Laid by distance, the stack is laid again from the shifted start and still covers the model; by count,
    the slices keep their spacing and one shifted past the end is left out, with a note."""
    base = {"autofix": "off", "connect": "none", "thickness": 10}
    even = build(EXAMPLES / "cube.stl", "stacked", base)
    moved = build(EXAMPLES / "cube.stl", "stacked", {**base, "shift": 4})
    z = lambda plan: sorted(round(sl["M"][2][3], 3) for sl in plan["slices"])      # the frame's origin along z
    # 18 touching slices filled the 180 mm cube exactly; shifted, the one that would stick out past the top is left off
    assert len(z(moved)) == len(z(even)) - 1 and all(abs(b - a - 4) < 1e-6 for a, b in zip(z(even), z(moved)))
    far = build(EXAMPLES / "cube.stl", "stacked", {**base, "shift": 37})          # more than a pitch: laid again from the shifted start
    assert len(z(far)) == len(z(even)) - 1 and all(abs((q - z(even)[0] - 37) % 10) < 1e-6 for q in z(far))   # the shifted pitch grid
    assert all(-85 <= q <= 85 for q in z(far)) and abs(z(far)[0] - z(even)[0] - 7) < 1e-6   # whole slices inside the model
    by_count = {**base, "distribution": "count", "count": 6}
    even_n = build(EXAMPLES / "cube.stl", "stacked", by_count)
    off_end = build(EXAMPLES / "cube.stl", "stacked", {**by_count, "shift": 20})
    assert len(z(even_n)) == 6 and len(z(off_end)) == 5                            # the top one went past the end
    assert all(abs(b - a - 20) < 1e-6 for a, b in zip(z(even_n), z(off_end)))
    assert any("shift 20 mm: 1 slice(s) moved past the end" in n for n in off_end["notes"])
    # a slice of its own thickness keeps its room in the shifted stack, as it does in the unshifted one
    thick = build(EXAMPLES / "cube.stl", "stacked", {**base, "thick": {"Z-3": 20}, "shift": 4})
    zt = z(thick); th = {sl["label"]: sl["thickness"] for sl in thick["slices"]}
    assert th["Z-3"] == 20 and not thick["counts"]["errors"]
    assert all(b - a >= (th[f"Z-{i + 1}"] + th[f"Z-{i + 2}"]) / 2 - 1e-6 for i, (a, b) in enumerate(zip(zt, zt[1:])))
    assert zt[0] == z(moved)[0]                                                     # the same shifted start
    clash = build(EXAMPLES / "cube.stl", "stacked", {**by_count, "thick": {"Z-3": 60}, "shift": 1})   # 60 mm among 10 mm slices 30 mm apart
    assert any("slices overlap" in e for e in clash["errors"])                       # by count, a shift reports what overlaps


def test_a_model_far_too_big_for_its_thickness_stops_before_slicing(monkeypatch):
    """Reported: a lifesize bear, 3.5 m at 3 mm, was cut into the 500 slices the cap allows and split over hundreds of
    sheets, a quarter of an hour before the error could be read. Over the cap nothing is sliced: the error names the
    length and the count, and its one-click fix is the scale that holds the cap — taken, it lands under the cap,
    thickened or not (thicken grows the model after the scale, so a size aimed at the grown length never got there)."""
    t0 = time.time()
    plan = build(EXAMPLES / "egg.stl", "stacked", {"size": [0, 0, 3000], "thickness": 3, "autofix": "off"})
    assert time.time() - t0 < 60
    assert plan["counts"]["slices"] == 0 and plan["counts"]["parts"] == 0 and plan["sheets"] == 1
    assert any(e.startswith("1000 slices of 3 mm along 3000 mm of model") for e in plan["errors"]), plan["errors"]
    assert not any("coverage" in n for n in plan["notes"]), plan["notes"]
    fix = plan["fixes"][0]["options"][0]
    assert fix["title"].startswith("scale the model to 50%") and abs(fix["set"]["scale"] - 0.5) < 0.001
    import lamina3d.core.modes
    monkeypatch.setattr(lamina3d.core.modes, "MAX_SLICES", 20)                 # a small cap, so the fix taken slices in seconds
    for grow in ({}, {"thicken": 4}):
        params = {"size": [0, 0, 120], "thickness": 3, "autofix": "off", **grow}
        over = build(EXAMPLES / "egg.stl", "stacked", params)
        assert over["counts"]["slices"] == 0 and over["fixes"], over["errors"]
        taken = build(EXAMPLES / "egg.stl", "stacked", {**params, **over["fixes"][0]["options"][0]["set"]})
        assert 19 <= taken["counts"]["slices"] <= 20 and not taken["errors"], (grow, taken["counts"], taken["errors"])


def test_the_spacing_curve_stops_at_the_cap_too():
    """The same lifesize model laid out by a drawn spacing curve used to be cut short at the cap without a word and
    sliced anyway: it stops with the same kind of error."""
    plan = build(EXAMPLES / "egg.stl", "stacked", {"size": [0, 0, 3000], "thickness": 3, "autofix": "off", "spacing_vary": True,
                                                   "spacing_fix": "curve", "spacing_curve": [[0, 3], [0.5, 3], [1, 3]], "spacing_min": 3})
    assert plan["counts"]["slices"] == 0 and any("spacing curve lays 500 slices" in e for e in plan["errors"]), plan["errors"]


def test_a_spacing_curve_of_exactly_the_cap_is_sliced(monkeypatch):
    """A curve that lays exactly MAX_SLICES slices and reaches the model's end is not over the cap (037: the walk was cut
    at the cap, so exactly the cap and cut short looked the same and both were refused)."""
    import lamina3d.core.modes
    monkeypatch.setattr(lamina3d.core.modes, "MAX_SLICES", 20)
    params = {"size": [0, 0, 60], "thickness": 3, "autofix": "off", "connect": "none", "spacing_vary": True,
              "spacing_fix": "curve", "spacing_curve": [[0, 3], [0.5, 3], [1, 3]], "spacing_min": 3}
    plan = build(EXAMPLES / "egg.stl", "stacked", params)           # 60 mm at 3 mm: exactly 20
    assert plan["counts"]["slices"] == 20 and not plan["errors"], plan["errors"]
    over = build(EXAMPLES / "egg.stl", "stacked", {**params, "size": [0, 0, 63]})   # 21: one past
    assert over["counts"]["slices"] == 0 and over["errors"]


def test_size_is_the_model_s_own_whichever_way_it_is_turned():
    """size 30 along z stays the model's z: stood up along x (up axis) or turned a quarter about y, the model keeps
    the same three extents, and the 30 lies along the view axis the turn put it on."""
    box = trimesh.creation.box([10, 20, 40])
    stl = EXAMPLES.parent / "working-files" / "box_10_20_40.stl"; stl.parent.mkdir(exist_ok=True); box.export(stl)
    base = {"distribution": "count", "count": 3, "size": [0, 0, 30], "autofix": "off", "connect": "none"}
    flat = build(stl, "stacked", base)["bbox"]
    assert flat == pytest.approx([7.5, 15, 30], abs=1e-6)
    assert sorted(build(stl, "stacked", {**base, "up_axis": "x"})["bbox"]) == pytest.approx(sorted(flat), abs=1e-6)
    assert sorted(build(stl, "stacked", {**base, "up_axis": "y"})["bbox"]) == pytest.approx(sorted(flat), abs=1e-6)
    turned = build(stl, "stacked", {**base, "rotate": [0, 90, 0]})["bbox"]
    assert turned == pytest.approx([30, 15, 7.5], abs=1e-6)


def test_a_preview_windows_will_not_let_go_of_never_fails_the_slice(tmp_path, monkeypatch):
    """Seen in the UI suite on Windows (036): the page, or a virus scanner, still had model.stl open, Windows refused
    both the swap and the in-place copy, and the slice failed with PermissionError over the preview, which is only
    what the 3D view shows. Refused a few times, the preview gets there; refused for good, the slice still finishes
    and the last preview stays."""
    import os
    import shutil
    import lamina3d.core.plan as P
    refusals = {"n": 0}
    real_replace, real_copy = os.replace, shutil.copyfile
    def locked(limit):
        def replace(a, b):
            if refusals["n"] < limit and str(b).endswith("model.stl"):
                refusals["n"] += 1
                raise PermissionError(13, "Permission denied", str(b))
            return real_replace(a, b)
        def copy(a, b, **k):
            if refusals["n"] < limit and str(b).endswith("model.stl"):
                refusals["n"] += 1
                raise PermissionError(13, "Permission denied", str(b))
            return real_copy(a, b, **k)
        monkeypatch.setattr(P.os, "replace", replace); monkeypatch.setattr(P.shutil, "copyfile", copy)
    out = tmp_path / "model.stl"
    params = {"distribution": "count", "count": 3, "autofix": "off"}
    locked(3)                                   # the swap, the copy, the swap: the copy after it gets through
    plan = build(EXAMPLES / "cube.stl", "stacked", params, mesh_out=out)
    assert plan["counts"]["slices"] == 3 and out.exists() and refusals["n"] == 3
    first = out.read_bytes()
    refusals["n"] = 0; locked(10**6)            # never let go
    plan = build(EXAMPLES / "egg.stl", "stacked", params, mesh_out=out)
    assert plan["counts"]["slices"] == 3 and out.read_bytes() == first   # sliced; the last preview stays
    assert not list(tmp_path.glob("model.*.stl"))                        # and no half-written file is left beside it


def test_what_a_technique_hands_the_view_is_fresh_for_every_build():
    """The view's defaults are made anew for each context: the rods one build appends to are that build's own, and a
    build that hands the view nothing gets the defaults, not the last build's rods."""
    params = {"distribution": "count", "count": 4, "autofix": "off", "connect": "dowel"}
    first = build(EXAMPLES / "cube.stl", "stacked", params)
    second = build(EXAMPLES / "cube.stl", "stacked", params)
    assert first["rods"] and second["rods"] == first["rods"] and second["rods"] is not first["rods"]
    assert build(EXAMPLES / "cube.stl", "stacked", {**params, "connect": "none"})["rods"] == []


def test_a_plan_file_windows_will_not_let_go_of_is_written_on_the_next_try(tmp_path, monkeypatch):
    """Seen in the page suite on Windows (042): the page was still reading the last plan.json when the next slice wrote
    it in place, the write failed with OSError [Errno 22], and the slice with it. The plan is now written beside and
    swapped in, tried again while Windows refuses; refused for good, the slice fails with a message that says what
    holds it, and the plan that was there stays whole."""
    import os
    import shutil
    import lamina3d.core.plan as P
    refusals = {"n": 0}
    real_replace, real_copy = os.replace, shutil.copyfile
    def locked(limit):
        def replace(a, b):
            if refusals["n"] < limit and str(b).endswith("plan.json"):
                refusals["n"] += 1
                raise OSError(22, "Invalid argument", str(b))
            return real_replace(a, b)
        def copy(a, b, **k):
            if refusals["n"] < limit and str(b).endswith("plan.json"):
                refusals["n"] += 1
                raise OSError(22, "Invalid argument", str(b))
            return real_copy(a, b, **k)
        monkeypatch.setattr(P.os, "replace", replace); monkeypatch.setattr(P.shutil, "copyfile", copy)
    out = tmp_path / "plan"
    params = {"distribution": "count", "count": 3, "autofix": "off"}
    locked(3)                                   # the swap, the copy, the swap: the copy after it gets through
    build(EXAMPLES / "cube.stl", "stacked", params, out=out)
    first = json.loads((tmp_path / "plan.json").read_text())
    assert first["counts"]["slices"] == 3 and refusals["n"] == 3
    refusals["n"] = 0; locked(10**6)            # never let go
    with pytest.raises(OSError, match="keeps that file open"):
        build(EXAMPLES / "egg.stl", "stacked", {**params, "count": 4}, out=out)
    assert json.loads((tmp_path / "plan.json").read_text()) == first     # the last plan is whole, not half the new one
    assert not list(tmp_path.glob("plan.*.json"))                        # and nothing is left beside it


def test_a_plan_file_another_program_has_mapped_is_written_when_it_lets_go(tmp_path):
    """042 as it really happens: a search indexer, a drive sync or a virus scanner maps the last plan.json into memory to
    read it, and while it is mapped Windows refuses both to rewrite the file and to swap another in. Held here for a
    third of a second by a real mapping: the slice waits and its plan lands. (On Linux a mapping holds nothing, and
    the write goes through at once.)"""
    import mmap
    import threading
    params = {"distribution": "count", "count": 3, "autofix": "off"}
    out = tmp_path / "plan"
    build(EXAMPLES / "cube.stl", "stacked", params, out=out)
    target = tmp_path / "plan.json"
    held = threading.Event(); let_go = threading.Event()

    def hold():
        with open(target, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ):
            held.set()
            let_go.wait(10)
    t = threading.Thread(target=hold); t.start(); held.wait(10)
    threading.Timer(0.35, let_go.set).start()
    try:
        build(EXAMPLES / "cube.stl", "stacked", {**params, "count": 4}, out=out)
    finally:
        let_go.set(); t.join()
    assert json.loads(target.read_text())["counts"]["slices"] == 4


def test_the_basic_list_names_settings_that_exist():
    """ALL_ONLY (the settings the form holds back on basic) names real settings: a renamed one would stay on show
    without a word, and the flag reaches the form's schema."""
    from lamina3d.core.modes import ALL_ONLY, COMMON, load_all
    modes = load_all()
    assert set(ALL_ONLY) == {"common", *modes}
    for name, held in ALL_ONLY.items():
        have = [p.name for p in (COMMON if name == "common" else modes[name].params)]
        assert not set(held) - set(have), (name, set(held) - set(have))
    by = {p["name"]: p["advanced"] for p in modes["stacked"].schema()["params"]}
    assert by["shift"] and not by["count"]


def test_a_connector_that_was_asked_for_and_left_out_is_a_warning_of_the_plan():
    """A pair of layers that gets no dowel used to be a note under a green "0 warnings". It is counted now, and it
    names the setting as the form does."""
    plan = build(EXAMPLES / "cone.stl", "stacked", {"connect": "dowel", "n_points": 2, "dowel_d": 20, "distribution": "count", "count": 8})   # the tip is too narrow for a 20 mm dowel
    assert len(plan["warnings"]) == 1 and "got no connector" in plan["warnings"][0], plan["warnings"]
    assert plan["counts"]["warnings"] == 1 + sum(len(sl["warnings"]) for sl in plan["slices"])
    assert not any("connector" in n for n in plan["notes"]) and "dowel_d" not in plan["warnings"][0]



def test_radial_with_several_axes_builds_the_spine_then_the_rings_then_the_half_slices():
    """Several axes: a ring slides onto the spine, so the spine goes in first (bug 096)."""
    params = json.loads((ROOT / "examples" / "presets.json").read_text(encoding="utf-8"))["dumbbell"]["params"]
    order = [s["label"].split("-")[0][0] for s in build(EXAMPLES / "dumbbell.stl", "radial", params)["slices"]]
    assert order[0] == "S" and order.index("Z") < order.index("R") and "S" not in order[1:], order
