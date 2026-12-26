# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Marcel Farres and contributors. https://github.com/marcelfarres/lamina
"""Web UI + API.  Run from the repo root:   uv run uvicorn lamina3d.web.app:app --reload --port 8000

Every request carries a client id — a random secret the browser tab keeps — and everything that client makes lives
under working-files/jobs/<client>/, so several people can use one server without seeing each other's work.

POST /api/slice        multipart: client, mode, params=<json>, and one of  model=<file> | example=<name> | job=<id> (re-slice the same model)
                       base_rev=<n> (optional): the revision the form is based on; when that is an old one, the form's own changes go on top
                       of the session's settings and the answer says `merged`: true
                       → {job, plan (with 3D facets + sheet placement), sheets: [svg…], estimate: {total, sheets} (cut/score/engrave mm, pierces), model: url of the processed mesh (STL), rev}
GET  /api/modes        mode schemas (drive the form)
GET  /api/examples     bundled test models
GET  /api/project      {version}: the project file layout this server writes (and the page saves)
GET  /api/session?client=<id>                                                  → what that client sliced last; `rev` counts its slices and `by` says
                       who made the last one (page | assistant), `revs` the settings of the last ones
GET  /api/progress?client=<id>                                                 → the stage the client's slice is in; model and
                       parts: where its preview mesh and its parts before nesting (the plan with `partial`: true) are, once written
GET  /api/job/{client}/{job}/export?fmt=svg,dxf,pdf,eps&labels=1&per_piece=0&grouped=1   → zip of cut files
GET  /api/job/{client}/{job}/stl?part=<label>                                  → assembled solid (or one part) as STL
GET  /api/job/{client}/{job}/step?part=<label>                                 → the same as STEP: true solids for CAD
GET  /api/job/{client}/{job}/key?units=mm                                      → the assembly key, as text
GET  /api/job/{client}/{job}/standoffs?fit=0                                   → the standoffs' 3MF (fit=1: the fit test's)
GET  /api/job/{client}/{job}/contents?<proto's settings>                       → {print_set: [names in the zip], fit_standoffs: n}

Only while this server has its MCP endpoint (lamina3d/web/mcp.py with LAMINA_MCP=1; 404 without it), and only on this server's own names:
POST   /api/assistant?client=<id>        → {token, url, command}: pairs an assistant with this client's tab (a new token replaces the old one)
GET    /api/assistant?client=<id>&rev=<n> → {paired, seen: seconds since its last call, rev, by, pointed: [{name, parts, xyz, note}], sent, ask: what the page is to do, told once}, and when the
                                           session's `rev` is not <n>: its mode, params, job, example, `model`: [name, bytes] of an uploaded one, memo and `changes`: [{rev, why}] of the assistant
DELETE /api/assistant?client=<id>        → {}: the token no longer works
POST   /api/assistant/answer?client=<id> body=json {id, text, error}  → {}: what came of an `ask`
POST   /api/assistant/sent?client=<id>   body=json {parts, points: [{name, xyz, part}], note}  → {}: what the person shows the assistant
DELETE /api/assistant/pointed?client=<id> → {}: the assistant's marks are taken away
GET    /api/assistant/file/<seal>/<job>/<kind>[?fmt=svg,dxf]  → a file of the project, by a link the assistant was given (lamina3d/web/mcp.py export)
POST   /api/assistant/upload/<once>      multipart: model=<file>: opens the model in the tab this one-use link is for (lamina3d/web/mcp.py) → the digest, as text

Only with LAMINA_LIBRARY=<folder> set (the library kept by this server, for every browser; 404 without it), and only
on this server's own names (403 else: library_host):
GET    /api/library                      → {name, problem, files: [{file, size, mtime}]}: the project files in the folder
GET    /api/library/<file>               → the file as it is
PUT    /api/library/<file>[?expect=absent | ?size=&mtime=]  body=text  → {size, mtime}; 412 when the file is no longer
                                           what the page compared (not there / exactly that size and mtime)
DELETE /api/library/<file>[?size=&mtime=] → {removed}: with size and mtime, only while the file still has them
"""

from __future__ import annotations
import base64, contextlib, errno, hashlib, hmac, io, ipaddress, itertools, json, os, pathlib, re, secrets, shutil, stat, sys, tempfile, threading, time, zipfile
from typing import Annotated, Literal
from fastapi import Depends, FastAPI, UploadFile, File, Form, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field, FiniteFloat
from lamina3d.core import progress as build_progress
from lamina3d.core.plan import build, MODES, swap_in
from lamina3d.core.mesh import CAD_SUFFIXES
from lamina3d.core.export import design_name, export, key_text, measure_sheets, svg_doc, items_for_sheet, sheet_title
from lamina3d.core.calibrate import kerf_test
from lamina3d.core.solid import fit_plan, fit_set, fit_sheets, proto_plan, proto_set, solid_bytes, standoff_files

HERE = pathlib.Path(__file__).resolve().parent
# Jobs go under the folder Lamina is started from: the repo, /app in Docker and the browser, the starter's own folder.
JOBS = pathlib.Path("working-files", "jobs").resolve()
JOBS.mkdir(parents=True, exist_ok=True)


def bundled(name):
    """examples/ and CHANGELOG.md sit beside web/ in the repo; the installed package (uvx lamina3d) carries them inside web/."""
    return HERE / name if (HERE / name).exists() else HERE.parents[1] / name


EXAMPLES = bundled("examples")
MESH_SUFFIXES = {".stl", ".obj", ".3mf", ".ply", ".off", ".glb", ".gltf"} | CAD_SUFFIXES
CLIENT_ID = re.compile(r"[A-Za-z0-9_-]{16,64}")  # long enough that nobody guesses somebody else's
JOB_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")  # no dots: these two build every path under jobs/


def inside(base: pathlib.Path, *parts: str, status: int = 400) -> pathlib.Path:
    """A path under `base` built from request values. The ids are matched against CLIENT_ID / JOB_ID first, which admit
    neither a separator nor a dot; this then normalises the joined path and checks it still starts with the base — the
    one shape of check a code scanner recognises, so every path under jobs/ is seen to be safe, not only known to be."""
    p = os.path.normpath(os.path.join(base, *parts))
    if not p.startswith(os.path.normpath(base) + os.sep):
        raise HTTPException(status, "bad path")
    return pathlib.Path(p)


def client_dir(client: str) -> pathlib.Path:
    """The client's own directory. Its id is the only way in — nothing under jobs/ can be listed — so one person's
    models, cut files and session stay out of reach of everyone else on the server."""
    if not CLIENT_ID.fullmatch(client):
        raise HTTPException(400, "bad client id")
    return inside(JOBS, client)


def job_dir(client: str, job: str) -> pathlib.Path:
    if not JOB_ID.fullmatch(job):
        raise HTTPException(400, "bad job id")
    return inside(client_dir(client), job)


TTL = float(os.environ.get("LAMINA_TTL_HOURS", 24)) * 3600  # 0 = never: only "clear my data" deletes
# No cap by default: this server is your own computer, and the only real limit is the memory the slice needs. Set
# LAMINA_MAX_UPLOAD_MB when you put it on a public address, where a stranger's 2 GB scan is not yours to hold.
MAX_UPLOAD = int(float(os.environ.get("LAMINA_MAX_UPLOAD_MB", 0)) * 1e6)
# The library kept by this server, for every browser that opens the page (a Docker volume above all). Unset, and in
# the browser build: the page keeps its projects in the browser or in a folder linked there, and no api/library
# answers. No accounts: whoever can open the page can read, change and delete the projects in this folder.
LIBRARY = pathlib.Path(os.environ["LAMINA_LIBRARY"]).expanduser().resolve() if os.environ.get("LAMINA_LIBRARY") else None
# Names the library also answers on, besides this server's own addresses (own_host): a reverse proxy's domain, say.
# Comma-separated, without a port
HOSTS = {h.strip().lower() for h in os.environ.get("LAMINA_HOSTS", "").split(",") if h.strip()}


def sweep():
    """Drop clients nobody has touched for LAMINA_TTL_HOURS. A closed tab cannot tell us it is gone (and a refresh
    would look the same), so the models, cut files and session of an idle one time out instead of piling up.
    Only directories that are client ids: anything else under jobs/ was put there by someone else and is not ours
    to delete."""
    if TTL <= 0:
        return
    for d in JOBS.iterdir():
        if d.is_dir() and CLIENT_ID.fullmatch(d.name) and d.stat().st_mtime < time.time() - TTL:
            shutil.rmtree(d, ignore_errors=True)


def _line(f):
    """A name or a path this server keeps in a file, in any letters. A job from before 0.5.0 has the system's encoding."""
    try:
        return f.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return f.read_text()


def model_path(jd) -> pathlib.Path:
    """The model file a job is of."""
    return pathlib.Path(_line(jd / "source.txt"))


def model_name(jd):
    """The model's own file name: kept in name.txt for uploads (the copy itself is renamed), else the example's."""
    return _line(jd / "name.txt").strip() if (jd / "name.txt").exists() else model_path(jd).name


def model_b64(jd):
    """The uploaded model by name and as base64: what a project file embeds, so a cut file leads back to its model."""
    return {"name": model_name(jd), "b64": base64.b64encode(model_path(jd).read_bytes()).decode()}


@contextlib.asynccontextmanager
async def serving(_app):
    """The parts before nesting go to the page only while the app is served (_parts): a process that just imports this
    module — the tests, the browser build, which puts in its own — keeps core's no-op, and its builds make no second plan."""
    before, build_progress.parts = build_progress.parts, _parts
    try:
        yield
    finally:
        build_progress.parts = before


app = FastAPI(title="Lamina", lifespan=serving)

# Where the build is up to, so the page can say "sectioning 12 / 29 · 48 %" instead of "slicing…" for a minute. A
# slice runs in the threadpool, one build per thread, so the file to write to rides on the thread that is building.
_building = threading.local()
# Each change on the page sends a slice, and the page throws away all but the newest answer. The server used to
# compute every one to the end anyway, so a slider dragged across five values ran five builds side by side, each five
# times slower under the GIL. Now a client's newer slice stops its older one at the older one's next stage.
_latest: dict[str, int] = {}                       # client → the number of the slice it sent last
_numbers = itertools.count()
# The person at the page wins over a paired assistant: an assistant's slice waits for the page's to finish, and the
# page's stops the assistant's. So the server knows whose slice runs. The lock makes "does the page slice?" and the
# claim one step, and "am I still the newest?" and the session's write another.
# ponytail: per process, as _latest is. With WEB_CONCURRENCY > 1 the two can land in different workers and run side by
# side: the session is read again just before it is written (_run_slice), so the person still wins and no revision
# number is used twice. A lock file would close the last milliseconds
_running: dict[str, tuple[str, int]] = {}          # client → (page | assistant, number) of its slice under way
_claims = threading.Lock()
PAGE_WAIT = 60.0                                   # s an assistant waits for the page's slice
REVS = 20                                          # how many revisions' settings a session keeps


REPLACED = "a newer slice of this page replaced this one"


class Superseded(Exception):
    """A newer slice of the same client started: nobody is waiting for this one's answer."""


def _superseded():
    if getattr(_building, "client", None) and _latest.get(_building.client) != _building.n:
        raise Superseded


def _url(path):
    """A file the build has written under the jobs tree, as the page fetches it: a new URL each time it is written."""
    return f"/jobs/{pathlib.Path(path).resolve().relative_to(JOBS.resolve()).as_posix()}?v={int(time.time() * 1000)}"


def _report(text, frac, artifact=None):
    _superseded()
    f = getattr(_building, "file", None)
    if getattr(_building, "tell", None):
        _building.tell(text, frac)                 # whoever asked for this slice and is not the page (lamina3d/web/mcp.py)
    if f:
        if artifact:              # a file the build has already written, under the jobs tree: the page can fetch it
            _building.model = _url(artifact)
        _building.stage = text, frac
        d = {"progress": text, "frac": frac}
        # the mesh and the parts stay in every later stage too: the page reads this file twice a second, and the stage
        # that wrote the mesh is over in milliseconds — announced once, it would be missed nearly every time
        for k in ("model", "parts"):
            if getattr(_building, k, None):
                d[k] = getattr(_building, k)
        # two slices of one client at once share this file, and a stage half written is not worth failing a build
        # over: all it ever does is draw a progress bar
        with contextlib.suppress(OSError):
            f.write_text(json.dumps(d))


def _parts(plan):
    """The parts, cut and not yet nested (lamina3d.core.progress.parts), beside the job for the 3D view: it draws them while
    the sheets are laid out, nearly half of a slice. Announced at once, in the stage under way: the next stage comes
    only once the nesting is done. A newer slice of the page stops this one here, before its parts are written."""
    _superseded()
    jd = getattr(_building, "job", None)
    if jd:
        text = json.dumps(plan)                    # now: the build's own lists grow after this call
        if swap_in(lambda tmp: tmp.write_text(text), jd / "parts.json"):   # beside, then swapped in: the page may still be reading the last one
            _building.parts = _url(jd / "parts.json")
            _report(*_building.stage)


build_progress.report = _report


@app.get("/api/progress")
def progress(client: str):
    """The stage the client's slice is in. Nothing readable (no build yet, or a stage half written) = empty."""
    try:
        return json.loads((client_dir(client) / "progress.json").read_text())
    except (OSError, ValueError):
        return {}


@app.exception_handler(Exception)
async def failed(request: Request, e: Exception):
    """An error nothing caught (an export that fails) answers as the browser build's worker does: the error's own line
    as the detail, not an HTML page the page cannot read. The traceback stays in the server's log."""
    return JSONResponse({"detail": f"{type(e).__name__}: {e}"}, status_code=500)


@app.exception_handler(RequestValidationError)
async def unreadable(request: Request, e: RequestValidationError):
    """A request the endpoint cannot read answers 422 with one line, `<field>: <what is wrong>`, not FastAPI's list."""
    first = e.errors()[0]
    return JSONResponse({"detail": f"{'.'.join(map(str, first['loc'][1:]))}: {first['msg']}"}, status_code=422)


@app.middleware("http")
async def refuse_oversize_bodies(request, call_next):
    """The upload cap before the body is read: the multipart parser spools the whole request to disk before a handler
    sees it, so a request that announces more than the cap (plus room for the form fields) is refused unread. The
    library has its own cap (library_cap): a project file carries its model as base64, a third bigger than the model."""
    if MAX_UPLOAD and not request.url.path.startswith("/api/library/") and int(request.headers.get("content-length") or 0) > MAX_UPLOAD + 1_000_000:
        return Response("request too large", status_code=413)
    return await call_next(request)


# a 15 MB slice answer travels as 1-2 MB: level 1 is most of the saving for a tenth of the time of the default 9; zips are left as they are
app.add_middleware(GZipMiddleware, minimum_size=100_000, compresslevel=1)


app.mount("/jobs", StaticFiles(directory=JOBS), name="jobs")
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")


@app.get("/")
def index():
    return FileResponse(HERE / "static" / "index.html")


@app.get("/changelog.md")
def changelog():
    """What's new, read from the one CHANGELOG.md in the repo — the published build copies it here too, so the
    dialog fetches the same relative path whichever way Lamina is being run."""
    return FileResponse(bundled("CHANGELOG.md"), media_type="text/markdown")


@app.get("/api/modes")
def modes():
    return [m.schema() for m in MODES.values()]


# The project file's layout version. The page writes it when it saves, this server writes it into every export zip, and
# the page reads it back to tell an old project from a current one (before 4 a `size` ran along the view's axes, from
# 4 on along the model's; before 5 the seams had other numbers and the labels other places, which the page says): one
# number, here, so no writer can claim a layout it does not write. Bump it when the layout changes, and give the page's
# openProjectText (lamina3d/web/static/js/project.js) the migration for the version below.
PROJECT_VERSION = 6


@app.get("/api/project")
def project():
    """What the page needs to know about project files before it saves one, and with LAMINA_LIBRARY set, `library`:
    the server's folder by name, and what is wrong with it ('' when nothing). A field of this call, not a call of its
    own: the page asks it first thing, and lamina3d/web/static/browser.js takes a 404 from the first call for "no server here"
    and runs the page without one."""
    out = {"version": PROJECT_VERSION}
    if getattr(app.state, "mcp", False):
        out["assistant"] = True                    # an assistant can be paired: the page shows its button (lamina3d/web/static/js/assistant.js)
    if LIBRARY:
        out["library"] = {"name": LIBRARY.name, "problem": library_problem()}
    return out


# ---------------------------------------------------------------- the library kept by this server (LAMINA_LIBRARY)
# What the page's serverStore (lamina3d/web/static/js/store.js) calls: the same list, read, write, remove and conditional remove
# the browser's own store answers. The folder is flat, one <name>_v<rev>.lamina.json per revision, as a linked folder.
# What library.js's legal() leaves in a file name; lib_path checks the ending every project file has and where it leads.
# One class and no ending in the pattern: nothing to backtrack over, however long the name
LIB_FILE = re.compile(r'[^\\/:*?"<>|\x00-\x1f]+')


def os_reason(e: OSError) -> str:
    """What the page is told of an OS error: the system's own words (Permission denied, No space left on device), never
    the exception's text, which can carry a path on the server."""
    return e.strerror or type(e).__name__


def library_cap() -> int:
    """The biggest project file the library takes. A project carries its model as base64 (4/3 of the model): with
    LAMINA_MAX_UPLOAD_MB set, the project of the biggest model the server takes, plus 1 MB for settings and picture.
    Unset, 2^29 bytes (537 MB): Chrome cannot build a longer text, so no project a page sends is refused, and a runaway
    request still cannot fill the disk."""
    return MAX_UPLOAD * 4 // 3 + 1_000_000 if MAX_UPLOAD else 1 << 29


def library_problem() -> str:
    """'' while the server can write into its library folder, else what is wrong and the fix, in plain words. Asked as
    the server starts (said once on its output), by api/project, by every listing and by a write that failed, so the
    page's folder line follows a fix without a restart."""
    try:
        LIBRARY.mkdir(parents=True, exist_ok=True)   # named but not made yet: a first run without Docker
        fd, probe = tempfile.mkstemp(dir=LIBRARY, prefix=".", suffix=".probe")
        os.close(fd)
        os.unlink(probe)
        return ""
    except OSError as e:
        uid = os.getuid() if hasattr(os, "getuid") else None   # 1000 in the Docker image (the Dockerfile's useradd)
        fix = ("It is mounted read-only: remove :ro from its volume line." if e.errno == errno.EROFS
               else f"On the host, give the folder to user {uid}: sudo chown -R {uid} /path/to/the/folder" if uid is not None
               else "Check that it exists and that the user who started Lamina may write to it.")
        return f"The server cannot write to its library folder {LIBRARY.name} ({os_reason(e)}). {fix}"


def sweep_library():
    """The side files of a write or of the probe whose process was killed half way, once they are an hour old: a write
    under way keeps its own side file's time fresh."""
    with contextlib.suppress(OSError):
        for f in [*LIBRARY.glob(".*.tmp"), *LIBRARY.glob(".*.probe")]:
            with contextlib.suppress(OSError):
                if f.stat().st_mtime < time.time() - 3600:
                    f.unlink()


if LIBRARY:
    sweep_library()
    if _problem := library_problem():
        print(f"Lamina: {_problem}", file=sys.stderr, flush=True)

# a Host header: an address in brackets (v6) or a name or v4 address, with or without a port
HOST = re.compile(r"\[([0-9a-f:.]+)\](?::\d+)?|([^:\[\]]+)(?::\d+)?")


def own_host(host: str) -> bool:
    """A name the library answers on: an address (v4 or v6), a name with no dot (localhost, a computer on the LAN), one
    that ends in .local, .lan or .home.arpa, or one in LAMINA_HOSTS. A web page elsewhere can point its own name at
    this server (DNS rebinding) and read the library from its visitor's browser: the Host it sends is then its own name."""
    m = HOST.fullmatch(host.lower())
    if not m:
        return False
    name = m[1] or m[2]
    with contextlib.suppress(ValueError):
        return bool(ipaddress.ip_address(name))
    return name in HOSTS or bool(re.fullmatch(r"[a-z0-9_-]+", name)) or name.endswith((".local", ".lan", ".home.arpa"))


def refuse_strange_host(host: str, what: str):
    if not own_host(host):
        raise HTTPException(403, f"{what} does not answer on the name {host!r}. If that is your own name for this server "
                                 "(a reverse proxy, for example), add it to the setting LAMINA_HOSTS and start the server again.")


def library_host(request: Request):
    """Every /api/library call: 404 while this server keeps no library, 403 on a name that is not its own (own_host)."""
    if LIBRARY is None:
        raise HTTPException(404)
    refuse_strange_host(request.headers.get("host", ""), "The library")


def assistant_host(request: Request):
    """Every /api/assistant call: 404 while this server has no MCP endpoint (lamina3d/web/mcp.py sets app.state.mcp), 403 on a
    name that is not its own, as the library."""
    if not getattr(app.state, "mcp", False):
        raise HTTPException(404)
    refuse_strange_host(request.headers.get("host", ""), "The assistant's endpoint")


ON_OWN_HOST = [Depends(library_host)]


def lib_path(file: str) -> pathlib.Path:
    """The library's file for a name the page sent: the library's own kind of name (no separator, no dot first, no
    `..`, the project ending), no link (the listing does not show one), then where it leads, resolved: straight inside
    the folder."""
    ok = file.endswith(".lamina.json") and LIB_FILE.fullmatch(file) and not file.startswith(".") and ".." not in file and not (LIBRARY / file).is_symlink()
    p = (LIBRARY / file).resolve() if ok else None
    if p is None or p.parent != LIBRARY:
        raise HTTPException(400, f"{file!r} is not the name of a project file in the library")
    return p


@contextlib.contextmanager
def library_lock():
    """One change at a time in the folder, across every worker process (WEB_CONCURRENCY > 1): a write's swap and the
    size and time it answers, and a conditional remove's compare and delete, never interleave.
    ponytail: an OS lock on a file in the folder holds for the processes of one machine (the kernel lets go when one
    dies); servers on two machines sharing one network folder would need the file server's own locking."""
    with open(LIBRARY / ".lamina.lock", "a+b") as f:
        if os.name == "nt":
            import msvcrt                                    # imported here: the browser build has neither module
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)    # tries for 10 s, then OSError
            try:
                yield
            finally:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX)                    # let go when the file closes
            yield


def mtime_ms(st) -> int:
    return st.st_mtime_ns // 1_000_000                       # the page's own unit (File.lastModified)


def now_at(p: pathlib.Path):
    """(size, mtime) of the project file at p, as the listing shows it; None when the listing shows none (no file, or a
    folder with the name)."""
    try:
        st = os.stat(p)
    except FileNotFoundError:
        return None
    return (st.st_size, mtime_ms(st)) if stat.S_ISREG(st.st_mode) else None


@app.get("/api/library", dependencies=ON_OWN_HOST)
def library_list():
    """Every project file straight in the folder, by name, size and time (links and sub-folders left out, so nothing
    outside shows even its size), with what is wrong with the folder for the page's folder line."""
    files = []
    try:
        with os.scandir(LIBRARY) as it:
            for e in it:
                with contextlib.suppress(OSError):           # gone between its name and its size: not there
                    if e.name.endswith(".lamina.json") and e.is_file(follow_symlinks=False):
                        st = e.stat(follow_symlinks=False)
                        files.append({"file": e.name, "size": st.st_size, "mtime": mtime_ms(st)})
    except OSError as err:
        raise HTTPException(503, library_problem() or f"The server cannot read its library folder {LIBRARY.name} ({os_reason(err)}).") from None
    return {"name": LIBRARY.name, "problem": library_problem(), "files": sorted(files, key=lambda f: f["file"])}


@app.get("/api/library/{file:path}", dependencies=ON_OWN_HOST)
def library_read(file: str):
    """A project file as it is, streamed from the file opened here: a big project is never held whole in memory, and a
    write swapped in meanwhile does not change what this read sends."""
    p = lib_path(file)
    try:
        f = open(p, "rb")                                    # noqa: SIM115 — closed by chunks() as the answer ends
    except FileNotFoundError:
        raise HTTPException(404, f"{file} is not in the library") from None
    except OSError as e:
        raise HTTPException(503, f"{file} could not be read in {LIBRARY.name} ({os_reason(e)}).") from None

    def chunks():
        with f:
            yield from iter(lambda: f.read(1 << 20), b"")
    return StreamingResponse(chunks(), media_type="application/json")


def _settle(f, tmp: str):
    f.flush()
    os.fsync(f.fileno())
    os.chmod(tmp, 0o644)                                     # mkstemp's 0600 would keep the file from the host's own user


def _swap_in(tmp: str, p: pathlib.Path, file: str, check: bool, want) -> dict:
    with library_lock():
        if check and now_at(p) != want:
            raise HTTPException(412, f"{file} changed in {LIBRARY.name} since the page listed it.")
        for wait in (0.05, 0.1, 0.2, 0.4, 0.8, None):
            try:
                os.replace(tmp, p)
                break
            except PermissionError:                          # Windows refuses while a read still has the old file open
                if os.name != "nt" or wait is None:
                    raise
                time.sleep(wait)
        st = os.stat(p)
    return {"size": st.st_size, "mtime": mtime_ms(st)}


@app.put("/api/library/{file:path}", dependencies=ON_OWN_HOST)
async def library_write(file: str, request: Request, expect: Literal["absent"] | None = None, size: int | None = None,
                        mtime: int | None = None):
    """The file swapped in whole: the body goes to a dot-file beside it first (no listing shows it), flushed to the
    disk, then swapped in, so a write that fails or stops half way leaves the old file as it was. Answers the size and
    time the listing will show. Counted as it comes: a body that announces no length is capped too. With expect=absent
    the file must not be there, with size and mtime it must still have them: what the page compared before it wrote,
    checked under the lock as the file is swapped in (other browsers write too), else 412 and nothing changes. The file
    work runs in the threadpool: a big project's write and fsync would hold every other request."""
    p, cap = lib_path(file), library_cap()
    check, want = expect == "absent" or size is not None or mtime is not None, None if expect == "absent" else (size, mtime)
    big = f"This project is bigger than the {cap // 1_000_000} MB this server's library takes. Use export to keep it as a file."
    if int(request.headers.get("content-length") or 0) > cap:
        raise HTTPException(413, big)
    try:
        fd, tmp = await run_in_threadpool(tempfile.mkstemp, dir=LIBRARY, prefix=".", suffix=".tmp")
    except OSError as e:
        raise HTTPException(503, library_problem() or f"{file} could not be written in {LIBRARY.name} ({os_reason(e)}).") from None
    try:
        with os.fdopen(fd, "wb") as f:
            n = 0
            async for chunk in request.stream():
                n += len(chunk)
                if n > cap:
                    raise HTTPException(413, big)
                await run_in_threadpool(f.write, chunk)
            await run_in_threadpool(_settle, f, tmp)
        return await run_in_threadpool(_swap_in, tmp, p, file, check, want)
    except OSError as e:
        raise HTTPException(503, library_problem() or f"{file} could not be written in {LIBRARY.name} ({os_reason(e)}).") from None
    finally:
        with contextlib.suppress(OSError):                   # swapped in, it is gone already
            os.unlink(tmp)


@app.delete("/api/library/{file:path}", dependencies=ON_OWN_HOST)
def library_remove(file: str, size: int | None = None, mtime: int | None = None):
    """The file deleted. With `size` and `mtime`, only while it still has them (the page's removeIf), checked and
    deleted under the lock, so a write that lands meanwhile stays. `removed` is true when it is gone, also when it was."""
    p = lib_path(file)
    try:
        with library_lock():
            if size is not None or mtime is not None:
                try:
                    st = os.stat(p)
                except FileNotFoundError:
                    return {"removed": True}
                if (st.st_size, mtime_ms(st)) != (size, mtime):
                    return {"removed": False}
            p.unlink(missing_ok=True)
    except OSError as e:
        raise HTTPException(503, library_problem() or f"{file} could not be deleted in {LIBRARY.name} ({os_reason(e)}).") from None
    return {"removed": True}


# ---------------------------------------------------------------- the assistants paired with a tab (lamina3d/web/mcp.py)
# client → the token its assistant sends with every call. A file, so that a pairing outlives a restart, beside the jobs
# tree and not in it: everything in there is served at /jobs/ to whoever knows its URL.
# ponytail: the lock holds for one process; two workers changing the list in the same instant could lose one change
_pairing = threading.Lock()
SEEN = "seen.txt"                                            # in the client's directory: the revision its assistant saw last (lamina3d/web/mcp.py)
SENT, POINTED = "sent.json", "pointed.json"                  # beside it: what the person sent the assistant, and where the assistant points
ASK, ANSWER = "ask-{}.json", "answer-{}.json"                # what the assistant wants done in the page, whose library it is, and what came of it; by the ask's id


def assistants_file() -> pathlib.Path:
    return JOBS.parent / "assistants.json"


def assistants() -> dict[str, str]:
    try:
        return json.loads(assistants_file().read_text())
    except FileNotFoundError:
        return {}


def _pair(client: str, token: str | None):
    """The client's token replaced, or removed (None)."""
    with _pairing:
        every = {k: v for k, v in assistants().items() if k != client} | ({client: token} if token else {})
        if not swap_in(lambda tmp: tmp.write_text(json.dumps(every)), assistants_file()):
            raise HTTPException(503, "the list of paired assistants could not be written: another program keeps that file open")


def paired_client(token: str) -> str | None:
    """The client whose tab this token is paired with. Every entry is compared, each in constant time: how long the
    answer takes tells a guesser nothing."""
    hit = None
    for client, known in assistants().items():
        if hmac.compare_digest(known.encode(), token.encode()):
            hit = client
    return hit


@app.post("/api/assistant", dependencies=[Depends(assistant_host)])
def assistant_pair(client: str, request: Request):
    """Pairs an assistant with this client's tab: a new token, and the command that gives it to Claude Code. A token of
    its own, not the client id: that one is in every file link, and ending a pairing must not touch the person's work."""
    (client_dir(client) / SEEN).unlink(missing_ok=True)      # a client id, or 400; the new assistant has seen nothing
    token, url = secrets.token_urlsafe(32), f'{str(request.base_url).rstrip("/")}/mcp'
    _pair(client, token)
    return {"token": token, "url": url, "command": f'claude mcp add --transport http lamina {url} --header "Authorization: Bearer {token}"'}


@app.get("/api/assistant", dependencies=[Depends(assistant_host)])
def assistant_news(client: str, rev: int = -1):
    """What the page asks every 2 s while an assistant is paired: the pairing, the assistant's last call (`seen`, in
    seconds ago; null: none yet), where it points, what it was sent, and the settings only when the session has another revision than `rev`,
    the page's."""
    sess, out = session(client), {"paired": client in assistants(), "seen": None}
    with contextlib.suppress(OSError):
        out["seen"] = round(max(0.0, time.time() - (client_dir(client) / SEEN).stat().st_mtime), 1)
    out |= {"rev": sess.get("rev", 0), "by": sess.get("by"), "pointed": pointing(client, POINTED).get("marks", []), "sent": pointing(client, SENT), "ask": take_ask(client)}
    if sess and out["rev"] != rev:
        out |= {k: sess.get(k) for k in ("mode", "params", "job", "example", "memo", "revs")}
        if ((jd := job_dir(client, out["job"])) / "name.txt").exists():
            out["model"] = [model_name(jd), model_path(jd).stat().st_size]
        out["changes"] = [{"rev": r["rev"], "why": r.get("why", "")} for r in out.pop("revs") or [] if r["by"] == "assistant" and r["rev"] > rev]
    return out


def claim(f: pathlib.Path, mark: pathlib.Path) -> bool:
    """Deletes the file, and says whether it was this call that did: of two at once, one. The delete alone does not
    tell: Windows says to both that it went. So it is done under `mark`, which only one can make."""
    try:
        os.close(os.open(mark, os.O_CREAT | os.O_EXCL))
    except OSError:
        return False
    try:
        f.unlink()
        return True
    except OSError:
        return False
    finally:
        with contextlib.suppress(OSError):
            mark.unlink()


def take_ask(client: str) -> dict | None:
    """What the assistant waits for the page to do, for the one that claims it: of two tabs on one client only one does
    it, and the assistant that gives up (lamina3d/web/mcp.py) knows whether any had it. One nobody waits for any more is dropped."""
    for f in client_dir(client).glob(ASK.format("[0-9a-f]" * 16)):
        with contextlib.suppress(OSError, ValueError):
            ask = json.loads(f.read_text())
            if claim(f, f.with_suffix(".taken")) and ask["until"] > time.time():
                return ask
    return None


class Answer(BaseModel):
    id: Annotated[str, Field(pattern=r"^[0-9a-f]{16}$")]
    text: Annotated[str, Field(max_length=50_000)]
    error: bool = False


@app.post("/api/assistant/answer", dependencies=[Depends(assistant_host)])
def assistant_answer(client: str, answer: Answer):
    """What came of an `ask`, in words for the assistant."""
    swap_in(lambda tmp: tmp.write_text(answer.model_dump_json(), encoding="utf-8"), client_dir(client) / ANSWER.format(answer.id))
    return {}


def pointing(client: str, name: str) -> dict:
    """What one side shows the other on the model (SENT, POINTED); nothing once the tab has another model."""
    try:
        d = json.loads((client_dir(client) / name).read_text())
    except (OSError, ValueError):
        return {}
    return d if d["job"] == session(client).get("job") else {}


def point(client: str, name: str, d: dict):
    """Kept for `pointing`, with the model it is about."""
    f, sess = client_dir(client) / name, session(client)
    if not sess:
        raise HTTPException(409, "nothing is sliced in this tab yet: there is no model to point at")
    if not swap_in(lambda tmp: tmp.write_text(json.dumps({**d, "job": sess["job"]})), f):
        raise HTTPException(503, "it could not be kept: another program keeps the file open")


Label = Annotated[str, Field(max_length=40)]


class Point(BaseModel):
    name: Annotated[str, Field(pattern=r"^P\d{1,3}$")]
    xyz: tuple[FiniteFloat, FiniteFloat, FiniteFloat]        # mm, in the model frame
    part: Label | None = None


class Sent(BaseModel):
    parts: Annotated[list[Label], Field(max_length=500)] = []
    points: Annotated[list[Point], Field(max_length=50)] = []
    note: Annotated[str, Field(max_length=1000)] = ""


@app.post("/api/assistant/sent", dependencies=[Depends(assistant_host)])
def assistant_send(client: str, sent: Sent):
    """What the person sends the assistant: parts, points and a note, in place of what was sent before. The assistant is
    told on its next call (lamina3d/web/mcp.py)."""
    point(client, SENT, sent.model_dump())
    return {}


@app.delete("/api/assistant/pointed", dependencies=[Depends(assistant_host)])
def assistant_unpoint(client: str):
    """The person closed the assistant's line: its marks go with it."""
    (client_dir(client) / POINTED).unlink(missing_ok=True)
    return {}


@app.delete("/api/assistant", dependencies=[Depends(assistant_host)])
def assistant_unpair(client: str):
    client_dir(client)
    _pair(client, None)
    return {}


@app.get("/api/examples")
def examples():
    return sorted(p.stem for p in EXAMPLES.glob("*.stl"))


@app.get("/api/presets")
def presets():
    """The technique and parameters each bundled example opens with (examples/presets.json): every one slices clean.
    No file (a build that did not ship it) = no presets, not a failed page."""
    f = EXAMPLES / "presets.json"
    return {k: v for k, v in json.loads(f.read_text(encoding="utf-8")).items() if not k.startswith("_")} if f.exists() else {}


def _source(client: str, model: UploadFile | None, job: str, example: str) -> tuple[str, pathlib.Path, pathlib.Path]:
    """Which model this slice is of — an upload (capped, then kept in a job named by its hash), a job the client already
    has, or a bundled example — as (job id, the job's directory, the model's path)."""
    if model is not None and model.filename:
        data = model.file.read(MAX_UPLOAD + 1 if MAX_UPLOAD else -1)
        if MAX_UPLOAD and len(data) > MAX_UPLOAD:
            raise HTTPException(413, f"this server takes models up to {MAX_UPLOAD // 1_000_000} MB and yours is bigger. "
                                     f"Run Lamina on your own computer (no limit) or decimate the mesh first")
        job = hashlib.sha256(data).hexdigest()[:12]
        jd = job_dir(client, job)
        jd.mkdir(exist_ok=True)
        mpath = jd / ("upload" + pathlib.Path(model.filename).suffix.lower())
        if mpath.suffix not in MESH_SUFFIXES:
            raise HTTPException(400, f"unsupported file type {mpath.suffix}")
        mpath.write_bytes(data)
        (jd / "source.txt").write_text(str(mpath), encoding="utf-8")
        (jd / "name.txt").write_text(model.filename, encoding="utf-8")
    elif job and (job_dir(client, job) / "source.txt").exists():
        jd = job_dir(client, job)
        mpath = model_path(jd)
    elif example:
        job = "ex_" + example
        jd = job_dir(client, job)  # validates the name before it reaches the filesystem
        mpath = inside(EXAMPLES, f"{example}.stl")
        if not mpath.exists():
            raise HTTPException(400, "unknown example")
        jd.mkdir(exist_ok=True)
        (jd / "source.txt").write_text(str(mpath), encoding="utf-8")
    else:
        raise HTTPException(400, "upload a model or pick an example")
    return job, jd, mpath


def _log_timing(mode: str, mpath: pathlib.Path, plan: dict, took: float, prm: dict):
    """One line per slice in the server-side log, outside the served jobs tree; the parameters too when it was slow."""
    with open(JOBS.parent / "timing.log", "a") as f:
        stages = " ".join(f"{k.split(' ')[0]}={v:.1f}" for k, v in plan["timing"].items() if v >= 0.05)
        f.write(f"{time.strftime('%H:%M:%S')} {mode:12s} {mpath.name:16s} {plan['counts']['parts']:4d} parts {took:6.2f} s  {stages}{'  params=' + json.dumps(prm)[:300] if took > 5 else ''}\n")


# What the plan carries for the cut files and the page never reads: the outline on the sheet, the label room, the lines
# and marks again in the part's own frame, the label's spot. Each part's outline four times made 88 % of a 15 MB answer
# (the bunny). The downloads read plan.json, which keeps them all; tests/test_web.py checks this list against the page.
NOT_FOR_PAGE = {"placed", "cover", "lines", "kerfed_lines", "kerfed_marks", "label_pos", "label_size", "label_short", "leader"}


def page_plan(plan: dict) -> dict:
    """The plan as the page gets it: without NOT_FOR_PAGE, and without `kerfed` where it is the part's one facet again
    (no kerf taken off, a flat part); the guide reads that facet then. A folded net or a kerfed outline keeps its own."""
    def piece(pc):
        same = len(pc["facets"]) == 1 and pc.get("kerfed") == pc["facets"][0]["rings"]
        return {k: v for k, v in pc.items() if k not in NOT_FOR_PAGE and not (same and k == "kerfed")}
    return {**plan, "slices": [{**sl, "pieces": [piece(pc) for pc in sl["pieces"]]} for sl in plan["slices"]]}


def _claim(client: str, by: str) -> int:
    """A number for the slice that starts now: from here on this client's older slices stop. An assistant's first waits
    until no slice of the page runs, and gives up (423) after PAGE_WAIT."""
    end = time.monotonic() + PAGE_WAIT
    while True:
        with _claims:
            if by == "page" or _running.get(client, ("", 0))[0] != "page":
                n = _latest[client] = next(_numbers)
                _running[client] = by, n
                return n
        if time.monotonic() > end:
            raise HTTPException(423, "the person is slicing")
        time.sleep(0.1)


def page_done(client: str) -> bool:
    """Waits until no slice of the page runs; False when one still does after PAGE_WAIT."""
    end = time.monotonic() + PAGE_WAIT
    while _running.get(client, ("", 0))[0] == "page":
        if time.monotonic() > end:
            return False
        time.sleep(0.1)
    return True


PAGE_ONLY = {"light", "lights", "room", "light_video"}       # the lights are the page's: a session has them from an example, and a form never sends them

def _on_top(sess: dict, base_rev: int, mode: str, prm: dict, job: str, by: str) -> tuple[str, dict, str, bool]:
    """What a form based on an older revision means now: the sender's own changes — the technique, the settings — on top
    of the session's. Otherwise a form a few seconds old would undo what the assistant changed meanwhile. A revision too
    old to be kept, the current one, or another model opened in the page: the form as it is."""
    revs = sess.get("revs", [])
    at = next((i for i, r in enumerate(revs) if r["rev"] == base_rev), None)
    if at is None or base_rev >= sess["rev"]:
        return mode, prm, job, False
    # what the sender knows: that revision, and its own slices since, whose answers it may have dropped for a newer one
    base, was, now = dict(revs[at]), dict(revs[at]["params"]), sess["params"]
    for a, b in itertools.pairwise(revs[at:]):
        if b["by"] == by:
            old, new = a["params"], b["params"]
            for k in old.keys() | new.keys():
                if k not in new:
                    was.pop(k, None)
                elif k not in old or old[k] != new[k]:
                    was[k] = new[k]
            base |= {k: b[k] for k in ("mode", "job") if a[k] != b[k]}
    if job != base["job"]:
        return mode, prm, job, False
    default = {p.name: p.default for p in MODES[base["mode"]].all_params()}   # a setting the revision does not name was at it: the page's form names them all
    mine = {k: v for k, v in prm.items() if was.get(k, default.get(k)) != v}
    kept = {k: v for k, v in now.items() if k in prm or k not in was or k in PAGE_ONLY}     # what the sender took out stays out
    return sess["mode"] if mode == base["mode"] else mode, kept | mine, sess["job"], True


@app.post("/api/slice")
def slice_model(client: str = Form(...), mode: str = Form(...), params: str = Form("{}"), example: str = Form(""), job: str = Form(""), memo: str = Form("{}"),
                model: UploadFile | None = File(None), base_rev: int = Form(-1)):
    """The page's slice. Plain `def`: slicing is CPU-bound and can take 15 s, so it runs in the threadpool and nobody
    else waits on it."""
    return run_slice(client, mode, params, example, job, memo, model, base_rev)


def run_slice(client: str, mode: str, params: str, example: str = "", job: str = "", memo: str | None = "{}", model: UploadFile | None = None,
              base_rev: int = -1, by: str = "page", why: str = "", tell=None) -> JSONResponse:
    """A slice for the page or for its assistant (`by`), who says `why`, keeps the session's memo (None) and hears each
    stage (`tell`). A job = one source model (working-files/jobs/<client>/<id>/source.txt points at it); re-slicing
    reuses it."""
    if mode not in MODES:
        raise HTTPException(400, f"unknown mode {mode}")
    cd = client_dir(client)
    n = _claim(client, by)
    try:
        return _run_slice(n, cd, client, mode, params, example, job, memo, model, base_rev, by, why, tell)
    finally:
        with _claims:
            if _running.get(client) == (by, n):    # a newer slice of this client has its own entry there
                del _running[client]


def _run_slice(n, cd, client, mode, params, example, job, memo, model, base_rev, by, why, tell):
    sweep()  # sweep first: it may drop this client's own stale
    cd.mkdir(parents=True, exist_ok=True)
    os.utime(cd)  # directory, and a slice starts it afresh
    prm = json.loads(params or "{}")
    sess = session(client)                         # after the claim: no older slice writes it from here on
    merged = False
    if base_rev >= 0 and not (model is not None and model.filename):
        was = job or f"ex_{example}"
        mode, prm, now, merged = _on_top(sess, base_rev, mode, prm, was, by)
        if now != was:
            job, example = now, now[3:] if now.startswith("ex_") else ""
    job, jd, mpath = _source(client, model, job, example)
    t0 = time.time()
    _building.file = cd / "progress.json"          # this thread's build reports its stages here, for /api/progress
    _building.model = None                         # …and the preview mesh, once this build has written it
    _building.job, _building.parts = jd, None      # …and its parts, before they are nested: beside the job
    _building.client, _building.n = client, n      # …and which slice it is, so a newer one can stop it
    _building.tell = tell
    try:
        # the name as it was uploaded (the copy on disk is renamed), engraved before every label; not kept in the session
        plan = build(mpath, mode, {**prm, "model_name": pathlib.Path(model_name(jd)).stem}, mesh_out=jd / "model.stl")
    except Superseded:
        raise HTTPException(409, REPLACED) from None
    except Exception as e:
        raise HTTPException(500, f"{type(e).__name__}: {e}") from e
    finally:
        _building.file = _building.client = _building.job = _building.tell = None   # the thread goes back to the pool: the next request on it is not this one
        with contextlib.suppress(OSError):        # another slice of this client's may still hold it open
            (cd / "progress.json").unlink(missing_ok=True)
    W, H = plan["sheet"]
    p = plan["params"]
    t1 = time.time()
    items = [items_for_sheet(plan, si) for si in range(plan["sheets"])]   # drawn and measured from the same items
    sheets = [svg_doc(its, W, H, p["labels"], True, p["font"], p["units"], sheet_title(plan, si)) for si, its in enumerate(items)]
    estimate = measure_sheets(plan, items, p["labels"])
    plan["timing"]["drawing the sheets"] = round(time.time() - t1, 3)
    took = round(time.time() - t0, 2)
    plan_text = json.dumps(plan)
    ghost = f"/jobs/{client}/{job}/model.stl?v={int((jd / 'model.stl').stat().st_mtime_ns // 1_000_000)}"  # new URL whenever the processed model changed
    while True:
        now = session(client)                      # another worker process may have written it meanwhile (_running)
        if by == "assistant" and now.get("rev", 0) != sess.get("rev", 0):
            raise HTTPException(409, REPLACED)
        rev = now.get("rev", 0) + 1
        # the session belongs to the client, not to the server: what this tab sliced last, so its refresh resumes it
        made = {"rev": rev, "by": by, "mode": mode, "params": prm, "job": job}
        text = json.dumps({**made, "example": example or (job[3:] if job.startswith("ex_") else ""), "memo": now.get("memo", {}) if memo is None else json.loads(memo or "{}"),
                           "revs": [*now.get("revs", []), {**made, "why": why}][-REVS:]})
        # a JSONResponse, not the dict: FastAPI would run jsonable_encoder over the whole plan and then dump it again (3-4 s of a 15 MB plan)
        answer = JSONResponse({"job": job, "plan": page_plan(plan), "sheets": sheets, "model": ghost, "took": took, "estimate": estimate, "rev": rev,
                               **({"merged": True} if merged else {})})
        with _claims:
            if _latest.get(client) != n:          # a newer slice started since the last stage: it counts from the session as it was
                raise HTTPException(409, REPLACED)
            if session(client).get("rev", 0) != rev - 1:
                continue                          # another worker wrote it while this answer was put together
            # the plan is what every download is made from: written here, where nothing can refuse this slice any more
            if not swap_in(lambda tmp: tmp.write_text(plan_text), jd / "plan.json"):
                raise HTTPException(500, "the plan could not be written: another program keeps plan.json open")
            if by == "assistant":                 # kept for the page, which draws it without slicing again; first, so the revision it finds in the session has its answer
                swap_in(lambda tmp, body=answer.body: tmp.write_bytes(body), cd / "last_answer.json")
            # written beside and swapped in, tried again while Windows holds the old file (042). The session is a convenience:
            # one that cannot be written is not a failed slice
            swap_in(lambda tmp, text=text: tmp.write_text(text), cd / "session.json")
        _log_timing(mode, mpath, plan, took, prm)
        return answer


@app.get("/api/session")
def session(client: str):
    """The last thing this client sliced — mode, parameters, model job, per-technique memory — so its refresh resumes
    it. `alive` says whether the job's model is still on disk."""
    f = client_dir(client) / "session.json"
    if not f.exists():
        return {}
    s = json.loads(f.read_text())
    s["alive"] = bool(s.get("job")) and (job_dir(client, s["job"]) / "source.txt").exists()
    return s


@app.delete("/api/session")
def clear(client: str):
    """The UI's "clear my data": everything this tab sliced — models, cut files, session — goes at once, whatever the TTL."""
    shutil.rmtree(client_dir(client), ignore_errors=True)
    return {}


def with_units(plan: dict, units: str) -> dict:
    """The cut files in the unit the page is showing. The unit is a label on the drawing, not a re-plan, so a download
    carries the unit picked since the last slice instead of the one that plan was made with."""
    if units in ("mm", "cm", "in"):
        plan["params"]["units"] = units
    return plan


def project_file(client: str, jd: pathlib.Path, plan: dict) -> tuple[str, str]:
    """The job as the project file the library's import reads back (technique, every parameter, per-technique
    memory, and an uploaded model itself), for the zips: a cut file or a printed part found later has to lead back
    to the model that made it. The session has the parameters as the form holds them; the plan's are the fallback."""
    sess = {}
    f = client_dir(client) / "session.json"
    if f.exists():
        sess = json.loads(f.read_text())
        if sess.get("job") != jd.name:
            sess = {}
    state = sess.get("params") or plan["params"]
    example = jd.name.startswith("ex_")  # a bundled example is named; an upload travels along
    proj = {
        "version": PROJECT_VERSION,
        "name": state.get("project", ""),
        "rev": state.get("rev", "1.0"),
        "mode": plan["mode"],
        "unit": state.get("units", "mm"),
        "state": state,
        "memo": sess.get("memo", {}),
        "example": jd.name[3:] if example else "",
    }
    if not example and (jd / "source.txt").exists():
        proj["model"] = model_b64(jd)
    return f"{design_name(plan)}.lamina.json", json.dumps(proj)


def _plan(client: str, job: str) -> tuple[pathlib.Path, dict]:
    """The job's directory and its plan: what every download is made from. No plan.json = no such job."""
    jd = job_dir(client, job)
    if not (jd / "plan.json").exists():
        raise HTTPException(404)
    return jd, json.loads((jd / "plan.json").read_text())


def _zip(client: str, jd: pathlib.Path, plan: dict, make_files, name: str) -> Response:
    """A download called `name`: the project file, then the files make_files(tmp) writes under tmp — a folder of its
    own inside the job, gone once zipped — each under its path there."""
    tmp = pathlib.Path(tempfile.mkdtemp(dir=jd))
    try:
        files = make_files(tmp)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(*project_file(client, jd, plan))
            for f in files:
                z.write(f, f.relative_to(tmp).as_posix())
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return _zip_response(buf.getvalue(), name)


RUN = time.time_ns()     # a print set kept by an earlier run of the server never matches: the code may have changed


def _zip_response(data: bytes, name: str) -> Response:
    return Response(data, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}"'})


def _fmts(fmt: str) -> list[str]:
    """The cut-file formats asked for, in the order asked, unknown ones dropped."""
    return [f for f in fmt.split(",") if f in ("svg", "dxf", "pdf", "eps")]


def _engrave(labels: str) -> str:
    """How a printed part carries its label; anything but the three ways is a groove."""
    return labels if labels in ("none", "groove", "hole") else "groove"


def _scale(plan: dict, scale: float, size: float) -> float:
    """`size` > 0 is the printed model's longest side in mm, and overrides `scale`."""
    return size / max(plan["bbox"]) if size > 0 else scale


@app.get("/api/job/{client}/{job}/export")
def job_export(client: str, job: str, fmt: str = "svg,dxf", labels: int = 1, per_piece: int = 0, key: int = 1, units: str = "",
               grouped: int = 1):
    jd, plan = _plan(client, job)
    plan, fmts = with_units(plan, units), _fmts(fmt)
    name = f"{design_name(plan)}_{plan['mode']}_{'pieces' if per_piece else 'sheets'}_{'-'.join(fmts)}{'' if labels else '_plain'}.zip"
    return _zip(client, jd, plan, lambda tmp: export(plan, tmp, fmts, bool(labels), bool(per_piece), key=bool(key),
                                                    grouped=bool(grouped)), name)


@app.get("/api/job/{client}/{job}/source")
def job_source(client: str, job: str):
    """The uploaded model as base64 (for project files that embed it)."""
    jd = job_dir(client, job)
    if not (jd / "source.txt").exists():
        raise HTTPException(404)
    return model_b64(jd)


@app.get("/api/job/{client}/{job}/proto")
def job_proto(client: str, job: str, scale: float = 1.0, size: float = 0.0, labels: str = "groove", font: float = 5.0, min_thick: float = 1.2, offset: float = 0.2):
    """Prototyping set: every part flat as STL at `scale` (or scaled so the model's longest side = `size` mm), slots
    `offset` printed mm wider than the material, label engraved as a groove or cut as a hole, `font` mm tall at
    least, plus plate.3mf holding every part as a separate named object (OrcaSlicer / PrusaSlicer can then arrange
    them individually) — zipped, with the project file and a README saying how the print differs from the job."""
    jd, plan = _plan(client, job)
    scale = _scale(plan, scale, size)
    name = f"{design_name(plan)}_{plan['mode']}_" + ("print-plates.zip" if plan["params"].get("printed") and abs(scale - 1) < 1e-9
                                                   else f"small-copy_x{scale:.3g}.zip")
    # A print set takes seconds: the one made last is kept beside the plan and served again while the plan, the session
    # (the project file in the zip) and these settings are the same. /contents reads its names from it, so the Export
    # tab's label and the download after it cost one build
    stamps = [f.stat().st_mtime_ns for f in (jd / "plan.json", client_dir(client) / "session.json") if f.exists()]
    key = hashlib.sha256(json.dumps([RUN, name, stamps, scale, labels, font, min_thick, offset]).encode()).hexdigest()[:16]
    kept = jd / f"proto-{key}.zip"
    if kept.exists():
        return _zip_response(kept.read_bytes(), name)
    plan, note = proto_plan(plan, scale, min_thick, offset)  # thicker material and the print's own clearance, so the slots fit
    try:
        made = _zip(client, jd, plan, lambda tmp: proto_set(plan, tmp, scale, _engrave(labels), font, min_thick, note=note), name)
    except RuntimeError as e:          # what the set cannot do on this computer, said in its own words (027: no scikit-image on 3.15)
        raise HTTPException(400, str(e)) from None
    for old in jd.glob("proto-*.zip"):                       # one kept set per job: the last one asked for
        old.unlink(missing_ok=True)
    part = kept.with_suffix(".part")
    part.write_bytes(made.body)
    os.replace(part, kept)                                   # whole or not at all: a download never reads half a set
    return made


@app.get("/api/job/{client}/{job}/fit")
def job_fit(client: str, job: str, scale: float = 1.0, size: float = 0.0, labels: str = "groove", font: float = 5.0, min_thick: float = 1.2, offset: float = 0.2, step: float = 0.1):
    """Print fit test: five small assemblies with the job's joints at print slot offsets around `offset` (printed
    mm), each part engraved with its value (see lamina3d.core.solid.fit_set) — plate.3mf, one STL per variant, README, zipped."""
    jd, plan = _plan(client, job)
    scale = _scale(plan, scale, size)
    return _zip(client, jd, plan, lambda tmp: fit_set(plan, tmp, scale, _engrave(labels), font, min_thick, offset, step),
                f"{design_name(plan)}_{plan['mode']}_print-fit-test_x{scale:.3g}.zip")


@app.get("/api/job/{client}/{job}/fitcut")
def job_fitcut(client: str, job: str, fmt: str = "svg,dxf", labels: int = 1, step: float = 0.1, units: str = ""):
    """Fit test as cut files at 1:1 for the real machine and material: five small assemblies with the job's joints
    at slot offsets around its own, a folder of sheets each (see lamina3d.core.solid.fit_sheets) — zipped with a README."""
    jd, plan = _plan(client, job)
    plan, fmts = with_units(plan, units), _fmts(fmt)
    return _zip(client, jd, plan, lambda tmp: fit_sheets(plan, tmp, fmts, bool(labels), step), f"{design_name(plan)}_{plan['mode']}_cut-fit-test_{'-'.join(fmts)}.zip")


@app.get("/api/job/{client}/{job}/kerftest")
def job_kerftest(client: str, job: str, fmt: str = "svg,dxf", labels: int = 1, units: str = ""):
    """The kerf test (lamina3d.core.calibrate): seven squares and their holes, each pair drawn for one kerf around the job's, to cut
    from a scrap first. The square that fits its hole snug gives the kerf to type in. Zipped with a README."""
    jd, plan = _plan(client, job)
    plan, fmts = with_units(plan, units), _fmts(fmt)
    return _zip(client, jd, plan, lambda tmp: kerf_test(plan, tmp, fmts, bool(labels)), f"{design_name(plan)}_kerf-test_{'-'.join(fmts)}.zip")


@app.get("/api/job/{client}/{job}/key")
def job_key(client: str, job: str, units: str = ""):
    """The assembly key on its own (the same text as in the sheets zip): the Export tab's Build it step."""
    _, plan = _plan(client, job)
    plan = with_units(plan, units)
    return Response(key_text(plan), media_type="text/plain; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{design_name(plan)} assembly-key.txt"'})


@app.get("/api/job/{client}/{job}/standoffs")
def job_standoffs(client: str, job: str, fit: int = 0):
    """The standoffs' print file on its own (the 3MF of the sheets zip), for the printer's button on the Export tab.
    fit=1: the standoffs of the fit test, at the job's own slot offset (their pins do not change with it)."""
    jd, plan = _plan(client, job)
    if not plan.get("standoffs"):
        raise HTTPException(404, "this job has no standoffs")
    design = design_name(plan)
    if fit:
        plan, design = fit_plan(plan, plan["params"]["slot_offset"], plan["params"]["sheet"]), f"{design} fit test"
    tmp = pathlib.Path(tempfile.mkdtemp(dir=jd))
    try:
        f = standoff_files(plan, tmp, design)[0]
        data = f.read_bytes()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return Response(data, media_type="model/3mf", headers={"Content-Disposition": f'attachment; filename="{f.name}"'})


@app.get("/api/job/{client}/{job}/contents")
def job_contents(client: str, job: str, scale: float = 1.0, size: float = 0.0, labels: str = "groove", font: float = 5.0,
                 min_thick: float = 1.2, offset: float = 0.2):
    """What the print files hold, for the Export tab's buttons, read from the files themselves: the names in a printed
    job's print set zip, asked for with the print set button's own settings (job_proto keeps it, so the download that
    follows is the same zip, not a second build), and how many standoffs the fit test prints."""
    _, plan = _plan(client, job)
    out = {}
    if plan["params"].get("printed"):
        made = job_proto(client, job, scale, size, labels, font, min_thick, offset)
        out["print_set"] = zipfile.ZipFile(io.BytesIO(made.body)).namelist()
    if plan.get("standoffs") and not plan["params"].get("printed"):
        fit = fit_plan(plan, plan["params"]["slot_offset"], plan["params"]["sheet"])    # as /standoffs?fit=1 makes it
        out["fit_standoffs"] = len((fit.get("standoffs") or {}).get("items", []))
    return out


@app.get("/api/job/{client}/{job}/stl")
def job_stl(client: str, job: str, part: str = ""):
    return _solid_file(client, job, part, "stl")


@app.get("/api/job/{client}/{job}/step")
def job_step(client: str, job: str, part: str = "", body: int = 0):
    """The same model as true solids for CAD: flat faces, no triangles (see lamina3d.core.step). `body` 1: the whole model
    fused into one solid (lamina3d.core.solid.one_body) instead of a solid per part."""
    return _solid_file(client, job, part, "step", bool(body))


def _solid_file(client, job, part, fmt, body=False):
    _, plan = _plan(client, job)
    try:
        data = solid_bytes(plan, part or None, fmt, body)
    except LookupError:                                       # a label of the plan, or nothing: it names the file too
        raise HTTPException(404, "no such part") from None
    name = f"{design_name(plan)}_{plan['mode']}_{part or ('onebody' if body else 'assembled')}.{fmt}"
    return Response(data, media_type=f"model/{fmt}", headers={"Content-Disposition": f'attachment; filename="{name}"'})


# The downloads by the name the page asks for (/api/job/{client}/{job}/<name>): the browser build binds a query to these
# signatures (lamina3d/web/browser.py), so a download's parameters are written once, here, and nowhere else.
JOB_ROUTES = {"export": job_export, "stl": job_stl, "step": job_step, "source": job_source, "proto": job_proto, "fit": job_fit, "fitcut": job_fitcut, "kerftest": job_kerftest,
              "key": job_key, "standoffs": job_standoffs, "contents": job_contents}


def main():
    """`lamina3d` — what the starters and `uvx lamina3d` run: this app on this computer, with the browser opened on it.
    If the port is taken it is most likely Lamina started earlier, so the browser still lands on something useful."""
    import argparse, uvicorn, webbrowser
    ap = argparse.ArgumentParser(prog="lamina3d", description="Lamina on this computer, at http://localhost:PORT")
    ap.add_argument("--port", type=int, default=8000)
    port = ap.parse_args().port
    os.environ.setdefault("LAMINA_MCP", "1")   # an assistant can be paired on one's own computer; LAMINA_MCP=0 turns it off
    os.environ.setdefault("LAMINA_OWN_FILES", "1")   # …and open a model by its path: both are on this computer
    from lamina3d.web import mcp                        # only here: it needs a package the browser build does not have
    threading.Timer(1, webbrowser.open, [f"http://localhost:{port}"]).start()
    uvicorn.run(mcp.app, port=port)
