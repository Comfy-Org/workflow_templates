# Building and verifying a workflow inside the running UI

For "turn these PR nodes into a workflow that runs / show me how to use it in ComfyUI" — build the graph
programmatically in a live frontend tab, lay it out, save it into the sidebar, run it once, and read the result. Faster and more
repeatable than clicking, and the saved file is what the user opens later.

## Hard rules

- **Never set `node.title`.** Stage labels are `LGraphGroup` boxes. A renamed node breaks menu search, docs
  matching and template recognition, and it is rejected outright; a short group title is what was
  asked for.
- **Tidy columns, fitted view.** One column per pipeline stage in dataflow order, equal gaps, then fit the whole
  graph into the viewport. A hand-placed scatter gets called out as badly ordered before anyone runs it.
- **Only one stage per group**, titled with a short ordinal + purpose (`② GATE  Decision Yes/No`), and the group
  must wrap the stage's nodes plus their preview nodes.

## Build

```javascript
const g = app.graph; g.clear(); if (g.groups) g.groups.length = 0;
const n = LiteGraph.createNode('HeyGenDecisionYesNo'); g.add(n);          // default title, never overridden
n.widgets.find(w => w.name === 'question').value = '...';                 // widgets by name
```

Connecting is where most time is lost:

- **Autogrow inputs are flattened**: a schema input called `images` shows up as `images.image_1 … images.image_4`,
  `StringFormat` values as `values.a … values.z`. `findIndex(i => i.name === 'images')` returns **-1** and
  `connect()` then silently does nothing. Match the flattened name.
- Resolve the output by name (`node.outputs.findIndex(o => o.name === 'result')`); for single-output primitive
  nodes fall back to index 0.
- Types must agree on both sides of `ComfySwitchNode` (`on_true` / `on_false` are `*` but still need the same
  concrete type) — e.g. FLOAT score vs FLOAT `-1`, not FLOAT vs STRING.

## Layout and grouping

```javascript
// columns: gap 90–110 X, 45–70 Y; ordinals in the group title, never in node titles
let x = 140, y0 = 230;
stages.forEach(st => { let y = y0, maxW = 0;
  st.nodes.forEach(ns => { const s = ns.computeSize(); ns.pos = [x, y]; y += s[1] + 70; maxW = Math.max(maxW, s[0]); });
  boxes.push({title: st.title, bounding: [x - 30, y0 - 72, maxW + 60, y - y0 + 26]}); x += maxW + 110; });
boxes.forEach(b => { const gr = new LGraphGroup(b.title); gr.bounding = b.bounding; g.add(gr); });
```

- `computeSize()` under-reports for `PreviewAny` / `PreviewImage` / `SaveImage`: give them an explicit floor
  (`n.size = [340, 210]`) or they overlap the node below them in the same column.
- Fit the view from the bbox **including group bounding boxes**, with a ~95 px top margin so the toolbar does not
  clip the first group header: `scale = min(0.9, (W-LEFT-RIGHT)/bw, (H-TOP-BOTTOM)/bh)`, `offset = [LEFT/scale - minX, TOP/scale - minY]`.

## Save, list, delete

```javascript
await fetch('/api/userdata/workflows%2F' + name + '.json', {method:'POST', headers:{'Content-Type':'application/json'}, body: json});
await (await fetch('/api/userdata?dir=workflows&recurse=true')).json();   // verify it appears
await fetch('/api/userdata/workflows%2F' + name + '.json', {method:'DELETE'});
```

Saved files land in `<instance>/user/default/workflows/<name>.json` — check the JSON there for a stray `"title"`
key on any node before declaring it clean.

## Run and read the result

```javascript
const before = Object.keys(await (await fetch('/api/history?max_items=90')).json());
await app.queuePrompt(0, 1);            // returns nothing useful — no prompt id
// later: diff /api/history keys against `before`, take the new id, read entry.outputs and status.messages
```

- `executed: []` + `exception_message: Unauthorized: Please login first to use this node.` with `status: success`
  means the graph is wired correctly and only the account/key is missing — that is the free end-to-end check.
- A graph of value-only nodes fails submission with `prompt_no_outputs` and an empty `node_errors`: add a
  `PreviewAny` sink, it is a missing output, not a wiring bug.
- Output nodes run even when their `ComfySwitchNode` branch was not taken; only lazy **upstream** work is skipped.
  Put the expensive node on the lazily-selected side, and cannot expect `SaveImage`/`PreviewImage` to be skipped.

## Screenshot loop pitfalls

- `goto_url(url + '#section')` does **not** reload a page whose script reads the hash on load — three "different"
  cards come out identical. Toggle the visible section in the same page instead.
- `capture_screenshot()` writes to the same temp path every call: copy each shot to its final name immediately.
- In Python, a JS template containing `%2F` sent through `%`-formatting or a leftover `%%2F` from an earlier edit
  silently produces an empty response body (`Unexpected end of JSON input`). Write `%2F` literally, or format properly.

## Authoring a template / UI JSON from the page (scripted builder)

**Never hand-write `widgets_values` arrays.** Their order, the trailing `control_after_generate` slot and the expansion
of dynamic inputs are produced by the frontend; a hand-built array silently lands values in the wrong slot. Build the
graph in the page, then take `graph.serialize()` as the file.

```javascript
window.__build = (spec) => {
  app.graph.clear(); const by = {};
  for (const nd of spec.nodes) {
    const n = LiteGraph.createNode(nd.type); n.pos = nd.pos; n.size = nd.size; app.graph.add(n); by[nd.key] = n;
    for (const [name, v] of Object.entries(nd.widgets || {})) {
      const w = n.widgets.find(w => w.name === name);
      w.value = v; if (w.callback) w.callback(v, null, n, null);   // required for dynamic combo expansion
    }
  }
  for (const [src, slot, dst, inputName] of spec.links) {
    const di = by[dst].inputs.findIndex(i => i.name === inputName);
    by[src].connect(slot, by[dst], di);                             // -1 = name never existed, connect is a no-op
  }
  return app.graph;
};
// then: JSON.stringify(g.serialize(), null, 2) and app.graphToPrompt() for the API side
```

- **Order the `widgets` object so a dynamic combo's parent value comes first.** `reference_mode: 'voice clips'` only
  creates the `reference_mode.voices.voice_1..N` inputs once its callback fires, and `'preset voice'` only then adds the
  `reference_mode.preset_voice` widget — set children before the parent and the widget lookup throws.
- **Read the expanded names back before linking**: dump `g._nodes.map(n => [n.type, n.inputs.map(i => i.name)])`. Autogrow
  reserves more slots than you fill (`voice_1..voice_3` for two clips) — that is normal, leave the extras unconnected.
- **`MarkdownNote` text**: `note.widgets[0].value = text` serializes, but the emitted node carries only `widgets_values`.
  Newer frontends read `widgets_values_named.text`, so add that key before the file goes into the templates repo, or the
  note renders blank.
- **Set `extra.ds` yourself** — `serialize()` leaves the author's own viewport, which frames the graph wrong for the next
  person. Compute it from the node bbox: `scale = min(0.9, (W-2*left)/bw, (H-2*top)/bh)`,
  `offset = [left/scale - minX, top/scale - minY]` with `W,H = 1400,860`, `left,top = 120,110`.
- Widget arrays are shorter than the schema when the extra inputs are preview-only UI (`SaveAudioAdvanced` serializes
  `[filename_prefix, format, audioUI]`, `SaveText` `[filename_prefix, format]`). Do not "fix" that by padding.

### Loading and round-tripping the JSON from Python (`browser_exec`)

Hand-writing a seed dict of `{type, pos, size, widgets_values}` and then **shipping `app.graph.serialize()`** is the fast
path for a small graph — just never ship the seed. Five API facts that each cost a round trip:

- `app.loadGraphData(wf, true, true, null)` — the 4th argument must be a workflow object or `null`. Passing `false`
  throws `TypeError: e.load is not a function` from `openWorkflow`, which reads like a frontend bug and is not.
- **Strip `id` (and `extra.frontendVersion`) from the graph before loading.** A dict that carries an `id` makes
  `loadGraphData` go through the workflow-store open path — same `e.load` error, again not the graph's fault.
- **`graphToPrompt()` returns `{workflow, output}` on current builds**: the API prompt is `.output`, not `.prompt`.
  Reading `.prompt` yields `undefined`, `JSON.stringify(undefined)` yields an empty string, and you get a 0-byte file
  plus a passing HTTP 200 — check the file size, not the status code, before submitting.
- **Never pass a large object back through `js()`**: the harness mangles it and the next Python line fails with
  `KeyError: '<first key you touch>'`. Return `JSON.stringify(obj)` and `json.loads` it, or POST it to
  `/api/userdata/<name>.json?overwrite=true` and read the file from `<instance>/user/default/<name>.json`.
- **A hand-assembled `MarkdownNote` needs `"color": "#222"`, `"bgcolor": "#000"` written explicitly.** Without them
  the colour checker reports the note as holding the api_node yellow pair and the layout gate fails the file.
  Also place the next column from the previous node's real width (`pos.x = prev.x + prev.size[0] + 120..170`); a fixed
  +600 with a 560-wide node leaves a 40 px gap, which the same gate rejects.
- **The canvas `Load` menu item is the image/drop loader, not the workflow loader.** Feeding it a plain workflow JSON
  comes back `Unable to find workflow in <file>.json` — that is the image loader looking for an embedded `workflow`
  chunk, not a schema error, so do not go debugging the JSON or the node sizes. Load a canvas file with
  `app.loadGraphData(wf, true, true, null)` or `/api/userdata/workflows%2F<name>.json`, and confirm the app has a live
  graph first (`comfyAPI.app.app.canvas.graph` — `undefined` means the canvas never initialised, so nothing loaded).

**Verify the shipped file, not the run you did earlier.** The graph that ran is the seed; the file in the repo is the
serialized one. Reload the repo path in the page (`loadGraphData` → `graphToPrompt()` → node count 1:1 with the canvas)
before opening the PR.

**API-prompt side of the same nodes**: a dynamic combo sends the parent as a plain string plus dotted children
(`"reference_mode": "preset voice", "reference_mode.preset_voice": "Vivi (Female, multilingual)"`). `SaveAudioAdvanced`
rejects a prompt that omits `format.quality` with `Required input is missing: quality` at submit time even though the
canvas never showed it — send `"format.quality": "V0"` for mp3.

<!-- moved out of SKILL.md -->

### Producing a UI workflow + a shareable graph screenshot without a GUI session

When the deliverable is "a workflow a partner team can open", build the API prompt first, verify it runs, then let the real
frontend turn it into canonical UI JSON (headless Chromium is enough; no need to fight the user's Chrome profile lock):

1. `app.loadApiJson(apiPrompt, name + '.json', {deferWarnings: true})` — loads an API prompt as a graph; check
   `app.graph.nodes.filter(n => n.has_errors)` (must be empty) and that `graphToPrompt()` returns the same node count.
2. Lay the nodes out yourself (depth = longest path from inputs, one column per depth) so the canvas is presentable;
   the API-import layout is otherwise arbitrary.
3. **Add notes by writing them into the JSON, not by `LiteGraph.createNode('MarkdownNote')` in the page** — a node created
   that way serializes but renders as an empty box. Append a proper note dict (`type: "MarkdownNote"`, `widgets_values: [text]`,
   `widgets_values_named: {text}`, `properties: {}`, bump `last_node_id`) and `loadGraphData(json, true, true)` to check it.
4. `app.graph.serialize()` is the canonical UI file; it round-trips back through `graphToPrompt()`.
5. Screenshot: select only the workflow nodes (not the note) and `fitViewToSelection()` for a readable zoom; the full-page
   shot keeps the normal ComfyUI chrome, which reads as a genuine capture. `page.screenshot(clip=...)` needs CSS pixels
   (device_scale_factor multiplies only the raster).
6. `window.app.workflowManager.activeWorkflow.name = '<title>'` before the shot so the tab shows the workflow's name.

**Run heavy work on the instance host, not through a tunnel.** A public ngrok URL drops websockets/connections under
long batches (`InvalidMessage: did not receive a valid HTTP response`, `RemoteDisconnected`). Copy the workflow JSONs to the
host and drive `http://127.0.0.1:8188` from there (stdlib `urllib` is enough: `POST /upload/image`, `POST /prompt`, poll
`GET /history/<id>`, `GET /view`), then copy the results back — no tunnel in the path at all.
