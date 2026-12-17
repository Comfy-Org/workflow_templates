# Editing recipes: ratios, limits, filenames, model metadata

Small, self-contained edits that recur while repairing a workflow file.

## Reducing a size to the simplest ratio (gcd) with core nodes only

`Math Expression` (`comfy_extras/nodes_math.py`, simpleeval) takes ternary `x if cond else y` and `%` but has **no gcd**; output must be numeric (no string building). Loop:

```
Create List [w, h] -> Start Loop (mode simple, num_iterations 24)
  body: Get Item From List 0 -> a, Get Item From List 1 -> b
        Math Expression "a % b if b > 0 else 0"  -> r
        Math Expression "b if b > 0 else a"      -> next a
        Create List [next a, r]                  -> End Loop next_iteration_value + output_value
Get Item From List 0 (= gcd) -> Math Expression "a / b" x2 (w/gcd, h/gcd)
        -> Format Text "{a}:{b}, {c} × {d} px"
```

- `b > 0` guard terminates it (`a` freezes on the gcd at `b`=0); 24 iterations cover every size ComfyUI accepts (worst case Fibonacci pair ≤ 16384 → 20 steps).
- No extra metadata (`comfy_execution/validation.py` derives `_loop_body` / `_loop_end` from links). `Start Loop` → `widgets_values: ["simple", 24, false]` + `widgets_values_named: {"mode": "simple", "mode.num_iterations": 24, "cache_iterations": false}` (For mode `["For", start, max, step, false]`); `End Loop` → `[false]` / `{"accumulate": false}`.
- `Format Text.values.a` takes it; one slot feeds several inputs (`Get Image Size` → canvas, ratio, px text).

## Model download links: author them, then validate with a script

Link lives in `properties.models`.

```json
"properties": {"Node name for S&R": "UNETLoader",
  "models": [{"name": "fibo2_edit_turbo_int8_convrot.safetensors",
              "url": "https://huggingface.co/Comfy-Org/Fibo-2.0/resolve/main/diffusion_models/fibo2_edit_turbo_int8_convrot.safetensors",
              "hash": "1f6fa7c499191…c3b", "hash_type": "SHA256", "directory": "diffusion_models"}]}
```

- `name` == widget value verbatim (`unet_name` / `clip_name` / `vae_name` / `lora_name` / `ckpt_name`).
- `directory` by family: UNETLoader `diffusion_models`; CLIPLoader/DualCLIPLoader/TripleCLIPLoader/CLIPVisionLoader `text_encoders` (`clip_vision`); VAELoader `vae`; LoRA `loras`; `CheckpointLoaderSimple` `checkpoints`; ControlNet/Upscale/Style `controlnet`/`upscale_models`/`style_models`.
- `hash` = HF **LFS oid** (`GET https://huggingface.co/api/models/<repo>/tree/main?recursive=true` → `lfs.oid`) = `sha256sum`; never invent it or copy a sibling quant's unless bytes match (each quant: own hash + file, `…_bf16` ≠ `…_int8_convrot`).
- Multi-file loaders (`DualCLIPLoader`, `TripleCLIPLoader`): **one entry per file**, in load order.

Validate (from the repository root):

```bash
python3 .claude/skills/editing-workflow-json/scripts/validate_model_links.py wf.json [more.json]     # structure + HF hash + HEAD 200 + size
python3 .claude/skills/editing-workflow-json/scripts/validate_model_links.py wf.json --no-network    # fast structural pass (offline)
```

Checks: `properties.models` present + right entry count; `name` == widget (every multi-file loader entry); `directory` == family; `hash_type: SHA256` + 64-hex; `resolve/…` URL filename matches `name` (query/fragment ignored; remote path need not match `directory`); SHA256 == repo LFS oid at the URL's revision; `HEAD` 200 + byte size. Exit 0 clean / 1 wrong (values shown); `--strict` fails unmapped `*Loader`; gated repos: `~/.cache/huggingface/token`.

**Both scripts (`validate_model_links.py`, `audit_links.py`) walk TOP-LEVEL nodes only**: subgraph loaders print `(no model loader nodes)` / `files=0` and exit `PASS` / `0` (a false negative); check each `definitions.subgraphs[]` (`sg['nodes']` → `properties.models`, `name` vs widget, link invariant vs its `links[]`).

### Filename prefixes: which tokens actually expand

Two different expanders run on a `filename_prefix`, and which one applies depends on the node — never assume.

| expander | tokens | when it runs |
|---|---|---|
| backend `folder_paths.get_save_image_path` → `compute_vars` | `%year% %month% %day% %hour% %minute% %second% %width% %height%` | every node that saves through folder_paths (`SaveImage`, `SaveVideo`, `SaveAudioAdvanced`, **`SaveText`**) |
| frontend `saveImageExtraOutput.ts` (`saveNodeTypes`) | `%date:<date-fns format>%`, `%<node title or "Node name for S&R">.<widget>%` | that 20-type whitelist only, at queue time |

- **`SaveText` is NOT in the frontend whitelist** (whitelist = `SaveImage`, `SaveImageAdvanced`, `SaveSVGNode`, `SaveVideo`, `SaveAnimatedWEBP`, `SaveWEBM`, `SaveAudio*`, `SaveGLB`, `Save3DAdvanced`, `SaveGaussianSplat`, `SavePointCloud`, `SaveAnimatedPNG`, `CLIPSave`, `VAESave`, `ModelSave`, `LoraSave`, `SaveLatent`). In a `Save Text` node `%date:yyyy-MM-dd%` lands in the filename **verbatim**; only the backend set expands there. Same for `POST /api/prompt` on any node — the frontend pass does not run, and `%year%`-style tokens work for both paths.
- Date format is date-fns style: `yyyy`/`yy` year, `MM` month, `dd` day, `hh` hour (24-hour `getHours`), `mm`/`ss`; no `HH`, no milliseconds, no timezone; separators are literal. A wrong-case token (`YYYY`) is left in the filename instead of erroring.
- Widget tokens read **widget values at submit time** — they can never carry a node's runtime output; characters invalid in filenames are replaced with `_`.
- **Linking `filename_prefix` removes both limits**: the backend still runs `compute_vars` on whatever the link delivers, so a `Format Text` (`f_string` = `Meshy_%year%%month%%day%_%hour%%minute%%second%_{a}`, `a` = a runtime STRING such as a partner task id) yields `Meshy_20261125_203348_TASKID0123_00001.txt`. Use this shape whenever a runtime id has to sit in the filename.
- The trailing `_00001` counter is always appended; no token removes it.
- **Multi-file runs** (one file per map / variant): `patina/%year%%month%%day%-%hour%%minute%_<what it is>`. Say which node writes what: a generic `output` or differing per-node prefixes defeats it.
- **Name each save node after the slot it consumes, not its neighbour.** Duplicated saves drift: measure from links (`[(n['id'], [l[2] for l in links if l[3]==n['id']])]`), compare to the producer's `output_name` list.
- Verify without a run: `env -u PYTHONPATH <venv>/bin/python -c "import folder_paths; print(folder_paths.get_save_image_path('x/%year%%month%%day%-%hour%%minute%_tex','output',1024,1024))"`; `graphToPrompt().output` shows the strings.
- Verify against a live server (no models, instant): `python3 .claude/skills/editing-workflow-json/scripts/check_filename_tokens.py <port>` posts a one-node SaveText probe and prints the filename it produced — `--linked` probes the linked-prefix path, and a `%date:` that survives in the printout proves that node's expander skips it.

### 3D sockets: a path string is not a model

- **Meshy partner nodes emit four different things**: `model_file` (**STRING**, a filesystem path), `meshy_task_id` (`MESHY_TASK_ID`), `GLB` (`FILE_3D_GLB`) and `FBX` (`FILE_3D_FBX`). Only a STRING-typed input takes `model_file`, and in the 3D category that is exactly the **deprecated** `Preview3D` (`Preview 3D & Animation (DEPRECATED)`, `is_deprecated=True`). Everything else — `Preview 3D (Advanced)`, `Save 3D (Advanced)`, `Get 3D Components`, `Tripo Import Model`, the Tencent 3D nodes — wants `FILE_3D_*`, so wire `GLB`/`FBX` and leave `model_file` alone. Full socket map: `references/3d-node-graphs.md`.
- **`Preview 3D (Advanced)` deliberately has no path field**: `model_3d` (the FILE_3D union) plus `viewport_state` (`LOAD_3D`), with `model_3d_info` / `camera_info` optional. `LOAD_3D` is a frontend viewport widget (`load3dWidgets.LOAD_3D`), not a linkable path — the node owns its camera and zoom state, so "it does not read my model path" is the design, and the required `viewport_state` is satisfied without wiring anything. To preview a file on disk, go through `Load 3D (Advanced)` / `Load 3D` — their `model_file` is a **COMBO listing `input/`**, not a text field — then link `model_3d` downstream.
- **Two 3D families, not interchangeable**: `FILE_3D*` (file-backed) vs `MESH` (in-memory). `DecimateMesh / RemeshMesh / UnwrapMesh / PaintMesh / ApplyTextureToMesh / Bake* / RenderMesh / MergeMeshes / FillHoles / WeldVertices / MeshSmoothNormals` take `MESH` only — bridge with `Get 3D Components` (`FILE_3D_GLB → MESH`) or `Load 3D`. `SaveGLB.mesh` and `Save3DAdvanced.model_3d` accept the file types directly.
- **Partner follow-ups key off the id, not the file**: `MeshyRefine / MeshyRigModel / MeshyTexture / MeshyTextureN1 / MeshyTextureMultiView` take `meshy_task_id`, `MeshyAnimateModel` takes `rig_task_id`. Chain them from the id sockets; the model file is only needed at the preview/save end.
- Read the accepted union from `/object_info/<Node>` → `input.required.<name>[0]` (a comma-joined type string), never from the link colour on the canvas.

### Core text/JSON limits worth knowing (checked against a live server)

* `Convert Dictionary to String` / `Convert Array to String` = `json.dumps(..., indent=indent or None)` — real JSON for regexes.
* `Extract Text from JSON` (`JsonExtractString`) is **not** a nested-key reader: a nested key returns `''`, a nested object a Python `repr` (single quotes), not JSON. Feed a needed nested list directly (second wire).
* **A keyed extract is the fragile half of any "LLM writes JSON" chain.** It needs the *whole* reply to be valid JSON and it returns on the **first object it can parse** — a reply that lost its closing brace, gained a ``` fence or a trailing sentence yields `''` with no error, and the encoder downstream silently gets an empty prompt (noise output, no exception). The generator has its own empty path: `TextGenerateV2` returns only the text after `</think>`, so a reply cut inside a reasoning block is `''` even though tokens were produced.
* **`max_length` is an upper bound, not a target** — raising it can never empty an output; lowering it below the reply's natural length truncates the JSON and produces exactly that silent `''`. Measured on one 5 s caption: 600 → cut at 2,465 chars → empty; 900 / 1200 / 1600 / 4096 / 8192 → byte-identical complete reply (~2,950 chars). Size it as "longest caption you expect + 50 %", never as a speed dial.
* **Extract with regex, not with a parser**, when the reply has to survive a sloppy model: `RegexExtract` (`mode: First Group`, `dotall: true`) pattern `"refined_prompt"\s*:\s*"(.*?)"\s*\}` → `RegexReplace` `\\"` → `"` (one level of unescape; `\\+"` over-unescapes legitimately escaped quotes inside the caption) → `RegexReplace` `[\}"\s]+$` → `}}` (re-closes the object; correct because the schema's last field is a nested object). The non-greedy group plus the `"\s*\}` anchor is what makes it immune to trailing prose, markdown fences, a second JSON blob and a missing inner brace; it still cannot rescue a truncated reply (no closing quote) or one that omits the wrapper key entirely — those are generation knobs, not extractor knobs.
* **Two previews, two names.** Put `PreviewAny` on the generator's raw output *and* on the extracted caption (`Rewriter reply (raw)` / `Caption sent to encoder`). One preview titled "Generated caption" showing the raw outer object makes every reviewer read the closing `"}` as a malformed extra quote — it is the wrapper closing and the extracted field is fine; name the nodes so the question never comes up.
* A preview sitting *between* two nodes is a pass-through link, not a debug ornament: deleting it breaks the chain. Say so in the note, or hang it off a branch.
* Audit loops: a computed count left unlinked (`links: []`) usually pairs with a hardcoded `For … max_iteration`, silently dropping items past the limit. Wire into `mode.max_iteration` / `mode.num_iterations` (both take links) or use `List` mode; verify with one extra item.

### Machine-readable payload vs a text rewriter (upsampler / caption expander)

* **Never route a prompt that carries machine-readable content through an LLM rewrite node.** `Flux3LayoutPrompt`
  appends `Create Bounding Boxes` rows as `[{"id": "obj_1", "bbox": [...], "desc": ...}]`; the Qwen3.5 upsampler's
  system prompt asks for prose "with no greetings, explanations, Markdown, JSON, coordinates, ids or angle-bracket
  tokens". The table and the `<obj_N>` ties are removed **by design** — retitling the prompt does not make it safe,
  because a small model cannot be relied on to copy coordinates verbatim.
* **Gate on the payload, not on a user toggle**, so the rewriting path cannot be reached by accident:
  - main graph: `elements → ComfyNotNode → ComfyAndNode(values.value0 = the enable toggle, values.value1 = not)`
    → `ComfySwitchNode.switch`, `on_true` = upsampler output, `on_false` = layout prompt.
  - inside a subgraph: leave the existing toggle switch untouched and add a second `If/Else Switch` whose `switch`
    is `ComfyNotNode(elements)`, `on_true` = the toggle switch's output, `on_false` = `Flux3LayoutPrompt`. Preferred
    over `ComfyAndNode` there — a promoted subgraph *widget* input does not survive into an autogrow `*` input
    (see `references/ui-json-to-api-and-remote-runs.md` §5).
* **`ComfyNotNode` is the emptiness test for any array**: it returns `not value`, so `[]` → `True`. Use it when a
  branch must fire on an empty list (boxes, references, queued items) — there is no `IsEmpty` node.
* Prove it by running the routing instead of reading it, with no weights: `CreateBoundingBoxes` (+0 or 1 box) →
  layout → gate → `PreviewAny`, submit, and read the selected string out of `/history`.

### How many inputs / reference images a node accepts (autogrow slot count)

- The socket count is a constant inside the node's own file, not in any doc: `grep -rn "Autogrow.TemplateNames\|REFERENCE_IMAGE_INPUT_SLOTS\|IMAGE_INPUT_SLOTS" comfy_extras/nodes_<family>.py` → `len(template.names)` is the hard cap (e.g. reference images on the HiDream-O1 / SenseNova shared node: 100 → `image_1 … image_100`, consumed in numeric socket order, and a batched IMAGE input splits into one reference per frame).
- Then look for a second cap on the model side (`grep -rn "reference" comfy/ldm/<family>/*.py`); often there is none, so the real limit is vision-token budget and VRAM. Answer in that shape: "node allows N sockets, the model code caps nothing, 1-4 is the practical range" — never quote N as a model spec.
- Do not state a vendor maximum you cannot read: an unreleased `Comfy-Org/*` repo answers `401` on both `https://huggingface.co/api/models/<repo>` and a page fetch. Say the card is unavailable rather than inventing a number.

### Loop / array pitfalls (all hit for real)

Fuller log: `references/pitfalls.md`.

* **Option inputs are `mode.<key>`** (`mode.num_iterations`, `mode.max_iteration`, `mode.list`) in API prompt/UI sockets; both take **links** (count → `ceil(1.5*log2(max(w,h)))+2` for Euclid, bbox count per box).
* **A linked `initial_iteration_value` is dropped on load if `inputs[]` order is wrong**: canonical order `parent_iteration, initial_iteration_value, mode, <option inputs in schema order>, cache_iterations`; each link's `target_slot` = that index.
* **`ARRAY` outputs can't be iterated or indexed by generic nodes**: `List` mode runs **once** (`list_item` = whole array); `Get Item From List` raises `IndexError … list index out of range`; only `Convert Array to String`, `Build JSON Prompt (Ideogram)`, `Layers From Bounding Boxes` take `ARRAY`.
* **Hand-written nodes: the frontend is ground truth** — `sourceNode.connect(slot, targetNode, inputIndex)`, then `window.app.graph.serialize()`; copy its serialization (sockets, order, widgets).

### Reviewing a loop graph: read the contract, not the layout

When asked to judge whether an iterative graph is wired correctly, do not reason from the picture.
Read three things in this order, then map every link by NAME.

1. **The loop nodes' own schema** (`comfy_extras/nodes_loop.py`, `/object_info/StartLoop`):
   `StartLoop` outputs `iteration_index, is_first, is_last, list_item, current_iteration_value`;
   `EndLoop` inputs are `output_value`, `next_iteration_value`, `terminations.*`, and `accumulate`.
   `current_iteration_value` is `initial_iteration_value` on the first pass and
   `next_iteration_value` afterwards, so **any per-iteration state (latent, conditioning, counters) must be
   carried explicitly** — nothing is carried implicitly.
2. **The body node's runtime guards** (e.g. `SenseNovaConditioning`: `pending_image` requires `samples`,
   and samples supplied when no image is pending raises). The loop's switch must reproduce exactly that
   polarity: previous latent on passes after an image request, `None` otherwise.
3. **Then map links by input name**, from the node JSON's `inputs[].name` / `outputs[].name`, never from
   slot order or from `/object_info` order — dynamic-combo widgets renumber slots, so `target_slot: 4`
   is meaningless until it is resolved to a name.

Facts that decide most of these reviews:

- **`accumulate: false` makes `EndLoop` emit the LAST iteration's `output_value`**, which is what a decoder
  that reads the final state expects. `accumulate: true` collects one output per iteration.
- **`terminations.*` are dependencies, not stop conditions.** They exist to force a node to run each pass
  (a preview, a counter); they do not break the loop early. "Up to N passes" therefore means "always N body
  executions" unless the body itself short-circuits.
- **A lazy `ComfySwitchNode` gates execution, not just selection.** When the switch is false the unselected
  branch's upstream node is never evaluated, so gating a sampler's latent through `switch=image_requested`
  genuinely skips the sampling after a stream finishes. This is also why reading an out-of-range
  `GetItemFromList` index inside the skipped branch does not throw.
- **A shorter first-pass carry list is a latent bug.** If `initial_iteration_value` packs 2 items while later
  passes pack 3 (the third being the previous latent), the index-2 read only survives because the switch is
  lazy. Fill every slot on the initial list, or read index 2 outside the branch; otherwise any non-lazy
  rewire turns the first pass into `IndexError: list index out of range`.
- **Verify by number of passes and final artefact, not by inspecting the canvas.** A correct
  generate/review/refine loop produces one more model call than images: the last pass may only review.
  If the decoded output is the first pass's image, the output switch is reversed; if passes run after the
  stream reports finished, the sampler is not gated.

### Deprecated node swaps: check, swap, and prove the replacement is released

- **Zero tolerance — a graph that queues is not a graph that ships.** Read the flag from a running instance
  (`curl /object_info/<Class> | jq '.[].deprecated'`) or from source (`grep -n 'is_deprecated=True'
  comfy_api_nodes/*.py`) before adding a node, and re-check the finished graph. A bypassed (`mode: 4`) node still
  ships; the rule covers it.
- Known swaps: `ImageBatch` → `BatchImagesNode` (autogrow `images.image0`, `images.image1`; extra empty slots carry
  `"shape": 7`), `ImageCrop` → `ImageCropV2` (one `crop_region` widget `{x,y,width,height}`, not four ints; for a
  whole NxM sheet prefer `SplitImageToTileList` + `RebatchImages`, `references/grid-to-animation-and-alpha.md`),
  `PrimitiveString` → `PrimitiveStringMultiline`, `TextGenerate` → `TextGenerateV2` (wrapper nodes such as
  `TextGenerateLTX2Prompt` keep their own node id and are NOT deprecated — never bulk-swap a family),
  `SaveAudioMP3`/`SaveAudio` → `SaveAudioAdvanced` where the graph already uses it, `Preview3D` → `Preview3DAdvanced`
  (widgets `["", 1024, 1024]`; feed `model_3d` from the **3D-file** output, not the path STRING).
- **Prove the replacement exists in a RELEASED ComfyUI before swapping**:
  `git show v<latest>:comfy_api_nodes/nodes_<family>.py | grep -c <Replacement>` decides it — set `minComfyUIVersion`
  to that release, or to the **next** version when the node is master-only. An ancestor test lies when the tag
  carries a cherry-picked copy of the commit.
- **Partner-node swaps usually change graph shape**, not just the type: an input the new node lacks (a config
  side-node) or an output the old one had (a `voice_id`) deletes nodes and links and invalidates note copy —
  re-check serialization and widget order on the swapped graph.
- **When the only valid swap costs teaching content, don't restructure on your own.** Dropping a bypassed demo
  branch that produced a value the new node no longer exposes is a product decision: lay out the trade-off, then
  take the answer — "leave this workflow alone" is a legitimate outcome and the compatibility report keeps one
  warning for it.
