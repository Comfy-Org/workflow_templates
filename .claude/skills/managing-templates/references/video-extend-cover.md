# Video extension covers

Use the [timeline renderer](../scripts/render_video_extend.py) when a workflow adds
footage after the last frame. Use a distinct original clip with an unfinished action
and a visible payoff in the continuation. Keep the subject near the center for the
square crop. Review the full loop at card size, including the transition.

## Render a preview

Run from the repository root with FFmpeg, ffprobe, libwebp's img2webp and Python
Playwright installed. The example uses local Chrome. Omit `--channel chrome` to
use Playwright's installed Chromium. Rendering is local and makes no model calls.

```bash
uv run --no-project --with playwright python \
  .claude/skills/managing-templates/scripts/render_video_extend.py \
  input/muse_peony_bud.mp4 \
  output/api_meta_muse_video_2_extend.mp4 \
  scripts/.output/peony-extend.webp --channel chrome
```

- Pass the original clip first and the actual generated continuation second.
  If the second file already includes the entire original at its start, add
  `--joined`. The renderer skips that prefix using the original video duration.
- The silent 400 × 400 WebP loops at 8 fps. Each half of the bar represents one
  phase. The playhead crosses the divider at the actual cut, even for unequal lengths.
  The labels show the original and added durations in seconds.
- Keep the full loop when it fits under 1 MB. Check with `wc -c < path/to/cover.webp`.
  For larger previews try `--quality 55` or `--preview-seconds 4`. The latter speeds up
  both phases proportionally while keeping the source durations on the labels.
  Use a fresh output path or pass `--force` to replace a previous preview.
- Check the first frame, both sides of the cut and the last frame. Ensure the bar
  clears the template badges and the added footage is easy to distinguish.
  Keep the original and generated video files intact. Ship only the reviewed loop
  as `templates/{name}-1.webp` with no `thumbnailVariant`. Follow the template
  validation and sync steps after replacing a cover.
