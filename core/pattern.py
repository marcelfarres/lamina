"""Patterns: a relief made in the app, not from a file. A pattern is a height field, in mm above a flat back, over
a rectangle: `field` makes one from settings, `relief` from a drawn pattern. `solid` closes it into a model that lies on z = 0 with its relief toward +z, which a technique then
slices like any uploaded model (a plaque with `back` = -z stands its slices on that flat back)."""
import numpy as np
import trimesh
from scipy.ndimage import gaussian_filter, map_coordinates

KINDS = ("dunes", "waves", "ripples")


def _smooth(nx, ny, cell, scale, rng):
    """Smooth noise, 0 to 1, with bumps about `scale` mm across: white noise with only its long waves kept. It repeats
    across the rectangle's edges, so the left edge meets the right one."""
    kx, ky = np.fft.rfftfreq(nx, cell), np.fft.fftfreq(ny, cell)
    k2 = kx[None, :] ** 2 + ky[:, None] ** 2
    spec = np.exp(-k2 * scale ** 2 + 2j * np.pi * rng.random(k2.shape))
    spec[0, 0] = 0
    f = np.fft.irfft2(spec, s=(ny, nx))
    return (f - f.min()) / np.ptp(f)


def field(kind, width, height, depth, base=0.0, scale=100.0, angle=0.0, seed=0, cells=240):
    """The heights (mm) of pattern `kind` on a `width` x `height` rectangle, as rows from y = 0 up: `base` at the
    lowest point, `base` + `depth` at the highest. `scale` = the size of one bump or the distance between two crests,
    `angle` = the direction the waves travel (deg from x), `cells` = grid cells along the longer side."""
    if kind not in KINDS:
        raise ValueError(f"unknown pattern {kind}; choose from {', '.join(KINDS)}")
    cell = max(width, height) / cells
    nx, ny = max(2, round(width / cell) + 1), max(2, round(height / cell) + 1)
    x, y = np.meshgrid(np.linspace(0, width, nx), np.linspace(0, height, ny))
    rng = np.random.default_rng(seed)
    if kind == "dunes":
        u = _smooth(nx, ny, cell, scale, rng)
    elif kind == "waves":                               # straight crests, pushed about by a slow noise so they flow
        a = np.radians(angle)
        warp = _smooth(nx, ny, cell, 2.5 * scale, rng) - 0.5
        u = 0.5 + 0.5 * np.sin(2 * np.pi * ((x * np.cos(a) + y * np.sin(a)) / scale + 1.5 * warp))
    else:                                               # ripples: rings round two drops, somewhere on the rectangle
        drops = rng.random((2, 2)) * [width, height]
        u = sum(np.cos(2 * np.pi * np.hypot(x - cx, y - cy) / scale) for cx, cy in drops)
        u = (u - u.min()) / np.ptp(u)
    return base + depth * u


def relief(ink, width, height, depth, base=0.0, tile=0.0, transition=0.0, cells=240):
    """The heights (mm) of a drawn pattern on a `width` x `height` rectangle, as rows from y = 0 up. `ink` = the
    pattern as rows from its top, 0 (paper) to 1 (ink): ink stands `depth` proud of the paper. One repeat is `tile` mm
    wide (0 = as wide as the rectangle's longer side), and a pattern that wraps at its edges repeats without a seam.
    `transition` = the width of the slope between paper and ink (mm): 0 keeps the pattern's own shades, more makes ink
    and paper two flat levels with a slope that wide between them."""
    cell = max(width, height) / cells
    nx, ny = max(2, round(width / cell) + 1), max(2, round(height / cell) + 1)
    x, y = np.meshgrid(np.linspace(0, width, nx), np.linspace(0, height, ny))
    px = ink.shape[1] / (tile or max(width, height))                    # pattern pixels per mm
    u = map_coordinates(np.asarray(ink, float), [(height - y) * px, x * px], order=1, mode="grid-wrap")
    if transition > 0:                                                  # 2.56 sigma = an edge's rise from 10 % to 90 %
        u = gaussian_filter((u > 0.5).astype(float), transition / cell / 2.56, mode="nearest")
    return base + depth * u


def solid(h, width, height):
    """The height field `h` (rows from y = 0 up, mm) as a closed solid: the relief on top, a flat back on z = 0, four
    straight sides."""
    ny, nx = h.shape
    x, y = np.meshgrid(np.linspace(0, width, nx), np.linspace(0, height, ny))
    top = np.column_stack([x.ravel(), y.ravel(), h.ravel()])
    i = np.arange(ny * nx).reshape(ny, nx)
    a, b, c, d = i[:-1, :-1].ravel(), i[:-1, 1:].ravel(), i[1:, 1:].ravel(), i[1:, :-1].ravel()
    ring = np.concatenate([i[0, :-1], i[:-1, -1], i[-1, :0:-1], i[:0:-1, 0]])       # the rim, counter-clockwise from above
    foot = top[ring] * [1, 1, 0]
    n, m = len(top), len(ring)
    r, r1 = np.arange(m), np.roll(np.arange(m), -1)
    faces = np.concatenate([
        np.column_stack([a, b, c]), np.column_stack([a, c, d]),                        # the relief, facing up
        np.column_stack([ring[r], n + r, n + r1]), np.column_stack([ring[r], n + r1, ring[r1]]),   # the sides, facing out
        np.column_stack([np.full(m, n + m), n + r1, n + r]),                           # the back, facing down: a fan
    ])
    return trimesh.Trimesh(np.vstack([top, foot, [[width / 2, height / 2, 0]]]), faces, process=False)
