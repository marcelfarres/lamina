"""The person's side of an AI assistant (lamina3d/web/static/js/assistant.js) in a real browser, with a real MCP client as the
assistant: pairing, its changes as they arrive, and the parts and points either side shows the other."""
import base64
import concurrent.futures
import contextlib
import json
import re

import pytest
import trimesh

from lamina3d.core import render
from serve import serve_app
from test_mcp import ask
from lamina3d.web import app as A
from .conftest import new_page
from .helpers import example, set_fields, settle, state

pytestmark = pytest.mark.timeout(600)


@pytest.fixture(scope="module")
def mcp():
    with serve_app({"LAMINA_MCP": "1", "LAMINA_OWN_FILES": "1"}, "lamina3d.web.mcp:app") as url:
        yield url


@pytest.fixture
def pg(mcp, browser):
    p = new_page(browser, mcp, "/#stacked/egg")
    yield p
    assert not p.errors, p.errors
    p.close()


def pair(pg, url):
    """The assistant connected from the box, the box closed: what calls a tool as the assistant and gives its text. In
    a thread of its own, as playwright's loop runs in this one."""
    pg.click("#assist"); pg.click("#as_go")
    pg.wait_for_selector("#as_code:not(:empty)")
    token = re.search(r"Bearer ([\w-]+)", pg.text_content("#as_code"))[1]
    pg.click("#assistbox [data-assist=close]")
    pool = concurrent.futures.ThreadPoolExecutor(1)

    def tell(name, /, **args):
        r = pool.submit(ask, url, token, name, args).result()
        assert not r.error, r.text
        return r.text
    return tell


def line(pg, holds):
    pg.wait_for_function("t => !assistline.hidden && assistline.innerText.includes(t)", arg=holds, timeout=60_000)
    return pg.inner_text("#assistline")


def marks(pg):
    return pg.evaluate("() => { const a = __t.assist(); return {sel: a.sel, points: a.points, pointed: a.pointed.map(m => m.name)} }")


def spot(pg, label):
    """A pixel of the canvas where a click hits this part."""
    at = pg.evaluate("""l => { const c = __t.canvas().getBoundingClientRect();
        for (let y = c.top + 70; y < c.bottom - 50; y += 4) for (let x = c.left + 170; x < c.right - 120; x += 4)
            if (__t.hitAt(x, y) === l && __t.hitAt(x + 3, y) === l && __t.hitAt(x - 3, y) === l) return [x, y] }""", label)
    assert at, label
    return at


def alt_click(pg, x, y):
    pg.keyboard.down("Alt"); pg.mouse.click(x, y); pg.keyboard.up("Alt")


def test_the_box_pairs_an_assistant_and_forgets_the_command(pg, mcp):
    asked = []
    pg.on("request", lambda r: "api/assistant" in r.url and asked.append(r.method))
    tool = pg.locator("#tools [data-tool=assist]")
    assert pg.is_visible("#assist") and not tool.is_visible()
    pg.click("#assist")
    assert "not connected" in pg.inner_text("#as_state") and pg.inner_text("#as_go") == "connect an assistant"
    pg.wait_for_timeout(2500)
    assert asked == []                                                     # nothing is made and nothing polled before a click says so
    pg.click("#as_go"); pg.wait_for_selector("#as_code:not(:empty)")
    command = pg.inner_text("#as_code")
    assert command.startswith(f"claude mcp add --transport http lamina {mcp}/mcp --header") and "waiting" in pg.inner_text("#as_state")
    assert pg.text_content("#as_url") == f"{mcp}/mcp" and tool.is_visible()
    pg.fill("#as_brief", "a lamp for a child's room"); pg.click("#as_title"); settle(pg)
    token = command.split("Bearer ")[1].strip('"')
    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        assert "a lamp for a child's room" in pool.submit(ask, mcp, token, "get_state", {}).result().text
    pg.wait_for_function("() => /connected, last call \\d+ s ago/.test(as_state.innerText)", timeout=10_000)
    pg.click("#assistbox [data-assist=close]"); pg.click("#assist")
    assert pg.is_hidden("#as_cmd") and token not in pg.content() and pg.inner_text("#as_go") == "new command"
    pg.reload(); settle(pg)                                                # the tab stays paired, and the project keeps what it is for
    assert tool.is_visible() and "✓" in pg.inner_text("#assist") and pg.input_value("#as_brief") == "a lamp for a child's room"
    pg.click("#assist"); pg.click("#as_off")
    pg.wait_for_function("() => /not connected/.test(as_state.innerText)")
    assert not tool.is_visible() and "✓" not in pg.inner_text("#assist")


def test_a_change_arrives_beside_an_unsent_edit_and_undo_takes_it_back(pg, mcp):
    tell = pair(pg, mcp)
    pg.click('nav button[data-t="sheet"]')
    pg.fill("#density", "0.5")                                             # this one waits for the next slice: the server does not have it
    pg.click('nav button[data-t="technique"]')
    pg.click("details:has(#g-slices) > summary")
    chip = pg.locator("#g-slices [data-chip=skip]")
    chip.click(); chip.type("Z-")                                          # …and this one is half typed
    before = state(pg)
    tell("change_settings", set={"thickness": 8}, why="thicker stock, <img src=x onerror=boom()> fewer layers")
    text = line(pg, "fewer layers")
    assert f"thickness {before['thickness']:g} mm → 8 mm" in text and "<img src=x" in text and not pg.query_selector("#assistline img")
    now = state(pg)
    assert now["thickness"] == 8 and now["density"] == before["density"] and now["density"]["cardboard"] == 0.5
    assert pg.evaluate("() => [document.activeElement.dataset.chip, document.activeElement.value]")[1] == "Z-"
    parts = pg.evaluate("() => [__t.plan().params.thickness, __t.plan().counts.parts, __t.parts().length, __t.assist().base.rev]")
    assert parts[0] == 8 and parts[1] == parts[2]                          # its plan is the one drawn…
    assert [parts[3], "assistant"] == pg.evaluate("c => fetch(`api/session?client=${c}`).then(r => r.json()).then(s => [s.rev, s.by])", pg.evaluate("sessionStorage.client"))   # …and was not sliced again
    pg.click("#assistline [data-assist=undo]"); pg.wait_for_timeout(100); settle(pg)
    assert state(pg)["thickness"] == before["thickness"] == pg.evaluate("() => __t.plan().params.thickness") and state(pg)["density"]["cardboard"] == 0.5
    assert pg.is_hidden("#assistline")
    assert "thickness 8 mm →" in tell("get_state")                         # the assistant hears of it


def test_both_change_something_and_both_stay(pg, mcp):
    tell = pair(pg, mcp)
    pg.route("**/api/assistant?*", lambda r: r.abort() if r.request.method == "GET" else r.continue_())   # the page has not looked yet…
    tell("change_settings", set={"thickness": 8}, why="fewer layers")
    set_fields(pg, [("p_hollow", 5)]); pg.wait_for_timeout(500); settle(pg)    # …when the person changes something too
    assert state(pg)["thickness"] == 3 and pg.evaluate("() => [__t.plan().params.thickness, __t.plan().params.hollow]") == [8, 5]
    pg.unroute("**/api/assistant?*")
    line(pg, "thickness")
    s = state(pg)
    assert s["thickness"] == 8 and s["hollow"] == 5
    assert pg.evaluate("() => [__t.plan().params.thickness, __t.plan().params.hollow]") == [8, 5]
    set_fields(pg, [("p_hollow", 6)]); pg.wait_for_timeout(500); settle(pg)   # a step later only the assistant's own part goes back
    pg.click("#assistline [data-assist=undo]"); pg.wait_for_timeout(100); settle(pg)
    assert state(pg)["thickness"] == 3 and state(pg)["hollow"] == 6


def test_another_model_and_the_way_back(pg, mcp):
    tell = pair(pg, mcp)
    set_fields(pg, [("p_hollow", 5)]); pg.wait_for_timeout(500); settle(pg)
    before = state(pg)
    tell("open_model", example="bracket")
    assert "model egg → bracket" in line(pg, "back to egg")
    assert pg.evaluate("() => [__t.job(), __t.state().hollow]") == ["ex_bracket", 0] and not pg.is_visible("#assistline [data-assist=undo]")
    tell("change_settings", set={"thickness": 6}, why="stiffer")           # it goes on: the way back is still the person's own model
    line(pg, "stiffer")
    pg.click("#assistline [data-assist=back]"); pg.wait_for_timeout(100); settle(pg)
    now = state(pg)
    assert pg.evaluate("() => [__t.job(), __t.plan().mode]") == ["ex_egg", "stacked"]
    assert {k for k in now if now[k] != before.get(k)} <= {"material_kind"} and pg.is_hidden("#assistline")


def test_a_model_file_the_assistant_opens_is_saved_with_the_project(pg, mcp, tmp_path):
    """The page never had the file: its name comes with the change, its bytes from the server at the save."""
    tell = pair(pg, mcp)
    pg.fill("#pname", "Egg cup"); pg.wait_for_timeout(500); settle(pg)
    trimesh.creation.box((60, 50, 40)).export(tmp_path / "lamp.stl")
    tell("open_model", file=str(tmp_path / "lamp.stl"))
    assert "model egg → lamp.stl" in line(pg, "back to egg")
    tell("change_settings", set={"thickness": 5}, why="stiffer"); line(pg, "stiffer")
    assert pg.evaluate("() => __t.lib.unsaved()") and pg.input_value("#pname") == ""   # the name was the last model's
    name, kept = pg.evaluate("""async () => { await __t.lib.saveCurrent(() => Promise.resolve('replace')); const b = (await import(new URL('static/js/store.js', location).href)).browserStore(), f = (await b.list())[0].file;
        return [f, JSON.parse(await b.read(f))] }""")
    assert name.startswith("lamp_v") and kept["model"]["name"] == "lamp.stl" and kept["state"]["thickness"] == 5 and not pg.evaluate("() => __t.lib.unsaved()")
    assert len(base64.b64decode(kept["model"]["b64"])) == (tmp_path / "lamp.stl").stat().st_size


def test_the_library_lists_opens_and_saves_only_new_versions(pg, mcp):
    """The page's own library, asked by the assistant: what it saved before is never written again."""
    tell = pair(pg, mcp)
    assert "the library is empty" in tell("library", action="list")
    text = tell("library", action="save_version", name="Desk lamp")
    assert "you saved Desk lamp v1.0" in text and 'project "Desk lamp" version 1.0' in text
    assert "saved Desk lamp v1.0 in your library" in line(pg, "saved") and not pg.is_visible("#assistline [data-assist=undo]")
    with pytest.raises(AssertionError, match="nothing to save"):
        tell("library", action="save_version")
    set_fields(pg, [("p_hollow", 5)]); pg.wait_for_timeout(500); settle(pg)
    assert "you saved Desk lamp v1.1" in tell("library", action="save_version")
    set_fields(pg, [("p_hollow", 6)]); pg.wait_for_timeout(500); settle(pg)   # the person's, and not saved…
    listed = tell("library", action="list")
    assert re.search(r"open now: Desk lamp v1\.1, with changes that are not saved\n1 project .*\nDesk lamp: 1\.1 \(\S+\), 1\.0 \(", listed)
    for bad in ({"name": "Boat"}, {"name": "Desk lamp", "version": "7.0"}):
        with pytest.raises(AssertionError, match="There is no project Boat|has no version 7.0"):
            tell("library", action="open", **bad)
    text = tell("library", action="open", name="Desk lamp", version="1.0")
    assert text.startswith("you opened Desk lamp v1.0") and "version 1.0" in text and state(pg)["hollow"] == 0
    assert "opened Desk lamp v1.0 from your library" in line(pg, "back to Desk lamp")
    pg.click("#assistline [data-assist=back]"); pg.wait_for_timeout(100); settle(pg)
    assert state(pg)["hollow"] == 6 and state(pg)["rev"] == "1.1" and pg.evaluate("() => __t.lib.unsaved()")   # …comes back as it was


def test_a_project_that_does_not_slice_is_told_as_it_is(pg, mcp):
    tell = pair(pg, mcp)
    pg.evaluate("""async () => { const p = {version: 4, name: 'Broken', rev: '1.0', mode: 'stacked', state: {thickness: 3}, model: {name: 'broken.stl', b64: btoa('no mesh at all')}};
        await __t.lib.importFiles([new File([JSON.stringify(p)], 'Broken_v1.0.lamina.json')], () => Promise.resolve('keep')) }""")
    with pytest.raises(AssertionError, match="Broken v1.0 is open in the page, but it did not slice"):
        tell("library", action="open", name="Broken")
    while pg.locator("dialog[open]").count():                              # the page's own word on a model that cannot be read
        pg.keyboard.press("Escape"); pg.wait_for_timeout(300)
    line(pg, "back to egg"); pg.click("#assistline [data-assist=back]"); pg.wait_for_timeout(100); settle(pg)
    assert pg.evaluate("() => [__t.job(), __t.plan().mode]") == ["ex_egg", "stacked"]


def test_an_undo_before_the_answer_is_back_stays_undone(pg, mcp):
    """The first slice's answer is held back, so the page does not know that revision when it undoes the change."""
    pair(pg, mcp)
    before, held = state(pg)["thickness"], []
    pg.route("**/api/slice", lambda r: r.continue_() if held else held.extend([r, r.fetch()]))
    set_fields(pg, [("p_thickness", 7)])
    for _ in range(300):
        pg.wait_for_timeout(100)
        if len(held) == 2:
            break
    pg.click("#undo"); pg.wait_for_timeout(1500)
    with contextlib.suppress(Exception):                                   # the page may have stopped waiting for it
        held[0].fulfill(response=held[1])
    settle(pg); pg.wait_for_timeout(2500)
    assert state(pg)["thickness"] == before == pg.evaluate("() => __t.plan().params.thickness") and pg.is_hidden("#assistline")


def test_the_material_and_the_machine_are_picked_as_the_person_picks_them(pg, mcp):
    tell = pair(pg, mcp)
    before = state(pg)
    assert "now: 3 mm cardboard on co2" in (got := tell("set_up")) and "plywood" in got and "router (CNC router)" in got
    text = tell("set_up", material="steel", why="it stands outside")
    assert "you set up 3.038 mm steel on fiber" in text and "made of 3.038 mm steel on fiber" in text   # a stock thickness, a machine that cuts it…
    assert "material cardboard → steel" in (said := line(pg, "it stands outside")) and "undo" in said
    s = state(pg)
    assert (s["kerf"], s["slot_offset"]) == (.2, .15) and pg.evaluate("() => [document.querySelector('#material').value, document.querySelector('#machine').value]") == ["steel", "fiber"]   # …and its kerf
    for bad, why in (({"material": "cheese"}, "There is no material cheese"), ({"material": "steel", "machine": "co2"}, "does not make parts of steel. These do: fiber")):
        with pytest.raises(AssertionError, match=why):
            tell("set_up", why="x", **bad)
    pg.click("#assistline [data-assist=undo]"); pg.wait_for_timeout(100); settle(pg)
    assert {k for k, v in state(pg).items() if v != before.get(k)} <= {"material_kind"}
    with pytest.raises(AssertionError, match="set_up changes the material"):
        tell("change_settings", set={"material": "steel"}, why="x")


def test_the_mode_selects_parts_and_puts_points(pg, mcp):
    labels = pg.evaluate("() => __t.plan().slices.map(s => s.label)")
    tools = [b.inner_text() for b in pg.query_selector_all("#tools button") if b.is_visible()]
    tell = pair(pg, mcp)
    a, b = labels[-8], labels[-18]
    pa, pb = spot(pg, a), spot(pg, b)
    pg.mouse.click(*pa)                                                    # the mode is off: a click does what it always did
    assert pg.evaluate("() => !sel.hidden") and marks(pg)["sel"] == [] and pg.is_hidden("#assistbar")
    pg.click("#tools [data-tool=assist]")
    assert pg.is_hidden("#sel") and "click a part" in pg.inner_text("#as_what")
    pg.mouse.click(*pa); pg.mouse.click(*pb)
    assert marks(pg)["sel"] == [a, b] and pg.is_hidden("#sel") and pg.inner_text("#as_what") == f"{a}, {b} selected"
    assert pg.locator("#sheets g.assist path.mine").count() == 2 and state(pg)["dowels"] == []
    pg.mouse.click(*pa)
    assert marks(pg)["sel"] == [b]
    alt_click(pg, *pa); alt_click(pg, *pb)                                 # alt is a dowel with the mode off
    m = marks(pg)
    assert [(p["name"], p["part"]) for p in m["points"]] == [("P1", a), ("P2", b)] and state(pg)["dowels"] == []
    assert pg.locator("#sheets g.assist [data-pt]").count() == 2
    assert all(abs(u - v) < 1.5 for u, v in zip(pg.evaluate("p => __t.screen(p)", m["points"][0]["xyz"]), pa))
    pg.mouse.click(*pa)                                                    # on the point: it goes, the part under it is not touched
    assert [p["name"] for p in marks(pg)["points"]] == ["P2"] and marks(pg)["sel"] == [b]
    cam = pg.evaluate("() => __t.camera.position.toArray()")
    pg.mouse.move(*pa); pg.mouse.down(); pg.mouse.move(pa[0] + 60, pa[1] + 10, steps=4); pg.mouse.up()
    assert pg.evaluate("() => __t.camera.position.toArray()") != cam and marks(pg)["sel"] == [b]   # a drag still turns the view
    pg.fill("#as_note", "make this one thicker"); pg.click("#as_send")
    pg.wait_for_selector("#as_sent:not([hidden])")
    text = tell("get_state")
    assert "NEW, the person sent you" in text and "make this one thicker" in text and f"parts {b}" in text and re.search(rf"P2 \([^)]*\) on {b}", text)
    pg.keyboard.press("Escape")                                            # the mode ends, what is selected stays
    assert pg.get_attribute("#tools [data-tool=assist]", "aria-pressed") == "false" and marks(pg)["sel"] == [b] and pg.is_visible("#assistbar")
    had = marks(pg); pg.reload(); settle(pg)                               # a page loaded again shows what the assistant still has, so it can be cleared
    assert marks(pg) == had and pg.input_value("#as_note") == "make this one thicker" and pg.is_visible("#as_sent")
    had = marks(pg); pg.reload(); settle(pg)                               # a page loaded again shows what the assistant still has, so it can be cleared
    assert marks(pg) == had and pg.input_value("#as_note") == "make this one thicker" and pg.is_visible("#as_sent")
    set_fields(pg, [("p_thickness", 6)]); pg.wait_for_timeout(500); settle(pg)   # another slice: half the layers, so a late label is gone
    m, kept = marks(pg), b in pg.evaluate("() => __t.plan().slices.map(s => s.label)")
    assert m["sel"] == ([b] if kept else []) and [p["name"] for p in m["points"]] == ["P2"]
    assert m["points"][0]["part"] in pg.evaluate("() => __t.plan().slices.map(s => s.label)")   # the point stayed where it is: on the layer that is there now
    pg.click("#as_clear"); pg.wait_for_timeout(300)
    assert marks(pg) == {"sel": [], "points": [], "pointed": []} and pg.is_hidden("#assistbar") and "sent you" not in tell("get_state")
    pg.click("#assist"); pg.click("#as_off"); pg.wait_for_timeout(300)
    assert [b.inner_text() for b in pg.query_selector_all("#tools button") if b.is_visible()] == tools


def test_the_sheets_alone_have_the_mode_too(pg, mcp):
    pair(pg, mcp)
    pg.select_option("#viewmode", "only2d")
    assert pg.is_visible("#as_mode") and not pg.is_visible("#as_note")
    label = pg.evaluate("() => __t.plan().slices.find(s => s.pieces[0].place[0] === 0).pieces[0].label")
    path = pg.locator(f'#sheets g.OUTER path[data-label="{label}"]').first
    box = path.bounding_box()
    x, y = box["x"] + box["width"] * .5, box["y"] + box["height"] * .3
    pg.click("#as_mode")
    pg.mouse.click(x, y)
    assert marks(pg)["sel"] == [label]
    alt_click(pg, x, y)
    p = marks(pg)["points"][0]
    assert p["part"] == label
    r = pg.locator('#sheets [data-pt="P1"] .bg').bounding_box()            # drawn where the click was…
    assert abs(r["x"] + r["width"] / 2 - x) < 1.5 and abs(r["y"] + r["height"] / 2 - y) < 1.5
    pg.select_option("#viewmode", "both"); pg.wait_for_timeout(300)
    assert not pg.is_visible("#as_mode")
    up = pg.evaluate("l => { const m = __t.parts().find(m => m.userData.piece === l); m.geometry.computeBoundingBox(); const b = m.geometry.boundingBox; return [b.min.toArray(), b.max.toArray()] }", label)
    assert all(lo - .1 <= v <= hi + .1 for lo, v, hi in zip(up[0], p["xyz"], up[1]))   # …and on that part in 3D
    pg.locator('#sheets [data-pt="P1"]').scroll_into_view_if_needed(); pg.locator('#sheets [data-pt="P1"]').click()
    assert marks(pg)["points"] == []
    pg.keyboard.press("Escape")
    path.scroll_into_view_if_needed(); pg.locator(f'#sheets g.OUTER path[data-label="{label}"]').first.click()
    assert pg.is_visible("#sel") and marks(pg)["sel"] == [label]           # the mode is off: the click selects the slice as before


@pytest.mark.parametrize("at", ["radial/egg", "folded/fold_lamp"])
def test_a_place_on_the_model_is_the_same_place_on_the_sheet_for_both_sides(mcp, browser, at):
    """assistant.js toSheet and lamina3d/core/render.py on_sheet say the same, and toModel is the way back."""
    pg = new_page(browser, mcp, "/#" + at)
    try:
        got = pg.evaluate("""() => { const a = __t.assist(), out = [], on = (M, x, y, z) => M.slice(0, 3).map(r => r[0]*x + r[1]*y + r[2]*z + r[3]);
            for (const s of __t.plan().slices) for (const pc of s.pieces) for (const fc of pc.facets) { const [p, q, r] = fc.rings[0][0], x = (p[0] + q[0] + r[0]) / 3, y = (p[1] + q[1] + r[1]) / 3;
                const xyz = on(fc.M, x, y, 0), at = a.toSheet(pc.label, xyz); out.push([pc.label, xyz, at, at && a.toModel(pc.label, at[1], at[2])]) } return out }""")
        job = A.job_dir(pg.evaluate("sessionStorage.client"), pg.evaluate("() => __t.job()"))
        plan = json.loads((job / "plan.json").read_text(encoding="utf-8"))
        piece = {pc["label"]: pc for s in plan["slices"] for pc in s["pieces"]}
        flat = [g for g in got if g[2]]
        assert len(flat) > 10
        for label, xyz, on, back in got:
            theirs = render.on_sheet(piece[label], xyz)
            assert (theirs is None) == (on is None), label
            if on:
                assert on[0] == piece[label]["place"][0] and max(abs(theirs[0] - on[1]), abs(theirs[1] - on[2])) < .01, label
                assert sum((u - v) ** 2 for u, v in zip(xyz, back)) ** .5 < plan["params"]["thickness"] + .1, label
    finally:
        pg.close()


def test_what_the_assistant_points_at(pg, mcp):
    tell = pair(pg, mcp)
    label = pg.evaluate("() => __t.plan().slices[20].label")
    tell("point_at", note="this layer is <b>thin</b>", parts=[label])
    text = line(pg, "this layer is")
    assert "A1" in text and "<b>thin</b>" in text and "undo" not in text
    assert pg.locator("#sheets g.assist path.its").count() == 1 and pg.locator("#sheets g.assist .pt.its").count() == 1 and marks(pg)["pointed"] == ["A1"]
    pg.click("#assistline [data-assist=shut]"); pg.wait_for_timeout(2500)
    assert pg.is_hidden("#assistline") and marks(pg)["pointed"] == [] and pg.locator("#sheets g.assist").count() == 0
    tell("point_at", note="and here", point=[0, 0, 70])
    line(pg, "and here")
    example(pg, "bracket")                                                 # another model: its marks mean nothing there
    pg.wait_for_function("() => assistline.hidden && !__t.assist().pointed.length", timeout=10_000)


def test_a_phone_holds_for_a_point(mcp, browser):
    """A tap on the model selects, a long press puts a point, with the touches the browser itself makes."""
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, has_touch=True)
    pg = ctx.new_page()
    pg.errors = []; pg.on("pageerror", lambda e: pg.errors.append(str(e)))
    try:
        pg.goto(mcp + "/#stacked/egg"); settle(pg)
        while pg.locator("dialog[open]").count():
            pg.keyboard.press("Escape"); pg.wait_for_timeout(300)
        pair(pg, mcp)
        assert pg.evaluate("() => document.documentElement.scrollWidth") <= 390
        pg.locator("#tools [data-tool=assist]").scroll_into_view_if_needed(); pg.tap("#tools [data-tool=assist]")
        x, y = pg.evaluate("""() => { const c = __t.canvas().getBoundingClientRect(); for (let y = c.top + c.height * .6; y > c.top; y -= 5) for (let x = c.left + c.width * .6; x < c.right; x += 5)
            if (document.elementFromPoint(x, y) === __t.canvas() && __t.hitAt(x, y)) return [x, y] }""")
        cdp = ctx.new_cdp_session(pg)
        for hold in (60, 700):
            cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]})
            pg.wait_for_timeout(hold)
            cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []}); pg.wait_for_timeout(200)
        m = marks(pg)
        assert len(m["sel"]) == 1 and [p["part"] for p in m["points"]] == m["sel"]
        assert not pg.errors, pg.errors
    finally:
        ctx.close()


def test_the_top_bar_fits_with_the_assistant_button(pg, mcp):
    """As for the Discord button (test_misc.py): the assistant's in its longest state, on both sides of each width."""
    tell = pair(pg, mcp); tell("get_state")
    pg.wait_for_function("() => /connected/.test(as_short.textContent)")
    for w in (1920, 1621, 1620, 1451, 1381, 1380, 1321, 1320, 1270, 800):
        pg.set_viewport_size({"width": w, "height": 900})
        over = pg.evaluate("""() => { document.querySelector('#status').textContent = 'ready · 20 parts '.repeat(8); document.querySelector('#punsaved').hidden = false;
            const h = document.querySelector('header'); return h.scrollWidth - h.clientWidth }""")
        assert pg.is_visible("#assist") and over <= 0, (w, over)


def test_a_server_without_mcp_shows_and_asks_nothing(server, browser):
    pg = browser.new_page()
    asked = []
    pg.errors = []
    pg.on("request", lambda r: "assistant" in r.url and "/js/" not in r.url and asked.append(r.url))
    try:
        pg.goto(server + "/#stacked/egg"); settle(pg); pg.wait_for_timeout(2500)
        assert asked == [] and not [s for s in ("#assist", "#assistbar", "#assistline", "#assistbox", "#tools [data-tool=assist]") if pg.is_visible(s)]
        pg.select_option("#viewmode", "only2d")
        assert pg.is_hidden("#assistbar")
    finally:
        pg.close()


def test_a_lamp_the_assistant_opens_is_lit_and_stays_lit(pg, mcp):
    tell = pair(pg, mcp)
    lamp = "async () => { const s = (await __t.project()).state; return [document.getElementById('lamp').checked && __t.lamp(), s.lights?.[0].lm, s.room?.walls] }"
    tell("open_model", example="bell_lamp")
    line(pg, "bell_lamp"); settle(pg)
    assert pg.evaluate(lamp) == [True, 800, "dark"]
    tell("change_settings", set={"count": 8}, why="fewer ribs")
    line(pg, "fewer ribs"); settle(pg)
    assert pg.evaluate(lamp) == [True, 800, "dark"]
    set_fields(pg, [("p_count", 10)]); pg.wait_for_timeout(600); settle(pg)
    tell("change_settings", set={"ring_count": 3}, why="one more ring")
    line(pg, "one more ring"); settle(pg)
    assert pg.evaluate(lamp) == [True, 800, "dark"] and state(pg)["count"] == 10

def test_an_example_brings_the_machine_it_is_made_on(pg, mcp):
    tell = pair(pg, mcp)
    assert state(pg)["machine"] == "co2"
    tell("open_model", example="fold_box")
    line(pg, "fold box"); settle(pg)
    s = state(pg)
    assert (s["material"], s["machine"], s["printed"], s["kerf"], s["sheet"]) == ("PETG", "bambu_h2c", True, 0, [325, 320])
    assert s["slot_offset"] == pg.evaluate("async () => (await import('/static/js/presets.js')).machineOf('bambu_h2c').slot")
    pg.click("#assistline [data-assist=back]"); settle(pg)
    assert state(pg)["machine"] == "co2" and pg.evaluate("() => __t.plan().mode") == "stacked"
