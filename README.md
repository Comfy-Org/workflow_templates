# workflow_templates

This repo hosts the official ComfyUI **workflow templates** and **subgraph blueprints**.

New to the process? Start with [docs/PROCESS.md](docs/PROCESS.md) — the end-to-end map, who can own
which stage, and the definition of done.

**CCC** stands for **Comfy Content Catalog**. It is where the team reviews workflow
drafts and publishes catalog entries, including the workflow, cover, description and
example inputs and outputs. See [Maintaining templates with CCC](#maintaining-templates-with-ccc)
for the review process or [Repository skills](#repository-skills) to choose an agent task.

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

**Do not rename existing files in this repository** — template JSONs (`templates/<name>.json`),
their thumbnails and sample assets (`templates/<name>-1.webp`, `input/`, `output/`), or the model
files they reference. These names are used as IDs outside this repo, and a rename breaks them
silently: no redirect, no error message.

This is about file names only. A template's display `title`, description and translations are not
identifiers and can be renamed freely.

### Where the names are used

- **`comfyui-workflow-templates*` wheels** (packaged from `packages/` into the ComfyUI frontend):
  file names under `templates/`, `input/`, `output/` and `thumbnail/`. Renaming hides the template,
  its thumbnail or its inputs from installed users.
- **`templates/index.json`** (`name`, `thumbnail`, `io.*`): the `name` is the slug on
  [comfy.org/workflows](https://comfy.org/workflows/) (`site/`), the `?template=<name>` parameter in
  Comfy Cloud deep links, and what docs.comfy.org tutorials and `links.comfy.org` short links point
  at. Renaming makes those pages and links 404 or open nothing.
- **Content Catalog / Hub**: descriptions, translations, thumbnails and usage stats are keyed by
  `name` and media paths.
- **Hugging Face `Comfy-Org/*` model repos**: the `…/resolve/main/…` URLs written in template notes
  and the links from model cards back to templates.
- **Inside a template JSON**: model loader widgets store the model file name verbatim, and
  `LoadImage` stores the input asset file name verbatim. Renaming one side without the other makes
  the template fail on first load.

### Before renaming anything

Open the related PRs in the consuming repos and keep the HF links in sync first, then land the rename
in one PR across everything that spells the name: the file itself, `templates/index.json`, the locale
`index.<locale>.json` files (generated from `scripts/data/i18n.json`), `bundles.json` and any note
URLs — then run `pnpm sync:templates` and the validators. For an open-weight model file, the loader
widget value, the file name in the `Comfy-Org/*` Hugging Face repo and the `resolve` URL in the note
must stay identical, so update Hugging Face first and keep the old file in place until every template
is updated. Closed-source / partner API models have no downloadable file, so there is no HF file name
involved — but if a vendor renames a model, update the model id in the node widget together with the
title, description, translations and note copy; the template's own `name` and asset file names still
have to stay consistent.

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
  - [Maintaining templates with CCC](#maintaining-templates-with-ccc)
  - [Repository skills](#repository-skills)
  - [Adding New Templates](#adding-new-templates)
  - [Adding New Blueprints](#adding-new-blueprints)
  - [Validation](#validation)

## Maintaining templates with CCC

For public templates, start with a Git branch based on `main`. Use GitHub to review the
workflow, assets and index changes together. Before editing, check for an open PR or an
active CCC draft for the same workflow. Coordinate with its owner so only one person
edits the graph at a time.

### Update an existing workflow

1. **Author** — Find the template by its `name` in [the English index](templates/index.json).
   For example, to improve [MiniMax H3 text to video](templates/video_minimax_h3_t2v.json),
   load that JSON in ComfyUI and run it before and after the change with the same inputs.
   Record the settings, runtime and output quality in the PR so a reviewer can reproduce
   the comparison. Keep the filename stable.
2. **Author** — Save the updated graph. Update any affected covers, inputs, examples,
   index fields and translations. Run `npm run validate:templates` and inspect the diff.
   Open a PR targeting `main`. Community contributors can use a fork without CCC access.
3. **Reviewer and maintainer** — Check the graph, example output and CI results. For a
   same-repository PR, once the sync workflow is on `main`, request a CCC draft with `sync-to-ccc`. Both the author and
   labeler must be repository admins or active Comfy-Org members. Normally, a human
   with push access other than the author must approve the latest commit on a non-draft
   PR. Labeling and approval can happen in either order. New pushes recheck eligibility.
   See [PR sync rules and exceptions](scripts/ccc/README.md#sync-a-pull-request).
4. **Maintainer** — Before merging, check the **Sync CCC drafts** run and the bot's
   commit on the PR branch. **CCC offline checks** alone only validate the data and
   scripts. Fork PRs need a maintainer to [sync the reviewed changes manually](scripts/ccc/README.md#manual-commands).
5. **Catalog publisher** — Check the saved draft, cover, Run form and sample outputs
   against the reviewed workflow. Publish in CCC when cleared for release and verify
   the live entry. Merging, adding the PyPI `release` label or creating a Git tag
   does not publish a CCC draft.

For a new workflow, follow [Adding New Templates](#adding-new-templates) first,
then use steps 3–5 above for catalog review and publication.

### When the usual path changes

| Situation | What to do |
|---|---|
| Someone edited the CCC draft | Compare the UID, revision and both UI and API graphs with the PR. Reconcile edits with the draft owner, update the PR and request fresh review. A skipped hash in `sync-state.json` records what the bot saw. It does not authorize an overwrite. Check for partial saves before retrying. |
| A workflow exists only in CCC | [List candidates and preview by UID](scripts/ccc/README.md#import-a-workflow-from-ccc). Import the graph, covers and available examples on a branch. Review the assets and open a PR without `sync-to-ccc`. Published entries are the default. To include unpublished work, use `--include-drafts` for both discovery and import. Keep it private until cleared. |
| A launch is confidential | Keep the branch local. Share a [Git bundle and handoff notes](.claude/skills/handing-off-private-releases/SKILL.md) privately with the reviewer. Identify the commit under review and who will release it. If needed, sync an unpublished draft locally. Wait for clearance before pushing to GitHub, opening a public PR or publishing in CCC. |

### What a sync updates

| Operation | Result |
|---|---|
| GitHub PR → CCC | An eligible `sync-to-ccc` run saves relevant graph, cover and English metadata changes as drafts. The bot commits new UID mappings in `scripts/ccc/template-map.json` and sync results in `scripts/ccc/sync-state.json` back to the PR branch when they change. |
| CCC → existing local records | `pull --write` adds exact-name mappings and refreshes long-form copy in `records.json`. It leaves local workflow JSON and assets untouched. |
| CCC → new local template | `pull --uid <uid> --write` imports a missing workflow, WebP covers and available input and output assets. It updates the index, bundle, mapping, copy and graph hashes. The author reviews and commits these files. |

For local commands, omit `--write` to preview changes. See the [CCC command guide](scripts/ccc/README.md).

### CCC access

For local CCC operations, sign in with a Comfy Account that already has CCC access,
[create an API key](https://platform.comfy.org/profile/api-keys) and set `CCC_API_KEY`
privately. PR automation uses the [repository Actions secret](scripts/ccc/README.md#configuration).
Never paste a key into a PR or an agent prompt.

## Repository skills

Each skill is a guide for an agent. Open the linked instructions to follow the same
steps yourself. The last column shows what can change when you apply the instructions.

### Workflows and distribution

| Skill | When to use it | Files or results |
|---|---|---|
| [editing-workflow-json](.claude/skills/editing-workflow-json/SKILL.md) | Change settings, fix wiring or reorganize a graph. | Nodes, links, groups and notes in the workflow JSON. |
| [managing-templates](.claude/skills/managing-templates/SKILL.md) | Add or rename a template, or replace its cover. | Workflow files, WebP thumbnails, index entries and bundle registration. |
| [managing-bundles](.claude/skills/managing-bundles/SKILL.md) | Change packaging, picker categories or display order. | Package membership in `bundles.json` or category and order in `templates/index.json`. |
| [managing-translations](.claude/skills/managing-translations/SKILL.md) | Translate titles and descriptions or check language coverage. | Localized `templates/index.<locale>.json` files and coverage results. |
| [importing-subgraphs](.claude/skills/importing-subgraphs/SKILL.md) | Register a reusable node group as a blueprint. | Blueprint JSON, thumbnails, `blueprints/index.json` and `blueprints_bundles.json`. |
| [managing-mcp-index](.claude/skills/managing-mcp-index/SKILL.md) | Refresh template recommendations and model information for Comfy Cloud MCP tools. | `templates/index.mcp.json`, model profiles and generated descriptions. |

### Catalog and releases

| Skill | When to use it | Files or results |
|---|---|---|
| [ccc-sync](.claude/skills/ccc-sync/SKILL.md) | Check drift, import a workflow, update a draft or investigate a skipped sync. | A preview, local imports and sync records, or CCC drafts. Publication is separate. |
| [handing-off-private-releases](.claude/skills/handing-off-private-releases/SKILL.md) | Transfer an embargoed branch to a colleague before launch. | A private Git bundle and `HANDOFF.md` with release instructions. |
| [managing-releases](.claude/skills/managing-releases/SKILL.md) | Prepare a version bump and verify publication. | Package versions, manifests, GitHub Release and PyPI wheels for an authorized release. |

### Template site

| Skill | When to use it | Files or results |
|---|---|---|
| [editing-site-content](.claude/skills/editing-site-content/SKILL.md) | Keep hand-written page copy across AI regenerations. | Per-template JSON in `site/overrides/templates/`. |
| [regenerating-ai-content](.claude/skills/regenerating-ai-content/SKILL.md) | Refresh generated page copy or fix placeholder text. | Local cache and generated pages in `site/src/content/templates/`. |
| [managing-use-case-pages](.claude/skills/managing-use-case-pages/SKILL.md) | Create or edit a landing page for a specific use case. | The page registry in `use-cases.ts` and copy in `site/src/content/landing/use-cases/`. |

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
