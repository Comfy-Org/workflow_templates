"""Encode opaque video covers as independent full frames using FFmpeg and libwebp."""

import argparse
import re
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory


def render(source, directory, args):
    directory.mkdir()
    filters = [f"fps={args.fps}"]
    if args.max_side:
        filters.append(
            f"scale='min(iw,{args.max_side})':'min(ih,{args.max_side})':"
            "force_original_aspect_ratio=decrease:flags=lanczos"
        )
    filters.append("format=rgb24")
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-i",
            str(source.resolve()),
            "-map",
            "0:v:0",
            "-vf",
            ",".join(filters),
            str(directory / "%08d.png"),
        ],
        check=True,
    )
    frames = sorted(directory.glob("*.png"))
    if len(frames) < 2:
        raise SystemExit(f"{source}: need at least two frames at {args.fps} fps")

    if args.loop_poster:
        # FPS conversion can skip the final frame of the higher-rate source.
        if len(frames) < 3:
            raise SystemExit(f"{source}: a poster loop needs at least three frames")
        shutil.copyfile(frames[0], frames[-1])
    return encode_frames(source, directory, frames, args.fps, args.quality, args.lossless)


def encode_frames(source, directory, frames, fps, quality, lossless=False):
    """Encode and consume temporary RGB PNGs, then verify the complete animation."""
    options = ["-lossless"] if lossless else ["-sharp_yuv", "-q", str(quality)]
    output = directory / "cover.webp"
    command = ["webpmux"]
    elapsed = 0
    for i, frame in enumerate(frames, 1):
        encoded = frame.with_suffix(".webp")
        subprocess.run(
            ["cwebp", "-quiet", *options, "-m", "5", str(frame), "-o", str(encoded)],
            check=True,
        )
        frame.unlink()
        # Round cumulative timestamps so 12 fps alternates 83 and 84 ms without drift.
        end = (1000 * i + fps // 2) // fps
        command.extend(["-frame", str(encoded), f"+{end - elapsed}+0+0+0-b"])
        elapsed = end
    subprocess.run([*command, "-loop", "0", "-o", str(output)], check=True)

    info = subprocess.check_output(["webpmux", "-info", str(output)], text=True)
    size = re.search(r"Canvas size: (\d+) x (\d+)", info)
    rows = [line.split() for line in info.splitlines() if re.match(r"\s*\d+:", line)]
    if (
        not size
        or len(rows) != len(frames)
        or any(tuple(row[1:4]) != (*size.groups(), "no") or row[8] != "no" for row in rows)
        or sum(int(row[6]) for row in rows) != elapsed
    ):
        raise SystemExit(f"{source}: unexpected canvas, alpha, blending or timing")
    width, height = map(int, size.groups())
    raw = width * height * 3 * len(rows)
    count = output.stat().st_size
    print(
        f"{source}: {width}x{height}, {len(rows)} frames, {elapsed} ms, "
        f"{count:,} bytes ({count / raw:.2%} of sampled raw RGB)"
    )
    return output, (width, height, len(rows))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Short video, or the before clip for a pair")
    parser.add_argument("--after", type=Path, help="Matching after clip")
    parser.add_argument("--prefix", type=Path, required=True, help="Output path without -1.webp")
    parser.add_argument("--fps", type=int, default=12, help="Sample rate, default 12")
    parser.add_argument(
        "--max-side",
        type=int,
        help="Longest edge, default 720. Use 0 for original size (lossless default)",
    )
    parser.add_argument(
        "--loop-poster", action="store_true", help="Use the opening poster as the final frame"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--quality", type=int, default=80, help="Lossy WebP quality, default 80")
    mode.add_argument("--lossless", action="store_true", help="Preserve sampled RGB exactly")
    parser.add_argument("--force", action="store_true", help="Replace existing covers")
    args = parser.parse_args()
    if not 1 <= args.fps <= 60 or not 0 <= args.quality <= 100:
        parser.error("Expected fps 1–60 and quality 0–100")
    if args.max_side is None:
        args.max_side = 0 if args.lossless else 720
    if args.max_side < 0:
        parser.error("Expected a nonnegative maximum side")
    for tool in ("ffmpeg", "cwebp", "webpmux"):
        if not shutil.which(tool):
            parser.error(f"Missing executable: {tool}")
    sources = [args.source, args.after] if args.after else [args.source]
    targets = [Path(f"{args.prefix}-{i + 1}.webp") for i in range(len(sources))]
    for target in targets:
        if target.resolve() in [p.resolve() for p in sources]:
            parser.error(f"Refusing to overwrite input {target}")
        if target.exists() and not args.force:
            parser.error(f"{target} exists. Use --force to replace it")
    args.prefix.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=args.prefix.parent) as tmp:
        results = [render(src, Path(tmp) / str(i), args) for i, src in enumerate(sources)]
        if len({shape for _, shape in results}) != 1:
            parser.error("Match the two clips' dimensions and sampled frame counts first")
        for (output, _), target in zip(results, targets):
            output.replace(target)


if __name__ == "__main__":
    main()
