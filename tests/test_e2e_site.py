"""The published site, end to end in a real browser: Pyodide loads, every technique slices, an upload slices, a cut
file downloads, no uncaught error. This is what gates the deploy in .github/workflows/pages.yml. Locally:

    python deploy/build_site.py
    uv run playwright install chromium
    LAMINA_E2E=1 uv run pytest tests/test_e2e_site.py -q
"""
import functools
import http.server
import io
import json
import os
import pathlib
import re
import threading
import urllib.parse
import zipfile

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
# The issue form prefills a dropdown by matching an option's text, so a technique the app names has to be one of
# them — read off the template itself, since a rename on either side is exactly what would break the prefill.
TEMPLATE_TECHNIQUES = re.findall(r"^ +- (\S.*)$", (ROOT / ".github/ISSUE_TEMPLATE/bug_report.yml")
                                 .read_text(encoding="utf-8").split("options:")[1].split("validations:")[0], re.M)
pytestmark = pytest.mark.skipif(not os.environ.get("LAMINA_E2E"), reason="set LAMINA_E2E=1 (needs _site/ and playwright's chromium)")


@pytest.fixture(scope="module")
def site():
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(ROOT / "_site"))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


@pytest.mark.timeout(1200)                                   # the Python runtime downloads and every technique slices in Pyodide: minutes, not the suite's 180 s
def test_the_site_slices_in_the_browser(site):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        page = p.chromium.launch().new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(site + "/app/")

        def sliced(what):                                    # nothing scheduled or running, the status "ready · …" or "error: …"
            page.wait_for_function("() => window.__t?.idle() && /^(ready|error)/.test(document.getElementById('status').textContent)", timeout=300_000)
            status = page.text_content("#status")
            assert status.startswith("ready"), (what, status)
            return status

        sliced("first load")                                 # the runtime download happens here
        # the first page most people see opens clean, its slices' own warnings counted as the page counts them (bug 079)
        assert page.evaluate("__t.plan().counts.warnings") == 0, page.evaluate("__t.plan().slices.flatMap(s => s.warnings)")
        # the examples live in the library, each with its picture, served from the site like the rest of the page
        assert page.request.get(site + "/app/static/examples/blob.webp").status == 200
        page.click("#exopen")
        page.wait_for_function("() => [...document.querySelectorAll('#libexamples img')].filter(i => i.naturalWidth === 320).length > 10")
        page.click("#libclose")
        # every example opens on its preset — the browser build must ship and load examples/presets.json too
        active = lambda: page.eval_on_selector("#modes button.on", "b => b.dataset.m")
        presets = json.loads((ROOT / "examples" / "presets.json").read_text(encoding="utf-8"))
        first = page.evaluate("__t.project().then(p => p.example)")    # whichever the page opens on (blob today)
        assert active() == presets[first]["mode"], (first, active())
        page.evaluate("__t.openExample('bunny')"); sliced("bunny")
        assert active() == "stacked", ("bunny opens stacked, standing up", active())
        page.click('nav button[data-t="technique"]')         # the buttons live in tabs: open each before clicking
        for mode in page.eval_on_selector_all("#modes button", "bs => bs.map(b => b.dataset.m)"):
            page.click(f'#modes button[data-m="{mode}"]')
            sliced(mode)
        page.click('nav button[data-t="model"]')
        page.set_input_files("#file", str(ROOT / "examples" / "pear.stl"))
        assert "parts" in sliced("upload")
        page.click('nav button[data-t="export"]')
        with page.expect_download() as dl:
            page.click("#dl a")
        assert dl.value.suggested_filename.endswith(".zip")
        # the DXF and PDF writers load with the first export, not with Python: each still writes its file
        href = page.get_attribute("#dl a", "href")
        for fmt, magic in (("dxf", b"SECTION"), ("pdf", b"%PDF")):
            raw = page.evaluate("async u => Array.from(new Uint8Array(await (await fetch(u)).arrayBuffer()))", href.replace("fmt=svg,dxf", f"fmt={fmt}"))
            zf = zipfile.ZipFile(io.BytesIO(bytes(raw)))
            made = zf.read(next(n for n in zf.namelist() if n.endswith("." + fmt)))
            assert magic in made[:64] and len(made) > 1000, (fmt, made[:64])

        # One change after the upload, so the report has a step of the reporter's own to carry.
        page.click('nav button[data-t="sheet"]')
        page.fill("#p_slot_offset", "0.2")
        sliced("slot offset")
        page.click("#psave2")                                    # a saved project is the design alone: no steps
        page.wait_for_function("() => !!__t.lib.inHand()?.file")
        kept = page.evaluate("async () => (await import(new URL('static/js/store.js', document.baseURI))).browserStore().read(__t.lib.inHand().file)")
        assert "trail" not in json.loads(kept)

        # A bug report carries the data model, and its tick box is the only promise the dialog makes about the
        # model itself: ticked, the project file holds the uploaded mesh; unticked, not a byte of it travels.
        page.click("details.menu:has([data-feedback]) > summary"); page.click("header [data-feedback]")   # in the help menu
        said = "part X-3 has a slot cut through the outline"
        page.fill("#fb_what", said)
        carried = lambda: page.evaluate("""async () => {
            const p = (await window.__feedback.build()).get('project');
            return [p.size, JSON.parse(await p.text()).model?.name || ''];
        }""")
        ticked = carried()
        page.uncheck("#fb_tick")
        plain = carried()
        assert ticked[1] == "pear.stl", ticked                     # the mesh that was uploaded, by name
        assert plain[1] == "", plain
        assert ticked[0] > 2 * plain[0], (ticked, plain)           # and it is the mesh that makes up the size

        # ...and how the reporter got there: every step since the upload, in the report's file and the last of them in
        # its text. Before the upload is another model's story, so none of it; a saved project carries no steps at all.
        trail = page.evaluate("async () => JSON.parse(await (await window.__feedback.build()).get('project').text()).trail")
        steps = [s for _, s in trail]
        assert steps[0].startswith("uploaded pear.stl ("), steps
        assert any(s.startswith("slot_offset ") and s.endswith("→ 0.2") for s in steps), steps
        assert any(s.startswith("sliced in ") for s in steps), steps
        assert not any("bunny" in s or s.startswith("technique ") for s in steps), steps
        assert "slot_offset" in page.evaluate("async () => (await window.__feedback.build()).get('summary')")
        page.click("#fb_see summary")                             # what the reporter sees before sending
        page.wait_for_function("() => /steps since the model loaded/.test(document.getElementById('fb_pre').textContent)")

        # both ways out, built from that same report: a prefilled email and a prefilled issue form
        page.check("#fb_tick")
        routes = page.evaluate("""async () => {
            const fd = await window.__feedback.build(), file = fd.get('project');
            return [window.__feedback.mailto(fd, file), window.__feedback.issueUrl(fd, file)];
        }""")
        mail, issue = (urllib.parse.urlsplit(u) for u in routes)
        mq, iq = (urllib.parse.parse_qs(u.query) for u in (mail, issue))
        assert mail.path == "lamina.3d.app@gmail.com", mail.path
        assert said in mq["body"][0] and said in iq["what"][0]                 # what the reporter typed, both ways
        assert "pear_v1.0.lamina.json" in mq["body"][0], mq["body"][0]         # and which file to attach (the save named the project)
        assert mq["body"][0].startswith(said) and "parts" in mq["body"][0]     # with the checks under it
        assert len(routes[0]) < 2000, len(routes[0])                           # mail clients cut long ones
        assert iq["template"] == ["bug_report.yml"]
        assert iq["technique"][0] in TEMPLATE_TECHNIQUES, iq["technique"]      # must match an option of the dropdown
        assert iq["report"][0].startswith("technique"), iq["report"][0][:80]
        assert len(routes[1]) < 8000, len(routes[1])                           # GitHub refuses more
        # pressing it saves the file to attach and leaves the dialog saying so
        with page.expect_download() as report_dl:
            page.click("#fb_gh")
        assert report_dl.value.suggested_filename.endswith(".lamina.json")
        assert "attach" in page.text_content("#fb_note")

        # The same dialog shares one machine or one material: no model, that one thing as JSON, into its own template.
        page.click("#fb_no")
        page.click('nav button[data-t="sheet"]')

        def shared(kind, said):
            page.click(f'[data-feedback="{kind}"]')
            assert page.is_hidden("#fb_att")
            page.fill("#fb_what", said)
            routes = page.evaluate("""async () => {
                const fd = await window.__feedback.build();
                return [window.__feedback.mailto(fd, null), window.__feedback.issueUrl(fd, null), fd.has('project')];
            }""")
            assert routes[2] is False
            mq, iq = (urllib.parse.parse_qs(urllib.parse.urlsplit(u).query) for u in routes[:2])
            assert iq["template"] == ["preset.yml"] and iq["kind"] == [kind.capitalize()] and "repro" not in iq
            assert mq["subject"][0].startswith(f"Lamina {kind}") and said in mq["body"][0]
            page.click("#fb_no")
            return json.loads(iq["settings"][0])

        # a machine of your own: the numbers as they stand, kept under the name typed, shared under it, deleted again
        page.fill("#p_slot_offset", "0.123")
        page.once("dialog", lambda d: d.accept("my K40"))
        page.click("#kadd")
        assert page.eval_on_selector("#machine", "s => s.value") == "my K40"
        m = shared("machine", "K40 with the stock lens")
        assert m["name"] == "my K40" and abs(m["slot_offset"] - 0.123) < 1e-9 and {"kerf", "relief", "tool_d", "bed"} <= set(m), m
        assert "material" not in m
        page.click("#kdel")
        assert "my K40" not in page.eval_on_selector_all("#machine option", "os => os.map(o => o.value)")
        mat = shared("material", "3 mm birch from the yard")
        assert mat["material"] == page.evaluate("window.__t.state().material") and {"thickness", "sheet", "thicknesses", "sheets"} <= set(mat), mat
        assert "kerf" not in mat

        # A photo for the gallery: no model, no settings, and the photo asked for in words — neither way out carries one.
        page.click('nav button[data-t="export"]')
        page.click('[data-feedback="made"]')
        assert page.is_hidden("#fb_att") and "gallery" in page.text_content("#fb_warn")
        page.fill("#fb_what", "a horse in 3 mm cardboard")
        routes = page.evaluate("""async () => {
            const fd = await window.__feedback.build();
            return [window.__feedback.mailto(fd, null), window.__feedback.issueUrl(fd, null)];
        }""")
        mq, iq = (urllib.parse.parse_qs(urllib.parse.urlsplit(u).query) for u in routes)
        assert iq["template"] == ["made.yml"] and "a horse in 3 mm cardboard" in iq["what"][0]
        assert mq["subject"][0].startswith("Made with Lamina") and "Attach a photo" in mq["body"][0]
        page.click("#fb_no")

        # A project file is somebody else's text once a bug report is opened: markup in it must land as text, not run.
        bad = '<img src=x onerror="window.__pwned=1">'
        proj = json.dumps({"version": 3, "mode": "interlocked", "state": {"skip": [bad], "project": '"' + bad, "thick": {bad: 3}}, "example": "egg"})
        page.evaluate("async t => (await import(new URL('static/js/project.js', document.baseURI))).openProjectText(t, 'evil.lamina.json')", proj)
        sliced("crafted project")
        assert page.evaluate("window.__pwned") is None
        assert page.evaluate("document.querySelectorAll('aside img').length") == 0
        assert page.text_content("#g-slices .chip").startswith(bad)                   # shown as it was written
        assert page.input_value("#pname") == '"' + bad

        # the landing page's gallery is gallery.json, one card per entry
        page.goto(site + "/")
        n = len(json.loads((ROOT / "docs" / "gallery.json").read_text(encoding="utf-8")))
        page.wait_for_function(f"() => document.querySelectorAll('#gallery figure').length === {n}")
        assert not errors, errors


@pytest.mark.timeout(600)
def test_a_download_that_fails_says_so_and_saves_nothing(site):
    """Bug 082: an export the worker could not make came down as a file, export.json, holding the traceback. Now the
    status line says the download failed and why (the error's last line), and nothing is saved. The failure here is a
    query the endpoint cannot read: it raises out of the export request, as the reporter's export did, and the worker
    answers 500 with the traceback."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        page = p.chromium.launch().new_page()
        saved = []
        page.on("download", lambda d: saved.append(d))
        page.goto(site + "/app/")
        page.wait_for_function("() => window.__t?.idle() && /^ready/.test(document.getElementById('status').textContent)", timeout=300_000)
        page.click('nav button[data-t="export"]')
        href = re.sub(r"labels=\d", "labels=x", page.get_attribute("#dl_other a[href*='fmt=pdf']", "href"))
        page.evaluate("h => { const a = document.querySelector(\"#dl_other a[href*='fmt=pdf']\"); a.setAttribute('href', h); a.click() }", href)
        for _ in range(240):                                  # whichever comes first: a saved file or the message
            if saved or page.text_content("#status").startswith("error"):
                break
            page.wait_for_timeout(250)
        page.wait_for_timeout(500)
        assert not saved, [d.suggested_filename for d in saved]   # before the fix: ['export.json']
        said = "ValueError: invalid literal for int() with base 10: 'x'"
        assert page.text_content("#status") == f"error: the download failed: {said}"
        assert page.get_attribute("#dot", "class") == "err"
        # the answer names the error first, the traceback after it: a copy cut short still says what failed
        detail = page.evaluate("async u => (await (await fetch(u)).json()).detail", href)
        assert detail.startswith(said + "\n\n") and "Traceback" in detail, detail[:300]
        # and a bug report carries it: the last step of the trail, in the report's text too
        page.click("details.menu:has([data-feedback]) > summary"); page.click("header [data-feedback]")   # report a problem
        report = page.evaluate("async () => { const fd = await window.__feedback.build(); return [JSON.parse(await fd.get('project').text()).trail, fd.get('summary')] }")
        assert report[0][-1][1] == f"download failed: {said}", report[0]
        assert f"download failed: {said}" in report[1], report[1]


def test_every_guide_link_lands_where_it_says():
    """Each guide (docs/<slug>/index.html) in the built _site: every href, src and poster is a file there, every
    #anchor is an id on its page, and every link into the app names a real technique: the app opens on it, so a
    guide's link opens the technique the guide is about (tests/ui/test_misc.py checks the opening)."""
    from lamina3d.core.modes import load_all
    techniques, site = set(load_all()), ROOT / "_site"
    guides = sorted(p.parent.name for p in (ROOT / "docs").glob("*/index.html"))
    assert len(guides) >= 6, guides
    bad = []
    for g in guides:
        page = site / g / "index.html"
        for ref in re.findall(r'(?:href|src|poster)="([^"]+)"', page.read_text(encoding="utf-8")):
            if re.match(r"[a-z]+:", ref):                    # https:, mailto: — another site's, not this build's
                continue
            path, _, frag = ref.partition("#")
            target = (page.parent / path).resolve() if path else page
            if target.is_dir():
                target /= "index.html"
            if not target.is_file():
                bad.append(f"{g}: {ref} is not in _site")
            elif target == site / "app" / "index.html":
                tech, _, example = frag.partition("/")       # #stacked, or #stacked/horse_statue: its example too
                if tech not in techniques:
                    bad.append(f"{g}: {ref} opens the app on no technique of {sorted(techniques)}")
                if example and not (ROOT / "examples" / f"{example}.stl").is_file():
                    bad.append(f"{g}: {ref} names no example in examples/")
            elif frag and f'id="{frag}"' not in target.read_text(encoding="utf-8"):
                bad.append(f"{g}: {ref} has no id=\"{frag}\" there")
    assert not bad, "\n".join(bad)
