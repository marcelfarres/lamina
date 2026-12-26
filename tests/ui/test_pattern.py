"""The pattern pop-up (lamina3d/web/static/js/pattern.js): a pattern grown and drawn in the page, and its relief handed to the
upload box as a closed solid."""
import base64
import json
from collections import Counter

import numpy as np
import pytest

from .helpers import plan, settle, state

pytestmark = pytest.mark.timeout(600)
LOGO = """() => { const c = document.createElement('canvas'); c.width = c.height = 100; const x = c.getContext('2d');
    x.fillStyle = '#fff'; x.fillRect(0, 0, 100, 100); x.fillStyle = '#111'; x.fillRect(25, 25, 50, 50); return c.toDataURL().split(',')[1] }"""


@pytest.fixture
def popup(page):
    """The pop-up open from its row on the Model tab, on a pattern of its own; nothing of it left for the next test."""
    page.click('nav button[data-t="model"]')
    page.evaluate("() => __t.pattern.forget()")
    page.click("#patopen")
    page.wait_for_selector("#patdlg[open]")
    yield page
    page.evaluate("() => document.getElementById('patdlg').close()")
    page.wait_for_function("() => !document.getElementById('patdlg').open")
    page.wait_for_timeout(100)                            # the close event, which keeps the work, comes after
    page.evaluate("() => __t.pattern.forget()")
    assert not page.errors, page.errors


def grow(page, start="mazes", seed=3, steps=3000):
    page.evaluate("([s, n, k]) => { __t.pattern.reset(s, n); __t.pattern.grow(k) }", [start, seed, steps])
    return ink(page)


def slice_warnings(page):                                 # the plan's own list misses what is said about one part
    return plan(page)["warnings"] + [f'{s["label"]}: {w}' for s in plan(page)["slices"] for w in s.get("warnings", [])]


def ink(page):
    return np.array(page.evaluate("() => __t.pattern.ink()")) > 0.5


def click_wall(page, x, y):
    page.mouse.click(*page.evaluate("p => __t.pattern.screen(...p)", [x, y]))


def real_depth(page):
    """The depth the pop-up says the relief reaches, once it has drawn the settings in use."""
    want = page.evaluate("() => __t.pattern.relief().real.toFixed(1)")
    page.wait_for_function("w => document.getElementById('pt_real').textContent.includes(`reaches ${w} mm`)", arg=want)
    return float(want)


def open_edges(stl):
    """The directed edges of a binary STL that do not meet their reverse exactly once: none on a closed solid whose
    triangles all face the same way."""
    n = int.from_bytes(stl[80:84], "little")
    assert len(stl) == 84 + 50 * n
    tri = np.frombuffer(stl, np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]), offset=84)["v"]
    _, idx = np.unique(tri.reshape(-1, 3), axis=0, return_inverse=True)
    f = idx.reshape(-1, 3)
    e = Counter(map(tuple, np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]]).tolist()))
    return [k for k, c in e.items() if c != 1 or e.get(k[::-1]) != 1], tri


@pytest.mark.parametrize("start", ["fingerprints", "mazes", "spots", "coral"])
def test_a_preset_grows_a_pattern_and_the_seed_repeats_it(popup, start):
    a = grow(popup, start)
    assert 0.05 < a.mean() < 0.95, a.mean()               # neither empty nor full
    assert np.array_equal(a, grow(popup, start))          # the same seed: the same pattern
    assert not np.array_equal(a, grow(popup, start, seed=4))


def test_picking_a_preset_grows_it_on_screen(popup):
    popup.select_option("#pt_start", "zebra")
    popup.wait_for_function("() => __t.pattern.ink().filter(a => a > .5).length > 3000", timeout=60_000)
    assert "pause" in popup.text_content("#pt_run")
    popup.click("#pt_run")
    a = ink(popup)
    popup.wait_for_timeout(300)
    assert np.array_equal(a, ink(popup))                  # paused: it stands still


@pytest.mark.parametrize("start", ["dunes", "waves", "ripples"])
def test_a_smooth_start_repeats_without_a_seam_and_stays_smooth(popup, start):
    popup.select_option("#pt_start", start)
    n = popup.evaluate("() => __t.pattern.N")
    t = np.array(popup.evaluate("() => __t.pattern.ink()")).reshape(n, n)
    assert t.min() == 0 and t.max() == 1
    inside = max(np.abs(np.diff(t, axis=0)).max(), np.abs(np.diff(t, axis=1)).max())
    assert max(np.abs(t[0] - t[-1]).max(), np.abs(t[:, 0] - t[:, -1]).max()) <= inside * 1.05
    z = np.array(popup.evaluate("() => __t.pattern.relief().z"))    # a transition makes no two flat levels of it
    u = (z - z.min()) / np.ptp(z)
    assert ((u > 0.2) & (u < 0.8)).mean() > 0.3


def test_a_drawn_line_confines_the_pattern_and_undo_takes_it_back(popup):
    before, app = grow(popup), state(popup)
    popup.click('[data-tool="line"]')
    click_wall(popup, 60, 200)
    click_wall(popup, 320, 200)
    popup.fill("#pt_brush", "40")                          # the width at the point just added
    pts = popup.evaluate("() => __t.pattern.shapes()[0].pts")
    assert [round(p[2]) for p in pts] == [12, 40]
    popup.keyboard.press("Enter")
    popup.evaluate("() => __t.pattern.grow(2000)")
    after, mask = ink(popup), np.array(popup.evaluate("() => __t.pattern.mask()")) > 0.5
    assert not np.array_equal(before, after)
    assert after.any() and not (after & ~mask).any()       # it lives along the line and nowhere else
    for _ in range(3):                                     # two points and a width: Ctrl+Z, also with a slider in focus
        popup.keyboard.press("Control+z")
    assert popup.evaluate("() => __t.pattern.shapes()") == [] and np.array_equal(before, ink(popup))
    popup.wait_for_timeout(700)
    assert state(popup) == app                             # the keys never reached the settings behind the pop-up


def test_undo_brings_back_the_pattern_before_a_new_start(popup):
    before = grow(popup, "mazes")
    popup.select_option("#pt_start", "dunes")
    assert popup.is_disabled("#pt_run") and not np.array_equal(before, ink(popup))
    popup.click("#pt_undo")
    assert popup.input_value("#pt_start") == "mazes" and not popup.is_disabled("#pt_run")
    assert np.array_equal(before, ink(popup))


def test_disturb_and_erase_draw_on_a_paused_pattern(popup):
    before = grow(popup)
    x, y = popup.evaluate("() => __t.pattern.screen(200, 200)")
    for tool, more in (("disturb", True), ("erase", False)):
        popup.click(f'[data-tool="{tool}"]')
        popup.mouse.move(x - 60, y); popup.mouse.down(); popup.mouse.move(x + 60, y); popup.mouse.up()
        after = ink(popup)
        assert (after.sum() > before.sum()) == more
        popup.click("#pt_undo")
        assert np.array_equal(before, ink(popup))


def test_connect_keeps_the_largest_piece_across_the_tile_edges(popup):
    n = popup.evaluate("() => __t.pattern.N")
    v = np.zeros((n, n)); v[50:60, :30] = v[50:60, -30:] = 1       # one piece, over the left and right edges
    v[100:120, 60:100] = 1                                          # smaller than it, larger than each half
    popup.evaluate("a => { __t.pattern.pause(); __t.pattern.setV(a) }", v.ravel().tolist())
    assert ink(popup).sum() == 600 + 800
    v[100:120, 60:100] = 0; v[100:110, 60:110] = 1
    popup.evaluate("a => __t.pattern.setV(a)", v.ravel().tolist())
    popup.select_option("#pt_connect", "ink")
    kept = ink(popup).reshape(n, n)
    assert kept[50:60].sum() == 600 and kept.sum() == 600


def test_a_wide_transition_makes_the_relief_lower_and_says_so(popup):
    grow(popup)
    popup.fill("#pt_transition", "5")
    sharp = real_depth(popup)
    popup.fill("#pt_transition", "60")
    flat = real_depth(popup)
    assert sharp > 55 and flat < 0.7 * sharp, (sharp, flat)


def test_the_transition_is_the_rise_from_10_to_90_percent(popup):
    n = popup.evaluate("() => __t.pattern.N")
    v = np.zeros((n, n)); v[:, n // 4:3 * n // 4] = 1               # one wide stripe: an edge with room on both sides
    popup.evaluate("a => { __t.pattern.reset('mazes', 1); __t.pattern.setV(a) }", v.ravel().tolist())
    popup.fill("#pt_transition", "30")
    r = popup.evaluate("() => __t.pattern.relief()")
    row = np.array(r["z"]).reshape(r["ny"], r["nx"])[r["ny"] // 2]
    u = (row - row.min()) / np.ptp(row)
    up = u[:np.argmax(u > 0.99) + 1]                                # the first edge, from paper to ink
    x = np.arange(len(up)) * r["dx"]
    assert abs(np.interp(0.9, up, x) - np.interp(0.1, up, x) - 30) < 1.5


def test_use_this_pattern_loads_an_upright_closed_solid_of_the_asked_size(popup, tmp_path):
    grow(popup)
    popup.fill("#pt_width", "300"); popup.fill("#pt_height", "180"); popup.fill("#pt_depth", "20"); popup.fill("#pt_back", "15")
    logo = tmp_path / "logo.png"
    logo.write_bytes(base64.b64decode(popup.evaluate(LOGO)))
    before = ink(popup)
    popup.set_input_files("#pt_file", str(logo))
    popup.wait_for_function("() => __t.pattern.image()")
    assert np.array_equal(before, ink(popup))                       # the logo lies on the wall, it does not repeat with the tile
    r = popup.evaluate("() => __t.pattern.relief()")
    z = np.array(r["z"]).reshape(r["ny"], r["nx"])
    assert max(z.shape) == 241
    assert z[r["ny"] // 2, r["nx"] // 2] > z.max() - 0.1            # its dark square, in the middle: full height
    deep, shown = real_depth(popup), popup.evaluate("() => __t.pattern.settings()")
    popup.click("#pt_use")
    settle(popup)
    assert not popup.evaluate("() => document.getElementById('patdlg').open")
    w, thick, h = plan(popup)["bbox"]                                # upright, as it hangs on the wall
    assert [w, h] == pytest.approx([300, 180], abs=0.05) and thick == pytest.approx(15 + deep, abs=0.1)
    s = state(popup)
    assert (plan(popup)["mode"], s["back"], s["axis"], s["layout"], s["hold"]) == ("plaque", "+y", "x", "parallel", "rails")
    assert plan(popup)["counts"]["errors"] == 0 and plan(popup)["counts"]["warnings"] == 0, slice_warnings(popup)
    assert sum(q["group"] == "W" for q in plan(popup)["slices"]) >= 4 and s["rail_layers"] == 2      # it hangs on rails of two sheets: no plate as large as the wall
    assert (s["distribution"], s["thickness"], s["space"]) == ("distance", shown["thick"], 12)   # sliced as the pop-up showed them
    assert shown["every"] == shown["thick"] + 12                           # which opens with room for a screw between two slices
    # the bytes the page produced, from the upload box itself
    raw = base64.b64decode(popup.evaluate("""async () => { const u = new Uint8Array(await document.getElementById('file').files[0].arrayBuffer());
        let s = ''; for (let i = 0; i < u.length; i += 0x8000) s += String.fromCharCode(...u.subarray(i, i + 0x8000)); return btoa(s) }"""))
    leaks, tri = open_edges(raw)
    assert leaks == []
    a, b, c = tri[:, 0].astype(float), tri[:, 1].astype(float), tri[:, 2].astype(float)
    volume = np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6
    assert 300 * 180 * 15 < volume < 300 * 180 * 35                 # positive: every triangle faces out
    lo, hi = tri.reshape(-1, 3).min(0), tri.reshape(-1, 3).max(0)
    assert lo == pytest.approx([0, -(15 + deep), 0], abs=0.06) and hi == pytest.approx([300, 0, 180], abs=1e-3)   # the back at y = 0, the relief toward -y


def test_an_image_with_nothing_dark_is_refused_in_words(popup, tmp_path):
    blank = tmp_path / "blank.png"
    blank.write_bytes(base64.b64decode(popup.evaluate(LOGO.replace("'#111'", "'#fff'"))))
    popup.set_input_files("#pt_file", str(blank))
    popup.wait_for_function("() => /cannot be used/.test(document.getElementById('pt_hint').textContent)")
    assert popup.evaluate("() => __t.pattern.image()") is None


def test_the_pop_up_comes_back_after_a_reload_and_travels_with_the_project(popup):
    grow(popup, "coral")
    popup.click('[data-tool="line"]')
    click_wall(popup, 60, 200); click_wall(popup, 320, 260)
    popup.evaluate("() => __t.pattern.grow(1500)")
    popup.fill("#pt_width", "420"); popup.fill("#pt_transition", "9"); popup.fill("#pt_round", "18"); popup.uncheck("#pt_raised")
    look = lambda: (popup.evaluate("() => __t.pattern.settings()"), popup.evaluate("() => __t.pattern.shapes()"))
    want, drawn = look(), ink(popup)
    assert len(want[1]) == 1 and len(want[1][0]["pts"]) == 2
    assert want[0]["width"] == 420 and want[0]["transition"] == 9 and want[0]["round"] == 18 and want[0]["raised"] is False
    popup.click("#pt_cancel")
    popup.fill("#pname", "pattern test")
    popup.click("#psave2")                                          # the library's own save, read back from its store
    popup.wait_for_function("() => document.querySelector('#status').textContent.startsWith('saved pattern test')")
    file = popup.evaluate("() => __t.lib.inHand().file")
    saved = json.loads(popup.evaluate("f => import('/static/js/store.js').then(S => S.browserStore().read(f))", file))
    assert saved["pattern"]["width"] == 420 and "pattern" not in saved["state"]   # not a setting: no undo step, not in the slice request
    assert "pattern" not in popup.evaluate("() => __t.project()")   # a bug report without the model does not carry it

    popup.reload(); settle(popup)
    popup.click('nav button[data-t="model"]'); popup.click("#patopen"); popup.wait_for_selector("#patdlg[open]")
    assert look() == want and popup.input_value("#pt_width") == "420"
    assert (ink(popup) != drawn).mean() < 0.01                      # the tile is kept in 8 bits

    # a project file with a pattern brings its own; numbers out of range are held to their controls' limits
    other = json.loads(json.dumps(saved["pattern"])); other.update(id=1, width=250, tile=1e-9)
    popup.click("#pt_cancel")
    popup.evaluate("async p => (await import('/static/js/project.js')).openProjectText(JSON.stringify(p), 'test')", {**saved, "pattern": other})
    settle(popup)
    popup.click('nav button[data-t="model"]'); popup.click("#patopen"); popup.wait_for_selector("#patdlg[open]")
    got = popup.evaluate("() => __t.pattern.settings()")
    assert got["width"] == 250 and got["tile"] == 20
    popup.evaluate("async f => { const b = (await import('/static/js/store.js')).browserStore(), e = (await b.list()).find(e => e.file === f); await b.removeIf(f, e) }", file)
    popup.evaluate("() => { __t.state().project = '' }")


def test_the_help_shows_over_the_pop_up(popup):
    """The help box was drawn under an open dialog: a dialog is above everything that is not in it."""
    popup.hover('[data-tool="line"]')
    assert popup.evaluate("""() => { const t = document.getElementById('tip'), r = t.getBoundingClientRect(); t.style.pointerEvents = 'auto';
        const on = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2) === t; t.style.pointerEvents = ''; return !t.hidden && on }""")
    missing = popup.evaluate("""() => [...document.querySelectorAll('#patdlg button, #patdlg select, #patdlg input:not([type=file])')]
        .filter(e => !e.closest('[data-tip]') && !e.closest('label')?.querySelector('[data-tip]')).map(e => e.id || e.outerHTML)""")
    assert missing == []


def test_on_a_low_window_the_button_that_uses_the_pattern_stays_in_sight(popup):
    """A laptop window 760 px high scrolls the pop-up. Its bottom row (cancel, use this pattern) was then under the fold."""
    size = popup.viewport_size
    popup.set_viewport_size({"width": 1100, "height": 760})
    try:
        box, high = popup.locator("#pt_use").bounding_box(), popup.evaluate("() => innerHeight")
        assert box["y"] >= 0 and box["y"] + box["height"] <= high, (box, high)
        popup.evaluate("() => { const d = document.getElementById('patdlg'); d.scrollTop = d.scrollHeight }")
        low = popup.locator("#pt_fins").bounding_box()                  # the last control above the row: reachable, not under it
        assert low["y"] + low["height"] <= popup.locator("#pt_use").bounding_box()["y"] + 1
        popup.evaluate("() => { document.getElementById('patdlg').scrollTop = 0 }")
        popup.focus("#pt_every"); popup.keyboard.press("Tab")           # the keyboard brings the next control into view: clear of the row, not behind it
        bar, dlg = popup.locator("#patdlg .row").bounding_box(), popup.locator("#patdlg").bounding_box()
        box = popup.locator("#pt_thick").bounding_box()
        assert popup.evaluate("() => document.activeElement.id") == "pt_thick" and box["y"] + box["height"] <= bar["y"], (box, bar)
        assert dlg["y"] + dlg["height"] - (bar["y"] + bar["height"]) <= 2, (bar, dlg)   # no strip of the page shows under the row
    finally:
        popup.set_viewport_size(size)


def test_a_paused_pattern_is_not_redrawn_until_something_changes(popup):
    """The pop-up redrew its canvas on every animation frame, also with nothing to show: a laptop fan for a still picture."""
    popup.evaluate("() => __t.pattern.pause()")
    popup.wait_for_timeout(400)
    before = popup.evaluate("() => __t.pattern.draws()")
    popup.wait_for_timeout(1500)
    idle = popup.evaluate("() => __t.pattern.draws()") - before
    assert idle <= 5, idle                                           # was about 90 in 1.5 s
    popup.click("#pt_run")
    popup.wait_for_timeout(600)
    assert popup.evaluate("() => __t.pattern.draws()") - before - idle > idle   # growing, it follows the screen (no rate: a busy machine draws slowly)
    popup.evaluate("() => __t.pattern.pause()")


@pytest.mark.parametrize("start", ["mazes", "fingerprints"])
def test_a_grown_pattern_at_the_opening_values_hangs_with_no_warnings(popup, start):
    """A slice that grazes the edge of an ink line ends in a tip a few mm long. Each one was a warning (10 on this maze):
    the hand-over trims them, as the bundled examples do, and the notes say how many."""
    grow(popup, start)
    popup.click("#pt_use")
    settle(popup)
    assert plan(popup)["counts"]["errors"] == 0 and plan(popup)["counts"]["warnings"] == 0, slice_warnings(popup)
    assert state(popup)["trim_thin"] is True and any("thin spot(s) trimmed" in n for n in plan(popup)["notes"])


def test_a_pattern_used_after_another_wall_starts_from_the_technique_s_own_settings(popup):
    """The page keeps a setting by name. After the wave wall (rails from a 6 mm sheet) a pattern wall had rails of two
    6 mm layers, 56 parts for 64: the hand-over starts from the technique's own values, as an example's preset does."""
    popup.evaluate("() => { document.getElementById('patdlg').close(); __t.openExample('wave_wall') }")
    popup.wait_for_timeout(500)
    settle(popup)
    assert state(popup)["plate_thickness"] == 6
    popup.click('nav button[data-t="model"]')
    popup.click("#patopen")
    popup.wait_for_selector("#patdlg[open]")
    grow(popup)
    popup.click("#pt_use")
    settle(popup)
    s, rails = state(popup), [q for q in plan(popup)["slices"] if q["group"] in "WP"]
    assert s["plate_thickness"] == 0 and rails and {q["thickness"] for q in rails} == {s["thickness"]}   # rails and spacers from the slices' own sheet
    assert plan(popup)["counts"]["errors"] == 0 and plan(popup)["counts"]["warnings"] == 0, slice_warnings(popup)


def test_smooth_rounds_the_shapes_a_lone_thin_line_goes_and_a_wide_one_stays(popup):
    """Smooth rounds the shapes and keeps as much ink as before: it is not the slope (that is the transition), and a
    pattern never fades away under it (a plain cut at 0.5 removed a whole maze at 30 mm)."""
    n = popup.evaluate("() => __t.pattern.N")
    v = np.zeros((n, n)); v[:, 20:60] = 1; v[:, 120:125] = 1          # one tile is 400 mm: a line 83 mm wide and one 10 mm wide
    popup.evaluate("a => { __t.pattern.reset('mazes', 1); __t.pattern.setV(a) }", v.ravel().tolist())
    row = lambda: np.array(popup.evaluate("() => __t.pattern.ink()")).reshape(n, n)[n // 2] > 0.5   # noqa: E731
    assert popup.evaluate("() => __t.pattern.settings().round") == 0 and np.array_equal(row(), v[0] > 0.5)   # 0: as it grew
    popup.fill("#pt_transition", "5")
    sharp = popup.evaluate("() => __t.pattern.relief().real")
    popup.fill("#pt_round", "20")
    after = row()
    assert not after[110:135].any()                                  # the 10 mm line is narrower than 20 mm: gone
    assert abs(int(after.sum()) - 45) <= 2                           # as much ink as before: the wide line took it
    assert popup.evaluate("() => __t.pattern.relief().real") == pytest.approx(sharp, abs=0.5)   # and the relief its depth: smooth is not the slope
    assert popup.text_content("#pt_round_v") == "20"
    popup.fill("#pt_round", "0")
    grow(popup)
    share = lambda: float((np.array(popup.evaluate("() => __t.pattern.ink()")) > 0.5).mean())   # noqa: E731
    grown = share()
    popup.fill("#pt_round", "30")
    assert abs(share() - grown) < 0.02 and popup.evaluate("() => __t.pattern.relief().real") > 30   # a maze at 30 mm is still a maze


def test_the_cut_through_the_wall_follows_the_depth(popup):
    """The cut is drawn true to scale: twice the depth, about twice the height of the wood above the slab."""
    grow(popup)
    high = """() => { const c = document.getElementById('pt_cut'), d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
        let top = c.height; for (let y = 0; y < c.height; y++) for (let x = 0; x < c.width; x++) if (d[(y * c.width + x) * 4] > 150) { top = Math.min(top, y); break }
        return c.height - top }"""
    popup.fill("#pt_back", "10"); popup.fill("#pt_depth", "20"); popup.wait_for_timeout(500)
    low = popup.evaluate(high)
    popup.fill("#pt_depth", "50"); popup.wait_for_timeout(500)
    assert popup.evaluate(high) == pytest.approx(low * 60 / 30, rel=0.12) and low > 15
    assert "true to scale" in popup.text_content("#pt_cut_h")


GREYS = """() => { const c = document.getElementById('pt_cv'), d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; let n = 0, mid = 0, ink = 0;
    for (let i = 0; i < d.length; i += 4) { if (d[i] !== d[i + 1] || d[i] !== d[i + 2]) continue; n++; if (d[i] < 30) ink++; else if (d[i] < 225) mid++ }
    return [mid / n, ink / n] }"""


def test_on_a_dense_screen_the_pattern_has_the_screen_s_own_pixels_and_a_thin_edge(server, browser):
    """The pattern was a picture of one tile (192 px), cut to black and white and then stretched to the screen: its edge
    was a staircase with a grey border, wider when smooth was high. And each canvas had one px for a CSS px, so a 2x
    screen stretched it once more. Now the tile is read at the screen's px and cut after that."""
    pg = browser.new_page(viewport={"width": 1500, "height": 950}, device_scale_factor=2)
    pg.errors = []
    pg.on("pageerror", lambda e: pg.errors.append(str(e)))
    try:
        pg.goto(server); settle(pg)
        pg.click('nav button[data-t="model"]'); pg.click("#patopen"); pg.wait_for_selector("#patdlg[open]")
        grow(pg); pg.fill("#pt_tile", "800")

        def greys():
            pg.evaluate("() => __t.pattern.grow(0)")              # draws now
            return pg.evaluate(GREYS)
        mid, dark = greys()
        assert mid < 0.02 and 0.2 < dark < 0.8, (mid, dark)        # in-between greys only along the outline
        pg.fill("#pt_round", "40")
        soft, dark = greys()
        assert soft < 0.02 and 0.2 < dark < 0.8, (soft, dark)      # a smoothed pattern has as thin an edge
        sizes = pg.evaluate("() => ['pt_cv', 'pt_fins', 'pt_cut'].map(i => { const c = document.getElementById(i); return [c.width, c.clientWidth] })")
        assert all(w == 2 * cw for w, cw in sizes), sizes
        pg.click('[data-tool="line"]')                             # the pointer still lands where it is
        click_wall(pg, 60, 200); click_wall(pg, 320, 260)
        k = pg.evaluate("() => __t.pattern.N") / 800
        pts = np.array(pg.evaluate("() => __t.pattern.shapes()")[0]["pts"])[:, :2]
        assert np.abs(pts - np.array([[60, 200], [320, 260]]) * k).max() < 0.5, pts
        assert not pg.errors, pg.errors
    finally:
        pg.close()


def test_the_relief_s_edge_lies_where_the_pattern_has_it_and_no_transition_is_a_step(popup):
    """The relief was cut with a yes or no for each of its cells (2.5 mm on this wall) and then rounded by the transition:
    an edge at an angle to the cells came out as small stairs in the slices. And with no transition a grown pattern kept
    its grey shades as heights, soft slopes that no setting asked for."""
    n = popup.evaluate("() => __t.pattern.N")
    j, i = np.mgrid[:n, :n]
    v = 0.5 + 0.5 * np.sin(2 * np.pi * (i + 2 * j) / n)             # stripes at an angle, soft as a grown pattern is
    popup.evaluate("a => { __t.pattern.reset('mazes', 1); __t.pattern.setV(a) }", v.ravel().tolist())
    popup.fill("#pt_transition", "5")
    r = popup.evaluate("() => __t.pattern.relief()")
    z = np.array(r["z"]).reshape(r["ny"], r["nx"])
    mid, x = (z.min() + z.max()) / 2, np.arange(r["nx"]) * r["dx"]
    rows = range(4, 36)                                             # where this edge stays inside the wall (it is at 200 mm - 2 y)
    at = []
    for row in rows:                                                # where each row first passes the middle level, going down
        k = np.argmax((z[row, :-1] > mid) & (z[row, 1:] <= mid))
        at.append(np.interp(mid, [z[row, k + 1], z[row, k]], [x[k + 1], x[k]]))
    y = np.array(rows) * r["dx"]
    off = np.array(at) - np.polyval(np.polyfit(y, at, 1), y)
    assert abs(np.polyfit(y, at, 1)[0] + 2) < 0.01, np.polyfit(y, at, 1)     # the stripes' own angle
    assert np.abs(off).max() < 0.1, np.abs(off).max()               # a straight edge, to a tenth of a mm (the stairs: 0.7 mm)
    popup.fill("#pt_transition", "0")
    z = np.array(popup.evaluate("() => __t.pattern.relief().z"))
    between = np.mean((z > z.min() + 0.05 * np.ptp(z)) & (z < z.max() - 0.05 * np.ptp(z)))
    assert between < 0.1, between                                   # two levels: only the cells on an edge are in between
