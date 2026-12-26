# Covers from 3D workflow results

Use the saved GLB as the source. Inspect the mesh, materials, skeleton, animation
clips and duration before rendering. Use the real clip timing and sample the full
motion to frame hands and feet. Check front, side and back views for intersections.

- **Meshy Video to Motion** — show the source video and animated character side by
  side on a shared timeline. Use a steady, single-person full-body clip. For a
  fresh example check the input library before selecting footage. Keep aspect
  ratios intact and trim the comparison to the shorter duration. Encode both
  views in one WebP so they stay synchronized.
- **Rodin Rigging** — start with a front-facing A-pose, visible hands and separated
  legs. Fitted clothes make joint movement easier to inspect. Follow the hips
  horizontally through a walk cycle. Show the shaded character first, then draw
  the actual shoulder, elbow, wrist, hip, knee and ankle positions from the
  animated skeleton. Repeat short clips to show both views.
- **Rodin Smart Low-Poly** — use one textured mesh and a second pass with flat
  shading and visible triangle edges. Wipe between them with a shared camera as
  the object turns slightly. Verify the exported triangle count before quoting it.

Render a square loop and inspect the first frame, motion extremes and seam at
thumbnail size. Leave room for corner labels. The streetwear and racing driver
examples use opaque blue-gray backgrounds. An animated WebP can advertise alpha
because of frame compression. Check the alpha extrema of every decoded composite
frame to distinguish real transparency from an opaque backdrop.

For a square MP4 preview, encode in a fresh frame directory. This uses FFmpeg
and the WebP tools even when FFmpeg lacks the libwebp_anim encoder.

```bash
out=scripts/.output/cover-render
mkdir -p "$out"
frames=$(mktemp -d "$out/frames.XXXXXX")
ffmpeg -v error -i "$out/preview.mp4" -vf 'fps=15,scale=480:480' "$frames/%04d.png"
img2webp -loop 0 -lossy -q 74 -d 67 "$frames"/*.png -o "$out/cover.webp"
webpmux -info "$out/cover.webp"
```

Follow the parent skill for file names and validation. When replacing a comparison
slider with a single animation, remove the variant and unused second thumbnail,
then synchronize the locale indexes.
