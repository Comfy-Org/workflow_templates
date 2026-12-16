# Swapping a loader's file inside a UI-format workflow (bf16 → int8 and friends)

For requests like "I changed this VAE from bf16 to int8, so the links and the copy have to be updated too". In a
UI-format graph (the frontend's own export) one loader value lives in **several places at once**; editing only one
leaves the frontend showing the old value, or links a model in the note that is not on disk at all.

## Where one loader value appears (all of them must change)

1. The real loader inside `definitions.subgraphs[].nodes[]` (`VAELoader` / `UNETLoader` / `CLIPLoader` /
   `LoraLoaderModelOnly`):
   - `widgets_values` (the positional array; the model filename is usually index 0)
   - `widgets_values_named` (the newer frontend's named mirror, e.g. `{"vae_name": "..."}`)
   - `properties.models[0]` = `{name, url, directory}`; `name` must be byte-identical to the filename in the widget,
     `url` must be a resolvable HF `resolve/main/<dir>/<file>` (a private repo answers 401 anonymously — see the
     model download links section in `references/editing-recipes.md`).
2. The top-level **instance node** (when the subgraph is used as one node): its `widgets_values` carries the same
   promoted values, and missing them puts the old value back.
3. A `MarkdownNote`'s **two copies of the text**: `widgets_values[0]` **and** `widgets_values_named.text`. The
   frontend reads the latter; edit only the former and the note keeps the old model link (in practice it also kept a
   dead `## Input Asset` section inherited from the image-edit version), while `json.load` of `widgets_values[0]`
   looks perfectly fine — change both and keep them in sync.

## Self-check (run it after writing)

```python
def walk(o, p=""):
    if isinstance(o, dict):
        for k, v in o.items(): yield from walk(v, f"{p}.{k}")
    elif isinstance(o, list):
        for i, v in enumerate(o): yield from walk(v, f"{p}[{i}]")
    elif isinstance(o, str): yield p, o

leftover = [p for p, s in walk(wf) if OLD_NAME in s]     # must be empty
```

- Counting `count(OLD)` in the file text is not enough: the old value can hide escaped inside `widgets_values_named`
  where a plain grep will not find it.
- Also confirm the instance's combo really lists that filename:
  `curl -s --noproxy '*' http://<instance>:8188/object_info/VAELoader` — on the shared GPU instance bf16 and int8
  are often both installed, so the edit has to match one of them.

## Recording the file size

- `properties.models` has no `size` field convention (zero examples across the template corpus) — do not add one.
- Put the size at the end of the model-link line in the `MarkdownNote`: `- [name](url) (2.93 GB)`, using the note's
  existing unit — Comfy templates use **GiB** (20,970,379,616 B → `19.53 GB`); do not mix in decimal GB.
- Take the value from `stat -c %s` on the instance, not from the HF page or a hint in the filename; for five models
  add one `**Total**: <sum> GB` line.

## Contradictions worth fixing while you are in there

- `Aspect ratio:` names one ratio while `PH3ImageConditioning` width/height are still 0 (= square) → the size does
  not match the ratio and the image gets cropped.
- A t2i template that evolved from the image-edit version still carries `## Input Asset` and an input-image link →
  the graph has no `LoadImage` at all; delete the section.
- Stale widget values sitting under a linked input (e.g. a leftover `change the pose to t-pose` on a conditioning
  node) do not execute, but they mislead reviewers; clean them when it is cheap.

## Can a quantized weight (int8 / w4a8) be swapped in? Only if the file is released

- Suffixes are not consistent: `_int8_convrot`, `_w4a8_gptq`, `_w4a8`, `_nvfp4`; spoken "wxa8" means w4a8.
- List HF for the truth and the size: `https://huggingface.co/api/models/<repo>/tree/main?recursive=true`.
- **Quantizations are usually published only for the mid and large sizes**: a family often ships int8/w4a8 for
  8B/9B while 2B/4B only has bf16/fp8_scaled. "Switch to int8" therefore sometimes means switching model size — let
  the user decide; present both options ("same-size quant" vs "bigger model but smaller on disk") with their sizes,
  and do not upgrade the model on your own.
- A text encoder's quantized file may live in **another product's repo** (another vendor hosting a Qwen-VL 4B int8).
  You can reference it, but say so in the note's repo link and provenance — do not silently swap the URL and let
  readers assume it sits in the official repo.
- An HF 401 (`Invalid username or password`) means a gated repo, not a missing file; the only honest conclusion is
  "cannot read it, cannot confirm".

## Template-repo mirrors (change together when swapping weights)

- The entry's `size` in `templates/index.json`: **rounded to 0.1 GiB in bytes** = `round(bytes/2**30, 1) * 2**30`
  (7.54 GiB → 7.5 GiB → `8053063680`). The note's `(7.54 GB)` is `bytes/2**30` to two decimals (the unit is GiB, same
  convention as the section above).
- Do not touch `properties.ver` (that is the core version the node belongs to, unrelated to weights; int8 and
  non-int8 templates take the same value) or `minComfyUIVersion` (quantized text encoders already run in several
  shipped templates at the same floor).
- Repo-level flow (index / bundles / validators / migration batches) belongs to the repo's `managing-templates` and
  `managing-releases` skills.

## Editing and verifying technique

- Use **text replacement** on a large JSON, never `json.load` + `json.dump` (it reorders the whole file and the diff
  becomes thousands of lines). First count occurrences of the target string (one weight name typically appears 5–10
  times: the widget, `widgets_values_named`, `properties.name`/`url`, the note's link text, the note URL, the directory
  tree — and the note may appear twice).
- A note is a single-line JSON string (a newline is the two characters `\n`): python replace plus
  `assert count == 1`. A generic patch tool reports escape-drift on replacements containing `\n`; do not fight it.
- Inventory with `git grep` (tracked files only): `grep -r` walks `site/` and `node_modules` and times out.
- Validate: `env -u PYTHONPATH python3 scripts/validate/validate_templates.py`; `python3 scripts/mcp/sync_index.py
  --check` needs `COMFYUI_REPO_PATH=<ComfyUI checkout>` and Python 3.10+, and it **rewrites**
  `scripts/data/mcp/api_node_model_options.json` (absolute paths included) → `git checkout --` it before committing.
- To see only the PR's file version: `gh pr diff` answers 406 past 20k lines → `git fetch origin pull/<N>/head:pr<N>`
  then `git show pr<N>:templates/x.json`; when the branch lives on a fork, `git fetch origin <branch>` fails.
- For a one-off batch, a worktree keeps it isolated: `git worktree add -b <branch> <worktree-path> <base>` (flat, no
  nested directory). If another in-flight PR rewrote the same files, branch from its head — the diff is then only
  weights plus note/size — and rebase onto `main` once it lands.
- "The file exists" is not "it runs": run the same graph once on a GPU instance that has the weight (quantized vs
  original output) before reporting it shippable.
