#!/usr/bin/env python3
"""Measure the TRUE content height of every MarkdownNote (no clipping).

usage: measure_notes_true.py <workflow.json> [port]

A note whose stored height is smaller than its content is scrollable, so
`lastChild.bottom - body.top` just returns the visible height. This first
inflates each note to a tall box, waits for reflow, then measures — the number
returned is the height the note needs at its current width.
"""
import json
import sys

from playwright.sync_api import sync_playwright

WF = sys.argv[1]
PORT = sys.argv[2] if len(sys.argv) > 2 else "8188"
wf = json.load(open(WF))

JS = """
async ([wf, name]) => {
  try { await window.app.extensionManager.setting.set('Comfy.VueNodes.Enabled', true); } catch (e) {}
  await window.app.loadGraphData(wf, true, false, name);
  const app = window.app, ds = app.canvas.ds;
  ds.scale = 1; ds.offset = [600, 600];
  const notes = [...app.graph._nodes].filter(n => n.type === 'MarkdownNote');
  for (const n of notes) n.setSize([n.size[0], 4000]);
  app.canvas.setDirty(true, true);
  await new Promise(r => setTimeout(r, 1500));
  const out = [];
  for (const n of notes) {
    const el = document.querySelector(`[data-node-id="${n.id}"]`);
    if (!el) { out.push({id: n.id, w: n.size[0], need: null}); continue; }
    const body = el.querySelector('.comfy-markdown-content') || el;
    const kids = [...body.children];
    const last = kids.length ? kids[kids.length - 1] : body;
    const bb = body.getBoundingClientRect(), lb = last.getBoundingClientRect();
    out.push({id: n.id, w: n.size[0], need: Math.ceil(lb.bottom - bb.top) + 40});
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
    rows = pg.evaluate(JS, [wf, WF.split("/")[-2]])
    b.close()

for r in rows:
    print("note %-3s w=%-5s need=%s" % (r["id"], r["w"], r["need"]))
