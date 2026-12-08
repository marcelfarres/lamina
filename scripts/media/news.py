"""Take the pictures of CHANGELOG.md from the running app, into web/static/news/<version>-<slug>.jpg.

    uv run python scripts/media/news.py              every picture
    uv run python scripts/media/news.py 0.4.0-lamp   only these

One function for each picture: n040_lamp makes 0.4.0-lamp.jpg. It opens an example, sets what the
entry is about, crops to that area and rings the new thing with a short label (never colour alone: a thick ring with
a dark edge, and words). The file is 900 px wide at most and under 150 KB, which tools/notes_check.py checks. The
what-is-new dialog shows these files offline: web/static ships in the wheel and in the browser build.
"""
import io
import pathlib
import sys

from PIL import Image, ImageDraw, ImageFont

ROOT = pathlib.Path(__file__).resolve().parents[2]
OUT = ROOT / "web" / "static" / "news"
sys.path.insert(0, str(ROOT / "tests"))     # run as a script, only scripts/media is on the path
from serve import serve_app  # noqa: E402

RING, EDGE = "#E69F00", "#000000"           # Okabe-Ito orange, with a black edge so it reads on any background
W, KB = 900, 150
FONT = ImageFont.truetype("arialbd.ttf", 22) if sys.platform == "win32" else ImageFont.load_default(22)
VIEW = "#view"                              # the 3D view with its bar and its tool column


class App:
    def __init__(self, page):
        self.p = page

    def idle(self):
        self.p.wait_for_function("window.__t && window.__t.idle()", timeout=180_000)
        self.p.wait_for_timeout(400)

    def example(self, name, mode=None):     # every picture starts here: the normal view, then the example
        self.p.select_option("#viewmode", "both")
        self.p.select_option("#look", "group")             # by family: picking a material sets its look, and keeps it
        self.p.evaluate("n => window.__t.openExample(n)", name)   # what the library's example cards call
        self.idle()
        if mode:
            self.mode(mode)

    def mode(self, m):
        self.tab("technique")
        self.p.click(f"#modes button[data-m={m}]")
        self.idle()

    def tab(self, t):
        self.p.click(f"nav button[data-t={t}]")
        self.p.wait_for_timeout(300)

    def level(self, lv):
        self.p.click(f"#level button[data-level={lv}]")
        self.p.wait_for_timeout(300)

    def set(self, name, v):                 # a setting, typed in as a user does
        self.p.evaluate("([n, v]) => {const s = document.querySelector('#p_' + n); s.value = v;"
                        " for (const e of ['input', 'change']) s.dispatchEvent(new Event(e, {bubbles: true}))}",
                        [name, str(v)])
        self.idle()

    def tick(self, name, on):               # a tick box, the same way
        self.p.evaluate("([n, on]) => {const s = document.querySelector('#p_' + n); s.checked = on;"
                        " for (const e of ['input', 'change']) s.dispatchEvent(new Event(e, {bubbles: true}))}",
                        [name, on])
        self.idle()

    def view(self, az, el, zoom=1.0, only3d=True):
        """The 3D view alone (or beside the sheets), from the Technique tab: the Model tab rings the model with the
        handles that turn it."""
        self.tab("technique")
        self.p.select_option("#viewmode", "only3d" if only3d else "both")
        self.p.wait_for_timeout(600)
        self.p.click("#fit")
        self.p.wait_for_timeout(300)
        self.p.evaluate("([az, el, z]) => window.__t.cam(az, el, window.__t.camera.position.length() * z)",
                        [az, el, zoom])
        self.p.wait_for_timeout(600)

    def box(self, sel):
        b = self.p.locator(sel).first.bounding_box()
        if not b:
            raise SystemExit(f"not on the screen: {sel}")
        return b["x"], b["y"], b["x"] + b["width"], b["y"] + b["height"]

    def grab(self, area, marks=()):
        """area: a selector or a box (x0, y0, x1, y1). marks: (selector or box, label) to ring."""
        img = Image.open(io.BytesIO(self.p.screenshot())).convert("RGB")
        box = lambda a: self.box(a) if isinstance(a, str) else a
        x0, y0, x1, y1 = box(area)
        pad = 12
        x0, y0, x1, y1 = max(0, x0 - pad), max(0, y0 - pad), min(img.width, x1 + pad), min(img.height, y1 + pad)
        d = ImageDraw.Draw(img)
        for m, label in marks:
            a, b, c, e = box(m)
            r = (a - 6, b - 6, c + 6, e + 6)
            d.rounded_rectangle(r, 10, outline=EDGE, width=8)
            d.rounded_rectangle(r, 10, outline=RING, width=4)
            if label:                       # over the ring, or under it when there is no room above
                tw = d.textlength(label, font=FONT)
                lx = min(max(r[0], x0 + 4), x1 - tw - 20)
                ly = r[1] - 38 if r[1] - 38 > y0 else r[3] + 6
                tag(d, lx, ly, label)
        return img.crop((int(x0), int(y0), int(x1), int(y1)))

    def shot(self, name, area, marks=()):
        save(name, self.grab(area, marks))


def tag(d, x, y, text):                     # a label: dark words on the ring's colour, with a dark edge
    tw = d.textlength(text, font=FONT)
    d.rounded_rectangle((x, y, x + tw + 16, y + 32), 6, fill=RING, outline=EDGE, width=2)
    d.text((x + 8, y + 3), text, fill=EDGE, font=FONT)


def caption(img, text):                     # a name in the top left corner
    tag(ImageDraw.Draw(img), 10, 10, text)
    return img


def side_by_side(*imgs):
    out = Image.new("RGB", (sum(i.width for i in imgs) + 8 * (len(imgs) - 1), max(i.height for i in imgs)), "#141517")
    x = 0
    for i in imgs:
        out.paste(i, (x, 0))
        x += i.width + 8
    return out


def above(*imgs):                           # pictures one over another, each made the full width first
    imgs = [i.resize((W, round(i.height * W / i.width)), Image.LANCZOS) for i in imgs]
    out = Image.new("RGB", (W, sum(i.height for i in imgs) + 8 * (len(imgs) - 1)), "#141517")
    y = 0
    for i in imgs:
        out.paste(i, (0, y))
        y += i.height + 8
    return out


def save(name, img, out=OUT):              # out: scripts/media/guides.py saves into docs/media/guides
    if img.width > W:
        img = img.resize((W, round(img.height * W / img.width)), Image.LANCZOS)
    out.mkdir(exist_ok=True)
    for q in (85, 78, 70, 62, 55):
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=q, optimize=True)
        if buf.tell() < KB * 1024:
            break
    (out / f"{name}.jpg").write_bytes(buf.getvalue())
    print(f"{name}.jpg  {img.width}x{img.height}  {buf.tell() // 1024} KB")


# ---- 0.4.0 -----------------------------------------------------------------------------------------------------


def n040_lamp(app):                           # the light on, beside the Light tab that holds the lights and the room
    app.example("fold_lamp")
    app.view(30, 12, 1.7)
    app.p.check("#lamp")
    app.tab("light")
    app.p.wait_for_timeout(1500)
    _, _, x1, y1 = app.box(VIEW)
    app.shot("0.4.0-lamp", (0, app.box("nav")[1], x1, y1),
             [("nav button[data-t=light]", "the Light tab"), ("label:has(#lamp)", "light")])
    app.p.uncheck("#lamp")
    app.tab("technique")                     # where view() left it, for the pictures after this one


# the back of the lion: the largest joined area of faces that face backward (normal y over 0.3), behind the middle.
# A seam round it, one click on it and `connected` take off the back alone; the face and the whole front mane stay
LION_BACK = """() => (() => { const F = window.__t.plan().faces3d, V = F.v, sub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
  const ny = F.f.map(([a, b, c]) => { const u = sub(V[b], V[a]), w = sub(V[c], V[a]), n = [u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0]]; return n[1] / Math.hypot(...n) });
  const my = F.f.map(f => (V[f[0]][1] + V[f[1]][1] + V[f[2]][1]) / 3), nb = F.f.map(() => []); F.adj.forEach(([a, b]) => { nb[a].push(b); nb[b].push(a) });
  const ok = F.f.map((_, i) => ny[i] > 0.3 && my[i] > 0), seen = new Set(); let best = [];
  for (let i = 0; i < F.f.length; i++) { if (!ok[i] || seen.has(i)) continue; const part = [i]; seen.add(i);
    for (let k = 0; k < part.length; k++) for (const j of nb[part[k]]) if (ok[j] && !seen.has(j)) { seen.add(j); part.push(j) }
    if (part.length > best.length) best = part }
  const back = new Set(best);
  return {back: [...back], loop: F.adj.filter(([a, b]) => back.has(a) !== back.has(b)).map(([a, b]) => F.f[a].filter(i => F.f[b].includes(i)).map(i => V[i]))} })()"""


V3D = "#v3d"                                # the 3D view alone, its bar and its tool column: not the warnings under it


def lion(app):                               # the lion opens in Folded Panels; its first slice takes about a minute
    app.example("lion_head")
    app.p.wait_for_function("window.__t.plan()?.faces3d && window.__t.idle()", timeout=300_000)
    app.tab("technique")                     # the Model tab draws the rotate rings round the model


def look(app, az):                           # the lion from `az`, filling the view
    app.p.evaluate(f"() => {{ document.getElementById('fit').click(); const d = __t.camera.position.distanceTo(__t.target()); __t.cam({az}, 12, d * 0.88); __t.frame() }}")
    app.p.wait_for_timeout(600)


def n040_seams(app):
    lion(app)
    app.p.evaluate(f"() => __t.applyFix({{seams: ({LION_BACK})().loop}})")
    app.idle()
    app.p.click('#tools [data-tool="seam"]')
    look(app, 20)                            # from the side: the seam loop runs round the back, behind the mane
    app.shot("0.4.0-seams", V3D, [('#tools [data-tool="seam"]', "")])
    app.p.keyboard.press("Escape")
    app.p.evaluate("() => __t.applyFix({seams: []})")
    app.idle()


def n040_mask(app):
    lion(app)
    app.p.evaluate(f"() => __t.applyFix({{seams: ({LION_BACK})().loop}})")
    app.idle()
    app.p.click('#tools [data-tool="face"]')
    look(app, 60)                            # from behind: the back of the head, which goes
    at = app.p.evaluate(f"""() => {{ const back = new Set(({LION_BACK})().back), r = __t.canvas().getBoundingClientRect(), f = __t.faces(); let best = null;
      for (let x = r.left + 80; x < r.right - 80; x += 10) for (let y = r.top + 100; y < r.bottom - 120; y += 10) {{ const u = f.under(x, y);
        if (u?.face === undefined || !back.has(u.face)) continue; const d = Math.hypot(x - r.left - r.width / 2, y - r.top - r.height / 2); if (!best || d < best.d) best = {{x, y, d}} }}
      return best }}""")
    app.p.mouse.click(at["x"], at["y"])
    app.p.click('[data-faces="connected"]')
    app.p.click('[data-faces="remove"]')
    app.idle()
    look(app, -60)                           # the mask from the front, the removed back as dashed outlines behind it
    app.shot("0.4.0-mask", V3D, [('#tools [data-tool="face"]', ""), ("#facebar", "select faces")])
    app.p.evaluate("() => document.querySelector('[data-faces=back]').click()")
    app.p.keyboard.press("Escape")
    app.p.evaluate("() => __t.applyFix({seams: []})")
    app.idle()


def n040_rings(app):
    app.example("head_igea", "stacked")
    app.set("distribution", "count")
    app.set("count", 10)
    app.p.check("#p_ring_slices")              # a tick: App.set types a value, a checkbox needs check()
    app.idle()
    app.set("ring_wall", 8)
    app.shot("0.4.0-rings", (0, 40, 1574, 860), [("section[data-tab=technique] .f[data-p=ring_slices]", "ring slices")])
    app.p.uncheck("#p_ring_slices")
    app.idle()


def n040_bands(app):
    app.example("sphere", "bands")             # the sphere at the defaults (4 x 4): no error, every piece has a way in
    app.view(30, 20, 0.9)
    app.shot("0.4.0-bands", "#v3d", [])


# the horse example's curve and branches in 0.3.3, before its head became a branch of its own
HORSE_033 = {"curve": [[-119, 11], [-89, 18], [-59, 23], [-14, 10], [16, 13], [50, 22], [76, 47], [91, 76], [106, 89], [136, 83]],
             "branches": [[[-2, 46.6, -33], [-5.2, 64.5, -128]], [[40.5, 36.8, -33], [49, 25.8, -125]],
                          [[-2.8, -100.1, -11], [-5, -134.2, -125]], [[52, -83.1, -15], [54.9, -101, -125]]]}


def n040_horse_head(app):
    """The horse's head in 0.3.3 (one slab) beside the example now (its own spine and ribs), parts only, from its
    right front, where the head shows its profile."""
    halves = []
    for label, old in (("0.3.3: one slab", True), ("0.4.0: spine and ribs", False)):
        app.example("horse")
        if old:
            app.p.evaluate("f => window.__t.applyFix(f)", HORSE_033)
            app.idle()
        app.view(60, 15)
        app.p.uncheck("#ghost")
        app.p.evaluate("() => { const t = window.__t; t.target().set(-25, 120, 80); t.cam(60, 15, 300);"
                       " for (const g of [t.guides(), t.axes()]) for (const o of g) o.visible = false;"
                       " for (const m of t.parts()) if (m.userData.group === 'B') m.visible = false; t.frame() }")
        app.p.wait_for_timeout(500)
        x0, y0, x1, y1 = app.box("#v3d")
        w, h = x1 - x0, y1 - y0
        halves.append(caption(app.grab((x0 + 0.24 * w, y0 + 0.2 * h, x1 - 0.18 * w, y1 - 0.12 * h)), label))
        app.p.check("#ghost")
    save("0.4.0-horse-head", side_by_side(*halves))


def n040_examples(app):                     # the easier lamp and the new lantern (the new box is in the joints picture)
    halves = []
    for ex, zoom in (("fold_lamp", 1.2), ("fold_lantern", 1.15)):
        app.example(ex)
        app.view(35, 22, zoom)
        halves.append(caption(app.grab("#v3d"), ex))
    save("0.4.0-examples", side_by_side(*halves))


def n040_settings(app):                     # one ring round the search box and the basic / all switch under it
    app.example("vase", "stacked")
    app.level("all")
    app.p.fill("#find", "")
    f, lv = app.box("#find"), app.box("#level")
    app.shot("0.4.0-settings", (0, 40, 470, 760), [((f[0], f[1], f[2], lv[3]), "find a setting, basic / all")])


def n040_machine(app):                      # the four choices and the machine under them, at the top of Sheet & fit
    app.example("vase", "stacked")
    app.tab("sheet")
    app.shot("0.4.0-machine", (0, 40, 470, app.box("#kind")[3] + 110), [("#kind", "what you make with")])


def n040_spacing(app):
    app.example("vase", "stacked")          # the vase opens with vary the spacing on
    app.level("basic")
    row, graph = (f"section[data-tab=technique] .f[data-p={p}]" for p in ("spacing_vary", "spacing_curve"))
    app.p.locator(graph).evaluate("e => e.scrollIntoView({block: 'center'})")   # the section is below the fold
    app.p.wait_for_timeout(300)
    app.shot("0.4.0-spacing", (0, app.box(row)[1] - 60, 470, app.box(graph)[3]), [(row, "vary the spacing")])


def n040_tools(app):
    app.example("vase", "stacked")
    app.view(30, 15, 1.1)
    app.shot("0.4.0-tools", VIEW, [("#tools", "tools")])


def n040_export(app):
    app.example("shade")                    # two machines: the summary names both, and each has its main button
    app.tab("export")
    app.shot("0.4.0-export", (0, 40, 470, 760), [("#machines", "which machine makes what"), ("#dl a.main", "one main file each")])


def n040_cards(app):
    app.example("vase", "stacked")
    app.tab("technique")
    menu = "details.menu:has(#helpbtn) > summary"
    app.p.click(menu)
    app.p.wait_for_timeout(300)
    s, p = app.box(menu), app.box("details.menu:has(#helpbtn) .pop")   # one ring round the button and the open menu:
    whole = (min(s[0], p[0]), s[1], max(s[2], p[2]), p[3])             # its label goes under it, off the menu's items
    app.shot("0.4.0-cards", (0, 0, 1000, 420), [("#modes", "technique cards"), (whole, "help menu")])
    app.p.click(menu)


def n040_warnings(app):
    app.example("vase", "stacked")          # two dowel points 3 mm apart: no room for both, so 8 are left out, each ringed
    app.p.evaluate("d => window.__t.applyFix({dowels: d})", [[0, 0], [3, 0]])
    app.idle()
    app.view(25, 20, 0.75, only3d=False)
    x0, y0, x1, _ = app.box(VIEW)
    app.shot("0.4.0-warnings", (x0, y0, x1, app.box("#msgs")[3]), [("#msgs", "a warning, counted")])


def n040_fold(app):
    app.example("fold_lamp")
    app.view(30, 20, 1.3)
    app.p.evaluate("() => {const s = document.querySelector('#steps'); s.value = s.max - 10;"
                   " s.dispatchEvent(new Event('input'))}")
    app.p.wait_for_timeout(1200)
    app.shot("0.4.0-fold", VIEW, [("label:has(#steps)", "steps")])


def crossed_side(app, example, sink, settings):   # a side relief, crossed: one Y spine goes in first, X ribs onto it
    app.example(example, "plaque")
    for k, v in (("back", "-y"), ("sink", sink), ("layout", "crossed"), ("ny", 1), ("first", "y"), *settings):
        app.set(k, v)


def plaque_back(app):                         # the plaque settings as the example opens them, for the next picture
    for k, v in (("first", "x"), ("first_height", 100), ("layout", "parallel"), ("back", "-z"), ("sink", 0)):
        app.set(k, v)


def n040_first(app):
    # the low-poly cow: at ny 2 the rail runs through the lowered head; the last rib, at the tail, crosses no rail and
    # stands on its own teeth (bugs/059): 0 errors
    crossed_side(app, "cow", 50, (("nx", 20), ("first_height", 35), ("ny", 2)))
    app.view(65, 30, 0.75)
    app.p.evaluate("() => {const s = document.querySelector('#steps'); s.value = 9;"   # the plate, the rail, 7 ribs
                   " s.dispatchEvent(new Event('input'))}")
    app.p.wait_for_timeout(1200)
    app.shot("0.4.0-first", VIEW, [("label:has(#steps)", "the rail goes in first")])
    app.p.evaluate("() => {const s = document.querySelector('#steps'); s.value = s.max; s.dispatchEvent(new Event('input'))}")
    plaque_back(app)


def pick_material(app, name):                # the Sheet tab's picker, from any tab: its own change handler runs
    app.p.evaluate("n => {const s = document.querySelector('#material'); s.value = n; s.dispatchEvent(new Event('change'))}", name)
    app.idle()


def n040_material(app):
    sheet, stock = app.p.input_value("#p_thickness"), app.p.input_value("#material")
    crossed_side(app, "egg", 60, (("nx", 26),))                       # 26 ribs: 3.9 mm fingers
    pick_material(app, "acrylic")                                     # picking a material picks its stock thickness
    app.set("thickness", 3)                                           # plywood takes 3.9 mm fingers, acrylic wants 4.5
    app.view(65, 20, 0.9, only3d=False)
    x0, y0, x1, _ = app.box(VIEW)
    row = "#msgs :text('acrylic can take')"
    app.shot("0.4.0-material", (x0, y0, x1, app.box(row)[3]), [(row, "")])
    plaque_back(app)
    pick_material(app, stock)
    app.set("thickness", sheet)
    assert (app.p.input_value("#material"), app.p.input_value("#p_thickness")) == (stock, sheet)


def n040_clean_tops(app):
    app.example("egg", "stacked")
    app.set("distribution", "count")
    app.set("count", 6)
    app.tick("orient_mark", True)                     # the arrows show what used to be engraved on top
    app.p.select_option("#viewmode", "only2d")
    app.p.wait_for_timeout(800)
    top = '#sheets path[data-label="Z-6"]'            # the egg's top layer
    shots = []
    for on, name in ((False, "before: on the top layer"), (True, "now: the top layer is clean")):
        app.tick("hide_marks", on)
        x0, y0, x1, y1 = app.box(top)
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        shots.append(caption(app.grab((cx - 220, cy - 190, cx + 220, cy + 150), [(top, "")]), name))
    save("0.4.0-clean-tops", side_by_side(*shots))
    app.tick("hide_marks", True)
    app.tick("orient_mark", False)
    app.p.select_option("#viewmode", "both")


# the top end of every dowel on the screen, where the view's own ray finds no higher layer over it: an open hole
OPEN = """() => {const n = l => +String(l).split('-')[1], rods = window.__t.plan().rods, last = Math.max(...rods.map(r => n(r[7])));
  return rods.filter(r => n(r[7]) < last).map(([a, b, d, , , , , top]) => {       // the top layer's holes always show
    const [x, y] = window.__t.screen([a[0], a[1], b[2]]), hit = window.__t.hitAt(x, y);
    return !hit || hit !== 'gizmo' && n(hit) <= n(top) ? [x, y] : null}).filter(Boolean)}"""       # no layer hit = the rod's own end, seen in its hole


def hide_dowels(app):                       # the vase with its open holes, then none: one half of the stacked-joins picture
    sheet = app.p.input_value("#p_thickness")                    # the sheet as it was, for the pictures after this one
    app.example("vase", "stacked")
    app.tick("spacing_vary", False)                                # layers that touch: a gap shows every hole anyway
    app.set("distribution", "distance")
    app.set("placement", "random")
    app.set("thickness", 6)                                        # steps wider than a hole, so an open hole is seen whole
    shots = []
    for on in (False, True):
        app.tick("hide_dowels", on)
        app.view(30, 58, 0.85)
        holes = app.p.evaluate(OPEN)
        marks = [((x - 9, y - 9, x + 9, y + 9), "open hole" if i == 0 else "") for i, (x, y) in enumerate(sorted(holes, key=lambda q: q[1]))]
        x0, y0, x1, y1 = app.box("#view canvas")
        cx = (x0 + x1) / 2
        img = app.grab((cx - 330, y0 + 40, cx + 330, y1 - 40), marks)
        shots.append(caption(img, f"hide dowels on: {len(holes) or 'no'} open holes on the steps" if on else f"before: {len(holes)} open holes on the steps"))
    app.tick("hide_dowels", False)
    app.set("thickness", sheet)
    app.p.select_option("#viewmode", "both")
    return side_by_side(*shots)


def standoff(app):                          # the shade on printed standoffs (written by the printed-spacers branch)
    app.example("shade", "stacked")
    app.view(40, 10, 0.8)
    app.p.evaluate("() => document.querySelector('section[data-tab=technique] .f[data-p=connect]').scrollIntoView({block: 'center'})")
    app.p.wait_for_timeout(300)
    return app.grab((0, 40, 1574, 860), [("section[data-tab=technique] .f[data-p=connect]", "printed standoffs")])


def n040_stacked_joins(app):                # one entry, two pictures: hidden dowels over printed standoffs
    save("0.4.0-stacked-joins", above(hide_dowels(app), standoff(app)))


def n040_paper_lamps(app):                   # the paper_lamp example twice: its windows open, and closed with paper
    def middle():                            # the middle of the 3D view, where the lamp is
        x0, y0, x1, y1 = app.box("#v3d"); w = (x1 - x0) * 0.66
        return ((x0 + x1) / 2 - w / 2, y0 + 90, (x0 + x1) / 2 + w / 2, y1 - 60)   # under the sliders over the view
    app.example("paper_lamp")                # it opens closed with paper: that half first, then the windows opened
    app.view(35, 20, 0.85)
    closed = caption(app.grab(middle()), "closed with paper")
    app.set("window_fill", "open")
    app.view(35, 20, 0.85)
    save("0.4.0-paper-lamps", side_by_side(caption(app.grab(middle()), "windows open"), closed))


def part(app, sel, x0, y0, x1, y1):         # a box inside an area, in shares of its width and height
    a, b, c, d = app.box(sel)
    return a + x0 * (c - a), b + y0 * (d - b), a + x1 * (c - a), b + y1 * (d - b)


def n040_joints(app):                       # the printed box laid flat with each joint; they stand on the inside face
    halves = []                             # (written by the snap-joint branch as two pictures, one picture since)
    for joint, mark, label in (("click", (0.61, 0.47, 0.71, 0.6), "a click joint"),
                               ("snap", (0.735, 0.42, 0.795, 0.51), "a wall for the clip")):
        app.example("fold_box")
        app.set("joint", joint)
        fold_to(app, 0)
        app.view(20, 55, 0.55)
        halves.append(caption(app.grab(part(app, VIEW, 0.34, 0.1, 0.86, 0.69), [(part(app, VIEW, *mark), label)]), joint))
        fold_to(app, 100)
    save("0.4.0-joints", side_by_side(*halves))


# ---- 0.3.3 -----------------------------------------------------------------------------------------------------


def fold_to(app, share):                    # the fold slider runs 0 (flat) to 1 (folded)
    app.p.evaluate("v => {const s = document.querySelector('#fold'); s.value = v;"
                   " s.dispatchEvent(new Event('input'))}", share / 100)
    app.p.wait_for_timeout(1200)


def middle(app, sel, aspect=0.8):           # the middle of an area, aspect wide for each 1 high
    x0, y0, x1, y1 = app.box(sel)
    w = (y1 - y0) * aspect
    return (x0 + x1 - w) / 2, y0 + 50, (x0 + x1 + w) / 2, y1 - 30


def n033_plaque(app):                       # in front of the plate: from behind, a plaque is a board with teeth
    app.example("bonsai")
    app.view(50, 10, 1.0)
    app.shot("0.3.3-plaque", VIEW, [])


def n033_plaque_looks(app):
    looks = []
    for ex, az, el in (("bonsai", 50, 10), ("droplet", 30, 40), ("figure", 50, 10)):
        app.example(ex)
        app.view(az, el, 0.95)
        looks.append(caption(app.grab(middle(app, "#v3d")), ex))
    save("0.3.3-plaque-looks", side_by_side(*looks))


def n033_fold(app):
    app.example("fold_lamp")
    app.view(30, 20, 1.3)
    fold_to(app, 55)
    app.shot("0.3.3-fold", VIEW, [("label:has(#fold)", "fold")])
    fold_to(app, 100)


def n033_windows(app):
    app.example("fold_lamp")
    app.view(30, 12, 1.2)
    app.shot("0.3.3-windows", VIEW, [])


def n033_step(app):
    app.example("vase", "stacked")
    app.tab("export")
    app.p.click("#more_fold > summary")             # STEP is under More files since the 0.4.0 Export tab
    app.p.locator("#more").scroll_into_view_if_needed()
    app.shot("0.3.3-step", "#more", [("#more >> text=STEP", "assembled STEP")])


# ---- 0.4.0, last: it leaves four saved projects in the page's library ----------------------------------------------


def n040_library(app):
    save_it = "window.__t.lib.saveCurrent(() => Promise.resolve('keep'))"
    for ex, name, bumps in (("horse", "horse, 3 mm ply", ["#pminor"]), ("vase", "vase for Anna", []),
                            ("bunny", "bunny plaque", []), ("fold_lamp", "desk lamp", ["#pminor", "#pmajor"])):
        app.example(ex)
        app.p.fill("#pname", name)
        app.idle()
        app.p.evaluate(save_it)
        for b in bumps:                     # a new revision from the version menu: v1.1, then v2.0
            app.p.click(f"details.menu:has({b}) > summary")
            app.p.click(b)
            app.idle()
            app.p.evaluate(save_it)
    app.p.click("#popen")
    app.p.wait_for_function("() => document.querySelector('#libyours').dataset.listed")
    app.p.evaluate("""async () => {const d = await (await navigator.storage.getDirectory())
                          .getDirectoryHandle('lib', {create: true}); window.showDirectoryPicker = async () => d}""")
    app.p.click("#liblink")                 # the page's own folder stands in for the one a person picks
    app.p.wait_for_function("() => /kept in the folder/.test(document.querySelector('#libwhere').innerText)")
    app.p.evaluate("document.querySelector('#libwhere .note')?.remove()")   # the link's result, shown once
    lamp = '#libyours .card[data-name="desk lamp"]'
    app.p.click(f"{lamp} .more")
    app.p.wait_for_function("() => [...document.querySelectorAll('#library img')].every(i => i.complete)")
    app.p.evaluate("document.querySelector('#library').scrollTop = 0")
    app.p.wait_for_timeout(300)
    x0, y0, _, _ = app.box("#library")
    x1 = app.box("#libyours .card >> nth=3")[2]
    revs = f"{lamp} .revs"
    _, ry0, rx1, ry1 = app.box(revs)
    img = app.grab((x0, y0, x1, ry1), [(revs, "")])
    ox, oy = max(0, x0 - 12), max(0, y0 - 12)                # grab's crop starts 12 px out
    tag(ImageDraw.Draw(img), rx1 - ox + 30, (ry0 + ry1) / 2 - oy - 16, "every revision kept: open, export, delete")
    save("0.4.0-library", img)                # the label beside the ring: above it, it would hide the card's name
    app.p.click("#libclose")


# ---- 0.4.1 -----------------------------------------------------------------------------------------------------

def n041_bridges(app):                      # the setting, beside one part of the real sheet preview zoomed so its gaps show
    app.example("bonsai")
    app.tab("sheet")
    app.set("bridges", 2)
    app.p.locator(".f[data-p=bridges]").scroll_into_view_if_needed()
    x0, y0, x1, y1 = app.box(".f[data-p=bridges]")
    setting = app.grab((x0, y0 - 44, x1, y1), [(".f[data-p=bridges]", "")])   # the section's line above it says what they are for
    # the preview's own SVG, its viewBox narrowed to one small part (the paths are already flipped to screen y), and
    # each gap's middle where the page puts it: between the end of one open stretch and the start of the next
    gaps = app.p.evaluate("""label => {
      const g = document.querySelector(`#sheets g.piece[data-label="${label}"]`), svg = g.ownerSVGElement, b = g.getBBox(), m = 3;
      svg.setAttribute('viewBox', `${b.x - m} ${b.y - m} ${b.width + 2 * m} ${b.height + 2 * m}`);
      svg.style.cssText = 'position:fixed;left:520px;top:70px;width:600px;height:auto;z-index:99;background:#141517';
      const at = (p, l) => { const q = p.getPointAtLength(l), c = p.getScreenCTM(); return [q.x * c.a + q.y * c.c + c.e, q.x * c.b + q.y * c.d + c.f] };
      const ps = [...g.querySelectorAll('g.OUTER path')];
      return ps.map((p, i) => { const a = at(p, p.getTotalLength()), z = at(ps[(i + 1) % ps.length], 0); return [(a[0] + z[0]) / 2, (a[1] + z[1]) / 2] });
    }""", "X-19-3")
    app.p.wait_for_timeout(300)
    marks = [((x - 14, y - 14, x + 14, y + 14), "a bridge" if i == 0 else "") for i, (x, y) in enumerate(gaps)]
    part = app.grab("#sheets svg[style*=fixed]", marks)
    save("0.4.1-bridges", side_by_side(setting, part))


def n041_section(app):                      # the vase cut in half across y, the control that does it ringed in the bar
    app.example("vase", "stacked")
    app.view(30, 18, 1.0)
    app.p.select_option("#section_axis", "y")
    app.p.evaluate("() => { const s = document.querySelector('#section'); s.value = 50; s.dispatchEvent(new Event('input', {bubbles: true})) }")
    app.p.wait_for_timeout(600)
    app.shot("0.4.1-section", VIEW, [("#sectionl", "section")])
    app.p.evaluate("() => { const s = document.querySelector('#section'); s.value = 0; s.dispatchEvent(new Event('input', {bubbles: true})) }")


def n041_kerf_test(app):                    # the new row in Export step 1, over the sheet it cuts (drawn by core.calibrate)
    sys.path.insert(0, str(ROOT))
    from core.calibrate import kerf_items
    from core.export import svg_doc
    app.example("vase", "stacked")
    app.tab("export")
    row = app.grab("#x_fit", [("#kerf_go a", "")])   # no label: above the ring it hides the fit test's row, and the row says "kerf test"
    items, w, h = kerf_items({"params": {"kerf": 0.15, "units": "mm", "font": 4.0}})
    sheet = app.p.context.browser.new_page(viewport={"width": 1400, "height": 800})   # its own context: the app page's context takes no second page
    sheet.set_content(f'<body style="margin:0;background:#fff">{svg_doc(items, w, h, True, True, 4.0, "mm", "", 5.0).split("?>", 1)[-1]}</body>')
    sheet.evaluate("() => { const s = document.querySelector('svg'); s.setAttribute('width', '1380px'); s.removeAttribute('height') }")
    cut = Image.open(io.BytesIO(sheet.locator("svg").screenshot())).convert("RGB")
    sheet.close()
    save("0.4.1-kerf-test", above(row, cut))


def n041_estimates(app):                    # the new tiles and the three fields under them, with speeds and a price typed in
    app.example("vase", "stacked")
    app.tab("export")
    for box, v in (("#est_cut", "20"), ("#est_engrave", "150"), ("#est_price", "12")):
        app.p.fill(box, v)
    app.p.locator("#estimates").evaluate("e => e.scrollIntoView({block: 'center'})")
    app.p.wait_for_timeout(300)
    t, e, side = app.box("#est_tiles"), app.box("#estimates"), app.box("aside")
    i = app.box("#estimates .est-in")
    room = lambda b: (b[0] - 6, b[1], b[2], b[3])   # the text starts at the box's edge, and the ring's edge is drawn inwards
    # the fields ringed without a label: the page's own line under them says they stay in the browser
    app.shot("0.4.1-estimates", (0, t[1] - 90, side[2], e[3] + 10), [(room(t), "cut, time and cost"), (room(i), "")])


def n041_guide(app):                        # Build it on the Export tab with the new row ringed, beside the guide it opens
    app.example("vase", "stacked")
    app.tab("export")
    app.p.locator("#x_build").evaluate("e => e.scrollIntoView({block: 'center'})")
    app.p.wait_for_timeout(300)
    x0, y0, x1, y1 = app.box("#x_build")
    row = app.grab((0, y0 - 20, app.box("aside")[2], y1 + 10), [("#guide_go", "")])   # no label: over or under the ring it would hide a row
    with app.p.expect_popup() as pop:
        app.p.click("#guide_go")
    tab = pop.value
    tab.set_viewport_size({"width": 794, "height": 1123})              # A4 at 96 dpi, as it prints
    tab.wait_for_selector(".card img", timeout=180_000)
    c0, c1 = (tab.locator(".card").nth(i).bounding_box() for i in (0, 1))   # the guide's first row: cards 1 and 2
    cards = Image.open(io.BytesIO(tab.screenshot(clip={"x": c0["x"] - 6, "y": c0["y"] - 6, "width": c1["x"] + c1["width"] - c0["x"] + 12,
                                                          "height": c0["height"] + 12}))).convert("RGB")
    tab.close()
    cards = cards.resize((round(cards.width * row.height / cards.height), row.height), Image.LANCZOS)
    save("0.4.1-guide", side_by_side(row, cards))


def n042_parts_first(app):                  # the statue's new layers in the view while its sheets are still laid out
    app.example("horse_statue")
    app.view(30, 12, 1.0, only3d=False)
    app.p.evaluate("() => { const s = document.querySelector('#p_thickness'); s.value = +s.value + 1;"
                   " for (const e of ['input', 'change']) s.dispatchEvent(new Event(e, {bubbles: true})) }")
    app.p.wait_for_selector("#busy.early", timeout=180_000)    # the parts are drawn: the overlay is a strip now
    app.p.wait_for_timeout(300)
    app.shot("0.4.2-parts-first", VIEW, [("#busy", "the new parts, while the sheets are laid out")])
    app.idle()


# ---- 0.4.3 -----------------------------------------------------------------------------------------------------


def n043_hole_ticks(app):                   # one part of the horse statue's sheet, close up: dowel numbers, then ticks
    app.example("horse_statue")             # the stacked guide's horse; the guide shows this picture too
    app.tab("technique")
    # the first part with three dowel numbers or more, and where its first number sits from its outline's corner: the
    # same spot is zoomed on after the change, so both pictures show the same holes at the same scale
    at = app.p.evaluate("""() => {
      for (const g of document.querySelectorAll('#sheets g.piece')) {
        const ms = [...g.querySelectorAll('[data-text]')].filter(p => /^\\d+[a-z]+$/.test(p.dataset.text));
        if (ms.length < 3) continue;
        const o = g.querySelector('g.OUTER').getBBox(), m = ms[0].getBBox();
        return [g.dataset.label, m.x + m.width / 2 - o.x, m.y + m.height / 2 - o.y];
      }}""")
    zoom = """([label, dx, dy]) => {
      const g = document.querySelector(`#sheets g.piece[data-label="${label}"]`), svg = g.ownerSVGElement, o = g.querySelector('g.OUTER').getBBox();
      svg.setAttribute('viewBox', `${o.x + dx - 22} ${o.y + dy - 15} 44 30`);   // over everything, its frame hiding the page round it
      svg.style.cssText = 'position:fixed;left:520px;top:120px;width:600px;height:auto;z-index:2147483647;background:#141517;outline:14px solid #141517';
    }"""
    shots = []
    for v, words in (("number", "hole marks: number (today)"), ("tick", "hole marks: tick")):
        app.set("hole_marks", v)
        app.p.evaluate(zoom, at)
        app.p.wait_for_timeout(300)
        shots.append(caption(app.grab("#sheets svg[style*=fixed]"), words))
    img = side_by_side(*shots)
    save("0.4.3-hole-ticks", img)
    save("stacked-slices-hole-marks", img, ROOT / "docs" / "media" / "guides")


def picture_name(f):                        # n040_stacked_joins -> 0.4.0-stacked-joins
    v, slug = f.__name__.split("_", 1)
    return f"{v[1]}.{v[2]}.{v[3]}-{slug.replace('_', '-')}"


NAMES = {picture_name(f): f for n, f in list(globals().items()) if n[:1] == "n" and n[1:4].isdigit()}


def main(only):
    from playwright.sync_api import sync_playwright
    todo = {n: f for n, f in NAMES.items() if not only or n in only}
    if only and len(todo) < len(only):
        raise SystemExit(f"no such picture: {sorted(set(only) - set(todo))}; there are {sorted(NAMES)}")
    with serve_app() as url, sync_playwright() as p:
        browser = p.chromium.launch(args=["--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--hide-scrollbars"])
        page = browser.new_page(viewport={"width": 1574, "height": 907})
        page.goto(url)
        app = App(page)
        app.idle()
        for f in todo.values():
            f(app)
        browser.close()


if __name__ == "__main__":
    main(sys.argv[1:])
