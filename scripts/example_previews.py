"""Take the library's preview picture of every bundled example, as the page itself takes a project's: open the example,
wait for its slice, and write __t.snapshot() to lamina3d/web/static/examples/<name>.webp.

    uv run python scripts/example_previews.py              # every example
    uv run python scripts/example_previews.py lion_head    # only these (a new example, or one whose preset changed)

The picture is 320 × 240 because snapshot() (lamina3d/web/static/js/scene.js) draws it at that size; the library's page test
of the Examples section checks it (every card's picture is 320 pixels wide). Run it again after an example or its
preset changes (tests/test_presets.py checks that every example has one). Needs
`playwright install chromium` once. Exits non-zero when a picture came out empty or not WebP, and writes no file then.
"""
import base64
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT = ROOT / "lamina3d" / "web" / "static" / "examples"
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "tests" / "ui")]     # run as a script, only scripts/ is on the path
from helpers import settle  # noqa: E402
from serve import serve_app  # noqa: E402

PREFIX = "data:image/webp;base64,"


def main():
    from playwright.sync_api import sync_playwright
    OUT.mkdir(exist_ok=True)
    bad = []
    with serve_app() as url, sync_playwright() as p:
        browser = p.chromium.launch()
        for name in sys.argv[1:] or sorted(f.stem for f in (ROOT / "examples").glob("*.stl")):
            # a fresh page for each: in one page an example that names no material kept the one before it's, and with
            # it the look (head_igea came out in fold_test's plastic). A new context also starts with empty storage
            ctx = browser.new_context(viewport={"width": 1500, "height": 950})
            page = ctx.new_page()
            page.errors = []
            page.on("pageerror", lambda e, page=page: page.errors.append(str(e)))
            page.goto(url + "/")
            page.wait_for_function("() => window.__t?.openExample", timeout=180_000)   # set only once init() passed its awaits
            settle(page)
            page.evaluate("n => __t.openExample(n)", name)
            settle(page, timeout=600_000)   # the bunny alone takes minutes on a busy machine; a batch job can wait
            data = page.evaluate("() => __t.snapshot()") or ""
            ctx.close()
            if not data.startswith(PREFIX):
                bad.append(f"{name}: {data[:30] or 'empty'}")
                continue
            (OUT / f"{name}.webp").write_bytes(base64.b64decode(data[len(PREFIX):]))
            print(name)
        browser.close()
    if bad:
        sys.exit("no WebP picture for " + ", ".join(bad))


if __name__ == "__main__":
    main()
