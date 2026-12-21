"""Render a looping Original → Extend video cover with a timed playhead."""

import argparse
import base64
import shutil
import subprocess
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

FPS = 8
BAR = """
([frame, split, count, original, added]) => {
  const canvas = document.createElement("canvas");
  canvas.width = 800;
  canvas.height = 144;
  const ctx = canvas.getContext("2d");
  ctx.scale(2, 2);
  function box(x, y, w, h, r, color) {
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.roundRect(x, y, w, h, r);
    ctx.fill();
  }
  const mint = "#76ffc9", white = "#ffffff", extending = frame >= split;
  box(31, 4, 338, 64, 16, "rgba(5,13,23,.85)");
  ctx.font = "bold 19px Helvetica Neue, Arial";
  ctx.textAlign = "center";
  ctx.fillStyle = extending ? "#a4a8ad" : white;
  ctx.fillText("Original  " + original + "s", 119, 32, 135);
  ctx.fillStyle = mint;
  ctx.fillText("Extend  +" + added + "s", 281, 32, 135);
  ctx.strokeStyle = mint;
  ctx.lineWidth = 2.5;
  ctx.beginPath();
  ctx.moveTo(190, 25);
  ctx.lineTo(209, 25);
  ctx.moveTo(202, 18);
  ctx.lineTo(209, 25);
  ctx.lineTo(202, 32);
  ctx.stroke();
  box(50, 46, 147, 6, 3, "#65717c");
  box(203, 46, 147, 6, 3, "#2e7566");
  // Each phase owns half the bar and runs for its actual playback duration.
  const x = extending ? 203 + (frame - split) / (count - split - 1) * 147
                      : 50 + frame / (split - 1) * 147;
  box(50, 46, Math.max(1, Math.min(x - 50, 147)), 6, 3, white);
  if (extending) box(203, 46, Math.max(1, x - 203), 6, 3, mint);
  box(x - 3, 41, 6, 16, 3, white);
  return canvas.toDataURL().split(",")[1];
}
"""


def duration(path):
    result = subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=duration", "-of", "csv=p=0", path,
    ])
    try:
        return float(result)
    except ValueError:
        raise SystemExit(f"Missing video duration in {path}. Remux to MP4 first.") from None


def render(args, tmp):
    original = duration(args.original)
    added = duration(args.result) - (original if args.joined else 0)
    speed = max(1.0, (original + added) / args.preview_seconds) if args.preview_seconds else 1.0
    split = round(original * FPS / speed)
    count = round((original + added) * FPS / speed)
    if min(split, count - split) < 2:
        raise SystemExit("Each phase needs at least two frames. Check the clips and --joined.")
    labels = [f"{round(t, 2):g}" for t in (original, added)]
    print(f"Original {labels[0]}s → Extend +{labels[1]}s, {split} + {count - split} frames")
    with sync_playwright() as pw:
        with pw.chromium.launch(channel=args.channel) as browser:
            page = browser.new_page()
            for i in range(count):
                data = page.evaluate(BAR, [i, split, count, *labels])
                (tmp / f"bar{i:05}.png").write_bytes(base64.b64decode(data))

    # Normalize each phase independently so a different input resolution or fps is safe.
    filters = []
    for i, frames in enumerate((split, count - split)):
        start = f"trim=start={original}," if i and args.joined else ""
        filters.append(
            f"[{i}:v]{start}setpts=(PTS-STARTPTS)/{speed},fps={FPS},"
            "scale=400:400:force_original_aspect_ratio=increase:flags=lanczos,"
            "crop=400:400,setsar=1,format=yuv420p,tpad=stop_mode=clone:stop=1,"
            f"trim=end_frame={frames}[v{i}]"
        )
    filters.extend([
        "[v0][v1]concat=n=2:v=1:a=0[base]",
        "[2:v]scale=400:72:flags=lanczos[labels]",
        "[base][labels]overlay=0:261:shortest=1",
    ])
    subprocess.run([
        "ffmpeg", "-v", "error", "-i", args.original, "-i", args.result,
        "-framerate", str(FPS), "-i", tmp / "bar%05d.png", "-filter_complex",
        ";".join(filters), "-an", "-r", str(FPS), tmp / "frame%05d.png",
    ], check=True)
    files = sorted(tmp.glob("frame*.png"))
    if len(files) != count:
        raise SystemExit(f"Expected {count} frames, got {len(files)}. Check video timestamps.")
    output = tmp / "cover.webp"
    subprocess.run([
        "img2webp", "-loop", "0", "-lossy", "-q", str(args.quality),
        "-d", str(1000 // FPS), *files, "-o", output,
    ], check=True)
    output.replace(args.output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("original", type=Path)
    parser.add_argument("result", type=Path, help="New footage only, unless --joined is set")
    parser.add_argument("output", type=Path, help="Destination .webp")
    parser.add_argument("--joined", action="store_true", help="Result starts with the original")
    parser.add_argument("--channel", help="Playwright browser channel, e.g. chrome")
    parser.add_argument(
        "--preview-seconds", type=float, help="Cap preview length, keeping source time labels"
    )
    parser.add_argument("--quality", type=int, default=62)
    parser.add_argument("--force", action="store_true", help="Replace an existing cover")
    args = parser.parse_args()
    if args.preview_seconds is not None and not args.preview_seconds > 0:
        parser.error("--preview-seconds must be positive.")
    for tool in ("ffmpeg", "ffprobe", "img2webp"):
        if not shutil.which(tool):
            parser.error(f"Missing dependency: {tool}")
    if not 0 <= args.quality <= 100 or args.output.suffix.lower() != ".webp":
        parser.error("Use a .webp output and quality between 0 and 100.")
    if args.output.exists() and not args.force:
        parser.error("Output exists. Choose a new path or pass --force.")
    if args.output.resolve() in (args.original.resolve(), args.result.resolve()):
        parser.error("Choose an output separate from both input clips.")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.output.parent) as directory:
        render(args, Path(directory))


if __name__ == "__main__":
    main()
