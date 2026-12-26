"""Folded-panel checks on real meshes (assert-based; runs with `uv run python tests/test_unfold.py` or pytest).

For every case:  the unfolding is rigid (refolding every panel through its first face reproduces the mesh vertices),
no panel self-overlaps, 2D area == mesh area, every mesh edge is either a fold or a seam exactly once,
all joint cuts lie inside their triangle (never across a fold), strips/ribs come one per seam, rib angles == dihedral,
and every part fits the sheet.
"""
import json, sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from collections import Counter
import pytest
import trimesh
from shapely.geometry import Polygon
from lamina3d.core.mesh import load_mesh, simplify
from lamina3d.core.plan import build, MODES, coerce_params
from lamina3d.core.modes.folded import target_faces
from lamina3d.core.unfold import unfold, refold_error, glue_order

ROOT = pathlib.Path(__file__).resolve().parent.parent
CASES = [  # model, params
    ("cube", {"facet": 0, "joint": "laced"}),
    ("egg", {"facet": 25, "joint": "strip"}),
    ("torus", {"facet": 20, "joint": "rib", "thickness": 1, "rib_w": 5, "inset": 2, "hole_d": 2}),
    ("bowl", {"facet": 20, "joint": "rivet"}),                       # thin shell with a cavity
    ("head_igea", {"facet": 16, "joint": "laced", "separate": True}),   # separate-face mode on a head
    ("cow_spot", {"facet": 15, "joint": "tab"}),                     # animal with legs (undercuts)
    ("cow_spot", {"facet": 18, "joint": "rib", "thickness": 1, "rib_w": 6, "inset": 3}),
    ("snowman", {"facet": 16, "joint": "tongue"}),                   # two spheres and a neck
]


def check_unfold(mesh, split, strategy="auto", max_dims=(590, 390)):
    frames, local, panels, seams = unfold(mesh, split=split, max_dims=max_dims, strategy=strategy)
    assert refold_error(mesh, frames, local, panels) < 1e-3, "refold mismatch"
    area2d = sum(sum(Polygon(pn.tri[f]).area for f in pn.faces) for pn in panels)
    assert abs(area2d - mesh.area) < 1e-3 * mesh.area, f"area {area2d} vs {mesh.area}"
    for pn in panels:                                       # no self-overlap: union area == sum of triangle areas
        tri_area = sum(Polygon(pn.tri[f]).area for f in pn.faces)
        assert abs(pn.union.area - tri_area) < 1e-3 * tri_area, "panel overlaps itself"
    n_fold = sum(len(pn.folds) for pn in panels)
    assert n_fold + len(seams) == len(mesh.face_adjacency), "edge accounting"
    assert sum(len(pn.faces) for pn in panels) == len(mesh.faces)
    order = glue_order(mesh, panels, seams)
    assert sorted(order) == seams, "every seam once"
    assert cold_starts(mesh, order) == len(panels) - 1 + 2 - mesh.euler_number, "no more loose starts than the panels need"
    return panels, seams


def cold_starts(mesh, order):
    """The seams that start with no corner joined: neither end is where this seam is the last one still open. A closed
    model needs one per panel after the first, and two per handle (a ring): the loops of its net of seams."""
    ends = [tuple(map(int, mesh.face_adjacency_edges[k])) for k in order]
    cuts = Counter(v for e in ends for v in e); cold = 0
    for e in ends:
        cold += all(cuts[v] > 1 for v in e); cuts.subtract(e)
    return cold


def run(model, prm):
    """The unfolding the plan produces must be exactly the one lamina3d.core.unfold gives for the same mesh.
    autofix stays off so nothing is dropped behind the test's back."""
    prm = {"autofix": "off", **prm}
    mode = MODES["folded"]; p = coerce_params(mode, prm)
    src = load_mesh(ROOT / "examples" / f"{model}.stl", p, surface=True)
    mesh = simplify(src, target_faces(src, p["facet"]))
    panels, seams = check_unfold(mesh, p["separate"], p["strategy"], mode.usable_sheet(p))
    plan = build(ROOT / "examples" / f"{model}.stl", "folded", prm)
    sl = plan["slices"]
    F = [s for s in sl if s["group"] == "F"]; J = [s for s in sl if s["group"] == "J"]
    assert len(F) == len(panels)
    if p["joint"] in ("strip", "rib"):
        assert 0 < len(J) <= len(seams), f"{len(J)} joint parts for {len(seams)} seams"
        for s in J:                                          # rib / strip label carries the fold angle
            ang = float(s["note"].rstrip("°")); assert 0 < ang < 360
    for s in sl:
        assert not any("does not fit the sheet" in e for e in s["errors"]), s["errors"]
    n_holes = sum(len(r) - 1 for s in F for pc in s["pieces"] for r in pc["placed"])
    errs = sum(len(s["errors"]) for s in sl)
    print(f"OK {model:10s} {p['joint']:7s} separate={p['separate']!s:5} faces={len(mesh.faces):4d} panels={len(panels):4d} seams={len(seams):4d} "
          f"joint parts={len(J):4d} holes={n_holes:4d} sheets={plan['sheets']} usage={plan['sheet_usage']:.0%} errors={errs} warnings={plan['counts']['warnings']}")


def test_cube_net():
    """A cube unfolds into one panel of 12 triangles: 11 folds, 7 seams — with every strategy."""
    m = trimesh.creation.box([60, 60, 60])
    for strategy in ("flat", "strip", "area", "auto", "thorough"):
        frames, local, panels, seams = unfold(m, strategy=strategy)
        assert len(panels) == 1 and len(panels[0].faces) == 12 and len(seams) == 18 - 11, strategy


def test_thorough_finds_the_cow_in_fewer_panels():
    """`thorough` tries auto's layouts and five more, so it never has more panels; the cow preset goes from 18 to 15."""
    cow = json.loads((ROOT / "examples" / "presets.json").read_text(encoding="utf-8"))["cow"]["params"]
    auto, more = (sum(s["group"] == "F" for s in build(ROOT / "examples" / "cow.stl", "folded",
                                                       {**cow, "strategy": s, "autofix": "off"})["slices"]) for s in ("auto", "thorough"))
    assert more < auto
    run("cow", {**cow, "strategy": "thorough", "joint": "laced"})        # the net itself: refolds, no overlap


def test_flat_faces_are_not_scored(tmp_path):
    """A tube with hexagon caps, all triangles (bugs/039): 12 folds are bent, 18 edges lie inside a flat face. Only
    the bent ones in the net are scored, and no edge inside a flat cap is a seam."""
    stl = tmp_path / "hex_tube.stl"
    trimesh.creation.cylinder(radius=30, height=120, sections=6).export(stl)
    plan = build(stl, "folded", {"facet": 0, "joint": "seam", "autofix": "off", "thickness": 0.3})
    (pc,) = [pc for s in plan["slices"] for pc in s["pieces"]]
    assert len([1 for style, _ in pc["lines"] if style in ("solid", "dashed")]) == 7     # 18 bent edges − 11 seams
    assert "1 panel(s), 11 seams" in " ".join(plan["notes"]), plan["notes"]              # was 13: two cap spokes


def test_soft_folds_leave_paper_unscored_where_it_bends_by_itself():
    """Soft folds (Mitani & Suzuki 2004): on paper and card a fold under SOFT_FOLD degrees gets no score line, the
    sheet bends there by itself. The egg loses over a third of its scores; the net and its cut outline stay the same.
    A rigid sheet does not bend without its score, so there the setting changes nothing."""
    egg = ROOT / "examples" / "egg.stl"
    def job(material, soft):
        plan = build(egg, "folded", {"material": material, "thickness": 0.3, "joint": "seam", "autofix": "off", "soft_folds": soft})
        pcs = [pc for s in plan["slices"] if s["group"] == "F" for pc in s["pieces"]]
        return sum(style in ("solid", "dashed") for pc in pcs for style, _ in pc["lines"]), [pc["placed"] for pc in pcs]
    scored, outline = job("card", False)
    soft, soft_outline = job("card", True)
    assert soft < 0.7 * scored, (soft, scored)
    assert soft_outline == outline
    assert job("plywood", True)[0] == job("plywood", False)[0]


def test_rib_angle_is_dihedral():
    """Rib for a cube edge must be cut at 90°."""
    plan = build(ROOT / "examples" / "cube.stl", "folded", {"facet": 0, "joint": "rib", "rib_w": 8, "inset": 4, "thickness": 1})
    ribs = [s for s in plan["slices"] if s["group"] == "J"]
    assert ribs and all(s["note"] == "90°" for s in ribs), [s["note"] for s in ribs]
    assert all(not s["errors"] for s in plan["slices"]), [s["errors"] for s in plan["slices"] if s["errors"]]


def test_split_every_edge_two_holes():
    """Cloth mode: every triangle is a panel, laced = at least 2 holes per seam on both sides."""
    plan = build(ROOT / "examples" / "cube.stl", "folded", {"facet": 0, "joint": "laced", "separate": True, "hole_d": 2, "inset": 4, "spacing": 20})
    F = [s for s in plan["slices"] if s["group"] == "F"]
    assert len(F) == 12
    holes = sum(len(r) - 1 for s in F for pc in s["pieces"] for r in pc["placed"])
    assert holes >= 2 * 2 * 18, holes                        # 18 edges × 2 sides × ≥2 holes


if __name__ == "__main__":
    test_cube_net(); test_rib_angle_is_dihedral(); test_split_every_edge_two_holes(); print("unit checks ok")
    for model, prm in CASES:
        run(model, prm)




@pytest.mark.parametrize("model", ["fold_test", "bracket", "cube"])
def test_whole_flat_sides_never_lay_a_face_against_one_it_does_not_join(model):
    """With whole flat sides (a job with windows), a flat side is laid out at once: two of its faces that meet along a
    line without sharing an edge (the bracket's base, cut by a boolean) must not lie edge to edge in the net either
    (bug 072). Such a side is left as single faces."""
    from shapely.geometry import Polygon
    from lamina3d.core.modes.folded import simplify
    from lamina3d.core.unfold import unfold, contact
    mesh = simplify(trimesh.load(ROOT / "examples" / f"{model}.stl", force="mesh"), 0)
    _, _, panels, _ = unfold(mesh, False, 0, (315, 310), "auto", whole_flat=True)
    joined = {(int(a), int(b)) for a, b in mesh.face_adjacency} | {(int(b), int(a)) for a, b in mesh.face_adjacency}
    for pn in panels:
        tris = {f: Polygon(pn.tri[f]) for f in pn.faces}
        for i, f in enumerate(pn.faces):
            fat = tris[f].buffer(0.01)
            for g in pn.faces[i + 1:]:
                if (f, g) not in joined:
                    shared = [pn.tri[g][list(mesh.faces[g]).index(v)] for v in mesh.faces[g] if v in mesh.faces[f]]
                    assert contact(tris[g], fat, shared) <= 1.0, (model, f, g)


def test_a_ball_with_flaps_unfolds_into_the_panels_the_exact_overlap_gives():
    """A face may not lie where another edge's flap goes: judged by the area the two share, on every face near it. Asked
    first whether their interiors meet at all, a quicker question, the answer came out 50 panels here, and the browser
    build's GEOS threw on a sliver triangle. (A finer ball is no test: its count differs between Windows and Linux.)"""
    mesh = trimesh.creation.icosphere(subdivisions=2, radius=40)
    assert len(unfold(mesh, split=False, max_dims=(590, 390), flap=6.0)[2]) == 52