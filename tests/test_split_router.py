"""Puzzle joints a CNC router can cut (bug 095): a router leaves a round of the bit's radius in every inside corner of a
piece, so each joint gives way at the corners the bit rounds, and its pieces still go together as cut."""
import itertools
import pathlib

from shapely.affinity import translate
from shapely.geometry import Polygon
from shapely.ops import unary_union

from core.plan import build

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
