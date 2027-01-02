# workflow_templates

This repo hosts the official ComfyUI **workflow templates** and packages **subgraph blueprints for Comfy Cloud**.
For built-in local blueprints, see [ComfyUI core](https://github.com/Comfy-Org/ComfyUI/tree/master/blueprints).

## Your first contribution

Start with one public template. You can test a change locally and submit a pull
request (PR) without access to the **Comfy Content Catalog (CCC)**, where the team
reviews drafts and publishes workflow entries. The steps below cover public work.
For unreleased material, check [confidential releases](#confidential-releases) first.

Ask your agent to prepare and check the change locally. **Review the result yourself
before asking the agent to push.** A maintainer reviews the PR separately on GitHub.

```mermaid
flowchart TD
    A["Agent prepares local edits"] --> B["Agent runs checks and shows diff"]
    B --> C{"Human review OK?"}
    C -->|Needs changes| D["Agent revises locally"]
    D --> B
    C -->|Ready to share| E["Agent opens PR"]
    E --> F["Maintainer reviews PR"]
```

| Step | Who | What to do |
|---|---|---|
| 1. Prepare | Agent | Start with the [practice task](#practice-without-publishing) or the [public contribution prompt](#public-contribution-prompt). Check [the index](templates/index.json) and open PRs for duplicates. Work on a separate local branch. |
| 2. Check | Agent | [Run validation](#check-your-changes). Show the diff, a preview, test results and anything still unverified. Stop before pushing. |
| 3. Review locally | You | Use the [human review checklist](#human-review-before-pushing). Give the agent specific corrections and repeat the checks as needed. |
| 4. Submit | Agent | After you confirm the change is ready to share, open a PR targeting `main` with the preview, test results and reproduction steps. Use a fork if needed. |
| 5. Review on GitHub | Maintainer | Review the submitted changes and CI results. Request fixes or approve the current commit and [coordinate CCC sync](#how-a-change-reaches-ccc). |

### Human review before pushing

- [ ] Compare the diff with your request. Check for unrelated files, private model
      details and credentials before anything leaves your machine.
- [ ] [Preview the card](#local-preview-and-manual-edits). Check the title, category,
      cover and provider icons at the size users will see.
- [ ] For graph changes, run the original and updated workflows with the same inputs
      in ComfyUI. For new workflows, test the defaults. Check required files and
      compare the output with the example. Listen to audio samples when relevant.
- [ ] Read the agent's test results. Resolve failures and check any steps the agent
      could not run. Repeat this review after revisions.

### Choose a task

Pick a prompt below and replace the bracketed details. Start locally and review
the result before asking for a PR. See [all template skills](#repository-skills).

| Task | Prompt for your agent | Review first |
|---|---|---|
| Add a template | Use [managing-templates](.claude/skills/managing-templates/SKILL.md) to register [workflow] locally. Check for duplicates and list missing assets. | Inputs, default output and model links |
| Edit a graph | Use [editing-workflow-json](.claude/skills/editing-workflow-json/SKILL.md) to change [setting] in [name]. Show a before-and-after diff. | Wiring and reproducible output |
| Replace a cover | Use [managing-templates](.claude/skills/managing-templates/SKILL.md) to make a cover from [output]. Show the card at picker size. | Crop, legibility and matching output |
| Translate | Use [managing-translations](.claude/skills/managing-translations/SKILL.md) to update [locale] for [name]. Preserve other translations. | Localized title and description |
| Fix a check | Read the first failing check on [PR]. Reproduce it locally, propose a minimal fix and show the rerun result. | Check name, error and changed files |
| Check CCC | Use [ccc-sync](.claude/skills/ccc-sync/SKILL.md) to compare [name] with CCC. Report differences without writing. | UID, draft owner and graph hashes |

For a new workflow, provide the exported JSON, model links, sample inputs, actual
outputs and a short description of what the default run should do. A typical set
of files for review looks like this. Omit inputs the workflow does not need.

```text
templates/example.json
templates/example-1.webp
input/example_source.png
output/example.png
```

### Practice without publishing

Open a local checkout of [workflow_templates](https://github.com/Comfy-Org/workflow_templates)
in your coding agent. If you have no checkout yet, ask the agent to clone that repository.
Use a checkout that includes the [template skill](.claude/skills/managing-templates/SKILL.md).
Start with this prompt.

> Read AGENTS.md and the managing-templates skill. Check for existing local edits
> and create a practice branch from main in a separate worktree. Pick one public
> template and shorten its English title without changing its filename or ID.
> Show me the original and revised titles, the diff and the validation results.
> Keep this exercise local. Do not push, open a PR or contact CCC.

Use [Template Manager](#local-preview-and-manual-edits) to compare the two titles.
Check that the new title fits on the card and still identifies the task. The exercise
ends here. Return to your original checkout and leave the practice branch out of real PRs.

### Check your changes

For a first contribution, use Git, a coding agent and Python 3. Install ComfyUI
to test the graph. Node.js and pnpm are needed for the optional local Template
Manager. To submit a PR, sign in to GitHub with access to a branch or fork.

Ask the agent to run the three checks from the repository root. For a manual run with
Python 3 on macOS or Linux, create a virtual environment once and activate it in
each new terminal. On Windows PowerShell, activate with `.venv\Scripts\Activate.ps1`.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install jsonschema
python scripts/validate/validate_templates.py
python scripts/validate/validate_thumbnails.py
python scripts/sync/sync_bundles.py --check-only
git status --short
git diff --stat
```

| If you see… | Next step |
|---|---|
| Missing Python or `jsonschema` | Check that Python 3 is installed and the environment is active in the terminal running the checks. |
| A validation failure | Give the agent the failing command, filename and first error. Fix the affected entry or asset and rerun the checks. |
| A missing model, node or input in ComfyUI | Record its exact name and your ComfyUI version. Verify the model link, required version and sample input before retrying. |
| Unexpected files in the diff | Ask the agent to explain each change. Keep unrelated work out of the PR. |

For more detail, see [team responsibilities](docs/PROCESS.md), [repository skills](#repository-skills)
and the [template field guide](#adding-new-templates).

## Overview

| Content | Description | Location |
|---------|-------------|----------|
| **Workflow Templates** | Full standalone workflows for the template picker | `templates/`, `packages/` |
| **Subgraph Blueprints** | [Cloud blueprint package](#adding-new-blueprints) for reusable node groups | `blueprints/`, `packages/blueprints/` |

The repository uses a **package-per-media** structure for Python distribution:

- `packages/core` – manifest + loader helpers shipped as `comfyui-workflow-templates-core`
- `packages/media_*` – workflow template JSON + preview assets for each media type
- `packages/blueprints` – subgraph blueprint JSON + preview assets as `comfyui-subgraph-blueprints`
- `packages/meta` and the root `pyproject.toml` – the `comfyui-workflow-templates` meta package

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
- **`templates/index.json`** (`name`, `thumbnail`, `io.*`): the `name` supplies the
  `?template=<name>` parameter in Comfy Cloud deep links. Changing it can break links
  from docs.comfy.org tutorials and `links.comfy.org` short links.
- **Content Catalog / Hub**: descriptions, translations, thumbnails and usage stats are keyed by
  `name` and media paths.
- **Hugging Face `Comfy-Org/*` model repos**: the `…/resolve/main/…` URLs written in template notes
  and the links from model cards back to templates.
- **Inside a template JSON**: model loader widgets store the model file name verbatim, and
  `LoadImage` stores the input asset file name verbatim. Renaming one side without the other makes
  the template fail on first load.

### Example: one workflow, two external references

The Z-Image-Turbo workflow shows why a rename can pass local validation and
still break a download or preview elsewhere.

| Where to check | What depends on the filename |
|---|---|
| [Comfy-Org/docs · Z-Image-Turbo tutorial](https://github.com/Comfy-Org/docs/blob/main/tutorials/image/z-image/z-image-turbo.mdx#L36-L49) | The **Download Workflow** button links to [`templates/image_z_image_turbo.json`](templates/image_z_image_turbo.json). The page embeds [the WebP cover](templates/image_z_image_turbo-1.webp) and [the sample output](output/image_z_image_turbo.png) directly from `main`. |
| [Hugging Face · Comfy-Org/z_image_turbo](https://huggingface.co/Comfy-Org/z_image_turbo#workflows) | In **Workflows**, the first row links both the title and preview to the same JSON and loads `templates/image_z_image_turbo-1.webp` from this repository. |

To change the wording on the card, edit `title` and its translations. Keep
`image_z_image_turbo` as the ID and leave the filenames unchanged.

### Before renaming anything

Search the docs repository and related Hugging Face model cards for the old template ID
and each asset filename. Coordinate updates with their owners before landing the rename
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
| Add or update a workflow template | [Ask an agent to prepare a PR](#contributing-with-an-agent) with the workflow, cover, index and bundle changes. |
| Add a Cloud blueprint | Edit `blueprints/`, `blueprints_bundles.json`, then `python scripts/sync/sync_blueprints.py` |
| Import external blueprints | Copy JSONs to `blueprints/`, then `python scripts/blueprints/import_blueprints.py` |
| Check node compatibility | `npm run validate:comfyui-nodes` (local ComfyUI) or see [`scripts/README.md`](scripts/README.md#comfyui-node-compatibility-check) |

---

- [workflow\_templates](#workflow_templates)
  - [Your first contribution](#your-first-contribution)
    - [Choose a task](#choose-a-task)
  - [Overview](#overview)
  - [File naming is a public contract](#file-naming-is-a-public-contract)
  - [Quick Start](#quick-start)
  - [Contributing with an agent](#contributing-with-an-agent)
    - [Confidential releases](#confidential-releases)
  - [Maintaining templates with CCC](#maintaining-templates-with-ccc)
    - [Sync from a local branch](#sync-from-a-local-branch)
    - [Review conflicts](#review-conflicts-outside-the-worktree)
  - [Repository skills](#repository-skills)
  - [Adding New Templates](#adding-new-templates)
  - [Adding New Blueprints](#adding-new-blueprints)
  - [Validation](#validation)

## Contributing with an agent

### Confidential releases

For an **unreleased model**, treat its information and related template materials
as confidential if **any one** of the following applies.

- The corresponding ComfyUI core node does not yet support the model.
- There is no public PR for the core node change that adds model support.
- The corresponding core node PR is in a private repository.

Check the **core node PR** before using the public contribution prompt below.
A public PR alone does not lift an embargo. Keep model names, links, workflow JSON,
covers, sample files and metadata off public branches, forks and draft PRs until
release clearance. Even a branch name or commit message can disclose the model.

Choose the handling process by template source.

| Template source | Before release clearance |
|---|---|
| PyPI package installed with pip | Use [private handoff](.claude/skills/handing-off-private-releases/SKILL.md) only when a colleague needs to ship the package. Share the Git bundle and release notes privately with that person. Both parties keep the branch unpushed. |
| CCC after migration | Keep the workflow, covers, sample assets and metadata local. Skip the package handoff. Do not push to any remote, upload a CCC draft or publish the entry. |

Running a sync command locally can still send files to the shared catalog.
For a CCC release, use local previews and offline checks until the release owner
clears the material for publication.

### Public contribution prompt

Prefer an agent for adding and maintaining templates. Give it the exported workflow,
sample inputs, real outputs, model links and the intended change. For an update, include
the existing template name. Here is a starting prompt for public work.

#### Prepare locally

> Read AGENTS.md and the managing-templates skill. Check for an existing entry and
> related PRs. Prepare a local branch from main. Update the graph, cover, index,
> bundle and translations as needed. Run the relevant checks and show me the diff,
> a preview, test results and anything I need to verify. Stop before pushing,
> opening a PR or syncing to CCC.

#### Submit after human review

> Push the reviewed changes and open a PR against Comfy-Org/workflow_templates
> targeting main. Include the preview, reproduction steps, test results and any
> remaining limitations. Leave CCC sync, merging and publication to maintainers.

### Local preview and manual edits

For a visual comparison or a manual edit, use
[ComfyUI Template Manager](https://github.com/comfyui-wiki/ComfyUI_Template_Manager).
Run these commands in the **Template Manager** checkout. Point the path at your
local **workflow_templates** worktree and choose the base ref in that worktree.

```bash
pnpm install
WORKFLOW_TEMPLATES_MODE=local \
WORKFLOW_TEMPLATES_PATH=/absolute/path/to/workflow_templates \
WORKFLOW_TEMPLATES_COMPARE_REF=origin/main \
pnpm dev
```

Open the local URL printed by the server. Compare the changed cards against the
base branch, check the files with `git status` and submit reviewed edits through a PR.
Use the [field guide below](#adding-new-templates) to check the agent's work or edit by hand.

## Maintaining templates with CCC

For public templates, start with a Git branch based on `main`. Use GitHub to review the
workflow, assets and index changes together. Before editing, check for an open PR or an
active CCC draft for the same workflow. Coordinate with its owner so only one person
edits the graph at a time.

### Sync from a local branch

For a public workflow, check `git status -sb` and run
[`ccc_sync.py status`](scripts/ccc/README.md#first-local-check) from the intended
worktree. Set `STEM` to the workflow filename without `.json`. For an existing
mapping, preview a workflow JSON change with

```bash
python3 scripts/ccc/ccc_sync.py push --changed-files "templates/$STEM.json" --report .ccc-work/push.json
```

Use `--stems "$STEM"` instead of `--changed-files` to select a record without
requesting graph replacement.
Use [the manual guide](scripts/ccc/README.md#manual-commands) for new records or
cover changes. After review and authorization, repeat the scoped preview with
`--write` and verify the saved draft. This writes to CCC independently of
`git push`. Review any local sync records before committing or pushing to GitHub.

### Review conflicts outside the worktree

**Sync skips the affected workflow by default.** Other workflows can still sync.
Both local and PR sync use [template-map.json](scripts/ccc/template-map.json).
Find the workflow by filename without `.json`. Only its top-level `uid` receives
updates. [Other records with the same name](scripts/ccc/README.md#multiple-ccc-records-with-the-same-template-name)
stay in `same_name_records` for review. Check both graphs and page links before
considering removal.

| In the mapping | What it means |
| --- | --- |
| `synced` | The last confirmed CCC hashes for this UID |
| `conflict` | Why sync skipped the workflow and the current draft hashes, when available |

Compare `download_sha` (UI) and `api_sha` (API) across those two entries.
A local edit alone is safe to submit. A change to either CCC hash requires review.
A missing baseline or a different UID means the comparison is unavailable.
Another editor's draft can also block a write even if the hashes match.

The PR bot commits these records to the PR branch. Local `push --write`
updates the map in your worktree. A preview leaves it intact and can save
a separate `--report` with `before` and `observed` hashes.

**Ask a reviewer to download the CCC copy** using the [external comparison steps](scripts/ccc/README.md#review-a-graph-conflict).
Sync does not replace your local JSON. Keep the review copy outside the repository.

1. Compare the current local file, including uncommitted edits, with the correct
   CCC revision. Open the two UI graphs in separate ComfyUI tabs. Inspect nodes,
   links, settings, model names and inputs. Check the API graph separately.
2. Show the reviewer the file paths and a summary of changes on each side.
   Wait for a human to choose which edits to keep or combine. Leave unresolved
   workflows skipped.
3. Recheck the local file and remote revision before applying approved edits.
   If either changed, compare again. Have a human verify the final JSON and
   explicitly confirm the target before any overwrite. Preview sync again.

### How a change reaches CCC

For maintainers, the first decision is whether the PR qualifies for automation.
The automatic path requires the sync workflow on `main`. A fork or an external
author outside the eligibility rules needs a maintainer to handle the draft.

```mermaid
flowchart TD
    A["PR targeting main"] --> B{"Eligible PR?"}
    B -->|No| C["Manual sync after review"]
    B -->|Yes| D{"Authorized?"}
    D -->|No| E["Wait for authorization"]
    D -->|Yes| F["Bot syncs and records"]
    C --> G{"Draft verified?"}
    F --> G
    G -->|No| H["Inspect sync results"]
    G -->|Yes| I["Publish when cleared"]
```

1. **Reviewer** — Check the diff, workflow output and CI results. Compare with
   the author's preview. **CCC offline checks** validate files and scripts only.
2. **Maintainer** — For automatic sync, the PR must be open and ready for review.
   Both the author and whoever last applied `sync-to-ccc` must be repository admins
   or public Comfy-Org members. Normally a human with push access other than the
   author must approve the latest commit. Labeling and approval work in either order.
   New pushes recheck eligibility. See [rules and exceptions](scripts/ccc/README.md#sync-a-pull-request).
3. **Maintainer** — Check **Sync CCC drafts** and the bot's writeback on the PR
   branch before merging. For an ineligible PR, use the [manual commands](scripts/ccc/README.md#manual-commands)
   from a trusted checkout with the reviewed template data. Preview the affected
   templates before writing. Never give a contributor the catalog key.
4. **Catalog publisher** — Compare the draft graph, cover, Run form and sample
   outputs with the reviewed change. Publish when cleared, then verify the
   live entry. Merging, a PyPI `release` label or a Git tag cannot publish the draft.

### When the usual path changes

| Situation | What to do |
|---|---|
| Someone edited the CCC draft | [Compare both copies outside the worktree](#review-conflicts-outside-the-worktree) with the draft owner before updating the PR. A conflict in `template-map.json` records what the bot saw. It does not authorize an overwrite. Check for partial saves before retrying. |
| A workflow exists only in CCC | [List candidates and preview by UID](scripts/ccc/README.md#import-a-workflow-from-ccc). Import the graph, covers and available examples on a branch. Review the assets and open a PR without `sync-to-ccc`. Published entries are the default. To include unpublished work, use `--include-drafts` for both discovery and import. Keep it private until cleared. |

### What a sync updates

| Operation | Result |
|---|---|
| GitHub PR → CCC | An eligible `sync-to-ccc` run saves relevant graph, cover and English metadata changes as drafts. The bot commits UID mappings and sync results in `scripts/ccc/template-map.json` back to the PR branch when they change. |
| CCC → existing local records | `pull --write` adds exact-name mappings and refreshes long-form copy in `records.json`. It leaves local workflow JSON and assets untouched. |
| CCC → new local template | `pull --uid <uid> --write` imports a missing workflow, WebP covers and available input and output assets. It updates the index, bundle, mapping, copy and graph hashes. The author reviews and commits these files. |

For local commands, omit `--write` to preview changes. See the [CCC command guide](scripts/ccc/README.md).

### CCC access

Template contributors can submit a PR without a key. If you need catalog access,
contact a catalog maintainer. For a [first read-only check](scripts/ccc/README.md#first-local-check),
sign in with a Comfy Account that already has CCC access,
[create an API key](https://platform.comfy.org/profile/api-keys) and set `CCC_API_KEY`
privately for local commands.

PR automation uses one [repository Actions secret](scripts/ccc/README.md#configuration),
`LIN_COMFY_API_KEY`. It belongs to Lin (`comfyui-wiki`). **CCC records automated
draft updates under Lin’s Comfy account**, whoever opened or approved the PR.
GitHub Actions commits sync results to the PR as `github-actions[bot]`.
Never paste a key into a PR or an agent prompt.

## Repository skills

These skills guide agents working on templates, packages and CCC. Open the linked instructions to follow the same
steps yourself. The last column shows what can change when you apply the instructions.

### Workflows and distribution

| Skill | When to use it | Files or results |
|---|---|---|
| [editing-workflow-json](.claude/skills/editing-workflow-json/SKILL.md) | Change settings, fix wiring or reorganize a graph. | Nodes, links, groups and notes in the workflow JSON. |
| [managing-templates](.claude/skills/managing-templates/SKILL.md) | Add or rename a template, or replace its cover. | Workflow files, WebP thumbnails, index entries and bundle registration. |
| [managing-bundles](.claude/skills/managing-bundles/SKILL.md) | Change packaging, picker categories or display order. | Package membership in `bundles.json` or category and order in `templates/index.json`. |
| [managing-translations](.claude/skills/managing-translations/SKILL.md) | Translate titles and descriptions or check language coverage. | Localized `templates/index.<locale>.json` files and coverage results. |
| [importing-subgraphs](.claude/skills/importing-subgraphs/SKILL.md) | Register a node group in the Cloud blueprint package. | Blueprint JSON, generated index, bundle, package files and blueprint manifest. |
| [managing-mcp-index](.claude/skills/managing-mcp-index/SKILL.md) | Refresh template recommendations and model information for Comfy Cloud MCP tools. | `templates/index.mcp.json`, model profiles and generated descriptions. |

### Catalog and releases

| Skill | When to use it | Files or results |
|---|---|---|
| [ccc-sync](.claude/skills/ccc-sync/SKILL.md) | Check drift, import a workflow, update a draft or investigate a skipped sync. | A preview, local imports and sync records, or CCC drafts. Publication is separate. |
| [handing-off-private-releases](.claude/skills/handing-off-private-releases/SKILL.md) | Hand off a confidential PyPI package release to a colleague. Skip this skill for CCC releases. | A private Git bundle and `HANDOFF.md` with release instructions. |
| [managing-releases](.claude/skills/managing-releases/SKILL.md) | Prepare a version bump and verify publication. | Package versions, manifests, GitHub Release and PyPI wheels for an authorized release. |

## Adding New Templates

The following checklist uses Wan 2.1 text to video as an example.

### 1 — Find the templates folder

Work in [`templates/`](templates/) on your contribution branch. Search
[`templates/index.json`](templates/index.json) for an existing workflow first.
Use [Template Manager](#local-preview-and-manual-edits) to preview local changes.

### 2 — Obtain Workflow

Export the workflow JSON from ComfyUI. For an existing example, load the original
file or a media file with embedded workflow metadata and verify the graph before
exporting. The [Wan 2.1 examples](https://comfyanonymous.github.io/ComfyUI_examples/wan/)
include a text-to-video workflow.

> [!IMPORTANT]
>
> Make sure you start ComfyUI with `--disable-all-custom-nodes` when creating the workflow file (to prevent custom extensions adding metadata into the saved workflow file)

### 3 — Obtain Thumbnails

Run the workflow with its default settings and use a real output for the cover.
Compare the saved result with the card in the template picker. Keep the subject
visible inside the square crop and clear of the badges in the upper corners.

| Saved output | Template card in ComfyUI frontend 1.62.3 |
|---|---|
| <img src="output/api_moss_image_t2i.png" width="400" alt="MOSS Image output showing a portrait with red fabric against a blue sky"> | <img src="docs/pictures/moss-image-template-card.png" width="314" alt="The same portrait in the MOSS Image card with the node graph and partner badges"> |

The [MOSS Image workflow](templates/api_moss_image_t2i.json) uses
[`api_moss_image_t2i-1.webp`](templates/api_moss_image_t2i-1.webp) for the card.
The title, tags and badges come from the frontend. Leave them out of the artwork.
For a video workflow like Wan 2.1, use an animated WebP from the generated clip.

### 4 — Choose Thumbnail Type

Use a still WebP for a single result or an animated WebP when motion matters.
Choose an optional `thumbnailVariant` only when it helps explain the workflow.

| Single result | Before and after | Alternate on hover |
|---|---|---|
| ![Single cover](docs/pictures/thumbnail-variants/default.gif) | ![Comparison slider](docs/pictures/thumbnail-variants/compare-slider.gif) | ![Dissolve on hover](docs/pictures/thumbnail-variants/hover-disolve.gif) |
| One `-1.webp` file | `compareSlider` with `-1.webp` and `-2.webp` | `hoverDissolve` with `-1.webp` and `-2.webp` |

**Music and audio templates** — Avoid audio-only covers (`mediaType` set to `audio`). A playback control gives
people little to recognize while browsing, and they need to listen to judge the sound.
Use a WebP cover (`mediaType` set to `image`) that identifies the task, such as a microphone and transcript for
speech synthesis or an instrument for music generation. Provide a playable example
output for listening and keep the workflow in its audio category.

For the Wan example, use an animated WebP with no hover effect.

### 5 — Compress Assets

Export a WebP and compare it with the original at card size. Check text legibility,
fine details and motion after compression. Follow the [thumbnail guide](.claude/skills/managing-templates/references/thumbnails.md)
for export settings and examples.

### 6 — Name and Place New Files

For a new template, choose a stable `snake_case` name. Match the cover prefix to
the workflow filename. Include the second cover only for a two-image effect.

```text
your_template_name.json
your_template_name-1.webp
your_template_name-2.webp
```

The existing Wan 2.1 example uses one animated cover.

```text
text_to_video_wan.json
text_to_video_wan-1.webp
```

Place new files in `templates/`. Preserve existing filenames when updating a template.

### 7 — Assign Bundle & Sync Assets

Assign each template to exactly one media bundle in [`bundles.json`](bundles.json).
For new templates use `recommended_asset_bundle` in the
[version policy](scripts/data/version_policy.json). Keep existing assignments unless
you are intentionally migrating a bundle. Picker categories are independent of packaging.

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

For a regular PR, run `python scripts/sync/sync_bundles.py --check-only`.
For a release or an explicit packaging test, regenerate the manifest and package files with either command.

```bash
python scripts/sync/sync_bundles.py
# or via Nx
npm run sync
```

Template-only PRs still must keep `bundles.json` complete (every `templates/*.json`
assigned); CI checks that without requiring a manifest rewrite.

### 8 — Add Entry to `index.json`

Find an existing section in [`templates/index.json`](templates/index.json) and add the
entry to its `templates` array. The screenshot shows **Templates → Image Tools** in
ComfyUI frontend 1.62.3 with this repository's index and covers.

![Image Tools selected in the ComfyUI template picker, with category navigation, filters and workflow cards](docs/pictures/template-picker-image-tools.png)

#### Choose the sidebar section

| Index group | Section titles |
|---|---|
| `Applied` | Product & Ads, Characters & Avatars, Brand & Design |
| `Foundation` | Image, Image Tools, Video, Video Tools, Speech & Voice, Music & SFX, 3D & Textures, Vector, LLM, Node Basics |

Choose by task. Put text-to-video generation in **Video** and video enhancement in
**Video Tools**. **All Templates** and **Popular** are picker views. Do not create
duplicate entries for them. The section's `icon` sets its sidebar symbol, such as
`icon-[lucide--maximize-2]` for Image Tools. Reuse the section when adding a card.

#### Insert an entry in an existing section

For the Wan example, find the **Video** section and insert one object in its
`templates` array. The diff below shows how the existing Wan entry fits between
two neighboring entries. The `+` signs mark added lines. Leave them out of the
JSON and keep the commas between objects.

```diff
         "minComfyUIVersion": "0.3.31"
       },
+      {
+        "name": "text_to_video_wan",
+        "title": "Wan 2.1 Text to Video",
+        "description": "Generate videos from text prompts using Wan 2.1.",
+        "mediaType": "image",
+        "mediaSubtype": "webp",
+        "tutorialUrl": "https://docs.comfy.org/tutorials/video/wan/wan-video",
+        "tags": ["Text to Video","Video"],
+        "models": ["Wan2.1","Wan"],
+        "date": "2025-03-01",
+        "size": 9824737690,
+        "usage": 101,
+        "username": "ComfyUI",
+        "minComfyUIVersion": "0.3.31"
+      },
       {
         "name": "templates-6-key-frames",
```

The Wan diff includes every field in the existing entry. Its `usage` of `101`
belongs to that workflow. For a new entry, use a unique `name` and start both
`usage` and `searchRank` at `0`. Edit an existing entry in place.

#### Complete example with inputs, outputs and a comparison cover

The fourth card in **Image Tools** uses the entry below. Open the
[workflow JSON](templates/api_nano_banana_3_upscale.json) alongside the example.
Node `1` loads the [input image](input/brutalist_pavilion_lowres.png) and node
`6` saves the [upscaled output](output/api_nano_banana_3_upscale.png).

```json
{
  "name": "api_nano_banana_3_upscale",
  "title": "Nano Banana 3: Image Upscale",
  "description": "Upscale an image with Nano Banana 3 at 2K, 4K or 8K. The model redraws fine detail, so small text and textures can change. Every image in a batch is upscaled and billed separately.",
  "mediaType": "image",
  "mediaSubtype": "webp",
  "tags": ["API", "Image Upscale"],
  "models": ["Nano Banana 3"],
  "logos": [{"provider": "Google"}],
  "date": "2026-12-16",
  "openSource": false,
  "size": 0,
  "usage": 206,
  "searchRank": 0,
  "username": "ComfyUI",
  "minComfyUIVersion": "0.49.2",
  "io": {
    "inputs": [
      {
        "nodeId": 1,
        "nodeType": "LoadImage",
        "file": "brutalist_pavilion_lowres.png",
        "mediaType": "image"
      }
    ],
    "outputs": [
      {
        "nodeId": 6,
        "nodeType": "SaveImage",
        "file": "api_nano_banana_3_upscale.png",
        "mediaType": "image"
      }
    ]
  },
  "thumbnailVariant": "compareSlider",
  "thumbnail": [
    "input/brutalist_pavilion_lowres.png",
    "output/api_nano_banana_3_upscale.png"
  ]
}
```

**Check the paths.** In `io`, each filename is relative to its input or output
folder. In `thumbnail`, include the folder name. The picker also needs the
[before WebP](templates/api_nano_banana_3_upscale-1.webp) and
[after WebP](templates/api_nano_banana_3_upscale-2.webp) in `templates/`.

#### Configure the entry fields

The [index schema](templates/index.schema.json) requires `name`, `description`,
`mediaType` and `mediaSubtype`. This repository also requires
`minComfyUIVersion` for new submissions. Include the display and discovery
fields below so users can find and recognize the template.

| Field | How to set it |
|---|---|
| `name` | Match the workflow filename without `.json` and the cover prefix. Keep it stable. |
| `title` | Write the card heading. Put the model and task early so they remain visible on narrow cards. |
| `description` | Explain the result, important controls and limitations in one or two sentences. |
| `mediaType`, `mediaSubtype` | Use `"image"` and `"webp"` for a still or animated WebP cover, even for Wan video. A sample video's own media type goes in `io`. |
| `tags`, `models` | Use arrays of existing task tags and model names. Include `"API"` for partner API templates. |
| `openSource` | Use `false` for partner API workflows. Use `true` when the workflow uses open models. |
| `date`, `username` | Use `YYYY-MM-DD` for the creation or update date and the credited creator's username. |
| `minComfyUIVersion` | Use the first ComfyUI release that supports every required node and model. Follow the [version guide](.claude/skills/managing-templates/SKILL.md#mincomfyuiversion-required). |
| `size` | Record the model download size in bytes when known. An API-only workflow with no local model downloads uses `0`. |
| `usage`, `searchRank` | Initialize both to `0`. Preserve existing values on edits unless the task explicitly changes ranking or usage. |

**Add these fields only when they apply.** A single-cover workflow can omit
the comparison settings. A workflow with no input assets can omit `io.inputs`.

| Field | How to set it |
|---|---|
| `tutorialUrl` | Link directly to a tutorial for this workflow, as in the Wan example. |
| `thumbnailVariant` | Use `compareSlider` for before/after or `hoverDissolve` for alternate views. The schema also accepts `hoverZoom` and `zoomHover`. |
| `thumbnail` | List up to two source paths under `input/`, `output/` or `thumbnail/` in display order. |
| `logos` | Add provider icons using the placement examples below. |
| `io.inputs`, `io.outputs` | Add one object per sample asset. Copy numeric `nodeId` and exact `nodeType` from the graph. Set `file` and its actual `mediaType` (`image`, `video`, `audio` or `3d`). Bundle sync adds `sourceRevision` to packaged inputs. |
| `requiresCustomNodes` | List the required package IDs from the Custom Node Registry. Omit for built-in nodes. |
| `includeOnDistributions` | Restrict availability only when needed, for example `["cloud"]`. Allowed values are `cloud`, `local`, `desktop`, `mac` and `windows`. |
| `isApp` | Run `python3 scripts/sync/sync_is_app.py` to derive the **App** badge from `extra.linearMode`. The field is `true` or absent. |
| `status` | Omit on new entries. The schema accepts `active`, `deprecated` and `archived`. Use the [archive procedure](AGENTS.md#archiving-templates) for removals. |

Keep section settings on the parent object. For example, the **Video** section
uses `moduleName` = `default`, `category` = `Foundation`, `title` = `Video`,
`type` = `video` and `icon` = `icon-[lucide--film]`. Only the card object goes
in its `templates` array. Reserve `isEssential` for the Getting Started section.

#### Place provider icons on the cover

Set `logos` on the **template entry**. Use a provider name from
[`index_logo.json`](templates/index_logo.json). For multiple providers in one row,
use an array such as `"provider": ["Google", "ByteDance"]` in one logo object.
Place the optional `position` inside that same object. Use `label` for custom
text, `gap` for spacing in pixels (default `-6`) and `opacity` for visibility
from `0` to `1` (default `0.85`). Keep the upper corners clear of the mode
label, partner badge and tutorial link.

| Lower right (default) | Lower left | Upper right, below the partner badge |
|---|---|---|
| ![Provider at lower right](docs/pictures/provider-bottom-right.png) | ![Provider at lower left](docs/pictures/provider-bottom-left.png) | ![Provider below the upper-right badge](docs/pictures/provider-upper-right.png) |
| `{"provider":"Google"}` | `{"provider":"Google","position":"bottom-2 left-2"}` | `{"provider":"Google","position":"top-12 right-2"}` |

These are local previews of the same card. Only the provider position changes.
For an upper-left placement below the mode label, use `top-12 left-2`. Check the
card at small widths and on hover so the logo leaves the subject and controls visible.
Validate the entry against [the schema](templates/index.schema.json) and run
`npm run validate:templates`.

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

Add a `MarkdownNote` node with links to relevant [ComfyUI examples](https://github.com/comfyanonymous/ComfyUI_examples) or [tutorials](https://docs.comfy.org/tutorials/).

![Markdown note linking to workflow tutorials](docs/pictures/docs-markdown-node.png)

Raw markdown used:

```markdown
### Learn more about this workflow

> [Wan - ComfyUI_examples](https://comfyanonymous.github.io/ComfyUI_examples/wan/#text-to-video) — Overview
>
> [Wan 2.1 Tutorial - docs.comfy.org](https://docs.comfy.org/tutorials/video/wan/wan-video) — Explanation of concepts and step-by-step tutorial
```

### 12 — Sync Translations

For an index-only update, first edit the relevant title or description translations
in `scripts/data/i18n.json`. Preserve existing translations for unrelated entries.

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

Apply the translations and technical fields to each locale, then inspect the diff.

```bash
python3 scripts/sync/sync_data.py --templates-dir templates --index-only
```

For new templates that need I/O generation or translation tracking, omit
`--index-only` to run the full pipeline. Review all generated changes and keep
release-only manifests out of ordinary template PRs.

For detailed instructions, see [translation guide](docs/I18N_GUIDE.md).

### 13 — Create PR

1. Ask the agent to run validation and summarize any failures. Test the workflow
   with a clean ComfyUI profile and verify that all required inputs are available.
2. Review the workflow, cover preview, bundle assignment and localized indexes.
3. Have the agent open a PR against `Comfy-Org/workflow_templates:main` from your
   branch or fork. Include a sample output and reproduction steps. Follow the
   [catalog review process](#maintaining-templates-with-ccc) for CCC changes.

For a regular template PR, keep the root version unchanged and omit `release`.
CI can update derived indexes on the PR. Merging an ordinary template change
creates neither a GitHub Release nor a PyPI upload. For planned releases,
[check the version and label together](docs/PUBLISHING.md).

See [the original Wan template PR](https://github.com/Comfy-Org/workflow_templates/pull/16).

---

## Adding New Blueprints

A blueprint packages a reusable group of nodes. Local ComfyUI and Comfy Cloud
maintain separate sets. Choose the target before creating a branch.

| Target | Where to contribute |
|---|---|
| Built-in local ComfyUI blueprints | Edit the [core repository's `blueprints/` directory](https://github.com/Comfy-Org/ComfyUI/tree/master/blueprints) on a branch based on its `master` branch. Submit the PR there. |
| Comfy Cloud blueprint package | Use a branch based on `main` here. Follow the steps below for `blueprints/` and the `comfyui-subgraph-blueprints` package. |

For a shared fix, check both copies and link the two PRs. A change here does not
update the built-in local files. See [the blueprint guide](docs/BLUEPRINTS.md).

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

```text
blueprints/
├── index.json                        # Generated metadata for UI
├── index.schema.json                 # Validation schema
├── text_to_image_flux_1_dev.json     # Blueprint (native ComfyUI subgraph format)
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
2. Run `python scripts/validate/validate_blueprints.py`. Include the generated index,
   bundle, package copies and blueprint manifest in the reviewed diff. Repeating
   the import and sync commands should produce no further changes.
3. Open a PR for the Cloud package and link any related core PR. Reserve version bumps for a planned release.

---

## Validation

CI automatically validates:

| Check | Templates | Blueprints |
|-------|-----------|------------|
| JSON syntax | ✅ | ✅ |
| Schema validation | ✅ | ✅ |
| Bundle consistency | ✅ | ✅ |
| Manifest sync | Version-bump PRs | Blueprint PRs |
| Thumbnails | ✅ | Unused by the Cloud blueprint loader |
| ComfyUI node compatibility | ✅ (informational PR comment) | ❌ |

Run the checks relevant to your change before committing.

```bash
python scripts/sync/sync_bundles.py --check-only   # Template assignments
python scripts/validate/validate_blueprints.py     # Blueprint changes
npm run validate:comfyui-nodes           # Optional: node baseline vs templates (needs running ComfyUI)
```

See [`scripts/README.md`](scripts/README.md#comfyui-node-compatibility-check) for local vs static scan modes and log output.
