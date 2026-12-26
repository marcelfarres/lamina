"""The browser build (lamina3d/web/browser.py) answers the page's requests by calling the same endpoint functions the server
runs — so slicing, the ghost model, the cut files and the guards all work without a server."""
import inspect
import io
import json
import os
import pathlib
import subprocess
import sys
import zipfile

import pytest
import shapely
from fastapi.responses import Response

from lamina3d.core import solid
from lamina3d.web import app as webapp, browser

MINE = "0" * 32
PARAMS = '{"distribution":"count","count":3,"autofix":"off"}'


def test_slice_ghost_and_cut_files_without_a_server(jobs):
    status, _, body = browser.handle("GET", "api/modes", "", None)
    assert status == 200 and json.loads(body)[0]["name"]
    status, _, body = browser.handle("POST", "api/slice", "", [["client", MINE], ["mode", "stacked"], ["params", PARAMS], ["example", "cube"]])
    assert status == 200
    job = json.loads(body)["job"]
    status, _, body = browser.handle("GET", f"jobs/{MINE}/{job}/model.stl", "", None)
    assert status == 200 and len(body) > 84                       # the ghost mesh the 3D view loads
    status, headers, body = browser.handle("GET", f"api/job/{MINE}/{job}/export", "fmt=svg&labels=1", None)
    assert status == 200 and headers["content-disposition"].endswith('.zip"')
    assert any(n.endswith(".svg") for n in zipfile.ZipFile(io.BytesIO(body)).namelist())
    status, headers, body = browser.handle("GET", f"api/job/{MINE}/{job}/step", "", None)       # solids for CAD: no kernel needed
    assert status == 200 and body.startswith(b"ISO-10303-21;") and body.count(b"MANIFOLD_SOLID_BREP('") >= 3
    assert browser.handle("DELETE", "api/session", f"client={MINE}", None)[0] == 200 and not (jobs / MINE).exists()


def test_an_upload_arrives_as_bytes(jobs):
    data = (pathlib.Path(__file__).parent.parent / "examples" / "cube.stl").read_bytes()
    status, _, body = browser.handle("POST", "api/slice", "", [["client", MINE], ["mode", "stacked"], ["params", PARAMS], ["model", "cube.stl", data]])
    assert status == 200 and json.loads(body)["plan"]["counts"]["parts"] == 3


def test_the_engines_nan_failure_is_tried_once_more(jobs, monkeypatch):
    """The browser's GEOS now and then fails on finite outlines with "orientationIndex encountered NaN/Inf", at a
    different step each run (bugs/038; bunny on plaque in PR #34's site run). After a collection the same request goes
    through. A failed slice comes back from its endpoint as a 500 answer, not as an exception, so the retry is here
    where both are seen: the worker's own retry only saw exceptions and never ran for a slice."""
    from shapely.errors import GEOSException
    build, calls = webapp.build, []

    def engine(fails, real=build):
        def flaky(*a, **k):
            calls.append(1)
            if len(calls) <= fails:
                raise GEOSException("IllegalArgumentException: CGAlgorithmsDD::orientationIndex encountered NaN/Inf numbers")
            return real(*a, **k)
        return flaky
    form = [["client", MINE], ["mode", "stacked"], ["params", PARAMS], ["example", "cube"]]
    monkeypatch.setattr(webapp, "build", engine(1))
    status, _, body = browser.handle("POST", "api/slice", "", form)
    assert (status, len(calls)) == (200, 2), body[-200:]
    calls.clear(); monkeypatch.setattr(webapp, "build", engine(9))     # once only: failing again, that is the answer
    status, _, body = browser.handle("POST", "api/slice", "", form)
    assert (status, len(calls)) == (500, 2) and b"orientationIndex" in body
    calls.clear(); monkeypatch.setattr(webapp, "modes", engine(1, webapp.modes))   # an endpoint that lets it out raw
    assert browser.handle("GET", "api/modes", "", None)[0] == 200 and len(calls) == 2


def test_solids_extrude_without_a_triangulation_engine(jobs, monkeypatch):
    """The browser has no earcut / triangle: the caps come from shapely's constrained Delaunay instead, same solid."""
    import trimesh
    from lamina3d.core import solid
    from shapely.geometry import Polygon
    ring = Polygon([(0, 0), (40, 0), (40, 30), (0, 30)], holes=[[(10, 10), (20, 10), (20, 20), (10, 20)]])
    native = solid.extrude(ring, 3)
    monkeypatch.setattr(trimesh.creation, "extrude_polygon", lambda *a, **k: (_ for _ in ()).throw(ValueError("No available triangulation engine!")))
    fallback = solid.extrude(ring, 3)
    assert fallback.is_watertight and abs(fallback.volume - native.volume) < 1e-6 and abs(fallback.volume - ring.area * 3) < 1e-6


@pytest.mark.timeout(900)   # the whole matrix: 65 s alone, past the 180 s cap with twelve workers sharing the cores (025)
def test_every_feature_works_without_the_compiled_extras(tmp_path):
    """What Pyodide cannot ship — rtree, fast-simplification, manifold3d, earcut — must not take a feature with it.
    A fresh interpreter (tests/browser_env.py) blocks those modules before trimesh loads and runs the whole matrix."""
    root = pathlib.Path(__file__).resolve().parent.parent
    r = subprocess.run([sys.executable, str(root / "tests" / "browser_env.py"), str(tmp_path)], capture_output=True, text=True,
                       cwd=root, env={**os.environ, "PYTHONPATH": str(root)}, timeout=900)
    assert r.returncode == 0 and r.stdout.rstrip().endswith("ok"), r.stdout[-1500:] + r.stderr[-2500:]


@pytest.mark.timeout(900)   # every example, four at a time: about 2 min alone
def test_every_example_opens_clean_without_the_compiled_extras():
    """Bug 079: the browser build is the first page most people see. Every example as a fresh page opens it opens there
    as it does natively (tests/test_presets.py): no error, no warning but the known ones, and the hinged folded
    examples say in a note, not a warning, that this build cannot cut their fold grooves."""
    root = pathlib.Path(__file__).resolve().parent.parent
    r = subprocess.run([sys.executable, str(root / "tests" / "browser_env.py"), "presets"], capture_output=True, text=True,
                       cwd=root, env={**os.environ, "PYTHONPATH": str(root)}, timeout=900)
    assert r.returncode == 0 and r.stdout.rstrip().endswith("ok"), r.stdout[-1500:] + r.stderr[-2500:]


def test_the_guards_still_answer(jobs):
    assert browser.handle("GET", "api/job/short/x/export", "", None)[0] == 400          # bad client id
    assert browser.handle("GET", f"jobs/{MINE}/../../etc/passwd", "", None)[0] == 404     # cannot leave jobs/
    assert browser.handle("GET", "api/nothing", "", None)[0] == 404
    assert browser.handle("GET", f"api/job/{MINE}/x/nothing", "", None)[0] == 404


def test_every_download_reaches_its_endpoint_with_the_values_the_page_sent(jobs, monkeypatch):
    """The browser build binds a download's query to the endpoint's own signature, by name: `key=0` leaves the assembly
    key out, the fit test answers, and a value reaches the parameter of its name, coerced by that parameter's type,
    while a parameter the query leaves out keeps the endpoint's default (by position the minimum thickness used to
    arrive as the font)."""
    status, _, body = browser.handle("POST", "api/slice", "", [["client", MINE], ["mode", "stacked"], ["params", PARAMS], ["example", "cube"]])
    job = json.loads(body)["job"]
    names = lambda q: zipfile.ZipFile(io.BytesIO(browser.handle("GET", f"api/job/{MINE}/{job}/export", q, None)[2])).namelist()
    assert any(n.endswith("assembly-key.txt") for n in names("fmt=svg&key=1"))
    assert not any(n.endswith("assembly-key.txt") for n in names("fmt=svg&key=0"))
    status, _, body = browser.handle("GET", f"api/job/{MINE}/{job}/fitcut", "fmt=svg&labels=1&step=0.1", None)
    assert status == 200 and any(n.endswith(".svg") for n in zipfile.ZipFile(io.BytesIO(body)).namelist())
    status, _, body = browser.handle("GET", f"api/job/{MINE}/{job}/kerftest", "fmt=dxf&labels=1", None)
    assert status == 200 and any(n.endswith("kerf-test.dxf") for n in zipfile.ZipFile(io.BytesIO(body)).namelist())
    seen = {}

    def spy(name):                                   # the endpoint's own signature, an answer that records what arrived
        real = webapp.JOB_ROUTES[name]
        f = lambda *a, **kw: seen.update({name: kw}) or Response(b"")
        f.__signature__ = inspect.signature(real, eval_str=True)
        monkeypatch.setitem(webapp.JOB_ROUTES, name, f)
    spy("proto"), spy("fit")
    q = "scale=1&size=0&labels=hole&font=6&min_thick=2&offset=0.3"
    assert browser.handle("GET", f"api/job/{MINE}/{job}/proto", q, None)[0] == 200
    assert browser.handle("GET", f"api/job/{MINE}/{job}/fit", q + "&step=0.05", None)[0] == 200
    assert browser.handle("GET", f"api/job/{MINE}/{job}/proto", "", None)[0] == 200 and seen["proto"] == {"client": MINE, "job": job}
    want = {"client": MINE, "job": job, "scale": 1.0, "size": 0.0, "labels": "hole", "font": 6.0, "min_thick": 2.0, "offset": 0.3}
    assert seen["fit"] == {**want, "step": 0.05}


def test_the_browsers_triangulation_makes_a_whole_solid_of_a_flat_triangle_too(monkeypatch):
    """Bug 110: this label has points in one line, so a cap triangle with no area. Turned by the sign of that area, which is
    noise, it faced the wrong way, and the solid could not be cut into a part."""
    monkeypatch.setattr(solid, "_no_engine", True)
    label = [g for g in shapely.get_parts(solid.text_at("8B0Q%&@", 4.0, 3.137, 2.2, 37)) if g.area > 0]
    assert label and all(solid.extrude(g, 0.61).is_volume for g in label)


def test_only_a_missing_engine_changes_the_triangulation_for_good(monkeypatch):
    """Bug 110: any error on one shape did, and every later export of the session used the browser's way."""
    square = shapely.box(0, 0, 10, 10)
    monkeypatch.setattr(solid, "_no_engine", False)

    def fails(why):
        def extrude_polygon(*_):
            raise ValueError(why)
        monkeypatch.setattr(solid.trimesh.creation, "extrude_polygon", extrude_polygon)
        return solid.extrude(square, 3).volume
    assert fails("invalid shapely polygon passed!") == pytest.approx(300) and not solid._no_engine
    assert fails("No available triangulation engine!") == pytest.approx(300) and solid._no_engine
