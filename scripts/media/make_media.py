"""Turn the raw captures in working-files/shots into the landing page's media (docs/media). Run by record.py.

The captures are 2x device pixels of a 1574 x 907 layout (capture.mjs). Stills are cropped to the interesting region
and scaled; UI renders go out as JPEG without chroma subsampling (thin coloured outlines smear at 4:2:0), joint
closeups as PNG (line art). Clips are encoded to mp4 (h264) with ffmpeg, each with a poster frame.
"""
import pathlib, shutil, subprocess
from PIL import Image

ROOT = pathlib.Path(__file__).resolve().parents[2]
SRC = ROOT / "working-files" / "shots"        # raw frames: scratch, never committed
OUT = ROOT / "docs" / "media"
OUT.mkdir(parents=True, exist_ok=True)

S = 2                                 # device pixels per CSS px in the captures
VIEW = (400, 44, 1570, 528)          # the 3D viewport (CSS px)
FULL = (0, 0, 1574, 907)             # whole window
LEFT_MSG = (0, 44, 1570, 800)        # side panel plus the report
SHEETS = (400, 40, 1570, 545)        # the cut sheets area

STILLS = {                            # name: (crop, width)
    "hero": (FULL, 2400),
    "model": (FULL, 2200),
    "folded_rib": (VIEW, 1800),
    "sheets": (SHEETS, 2000),
    "checks": (LEFT_MSG, 2000),
    "export": (LEFT_MSG, 2000),
    "light_stacked": (VIEW, 1800),     # the stacked vase lit by a desk lamp beside it
    "light_room": (VIEW, 1800),        # the folded lamp in a bigger room: grey walls, a wood floor
    "labels": (None, 2000),            # captured already cropped: the top-left of a cut sheet, at closeup size
}
JOINT = (1400, 1050)                  # every joint closeup on the same 4:3 canvas, so the gallery does not jump
VIEW3D = (400, 44, 1570, 900)        # the viewport in "3D only" mode, which fills the height
VIEW43 = (414, 44, 1555, 900)        # the same, cropped to 4:3 for the technique cards (1141 x 856)
SQUARE = (110, 0, 710, 600)          # the middle of S.lamps's small view, without the view cube: a phone shows it whole
CLIPS = {                             # name: (crop, width, fps)
    "orbit": (VIEW3D, 1000, 24),
    "assembly": (VIEW3D, 1000, 20),
    "edit": (FULL, 1200, 16),
    "stacked": (VIEW43, 1100, 18),    # the technique cards: an orbit, then the parameters that matter
    "interlocked": (VIEW43, 1100, 18),
    "radial": (VIEW43, 1100, 18),
    "curve": (VIEW43, 1100, 18),
    "folded": (VIEW43, 1100, 18),
    "plaque": (VIEW43, 1100, 18),
    "pattern": (FULL, 1600, 16),      # wider than the rest: its thin lines smear at 1200, and a dense screen stretches that. The pattern pop-up: a maze grows, a stroke, the wall as slices while smooth, transition and depth move, then the model on its rails
    "wall": (VIEW43, 1100, 18),       # a plaque held by rails on a wall: the wave wall from the front, then its back and the rails
    "slice_materials": (FULL, 1200, 16),   # a material for each slice: the globe in plywood, slice by slice in ten materials
    "splayed": (VIEW43, 1100, 18),    # a splayed plaque: the Beetle, its slices leaning out more and more, then built up on its plate and ribs
    "splayed_tank": (VIEW43, 1100, 18),   # the Sherman built up: the plate, its ribs, slice by slice, then once round it
    "fold": (VIEW43, 1100, 20),       # folded panels printed: the lamp shade folding up from its flat net, and back
    "axes": (VIEW43, 1100, 18),       # radial with an axis per lobe: the dumbbell, its neck plane moved and tilted
    "lobes": (FULL, 1200, 16),        # the plane between two lobes selected, its sliders in frame
    "square": (FULL, 1200, 16),       # a cube 8° off square, then the Model tab's square it up button
    "spacing": (FULL, 1200, 16),      # the spacing graph in the form: ticked on, a shape picked, a point dragged, follow the model
    "labels_beside": (FULL, 1600, 16),   # the cut sheet: names on the parts, then on the waste beside them
    "rings": (VIEW43, 1100, 18),      # stacked ring slices: the head solid, as rings, a wider wall, pieces 150 mm at most
    "rings_light": (VIEW43, 1100, 18),   # the vase as ring slices with a gap, the LED inside: the light comes out between the layers
    "rings_light_tube": (VIEW43, 1100, 18),   # the same on the tube
    "radial_light": (VIEW3D, 1000, 20),  # the pear in radial slices, the LED moved up and down inside it while the view turns
    "bands": (VIEW43, 1100, 18),      # the band lattice on the sphere: 4 a family, then 2, 4 x 4 x 3, and 4 again
    "bands_build": (VIEW3D, 1000, 20),   # the 4 x 4 x 4 lattice built up in the order its pieces go in, then pulled apart
    "sphere_lattice": (VIEW3D, 1000, 20),   # the example of the band lattice guide: the model turning, its pieces going in, the sheet
    "vase_rings": (VIEW3D, 1000, 20),   # the example of the ring slices: the vase turning, its rings going in, the sheet
    "light": (VIEW43, 1100, 20),      # the lamp folds up from its flat net, the light tick, one turn round it in its room
    "light_build": (VIEW3D, 1000, 20),   # the radial bowl lit by its LED: parts go in one by one, then the slicing changes
    "lamps": (SQUARE, 1200, 24),      # the five lamps of 0.5.0, a full turn each in their lit room (also the Reddit post's clip)
    "light_move": (FULL, 1200, 16),   # the move-a-light tool: up its arrow, across, back
    "branches": (FULL, 1200, 8),      # the curve guide: the horse as it opens, two branches clicked away, then added again with a click
    "mask": (VIEW, 1200, 16),         # folded: the lion head, a seam round its face, the back selected and removed, turned to the front
}

POSTER = {"splayed": 60, "splayed_tank": 100, "slice_materials": 125,
          "spacing": 54,             # the frame a clip's poster is, where the first one does not show its subject (the graph opens at frame 8)
          "mask": 104,
          "labels_beside": 40,       # every name beside its part
          "branches": 92,            # the last frame: every branch back, 0 errors
          "light": 110,              # lit, in its room (frames 0-74 are the net folding up)
          "radial_light": 40,        # the light low in the pear, the pattern fanning on the floor
          "light_build": 50,         # all parts in, the pattern complete
          "light_move": 34,          # the light near the top of its arrow
          "rings": 44,               # the stack as rings, wall 8 mm (frames 0-29 are the solid slices)
          "bands_build": 44,         # the lattice two thirds built (frame 0 is its first band alone)
          "sphere_lattice": 29,      # the finished model, last frame of the turn (the pieces go in after it)
          "vase_rings": 29,
          "pattern": 172}            # the wall as slices in the pop-up, the depth slider at its far value (frame 0 is an empty tile)


def px(crop):
    return tuple(v * S for v in crop)


def save(img, path, width):
    if img.width != width:
        img = img.resize((width, round(img.height * width / img.width)), Image.LANCZOS)
    img = img.convert("RGB")
    if path.suffix == ".png":
        img.save(path, optimize=True)
    else:
        img.save(path, quality=90, optimize=True, subsampling=0)
    return path


for name, (crop, width) in STILLS.items():
    src = SRC / f"{name}.png"
    if not src.exists():
        print("missing", src.name); continue
    im = Image.open(src)
    im = im.crop(px(crop)) if crop else im
    p = save(im, OUT / f"{name}.jpg", width)
    print(f"{p.name:18s} {im.width}x{im.height} -> {p.stat().st_size // 1024} KB")

for src in sorted(SRC.glob("joint_*.png")):    # captured around the panel: fit it on the canvas, sheet colour around
    im = Image.open(src).convert("RGB")
    k = min(JOINT[0] / im.width, JOINT[1] / im.height)
    im = im.resize((round(im.width * k), round(im.height * k)), Image.LANCZOS)
    canvas = Image.new("RGB", JOINT, (0x1d, 0x1f, 0x24))
    canvas.paste(im, ((JOINT[0] - im.width) // 2, (JOINT[1] - im.height) // 2))
    p = save(canvas, OUT / f"{src.stem}.png", JOINT[0])
    print(f"{p.name:18s} -> {p.stat().st_size // 1024} KB")

ffmpeg = shutil.which("ffmpeg")
for name, (crop, width, fps) in CLIPS.items():
    frames = sorted((SRC / name).glob("*.png"))
    if not frames:
        print("missing clip", name); continue
    tmp = SRC / f"{name}_crop"; tmp.mkdir(exist_ok=True)
    for i, f in enumerate(frames):
        im = Image.open(f).crop(px(crop))
        w = width - width % 2
        im = im.resize((w, (round(im.height * w / im.width)) // 2 * 2), Image.LANCZOS)
        im.convert("RGB").save(tmp / f"{i:03d}.png")
    save(Image.open(tmp / f"{POSTER.get(name, 0):03d}.png"), OUT / f"{name}_poster.jpg", width)
    if not ffmpeg:
        print("no ffmpeg, skipping", name); continue
    out = OUT / f"{name}.mp4"                     # the page plays mp4 only (h264 plays everywhere)
    cmd = [ffmpeg, "-y", "-loglevel", "error", "-framerate", str(fps), "-i", str(tmp / "%03d.png"),
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "23", "-movflags", "+faststart", str(out)]
    subprocess.run(cmd, check=True)
    print(f"{out.name:18s} {len(frames)} frames -> {out.stat().st_size // 1024} KB")
    shutil.rmtree(tmp, ignore_errors=True)
print("total media:", sum(f.stat().st_size for f in OUT.iterdir()) // 1024, "KB")
