#!/usr/bin/env python3
"""Screenshot a workflow graph as the user will read it (notes included).

usage: shoot_graph.py <workflow.json> <out.png> [port]

Unlike shoot_previews.py this keeps MarkdownNotes and crops to the graph bbox,
so the shot can be used to judge layout/grouping rather than just the chain.
"""
import json
import sys

from playwright.sync_api import sync_playwright

WF, OUT = sys.argv[1], sys.argv[2]
PORT = sys.argv[3] if len(sys.argv) > 3 else "8188"
wf = json.load(open(WF))

JS = """
async ([wf, name]) => {
  try { await window.app.extensionManager.setting.set('Comfy.VueNodes.Enabled', true); } catch (e) {}
  try { window.Comfy.VueNodes.Enabled = true; } catch (e) {}
  await window.app.loadGraphData(wf, true, false, name);
  const g = window.app.graph, cv = window.app.canvas, ds = cv.ds;
  await new Promise(r => setTimeout(r, 1200));
  let x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9;
  for (const n of g._nodes) {
    const el = document.querySelector(`[data-node-id="${n.id}"]`);
    const w = el ? el.getBoundingClientRect().width : n.size[0];
    const h = el ? el.getBoundingClientRect().height : n.size[1];
    x0 = Math.min(x0, n.pos[0]); y0 = Math.min(y0, n.pos[1]);
    x1 = Math.max(x1, n.pos[0] + w); y1 = Math.max(y1, n.pos[1] + h);
  }
  const cw = cv.canvas.width / (window.devicePixelRatio || 1);
  const ch = cv.canvas.height / (window.devicePixelRatio || 1);
  const s = Math.max(0.12, Math.min(cw / (x1 - x0 + 80), ch / (y1 - y0 + 80), 1.0));
  ds.scale = s;
  ds.offset = [-x0 * s + 40, -y0 * s + 40];
  cv.setDirty(true, true);
  await new Promise(r => setTimeout(r, 900));
  for (const el of [...document.querySelectorAll('div,section,aside')]) {
    const t = (el.textContent || '').slice(0, 200);
    if (/Sign in to run|Partner nodes require|Version Compatibility|Upgrade ComfyUI/.test(t)
        && el.children.length < 12 && !el.querySelector('canvas')) el.remove();
  }
  await new Promise(r => setTimeout(r, 400));
  return {scale: s, bbox: [x0, y0, x1, y1],
          rect: {x: Math.max(0, Math.round(x0*s + ds.offset[0] - 10)),
                 y: Math.max(0, Math.round(y0*s + ds.offset[1] - 10)),
                 w: Math.round((x1-x0)*s + 20), h: Math.round((y1-y0)*s + 20)}};
}
"""

with sync_playwright() as p:
    b = p.chromium.launch(headless=True, args=["--no-proxy-server",
        "--proxy-bypass-list=127.0.0.1;localhost;<-loopback>"])
    pg = b.new_page(viewport={"width": 1500, "height": 1000}, device_scale_factor=1)
    pg.goto(f"http://127.0.0.1:{PORT}/", wait_until="load", timeout=60000)
    pg.wait_for_function("!!(window.app && window.app.graph)", timeout=120000)
    info = pg.evaluate(JS, [wf, WF.split("/")[-2]])
    pg.add_style_tag(content=".p-toast,.notice,.p-dialog-mask,.workflow-tabs,.sidebar-container,.side-toolbar{display:none!important}")
    r = info["rect"]
    clip = {"x": max(0, r["x"]), "y": max(0, r["y"]),
            "width": min(1490, max(200, r["w"])), "height": min(990, max(200, r["h"]))}
    pg.screenshot(path=OUT, clip=clip)
    b.close()
print(json.dumps(info))
print("wrote", OUT)
