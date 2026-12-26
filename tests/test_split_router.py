"""Puzzle joints a CNC router can cut (bug 095): a router leaves a round of the bit's radius in every inside corner of a
piece, so each joint gives way at the corners the bit rounds, and its pieces still go together as cut."""
import itertools
import pathlib

from lxml import etree
from shapely.affinity import translate
from shapely.geometry import LineString, Polygon
from shapely.ops import unary_union

from lamina3d.core.export import export
from lamina3d.core.plan import build

SVG_NS = {"svg": "http://www.w3.org/2000/svg"}
CUBE = pathlib.Path(__file__).resolve().parent.parent / "examples" / "cube.stl"    # 180 mm, centred
ROUTER = {"tool_d": 3.175, "relief": "dogbone", "slot_offset": 0.2}                # the CNC router machine's settings
STRIPS = {"autofix": "off", "distribution": "count", "count": 2, "thickness": 90, "connect": "none", "labels": False,
          "sheet": [150, 300]}                                                     # each 180 mm layer cut in two
RINGS = {**STRIPS, "ring_slices": True, "ring_wall": 12, "sheet": [170, 170]}       # each ring cut across its wall
BANDS = {"autofix": "off", "thickness": 4, "nx": 3, "ny": 3, "nz": 3, "ring_wall": 12, "labels": False, "max_length": 200}


def _pieces(plan):
    """Each slice's pieces, in the slice's own frame (no kerf is set)."""
    return [[unary_union([Polygon(r[0], r[1:]) for r in pc["kerfed"]]) for pc in s["pieces"]] for s in plan["slices"]]


def _as_cut(g, r):
    """What a bit of radius r leaves of a piece cut round from outside: its inside corners filled with r."""
    return g.buffer(r, quad_segs=64).buffer(-r, quad_segs=64)


def _joints(plan):
    return [(a, b) for ps in _pieces(plan) for a, b in itertools.combinations(ps, 2) if a.distance(b) < 0.5]


def test_puzzle_pieces_cut_by_a_router_go_together_and_still_lock():
    r = ROUTER["tool_d"] / 2
    # strips with round-headed tabs, at the default tab and at one too narrow for the bit; rings cut across their wall;
    # a band's square tongues, whose socket the bit rounds at the tongue's tip
    for mode, params in (("stacked", STRIPS), ("stacked", {**STRIPS, "tab": 4}), ("stacked", RINGS), ("bands", BANDS)):
        plan = build(CUBE, mode, {**params, **ROUTER})
        joints = _joints(plan)
        assert joints
        for a, b in joints:
            a, b = _as_cut(a, r), _as_cut(b, r)
            assert a.intersection(b).area < 0.01                          # the rounds on one piece meet no corner of the other
            if params.get("sheet") != STRIPS["sheet"]:
                continue
            # pulled 1 mm apart across the cut, a head catches the socket's shoulders: the joint still locks
            (ax, ay), (bx, by) = a.centroid.coords[0], b.centroid.coords[0]
            dx, dy = (bx - ax, 0) if abs(bx - ax) > abs(by - ay) else (0, by - ay)
            n = (dx * dx + dy * dy) ** 0.5
            assert translate(b, dx / n, dy / n).intersection(a).area > 0.5
        if params.get("tab") == 4:                                        # widened for the bit, and said so
            assert all(any(w.startswith("its puzzle tabs are 6.1 mm wide, not 4") for w in s["warnings"]) for s in plan["slices"])
    # a laser's pieces (no bit) are the part cut along one shared line: they fill it with no gap and no overlap
    for params in (STRIPS, RINGS):
        plan = build(CUBE, "stacked", params)
        for a, b in _joints(plan):
            assert a.intersection(b).area < 1e-6
        if params is STRIPS:
            for ps in _pieces(plan):
                assert abs(unary_union(ps).area - sum(p.area for p in ps)) < 1e-6 and abs(sum(p.area for p in ps) - 180 * 180) < 1


def _mirror(ln, c):
    """A line's points mirrored across the cut x = c, rounded, as a set: the same on both pieces of a mark."""
    return frozenset((round(2 * c - x, 6), round(y, 6)) for x, y in ln.coords)


def test_split_joint_marks_butt_the_pieces_and_mark_both_sides(tmp_path):
    """split_joint domino / dowels: a split layer is a plain butt joint, with no tab (laser and router alike), and at
    each joint place both pieces carry a mark, one the other's mirror across the cut, the across line ending on the
    cut. The marks lie on the material and go into the cut file's GUIDE layer, labels off as well. A ring slice cut
    across its wall gets the same: a butt cut and its marks."""
    for joint, params in (("domino", STRIPS), ("dowels", STRIPS), ("dowels", {**STRIPS, **ROUTER})):
        plan = build(CUBE, "stacked", {**params, "split_joint": joint})
        for s, ps in zip(plan["slices"], _pieces(plan)):
            a, b = sorted(ps, key=lambda g: g.centroid.x)
            assert len(ps) == 2 and abs(a.area - a.envelope.area) < 1e-6 and abs(b.area - b.envelope.area) < 1e-6   # rectangles: no tab
            assert a.intersection(b).area < 1e-9 and abs(unary_union(ps).area - 180 * 180) < 1e-6
            c = a.bounds[2]
            assert abs(b.bounds[0] - c) < 1e-9                               # one straight cut, shared
            lines = {pc["label"]: [LineString(ln[1]) for ln in pc["kerfed_lines"] if ln[0] == "joint"] for pc in s["pieces"]}
            la, lb = (lines[pc["label"]] for pc in sorted(s["pieces"], key=lambda pc: Polygon(pc["kerfed"][0][0]).centroid.x))
            across = [ln for ln in la if abs(ln.coords[0][1] - ln.coords[-1][1]) < 1e-9]
            assert len(across) >= 2 and len(la) == len(lb) == len(across) * (2 if joint == "dowels" else 1)
            assert all(abs(max(x for x, _ in ln.coords) - c) < 1e-5 for ln in across)   # each ends on the cut
            assert {_mirror(ln, c) for ln in la} == {frozenset((round(x, 6), round(y, 6)) for x, y in ln.coords) for ln in lb}
            assert all(g.buffer(1e-5).covers(ln) for g, ls in ((a, la), (b, lb)) for ln in ls)
        export(plan, tmp_path / joint, fmts=("svg",), labels=False)
        on_sheets = sum(len(etree.parse(str(f)).xpath('//svg:g[@class="GUIDE"]/svg:path', namespaces=SVG_NS))
                        for f in (tmp_path / joint).glob("*sheet*.svg"))
        assert on_sheets == sum(len(pc["lines"]) for s in plan["slices"] for pc in s["pieces"]) > 0
    plan = build(CUBE, "stacked", {**RINGS, "split_joint": "domino"})
    for s, ps in zip(plan["slices"], _pieces(plan)):
        guides = [LineString(ln[1]) for pc in s["pieces"] for ln in pc["kerfed_lines"] if ln[0] == "joint"]
        assert len(ps) > 1 and len(guides) == 2 * len(ps)               # a closed ring: as many cuts as pieces, a half each side
        # each half meets its mirror across the 0.1 mm cut; a mitre at a corner clips them to the outline (8.6 mm, not 10)
        assert all(any(a.distance(b) < 0.2 and a.length > 5 for b in guides if b is not a) for a in guides)


def test_joint_marks_are_spaced_equally_by_joint_spacing():
    """split_joint domino: the marks of a 180 mm joint are about `joint_spacing` apart, equally, with half a gap at each end."""
    for spacing, count in ((100, 2), (30, 6)):
        plan = build(CUBE, "stacked", {**STRIPS, "split_joint": "domino", "joint_spacing": spacing})
        for s in plan["slices"]:
            ys = sorted({round(ln[1][0][1], 6) for pc in s["pieces"] for ln in pc["kerfed_lines"] if ln[0] == "joint"})
            lo = min(p[1] for pc in s["pieces"] for r in pc["kerfed"][0] for p in r)
            gap = 180 / count
            assert len(ys) == count
            assert all(abs(b - a - gap) < 0.5 for a, b in zip(ys, ys[1:])) and abs(ys[0] - lo - gap / 2) < 0.5
