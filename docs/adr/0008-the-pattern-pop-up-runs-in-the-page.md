# 8. The pattern pop-up runs in the page

Date: 2026-12-21

## Context

A wall relief can start from a pattern and not from a 3D model. Marcel's pattern generator (reaction-diffusion patterns
on a seamless tile, shaped by hand) was a separate Python app with a server. He asked for it in Lamina as a pop-up, and
for it to work in the browser-only build.

Three designs were possible:

1. The server grows the pattern. The browser-only build cannot use it.
2. The page grows it on the graphics card (WebGL). It is fast, but it fails on computers without one.
3. The page grows it in plain JavaScript on typed arrays.

## Decision

The pop-up is page-only JavaScript on typed arrays (design 3), in one module, `lamina3d/web/static/js/pattern.js`. Measured on
the real page, a 192 px tile takes 850 to 1600 steps per second. Growth on screen needs about 480.

- The pop-up writes a closed solid as an STL file and gives it to the upload box. A pattern enters as every model does.
- The solid stands upright: its back at y = 0, the relief toward -y, +z up. It opens in Plaque, held by rails.
- The pattern (the tile, the shapes, the image, the settings) is a `pattern` key of the project file. It is not a
  slicing setting: it stays out of the slice request and out of the undo steps.
- A project file can come from a stranger. Each number is held to the limits of its control, and only pictures inside
  the file load.

## Consequences

- The server and the Python core do not change. `lamina3d/core/pattern.py` makes the example model only.
- The engine exists twice: here and in Marcel's generator. A new preset there is copied by hand.
- The project file inside an export zip has no pattern: the server builds that file. A saved project has it.
