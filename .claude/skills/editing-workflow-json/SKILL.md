---
name: editing-workflow-json
description: "Edits an existing ComfyUI workflow JSON safely and lays it out the way this repo ships templates. Use when asked to: group a workflow, add groups to a workflow, tidy or re-group a workflow, lay out a workflow, fix broken links in a workflow, repair a workflow JSON, edit a note in a workflow, change a workflow parameter, wrap a chain into a subgraph, audit a template's wiring, explain why a template will not load. Triggers on: group workflow, workflow groups, layout workflow, workflow json edit, broken link, link integrity, subgraph, node size, note copy, template layout."
---

# ComfyUI Workflow Editing

Maintaining, updating and repairing ComfyUI workflow JSON (the frontend's graph format).

**This file is the hub: acceptance rules, the edit/verify loop and a routing table; everything else is in
`references/` — load the one for the task.**

> **Language rule: ALL workflow note copy and every update to this skill is written in English** — shipped templates
> are English-only; never ask about a Chinese version.

## House rules for workflow edits

- **Never replace a node's own name.** A custom `title` keeps the UI display name plus at most a parenthetical hint
  (`Int (Turbo steps)`); numbered stage names (`1. Trim…`) and bare names (`Fit 4x2 Grid`) hide the type too.
  **The default is no `title` at all** — order/role belong in the **group** title.
- **Keep simple workflows ungrouped.** A short input → model → output chain needs no frames.
  A note or a second save node does not change this. Use groups only to distinguish meaningful stages
  or branches in complex graphs. Give them short noun phrases and number them in reading order.
- **For grouped workflows**, compute each `bounding` from its members as
  `[min(x)-30, min(y)-100, max(x+w)-min(x)+60, max(y+h)-min(y)+130]` for standard headers.
  Leave **40 px of visible space** between the group header and the first node's title bar.
  At scale 1, verify the gap after rendering. Check containment and adjacent groups again.
- **Check empty and populated previews.** Give expanding save nodes separate columns. Measure note
  content to its last rendered element and leave a small bottom margin.
- **Promote every model selector through all subgraph levels.** Users must be able to see
  and change each model on the main canvas, even for optional or disabled branches.
  Group promoted controls by feature on the closed subgraph card. Keep each toggle,
  model dropdown and related settings together with no unrelated controls in between.
  Verify the [model selectors](references/subgraphs.md#model-selectors) after every loader change.
- **A mode switch is a switch on ONE graph, not another file.** Variants differing only by a widget value ship as
  one graph whose note carries the switches; separate files only when the family or wiring changes. **Ship only
  shipped files** — presets, reference export, test renders go to `<task>-work/`.
- **Socket names carry meaning**: no `image` + `_image` mix, no MASK suffix (the badge shows the type), no unused
  outputs. **Model-intrinsic widgets stay at their default** (training resolution, a model's fixed prompt).
- **Colour is a spotlight, not a legend.** Default frames (omit `color`, or `#3f789e`); at most one core group red
  `#A88`; `#444` = bypassed path; never one colour per module. Notes black `#222`/`#000`, never yellow (`#432`/`#653`
  is the api_node pair, so a yellow note reads as a partner node); one hero node `#322`/`#533` only on a complex graph
  (`references/layout-and-groups.md`).
- **Never ship a deprecated node** (zero tolerance, bypassed `mode: 4` nodes included) — the flag, swap list and
  proving the replacement is released (`minComfyUIVersion`): `references/editing-recipes.md`.
- **Partner-node swaps change graph shape** (a lost config side-node, a dropped `voice_id` output) — re-check nodes,
  links and note copy; when the only valid swap costs teaching content, lay out the trade-off rather than
  restructuring.
- **A standing string is `Text (Multiline)`, never `Text`**; single-line only for short fixed values.
- **One note per purpose.** The model intro is its own `MarkdownNote`; links, download tree and `Report Issue` stay
  in `Model Links`. Two nodes needing explanation = **one note per node**, beside it, titled with its display name
  (`references/note-copy-standards.md`, `references/note-copy-brevity.md`).
- **Never write `null` into a schema-typed slot field** (`"slot_index": null` breaks the frontend's zod schema and
  silently degrades to legacy mode); omit the key — the index is the array position.
  `scripts/validate_workflow_schema.mts` catches it, repo CI does not.
- **A machine-readable payload never passes through a text rewriter** — JSON layout tables and `<obj_N>` blocks must
  reach the encoder verbatim; an LLM upsampler strips them by design. Gate structurally (boolean from "list is
  empty" into a switch), never via its prompt (`references/editing-recipes.md`).

## Note node placement (hard rule)

Put `MarkdownNote` / `Note` **left of the graph**, top-aligned with the topmost node, with a real air gap:
`pos = [leftmost_node.x - note_width - 120, topmost_node.y]`. Never park it under the nodes (grows the canvas a full
screen taller). A `MarkdownNote` does not auto-grow — measure the rendered height
(`references/note-authoring-and-render-verification.md`) and re-shoot after editing. The frontend's `Graph`
breadcrumb and sign-in banner graze a top-aligned leftmost note on auto-fit: the frontend, not a layout bug.

For every MarkdownNote, store the same nonempty Markdown in `widgets_values[0]` and
`widgets_values_named.text`. An empty named map can render a blank note in Nodes 2.0 even
when the positional text exists. Verify visible text after loading, then measure the last
element. For stacked nodes, check actual rendered gaps including the title bars and players.

Only add a note when it helps users configure or run the graph. A simple text-to-video API graph
can ship without a note. Keep model capabilities, required inputs, setup, mode switches and relevant
parameter constraints. Keep sample prompts in their widgets and scene descriptions out of notes.
For file inputs, retain raw GitHub download links matching the loader filenames and files in `input/`.
When a preview embeds workflow metadata, check its notes too.

For new motion examples, use a fresh source video unless the user approves reuse. Check existing
workflow references and input files before submitting a paid run.

## Routing table

| task | load |
|---|---|
| build / lay out / save / run a graph in a live frontend tab; screenshot | `references/building-workflows-in-ui.md` |
| explain someone else's workflow (vendor example, other repo) | `references/inspecting-workflow-graphs.md` |
| lay out / re-group a graph: frames, grids, gaps, sizes, fit, colour; tidy a hand-off export | `references/layout-and-groups.md`; when adding groups to a complex graph → `scripts/make_groups.py` → `scripts/layout_grid.py` |
| multi-case graph (caption per case, 2-col block grid) | `references/layout-and-groups.md` §Multi-case + `scripts/layout_cases_grid.py` |
| 3D graph: `model_file`/`GLB`/`MESH` sockets, `Preview 3D` vs Advanced, Meshy/Tripo | `references/3d-node-graphs.md` |
| template broke after an edit — links, ids, slots, sockets, hidden links | `references/link-integrity.md` |
| UUID nodes, promoted subgraph inputs, wrapping a chain, instancing N times, N variants | `references/subgraphs.md` |
| NxM sprite sheet → looping animation, flat key colour → alpha | `references/grid-to-animation-and-alpha.md` |
| write, shorten or proofread note copy | `references/note-copy-standards.md`, `references/note-copy-brevity.md` |
| confirm a note is not clipped / measure rendered height | `references/note-authoring-and-render-verification.md` |
| gcd ratio, filename-prefix tokens, text/JSON limits, loop pitfalls, deprecated swaps, model download metadata | `references/editing-recipes.md` |
| dedicated single-model variant: drop the switch + fallback, rewire straight | `references/dedicated-variant-rewiring.md` |
| swap a loader's file (bf16 → int8) and everything that mirrors it | `references/model-swap-in-ui-workflow.md` |
| canvas export + remote GPU: ssh -L, UI JSON → API prompt, `graphToPrompt()` rewire proof | `references/ui-json-to-api-and-remote-runs.md` |
| a bug that cost a real round-trip (before "simplifying" a chain) | `references/pitfalls.md` |
| node `title` naming, display-name table, serial numbers, byte-safe edits | `references/node-titles.md` |
| loads "wrong" / fails zod (`received null`), `widgets_values: null`, hand-built validation | `references/workflow-schema-validation.md` |
| LLM caption JSON empty/broken: `max_length`, `</think>`, the 4-step regex guard chain | `references/llm-json-extraction-guards.md` |
| opening the PR: template vs docs rules, translations, assets, validators, CI, PR body | `references/contributing-prs.md` |

Scripts (run them, don't eyeball): `scripts/check_wf_links.py`, `scripts/check_wf_colors.py`, `scripts/layout_grid.py`,
`scripts/make_groups.py`, `scripts/layout_cases_grid.py`, `scripts/measure_nodes.py`, `scripts/measure_notes_true.py`,
`scripts/shoot_graph.py`, `scripts/note_length_audit.py`, `scripts/check_filename_tokens.py`, `scripts/audit_links.py`,
`scripts/validate_model_links.py`, `scripts/validate_workflow_schema.mts`, `scripts/linkfixer_audit.test.ts`;
docstrings state each contract; `check_wf_links.py` is top-level only, `check_wf_colors.py --strict` fails warnings.

## Core Principle (always follow)

**Check for existing nodes BEFORE deciding to add new ones.** Many workflows ship with placeholder Note nodes (`Note: About XXX`, `Note: Model Links`) with an empty `widgets_values`. Update the widget value — don't invent nodes or over-research.

## Safe Editing Workflow

0. **A part the user declares fixed is a contract**: edit only the layer asked for, and prove the rest untouched
   (print the fixed nodes' `widgets_values` byte count before and after).
1. List all `*.json` in the target folder; `json.load` each to confirm it parses
2. Find existing Note nodes (`grep -c '"type": "Note"'`), print each Note's id / title / widgets_values
3. **Write every widget value into BOTH `widgets_values` and `widgets_values_named`** — the canvas loads the **named** dict; editing only the list leaves the node showing its old value. Mirror both and print the named dict.
4. Check the lossless round-trip: `json.dumps(data, indent=2, ensure_ascii=False) == original`; write back the same way (`json.dump(data, f, indent=2, ensure_ascii=False)`, trailing newline only if the original had one) and confirm only the intended fields changed
5. Re-load to verify the JSON parses; print each Note's new content
6. **Verify markdown renders**: `marked` ships in `the ComfyUI frontend checkout's node_modules` — assert the expected heading/bullet/fence/link counts, no literal ``` fences

Batch edits across files: one Python script (ABOUT dict by filename, shared MODEL_LINKS).

## Verifying a workflow change for real against a local ComfyUI

When available, use the local `forge2-debug` skill for open-source template testing and
`comfyui-staging` for partner API tests. Keep machine details and credentials outside the repository.
Check mixed workflows for paid nodes before execution.

A local server is usually on `http://127.0.0.1:8188` (`curl -s --noproxy '*' .../system_stats`); `--noproxy '*'` is
**required** — the proxy env swallows localhost.

* `POST /prompt` with `{"prompt": <API format>, "client_id": "..."}`, poll `/history/<prompt_id>`; `Preview as Text`
  → `outputs[<id>]['text']`, `status.messages` the real error. API format: dynamic combo = flat dotted keys,
  autogrow = `inputs.input0` / `values.a`, MatchType = a link.
* **Separate inspection from execution.** Check links, schema, and `/object_info`, then inspect
  `await app.graphToPrompt()` for the intended input names and source slots. These checks do not prove inference.
  `POST /prompt` can start work immediately and incur charges. Only submit for an authorized run and inspect
  `node_errors` and the returned prompt's history. Never clear a shared queue or interrupt other jobs to validate a graph.
  Canvas→API conversion and remote runs:
  `references/ui-json-to-api-and-remote-runs.md`; never hand-convert dynamic-combo / matchtype / autogrow graphs —
  let the frontend convert on its public URL.
* When the user works against a remote GPU box, an empty local checkpoint list is normal — probe the remote
  `/object_info/<Loader>` first (`references/ui-json-to-api-and-remote-runs.md`). To test an edit without a model,
  extract only the touched nodes, convert to API format and feed upstream values with `Primitive Int` — that
  exercises ids, links and **slot indices**.

## Workflow JSON Structure Cheatsheet

Top-level fields: `id`, `revision`, `last_node_id`, `last_link_id`, `nodes`, `links`, `groups`, `config`, `extra`, `version`.

Node fields: `id`, `type`, `pos` [x,y], `size`, `flags`, `order`, `mode`, `inputs`, `outputs`, `properties`, `widgets_values`, optional `title`.

- **Legacy nodes**: `type` is a name, e.g. `SaveVideo`, `LoadImage`, `KSampler`
- **New UUID nodes** (comfy-core 0.30+): `type` is a UUID string, `properties.cnr_id` names the source; definitions come from the backend registry — don't resolve UUID→name locally, infer from inputs/outputs/widgets
- **SaveVideo** `widgets_values[0]` is the output path (e.g. `video/LTX_2.5_t2v` → T2V); **LoadImage** `title` distinguishes roles

## Node Titles

A custom `title` hides the node type in the header, so the node becomes unfindable in search. Keep the node's own
name plus a parenthetical hint only (`Replace Text (Regex) (count the boxes)`, `Int (Width)`), display name the UI
shows, never the raw `node_id`; default: no title. Naming table and byte-safe edit:
`references/node-titles.md`.

## Submitting a prompt for review

**Always ship the full UI graph.** When queueing programmatically (`POST /prompt`), pass the canvas in
`extra_data.extra_pnginfo.workflow` alongside the API prompt:

```python
body = {"prompt": api_prompt, "extra_data": {"extra_pnginfo": {"workflow": ui_graph}}}
```

The API prompt alone executes but leaves the queue entry with no canvas — "Open as workflow in new tab" does nothing
and the user cannot review the run. Assert the downloaded PNG carries `prompt` and `workflow`.

## Self-update protocol (do this without being asked)

> A dedicated single-model variant is one straight path: no `ComfySwitchNode` + `PrimitiveBoolean` + fallback
> scheduler — that pattern belongs to general templates (`references/dedicated-variant-rewiring.md`).

This skill is the project's memory for workflow-JSON work. The moment a task teaches you something that would have
saved a round trip — a node family, a serialization quirk, a validator behaviour, a preference, a dead end — patch
the skill **in the same turn**. Don't ask; don't wait.

| what you learned | where it goes |
|---|---|
| serialization fact, node family, validator behaviour, editing order, note preference | the `references/<topic>.md` that owns it; hub keeps only rules every edit must follow |
| a one-line gotcha | `references/editing-recipes.md`, or a new row here |
| repo-level flow (index/bundles/manifest/CI/PR/archive/publish, `minComfyUIVersion` or migration sweeps) | `managing-templates` / `managing-releases` skills |
| a check or transform you ran more than once | ship it under `scripts/`, then name it |

**Budget: SKILL.md ≤ ~15k chars** — it is loaded whole on every trigger; past that the lesson goes into the matching
reference with a routing row. Entry format, no session narration: `<trigger / symptom> -> <root cause> -> <fix that
worked> -> <how to verify>`. Keep hard numbers (counts, node ids, socket names, file names); never PR numbers, dates,
"today I…" or a narrative.

* Patch the section that owns the topic; new sections only when nothing fits. One fact per bullet; past ~4 lines
  move detail to `references/<topic>.md` and keep a pointer.
* Found the correction to something the skill got wrong? **Rewrite that text in place.**
* Cross-link only for common traps: one line pointing at the owner. Skill text and note copy stay English.

## Maintenance Reminder (important)

**Templates live in `this repo` (often a `template-update-*` branch); a file pasted from `a local export` is often byte-identical (`diff` first). Names and registrations live in `index*.json` plus `bundles.json`; flag name-vs-graph mismatches and pending translations in `scripts/data/i18n.json`.** When the user says a template can no longer work (deprecated node, refused route), report it and propose options — don't archive or delete a published template on your own (archiving breaks docs `?template=<name>` links and rewrites locale indexes); ask once, with the docs impact.
