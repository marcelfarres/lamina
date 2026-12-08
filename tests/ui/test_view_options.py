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


def test_one_colour_for_every_slice_and_it_survives_a_reload(page):
    example(page, "dumbbell")
    default = page.evaluate(COLOURS)
    assert len(set(default)) > 1, "one colour per family is the default"
    tick(page, "#onecolour", True)

    def plain():   # the colours of the parts without a stripe pattern: the striped family has its own lightness
        return {c for c, s in zip(page.evaluate(COLOURS), page.evaluate(STRIPED)) if not s}
    stripes = page.evaluate(STRIPED)
    assert any(stripes) and not all(stripes), "the families still differ by pattern"
    assert len(plain()) == 1
    reload(page)
    assert page.is_checked("#onecolour")
    example(page, "dumbbell")
    assert len(plain()) == 1
    tick(page, "#onecolour", False)
    assert page.evaluate(COLOURS) == default
