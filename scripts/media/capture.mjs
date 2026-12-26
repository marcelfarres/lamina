// Drive the running app in headless Edge over CDP and record the stills and clip frames the landing page uses.
//     uv run python scripts/media/record.py [scene ...]     starts the server and the browser, runs this, encodes
//     node scripts/media/capture.mjs [scene ...]            this alone, against a browser already on CDP_PORT
// capture.ps1 starts the server (:8010) and the browser (CDP :9222) first. For a quick look during a review, run
// probe.ps1 once (Edge on CDP :9223 against the dev server on :8000) and then `$env:CDP_PORT=9223; node capture.mjs hero`.
// Every scene's parameters were searched with param_search.py: they slice with no error and no warning.
import fs from "node:fs";
const OUT = "working-files/shots";
fs.mkdirSync(OUT, { recursive: true });
const PORT = process.env.CDP_PORT || 9222;

const list = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json();
const page = list.find(t => t.type === "page" && /127\.0\.0\.1:\d+/.test(t.url));
if (!page) { console.log("no page tab", list.map(t => t.url)); process.exit(1); }
const ws = new WebSocket(page.webSocketDebuggerUrl);
let id = 0; const pending = new Map();
const send = (method, params = {}) => new Promise(res => { pending.set(++id, res); ws.send(JSON.stringify({ id, method, params })); });
ws.onmessage = ev => { const m = JSON.parse(ev.data); const r = pending.get(m.id); if (typeof r === "function") { pending.delete(m.id); r(m.result); } };   // only a reply to one of our own calls resolves
await new Promise(r => ws.onopen = r);
// same layout, twice the pixels: the page shows the stills at up to 1100 CSS px on HiDPI screens
await send("Emulation.setDeviceMetricsOverride", { width: 1574, height: 907, deviceScaleFactor: 2, mobile: false });

const js = async expr => { const r = await send("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true }); if (r.exceptionDetails) throw new Error(r.exceptionDetails.text + " " + (r.exceptionDetails.exception?.description || "") + "\n" + expr); return r.result.value; };
// fn runs in the page: every value goes in as an argument, never as code text
const call = async (fn, ...args) => { const g = await send("Runtime.evaluate", { expression: "globalThis" }); const r = await send("Runtime.callFunctionOn", { objectId: g.result.objectId, functionDeclaration: fn.toString(), arguments: args.map(value => ({ value })), awaitPromise: true, returnByValue: true }); if (r.exceptionDetails) throw new Error(r.exceptionDetails.text + " " + (r.exceptionDetails.exception?.description || "") + "\n" + fn); return r.result.value; };
const sleep = ms => new Promise(r => setTimeout(r, ms));
const until = async (expr, tries = 400) => { for (let i = 0; i < tries; i++) { if (await js(expr)) return true; await sleep(500); } throw new Error("timeout: " + expr); };
const settle = async () => { await until("window.__t.idle()", 960); await sleep(400); };   // the fine-remeshed head takes ~30 s a slice
const png = async (name, clip) => { const s = await send("Page.captureScreenshot", { format: "png", ...(clip ? { clip } : {}) }); fs.writeFileSync(`${OUT}/${name}.png`, Buffer.from(s.data, "base64")); };
const shot = async name => { await png(name); await project(name); console.log("shot", name, await verdict()); };
// the scene as a project file (the page's own, as the top bar's "save" writes it into the library, minus the model: it names the bundled example),
// so a reviewer can open it in the app and see exactly this
fs.mkdirSync("working-files/review", { recursive: true });
const project = async name => fs.writeFileSync(`working-files/review/${name}.lamina.json`, await call(n => window.__t.project().then(p => JSON.stringify({...p, name: 'Lamina demo ' + n})), name));

// one parameter by its name: number / range / select / checkbox; a vector sets p_name_0, p_name_1, ...
// (the form listens for 'input' delegated, the view controls for 'change' — fire both)
const set = async (name, v) => {
    if (Array.isArray(v)) { for (let i = 0; i < v.length; i++) await set(`${name}_${i}`, v[i]); return; }
    await call((name, checked, text) => {const s=document.querySelector('#p_'+name)||document.querySelector('#'+name);if(!s)throw new Error('no field '+name);
        if(s.type==='checkbox')s.checked=checked;else s.value=text;
        for(const e of ['input','change'])s.dispatchEvent(new Event(e,{bubbles:true}))}, name, !!v, String(v));
};
// every scene starts from the same model preparation, so nothing leaks from the scene before (rotate, size, per-slice fixes)
const BASE = { rotate: [0, 0, 0], size: [0, 0, 0], round: 0, thicken: 0, shrinkwrap: 0, smooth: 0, thickness: 3, autofix: "add" };
const params = async p => {
    // every per-slice edit and every slice autofix added: none of it belongs to the next scene or sweep state
    await js("Object.assign(window.__t.state(),{grow:{},offset:{},tilt:{},roll:{},thick:{},skip:[],extra_x:[],extra_y:[],dowels:[],axes:[],branches:[]})");   // axes: the snowman's preset has three; a scene asks for its own
    for (const [k, v] of Object.entries({ ...BASE, ...p })) await set(k, v);
    await settle();
};
// what the fix buttons do (grow an outline, move a slice) and the curve's points and branches, applied as the app applies them
const fix = async set => { await call(f => window.__t.applyFix(f), set); await settle(); };
// whatever warning is left on screen, take the app's own first offer for it (trim the thin spots, grow the outline,
// move the slice), one at a time, as a user would: the project file then carries those fixes too
const heal = async (rounds = 12) => {
    const seen = {};
    for (let r = 0; r < rounds; r++) {
        const b = await js(`(()=>{const b=[...document.querySelectorAll('#lower .msg .fix')].find(x=>/^(trim|grow|move) /.test(x.textContent));return b?{text:b.textContent,set:JSON.parse(b.dataset.fix)}:null})()`);
        if (!b) break;
        // a button sets its value rather than adding to it, so the same offer a second time is applied doubled
        const n = seen[b.text] = (seen[b.text] || 0) + 1;
        if (n > 1) for (const v of Object.values(b.set)) if (v && typeof v === "object") for (const k of Object.keys(v)) v[k] *= n;
        console.log("  fix:", b.text, n > 1 ? `x${n}` : ""); await fix(b.set);
    }
};
// the base preparation goes in before the switch: the new mode slices at once with its remembered parameters, and
// e.g. round 3 + a remembered facet 0 would unfold a remeshed 100k-triangle cube (never finishes)
const mode = async m => { await params({}); await call(m => document.querySelector('#modes button[data-m=' + m + ']').click(), m); await settle(); };
const example = async e => { await call(e => window.__t.openExample(e), e); await settle(); };
const tab = async t => { await call(t => document.querySelector('nav button[data-t=' + t + ']').click(), t); await sleep(300); };
const cam = (az, el, d) => call((az, el, d) => window.__t.cam(az, el, d), az, el, d ?? null);
const fit = async () => { await js("document.querySelector('#fit').click()"); await sleep(300); };
// fit, then pull the camera in so the model fills the frame, optionally pulling the parts apart a little
const view = async (az, el, zoom = 1.0, explode = 1) => {
    await fit();
    await set("explode", explode);
    const d = await js("window.__t.camera.position.length()");
    await cam(az, el, d * zoom); await sleep(400);
};
// errors / warnings of the plan on screen, and the prototype scale that keeps every piece inside a Bambu H2C bed
// (325 x 320 mm; 300 used so there is a margin)
const verdict = () => js(`(()=>{const p=window.__t.plan(),c=p.counts;const big=Math.max(...p.slices.flatMap(s=>s.pieces.map(q=>Math.max(q.bbox[2]-q.bbox[0],q.bbox[3]-q.bbox[1]))));
    return c.parts+' parts E'+c.errors+' W'+c.warnings+' biggest '+big.toFixed(0)+' mm, H2C prototype scale <= '+(300/big).toFixed(2)})()`);
// a technique card clip: a slow orbit, then the parameters that matter, one value after another, still orbiting
// recorded in the "3D only" view, whose full-height viewport is nearly 4:3 (make_media crops it to exactly that)
const techClip = async (name, az, el, zoom, steps) => {
    await set("viewmode", "only3d"); await sleep(600); await fit();
    const d = await js("window.__t.camera.position.length()"); await cam(az, el, d * zoom); await sleep(300);
    fs.rmSync(`${OUT}/${name}`, { recursive: true, force: true });   // a shorter take must not keep the old one's tail
    fs.mkdirSync(`${OUT}/${name}`, { recursive: true }); let i = 0;
    const frame = async () => { await cam(az, el); az += 1.5; const s = await send("Page.captureScreenshot", { format: "png" }); fs.writeFileSync(`${OUT}/${name}/${String(i++).padStart(3, "0")}.png`, Buffer.from(s.data, "base64")); };
    for (let k = 0; k < 30; k++) await frame();
    for (const [label, fn] of steps) {
        await fn(); await settle(); console.log(`  ${name}: ${label}`, await verdict());
        for (let k = 0; k < 16; k++) await frame();
    }
    console.log("clip", name, i, "frames");
    await set("viewmode", "both"); await sleep(400);
};
const clip = async (name, n, step) => {
    fs.rmSync(`${OUT}/${name}`, { recursive: true, force: true });
    fs.mkdirSync(`${OUT}/${name}`, { recursive: true });
    for (let i = 0; i < n; i++) {
        await step(i);
        const s = await send("Page.captureScreenshot", { format: "png" });
        fs.writeFileSync(`${OUT}/${name}/${String(i).padStart(3, "0")}.png`, Buffer.from(s.data, "base64"));
    }
    console.log("clip", name, n, "frames", await verdict());
};

// ---------------------------------------------------------------- scenes
// the head scan comes face-up with the neck along -y: rotate x 90° stands it up facing the camera
// round 3 drops the thin bits (ears, neck) no slot can hold; the grid it picks itself (1.7 mm) keeps the scan's
// detail now that the remesh measures the surface instead of stepping it, and takes a quarter of the time of 1 mm
const HEAD = { rotate: [90, 0, 0], round: 3, smooth: 6 };
// interlocked head: the three edge slices through the ears keep a bridge under 2 mm; grown as the fix buttons do
const INTERLOCKED = { p: { ...HEAD, nx: 12, ny: 9 }, fix: {} };          // the thin bridges left are grown by heal()
const S = {};
S.hero = async () => {        // radial head, face forward: also the model tab and the export tab
    await example("head_igea"); await mode("radial"); await tab("technique");
    await params({ ...HEAD, count: 14, ring_count: 6 }); await heal();     // the example's preset
    await view(-60, 22, 0.95); await shot("hero");
    await tab("model"); await sleep(500); await view(-50, 16, 0.95); await shot("model");
    await tab("export"); await set("pr_size", 280); await sleep(400); await shot("export");   // 280 mm prototype: fits the H2C bed
    await tab("technique");
};
S.stacked = async () => {     // the rearing horse statue in side profiles across its width, square dowels at random points
    await example("horse_statue"); await mode("stacked"); await tab("technique");   // layered up its height, the body over the slanted hind legs is held by nothing
    // the stack 1 mm off centre: where a layer only grazes the surface it leaves a speck no dowel can reach, and
    // this position leaves none (the preset); no gap: across one, the statue's thin parts float now that the remesh
    // no longer fattens them; the steps change the hole's shape, which keeps every piece held
    await params({ axis: "y", size: [0, 0, 260], center: [0, 1, 0], connect: "dowel", dowel_shape: "square", placement: "random", space: 0, dowel_d: 2, n_points: 2, round: 3, thicken: 1 }); await heal();
    await view(-55, 14, 1.05, 1.0); await project("stacked");      // assembled, never exploded: a clip must show the finished object
    await techClip("stacked", -55, 14, 1.0, [["round holes", () => set("dowel_shape", "round")], ["hexagon", () => set("dowel_shape", "hexagon")],
        ["cross", () => set("dowel_shape", "cross")], ["square", () => set("dowel_shape", "square")]]);
};
S.interlocked = async () => {  // the torus: every vertical line meets the tube once, so the egg-crate assembles; the head's ears never let it
    await example("torus"); await mode("interlocked"); await tab("technique");
    await params({ nx: 9, ny: 7 }); await heal();
    await view(-55, 30, 0.9, 1.0); await project("interlocked");
    await techClip("interlocked", -55, 30, 0.9, [["6 x 5", async () => { await set("nx", 6); await set("ny", 5); }], ["12 x 9", async () => { await set("nx", 12); await set("ny", 9); }],
        ["9 x 7", async () => { await set("nx", 9); await set("ny", 7); }]]);
};
// One axis, on a shape that has one centre line and looks it: the scanned head. The snowman used to be here, and a
// shape with two bellies about a single axis is exactly the job the scene below is for — one card each, so neither
// picture teaches the wrong thing.
S.radial = async () => {
    await example("head_igea"); await mode("radial"); await tab("technique");
    await params({ ...HEAD, count: 10, ring_count: 6 }); await heal();
    await view(-50, 18, 1.05, 1.0); await project("radial");
    // 5 to 8 slices leave a ring's slot path through a vertical slice twice (the neck's hollow): not shown
    await techClip("radial", -50, 18, 1.0, [["14 slices", () => set("count", 14)], ["10 slices", () => set("count", 10)],
        ["3 rings", () => set("ring_count", 3)], ["9 rings", () => set("ring_count", 9)], ["6 rings", () => set("ring_count", 6)]]);
};
// radial with an axis per lobe: the dumbbell's two balls, the plane between them at the neck (the bundled presets)
const DUMBBELL = [[[-72, 0, -108], [72, 0, -108]], [[0, 0, 36], [0, 0, 180]]];   // at right angles: across the lower ball, up the upper one
const SNOWMAN = [[[0.7, -2, -168], [0.7, -2, -5.7]], [[16.8, 3.6, -5.7], [16.8, 3.6, 97.6]], [[36.6, 10.4, 97.6], [36.6, 10.4, 168]]];
S.axes = async () => {        // technique card: the two-axis dumbbell orbiting, then one axis through both, back to two, the neck plane moved and tilted
    await example("dumbbell"); await mode("radial"); await tab("technique");
    await params({ count: 8, ring_count: 4 }); await fix({ axes: DUMBBELL });
    await view(-50, 18, 1.0, 1.0); await project("axes");
    await techClip("axes", -50, 18, 1.0, [["one axis through both balls", () => fix({ axes: [] })], ["an axis through each ball", () => fix({ axes: DUMBBELL })],
        ["the neck plane raised 30 mm", () => fix({ offset: { "B-1-2": 30 } })], ["and tilted 15 deg", () => fix({ tilt: { "B-1-2": 15 } })],
        ["back at the neck", () => fix({ offset: { "B-1-2": 0 }, tilt: { "B-1-2": 0 } })]]);
};
S.lobes = async () => {       // the plane between two lobes is a part: select it, slide it up the waist, tilt it — sliders and all in frame
    await example("snowman"); await mode("radial"); await tab("technique");
    await params({ count: 6, ring_count: 3 }); await fix({ axes: SNOWMAN });
    await view(-55, 16, 0.95); await sleep(200);
    await js("window.__t.select('B-1-2')"); await sleep(400);
    await clip("lobes", 46, async i => {
        if (i === 0) return;
        if (i < 15) { await call(v => {const r=document.querySelector('#r_offset');r.value=v;r.dispatchEvent(new Event('input'))}, i); }
        else if (i === 15) { await js("document.querySelector('#r_offset').dispatchEvent(new Event('change'))"); await settle(); }
        else if (i < 30) { await call(v => {const r=document.querySelector('#r_tilt');r.value=v;r.dispatchEvent(new Event('input'))}, Math.round((i - 15) * 0.55)); }
        else if (i === 30) { await js("document.querySelector('#r_tilt').dispatchEvent(new Event('change'))"); await settle(); }
        else await sleep(120);
    });
    await js("window.__t.deselect()"); await fix({ offset: { "B-1-2": 0 }, tilt: { "B-1-2": 0 } });
};
S.curve = async () => {       // the horse is long along y; the curve follows the back and climbs the neck to the poll
    await example("horse"); await mode("curve"); await tab("technique");
    // 20 ribs on one body spine, and a branch down each leg and one for the head: ribs square to it and a spine of its
    // own that slots into the body ribs, so no body rib cuts across a leg or the head. The head is turned to one side,
    // where the flat body spine does not reach; the curve ends going up at the poll, so the head's spine lies in the
    // head's profile. Points in mm for the horse 300 mm long, as in examples/presets.json
    await params({ plane: "yz", count: 20, spines: 1, round: 2, size: [0, 300, 0], thicken: 1 });
    const CURVE = [[-119, 18], [-89, 19], [-59, 19], [-14, 14], [16, 14], [50, 22], [76, 47], [86, 68], [94, 92], [97, 108]];
    const BRANCHES = [[[-2, 46.6, -33], [-5.2, 64.5, -128]], [[40.5, 36.8, -33], [49, 25.8, -125]],
        [[-2.8, -100.1, -11], [-5, -134.2, -125]], [[52, -83.1, -15], [54.9, -101, -125]], [[2, 106, 94], [-68, 142, 62]]];
    await fix({ curve: CURVE, branches: BRANCHES }); await heal();
    // from the right front, turning toward the head's profile (it faces about 60°): from behind the head was hidden
    await view(30, 16, 0.9, 1.0); await project("curve");
    // 10 ribs put a front leg's spine in R-5's slot path: 8, 13 and 20 come out clean
    await techClip("curve", 30, 16, 0.9, [["8 ribs", () => set("count", 8)], ["13 ribs", () => set("count", 13)], ["20 ribs", () => set("count", 20)],
        // the lamp low, in front of the horse and outside it: the ribs throw long shadows on the wall behind; then it moves round to the back
        ["lamp in front", async () => { await set("lamp", true); await sleep(700); await lt("select[data-l=like]", "desk"); await lt("select[data-l=aim]", "middle"); await lt("#lt_lm", 1000);
            await lt("#lt_p0", 150); await lt("#lt_p1", 200); await lt("#lt_p2", 40); }],
        ["lamp moved", async () => { await lt("#lt_p0", -200); await lt("#lt_p1", -120); }]]);
    await dark();
};
// the curve guide's branches, as a reader uses them: the horse with its five branches, the "add a branch" tool, a
// click on two branches that removes them, then a click on the hoof and on the head that adds them again (a click
// adds a branch only where it lands on a part: the near hind hoof, past the body curve's start, has none). A
// screenshot has no pointer, so each click is marked where it lands: an orange ring with a dark edge and its words
// (never colour alone)
const pointAt = (x, y, text) => call((x, y, t) => { let m = document.querySelector('#clickmark');
    if (!m) { m = document.createElement('div'); m.id = 'clickmark'; document.body.append(m); }
    m.style.cssText = `position:fixed;left:${x - 16}px;top:${y - 16}px;width:26px;height:26px;border:3px solid #E69F00;outline:2px solid #000;border-radius:50%;z-index:99999;pointer-events:none`;
    m.innerHTML = `<span style="position:absolute;left:32px;top:-4px;background:#E69F00;color:#000;border:2px solid #000;border-radius:5px;padding:0 6px;font:bold 15px system-ui;white-space:nowrap">${t}</span>`; }, x, y, text);
const unmark = () => js("document.querySelector('#clickmark')?.remove()");
// where on screen a click lands on a part near world point p: among the faces of the parts within 20 mm of the nearest, the
// middle of the one nearest the camera (so the click is not on another part in front), 25 px clear of every branch
// rod already drawn (a click on a rod with the branch tool removes that branch)
const onPart = p => call(p => { const V = window.__t.camera.position.constructor, t = new V(...p), a = new V(), b = new V(), c = new V();
    const cam = window.__t.camera.position, S = q => window.__t.screen(q.toArray()), cands = [];
    for (const m of window.__t.parts()) m.traverse(o => { if (!o.isMesh || !o.visible) return;
        const pos = o.geometry.attributes.position, ix = o.geometry.index, n = ix ? ix.count : pos.count;
        for (let i = 0; i + 2 < n; i += 3) { const k = j => ix ? ix.getX(i + j) : i + j;
            a.fromBufferAttribute(pos, k(0)); b.fromBufferAttribute(pos, k(1)); c.fromBufferAttribute(pos, k(2));
            const q = a.add(b).add(c).multiplyScalar(1 / 3).applyMatrix4(o.matrixWorld);
            cands.push([q.distanceTo(t), q.clone()]); } });
    const d0 = Math.min(...cands.map(c => c[0])), near = cands.filter(c => c[0] < d0 + 20).map(c => c[1]);
    const ends = {}; for (const o of window.__t.guides()) if (o.userData.ax) (ends[o.userData.ax.i] ??= [])[o.userData.ax.e] = S(o.position);
    const seg = ([x, y], [ax, ay], [bx, by]) => { const dx = bx - ax, dy = by - ay, u = Math.max(0, Math.min(1, ((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy || 1)));
        return Math.hypot(x - ax - u * dx, y - ay - u * dy); };
    const clear = s => Object.values(ends).every(([e0, e1]) => seg(s, e0, e1) >= 25);
    near.sort((u, v) => u.distanceTo(cam) - v.distanceTo(cam));
    const q = near.find(q => clear(S(q))) || near[0];
    return S(q); }, p);
const errs = () => js("window.__t.plan().counts.errors");
S.branches = async () => {
    // the horse as its example opens (examples/presets.json): a body curve, and a branch down each leg and one up the
    // turned head. mode() starts from a clean slate, so the preset's curve, branches and one rib's offset go in again
    await example("horse"); await mode("curve"); await tab("technique");
    await params({ plane: "yz", count: 20, spines: 1, round: 2, size: [0, 300, 0], thicken: 1 });
    await fix({ curve: [[-119, 18], [-89, 19], [-59, 19], [-14, 14], [16, 14], [50, 22], [76, 47], [86, 68], [94, 92], [97, 108]],
        branches: [[[-2, 46.6, -33], [-5.2, 64.5, -128]], [[40.5, 36.8, -33], [49, 25.8, -125]], [[-2.8, -100.1, -11], [-5, -134.2, -125]],
            [[52, -83.1, -15], [54.9, -101, -125]], [[2, 106, 94], [-68, 142, 62]]], offset: { "R1-7": -3 } });
    await view(180, 8, 0.95, 1.0);                                       // from the side: the four legs stand apart
    const n = () => js("(window.__t.state().branches || []).length");
    const rod = i => call(i => { const e = window.__t.guides().filter(o => o.userData.ax && o.userData.ax.i === i).map(o => window.__t.screen(o.position.toArray()));
        return [(e[0][0] + e[1][0]) / 2, (e[0][1] + e[1][1]) / 2]; }, i);
    const frames = [];
    const take = async k => { for (let j = 0; j < k; j++) frames.push(await send("Page.captureScreenshot", { format: "png" })); };
    const click = async ([x, y], text) => {
        await pointAt(x, y, text); await take(6);
        await mouse("mousePressed", x, y, { clickCount: 1 }); await mouse("mouseReleased", x, y, { clickCount: 1 });
        await settle(); await unmark();
        console.log("  " + text + ": branches", await n(), "errors", await errs()); await take(10);
    };
    console.log("  as it opens: branches", await n(), "errors", await errs());
    await take(10);
    await js("document.querySelector('#tools button[data-tool=branch]').click()");
    await take(5);
    // with the branch tool, a click on a branch removes it: the head's (the last), then the near front leg's (the
    // first). Their parts go with them, and the leg and the head are body ribs only again
    await click(await rod(4), "click a branch: it goes");
    await click(await rod(0), "click a branch: it goes");
    // and a click on the model adds one, from the body curve out to the click
    await click(await onPart([-5.2, 64.5, -125]), "click a hoof");
    await click(await onPart([-68, 142, 62]), "click the head");
    await js("document.querySelector('#tools button[data-tool=\"\"]').click()");
    console.log("  branches", JSON.stringify(await js("window.__t.state().branches")));
    await take(14);
    fs.rmSync(`${OUT}/branches`, { recursive: true, force: true }); fs.mkdirSync(`${OUT}/branches`, { recursive: true });
    frames.forEach((s, j) => fs.writeFileSync(`${OUT}/branches/${String(j).padStart(3, "0")}.png`, Buffer.from(s.data, "base64")));
    console.log("clip branches", frames.length, "frames", await verdict());
    await project("branches");
};
S.folded = async () => {      // the cow mesh is y-up: rotate x 90° stands it up
    await example("cow"); await mode("folded"); await tab("technique");
    await params({ rotate: [90, 0, 0], joint: "tab", facet: 15, strategy: "area", thickness: 1 });
    await fix({ grow: { "P-1": 1, "P-6": 1 } }); await heal();
    await view(-60, 18, 0.85); await project("folded");
    // the rib joint at 25 mm triangles: at 15 one seam is too short for a rib you can handle (auto-fix used to delete it)
    await techClip("folded", -60, 18, 0.9, [["laced", () => set("joint", "laced")], ["facet 25", () => set("facet", 25)], ["rib", () => set("joint", "rib")],
        ["tab", () => set("joint", "tab")], ["facet 15", () => set("facet", 15)]]);
};
S.plaque = async () => {      // the bonsai opens as a plaque; the camera stays in front of the plate: from behind, a plaque is a board with teeth
    await example("bonsai"); await mode("plaque"); await tab("technique"); await heal();
    await view(50, 10, 1.0, 1.0); await project("plaque");
    // three changes only: each adds 24° of orbit, and past 170° the view is behind the plate
    await techClip("plaque", 50, 10, 1.0, [["circle plate", () => set("plate", "circle")], ["silhouette plate", () => set("plate", "silhouette")],
        ["rounded plate", () => set("plate", "rounded")]]);
};
// a plaque from its front, without the axis arrows and the skin of the model: how the slices lean, and what holds them, is the subject
const skin = () => js("if (!document.querySelector('#ghost').checked) document.querySelector('#ghost').click()");     // the skin back, for the next scene
const bare = () => js("for (const g of [window.__t.guides(), window.__t.axes()]) for (const o of g) o.visible = false; if (document.querySelector('#ghost').checked) document.querySelector('#ghost').click()");
S.splayed = async () => {     // the Beetle: its slices parallel, leaning a little, then as it opens; then built up on its plate and ribs, and round it
    await example("beetle"); await tab("technique"); await heal(); await set("viewmode", "only3d"); await sleep(600); await fit();
    const d = await far(0.9), own = await js("window.__t.state().splay"), lean = { 0: 0, 26: 12, 48: own }; let n = 0;
    await clip("splayed", 230, async i => {
        if (lean[i] !== undefined) { await set("splay", lean[i]); await settle(); console.log("  splayed: lean", lean[i], await verdict()); n = await js("window.__t.parts().length"); }
        if (i >= 76 && i < 150) await set("steps", Math.max(1, Math.round((i - 75) * n / 72)));
        if (i === 150) await set("steps", 999);
        await bare(); await cam(i < 150 ? 180 + 38 * Math.sin(i / 150 * 2 * Math.PI) : 180 + 360 * (i - 150) / 80, 20, d); await sleep(60);
    });
    await project("splayed"); await skin(); await set("viewmode", "both"); await sleep(400);
};
S.splayed_tank = async () => {     // the Sherman built up: the plate, its ribs, then slice by slice, and once round it
    await example("sherman"); await tab("technique"); await heal(); await set("viewmode", "only3d"); await sleep(600); await fit();
    const d = await far(0.9), n = await js("window.__t.parts().length");
    await clip("splayed_tank", 180, async i => {
        await set("steps", i < 90 ? Math.max(1, Math.round((i + 1) * n / 86)) : 999);
        await bare(); await cam(i < 90 ? -150 + 25 * i / 90 : -125 + 360 * (i - 90) / 90, 20, d); await sleep(60);
    });
    await project("splayed_tank"); await skin(); await set("viewmode", "both"); await sleep(400);
};
S.wall = async () => {        // the wave wall opens on its rails: the relief from the front, round to the back, and there 3 rails, 4, then 2 again
    await example("wave_wall"); await tab("technique"); await heal();
    await set("viewmode", "only3d"); await sleep(600); await fit();
    const d = await far(1.0), rails = { 96: 3, 112: 4, 128: 2 };
    await clip("wall", 144, async i => {
        if (rails[i]) { await set("rails", rails[i]); await settle(); }
        await cam(-40 + 165 * Math.min(1, i / 80), 14, d);     // 80 frames from the front to behind; the camera stays there for the rails
        await sleep(60);
    });
    await project("wall"); await set("viewmode", "both"); await sleep(400);
};
S.pattern = async () => {     // the pattern pop-up: a maze grows, a stroke by hand disturbs it, the wall as slices, then it is the model, on rails, in plywood
    await example("egg"); await set("material", "plywood"); await settle(); await tab("model");
    await js("window.__t.pattern.forget(); document.querySelector('#patopen').click(); window.__t.pattern.reset('mazes', 3)");
    await set("pt_tile", 800); await sleep(600);                                      // one tile 800 mm wide: a line of the maze is three slices wide
    const at = (x, y) => call((x, y) => window.__t.pattern.screen(x, y), x, y);       // wall mm -> the pixel
    let a, b, d;
    const ramp = (i, i0, i1, v0, v1) => Math.round(v0 + (v1 - v0) * (i - i0) / (i1 - i0));
    await clip("pattern", 252, async i => {
        if (i < 60) await js("window.__t.pattern.grow(50)");                          // 3000 steps: the maze fills the tile
        else if (i === 60) { a = await at(110, 100); b = await at(490, 300); await mouse("mousePressed", a[0], a[1], { clickCount: 1 }); }
        else if (i <= 76) await mouse("mouseMoved", a[0] + (b[0] - a[0]) * (i - 60) / 16, a[1] + (b[1] - a[1]) * (i - 60) / 16);
        else if (i === 77) await mouse("mouseReleased", b[0], b[1], { clickCount: 1, buttons: 0 });
        else if (i < 100) await js("window.__t.pattern.grow(40)");                    // it grows anew along the stroke
        else if (i === 100) await js("document.querySelector('#patdlg [data-view=fins]').click()");
        else if (i < 106) ;                                                           // the wall as slices, from its right side
        else if (i <= 122) await set("pt_round", ramp(i, 106, 122, 0, 60));           // smooth: the fine maze becomes large round shapes…
        else if (i <= 132) await set("pt_round", ramp(i, 122, 132, 60, 12));          // …and back to a little
        else if (i <= 148) await set("pt_transition", ramp(i, 132, 148, 14, 62));     // transition: sharp steps become soft hills…
        else if (i <= 160) await set("pt_transition", ramp(i, 148, 160, 62, 14));     // …and sharp again
        else if (i <= 172) await set("pt_depth", ramp(i, 160, 172, 60, 108));         // depth: the slices stand further out…
        else if (i <= 182) await set("pt_depth", ramp(i, 172, 182, 108, 70));         // …and a little less
        else if (i === 184) { await js("document.querySelector('#pt_use').click()"); await settle(); await tab("technique"); }
        else if (i < 188) ;
        else if (i === 188) { await set("viewmode", "only3d"); await sleep(600); await fit(); d = await far(1.0); }   // the wall alone
        else if (i <= 220) await cam(-58 + 36 * (i - 188) / 32, 14, d);               // the wooden wall from the front, two seconds
        else await cam(-22 + 147 * (i - 220) / 31, 14, d);                            // round to the back: the rails
        await sleep(60);
    });
    await project("pattern"); await set("viewmode", "both"); await sleep(400);
};
S.rib = async () => {         // rib closeup: a pyramid keeps every face, so five long ribs at real fold angles, and nothing else in the frame
    await example("pyramid"); await mode("folded"); await tab("technique");
    await params({ joint: "rib", facet: 0, rib_w: 40, inset: 15, thickness: 1.5 }); await heal();   // ribs big enough to read on a 240 mm pyramid
    await view(-35, 28, 1.3, 1.4);                           // pulled apart: the ribs float at their seams, each an angle piece
    await set("ghost", false); await sleep(600);
    await shot("folded_rib");
    await set("ghost", true); await set("explode", 1); await sleep(200);
    await set("facet", 15); await settle();                 // never leave facet 0 behind: the next model would unfold every raw triangle
};
// one closeup per joint: a 90 mm cube net keeps every triangle, so each joint sits on a full-size seam;
// the shot is the panel itself (its placed outline on the first sheet), not the whole sheet
const JOINTS = ["seam", "tab", "multitab", "diamond", "ticked", "gear", "tongue", "puzzle", "rivet", "laced", "loops", "strip", "rib"];
S.joints = async () => {
    await example("cube"); await mode("folded"); await tab("technique");
    // a taller viewport: at full pane width the 600 x 400 sheet runs past 907 px, and the nester puts the parts at its foot
    await send("Emulation.setDeviceMetricsOverride", { width: 1574, height: 1300, deviceScaleFactor: 2, mobile: false });
    await set("viewmode", "only2d"); await sleep(600);
    await js("(()=>{const s=document.createElement('style');s.id='jointcss';s.textContent='#sheets svg path{stroke-width:0.9!important}';document.head.append(s)})()");   // hairlines read at closeup size
    for (const j of JOINTS) {
        await params({ size: [90, 0, 0], joint: j, facet: 0, inset: 6, spacing: 30, thickness: 1 });
        // the pieces only (the scale-check bar carries a label too), on the first sheet
        const c = await js(`(()=>{const svg=document.querySelector('#sheets svg'),s=svg.getBoundingClientRect();const rs=[...svg.querySelectorAll('path[data-label]')].filter(p=>/^[A-Z]-\\d/.test(p.dataset.label)).map(p=>p.getBoundingClientRect());
            const x0=Math.max(s.left+2,Math.min(...rs.map(r=>r.left))-40),y0=Math.max(s.top+2,Math.min(...rs.map(r=>r.top))-20),x1=Math.min(s.right-2,Math.max(...rs.map(r=>r.right))+40),y1=Math.min(s.bottom-2,Math.max(...rs.map(r=>r.bottom))+20);   // room for the part labels beside the parts
            return {x:x0,y:y0,width:x1-x0,height:y1-y0,scale:1}})()`);
        await png(`joint_${j}`, c); console.log("shot joint_" + j, await verdict());
    }
    await js("document.getElementById('jointcss').remove()");
    await set("facet", 15); await settle();                 // leave a sane facet in the folded memory
    await set("viewmode", "both"); await sleep(400);
    await send("Emulation.setDeviceMetricsOverride", { width: 1574, height: 907, deviceScaleFactor: 2, mobile: false });
};
S.slice_materials = async () => {     // the globe in plywood; a slice picked and its material set in its box, one after another, until it is the example
    await example("materials"); await tab("technique"); await bare();
    const stock = await js("Object.entries(window.__t.state().stock)"); await params({ stock: {}, thick: {} }); await settle(); await view(30, 30, 0.9);
    let az = 30; const every = 13;
    await clip("slice_materials", 12 + stock.length * every + 24, async i => {
        const k = Math.floor((i - 12) / every), at = (i - 12) % every;
        if (i >= 12 && k < stock.length) {
            if (at === 0) await call(l => window.__t.select(l), stock[k][0]);
            if (at === 5) { await call(m => { const e = document.querySelector("#s_stock"); e.value = m; e.dispatchEvent(new Event("change", { bubbles: true })); }, stock[k][1]); await settle(); }
        } else if (i === 12 + stock.length * every) await js("window.__t.deselect()");
        az += 1.4; await cam(az, 30); await sleep(60);
    });
    await project("slice_materials"); await skin(); await example("egg");
};
S.sheets = async () => {
    await example("egg"); await mode("interlocked"); await tab("technique"); await params({ nx: 5, ny: 4 });
    await set("viewmode", "only2d"); await sleep(700); await shot("sheets");
    await set("viewmode", "both"); await sleep(400);
};
S.checks = async () => {      // the one still that is meant to show errors: the checks tab with its fix buttons
    await example("cow_spot"); await mode("interlocked"); await tab("technique"); await params({ nx: 7, ny: 5, autofix: "off" });
    await tab("checks"); await sleep(400); await shot("checks");
    await set("autofix", "add"); await settle(); await tab("technique");
};
S.square = async () => {      // a cube left 8° off square cuts every straight edge as a staircase; one click squares it
    await example("cube"); await mode("stacked"); await tab("model");     // the note and its button sit under the rotate controls
    await params({ axis: "z", connect: "dowel", placement: "aligned", rotate: [8, 0, 0] });
    console.log("  square: tilted", await verdict(), await js("JSON.stringify(window.__t.plan().square)"));
    await view(-55, 16, 1.0);
    // the Model tab's rotate rings would hide the stepped edges the clip is about; every slice draws them anew
    const noRings = () => js("window.__t.axes().filter(o => o.geometry?.type === 'TorusGeometry').forEach(o => o.visible = false)");
    const d = await js("window.__t.camera.position.length()"); let az = -55;
    await noRings();
    await clip("square", 56, async i => {
        await cam(az += 0.8, 16, d);
        if (i === 24) { await js("document.querySelector('#square button').click()"); await settle(); await noRings(); }
        else await sleep(60);
    });
    await project("square");
    await tab("technique");
};
S.orbit = async () => {       // orbit around the interlocked head, then build it up part by part and explode it
    await example("torus"); await mode("interlocked"); await tab("technique"); await params({ nx: 9, ny: 7 }); await heal();
    await set("viewmode", "only3d"); await sleep(600); await fit();
    const dist = (await js("window.__t.camera.position.length()")) * 0.95;
    await clip("orbit", 72, async i => { await cam(-60 + i * 5, 18 + 8 * Math.sin(i / 12), dist); });
    const nparts = await js("window.__t.parts().length");
    await cam(-60, 18, dist);
    await clip("assembly", 60, async i => {
        if (i < 34) { await set("steps", Math.round((i + 1) * nparts / 34)); }
        else { const t = (i - 34) / 25; await set("explode", (1 + 1.1 * Math.sin(t * Math.PI)).toFixed(2)); }
    });
    await set("explode", 1); await set("steps", nparts);
    await set("viewmode", "both"); await sleep(500);
};
S.edit = async () => {        // move the slice nearest the camera, so the whole part and its arrow stay in view
    await example("egg"); await mode("interlocked"); await tab("technique"); await params({ nx: 5, ny: 4 });
    await view(-55, 20, 0.95); await sleep(200);
    // camera sits on the -y side: the frontmost slice lying in the xz plane is the y-family part nearest the camera
    const lab = await call(() => {const c=window.__t.camera.position;const ps=window.__t.parts().filter(m=>Math.abs(m.userData.normal.y)>0.9);
        ps.sort((a,b)=>a.userData.origin.distanceTo(c)-b.userData.origin.distanceTo(c));return ps[0].userData.slice});
    await call(l => window.__t.select(l), lab); await sleep(400);
    // slide it inward (outward it would leave the egg and be dropped), a little, then tilt it
    const sign = await call(l => {const m=window.__t.parts().find(p=>p.userData.slice===l);const c=window.__t.camera.position.clone().sub(m.userData.origin);return -(Math.sign(c.dot(m.userData.normal))||1)}, lab);
    console.log("edit clip moves", lab, "inward, sign", sign);
    await clip("edit", 40, async i => {
        if (i === 0) return;
        if (i < 14) { await call(v => {const r=document.querySelector('#r_offset');r.value=v;r.dispatchEvent(new Event('input'))}, sign * Math.round(i * 0.7)); }
        else if (i === 14) { await js("document.querySelector('#r_offset').dispatchEvent(new Event('change'))"); await settle(); }
        else if (i < 28) { await call(v => {const r=document.querySelector('#r_tilt');r.value=v;r.dispatchEvent(new Event('input'))}, Math.round((i - 14) * 0.55)); }
        else if (i === 28) { await js("document.querySelector('#r_tilt').dispatchEvent(new Event('change'))"); await settle(); }
        else await sleep(120);
    });
    await js("window.__t.deselect()");
};

// the spacing graph, start to finish: the vase evenly sliced; "vary the spacing" ticked and the graph opens under it; a
// starting shape picked (dense at both ends); the middle point dragged down and let go; then "follow the model", which
// draws the curve from how fast the vase's width changes; a point added and the curve smoothed. The model re-slices
// after each step. The page says where a point of the graph is on the screen (__t.spcXY)
const spcPoint = async (t, v) => call((t, v) => window.__t.spcXY('spacing_curve', t, v), t, v);
const mouse = (type, x, y, extra = {}) => send("Input.dispatchMouseEvent", { type, x, y, button: "left", buttons: 1, pointerType: "mouse", ...extra });
const spcPress = async what => { await call(w => document.querySelector('.spc button[' + w + ']').click(), what); await settle(); };
S.labels_beside = async () => {   // the first sheet, large: names on the parts, then "labels go: beside" puts each on the waste next to its part, and both once more
    await example("sphere"); await tab("sheet"); await set("font", 7); await set("label_place", "part"); await set("viewmode", "only2d"); await settle();
    await js("(()=>{const s=document.createElement('style');s.id='one_sheet';s.textContent='#sheets{display:block!important}#sheets>.sheet~.sheet{display:none}[data-p=label_place]{outline:3px solid #e69f00;outline-offset:4px}';document.head.append(s)})()");
    await js("document.querySelector('[data-p=label_place]').scrollIntoView({block:'center'})"); await sleep(400);
    await clip("labels_beside", 116, async i => {      // 0-27 on the parts, 28-67 beside, 68-85 on the parts, 86 on beside
        if (i === 28 || i === 86) await set("label_place", "beside"); else if (i === 68) await set("label_place", "part"); else return;
        await settle();
    });
    await js("document.querySelector('#one_sheet').remove()");
    await set("label_place", "part"); await set("font", 4); await set("viewmode", "both"); await sleep(400);
};
S.spacing = async () => {
    await example("vase"); await mode("stacked"); await tab("technique");
    await params({ distribution: "count", count: 18, connect: "dowel", dowel_d: 4, n_points: 2, spacing_vary: false, spacing_min: 3, spacing_max: 30,
                   orient_mark: true, label_place: "part" });
    await view(-50, 14, 1.0);
    const show = () => js("document.querySelector('.sec[data-sec=Spacing]').scrollIntoView({block:'start'})");
    await show(); await sleep(300);
    let x0, y0, y1;
    await clip("spacing", 96, async i => {
        if (i === 8) { await set("spacing_vary", true); await settle(); await show(); }
        else if (i === 20) await spcPress("data-arg=ends");
        else if (i === 32) { [x0, y0] = await spcPoint(0.5, (await js("window.__t.state().spacing_curve[1][1]"))); [, y1] = await spcPoint(0.5, 15); await mouse("mousePressed", x0, y0, { clickCount: 1 }); }
        else if (i > 32 && i <= 44) await mouse("mouseMoved", x0, y0 + (y1 - y0) * (i - 32) / 12);
        else if (i === 45) { await mouse("mouseReleased", x0, y1, { clickCount: 1 }); await settle(); }
        else if (i === 58) await spcPress("data-arg=model");
        else if (i === 72) await spcPress("data-spc=add");
        else if (i === 80) await spcPress("data-spc=smooth");
        else await sleep(120);
    });
    await project("spacing");
};
S.labels = async () => {      // the vase's cut sheet, close: names in the single-stroke font, each dowel's number beside its
    await example("vase"); await mode("stacked"); await tab("technique");   // hole on both slices, the orientation arrows at every part's middle
    await params({ distribution: "count", count: 18, connect: "dowel", dowel_d: 4, n_points: 2, spacing_vary: true, spacing_min: 3, spacing_max: 30,
                   orient_mark: true, label_place: "part" });
    await js("window.__t.state().spacing_curve=[[0,5],[0.12,6],[0.3,16],[0.5,18],[0.72,6],[0.9,5],[1,6]]"); await set("spacing_vary", true); await settle();
    await set("viewmode", "only2d"); await sleep(700);
    // the lower left of the first sheet, where the nester puts the parts (the top is the title and empty stock)
    // the sheet runs past the window in the 2D-only view, in a panel that scrolls: its foot is scrolled into view
    // first, and the crop is what is on screen
    await js("document.querySelector('#sheets svg').scrollIntoView({block:'end'})"); await sleep(400);
    const c = await js("(()=>{const r=document.querySelector('#sheets svg').getBoundingClientRect(),y1=Math.min(r.bottom,innerHeight)-2,y0=Math.max(r.top,y1-r.height*0.6);return {x:r.left,y:y0,width:r.width*0.62,height:y1-y0,scale:1}})()");
    console.log("  labels crop", JSON.stringify(c));
    await png("labels", c); console.log("shot labels", await verdict());
    await set("viewmode", "both"); await sleep(400);
};

// what the folded lamp's preset brings of its own stock (PETG, printed, the printer's bed): a scene on it puts these back
const LAMP_KEEP = ["material", "printed", "machine", "sheet", "kerf", "thickness", "joint", "strategy", "facet", "window", "edge_labels"];
S.fold = async () => {        // folded panels, printed: the lamp shade from its flat net to the folded shade and back, orbiting
    // the lamp's preset brings its own stock (PETG, printed, the printer's bed): what was there is put back at the end
    const was = await call(keep => Object.fromEntries(keep.map(k=>[k,window.__t.state()[k]])), LAMP_KEEP);
    await example("fold_lamp"); await tab("technique");
    await set("viewmode", "only3d"); await sleep(600);
    const look = () => js("(()=>{const t=window.__t.target();return [t.x,t.y,t.z,window.__t.camera.position.distanceTo(t)]})()");
    await fit(); const v1 = await look();
    await js("window.__t.fold(0)"); await fit(); const v0 = await look();
    // the flat net lies in the plane of the panel's first face: start nearly face on to its inside, where the grooves are
    const [nx, ny, nz] = await js("(()=>{const M=window.__t.plan().slices[0].pieces[0].facets[0].M;return [-M[0][2],-M[1][2],-M[2][2]]})()");
    const az0 = Math.atan2(ny, nx) * 180 / Math.PI - 20, el0 = Math.min(75, Math.asin(nz) * 180 / Math.PI + 25), az1 = az0 + 150, el1 = 20;
    const ease = x => x * x * (3 - 2 * x), N = 150;
    await clip("fold", N, async i => {
        // 0–14 flat · 15–74 folding up · 75–104 folded, still turning · 105–139 unfolding · 140–149 flat
        const s = i < 15 ? 0 : i < 75 ? ease((i - 15) / 60) : i < 105 ? 1 : i < 140 ? 1 - ease((i - 105) / 35) : 0;
        const [x, y, z, d] = v0.map((a, k) => a + (v1[k] - a) * s), turn = i < 75 ? 0 : (i - 75) * 1.6;
        await call((s, x, y, z, az, el, dist) => {window.__t.fold(s);window.__t.target().set(x,y,z);window.__t.cam(az,el,dist)}, s, x, y, z, az0 + (az1 - az0) * s + turn * (s > 0.99 ? 1 : s), el0 + (el1 - el0) * s, d * 0.82);
    });
    await js("window.__t.fold(1)"); await set("viewmode", "both"); await sleep(400); await project("fold");
    await call(w => Object.assign(window.__t.state(), w), was); await example("egg");
};

// ring slices: the head's stack as solid slices, then as rings with a wall, a wider wall, and pieces no longer than
// 150 mm. Put back at the end: stacked remembers its settings, and the next stacked scene must not open as rings
S.rings = async () => {
    await example("head_igea"); await mode("stacked"); await tab("technique");
    await params({ ...HEAD, distribution: "count", count: 10, connect: "dowel", ring_slices: false }); await heal();
    await view(-50, 16, 1.05, 1.0); await project("rings");
    await techClip("rings", -50, 16, 1.0, [["ring slices, wall 8 mm", async () => { await set("ring_slices", true); await settle(); await set("ring_wall", 8); }],
        ["wall 15 mm", () => set("ring_wall", 15)], ["wall 8 mm", () => set("ring_wall", 8)],
        ["pieces 150 mm at most", () => set("max_length", 150)], ["no limit", () => set("max_length", 0)]]);
    await set("ring_slices", false); await settle();
};
// stacked ring slices with a gap, the LED inside: the light comes out between the layers
const ringsLight = async (name, example_, extra, sweep) => {   // sweep: the light goes up and down inside, the gap stays
    await example(example_); await mode("stacked"); await tab("technique");
    await params({ distribution: "distance", space: 5, connect: "dowel", dowel_d: 4, spacing_vary: false, ring_slices: true, ring_wall: 8, ...extra }); await heal();
    await set("lamp", true); await sleep(700); await view(-40, 18, 1.0, 1.0);
    if (!sweep) await techClip(name, -40, 18, 1.0, [["gap 9 mm", () => set("space", 9)], ["gap 5 mm", () => set("space", 5)]]);
    else {
        await set("viewmode", "only3d"); await sleep(600); await fit();
        const d = await far(1.0), z0 = +(await js("document.querySelector('#lt_p2').value")); let az = -40;
        await clip(name, 90, async i => { await lt("#lt_p2", (z0 * (1 + 0.75 * Math.sin(i * 2 * Math.PI / 90))).toFixed(1)); az += 1.2; await cam(az, 18, d); await sleep(150); });
        await set("viewmode", "both"); await sleep(400);
    }
    await dark(); await example("egg");
};
S.rings_light = () => ringsLight("rings_light", "vase", {});
S.rings_light_tube = () => ringsLight("rings_light_tube", "tube", { connect: "tab" }, true);
S.radial_light = async () => {              // the pear (the droplet is a 34 mm flat disc and errors in radial) in radial slices, the LED in its centre, moved up and down inside while the view turns
    await example("pear"); await mode("radial"); await tab("technique"); await params({ hollow: 6 }); await heal();   // a shell 6 mm thick: room inside for the light
    for (const [c, r] of [[8, 3], [10, 3], [8, 4], [10, 4], [12, 4], [6, 3], [12, 3], [8, 2], [10, 5]]) {   // the first count that slices with no warning
        await set("count", c); await set("ring_count", r); await settle(); const v = await verdict(); console.log("  radial_light try", c, r, v); if (/E0 W0/.test(v)) break;
    }
    await set("viewmode", "only3d"); await sleep(600); await set("lamp", true); await sleep(700); await fit();
    const d = await far(1.5); let az = -60; await cam(az, 22, d); await sleep(500);
    const z0 = +(await js("document.querySelector('#lt_p2').value"));
    await clip("radial_light", 100, async i => {
        await lt("#lt_p2", (z0 + 40 * Math.sin(i * 2 * Math.PI / 50)).toFixed(1)); az += 1.4; await cam(az, 22, d); await sleep(150);
    });
    await project("radial_light"); await dark(); await set("viewmode", "both"); await sleep(400); await example("egg");
};
// the band lattice on the sphere, the shape it suits: rings across x, y and z, half-lapped where they cross. In 3 mm
// stock 4 x 4 x 4 (the default), 4 x 4 x 3 and 2 x 2 x 2 have every piece with a way in; 5 x 5 x 4 locks two. No
// heal(): its grown outlines stay on the bands as the counts change. The technique card orbits 4 x 4 x 4 and changes
// the counts; the second clip builds it up in the order its pieces go in, the first family whole and every later
// piece slid in along its slots, then pulls it apart
const BANDS = async (n) => { await set("nx", n[0]); await set("ny", n[1]); await set("nz", n[2]); };
S.bands = async () => {
    await example("sphere"); await mode("bands"); await tab("technique");
    await params({ nx: 4, ny: 4, nz: 4 });
    await view(-50, 22, 1.0, 1.0); await project("bands");
    await techClip("bands", -50, 22, 1.0, [["2 x 2 x 2", () => BANDS([2, 2, 2])], ["4 x 4 x 3", () => BANDS([4, 4, 3])], ["4 x 4 x 4", () => BANDS([4, 4, 4])]]);
    await BANDS([4, 4, 4]); await settle();
    await set("viewmode", "only3d"); await sleep(600); await fit();
    const dist = (await js("window.__t.camera.position.length()")) * 0.95;
    const nparts = await js("window.__t.parts().length");
    await cam(-50, 22, dist);
    await clip("bands_build", 80, async i => {
        if (i < 56) { await set("steps", Math.max(1, Math.round((i + 1) * nparts / 56))); await sleep(60); }
        else { const t = (i - 56) / 23; await set("explode", (1 + 1.2 * Math.sin(t * Math.PI)).toFixed(2)); }
    });
    await set("explode", 1); await set("steps", nparts);
    await set("viewmode", "both"); await sleep(500);
};
// a mask from a model: the lion head in Folded Panels, a seam round the back of its head, the back selected with one click and
// "connected", removed (its faces as dashed outlines), then turned to the front: only the mask is cut, and the
// outlines behind it show what went. Real clicks
// on the 3D view; the page says where a face is on the screen (__t.faces().under)
// the back of the lion: the largest joined area of faces that face backward; a seam round it keeps the whole front mane
const LION_BACK = () => { const F = window.__t.plan().faces3d, V = F.v, sub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
  const ny = F.f.map(([a, b, c]) => { const u = sub(V[b], V[a]), w = sub(V[c], V[a]), n = [u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0]]; return n[1] / Math.hypot(...n) });
  const my = F.f.map(f => (V[f[0]][1] + V[f[1]][1] + V[f[2]][1]) / 3), nb = F.f.map(() => []); F.adj.forEach(([a, b]) => { nb[a].push(b); nb[b].push(a) });
  const ok = F.f.map((_, i) => ny[i] > 0.3 && my[i] > 0), seen = new Set(); let best = [];
  for (let i = 0; i < F.f.length; i++) { if (!ok[i] || seen.has(i)) continue; const part = [i]; seen.add(i);
    for (let k = 0; k < part.length; k++) for (const j of nb[part[k]]) if (ok[j] && !seen.has(j)) { seen.add(j); part.push(j) }
    if (part.length > best.length) best = part }
  const back = new Set(best);
  return {back: [...back], loop: F.adj.filter(([a, b]) => back.has(a) !== back.has(b)).map(([a, b]) => F.f[a].filter(i => F.f[b].includes(i)).map(i => V[i]))} };
const press = async (x, y) => { await mouse("mousePressed", x, y, { clickCount: 1 }); await mouse("mouseReleased", x, y, { clickCount: 1, buttons: 0 }); };
S.mask = async () => {
    await example("lion_head"); await tab("technique");    // opens in Folded Panels; the Model tab would draw the rotate rings
    await until("window.__t.plan()?.faces3d"); await settle();
    await fix({ seams: (await call(LION_BACK)).loop });
    await js("document.querySelector('#tools [data-tool=seam]').click()"); await sleep(400);
    await fit(); const d = (await js("window.__t.camera.position.distanceTo(window.__t.target())")) * 0.88;
    let az = 75; await cam(az, 12, d); await sleep(300);
    const back = async () => call(faces => {const back=new Set(faces),r=window.__t.canvas().getBoundingClientRect(),f=window.__t.faces();let best=null;
        for(let x=r.left+80;x<r.right-80;x+=10)for(let y=r.top+100;y<r.bottom-120;y+=10){const u=f.under(x,y);if(u?.face===undefined||!back.has(u.face))continue;
          const dd=Math.hypot(x-r.left-r.width/2,y-r.top-r.height/2);if(!best||dd<best.dd)best={x,y,dd}}
        return best}, (await call(LION_BACK)).back);
    await clip("mask", 120, async i => {
        // 0–15 the seam loop · 16 select faces, one click · 26 grow · 36 connected · 48 remove · 60–105 turning to the front
        if (i === 16) { await js("document.querySelector('#tools [data-tool=face]').click()"); await sleep(300); const p = await back(); await press(p.x, p.y); await sleep(300); }
        else if (i === 26) { await js("document.querySelector('[data-faces=grow]').click()"); await sleep(300); }
        else if (i === 36) { await js("document.querySelector('[data-faces=connected]').click()"); await sleep(300); }
        else if (i === 48) { await js("document.querySelector('[data-faces=remove]').click()"); await settle(); }
        else if (i >= 60 && i < 106) { az -= 3; await cam(az, 12, d); }
        else await sleep(120);
    });
    console.log("  mask:", await js("(()=>{const p=window.__t.plan();return p.faces3d.f.length+' faces left, '+p.faces3d.removed+' removed'})()"));
    await project("mask");
    await js("document.querySelector('[data-faces=back]').click()"); await fix({ seams: [] });
    await example("egg");
};

// ---- the light (js/light.js): the lamp lit, the Light tab's lamps, a light moved, a stack lit from the side, a room
// a control of the Light tab, set as a user sets it (its rows carry data-l, not the p_ ids `set` looks for)
const lt = (sel, v) => call((sel, v) => {const e=document.querySelector('#g-light '+sel);if(!e)throw new Error('no light control '+sel);
    if(e.type==='checkbox')e.checked=v;else e.value=String(v);e.dispatchEvent(new Event(e.type==='checkbox'?'change':'input',{bubbles:true}))}, sel, v);
// the light off and as a new project has it: the lights are cleared by the next model, the room is not
const dark = async () => { await js("delete window.__t.state().room;delete window.__t.state().light_video"); await set("lamp", false); await js("document.querySelector('section[data-tab=light] button.reset').click()"); };
// a scene on the folded lamp: its preset brings its own stock, which is put back at the end (as S.fold does)
const withLamp = async fn => {
    const was = await call(keep => Object.fromEntries(keep.map(k=>[k,window.__t.state()[k]])), LAMP_KEEP);
    await example("fold_lamp"); await fn();
    await dark(); await set("viewmode", "both"); await sleep(400); await call(w => Object.assign(window.__t.state(), w), was); await example("egg");
};
const far = k => js("window.__t.camera.position.distanceTo(window.__t.target())").then(d => d * k);
S.light = () => withLamp(async () => {      // the flat net folds up into the shade, the light tick, one turn round it in its room
    await tab("technique"); await set("viewmode", "only3d"); await sleep(600);
    const look = () => js("(()=>{const t=window.__t.target();return [t.x,t.y,t.z,window.__t.camera.position.distanceTo(t)]})()");
    await fit(); const v1 = await look();
    await js("window.__t.fold(0)"); await fit(); const v0 = await look();
    // as S.fold: start nearly face on to the inside of the flat net, where the grooves are
    const [nx, ny, nz] = await js("(()=>{const M=window.__t.plan().slices[0].pieces[0].facets[0].M;return [-M[0][2],-M[1][2],-M[2][2]]})()");
    const az0 = Math.atan2(ny, nx) * 180 / Math.PI - 20, el0 = Math.min(75, Math.asin(nz) * 180 / Math.PI + 25), az1 = az0 + 150, el1 = 20;
    const ease = x => x * x * (3 - 2 * x);
    await clip("light", 170, async i => {
        // 0–9 the flat net · 10–64 folding up · 65–74 the shade · 75 the light goes on · 75–169 a turn, drawing back to show the room
        const f = i < 10 ? 0 : i < 65 ? ease((i - 10) / 55) : 1, back = i < 75 ? 0 : ease(Math.min(1, (i - 75) / 30)), turn = i < 65 ? 0 : (i - 65) * 1.7;
        if (i === 75) await set("lamp", true);
        const [x, y, z, d] = v0.map((a, k) => a + (v1[k] - a) * f);
        await call((fold, f, x, y, z, az, el, dist) => {if(fold)window.__t.fold(f);window.__t.target().set(x,y,z);window.__t.cam(az,el,dist)}, i <= 65, f, x, y, z, az0 + (az1 - az0) * f + turn, el0 + (el1 - el0) * f, d * (0.82 + 0.7 * back));
        await sleep(i === 75 ? 700 : 60);
    });
    await js("window.__t.fold(1)"); await project("light");
});
S.light_build = async () => {               // the radial bowl lit by its LED: the parts go in one by one and the shadow pattern builds up, then the slicing changes while lit
    await example("bowl"); await mode("radial"); await params({ count: 10, ring_count: 4 }); await tab("technique");
    await set("viewmode", "only3d"); await sleep(600); await set("lamp", true); await sleep(700); await fit();
    const d = await far(1.5); let az = -70; const all = () => js("window.__t.parts().length"); const n0 = await all();
    await cam(az, 26, d); await set("steps", 1); await sleep(500);
    // B: five slicing values, all W0 (checked with the probe: 12 slices and 6 rings, or 14 and more, warn)
    const B = [() => set("count", 8), () => set("count", 12), () => set("ring_count", 5), () => set("count", 10), () => set("ring_count", 4)];
    await clip("light_build", 52 + 5 * 14, async i => {
        if (i < 52) await set("steps", Math.max(1, Math.round((i + 1) * n0 / 52)));
        else if ((i - 52) % 14 === 0) { if (i === 52) await set("steps", n0); await B[(i - 52) / 14](); await settle(); await set("steps", 999); }
        az += 1.2; await cam(az, 26, d); await sleep(i < 52 ? 60 : 100);
    });
    await project("light_build"); await set("steps", 999); await dark(); await set("viewmode", "both"); await sleep(400); await example("egg");
};
S.light_move = () => withLamp(async () => { // the move-a-light tool: the light up its arrow, across, and back; the pattern on the walls follows
    await tab("light"); await set("lamp", true); await fit();
    await cam(-60, 22, await far(1.5)); await js("document.querySelector('#tools [data-tool=light]').click()"); await sleep(600);
    const z0 = +(await js("document.querySelector('#lt_p2').value")), ease = x => x * x * (3 - 2 * x);
    await clip("light_move", 96, async i => {
        // 0–9 still · 10–39 up its arrow · 40–69 across · 70–95 back to the middle
        const u = i < 10 ? 0 : i < 40 ? ease((i - 10) / 30) : 1, v = i < 40 ? 0 : i < 70 ? ease((i - 40) / 30) : 1, k = 1 - (i < 70 ? 0 : ease((i - 70) / 25));
        await lt("#lt_p2", (z0 + 32 * u * k).toFixed(1)); await lt("#lt_p0", (26 * v * k).toFixed(1)); await lt("#lt_p1", (-14 * v * k).toFixed(1)); await sleep(120);
    });
    await js("document.querySelector('#tools button[data-tool=\"\"]').click()"); await project("light_move");
});
S.light_room = () => withLamp(async () => { // a bigger room, grey walls, a wood floor, a brighter bulb to fill it
    await tab("light"); await set("lamp", true); await lt("#lt_lm", 800); await lt("#lt_r_size", 2.5); await lt("#lt_r_back", 25); await lt("select[data-l=r_walls]", "grey"); await lt("select[data-l=r_floor]", "wood");
    await fit(); await cam(-60, 22, await far(1.9)); await sleep(1500); await shot("light_room");
});
S.light_stacked = async () => {             // light is for every technique: the stacked vase and a desk lamp beside it
    await example("vase"); await mode("stacked"); await tab("light"); await set("lamp", true);
    await lt("select[data-l=like]", "desk"); await lt("select[data-l=aim]", "middle"); await lt("#lt_p0", -150); await lt("#lt_p1", -120); await lt("#lt_p2", 190);
    await fit(); await cam(-35, 18, await far(1.7)); await sleep(1500); await shot("light_stacked");
    await dark(); await example("egg");
};

// an example as it opens, in three parts: the model turning, its parts going in one by one (the steps slider), then the cut
// sheet. The preset is the whole setup: no mode() or params(), which would reset it
const exampleClip = async (name, ex) => {
    await example(ex); await tab("technique");
    await set("viewmode", "only3d"); await sleep(600); await fit();
    const dist = (await js("window.__t.camera.position.length()")) * 0.95;
    const n = +(await js("document.querySelector('#steps').max"));
    let az = -50; await cam(az, 22, dist);
    await clip(name, 100, async i => {
        if (i < 30) { az += 2; await cam(az, 22, dist); }
        else if (i < 70) { await set("steps", Math.max(1, Math.round((i - 29) * n / 40))); await sleep(60); }
        else if (i == 70) { await set("viewmode", "only2d"); await sleep(1200); }
    });
    await set("steps", n); await set("viewmode", "both"); await sleep(500);
};
S.sphere_lattice = () => exampleClip("sphere_lattice", "sphere_lattice");   // Band Lattice: the sphere
S.vase_rings = () => exampleClip("vase_rings", "vase_rings");               // ring slices: the vase
S.lamps = async () => {                     // the five lamps of 0.5.0, each as it opens: lit, one full turn in its room, its name and parts under it
    const TURN = 72;
    await set("viewmode", "only3d"); await sleep(600);
    await js(`document.head.insertAdjacentHTML('beforeend','<style id="bare">#v3d{position:fixed!important;left:0;top:0;width:820px!important;height:600px!important;z-index:99}#v3d>:not(canvas):not(#lampname){visibility:hidden!important}</style>');
        document.querySelector('#v3d').insertAdjacentHTML('beforeend','<div id="lampname" style="position:absolute;left:134px;bottom:22px;font:600 26px system-ui;color:#fff;text-shadow:0 2px 8px #000,0 0 2px #000"></div>');
        dispatchEvent(new Event('resize'))`);      // a small view: software GL takes 7 s for a lit frame of the whole one
    let az = -50, dist = 0;
    await clip("lamps", 5 * TURN, async i => {
        if (i % TURN === 0) {
            const name = ["swirl_lamp", "vase_lamp", "drop_lamp", "bell_lamp", "wave_lamp"][i / TURN];
            await example(name); await tab("technique"); await fit(); dist = await far(1.1); az = name === "drop_lamp" ? -20 : -50;
            await call(name => { const c = window.__t.plan().counts; document.querySelector("#lampname").innerHTML = name.replace("_", " ") + '<div style="font-weight:400;font-size:16px">' + c.parts + " parts · 3 mm plywood</div>"; }, name);
        }
        az += 360 / TURN; await cam(az, 13, dist);
        await js("for(const g of [window.__t.guides(),window.__t.axes()])for(const o of g)o.visible=false;window.__t.frame()");   // no axis handles
        await sleep(i % TURN ? 60 : 900);
    });
    await project("lamps"); await js("document.querySelector('#bare').remove();document.querySelector('#lampname').remove();dispatchEvent(new Event('resize'))");
    await dark(); await set("viewmode", "both"); await sleep(400); await example("egg");
};

await send("Page.reload"); await sleep(4000);              // a fresh tab: the last run may have left it mid-request
await until("document.querySelector('#stats').textContent.includes('parts')");
await js("document.querySelector('#pname').value='Lamina demo';document.querySelector('#pname').dispatchEvent(new Event('input'))");
const want = process.argv.slice(2);
for (const name of want.length ? want : Object.keys(S)) {
    if (!S[name]) { console.log("no scene", name); continue; }
    const t = Date.now();
    try { await S[name](); } catch (e) { console.log("scene", name, "failed:", e.message); }
    console.log("scene", name, "took", Math.round((Date.now() - t) / 1000), "s");   // scripts/shards.py record: media.yml's groups
}
console.log("done");
ws.close(); process.exit(0);
