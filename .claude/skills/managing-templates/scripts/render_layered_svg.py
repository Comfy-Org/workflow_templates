"""Render a Nano Banana SVG as a looping WebP and an exploded PNG, offline."""

import argparse
import base64
import math
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from playwright.sync_api import sync_playwright

SVG = "{http://www.w3.org/2000/svg}"
ET.register_namespace("", SVG[1:-1])


def layers(source):
    root = ET.parse(source).getroot()
    if root.tag != SVG + "svg" or not root.get("viewBox"):
        raise ValueError("Expected an SVG with a viewBox")
    if any(node.tag == SVG + "image" for node in root.iter()):
        raise ValueError("Embedded images found. Request native paths for this cover.")
    groups = []
    for node in list(root):
        if node.tag == SVG + "g":
            groups.append(node)
        elif node.tag in {SVG + name for name in ("metadata", "title", "desc")}:
            root.remove(node)
        elif node.tag not in {SVG + "defs", SVG + "style"}:
            raise ValueError("Put all visible artwork inside top-level groups")
    names = [g.get("id") for g in groups]
    if len(groups) < 2 or not all(names) or len(set(names)) != len(names):
        raise ValueError("Expected at least two uniquely named top-level groups")
    print("Back to front:", ", ".join(names))
    for key in ("width", "height"):
        root.attrib.pop(key, None)
    # Standalone image documents retain shared definitions without colliding IDs.
    # Composite overlapping groups before fading the artwork as a whole.
    opacity = root.attrib.pop("opacity", "1")
    shared = [node for node in root if node not in groups]
    images = []
    for group in groups:
        root[:] = [*shared, group]
        encoded = base64.b64encode(ET.tostring(root)).decode("ascii")
        images.append(f'<img src="data:image/svg+xml;base64,{encoded}">')
    return "".join(images), opacity


HTML = """<!doctype html><style>
body { margin:0; height:100vh;
       background:radial-gradient(ellipse at 34% 24%,#f5f3e9,#b5b79f) }
section { height:100%; perspective:1800px }
main { position:absolute; inset:50px; transform-style:preserve-3d }
img { position:absolute; width:100%; height:100%; border-radius:4px }
</style><section><main>"""
POSE = """a => {
  const cards = [...document.images];
  document.querySelector('main').style.transform =
    `scale(${1-.34*a}) rotateX(${58*a}deg) rotateZ(${-32*a}deg)`;
  cards.forEach((card, i) => {
    card.style.transform = `translateZ(${a*(i/(cards.length-1)-.5)*555}px)`;
    card.style.background = i ? `rgba(255,250,225,${a*.83})` : '#fff8ef';
    card.style.boxShadow = `0 18px 45px rgba(48,43,24,${i?a*.24:.18})`;
  });
}"""


def load_artwork(page, artwork, opacity):
    page.set_content(HTML + artwork + "</main></section>")
    page.evaluate("value => document.querySelector('section').style.opacity = value", opacity)
    page.evaluate("Promise.all([...document.images].map(img => img.decode()))")


def render(source, out):
    artwork, opacity = layers(source)
    if not shutil.which("img2webp"):
        raise SystemExit("Install the WebP tools (img2webp)")
    out.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory() as temp, sync_playwright() as pw:
        chromium = pw.chromium
        channel = None if Path(chromium.executable_path).exists() else "chrome"
        browser = chromium.launch(channel=channel)
        page = browser.new_page(
            viewport={"width": 640, "height": 640}, offline=True, device_scale_factor=0.75
        )
        load_artwork(page, artwork, opacity)
        frames = []
        for i in range(31):
            t = max(0, min(1, (i - 6) / 17))
            page.evaluate(POSE, (1 - math.cos(math.pi * t)) / 2)
            if i in (0, 30):
                filename = "assembled.png" if i == 0 else "layers.png"
                page.screenshot(path=out / filename, scale="css")
            frame = Path(temp) / f"{i:02}.png"
            page.screenshot(path=frame, scale="device")
            frames.append(frame)
        browser.close()
        subprocess.run(
            ["img2webp", "-loop", "0", "-lossy", "-q", "74", "-d", "67",
             *frames, *frames[-2:0:-1], "-o", out / "layers.webp"],
            check=True,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output_directory", type=Path)
    args = parser.parse_args()
    render(args.source, args.output_directory)
