# Note copy standard (workflow notes / MarkdownNote)

Any workflow JSON note: a shipped `workflow_templates` file, or a local export. Repo-side sync (index io, locales):
the repo's `managing-templates` skill.

## Length and structure

- A simple graph can omit notes. For each note, check that it still helps after replacing the demo prompt and media. Remove story summaries, sample dialogue and shot lists. Preserve model links, file trees and input downloads.
- Rich `MarkdownNote`: model intro, per-parameter explanation, subgraph entry, step-by-step usage; cap **~1,500
chars**.
- Skeleton: purpose → three wiring steps (`Load Video` -> **Node** -> `Save Video`) → parameters as **bullets**
→ run-stopping constraints only.
- Delete: QA history ("measured on this graph", pixel/time outputs), tooltip restatement, already-bulleted
limits.
- Keep: frame/duration caps, size/aspect rules, run-failing limits.
- Cut list + audit: `references/note-copy-brevity.md`.

## A mode-switchable graph: the note carries the switches

When ONE graph replaces a set of near-duplicate variants, the note is the manual the variants used to be. It must
name, per section: what the section does, which widgets the user actually edits, every switch with the **exact UI
action** (`select the ABC node, Ctrl+B, set use_abc = false`), and what the graph cannot do at all. Still inside the
~1,500-char rich-note cap: measured run times, hardware, sample text and QA history go in the hand-off message or a
README, never in the note (the numbers change with the card, the note does not).

- **Colour pair is `"color": "#222"`, `"bgcolor": "#000"` written on the node.** A `MarkdownNote` is built with the
  yellow pair, so an untouched note reads as a partner/API node on a dark canvas. Any other dark hex is off-palette
  and fails `scripts/check_wf_colors.py`.
- A "thin note" complaint is about **missing capability copy**, not about needing prose: add the per-section role +
  the switch table, not adjectives.

## Model intro note: its own note, never folded into the download note

A model-intro note and the `Note: Model Links` note that already ships in the graph are **separate notes with
disjoint jobs**. Never merge them, and never restate the other one's content:

| note | owns |
|---|---|
| `Note: Model Links` (usually already present) | repo links, per-file links + size, `## Model Storage Location` tree, `## Report Issue` |
| model intro note (new, standalone) | positioning, highlights, pipeline/settings tables, prompting tips, **one line** naming the repos |

Skeleton:

1. `# <Model> · <Task>` + one paragraph: what the model is, what it is good at, the one thing it does that others don't.
2. `## Highlights: 3 bullets, each a capability plus the number that proves it, attributed to the vendor's own
   evaluation ("+10% overall aesthetic quality over U1.5 in subjective user evaluations"). Keep the claim's scope;
   do not round it up to "much better" and do not invent benchmarks.
3. `## … Pipelines` / `## Sampling settings` tables **only when the graph actually ships those options** (two
   pipelines, Turbo vs Quality, PE toggle): read the numbers from node `widgets_values` (steps, CFG, loop pass
   count, default resolution), never from the vendor one-pager.
4. `## Prompting tips`: the 2-3 rules that change results (quote on-image text verbatim, when to switch a feature on
   or off, what the model was trained on).
5. `## Model Repos`: 2-3 bullets, repo + what it holds (`…/SenseNova-U1: checkpoint and 8-step Turbo LoRA`).

Leave out entirely: the file list, storage tree, per-file sizes and `Report Issue` links (other note), pricing, and
any "update ComfyUI first" boilerplate already in the download note. When the intro names a checkpoint filename that
is an `rc`/preview build, say so once so a rename does not silently invalidate the note.

## Numbers come from the schema, not from the old note

```bash
<ComfyUI checkout>/comfy_api_nodes/nodes_<vendor>.py   # search "class <NodeName>", tooltip/min/max
```

Every constraint must trace to a `tooltip` or input bound; add the ones a note lacks. Source order: `define_schema` in `nodes_<provider>.py` (ranges, tooltips, combos) →
`<comfyui-docs checkout>/docs/built-in-nodes/<NodeClass>.mdx` (per-input tables, display names) → vendor API docs + HF card
(language count, clone length, tags); partner-node facts (mode locks, render reuse, retention) from
`description`/tooltip, quoted not invented.

## Input assets block

Always **first**, right after the `## Title`, before the opening sentence:

```markdown
## Video Upscale: Some Model

**Input Assets**
- [file.mp4](https://raw.githubusercontent.com/Comfy-Org/workflow_templates/refs/heads/main/input/file.mp4) — required (`input/file.mp4`)

One-line purpose -> wiring -> ...
```

- Untitled note: block on line 1.
- Text-only graph: `- none — this template starts from text.`
- Report section last? Insert above it, never append.

## Editing mechanics

- Replace against the **raw JSON text** via `json.dumps(old)` / `json.dumps(old, ensure_ascii=False)`: non-ASCII
has one stored form; a wrong guess replaces nothing (unchanged length = the tell).
- Never `json.load` + `json.dump`: reformats indent and inline arrays; one edit = a thousand-line diff.
- After writing: `json.loads` proves it parses; assert `widgets_values[0] == widgets_values_named.text`
(frontend renders `named`; an empty-string `named` is inconsistent) across **every** `MarkdownNote` in the graph,
not just the one you edited. One export can carry the `named` dict on several notes while you update only the note
whose id you have in hand — the others keep the pre-edit copy in `named` and render as if nothing changed, so the
file on disk "has the new text" and the canvas shows the old one. Loop the nodes, sync each dict, then assert.

## Reporting

Report before/after char count, deletions, why; flag stale covers.

### Note Node Format

- `Note` plain text; `MarkdownNote` markdown-rendered (links supported); text in `widgets_values[0]` (STRING
`text`), `properties` usually `{}`
- Order not fixed; when editing do **NOT** touch id / pos / order / size
- **Workflow notes must use `MarkdownNote` type (not plain `Note`) so the copy renders as markdown.** Convert via
  `"type": "MarkdownNote"`. Rendering: `marked` (`markdownRendererUtil.ts`), GFM tables, `_blank` links. Rich-note
  content + cap: `## Length and structure`.

## Note Copy Guidelines

- **No pricing, billing or credit language in a template note**: no "pay per use", "billed per character", "free
  during preview", "costs half as much", no $ amounts, no "credits". Say what the node needs ("sign in with your
  ComfyUI account before queueing"); pricing stays on the pricing page. `turbo is faster` ok, `turbo costs half as
  much` not.
- Briefly state **what the workflow is and does** — nothing more.
- **Always English**, like launch copy; never ask about Chinese.
- **Colons, not em dashes** (the user wants fewer `—`, more `:`): "Random seed — set a fixed value" → "Random seed:
  set a fixed value".
- Borrow wording from one-pagers (LTX-2.5: "open video generation model — fast, local-first, built for
production").
- Model Links notes: filenames from node `widgets_values` COMBO values + official repo link
(`huggingface.co/Lightricks/LTX-2.5`).
- **Name a control by the widget string the user clicks, not its tooltip, vendor name or node class**: a dynamic
combo serializes as `inputs` / `model` → say `inputs` and quote the "Number of dialogue entries" tooltip
separately; ids are literal (`eleven_v4`); bolded names must match `display_name=`: `SaveAudioAdvanced` = "Save
Audio (Advanced)", not "Save Audio"; "the ByteDance Seedance 2 node" is wrong for "ByteDance Seedance 2.5 Draft
to Final Video".
- "What do I type" is not "how do I make this node do it": above the prompt section add usage — the driving
combo (1–10 entries, own text box + voice socket each), all entries filled or the run fails, one more upstream
node (`ElevenLabs Voice Selector`), the active vs bypassed group (`Option 1: Use Preset Voice` / `Option 2:
Create a Voice Clone`, Ctrl+B to un-bypass), the output node; sample count (`1 to 8 recordings`) from
`define_schema`.
- **Replace placeholder demo text**: for prompt techniques (audio tags, bbox/JSON builders, enhancer prompts)
put the original sample directly in the input widget. Explain only required syntax or connections in a note.
Never paste vendor doc examples verbatim into a shipping template.
- **Multi-entry nodes: every entry filled** — N text widgets (ElevenLabs Text to Dialogue, script/rows nodes)
ship a demo per row: one line per entry, not a paragraph in the first box. Texts sit at entry indices in
`widgets_values` and dotted keys (`inputs.text1`, `inputs.text2`); keep the entry count (`inputs: "2"`)
and voice links, total under the API limit (2,000 chars for Text to Dialogue).

## Reviewing an Existing Note (copy check / proofreading requests)

One workflow file handed over with "is this note written correctly?" (typos, unclear steps, non-native English):

- **Scope is every human-readable string**: `MarkdownNote`/`Note` text, `groups[].title`, node `title`s, widget
values users read or that become filenames (`filename_prefix`). Report each, even when fine.
- **`%year%`/`%month%`/`%day%` are real tokens** (`compute_vars`): date-stamped prefixes are valid.
- Fix notation: "unbypass" → "un-bypass", "Ctrl-B" → `Ctrl+B`; casing consistent across headings and group
titles ("Stage 1" / "Stage 2", not "Stage One"/"Stage one").
- Reference nodes/groups by exact UI names ("the **Stage 1** group").
