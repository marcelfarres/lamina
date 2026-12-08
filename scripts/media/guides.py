"""The pictures of the site's guides (docs/<slug>/index.html), from the running app, into
docs/media/guides/<slug>-<n>.jpg: one for each numbered step, the control the step names ringed and labelled, and
<slug>-<name>.jpg for what one setting changes.

    uv run python scripts/media/guides.py                  every guide
    uv run python scripts/media/guides.py stacked-slices   only these

One function for each guide. It walks the guide's steps in their order, from a new tab at the guide's own link
(app/index.html#<technique>/<example>), and step() saves one picture for each: the window's width, so the reader sees
where the control is. compare() saves what one setting changes: the 3D view at two or three values, with the counts.
The look is news.py's: its App, its ring with a dark edge and a word label, its 900 px JPGs. Run it again after an
interface change, then look at every picture before it goes in a page.
"""
import functools
import http.server
import io
import sys
import threading

import numpy as np
from PIL import Image, ImageDraw
from shapely.geometry import LineString, Polygon

from news import ROOT, App, above, caption, fold_to, save, side_by_side, tag
from serve import serve_app                 # news.py puts tests/ on the path

OUT = ROOT / "docs" / "media" / "guides"
WINDOW = {"width": 1100, "height": 760}     # 900 px wide in the JPG: the labels on the page still read


WARN_FIX = "#msgs .msg.warn:has(.fix)"       # the first warning with its fix buttons, under the counts


def row(tab, p):                            # a setting's row, by its name in the technique's schema
    return f"section[data-tab={tab}] .f[data-p={p}]"


def stepper(app, slug):
    """step((selector or box, label), ...) saves <slug>-1.jpg, -2, ... in the order it is called. A ringed row in the
    settings column is scrolled to its middle first. A third item "below" puts the label under the ring: above it, it
    would hide the control of the step before. The picture is the window's width, from over the ringed controls down
    to the counts under the 3D view (Marcel, 2026-11-24: about half the height of the whole window)."""
    n = 0

    def step(*marks):
        nonlocal n
        n += 1
        for m, *_ in marks:
            if isinstance(m, str):
                app.p.locator(m).first.evaluate("e => e.closest('#tabs') && e.scrollIntoView({block: 'center'})")
        app.p.mouse.move(WINDOW["width"] - 5, 45)   # off every control: left on the last click, it opened that row's help
        app.p.wait_for_timeout(400)
        boxes = [app.box(m) if isinstance(m, str) else m for m, *_ in marks]
        bottom = min(WINDOW["height"], max(app.box("#stats")[3], *(b[3] + (50 if below else 0)   # room for a label under
                                                                     for b, (_m, _l, *below) in zip(boxes, marks))) + 6)
        top = max(0, min(min(b[1] for b in boxes) - 60, bottom - WINDOW["height"] // 2))
        img = app.grab((0, top, WINDOW["width"], bottom), [(m, "" if below else label) for m, label, *below in marks])
        oy = max(0, top - 12)                       # grab's crop starts 12 px over the area
        for (a, _, _, e), (_m, label, *below) in zip(boxes, marks):
            if below:
                tag(ImageDraw.Draw(img), a - 6, e + 12 - oy, label)
        save(f"{slug}-{n}", img, OUT)
    return step


# ---- the steps the guides share ----------------------------------------------------------------------------------


def opened(app, step):                      # the app as the guide's link opens it, then where a model of yours goes in
    step(("nav button[data-t=model]", "Model tab", "below"))
    step(("label.f:has(#file)", "upload"))


def kind(app, step, k, label):              # Sheet & fit: what you make with
    app.tab("sheet")
    app.p.click(f"#kind button[data-kind={k}]")
    app.idle()
    step((f"#kind button[data-kind={k}]", label))


def sheet(app, step):                       # the machine under it, the material and its thickness
    step(("#kind .f:has(#machine)", "machine", "below"))
    step((".f:has(#material)", "material"))
    step((row("sheet", "thickness"), "thickness"))


def checks(app, step):     # the counts under the 3D view, with the first warning and its fix buttons if there is one:
    s = app.box("#stats")  # one ring round both, so the label sits over the 3D view and hides none of the counts
    w = app.box(WARN_FIX) if app.p.locator(WARN_FIX).count() else s
    step(((min(s[0], w[0]), s[1], max(s[2], w[2]), max(s[3], w[3])), "errors and warnings" + (", and their fixes" if w is not s else "")))


def fit_and_cut(app, step):                 # the fit test first, its answer on Sheet & fit, then the sheets
    app.tab("export")
    step(("#dlfit .r", "fit test"))
    app.tab("sheet")
    step((row("sheet", "slot_offset"), "slot offset"))
    app.tab("export")
    step(("#dl a.main", "the sheets"))


def build_order(app, step):                 # the steps slider over the 3D view, half way: the order the parts go in
    half = "s => {s.value = Math.round(s.max / 2); s.dispatchEvent(new Event('input'))}"
    app.p.locator("#steps").evaluate(half)
    app.p.wait_for_timeout(1200)
    step(("label:has(#steps)", "steps"))
    app.p.locator("#steps").evaluate("s => {s.value = s.max; s.dispatchEvent(new Event('input'))}")


# ---- what a setting changes: the 3D view once for each value, from one camera -------------------------------------


def counts(app, *names):                    # "93 parts · 3 sheet(s)", as the counts under the 3D view read
    rows = dict(app.p.eval_on_selector_all("#stats .stats > div", "ds => ds.map(d => [d.lastChild.textContent.trim(),"
                                           " d.querySelector('b').textContent.replace(/[^\\d.,%× ]/g, '').trim()])"))   # no ✓ or ⚠
    return " · ".join(f"{rows[n]} {n}" for n in names)


def view_middle(app, aspect):               # the model in the 3D view, clear of the bar over it and the tools left of it
    x0, y0, x1, y1 = app.box("#view canvas")
    w = min((y1 - y0 - 142) * aspect, x1 - x0 - 200)
    return (x0 + x1 - w) / 2 + 30, y0 + 112, (x0 + x1 + w) / 2 + 30, y1 - 30


def put(app, name, v):                      # one setting: a tick, a drawn curve or a list (state, sliced by the next), or typed
    if isinstance(v, bool):
        app.tick(name, v)
    elif isinstance(v, list):
        app.p.evaluate("([n, v]) => { window.__t.state()[n] = v }", [name, v])
    else:
        app.set(name, v)


def section(app, axis, share):              # the 3D view's section: what lies past a plane square to `axis` taken away
    app.p.select_option("#section_axis", axis)
    app.p.evaluate("v => { const s = document.querySelector('#section'); s.value = v; s.dispatchEvent(new Event('input')) }", share)
    app.p.wait_for_timeout(600)


def variants(app, slug, name, *cases, az=-55, el=18, zoom=1.0, aspect=0.8, show=("parts", "sheet(s)", "errors"), cut=None):
    """<slug>-<name>.jpg: the middle of the 3D view once for each case, side by side. A case is (its caption, {setting:
    value}); a list value (a drawn curve) goes in before the settings after it, which slice it. The counts of that plan
    are in the bottom corner. cut = (axis, %): the section view, so what is inside the model shows. Every setting is set
    back at the end: the pictures after it go on from the plan the guide's link opens. aspect: how wide each view is for
    1 high (a wide model)."""
    keys = list(dict.fromkeys(k for _, s in cases for k in s))
    was = {k: app.p.evaluate("n => { const s = document.querySelector('#p_' + n);"
                             " return s ? (s.type === 'checkbox' ? s.checked : s.value) : window.__t.state()[n] }", k) for k in keys}
    app.view(az, el, zoom)
    if cut:
        section(app, *cut)
    shots = []
    for text, settings in cases:
        for k, v in settings.items():
            put(app, k, v)
        img = caption(app.grab(view_middle(app, aspect)), text)
        tag(ImageDraw.Draw(img), 10, img.height - 44, counts(app, *show))
        shots.append(img)
        for m in app.p.locator("#msgs .msg.err").all_inner_texts()[:2]:    # what the guide's words must say about it
            print(f"  {text}: {' '.join(m.split())[:200]}")
    if cut:
        section(app, cut[0], 0)
    for k in sorted(keys, key=lambda k: not isinstance(was[k], list)):   # a list first: it waits for the next slice
        put(app, k, was[k])
    app.p.select_option("#viewmode", "both")
    app.p.wait_for_timeout(500)
    save(f"{slug}-{name}", side_by_side(*shots), OUT)


SHEET, CUT_EDGE = (201, 178, 122), (20, 20, 20)    # the parts' sheet colour and a dark edge round each cut
W_OUT = 900                                      # a picture of the guides is this wide at most (news.save)


def cut_parts(plan, axis, at):
    """The plan's parts cut by the plane square to `axis` at `at` mm: each cut as a quadrilateral in the plane's other
    two axes (the part's outline along the cut line, as thick as the part). A part that lies in the plane is left out."""
    k = "xyz".index(axis)
    a, b = (i for i in range(3) if i != k)
    out = []
    for s in plan["slices"]:
        for pc in s["pieces"]:
            for f in pc["facets"]:
                M = np.array(f["M"])
                o, ex, ey, n = M[:3, 3], M[:3, 0], M[:3, 1], M[:3, 2]
                g = np.array([ex[k], ey[k]])
                if np.hypot(*g) < 1e-6:
                    continue
                p0, d = g * (at - o[k]) / g.dot(g), np.array([g[1], -g[0]]) / np.hypot(*g)   # the cut line in the part's own 2D
                line = LineString([p0 - 1e5 * d, p0 + 1e5 * d])
                for poly in f["rings"]:
                    cut = Polygon(poly[0], poly[1:]).intersection(line)
                    for seg in getattr(cut, "geoms", [cut]):
                        if seg.is_empty or seg.geom_type != "LineString":
                            continue
                        w = [o + u * ex + v * ey for u, v in seg.coords]
                        h = np.array([n[a], n[b]]) * s["thickness"] / 2
                        e0, e1 = (np.array([q[a], q[b]]) for q in w)
                        out.append([e0 - h, e1 - h, e1 + h, e0 + h])
    return out


def drawn_cut(quads, box, size, labels=()):
    """The quadrilaterals of cut_parts drawn filled in the sheet colour with a dark edge, `box` (u0, v0, u1, v1, mm)
    fitted in `size` px, up = +v. labels: (u, v, text) in mm, each a tag with a line to its point."""
    W, H = size
    u0, v0, u1, v1 = box
    k = min((W - 40) / (u1 - u0), (H - 100) / (v1 - v0))
    px = lambda u, v: (20 + (u - u0) * k + (W - 40 - (u1 - u0) * k) / 2, H - 50 - (v - v0) * k)   # noqa: E731
    img = Image.new("RGB", size, "#17181c")
    d = ImageDraw.Draw(img)
    for q in quads:
        d.polygon([px(*p) for p in q], fill=SHEET, outline=CUT_EDGE)
    for u, v, text, tu, tv in labels:          # the point, the words, and where the words go
        x, y = px(u, v)
        tx, ty = px(tu, tv)
        d.line([(x, y), (tx + 8, ty + 16)], fill="#000000", width=5)
        d.line([(x, y), (tx + 8, ty + 16)], fill="#E69F00", width=2)
        d.ellipse((x - 5, y - 5, x + 5, y + 5), fill="#E69F00", outline="#000000", width=2)
        tag(d, tx, ty, text)
    return img


def sections(app, slug, name, cases, axis, at, box, size=(446, 420), show=("parts",), per_row=3):
    """<slug>-<name>.jpg: the plan cut square to `axis` at `at` mm, drawn flat, once for each case, per_row to a row. A
    case is (its caption, {setting: value}, labels for drawn_cut). Drawn from the plan's own parts, so what is solid
    shows solid and what is hollow shows empty, which the 3D view's section cannot show (it leaves the cut faces open).
    The settings are set back at the end."""
    keys = list(dict.fromkeys(k for _, s, _ in cases for k in s))
    was = {k: app.p.evaluate("n => { const s = document.querySelector('#p_' + n);"
                             " return s ? (s.type === 'checkbox' ? s.checked : s.value) : window.__t.state()[n] }", k) for k in keys}
    shots = []
    for text, settings, labels in cases:
        for k, v in settings.items():
            put(app, k, v)
        plan = app.p.evaluate("() => window.__t.plan()")
        img = caption(drawn_cut(cut_parts(plan, axis, at), box, size, labels), text)
        tag(ImageDraw.Draw(img), 10, img.height - 40, counts(app, *show))
        shots.append(img)
    for k in sorted(keys, key=lambda k: not isinstance(was[k], list)):
        put(app, k, was[k])
    save(f"{slug}-{name}", above(*(side_by_side(*shots[i:i + per_row]) for i in range(0, len(shots), per_row))), OUT)


def pieces(app, slug, name, picks, height=330):
    """<slug>-<name>.jpg: slices as they are cut, every piece in its place in the slice (the plan's outlines), side by
    side at one scale, each with its name and a label. picks: (slice name, the words under it)."""
    plan = app.p.evaluate("() => window.__t.plan()")
    by = {s["label"]: s for s in plan["slices"]}
    polys = [[[np.array(r) for r in poly] for pc in by[lab]["pieces"] for f in pc["facets"] for poly in f["rings"]] for lab, _ in picks]
    span = [np.ptp(np.vstack([q[0] for q in p]), 0) for p in polys]
    k = min((height - 110) / max(h for _, h in span), (W_OUT - 60 * len(picks)) / sum(w for w, _ in span))
    shots = []
    for (lab, words), p, (w, _) in zip(picks, polys, span):
        img = Image.new("RGB", (max(int(w * k) + 60, 320), height), "#17181c")   # room for its label
        d, lo = ImageDraw.Draw(img), np.vstack([q[0] for q in p]).min(0)
        xy = lambda r, lo=lo: [(30 + (x - lo[0]) * k, height - 50 - (y - lo[1]) * k) for x, y in r]   # noqa: E731
        for outside, *holes in p:           # the sheet colour inside the cut line, holes cut out again
            d.polygon(xy(outside), outline=CUT_EDGE, fill=SHEET)
            for h in holes:
                d.polygon(xy(h), outline=CUT_EDGE, fill="#17181c")
        caption(img, lab)
        tag(d, 10, height - 40, words)
        shots.append(img)
    save(f"{slug}-{name}", side_by_side(*shots), OUT)


def steps_at(app, k):                       # the build order's slider at step k (None: the end)
    app.p.locator("#steps").evaluate("(s, k) => {s.value = k ?? s.max; s.dispatchEvent(new Event('input'))}", k)
    app.p.wait_for_timeout(1200)


def graph(app, slug, name, settings, curve="spacing_curve"):
    """<slug>-<name>.jpg: the spacing graph as `settings` draw it, under its tick, with the line under it that says how
    many slices and how far apart, beside the 3D view of that plan. The settings are set back at the end."""
    was = {k: app.p.evaluate("n => { const s = document.querySelector('#p_' + n);"
                             " return s ? (s.type === 'checkbox' ? s.checked : s.value) : window.__t.state()[n] }", k) for k in settings}
    app.tab("technique")
    app.level("all")                         # `keep` is in the all list
    for k, v in settings.items():
        put(app, k, v)
    tick, box = row("technique", "spacing_vary"), row("technique", curve)
    app.p.locator(box).evaluate("e => e.scrollIntoView({block: 'center'})")
    app.p.mouse.move(WINDOW["width"] - 5, 45)
    app.p.wait_for_timeout(500)
    x1 = app.box("#view")[0] - 4             # the settings column only: the counts are in the pictures beside it
    save(f"{slug}-{name}", app.grab((0, app.box(tick)[1] - 50, x1, app.box(box)[3]), [(tick, "vary the spacing")]), OUT)
    for k in sorted(settings, key=lambda k: not isinstance(was[k], list)):
        put(app, k, was[k])
    app.level("basic")


def compare(app, slug, name, param, *values, word=None, **kw):
    """variants() of one setting: its name and value in the top corner of each view."""
    said = lambda v: "on" if v is True else "off" if v is False else v   # noqa: E731
    variants(app, slug, name, *((f"{word or param}: {said(v)}", {param: v}) for v in values), **kw)


def sheet_close(app, slug, name, share=(0.0, 0.04, 0.5, 0.6)):   # the top left: the nester starts there
    """<slug>-<name>.jpg: a part of the first cut sheet, close enough to read its labels. The preview is a drawing, so
    it is made 2400 px wide for this one picture and is sharp at that size."""
    app.p.set_viewport_size({"width": 2400, "height": 1700})
    app.p.locator("#sheets svg").first.evaluate(     # a copy over the page: the preview's own panel would clip it
        "e => {const c = e.cloneNode(true); c.id = 'close'; e.parentNode.append(c); c.style.cssText ="
        " 'position:fixed;left:0;top:0;width:2400px;height:auto;max-width:none;z-index:99999;background:#1e1f24'}")
    app.p.wait_for_timeout(600)
    img = Image.open(io.BytesIO(app.p.locator("#close").screenshot())).convert("RGB")
    app.p.evaluate("() => document.querySelector('#close').remove()")
    app.p.set_viewport_size(WINDOW)
    app.p.wait_for_timeout(600)
    a, b, c, e = share
    save(f"{slug}-{name}", img.crop((int(a * img.width), int(b * img.height), int(c * img.width), int(e * img.height))), OUT)


def whole(app, slug, name):                 # the whole window as it is: the settings, the 3D view, the counts, the sheets
    app.p.mouse.move(WINDOW["width"] - 5, 45)
    app.p.wait_for_timeout(400)
    save(f"{slug}-{name}", app.grab((0, 0, WINDOW["width"], WINDOW["height"])), OUT)


# ---- one function for each guide. Every picture of a guide shows ONE model: the example its link opens (Marcel,
# 2026-11-25: the stacked guide showed the horse, then a vase). The steps every job has (upload, size, machine,
# material, thickness, checks, fit test, files) have their pictures once, in start(); a technique's guide shows that
# technique's settings, and what each one changes --------------------------------------------------------------------


def start(app, step):                       # the steps every job has, on the bracket in Interlocked Slices
    opened(app, step)
    step((".f:has([data-rot])", "turn"))
    step((row("model", "size"), "model size"))
    app.tab("technique")
    step(("#modes", "the seven techniques"))
    app.tab("sheet")
    step(("#kind .kinds", "what you make with"))
    sheet(app, step)
    checks(app, step)
    fit_and_cut(app, step)
    build_order(app, step)
    whole(app, "3d-model-to-laser-cut", "plan")


def machines(app, step):                    # Sheet & fit once for each kind of machine, on the same bracket
    for k, label in (("laser", "Laser"), ("router", "Router"), ("printer", "3D printer")):
        kind(app, step, k, label)
    app.p.click("#kind button[data-kind=laser]")
    app.idle()
    step((row("sheet", "compensate"), "compensate kerf"), (row("sheet", "slot_offset"), "slot offset", "below"))
    app.p.click("#kind button[data-kind=router]")
    app.idle()
    step((row("sheet", "relief"), "inside-corner relief"), (row("sheet", "tool_d"), "bit diameter", "below"))
    app.p.click("#kind button[data-kind=laser]")
    app.idle()
    compare(app, "laser-cnc-or-3d-printer", "thickness", "thickness", 3, 6, az=-50, el=30, zoom=1.5, show=("parts",))


def stacked_slices(app, step):              # the horse the link opens: side profiles, 3 mm, on 2 mm dowels
    step(("nav button[data-t=technique]", "Technique tab", "below"))
    app.tab("technique")
    step((row("technique", "axis"), "axis"))
    step((row("technique", "distribution"), "distribution"))
    step((row("technique", "space"), "gap between layers"))
    step((row("technique", "connect"), "connect with"), (row("technique", "dowel_d"), "dowel diameter", "below"))
    checks(app, step)
    sheet_close(app, "stacked-slices", "labels")
    compare(app, "stacked-slices", "axis", "axis", "y", "z", "x")
    compare(app, "stacked-slices", "thickness", "thickness", 3, 6)
    compare(app, "stacked-slices", "gap", "space", 0, 4, word="gap")
    # ring slices change the inside only: the horse cut across its body at z = 0, seen from above (Marcel, 2026-12-08:
    # "we cannot see the difference, we need a cross section"). Each layer is a bar; the first and last are at the top
    # and the bottom of the drawing
    sections(app, "stacked-slices", "rings", [
        ("ring slices: off", {"ring_slices": False}, [(17, 2, "solid layers", -10, 44)]),
        ("ring slices: on, wall 8", {"ring_slices": True, "ring_wall": 8}, [(17, 2, "hollow", 5, 44), (-28, 2, "wall", -75, 44)]),
        ("wall: 16", {"ring_slices": True, "ring_wall": 16}, [(-24, 2, "wider wall", -75, 44)]),
        ("solid ends: on", {"ring_slices": True, "ring_wall": 8, "ring_caps": True}, [(10, -25, "solid end layer", 15, 44)]),
    ], "z", 0, (-82, -30, 68, 31), size=(446, 300), show=("parts", "dm² material"), per_row=2)
    # a gap that changes along the stack: on the head, up its height. The horse's thin profiles float across a gap
    # (14 errors at 6 mm on standoffs), so this one section shows the head; the guide's text says so
    app.example("head_igea", "stacked")
    for k, v in (("axis", "z"), ("distribution", "distance"), ("connect", "standoff"), ("dowel_d", 4), ("spacing_min", 4),
                 ("spacing_max", 16), ("spacing_fix", "curve")):
        put(app, k, v)
    mid = [[0, 13.6], [0.5, 5.2], [1, 13.6]]          # the graph's "dense in the middle" from 4 to 16 mm
    variants(app, "stacked-slices", "space_curve", ("gap 0", {"space": 0}), ("gap 6", {"space": 6}),
             ("gap 6 + curve: dense in the middle", {"space": 6, "spacing_curve": mid, "spacing_vary": True}),
             az=-60, el=10, show=("parts", "errors"))
    graph(app, "stacked-slices", "curve_graph", {"space": 6, "spacing_curve": mid, "spacing_vary": True})


def interlocking_slices(app, step):         # the torus the link opens, 8 by 8 slices in 3 mm
    step(("nav button[data-t=technique]", "Technique tab", "below"))
    app.tab("technique")
    step((row("technique", "up"), "assembly axis"))
    step((row("technique", "distribution"), "distribution"))
    step((row("technique", "nx"), "slices, 1st family"), (row("technique", "ny"), "slices, 2nd family", "below"))
    checks(app, step)
    build_order(app, step)
    compare(app, "interlocking-slices", "count", "nx", 5, 8, 12, az=-50, el=35, zoom=1.15, aspect=1.15, word="slices, 1st family")
    compare(app, "interlocking-slices", "axis", "up", "z", "x", az=-50, el=35, zoom=1.15, aspect=1.15, word="assembly axis")
    compare(app, "interlocking-slices", "thickness", "thickness", 3, 6, az=-50, el=35, zoom=1.15, aspect=1.15)
    compare(app, "interlocking-slices", "rotate", "rotate_grid", 0, 45, word="rotate grid", az=-90, el=80, zoom=1.15, aspect=1.15)   # from above


def papercraft(app, step):                  # the cow the link opens: low-poly, 1 mm card, glue tabs
    step(("nav button[data-t=technique]", "Technique tab", "below"))
    app.tab("technique")
    step((row("technique", "facet"), "face size"))
    step((row("technique", "joint"), "joint"))
    step((row("technique", "edge_labels"), "seam numbers"))
    checks(app, step)
    fold_to(app, 55)
    step(("label:has(#fold)", "fold"))
    fold_to(app, 100)
    compare(app, "papercraft", "facet", "facet", 0, 45, zoom=1.15, aspect=1.1, word="face size")
    compare(app, "papercraft", "window", "window", 0, 0.6, zoom=1.15, aspect=1.1, word="windows in faces")


def print_flat_parts(app, step):            # the same cow, printed: its panels print flat and fold up
    kind(app, step, "printer", "3D printer")
    app.p.select_option("#machine", "bambu_x1")   # a named printer sets its bed (256 mm)
    app.idle()
    step(("#kind .f:has(#machine)", "machine", "below"))
    step((".f:has(#material)", "material"))
    app.tab("technique")
    app.set("joint", "click")                                           # a printed joint: no glue
    step((row("technique", "joint"), "joint"))
    step((row("technique", "hinge"), "hinge skin thickness"))
    checks(app, step)
    app.tab("export")
    step(("#dl a.main", "print set"))
    app.p.locator("#sheets").evaluate("e => e.scrollIntoView({block: 'start'})")   # under a long list of warnings
    app.p.wait_for_timeout(400)
    step((app.box("#sheets svg"), "one plate for each 3MF"))
    # no picture of the joints here: on a whole cow they look the same (Marcel, 2026-11-25). The pages show each joint
    # close on a small shape: docs/media/joint_*.png (capture.mjs) and news.py's 0.4.0-joints.jpg


def technique_tab(app, step):               # where a technique's guide starts
    step(("nav button[data-t=technique]", "Technique tab", "below"))
    app.tab("technique")


def radial_slices(app, step):               # the head the link opens: half-slices round its axis, held by rings
    technique_tab(app, step)
    step((row("technique", "axis"), "axis"))
    step((row("technique", "count"), "planes per axis"))
    step((row("technique", "ring_count"), "number of rings"))
    checks(app, step)
    build_order(app, step)
    cam = dict(az=-50, el=18)
    compare(app, "radial-slices", "count", "count", 6, 10, 14, word="planes per axis", **cam)
    compare(app, "radial-slices", "rings", "ring_count", 2, 4, 6, word="number of rings", **cam)
    compare(app, "radial-slices", "thickness", "thickness", 3, 6, **cam)
    # inside the head: drawn across the axis at z = 0, half way between two rings, the half-slices fan out from the hole
    box = (-70, -97, 70, 100)
    sections(app, "radial-slices", "centre", [
        ("center hole: 0 (the least)", {"core_d": 0}, [(0, 0, "center hole", 15, 99)]),
        ("center hole: 60", {"core_d": 60}, [(0, 0, "center hole", 15, 99)]),
    ], "z", 0, box, show=("parts", "errors"))
    # the pole hole is in the rings: drawn cut through the axis (x = 0), each ring a bar; in the 3D view's section the
    # axis rod covers it
    sections(app, "radial-slices", "pole", [
        ("pole hole diameter: 0", {"hole_d": 0}, [(-30, 16.6, "ring", -55, 100)]),
        ("pole hole diameter: 12", {"hole_d": 12}, [(0, 16.6, "pole hole", 5, 100)]),
    ], "x", 0, (-58, -70, 58, 102), show=("parts", "errors"))
    mid = [[0, 49], [0.5, 10.5], [1, 49]]           # the graph's "dense in the middle", 5 to 60 degrees
    sections(app, "radial-slices", "curve", [
        ("evenly spread", {}, []),
        ("vary the spacing: dense in the middle", {"spacing_curve": mid, "spacing_vary": True}, []),
    ], "z", 0, box, show=("parts", "errors"))
    graph(app, "radial-slices", "curve_graph", {"spacing_curve": mid, "spacing_vary": True})


def curve_ribs(app, step):                  # the horse the link opens: ribs along its back, a branch down each leg
    technique_tab(app, step)
    step((row("technique", "plane"), "curve plane"))
    step((row("technique", "count"), "count"))
    step((row("technique", "spines"), "spines"))
    checks(app, step)
    build_order(app, step)
    cam = dict(az=-55, el=18, zoom=1.1, aspect=1.1)
    compare(app, "curve-ribs", "count", "count", 10, 20, 30, word="ribs", **cam)
    # at 0 the ribs float and auto-fix puts a spine back, so 0 and 1 are the same horse: the third view turns it off
    variants(app, "curve-ribs", "spines", ("spines: 0, auto-fix adds one", {"spines": 0}), ("spines: 0, auto-fix off", {"autofix": "off", "spines": 0}),
             ("spines: 2", {"autofix": "add", "spines": 2}), **{**cam, "el": 35})
    compare(app, "curve-ribs", "thickness", "thickness", 3, 6, **cam)
    # the branches: the body curve alone (its ribs run down into the legs), then the example's five
    preset = app.p.evaluate("() => window.__t.state().branches")
    variants(app, "curve-ribs", "branches", ("body curve only", {"branches": [], "count": 20}),
             ("4 legs and the head: 5 branches", {"branches": preset, "count": 20}), az=180, el=8, zoom=1.35, aspect=1.4)


def plaque(app, step):                      # the bonsai the link opens, from in front of its plate
    technique_tab(app, step)
    step((row("technique", "back"), "back of the model"))
    step((row("technique", "plate"), "plate shape"))
    step((row("technique", "layout"), "layout"))
    step((row("technique", "space"), "gap between layers"))
    checks(app, step)
    cam = dict(az=50, el=10)
    compare(app, "plaque", "plate", "plate", "rounded", "circle", "silhouette", word="plate shape", **cam)
    compare(app, "plaque", "layout", "layout", "parallel", "radial", "crossed", **cam)
    compare(app, "plaque", "gap", "space", 3, 10, word="gap", **cam)
    # hidden rails: crossed, the two Y slices go into the plate first and are kept low, the 24 X slices drop onto them
    crossed = {"layout": "crossed", "nx": 24, "ny": 2, "first": "y"}
    variants(app, "plaque", "rail", ("layout: parallel", {"layout": "parallel"}), ("crossed, first family height 100 %", {**crossed, "first_height": 100}),
             ("first family height 35 %", {**crossed, "first_height": 35}), show=("parts", "errors"), **cam)
    was = {k: app.p.input_value(f"#p_{k}") for k in (*crossed, "first_height")}
    for k, v in {**crossed, "first_height": 35}.items():
        put(app, k, v)
    app.view(140, 15)                       # from the side: the rails stand out of the plate behind the slices
    steps_at(app, 9)                        # the plate, the rails' three pieces, the first slices at the left end
    x0, y0, x1, y1 = view_middle(app, 0.8)  # under the step's banner over the view
    save("plaque-rail_build", caption(app.grab((x0, y0 + 30, x1, y1)), "build order, step 9 of " + app.p.eval_on_selector("#steps", "s => s.max")), OUT)
    steps_at(app, None)
    app.p.select_option("#viewmode", "both")
    pieces(app, "plaque", "rail_parts", [("Y-1", "rail: slots to the front"), ("X-18", "slice on it: slot to the plate")])
    for k in ("first_height", "first", "ny", "nx", "layout"):
        put(app, k, was[k])


def band_lattice(app, step):                # a sphere: the link opens it in Band Lattice, 4 bands each way
    technique_tab(app, step)
    step((row("technique", "x"), "x bands"), (row("technique", "z"), "z bands", "below"))
    step((row("technique", "nx"), "x count"), (row("technique", "nz"), "z count", "below"))
    step((row("technique", "ring_wall"), "wall"))
    checks(app, step)
    build_order(app, step)
    cam = dict(az=-50, el=22)
    compare(app, "band-lattice", "count", "nz", 2, 4, 6, word="z count", **cam)
    compare(app, "band-lattice", "families", "z", True, False, word="z bands", **cam)
    compare(app, "band-lattice", "wall", "ring_wall", 8, 16, word="wall", **cam)


GUIDES = {                                  # each guide's link opens the app on its technique AND its model
    "radial-slices": ("radial/head_igea", radial_slices),
    "curve-ribs": ("curve/horse", curve_ribs),
    "plaque": ("plaque/bonsai", plaque),
    "band-lattice": ("bands/sphere", band_lattice),
    "3d-model-to-laser-cut": ("interlocked/bracket", start),
    "laser-cnc-or-3d-printer": ("interlocked/bracket", machines),
    "stacked-slices": ("stacked/horse_statue", stacked_slices),
    "interlocking-slices": ("interlocked/torus", interlocking_slices),
    "papercraft": ("folded/cow", papercraft),
    "3d-print-flat-parts": ("folded/cow", print_flat_parts),
}


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def news_picture(browser):
    """web/static/news/0.4.2-guides.jpg, the CHANGELOG's picture: one setting of the stacked guide as the site shows
    it, its name, what it changes and the horse at three values. docs/ is the site without the app, so it is served as
    it is, with no build."""
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(ROOT / "docs")))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    page = browser.new_page(viewport={"width": 900, "height": 900})
    page.goto(f"http://127.0.0.1:{srv.server_address[1]}/stacked-slices/")
    page.evaluate("() => document.querySelectorAll('img[loading=lazy]').forEach(i => i.loading = 'eager')")
    page.wait_for_function("() => [...document.images].every(i => i.complete)")
    b = page.locator(".setting").first.bounding_box()                    # axis
    clip = {"x": b["x"] - 8, "y": b["y"] - 6, "width": b["width"] + 16, "height": b["height"] + 16}
    save("0.4.2-guides", Image.open(io.BytesIO(page.screenshot(clip=clip, full_page=True))).convert("RGB"))
    page.close()
    srv.shutdown()


def main(only):
    from playwright.sync_api import sync_playwright
    todo = {g: f for g, f in GUIDES.items() if not only or g in only}
    if only and len(todo) < len(only):
        raise SystemExit(f"no such guide: {sorted(set(only) - set(todo))}; there are {sorted(GUIDES)}")
    with serve_app() as url, sync_playwright() as p:
        browser = p.chromium.launch(args=["--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--hide-scrollbars"])
        for slug, (link, f) in todo.items():
            page = browser.new_page(viewport=WINDOW)    # a new tab: no session, so the app opens as a reader's does
            page.goto(f"{url}/#{link}")
            app = App(page)                             # idle() alone passes before the first slice has started
            page.wait_for_function("() => /^(ready|error)/.test(document.getElementById('status')?.textContent)", timeout=300_000)
            app.idle()
            f(app, stepper(app, slug))
            page.close()
        if not only:                                    # the CHANGELOG's picture reads a page: after all of them are made
            news_picture(browser)
        browser.close()


if __name__ == "__main__":
    main(sys.argv[1:])
