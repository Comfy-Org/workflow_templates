---
name: ccc-sync
description: "Sync ComfyUI workflow templates with the Comfy Content Catalog (CCC). Use to check drift, import missing workflows and example assets, update CCC drafts, reconcile graph conflicts, or diagnose sync-to-ccc PR runs."
---

# Sync workflow templates with CCC

For an unreleased model, treat the model details and template assets as confidential
if the core node lacks support, if no public PR adds that support, or if the core
node PR is in a private repository. Any one condition is sufficient.


**Confidential releases** — When CCC supplies the templates, keep embargoed work
local until release clearance. A draft upload writes to the shared catalog even
when run locally. Do not push, upload drafts or use the PyPI handoff for this path.
See [confidential releases](../../../README.md#confidential-releases).

Run commands from the repository root in the intended worktree. Check `git status -sb`
before writing. Follow [first local check](../../../scripts/ccc/README.md#first-local-check)
for dependencies and the read-only `status` command. Graph conversion may need `comfy` on PATH.

Use a Comfy Account that already has CCC access. Create a key on the
[Comfy API Keys page](https://platform.comfy.org/profile/api-keys) while signed in
to that account. Set `CCC_API_KEY` privately for local commands. PR automation
uses the single Actions secret `LIN_COMFY_API_KEY`. CCC attributes automated
draft updates to Lin (`comfyui-wiki`). See [Configuration](../../../scripts/ccc/README.md#configuration).

Start with a preview. Apply `--write` only for the requested direction and scope.
A pull writes local files. A create or push changes shared CCC drafts. Publishing
and merging are separate actions.

## Choose the operation

| Goal | Preview from the repository root |
| --- | --- |
| Check mappings, copy drift and cloud compatibility | `python3 scripts/ccc/ccc_sync.py status` |
| Refresh exact-name mappings and long copy for an existing template | `python3 scripts/ccc/ccc_sync.py pull --stems "$STEM"` |
| Find workflows missing locally | `python3 scripts/ccc/ccc_sync.py pull --missing` |
| Create a new CCC draft for an unmapped local template | `python3 scripts/ccc/ccc_sync.py create --stems "$STEM"` |
| Update an existing CCC draft | `python3 scripts/ccc/ccc_sync.py push --stems "$STEM"` |

Use the template filename without `.json` for `STEM`. Verify identity before creating
a draft. A missing mapping may mean the page already exists under another name.
Plain `pull` refreshes metadata only. Check for local edits to `records.json` first.

For a changed **existing** workflow, go to [conflict review](#handle-conflicts-and-partial-saves).
Use the import path only for a verified missing workflow.

## Import a missing workflow

1. Review candidates from `pull --missing`. Compare the UID, title, graph and local
   filenames for duplicates. Report `review alias` messages separately. A legacy
   Hub path can refer to an existing file via `compatibility.website.workflow.template.id`.
   Compare both UIDs and graphs with the owner before changing a mapping.
   Keep one writable UID per stem and one stem per UID. Leave ambiguous names
   unmapped until the owner confirms the target. Never copy hashes between UIDs. Set `UID_TO_IMPORT` to the selected catalog UID.
2. Preview with `python3 scripts/ccc/ccc_sync.py pull --uid "$UID_TO_IMPORT"`.
   Published content is the default. For an explicit draft request, add
   `--include-drafts` to discovery, preview and import. Keep unpublished material
   private unless cleared for sharing.
3. Check loader inputs against actual attachments. For a verified rename, repeat
   `--bind-input NODE_ID ASSET` per loader. Resolve missing inputs, sample outputs
   reused as inputs and model metadata warnings before submission.
4. On an import branch, repeat the selected preview with the same options and
   `--write`. Inspect the UI graph, WebP covers, `input/`, `output/`, English index,
   bundle, mappings, copy and hashes. The importer does not execute the graph.
5. Run the following checks and inspect the diff including untracked assets.
   Keep unrelated generated changes out of the submission. Leave the outbound
   `sync-to-ccc` label off the import PR.

```bash
python3 scripts/sync/sync_data.py --templates-dir templates --index-only
python3 scripts/sync/sync_bundles.py --check-only
python3 scripts/validate/validate_templates.py
python3 scripts/validate/validate_thumbnails.py
git status --short
```

## Update drafts manually

For a workflow edit, preview with
`python3 scripts/ccc/ccc_sync.py push --changed-files "templates/$STEM.json" --report .ccc-work/push.json`.
Using `--stems` alone selects a record without requesting graph replacement.
For a batch, preview
`python3 scripts/ccc/ccc_sync.py push --since last --report .ccc-work/push.json` and check the selected files.
This includes working-tree edits since the saved commit. Use `--no-graph --no-media`
for metadata only or `--refresh-covers` to replace existing covers.

Repeat the scoped command with `--write` when authorized. Verify the first saved
draft before expanding a batch. Check the UID, graph pair, cover and intended fields.
Keep reports local. Advance the manual watermark only after reconciling the full batch.

## Diagnose a PR sync

- `sync-to-ccc.yml` runs offline checks. `ccc-review.yml` signals review activity.
  `ccc-drafts.yml` uses the **base branch** tools to write drafts before merge.
  A release label or Git tag does not request a sync.
- Check for a same-repository, non-draft PR targeting `main` with `sync-to-ccc`.
  Both author and latest labeler must each be a repository admin or public
  Comfy-Org member. Normally GitHub must report `APPROVED` and a human reviewer
  other than the author with push access must approve the current head SHA.
  Recheck approval after each push.
  See [PR eligibility](../../../scripts/ccc/README.md#sync-a-pull-request) for
  public membership, reviewer requirements and the narrow self-sync exception.
- Inspect the run and the bot commit on the PR branch for mappings and
  per-template results in `template-map.json`. A failed run
  can still have saved drafts. Avoid a manual push to bypass an eligibility failure.

## Multiple records with the same name

Use only the top-level `uid`. Keep `same_name_records` read-only and out of
imports. For newly discovered duplicates, compare `first_published_at` and
prefer the earlier publication. Keep the existing primary on ties. Review
both graphs and the UID-specific baseline before changing the map. Never
delete a record based on a name or `graph_match_at_review`.

## Handle conflicts and partial saves

**Sync skips conflicts by default. Report the skip first.** Show the stem, UID,
reason and both SHA-256 pairs. Read `scripts/ccc/template-map.json` by stem.
Verify the UID and compare `synced` to `conflict` for `download_sha` and `api_sha`.
A missing baseline or UID mismatch is an identity check, not evidence of edits.
Local `push --write` updates this same file. For a preview, check `before`, `observed` and `view` in the run report. Flag missing
hashes. Do not treat the local working copy as the previous CCC baseline.

Ask a human to download the affected version for review. Wait for their request
before fetching review files on their behalf. Leave the UID skipped. Preserve the working tree, including uncommitted
edits, the remote draft and all hash baselines. Never download a conflicting graph
into the current checkout, including ignored directories. Do not use `pull --write`,
`hashes --write` or an override to inspect or clear a conflict.

1. Confirm the stem, UID and which version changed. Follow [external comparison](../../../scripts/ccc/README.md#review-a-graph-conflict)
   to save the remote UI and API JSON in a new private directory outside the repo.
   Use the editable revision for draft conflicts. A live download can miss those edits.
2. Compare like with like. Show the human reviewer both paths, UID, revision or
   file versions, and node-level changes to connections, widgets, models, inputs
   and outputs. Distinguish layout changes from execution changes. Have the reviewer
   inspect both UI graphs in separate tabs. Flag missing or invalid JSON.
3. **Wait for a human decision** to keep local edits, accept specific CCC edits
   or merge both. If unclear, leave the item skipped. A skipped hash is only an
   observation. Never promote it to a confirmed baseline.
4. Recheck both snapshots before applying the decision. If either side changed,
   restart review. Apply only agreed edits, validate and preview the scoped sync.
   Have the reviewer verify the final JSON and explicitly confirm the overwrite
   target, even if someone manually replaced the file.
   Permission to edit locally does not authorize overwriting another editor's draft.

If a save, preview or Git writeback fails, inspect the remote draft and PR head
before retrying. Recover an existing draft by its UID instead of creating a duplicate.
Report saved, skipped, conflicting and failed items separately, with affected UIDs
and any outstanding local or PR changes.
