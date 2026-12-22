"""Make the example walls that come from the pattern pop-up, with the pop-up itself: open it as on a first visit, start
a pattern from a fixed seed, let it grow a fixed number of steps, press *use this pattern*, and write the model the page
then loads to examples/<name>.stl. The pop-up's own values set the wall (600 x 400 mm, 60 mm deep on a 25 mm slab), but
for the size of one tile.

    uv run python scripts/pattern_examples.py              # every wall
    uv run python scripts/pattern_examples.py maze_wall    # only these

Then take their library pictures: `uv run python scripts/example_previews.py maze_wall spots_wall`.
Needs `playwright install chromium` once.
"""
import base64
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "tests" / "ui")]     # run as a script, only scripts/ is on the path
from helpers import settle  # noqa: E402
from serve import serve_app  # noqa: E402

# name: where the pattern starts, its seed, how many steps it grows, and how wide one tile is on the wall (mm): at 800 mm
# a line of the pattern is about 40 mm wide, three slices
WALLS = {
    "maze_wall": ("mazes", 3, 3000, 800),
    "spots_wall": ("spots", 5, 9000, 800),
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
            start, seed, steps, tile = WALLS[name]
            page.evaluate("async ([start, seed]) => { __t.pattern.forget(); await __t.pattern.open(); __t.pattern.reset(start, seed) }", [start, seed])
            page.evaluate("w => { const e = document.querySelector('#pt_tile'); e.value = w; e.dispatchEvent(new Event('input', {bubbles: true})) }", tile)
            page.evaluate("k => __t.pattern.grow(k)", steps)
            page.evaluate("() => __t.pattern.use()")
            data = page.evaluate("""async () => { const b = new Uint8Array(await document.querySelector('#file').files[0].arrayBuffer());
                let s = ''; for (let i = 0; i < b.length; i += 32768) s += String.fromCharCode(...b.subarray(i, i + 32768)); return btoa(s) }""")
            settle(page, timeout=600_000)
            (ROOT / "examples" / f"{name}.stl").write_bytes(base64.b64decode(data))
            print(f"{name}: {len(data) * 3 // 4 / 1e6:.1f} MB, {page.text_content('#status')}")


if __name__ == "__main__":
    main()
