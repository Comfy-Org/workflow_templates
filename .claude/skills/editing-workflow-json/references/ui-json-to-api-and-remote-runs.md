# Running an exported workflow against a remote instance

Two separate problems, often in the same request: the file the user hands you is a **canvas** export, and the
GPU that has the weights is **not** this machine.

## 1. Canvas JSON is not an API prompt

| format | shape | who accepts it |
|---|---|---|
| UI / canvas export | `nodes[]` with `widgets_values`, `links[]` as `[link_id, src, src_slot, dst, dst_slot, type]` | the frontend (`app.loadGraphData`) |
| API prompt | `{ "<node_id>": { "class_type": ..., "inputs": {...} } }` | `POST /prompt` |

Assert `"class_type" in first_value` before posting. A canvas JSON comes back rejected before any node runs, and the
error does not say "wrong format" — it complains about missing inputs, which reads like a wiring bug.

Conversion, node by node:

1. `inputs` = the node's widget values, mapped to input names **in `/object_info/<Type>` order** — `required` first,
   then `optional`; a widget is any entry whose spec is `["COMBO", {...}]` or a bare `INT/FLOAT/STRING/BOOLEAN`
   without `forceInput`.
2. An `INT`/`FLOAT` widget carrying `control_after_generate` eats **two** consecutive widget values (`seed, "fixed"`)
   — miscount once and every following widget shifts by one.
3. Then override by link: for each `node["inputs"][]` with a non-null `link`, look up the link record and write
   `inputs[name] = [str(src_node_id), src_slot]`. Links win over widget values.
4. Skip node types with no backend counterpart: `Note`, `MarkdownNote`, `Reroute`, `PrimitiveNode`.
5. Ship both halves: API prompt in `prompt`, canvas in `extra_data.extra_pnginfo.workflow`.

**Shipped PNG / queue entry must carry both halves.** The API prompt alone executes, but the queue entry has no
canvas: "Open as workflow in new tab" does nothing and the user cannot review the run. Symptom when the canvas was
skipped: the saved PNG carries only a `prompt` text chunk and opens as a flat API node list. After a correct
submission the PNG carries `prompt` **and** `workflow`, and `workflow` must have non-empty `nodes` + `links` (plus
`definitions.subgraphs` when the graph uses one) — assert that on the downloaded file, not on the request you sent.

**Widget values are validated only by the server.** A canvas→API converter checks that node *classes* exist; a
missing file or option (`{"type": "value_not_in_list", "details": "vae_name: '<x>' not in (list of length 35)"}`)
shows up only in the `POST /prompt` response's `node_errors`, and the run dies at queue time. Validate for free:
submit, read `node_errors` (`{}` = queueable), then `POST /queue {"clear": true}` + `POST /interrupt`. A node named
in `node_errors` means fix that widget — and mirror the value into `widgets_values_named`, or the next conversion
re-emits the old one.

`app.graphToPrompt()` in a browser tab does exactly the above and is the reference implementation. Prefer it over a
hand-rolled converter the moment the graph contains `COMFY_DYNAMICCOMBO_V3` / `COMFY_MATCHTYPE_V3` /
`COMFY_AUTOGROW_V3` inputs (`StartLoop`, `EndLoop`, `ComfySwitchNode`, `TextGenerateV2`, `SenseNovaConditioning`, …):
those consume widget values the positional mapping cannot see, and it fails **quietly** — the converter emits
`N widget values left over` for the node, `POST /prompt` still answers 200 for a mildly wrong mapping, and only the
rendered result is off. Treat "left over widget values" as a hard stop, not a warning.

Frontend route that works, in this order (no pasting 90 KB into JS):

```python
# 1. upload the edited canvas, then let the page load it
curl -X POST "$BASE/api/userdata/workflows%2Fjob.json" -H 'Content-Type: application/json' --data-binary @wf.json
```

```javascript
// 2. in a tab already on that instance
const wf = await (await fetch('/api/userdata/workflows%2Fjob.json')).json();
await app.loadGraphData(wf, true, true);
const p = await app.graphToPrompt();                    // p.output = API prompt, p.workflow = canvas
await fetch('/api/prompt', {method:'POST', headers:{'Content-Type':'application/json'},
  body: JSON.stringify({prompt: p.output, client_id: crypto.randomUUID(),
                        extra_data:{extra_pnginfo:{workflow: p.workflow}}})});
```

Run it fire-and-forget (`window.__r = {...}` then poll `js("JSON.stringify(window.__r)")`) so a slow round trip does
not eat the tool call; delete the userdata file afterwards or it shows up in the user's Workflows panel.

- **Upload and download over the public URL, not the tunnel** — `curl -X POST "https://<inst>.ngrok.dev/api/userdata/workflows%2Fjob.json" --data-binary @wf.json`
  from the laptop works with no forward, and `GET /api/userdata/api.json` is how you get the converted API prompt back
  out (`graphToPrompt()` output lives only in the page). Write the API prompt to userdata **outside** `workflows/` so it
  does not appear in the Workflows panel, then `DELETE /api/userdata/<file>` both uploads (204 = gone).
- Poll your `window.__r` on a field the run actually sets *last* (`saved`), and reset it at the top of each script: two
  queued runs share one page, so a leftover key from run 1 makes the poll return immediately with run 1's values.
- `ssh ubuntu@<gpu-host>` can answer `Connection reset by … port 22` while the box is up in `tailscale status`; the
  access path is `tailscale ssh ubuntu@<gpu-host>` (also for `cat`/`base64` file copies — it does not take scp).
- **Exact output size when the template hardwires `ResolutionSelector` into the latent.** `total = megapixels * 1024²`,
  `scale = sqrt(total / (w_ratio*h_ratio))`, `width = round(w_ratio*scale/multiple)*multiple` (same for height). So
  `multiple = 32`, 16:9 and **megapixels 2.25** gives scale 128 → exactly 2048×1152; pick `mp = W*H/1024²` first and only
  round the widget to 2 decimals when the product is exact. A preset (`4:3 (Standard)`, 4 MP) otherwise silently renders
  2304×1728 while the latent node's own `widgets_values` still read the requested numbers.

## 2. Reaching a remote instance from the laptop

```bash
ssh -o BatchMode=yes -N -L 18188:127.0.0.1:8188 ubuntu@<gpu-host>   # background job
curl -s --noproxy '*' http://127.0.0.1:18188/system_stats
```

- `--noproxy '*'` on every localhost call; the proxy env otherwise swallows it.
- Fetch the node schema **once, on the far side**: `ssh HOST 'curl -s --noproxy "*" http://127.0.0.1:8188/object_info > /tmp/oi.json'`,
then `scp` it back. Per-type `/object_info/<Node>` requests over the tunnel cost ~10 s each; looping over the 30–40
  types a workflow uses blows any tool timeout.
- Same rule for the frontend **through the tunnel**: it pulls hundreds of assets over ssh and can sit on its splash
  with `window.app` undefined for minutes. The frontend is fast when pointed at the instance's **public endpoint**
  (`https://<name>.ngrok.dev/`) — that is a CDN-ish hop, not an ssh forward, and `window.app.graphToPrompt` is there in
  seconds. So: tunnel for raw API calls, public URL for anything that needs the frontend.

## 3. Where the weights actually are

When the GPU box already carries a shared model tree, the workflow's weights live there, not on the laptop. A local
instance with an **empty** checkpoint list is the normal state, not a broken install, and it is not a reason to start
pulling tens of GB down before checking.

Probe the remote runtime before downloading anything:

```bash
ssh ubuntu@<gpu-host> 'curl -s --noproxy "*" http://127.0.0.1:8188/object_info/CheckpointLoaderSimple'   # ckpt names
ssh ubuntu@<gpu-host> 'curl -s --noproxy "*" http://127.0.0.1:8188/object_info/CLIPLoader'               # text encoders
ssh ubuntu@<gpu-host> 'curl -s --noproxy "*" http://127.0.0.1:8188/queue'                                # who is using it
```

Match by **prefix**, not exact name: sibling files differ only by `_bf16` / `_int8` / `_lora` suffix, and the
workflow's loader widgets name one specific variant. An empty queue means the GPU is free even when `nvidia-smi`
shows high memory (other resident processes).

Installing weights on a remote box is host administration, not a workflow-editing step — use that host's own
tooling. Two traps that only show up there: writing into a shared directory owned by a service user fails with
`curl: (23) Failure writing output to destination` and leaves **no file at all** (check the directory's owner before
doubting the URL); and the file is really installed only when it appears in `/object_info/<Loader>` — that dropdown
is the runtime's own view, `ls` is not. Pass model-download tokens through a heredoc/stdin pipe, never in argv,
where they end up in scrollback.

## 4. Chaining an output back in, and getting files down intact

- **`LoadImage` validates against a cached input listing.** `cp output/<sub>/x.png input/` then submitting is rejected
  with `image - Invalid image file: x.png` even though the file is a readable PNG. Publish it instead:
  `ssh HOST 'curl -s --noproxy "*" -F "image=@<output>/x.png;filename=x.png" -F type=input -F overwrite=true http://127.0.0.1:8188/api/upload/image'`
  — the upload endpoint busts the cache. Same path for the first source image from the laptop.
- **`SaveImage` with a slash in `filename_prefix`** (`SenseNova/u16_interleave`) lands in `output/SenseNova/`, so the
  `filename` from `/history` alone does not give a path — `find <installations dir> -name '<file>'`.
- **A short `curl --max-time` on a multi-MB result writes a truncated file that still looks like a PNG**: `file` says
  "PNG image data", the byte count is plausible, and `sips`/PIL then refuses it ("Cannot extract image"). Long-tunnel
  downloads are the cause, not the renderer. `scp` the exact path from the box, and open the file (PIL / `sips -Z`)
  before telling anyone it is done. `scp <remote>/output/SenseNova*` also matches a *directory* and hangs — always
  name the files.

## 5. Proving a rewired graph with `graphToPrompt()`

`graphToPrompt()` is also the cheapest **validator for a graph edit**: it runs the same link→input mapping the queue
uses, so a link the frontend silently dropped shows up as a missing key in `p.output[<id>].inputs`. "The file loads"
and "the new link reached the prompt" are different facts — assert the added nodes' inputs one by one.

```python
js("window.__wf = " + json.dumps(wf) + "; 'set'")      # ≤~60 KB goes in one call; upload + loadGraphData above and beyond that
print(js("""(async () => {
  await app.loadGraphData(window.__wf, true, true, 'probe');
  const p = await app.graphToPrompt();
  const pick = {};
  for (const [id, n] of Object.entries(p.output)) pick[id] = [n.class_type, n.inputs];
  return JSON.stringify(pick);
})()"""))
```

Wait for `typeof window.app !== 'undefined'` before the first call — the page can sit on its splash for seconds.

Traps this catches, each of which loads **without** an error:

- **Autogrow nodes get a group slot at index 0.** `inputs: [values.value0, values.value1]` is re-serialized as
  `[{"name": "values", "type": "COMFY_AUTOGROW_V3"}, values.value0, values.value1, …]`, so the links end up at
  `target_slot` 1/2. Write each link's slot as the array position you actually wrote (0/1) and let the frontend
  renumber; input names are `<group>.<prefix><index>` — `values.value0`, `inputs.input0`, `values.a`.
- **A link from a promoted subgraph *widget* input into an autogrow (`*`) input is dropped at conversion** — the
  target just loses that key, no warning. Working feeds: promoted widget → a plain typed input (`BOOLEAN`, `STRING`),
  and node output → autogrow. When a gate needs both, nest a second `ComfySwitchNode` inside the subgraph instead of
  putting `ComfyAndNode` on the promoted boolean.
- **Socketless typed widgets are `{"__value__": …}` in API format.** `CreateBoundingBoxes.editor_state` /
  `last_incoming` (`BOUNDING_BOXES`, spec `socketless: false`) sent as a bare list are read as a link and rejected
  with `Bad linked input, must be a length-2 list of [node_id, slot_index]`. Read the shape the frontend emits with
  `graphToPrompt()` instead of guessing.
- **A subgraph `ARRAY` input works** (`image_ming_image_01_design_image_edit.json` ships one): append the entry to
  both `definitions.subgraphs[k].inputs` and the instance node's `inputs`, set the internal links' `origin_slot` to
  that input's index in the subgraph `inputs` array — then confirm in `p.output` that the inner node shows the outer
  node's id (e.g. `["25", 2]`) and not nothing.
- `app.canvas.openSubgraph(node)` throws `e.attachCanvas is not a function` on the current Vue renderer, so verify a
  subgraph edit through that API dump plus a geometric check (no node-box overlaps, new nodes inside the group
  `bounding`) rather than a screenshot.
