---
name: managing-templates
description: "Create, register, submit or rename ComfyUI workflow templates. Add, replace, validate or audit template thumbnails and covers, including animated WebP, single-video before/after wipes, multi-reference video covers, exploded PNG stacks, Nano Banana layered SVG, 3D rigging, low-poly and motion transfer previews. Handles template files, metadata, bundles, translations and package sync."
---

# Managing Templates

For an unreleased model, treat the model details and template assets as confidential
if the core node lacks support, if no public PR adds that support, or if the core
node PR is in a private repository. Any one condition is sufficient.
 Before sharing
or pushing, follow [confidential releases](../../../README.md#confidential-releases).
Keep identifying details out of public branch names, commits and PRs until clearance.

Use the operation table for new templates, renames and standalone cover work.

Related skills (do not replace this one):
- `/managing-bundles` — move between bundles / categories / order
- `/managing-translations` — broader i18n work
- `/managing-mcp-index` — MCP index only

## Shared Rules

- **Never** modify scripts, build tooling, or CI configuration.
- Template names **must** be `snake_case` — no spaces, dots, or special characters.
- `name` must match the workflow JSON filename (without `.json`).
- Check assignments with `python3 scripts/sync/sync_bundles.py --check-only`.
  Leave the core manifest out of ordinary template PRs. Full bundle sync writes
  generated packages and is for release preparation or explicit package testing.
- **Always** validate after structural changes (see Validation below).
- For **new** templates, assign media to `media-assets-04` — see [`scripts/docs/frozen_bundles.md`](../../../scripts/docs/frozen_bundles.md).
- Bump root `pyproject.toml` only for intentional PyPI releases (`release` label).
- Use double-quotes `"` in all JSON files.
- Model download URLs must produce filenames that **exactly** match `widgets_values` in the workflow JSON.
- **Promote every model selector in a subgraph to the top-level canvas**, including optional
  loaders and disabled branches. Apply this when adding or replacing a loader in an existing
  template too. Keep each selector next to its feature toggle and related settings.
  Follow the [model selector checklist](../editing-workflow-json/references/subgraphs.md#model-selectors).
- Package copies under `packages/*/src/**/templates/` are gitignored; regenerate via `sync_bundles.py`, do not hand-edit.

### Black Forest Labs product names

Official spelling is the [BFL All Models list](https://bfl.ai/models). Use these tokens in titles and descriptions:

- **FLUX 3** (space): `FLUX 3 Image`, `FLUX 3 Image Klein`, `FLUX 3 Video`, `FLUX 3 Action`
- **FLUX.2** (dot): `FLUX.2`, `FLUX.2 Max`, `FLUX.2 Klein`

Do not invent `FLUX 2` (space), `FLUX.3` / `Flux.3` (dot), or mixed casing (`Flux 3`, `Flux.2`).

- Brand tokens stay untranslated and byte-identical in every locale. Translate only the rest of the title or description.
- Template Library search names in external docs must match these English titles exactly.
- Do not rename template ids, filenames, API paths, download URLs, or model tag enums to chase branding.

## Decide the operation

| User intent | Go to |
|-------------|--------|
| Add / create / register a new template | [Adding a Workflow Template](#adding-a-workflow-template) |
| Show multiple reference images feeding one generated video | [Reference cards and video](references/reference-video-cover.md) |
| Show a synchronized before/after edit in one animated cover | [Split and wipe comparison](references/thumbnails.md#single-animated-comparison) |
| Show an original clip and its continuation | [Video extension timeline](references/video-extend-cover.md) |
| Rename / change template slug / `old_name` → `new_name` | [Renaming a Template](#renaming-a-template) |
| Add, replace or audit covers only | [Thumbnails](references/thumbnails.md) |
| Export video covers or fix blocky animation | [Full-frame WebP export](references/thumbnails.md#animated-covers-from-video) |
| Animate a raster layer stack from a flat image | [Exploded PNG layers](references/thumbnails.md#exploded-png-layers) |
| Animate layered SVG artwork | [Layered SVG cover](references/layered-svg-cover.md) |
| Show motion transfer, rigging or mesh topology | [3D covers](references/3d-covers.md) |

---

## Adding a Workflow Template

### Step 1 — Obtain the Workflow JSON

- Export from ComfyUI via **Save → Export**.
- Prefer ComfyUI started with `--disable-all-custom-nodes`.
- Embedded workflow in image/video: <https://comfyui-embedded-workflow-editor.vercel.app/>.

Place `your_template_name.json` in `templates/`.

### Step 2 — Thumbnails

For music and speech, prefer a visual cover and provide a playable audio example.
Prepare `templates/{name}-1.webp` using the [thumbnail guide](references/thumbnails.md).
For ordinary video clips, use [render_video_cover.py](scripts/render_video_cover.py)
with the [video settings](references/thumbnails.md#animated-covers-from-video).
For a single self-playing comparison of two matched clips, use
[render_video_comparison.py](scripts/render_video_comparison.py) with the
[split and wipe preset](references/thumbnails.md#single-animated-comparison).
For `compareSlider` or `hoverDissolve`, also supply `{name}-2.webp`. Choose the variant
before registering the template. For a cover-only request, follow the guide through
validation and stop there.

### Step 3 — Entry in `templates/index.json`

Add the object to the right category's `templates` array. Follow [Writing catalog descriptions](#writing-catalog-descriptions) for new entries and copy reviews.

**Required:** `name`, `description`, `mediaType` (`image` \| `video` \| `audio` \| `3d`), `mediaSubtype` (usually `webp`).

**Common optional:** `title`, `tags`, `models`, `logos`, `date`, `openSource`, `requiresCustomNodes`, `thumbnailVariant`, `tutorialUrl`, `usage`, `size`, `searchRank`, `io`, `thumbnail`.

**`minComfyUIVersion` is required for every new template** — see [`minComfyUIVersion`](#mincomfyuiversion-required) below.

**Default category position** — Check usage of earlier templates in the series. Give new entries some visibility unless the series consistently sees little use. Keep `usage` and `searchRank` at zero. Follow the placement guidance in `/managing-bundles`.

```json
{
  "name": "text_to_video_wan",
  "description": "Wan generates video from a written scene description, including the subject’s motion and camera movement. It suits storyboard previews and shot planning before a shoot.",
  "mediaType": "image",
  "mediaSubtype": "webp",
  "tutorialUrl": "https://comfyanonymous.github.io/ComfyUI_examples/wan/"
}
```

### Writing catalog descriptions

Help readers decide whether the workflow fits their project. In one or two natural sentences, cover three points.

- **Model and capability.** Use the exact model name and variant when the workflow specifies one. Explain a verified feature that distinguishes this mode, such as control over a final frame or timing inherited from a source clip. For model-independent workflows, describe the technique without inventing a model.
- **Result and control.** Explain what the model produces, what can change and what stays consistent. Check the actual graph and node definition. Distinguish model behavior from extra processing such as joining clips. Avoid unverified claims about speed, quality, cost or consistency.
- **Practical use.** Name one or two concrete situations where that control matters. A title like “Video Extend” already states the operation. Explain why an editor would choose it.

Write directly about the capability. Skip “This template…”, setup instructions, prompt recipes and retellings of the preview. Keep operating steps and sample filenames in workflow notes. Mention a specific subject or effect only when the title deliberately promises it and it defines the use case. Preserve that focus without narrating the sample.

**Example for Seedance 2.6 Video Extend**

> Seedance 2.6 continues a shot from its closing frames, carrying the motion and framing into a new clip. Editors can use the extra footage to finish an action or hold a shot through a musical cue.

**Review before syncing.** Would the copy still be accurate with different demo assets? Can a reader tell how this mode differs from adjacent entries in the same series and when to choose it? Check the English entry, [localized descriptions](../managing-translations/SKILL.md) and [MCP copy](../managing-mcp-index/SKILL.md) together.

### `minComfyUIVersion` (required)

Set `minComfyUIVersion` on every new template: the ComfyUI release that first supports the node / model the workflow uses. It is copied into the locale indexes by `sync_data.py` and into `index.mcp.json` by the MCP sync, so it must be right in English `index.json`.

Look up the newest tag first (tags can be newer than published releases, so read the tag list, not only `/releases`):

```bash
gh api "repos/Comfy-Org/ComfyUI/tags?per_page=15" --jq '.[].name'
```

- **Support merged and released** → the earliest tag containing the merge: `git merge-base --is-ancestor <merge-sha> <tag>` (non-zero exit = not included).
- **Unreleased open-source support** — If no release tag contains all required nodes and model support, use the next minor version with patch zero. For example, with latest tag `v0.49.3`, set `"minComfyUIVersion": "0.50.0"`. Recheck the actual release tag before publishing, including any backports.
- **Unreleased partner API support** — Keep the next patch estimate after the newest tag. For example, `v0.49.3` gives `0.49.4`.

### Step 4 — Bundle

Add the name to the correct array in `bundles.json`. New media → `media-assets-04`.

```bash
python3 scripts/sync/sync_bundles.py --check-only
```

### Step 5 — Embed Model Metadata

For every model-loading node (`UNETLoader`, `VAELoader`, `CLIPLoader`, etc.), add `properties.models[]`:

| Field | Required | Notes |
|-------|----------|--------|
| `name` | yes | Must match `widgets_values` |
| `url` | yes | Direct download URL |
| `hash` | yes | SHA-256 |
| `hash_type` | yes | `"SHA256"` |
| `directory` | yes | e.g. `diffusion_models`, `vae`, `text_encoders` |

### Step 6 — Node Versions (Optional)

```json
"properties": {
  "Node name for S&R": "SaveWEBM",
  "cnr_id": "comfy-core",
  "ver": "0.3.26"
}
```

### Step 7 — Sync and Validation

```bash
python3 scripts/sync/sync_bundles.py --check-only
python3 scripts/validate/validate_templates.py
python3 scripts/validate/validate_thumbnails.py
```

### Step 8 — i18n

`sync_data.py` does **not** invent translations. It only **applies** `title` / `description` strings that already exist in `scripts/data/i18n.json` into `templates/index.{locale}.json`. Technical fields are copied from English `index.json`; tags use mappings also stored in `i18n.json`.

1. **Maintain translations in `scripts/data/i18n.json`** under `templates.{name}` (add or update locale strings). Until a locale string differs from English, that language stays pending / English fallback.

```json
{
  "templates": {
    "your_template_name": {
      "title": {
        "en": "Your Template Title",
        "zh": "您的模板标题",
        "ja": "テンプレートのタイトル"
      },
      "description": {
        "en": "Your template description",
        "zh": "您的模板描述",
        "ja": "テンプレートの説明"
      }
    }
  }
}
```

2. **Then** run sync so locale index files pick up the new/updated strings:

```bash
python3 scripts/sync/sync_data.py --templates-dir templates --index-only
```

For a new template with a `LoadImage`, `LoadVideo` or `LoadAudio` sample, run
`python3 scripts/sync/sync_data.py --templates-dir templates` instead. The full
sync generates I/O metadata and updates translation bookkeeping. Check that
`io.inputs[].file` matches the sample in `input/` and review the generated diff.
The index-only command and index CI both skip I/O generation.

Order matters: edit `i18n.json` first, then sync. Re-run sync after any later translation edits. For coverage checks and broader i18n work, use `/managing-translations`.

### Step 9 — Version (release PRs only)

See [`scripts/docs/frozen_bundles.md`](../../../scripts/docs/frozen_bundles.md).

Full release knowledge (label flow, publish pipeline, quota gates, force publish): use `/managing-releases`.

---

## Renaming a Template

Rename the template **slug** (`name` / filenames), not just the display `title`.

Example: `audio_sync_so_lip_sync_video` → `api_sync_so_lip_sync_video`.

### Step 1 — Discover every reference

```bash
rg -l --glob '!**/node_modules/**' --glob '!**/.git/**' --glob '!packages/core/**/manifest.json' 'OLD_NAME'
# also list assets
ls templates/OLD_NAME* thumbnail/OLD_NAME* output/OLD_NAME* 2>/dev/null
```

Typical touch points:

| Location | What changes |
|----------|----------------|
| `templates/{name}.json` | rename file |
| `templates/{name}-1.webp` (and `-2.webp` if any) | rename file |
| `thumbnail/{name}_thumbnail.*` | rename if present |
| `output/{name}.*` | rename if present |
| `templates/index.json` | `name`, `io.outputs[].file`, `thumbnail[]` paths |
| `templates/index.*.json` | same string refs as English index |
| `bundles.json` | bundle membership string |
| `scripts/data/i18n.json` | translation keys keyed by template name |
| `templates/index.mcp.json` | if the template is already in MCP index |
| `site/overrides/templates/{name}.json` | rename override file + internal name if present |
| `packages/core/.../manifest.json` | regenerated by sync (do not hand-edit) |

Do **not** bulk-replace inside unrelated binary files. Prefer an explicit file list over a repo-wide `rg \| perl` loop (large trees can hang).

### Step 2 — Rename assets with `git mv`

```bash
git mv templates/OLD_NAME.json templates/NEW_NAME.json
git mv templates/OLD_NAME-1.webp templates/NEW_NAME-1.webp
# if present:
git mv templates/OLD_NAME-2.webp templates/NEW_NAME-2.webp
git mv thumbnail/OLD_NAME_thumbnail.mp4 thumbnail/NEW_NAME_thumbnail.mp4
git mv output/OLD_NAME.mp4 output/NEW_NAME.mp4
```

Adjust extensions to match what exists (`.webp`, `.mp4`, etc.).

### Step 3 — Update text references

Replace `OLD_NAME` → `NEW_NAME` in the source files from Step 1. Leave the generated
core manifest unchanged until release CI regenerates it. Check these references in particular:

- `"name": "OLD_NAME"`
- `bundles.json` entry
- `io.outputs[].file` (e.g. `OLD_NAME.mp4`)
- `thumbnail: ["thumbnail/OLD_NAME_..."]`
- i18n object keys

Use a targeted replace on the known file list (not a whole-repo scan that touches binaries).

### Step 4 — Check package assignments

```bash
python3 scripts/sync/sync_bundles.py --check-only
```

This checks assignments without writing the manifest. Verify external links and renamed assets separately.

### Step 5 — i18n / MCP if needed

- Rename the template key inside `scripts/data/i18n.json` (`templates.OLD_NAME` → `templates.NEW_NAME`, and any pending-tracking entries). Sync will not move those keys for you.
- After the i18n key rename (and any translation string updates), run:
  ```bash
  python3 scripts/sync/sync_data.py --templates-dir templates --index-only
  ```
- If locale files still contain `OLD_NAME` in `name` / media paths, finish those replaces before or after sync as needed.
- If the template exists in `templates/index.mcp.json`, update it (or follow `/managing-mcp-index`).

### Step 6 — Verify

```bash
rg -l --glob '!**/node_modules/**' --glob '!**/.git/**' --glob '!packages/core/**/manifest.json' 'OLD_NAME' || echo '(none)'
ls templates/NEW_NAME.json templates/NEW_NAME-1.webp
python3 scripts/validate/validate_templates.py
python3 scripts/validate/validate_thumbnails.py
```

No remaining `OLD_NAME` refs should remain (except unrelated historical docs). Bundle membership stays the same unless the user also asks to move bundles (`/managing-bundles`).

### Rename caveats

- Renaming the slug is a breaking change for anything that pins the old template id (Comfy Cloud, docs links, MCP callers). Mention that if relevant.
- Do not bump `pyproject.toml` for a rename-only PR unless it is an intentional release.
- Display-only title/description edits are **not** a rename; edit `index.json` / i18n only.

---

## Validation (shared)

```bash
python3 scripts/sync/sync_bundles.py --check-only
python3 scripts/validate/validate_templates.py
python3 scripts/validate/validate_thumbnails.py
```

---

## Common User Requests

| User says | Agent action |
|-----------|--------------|
| "Add this workflow as a template" | Adding Steps 1–9 |
| "I have a JSON file, make it a template" | Adding from Step 1 |
| "Rename X to Y" / "把 X 重命名成 Y" | Renaming Steps 1–6 |
| "Change the template name / slug" | Renaming (not title-only) |
| "Add a thumbnail for template X" | [Thumbnail guide](references/thumbnails.md) |
| "What bundle?" | New media → `media-assets-04`; `media-*`, `media-assets-01`, `media-assets-02` and `media-assets-03` frozen |
| "Validate my template" | Validation section |
| "Sync translations" / "加翻译" | Edit `scripts/data/i18n.json` first, then Adding Step 8 / `/managing-translations` |
| "FLUX title" / "BFL brand name" | [Black Forest Labs product names](#black-forest-labs-product-names) |

---

## File Quick-Reference

| File / Dir | Purpose |
|------------|---------|
| `templates/` | Workflow JSON + thumbnails |
| `templates/index.json` | Master English manifest |
| `templates/index.{locale}.json` | Locale manifests |
| `thumbnail/`, `output/` | Optional preview/output media naming `{name}_…` |
| `bundles.json` | Template → bundle |
| `scripts/data/i18n.json` | Source of truth for title/description (and tag) translations; edit here before sync |
| `scripts/sync/sync_bundles.py` | Manifest + copy assets into packages |
| `scripts/sync/sync_data.py` | Apply `i18n.json` translations into locale indexes (does not invent translations) |
| `scripts/validate/validate_templates.py` | Template JSON validation |
| `scripts/validate/validate_thumbnails.py` | Thumbnail validation |
| `scripts/docs/frozen_bundles.md` | Frozen legacy bundle policy |
