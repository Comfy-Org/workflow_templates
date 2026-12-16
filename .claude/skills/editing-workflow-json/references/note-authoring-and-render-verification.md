# MarkdownNote authoring and render verification

Applies to: writing or editing a workflow Note (template, draft, or someone else's workflow), and **confirming the
note text is not clipped**.

## Before writing

- **Read the current Note's full text before touching it.** The same workflow may have been edited between
  sessions: a removed paragraph (say a `## Links` block) was removed **on purpose — do not add it back**; after the
  edit add only what was asked for.
- Width decides wrapping: `MarkdownNote` is rich-text rendered, so line length follows `size[0]`. 600 px wide ≈ 70
  characters per line, 390 px ≈ 45 characters. Break the body manually for that width instead of trusting the
  renderer to wrap nicely.
- One Note covers one topic: the main intro (what the model is + the workflow's steps + the writing parameters), one
  per optional node, and the input asset link as its own small section (`## Input asset`). Step names line up with
  node titles (`ACE Music Flash`), and `code font` for field names / `*italics*` for node titles is what lets the
  reader match the text to the boxes on the canvas.
- No prices, no dates; state hard facts taken from the node schema (character limits, duration minimums, preset
  counts) and **count them from the code** — how many presets a constant lists is how many you write — never from
  memory.

## Set the height: render it, don't compute a formula

`size` is the node box; content that overflows scrolls or is cut. Start with a generous height, render a screenshot
to see where the text **ends**, then tighten to content bottom + 20–60 px slack. Repeated micro-adjusting costs far
less than discovering clipping after shipping.

## Render verification recipe (local ComfyUI is usually on 8188)

```bash
curl -s --noproxy '*' -o /dev/null -w '%{http_code}' http://127.0.0.1:8188/system_stats   # 200 = instance up
```

Load the workflow in headless Chromium and screenshot (this does not touch the user's own open tab — graph state is
client-side):

```python
import json
from playwright.sync_api import sync_playwright
wf = json.load(open("<workflow.json>"))

with sync_playwright() as p:
    b = p.chromium.launch(headless=True, args=["--no-proxy-server",
        "--proxy-bypass-list=127.0.0.1;localhost;<-loopback>"])
    pg = b.new_page(viewport={"width": 1000, "height": 1000})
    pg.goto("http://127.0.0.1:8188/", wait_until="load", timeout=60000)
    pg.wait_for_function("!!(window.app && window.LiteGraph)", timeout=90000)
    pg.add_style_tag(content=".p-toast,[class*='toast'],.notice,.p-dialog-mask,"
                             ".workflow-tabs,.sidebar-container{display:none!important}")
    pg.evaluate("async ([wf])=>{ await window.app.loadGraphData(wf, true, false, 'check');"
                " await new Promise(r=>setTimeout(r,900)); return 1; }", [wf])
    # centre one node: node ids in the live graph are **strings**
    pg.evaluate("""([nid, scale]) => {
      const n = window.app.graph._nodes.find(x => String(x.id) === String(nid));
      const cv = window.app.canvas, cw = cv.canvas.width/(window.devicePixelRatio||1),
            ch = cv.canvas.height/(window.devicePixelRatio||1);
      cv.ds.scale = scale;
      cv.ds.offset = [cw/2 - (n.pos[0] + n.size[0]/2)*scale, ch/2 - (n.pos[1] + n.size[1]/2)*scale];
      cv.setDirty(true, true); return n.size.map(Math.round);
    }""", [27, 0.95])
    pg.wait_for_timeout(600)
    pg.screenshot(path="/tmp/note-check.png")
    b.close()
```

How to read it: **look at the image yourself** (vision) — last line/paragraph complete, no half character cut, bottom
whitespace not excessive.

### Three pitfalls that waste a round trip

- **Node ids are strings in the live graph**: `_nodes.find(x => x.id === 27)` is always `undefined` and throws
  `Cannot read properties of undefined (reading 'pos')`. Always `String(x.id) === String(nid)`.
- **Measure height on the right element**: `n.widgets[0].element` returns `0` for
  `getBoundingClientRect()/scrollHeight` while the node is off-screen — don't use it. The reliable read is the DOM:
  `document.querySelector('[data-node-id="<id>"] .markdown-body')` (unaffected by centring/zoom); compare its
  `scrollHeight` with `clientHeight`: `clientHeight ≈ size[1] + 35` (title bar + borders), and
  `scrollHeight > clientHeight` means clipped. **A constant ~4 px difference is the bottom border, not clipping** —
  real clipping grows with the content, not with `size`. For asynchronously loaded elements (images) wait
  `wait_for_timeout(3000)` and measure twice; only two matching reads count as stable.
- **A hand-computed offset drifts**: `ds.offset = [-x*scale+30, -y*scale+30]` pushes the node off the left of the
  screenshot. Always use the centring formula above (`cw/2 - (pos + size/2)*scale`), then take a full-page
  screenshot — never `clip` a rectangle you computed yourself.

### Images embedded in a note

`MarkdownNote` supports standard markdown images; use the repo's raw URL as the source
(`https://raw.githubusercontent.com/Comfy-Org/workflow_templates/refs/heads/main/input/<file>`) rather than copying
the file to a second place in the repo.

- Two images side by side: write them into a **two-cell table** (`| Front view | Back view |` +
  `| ![](url) | ![](url) |`). The renderer scales each image to the cell width — about 270 px each in a 610 px note,
  no horizontal overflow; two images on separate rows each take the full width and push the note past 1900 px tall.
- **`scripts/measure_notes_true.py` underestimates when images are present**: it counts text lines and knows nothing
  about rendered image height. For a note with images, set the height by `scrollHeight` as in the previous section
  and confirm with a screenshot.
- Image width is not controlled by `size[0]`: changing the width changes the line count, not the image width. Stop
  tuning width to "make the image smaller".

### When the screenshot comes out blank

`scripts/shoot_graph.py` occasionally writes a solid / near-empty PNG (captured before the canvas finished painting).
Don't re-run the same script repeatedly — drive the page directly in your own browser tab and you will get an image:

```javascript
// in a browser tab already on the instance
await window.app.loadGraphData(<wf>, true, false, 'check');
const n = window.app.graph._nodes.find(x => x.type === 'MarkdownNote');
window.app.canvas.setZoom(0.45); window.app.canvas.centerOnNode(n);
// then capture the page
```

Read the workflow JSON into a Python string and inline it; no HTTP server needed. `setZoom` 0.35–0.62 shows a whole
block, 0.9+ reads the text.

### Side evidence

`pg.evaluate` also hands back geometry facts, harder than eyeballing: `locator('.tile.audio').evaluate_all(...)`, the
node count, `window.app.graph._nodes.length`. After the change, check that neighbouring elements were not disrupted
too — a taller note must not press into another node: run the pairwise rect-intersection test over every node's
`pos`/`size` and expect it empty.
