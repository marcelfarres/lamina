"""Editing in the 3D view: curve branches, dowels, handles, lines, dragging, turning and the corner cube."""
import math
import re

import pytest

from .helpers import EDGE_ON_MODEL, settle, plan, set_fields, still, ON_PART, state, use


@pytest.mark.timeout(900)
def test_a_curve_takes_a_branch_from_a_hoof(page):
    """Shift+alt-click each hoof of the horse in view, in curve mode: a branch from the curve out to it, every one
    with ribs and a spine of its own (a joint in the air between splayed legs held nothing). Alt-click on a joint
    plane reaches the leg behind it. Alt-click branch 1's rod and it is gone, parts and all, and the edit made for
    branch 2's joint stays with that leg, now branch 1."""
    use(page, "horse")
    page.click('nav button[data-t="technique"]')
    page.click('#modes button[data-m="curve"]')
    page.evaluate("() => window.__t.applyFix({branches: [], curve: []})")   # the horse opens with its four legs placed
    set_fields(page, [("p_plane", "yz"), ("p_count", 20)])
    settle(page)
    # looked for again after every branch: a branch lets the body ribs turn further, so the leg piece of a body rib
    # that was under a hoof can move away
    hoof = """() => {   // a pixel on the lowest part point of a leg with no branch yet
      const c = window.__t.canvas().getBoundingClientRect(), pts = [], bb = window.__t.plan().bbox, r = 0.08 * Math.max(...bb);
      const tips = (window.__t.state().branches || []).map(b => b[1]);
      for (let y = c.top + 10; y < c.bottom - 10; y += 5) for (let x = c.left + 10; x < c.right - 10; x += 5) {
        const h = window.__t.hit({clientX: x, clientY: y});
        if (h && h.object.userData.slice) pts.push([x, y, h.point.x, h.point.y, h.point.z]) }
      const z0 = Math.min(...pts.map(p => p[4]));
      return pts.filter(p => p[4] < z0 + 0.06 * bb[2] && !tips.some(t => Math.hypot(t[0] - p[2], t[1] - p[3]) < r))
        .sort((a, b) => a[4] - b[4])[0] }"""
    for _ in range(2):
        x, y, *_ = page.evaluate(hoof)
        page.keyboard.down("Shift"); page.keyboard.down("Alt"); page.mouse.click(x, y)
        page.keyboard.up("Alt"); page.keyboard.up("Shift")
        settle(page)
    p = plan(page)
    branches = state(page)["branches"]
    assert len(branches) == 2 and not p["errors"], (branches, p["errors"])
    for i, (_, tip) in enumerate(branches, 1):
        assert tip[2] < -0.35 * p["bbox"][2], branches                   # its tip is down at the hoof
        own = [s["label"] for s in p["slices"] if re.match(rf"R{i}-|K{i}$", s["label"])]
        assert f"K{i}" in own and len(own) >= 4, (i, own, branches)

    curve = state(page)["curve"]
    x, y = page.evaluate("""() => {   // a pixel on a joint plane with a part behind it
      const c = window.__t.canvas().getBoundingClientRect(), B = window.__t.parts().filter(m => m.userData.group === 'B');
      const at = (x, y) => window.__t.hit({clientX: x, clientY: y});
      for (let y = c.top + 10; y < c.bottom - 10; y += 4) for (let x = c.left + 10; x < c.right - 10; x += 4) {
        if (at(x, y)?.object.userData.group !== 'B') continue;
        B.forEach(m => m.visible = false); const h = at(x, y); B.forEach(m => m.visible = true);
        if (h?.object.userData.slice) return [x, y] } }""")
    page.keyboard.down("Alt"); page.mouse.click(x, y); page.keyboard.up("Alt")
    settle(page)
    assert state(page)["curve"] != curve      # a curve point at the leg, not a dead click

    page.evaluate("() => { window.__t.state().offset = {'J-2': 4} }")
    a, b = branches[0]
    x, y = page.evaluate("p => window.__t.screen(p)", [(u + v) / 2 for u, v in zip(a, b)])
    page.keyboard.down("Alt"); page.mouse.click(x, y); page.keyboard.up("Alt")
    settle(page)
    assert state(page)["branches"] == branches[1:]
    assert state(page)["offset"] == {"J-1": 4}
    assert not [s["label"] for s in plan(page)["slices"] if re.match(r"R2-|K2$", s["label"])]


@pytest.mark.timeout(600)
def test_stacked_with_aligned_dowels_finishes_on_a_box_with_a_hole(page, tmp_path):
    """Bug 003: "as soon as I click Stacked Slices it never gets past Step 2 of 7". Their model: a 300 mm cube with a
    30 mm round hole, 144 triangles, uploaded on radial, then stacked at 3 mm with dowels aligned through every layer.
    The flat walls' triangle diagonals put a stray point on every layer's outline, and the intersection of 100 of them
    never finished (a plain box has too few walls to show it: 2 s either way). The reporter's path, in their settings."""
    import shapely
    import trimesh
    model = tmp_path / "cube with hole.stl"
    trimesh.creation.extrude_polygon(shapely.box(-150, -150, 150, 150).difference(shapely.Point(0, 0).buffer(15, 8)), 300).export(model)
    page.click('nav button[data-t="model"]')
    page.set_input_files("#file", str(model))                # opening on radial, like theirs
    settle(page)
    assert [round(e) for e in plan(page)["bbox"]] == [300, 300, 300] and plan(page)["counts"]["faces"] == 144
    page.click('nav button[data-t="technique"]')
    page.click('#modes button[data-m="stacked"]')
    set_fields(page, [("p_thickness", 3), ("p_distribution", "distance"), ("p_space", 0), ("p_connect", "dowel"),
                      ("p_placement", "aligned"), ("p_n_points", 2)])
    settle(page, timeout=90_000)                             # it used to sit at "placing slices and slots" for good
    p = plan(page)
    layers = [s for s in p["slices"] if s["group"] == "S"]
    assert len(layers) == 100, (len(layers), p["bbox"])      # 300 mm of 3 mm layers, the whole height
    assert p["counts"]["errors"] == 0, p["counts"]
    assert not page.errors, page.errors


@pytest.mark.timeout(900)
def test_the_dowel_the_spread_check_offers_lands_where_it_says(page):
    """A layer held by dowels bunched together is told on the Checks tab, under its own label, which dowel would hold
    it, with a button. The button adds that dowel to the ones typed in (the Technique tab's dowels), a rod appears
    through that layer at that spot in the 3D view, and the warning goes. The horse stacked as its example used to
    open (random 3 mm square dowels, a 6 mm gap), set to aligned: the button is for dowels straight through the stack."""
    use(page, "horse", "stacked")
    page.evaluate("""() => window.__t.applyFix({axis: 'z', size: [0, 300, 0], connect: 'dowel', dowel_shape: 'square', placement: 'random',
                                                space: 6, dowel_d: 3, n_points: 2, round: 3, thicken: 1, margin: 6})""")
    settle(page)
    set_fields(page, [("p_placement", "aligned")])
    settle(page)
    page.click('nav button[data-t="checks"]')
    offered = page.locator("#msgs .msg.warn", has_text="bunched together").filter(has=page.locator(".fix"))
    assert offered.count(), [w for s in plan(page)["slices"] for w in s["warnings"] if "bunched" in w]
    msg = offered.first
    label, text = msg.get_attribute("data-s"), msg.text_content()
    x, y = map(float, re.search(r"a dowel at \(([-\d.]+) mm, ([-\d.]+) mm\)", text).groups())
    assert plan(page)["params"]["dowels"] == []
    # in inches the spot is in inches too, the message and its button (it stayed in mm without a unit after it)
    page.select_option("#unit", "in")
    for t in (offered.first.text_content(), offered.first.locator(".fix").first.text_content()):
        spot = re.search(r"a dowel at \(([^)]*)\)", t).group(1)
        assert spot.count(" in") == 2 and "mm" not in spot, spot
    page.select_option("#unit", "mm")

    msg.locator(".fix").first.click()
    settle(page)
    p = plan(page)
    assert p["params"]["dowels"] == [[x, y]], p["params"]["dowels"]
    # the rod in the 3D view: through this layer, at the spot the message named (a rod is drawn from its start point)
    M = next(s for s in p["slices"] if s["label"] == label)["M"]
    wx, wy = M[0][0] * x + M[0][1] * y + M[0][3], M[1][0] * x + M[1][1] * y + M[1][3]
    rods = page.evaluate("""() => window.__t.axes().filter(m => m.isMesh && m.geometry.type === 'ExtrudeGeometry')
                                  .map(m => [m.position.x, m.position.y, m.position.z])""")
    assert len(rods) == len(p["rods"]), (len(rods), len(p["rods"]))
    assert [r for r in rods if math.hypot(r[0] - wx, r[1] - wy) < 0.1], f"no rod drawn at ({x}, {y}) of {label}"
    assert any(a[2] <= M[2][3] <= b[2] for a, b, *_ in p["rods"] if math.hypot(a[0] - wx, a[1] - wy) < 0.1), \
        f"the rod at ({x}, {y}) does not pass through {label}"
    assert not page.locator(f'#msgs .msg.warn[data-s="{label}"]', has_text="bunched together").count(), \
        page.locator(f'#msgs .msg[data-s="{label}"]').all_text_contents()
    assert not page.errors, page.errors


@pytest.mark.timeout(600)
def test_only_a_handle_moves_a_part(page):
    """Reported as "needs a step undo, it is easy to move a layer unintentionally": once a layer was selected, a drag
    anywhere on it slid it — which is also how you turn the view. A plain drag on the part now turns the view and
    leaves it where it was; shift-drag on it still tilts it, as the help says."""
    use(page, mode="stacked")
    set_fields(page, [("p_distribution", "count"), ("p_count", 8)])   # layers tall enough on screen to press one
    settle(page)
    label = page.evaluate("() => { const s = window.__t.plan().slices.filter(s => s.group === 'S'); return s[s.length >> 1].label }")
    page.evaluate("l => window.__t.select(l)", label)
    page.wait_for_timeout(300)

    def drag(mod=None):
        x, y = page.evaluate(ON_PART, label)           # found again each time: the plain drag turns the view
        if mod:
            page.keyboard.down(mod)
        page.mouse.move(x, y); page.mouse.down(); page.mouse.move(x + 60, y + 40, steps=8); page.mouse.up()
        if mod:
            page.keyboard.up(mod)
        still(page)
        settle(page)
        return page.evaluate("l => [(window.__t.state().offset || {})[l] || 0, (window.__t.state().tilt || {})[l] || 0]", label)

    assert drag() == [0, 0], "a plain drag on the part moved it"
    assert drag("Shift")[1] != 0, "shift-drag on the part no longer tilts it"


@pytest.mark.timeout(600)
def test_a_line_added_with_the_button_places_dowels(page):
    """+ line used to add 0,0,0 → 0,0,0: a line nothing crosses, so no dowel, and a stack with a gap then lost its
    layers to autofix (reported). Two presses now give two lines up the model, a dowel through every layer they meet,
    and every layer stays. On the torus, where a line a fixed distance out from the middle fell in its hole."""
    use(page, "torus")
    page.click('nav button[data-t="technique"]')
    page.click('#modes button[data-m="stacked"]')
    set_fields(page, [("p_placement", "lines"), ("p_space", 5)])
    settle(page)
    layers = len([s for s in plan(page)["slices"] if s["group"] == "S"])
    for _ in range(2):
        page.click('#tabs [data-add="lines"]')
        settle(page)
    p = plan(page)
    assert len(p["params"]["lines"]) == 2, p["params"]["lines"]
    # the torus's top and bottom pairs overlap in a sliver no 6 mm dowel fits; the old default placed none at all
    assert len(p["rods"]) >= layers - 1, (layers, len(p["rods"]))
    assert len([s for s in p["slices"] if s["group"] == "S"]) == layers

    # alt-click the model: a line straight up through that point; alt-click it again and it is gone
    mid = next(s["label"] for s in p["slices"] if s["group"] == "S" and s["label"].endswith(f"-{layers // 2}"))
    x, y = page.evaluate(ON_PART, mid)

    def alt_click():
        page.keyboard.down("Alt"); page.mouse.click(x, y); page.keyboard.up("Alt")
        settle(page)
        return plan(page)["params"]["lines"]

    added = alt_click()
    assert len(added) == 3 and added[2][0][:2] == added[2][1][:2], added          # straight up the stack
    assert len(alt_click()) == 2


def test_a_drag_while_a_slice_runs_turns_the_view_not_the_model(page):
    """Reported: the statue "is not there if you move it before it is complete". Picked from the list on the Model
    tab, the turn rings still had the last model's size, and a drag across the middle of the view to look round
    caught one: the statue was turned upside down (rotate x = -162) and sliced again with ten errors. While a slice
    runs a drag turns the view only."""
    use(page, "head_igea")
    box = page.locator("#v3d canvas").first.bounding_box()
    cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    page.evaluate("__t.openExample('horse_statue')")
    drags = 0
    for _ in range(6):                                   # across the middle, where the red ring runs edge-on
        page.wait_for_timeout(250)
        if page.locator("#busy").is_hidden():            # sliced: the rings are the statue's own now, and grabbing one turns it
            break
        page.mouse.move(cx, cy); page.mouse.down(); page.mouse.move(cx + 120, cy + 30, steps=8); page.mouse.up(); drags += 1
    settle(page)
    assert drags                                         # at least one drag landed while it sliced (a fast machine may finish first)
    assert state(page)["rotate"] == [0, 0, 0]
    assert plan(page)["counts"]["errors"] == 0


def test_a_turn_keeps_the_model_s_size(page):
    """Reported: a bear sized 500 mm tall, stood up along x (up axis), came back 763 × 566 × 500 — `size` aimed at
    whatever lay along z after the turn. Size belongs to the model now: through the up axis (x and y), a quarter
    turn and a typed turn the model keeps its size, the number stays the model's z, and the box of the view axis that
    dimension lies along is the one that shows it."""
    page.click('nav button[data-t="model"]')
    set_fields(page, [("p_size_2", 100)]); settle(page)
    before = sorted(plan(page)["bbox"])
    assert plan(page)["bbox"][2] == pytest.approx(100, abs=0.1)
    boxes = lambda: [page.input_value(f"#p_size_{i}") for i in range(3)]
    size = lambda: state(page)["size"]
    for up, box in (("x", 0), ("y", 0), ("z", 2)):            # the file's z lies along the view's x once x or y is up (the slicer's own turn)
        page.select_option("#p_up_axis", up); settle(page)
        assert size() == [0, 0, 100] and boxes()[box] == "100" and [b for b in boxes() if b] == ["100"], (up, boxes())
        assert sorted(plan(page)["bbox"]) == pytest.approx(before, abs=0.5)
    page.click('button[data-rot="1"]'); settle(page)          # a quarter turn about y: the 100 now lies along x
    assert size() == [0, 0, 100] and boxes()[0] == "100" and sorted(plan(page)["bbox"]) == pytest.approx(before, abs=0.5)
    set_fields(page, [("p_rotate_1", 0), ("p_rotate_0", 90)]); settle(page)   # typed turns, as the sliders send them: along y now
    assert size() == [0, 0, 100] and boxes()[1] == "100" and sorted(plan(page)["bbox"]) == pytest.approx(before, abs=0.5)
    set_fields(page, [("p_size_1", 50)]); settle(page)        # typed into the box it shows in, it is still the model's z
    assert size() == [0, 0, 50] and plan(page)["bbox"][1] == pytest.approx(50, abs=0.1)
    page.click("#origsize"); settle(page)


def test_the_cube_snaps_on_a_click_and_a_drag_turns_the_view_not_the_model(page):
    """Reported from a Mac: a drag on the corner cube "moves a bit then jumps to the next face", and a drag on the
    model after it sliced the model again. The cube snapped on press while the orbit's own drag ran on under it; and
    in the flat view it gave, two turn rings are edge-on lines through the model, which the next drag grabbed. Now a
    click on the cube gives the flat view, a drag on it turns the view, and a drag on the model in a flat view turns
    the view only."""
    use(page, mode="stacked")   # the reporter's technique: rings, no axis rod through the middle
    page.click('nav button[data-t="model"]')
    page.click("#fit"); still(page)
    cv = page.locator("#v3d canvas").first.bounding_box()
    cube = (cv["x"] + cv["width"] - 10 - 46, cv["y"] + cv["height"] - 10 - 46)   # the cube's centre: a 92 px square 10 px in from the bottom right
    look = lambda: page.evaluate("() => window.__t.camera.position.clone().sub(window.__t.target()).normalize().toArray()")
    flat = lambda v: max(abs(c) for c in v) > 0.999
    assert not flat(look())
    page.mouse.click(*cube); page.wait_for_timeout(500); still(page)
    assert flat(look()), look()                                   # a click: the flat view of the face under the pointer
    page.mouse.move(*cube); page.mouse.down(); page.mouse.move(cube[0] - 80, cube[1] + 40, steps=8); page.mouse.up(); still(page)
    assert not flat(look()), look()                               # a drag: the view turned, no face snapped to
    page.mouse.click(*cube); page.wait_for_timeout(500); still(page)
    assert flat(look())
    cx, cy = cv["x"] + cv["width"] / 2, cv["y"] + cv["height"] / 2   # the model's centre, where the edge-on rings run
    page.mouse.move(cx, cy); page.mouse.down(); page.mouse.move(cx + 120, cy + 30, steps=8); page.mouse.up(); still(page)
    assert not flat(look())
    assert state(page)["rotate"] == [0, 0, 0]
    assert page.evaluate("() => window.__t.idle()")


def test_a_ring_slice_takes_its_own_wall_from_the_selection_panel(page):
    """Ring slices on stacked: the wall box shows when ring slices are on, and a slice selected in the 3D view takes its
    own wall from the selection panel, which reaches the slicer (`wall`) and leaves that slice's ring wider."""
    use(page, name="cube", mode="stacked")
    set_fields(page, [("p_distribution", "count"), ("p_count", 4), ("p_connect", "none"), ("p_ring_slices", True), ("p_ring_wall", 10)])
    settle(page)
    area = lambda p, lab: sum(pc["area"] for s in p["slices"] if s["label"] == lab for pc in s["pieces"])   # noqa: E731
    before = area(plan(page), "Z-2")
    assert abs(before - (180 ** 2 - 160 ** 2)) < 200, before
    page.evaluate("() => window.__t.select('Z-2')"); page.wait_for_timeout(200)
    assert page.is_visible("#n_wall"), "no wall box in the selection panel"
    page.fill("#n_wall", "30"); page.dispatch_event("#n_wall", "change"); settle(page)
    assert abs(state(page)["wall"]["Z-2"] - 30) < 1e-6
    assert abs(area(plan(page), "Z-2") - (180 ** 2 - 120 ** 2)) < 300
    assert abs(area(plan(page), "Z-3") - before) < 1                    # the others keep the stack's wall
    assert not page.errors, page.errors


def test_a_band_takes_its_own_wall_and_cut_shift_from_the_selection_panel(page):
    """Band lattice: a band selected in the 3D view shows its wall and its cut shift, and both reach the slicer."""
    use(page, name="cube", mode="bands")
    set_fields(page, [("p_nx", 3), ("p_ny", 3), ("p_nz", 3), ("p_ring_wall", 12)])
    settle(page)
    p = plan(page)
    assert p["counts"]["slices"] == 9 and p["counts"]["errors"] == 0, p["counts"]
    cut = next(s["label"] for s in p["slices"] if len(s["pieces"]) > 1)
    page.evaluate(f"() => window.__t.select('{cut}')"); page.wait_for_timeout(200)
    assert page.is_visible("#n_wall") and page.is_visible("#n_cut_shift")
    page.fill("#n_cut_shift", "5"); page.dispatch_event("#n_cut_shift", "change"); settle(page)
    assert abs(state(page)["cut_shift"][cut] - 5) < 1e-6
    page.evaluate(f"() => window.__t.select('{cut}')"); page.wait_for_timeout(200)
    page.fill("#n_wall", "20"); page.dispatch_event("#n_wall", "change"); settle(page)
    assert abs(state(page)["wall"][cut] - 20) < 1e-6
    assert plan(page)["counts"]["errors"] == 0
    assert not page.errors, page.errors


def test_a_seam_is_chosen_on_the_model_or_on_a_sheet_and_shows_on_both(page):
    """Asked for: to say where a folded model is cut apart. With the `put a seam` tool, a click on an edge of the model
    puts a seam there and a click on an edge of the net does the same; the edge under the pointer lights up in both
    views; a seam of the user's is marked on the model and on both panel edges it lies on; a click on it gives it back;
    a drag along an edge paints a seam, and turns nothing: in this tool the right button turns the view."""
    # the middle of an edge of one kind: on the model (facing the camera, nearest the middle of the view) and on a sheet
    on_model = EDGE_ON_MODEL
    on_sheet = """kind => { const K = new Map(__t.plan().edges3d.map(e => [e[0], e[1]]));
      const l = [...document.querySelectorAll('#sheets line.hit')].find(l => K.get(+l.dataset.k) === kind); l.scrollIntoView({block: 'center'});
      const b = l.getBoundingClientRect(); return {k: +l.dataset.k, x: b.left + b.width / 2, y: b.top + b.height / 2} }"""
    seen = """() => { const p = __t.plan(), n = k => p.edges3d.filter(e => e[1] === k).length;
      return {yours: __t.state().seams.length, chosen: n('chosen'), cut: n('chosen') + n('seam'), panels: p.slices.filter(s => s.group === 'F').length,
              marks: document.querySelectorAll('#sheets line.mine').length, lit: document.querySelectorAll('#sheets line.hov').length, hover: __t.seams().hover,
              tip: document.getElementById('seamtip').hidden ? '' : document.getElementById('seamtip').innerText} }"""
    top = lambda: page.evaluate("() => document.getElementById('v3d').scrollIntoView()")   # noqa: E731
    page.click('nav button[data-t="technique"]')
    page.click('#modes button[data-m="folded"]'); settle(page)
    set_fields(page, [("p_facet", 30)]); page.wait_for_timeout(600); settle(page)
    page.click("#fit")
    start = page.evaluate(seen)
    assert start["yours"] == start["chosen"] == start["marks"] == 0 and not page.is_visible("#seampanel")
    assert not page.evaluate("() => window.__t.seams().shown")               # no edge lines until they are asked for
    page.click('#tools button[data-tool="seam"]')
    assert page.is_visible("#seampanel") and page.evaluate("() => window.__t.seams().shown")
    assert not page.query_selector('[data-p="seams"] [data-seams="mode"]')    # one place to start it: the tool
    # on the model: the fold under the pointer lights up there and on its sheet, and says what a click does
    top(); e = page.evaluate(on_model, "fold"); page.mouse.move(e["x"], e["y"]); page.wait_for_timeout(200)
    s = page.evaluate(seen)
    assert s["hover"] == e["k"] and s["lit"] == 1 and "put a seam here" in s["tip"], s
    page.mouse.click(e["x"], e["y"]); page.wait_for_timeout(600); settle(page)
    s = page.evaluate(seen)
    assert s["yours"] == s["chosen"] == 1 and s["marks"] == 2, s            # a seam lies on two panel edges
    assert page.evaluate("k => window.__t.plan().edges3d.find(e => e[0] === k)[1]", e["k"]) == "chosen"
    assert s["cut"] - s["panels"] == start["cut"] - start["panels"]         # as many seams as before, per panel: one of the program's went
    # on a sheet: the same, and the edge lights up on the model
    f = page.evaluate(on_sheet, "fold"); page.mouse.move(f["x"], f["y"]); page.wait_for_timeout(200)
    s = page.evaluate(seen)
    assert s["hover"] == f["k"] and s["lit"] == 1 and "put a seam here" in s["tip"], s
    page.mouse.click(f["x"], f["y"]); page.wait_for_timeout(600); settle(page)
    s = page.evaluate(seen)
    assert s["yours"] == s["chosen"] == 2 and s["marks"] == 4, s
    # a click on a seam of the user's gives the edge back to the program
    top(); g = page.evaluate(on_model, "chosen"); page.mouse.move(g["x"], g["y"]); page.wait_for_timeout(200)
    s = page.evaluate(seen)
    assert s["lit"] == 2 and "your seam" in s["tip"], s
    page.mouse.click(g["x"], g["y"]); page.wait_for_timeout(600); settle(page)
    s = page.evaluate(seen)
    assert s["yours"] == s["chosen"] == 1 and s["marks"] == 2, s
    page.click('#seampanel [data-seams="clear"]'); page.wait_for_timeout(600); settle(page)
    assert page.evaluate(seen)["yours"] == 0 and page.evaluate(seen)["chosen"] == 0
    # a drag along a fold paints it: one seam, one slice, and the view did not turn; the right button turns it
    ends = """() => { const cam = __t.camera, V3 = cam.position.constructor, r = __t.canvas().getBoundingClientRect(), at = p => { const q = new V3(...p).project(cam); return [r.left + (q.x + 1) / 2 * r.width, r.top + (1 - q.y) / 2 * r.height] };
      for (const e of __t.plan().edges3d) { if (e[1] !== 'fold') continue; const to = new V3(...e[2]).sub(cam.position); if (new V3(...e[4]).dot(to) > -0.7 * to.length()) continue;
        const A = at(e[2]), B = at(e[3]), mid = [(A[0] + B[0]) / 2, (A[1] + B[1]) / 2]; if (Math.hypot(A[0] - B[0], A[1] - B[1]) > 40 && Math.hypot(mid[0] - r.left - r.width / 2, mid[1] - r.top - r.height / 2) < 120) return {A, B} } }"""
    eye = lambda: page.evaluate("() => window.__t.camera.position.toArray()")   # noqa: E731
    top(); d = page.evaluate(ends); was = eye()
    (ax, ay), (bx, by) = d["A"], d["B"]
    page.mouse.move(ax + (bx - ax) * 0.2, ay + (by - ay) * 0.2); page.mouse.down(); page.mouse.move(ax + (bx - ax) * 0.8, ay + (by - ay) * 0.8, steps=8); page.mouse.up()
    page.wait_for_timeout(600); settle(page)
    s = page.evaluate(seen)
    assert s["yours"] == s["chosen"] >= 1 and eye() == was, s
    page.mouse.move(ax, ay); page.mouse.down(button="right"); page.mouse.move(ax + 80, ay, steps=6); page.mouse.up(button="right")
    assert eye() != was
    page.keyboard.press("Escape")
    assert not page.is_visible("#seampanel") and not page.evaluate("() => window.__t.seams().shown")
    assert page.get_attribute('#tools button[data-tool=""]', "aria-pressed") == "true"


@pytest.mark.timeout(600)                         # ten slices of the egg: 166 s on a busy machine
def test_faces_are_selected_removed_and_stay_removed_when_the_faces_are_made_again(page):
    """Asked for: to keep only a part of a folded model (a mask from a head). With the `select faces` tool a click or a
    drag selects faces, `grow` and `connected` add to the selection, `remove` takes the faces off: they are not cut,
    and they stay off when the face size changes. A click on a removed face puts it back; undo puts back a remove."""
    here = """() => { const r = __t.canvas().getBoundingClientRect(), f = __t.faces(); let best = null;   // a point on a face, or on a removed one, nearest the middle of the view
      for (let x = r.left + 80; x < r.right - 80; x += 9) for (let y = r.top + 100; y < r.bottom - 120; y += 9) { const u = f.under(x, y); if (!u) continue;
        const d = Math.hypot(x - r.left - r.width / 2, y - r.top - r.height / 2), k = u.ghost !== undefined ? 'ghost' : 'face'; if (!best?.[k] || d < best[k].d) (best ||= {})[k] = {x, y, d, i: u[k]} }
      return best }"""
    seen = """() => { const p = __t.plan(), f = __t.faces(); return {faces: p.faces3d.f.length, off: p.faces3d.removed, places: (__t.state().removed || []).length, sel: f.selected.length, ghosts: f.ghosts,
      area: p.slices.filter(s => s.group === 'F').reduce((a, s) => a + s.pieces.reduce((b, c) => b + c.area, 0), 0), bar: document.getElementById('facebar').innerText, errors: p.errors} }"""
    tools = lambda: page.evaluate("() => [...document.querySelectorAll('#tools button')].filter(b => !b.hidden).map(b => b.dataset.tool)")   # noqa: E731
    eye = lambda: page.evaluate("() => window.__t.camera.position.toArray()")   # noqa: E731
    wait = lambda: (page.wait_for_timeout(600), settle(page))   # noqa: E731
    use(page, "egg", "folded"); assert tools() == ["", "seam", "face"]
    set_fields(page, [("p_facet", 30)]); wait(); page.click("#fit")
    page.evaluate("() => document.getElementById('v3d').scrollIntoView()")
    whole = page.evaluate(seen)
    assert whole["off"] == whole["places"] == 0 and not page.is_visible("#facebar")
    page.click('#tools button[data-tool="face"]')
    assert page.is_visible("#facebar") and page.evaluate("() => window.__t.faces().shown") and "none removed" in whole["bar"] + page.evaluate(seen)["bar"]
    # a click selects one face; grow adds the faces across its edges, but not across a seam of the user's; a drag
    # paints more, and does not turn the view
    p = page.evaluate(here)["face"]
    page.evaluate("i => { const F = __t.plan().faces3d, [a, b] = F.adj.find(e => e.includes(i)); __t.applyFix({seams: [F.f[a].filter(v => F.f[b].includes(v)).map(v => F.v[v])]}) }", p["i"]); wait()
    assert len(state(page)["seams"]) == 1 and page.evaluate(here)["face"]["i"] == p["i"]
    page.mouse.click(p["x"], p["y"])
    assert page.evaluate("() => window.__t.faces().selected") == [p["i"]]
    page.click('[data-faces="grow"]'); assert page.evaluate(seen)["sel"] == 3
    was = eye(); page.mouse.move(p["x"] - 70, p["y"] - 40); page.mouse.down(); page.mouse.move(p["x"] + 70, p["y"] + 40, steps=14); page.mouse.up()
    n = page.evaluate(seen)["sel"]; assert n > 3 and eye() == was, n
    page.click('[data-faces="remove"]'); wait()
    s = page.evaluate(seen)
    assert s["faces"] == whole["faces"] - n and s["off"] == s["places"] == s["ghosts"] == n and s["sel"] == 0 and f"{n} removed" in s["bar"], s
    assert s["area"] < whole["area"] and not s["errors"]
    # the seam was on an edge of a face that went: it went with it, and nothing says a seam was lost
    assert state(page)["seams"] == [] and "on no edge" not in page.inner_text("#seam_n")
    # the faces made again at another size: the same places are off, without a click
    set_fields(page, [("p_facet", 20)]); wait()
    t = page.evaluate(seen)
    assert t["places"] == n and t["off"] > 0 and abs(t["area"] - s["area"]) < 0.15 * s["area"], (s, t)
    # a click on a removed face puts that place back; the button puts all back
    page.evaluate("() => document.getElementById('v3d').scrollIntoView()")
    g = page.evaluate(here)["ghost"]; page.mouse.click(g["x"], g["y"]); wait()
    assert page.evaluate(seen)["places"] == n - 1
    page.click('#facebar [data-faces="back"]'); wait()
    back = page.evaluate(seen); assert back["places"] == back["off"] == back["ghosts"] == 0, back
    # connected with no seam of the user's in the way takes every face: an error, nothing to cut, and undo brings them back
    p = page.evaluate(here)["face"]; page.mouse.click(p["x"], p["y"]); page.click('[data-faces="connected"]')
    assert page.evaluate(seen)["sel"] == back["faces"]
    page.click('[data-faces="remove"]'); wait()
    gone = page.evaluate(seen); assert gone["faces"] == 0 and any("every face" in e for e in gone["errors"]) and gone["ghosts"] == back["faces"], gone
    page.click("#undo"); wait()
    assert page.evaluate(seen)["faces"] == back["faces"] and page.evaluate(seen)["places"] == 0
    page.keyboard.press("Escape")
    assert not page.is_visible("#facebar") and page.get_attribute('#tools button[data-tool=""]', "aria-pressed") == "true"


def test_selected_faces_are_merged_into_one_flat_face_and_unmerged(page):
    """Asked for: to turn a normal model into a lamp, faces are merged by hand, with the selection the remove button
    uses. `merge` makes the selected faces one flat face, kept when the faces are made again; `unmerge` takes the
    merged face under the selection back; a paper window then closes the one window the flat face has."""
    here = """() => { const r = __t.canvas().getBoundingClientRect(), f = __t.faces(); let best = null;   // a point on a face nearest the middle of the view
      for (let x = r.left + 80; x < r.right - 80; x += 9) for (let y = r.top + 100; y < r.bottom - 120; y += 9) { const u = f.under(x, y); if (u?.face === undefined) continue;
        const d = Math.hypot(x - r.left - r.width / 2, y - r.top - r.height / 2); if (!best || d < best.d) best = {x, y, d, i: u.face} }
      return best }"""
    seen = """() => { const p = __t.plan(), m = p.faces3d.merged; return {faces: m.length, flat: m.filter(g => g >= 0).length, groups: (__t.state().merged || []).length,
      sel: __t.faces().selected.length, on: Object.fromEntries(['merge', 'unmerge'].map(k => [k, !document.querySelector(`#facebar [data-faces="${k}"]`).disabled])),
      windows: p.slices.filter(s => s.label.startsWith('W-')).length, warnings: p.slices.flatMap(s => s.warnings).filter(w => w.includes('merged'))} }"""
    wait = lambda: (page.wait_for_timeout(600), settle(page))   # noqa: E731
    use(page, "egg", "folded")
    set_fields(page, [("p_facet", 30)]); wait(); page.click("#fit")
    page.evaluate("() => document.getElementById('v3d').scrollIntoView()")
    page.click('#tools button[data-tool="face"]')
    whole = page.evaluate(seen)
    assert whole["flat"] == whole["groups"] == 0 and whole["on"] == {"merge": False, "unmerge": False}
    p = page.evaluate(here); page.mouse.click(p["x"], p["y"])
    assert page.evaluate(seen)["on"] == {"merge": False, "unmerge": False}        # one face: nothing to merge
    page.click('[data-faces="grow"]'); n = page.evaluate(seen)["sel"]; assert n == 4
    page.click('[data-faces="merge"]'); wait()
    s = page.evaluate(seen)
    assert s["groups"] == 1 and 2 <= s["flat"] <= n and s["faces"] <= whole["faces"] and not s["warnings"], s   # four faces round no inner corner stay four
    assert "1 merged face" in page.inner_text('.f[data-p="merged"]')
    # made again at another face size: the same place is flat, without a click
    set_fields(page, [("p_facet", 22)]); wait()
    t = page.evaluate(seen); assert t["groups"] == 1 and t["flat"] >= 2 and not t["warnings"], t
    # closed with paper: every window has its paper part, on sheets of paper
    set_fields(page, [("p_window", 0.6), ("p_window_fill", "paper")]); wait()
    w = page.evaluate(seen); stock = plan(page)["sheet_stock"]
    assert w["windows"] > 0 and "paper" in stock and "" in stock and "paper" in page.inner_text("#sheets .sheet .t")
    assert page.is_visible("#p_paper_color") and state(page)["paper_through"] == 60
    # a click on the flat face and unmerge: the faces are their own again
    page.evaluate("() => document.getElementById('v3d').scrollIntoView()")
    q = page.evaluate("""() => { const r = __t.canvas().getBoundingClientRect(), f = __t.faces(), m = __t.plan().faces3d.merged;
      for (let x = r.left + 80; x < r.right - 80; x += 7) for (let y = r.top + 100; y < r.bottom - 120; y += 7) { const u = f.under(x, y); if (u?.face !== undefined && m[u.face] >= 0) return {x, y} }
      return null }""")
    assert q, "the merged face is not in view"
    page.mouse.click(q["x"], q["y"]); assert page.evaluate(seen)["on"]["unmerge"]
    page.click('[data-faces="unmerge"]'); wait()
    back = page.evaluate(seen); assert back["groups"] == back["flat"] == 0, back
    page.click("#undo"); wait(); assert page.evaluate(seen)["groups"] == 1
    page.keyboard.press("Escape")


def test_a_merge_the_faces_cannot_take_says_it_was_not_made(page):
    """Bug 091: on the cow, faces merged round a leg were refused by the slicer (they turn more than a quarter turn) and
    the 3D view stayed as it was, while the merged faces row said "1 merged face". The rows count what the plan made:
    the refused group is "not made", in the bar beside the merge button too, and the warning says why."""
    wait = lambda: (page.wait_for_timeout(600), settle(page))   # noqa: E731
    said = lambda: page.evaluate("() => [...document.querySelectorAll('.face_merged, #face_unmade')].map(e => e.textContent)")   # noqa: E731  the row, the bar
    use(page, "egg", "folded")
    set_fields(page, [("p_facet", 30)]); wait(); page.click("#fit")
    page.evaluate("() => document.getElementById('v3d').scrollIntoView()")
    page.click('#tools button[data-tool="face"]')
    p = page.evaluate("""() => { const r = __t.canvas().getBoundingClientRect(), f = __t.faces();
      for (let x = r.left + r.width / 2 - 60; x < r.right; x += 9) { const u = f.under(x, r.top + r.height / 2); if (u?.face !== undefined) return {x, y: r.top + r.height / 2} } }""")
    page.mouse.click(p["x"], p["y"]); page.click('[data-faces="connected"]')   # every face: no one flat face holds them
    page.click('[data-faces="merge"]'); wait()
    assert said() == ["none merged · 1 not made: see the warning", "1 merge not made: see the warning"], said()
    assert state(page)["merged"] and plan(page)["faces3d"]["unmade"] == 1
    assert any("left as they are" in w for s in plan(page)["slices"] for w in s["warnings"])
    page.click("#undo"); wait()
    assert said() == ["none merged", ""]                    # nothing in the bar while every merge is made
    page.keyboard.press("Escape")


def test_a_paper_part_and_its_window_select_each_other(page):
    """Asked for (review of paper lamps): no number on the frame says where a paper goes, so the 3D view does. A click
    on a paper part on the sheet selects its panel and hatches its window there; a click on a window's paper in the 3D
    view selects its paper part."""
    marked = "() => __t.parts().flatMap(m => m.userData.pane ? m.userData.pane.geometry.groups.filter(g => g.materialIndex === 1).map(() => m.userData.slice) : [])"
    use(page, "paper_lamp")
    page.click('nav button[data-t="technique"]')
    w = page.evaluate("() => __t.plan().slices.find(s => s.label.startsWith('W-')).label")
    page.evaluate("l => [...document.querySelectorAll('#sheets path[data-label]')].find(e => e.dataset.label.startsWith(l)).dispatchEvent(new MouseEvent('click', {bubbles: true}))", w)
    on = page.evaluate(marked)
    assert len(on) == 1 and on[0].startswith("P-") and f"selected {w}" in page.text_content("#status")
    assert page.evaluate("() => window.__t.state && document.querySelectorAll('#sheets path.hl').length") >= 1
    # the other way: the middle of the nearest window that faces the camera, clicked in the 3D view
    page.evaluate("() => document.getElementById('v3d').scrollIntoView()"); page.click("#fit"); still(page)
    xy = page.evaluate("""async () => { const THREE = await import('three'), cam = __t.camera, r = __t.canvas().getBoundingClientRect(); let best = null;
      for (const m of __t.parts()) { const p = m.userData.pane; if (!p) continue; const pos = p.geometry.attributes.position; p.updateMatrixWorld();
        p.userData.ranges.forEach(([o, n], j) => { const c = new THREE.Vector3(), a = new THREE.Vector3(), b = new THREE.Vector3(), d = new THREE.Vector3(), nrm = new THREE.Vector3();
          for (let i = o; i < o + n; i++) c.add(a.fromBufferAttribute(pos, i)); c.divideScalar(n).applyMatrix4(p.matrixWorld);
          a.fromBufferAttribute(pos, o).applyMatrix4(p.matrixWorld); b.fromBufferAttribute(pos, o + 1).applyMatrix4(p.matrixWorld); d.fromBufferAttribute(pos, o + 2).applyMatrix4(p.matrixWorld);
          nrm.crossVectors(b.clone().sub(a), d.clone().sub(a)).normalize(); const face = Math.abs(nrm.dot(cam.position.clone().sub(c).normalize()));
          const dist = c.distanceTo(cam.position); if (face > 0.7 && (!best || dist < best.dist)) { const s = c.clone().project(cam); best = {face, dist, label: p.userData.labels[j], x: r.left + (s.x + 1) / 2 * r.width, y: r.top + (1 - s.y) / 2 * r.height} } }) }
      return best }""")
    page.mouse.click(xy["x"], xy["y"]); page.wait_for_timeout(300)
    assert xy["label"] and f"selected {xy['label']}" in page.text_content("#status"), (xy, page.text_content("#status"))
    assert len(page.evaluate(marked)) == 1
    page.keyboard.press("Escape"); page.mouse.click(5, 5)

@pytest.mark.timeout(900)
def test_slices_take_a_material_of_their_own(page):
    """A slice's panel has its material: a click and a ctrl-click pick two layers, and both turn to acrylic at once, on a
    sheet of their own. A leather layer goes to the nearest thickness leather is sold in, and back to the job's stock with
    its material. The whole direction is one button, the lists name each material and weigh it as what it is, and a
    machine that cuts no acrylic takes it off again."""
    use(page, "cube", "stacked")
    page.evaluate("() => __t.applyFix({distribution: 'count', count: 4, connect: 'none', thickness: 5, material: 'plywood', machine: 'co2'})")
    settle(page)
    spot = """l => { const c = __t.canvas().getBoundingClientRect();
        for (let y = c.top + 20; y < c.bottom - 20; y += 3) for (let x = c.left + 20; x < c.right - 20; x += 6) if (__t.pickAt(x, y) === l) return [x, y] }"""
    still(page)
    page.mouse.click(*page.evaluate(spot, "Z-2"))
    page.keyboard.down("Control"); page.mouse.click(*page.evaluate(spot, "Z-3")); page.keyboard.up("Control")
    assert "2 slices: Z-2, Z-3" in page.text_content("#sel") and page.query_selector("#n_offset") is None   # a move is for one slice
    page.select_option("#s_stock", "acrylic"); settle(page)
    assert state(page)["stock"] == {"Z-2": "acrylic", "Z-3": "acrylic"} and "2 slices" in page.text_content("#sel")
    p = plan(page)
    assert sorted(set(p["sheet_stock"])) == ["", "acrylic"] and "5 mm acrylic" in page.text_content("#sheets"), p["sheet_stock"]
    assert "acrylic" in page.text_content("#parts") and "2 materials" in page.text_content("#weight")
    w = page.text_content("#weight")                                     # 2 × 180 × 180 × 5 mm = 324 cm³ of each, at 0.68 and 1.19 g/cm³
    assert "5 mm plywood: 2 part(s) · 220 g" in w and "5 mm acrylic: 2 part(s) · 386 g" in w and "606 g" in w, w

    page.evaluate("() => __t.select('Z-1')")
    page.select_option("#s_stock", "leather"); settle(page)
    assert state(page)["thick"] == {"Z-1": 3, "Z-2": 5, "Z-3": 5} and state(page)["stock"]["Z-1"] == "leather"   # no leather of 5 mm is sold
    page.select_option("#s_stock", "plywood"); settle(page)
    assert "Z-1" not in state(page)["stock"] and "Z-1" not in (state(page).get("thick") or {})
    page.click("#s_all")
    assert "4 slices" in page.text_content("#sel")
    page.click("#s_reset"); settle(page)
    assert not state(page).get("stock") and set(plan(page)["sheet_stock"]) == {""}
    page.evaluate("() => __t.select('Z-1')")
    page.select_option("#s_stock", "leather"); settle(page)
    page.click('nav button[data-t="sheet"]')
    page.click('#kind [data-kind="router"]'); settle(page)
    assert not state(page).get("stock") and not state(page).get("thick") and "leather" not in page.inner_html("#sel")   # a router cuts no leather


@pytest.mark.timeout(600)
def test_a_back_plate_of_another_material_stays_as_thick_as_the_technique_says(page):
    use(page, "bonsai")
    page.evaluate("() => { __t.applyFix({plate_thickness: 6, material: 'plywood', machine: 'co2'}) }"); settle(page)
    page.evaluate("() => __t.select('W-1')")
    assert page.query_selector("#n_thick") is None and "6 mm" in page.text_content("#sel")
    page.select_option("#s_stock", "acrylic"); settle(page)
    plate = next(s for s in plan(page)["slices"] if s["label"] == "W-1")
    assert (plate["stock"], plate["thickness"]) == ("acrylic", 6) and "W-1" not in (state(page).get("thick") or {})
    page.evaluate("() => { __t.state().stock = {'W-1': 'constructor'}; __t.applyFix({plate_thickness: 5}) }"); settle(page)   # a stranger's project can say anything
    assert page.evaluate("() => __t.parts().length") > 5 and "constructor" in page.text_content("#sheets")


@pytest.mark.timeout(600)
def test_the_materials_example_opens_with_ten_materials(page):
    use(page, "materials")
    p = plan(page)
    assert len(state(page)["stock"]) == 9 and len({s or p["params"]["material"] for s in p["sheet_stock"]}) == 10, p["sheet_stock"]
    assert p["counts"]["errors"] == p["counts"]["warnings"] == 0
