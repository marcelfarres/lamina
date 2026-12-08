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

from PIL import Image, ImageDraw

from news import ROOT, W, App, above, caption, fold_to, pick_material, save, side_by_side, tag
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


def compare(app, slug, name, param, *values, az=-55, el=18, zoom=1.0, aspect=0.8, show=("parts", "sheet(s)", "errors"), word=None):
    """<slug>-<name>.jpg: the middle of the 3D view once for each value of one setting, side by side, the value in the
    top corner and the counts of that plan in the bottom one. The value it had is set again at the end: the pictures
    after it go on from the plan the guide's link opens. aspect: how wide each view is for 1 high (a wide model)."""
    put = app.tick if isinstance(values[0], bool) else app.set
    was = app.p.eval_on_selector(f"#p_{param}", "s => s.type === 'checkbox' ? s.checked : s.value")
    app.view(az, el, zoom)
    shots = []
    for v in values:
        put(param, v)
        img = caption(app.grab(view_middle(app, aspect)), f"{word or param}: {'on' if v is True else 'off' if v is False else v}")
        tag(ImageDraw.Draw(img), 10, img.height - 44, counts(app, *show))
        shots.append(img)
        for m in app.p.locator("#msgs .msg.err").all_inner_texts()[:2]:    # what the guide's words must say about it
            print(f"  {param}={v}: {' '.join(m.split())[:200]}")
    put(param, was)
    app.p.select_option("#viewmode", "both")
    app.p.wait_for_timeout(500)
    save(f"{slug}-{name}", side_by_side(*shots), OUT)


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


def sheet_shot(app, part=None, px_mm=4, window=(0, 0, 1, 1)):
    """The first cut sheet as an image: all of it at px_mm pixels for each mm (so two sheets of different sizes keep
    their scale), or one part of it, `part` by its label, its long side 2400 px, lying flat, and `window` of it (shares
    of its width and height). Drawn from a copy of the preview's SVG over the page, at a size the window could not give it."""
    app.p.set_viewport_size({"width": 2600, "height": 2600})
    app.p.locator("#sheets svg").first.evaluate("""(e, [part, px]) => {
        const c = e.cloneNode(true); c.id = 'close'; e.parentNode.append(c);
        c.style.cssText = 'position:fixed;left:0;top:0;max-width:none;z-index:99999;background:#1e1f24';
        if (part) { c.style.width = '2400px';        // where the part is on the sheet, in the sheet's own units
                    const r = c.querySelector(`g.piece[data-label="${part}"]`).getBoundingClientRect(), m = c.getScreenCTM().inverse(),
                          a = new DOMPoint(r.left, r.top).matrixTransform(m), z = new DOMPoint(r.right, r.bottom).matrixTransform(m);
                    c.setAttribute('viewBox', `${a.x - 4} ${a.y - 4} ${z.x - a.x + 8} ${z.y - a.y + 8}`);
                    const vw = z.x - a.x + 8, vh = z.y - a.y + 8, k = 2400 / Math.max(vw, vh);
                    c.style.width = vw * k + 'px'; c.style.height = vh * k + 'px' }
        else { c.style.width = c.viewBox.baseVal.width * px + 'px'; c.style.height = c.viewBox.baseVal.height * px + 'px' } }""", [part, px_mm])
    app.p.wait_for_timeout(600)
    img = Image.open(io.BytesIO(app.p.locator("#close").screenshot())).convert("RGB")
    app.p.evaluate("() => document.querySelector('#close').remove()")
    app.p.set_viewport_size(WINDOW)
    app.p.wait_for_timeout(600)
    if img.height > img.width:
        img = img.rotate(90, expand=True)
    a, b, c, e = window
    return img.crop((int(a * img.width), int(b * img.height), int(c * img.width), int(e * img.height)))


def part_size(app, part):                   # a part's width and height on the sheet, in mm
    w, h = app.p.evaluate("l => { const b = document.querySelector(`#sheets g.piece[data-label=\"${l}\"]`).getBBox(); return [b.width, b.height] }", part)
    return f"{part}: {max(w, h):.1f} × {min(w, h):.1f} mm"


def sheet_compare(app, slug, name, param, *values, part=None, show=("parts", "sheet(s)"), word=None, size=False, extra=None, window=(0, 0, 1, 1)):
    """<slug>-<name>.jpg: the first cut sheet (or one part of it) once for each value of one setting, side by side, the
    value in the top corner and the counts, or the part's size, in the bottom one. extra: other settings to set first,
    {name: value}, and set back at the end, like the setting itself. For a setting whose effect is on the sheet."""
    read = lambda n: app.p.eval_on_selector(f"#p_{n}", "s => s.type === 'checkbox' ? s.checked : s.value")
    put = lambda n, v: (app.tick if isinstance(v, bool) else app.set)(n, v)
    was = {n: read(n) for n in (param, *(extra or {}))}
    for n, v in (extra or {}).items():
        put(n, v)
    shots = []
    for v in values:
        put(param, v)
        note = part_size(app, part) if size else counts(app, *show)
        raw = sheet_shot(app, part, window=window)
        shots.append((raw, f"{word or param}: {'on' if v is True else 'off' if v is False else v}", note))
    for n, v in was.items():
        put(n, v)
    total = sum(r.width for r, *_ in shots)
    room = W - 8 * (len(shots) - 1)
    out = []
    for raw, cap, note in shots:
        img = raw.resize((round(raw.width * room / total), round(raw.height * room / total)), Image.LANCZOS)
        caption(img, cap)
        if note:
            tag(ImageDraw.Draw(img), 10, img.height - 44, note)
        out.append(img)
    save(f"{slug}-{name}", side_by_side(*out), OUT)


def compare_material(app, slug, *names):    # the 3D view in each material: its look and the stock thickness it picks
    was, thick = app.p.input_value("#material"), app.p.input_value("#p_thickness")
    app.view(-50, 30, 1.5)
    shots = []
    for m in names:
        pick_material(app, m)
        img = caption(app.grab(view_middle(app, 0.8)), f"material: {m}, {app.p.input_value('#p_thickness')} mm")
        tag(ImageDraw.Draw(img), 10, img.height - 44, counts(app, "parts", "sheet(s)"))
        shots.append(img)
    pick_material(app, was)
    app.set("thickness", thick)
    app.p.select_option("#viewmode", "both")
    app.p.wait_for_timeout(500)
    save(f"{slug}-material", side_by_side(*shots), OUT)


def laser_and_printer(app, slug):
    """<slug>-standoff.jpg: a stacked shade with connect = standoff. Left, the 3D view: the cut layers with the printed
    posts between them. Right, what the Export tab says it makes (the two machines, the plate of posts) over the first
    cut sheet."""
    app.example("shade", "stacked")
    app.set("space", 10)
    app.view(35, 12, 0.9)
    left = caption(app.grab(view_middle(app, 0.8)), "connect with: standoff (3D printed)")
    app.p.select_option("#viewmode", "both")
    app.tab("export")
    app.p.wait_for_timeout(600)
    notes = [Image.open(io.BytesIO(app.p.locator(sel).first.screenshot())).convert("RGB") for sel in ("#machines", "#dl_print")]
    col = 440
    right = [i.resize((col, round(i.height * col / i.width)), Image.LANCZOS) for i in (*notes, sheet_shot(app))]
    tag(ImageDraw.Draw(right[-1]), 10, right[-1].height - 44, "the layers' cut sheet")
    stack = Image.new("RGB", (col, sum(i.height for i in right) + 8 * (len(right) - 1)), "#141517")
    y = 0
    for i in right:
        stack.paste(i, (0, y))
        y += i.height + 8
    room = W - 8 - col
    left = left.resize((room, round(left.height * room / left.width)), Image.LANCZOS)
    save(f"{slug}-standoff", side_by_side(left, stack), OUT)


def assembly_guide(app, slug, step):
    """The Export tab's printable assembly guide: its row ringed (a step), then <slug>-assembly.jpg, the top of its first
    A4 page as the new tab shows it: the heading and the first cards, a picture for each build step."""
    app.tab("export")
    step(("#guide_go", "assembly guide", "below"))   # above, it hides the assembly key row
    with app.p.expect_popup() as tab:
        app.p.click("#guide_go")
    g = tab.value
    g.set_viewport_size({"width": 860, "height": 1300})
    g.wait_for_selector(".page .card img", timeout=180_000)
    g.wait_for_timeout(500)
    x0, y0, x1, y1 = (lambda b: (b["x"], b["y"], b["x"] + b["width"], b["y"] + b["height"]))(g.locator(".page").first.bounding_box())
    shot = g.screenshot(clip={"x": x0, "y": y0, "width": x1 - x0, "height": (y1 - y0) * 0.6})   # the heading and two rows of cards
    save(f"{slug}-assembly", Image.open(io.BytesIO(shot)).convert("RGB"), OUT)
    g.close()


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
    assembly_guide(app, "3d-model-to-laser-cut", step)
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
    sheet_settings(app, "laser-cnc-or-3d-printer")
    laser_and_printer(app, "laser-cnc-or-3d-printer")


def sheet_settings(app, slug):              # what each setting of Sheet & fit changes: the 3D view, or the sheet where it shows there
    compare_material(app, slug, "cardboard", "plywood", "acrylic")
    app.tab("sheet")
    sheet_compare(app, slug, "sheetsize", "sheet_0", 600, 420, word="sheet width", extra={"sheet_1": 400})
    sheet_compare(app, slug, "margin", "sheet_margin", 5, 40, word="edge margin")
    sheet_compare(app, slug, "gap", "gap", 3, 20, word="gap")
    sheet_compare(app, slug, "grain", "grain", True, False, word="keep the grain")
    sheet_compare(app, slug, "onesheet", "one_sheet", True, False, word="one long sheet", extra={"sheet_1": 250})
    sheet_compare(app, slug, "kerf", "kerf", 0, 0.6, part="X-2", size=True, window=(0, 0, 0.3, 1), extra={"compensate": True})
    sheet_compare(app, slug, "slotoffset", "slot_offset", 0, 0.5, part="X-2", show=(), window=(0, 0, 0.3, 1), word="slot offset")
    sheet_compare(app, slug, "slotsplit", "notch_ratio", 0.3, 0.5, 0.7, part="X-2", show=(), window=(0, 0, 0.3, 1), word="slot depth split")
    sheet_compare(app, slug, "bridges", "bridges", 0, 2, part="X-4-1", show=(), extra={"bridge_width": 2})
    sheet_compare(app, slug, "labels", "labels", True, False, part="Y-2-2", show=(), word="engrave labels")
    app.p.click("#kind button[data-kind=router]")
    app.idle()
    print("relief options", app.p.eval_on_selector("#p_relief", "s => [...s.options].map(o => o.value)"))
    sheet_compare(app, slug, "relief", "relief", "square", "dogbone", part="X-2", show=(), window=(0, 0, 0.4, 1), word="relief", extra={"tool_d": 6})
    app.p.click("#kind button[data-kind=laser]")
    app.idle()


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
    compare(app, "stacked-slices", "rings", "ring_slices", False, True, show=("parts", "dm² material"), word="ring slices")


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
    seam_tool(app, step)
    face_tool(app, step)
    lamp(app, step)                         # last: it opens another model, the paper_lamp


# ---- the papercraft guide's tools: a real click on the sheet or the model, as a reader does it ---------------------


def grab_view(app, text, show=("parts", "sheet(s)")):   # the middle of the 3D view, a name over it, the counts under it
    img = caption(app.grab(view_middle(app, 1.1)), text)
    tag(ImageDraw.Draw(img), 10, img.height - 44, counts(app, *show))
    return img


# a compact panel on the first sheet (at most 160 mm across) with the most edges, and the fold nearest its middle
MIDDLE_FOLD = """() => { const P = __t.plan(), kind = new Map(P.edges3d.map(e => [e[0], e[1]]));
  const span = es => Math.max(Math.max(...es.flatMap(e => [e[1], e[3]])) - Math.min(...es.flatMap(e => [e[1], e[3]])),
                              Math.max(...es.flatMap(e => [e[2], e[4]])) - Math.min(...es.flatMap(e => [e[2], e[4]])));
  const pcs = P.slices.flatMap(s => s.pieces.map(pc => ({s: s.label, pc}))).filter(x => x.pc.place[0] === 0 && span(x.pc.edges) < 160);
  const big = pcs.sort((a, b) => b.pc.edges.length - a.pc.edges.length)[0], es = big.pc.edges;
  const mid = es.map(e => (e[1] + e[3]) / 2).reduce((a, b) => a + b) / es.length, my = es.map(e => (e[2] + e[4]) / 2).reduce((a, b) => a + b) / es.length;
  const folds = es.filter(e => kind.get(e[0]) === 'fold').sort((a, b) => Math.hypot((a[1] + a[3]) / 2 - mid, (a[2] + a[4]) / 2 - my) - Math.hypot((b[1] + b[3]) / 2 - mid, (b[2] + b[4]) / 2 - my));
  return {k: folds[0][0], panel: big.s} }"""
# each panel with edge k on the first sheet: its label and the box round its edges on the copy of the sheet, on the screen
PANEL_BOXES = """k => { const svg = document.querySelector('#close'), M = svg.getScreenCTM(), H = svg.viewBox.baseVal.height;
  return __t.plan().slices.flatMap(s => s.pieces.filter(pc => pc.place[0] === 0 && pc.edges.some(e => e[0] === k)).map(pc => {
    const q = pc.edges.flatMap(e => [[e[1], e[2]], [e[3], e[4]]]).map(([x, y]) => new DOMPoint(x, H - y).matrixTransform(M));
    return [s.label, Math.min(...q.map(p => p.x)), Math.min(...q.map(p => p.y)), Math.max(...q.map(p => p.x)), Math.max(...q.map(p => p.y))] })) }"""


def net_close(app, k, text, mark=False):
    """Each panel with edge k on the first sheet, cropped alone from a copy of the sheet drawn 2400 px wide (as
    sheet_close() does), side by side at that one scale. The seam tool draws the user's seams as thick lines on the
    copy; mark: draw edge k that way too, where the seam is about to go."""
    app.p.set_viewport_size({"width": 2400, "height": 1700})
    app.p.locator("#sheets svg").first.evaluate(
        "e => {const c = e.cloneNode(true); c.id = 'close'; e.parentNode.append(c); c.style.cssText ="
        " 'position:fixed;left:0;top:0;width:2400px;height:auto;max-width:none;z-index:99999;background:#1e1f24'}")
    if mark:
        app.p.evaluate("k => document.querySelectorAll(`#close line.hit[data-k='${k}']`).forEach(l => l.setAttribute('class', 'mine'))", k)
    app.p.wait_for_timeout(600)
    crops = []
    for label, a, b, c, d in app.p.evaluate(PANEL_BOXES, k):
        img = app.grab((a - 60, b - 60, c + 60, d + 60))     # room for the glue tabs round the edges
        tag(ImageDraw.Draw(img), 10, img.height - 44, label)
        crops.append(img)
    app.p.evaluate("() => document.querySelector('#close').remove()")
    app.p.set_viewport_size(WINDOW)
    app.p.wait_for_timeout(600)
    tag(ImageDraw.Draw(crops[0]), 10, 10, text)
    return crops


def seam_tool(app, step):                   # the cow: put a seam on a fold in the middle of its biggest panel, by a click on the sheet
    app.p.click('#tools [data-tool="seam"]')
    step(('#tools [data-tool="seam"]', "put a seam"), ("#seampanel", "fold, seam, your seam", "below"))
    edge = app.p.evaluate(MIDDLE_FOLD)
    before = net_close(app, edge["k"], f"before: {counts(app, 'parts')}", mark=True)
    app.p.locator(f'#sheets line.hit[data-k="{edge["k"]}"]').first.click(force=True)   # the line is a hair wide: its middle
    app.p.wait_for_timeout(800)
    app.idle()
    step(('#seampanel [data-seams="clear"]', "clear my seams", "below"), ("#undo", "undo"))
    after = net_close(app, edge["k"], f"after: {counts(app, 'parts')}")
    print(f"  seam on edge {edge['k']} of {edge['panel']}: {len(before)} panel(s) before, {len(after)} after")
    save("papercraft-seam_net", side_by_side(*before, *after), OUT)
    app.p.click('#seampanel [data-seams="clear"]')
    app.idle()
    app.p.keyboard.press("Escape")


# the visible face under the pointer that is nearest the middle of the 3D view and passes `test` (n: its normal, c: its
# middle, both in the plan's millimetres, z up; v: the way to the camera, as a unit vector)
FACE_AT = """test => { const F = __t.plan().faces3d, V = F.v, r = __t.canvas().getBoundingClientRect(), f = __t.faces(), ok = new Function('n', 'c', 'v', 'return ' + test),
    v = __t.camera.position.clone().sub(__t.target()).normalize().toArray();
  const sub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]]; let best = null;
  for (let x = r.left + 160; x < r.right - 80; x += 8) for (let y = r.top + 120; y < r.bottom - 60; y += 8) { const u = f.under(x, y); if (u?.face === undefined) continue;
    const [a, b, c] = F.f[u.face].map(i => V[i]), p = sub(b, a), q = sub(c, a), n = [p[1] * q[2] - p[2] * q[1], p[2] * q[0] - p[0] * q[2], p[0] * q[1] - p[1] * q[0]], L = Math.hypot(...n);
    if (!ok(n.map(w => w / L), [0, 1, 2].map(i => (a[i] + b[i] + c[i]) / 3), v)) continue;
    const d = Math.hypot(x - r.left - r.width / 2, y - r.top - r.height / 2); if (!best || d < best.d) best = {x, y, d} }
  return best }"""


def pick_faces(app, test, rings):           # a click on the face, then `grow` `rings` times, as a reader does it
    at = app.p.evaluate(FACE_AT, test)
    if not at:
        raise SystemExit(f"no face on the screen with {test}")
    app.p.mouse.click(at["x"], at["y"])
    for _ in range(rings):
        app.p.click('[data-faces="grow"]')
    app.p.wait_for_timeout(500)


def face_tool(app, step):                   # the cow: take the faces of its back off, then merge faces of its side for one window
    cam = dict(az=-55, el=38, zoom=1.15)
    app.view(**cam)
    before = grab_view(app, "before", ("parts", "dm² material"))
    app.p.click('#tools [data-tool="face"]')
    pick_faces(app, "n[2] > 0.7", 2)                                   # the top of the back
    app.p.mouse.move(WINDOW["width"] - 5, 45)
    gone = grab_view(app, f"selected: {app.p.inner_text('#face_sel')}", ("parts", "dm² material"))
    app.p.select_option("#viewmode", "both")
    app.p.wait_for_timeout(600)
    step(('#tools [data-tool="face"]', "select faces"), ("#facebar", "grow, connected, remove, merge", "below"))
    app.p.click('[data-faces="remove"]')
    app.idle()
    app.view(**cam)
    app.p.mouse.move(WINDOW["width"] - 5, 45)
    after = grab_view(app, "after remove: the back is open", ("parts", "dm² material"))
    save("papercraft-remove", side_by_side(before, gone, after), OUT)
    app.p.select_option("#viewmode", "both")
    app.p.wait_for_timeout(600)
    app.tab("technique")
    step((row("technique", "removed"), "removed faces"), (row("technique", "merged"), "merged faces", "below"))
    app.p.evaluate("() => document.querySelector('[data-faces=back]').click()")
    app.idle()

    app.set("window", 0.6)                                             # merge: windows show that a flat side gets one
    cam = dict(az=-90, el=8, zoom=0.85)                                # the cow's side, square on, close (zoom scales the distance)
    app.view(**cam)
    before = grab_view(app, "before: a window in every face")
    app.p.click('#tools [data-tool="face"]')
    # the upper side of the body, square to the camera (z is 0 at the middle of the model). A group that ran down into
    # a leg came out with no window and no warning
    pick_faces(app, "n[0] * v[0] + n[1] * v[1] + n[2] * v[2] > 0.85 && c[2] > 20", 2)
    app.p.mouse.move(WINDOW["width"] - 5, 45)
    chosen = grab_view(app, f"selected: {app.p.inner_text('#face_sel')}")
    app.p.click('[data-faces="merge"]')
    app.idle()
    said = (" ".join(app.p.eval_on_selector(row("technique", "merged"), "e => e.textContent").split())[:80]
            + f" | {app.p.locator('#msgs .msg.warn').count()} warning(s)")
    print("  merge:", said.encode("ascii", "replace").decode())   # a Windows console has no ↺ or ⚠
    app.p.keyboard.press("Escape")                                     # the bar off: it would hide the cow's legs
    app.view(**cam)
    after = grab_view(app, "after merge: one flat side, one window")
    save("papercraft-merge", side_by_side(before, chosen, after), OUT)
    app.p.select_option("#viewmode", "both")
    app.p.wait_for_timeout(600)
    app.p.click('#tools [data-tool="face"]')
    step(('[data-faces="merge"]', "merge"), ('[data-faces="unmerge"]', "unmerge", "below"))
    app.p.keyboard.press("Escape")
    app.p.evaluate("() => __t.applyFix({merged: [], window: 0})")
    app.idle()


def lamp(app, step):                        # the paper_lamp example: windows closed with paper, a bulb in the hub
    app.tab("model")
    step(("label.f:has(#exopen)", "example"))
    app.p.click("#exopen")
    app.p.wait_for_timeout(1200)
    app.p.click('.card[data-example="paper_lamp"]')
    app.p.wait_for_timeout(1500)
    app.p.wait_for_function("window.__t && window.__t.idle()", timeout=300_000)
    app.tab("technique")
    step((row("technique", "window"), "windows in faces"), (row("technique", "window_fill"), "windows are", "below"))
    step((row("technique", "paper_t"), "paper thickness"), (row("technique", "paper_through"), "lets through (%)", "below"))
    cam = dict(az=35, el=20, zoom=1.1)                                 # the five legs whole in each view
    shots = {}
    for key, setting, value in (("paper", None, None), ("open", "window_fill", "open"), ("none", "window", 0)):
        if setting:
            app.set(setting, value)
        app.view(**cam)
        shots[key] = grab_view(app, {"paper": "windows closed with paper", "open": "windows open", "none": "no windows"}[key])
    save("papercraft-lamp_windows", side_by_side(shots["none"], shots["open"], shots["paper"]), OUT)
    app.set("window", 0.7)                                             # the example's own value
    app.p.check("#lamp")
    lit = {}
    for key in ("open", "paper"):
        if key == "paper":
            app.set("window_fill", "paper")
        app.view(**cam)
        app.p.wait_for_timeout(1500)                                   # the shadows are worked out after the view settles
        lit[key] = grab_view(app, f"light on, windows {'open' if key == 'open' else 'closed with paper'}")
    save("papercraft-lamp_light", side_by_side(lit["open"], lit["paper"]), OUT)
    app.p.select_option("#viewmode", "both")
    app.p.wait_for_timeout(600)
    app.tab("light")
    step(("label:has(#lamp)", "light"), ("nav button[data-t=light]", "Light tab", "below"))
    step(('#tools [data-tool="light"]', "move a light"), ("#g-light [data-p=light_pos]", "where it is", "below"))
    app.p.uncheck("#lamp")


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
    assembly_guide(app, "3d-print-flat-parts", step)
    # no picture of the joints on the cow: on a whole cow they look the same (Marcel, 2026-11-25). joints_close shows
    # each one on a small shape, as do docs/media/joint_*.png (capture.mjs) and news.py's 0.4.0-joints.jpg
    joints_close(app, "3d-print-flat-parts")


def tube(w=40.0):
    """An open square tube, w on every side: one net with three folds and one seam, the seam's joint seen from the open
    top. The smallest shape where a click or snap joint shows whole, as it closes."""
    import numpy as np
    import trimesh
    sq = np.array([(0, 0), (w, 0), (w, w), (0, w)]) - w / 2
    m = trimesh.Trimesh(np.r_[np.c_[sq, np.zeros(4)], np.c_[sq, np.full(4, w)]],
                        [f for i in range(4) for j in [(i + 1) % 4] for f in ((i, j, 4 + j), (i, 4 + j, 4 + i))])
    m.fix_normals()
    return m


# where the labels point, in shares of the picture (x, y), for the tube from JOINT_CAM: looked at and set by hand.
# Run again after a change to the click or snap joint's shape, and look at the picture
JOINT_CAM = dict(az=-60, el=38, dist=100, at=(-6, 6, 10))
JOINT_CROP = (0.2, 0.17, 0.9, 0.8)         # the canvas without the bars over it, the tools left of it and the view cube
JOINT_MARKS = {
    ("click", 80): [((0.14, 0.24, 0.27, 0.69), "bar"), ((0.65, 0.29, 0.83, 0.58), "tooth")],
    ("click", 100): [((0.28, 0.29, 0.47, 0.75), "tooth under the bar")],
    ("snap", 80): [((0.3, 0.28, 0.49, 0.56), "clip"), ((0.7, 0.2, 0.8, 0.68), "wall")],
    ("snap", 100): [((0.3, 0.28, 0.49, 0.8), "clips on the walls")],
}


def part(area, a, b, c, e):                 # a box inside an area, in shares of its width and height
    x0, y0, x1, y1 = area
    return x0 + a * (x1 - x0), y0 + b * (y1 - y0), x0 + c * (x1 - x0), y0 + e * (y1 - y0)


def joints_close(app, slug):
    """<slug>-joints.jpg: a click and a snap joint on one seam of an open tube, as the seam closes (fold 80 %) and shut,
    the parts named. The tube is uploaded as a reader's model is, on the printed settings the guide's link opens."""
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        stl = f"{d}/tube.stl"
        tube().export(stl)
        app.tab("model")
        app.p.set_input_files("#file", stl)
        app.p.wait_for_timeout(1500)
        app.idle()
    rows = []
    for joint in ("click", "snap"):
        app.set("joint", joint)
        app.view(JOINT_CAM["az"], JOINT_CAM["el"])
        app.p.evaluate("([[x, y, z], az, el, d]) => { window.__t.target().set(x, y, z); window.__t.cam(az, el, d) }",
                       [JOINT_CAM[k] for k in ("at", "az", "el", "dist")])
        shots = []
        for share, word in ((80, "closing"), (100, "shut")):
            fold_to(app, share)
            x0, y0, x1, y1 = part(app.box("#view canvas"), *JOINT_CROP)
            shots.append(caption(app.grab((x0, y0, x1, y1), [(part((x0, y0, x1, y1), *m), label) for m, label in JOINT_MARKS[joint, share]]),
                                 f"{joint}: {word}"))
        fold_to(app, 100)
        rows.append(side_by_side(*shots))
    save(f"{slug}-joints", above(*rows), OUT)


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


def curve_ribs(app, step):                  # the horse the link opens: ribs along its back, a branch down each leg
    technique_tab(app, step)
    step((row("technique", "plane"), "curve plane"))
    step((row("technique", "count"), "count"))
    step((row("technique", "spines"), "spines"))
    checks(app, step)
    build_order(app, step)
    cam = dict(az=-55, el=18, zoom=1.1, aspect=1.1)
    compare(app, "curve-ribs", "count", "count", 10, 20, 30, word="ribs", **cam)
    compare(app, "curve-ribs", "spines", "spines", 0, 1, 2, **cam)
    compare(app, "curve-ribs", "thickness", "thickness", 3, 6, **cam)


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


FIRST = ("() => {const p = window.__t.plan(), f = p.notes.find(n => n.startsWith('assembly')).split(': ')[1][0];"
         " return p.slices.filter(s => s.label[0] === f).reduce((n, s) => n + s.pieces.length, 0)}")   # the first family's parts
STEPS = "k => {const s = document.querySelector('#steps'); s.value = k; s.dispatchEvent(new Event('input'))}"


def trimmed(app, aspect):                   # the middle of the 3D view without the steps text along its top
    img = app.grab(view_middle(app, aspect))
    return img.crop((0, 22, img.width, img.height))


def crossing(app):                          # one crossing close, at the top of the sphere: X-2 alone with its slot, then Y-2 in it
    app.view(-30, 38)
    app.p.evaluate("() => {const g = document.querySelector('#ghost'); g.checked = false; g.dispatchEvent(new Event('change'))}")
    app.p.evaluate("() => {const p = window.__t.plan(), m = l => p.slices.find(s => s.label === l).M;"
                   " window.__t.target().set(m('X-2')[0][3], m('Y-2')[1][3], p.mid[2] + 0.43 * p.bbox[2])}")
    app.p.evaluate("() => window.__t.cam(-30, 38, 75)")
    first, total = app.p.evaluate(FIRST), app.p.evaluate("() => +document.querySelector('#steps').max")
    # each band named on itself, not by its colour: a point on it beside the crossing, through the view's camera
    at = app.p.evaluate("() => {const p = window.__t.plan(), m = l => p.slices.find(s => s.label === l).M, c = window.__t.camera;"
                        " const x = m('X-2')[0][3], y = m('Y-2')[1][3], R = p.bbox[2] / 2, r = window.__t.canvas().getBoundingClientRect();"
                        " const f = (a, b) => {const h = p.mid[2] + Math.sqrt(R * R - (a - p.mid[0]) ** 2 - (b - p.mid[1]) ** 2) - p.params.ring_wall / 2,"
                        " v = new c.position.constructor(a, b, h).project(c);"   # on the wall: the sphere's surface less half the wall
                        " return [r.left + (v.x + 1) / 2 * r.width, r.top + (1 - v.y) / 2 * r.height]};"
                        " return {'X-2': f(x, y + 14), 'Y-2': f(x + 14, y)}}")
    x0, y0, *_ = view_middle(app, 1.0)
    shots = []
    for k, word, names in ((first, "X-2 alone: slot from outside", ("X-2",)), (total, "Y-2 slid in", ("X-2", "Y-2"))):
        app.p.evaluate(STEPS, k)
        app.p.wait_for_timeout(900)
        img = caption(trimmed(app, 1.0), word)
        for n in names:                             # grab() crops 12 px round the area, trimmed() 22 more off the top
            tag(ImageDraw.Draw(img), at[n][0] - x0 + 12, at[n][1] - y0 + 12 - 22, n)
        shots.append(img)
    app.p.evaluate("() => {const g = document.querySelector('#ghost'); g.checked = true; g.dispatchEvent(new Event('change'))}")
    app.p.click("#fit")
    save("band-lattice-crossing", side_by_side(*shots), OUT)


def build_steps(app):                       # the steps slider at three places: the first family alone, half, all
    app.view(-50, 22)
    first, total = app.p.evaluate(FIRST), app.p.evaluate("() => +document.querySelector('#steps').max")
    shots = []
    for k, word in ((first, "the X bands stood up"), (first + (total - first) // 2, "half the pieces in"), (total, "every piece in")):
        app.p.evaluate(STEPS, k)
        app.p.wait_for_timeout(900)
        img = caption(trimmed(app, 0.8), f"steps {k} of {total}")
        tag(ImageDraw.Draw(img), 10, img.height - 44, word)
        shots.append(img)
    app.p.evaluate(STEPS, total)
    app.p.select_option("#viewmode", "both")
    save("band-lattice-order", side_by_side(*shots), OUT)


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
    crossing(app)
    build_steps(app)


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
