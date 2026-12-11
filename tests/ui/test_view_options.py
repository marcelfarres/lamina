"""Two choices of the 3D view that stay between visits: an orthographic camera in place of the perspective one, and
one colour for every slice in place of one per family."""
from .helpers import ON_PART, example, settle

GROUPS = "window.__t.parts().filter(m => m.userData.group !== 'B')"
COLOURS = f"() => {GROUPS}.map(m => m.material.color.getHexString())"
STRIPED = f"() => {GROUPS}.map(m => !!m.material.map)"
CAMERA = "() => window.__t.camera.isOrthographicCamera ? 'ortho' : 'persp'"
# every part's origin is inside the picture
IN_FRAME = """() => { const c = window.__t.camera; return window.__t.parts().every(m => { const v = m.userData.origin.clone().project(c);
  return Math.abs(v.x) < 1 && Math.abs(v.y) < 1 }) }"""


def tick(page, box, on):
    page.set_checked(box, on)
    settle(page)


def reload(page):
    page.reload()
    page.wait_for_function("() => window.__t")
    settle(page)


def test_orthographic_view_keeps_orbit_zoom_and_fit(page):
    example(page, "dumbbell")
    page.click("#fit")
    assert page.evaluate(CAMERA) == "persp"
    tick(page, "#ortho", True)
    assert page.evaluate(CAMERA) == "ortho"
    assert page.evaluate(IN_FRAME)
    # zoom is the frustum's: a wheel turn changes the camera's zoom, not its distance to the target
    box = page.locator("#v3d canvas").bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    z0 = page.evaluate("() => __t.camera.zoom")
    page.mouse.wheel(0, -300)
    page.wait_for_timeout(500)
    assert page.evaluate("() => __t.camera.zoom") > z0 * 1.05
    # fit frames the model again, and a click still finds the part under the pointer
    page.click("#fit")
    assert page.evaluate(IN_FRAME)
    label = page.evaluate(f"() => {GROUPS}[0].userData.slice")
    xy = page.evaluate(ON_PART, label)
    assert xy and page.evaluate("([x, y]) => window.__t.pickAt(x, y)", xy) == label
    tick(page, "#ortho", False)
    assert page.evaluate(CAMERA) == "persp"
    assert page.evaluate(IN_FRAME)


def test_orthographic_choice_survives_a_reload(page):
    example(page, "dumbbell")
    tick(page, "#ortho", True)
    reload(page)
    assert page.is_checked("#ortho") and page.evaluate(CAMERA) == "ortho"
    tick(page, "#ortho", False)
    reload(page)
    assert not page.is_checked("#ortho") and page.evaluate(CAMERA) == "persp"


def test_one_colour_for_every_slice_without_stripes_and_it_survives_a_reload(page):
    example(page, "dumbbell")
    default, stripes = page.evaluate(COLOURS), page.evaluate(STRIPED)
    assert len(set(default)) > 1 and any(stripes), "one colour per family, with stripes, is the default"
    tick(page, "#onecolour", True)

    def plain():
        return len(set(page.evaluate(COLOURS))) == 1 and not any(page.evaluate(STRIPED))
    assert plain()
    reload(page)
    assert page.is_checked("#onecolour")
    example(page, "dumbbell")
    assert plain()
    tick(page, "#onecolour", False)
    assert page.evaluate(COLOURS) == default and page.evaluate(STRIPED) == stripes


def test_a_part_drawn_again_is_not_extruded_again(server, browser):
    """A slice draws its parts early and again with the whole plan; the second draw reuses the first one's solids,
    and the picture is the same."""
    from .conftest import new_page
    pg = new_page(browser, server)
    try:
        pg.evaluate("() => window.__t.openExample('cube')"); settle(pg)
        again = pg.evaluate("""async () => {
            const S = await import('/static/js/scene.js'), sig = () => S.parts.children.map(m => [...m.geometry.attributes.position.array.slice(0, 30)]);
            S.render3D(null); const first = sig(); S.render3D(null);
            return {same: JSON.stringify(first) === JSON.stringify(sig()), parts: first.length};
        }""")
        assert again["parts"] >= 3 and again["same"]
    finally:
        pg.close()
