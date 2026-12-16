#!/usr/bin/env python3
"""Measure rendered node boxes (Nodes 2.0 effective sizes) for a workflow.

usage: measure_nodes.py <workflow.json> [port] [--json out.json]

Loads the graph in the real frontend at 127.0.0.1:<port>, sets ds.scale = 1 and
reads every node's DOM box, so the returned width/height are what the canvas
actually draws (stored `node.size` under-reports: loaders are taller, VAEDecode
wider, MarkdownNote content-sized).
"""
import json
import sys

from playwright.sync_api import sync_playwright

WF = sys.argv[1]
PORT = sys.argv[2] if len(sys.argv) > 2 and not sys.argv[2].startswith("--") else "8188"
OUT = None
if "--json" in sys.argv:
    OUT = sys.argv[sys.argv.index("--json") + 1]

wf = json.load(open(WF))
NAME = WF.split("/")[-2]

LOAD = """
async ([wf, name]) => {
  try { await window.app.extensionManager.setting.set('Comfy.VueNodes.Enabled', true); } catch (e) {}
  try { window.Comfy.VueNodes.Enabled = true; } catch (e) {}
  await window.app.loadGraphData(wf, true, false, name);
  const cv = window.app.canvas, ds = cv.ds;
  ds.scale = 1; ds.offset = [400, 400];
  cv.setDirty(true, true);
  await new Promise(r => setTimeout(r, 1200));
  const out = [];
  for (const n of [...window.app.graph._nodes]) {
    const el = document.querySelector(`[data-node-id="${n.id}"]`);
    let box = null;
    if (el) { const r = el.getBoundingClientRect(); box = [Math.round(r.width), Math.round(r.height)]; }
    out.push({id: n.id, type: n.type, title: n.title || null,
              stored: [n.size[0], n.size[1]], dom: box,
              pos: [n.pos[0], n.pos[1]]});
  }
  return out;
}
"""

with sync_playwright() as p:
    b = p.chromium.launch(headless=True, args=["--no-proxy-server",
        "--proxy-bypass-list=127.0.0.1;localhost;<-loopback>"])
    pg = b.new_page(viewport={"width": 1600, "height": 1000}, device_scale_factor=1)
    pg.goto(f"http://127.0.0.1:{PORT}/", wait_until="load", timeout=60000)
    pg.wait_for_function("!!(window.app && window.app.graph)", timeout=120000)
    rows = pg.evaluate(LOAD, [wf, NAME])
    b.close()

for r in rows:
    dom = r["dom"]
    print("%-4s %-28s stored=%-11s dom=%-11s" % (r["id"], r["type"], r["stored"], dom))
if OUT:
    json.dump(rows, open(OUT, "w"), indent=1)
    print("wrote", OUT)
