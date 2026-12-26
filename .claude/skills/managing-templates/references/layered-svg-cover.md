# Nano Banana 3 layered SVG cover

Show the editable artwork first, separate its actual layers in depth, then let them
settle back into the original composition. The cover illustrates the file structure.
The workflow itself produces an SVG and a PNG.

## Prepare the source

Use an existing exported SVG when available. The working example is
`output/api_nano_banana_pro_3_svg_layering.svg`. Rendering the cover is offline.
Generating a new source with `GeminiNanoBanana3SVG` spends partner credits.

For a new example, choose a square design with distinct silhouettes and three to five
visual elements. Feed the assembled artwork to Load Image. Keep the perspective,
drop shadows and separated sheets for the preview. Adapt this prompt to the subject.

> Recreate the botanical print faithfully as clean editable native SVG paths with
> flat solid fills. Use four separate top-level groups with descriptive IDs in
> back-to-front order — background (ivory), sun (complete burnt orange circle),
> monstera (leaf with cutouts and veins), strelitzia (flower with stem and navy
> accents). Preserve proportions, smooth curves and the reference colors. No
> raster images, texture, gradients or text.

Inspect the **Save SVG** output. Toggle each group in a vector editor. A background
shape hidden by a foreground object should still be complete when separated.
Keep the matching **Save Image** render for comparison. If the subject changes,
update the prompt, input links, both widget representations and index references.

## Render from the repository root

Use Python Playwright with Chromium or installed Google Chrome, plus `img2webp`
from the WebP tools. The example uses uv. With Playwright already installed,
plain Python works too.

```bash
skill=.claude/skills/managing-templates
name=api_nano_banana_pro_3_svg_layering
out=scripts/.output/svg-cover-test
uv run --no-project --with playwright python "$skill/scripts/render_layered_svg.py" \
  "output/$name.svg" "$out"
webpmux -info "$out/layers.webp"
```

The script reads the original viewBox and top-level groups in document order.
Each group becomes an isolated SVG image with its own copy of shared definitions
and styles. It skips metadata and rejects embedded images, ungrouped shapes and
missing or duplicate group IDs. For a nested export, regroup a working copy by
visual purpose. Preserve transforms, masks and clip paths. Avoid splitting every
path into a separate card.

The camera tilts 58° and rotates −32° as the stack spreads. The animation holds
both endpoints and reverses smoothly over about four seconds. Repeated still
frames may be merged by the encoder. Check the loop duration and both poses.

- `assembled.png` — compare with the source for lost shapes, text or clipping.
- `layers.png` — inspect the exploded stack at card size. Adjust spacing or tilt
  if artwork overlaps too much. The ivory sheets and shadows belong to the preview.
- `layers.webp` — 480 × 480 animated cover with infinite looping.

## Publish the selected files

After visual review, copy the WebP to `templates/{name}-1.webp`. For the botanical
example the index also points to `thumbnail/{name}.png`, which takes the exploded
PNG. Check the actual index before adding a static file to another template.
A self-contained animation uses the default single-thumbnail variant.
Keep the editable SVG and model PNG under `output/`. Keep test frames and renders
in `scripts/.output/`. Follow the parent skill's validation and sync steps.
