# workflow_templates

This repo hosts the official ComfyUI **workflow templates** and **subgraph blueprints**.

New to the process? Start with [docs/PROCESS.md](docs/PROCESS.md) — the end-to-end map, who can own
which stage, and the definition of done. The step-by-step instructions are further down.

## Overview

| Content | Description | Location |
|---------|-------------|----------|
| **Workflow Templates** | Full standalone workflows for the template picker | `templates/`, `packages/` |
| **Subgraph Blueprints** | Reusable node components that appear in the node palette | `blueprints/`, `packages/blueprints/` |
| **Template Site** | Astro SSG that showcases templates at [comfy.org/workflows](https://comfy.org/workflows/) | `site/` |

The repository uses a **package-per-media** structure for Python distribution:

- `packages/core` – manifest + loader helpers shipped as `comfyui-workflow-templates-core`
- `packages/media_*` – workflow template JSON + preview assets for each media type
- `packages/blueprints` – subgraph blueprint JSON + preview assets as `comfyui-subgraph-blueprints`
- `packages/meta` and the root `pyproject.toml` – the `comfyui-workflow-templates` meta package

### Template Site (`site/`)

The `site/` directory contains an independent Astro static site that provides a browsable, searchable interface for all workflow templates. It includes AI-generated descriptions, i18n support (12 languages), SEO optimization, and automated content pipelines. See [site/AGENTS.md](site/AGENTS.md) for full documentation.

```bash
cd site
pnpm install
pnpm run dev       # Start dev server at localhost:4321
pnpm run build     # Production build (runs prebuild pipeline automatically)
```

### Deployment Environments

The template site is deployed to four environments via GitHub Actions:

```
main merge (version bump)
  └─ PyPI publish ─► deploy-site.yml ─► Production (approved only)

Once per day (00:00 UTC)
  └─ cron-rebuild-site.yml         ─► Production         (prod API, approved only)

Once per day (00:00 UTC)
  └─ preview-cron.yml
       ├─ main (prod API)          ─► Preview Prod        (prod API, all workflows)
       └─ main (test API)          ─► Preview Test        (test API, all workflows)

PR opened/updated
  ├─ preview-site.yml              ─► PR Preview (one-off)
  └─ preview-cron.yml (label)      ─► PR Preview (daily, requires "preview-cron" label)
```

| Environment | Workflow | API | Status Filter | Vercel Flag | Alias Secret | Trigger |
|-------------|----------|-----|---------------|-------------|--------------|---------|
| **Production** | `deploy-site.yml` | Production | `approved` only | `--prod` | — | PyPI publish / manual |
| **Production** | `cron-rebuild-site.yml` | Production | `approved` only | `--prod` | — | Once per day (00:00 UTC) |
| **Preview Prod** | `preview-cron.yml` (main, prod) | Production | None (all) | preview | `VERCEL_PREVIEW_ALIAS` | Once per day (00:00 UTC) |
| **Preview Test** | `preview-cron.yml` (main, test) | Test | None (all) | preview | `VERCEL_PREVIEW_TEST_ALIAS` | Once per day (00:00 UTC) |
| **PR Preview** | `preview-site.yml` | Configurable | None (all) | preview | — | PR changes |
| **PR Preview** | `preview-cron.yml` (PR) | Test | None (all) | preview | — | Once per day (00:00 UTC) |

**Status filtering** is controlled by the `PUBLIC_APPROVED_ONLY` environment variable at build time. When set to `'true'`, only workflows with `status: 'approved'` from the hub API index endpoint are included in the build. Preview environments omit this flag to show all workflows (pending, approved, rejected, deprecated) for internal review.

## File naming is a public contract

**Do not rename existing files in this repository.** Neither template files (`templates/<name>.json`), nor
their thumbnails and sample assets (`templates/<name>-1.webp`, `input/…`, `output/…`), nor the model files
they point at. Names here are not internal identifiers — they are part of the public interface, and a
rename breaks consumers outside this repo with no redirect and no error message.

### Who consumes these names

| Consumer | What it reads | What breaks after a rename |
|----------|---------------|----------------------------|
| **ComfyUI frontend template picker** and the `comfyui-workflow-templates*` wheels on PyPI | file names under `templates/`, `input/`, `output/`, `thumbnail/` as packaged into `packages/` | installed users lose the template, its thumbnail or its sample inputs; saved workflows fail to resolve the file |
| **Template site** ([comfy.org/workflows](https://comfy.org/workflows/)) | the `name` field in `templates/index.json` (used as route/slug) and the asset paths | existing pages and bookmarks 404 |
| **Comfy Cloud deep links** | `https://cloud.comfy.org/?template=<name>` — the `name` from `templates/index.json` | links from docs, CMS release notes and announcements open nothing |
| **docs.comfy.org tutorials** and `links.comfy.org` short links | `?template=<name>`, template asset URLs, model download URLs | tutorials point at templates or files that no longer exist |
| **Content Catalog / Hub** (descriptions, translations, thumbnails, usage stats) | `name`, `title` and media paths | catalog records drift out of sync with the repo, media refs go stale |
| **Hugging Face model repos** (`Comfy-Org/*`) and their model cards | the exact model file paths written in template notes (`…/resolve/main/…`), and links back to workflow templates from the model card | download links inside templates 404, model pages link to dead templates |

Inside a template JSON the same rule applies at the widget level: model loader widgets store the model
file name verbatim, and `LoadImage` stores the input asset file name verbatim. A file renamed without
updating every reference means the template fails on first load for a user who downloads the model as
instructed.

### If a rename is unavoidable

- **Template files and assets in this repo.** One rename has to land in one PR across every place that
  spells the name: the file itself, `templates/index.json` (`name`, `thumbnail`, `io.inputs` / `io.outputs`),
  the locale `templates/index.<locale>.json` files (generated from `scripts/data/i18n.json`),
  `bundles.json`, `input/` / `output/` references and any note URLs. Then run
  `pnpm sync:templates` and the validators. Changing a template's `name` additionally invalidates
  outside links (`?template=<name>` in docs and Cloud), so those have to be fixed in the consuming repos
  — treat it as a last resort and say so in the PR description.
- **Open-weight model files.** The three names must stay identical: the value in the template's
  loader widget, the file name in the `Comfy-Org/*` Hugging Face repo, and the path in the `resolve` URL
  written in the note. Renaming therefore means **changing the upstream Hugging Face repository first**
  (re-upload under the new name), keeping the old file in place until every template that references it
  has been updated, and then updating the templates. A rename on only one side is always a broken link.
- **Closed-source / partner API models have no such constraint.** There is no model file to download, so
  nothing is pinned by name upstream; only the template's own `name` and its asset file names remain part
  of the contract. If a vendor renames a model, update the title, description, translations and note
  copy — but never touch the template file name unless you are also taking care of the links above.

## Quick Start

| Task | Commands |
|------|----------|
| Add a workflow template | Edit `templates/` + `bundles.json` (assign a bundle). Manifest sync is optional on template-only PRs — required on version-bump/release |
| Add a subgraph blueprint | Edit `blueprints/`, `blueprints_bundles.json`, then `python scripts/sync/sync_blueprints.py` |
| Import external blueprints | Copy JSONs to `blueprints/`, then `python scripts/blueprints/import_blueprints.py` |
| Check node compatibility | `npm run validate:comfyui-nodes` (local ComfyUI) or see [`scripts/README.md`](scripts/README.md#comfyui-node-compatibility-check) |

---

- [workflow\_templates](#workflow_templates)
  - [Overview](#overview)
  - [File naming is a public contract](#file-naming-is-a-public-contract)
  - [Quick Start](#quick-start)
  - [Adding New Templates](#adding-new-templates)
  - [Adding New Blueprints](#adding-new-blueprints)
  - [Validation](#validation)

## Adding New Templates

I will demonstrate how to add a new template by walking through the process of adding the Wan text to video template.

### 1 — Find Templates Folder

[Set up ComfyUI_frontend dev environment](https://github.com/Comfy-Org/ComfyUI_frontend?tab=readme-ov-file#development). In the `ComfyUI_frontend/.env` file, add the line `DISABLE_TEMPLATES_PROXY=true` then start the dev server with `npm run dev`.

Copy the `templates` folder from this repository to the `ComfyUI_frontend/public` folder.

### 2 — Obtain Workflow

Either

- Create the workflow and export using `Save` => `Export`
- Use an existing workflow. To extract the workflow json from an image, you can use this tool: <https://comfyui-embedded-workflow-editor.vercel.app/>

I will get my workflow from the [ComfyUI_examples Wan 2.1 page](https://comfyanonymous.github.io/ComfyUI_examples/wan/). To get the workflow from the video on that page, I'll drag the video into [comfyui-embedded-workflow-editor](https://comfyui-embedded-workflow-editor.vercel.app/). Then I'll copy and paste it into a new json file on my computer.

> [!IMPORTANT]
>
> Make sure you start ComfyUI with `--disable-all-custom-nodes` when creating the workflow file (to prevent custom extensions adding metadata into the saved workflow file)

### 3 — Obtain Thumbnails

Ideally, the thumbnail is simply the output produced by the workflow on first execution. As an example, see the output of the [**_Mixing ControlNets_** template](https://docs.comfy.org/tutorials/controlnet/mixing-controlnets):

![](docs/pictures/controlnet-output-match-thumbnail.png)

For my Wan 2.1 template, I'll just use [the webp video](https://comfyanonymous.github.io/ComfyUI_examples/wan/text_to_video_wan.webp) I got the workflow from.

### 4 — Choose Thumbnail Type

Choose the content type and hover effect (optional) for your thumbnail:

| Content Types                                                                                                   | Hover Effects                                                                                                                |
| --------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------- |
| ![Image Element](docs/pictures/thumbnail-variants/default.gif)<br>**Image**: Default image with no extra effect | ![Compare Slider](docs/pictures/thumbnail-variants/compare-slider.gif)<br>**Compare Slider**: Before/after comparison tool   |
| ![Video Player](docs/pictures/thumbnail-variants/video.gif)<br>**Video**: Webp animation                        | ![Hover Dissolve](docs/pictures/thumbnail-variants/hover-disolve.gif)<br>**Hover Dissolve**: Dissolves to 2nd image on hover |
| ![Audio Controls](docs/pictures/thumbnail-variants/audio.gif)<br>**Audio**: Audio playback                      | ![Hover Zoom](docs/pictures/thumbnail-variants/hover-zoom.gif)<br>**Hover Zoom**: Same as default but zooms more             |

> [!WARNING]
>
> For video thumbnails, thumbnails need to be converted to webp format first

Since my Wan 2.1 thumbnail is already an animated video, I'll use a video thumbnail but choose not to add an effect.

### 5 — Compress Assets

Attempt to compress the assets. Since the thumbnails will never be taking up a large portion of the screen, it is acceptable to lower their size. It's also good to convert them to a space-efficient file format like webp or jpeg, applying a lossy compression algorithm (e.g., convert at 65% quality).

[EzGif](https://ezgif.com/png-to-webp) has free tools for changing resolution, compressing, and converting file types. Use whatever tool you are comfortable with.

> [!TIP]
>
> Convert to webp first, then resize to a smaller resolution. You can maintain high quality and still get near 95% reduction if e.g., converting from png.

### 6 — Rename and Move Files

Give the workflow a filename that has no spaces, dots, or special characters. Then rename the thumbnail file(s) to match, but with a counter suffix.

```
your_template_name.json
your_template_name-1.png
your_template_name-2.png
```

I'll name the Wan 2.1 template as `text_to_video_wan.json`. So my files will be:

```
text_to_video_wan.json
text_to_video_wan-1.webp
```

Then move the renamed files to your templates folder.

### 7 — Assign Bundle & Sync Assets

Each template lives in one bundle (`media-image`, `media-video`, etc.). Update
[`bundles.json`](bundles.json) with the template ID so the correct media package ships it.
Update [`bundles.json`](bundles.json) so the template is assigned to a media bundle.
Template-only PRs do **not** need to regenerate or commit
`packages/core/src/comfyui_workflow_templates_core/manifest.json`.

Manifest regeneration runs on **version-bump / release** PRs (when the root
`pyproject.toml` version changes):

- `version-check.yml` runs `python scripts/sync/sync_bundles.py` and commits the
  regenerated manifest back to the release PR
- `validate-manifests.yml` and `build-test.yml` enforce committed-manifest SHA256
  only on those version-bump/release changes (they do **not** sync before
  validating, so a stale release manifest still fails — same #1091 guard)
- `publish.yml` syncs again immediately before PyPI upload as a final safety net

Locally, maintainers can still regenerate anytime:

```bash
python scripts/sync/sync_bundles.py
# or via Nx
npm run sync
```

Template-only PRs still must keep `bundles.json` complete (every `templates/*.json`
assigned); CI checks that without requiring a manifest rewrite.

### 8 — Add Entry to `index.json`

There's an [`index.json`](templates/index.json) file in the templates folder which is where template configurations are set. You will need to add your template to this file, using the fields outlined below:

![](docs/pictures/index-json-fields.png)

If your template doesn't fit into an existing category, you can add a new one:

```diff
  {
    "moduleName": "default",
    "title": "Basics",
    "type": "image",
    "templates": [
      {
        "name": "default",
        "mediaType": "image",
        "mediaSubtype": "webp",
        "description": "Generate images from text descriptions."
      },
    ]
  },
+ {
+   "moduleName": "default",
+   "title": "Your New Category"s Name",
+   "type": "video",
+   "templates": [
+     {
+       "name": "your_template_name",
+       "description": "A description of your template workflow",
+       "mediaType": "image",
+       "mediaSubtype": "webp",
+       "description": "Your template"s description.",
+       "tutorialUrl": "https://link-to-some-helpful-docs-if-they-exist.como"
+       "thumbnailVariant": "zoomHover",
+     },
+   ]
+ }
```

The Wan 2.1 template I'm adding already fits into the "Video" category, so I'll just add it there:

```diff
  {
    moduleName: "default",
    title: "Video",
    type: "video",
    templates: [
      {
        name: "ltxv_text_to_video",
        mediaType: "image",
        mediaSubtype: "webp",
        tutorialUrl: "https://comfyanonymous.github.io/ComfyUI_examples/ltxv/"
      },
+     {
+       "name": "text_to_video_wan",
+       "description": "Quickly Generate videos from text descriptions.",
+       "mediaType": "image",
+       "mediaSubtype": "webp",
+       "tutorialUrl": "https://comfyanonymous.github.io/ComfyUI_examples/wan/"
+     },
    ]
  },
```

The `thumbnailVariant` field is where you add the choice of thumbnail variant.

Now you can start ComfyUI (or refresh browser if already running) and test that your template works.

> [!WARNING]
>
> Make sure to use double-quotes `"` instead of single-quotes `'` when adding things to json files

### 9 — Embed Models

Now we need to embed metadata for any models the template workflow uses. This way, the user can download and run the workflow without ever leaving ComfyUI.

For instance, my Wan 2.1 template requires 3 models:

- umt5_xxl_fp8_e4m3fn_scaled text encoder
- wan_2.1_vae VAE
- wan2.1_t2v_1.3B_bf16 model

![alt text](docs/pictures/model_loaders.png)

To add them to the workflow json, find each associated node and add the metadata to their properties:

```diff
    {
      "id": 39,
      "type": "VAELoader",
      "pos": [866.3932495117188, 499.18597412109375],
      "size": [306.36004638671875, 58],
      "flags": {},
      "order": 0,
      "mode": 0,
      "inputs": [],
      "outputs": [
        {
          "name": "VAE",
          "type": "VAE",
          "links": [76],
          "slot_index": 0
        }
      ],
      "properties": {
        "Node name for S&R": "VAELoader",
+       "models": [
+         {
+           "name": "wan_2.1_vae.safetensors",
+           "url": "https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/main/split_files/vae/wan_2.1_vae.safetensors?download=true",
+           "hash": "2fc39d31359a4b0a64f55876d8ff7fa8d780956ae2cb13463b0223e15148976b"
+           "hash_type": "SHA256",
+           "directory": "vae"
+         }
+       ]
      },
      "widgets_values": ["wan_2.1_vae.safetensors"]
    },
```

```diff
    {
      "id": 38,
      "type": "CLIPLoader",
      "pos": [12.94982624053955, 184.6981658935547],
      "size": [390, 82],
      "flags": {},
      "order": 1,
      "mode": 0,
      "inputs": [],
      "outputs": [
        {
          "name": "CLIP",
          "type": "CLIP",
          "links": [74, 75],
          "slot_index": 0
        }
      ],
      "properties": {
        "Node name for S&R": "CLIPLoader",
+       "models": [
+         {
+           "name": "umt5_xxl_fp8_e4m3fn_scaled.safetensors",
+           "url": "https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/main/split_files/text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors?download=true",
+           "hash": "c3355d30191f1f066b26d93fba017ae9809dce6c627dda5f6a66eaa651204f68",
+           "hash_type": "SHA256",
+           "directory": "text_encoders"
+         }
+       ]
      },
      "widgets_values": [
        "umt5_xxl_fp8_e4m3fn_scaled.safetensors",
        "wan",
        "default"
      ]
    },
```

```diff
    {
      "id": 37,
      "type": "UNETLoader",
      "pos": [485.1220397949219, 57.094566345214844],
      "size": [346.7470703125, 82],
      "flags": {},
      "order": 3,
      "mode": 0,
      "inputs": [],
      "outputs": [
        {
          "name": "MODEL",
          "type": "MODEL",
          "links": [92],
          "slot_index": 0
        }
      ],
      "properties": {
        "Node name for S&R": "UNETLoader",
+       "models": [
+         {
+           "name": "wan2.1_t2v_1.3B_bf16.safetensors",
+           "url": "https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/main/split_files/diffusion_models/wan2.1_t2v_1.3B_bf16.safetensors?download=true",
+           "hash": "6f999b0d6cb9a72b3d98ac386ed96f57f8cecae13994a69232514ea4974ad5fd",
+           "hash_type": "SHA256",
+           "directory": "diffusion_models"
+         }
+       ]
      },
      "widgets_values": ["wan2.1_t2v_1.3B_bf16.safetensors", "default"]
    },
```

You can find the `hash` and `hash_type` for a model on huggingface (see below)or by calculating it yourself with a script or online tool.

![finding hash on hugginface](docs/pictures/finding-hugginface-hash.png)

[Workflow spec](https://docs.comfy.org/specs/workflow_json) and [ModelFile Zod schema](https://github.com/Comfy-Org/ComfyUI_frontend/blob/6bc03a624ecbc0439501d0c7c2b073ca90e9a742/src/schemas/comfyWorkflowSchema.ts#L34-L40) for more details.

> [!CAUTION]
>
> Ensure that the filename being downloaded from the links matches the filenames in the `widgets_values` exactly.

### 10 — Embed Node Versions (optional)

If your template requires a specific version of Comfy or a custom node, you can specify that using the same process as with models.

The Wan 2.1 workflow requires the SaveWEBM node which wasn't fully supported until ComfyUI v0.3.26. I can add this information into the SaveWEBM node:

```diff
    {
      "id": 47,
      "type": "SaveWEBM",
      "pos": [2367.213134765625, 193.6114959716797],
      "size": [315, 130],
      "flags": {},
      "order": 9,
      "mode": 4,
      "inputs": [
        {
          "name": "images",
          "type": "IMAGE",
          "link": 93
        }
      ],
      "outputs": [],
      "properties": {
        "Node name for S&R": "SaveWEBM",
+       "cnr_id": "comfy-core",
+       "ver": "0.3.26"
      },
      "widgets_values": ["ComfyUI", "vp9", 24, 32]
    },
```

This can help diagnose issues when others run the workflow and ensure the workflow is more reproducible.

### 11 — Add Documentation Nodes (optional)

If your template corresponds with a page on https://github.com/comfyanonymous/ComfyUI_examples, https://docs.comfy.org/custom-nodes/workflow_templates, etc., you can add a `MarkdownNote` node with links:

![](docs/pictures/docs-markdown-node.png)

Raw markdown used:

```markdown
### Learn more about this workflow

> [Wan - ComfyUI_examples](https://comfyanonymous.github.io/ComfyUI_examples/wan/#text-to-video) — Overview
>
> [Wan 2.1 Tutorial - docs.comfy.org](https://docs.comfy.org/tutorials/video/wan/wan-video) — Explanation of concepts and step-by-step tutorial
```

### 12 — Sync Translations

Before creating your PR, sync your template to all language versions using the translation management script.

1. Run the translation sync script:
   ```bash
   python3 scripts/sync/sync_data.py --templates-dir templates
   ```

2. The script will:
   - Auto-sync technical fields (models, date, size, etc.) to all language files
   - Detect untranslated title/description fields
   - Add your template to `scripts/data/i18n.json` for translation tracking
   - Generate language-specific template files (index.zh.json, index.ja.json, etc.)

3. (Optional) Add translations in `scripts/data/i18n.json`:
   ```json
   {
     "templates": {
       "your_template_name": {
         "title": {
           "en": "Your Template Title",
           "zh": "您的模板标题"
         },
         "description": {
           "en": "Your template description",
           "zh": "您的模板描述"
         }
       }
     }
   }
   ```

4. Run sync again to apply your translations

For detailed instructions, see [scripts/I18N_GUIDE.md](scripts/I18N_GUIDE.md).

### 13 — Create PR

1. Fully test the workflow: delete the models, input images, etc. and try it as a new user would. Ensure the process has no hiccups and you can generate the thumbnail image on the first execution (if applicable).
2. Verify all language files (index.zh.json, index.ja.json, etc.) are synced and committed
3. Create a fork of https://github.com/Comfy-Org/workflow_templates (or just checkout a new branch if you are a Comfy-Org collaborator)
4. Clone the fork to your system (if not a collaborator)
5. Copy your new workflow and thumbnail(s) into the `templates` folder
6. Add your changes to the `templates/index.json` file
7. Commit and push changes
8. Create a PR on https://github.com/Comfy-Org/workflow_templates

Do **not** bump the root `pyproject.toml` version for a template-only PR. CI regenerates the derived
index files and commits them back to your PR, and merging publishes a GitHub Release only. A version
bump is a deliberate release: change the root `pyproject.toml` version and add the `release` label to
the PR, which regenerates the manifests, bumps the affected subpackages and publishes the wheels to
PyPI. See [docs/PUBLISHING.md](docs/PUBLISHING.md).

Here is the PR I made for the Wan template: https://github.com/Comfy-Org/workflow_templates/pull/16

---

## Adding New Blueprints

Subgraph Blueprints are reusable workflow components that appear as single nodes in ComfyUI. They use the native ComfyUI subgraph format.

For detailed documentation, see [docs/BLUEPRINTS.md](docs/BLUEPRINTS.md).

### Quick Guide

#### Option 1: Import from External Source

1. Copy blueprint JSON files to `blueprints/` directory
2. Run the import script to normalize names and generate metadata:

   ```bash
   python scripts/blueprints/import_blueprints.py
   ```

3. Sync to packages:

   ```bash
   python scripts/sync/sync_blueprints.py
   ```

#### Option 2: Create in ComfyUI

1. Build your workflow in ComfyUI
2. Select nodes → Right-click → "Create Subgraph"
3. Export the workflow JSON
4. Copy to `blueprints/` with a snake_case filename (e.g., `text_to_image_flux.json`)
5. Run import and sync scripts

### Blueprint File Structure

```
blueprints/
├── index.json                        # Generated metadata for UI
├── index.schema.json                 # Validation schema
├── text_to_image_flux_1_dev.json     # Blueprint (native ComfyUI subgraph format)
├── text_to_image_flux_1_dev-1.webp   # Thumbnail (optional)
└── ...
```

### Blueprint JSON Format

Blueprints use the native ComfyUI subgraph format with `definitions.subgraphs`:

```json
{
  "id": "workflow-uuid",
  "nodes": [{"id": -1, "type": "subgraph-uuid", ...}],
  "definitions": {
    "subgraphs": [{
      "id": "subgraph-uuid",
      "name": "Text to Image (Flux.1 Dev)",
      "inputs": [
        {"name": "text", "type": "STRING"},
        {"name": "width", "type": "INT"}
      ],
      "outputs": [
        {"name": "IMAGE", "type": "IMAGE"}
      ],
      "nodes": [...],
      "links": [...]
    }]
  }
}
```

### Sync Commands

```bash
# Import and normalize external blueprints
python scripts/blueprints/import_blueprints.py

# Generate manifest and sync to packages
python scripts/sync/sync_blueprints.py
```

### Create PR

1. Test the blueprint in ComfyUI
2. Ensure `python scripts/sync/sync_blueprints.py` produces no changes
3. Bump version in root `pyproject.toml`
4. Create PR

---

## Validation

CI automatically validates:

| Check | Templates | Blueprints |
|-------|-----------|------------|
| JSON syntax | ✅ | ✅ |
| Schema validation | ✅ | ✅ |
| Bundle consistency | ✅ | ✅ |
| Manifest sync | ✅ | ✅ |
| Thumbnails | ✅ | ❌ (optional) |
| ComfyUI node compatibility | ✅ (informational PR comment) | ❌ |

Run locally before committing:
```bash
python scripts/sync/sync_bundles.py      # Templates
python scripts/sync/sync_blueprints.py   # Blueprints
npm run validate:comfyui-nodes           # Optional: node baseline vs templates (needs running ComfyUI)
```

See [`scripts/README.md`](scripts/README.md#comfyui-node-compatibility-check) for local vs static scan modes and log output.
