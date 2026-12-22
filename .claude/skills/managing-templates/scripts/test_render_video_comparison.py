"""Run with uv run --no-project --with pillow python test_render_video_comparison.py."""

import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image

from render_video_comparison import compose, square


class ComparisonTest(unittest.TestCase):
    def test_panes_and_registered_wipe(self):
        before = Image.new("RGB", (100, 100), "red")
        after = Image.new("RGB", (100, 100), "blue")
        for t in (0, 0.545, 1):
            frame = compose(before, after, t)
            self.assertEqual(frame.getpixel((15, 50)), (255, 0, 0))
            self.assertEqual(frame.getpixel((85, 50)), (0, 0, 255))
        self.assertEqual(compose(before, after, 0.41).tobytes(), before.tobytes())
        self.assertEqual(compose(before, after, 0.70).tobytes(), after.tobytes())

    def test_focus_clamps_to_image(self):
        for width, height in ((160, 80), (80, 160)):
            image = Image.new("RGB", (width, height), "yellow")
            for focus in (0, 0.5, 1):
                frame = square(image, 80, focus, focus)
                self.assertEqual(frame.size, (80, 80))
                self.assertEqual(frame.getcolors(), [(6400, (255, 255, 0))])

    def test_portrait_export_and_guards(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for name, seconds in (("red", 1), ("blue", 1), ("green", 2)):
                subprocess.run(
                    [
                        "ffmpeg",
                        "-v",
                        "error",
                        "-f",
                        "lavfi",
                        "-i",
                        f"color={name}:s=80x144:d={seconds}:r=24",
                        str(root / f"{name}.mp4"),
                    ],
                    check=True,
                )

            def run(after, *extra):
                return subprocess.run(
                    [
                        sys.executable,
                        str(Path(__file__).with_name("render_video_comparison.py")),
                        "red.mp4",
                        after,
                        "--prefix",
                        "test",
                        "--size",
                        "80",
                        *extra,
                    ],
                    cwd=root,
                    capture_output=True,
                    text=True,
                )

            self.assertIn("Align durations", run("green.mp4").stderr)
            self.assertFalse((root / "test.mp4").exists())
            result = run("blue.mp4")
            self.assertEqual(result.returncode, 0, result.stderr)
            with Image.open(root / "test-1.webp") as cover:
                self.assertEqual(cover.n_frames, 12)
                self.assertEqual(cover.size, (80, 80))
                self.assertEqual(cover.info["loop"], 0)
            self.assertIn("exists", run("blue.mp4").stderr)
            self.assertIn("overwrite input", run("blue.mp4", "--prefix", "red", "--force").stderr)


if __name__ == "__main__":
    unittest.main()
