"""Make the example walls that come from the pattern pop-up, with the pop-up itself: open it as on a first visit, start
a pattern from a fixed seed, let it grow a fixed number of steps, press *use this pattern*, and write the model the page
then loads to examples/<name>.stl. The pop-up's own values set the wall (600 x 400 mm, 60 mm deep on a 25 mm slab), but
for what each wall names: the size of one tile, and on two of them the relief's own settings.

    uv run python scripts/pattern_examples.py              # every wall
    uv run python scripts/pattern_examples.py maze_wall    # only these

Then take their library pictures: `uv run python scripts/example_previews.py maze_wall spots_wall coral_wall stripes_wall`.
Needs `playwright install chromium` once.
"""
import base64
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "tests" / "ui")]     # run as a script, only scripts/ is on the path
from helpers import settle  # noqa: E402
from serve import serve_app  # noqa: E402

# name: where the pattern starts, its seed, how many steps it grows, and the pop-up's controls it sets (pt_<name>). One tile
# 800 mm wide: a line of the pattern is about 40 mm wide, three slices. The last two show the relief's range: soft and
# deep (smooth, a wide transition), and sharp and sunk (a narrow transition, the ink cut into the wall)
WALLS = {
    "maze_wall": ("mazes", 3, 3000, {"tile": 800}),
    "spots_wall": ("spots", 5, 9000, {"tile": 800}),
    "coral_wall": ("coral", 7, 6000, {"tile": 800, "round": 16, "transition": 45, "depth": 90}),
    "stripes_wall": ("fingerprints", 2, 4000, {"tile": 800, "transition": 5, "depth": 40, "raised": False}),
}


def main():
    from playwright.sync_api import sync_playwright
    with serve_app() as url, sync_playwright() as p:
        page = p.chromium.launch().new_page(viewport={"width": 1500, "height": 950})
        page.errors = []
        page.on("pageerror", lambda e: page.errors.append(str(e)))
        page.goto(url + "/")
        page.wait_for_function("() => window.__t?.pattern", timeout=180_000)
        settle(page)
        for name in sys.argv[1:] or WALLS:
            start, seed, steps, controls = WALLS[name]
            page.evaluate("async ([start, seed]) => { __t.pattern.forget(); await __t.pattern.open(); __t.pattern.reset(start, seed) }", [start, seed])
            for k, v in controls.items():
                page.evaluate("([k, v]) => { const e = document.querySelector('#pt_' + k); if (e.type === 'checkbox') e.checked = v; else e.value = v; e.dispatchEvent(new Event('input', {bubbles: true})) }", [k, v])
            page.evaluate("k => __t.pattern.grow(k)", steps)
            page.evaluate("() => __t.pattern.use()")
            data = page.evaluate("""async () => { const b = new Uint8Array(await document.querySelector('#file').files[0].arrayBuffer());
                let s = ''; for (let i = 0; i < b.length; i += 32768) s += String.fromCharCode(...b.subarray(i, i + 32768)); return btoa(s) }""")
            settle(page, timeout=600_000)
            (ROOT / "examples" / f"{name}.stl").write_bytes(base64.b64decode(data))
            print(f"{name}: {len(data) * 3 // 4 / 1e6:.1f} MB, {page.text_content('#status')}")


if __name__ == "__main__":
    main()
