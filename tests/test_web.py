"""Several people on one server never meet: everything a client slices lives under its own id, and neither another
id nor a crafted one reaches it."""
import io
import json
import locale
import os
import re
import time
import zipfile

import pytest
from fastapi.testclient import TestClient

from lamina3d.web import app as webapp

MINE, YOURS = "0" * 32, "f" * 32
CUBE = {"mode": "stacked", "example": "cube", "params": '{"distribution":"count","count":3,"autofix":"off"}'}


@pytest.fixture
def api(jobs):
    return TestClient(webapp.app)


def test_a_client_cannot_reach_another_ones_job(api):
    job = api.post("/api/slice", data={"client": MINE, **CUBE}).json()["job"]
    assert api.get(f"/api/job/{MINE}/{job}/export").status_code == 200
    assert api.get(f"/api/job/{YOURS}/{job}/export").status_code == 404     # same job id, another client: nothing
    assert api.get(f"/api/job/{YOURS}/{job}/stl").status_code == 404
    assert api.get(f"/api/job/{YOURS}/{job}/source").status_code == 404


def test_a_newer_slice_stops_the_older_one_of_the_same_client(api):
    """The page keeps only its newest answer, so the server must not keep computing the others: they ran side by side
    under the GIL and made every slice of a busy page several times slower."""
    import threading
    got = {}
    slow = threading.Thread(target=lambda: got.update(old=api.post("/api/slice", data={"client": MINE, "mode": "stacked", "example": "wavy_torus"})))
    slow.start()
    for _ in range(600):                                                   # until the old one is really building
        if api.get("/api/progress", params={"client": MINE}).json():
            break
        time.sleep(0.05)
    assert api.post("/api/slice", data={"client": MINE, **CUBE}).status_code == 200
    slow.join()
    assert got["old"].status_code == 409, got["old"].text                 # stopped, not finished
    assert api.get("/api/session", params={"client": MINE}).json()["example"] == "cube"   # the newest is what resumes


def test_the_parts_are_announced_before_the_sheets_are_nested(api, monkeypatch):
    """The 3D view needs the parts, not where they lie on the sheets: while the sheets are still being nested,
    /api/progress already says where the parts are, and they are the very parts of the answer, which is the answer a
    slice without them gives."""
    from lamina3d.core import plan as core_plan
    monkeypatch.setenv("LAMINA_NO_REUSE", "1")          # both slices make their parts: the second does not take the first's
    seen, nest = {}, core_plan.nest

    def nesting(*a, **kw):                               # the build is past its parts, laying out the sheets: what does the page read now?
        seen.update(webapp.progress(MINE))
        return nest(*a, **kw)
    monkeypatch.setattr(core_plan, "nest", nesting)
    with api:                                            # served, as uvicorn serves it (its lifespan): the parts go to the page
        plan = api.post("/api/slice", data={"client": MINE, **CUBE}).json()["plan"]
    assert seen["progress"] == "nesting the parts on sheets" and seen["parts"].startswith(f"/jobs/{MINE}/ex_cube/parts.json?v="), seen
    # the file the URL names (the /jobs mount serves the real jobs folder, not the test's)
    early = json.loads((webapp.JOBS / seen["parts"].split("?")[0].removeprefix("/jobs/")).read_text())
    assert early["partial"] is True and "sheets" not in early and "timing" not in early
    pieces = lambda p: [(s["label"], pc["label"], pc["facets"]) for s in p["slices"] for pc in s["pieces"]]
    assert pieces(early) == pieces(plan)                 # the parts drawn early are the ones the answer draws
    assert all(pc["place"] is None for s in early["slices"] for pc in s["pieces"])
    assert core_plan.bar.parts is core_plan._NO_PARTS   # no longer served: core's no-op again, and no parts before the sheets
    seen.clear()
    alone = api.post("/api/slice", data={"client": MINE, **CUBE}).json()["plan"]
    assert seen and "parts" not in seen
    assert {k: v for k, v in plan.items() if k != "timing"} == {k: v for k, v in alone.items() if k != "timing"}


def test_the_page_gets_what_it_reads_of_each_part(api):
    """The answer leaves out what only the cut files read (page_plan): every part field the page's script reads is in it,
    none it left out is read, and the plan the downloads are made from keeps them all."""
    static = webapp.HERE / "static"
    js = "".join(f.read_text(encoding="utf-8") for f in [*static.glob("js/*.js"), *static.glob("*.js")])
    read = set(re.findall(r"\bpc\??\.(\w+)", js))
    anywhere = {n for owner, n in re.findall(r"(\w*)\??\.(\w+)", js) if owner != "state"} | set(re.findall(r"\[['\"](\w+)['\"]\]", js))
    assert read and not anywhere & webapp.NOT_FOR_PAGE, anywhere & webapp.NOT_FOR_PAGE   # state.lines: the dowel lines the form holds
    r = api.post("/api/slice", data={"client": MINE, **CUBE}).json()
    got = {k for s in r["plan"]["slices"] for pc in s["pieces"] for k in pc}
    assert not got & (webapp.NOT_FOR_PAGE | {"kerfed"}), got                   # no kerf: the outline is the part's facet
    assert read - got <= {"kerfed", "edges"}, read - got                       # folded alone has edges
    disk = json.loads((webapp.job_dir(MINE, r["job"]) / "plan.json").read_text())
    assert all({"kerfed", "placed", "kerfed_lines", "label_pos"} <= set(pc) for s in disk["slices"] for pc in s["pieces"])
    assert api.get(f"/api/job/{MINE}/{r['job']}/export", params={"fmt": "svg", "per_piece": 1}).status_code == 200
    kerfed = api.post("/api/slice", data={"client": MINE, **CUBE, "params": '{"distribution":"count","count":3,"autofix":"off","compensate":true,"kerf":0.3}'}).json()
    assert all(pc["kerfed"] != pc["facets"][0]["rings"] for s in kerfed["plan"]["slices"] for pc in s["pieces"])   # the guide's outline: kerf taken off
    folded = api.post("/api/slice", data={"client": MINE, "mode": "folded", "example": "fold_box", "params": '{"autofix":"off"}'}).json()
    assert all({"kerfed", "edges"} <= set(pc) for s in folded["plan"]["slices"] for pc in s["pieces"])   # a net is not its facets


def test_the_session_belongs_to_the_client(api):
    job = api.post("/api/slice", data={"client": MINE, **CUBE}).json()["job"]
    assert api.get("/api/session", params={"client": MINE}).json()["job"] == job
    assert api.get("/api/session", params={"client": YOURS}).json() == {}   # a second tab starts empty


@pytest.mark.parametrize("bad", ["", "short", "../../working-files", "0" * 65])
def test_an_id_that_is_not_a_plain_name_is_refused(api, bad):
    assert api.get("/api/session", params={"client": bad}).status_code == 400
    assert api.post("/api/slice", data={"client": bad, **CUBE}).status_code in (400, 422)   # bad id, or none at all


def test_an_idle_client_is_swept_and_nothing_else_is(api, tmp_path):
    api.post("/api/slice", data={"client": YOURS, **CUBE})
    old = time.time() - webapp.TTL - 60
    stranger = tmp_path / "6d7677097e99"; stranger.mkdir(); (stranger / "keep.stl").write_text("not ours")
    for d in (tmp_path / YOURS, stranger):
        os.utime(d, (old, old))
    api.post("/api/slice", data={"client": MINE, **CUBE})              # any slice sweeps what has timed out
    assert not (tmp_path / YOURS).exists() and (tmp_path / MINE).exists()
    assert (stranger / "keep.stl").exists()                            # a directory that is not a client id is left alone


def test_a_client_that_comes_back_after_its_timeout_starts_over(api, tmp_path):
    """Its own directory is swept by the same request that needs it: slicing has to work, not crash."""
    api.post("/api/slice", data={"client": MINE, **CUBE})
    old = time.time() - webapp.TTL - 60
    os.utime(tmp_path / MINE, (old, old))
    assert api.post("/api/slice", data={"client": MINE, **CUBE}).status_code == 200


def test_clear_my_data_deletes_that_client_and_nobody_else(api, tmp_path):
    api.post("/api/slice", data={"client": MINE, **CUBE}); api.post("/api/slice", data={"client": YOURS, **CUBE})
    assert api.delete("/api/session", params={"client": MINE}).status_code == 200
    assert not (tmp_path / MINE).exists() and (tmp_path / YOURS).exists()
    assert api.get("/api/session", params={"client": MINE}).json() == {}


def test_ttl_zero_never_sweeps(api, tmp_path, monkeypatch):
    monkeypatch.setattr(webapp, "TTL", 0)
    api.post("/api/slice", data={"client": YOURS, **CUBE})
    os.utime(tmp_path / YOURS, (0, 0))
    api.post("/api/slice", data={"client": MINE, **CUBE})
    assert (tmp_path / YOURS).exists()


def test_a_model_over_the_upload_limit_is_refused(api, monkeypatch):
    monkeypatch.setattr(webapp, "MAX_UPLOAD", 100)
    files = {"model": ("big.stl", b"x" * 101)}
    assert api.post("/api/slice", data={"client": MINE, "mode": "stacked"}, files=files).status_code == 413
    assert not list(webapp.JOBS.glob("*/*/upload.*"))                 # refused before anything reaches the disk


def test_the_solid_downloads_of_a_job(api):
    """STL of the assembly, and the prototype set: at a scale where the parts still print thick enough the zip is
    the plate and the parts; at a scale where they would not, the job is planned again and the zip says so."""
    job = api.post("/api/slice", data={"client": MINE, **CUBE}).json()["job"]
    stl = api.get(f"/api/job/{MINE}/{job}/stl")
    assert stl.status_code == 200 and len(stl.content) > 84                       # binary STL: header + triangles
    step = api.get(f"/api/job/{MINE}/{job}/step")                                 # the same as solids, for CAD
    assert step.status_code == 200 and step.content.startswith(b"ISO-10303-21;") and ".step" in step.headers["content-disposition"]
    assert api.get(f"/api/job/{MINE}/{job}/step", params={"part": "no such"}).status_code == 404
    one = api.get(f"/api/job/{MINE}/{job}/step", params={"body": 1})                # the whole model fused: one solid
    assert one.status_code == 200 and "onebody.step" in one.headers["content-disposition"] and one.content.count(b"MANIFOLD_SOLID_BREP(") == 1
    names = lambda r: zipfile.ZipFile(io.BytesIO(r.content)).namelist()
    called = lambda r: r.headers["content-disposition"].split('filename="')[1].rstrip('"')

    def section(r, head):
        """One section of the zip's README.txt (lamina3d/core/readme.py), its lines without their indent."""
        lines = zipfile.ZipFile(io.BytesIO(r.content)).read("README.txt").decode().splitlines()
        i = lines.index(head) + 1
        return [x.strip() for x in lines[i:lines.index("", i) if "" in lines[i:] else None]]
    same = api.get(f"/api/job/{MINE}/{job}/proto", params={"scale": 1, "offset": 0})
    # the job as it is, not planned again. Its notes say one thing (bugs/068): the top layer prints clean (hidden
    # marks), so it carries its number on a tag beside it (bugs/061); then the print settings written into the plate
    note, *settings = section(same, "NOTES")
    assert "plate.3mf carries the print settings" in settings[0]
    assert "plate.3mf" in names(same) and note.startswith("1 part(s) have no room") and "Z-3" in note
    assert called(same).endswith("_stacked_small-copy_x1.zip") and "assembly-key.txt" not in " ".join(names(same))   # a laser job's print
    assert section(same, "MACHINE AND MATERIAL") == ["For a 3D printer (FDM)."]
    thin = api.get(f"/api/job/{MINE}/{job}/proto", params={"scale": 0.1, "min_thick": 1.2})
    assert "plate.3mf" in names(thin) and section(thin, "NOTES")[0].startswith("re-planned at") and called(thin).endswith("_small-copy_x0.1.zip")
    fit = api.get(f"/api/job/{MINE}/{job}/fit", params={"scale": 1, "offset": 0.2, "step": 0.05})
    assert {"plate.3mf", "README.txt", "fit_0.25.stl", "fit_0.10.stl"} <= set(names(fit)) and called(fit).endswith("_print-fit-test_x1.zip")
    cut = api.get(f"/api/job/{MINE}/{job}/fitcut", params={"fmt": "svg", "step": 0.1})
    assert "README.txt" in names(cut) and {n.split("/")[0] for n in names(cut) if "/" in n} == {"fit_-0.20", "fit_-0.10", "fit_0.00", "fit_0.10", "fit_0.20"}
    assert called(cut).endswith("_cut-fit-test_svg.zip") and "LAYERS" in zipfile.ZipFile(io.BytesIO(cut.content)).read("README.txt").decode()
    kerf = api.get(f"/api/job/{MINE}/{job}/kerftest", params={"fmt": "svg,dxf"})
    assert called(kerf).endswith("_kerf-test_svg-dxf.zip") and sum(n.endswith((".svg", ".dxf")) for n in names(kerf)) == 2
    assert any(n.startswith("Push each square into the hole with the same value") for n in section(kerf, "NOTES"))
    assert not any("m to cut" in line for line in section(cut, "LAYERS"))   # the job's estimate is not the fit test's
    # the job printed at its own size: its print set is the plates, with the assembly key, as the sheets zip has it
    printed = api.post("/api/slice", data={"client": MINE, **CUBE, "params": '{"distribution":"count","count":3,"autofix":"off","printed":true}'}).json()["job"]
    plates = api.get(f"/api/job/{MINE}/{printed}/proto", params={"scale": 1})
    key = [n for n in names(plates) if n.endswith("assembly-key.txt")]
    assert called(plates).endswith("_stacked_print-plates.zip") and len(key) == 1 and "README.txt" in names(plates)
    assert section(plates, "PUT IT TOGETHER")[0] == f"Read {key[0]}: what each label means, and the order to build in."


def test_the_key_and_the_standoffs_download_on_their_own(api, jobs):
    """The Export tab gives each machine a button of its own: the assembly key as text, and the standoffs as the 3MF
    the sheets zip carries (fit=1: the fit test's). A job with no standoffs has no such file. The plan says whether
    the job has a fit test at all."""
    import json
    cube = api.post("/api/slice", data={"client": MINE, **CUBE}).json()
    key = api.get(f"/api/job/{MINE}/{cube['job']}/key")
    assert key.status_code == 200 and "assembly-key.txt" in key.headers["content-disposition"]
    assert all(pc["label"] in key.text for s in cube["plan"]["slices"] for pc in s["pieces"]), key.text[:300]
    assert cube["plan"]["fit_test"] is True and cube["plan"]["standoffs"] is None
    assert api.get(f"/api/job/{MINE}/{cube['job']}/standoffs").status_code == 404
    egg = api.post("/api/slice", data={"client": MINE, "mode": "stacked", "example": "egg", "params": json.dumps(
        {"space": 8, "connect": "standoff", "dowel_d": 5, "dowel_shape": "square", "thickness": 3, "autofix": "off"})}).json()
    n = len(egg["plan"]["standoffs"]["items"])
    own = api.get(f"/api/job/{MINE}/{egg['job']}/standoffs")
    assert own.content[:2] == b"PK" and f"3D-PRINT standoffs x{n}.3mf" in own.headers["content-disposition"]
    fit = api.get(f"/api/job/{MINE}/{egg['job']}/standoffs", params={"fit": 1})
    assert fit.content[:2] == b"PK" and "fit test 3D-PRINT standoffs x" in fit.headers["content-disposition"]
    # what the buttons say is read from the files: the fit test's standoffs as its 3MF holds them, a printed job's
    # print set as its zip holds it; a plain cut job has nothing to read
    made = len(re.findall(rb'<object id="\d+" name="', zipfile.ZipFile(io.BytesIO(fit.content)).read("3D/3dmodel.model")))
    assert api.get(f"/api/job/{MINE}/{egg['job']}/contents").json() == {"fit_standoffs": made} and made > 0
    assert api.get(f"/api/job/{MINE}/{cube['job']}/contents").json() == {}
    printed = api.post("/api/slice", data={"client": MINE, "mode": "stacked", "example": "cube", "params": json.dumps(
        {"distribution": "count", "count": 3, "autofix": "off", "printed": True, "sheet": [256, 256]})}).json()["job"]
    button = {"scale": 1, "offset": 0, "labels": "groove"}                 # the print set button's own settings
    names = api.get(f"/api/job/{MINE}/{printed}/contents", params=button).json()["print_set"]
    kept = list(jobs.rglob(f"{printed}/proto-*.zip"))
    proto = api.get(f"/api/job/{MINE}/{printed}/proto", params=button)
    assert "plate-1.3mf" in names and set(names) == set(zipfile.ZipFile(io.BytesIO(proto.content)).namelist())
    assert len(kept) == 1 and proto.content == kept[0].read_bytes()       # one build: the download is the zip /contents made
    api.get(f"/api/job/{MINE}/{printed}/proto", params={**button, "labels": "hole"})   # other settings: a new set, the old one gone
    assert [z.name for z in jobs.rglob(f"{printed}/proto-*.zip")] != [kept[0].name] and len(list(jobs.rglob(f"{printed}/proto-*.zip"))) == 1


def test_every_zip_carries_the_project_file_that_reopens_the_job(api):
    """A cut file or a printed part found later has to lead back to the model that made it: the zips carry the same
    project file the library's import reads (technique, every parameter, and an uploaded model itself)."""
    import json
    job = api.post("/api/slice", data={"client": MINE, **CUBE}).json()["job"]
    for url in (f"/api/job/{MINE}/{job}/export", f"/api/job/{MINE}/{job}/proto?scale=1"):
        z = zipfile.ZipFile(io.BytesIO(api.get(url).content))
        name = next(n for n in z.namelist() if n.endswith(".lamina.json"))
        proj = json.loads(z.read(name))
        assert proj["mode"] == "stacked" and proj["example"] == "cube" and proj["state"]["count"] == 3
        assert "model" not in proj                                       # a bundled example is named, not embedded


def test_a_model_s_name_may_have_any_letters(api, tmp_path, monkeypatch):
    """A Japanese file name on an English Windows answered 500: the name was written in the system's encoding, which has
    no such letters. So was the model's path, which holds the user's name. A job written before still opens."""
    monkeypatch.setattr(webapp, "JOBS", tmp_path / "ランプ" / "jobs")
    webapp.JOBS.mkdir(parents=True)
    model = {"model": ("ランプ.stl", (webapp.EXAMPLES / "cube.stl").read_bytes())}
    form = {"client": MINE, "mode": "stacked", "params": CUBE["params"]}
    got = api.post("/api/slice", data=form, files=model)
    assert got.status_code == 200, got.text
    job = got.json()["job"]
    assert api.post("/api/slice", data={**form, "job": job}).status_code == 200
    assert api.get(f"/api/job/{MINE}/{job}/source").json()["name"] == "ランプ.stl"
    assert api.get(f"/api/job/{MINE}/{job}/export?fmt=svg").status_code == 200
    if locale.getpreferredencoding(False).lower() not in ("utf-8", "utf8"):          # Windows: what 0.4.3 wrote
        (tmp_path / "old.txt").write_text("lámpara")
        assert webapp._line(tmp_path / "old.txt") == "lámpara"


def test_a_job_id_cannot_climb_out_of_its_client(api):
    assert api.get(f"/api/job/{MINE}/ex_.././ex_cube/export").status_code in (400, 404)
    assert api.post("/api/slice", data={"client": MINE, "mode": "stacked", "example": "../cube"}).status_code == 400


def test_an_export_zip_carries_the_project_file_the_page_saves(api):
    """The zip's project file says the layout version the page writes and reads, and the bug-report form offers every
    technique under the title the page sends (the page takes it from the schema)."""
    import json
    import pathlib
    job = api.post("/api/slice", data={"client": MINE, **CUBE}).json()["job"]
    z = zipfile.ZipFile(io.BytesIO(api.get(f"/api/job/{MINE}/{job}/export").content))
    proj = json.loads(z.read(next(n for n in z.namelist() if n.endswith(".lamina.json"))))
    assert proj["version"] == api.get("/api/project").json()["version"] == webapp.PROJECT_VERSION
    form = pathlib.Path(__file__).parent.parent / ".github/ISSUE_TEMPLATE/bug_report.yml"
    options = re.findall(r"^ +- (\S.*)$", form.read_text(encoding="utf-8").split("options:")[1].split("validations:")[0], re.M)
    assert sorted(options[:-1]) == sorted(m["title"] for m in api.get("/api/modes").json()) and options[-1].startswith("Not technique-specific")


def test_an_export_that_fails_answers_with_its_error_line(jobs, monkeypatch):
    """Bug 082: the page shows the first line of the answer's detail and saves nothing, as the browser build's worker
    answers. An export that raises is a 500 with the error's own line; a query the endpoint cannot read is a 422 with
    the field and what is wrong. Neither is an HTML page, neither carries a path."""
    api = TestClient(webapp.app, raise_server_exceptions=False)    # the server's own answer, not the exception in the test
    job = api.post("/api/slice", data={"client": MINE, **CUBE}).json()["job"]
    monkeypatch.setattr(webapp, "export", lambda *a, **k: (_ for _ in ()).throw(ValueError("no room for a label")))
    r = api.get(f"/api/job/{MINE}/{job}/export")
    assert r.status_code == 500 and r.json() == {"detail": "ValueError: no room for a label"}
    r = api.get(f"/api/job/{MINE}/{job}/export?labels=x")
    assert r.status_code == 422 and r.json()["detail"].startswith("labels: Input should be a valid integer"), r.json()
