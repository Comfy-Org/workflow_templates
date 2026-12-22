# Template thumbnails

Use this guide for the thumbnail step in a new template or for standalone cover work.
For an audit, run the thumbnail validator and report missing primary files, missing
second images and orphaned files. Only change assets when asked to fix them.

## Choose the source

Prefer the workflow's actual output. Review the first frame and motion at card size
with room for corner badges. Keep the input, generated output and cover distinct.

- [Multi-reference video](reference-video-cover.md) shows 2–6 input images feeding
  one result. Use it for character sheets, sets, props and storyboards, or any
  image references that guide the same generated clip.
- [Layered SVG](layered-svg-cover.md) includes the Nano Banana prompt, group checks,
  and a script for an exploded PNG and a looping WebP.
- [Exploded PNG layers](#exploded-png-layers) animates actual raster layers from
  a separation workflow with their original placement.
- [3D covers](3d-covers.md) covers synchronized motion transfer, skeleton overlays,
  and a texture-to-wireframe comparison using the exported GLB.

## Add or replace a cover

Find the entry in `templates/index.json`. Use its exact `name` for the filename.
Place covers beside the workflow in `templates/`. For stills, start around WebP quality 65.
For video, use the animated cover settings below.
Existing PNG and JPEG files may use their original format. When changing
formats, check `mediaSubtype` and remove obsolete files for this entry.

| `thumbnailVariant` | WebP files | Behavior |
|---|---|---|
| Unset | `{name}-1.webp` | Single still or self-contained animation |
| `hoverZoom` or `zoomHover` | `{name}-1.webp` | Zoom on hover |
| `compareSlider` | `{name}-1.webp`, `{name}-2.webp` | Before/after slider |
| `hoverDissolve` | `{name}-1.webp`, `{name}-2.webp` | Crossfade on hover |

For a direct replacement, keep the filename and existing variant. If switching to a
single animation, remove the dual variant and its unused second file. Sync locale
indexes when metadata changes. Check any separate `thumbnail` paths before replacing
static previews. Leave workflow settings alone for cover-only work.

Check the template's owner in `bundles.json` against `scripts/data/version_policy.json`.
Keep active assignments. For a replacement in a frozen bundle, move the template ID
to `recommended_asset_bundle` (currently `media-assets-04`) exactly once so the new
cover ships with the next release. Run `python3 scripts/sync/sync_frozen_inventory.py`
before bundle sync. Verify that the manifest points to the new bundle for all of the
template's media. For an intentional legacy wheel release, follow the
[frozen bundle policy](../../../../scripts/docs/frozen_bundles.md#intentional-frozen-media-release).

The Astro site's `pnpm run generate:previews` command generates workflow graph images.
Keep template covers out of `site/`.

## Exploded PNG layers

Use [render_layer_cover.cjs](../scripts/render_layer_cover.cjs) for an image
decomposition demo. The loop opens on the input, spreads the stack in depth,
arranges the crops in a grid and returns to the input. It renders locally from
one completed run. No API key or new generation is needed.

1. Keep the original poster outside the layer directory. Put only the full
   background and that run's transparent PNGs in the directory, in natural
   filename order from back to front (`00-background.png`, `01-splash.png`, …).
2. Save the **unedited** Create Layered Image output's `compositor_bboxes`
   array as `layout.json`. For example, to extract it from a saved ComfyUI
   history response, use
   `jq -e --arg id "$prompt_id" --arg node "$node_id" '.[$id].outputs[$node].compositor_bboxes | arrays' history.json > layout.json`.
   Keep history private. Each box gives the PNG's top-left x/y and width/height
   in canvas pixels. If only offsets are available, the equivalent two-layer
   format is `{"canvas":[1200,1500],"offsets":[[0,0],[240,300]]}`.
3. Use Node 22, FFmpeg with libx264 and img2webp (macOS `brew install ffmpeg webp`).
   Install the canvas dependency outside the workspace dependency tree.

```bash
skill=.claude/skills/managing-templates
deps=scripts/.output/layer-cover-deps
mkdir -p "$deps"
npm install --prefix "$deps" --no-save @napi-rs/canvas@1.2.1
export NODE_PATH="$PWD/$deps/node_modules"
node "$skill/scripts/render_layer_cover.cjs" \
  --source poster.png --layers layers --layout layout.json \
  --title "Layer separation" --prefix scripts/.output/covers/poster --preview
```

Inspect the source, stack, grid and return PNGs. Check the order of similarly
sized objects and verify that the headline stays readable. Remove `--preview`
to export a silent 1080×1080 60 fps MP4 and a looping 480×480 `poster-1.webp`
from the same 6.8-second sequence. Copy the approved WebP using the template ID.

The default grid adapts to the number of PNGs, including the background.
For art direction, pass `--grid path/to/grid.json`. Each optional `slots`
entry is `[centerX, centerY, width, height]` on the 1080-square stage in PNG
order. Supply one per PNG, keeping y bounds within 100–980. Use `{"dark":[1]}`
to give light lettering at zero-based index 1 a dark backing in the automatic
grid. The [18-layer example](../assets/layer-grid-18.json) puts the product
at index 2 in the center and the headline at index 17 across the top.

Run `node --test "$skill/scripts/test_render_layer_cover.cjs"` with the same
`NODE_PATH` after renderer changes.

## Single animated comparison

Use [render_video_comparison.py](../scripts/render_video_comparison.py) when the
edit follows the same shot and the change should be visible without dragging.
Examples include character swaps, wardrobe edits, relighting and video restoration.
For an interactive slider, use the two-file export below. For a continuation,
use the [extension timeline](video-extend-cover.md).

Start with aligned source and result videos. Use the same first frame in time,
camera framing and playback speed. Trim both to the same 1–30 second interval.
The script checks frame counts after resampling. Check motion alignment visually.
It cannot correct a delayed start or different camera path.

Run from the repository root with FFmpeg (libx264), cwebp, webpmux and Pillow.
On macOS, `brew install ffmpeg webp` supplies the media tools. Use Python with
Pillow installed or run the following with uv.

```bash
script=.claude/skills/managing-templates/scripts/render_video_comparison.py
uv run --no-project --with pillow python "$script" \
  input/h3_dune_turn.mp4 output/video_minimax_h3_character_swap.mp4 \
  --prefix scripts/.output/covers/character_swap --focus-x 0.55 --end-x 0.51
```

The preset opens with synchronized panes (source left, result right), expands
the source, wipes across the same frame to reveal the edit, then returns to
both panes. Timing scales with clip length. The example writes a silent
`character_swap.mp4` for review and one looping `character_swap-1.webp` for the card.
Both use the same composite frames. The WebP encoder checks opaque full frames,
disabled blending and playback timing.

| Option | Default | Use |
| --- | --- | --- |
| `--size` | 480 | Square side in pixels, multiple of 4. Stay within the shorter source edge. |
| `--focus-x`, `--end-x` | 0.5, same as start | Horizontal subject center from 0 (left) to 1 (right). Both clips follow the same pan. |
| `--focus-y` | 0.5 | Vertical center for portrait footage, 0 (top) to 1 (bottom). |
| `--fps` | 12 | WebP frame rate. MP4 uses twice this rate. |
| `--quality` | 80 | WebP quality. Try a smaller square or 10 fps first if the file is large. |
| `--force` | off | Replace an existing preview pair. |

Review the opening, wipe, final split and loop at card size. Keep the subject
inside the middle half of the square so both panes show it. Report file size
with the preview. For trials, leave the catalog untouched. To publish an approved
single cover, follow [Add or replace a cover](#add-or-replace-a-cover) with
`thumbnailVariant` unset. Keep the workflow's original output video intact.

## Animated covers from video

Use [render_video_cover.py](../scripts/render_video_cover.py) for short opaque clips.
Start with the original video. Re-encoding an existing WebP preserves its defects.
Run from the repository root with Python 3, FFmpeg and the WebP tools
(`cwebp`, `webpmux`). On macOS, install them with `brew install ffmpeg webp`.

```bash
script=.claude/skills/managing-templates/scripts/render_video_cover.py
python3 "$script" output/example.mp4 --prefix scripts/.output/covers/example
python3 "$script" input/h3_dune_turn.mp4 \
  --after output/video_minimax_h3_character_swap.mp4 \
  --prefix scripts/.output/covers/video_minimax_h3_character_swap
```

The first command writes `example-1.webp`. The second writes a synchronized pair
with the input on the left (`-1`) and output on the right (`-2`). Align the clips
first. The script checks dimensions and sampled frame counts before publishing
either file. Review the results, then copy the approved files into `templates/`.
Use `--force` only to replace an existing export.

- Start with `--max-side 720 --fps 12 --quality 80` for short clips. Preserve the
  aspect ratio and avoid upscaling. Use `--max-side 0` for source dimensions.
  The script samples RGB frames, encodes each with `cwebp -sharp_yuv -q 80 -m 5`
  and uses `webpmux` with blending disabled. Every frame replaces the full canvas.
  This avoids stale patches from transparent frame updates on moving gradients.
- Quality is a 0–100 encoder setting. File size depends on the content.
  The reported percentage is WebP bytes divided by
  `width × height × 3 × sampled frames`. The two H3 covers at 720×400 and
  62 frames took 665 and 703 kB (1.24% and 1.31% of raw RGB).
  Check the combined size of both files before committing.
  Animated WebP may exceed the source MP4 size.
- For a smaller file, try `--max-side 576` or
  `--fps 10`. For visible artifacts, try `--quality 85` and compare at card size.
  For an unscaled reference, use `--lossless` in place of
  `--quality` to preserve sampled RGB pixels. Source defects can still show.
- Inspect the decoded animation at card size and full resolution. Check moving
  skies, gradients, hair and fabric midway through playback and at the loop.
  For pairs, confirm the motion stays aligned on both sides of the slider.

## Validate from the repository root

```bash
python3 scripts/validate/validate_thumbnails.py
python3 scripts/validate/validate_templates.py
npm run sync
```

Run validation and sync after the template entry and assets are in place. The sync
target includes `scripts/sync/sync_bundles.py`. Inspect the diff for unrelated changes.
