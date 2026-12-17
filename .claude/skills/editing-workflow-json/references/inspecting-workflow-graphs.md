# Inspecting a ComfyUI workflow graph

Use when the task is to *explain* a workflow — what it does, how variants differ, what it
needs before it can run — rather than to edit it. Especially for JSON pulled from another
repo, a branch, or a vendor example folder.

## One-pass dump

```python
import json, glob
for p in sorted(glob.glob('*.json')):
    d = json.load(open(p))
    print('=' * 70, p, '| nodes:', len(d['nodes']))
    for n in d['nodes']:
        print(f"  #{n['id']} {n['type']:26s} mode={n.get('mode')} "
              f"{n.get('title') or ''} | {str(n.get('widgets_values'))[:140]}")
```

- `mode`: `0` active, `2` muted, `4` bypassed. A bypassed node (typically an optional
  upscale or resize) is OFF in the shipped defaults — say that, don't describe it as part
  of the active pipeline.
- `d['groups']` carries the author's own section titles — cheaper and more accurate labels
  than you inventing your own.

## Node titles and widget values lie; the link table doesn't

- If a node's input socket is linked, the stored `widgets_values` entry for that input is
  NOT the effective value — the link wins. Quoting the stored value is the classic wrong
  answer.
- Resolve `ComfySwitchNode` before describing behaviour. Inputs are `on_false` / `on_true` /
  `switch`; build the link map and print, per switch, where each branch comes from, what
  drives it, and which node consumes the output:

```python
links = {l[0]: (l[1], l[2], l[3], l[4]) for l in d['links']}  # id -> (from_node, from_slot, to_node, to_slot)
```

  Why this matters concretely: a family of files named `*-turbo` had an `Enable turbo`
  PrimitiveBoolean defaulting to `False`, so out of the box they ran the BASE checkpoint at
  50 steps / CFG 4 — the 8-step LoRA path only engaged when the toggle was flipped, even
  though the sampler widgets still displayed 8 steps / cfg 1.
- General rule: name-based inference (`-turbo`, `-fast`, `-8step`) is a hypothesis; the
  wiring is the evidence. Say which one your statement rests on when the README is silent.

## Loop / iterative graphs

Shape: `StartLoop` + `EndLoop` + `CreateList` (initial values) + `GetItemFromList` (per
iteration) + `CreateList` (next values).

- `StartLoop.widgets_values` is `[mode, iterations, parent_iteration]` — `['simple', 5, False]`
  is simple mode, 5 rounds. That number is the cost multiplier; always name it.
- The "previous <thing> (none on first)" switch driven by `StartLoop.is_first` is what
  carries state between rounds. Describe the graph as "N-round loop feeding the previous
  latent back", never as a single pass.
- A switch fed by a model node output (e.g. `image_requested`) gates whether sampling runs
  at all in a round — that is the interesting part of the mechanism, not the node count.

## Variant comparison table

When several variants of one model ship together, the axis the user cares about is input
form and whether it iterates — not node count. Lead with a table:

| file | input | structure | checkpoint |
| --- | --- | --- | --- |

with cells like "text only", "image + instruction", "single pass", "5-round loop". Node
count belongs in a footnote if anywhere.

## Model dependency list

Collect widget values from `CheckpointLoaderSimple`, `UNETLoader`, `CLIPLoader`, `VAELoader`,
`LoraLoaderModelOnly` — that set IS the "what to download" list to hand the user. Then check
`ComfyUI/models/{checkpoints,loras,text_encoders}/` before claiming the workflow is runnable;
"downloaded the JSON" and "can run it" are different claims.

Checkpoint quantization matters for planning: if the variants split across BF16 and an INT8
build, the user needs both files to try all of them — say so explicitly.

## Also read the repo's own README table

`apps/comfyui/README.md`-style tables state intended settings and toggle semantics ("switches
from base at 50 steps / CFG 4 to the 8-step LoRA at CFG 1"). Quote them when they exist, and
mark where your graph reading adds detail the README omits — that is the honest split between
reported and inferred.
