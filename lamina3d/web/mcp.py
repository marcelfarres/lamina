# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Marcel Farres and contributors. https://github.com/marcelfarres/lamina
"""Lamina's MCP server: an AI assistant works on the project open in one browser tab, with the person at the page.

`lamina3d.web.mcp:app` is lamina3d/web/app.py's app, and with LAMINA_MCP=1 it also answers at /mcp (streamable HTTP). The assistant sends
the token of its tab with every call (POST /api/assistant makes it) and works in that tab's session: the same model,
settings and revisions. The tools call the endpoint functions of lamina3d/web/app.py, as lamina3d/web/browser.py does: one code path for the
page, the browser build and the assistant. What each answer starts with is the digest (_digest), never the plan.

lamina3d/web/app.py never imports this module, except in main(): the browser build loads lamina3d/web/app.py in Pyodide, without `mcp`."""
from __future__ import annotations
import contextlib, difflib, functools, hashlib, hmac, http.client, io, ipaddress, json, math, os, pathlib, re, secrets, socket, ssl, threading, time, urllib.parse
from dataclasses import dataclass
from typing import Any, BinaryIO, Literal
import anyio
from fastapi import Depends, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, PlainTextResponse
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.mcpserver.utilities.types import Image
from mcp.server.transport_security import TransportSecuritySettings
from starlette.routing import Route
from lamina3d.core.modes import COMMON
from lamina3d.core.plan import MODES, coerce_params
from lamina3d.core.render import VIEW_NAMES, sheet_png, views_png
from lamina3d.core.solid import assembled
from lamina3d.web import app as A

app = A.app

INSTRUCTIONS = """Lamina turns a 3D model into flat parts to cut or print. You work on the project open in one browser tab, with the person watching.
1. Start each turn with get_state: read the brief, what the person changed, and what the person sent you (parts, points P1, P2, a note). Build on the person's changes, never undo them.
2. Before you change a setting you do not know, describe_settings.
3. Change with change_settings and say why: the person sees each change and can undo it. apply_fix applies a fix the digest lists. The material and the machine: set_up.
4. Check results through data: errors and warnings by part (inspect_parts), then view_3d with the parts in question.
5. To show the person a place, point_at: a mark A1, A2 in the page.
6. Their saved projects are in library: list, open, save_version. Another model: open_model. Files to cut or print, a test to cut first, a small copy: export.
When you write to the person, call a setting by its label in the page, which describe_settings gives last ("center hole diameter", not core_d).
Units are mm, in the model frame, Z up. Files are links: give them to the person."""

server = MCPServer("lamina", title="Lamina", instructions=INSTRUCTIONS)


# ---------------------------------------------------------------- the endpoint: own names only, a token on every call

def _token(headers) -> str:
    scheme, _, token = ((headers or {}).get("authorization") or "").partition(" ")
    return token.strip() if scheme.lower() == "bearer" else ""


class Endpoint:
    """/mcp: refuses a strange host name (DNS rebinding: lamina3d/web/app.py's own rule, which knows the LAN and LAMINA_HOSTS, so
    the SDK's is off) and a call without a paired tab's token, before the SDK reads anything. No sessions in the SDK
    (stateless): each call stands alone, so a restart or a second worker process loses nothing."""
    http = None                                              # the SDK's app, while the server runs

    @contextlib.asynccontextmanager
    async def serving(self, started, main):
        """lamina3d/web/app.py's lifespan, and inside it the SDK's: FastAPI does not run a sub-app's own."""
        # made here, not at import: the SDK's session manager runs once, and a test starts the app more than once
        http = server.streamable_http_app(streamable_http_path="/mcp", stateless_http=True,
                                          transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))
        async with started(main) as state, server.session_manager.run():
            self.http = http
            try:
                yield state
            finally:
                self.http = None

    async def __call__(self, scope, receive, send):
        headers = Request(scope).headers
        answer = self.http
        try:
            A.refuse_strange_host(headers.get("host", ""), "The assistant's endpoint")
            if not await run_in_threadpool(A.paired_client, _token(headers)):
                answer = JSONResponse({"detail": "No browser tab is paired with this token. In Lamina, connect the assistant again and use the new command."},
                                      status_code=401, headers={"WWW-Authenticate": "Bearer"})
        except HTTPException as e:
            answer = JSONResponse({"detail": e.detail}, status_code=e.status_code)
        await answer(scope, receive, send)


def receive(once: str, model: UploadFile):
    """The file an assistant's shell sends to its one-use link (_upload_link), opened in the link's tab. The answer is what
    a tool would have said, as text: the shell shows it to the assistant."""
    client = _taken(once)                                    # before the work: a second request finds no link
    try:
        return PlainTextResponse(_opened(None, client, _kept(client, model.filename, model.file)) + "\n")
    except ToolError as e:
        return PlainTextResponse(f"{e}\n", 400)


def enable():
    """/mcp and /api/assistant, with its upload links, on the app."""
    endpoint = Endpoint()
    app.router.lifespan_context = functools.partial(endpoint.serving, app.router.lifespan_context)
    app.router.routes.append(Route("/mcp", endpoint=endpoint))   # a route, not a mount: a mount answers /mcp with a redirect to /mcp/
    app.add_api_route("/api/assistant/file/{seal}/{job}/{kind}", give, methods=["GET"], dependencies=[Depends(A.assistant_host)], response_model=None)
    app.add_api_route("/api/assistant/upload/{once}", receive, methods=["POST"], dependencies=[Depends(A.assistant_host)])
    app.state.mcp = True


# ---------------------------------------------------------------- the tab as the assistant finds it

@dataclass
class Tab:
    client: str
    sess: dict
    jd: Any                                                  # the job's directory
    plan: dict


def _client(ctx: Context) -> str:
    """The client whose tab this call's token is paired with. The endpoint checked it; asked again here, as a token can
    be taken back while the call waited."""
    client = A.paired_client(_token(ctx.headers))
    if not client:
        raise ToolError("No browser tab is paired with this token.")
    return client


def _tab(client: str) -> Tab:
    sess = A.session(client)
    if not sess:
        raise ToolError("Nothing is sliced in this tab yet. Open a model with open_model, or ask the person to load a model in the page.")
    if not sess["alive"]:
        raise ToolError("The model of this tab is no longer on the server (an idle tab is cleared). Ask the person to load it again, or use open_model.")
    jd, plan = A._plan(client, sess["job"])
    return Tab(client, sess, jd, plan)


def _params(mode: str) -> list:
    """The technique's settings an assistant can read and set, as the form shows them (the hidden ones are the page's own)."""
    m = MODES[mode]
    return [p for p in m.all_params() if p.name not in m.hidden_common and p.group != "hidden"]


def _shown(p, values: dict) -> bool:
    """Does the setting do something now? The form's own rule (show_if)."""
    if not p.show_if:
        return True
    on = p.show_if[1] if isinstance(p.show_if[1], list) else [p.show_if[1]]
    return values.get(p.show_if[0]) in on


def _norm(v):
    """A value to compare: 16 is 16.0, a tuple is a list."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return round(float(v), 6)
    if isinstance(v, (list, tuple)):
        return [_norm(x) for x in v]
    return {str(k): _norm(x) for k, x in v.items()} if isinstance(v, dict) else v


def _say(v, unit="") -> str:
    if isinstance(v, bool):
        return "on" if v else "off"
    if isinstance(v, (int, float)):
        return f"{v:g}{'°' if unit == 'deg' else ' ' + unit if unit else ''}"
    return _cut(json.dumps(_tidy(v), ensure_ascii=False) if not isinstance(v, str) else v or '""', 70)


def _tidy(v):
    if isinstance(v, float):
        return float(f"{v:g}") if not v.is_integer() else int(v)
    if isinstance(v, (list, tuple)):
        return [_tidy(x) for x in v]
    return {k: _tidy(x) for k, x in v.items()} if isinstance(v, dict) else v


def _cut(text: str, n: int) -> str:
    return text if len(text) <= n else text[:n - 1].rstrip() + "…"


def _some(items, n: int, more: str = "") -> list:
    items = list(items)
    return items[:n] + ([f"… and {len(items) - n} more{more}"] if len(items) > n else [])


def _count(n: int, what: str) -> str:
    return f"{n} {what}{'' if n == 1 else 's'}"


# ---------------------------------------------------------------- what changed since the assistant's last call

def _seen(client: str, rev: int | None = None) -> int:
    """The revision this tab's assistant saw last (0: none yet); with `rev`, noted as seen now. In the tab's own
    directory: it goes with the session it counts (lamina3d/web/app.py also drops it for a new pairing)."""
    f = A.client_dir(client) / A.SEEN
    if rev is None:
        for _ in range(20):                                  # another call can be writing it: Windows then shows it empty, or not at all
            with contextlib.suppress(ValueError, PermissionError):
                return int(f.read_text()) if f.exists() else 0
            time.sleep(0.01)
        return 0
    if f.parent.exists():
        A.swap_in(lambda tmp: tmp.write_text(str(rev)), f)
    return rev


def _since(tab: Tab, seen: int) -> str:
    """What the person changed after revision `seen`: the first old value → the last new one of each setting. The
    assistant's own changes are not in it."""
    revs = tab.sess.get("revs", [])
    if not seen or seen >= tab.sess.get("rev", 0):
        return ""
    said, steps = {}, 0
    for old, new in zip(revs, revs[1:]):
        if new["rev"] <= seen or new["by"] != "page":
            continue
        steps += 1
        if old["job"] != new["job"]:
            said.setdefault("model", [_model(tab.client, old["job"]), None])[1] = _model(tab.client, new["job"])
        if old["mode"] != new["mode"]:
            said.setdefault("technique", [old["mode"], None])[1] = new["mode"]
        was, now = coerce_params(MODES[old["mode"]], old["params"]), coerce_params(MODES[new["mode"]], new["params"])
        for p in _params(new["mode"]):
            if p.name in was and _norm(was[p.name]) != _norm(now[p.name]):
                said.setdefault(p.name, [_say(was[p.name], p.unit), None])[1] = _say(now[p.name], p.unit)
        if was["brief"] != now["brief"]:
            said.setdefault("brief", [_say(was["brief"]), None])[1] = _say(now["brief"])
    out = [f"{k} {a} → {b}" for k, (a, b) in said.items() if a != b]
    if revs and revs[0]["rev"] > seen:
        out.append("and earlier changes that are not kept any more")
    return "since your last call the person changed: " + "; ".join(out) if out else "the person sliced again and changed no setting" if steps else ""


def _sent(client: str) -> str:
    """What the person sent from the page: the note, the parts, the points with their places."""
    d = A.pointing(client, A.SENT)
    said = [json.dumps(d["note"], ensure_ascii=False)] if d.get("note") else []
    if d.get("parts"):
        said.append("parts " + ", ".join(d["parts"]))
    said += [f"{p['name']} ({', '.join(f'{v:.1f}' for v in p['xyz'])})" + (f" on {p['part']}" if p["part"] else "") for p in d.get("points", [])]
    return "the person sent you: " + " · ".join(said) if said else ""


def _news(tab: Tab) -> str:
    """What the person did since the assistant's last call: the settings changed, and what was sent meanwhile."""
    cd, sent = A.client_dir(tab.client), _sent(tab.client)
    if sent and (cd / A.SEEN).exists() and (cd / A.SENT).stat().st_mtime_ns < (cd / A.SEEN).stat().st_mtime_ns:
        sent = ""                                            # told already: the digest keeps it, without the NEW
    return "\n".join(x for x in (_since(tab, _seen(tab.client)), sent and "NEW, " + sent) if x)


def _model(client: str, job: str) -> str:
    jd = A.job_dir(client, job)
    return A.model_name(jd) if (jd / "source.txt").exists() else job.removeprefix("ex_")


# ---------------------------------------------------------------- the digest

BRIEF = 600                                                  # characters: the page's box takes as many


def _fixes(holder: dict) -> list[dict]:
    """The fix options of a slice, or of the plan itself for the errors of the whole project, numbered from 1 across all
    its errors: the digest, inspect_parts and apply_fix count the same way."""
    return [o for f in holder["fixes"] for o in f["options"]]


def _trouble(holder: dict, size: int = 170) -> list[str]:
    """Its errors, each with its own numbered fixes; a digest has the start of a long one, inspect_parts all of it."""
    n, opts = 0, {}
    for f in holder["fixes"]:
        for o in f["options"]:
            n += 1
            opts.setdefault(f["error"], []).append(f"[{n}] {o['title']}")
    return [_cut(e, size) + (" → fixes: " + "  ".join(opts[e]) if e in opts else "") for e in holder["errors"]]


def _errors(plan: dict) -> list[tuple[str, str]]:
    """(part, error with its fixes), the project's own first; a slice that was left out has no fixes and says so."""
    return ([("project", e) for e in _trouble(plan)] + [(sl["label"], e) for sl in plan["slices"] for e in _trouble(sl)]
            + [(d["label"], f"left out: {_cut(e, 170)}") for d in plan["dropped"] for e in d["errors"]])


def _grouped(told) -> list[str]:
    """(part, text) pairs with one line per text: forty parts with the same error are one line that names the parts."""
    by = {}
    for who, text in told:
        who_has = by.setdefault(text.removeprefix(f"{who} "), {})
        who_has[who] = who_has.get(who, 0) + 1
    return [", ".join(_some((w if n == 1 else f"{w} (×{n})" for w, n in who.items()), 12)) + f": {text}" for text, who in by.items()]


def _result(plan: dict) -> str:
    c = plan["counts"]
    return (f"{_count(c['parts'], 'part')} on {_count(plan['sheets'], 'sheet')} ({plan['sheet_usage']:.0%} used) · {_count(c['errors'], 'error')} · "
            f"{_count(c['warnings'], 'warning')} · coverage {plan['coverage']:.0%}")


def _digest(tab: Tab, since: str = "", first=()) -> str:
    """The short text an answer gives: what changed, the project, the result, the errors with their fixes."""
    sess, plan, mode = tab.sess, tab.plan, tab.sess["mode"]
    prm = coerce_params(MODES[mode], sess["params"])
    size = " × ".join(f"{v:.0f}" for v in plan["bbox"])
    out = [*first]
    if since:
        out.append(since)
    if A._running.get(tab.client, ("", 0))[0] == "page":
        out.append("the person's next slice runs now: this is the result before it")
    out.append(f'project "{sess["params"].get("project") or "unnamed"}" version {prm["rev"]} · {A.model_name(tab.jd)} ({size} mm) · technique {mode} · '
               f'change {sess.get("rev", 0)} (by {"you" if sess.get("by") == "assistant" else "the person"})')
    out.append(f"made of {prm['thickness']:g} mm {prm['material'] or 'cardboard'}" + (f" on {on}" if (on := sess["params"].get("machine")) else ""))
    if prm["brief"]:
        out.append(f"brief: {_cut(prm['brief'], BRIEF)}")
    if (sent := _sent(tab.client)) and sent not in since:
        out.append(sent)
    changed = [f"{p.name} {_say(prm[p.name], p.unit)} (default {_say(p.default, p.unit)})" for p in _params(mode)
               if _norm(prm[p.name]) != _norm(p.default) and _shown(p, prm)]
    out.append("changed settings: " + ("; ".join(_some(changed, 25, " (describe_settings)")) or "none"))
    out.append("result: " + _result(plan))
    if errors := _grouped(_errors(plan)):
        out += ["errors:", *("  " + e for e in _some(errors, 10, ': inspect_parts(filter="errors")'))]
    warnings = _grouped([("project", w) for w in plan["warnings"]] + [(sl["label"], w) for sl in plan["slices"] for w in sl["warnings"]])
    if warnings:
        out += ["warnings:", *("  " + _cut(w, 180) for w in _some(warnings, 6, ': inspect_parts(filter="warnings")'))]
    if plan["notes"]:
        out += ["notes:", *("  " + _cut(n, 180) for n in _some(plan["notes"], 5))]
    auto = [f"{k} {_say(v)}" for k, v in plan["params_used"].items() if _norm(v) != _norm(prm.get(k))]
    if auto:
        out.append("auto-fix changed these settings to hold loose parts: " + "; ".join(auto))
    return "\n".join(out)


# ---------------------------------------------------------------- the parts

def _close(name: str, known) -> str:
    """The names most like the one asked for, to end an error with."""
    low = {str(k).lower(): k for k in known}
    near = [k for k in low if name.lower() in k] + difflib.get_close_matches(name.lower(), low, 5, 0.6)
    return ", ".join(low[k] for k in list(dict.fromkeys(near))[:5]) or "none is close"


def _pieces(plan: dict, labels) -> list[tuple[dict, dict]]:
    """(slice, part) of each label: a part's own, or a slice's for all its parts (an error names the slice)."""
    every = [(sl, pc) for sl in plan["slices"] for pc in sl["pieces"]]
    out = []
    for lb in labels:
        hit = [(sl, pc) for sl, pc in every if lb in (pc["label"], sl["label"])]
        if not hit:
            raise ToolError(f"No part is labelled {lb!r}. Closest: {_close(lb, [pc['label'] for _, pc in every])}")
        out += [h for h in hit if h not in out]
    return out


def _plane(sl: dict, pc: dict) -> str:
    """The plane of a part in words, where it has a simple one."""
    if len(pc["facets"]) > 1:
        return f"folded, {len(pc['facets'])} faces"
    M = pc["facets"][0]["M"] if pc["facets"] else sl["M"]
    n, at = [M[i][2] for i in range(3)], [M[i][3] for i in range(3)]
    for i, axis in enumerate("XYZ"):
        if abs(n[i]) > 0.99999:
            return f"{axis} = {at[i]:.1f} mm"
    if abs(n[2]) < 1e-4:                                     # upright: the way the sheet runs, seen from above
        return f"vertical, runs {math.degrees(math.atan2(n[0], -n[1])) % 180:.0f}° from X, through ({', '.join(f'{v:.1f}' for v in at)})"
    return f"tilted, normal ({', '.join(f'{v:.2f}' for v in n)}), through ({', '.join(f'{v:.1f}' for v in at)})"


def _row(plan: dict, sl: dict, pc: dict) -> str:
    """A part in numbers: what a picture shows badly."""
    x0, y0, x1, y1 = pc["bbox"]
    lo, hi = assembled(plan, pc["label"]).bounds
    box = " ".join(f"{a} {p:.1f}..{q:.1f}" for a, p, q in zip("XYZ", lo, hi))
    return (f"{pc['label']} | family {sl['group']} | {_plane(sl, pc)} | {x1 - x0:.1f} × {y1 - y0:.1f} × {sl['thickness']:g}{' ' + sl['stock'] if sl.get('stock') else ''} | {box} | "
            f"sheet {pc['place'][0] + 1} | crosses {', '.join(dict.fromkeys(sl['engages'])) or 'none'}")


ROWS = 30
MARKS = 20                                                   # of the assistant's own, the newest
COLUMNS = "part | family | plane | w × h × thickness, mm (and its material, when that is not the job's) | from..to in the model frame, mm | sheet | parts it crosses"


# ---------------------------------------------------------------- the tools

def tool(fn):
    """A tool whose endpoint refused: the refusal's own words go to the assistant, as they go to the page."""
    @functools.wraps(fn)
    def call(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except HTTPException as e:
            raise ToolError(str(e.detail or "not found")) from None
    return server.tool(structured_output=False)(call)


def _drawn(draw, *args, **kwargs) -> tuple[Image, dict]:
    """A picture of lamina3d.core.render; a view, a part or a sheet that does not exist is the assistant's to correct."""
    try:
        png, info = draw(*args, **kwargs)
    except ValueError as e:
        raise ToolError(str(e)) from None
    return Image(data=png, format="png"), info


def _looked(ctx: Context) -> tuple[Tab, str]:
    """The tab for a tool that reads, and what the person changed since the last call; now seen."""
    tab = _tab(_client(ctx))
    since = _news(tab)
    _seen(tab.client, tab.sess.get("rev", 0))
    return tab, since


@tool
def get_state(ctx: Context):
    """The project open in the person's tab: the brief, what the person changed since your last call, the selection, the settings that are not at their default, the result, and the errors with their numbered fixes. Start each turn with it."""
    return _digest(*_looked(ctx))


@tool
def describe_settings(ctx: Context, names: list[str] | None = None, group: str | None = None):
    """The settings of the current technique. With no argument: every setting that applies now, one short line each, the changed ones first. With `names`, or a `group` from that list: their full help too."""
    tab, since = _looked(ctx)
    mode = tab.sess["mode"]
    prm, known = coerce_params(MODES[mode], tab.sess["params"]), {p.name: p for p in _params(mode)}
    for n in names or []:
        _known(mode, n)
    groups = list(dict.fromkeys(p.group for p in known.values()))
    if group and group not in groups:
        raise ToolError(f"No group is called {group!r}. The groups: {', '.join(groups)}")
    picked = [known[n] for n in names] if names else [p for p in known.values() if _shown(p, prm) and group in (None, p.group)]
    picked.sort(key=lambda p: _norm(prm[p.name]) == _norm(p.default))

    def line(p):
        span = f" | {p.min:g} to {p.max:g}" if p.min is not None and p.max is not None else f" | one of {', '.join(map(str, p.choices))}" if p.choices else ""
        off = "" if _shown(p, prm) else f" | no effect now: {_needs(p)}"
        return (f"{p.name} = {_say(prm[p.name], p.unit)} | default {_say(p.default, p.unit)}{span} | {p.type}, group {p.group}"
                f"{' | ' + p.label if p.label else ''}{off}" + (f"\n    {p.help}" if names or group else ""))
    return "\n".join([*([since] if since else []), f"technique {mode} (the others: {', '.join(m for m in MODES if m != mode)}). "
                      "name = value | default | range or choices | type, group | label in the page", *map(line, picked)])


@tool
def view_3d(ctx: Context, parts: list[str] | None = None, views: list[Literal["iso", "front", "right", "top"]] | None = None):
    """A picture of the assembled parts, labelled, from fixed views (all four by default), with the points the person sent. `parts`: show these in colour and on top, the others grey: the clearest way to see where a part is (default: the parts the person sent). Read sizes from the numbers, not from the picture."""
    tab, since = _looked(ctx)
    sent = A.pointing(tab.client, A.SENT)
    there = {pc["label"] for sl in tab.plan["slices"] for pc in sl["pieces"]}        # a part that was sent can be gone since
    rows = _pieces(tab.plan, parts or [lb for lb in sent.get("parts", []) if lb in there])
    if not tab.plan["counts"]["parts"]:
        raise ToolError("The project has no parts to draw: get_state says why.")
    png, info = _drawn(views_png, tab.plan, highlight=[pc["label"] for _, pc in rows], points=sent.get("points", ()), views=tuple(views or VIEW_NAMES))
    text = [f"{v['name']}: " + (f"labels left out: {', '.join(_some(v['hidden'], 20))}" if v["hidden"] else "every label is shown") for v in info["views"]]
    if rows:
        text += [COLUMNS, *_some([_row(tab.plan, *r) for r in rows[:ROWS]], ROWS)]
    return ["\n".join([*([since] if since else []), *text]), png]


@tool
def view_sheet(ctx: Context, sheet: int = 1):
    """A picture of one cut sheet (the first is 1), its parts labelled, with the points the person sent."""
    tab, since = _looked(ctx)
    plan = tab.plan
    if not 1 <= sheet <= plan["sheets"]:
        raise ToolError(f"There is no sheet {sheet}: the project has {_count(plan['sheets'], 'sheet')}, numbered from 1.")
    png, info = _drawn(sheet_png, plan, sheet - 1, points=A.pointing(tab.client, A.SENT).get("points", ()))
    W, H = plan["sheet"]
    return ["\n".join([*([since] if since else []), f"sheet {sheet} of {plan['sheets']}, {W:g} × {H:g} mm, all sheets {plan['sheet_usage']:.0%} used",
                       f"parts: {', '.join(info['parts'])}", *([f"labels left out: {', '.join(info['hidden'])}"] if info["hidden"] else [])]), png]


@tool
def inspect_parts(ctx: Context, labels: list[str] | None = None, filter: Literal["errors", "warnings"] | None = None, page: int = 1):
    """The parts in numbers, 30 on a page: plane, size, place in the model, the parts each crosses, its errors with numbered fixes, its warnings. `filter`: only parts with errors, or with warnings."""
    tab, since = _looked(ctx)
    plan = tab.plan
    rows = _pieces(plan, labels) if labels else [(sl, pc) for sl in plan["slices"] for pc in sl["pieces"]]
    rows = [r for r in rows if not filter or r[0][filter]]
    out = [since] if since else []
    if filter == "errors":                                   # those of no part: the project's own, and the slices left out
        out += _grouped(e for e in _errors(plan) if e[0] == "project" or e[1].startswith("left out: "))
    pages = max(1, math.ceil(len(rows) / ROWS))
    if not 1 <= page <= pages:
        raise ToolError(f"There is no page {page}: {_count(len(rows), 'part')} on {_count(pages, 'page')}.")
    out += [f"{_count(len(rows), 'part')}, page {page} of {pages}", COLUMNS]
    told = set()
    for sl, pc in rows[(page - 1) * ROWS:page * ROWS]:
        out.append(_row(plan, sl, pc))
        if sl["label"] not in told:                          # a slice's parts share its errors and its fixes
            told.add(sl["label"])
            of = "" if pc["label"] == sl["label"] else f" of {sl['label']}"
            out += [f"    error{of}: {e}" for e in _trouble(sl, 2000)] + [f"    warning{of}: {w}" for w in sl["warnings"]]
    return "\n".join(out)


def _known(mode: str, name: str):
    """The technique's setting of this name."""
    known = {p.name: p for p in _params(mode)}
    if name in ("material", "machine"):
        raise ToolError(f"set_up changes the {name}.")
    if name not in known:
        raise ToolError(f"The technique {mode} has no setting {name!r}. Closest: {_close(name, known)}. describe_settings lists them all.")
    return known[name]


def _needs(p) -> str:
    on = p.show_if[1] if isinstance(p.show_if[1], list) else [p.show_if[1]]
    return f"it needs {p.show_if[0]} = {' or '.join(map(_say, on))}"


def _number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _list(of, n: int = 0):
    return lambda v: isinstance(v, list) and (not n or len(v) == n) and all(map(of, v))


def _text(v) -> bool:
    return isinstance(v, str)


# What each type of setting holds (lamina3d/core/modes: Param). The page draws these values as they are, and a list where it expects
# pairs stops it, on every reload too
_line, _triangle = _list(_list(_number, 3), 2), _list(_list(_number, 3), 3)
SHAPES = {"number": _number, "int": _number, "bool": lambda v: isinstance(v, bool), "vec2": _list(_number, 2), "vec3": _list(_number, 3), "points": _list(_list(_number, 2)),
          "curve": lambda v: _list(_list(_number, 2))(v) and len(v) > 1, "lines3": _list(_line), "edges": _list(_line), "faces": _list(_triangle), "facesets": _list(_list(_triangle)),
          "map": lambda v: isinstance(v, dict) and all(map(_number, v.values())), "names": lambda v: isinstance(v, dict) and all(map(_text, v.values())), "labels": _list(_text), "chips": _list(lambda v: _number(v) or _text(v)),
          "color": lambda v: _text(v) and bool(re.fullmatch(r"#[0-9a-fA-F]{6}", v))}


def _value(p, v):
    """The value as the form would hold it, or what is wrong with it: Param.coerce takes what it can and says nothing."""
    try:
        out = p.coerce(v)
        of = _list(_number, 3) if p.name == "pivot" else None    # the one map of points
        bad = out not in p.choices if p.type == "choice" else not (all(map(of, out.values())) if of and isinstance(out, dict) else SHAPES.get(p.type, _text)(out))
    except (TypeError, ValueError):
        bad = True
    if bad:
        want = f"one of {', '.join(map(str, p.choices))}" if p.type == "choice" else f"a value like {json.dumps(p.default)} ({p.type})"
        raise ToolError(f"{p.name} cannot be {json.dumps(v)}: it takes {want}.")
    return out


def _asked(p, v, used) -> str:
    """'' when the build used what was asked, else what it used instead. A number outside its range is moved into it."""
    want = float(v) if p.type in ("number", "int") and v not in (None, "") else p.coerce(v)
    if _norm(want) == _norm(used):
        return ""
    why = f" ({'max' if want > p.max else 'min'})" if isinstance(want, float) and p.min is not None and p.max is not None and not p.min <= want <= p.max else ""
    return f"{p.name} asked {_say(want, p.unit)}, used {_say(used, p.unit)}{why}"


def _teller(ctx: Context):
    """The build's stages as the call's progress. The build runs on this call's own worker thread, so each goes over to
    the event loop; a few a second are enough, and one that cannot be sent is not worth a slice."""
    last = [0.0]

    def tell(text, frac):
        if text and time.monotonic() - last[0] > 0.25:
            last[0] = time.monotonic()
            with contextlib.suppress(Exception):
                anyio.from_thread.run(ctx.report_progress, frac, 1.0, text)
    return tell


def _slice(ctx: Context, client: str, sess: dict, mode: str, prm: dict, why: str, said: str, asked: dict | None = None, example: str = "", job: str = ""):
    """The slice of every tool that changes something, and its answer: `said` (what was done), what differs from the
    result before, and the digest, with a small picture. The person wins: while the page slices this waits, and when
    the page slices meanwhile the answer says what the person did instead. `example` or `job`: another model than the
    tab's. Without a `ctx` it is no tool's call but an upload's (receive): no progress, no picture."""
    was = None
    if sess.get("alive") and not (example or job):
        with contextlib.suppress(HTTPException):
            was = A._plan(client, sess["job"])[1]
    memo = sess.get("memo", {})
    if example:                                              # as the page: no technique keeps what it had for the last model…
        memo = {}
    elif job:                                                # …and for an upload it keeps all but what belonged to that model
        memo = {m: {k: v for k, v in own.items() if k not in MODEL_BOUND} for m, own in memo.items()}
    elif mode != sess["mode"]:                        # as the page: the technique left keeps its settings for the way back
        memo = {**memo, sess["mode"]: {p.name: sess["params"][p.name] for p in MODES[sess["mode"]].params if p.name in sess["params"]}}
    missed = ""
    try:
        A.run_slice(client, mode, json.dumps(prm), example=example, job=job or ("" if example else sess["job"]), memo=None if memo == sess.get("memo") else json.dumps(memo),
                    base_rev=sess.get("rev", -1), by="assistant", why=why, tell=ctx and _teller(ctx))
    except HTTPException as e:
        if e.status_code == 423:
            missed = "the person is slicing and it takes long: your change was NOT made. Call again in a moment."
        elif e.status_code == 409:
            missed = "the person changed the settings while you worked: your change was NOT made. Look at the project as it is now, and make it again if it still fits."
            if not A.page_done(client):
                missed += " The person's slice still runs."
            elif (A.session(client).get("revs") or [{}])[-1].get("by") == "assistant":
                missed = "a later call of yours replaced this one: its change was NOT made. Make one change at a time."
        else:
            raise ToolError(f"The slice failed, and the project is as it was: {e.detail}") from None
    tab = _tab(client)
    since = _news(tab)
    _seen(client, tab.sess.get("rev", 0))
    if missed:
        return _digest(tab, since, [missed])
    first = [said]
    if off := [a for p, v in (asked or {}).values() if (a := _asked(p, v, tab.plan["params"].get(p.name)))]:
        first.append("asked ≠ used: " + "; ".join(off))
    prm = coerce_params(MODES[mode], tab.sess["params"])
    if idle := [f"{p.name} ({_needs(p)})" for p, _ in (asked or {}).values() if not _shown(p, prm)]:
        first.append("no effect now: " + "; ".join(idle))
    if was:
        first.append(f"before: {_result(was)}")
        old, new = ({(h.get("label", "project"), e) for h in (p, *p["slices"], *p["dropped"]) for e in h["errors"]} for p in (was, tab.plan))
        for what, gone in (("errors gone", old - new), ("new errors", new - old)):
            if gone:
                first.append(f"{what}: " + "; ".join(_some((_cut(e, 110) for e in _grouped(sorted(gone))), 5)))
    text = _digest(tab, since, first)
    return [text, _drawn(views_png, tab.plan, views=("iso",), cell=512)[0]] if ctx and tab.plan["counts"]["parts"] else text


@tool
def change_settings(ctx: Context, set: dict[str, Any], why: str, technique: str | None = None, brief: str | None = None):
    """Changes settings (and the technique), slices, and tells what came of it. `set`: setting name → new value, null for its default. `why`: one short sentence the person reads beside the change. `brief`: a new text for what the project is for. The change goes into the person's tab at once."""
    if not why.strip():
        raise ToolError("Say why: the person reads it beside the change.")
    if not set and not technique and brief is None:
        raise ToolError("Nothing to change: give `set`, `technique` or `brief`.")
    if len(brief or "") > BRIEF:
        raise ToolError(f"The brief takes {BRIEF} characters, yours has {len(brief)}.")
    client = _client(ctx)
    tab = _tab(client)
    sess = tab.sess
    mode = technique or sess["mode"]
    if mode not in MODES:
        raise ToolError(f"No technique is called {mode!r}. The techniques: {', '.join(MODES)}")
    asked = {n: (_known(mode, n), v) for n, v in set.items()}
    prm = dict(sess["params"])
    if mode != sess["mode"]:                                 # as the page's setMode: the common settings stay, the technique's own are its last ones or its defaults
        own = {p.name for m in (sess["mode"], mode) for p in MODES[m].params}   # of both: a common setting of the one can be the other's own
        prm = {k: v for k, v in prm.items() if k not in own} | sess.get("memo", {}).get(mode, {})
    new = {n: _value(p, v) for n, (p, v) in asked.items()}
    before = coerce_params(MODES[mode], prm)
    said = [f"technique {sess['mode']} → {mode}"] if mode != sess["mode"] else []
    said += [f"{n} {_say(before[n], asked[n][0].unit)} → {_say(v, asked[n][0].unit)}" for n, v in new.items()]
    if brief is not None:
        new["brief"] = brief.strip()
        said.append("the brief")
    return _slice(ctx, client, sess, mode, prm | new, why, f"you changed: {'; '.join(said)}", asked)


@tool
def apply_fix(ctx: Context, part: str, option: int):
    """Applies one of the numbered fixes the digest or inspect_parts lists for a part ("project" for the project's own errors), and slices."""
    client = _client(ctx)
    tab = _tab(client)
    if tab.sess.get("rev", 0) != _seen(client):              # the numbers are those of the plan the assistant saw
        tab, since = _looked(ctx)
        return _digest(tab, since, ["no fix was applied: the project changed since your last call, so the fixes may have other numbers. Choose again from these."])
    holder = tab.plan if part == "project" else _pieces(tab.plan, [part])[0][0]
    opts = _fixes(holder)
    if not 1 <= option <= len(opts):
        raise ToolError(f"{part} has {_count(len(opts), 'fix') if len(opts) == 1 else f'{len(opts)} fixes'}" + "".join(f"\n[{i + 1}] {o['title']}" for i, o in enumerate(opts)))
    fix = opts[option - 1]
    prm = dict(tab.sess["params"])
    for k, v in fix["set"].items():                          # as the page's applyFix: a map gains entries, a list of slices or planes too
        if isinstance(v, dict):
            v = {**(prm.get(k) or {}), **v}
        elif isinstance(v, list) and k in ("skip", "extra_x", "extra_y"):
            v = [*(prm.get(k) or []), *(x for x in v if x not in (prm.get(k) or []))]
        prm[k] = v
    return _slice(ctx, client, tab.sess, tab.sess["mode"], prm, f"fix for {part}: {fix['title']}", f"you applied the fix for {part}: {fix['title']}")


# ---------------------------------------------------------------- a model the assistant brings

# The settings that belong to one model (its millimetres, its part labels, its shape): another model starts without them.
# The page's own list, MODEL_BOUND in lamina3d/web/static/js/form.js; tests/test_mcp.py compares the two
MODEL_BOUND = {"axes", "curve", "branches", "dowels", "skip", "offset", "tilt", "roll", "thick", "stock", "wall", "cut_shift", "grow", "pivot", "center", "extra_x", "extra_y",
               "rotate", "size", "scale", "shrinkwrap", "hollow", "thicken", "round", "smooth", "lights"}
UPLOAD_LIFE = 600                                            # s an upload link works
LINK_TIME, LINK_CAP = 60.0, 200_000_000                      # s and bytes a download may take; LAMINA_MAX_UPLOAD_MB, where it is set, is the cap
PUBLIC_V6 = ipaddress.ip_network("2000::/3")                 # outside it: a v4 address mapped or behind NAT64, link-local, multicast…


def _is_model(name: str) -> bool:
    return pathlib.PurePath(name).suffix.lower() in A.MESH_SUFFIXES


def _model_file(name: str) -> str:
    """The name, if it is one of a model file."""
    if not _is_model(name):
        raise ToolError(f"That is no model file: Lamina takes {', '.join(sorted(A.MESH_SUFFIXES))}.")
    return name


def _kept(client: str, name: str, data: BinaryIO) -> str:
    """The job of a model file, kept as the page's upload is (lamina3d/web/app.py _source: its cap, its types)."""
    A.client_dir(client).mkdir(parents=True, exist_ok=True)
    return A._source(client, UploadFile(data, filename=name), "", "")[0]


def _opened(ctx: Context | None, client: str, job: str):
    """A kept model sliced as the page slices a person's upload: the technique and its settings stay, what belonged to
    the last model goes. The session is read here, once the file is in: the person may have changed it meanwhile."""
    sess, name = A.session(client), _model(client, job)
    prm = {k: v for k, v in sess.get("params", {}).items() if k not in MODEL_BOUND | {"project", "rev", "light"}}   # nor the name: the page shows a person whose name it would be, and a save would put this model under it
    if prm.get("room") in [p["params"].get("room") for k, p in A.presets().items() if not k.startswith("_")]:
        prm.pop("room", None)                                # a lamp example's dark room leaves with it, as in the page; one of the person's own stays
    return _slice(ctx, client, sess, sess.get("mode", "stacked"), prm, f"opened {name}", f"you opened {name}", job=job)


def _links() -> pathlib.Path:
    """The open upload links, an empty file each: <seal>.<client>.<when it ends>. Files, so that every worker process
    knows them and only one can take each; beside the jobs tree, not in it, as assistants_file."""
    return A.JOBS.parent / "upload-links"


def _seal(token: str, once: str) -> str:
    """What is kept of a link: not the link itself, and bound to the pairing, so that it ends when the pairing does."""
    return hmac.new(token.encode(), once.encode(), hashlib.sha256).hexdigest()


def _upload_link(ctx: Context, client: str, name: str) -> str:
    if re.search(r'["“”„$`;,\x00-\x1f]', _model_file(name)):  # a shell, or curl's -F, reads these as more than a name
        raise ToolError("The command cannot carry this file name. Copy the file to a plain name, such as lamp.stl, and ask again with that.")
    _links().mkdir(exist_ok=True)
    for f in _links().glob("*.*.*"):
        if int(f.suffix[1:]) < time.time():
            f.unlink(missing_ok=True)
    once = secrets.token_urlsafe(32)
    (_links() / f"{_seal(_token(ctx.headers), once)}.{client}.{int(time.time()) + UPLOAD_LIFE}").touch()
    send = f'-sS -F "model=@{name}" {str(ctx.request_context.request.base_url).rstrip("/")}/api/assistant/upload/{once}'
    return (f"Nothing changed yet. Send the file with one of these commands, run where the file is. The link works once, for {UPLOAD_LIFE // 60} minutes, for this tab only. "
            f"The command answers with the project once the model is sliced, which can take a minute.\nmacOS, Linux, bash: curl {send}\nWindows: curl.exe {send}")


def _taken(once: str) -> str:
    """The client whose tab this upload link is for; the link is used up now. Every link is compared, each in constant
    time, and of two requests at once one has it."""
    paired, hit = A.assistants(), None
    for f in _links().glob("*.*.*"):
        seal, client, until = f.name.split(".")
        if client in paired and hmac.compare_digest(seal, _seal(paired[client], once)) and int(until) >= time.time():
            hit = f, client
    if hit and A.claim(hit[0], hit[0].with_name("taken-" + hit[0].stem.split(".")[0])):
        return hit[1]
    raise HTTPException(404, "This upload link does not work: it was used already, it is too old, or the assistant was disconnected. open_model(upload=...) gives a new one.")


def _loopback(name: str) -> bool:
    with contextlib.suppress(ValueError):
        ip = ipaddress.ip_address(name)
        return (getattr(ip, "ipv4_mapped", None) or ip).is_loopback
    return name == "localhost"


def _same_computer(request: Request) -> bool:
    """Does this call come from the computer Lamina runs on, with its files? A reverse proxy there has a loopback address
    too, so nothing may say that the call was forwarded; and in a container a path is the container's own."""
    host = A.HOST.fullmatch(request.headers.get("host", "").lower())
    return (bool(host and request.client) and _loopback(host[1] or host[2]) and _loopback(request.client.host)
            and not any(h.startswith("x-forwarded") or h in ("forwarded", "x-real-ip", "via") for h in request.headers)
            and not any(os.path.exists(f) for f in ("/.dockerenv", "/run/.containerenv")))


def _own_file(request: Request, client: str, file: str) -> str:
    """The job of a model file on this computer."""
    if os.environ.get("LAMINA_OWN_FILES") != "1" or not _same_computer(request):   # the setting first: behind a proxy that says nothing of itself, every call looks like one from here
        raise ToolError("Lamina runs on another computer, in a container or as a server, so it cannot read a file by its path. Use `upload` with the file name: it gives a command that sends the file.")
    path = pathlib.Path(_model_file(file))
    if not path.is_absolute() or path.drive.startswith("\\\\"):   # \\server\…: Windows would sign in to whatever computer that names
        raise ToolError("Give the whole path of a file on this computer, such as C:/models/lamp.stl or /home/me/lamp.stl.")
    if not (os.access(path, os.R_OK) and path.is_file()):
        raise ToolError(f"There is no such file, or it cannot be read: {file}")
    with open(path, "rb") as f:
        return _kept(client, path.name, f)


def _public(address: str) -> bool:
    """On the public internet itself, and no v6 address with a v4 one inside, which may lead back into this network."""
    ip = ipaddress.ip_address(address)
    return ip.is_global and not ip.is_multicast and (ip.version == 4 or ip in PUBLIC_V6 and not ip.sixtofour)


def _dial(address: str, host: str, left: float) -> ssl.SSLSocket:
    """A TLS connection to this address, its certificate checked for the name."""
    return ssl.create_default_context().wrap_socket(socket.create_connection((address, 443), timeout=min(10, max(1, left))), server_hostname=host)


@contextlib.contextmanager
def _answer(link: str, end: float):
    """What an https link answers, until `end`. The link may come from a text the assistant read, and this server may
    stand in a private network: only public addresses are asked, and the address that was checked is the one connected
    to, as a second lookup could give another."""
    try:
        u = urllib.parse.urlsplit(link)
        host = (u.hostname or "").encode("idna").decode()
        plain = u.scheme == "https" and host and "@" not in u.netloc and u.port in (None, 443)
    except ValueError:
        plain = False
    if not plain:
        raise ToolError("Lamina downloads plain https links only: no http, no port, no user name in the link.")
    try:
        found = list(dict.fromkeys(a[4][0] for a in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)))
    except OSError:
        found = []
    if not found or not all(map(_public, found)):
        raise ToolError(f"{host} is not a public internet address, so Lamina does not download from it. Use `upload` for a file you have.")
    sock = timer = None

    def stop():
        with contextlib.suppress(OSError):
            socket.socket.shutdown(sock, socket.SHUT_RDWR)
    try:
        for address in found:
            try:
                sock = _dial(address, host, end - time.monotonic())
                break
            except OSError:
                if address == found[-1]:
                    raise
        timer = threading.Timer(end - time.monotonic(), stop)    # the socket's own timeout starts again at each read: a byte now and then would never end
        timer.start()
        conn = http.client.HTTPSConnection(host, 443)
        conn.sock, conn.auto_open = sock, 0                  # it never connects by itself
        conn.request("GET", urllib.parse.quote((u.path or "/") + (u.query and "?" + u.query), safe="%/:=&?~+!$,;'@()*[]"), headers={"User-Agent": "Lamina"})
        yield conn.getresponse()
    except (OSError, http.client.HTTPException, ValueError) as e:
        raise ToolError(f"The download took longer than {LINK_TIME:.0f} s." if time.monotonic() >= end else f"The download failed: {_cut(str(e) or type(e).__name__, 200)}") from None
    finally:
        if timer:
            timer.cancel()
        if sock:
            sock.close()


def _download(link: str) -> tuple[str, bytes]:
    """The model file of an https link, as (name, content)."""
    end, cap, paths = time.monotonic() + LINK_TIME, A.MAX_UPLOAD or LINK_CAP, []
    for _ in range(4):                                       # the link and three redirects, each checked the same way
        with _answer(link, end) as r:
            paths.insert(0, urllib.parse.unquote(urllib.parse.urlsplit(link).path))
            if r.status in (301, 302, 303, 307, 308) and r.getheader("Location"):
                link = urllib.parse.urljoin(link, r.getheader("Location"))
                continue
            if r.status != 200:
                raise ToolError(f"The link answered {r.status}, not with a file. Give the link that downloads the file itself, without a login.")
            if r.headers.get_content_type() == "text/html" or r.getheader("Content-Encoding", "identity") != "identity":
                raise ToolError("The link does not give a model file as it is, but a web page or a compressed copy. Give the link that downloads the file itself (on GitHub: the raw one).")
            names = ["".join(filter(str.isprintable, re.split(r"[\\/]", n or "")[-1])) for n in (r.headers.get_filename(), *paths)]
            name = _model_file(next(filter(_is_model, names), ""))
            body = bytearray()
            while chunk := r.read(1 << 16):
                body += chunk
                if len(body) + (r.length or 0) > cap:
                    raise ToolError(f"The file is bigger than the {cap // 1_000_000} MB Lamina downloads.")
            if r.length or time.monotonic() >= end:
                raise OSError("it stopped half way")
            return name, bytes(body)
    raise ToolError("The link sends on to another link more than three times. Give the last one.")


@tool
def open_model(ctx: Context, example: str | None = None, file: str | None = None, link: str | None = None, upload: str | None = None):
    """Opens another model in the person's tab, in place of the one there. Give exactly one: `file`, the whole path of a model file, when Lamina runs on your computer; `upload`, a file name: you get a one-use command that sends the file, from any computer with a shell; `link`, an https link to a model file; `example`, a bundled example. Never put a model's content in a call. The technique and the settings stay, without those of the last model (its size, its turn, edits of its parts); an example brings its own, and only the sheet, the machine and the fit settings stay."""
    if sum(v is not None for v in (example, file, link, upload)) != 1:
        raise ToolError("Give exactly one of `example`, `file`, `link` and `upload`.")
    client = _client(ctx)
    if upload is not None:
        return _upload_link(ctx, client, upload)
    if file is not None:
        return _opened(ctx, client, _own_file(ctx.request_context.request, client, file))
    if link is not None:
        name, body = _download(link)
        return _opened(ctx, client, _kept(client, name, io.BytesIO(body)))
    names, presets = A.examples(), A.presets()
    if example not in names:
        raise ToolError(f"No example is called {example!r}. The examples: {', '.join(names)}")
    sess = A.session(client)
    preset = presets.get(example, {"mode": sess.get("mode", "stacked"), "params": {}})
    want, have = preset["params"], sess.get("params", {})
    if sess.get("job") and (want["machine"] != have.get("machine") if "machine" in want else want.get("material", have.get("material")) != have.get("material")):
        return _in_page(ctx, {"do": "example", "name": example}, True)     # maybe another machine, with its own kerf, fit and bed: the page has the list
    stay = {p.name for p in COMMON if p.group in ("sheet", "fit")} | {"machine", "material", "material_kind", "stock_kind", "density", "brief"}
    if "material" in preset["params"]:
        stay -= {"material_kind"}                            # the kind of the material before
    prm = {k: v for k, v in sess.get("params", {}).items() if k in stay} | preset["params"]
    return _slice(ctx, client, sess, preset["mode"], prm, f"opened the example {example}", f"you opened the example {example}", example=example)


@tool
def point_at(ctx: Context, note: str, parts: list[str] | None = None, point: list[float] | None = None):
    """Shows the person a place in the page: a mark (A1, A2, …) at `point` ([x, y, z], mm, model frame), on `parts`, or both, with your `note` beside it. The marks stay until the person closes them or the project gets another model."""
    tab, since = _looked(ctx)
    if not note.strip():
        raise ToolError("Say what is there: the person reads the note beside the mark.")
    if not parts and not point:
        raise ToolError("Give `parts`, `point`, or both.")
    if point and (len(point) != 3 or not all(map(math.isfinite, point))):
        raise ToolError("`point` is three numbers: [x, y, z], mm, in the model frame.")
    marks = A.pointing(tab.client, A.POINTED).get("marks", [])
    name = f"A{int(marks[-1]['name'][1:]) + 1 if marks else 1}"
    at = [pc["label"] for _, pc in _pieces(tab.plan, parts or [])]
    A.point(tab.client, A.POINTED, {"marks": [*marks, {"name": name, "parts": at, "xyz": point or None, "note": _cut(note.strip(), 300)}][-MARKS:]})
    return "\n".join([*([since] if since else []), f"{name} is in the person's page" + (f", on {', '.join(at)}" if at else "") + "."])


CLAIM, DONE = 90.0, 300.0                                    # s: a page behind another tab looks once a minute; then it opens the project and slices it


def _in_page(ctx: Context, ask: dict, changes: bool) -> str:
    """Has the page do something only it can, and gives what it says came of it, with the digest when that changes the
    project."""
    tab, since = _looked(ctx)
    text = _asked_of(ctx, tab.client, ask)
    if not changes:
        return "\n".join(x for x in (since, text) if x)
    tab = _tab(tab.client)                                   # what the page did is the assistant's own doing: no news to it
    _seen(tab.client, tab.sess.get("rev", 0))
    return _digest(tab, since, [text])


def _asked_of(ctx: Context, client: str, ask: dict) -> str:
    ask = {"id": secrets.token_hex(8), "until": time.time() + CLAIM, **ask}
    f, reply = (A.client_dir(client) / name.format(ask["id"]) for name in (A.ASK, A.ANSWER))
    A.swap_in(lambda tmp: tmp.write_text(json.dumps(ask)), f)
    tell, start = _teller(ctx), time.monotonic()
    while (gone := time.monotonic() - start) < CLAIM + DONE:
        with contextlib.suppress(OSError, ValueError):
            got = json.loads(reply.read_text(encoding="utf-8"))
            reply.unlink(missing_ok=True)
            if got["error"]:
                raise ToolError(got["text"])
            return got["text"]
        if gone > CLAIM and A.claim(f, f.with_suffix(".taken")):
            raise ToolError("The person's page did not answer, and nothing was done: is the tab open? Ask the person to bring it to the front, then try again.")
        tell("waiting for the person's page", min(gone / CLAIM, 0.9))
        time.sleep(0.2)
    raise ToolError("The person's page began and did not say how it ended. Look with get_state before you try again.")


@tool
def library(ctx: Context, action: Literal["list", "open", "save_version"], name: str | None = None, version: str | None = None):
    """The person's library of saved projects, which their page keeps. `list`: the projects and their versions, and what is open now. `open`: `version` of the project `name` (without `version` its newest) opens in the tab, in place of what is there; the person has a button back. `save_version`: saves the project as it is as a new version (1.0 → 1.1); `name` is for a project that has none yet. Nothing in the library is ever overwritten or deleted."""
    if action == "open" and not (name or "").strip():
        raise ToolError("Say which project to open: `name`, as `list` gives it.")
    return _in_page(ctx, {"do": action, "name": (name or "").strip()[:200], "rev": (version or "").strip().removeprefix("v")[:40]}, action != "list")


@tool
def set_up(ctx: Context, why: str = "", material: str | None = None, machine: str | None = None, thickness: float | None = None):
    """What the parts are cut from, and on what: the `material` and the `machine`, by their names in the page's lists, which a call without them gives. The page also picks what goes with them: a stock thickness (unless you give `thickness`, mm), a machine that cuts the material, its kerf and slot fit, and a sheet size. `why`: one short sentence the person reads beside the change."""
    if thickness is not None and not 0.05 <= thickness <= 100:
        raise ToolError("`thickness` is 0.05 to 100 mm.")
    change = bool(material or machine or thickness)
    if change and not why.strip():
        raise ToolError("Say why: the person reads it beside the change.")
    return _in_page(ctx, {"do": "set_up", "material": material, "machine": machine, "thickness": thickness, "why": _cut(why.strip(), 300)}, change)


# what export offers → the download of lamina3d/web/app.py (JOB_ROUTES; _file_of picks the one of a printed job) and what it holds
EXPORTS = {
    "cut_files": ("export", "a zip with the sheets to cut, the assembly key and the project file"),
    "stl": ("stl", "the assembled model, as a mesh"),
    "step": ("step", "the assembled model, as solids for CAD"),
    "print_set": ("proto", "a zip with every part of a printed job flat for the 3D printer (STL and 3MF)"),
    "small_copy": ("proto", "a zip with the parts of a cut job at a smaller scale for a 3D printer (STL and 3MF), to try the build before the cut"),
    "fit_test": ("fitcut", "a zip with five small joints, each with another slot offset: make it first, the one that fits gives the slot offset"),
    "kerf_test": ("kerftest", "a zip with seven squares and their holes: cut it from a scrap first, the square that fits its hole snug gives the kerf"),
    "assembly_key": ("key", "what the labels mean and how the parts go together, as text"),
    "standoffs": ("standoffs", "the printed standoffs, as 3MF"),
}


@tool
def export(ctx: Context, kind: Literal["cut_files", "stl", "step", "print_set", "small_copy", "fit_test", "kerf_test", "assembly_key", "standoffs"], formats: list[Literal["svg", "dxf", "pdf", "eps"]] | None = None, scale: float | None = None):
    """A download link of the project as it is now, for the person. `formats`: the file types in cut_files, and in the fit and kerf test of a cut job (default svg and dxf). `scale`: the size of the small_copy (default 0.5)."""
    tab, since = _looked(ctx)
    holds = EXPORTS[kind][1]
    if scale is not None and kind != "small_copy":
        raise ToolError("`scale` is for small_copy only.")
    asked = ({"fmt": ",".join(formats)} if formats else {}) | ({"scale": 0.5 if scale is None else scale} if kind == "small_copy" else {})
    _file_of(tab.plan, kind, **asked)
    query = "?" + urllib.parse.urlencode(asked, safe=",") if asked else ""
    url = f"{str(ctx.request_context.request.base_url).rstrip('/')}/api/assistant/file/{_seal(_token(ctx.headers), 'file ' + tab.sess['job'])}/{tab.sess['job']}/{kind}{query}"
    return "\n".join([*([since] if since else []), url, f"holds: {holds}", f"the project now: {_result(tab.plan)}",
                      "The link always gives the project's last slice, and ends when the person disconnects you. Whoever has it can download the files: give it to the person only."])


def _file_of(plan: dict, kind: str, fmt: str = "", scale: float = 0.5) -> tuple[str, dict]:
    """The download behind an export and what the page's own button sends with it. The link asks again: it gives the
    project's last slice, which can be another kind of job by then."""
    p, route = plan["params"], EXPORTS[kind][0]
    printed = bool(p.get("printed"))
    if kind == "standoffs" and not plan.get("standoffs"):
        raise ToolError("This project has no standoffs.")
    if kind == "print_set" and not printed:
        raise ToolError("This project is cut, not printed. small_copy gives its parts for a 3D printer.")
    if kind == "small_copy" and printed:
        raise ToolError("This project is printed: print_set gives its parts at full size.")
    if kind == "small_copy" and not 0.05 <= scale <= 5:
        raise ToolError("`scale` is 0.05 to 5.")
    if kind == "fit_test" and plan.get("fit_test") is False:
        raise ToolError("This project has no joint that the slot offset sizes, so it has no fit test.")
    if kind == "kerf_test" and (printed or p.get("tool_d", 0) > 0):
        raise ToolError("The kerf test is for a job cut by a laser or another cutter that burns a kerf.")
    if fmt and (kind not in ("cut_files", "fit_test", "kerf_test") or printed and kind != "cut_files"):
        raise ToolError("`formats` is for the files to cut only.")
    if printed and kind in ("print_set", "fit_test"):        # printed as it is: its own slot offset and label size
        return "proto" if kind == "print_set" else "fit", {"offset": p["slot_offset"], "font": p["font"]}
    return route, ({"fmt": fmt} if fmt else {}) | ({"scale": scale} if kind == "small_copy" else {})


def give(seal: str, job: str, kind: str, fmt: str = "", scale: float = 0.5):
    """A file of the project by the assistant's link. The link has no client id, which would open the tab itself to
    whoever holds it, and it ends with the pairing, as an upload link does."""
    for client, token in A.assistants().items():
        if kind in EXPORTS and hmac.compare_digest(seal.encode(), _seal(token, f"file {job}").encode()):
            try:
                route, args = _file_of(A._plan(client, job)[1], kind, fmt, scale)
            except ToolError as e:
                raise HTTPException(400, str(e)) from None
            return A.JOB_ROUTES[route](client, job, **args)
    raise HTTPException(404, "This link does not work any more: the assistant was disconnected, or the tab has another model. Download the file in the page.")


# Off unless asked for: the local install asks (lamina3d/web/app.py main), Docker does with LAMINA_MCP=1, a public address never.
# At the end: the routes name what is defined above
if os.environ.get("LAMINA_MCP") == "1":
    enable()
