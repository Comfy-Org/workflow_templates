# Grid sheet → animation, and alpha from a flat key colour

For graphs that get a NxM sprite sheet back from an image model and must ship a looping animation (emoji, sticker,
icon set) with transparency. Every node below is core; confirm the names against a live `/object_info` first.

## Slicing a sheet: two nodes, not one per cell

- **Normalise before slicing.** `Image Scale` the sheet to an exact multiple of the grid (`2048x1152` → 512x576 cells
  on a 4x2), otherwise the tile maths depends on whatever resolution the model happened to return.
- `Split Image into List of Tiles` (`SplitImageToTileList`, `tile_width` / `tile_height` / `overlap`) emits an **IMAGE
  list** in reading order (left→right, then top→bottom). With `overlap: 0` the stride equals the tile size, so an
  exact grid yields exactly N tiles; edge tiles are clamped, never dropped.
- **A list is not a batch.** A save node fed a list writes **one file per item** — N stills, not an animation.
  Insert `Rebatch Images` (`RebatchImages`, `batch_size = N`) to get a real batch; the same save then writes one
  animated file with N frames (verified: 512x576 × 8 frames out of a single save).
- Do not build N `Crop Image` nodes plus a batch for this: `ImageCrop` is deprecated (`ImageCropV2` takes one
  `crop_region` dict widget instead of four ints), and the two tile nodes replace the whole fan-out.

## Alpha from a pseudo-flat background

- `Join Image with Alpha` computes `alpha = 1 - mask`: **mask 1 means transparent**. `Remove Background` (BiRefNet)
  returns 1 for the *subject*, so the matte must pass through `Invert Mask` first or every frame comes out
  inside-out — background opaque, character punched out.
- `Convert Image Color to Mask` (`ImageColorToMask`) is a chroma key in name only: it matches `==` exactly, with no
  tolerance. Generated "flat" magenta measures about `(254,1,252)` with ±5 noise (sampled: 0.1 % exact hits), so a
  colour key leaves the background fully opaque. Do not ship a colour key on generated art.
- The coloured rim around a keyed sprite has two independent causes, both fixable in core:
  1. downscaling to final size with `lanczos` mixes background colour into the rim → use `nearest-exact` (also keeps
     pixel art crisp);
  2. the model's matte is soft along the silhouette → `Threshold Mask` (0.5), then `Grow Mask` with `expand: -1`,
     then `Invert Mask`, then `Join Image with Alpha`.
- Verify numerically, not by eye: composite frame 0 over a checkerboard, assert corner alpha == 0, and count pixels
  that are still background-coloured with `alpha > 0` (expect 0). Full artifact check: `im.n_frames == N`,
  `im.size == (128,128)`, `min(alpha) == 0`, corner alpha 0, centre alpha 255.

## Cost shape

One sheet per expression means one API call per expression, so a "pack of eight" graph is eight paid calls. Prefer
one card plus a picker (`references/subgraphs.md` §Offering N variants) and let the user copy the card when they
really want several in one run.
