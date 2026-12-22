# 7. Wall rails are a hold of Plaque

Date: 2026-12-21

## Context

A wall relief can be made of upright slices that hang on rails screwed to a wall. The slices are the slices of a
parallel plaque: the model is cut off at a flat plane, and each slice stands square to that plane. Only the part that
holds them is different. A plaque has a back plate with teeth. A wall relief has rails with hooks, and no plate.

Two designs were possible:

1. A new technique for the wall relief.
2. A `hold` setting inside Plaque: `plate` or `rails`.

## Decision

Wall rails are a hold of Plaque (design 2). Marcel agreed on 2026-12-21.

- `hold = rails` is for the parallel layout with upright slices. Other layouts get an error with a fix.
- A wall rail is a part of group `W`, as the plate is. A notch is a cut in the slice, and a link between the slice and
  the rail, as a tooth is. The checks, the build order and the handling of floating pieces need no change.
- The rail's material thickness is `plate_thickness`.
- A rail longer than the sheet is made in pieces that end between two slices. Each piece has its own screws. The
  pieces of one rail carry a link to each other, because the wall joins them.
- `slab` moves the wall plane back, behind the model. `sink` keeps its meaning.

## Consequences

- All of Plaque's slicing, spacing and floating-piece settings work for a wall relief.
- The plate's shape settings and the teeth settings do nothing with rails. The page hides them.
- "Rail" has two uses. The low first family of a crossed plaque is a hidden rail in the guide. The glossary term for
  the new part is *wall rail*.
- The core does not know the density of the material. It gives no weight of the wall and no load on each screw.
