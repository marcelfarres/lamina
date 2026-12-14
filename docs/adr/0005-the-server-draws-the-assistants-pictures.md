# 5. The server draws the assistant's pictures, and numbers come with them

Date: 2026-12-13

## Context

AI assistants are weak at 3D when they get one free camera view. The 3D view of the page is three.js, in the
browser. The server has no renderer in its dependencies.

## Decision

The server draws the pictures itself, with numpy and Pillow, which Lamina already has (owner, 2026-12-13). A screenshot
of the tab's own 3D view can come later: it shows the camera the person chose, but it needs the tab open.

- Fixed, named views: iso, front, right and top, at one scale, in one picture. The picture says its frame (model
  frame, mm, Z up) and the model's size.
- Each part has its label. A label that would cover another is left out, and the picture says how many.
- To ask about some parts, the assistant highlights them: they are in colour and on top, the other parts are grey.
- Never meaning by colour alone: labels, outlines, an axis triad with letters, a scale bar, height ticks.
- Every picture comes with the same facts as numbers: each part's bounding box, plane, size and the parts it crosses.

## Consequences

- A prototype drew four views of the bunny (radial, 28 parts) in 0.8 s.
- In a blind test, an assistant with only the pictures answered six position questions of seven correctly and missed
  one size by 8 %. Sizes come from the numbers, not from the pictures.
- The drawing sorts triangles by depth (painter's algorithm). Parts that cross can show a small wrong area. A depth
  buffer is the fix if a picture misleads.
