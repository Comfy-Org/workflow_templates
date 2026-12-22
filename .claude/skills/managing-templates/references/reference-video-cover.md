# Multi-reference video covers

Use this layout when several images guide one video. The first frame shows the
result above a fan of reference cards connected by an arrow. During playback,
the cards shrink and the active reference lights up. The last frame returns to
the poster. For a source video and its edit, use the
[comparison layout](thumbnails.md#single-animated-comparison).

Use the actual input images and the clean output video. The
[renderer](../scripts/render_reference_cover.cjs) runs locally and makes no
generation requests. It produces a square cover even for portrait sources.

## Run the included example

From the repository root, use Node 22, Python 3, FFmpeg with libx264, ffprobe,
cwebp and webpmux. On macOS, install the media tools with
`brew install ffmpeg webp`. The canvas dependency is shared with the PNG layer
renderer and stays in an ignored folder.

```bash
skill=.claude/skills/managing-templates
deps=scripts/.output/layer-cover-deps
mkdir -p "$deps"
npm install --prefix "$deps" --no-save @napi-rs/canvas@1.2.1
export NODE_PATH="$PWD/$deps/node_modules"
script="$skill/scripts/render_reference_cover.cjs"
example="$skill/assets/reference-cover-mouse.json"
prefix=scripts/.output/covers/mouse

node "$script" --config "$example" --prefix "$prefix" --preview
node "$script" --config "$example" --prefix "$prefix"
```

The [mouse example](../assets/reference-cover-mouse.json) uses the actual five
inputs. It isolates the front view on the character sheet, keeps the whole
mousetrap visible and follows the mouse from a hole on the left to the cheese
on the right.

- `--preview` writes `-poster.png` and `-playing.png` at the midpoint of playback.
  Inspect both at card size before encoding.
- Full export writes a 1080×1080, 24 fps review MP4 and a silent looping
  `-1.webp`. The MP4 keeps source audio in sync with playback. Use `--mute`
  to drop it. The [WebP encoder](../scripts/render_video_cover.py) checks
  full-frame replacement, duration and frame count.
- Use `--force` to replace previous exports. Keep the prefix separate from
  the source files. Only copy the approved WebP to `templates/<id>-1.webp`.
  Keep the original workflow output video and leave `thumbnailVariant` unset.

## Start with new media

Pass 2–6 stills in left-to-right order. Without a timeline the highlight visits
each card for an equal share of the clip. It does not detect scene changes.

```bash
node "$script" --video result.mp4 --ref character.png --ref room.jpg \
  --ref object.png --prefix scripts/.output/covers/example --preview
```

For precise timing, save a JSON file beside the media and pass it with
`--config` instead of `--video` and `--ref`. Paths inside JSON resolve relative
to that file. CLI paths and the output prefix resolve from the working directory.

```json
{
  "video": "result.mp4",
  "duration": 6,
  "poster": 4.5,
  "accent": "#FFD76A",
  "refs": [
    { "file": "character.png", "crop": [0, 0, 0.33, 1], "fit": "contain" },
    { "file": "room.jpg", "focus": [0.25, 0.55] },
    { "file": "object.png", "weight": 1.25, "fit": "contain" }
  ],
  "focus": [[0, 0.25, 0.5], [3, 0.7, 0.5]],
  "highlights": [[0, 2], [1, 1], [3, 3], [5.5, 0]]
}
```

## Adjust the layout

All times are seconds. Only `start` refers to the original video. Measure
poster, focus and highlight times from the start of the selected excerpt,
excluding the intro. List keyframes in strictly increasing time order.

| Setting | Default | Effect |
| --- | --- | --- |
| `start`, `duration` | 0, up to 30 s remaining | Extract 0.5–30 seconds. Trim long clips to the most legible action. |
| `poster` | 80% of excerpt | Select a clear result frame at least 1/24 s before the end. |
| `intro`, `outro` | 2, 0.5 | Allow 1–5 s for the fan and 0.25–3 s to return to the poster. |
| `accent` | `#e1fc65` | Six-digit hex color for the arrow, dots, progress and highlight. |
| `focus` | centered | Each `[time, x, y]` guides the video crop. The camera eases between points. Use adjacent frames for hard cuts. |
| `highlights` | equal turns | Each `[time, card]` selects a card starting at 1. Use 0 to clear the highlight. |
| `webpSize`, `webpFps`, `quality` | 480, 10, 82 | Integer side length (240–1080 px), frame rate (4–24) and quality (1–100). |

Each reference may be a path or an object with a `file` and these options.
Coordinates run from 0 to 1 starting at the top left.

- `crop` selects `[left, top, width, height]` before fitting. Use it to isolate
  a view or a storyboard panel.
- `fit` defaults to `cover`. Set `focus` to `[x, y]` inside the crop and `zoom`
  to 1–5 for a closer view. For a complete silhouette, use `contain` and
  optionally set `matte` to a six-digit hex background color.
- `weight` controls relative card width (0.5–2, default 1). If a card falls
  below 90 px, bring the weights closer together or show fewer references.

Check that faces and small props survive the square crop and that every
highlight matches the shot. Reduce WebP size or fps before lowering quality.
Run `node --test "$skill/scripts/test_render_reference_cover.cjs"` to verify
the renderer after changes.
