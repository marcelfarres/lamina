"""Take the pictures of CHANGELOG.md from the running app, into lamina3d/web/static/news/<version>-<slug>.jpg.

    uv run python scripts/media/news.py              every picture
    uv run python scripts/media/news.py 0.4.0-lamp   only these

One function for each picture: n040_lamp makes 0.4.0-lamp.jpg. It opens an example, sets what the
entry is about, crops to that area and rings the new thing with a short label (never colour alone: a thick ring with
a dark edge, and words). The file is 900 px wide at most and under 150 KB, which tools/notes_check.py checks. The
what-is-new dialog shows these files offline: lamina3d/web/static ships in the wheel and in the browser build.
"""
import io
import pathlib
import shutil
import subprocess
import sys

from PIL import Image, ImageDraw, ImageFont

ROOT = pathlib.Path(__file__).resolve().parents[2]
OUT = ROOT / "lamina3d" / "web" / "static" / "news"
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


def n041_kerf_test(app):                    # the new row in Export step 1, over the sheet it cuts (drawn by lamina3d.core.calibrate)
    sys.path.insert(0, str(ROOT))
    from lamina3d.core.calibrate import kerf_items
    from lamina3d.core.export import svg_doc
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
    save("stacked-slices-hole_marks", img, ROOT / "docs" / "media" / "guides")


def n043_guides(app):                       # the papercraft guide's top: the three steps, and what the page holds
    pg, app.p = app.p, app.p.context.browser.new_page()
    try:
        app.p.set_viewport_size({"width": 1100, "height": 900})
        app.p.goto((ROOT / "docs" / "papercraft" / "index.html").as_uri())
        app.p.wait_for_timeout(500)
        x0, y0 = app.box(".path")[:2]
        app.shot("0.4.3-guides", (x0 - 10, y0 - 34, app.box(".onpage")[2] + 10, app.box(".onpage")[3] + 4),
                 [(".path", "three steps, you are here"), (".onpage", "")])
    finally:
        app.p.close()
        app.p = pg


def named(img, text):                       # a name in the bottom left corner: the top has the ringed box and its label
    tag(ImageDraw.Draw(img), 10, img.height - 44, text)
    return img


def two_looks(app, box, labels, ring, zoom=1.0):   # the 3D view without, then with, one box ticked: the box ringed in the second
    app.view(35, 25, zoom)
    before = named(app.grab(VIEW), labels[0])
    app.p.check(box)
    app.p.wait_for_timeout(800)
    after = named(app.grab(VIEW, [(f"label:has({box})", ring)]), labels[1])
    app.p.uncheck(box)                      # Lamina remembers the choice: leave the page as it was
    return side_by_side(before, after)


def n043_ortho(app):
    app.example("cube")
    save("0.4.3-ortho", two_looks(app, "#ortho", ("perspective", "orthographic: parallel edges"), "orthographic"))


def n043_one_colour(app):
    app.example("horse")
    save("0.4.3-one-colour", two_looks(app, "#onecolour", ("by family, striped", "one colour: no stripes"), "one colour", 0.7))


def n043_modify_note(app):                  # the round setting and the note it leaves under the model, with how far it moved
    app.example("blob")
    app.tab("model")
    app.set("round", 6)
    note = "#msgs .msg.note"
    app.p.evaluate("sel => document.querySelector(sel).style.maxWidth = '640px'", note)   # narrower, so the picture is readable
    x0, _, _, y1 = app.box(".f[data-p=round]")
    _, y0, x1, _ = app.box(note)
    app.shot("0.4.3-modify-note", (x0, y0 - 40, x1, y1 + 6), [(".f[data-p=round]", ""), (note, "how far it moved")])
    app.p.evaluate("sel => document.querySelector(sel).style.maxWidth = ''", note)
    app.set("round", 3)


# the slots of one piece, in its sheet's own units: a slot is a short segment (the bottom) between two long ones (its
# walls). Returns [width, x, y] for each, the widest first
SLOTS = r"""label => {
  const g = document.querySelector(`#sheets g.piece[data-label="${label}"]`), out = [];
  for (const path of g.querySelectorAll('g.OUTER path')) {
    const m = g.ownerSVGElement.getScreenCTM().inverse().multiply(path.getScreenCTM());   // the piece sits in a group moved on the sheet
    const q = path.getAttribute('d').match(/-?[\d.]+,-?[\d.]+/g).map(s => { const [x, y] = s.split(',').map(Number), p = new DOMPoint(x, y).matrixTransform(m); return [p.x, p.y] }), n = q.length, L = (p, r) => Math.hypot(p[0] - r[0], p[1] - r[1]);
    for (let i = 0; i < n; i++) { const [a, b, c, d] = [0, 1, 2, 3].map(k => q[(i + k) % n]);
      if (L(b, c) > 2 && L(b, c) < 9 && L(a, b) > 12 && L(c, d) > 12) out.push([L(b, c), (b[0] + c[0]) / 2, (b[1] + c[1]) / 2]) } }
  return out.sort((x, y) => y[0] - x[0]) }"""


def zoom_on(app, label, x, y, w, h):       # a window w x h (sheet units) round (x, y) on a piece, over the page
    app.p.evaluate("""([label, x, y, w, h]) => {
      const svg = document.querySelector(`#sheets g.piece[data-label="${label}"]`).ownerSVGElement;
      svg.dataset.vb ??= svg.getAttribute('viewBox');
      svg.setAttribute('viewBox', `${x - w / 2} ${y - h / 2} ${w} ${h}`);
      svg.style.cssText = 'position:fixed;left:420px;top:100px;width:700px;height:auto;z-index:2147483647;background:#141517;outline:14px solid #141517'}""",
                   [label, x, y, w, h])
    app.p.wait_for_timeout(300)


def zoom_off(app):                          # the sheets as they were
    app.p.evaluate("""() => { for (const s of document.querySelectorAll('#sheets svg[data-vb]')) { s.setAttribute('viewBox', s.dataset.vb); s.removeAttribute('style') } }""")


def on_screen(app, x, y):                   # a point in the zoomed sheet's units, in the page's pixels, and pixels per unit
    return app.p.evaluate("""([x, y]) => { const c = document.querySelector('#sheets svg[style*=fixed]').getScreenCTM();
      return [x * c.a + y * c.c + c.e, x * c.b + y * c.d + c.f, c.a] }""", [x, y])


def n043_angled_slots(app):                 # the sphere with one slice rolled 20 deg: where it crosses Y-3 its slot is wider
    app.example("sphere", "interlocked")
    app.p.evaluate("() => __t.applyFix({roll: {'X-2': 20}})")
    app.idle()
    app.p.select_option("#viewmode", "only2d")
    app.p.wait_for_timeout(800)
    slots = app.p.evaluate(SLOTS, "Y-3")
    (width, x, y), (w2, x2, y2) = slots[0], min(slots[1:], key=lambda o: abs(o[1] - slots[0][1]) + abs(o[2] - slots[0][2]))
    zoom_on(app, "Y-3", (x + x2) / 2, (y + y2) / 2, 110, 66)
    sx, sy, k = on_screen(app, x, y)
    s2x, s2y, _ = on_screen(app, x2, y2)
    ring = lambda cx, cy, w: (cx - w * k / 1.1, cy - w * k / 1.1, cx + w * k / 1.1, cy + w * k / 1.1)
    app.shot("0.4.3-angled-slots", "#sheets svg[style*=fixed]",
             [(ring(sx, sy, width), f"{width:.1f} mm: as wide as the tilted sheet"), (ring(s2x, s2y, w2), f"{w2:.1f} mm: square")])
    app.p.select_option("#viewmode", "both")


def n043_surface_cut(app):                  # the horse's rib R5-1, where it meets R-18 near the surface: a cut as wide as a slot
    app.example("horse")
    app.p.select_option("#viewmode", "only2d")
    app.p.wait_for_timeout(800)
    width, x, y = app.p.evaluate(SLOTS, "R5-1")[0]
    zoom_on(app, "R5-1", x - 14, y - 6, 84, 50)
    sx, sy, k = on_screen(app, x, y)
    app.shot("0.4.3-surface-cut", "#sheets svg[style*=fixed]",
             [((sx - 1.4 * width * k, sy - 1.4 * width * k, sx + 1.4 * width * k, sy + 1.4 * width * k), "slot-wide cut where R-18 meets it")])
    app.p.select_option("#viewmode", "both")


# an arc of radius about r on a piece's outline: runs of at least `run` points whose neighbours lie on a circle of that
# radius (the circle through each three points a step apart), as [label, x, y, points] in the zoomed svg's units
ARCS = r"""([prefix, r, run, tol]) => {
  const out = [];
  for (const g of document.querySelectorAll('#sheets g.piece')) { if (!g.dataset.label.startsWith(prefix)) continue;
    for (const path of g.querySelectorAll('g.OUTER path')) {
      const m = g.ownerSVGElement.getScreenCTM().inverse().multiply(path.getScreenCTM()), step = 2;
      const q = path.getAttribute('d').match(/-?[\d.]+,-?[\d.]+/g).map(s => { const [x, y] = s.split(',').map(Number), p = new DOMPoint(x, y).matrixTransform(m); return [p.x, p.y] }), n = q.length;
      const rad = i => { const [a, b, c] = [q[(i - step + n) % n], q[i], q[(i + step) % n]], ab = Math.hypot(a[0] - b[0], a[1] - b[1]), bc = Math.hypot(b[0] - c[0], b[1] - c[1]), ca = Math.hypot(c[0] - a[0], c[1] - a[1]),
        area = Math.abs((b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])) / 2; return area < 1e-9 ? 1e9 : ab * bc * ca / (4 * area) };
      let cur = [];
      for (let i = 0; i <= n; i++) { const ok = i < n && Math.abs(rad(i) - r) < tol;
        if (ok) cur.push(q[i]); else { if (cur.length >= run) out.push([g.dataset.label, cur.reduce((s, p) => s + p[0], 0) / cur.length, cur.reduce((s, p) => s + p[1], 0) / cur.length, cur.length]); cur = [] } } } }
  return out }"""


def n043_long_rings(app):                   # head_igea's ring Z-22: the bump with its small hole, cut through the hole
    app.example("head_igea", "stacked")
    app.idle = lambda: (app.p.wait_for_function("window.__t && window.__t.idle()", timeout=900_000), app.p.wait_for_timeout(400))
    app.tick("ring_slices", True)           # about 3 minutes: 66 layers, 480 parts, so a longer wait than idle() gives
    app.set("max_length", 60)
    app.p.select_option("#viewmode", "only2d")
    app.p.wait_for_timeout(1500)
    arcs = app.p.evaluate(ARCS, ["Z-22-", 4.1, 5, 1.5])
    best = {}                               # the longest arc on each piece: a hole cut in two has half of it on each
    for label, x, y, n in arcs:
        if n > best.get(label, (0,))[0]:
            best[label] = (n, x, y)
    halves = [(label, x, y) for label, (n, x, y) in best.items() if n >= 40]
    assert len(halves) >= 2, best
    shots = []
    for label, x, y in halves[:2]:
        zoom_on(app, label, x, y, 40, 28)
        sx, sy, k = on_screen(app, x, y)
        shots.append(caption(app.grab("#sheets svg[style*=fixed]", [((sx - 5.5 * k, sy - 5.5 * k, sx + 5.5 * k, sy + 5.5 * k), "")]), f"{label}: the cut runs through the small hole"))
        zoom_off(app)
    save("0.4.3-long-rings", side_by_side(*shots))
    app.p.select_option("#viewmode", "both")
    del app.idle                            # the page's usual wait again


def n043_berry_hole(app):                   # the berry from above: its centre hole, grown until the closest slices clear
    app.example("berry")
    app.view(0, 88, 0.85)
    r = app.p.evaluate("() => __t.plan().core_d_min / 2")
    cx, cy = app.p.evaluate("() => __t.screen([0, 0, 72])")[:2]
    ex, ey = app.p.evaluate("r => __t.screen([r, 0, 72])", r)[:2]
    k = ((ex - cx) ** 2 + (ey - cy) ** 2) ** 0.5   # pixels for the hole's radius, seen from above
    app.shot("0.4.3-berry-hole", VIEW, [((cx - k, cy - k, cx + k, cy + k), f"centre hole {2 * r:.0f} mm: no slices cross")])


def n043_radial_start(app):                 # the sphere's assembly guide: half-slice 1a first, its card saying where to start
    app.example("sphere", "radial")
    app.tab("export")
    with app.p.expect_popup() as pop:
        app.p.click("#guide_go")
    tab = pop.value
    tab.set_viewport_size({"width": 794, "height": 1123})              # A4 at 96 dpi, as it prints
    tab.wait_for_selector(".card img", timeout=180_000)
    c0, c1 = (tab.locator(".card").nth(i).bounding_box() for i in (0, 1))   # the guide's first row: cards 1 and 2
    x0, y0 = c0["x"] - 6, c0["y"] - 6
    img = Image.open(io.BytesIO(tab.screenshot(clip={"x": x0, "y": y0, "width": c1["x"] + c1["width"] - x0 + 6,
                                                       "height": c0["height"] + 12}))).convert("RGB")
    s = tab.locator(".card .m", has_text="Start here").first.bounding_box()
    tab.close()
    r = (s["x"] - x0 - 6, s["y"] - y0 - 4, s["x"] - x0 + s["width"] + 6, s["y"] - y0 + s["height"] + 4)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle(r, 8, outline=EDGE, width=6)
    d.rounded_rectangle(r, 8, outline=RING, width=3)
    save("0.4.3-radial-start", img)


def n043_split_joints(app):                 # the cube's 180 mm layer split on a 150 x 300 sheet, one joint place for each split_joint choice (from the real build)
    sys.path.insert(0, str(ROOT))
    from shapely.affinity import translate
    from shapely.geometry import LineString, Polygon, box
    from lamina3d.core.plan import build
    S, PULL, WIN, OX, GAP = 7.2, 3.0, (40, 26), 6, 12        # px per mm; mm each piece is moved off the cut; window in mm; page margin and gap in px
    BLUE, ORANGE = "#0072B2", "#E69F00"
    cube = ROOT / "examples" / "cube.stl"
    strips = {"autofix": "off", "distribution": "count", "count": 2, "thickness": 90, "connect": "none", "labels": False, "sheet": [150, 300]}
    pieces = {}
    for joint in ("tabs", "domino", "dowels"):
        sl = build(cube, "stacked", {**strips, "split_joint": joint})["slices"][0]
        out = [(Polygon(pc["kerfed"][0][0], pc["kerfed"][0][1:]), [LineString(ln[1]) for ln in pc["kerfed_lines"] if ln[0] == "joint"])
               for pc in sl["pieces"]]
        pieces[joint] = sorted(out, key=lambda t: t[0].centroid.x)
    left = pieces["dowels"][0]
    c = left[0].bounds[2]                    # the cut's x; the joint place nearest the middle is the one with a mark across it
    cy = min((ln.coords[0][1] for ln in left[1] if abs(ln.coords[0][1] - ln.coords[-1][1]) < 1e-9), key=abs)
    x0, y0, x1, y1 = c - WIN[0] / 2, cy - WIN[1] / 2, c + WIN[0] / 2, cy + WIN[1] / 2
    pw, ph, top = WIN[0] * S, WIN[1] * S, 44
    width, height = round(3 * pw + 2 * GAP + 2 * OX), round(top + ph + 56)
    path = lambda g, X, Y: " ".join("M" + " L".join(f"{X(x):.1f},{Y(y):.1f}" for x, y in r.coords) + " Z" for r in [g.exterior, *g.interiors])
    parts = []
    for n, (joint, title) in enumerate((("tabs", "tabs"), ("domino", "Domino"), ("dowels", "dowels"))):
        ox, oy = OX + n * (pw + GAP), top
        X, Y = (lambda x, ox=ox: ox + (x - x0) * S), (lambda y, oy=oy: oy + (y1 - y) * S)
        parts += [f'<text x="{ox}" y="{oy - 12}" class="t">{title}</text>',
                  f'<clipPath id="c{n}"><rect x="{ox}" y="{oy}" width="{pw}" height="{ph}"/></clipPath>',
                  f'<rect x="{ox}" y="{oy}" width="{pw}" height="{ph}" fill="white" stroke="#999"/><g clip-path="url(#c{n})">']
        for (g, lines), dx, hatch, col, dash in ((pieces[joint][0], -PULL, "ha", BLUE, ""), (pieces[joint][1], PULL, "hb", ORANGE, ' stroke-dasharray="8 4"')):
            g = translate(g, dx).intersection(box(x0 - 5, y0 - 5, x1 + 5, y1 + 5))
            parts.append(f'<path d="{path(g, X, Y)}" fill="url(#{hatch})" stroke="{col}" stroke-width="2.5"{dash}/>')
            parts += [f'<path d="M{" L".join(f"{X(x):.1f},{Y(y):.1f}" for x, y in translate(ln, dx).coords)}" stroke="black" stroke-width="4" stroke-linecap="round" fill="none"/>' for ln in lines]
        parts += ["</g>", f'<text x="{ox + 6}" y="{oy + 20}" class="l w">left piece</text>', f'<text x="{ox + pw - 6}" y="{oy + 20}" class="l w" text-anchor="end">right piece</text>']
    hatch = lambda i, ang, col: (f'<pattern id="{i}" width="9" height="9" patternUnits="userSpaceOnUse" patternTransform="rotate({ang})">'
                                 f'<line x1="0" y1="0" x2="0" y2="9" stroke="{col}" stroke-width="1.5" stroke-opacity="0.6"/></pattern>')
    legend = ["Left piece: solid outline, / hatch.  Right piece: dashed outline, \\ hatch.",
              "Black lines: the marks engraved on both pieces.  The pieces are pulled 3 mm off the cut."]
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}"><defs>{hatch("ha", 45, BLUE)}{hatch("hb", -45, ORANGE)}</defs>'
           '<style>.t{font:bold 24px sans-serif}.l{font:bold 15px sans-serif}.k{font:14px sans-serif}.w{paint-order:stroke;stroke:white;stroke-width:4px}</style>'
           f'<rect width="{width}" height="{height}" fill="white"/>' + "".join(parts)
           + "".join(f'<text x="{OX}" y="{top + ph + 22 + 20 * i}" class="k">{t}</text>' for i, t in enumerate(legend)) + "</svg>")
    page = app.p.context.browser.new_page(viewport={"width": width, "height": height})
    page.set_content(f'<body style="margin:0">{svg}</body>')
    img = Image.open(io.BytesIO(page.screenshot())).convert("RGB")
    page.close()
    save("0.4.3-split-joints", img)


def n043_slot_marks(app):                   # a radial ring and a Band Lattice band on the sheet, close up: three marks beside their slots, each ringed with what it says
    app.example("blob", "radial")
    ring = marks_panel(app, "Z-1", "radial ring")             # 1a, 2a and the last half-slice of side a
    app.example("sphere_lattice", "bands")
    band = app.p.evaluate("""() => __t.plan().slices.flatMap(s => s.pieces).find(p => (p.marks || []).filter(m => /^[XYZ]-\\d+$/.test(m[2])).length >= 6).label""")
    band = marks_panel(app, band, "Band Lattice band")         # the first two and the last band of one family it crosses
    out = Image.new("RGB", (max(ring.width, band.width), ring.height + band.height + 8), "#141517")
    out.paste(ring, (0, 0))
    out.paste(band, (0, ring.height + 8))
    save("0.4.3-slot-marks", out)


def n043_new_examples(app):                 # the posters of the two new example clips, cropped to the model (scripts/media/record.py makes them)
    save("0.4.3-new-examples", side_by_side(*[caption(Image.open(ROOT / "docs" / "media" / f"{clip}_poster.jpg").convert("RGB").crop((240, 100, 760, 660)), name)
                                                for clip, name in (("sphere_lattice", "Band Lattice sphere"), ("vase_rings", "ring-slice vase"))]))


def marks_panel(app, label, name):          # piece `label` close up: its first two slot marks and the last of that run, ringed and named
    marks = app.p.evaluate("""label => __t.plan().slices.flatMap(s => s.pieces).find(p => p.label === label).marks.map(m => m[2])
      .filter(t => /^(\\d+[ab]|[XYZ]-\\d+)$/.test(t))""", label)
    run = [m for m in marks if m[-1] == marks[0][-1]] if marks[0][-1] in "ab" else [m for m in marks if m[0] == marks[0][0]]
    first, second, last = run[0], run[1], run[-1]
    cx, cy, w, h = app.p.evaluate("""label => { const b = document.querySelector(`#sheets g.piece[data-label="${label}"]`).getBBox();
      return [b.x + b.width / 2, b.y + b.height / 2, b.width + 14, b.height + 14] }""", label)
    zoom_on(app, label, cx, cy, w, h)
    app.p.evaluate("() => { document.querySelector('#sheets svg[style*=fixed]').style.width = '880px' }")     # the marks as large as the page lets them be
    app.p.wait_for_timeout(300)
    own = f'#sheets svg[style*=fixed] g.piece[data-label="{label}"]'     # this piece's marks: its neighbours carry the same names
    app.p.evaluate("""([own, marks]) => { for (const p of document.querySelectorAll(own + ' path[data-text]'))
      if (marks.includes(p.dataset.text)) { p.setAttribute('stroke', '#F0E442'); p.setAttribute('stroke-width', '0.9') } }""", [own, [first, second, last]])
    img = Image.open(io.BytesIO(app.p.screenshot())).convert("RGB")
    x0, y0, x1, y1 = app.box("#sheets svg[style*=fixed]")
    d = ImageDraw.Draw(img)
    words = {first: f"{first}: start here", second: f"{second}: this way", last: f"{last}: the last"}
    for text, words_ in words.items():
        a, b, c, e = app.p.evaluate("""([own, t]) => { const r = document.querySelector(`${own} path[data-text="${t}"]`).getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom] }""", [own, text])
        ring = (a - 8, b - 8, c + 8, e + 8)
        d.ellipse(ring, outline=EDGE, width=8)
        d.ellipse(ring, outline=RING, width=4)
        tw = d.textlength(words_, font=FONT)
        lx = min(max(ring[0] + (ring[2] - ring[0]) / 2 - tw / 2, x0 + 4), x1 - tw - 20)
        ly = ring[3] + 6 if text == second or ring[1] - 38 < y0 + 4 else ring[1] - 38      # 2a's label goes under its ring: 1a's is above
        words[text] = (lx, ly, words_)
    for lx, ly, text in words.values():
        tag(d, lx, ly, text)
    print("marks", label, first, second, last)
    zoom_off(app)
    return caption(img.crop((int(x0), int(y0), int(x1), int(y1))), name)


def n043_unmade_merge(app):               # the cow with every face merged: none can be one flat face, and the row says so
    app.example("cow", "folded")
    app.p.wait_for_function("window.__t.plan()?.faces3d && window.__t.idle()", timeout=300_000)
    app.p.click("#fit")
    app.p.wait_for_timeout(500)
    app.p.click('#tools button[data-tool="face"]')
    at = app.p.evaluate("""() => { const r = __t.canvas().getBoundingClientRect(), f = __t.faces();
      for (let x = r.left + r.width / 2 - 60; x < r.right; x += 9) { const u = f.under(x, r.top + r.height / 2); if (u?.face !== undefined) return {x, y: r.top + r.height / 2} } }""")
    app.p.mouse.click(at["x"], at["y"])
    app.p.click('[data-faces="connected"]')
    app.p.click('[data-faces="merge"]')
    app.idle()
    row = "section[data-tab=technique] .face_merged"
    app.p.locator(row).first.scroll_into_view_if_needed()
    app.p.wait_for_timeout(300)
    x0, y0, x1, y1 = app.box(row)
    app.shot("0.4.3-unmade-merge", (0, y0 - 40, 400, y1 + 50), [(row, "")])
    app.p.keyboard.press("Escape")
    app.p.click("#undo")
    app.idle()


def n043_gap_fix(app):                      # a stack with gaps and no connectors: the error, and its one-click fixes ringed
    app.example("egg", "stacked")           # (the bunny's 12 layers crash the headless browser here)
    app.set("distribution", "count")
    app.set("count", 8)
    app.set("thickness", 2)
    app.p.select_option("#p_connect", "none")
    app.p.evaluate("() => document.querySelector('#p_connect').dispatchEvent(new Event('change', {bubbles: true}))")
    app.idle()
    x0, y0, _, y1 = app.box("#msgs .msg.err")      # the first error: the gap, with the two fixes under it
    dowels, pegs = (f"#msgs .fix:has-text('{t}')" for t in ("hold the stack with dowels", "hold the stack with pegs"))
    img = app.grab((x0, y0, x0 + 760, y1 + 6), [(dowels, ""), (pegs, "")])
    ex, ey = app.box(pegs)[2], app.box(pegs)[1]
    tag(ImageDraw.Draw(img), ex - x0 + 8, ey - y0 + 4, "one click each")   # beside the rings, off the error's words
    save("0.4.3-gap-fix", img)
    app.p.select_option("#p_connect", "dowel")
    app.p.evaluate("() => document.querySelector('#p_connect').dispatchEvent(new Event('change', {bubbles: true}))")
    app.idle()


def n043_narrow_dowel(app, tmp=ROOT / "working-files"):   # a fin 8 mm wide: the standoffs on a line through it have no room
    import trimesh                           # a block and a fin beside it, as tests/test_standoff.py makes them
    tmp.mkdir(exist_ok=True)
    stl = tmp / "fin.stl"
    trimesh.util.concatenate([trimesh.creation.box([60, 40, 30]), trimesh.creation.box([8, 40, 30]).apply_translation([44, 0, 0])]).export(stl)
    app.p.set_input_files("#file", str(stl))
    app.idle()
    app.mode("stacked")
    for k, v in (("thickness", 4), ("distribution", "distance"), ("space", 3), ("connect", "standoff"), ("dowel_d", 2), ("placement", "lines")):
        app.set(k, v)
    app.p.evaluate("() => __t.applyFix({lines: [[[-9, -10, -20], [-9, -10, 20]], [[-9, 10, -20], [-9, 10, 20]], [[35, 0, -20], [35, 0, 20]]]})")
    app.idle()
    app.view(30, 30, 0.9, only3d=False)
    pts = [app.p.evaluate("p => __t.screen(p)", p) for p in app.p.evaluate("() => __t.plan().left_out")]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    warn = "#msgs .msg:has-text('left out')"
    x0, y0, x1, _ = app.box(VIEW)
    app.shot("0.4.3-narrow-dowel", (x0, y0 + 40, x1, app.box(warn)[3]),
             [((min(xs) - 22, min(ys) - 22, max(xs) + 22, max(ys) + 22), "no room for these"), (warn, "")])

def socket_of(app, label):                  # where the first socket's head sits on a split piece, in the sheet svg's units
    head = app.p.evaluate("""async label => {   // plan.json: the page's answer leaves out the placed outlines
      const plan = await (await fetch(`jobs/${sessionStorage.client}/${__t.job()}/plan.json`)).json();
      const sl = plan.slices.find(s => s.pieces.some(p => p.label === label)), pc = sl.pieces.find(p => p.label === label);
      const q = pc.placed[0][0], xs = q.map(p => p[0]), edge = Math.min(...xs) + 10.8, far = q.filter(p => p[0] > edge + 8 && p[0] < edge + 20 && p[1] > 20 && p[1] < 170);
      const x = Math.max(...far.map(p => p[0])), y0 = Math.min(...far.filter(p => p[0] > x - 0.6).map(p => p[1])), tip = far.filter(p => p[0] > x - 0.6 && p[1] < y0 + 5);   // the first socket's tip
      return [x - 3.6, tip.reduce((s, p) => s + p[1], 0) / tip.length, edge - 0.3] }""", label)
    return head[0], 300 - head[1], head[2]


def n043_router_tabs(app):                  # a split cube layer on a router: the socket's give-way corners, bit 0 then 3.175
    app.example("cube", "stacked")
    app.tab("sheet")
    app.p.click('#kind [data-kind="router"]')
    app.idle()
    app.set("sheet_0", 150)
    app.set("sheet_1", 300)
    app.p.select_option("#viewmode", "only2d")
    shots = []
    for bit, words in ((0, "bit 0 mm: square corners"), (3.175, "bit 3.175 mm: the socket gives way")):
        app.set("tool_d", bit)
        app.p.wait_for_timeout(800)
        x, y, edge = socket_of(app, "Z-1-1")
        zoom_on(app, "Z-1-1", x - 2, y, 34, 21)
        app.p.evaluate("() => { document.querySelector('#sheets svg[style*=fixed]').style.height = '432px' }")   # the sheet is tall: its box is not the window's
        sx, sy, k = on_screen(app, edge, y)
        ring = (sx - 1.5 * k, sy - 6.5 * k, sx + 3.5 * k, sy + 6.5 * k)
        shots.append(caption(app.grab("#sheets svg[style*=fixed]", [(ring, "room for the bit's round" if bit else "")]), words))
        zoom_off(app)
    save("0.4.3-router-tabs", side_by_side(*shots))
    app.p.select_option("#viewmode", "both")

def travel_picture(plan, items, words, width=440):   # one sheet from the export's own items: parts grey, the beam's moves between cuts dashed
    W_, H_ = plan["sheet"]
    k = width / W_
    img = Image.new("RGB", (width, round(H_ * k)), "#141517")
    d = ImageDraw.Draw(img)
    pt = lambda p: (p[0] * k, (H_ - p[1]) * k)
    cur, travel, moves = (0.0, 0.0), 0.0, []
    for n, it in enumerate(items, 1):
        first = None
        for i, (_, ring) in enumerate(it.rings):
            d.line([pt(p) for p in [*ring, ring[0]]], fill="#56B4E9", width=1)
            for s in ([list(x) for x in it.open[i]] if i in it.open else [ring]):
                first = first or s[0]
                moves.append((cur, s[0]))
                travel += ((s[0][0] - cur[0]) ** 2 + (s[0][1] - cur[1]) ** 2) ** 0.5
                cur = s[-1] if i in it.open else s[0]
        d.text(pt(first), str(n), fill="#F0E442", font=FONT.font_variant(size=16))
    for a, b in moves:                      # dashed: the beam is off
        (x0, y0), (x1, y1), L = pt(a), pt(b), max(1.0, ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5 * k)
        for j in range(0, int(L), 8):
            d.line([(x0 + (x1 - x0) * j / L, y0 + (y1 - y0) * j / L), (x0 + (x1 - x0) * min(j + 4, L) / L, y0 + (y1 - y0) * min(j + 4, L) / L)], fill=RING, width=2)
    caption(img, f"{words}: {travel / 1000:.1f} m with the beam off")
    return img, travel


def n043_cut_path(app):                     # the vase's sheet, its cut order before (the plan's order) and now (the file's)
    sys.path.insert(0, str(ROOT))
    from lamina3d.core import export
    app.example("vase", "stacked")
    plan = app.p.evaluate("() => __t.plan()")
    keep = export.travel_order
    export.travel_order = lambda items, first=None: items      # the order of 0.4.2: the parts as the plan lists them
    try:
        before = export.items_for_sheet(plan, 0)
    finally:
        export.travel_order = keep
    (a, t0), (b, t1) = (travel_picture(plan, its, w) for its, w in ((before, "before"), (export.items_for_sheet(plan, 0), "now")))
    print(f"travel {t0:.0f} mm -> {t1:.0f} mm")
    save("0.4.3-cut-path", side_by_side(a, b))


def dots_picture(ring, box, kept, words, size=(440, 330)):   # an outline's points as dots in a box (x0, y0, x1, y1): a kept point is filled, a dropped one a hollow ring
    k = size[0] / (box[2] - box[0])
    img = Image.new("RGB", size, "#141517")
    d = ImageDraw.Draw(img)
    pt = lambda p: ((p[0] - box[0]) * k, (box[3] - p[1]) * k)
    d.line([pt(p) for p in [*ring, ring[0]]], fill="#56B4E9", width=2)
    shown = 0
    for p in ring:
        x, y = pt(p)
        if not (0 <= x < size[0] and 0 <= y < size[1]):
            continue
        if tuple(p) in kept:
            d.ellipse((x - 4, y - 4, x + 4, y + 4), fill="#F0E442", outline=EDGE)
            shown += 1
        else:
            d.ellipse((x - 5, y - 5, x + 5, y + 5), outline="#D55E00", width=2)
    caption(img, f"{words}: {shown} points here")
    return img


def n043_fewer_points(app):                 # the bowl's outline close up, built with the old tolerance and the new one
    import os
    sys.path.insert(0, str(ROOT))
    os.environ["LAMINA_NO_REUSE"] = "1"      # a slice is not taken from an earlier run with the other tolerance
    from lamina3d.core import geometry
    from lamina3d.core.plan import build
    rings = {}
    for tol in (0.0001, 0.02):               # 0.4.2's tolerance, then 0.4.3's
        geometry.SECTION_TOLERANCE = tol
        plan = build(ROOT / "examples" / "bowl.stl", "stacked", {})
        rings[tol] = ([r for s in plan["slices"] for p in s["pieces"] for reg in p["kerfed"] for r in reg[:1]],
                      sum(len(r) for s in plan["slices"] for p in s["pieces"] for reg in p["kerfed"] for r in reg))
    (old, n_old), (new, n_new) = rings[0.0001], rings[0.02]
    # the ring that lost the most points, and the stretch of it that lost them densest
    i = max(range(len(old)), key=lambda j: len(old[j]) - len(new[j]))
    before, after = old[i], new[i]
    kept = {tuple(p) for p in after}
    lost = [tuple(p) not in kept for p in before]
    n = 24
    start = max(range(len(before)), key=lambda j: sum(lost[(j + m) % len(before)] for m in range(n)))
    stretch = [before[(start + m) % len(before)] for m in range(n)]
    xs, ys = [p[0] for p in stretch], [p[1] for p in stretch]
    w = max(max(xs) - min(xs), (max(ys) - min(ys)) * 4 / 3) + 2
    cx, cy = (max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2
    box = (cx - w / 2, cy - w * 3 / 8, cx + w / 2, cy + w * 3 / 8)
    shots = [dots_picture(before, box, {tuple(p) for p in before}, "0.4.2"), dots_picture(before, box, kept, "now")]
    print(f"points {n_old} -> {n_new}")
    pic = side_by_side(*shots)
    tag(ImageDraw.Draw(pic), 10, pic.height - 44, f"whole bowl: {n_old:,} points, now {n_new:,} (filled: kept; ring: dropped)")
    save("0.4.3-fewer-points", pic)


def n043_full_hd(app):                      # the video link ringed on the Export tab, over one frame of the video it records
    app.example("vase", "stacked")
    app.tab("export")
    app.p.locator("#x_build").evaluate("e => e.scrollIntoView({block: 'center'})")
    app.p.wait_for_timeout(300)
    x0, y0, x1, y1 = app.box("#x_build")
    row = app.grab((0, y0 - 20, app.box("aside")[2], y1 + 10), [("#vid_go", "")])
    with app.p.expect_download(timeout=300_000) as vid:
        app.p.click("#vid_go")
    name = vid.value.suggested_filename
    path = ROOT / "working-files" / f"news-video{pathlib.Path(name).suffix}"     # the test browser cannot play an mp4: ffmpeg reads the frame
    path.write_bytes(pathlib.Path(vid.value.path()).read_bytes())
    png = subprocess.run([shutil.which("ffmpeg"), "-v", "error", "-sseof", "-2", "-i", str(path), "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "-"],
                         capture_output=True, check=True).stdout
    frame = Image.open(io.BytesIO(png)).convert("RGB")
    print(name, frame.size)
    size = frame.size
    frame = frame.crop((360, 200, 1560, 1000)).resize((row.width, round(row.width * 2 / 3)), Image.LANCZOS)
    caption(frame, f"one frame: {size[0]} x {size[1]}")
    out = Image.new("RGB", (row.width, row.height + 8 + frame.height), "#141517")
    out.paste(row, (0, 0))
    out.paste(frame, (0, row.height + 8))
    save("0.4.3-full-hd", out)


def n043_band_fit_test(app):                # the sphere's band lattice: the Export tab's fit test row, over the sheet it cuts (lamina3d.core.solid.fit_plan)
    sys.path.insert(0, str(ROOT))
    from lamina3d.core.export import items_for_sheet, svg_doc
    from lamina3d.core.solid import fit_plan
    app.example("sphere", "bands")
    app.tab("export")
    row = app.grab("#x_fit", [("#dlfit a", "")])
    plan = app.p.evaluate("() => __t.plan()")
    off = plan["params"]["slot_offset"]
    vp = fit_plan(plan, off, plan["params"]["sheet"])
    vp["label_tag"] = ""                     # a coupon is known by its offset, as fit_sheets labels it
    for sl in vp["slices"]:
        for pc in sl["pieces"]:
            pc["label"] = f"{off:.2f}"
    items = [it for it in items_for_sheet(vp, 0) if it.key != "scale-check"]      # the strips alone, the sheet cut down to them
    xs = [p[0] for it in items for _, r in it.rings for p in r]
    ys = [p[1] for it in items for _, r in it.rings for p in r]
    w, h = max(xs) + 6, max(ys) + 6
    sheet = app.p.context.browser.new_page(viewport={"width": 1400, "height": 800})
    sheet.set_content(f'<body style="margin:0;background:#fff">{svg_doc(items, w, h, True, True, 4.0, "mm", "", 5.0).split("?>", 1)[-1]}</body>')
    sheet.evaluate("() => { const s = document.querySelector('svg'); s.setAttribute('width', '1380px'); s.removeAttribute('height') }")
    cut = Image.open(io.BytesIO(sheet.locator("svg").screenshot())).convert("RGB")
    sheet.close()
    print(len(items), "parts on the fit sheet")
    cut = cut.resize((W, round(cut.height * W / cut.width)), Image.LANCZOS)
    out = Image.new("RGB", (W, row.height + 8 + cut.height), "#141517")
    out.paste(row, (0, 0))
    out.paste(cut, (0, row.height + 8))
    save("0.4.3-band-fit-test", out)


def n043_failed_download(app):              # a sheets PDF link whose query the server cannot read: nothing saved, the status line says why
    import re
    app.example("vase", "stacked")
    app.tab("export")
    link = "#dl_other a[href*='fmt=pdf']"
    href = re.sub(r"labels=\d", "labels=x", app.p.get_attribute(link, "href"))
    app.p.evaluate("([sel, h]) => { const a = document.querySelector(sel); a.setAttribute('href', h); a.click() }", [link, href])
    app.p.wait_for_function("() => document.getElementById('status').textContent.startsWith('error')", timeout=60_000)
    app.p.evaluate("""() => { const s = document.getElementById('status'); Object.assign(s.style, {maxWidth: 'none', flex: 'none'});
      for (const e of document.querySelectorAll('header > label, header > a, header .sp')) e.style.display = 'none' }""")   # the header cuts the line short: room for all of it
    app.p.wait_for_timeout(500)
    x0, y0, x1, y1 = app.box("#status")
    app.shot("0.4.3-failed-download", (0, y0 - 14, x1 + 40, y1 + 14), [("#status", "")])


def n050_discord_button(app):                # the right end of the top bar, with a strip of the sheet under it
    app.example("blob")
    x0, y0, x1, y1 = app.box("header")
    app.shot("0.5.0-discord-button", (x1 - 620, y0, x1, y1 + 150), [("header a.discord", "Discord")])


def n050_lamps(app):                         # each as it opens, in its room: a tall strip of the view
    strips = []
    for name in ("drop_lamp", "swirl_lamp", "vase_lamp", "bell_lamp", "wave_lamp"):
        app.example(name)
        app.view(60 if name == "drop_lamp" else 35, 12, 1.2 if name == "drop_lamp" else 1.05)
        app.p.evaluate("() => { const t = window.__t;"
                       " for (const g of [t.guides(), t.axes()]) for (const o of g) o.visible = false; t.frame() }")
        app.p.wait_for_timeout(400)
        x0, y0, x1, y1 = app.box("#v3d")
        c, half = (x0 + x1) / 2, (y1 - y0) * .31
        strip = app.grab((c - half, y0 + 50, c + half, y1 - 30))
        strips.append(caption(strip.resize((346, round(346 * strip.height / strip.width))), name.replace("_", " ")))
    save("0.5.0-lamps", side_by_side(*strips))


def n050_ai_assistant(app):                  # the assistant's own calls, as tests/test_mcp.py makes them
    import concurrent.futures
    from test_mcp import ask
    app.example("egg", "radial")
    app.p.click("#assist")
    app.p.click("#as_go")
    app.p.wait_for_selector("#as_code:not(:empty)")
    token = app.p.text_content("#as_head").split("Bearer ")[1]
    app.p.click("#assistbox [data-assist=close]")
    app.view(35, 22, 0.95, only3d=False)
    with concurrent.futures.ThreadPoolExecutor(1) as pool:    # playwright's loop runs in this thread
        for name, args in (("change_settings", {"set": {"core_d": 70, "hole_d": 62}, "why": "room for your 60 mm bulb"}),
                           ("point_at", {"point": [-22.8, 7.8, 71.5], "note": "the cable comes out here"})):
            got = pool.submit(ask, app.p.url.split("/#")[0].rstrip("/"), token, name, args).result()
            assert not got.error, got.text
    app.p.wait_for_function("() => /cable/.test(assistline.innerText)")
    app.idle()
    line = app.box("#assistline")
    app.shot("0.5.0-ai-assistant", (line[0], 0, line[0] + 1000, line[3] + 6),
             [("#assist", "1 connect"), ("#tools [data-tool=assist]", "2 show it parts and places"), ("#assistline .w", "3 what it did, and why")])
    app.p.click("#assist")
    app.p.click("#as_off")
    app.p.click("#assistbox [data-assist=close]")


def n050_wall_rails(app):                    # the wave wall: its relief from the front, and from behind the rails its slices hang on
    app.example("wave_wall")
    views = []
    for az, el, text in ((-40, 12, "a wall relief: 40 slices"), (125, 20, "from behind: they hang on 2 rails")):
        app.view(az, el, 1.0)
        views.append(caption(app.grab(middle(app, "#v3d")), text))
    save("0.5.0-wall-rails", side_by_side(*views))


def n050_wall_pattern(app):                  # the pattern pop-up on a grown maze: where it starts, the tools, the wall's size, the relief's sliders, the button
    app.p.click('nav button[data-t="model"]')
    app.p.evaluate("() => { __t.pattern.forget(); document.querySelector('#patopen').click(); __t.pattern.reset('mazes', 3); __t.pattern.grow(3000) }")
    app.p.wait_for_timeout(800)
    app.shot("0.5.0-wall-pattern", "#patdlg", [("#pt_start", "1 start from a pattern"), ("#patdlg .pt-tools", "2 shape it by hand"),
                                               ("#pt_width", "3 the wall, in mm"), ("#pt_relief", "4 depth, smooth, transition"), ("#pt_use", "5 it becomes the model")])
    app.p.evaluate("() => document.getElementById('patdlg').close()")


def n051_benchy(app):                       # the boat as it opens: its 80 layers from the front quarter
    app.example("benchy", "stacked")
    app.view(-40, 24, 1.5)
    x0, y0, x1, y1 = middle(app, "#v3d")
    w, h = x1 - x0, y1 - y0
    save("0.5.1-benchy", app.grab((x0 + 0.24 * w, y0 + 0.26 * h, x0 + 0.75 * w, y0 + 0.72 * h)))


def no_arrows(app):                         # the axes and guides out of the picture
    app.p.evaluate("() => { for (const g of [__t.guides(), __t.axes()]) for (const o of g) o.visible = false; __t.frame() }")
    app.p.wait_for_timeout(300)


def n051_splayed(app):                      # the Beetle on a plate from its bonnet: parallel slices, then the same ones leaning out
    app.example("beetle")
    shots = []
    for layout in ("parallel", "splayed"):      # from the front, low: the lean and the ribs under it both show
        app.set("layout", layout)
        app.view(180, 14, 0.8); no_arrows(app)
        shots.append(caption(app.grab(middle(app, "#v3d")), f"layout: {layout}"))
    save("0.5.1-splayed", side_by_side(*shots))


def n051_vehicles(app):                     # the two examples of the splayed layout
    shots = []
    for name, az in (("beetle", -140), ("sherman", -140)):
        app.example(name)
        app.view(az, 18, 1.0); no_arrows(app)
        shots.append(caption(app.grab(middle(app, "#v3d")), name))
    save("0.5.1-vehicles", side_by_side(*shots))


def n051_labels_beside(app):                # the left of the sphere's first sheet: labels on the parts, then each beside its part
    app.example("sphere", "radial")
    app.set("font", 7)                       # letters that read at the picture's size
    app.p.select_option("#viewmode", "only2d")
    shots = []
    for place, name in (("part", "labels go: part"), ("beside", "labels go: beside")):
        app.set("label_place", place)
        app.p.wait_for_timeout(800)
        x0, y0, x1, y1 = app.box("#sheets .sheet svg")
        shots.append(caption(app.grab((x0, y0, x0 + 0.62 * (x1 - x0), y1)), name))
    save("0.5.1-labels-beside", side_by_side(*shots))
    app.set("label_place", "part")
    app.set("font", 4)
    app.p.select_option("#viewmode", "both")


def n051_plaque_holds(app):                 # the boat as a Plaque: its roof and bow reach no plate and hang on spacers
    app.example("benchy", "plaque")
    app.set("space", 6)
    app.view(-40, 24, 1.5)
    x0, y0, x1, y1 = middle(app, "#v3d")
    w, h = x1 - x0, y1 - y0
    save("0.5.1-plaque-holds", app.grab((x0 + 0.2 * w, y0 + 0.2 * h, x0 + 0.8 * w, y0 + 0.8 * h)))


def n051_slice_materials(app):              # the globe of ten materials, and the box of a slice with its material ringed
    app.example("materials")
    app.p.evaluate("() => document.querySelector('#ghost').click()")      # the model's own skin would dim the materials
    views = []
    for az, el, text in ((52, 38, "one globe, ten materials"), (232, 38, "from the other side")):
        app.view(az, el, 1.0)
        no_arrows(app)
        area = middle(app, "#v3d")
        views.append(caption(app.grab(area), text))
        for i, (x, y, name) in enumerate(sorted(app.p.evaluate("""() => { const V = __t.camera.position.constructor, eye = __t.camera.position.clone().sub(__t.target());
            const own = Object.fromEntries(__t.plan().slices.map(s => [s.label, s.stock || __t.state().material]));
            return __t.parts().filter(m => m.userData.group === 'R').flatMap(m => { m.geometry.computeBoundingBox();
              const c = m.geometry.boundingBox.getCenter(new V()).add(m.position), out = c.clone().multiplyScalar(1.7);
              return c.x * eye.x + c.y * eye.y > 0 ? [[...__t.screen(out.toArray()), own[m.userData.slice]]] : [] }) }"""))):
            tag(ImageDraw.Draw(views[-1]), x - area[0] - 30, y - area[1] + i % 2 * 40, name)      # the name on each half-slice that faces us
    app.p.evaluate("() => __t.select('R-3a')")
    app.p.wait_for_timeout(400)
    x0, y0, x1, y1 = app.box("#sel")
    box = app.grab((x0, y0, x1, y1), [("#s_stock", "")])
    save("0.5.1-slice-materials", side_by_side(*views, box))
    app.p.evaluate("() => document.querySelector('#ghost').click()")


def picture_name(f):                        # n040_stacked_joins -> 0.4.0-stacked-joins
    v, slug = f.__name__.split("_", 1)
    return f"{v[1]}.{v[2]}.{v[3]}-{slug.replace('_', '-')}"


NAMES = {picture_name(f): f for n, f in list(globals().items()) if n[:1] == "n" and n[1:4].isdigit()}


def main(only):
    from playwright.sync_api import sync_playwright
    todo = {n: f for n, f in NAMES.items() if not only or n in only}
    if only and len(todo) < len(only):
        raise SystemExit(f"no such picture: {sorted(set(only) - set(todo))}; there are {sorted(NAMES)}")
    with serve_app({"LAMINA_MCP": "1"}, "lamina3d.web.mcp:app") as url, sync_playwright() as p:   # as a local install runs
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
