"""The printable assembly guide (Export tab, Build it): one card per build step, read from the document the row opens,
and the 3D view left exactly as it was."""
import math

import pytest

from .helpers import plan, use

VIEW = """async () => {
    const S = await import('/static/js/scene.js'), steps = document.querySelector('#steps');
    return {steps: steps.value, max: steps.max, explode: document.querySelector('#explode').value, bg: S.scene.background.getHex(),
            ghost: S.ghost.visible, axes: S.axes.visible, banner: S.banner.visible, canvas: [S.renderer.domElement.width, S.renderer.domElement.height],
            look: S.parts.children.map(m => [m.material.color.getHex(), !!m.material.map, m.visible, m.position.toArray()])};
}"""
CARDS = """() => [...document.querySelectorAll('.card')].map(c => ({
    num: +c.querySelector('.num').textContent, label: c.querySelector('.t').textContent, text: c.querySelector('.info').innerText,
    img: c.querySelector('img').src, svg: !!c.querySelector('svg path[fill-rule]'), frame: !!c.querySelector('.pic rect[stroke-dasharray]'),
    onto: [...c.querySelectorAll('.m')].find(m => m.textContent.startsWith('Goes onto')).textContent.replace('Goes onto', '').trim()}))"""
# Each card's picture, decoded: the share of its frame in colour, and the share of the coloured pixels outside the frame.
# Colour is the new part, or its blue stripes where built parts hide it: those are grey with grey edge lines, the ground white.
DRAWN = """() => Promise.all([...document.querySelectorAll('.card')].map(async c => {
    const img = c.querySelector('img'), r = c.querySelector('.pic rect[stroke-dasharray]'), [x, y, w, h] = ['x', 'y', 'width', 'height'].map(a => +r.getAttribute(a));
    await img.decode();
    const cv = Object.assign(document.createElement('canvas'), {width: img.naturalWidth, height: img.naturalHeight}), g = cv.getContext('2d');
    g.drawImage(img, 0, 0);
    const d = g.getImageData(0, 0, cv.width, cv.height).data; let inside = 0, out = 0;
    for (let i = 0; i < d.length; i += 4) {
        if (Math.max(d[i], d[i + 1], d[i + 2]) - Math.min(d[i], d[i + 1], d[i + 2]) < 24) continue;
        const px = (i / 4) % cv.width, py = Math.floor(i / 4 / cv.width);
        px >= x && px < x + w && py >= y && py < y + h ? inside++ : out++;
    }
    return [inside / (w * h), out / Math.max(1, inside + out)];
}))"""


def guide_of(page):
    page.click('nav button[data-t="export"]')
    with page.expect_popup() as pop:
        page.click("#guide_go")
    tab = pop.value
    try:
        tab.wait_for_selector(".page", timeout=120_000)
        return tab.evaluate(CARDS), tab.evaluate(DRAWN), tab.locator(".page").count(), tab.inner_text(".head"), tab.get_attribute("#save", "download"), tab.url
    finally:
        tab.close()


@pytest.mark.parametrize("name, mode", [("vase", "stacked"), ("torus", "interlocked")])
def test_the_guide_has_a_card_per_part_step_and_leaves_the_3d_view_alone(page, name, mode):
    use(page, name, mode)
    before = page.evaluate(VIEW)
    cards, drawn, pages, head, save, url = guide_of(page)
    assert page.evaluate(VIEW) == before                                   # steps, explode, background, every colour and place
    labels = [pc["label"] for s in plan(page)["slices"] for pc in s["pieces"] if any(f["rings"] for f in pc["facets"])]
    assert before["max"] == str(len(labels)) and len(cards) == len(labels)           # a card for each part step
    assert [c["label"] for c in cards] == labels and [c["num"] for c in cards] == list(range(1, len(labels) + 1))
    assert pages == math.ceil(len(labels) / 6) and url.startswith("blob:") and save.endswith(".html")
    assert all(c["img"].startswith("data:image/jpeg;base64,") for c in cards)
    cover, stray = zip(*drawn)                                             # each picture shows its new part, in its frame
    assert min(cover) > 0.15 and max(stray) < 0.02     # measured 0.27-0.46 and at most 0.004; a part hidden behind built ones, unmarked, gave 0.017
    assert len({c["img"] for c in cards}) == len(cards)                    # each step has its own picture
    assert all(c["svg"] and c["frame"] and "Sheet" in c["text"] and "mm" in c["text"] for c in cards)
    assert "Assembly guide" in head and "parts" in head
    if mode == "stacked":                                                  # a layer goes onto the layer below, not onto "dowel"
        below = [pc["label"] for pc in plan(page)["slices"][0]["pieces"]]
        assert cards[0]["onto"].startswith("nothing") and cards[1]["onto"] == ", ".join(below) and "dowel" not in cards[1]["onto"]
    else:
        assert all(c["onto"] for c in cards)


def test_a_radial_guide_starts_at_half_slice_1a_and_names_the_slot_marks(page):
    """Bug 096: the first card is half-slice 1a and says where to begin, by the marks engraved on the rings (1a, 2a and
    the last half-slice on that side); the cards of those half-slices say which slots they go into, and no other card claims a mark."""
    use(page, "sphere", "radial")
    cards = guide_of(page)[0]
    ring = next(s for s in plan(page)["slices"] if s["label"].startswith("Z-"))["pieces"][0]
    texts = [m[2] for m in ring["marks"]]
    assert len(texts) == 3 and cards[0]["label"] == f"R-{texts[0]}"
    assert f"Start here: slide every ring onto this half-slice at the slots marked {texts[0]}. Then the other half-slices go in past {texts[1]}, round to {texts[2]}" in cards[0]["text"]
    for t in texts:
        (c,) = [c for c in cards if c["label"] == f"R-{t}"]
        assert c["onto"].endswith(f", at the slots marked {t}"), c["onto"]
    assert not [c["label"] for c in cards if c["label"][2:] not in texts and "slots marked" in c["onto"]]


def test_a_grid_guide_starts_at_the_first_family_and_names_the_slot_marks(page):
    """The first card of an interlocked grid is a slice of the 1st family; it names the slots that have the name of the
    slice that goes in engraved, by the marks on it. Each card names the parts its own name is engraved on, and only
    those: a slice marks the first two and the last of the other family, so some slices it crosses do not."""
    use(page, "torus", "interlocked")
    cards = guide_of(page)[0]
    slices = plan(page)["slices"]
    sl, first = slices[0], slices[0]["pieces"][0]
    texts = [m[2] for m in first["marks"] if m[2] in sl["engages"]]
    assert texts and cards[0]["label"] == first["label"]
    assert f"Start here: the slots for {', '.join(texts)} have their names engraved beside them" in cards[0]["text"], cards[0]["text"]
    partial = 0
    for s in slices:
        eng = list(dict.fromkeys(s["engages"]))
        on = [e for e in eng if any(m[2] == s["label"] for q in next(x for x in slices if x["label"] == e)["pieces"] for m in q["marks"])]
        note = "" if not on else f", at the slots marked {s['label']}" if len(on) == len(eng) else f"; on {', '.join(on)} its slots are marked {s['label']}"
        partial += 0 < len(on) < len(eng)
        for c in [c for c in cards if c["label"] == s["label"] or c["label"].startswith(s["label"] + "-")]:
            assert c["onto"] == ", ".join(eng) + note, (c["label"], c["onto"], note)
    assert partial                                                        # some slices carry the mark on only some partners
