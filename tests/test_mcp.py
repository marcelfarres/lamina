"""The MCP server (lamina3d/web/mcp.py), over HTTP as an assistant reaches it: the token is an HTTP header, which the SDK's
in-memory client does not have."""
import asyncio
import contextlib
import concurrent.futures
import datetime
import http.server
import io
import json
import os
import pathlib
import re
import socket
import ssl
import subprocess
import sys
import threading
import time
import zipfile
from types import SimpleNamespace

import httpx2
import pytest
import trimesh
import uvicorn
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import HTTPException
from fastapi.testclient import TestClient
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from serve import free_port
from lamina3d.web import app as A
from lamina3d.web import mcp as M

TAB = "t" * 32
SMALL = {"thickness": 3, "nx": 5, "ny": 4, "sheet": [100, 60], "split": False}     # bracket: parts bigger than the sheet


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    """The app with its MCP endpoint, served. Its jobs go to a directory of their own; off again afterwards, as the
    other test files know the app."""
    router, jobs = A.app.router, A.JOBS
    before = router.lifespan_context, list(router.routes)
    A.JOBS = tmp_path_factory.mktemp("mcp") / "jobs"
    A.JOBS.mkdir()
    M.enable()
    os.environ["LAMINA_OWN_FILES"] = "1"
    port = free_port()
    srv = uvicorn.Server(uvicorn.Config(M.app, port=port, log_level="warning"))
    th = threading.Thread(target=srv.run)
    th.start()
    try:
        while not srv.started:
            assert th.is_alive()
            time.sleep(0.05)
        yield f"http://127.0.0.1:{port}"
    finally:
        srv.should_exit = True
        th.join()
        A.JOBS, A.app.state.mcp = jobs, False
        del os.environ["LAMINA_OWN_FILES"]
        router.lifespan_context, router.routes[:] = before


def ask(base, token, name, args, heard=None, headers=None):
    """One tool called as an assistant calls it: its answer's text and pictures, and whether it is an error."""
    async def go():
        async def progress(done, total, message):
            if heard is not None:
                heard.append((done, message))
        async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}", **(headers or {})}, timeout=120) as h, \
                Client(streamable_http_client(f"{base}/mcp", http_client=h)) as c:
            return await c.call_tool(name, args, progress_callback=progress)
    r = asyncio.run(go())
    return SimpleNamespace(error=r.is_error, text="\n".join(b.text for b in r.content if b.type == "text"), pictures=[b for b in r.content if b.type == "image"])


@pytest.fixture
def tab(base):
    """A tab that sliced the bracket, with an assistant paired: page(...) slices as the page, tell(...) calls a tool."""
    A.clear(TAB)
    http = TestClient(A.app, base_url=base)

    def page(params, **form):
        r = http.post("/api/slice", data={"client": TAB, "mode": "interlocked", "example": "bracket", "params": json.dumps(params), **form})
        assert r.status_code == 200, r.text
        return r.json()

    page({**SMALL, "sheet": [600, 400]})
    r = http.post("/api/assistant", params={"client": TAB})
    assert r.status_code == 200, r.text
    token = r.json()["token"]
    heard = []

    def tell(name, headers=None, /, **args):
        return ask(base, token, name, args, heard, headers)

    return SimpleNamespace(page=page, tell=tell, http=http, token=token, heard=heard, session=lambda: A.session(TAB))


def plan_of(tab):
    return A._plan(TAB, tab.session()["job"])[1]


def test_only_a_paired_token_on_an_own_name_gets_in(tab, base):
    with httpx2.Client() as h:
        def call(token, **headers):
            return h.post(f"{base}/mcp", json={}, headers={"Authorization": f"Bearer {token}", **headers}).status_code
        assert h.post(f"{base}/mcp", json={}).status_code == 401
        assert call("x" * 43) == call(TAB) == 401                  # the client id is no token
        assert call(tab.token, Host="lamina.example.com") == 403               # DNS rebinding
        assert call(tab.token) not in (401, 403, 307)                          # in, and not sent on to /mcp/
        tab.http.delete("/api/assistant", params={"client": TAB})
        assert call(tab.token) == 401


def test_the_token_is_outside_the_served_jobs_and_a_new_pairing_ends_the_old(tab):
    assert A.assistants_file().parent == A.JOBS.parent and tab.token in A.assistants_file().read_text()
    assert not [f for f in A.JOBS.rglob("*") if f.is_file() and tab.token.encode() in f.read_bytes()]
    new = tab.http.post("/api/assistant", params={"client": TAB}).json()
    assert A.paired_client(tab.token) is None and A.paired_client(new["token"]) == TAB
    assert new["command"] == f'claude mcp add --transport http lamina {tab.http.base_url}/mcp --header "Authorization: Bearer {new["token"]}"'
    tab.http.delete("/api/assistant", params={"client": TAB})
    assert A.paired_client(new["token"]) is None and tab.session()["rev"] == 1   # the pairing ended, the work stays


def test_without_mcp_there_is_nothing_to_pair_with(base, monkeypatch):
    monkeypatch.setitem(A.app.state._state, "mcp", False)
    api = TestClient(A.app, base_url=base)
    assert api.post("/api/assistant", params={"client": TAB}).status_code == 404
    assert api.delete("/api/assistant", params={"client": TAB}).status_code == 404
    assert api.get("/api/assistant", params={"client": TAB}).status_code == 404
    assert api.post("/api/assistant/sent", params={"client": TAB}, json={}).status_code == 404
    assert "assistant" not in api.get("/api/project").json()


def test_the_digest_has_the_result_and_the_errors_with_numbered_fixes(tab):
    tab.page({**SMALL, "brief": "a shelf bracket"})
    text, c = tab.tell("get_state").text, plan_of(tab)["counts"]
    assert "since your last call" not in text                                  # its first call
    assert f"{c['parts']} parts on" in text and f"{c['errors']} errors" in text and c["errors"]
    assert "X-1: does not fit the sheet" in text and "[1] split oversize parts" in text
    assert "brief: a shelf bracket" in text and "the person sent you" not in text
    assert "sheet [100, 60] (default [600, 400])" in text and "by the person" in text
    assert len(text) < 5000                                                    # never the plan


def test_the_person_s_changes_are_told_once(tab):
    tab.tell("get_state")
    tab.page({**SMALL, "sheet": [600, 400], "nx": 4})
    tab.page({**SMALL, "sheet": [600, 400], "nx": 3})
    assert "since your last call the person changed: nx 5 → 3" in tab.tell("get_state").text
    assert "since your last call" not in tab.tell("get_state").text


def test_settings_are_described_from_the_schema(tab):
    text = tab.tell("describe_settings", names=["gap"]).text
    gap = next(p for p in A.MODES["interlocked"].all_params() if p.name == "gap")
    assert f"gap = {gap.default:g} mm | default {gap.default:g} mm | {gap.min:g} to {gap.max:g}" in text and gap.help in text
    every = tab.tell("describe_settings").text
    assert gap.help not in every and "\ngap = " in every and "\nkerf = " not in every   # kerf: only with `compensate`
    assert "no effect now: it needs compensate = on" in tab.tell("describe_settings", names=["kerf"]).text
    assert "no group" in tab.tell("describe_settings", group="nonsense").text.lower()


def test_a_change_slices_tells_the_stages_and_is_kept_for_the_page(tab):
    got = tab.tell("change_settings", set={"nx": 3}, why="fewer parts")
    assert not got.error and "you changed: nx 5 → 3" in got.text and "before: 12 parts" in got.text and len(got.pictures) == 1
    assert tab.heard and all(0 <= f <= 1 and m for f, m in tab.heard)
    s = tab.session()
    assert (s["rev"], s["by"], s["params"]["nx"], s["revs"][-1]["why"]) == (2, "assistant", 3, "fewer parts")
    kept = json.loads((A.client_dir(TAB) / "last_answer.json").read_text())    # what the page draws without slicing again
    assert kept["rev"] == 2 and kept["plan"]["params"]["nx"] == 3 and kept["sheets"]
    assert "since your last call" not in tab.tell("get_state").text            # its own change is not the person's


def test_a_value_out_of_range_is_said(tab):
    most = next(p for p in A.MODES["interlocked"].all_params() if p.name == "thickness").max
    got = tab.tell("change_settings", set={"sheet_margin": -5, "nx": 3.0}, why="try")
    assert "asked ≠ used: sheet_margin asked -5 mm, used 0 mm (min)" in got.text and "nx asked" not in got.text
    assert tab.session()["params"]["sheet_margin"] == 0 and most               # the form holds what is used


def test_what_cannot_be_set_is_refused_before_a_slice(tab):
    for change, word in (({"thicknes": 3}, "thickness"), ({"nx": "many"}, "nx cannot be"), ({"label_style": "loud"}, "position, code"), ({"sheet": [1]}, "sheet cannot be")):
        got = tab.tell("change_settings", set=change, why="try")
        assert got.error and word in got.text
    assert tab.tell("change_settings", set={"nx": 3}, why=" ").error
    assert tab.session()["rev"] == 1


def test_another_technique_keeps_the_settings_of_the_one_it_left(tab):
    tab.tell("change_settings", set={"nx": 3}, why="try")
    assert "technique interlocked → stacked" in tab.tell("change_settings", set={"distribution": "count", "count": 3}, technique="stacked", why="try").text
    s = tab.session()
    assert s["mode"] == "stacked" and "nx" not in s["params"] and s["memo"]["interlocked"]["nx"] == 3
    tab.tell("change_settings", set={}, technique="interlocked", why="back")
    assert tab.session()["params"]["nx"] == 3


def test_a_fix_is_applied_by_its_number(tab):
    tab.page(SMALL)
    assert "no fix was applied" in tab.tell("apply_fix", part="X-1", option=1).text      # numbers it has not seen
    text = tab.tell("inspect_parts", filter="errors").text
    n = int(re.search(r"\[(\d+)\] one long sheet", text)[1])
    got = tab.tell("apply_fix", part="X-1", option=n)
    assert tab.session()["params"]["one_sheet"] is True and "one long sheet" in got.text and "errors" in got.text
    assert tab.tell("apply_fix", part="X-1", option=99).error


def test_a_fix_adds_to_what_the_person_changed(tab):
    """A fix that moves or leaves out one part keeps what the person did to the others, as the page's applyFix does."""
    tab.page({"thickness": 3, "offset": {"R-4a": 1.0}, "skip": ["R-5a"]}, mode="radial")
    text = tab.tell("get_state").text
    who, n, part = re.search(r"  (\S+): .*?\[(\d+)\] move (\S+) ", text).groups()
    tab.tell("apply_fix", part=who, option=int(n))
    moved = tab.session()["params"]["offset"]
    assert moved["R-4a"] == 1.0 and part != "R-4a" and moved[part]
    who, n, part = re.search(r"  (\S+): .*?\[(\d+)\] delete (\S+)", tab.tell("get_state").text).groups()
    tab.tell("apply_fix", part=who, option=int(n))
    assert tab.session()["params"]["skip"] == ["R-5a", part]


def test_pictures_and_numbers(tab):
    got = tab.tell("view_3d", parts=["X-1"], views=["front", "top"])
    assert got.pictures[0].mime_type == "image/png" and "front: " in got.text and "X-1 | family X | X = " in got.text
    assert "Closest: " in tab.tell("view_3d", parts=["X-11"]).text
    sheet = tab.tell("view_sheet")
    assert sheet.pictures and "parts: " in sheet.text and "X-1" in sheet.text
    assert tab.tell("view_sheet", sheet=0).error and tab.tell("view_sheet", sheet=99).error
    rows = tab.tell("inspect_parts").text
    assert sum(" | sheet 1 | crosses " in r for r in rows.splitlines()) == plan_of(tab)["counts"]["parts"] and "crosses Y-1" in rows


def test_an_example_opens_and_the_stock_stays(tab):
    tab.page({**SMALL, "sheet": [500, 300], "split": True, "kerf": 0.2, "rotate": [0, 0, 90]})
    assert "cube" in tab.tell("open_model", example="nothing").text
    got = tab.tell("open_model", example="cube")
    s = tab.session()
    assert not got.error and s["job"] == "ex_cube" and s["mode"] == A.presets()["cube"]["mode"]
    assert (s["params"]["sheet"], s["params"]["kerf"], "rotate" in s["params"]) == ([500, 300], 0.2, False)


def test_an_example_brings_nothing_of_the_last_model(tab):
    """The dumbbell's radial has an axis of its own in each ball: they are not the bracket's when it turns radial."""
    tab.page({**SMALL, "sheet": [600, 400], "brief": "a gift"}, memo=json.dumps({"radial": {"count": 3}}))
    tab.tell("open_model", example="dumbbell")
    assert tab.session()["params"]["axes"] and tab.session()["memo"] == {} and tab.session()["params"]["brief"] == "a gift"
    tab.tell("open_model", example="bracket")
    tab.tell("change_settings", set={}, technique="radial", why="try")
    assert not tab.session()["params"].get("axes")


def test_a_tab_with_nothing_sliced_can_open_an_example(tab):
    A.clear(TAB)
    assert tab.tell("get_state").error
    assert not tab.tell("open_model", example="pyramid").error and tab.session()["rev"] == 1


CUBE = A.EXAMPLES / "cube.stl"


def upload_link(tab, name="lamp.stl"):
    text = tab.tell("open_model", upload=name).text
    return re.search(r'curl -sS -F "model=@(.+?)" (http\S+)', text)[2], text


def send(url, name="lamp.stl", data=None, **headers):
    return httpx2.post(url, files={"model": (name, data or CUBE.read_bytes())}, headers=headers, timeout=120)


def test_a_model_is_opened_from_one_place_at_a_time(tab):
    for args in ({}, {"example": "cube", "upload": "lamp.stl"}, {"file": str(CUBE), "link": "https://models.test/lamp.stl"}):
        got = tab.tell("open_model", **args)
        assert got.error and "exactly one" in got.text
    assert tab.session()["rev"] == 1


def test_an_upload_link_opens_the_model_in_its_tab_once(tab):
    """As a person's upload: the technique and its settings stay, what belonged to the bracket goes."""
    tab.page({**SMALL, "sheet": [600, 400], "rotate": [0, 0, 90]}, memo=json.dumps({"radial": {"axes": [[1, 2]], "count": 3}}))
    tab.tell("get_state")
    url, text = upload_link(tab, "my lamp.stl")
    assert 'Windows: curl.exe -sS -F "model=@my lamp.stl" ' + url in text and tab.session()["rev"] == 2
    once = url.rsplit("/", 1)[1]
    assert not [f for f in A.JOBS.parent.rglob("*") if once in f.name or f.is_file() and once.encode() in f.read_bytes()]   # the link itself is kept nowhere
    r = send(url, "my lamp.stl")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/plain")
    assert r.text.startswith("you opened my lamp.stl") and "· my lamp.stl (" in r.text and "result: " in r.text
    s = tab.session()
    assert (s["rev"], s["by"], s["mode"], s["revs"][-1]["why"]) == (3, "assistant", "interlocked", "opened my lamp.stl")
    assert (s["params"]["nx"], s["params"]["sheet"], "rotate" in s["params"], s["memo"]) == (5, [600, 400], False, {"radial": {"count": 3}})
    assert tab.http.get("/api/assistant", params={"client": TAB, "rev": 2}).json()["model"] == ["my lamp.stl", A.model_path(A.job_dir(TAB, s["job"])).stat().st_size]
    assert "my lamp.stl" in tab.tell("get_state").text
    again = send(url)
    assert again.status_code == 404 and "used already" in again.text and tab.session()["rev"] == 3


def test_of_two_uploads_at_once_one_gets_the_link(tab):
    url, _ = upload_link(tab)
    codes = []
    both = [threading.Thread(target=lambda: codes.append(send(url).status_code)) for _ in range(2)]
    for t in both:
        t.start()
    for t in both:
        t.join()
    assert sorted(codes) == [200, 404] and tab.session()["rev"] == 2


def test_a_file_is_claimed_once(tmp_path):
    """Windows tells two deletes at once, one in three times, that both did it."""
    def both(f, mark):
        gate = threading.Barrier(2)

        def go():
            gate.wait()
            return A.claim(f, mark)
        return sorted(t.result() for t in [pool.submit(go), pool.submit(go)])
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        for i in range(300):
            (tmp_path / str(i)).touch()
            assert both(tmp_path / str(i), tmp_path / f"{i}.mark") == [False, True]
    assert not list(tmp_path.iterdir())


def test_an_upload_link_ends_with_its_time_and_with_the_pairing(tab, monkeypatch):
    url, _ = upload_link(tab)
    monkeypatch.setattr(M.time, "time", lambda now=time.time: now() + M.UPLOAD_LIFE + 1)
    assert send(url).status_code == 404
    monkeypatch.undo()
    for end in (tab.http.delete, tab.http.post):                               # disconnected; another assistant paired
        A._pair(TAB, tab.token)
        url, _ = upload_link(tab)
        assert end("/api/assistant", params={"client": TAB}).status_code == 200
        assert send(url).status_code == 404
    assert tab.session()["rev"] == 1


def test_a_refused_upload_says_why_and_changes_nothing(tab, monkeypatch):
    url, _ = upload_link(tab)
    assert send(url, Host="lamina.example.com").status_code == 403             # and the link is still good
    r = send(url, "lamp.txt")
    assert r.status_code == 400 and "unsupported file type .txt" in r.text
    r = send(upload_link(tab)[0], data=b"no mesh at all")
    assert r.status_code == 400 and "the project is as it was" in r.text
    url, _ = upload_link(tab)
    monkeypatch.setattr(A, "MAX_UPLOAD", 100)
    assert send(url).status_code == 413
    assert tab.session()["rev"] == 1 and tab.session()["job"] == "ex_bracket"
    assert "no model file" in tab.tell("open_model", upload="lamp.txt").text
    assert tab.tell("open_model", upload="$(calc).stl").error                  # the name goes into a command
    url, _ = upload_link(tab)
    monkeypatch.setitem(A.app.state._state, "mcp", False)
    assert send(url).json() == {"detail": "Not Found"}


def test_a_file_of_this_computer_opens_by_its_path(tab, base, tmp_path, monkeypatch):
    lamp = tmp_path / "lamp.STL"
    lamp.write_bytes(CUBE.read_bytes())
    (tmp_path / "secret.txt").write_text("secret")
    (tmp_path / "dir.stl").mkdir()
    for path, word in ((tmp_path / "secret.txt", "no model file"), (tmp_path / "nothing.txt", "no model file"), (tmp_path / "nothing.stl", "no such file"),
                       (tmp_path / "dir.stl", "no such file"), ("lamp.stl", "whole path")):
        got = tab.tell("open_model", file=str(path))
        assert got.error and word in got.text and tab.session()["rev"] == 1
    if os.name == "nt":                                      # another computer's: opening it would send it this account's sign-in
        for path in (r"\\127.0.0.1\c$\lamp.stl", "//127.0.0.1/c$/lamp.stl", r"\\?\UNC\127.0.0.1\c$\lamp.stl"):
            assert "whole path" in tab.tell("open_model", file=path).text
    for header in ("X-Forwarded-For", "Forwarded", "X-Real-IP", "Via"):
        got = tab.tell("open_model", {header: "203.0.113.7"}, file=str(lamp))
        assert got.error and "`upload`" in got.text
    assert tab.tell("open_model", {"Host": "lamina.local"}, file=str(lamp)).error
    monkeypatch.setattr(M.os.path, "exists", lambda f, real=os.path.exists: f == "/.dockerenv" or real(f))
    assert "container" in tab.tell("open_model", file=str(lamp)).text
    monkeypatch.undo()
    got = tab.tell("open_model", file=str(lamp))
    assert not got.error and got.text.startswith("you opened lamp.STL") and got.pictures and tab.session()["rev"] == 2
    assert A.model_name(A.job_dir(TAB, tab.session()["job"])) == "lamp.STL"
    A.clear(TAB)                                             # a tab with nothing sliced opens one too
    assert not tab.tell("open_model", file=str(lamp)).error and (tab.session()["rev"], tab.session()["mode"]) == (1, "stacked")


def test_no_path_is_read_unless_lamina_was_started_for_it(tab, tmp_path, monkeypatch):
    """Behind a proxy that says nothing of itself, a call from anywhere looks like one from this computer."""
    trimesh.creation.box((60, 50, 40)).export(tmp_path / "secret part.stl")
    monkeypatch.delenv("LAMINA_OWN_FILES")
    got = tab.tell("open_model", file=str(tmp_path / "secret part.stl"))
    assert got.error and "Use `upload`" in got.text and tab.session()["rev"] == 1


def test_the_settings_of_the_last_model_are_the_page_s_list():
    js = (A.HERE / "static" / "js" / "form.js").read_text(encoding="utf-8")
    assert set(re.findall(r"'(\w+)'", re.search(r"MODEL_BOUND=\[(.*?)\]", js, re.S)[1])) == M.MODEL_BOUND


class Site(http.server.BaseHTTPRequestHandler):
    """The web, on this computer: what a link of models.test answers."""
    def do_GET(self):
        go = {"/private": "https://10.0.0.1/lamp.stl", "/http": "http://models.test/lamp.stl", "/round": "/round", "/moved": "/lamp.stl?x=1"}.get(self.path)
        self.send_response(302 if go else 404 if self.path == "/gone.stl" else 200)
        if go:
            self.send_header("Location", go)
        if self.path == "/download":
            self.send_header("Content-Disposition", 'attachment; filename="../lamp.stl"')
        self.send_header("Content-Type", "text/html" if self.path == "/page.stl" else "application/octet-stream")
        if self.path == "/half.stl":
            self.send_header("Content-Length", "1000")
        self.end_headers()
        with contextlib.suppress(OSError):                   # the other end stops reading when it has enough
            for _ in range(400 if self.path in ("/endless.stl", "/slow.stl") else 0):
                self.wfile.write(b"x" * (1 if self.path == "/slow.stl" else 10_000))
                time.sleep(0.05 if self.path == "/slow.stl" else 0)
            self.wfile.write(b"x" if self.path == "/half.stl" else CUBE.read_bytes())

    def log_message(self, *a):
        pass


@pytest.fixture
def web(tmp_path, monkeypatch):
    """models.test: to Lamina it has a public address and a good certificate. The one seam is M._dial, which connects to
    that address: here it goes to this computer and trusts the test's certificate. Names and addresses are checked as ever."""
    key, name = ec.generate_private_key(ec.SECP256R1()), x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "models.test")])
    now = datetime.datetime.now(datetime.UTC)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(1)
            .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("models.test")]), False).sign(key, hashes.SHA256()))
    pem = tmp_path / "cert.pem"
    pem.write_bytes(cert.public_bytes(serialization.Encoding.PEM) + key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    site = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(pem)
    site.socket = tls.wrap_socket(site.socket, server_side=True)
    th = threading.Thread(target=site.serve_forever)
    th.start()
    names, dialled, real = {"models.test": ["93.184.215.14"], "other.test": ["93.184.215.14"], "both.test": ["93.184.215.14", "10.0.0.1"]}, [], socket.getaddrinfo
    monkeypatch.setattr(M.socket, "getaddrinfo", lambda host, *a, **k: [(2, 1, 6, "", (ip, 443)) for ip in names[host]] if host in names else real(host, *a, **k))

    def dial(address, host, left):
        dialled.append(address)
        return ssl.create_default_context(cafile=pem).wrap_socket(socket.create_connection(site.server_address, timeout=5), server_hostname=host)
    monkeypatch.setattr(M, "_dial", dial)
    yield dialled
    site.shutdown()
    th.join()
    site.server_close()


def test_a_link_is_downloaded_from_the_address_that_was_checked(tab, web):
    got = tab.tell("open_model", link="https://models.test/moved")             # the name comes from where it led
    assert not got.error and got.text.startswith("you opened lamp.stl") and got.pictures and web == ["93.184.215.14"] * 2
    s = tab.session()
    assert s["params"]["nx"] == 5 and (A.job_dir(TAB, s["job"]) / "upload.stl").read_bytes() == CUBE.read_bytes()
    assert M._download("https://models.test/download") == ("lamp.stl", CUBE.read_bytes())


def test_a_link_into_a_private_network_is_never_dialled(tab, web):
    for host in ("127.0.0.1", "10.0.0.1", "169.254.169.254", "100.64.0.1", "0.0.0.1", "224.0.1.1", "[::1]", "[fe80::1]", "[fd00::1]", "[::ffff:10.0.0.1]", "[::ffff:8.8.8.8]",
                 "[64:ff9b::a00:1]", "[2002:a00:1::1]", "[::a00:1]", "localhost", "both.test"):
        got = tab.tell("open_model", link=f"https://{host}/lamp.stl")
        assert got.error and "not a public internet address" in got.text, host
    for link in ("http://models.test/lamp.stl", "https://models.test:8443/lamp.stl", "https://me:pw@models.test/lamp.stl", "file:///etc/lamp.stl", "https:///lamp.stl", "https://[x/lamp.stl"):
        got = tab.tell("open_model", link=link)
        assert got.error and "plain https links only" in got.text, link
    assert web == [] and tab.session()["rev"] == 1
    for path, word in (("private", "10.0.0.1 is not a public"), ("http", "plain https links only"), ("round", "more than three")):
        web.clear()
        with pytest.raises(M.ToolError, match=word):
            M._download(f"https://models.test/{path}")
        assert len(web) == (4 if path == "round" else 1)


def test_a_download_that_is_no_model_stops(web, monkeypatch):
    for link, word in (("models.test/gone.stl", "answered 404"), ("models.test/page.stl", "a web page"), ("models.test/lamp", "no model file"), ("models.test/half.stl", "half way|IncompleteRead"),
                       ("other.test/lamp.stl", "certificate")):
        with pytest.raises(M.ToolError, match=word):
            M._download(f"https://{link}")
    monkeypatch.setattr(A, "MAX_UPLOAD", 1_000_000)
    with pytest.raises(M.ToolError, match="bigger than the 1 MB"):             # it never said how long it is
        M._download("https://models.test/endless.stl")
    monkeypatch.setattr(M, "LINK_TIME", 1.0)
    t0 = time.monotonic()
    with pytest.raises(M.ToolError, match="took longer"):                      # each byte comes in time, the file does not
        M._download("https://models.test/slow.stl")
    assert time.monotonic() - t0 < 10


def test_an_export_is_a_link_that_works(tab):
    text = tab.tell("export", kind="cut_files", formats=["svg"]).text
    url = next(x for x in text.splitlines() if x.startswith("http"))
    r = httpx2.get(url)
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert TAB not in text                                   # the client id opens the tab itself: who has a link must not have that
    assert httpx2.get(url.replace("ex_bracket", "ex_egg")).status_code == httpx2.get(url.replace("cut_files", "source")).status_code == 404
    assert tab.tell("export", kind="stl", formats=["svg"]).error and tab.tell("export", kind="standoffs").error
    tab.http.delete("/api/assistant", params={"client": TAB})
    assert httpx2.get(url).status_code == 404                # it ends with the pairing


def test_the_tests_to_cut_and_the_small_copy_are_exports_too(tab):
    """What the Export tab offers beside the sheets, each as the page's own button gives it: the fit test and the kerf
    test of a cut job, and its small copy for a 3D printer."""
    def got(kind, **args):
        r = httpx2.get(next(x for x in tab.tell("export", kind=kind, **args).text.splitlines() if x.startswith("http")), timeout=120)
        assert r.status_code == 200, r.text
        return r.headers["content-disposition"], zipfile.ZipFile(io.BytesIO(r.content))
    assert "cut-fit-test_svg-dxf" in got("fit_test")[0] and "cut-fit-test_pdf" in got("fit_test", formats=["pdf"])[0]
    assert "kerf-test" in got("kerf_test")[0]
    name, small = got("small_copy", scale=0.4)
    assert "small-copy_x0.4" in name and any(n.endswith(".3mf") for n in small.namelist())
    assert "small-copy_x0.5" in got("small_copy")[0]                          # as the page's box opens
    assert "small_copy" in tab.tell("export", kind="print_set").text          # a cut job has no print set
    assert tab.tell("export", kind="small_copy", scale=0).error and tab.tell("export", kind="stl", scale=0.5).error
    link = next(x for x in tab.tell("export", kind="small_copy").text.splitlines() if x.startswith("http"))
    assert httpx2.get(link.replace("scale=0.5", "scale=nan")).status_code == 400

    tab.page({**SMALL, "printed": True, "material": "PETG", "slot_offset": 0.35})
    name, plates = got("print_set")
    readme = "".join(plates.read(n).decode() for n in plates.namelist() if n.endswith("README.txt"))
    assert "print-plates" in name and readme and "wider than the material in the print" not in readme   # the job's own slots, not 0.2 mm
    assert "print-fit-test" in got("fit_test")[0]
    assert "print_set" in tab.tell("export", kind="small_copy").text and "cut by" in tab.tell("export", kind="kerf_test").text
    assert httpx2.get(link).status_code == 400                                # an older link, on a project that is printed now


def news(tab, rev=-1):
    r = tab.http.get("/api/assistant", params={"client": TAB, "rev": rev})
    assert r.status_code == 200, r.text
    return r.json()


def show(tab, **what):
    return tab.http.post("/api/assistant/sent", params={"client": TAB}, json=what)


def test_the_page_hears_what_the_assistant_did_and_little_else(tab):
    quiet = news(tab, rev=1)
    assert quiet == {"paired": True, "seen": None, "rev": 1, "by": "page", "pointed": [], "sent": {}, "ask": None}     # nothing new: nothing sent
    assert tab.http.get("/api/project").json()["assistant"] is True
    tab.tell("change_settings", set={"nx": 3}, why="fewer parts")
    tab.tell("change_settings", set={"ny": 3}, why="and fewer again")
    got = news(tab, rev=1)
    assert (got["rev"], got["by"], got["params"]["nx"], got["mode"], got["job"]) == (3, "assistant", 3, "interlocked", "ex_bracket")
    assert [(c["rev"], c["why"]) for c in got["changes"]] == [(2, "fewer parts"), (3, "and fewer again")] and 0 <= got["seen"] < 60
    assert tab.token not in json.dumps(got) and "params" not in news(tab, rev=3)
    tab.http.delete("/api/assistant", params={"client": TAB})
    assert news(tab, rev=3)["paired"] is False


def test_what_the_person_sends_is_told_as_new_once_and_drawn(tab):
    before = tab.tell("view_3d", views=["front"]).pictures[0].data
    x1 = next(pc for sl in plan_of(tab)["slices"] for pc in sl["pieces"] if pc["label"] == "X-1")
    at = [x1["facets"][0]["M"][i][3] for i in range(3)]
    assert show(tab, parts=["X-1", "Y-9"], points=[{"name": "P1", "xyz": at, "part": "X-1"}], note="too thin here").status_code == 200
    said = '"too thin here" · parts X-1, Y-9 · P1 (' + ", ".join(f"{v:.1f}" for v in at) + ") on X-1"
    assert f"NEW, the person sent you: {said}" in tab.tell("inspect_parts", labels=["X-1"]).text
    again = tab.tell("get_state").text
    assert f"the person sent you: {said}" in again and "NEW" not in again
    got = tab.tell("view_3d", views=["front"])
    assert "X-1 | family X" in got.text and "Y-9" not in got.text and got.pictures[0].data != before   # the part that is there, and the point
    assert "X-2 | family X" in tab.tell("view_3d", parts=["X-2"], views=["front"]).text
    tab.tell("open_model", example="cube")                                     # another model: what was sent is not about it
    assert "the person sent you" not in tab.tell("get_state").text


def test_what_is_sent_is_checked(tab):
    point = {"name": "P1", "xyz": [0, 0, 0], "part": None}
    for bad in ({"parts": ["x" * 41]}, {"points": [point] * 51}, {"points": [{**point, "name": "<b>"}]}, {"points": [{**point, "xyz": [0, 0]}]}, {"note": "n" * 1001}):
        assert show(tab, **bad).status_code == 422, bad
    nan = tab.http.post("/api/assistant/sent", params={"client": TAB}, content='{"points": [{"name": "P1", "xyz": [NaN, 0, 0]}]}', headers={"content-type": "application/json"})
    assert nan.status_code == 422
    A.clear(TAB)
    assert show(tab, note="hello").status_code == 409


def test_the_assistant_points_and_a_new_model_takes_its_marks_away(tab):
    assert tab.tell("point_at", note="here").error and tab.tell("point_at", note=" ", parts=["X-1"]).error
    assert tab.tell("point_at", note="here", point=[1, 2]).error and "Closest" in tab.tell("point_at", note="here", parts=["X-11"]).text
    assert "A1 is in the person's page, on X-1" in tab.tell("point_at", note="this one is weak", parts=["X-1"]).text
    assert "A2" in tab.tell("point_at", note="and here", point=[1, 2, 3.5]).text
    assert news(tab)["pointed"] == [{"name": "A1", "parts": ["X-1"], "xyz": None, "note": "this one is weak"},
                                    {"name": "A2", "parts": [], "xyz": [1, 2, 3.5], "note": "and here"}]
    tab.http.delete("/api/assistant/pointed", params={"client": TAB})
    assert news(tab)["pointed"] == []
    tab.tell("point_at", note="this one is weak", parts=["X-1"])
    tab.tell("open_model", example="cube")
    assert news(tab)["pointed"] == []


def test_the_brief_is_a_setting_both_sides_write(tab):
    form = {**SMALL, "sheet": [600, 400], "brief": ""}
    assert tab.tell("change_settings", set={}, why="try", brief="x" * 601).error
    tab.tell("change_settings", set={}, why="you told me", brief=" a lamp for the hall ")
    tab.page({**form, "ny": 3}, base_rev=1)                                    # a form from before it
    assert tab.session()["params"]["brief"] == "a lamp for the hall" and "brief: a lamp for the hall" in tab.tell("get_state").text
    tab.page({**form, "ny": 3, "brief": "a lamp for the garden"})
    assert "brief a lamp for the hall → a lamp for the garden" in tab.tell("get_state").text
    jd, plan = A._plan(TAB, tab.session()["job"])
    assert json.loads(A.project_file(TAB, jd, plan)[1])["state"]["brief"] == "a lamp for the garden"


def test_what_the_page_does_for_the_assistant_is_asked_once_and_told(tab, monkeypatch):
    """The library is the page's (tests/ui/test_assistant.py drives the real one): here, what goes between the two."""
    told = []

    def page(error):
        while not (ask := news(tab)["ask"]):
            time.sleep(0.05)
        told.append(ask)
        assert news(tab)["ask"] is None                      # a second tab on this client does not do it again
        for who in ("0" * 16, ask["id"]):                    # a late answer to an older one is not this one's
            assert tab.http.post("/api/assistant/answer", params={"client": TAB}, json={"id": who, "text": f"from {who}", "error": error}).status_code == 200

    for error in (False, True):
        t = threading.Thread(target=page, args=(error,)); t.start()
        got = tab.tell("library", action="open", name="Lamp", version="v1.2"); t.join()
        assert got.error is error and f"from {told[-1]['id']}" in got.text
    assert [told[0][k] for k in ("do", "name", "rev")] == ["open", "Lamp", "1.2"] and told[0]["id"] != told[1]["id"]
    monkeypatch.setattr(M, "CLAIM", 0.5)
    got = tab.tell("library", action="list")
    assert got.error and "nothing was done" in got.text and news(tab)["ask"] is None   # given up: a page that comes back does not do it late
    assert tab.tell("library", action="open").error


def test_two_asks_at_once_are_both_done(tab):
    def page():
        for _ in range(2):
            while not (ask := news(tab)["ask"]):
                time.sleep(0.02)
            tab.http.post("/api/assistant/answer", params={"client": TAB}, json={"id": ask["id"], "text": f"did {ask['do']}"})
    t = threading.Thread(target=page)
    t.start()
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        a, b = pool.submit(tab.tell, "library", action="list"), pool.submit(tab.tell, "set_up")
        assert "did list" in a.result(20).text and "did set_up" in b.result(20).text
    t.join()
    assert not [f for f in A.client_dir(TAB).iterdir() if f.name.startswith(("ask-", "answer-"))]


def test_calls_at_once_all_get_an_answer(tab):
    """What the assistant saw last is written by each call, and read by the one beside it."""
    with concurrent.futures.ThreadPoolExecutor(6) as pool:
        got = list(pool.map(lambda _: tab.tell("get_state"), range(60)))
    assert not [g.text for g in got if g.error]


def test_a_form_that_names_every_setting_changes_only_its_own(tab):
    """open_model names only the example's settings; the page's form then names them all, at their defaults."""
    tab.tell("open_model", example="cube")
    s = tab.session()
    tab.tell("change_settings", set={"gap": 7}, why="try")
    full = {p.name: p.default for p in A.MODES[s["mode"]].all_params()} | s["params"]
    assert "gap" in full and tab.page({**full, "thickness": 4}, mode=s["mode"], job="ex_cube", base_rev=s["rev"])["merged"]
    assert (tab.session()["params"]["gap"], tab.session()["params"]["thickness"]) == (7, 4)


def test_an_old_form_keeps_what_the_assistant_changed(tab):
    """The page's form is up to one poll old when the person moves a slider: rev 1 here, while the assistant made rev 2."""
    form = {**SMALL, "sheet": [600, 400]}
    tab.tell("change_settings", set={"nx": 3, "gap": 7}, why="fewer")
    got = tab.page({**form, "ny": 3, "gap": 9}, base_rev=1)
    assert got["merged"] is True and got["rev"] == 3
    p = tab.session()["params"]
    assert (p["nx"], p["ny"], p["gap"]) == (3, 3, 9)                           # the assistant's, the person's, and the person's where both changed it
    got = tab.page({**form, "ny": 4})                                          # a page that does not say: its form as it is
    assert "merged" not in got and tab.session()["params"]["nx"] == 5
    tab.tell("open_model", example="cube")
    tab.page({**form, "ny": 4, "gap": 5}, base_rev=4)                          # …and the model the assistant opened stays
    s = tab.session()
    assert (s["job"], s["mode"], s["params"]["gap"]) == ("ex_cube", "radial", 5)


@contextlib.contextmanager
def held(monkeypatch, by):
    """The build of the first slice by `by` waits at its first stage until the test lets it go on."""
    started, go, real, first = threading.Event(), threading.Event(), A.build, [True]

    def build(*a, **k):
        if first and A._running[TAB][0] == by:
            first.clear()
            started.set()
            assert go.wait(30)
        return real(*a, **k)
    monkeypatch.setattr(A, "build", build)
    try:
        yield started, go
    finally:
        go.set()


def test_the_person_s_own_undo_stays_undone(tab):
    """Undo pressed while the answer to the change still travels: the form is based on the revision before both. What
    the page itself sent since is no news to it; what the assistant changed beside it stays."""
    tab.page({**SMALL, "nx": 3}, base_rev=1)
    tab.page(SMALL, base_rev=1)
    assert tab.session()["params"]["nx"] == 5
    tab.page({**SMALL, "nx": 3}, base_rev=3)
    tab.tell("change_settings", set={"ny": 3}, why="fewer")
    tab.page(SMALL, base_rev=3)
    s = tab.session()["params"]
    assert (s["nx"], s["ny"]) == (5, 3)
    tab.page({**SMALL, "nx": 3}, base_rev=3)                 # and a change made twice, with the assistant's newer one between
    tab.tell("change_settings", set={"nx": 4}, why="one more")
    tab.page({**SMALL, "nx": 3, "ny": 3}, base_rev=3)
    assert tab.session()["params"]["nx"] == 4


def test_another_model_opened_meanwhile_gets_none_of_the_last_one_s_settings(tab):
    tab.tell("change_settings", set={"rotate": [0, 0, 45], "size": [200, 0, 0]}, why="turned")
    r = tab.http.post("/api/slice", data={"client": TAB, "mode": "stacked", "params": json.dumps({"thickness": 5}), "example": "egg", "base_rev": 1})
    assert r.status_code == 200 and "merged" not in r.json()
    assert tab.session()["job"] == "ex_egg" and tab.session()["params"] == {"thickness": 5}


BAD = [("thickness", "nan"), ("skip", {"a": 1}), ("skip", [1]), ("sheet", [100]), ("sheet", ["a", 2]), ("rotate", [0, 0, None]),
       ("offset", {"X-1": "a"}), ("offset", [1]), ("extra_x", [[1]])]


def test_a_value_of_the_wrong_shape_is_refused(tab):
    """The page draws what the session holds, on every reload too: a value it cannot draw must not get there."""
    for name, v in BAD:
        got = tab.tell("change_settings", set={name: v, "nx": 3}, why="x")
        assert got.error and f"{name} cannot be" in got.text, (name, v, got.text)
    assert tab.session()["rev"] == 1 and plan_of(tab)["params"]["nx"] == 5
    pivot = next(p for m in A.MODES.values() for p in m.all_params() if p.name == "pivot")   # the one map of points
    assert M._value(pivot, {"X-1": [1, 2, 3]}) == {"X-1": [1, 2, 3]}
    with pytest.raises(M.ToolError, match="pivot cannot be"):
        M._value(pivot, {"X-1": 3})


def test_every_shape_the_examples_use_is_taken():
    params = {p.name: p for m in A.MODES.values() for p in m.all_params()}
    for ex, preset in A.presets().items():
        for name, v in preset["params"].items():
            if name in params and params[name].group != "hidden":
                assert M._norm(M._value({p.name: p for p in A.MODES[preset["mode"]].all_params()}.get(name, params[name]), v)) == M._norm(v), (ex, name)
    for p in params.values():
        if p.group != "hidden":
            M._value(p, p.default)


def test_the_assistant_waits_for_the_person_s_slice(tab, monkeypatch):
    tab.tell("get_state")
    form, got = {**SMALL, "sheet": [600, 400]}, {}
    with held(monkeypatch, "page") as (started, go):
        page = threading.Thread(target=lambda: got.update(page=tab.page({**form, "ny": 3})))
        page.start()
        assert started.wait(30)
        tool = threading.Thread(target=lambda: got.update(tool=tab.tell("change_settings", set={"nx": 3}, why="fewer")))
        tool.start()
        time.sleep(1.5)
        assert A._running[TAB][0] == "page"                                    # it did not start, and did not stop the page's
        go.set()
        page.join()
        tool.join()
    s = tab.session()
    assert got["page"]["rev"] == 2 and (s["rev"], s["params"]["nx"], s["params"]["ny"]) == (3, 3, 3)
    assert "since your last call the person changed: ny 4 → 3" in got["tool"].text and "you changed: nx 5 → 3" in got["tool"].text


def test_an_assistant_that_waited_too_long_is_told_why(tab, monkeypatch):
    monkeypatch.setattr(A, "PAGE_WAIT", 0.3)
    monkeypatch.setitem(A._running, TAB, ("page", -1))
    got = tab.tell("change_settings", set={"nx": 3}, why="fewer")
    assert not got.error and "the person is slicing" in got.text and "NOT made" in got.text and tab.session()["rev"] == 1


def test_the_person_s_slice_stops_the_assistant_s(tab, monkeypatch):
    tab.tell("get_state")
    got = {}
    with held(monkeypatch, "assistant") as (started, go):
        tool = threading.Thread(target=lambda: got.update(tool=tab.tell("change_settings", set={"nx": 3}, why="fewer")))
        tool.start()
        assert started.wait(30)
        tab.page({**SMALL, "sheet": [600, 400], "ny": 3})
        go.set()
        tool.join()
    s = tab.session()
    assert (s["rev"], s["by"], s["params"]["nx"], s["params"]["ny"]) == (2, "page", 5, 3)
    assert not got["tool"].error and "the person changed the settings while you worked" in got["tool"].text
    assert "ny 4 → 3" in got["tool"].text and not A._running


def test_two_worker_processes_keep_the_person_s_change_and_every_revision(tab, monkeypatch):
    """docker-compose.yml runs two workers, and neither knows what the other slices: here the test takes that knowledge
    away (_latest, _running). The assistant's change made beside the person's is refused and it is told so; the
    person's, made beside the assistant's, is the newest, and the assistant finds its own undone."""
    tab.tell("get_state")
    form, got = {**SMALL, "sheet": [600, 400]}, {}
    with held(monkeypatch, "assistant") as (started, go):
        tool = threading.Thread(target=lambda: got.update(tool=tab.tell("change_settings", set={"nx": 3}, why="fewer")))
        tool.start()
        assert started.wait(30)
        n = A._latest[TAB]
        tab.page({**form, "ny": 3})
        A._latest[TAB] = n
        go.set()
        tool.join()
    assert "NOT made" in got["tool"].text and [(r["rev"], r["by"]) for r in tab.session()["revs"]] == [(1, "page"), (2, "page")]
    assert (plan_of(tab)["params"]["nx"], plan_of(tab)["params"]["ny"]) == (5, 3)   # the downloads are made from the plan on disk: the person's, not the refused one's
    with held(monkeypatch, "page") as (started, go):
        page = threading.Thread(target=lambda: got.update(page=tab.page({**form, "ny": 5}, base_rev=2)))
        page.start()
        assert started.wait(30)
        n = A._latest[TAB]
        del A._running[TAB]
        tab.tell("change_settings", set={"nx": 3}, why="fewer")
        A._latest[TAB] = n
        go.set()
        page.join()
    assert got["page"]["rev"] == 4 and [r["by"] for r in tab.session()["revs"]] == ["page", "page", "assistant", "page"]
    assert "nx 3 → 5" in tab.tell("get_state").text


def test_a_slice_replaced_after_its_last_stage_writes_nothing(tab, monkeypatch):
    """Between the last stage and the session a newer slice may start: the old one must not write over what that one reads."""
    real = A.measure_sheets

    def late(*a):
        A._latest[TAB] = -1
        return real(*a)
    monkeypatch.setattr(A, "measure_sheets", late)
    with pytest.raises(HTTPException) as e:
        A.run_slice(TAB, "interlocked", json.dumps(SMALL), example="bracket", by="assistant")
    assert e.value.status_code == 409 and tab.session()["rev"] == 1


def test_docker_s_app_has_the_assistant_only_when_asked():
    """`uvicorn lamina3d.web.mcp:app`, as the image starts it: the switch is read while the module loads."""
    for asked, has in (("1", True), ("", False)):
        out = subprocess.run([sys.executable, "-c", "from lamina3d.web.mcp import app; print(getattr(app.state, 'mcp', False))"], cwd=pathlib.Path(__file__).parent.parent, capture_output=True, text=True,
                             env={**os.environ, "LAMINA_MCP": asked}, timeout=120)
        assert out.stdout.strip() == str(has), out.stderr[-500:]


def test_a_technique_starts_with_its_own_settings_as_in_the_page(tab):
    """hole_d is a common setting of most techniques, and folded's own: the holes of one are not those of the other."""
    tab.page({"thickness": 3, "hole_d": 0.5}, mode="stacked")
    tab.tell("change_settings", set={}, technique="folded", why="folds")
    assert "hole_d" not in tab.session()["params"] and tab.session()["params"]["thickness"] == 3

def test_the_lights_stay_when_both_change_something(tab):
    """The page never sends its lights: a form without them did not take them out."""
    lit = {"light": True, "lights": [{"lm": 800}], "room": {"show": True}}
    tab.page({**SMALL, **lit})
    rev = tab.session()["rev"]
    tab.tell("change_settings", set={"gap": 7}, why="try")
    assert tab.page({**SMALL, "nx": 3}, base_rev=rev)["merged"]
    p = tab.session()["params"]
    assert (p["gap"], p["nx"]) == (7, 3) and {k: p.get(k) for k in lit} == lit

@pytest.mark.parametrize("own", [False, True])
def test_a_model_file_opens_without_the_lamp_that_was_there(tab, tmp_path, own):
    """A lamp example's light and dark room go with it, a room of the person's own stays (main.js newModel)."""
    room = {"show": True, "size": 3} if own else A.presets()["bell_lamp"]["params"]["room"]
    tab.page({**SMALL, "light": True, "room": room})
    (tmp_path / "cube.stl").write_bytes(CUBE.read_bytes())
    assert not tab.tell("open_model", file=str(tmp_path / "cube.stl")).error
    p = tab.session()["params"]
    assert "light" not in p and p.get("room") == (room if own else None)

def test_the_kerf_test_comes_in_every_file_type(tab):
    link = next(x for x in tab.tell("export", kind="kerf_test", formats=["svg", "dxf", "pdf", "eps"]).text.splitlines() if x.startswith("http"))
    names = zipfile.ZipFile(io.BytesIO(httpx2.get(link, timeout=120).content)).namelist()
    assert {n.rsplit(".", 1)[-1] for n in names} >= {"svg", "dxf", "pdf", "eps"}, names

def test_an_example_of_another_machine_is_opened_by_the_page(tab):
    """The machines with their kerf, fit and bed are the page's list: an example that needs another one is its to open."""
    tab.page({**SMALL, "material": "cardboard", "machine": "co2"})
    asked = []

    def page():
        while not (ask := news(tab)["ask"]):
            time.sleep(0.05)
        asked.append(ask)
        tab.http.post("/api/assistant/answer", params={"client": TAB}, json={"id": ask["id"], "text": "opened"})
    t = threading.Thread(target=page)
    t.start()
    got = tab.tell("open_model", example="fold_box")
    t.join()
    assert not got.error and [asked[0][k] for k in ("do", "name")] == ["example", "fold_box"]
