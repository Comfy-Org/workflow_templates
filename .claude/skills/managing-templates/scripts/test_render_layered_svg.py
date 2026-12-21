"""Run with uv run --no-project --with playwright python test_render_layered_svg.py."""

import unittest
from io import StringIO
from pathlib import Path

from playwright.sync_api import sync_playwright

from render_layered_svg import POSE, layers, load_artwork


class LayerCompositionTest(unittest.TestCase):
    def test_root_opacity_applies_after_overlap(self):
        with sync_playwright() as pw:
            channel = None if Path(pw.chromium.executable_path).exists() else "chrome"
            browser = pw.chromium.launch(channel=channel)
            page = browser.new_page(viewport={"width": 640, "height": 640}, offline=True)

            def center(opacity, back):
                source = StringIO(f"""
                    <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" {opacity}>
                      <g id="back"><rect width="60" height="100" fill="{back}"/></g>
                      <g id="front"><rect x="40" width="60" height="100" fill="blue"/></g>
                    </svg>""")
                load_artwork(page, *layers(source))
                page.evaluate(POSE, 0)
                page.evaluate("document.body.style.background = 'white'")
                return page.screenshot(clip={"x": 310, "y": 310, "width": 20, "height": 20})

            faded = center('opacity=".5"', "red")
            self.assertEqual(faded, center('opacity=".5"', "none"))
            self.assertNotEqual(faded, center("", "red"))
            browser.close()


if __name__ == "__main__":
    unittest.main()
