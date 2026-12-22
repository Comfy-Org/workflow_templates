"""Make one square split-screen, wipe and reunion cover from two aligned short clips."""

import argparse
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image, ImageDraw

from render_video_cover import encode_frames


def ease(progress, start, end):
    u = min(1, max(0, (progress - start) / (end - start)))
    return u * u * (3 - 2 * u)


def square(frame, side, focus_x, focus_y):
    """Crop around a normalized subject position without padding or stretching."""
    width, height = frame.size
    length = min(width, height)
    x = max(0, min(width - length, round(width * focus_x - length / 2)))
    y = max(0, min(height - length, round(height * focus_y - length / 2)))
    return frame.crop((x, y, x + length, y + length)).resize((side, side), Image.Resampling.LANCZOS)


def compose(before, after, progress):
    side = before.width
    half = side // 2
    # Slide each subject into its own pane. During the wipe both views stay registered.
    if progress < 0.40:
        edge = half + round(half * ease(progress, 0.20, 0.37))
        left, right = half - edge // 2, side // 4
    elif progress < 0.77:
        edge = round(side * (1 - ease(progress, 0.43, 0.66)))
        left, right = 0, edge
    else:
        edge = round(half * ease(progress, 0.78, 0.93))
        left, right = side - side // 4 - edge, half - (side - edge) // 2

    result = Image.new("RGB", (side, side))
    if edge:
        result.paste(before.crop((left, 0, left + edge, side)))
    if edge < side:
        result.paste(after.crop((right, 0, right + side - edge, side)), (edge, 0))
    if 0 < edge < side:
        draw = ImageDraw.Draw(result, "RGBA")
        draw.line((edge, 0, edge, side), fill=(255, 255, 255, 210), width=max(1, side // 240))
        if 0.40 <= progress < 0.77:
            r = max(2, side // 96)
            draw.ellipse((edge - r, half - r, edge + r, half + r), fill="white")
    return result


def decode(source, directory, fps, side):
    directory.mkdir()
    # Limit temporary files for accidental long inputs. Reject rather than silently trim.
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-xerror",
            "-i",
            str(source.resolve()),
            "-map",
            "0:v:0",
            "-vf",
            f"fps={fps},scale='min(iw,{side})':'min(ih,{side})':"
            "force_original_aspect_ratio=increase:flags=lanczos,format=rgb24",
            "-frames:v",
            str(30 * fps + 1),
            str(directory / "%05d.png"),
        ],
        check=True,
    )
    frames = sorted(directory.glob("*.png"))
    if not fps <= len(frames) <= 30 * fps:
        raise SystemExit(f"{source}: choose a clip between 1 and 30 seconds")
    return frames


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument(
        "--prefix", type=Path, required=True, help="Writes PREFIX.mp4 and PREFIX-1.webp"
    )
    parser.add_argument("--size", type=int, default=480, help="Square side in pixels")
    parser.add_argument("--fps", type=int, default=12, help="WebP fps. MP4 uses twice this rate")
    parser.add_argument("--quality", type=int, default=80, help="WebP quality (0 to 100)")
    parser.add_argument(
        "--focus-x", type=float, default=0.5, help="Subject center, left 0 to right 1"
    )
    parser.add_argument("--end-x", type=float, help="Optional final horizontal focus")
    parser.add_argument(
        "--focus-y", type=float, default=0.5, help="Subject center, top 0 to bottom 1"
    )
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    if args.end_x is None:
        args.end_x = args.focus_x
    if not all(0 <= v <= 1 for v in (args.focus_x, args.end_x, args.focus_y)):
        parser.error("Focus coordinates must be between 0 and 1")
    if not 4 <= args.fps <= 30 or not 0 <= args.quality <= 100:
        parser.error("Use 4–30 fps and quality 0–100")
    if args.size < 64 or args.size % 4:
        parser.error("Use a multiple of 4 at least 64 pixels wide")
    for tool in ("ffmpeg", "cwebp", "webpmux"):
        if not shutil.which(tool):
            parser.error(f"Missing executable: {tool}")
    video, webp = Path(f"{args.prefix}.mp4"), Path(f"{args.prefix}-1.webp")
    for target in (video, webp):
        if target.resolve() in (args.before.resolve(), args.after.resolve()):
            parser.error(f"Refusing to overwrite input {target}")
        if target.exists() and not args.force:
            parser.error(f"{target} exists. Use --force to replace it")

    args.prefix.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=args.prefix.parent) as tmp:
        root = Path(tmp)
        rate = args.fps * 2
        before = decode(args.before, root / "before", rate, args.size)
        after = decode(args.after, root / "after", rate, args.size)
        if len(before) != len(after):
            parser.error(
                f"Align durations first ({len(before)} vs {len(after)} frames at {rate} fps)"
            )
        for i, (a, b) in enumerate(zip(before, after)):
            t = i / (len(before) - 1)
            x = args.focus_x + (args.end_x - args.focus_x) * ease(t, 0.08, 0.65)
            with Image.open(a) as first, Image.open(b) as second:
                pair = [square(im, args.size, x, args.focus_y) for im in (first, second)]
                compose(*pair, t).save(root / f"{i:05d}.png", compress_level=1)
            a.unlink()
            b.unlink()
        preview = root / "preview.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-framerate",
                str(rate),
                "-i",
                str(root / "%05d.png"),
                "-c:v",
                "libx264",
                "-crf",
                "15",
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                str(preview),
            ],
            check=True,
        )
        frames = sorted(root.glob("*.png"))[::2]
        cover, _ = encode_frames(webp, root, frames, args.fps, args.quality)
        preview.replace(video)
        cover.replace(webp)
        print(f"{video}: {len(before)} frames at {rate} fps")


if __name__ == "__main__":
    main()
