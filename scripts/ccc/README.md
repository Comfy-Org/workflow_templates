# CCC draft sync

Uploads template metadata + graphs to the Comfy Content Catalog (CCC) as **drafts**, from
`templates/index.json` + `templates/<stem>.json`.

**Confidential releases** — When CCC supplies the templates, keep embargoed work
local until release clearance. A draft upload writes to the shared catalog even
when run locally. Do not push, upload drafts or use the PyPI handoff for this path.
See [confidential releases](../../README.md#confidential-releases).

## First local check

Use the [template validation environment](../../README.md#check-your-changes)
at the repository root. With the virtual environment active, install the local
dependencies and check that the CLI loads without contacting CCC.

```bash
python -m pip install requests Pillow jsonschema
python scripts/ccc/ccc_sync.py status --help
```

After [configuring the key](#configuration), run `python scripts/ccc/ccc_sync.py status`
for a read-only comparison. Inspect missing mappings and drift before choosing a
command. If access fails, verify the account's CCC access and the environment
variable in this shell without printing the key. Contact a catalog maintainer
if needed. Graph conversion may also require `comfy` on PATH.

## Sync a pull request

Add `sync-to-ccc` to a same-repository PR targeting `main`. GitHub must report
`APPROVED` for a non-draft PR. At least one human reviewer with push access other than
the author must have approved the exact head commit. New commits require fresh approval
before another sync, even when branch protection retains old approvals.

Labeling and approval work in either order. Reopening, marking ready for review and
pushing also trigger eligibility checks. The review signal workflow runs without secrets.
The writer rechecks current GitHub reviews and both identities before accessing CCC.
Removing the label prevents future runs. The PyPI `release` label and Git tags have no
effect on CCC. Review and publish the shared draft separately in the catalog admin.

**Personal exception for `comfyui-wiki` (GitHub ID `192523189`).** This account may sync
its own non-draft PR without an approval when it also applied the current label and
triggered the run. Pushes and re-runs by others require normal approval. An active
`CHANGES_REQUESTED` decision still blocks synchronization. The exception leaves membership
checks, graph protection, merge requirements and catalog publication unchanged.

Both the PR author and the person who last applied `sync-to-ccc` must independently be
repository admins or public Comfy-Org members. This is checked again on each run using the
PR timeline. Removing and re-adding the label replaces the previous authorization. A write,
maintain or triage role alone does not qualify. Bots, forks and unverified users are denied.
The workflow gates synchronization. GitHub still controls who can attach labels.

GitHub's built-in workflow token checks repository permissions, public organization
membership and reviews. A private membership alone cannot be verified. If either
person is ineligible, ask a maintainer to review the changes and sync manually.

The workflow runs the base branch version of the sync tools. It reads only data blobs
from the PR. The change set includes new templates, workflow JSON edits, cover replacements
and changes to the English index. Position, usage and search rank alone do not trigger writes.
Existing templates without a mapping need manual reconciliation. CI leaves catalog long-form
copy, translations, archives and the local `last-sync.json` watermark alone.

The bot commits one file, `template-map.json`, on the PR branch. Local pushes
use the same entries. Look up the stem and verify the UID before comparing hashes.

| Graph | Confirmed CCC version | Observed CCC draft on a skip |
| --- | --- | --- |
| UI workflow | `synced.download_sha` | `conflict.download_sha` |
| API workflow | `synced.api_sha` | `conflict.api_sha` |

Both writers read the editable draft, including unpublished changes. Only CCC
hashes enter this comparison. The local file determines what to upload.
`synced.view` identifies the source of the baseline (`live` or `draft`).
For PRs, the base branch supplies the trusted mapping. A same-PR save can
authorize a follow-up only when the server confirms its change ID, revision,
UID and hashes. A successful graph save advances `synced` after readback.

`conflict.reason` explains a skip. Missing or mismatched baselines need
identity verification. A foreign draft can block a save even with identical
hashes. Never use `conflict` as a baseline. A local `--report` also shows
`before` and `observed` without changing the map during preview.

Review both graphs and the UID before reconciling a mismatch. A partial run fails the check
and checkpoints each verified result. Git accepts the bot commit only while the
branch still points at the approved SHA. A failed verification or rejected push
can leave a saved draft without a receipt on the branch.

**Recover a missing receipt** by checking the run log for the stem, UID and revision.
Compare the current CCC draft against the approved commit in a separate directory.
Verify the change ID, both graphs and the media before updating the baseline. For a
new record, confirm the unique UID and slug before adding the mapping. Follow the
manual hash review below and submit the reconciled map for review. Never replay a
create or approve a new hash solely because a previous run wrote a draft.

`.github/workflows/sync-to-ccc.yml` runs offline tests and validates the ledger.
`.github/workflows/ccc-drafts.yml` is the privileged, label-gated writer.

## Import a workflow from CCC

Run locally with `CCC_API_KEY`, Python, requests, Pillow and jsonschema for validation. These commands issue GETs only.
Use an import branch and review the resulting template before merging. Leave the outbound
`sync-to-ccc` label off an import PR.

```bash
python3 scripts/ccc/ccc_sync.py pull --missing
python3 scripts/ccc/ccc_sync.py pull --uid "$UID_TO_IMPORT"
python3 scripts/ccc/ccc_sync.py pull --uid "$UID_TO_IMPORT" --write
python3 scripts/sync/sync_data.py --templates-dir templates --index-only
python3 scripts/sync/sync_bundles.py --check-only
python3 scripts/validate/validate_templates.py
python3 scripts/validate/validate_thumbnails.py
```

- The list shows candidate UIDs, proposed file names and titles. The selected import also
  checks graph hashes, existing files and the identity ledger. A renamed workflow with
  modified content may still need human deduplication.
- Check `review alias` messages on stderr. A legacy Hub route such as
  `/hub/workflows/change-material/` can reference `image_qwen_image_edit_2511`
  through `compatibility.website.workflow.template.id`. When the ID already
  exists locally, discovery excludes the candidate and direct import stops
  before downloading. Verify both UIDs and compare the graphs manually.
  A reference alone cannot authorize remapping or transferring hashes.
- Published data is the default. Add `--include-drafts` to discovery and again to the selected
  import to use the editable catalog view. Review unpublished content before sharing.
- Use `--name` for an unnamed legacy workflow, `--section "Image Tools"` to choose the index
  section, and `--min-version` when CCC lacks a minimum supported ComfyUI version.
- The importer writes the UI JSON, WebP covers, attachments and example references in
  `input/`, sample outputs in `output/`, and updates the English index, active bundle,
  ledger, copy and graph hashes. The API graph is hashed for drift detection. No workflow
  is executed. Sample-only examples, inputs identical to example outputs and stale model
  metadata are flagged for review. The original graph is preserved.
- Only pinned CCC assets and existing local inputs are used. Arbitrary external URLs in
  example values are ignored. If a loader filename differs from its CCC attachment, verify
  the content and use `--bind-input 77 input_image.png` to bind it explicitly. Repeat for
  additional loaders. Missing loader inputs, unreadable media, name collisions or
  a missing UI graph stop the import. No files are written during preview.
- Check custom nodes, input bindings, metadata, translations and example quality before
  submitting. The importer does not create a Git commit or a pull request.

Plain `pull` keeps its existing metadata-only behavior.

## Review a graph conflict

Start with the skip record. Ask a human to download and compare the affected
version. Keep it skipped until the reviewer verifies the final JSON and confirms
which copy may be replaced. Preserve the local branch and the remote record. Use a
trusted checkout and the [local environment](#first-local-check). The example
below reads one UID with the existing GET-only client. It writes only to a new
private temporary directory outside the repository. Change `STEM` and choose
`draft` for an editable conflict or `live` for a published hash mismatch.
The bulk `graphs.py` command reads published records only.

```bash
STEM=image_z_image_turbo VIEW=draft python3 -B - <<'PY'
import json, os, sys, tempfile
from pathlib import Path

sys.path.insert(0, "scripts/ccc")
from import_workflow import Media, common, document

root = Path.cwd().resolve()
stem, view = os.environ["STEM"], os.environ["VIEW"]
if view not in ("live", "draft") or not stem or Path(stem).name != stem:
    raise SystemExit("Check STEM and VIEW")
uid = json.loads(Path("scripts/ccc/template-map.json").read_text())[stem]["uid"]
local = root / "templates" / (stem + ".json")
tmp = Path(tempfile.gettempdir()).resolve()
if tmp == root or root in tmp.parents:
    raise SystemExit("Set TMPDIR outside the worktree")
client = common.Client()
doc, rev = document(client, uid, view == "draft")
if doc.get("template_name") != stem:
    raise SystemExit("Check the UID mapping with the editor")
media = Media(client, doc, rev)
version = doc["workflow_versions"][0]
out = Path(tempfile.mkdtemp(prefix="ccc-review-", dir=tmp))
print("Review folder", out, "UID", uid, "view", view, "revision", rev)
print("Local UI", local)
for key, suffix in (("download", "ui"), ("api", "api")):
    ref = version.get(key)
    if not ref:
        print("Missing graph, review incomplete", key)
        continue
    graph = media.graph("$.workflow_versions[0]." + key, ref)
    path = out / (view + "." + suffix + ".json")
    path.write_text(json.dumps(graph, ensure_ascii=False, indent=2) + "\n")
    print(path, ref.get("file_version_uid"))
PY
```

- Compare the current local UI JSON with the printed `draft.ui.json` or
  `live.ui.json` path using `git diff --no-index -- "$LOCAL_UI" "$REMOTE_UI"`
  after setting those variables. Exit code 1 means the files differ. Compare API
  JSON against the corresponding API graph, never against the UI format.
- Open both UI graphs in separate tabs without saving over the original. Verify
  node types, links, widget values, models, inputs and outputs. If a graph is
  missing, invalid or unreadable, stop and verify the record with its editor.
- Keep the review folder private. Give the reviewer the paths and differences.
  Wait for a decision before applying edits. Recheck the local file and the remote
  revision or file versions first. If they moved, review again. Do not commit the
  comparison files. Validate the agreed changes and preview before any write.

## Manual commands

Use `ccc_sync.py` from the repository root. It previews changes by default and writes drafts
only with `--write`. It never stages, publishes or deletes records. Unlabeled PRs run offline checks only.

```bash
# Compare tracked files with the last confirmed sync, including index-only edits
python3 scripts/ccc/ccc_sync.py push --since last
# Review the scope before writing. Use a specific Git commit in place of last if needed.
python3 scripts/ccc/ccc_sync.py push --since last --write --report .ccc-work/push.json
```

`--since last` reads `last_synced_commit` from `last-sync.json`. It compares that commit with
the working tree, so check for unrelated local edits first. Changed workflow JSON files
request graph replacement. Changes to `templates/index.json` select individual templates,
ignoring changes limited to position, usage or search rank. Use `--no-graph` to preserve both graphs and `--no-media`
to skip covers and attachments. Refresh existing covers separately with `--refresh-covers`.
Translations use the separate `translations` command.

Run `create` for new templates and `pull` for existing records missing from the ledger.
A nonzero exit indicates incomplete work, including conflicts, skipped pushes and failed
preview checks. A failed preview can follow a successful draft save. Inspect the reported
UID before retrying. Update the watermark manually only after reconciling the full batch.

```bash
python3 scripts/ccc/ccc_sync.py status
# create drafts for repo templates with no CCC record (narrow with --stems)
python3 scripts/ccc/ccc_sync.py create --stems api_foo_bar
python3 scripts/ccc/ccc_sync.py create --stems api_foo_bar --write
# ledger top-up from exact template_name, then refresh records.json
python3 scripts/ccc/ccc_sync.py pull
python3 scripts/ccc/ccc_sync.py pull --write
# push local index + records.json onto existing draft records
python3 scripts/ccc/ccc_sync.py push --stems image_foo_bar
python3 scripts/ccc/ccc_sync.py push --stems image_foo_bar --write
# label a correction of existing catalog data (see "Change ids")
python3 scripts/ccc/ccc_sync.py push --kind fix --write
```

**Change ids.** A save shows up in comfy.org/admin → Changes under its `change_id`, so the id
has to say what the save is. `--kind` prefixes the generated id: `fix` (correcting existing
catalog data — wrong record mapped, stale title, field left empty), `sync` (routine), `feat`
(a new page). Without `--kind` the id stays `ccc-<verb>-YYYYMMDD`; `--change-id` still overrides
both. `sort_order` comes from the template's position inside its category in
`templates/index.json`, and is fill-only: a position a curator set by hand stays.

**Pages we do not own.** Every record carries the `change_id` of the save that last touched it,
so a page whose draft says `maanil-...` holds an unpublished edit a push would silently absorb.
`push` skips those and names the holder (`draft holds <id>`); `--allow-foreign` writes anyway.
Ids this tool wrote (`ccc-`, `ci-ccc-`, `fix-ccc-`, `sync-ccc-`, `feat-ccc-`) are fair game.

**Traces.** `--report <path>` writes what a run decided, per record: status, fields it changed,
fields the catalog owns, and why a record was skipped or failed. Keep run reports **local**
(e.g. `~/.hermes/cache/scratch/`); they are logs, not state, and should not be committed. Durable
state lives in `template-map.json` (identity, confirmed hashes and conflicts),
`records.json` (long-form copy) and `last-sync.json` (Git watermark).
The optional `catalog-fields.json` audit snapshot stays local.

| command | touches |
|---|---|
| `status` | reads index, ledger, live catalog, `records.json`; writes nothing |
| `create` | drafts new CCC records; with `--write` also appends uids to `template-map.json` |
| `pull` | with `--write`: appends exact `template_name` mappings to the ledger, rewrites `records.json` |
| `push` | with `--write`, saves drafts and records verified graph saves or skips in the map |

**The loop:** `pull` (refresh ledger + long copy from the catalog) → edit the repo copy
(`templates/index.json` and/or `records.json`) → `push` (write those edits back as drafts).
For brand-new templates, `status` lists create candidates, then `create --write` opens the
draft and records the uid in the ledger.

**Last-sync watermark.** `scripts/ccc/last-sync.json` records `last_synced_commit`: the commit
whose `templates/` tree was last mirrored to CCC. To see the pending delta before a sync:

```bash
git diff --name-status \
  "$(python3 -c 'import json;print(json.load(open("scripts/ccc/last-sync.json"))["last_synced_commit"])')"..HEAD \
  -- templates/
```

After syncing, update `last_synced_commit` to the template-tree commit you actually synced
(not a CCC-only bookkeeping commit) and add the `change_ids` used.

**Translations (`scripts/ccc/sync_translations.py`).** Sync localized `title` / `description` from
`templates/index.<locale>.json` into the 10 served CCC locales (`zh -> zh-CN`, `zh-TW`, `ja`, `ko`,
`fr`, `es`, `pt-BR`, `ru`, `ar`, `tr`); `it` / `he` / `fa` / `de` are skipped because the Hub has no
route for them. Existing long fields are preserved; `review_state` is set to `reviewed`; a description
byte-identical to the English source is omitted rather than stored as a translation. Dry-run unless
`--write`; foreign drafts / `saved_by_uid` are skipped.

```bash
python3 scripts/ccc/ccc_sync.py translations
python3 scripts/ccc/ccc_sync.py translations --write --change-id fix-ccc-translations-YYYYMMDD
```

**Remote workflow hashes in `template-map.json`.** Both push paths compare
the editable UI and API graphs against `synced` for the same UID.

```bash
python3 scripts/ccc/ccc_sync.py hashes           # check for drift; exit 1 when changed
python3 scripts/ccc/ccc_sync.py push --stems …   # skips any drifted/missing-baseline stem
```

A drifted or missing baseline skips the workflow without issuing a PUT.
[Compare outside the worktree](#review-a-graph-conflict) before deciding what
to keep. Never refresh hashes just to clear a conflict. An intentional remote
replacement requires explicit approval for that UID and version. Only after
reconciliation and verification should the confirmed baseline be updated.
To accept a reviewed CCC version, run
`python3 scripts/ccc/ccc_sync.py hashes --stems "$STEM" --write` and review
the map diff. This updates the local map only. If CCC changed since the
recorded comparison, repeat the review. Commit the reviewed mapping before
using it as the base for automatic sync.

Prefer the wrapper. The lower-level `sync_to_ccc.py` can create and update in one run and
writes by default unless given `--dry-run`.

### Page-layer backfill (Run form + sample outputs)

`scripts/ccc/backfill_page_layer.py` audits and fills the two layers a workflow page needs to be
usable on comfy.org:

```bash
python3 scripts/ccc/backfill_page_layer.py audit --json /tmp/catalog-audit.json
python3 scripts/ccc/backfill_page_layer.py forms   --uids-file /tmp/uids.json --change-id fix-ccc-page-layer-YYYYMMDD [--write]
python3 scripts/ccc/backfill_page_layer.py examples --uids-file /tmp/uids.json --change-id fix-ccc-page-layer-YYYYMMDD [--write]
```

- `forms` converts the repo template UI to API (`ccc_common.ui_to_api` + `.ccc-work/object_info.json`),
  using a legacy record's stored `workflow_versions[].api` when there is no repo template. It preserves
  existing form parts, adds `inputs` / `inputSchema` / `inputBindings` (media from LoadImage/LoadVideo/LoadAudio,
  prompt from prompt-like literals, including `PrimitiveStringMultiline.value`), `outputs` from Save*
  nodes (fallback repo `io`), sets `runnable` + matching `output_type`/`generation_type`, and uploads a
  missing `workflow-api-0` graph. Records already complete except `runnable` get the flag flip.
- `examples` uploads the repo's existing output as `example-0-media` plus a compliant WebP still, fills
  required `values` from repo input URLs/defaults, and writes a factual `Output:` / `Input:` / `Prompt:`
  description. Outputs are resolved by basename under `output/` (index `io` may carry a virtual `3d/`
  prefix); videos/audio/images above the ~8 MiB upload ceiling are re-encoded/resized, while missing
  outputs, oversized GLBs and SVG/text outputs are reported skips rather than substituted.
- Both append per-uid JSONL reports in `$HERMES_SCRATCH` and are dry-run unless `--write` is given;
  drafts carry the supplied `--change-id`. Verify with the draft-vs-live read or publish probe, then
  refresh `records.json` / `catalog-fields.json` after publishing.

### Field snapshot (`catalog-fields.json`)

`records.json` only holds the long-form copy, so the rest of a record (taxonomy, `io`, model
labels, surfaces, `size`, `usage`, publication metadata) is invisible between a push and the
next live read. `snapshot_fields.py` mirrors every authored and metadata field of every mapped
record into `scripts/ccc/catalog-fields.json` — 38 fields per stem, with the volatile state
(`revision_uid`, `digest`, `change_id`, timestamps, media references) left out so the file only
moves when content moves.

```bash
python3 scripts/ccc/snapshot_fields.py --dry-run          # report drift, write nothing
python3 scripts/ccc/snapshot_fields.py                    # refresh (~2.6 MB, 830 GETs)
python3 scripts/ccc/snapshot_fields.py --draft            # pending draft copy instead of live
python3 scripts/ccc/snapshot_fields.py --stems api_foo    # one record
```

The snapshot is read-only: nothing in it is pushed back, so it can be refreshed in any order
relative to a sync. A ledger uid the catalog no longer serves (404) keeps its previous entry and
is listed under `_source.missing`.

```bash
# refresh the committed snapshot of the catalog's long-form copy (GETs only)
python scripts/ccc/pull_records.py --dry-run      # report what moved
python scripts/ccc/pull_records.py                # write scripts/ccc/records.json

# one template, no writes
python scripts/ccc/sync_to_ccc.py --stems api_foo_bar --dry-run

# every template in the index (~830 stems, a few minutes at 8 workers)
python scripts/ccc/sync_to_ccc.py --all --jobs 8 --change-id full-sync

# split a long run across several invocations (writes still need one job at a time)
python scripts/ccc/sync_to_ccc.py --all --shard 1/4 --jobs 8
```

## Configuration

Sign in with a **Comfy Account that has CCC access** and create a key on the
[Comfy API Keys page](https://platform.comfy.org/profile/api-keys). Creating a key
does not grant the account access to CCC.

For labeled PRs, configure one [repository Actions secret](https://github.com/Comfy-Org/workflow_templates/settings/secrets/actions)
named `LIN_COMFY_API_KEY`. Lin (`comfyui-wiki`) owns this key. CCC attributes every
automated draft save to Lin, regardless of who authored, labeled or approved the PR.
GitHub Actions commits the mapping changes to the PR as `github-actions[bot]`.

Only the authorized sync step receives the key. It passes the same value as
`CCC_API_KEY` and `COMFY_CLOUD_API_KEY` for the sync script and converter.
For local commands, set `CCC_API_KEY` to your own authorized Comfy account key.
Keep the key out of commits, logs and PR descriptions.

| name | value |
|---|---|
| `CCC_API_KEY` | the catalog key (`comfyui-…`); required for any read of the draft or any write |
| `COMFY_CLOUD_API_KEY` | same key, used by `comfy` for the UI→API conversion |
| `CCC_API_BASE_URL` | default `https://cloud.comfy.org` |
| `CCC_PUBLIC_ORIGIN` | default `https://comfy.org` (only used for human-readable output) |

## What it does per template

1. Resolve the exact UID and check the draft owner and remote graph baseline.
2. Convert the UI graph in process or with `comfy --json run --print-prompt`. A failed
   conversion blocks replacement when it would leave a stale API graph paired with new UI.
3. Validate covers before creating a draft. Hero and thumbnail use the original WebP.
   Animated covers also get a static frame. Existing covers require `--refresh-covers`.
4. Writes one full document from `templates/index.json`: `title`, `description` (≤160 chars),
   `tags`, `model_labels` (from `models`), `template_category` (the index section), `io`, and
   `output_type`/`generation_type` when the `io.outputs` media type makes them unambiguous;
   plus index metadata under two write policies. **Fill-only** (`date`, `size`, `open_source`,
   `requires_custom_nodes` when non-empty, `search_rank`, `usage`, `is_app`, `media_subtype`,
   `thumbnail_variant`, `logos`, `meta_description`, `how_to_use`, `suggested_use_cases`): the
   catalog also maintains `usage`/`search_rank`/`logos` itself, so a sync fills gaps but never
   rewrites an existing value. **Repo-authoritative** (`min_comfyui_version`,
   `include_on_distributions`, and derived `works_on_cloud`): the repo's to state, written
   unconditionally when present (see *Platform* below). Each field is still omitted when the
   index entry lacks the source key. `long_description`, `faq`, `use_cases`, `runnable` and
   `compatibility` come **only** from `scripts/ccc/records.json`; when the snapshot has no
   value the field is omitted.
5. Leaves a record alone when the composed document already equals the stored one: no media
   upload, no `PUT`, status `unchanged`. `--force-media` re-uploads the graph pair when only the
   template file changed.
6. Verifies every pinned media reference serves bytes at
   `/preview-media/<draft_rev>/<id>/<file_version_uid>` and fails the run otherwise.

## Copy: two authoring surfaces, one direction each

| what | authored where | written by |
|---|---|---|
| `title`, `description`, `tags`, `model_labels` | `templates/index.json` (the site renders it) | `sync_to_ccc.py` |
| `date`, `size`, `open_source`, `requires_custom_nodes`, `search_rank`, `usage`, `is_app`, `media_subtype`, `thumbnail_variant`, `logos`, `meta_description`, `how_to_use`, `suggested_use_cases` | `templates/index.json` (fill-only: never overwrite catalog) | `sync_to_ccc.py` |
| `min_comfyui_version`, `include_on_distributions` | `templates/index.json` (repo-authoritative) | `sync_to_ccc.py` |
| `works_on_cloud` | derived from `includeOnDistributions` (or ledger override); repo-authoritative | `sync_to_ccc.py` |
| `long_description`, `faq`, `use_cases`, `runnable`, `compatibility` | the catalog, snapshotted into `scripts/ccc/records.json` | `pull_records.py` → `sync_to_ccc.py` |
| `template_category`, `io`, `output_type`, `generation_type` | derived from the index, never replaced by an empty value | `sync_to_ccc.py` |

### Platform: `works_on_cloud` (policy 2026-12-03)

The library and the catalog spell "can this run on Comfy Cloud" differently: `index.json` uses
`includeOnDistributions: ["local"] | ["cloud"]` (mostly absent), the catalog record uses
`works_on_cloud` (boolean). Agreed policy:

- `works_on_cloud = false` when the entry's `includeOnDistributions` is exactly `["local"]`;
- `works_on_cloud = true` for every other template the sync writes (absent flag, `["cloud"]`, or
  a mixed list containing `"cloud"`).

A ledger entry may override that per stem when a person decides a specific template should not
advertise Cloud support. The override is the escape hatch, not the rule: the **only** automatic
signal is `includeOnDistributions: ["local"]`. A template that is absent from the Cloud template
library is *not* evidence — several templates ship in the repo and stay out of that library (an
API/partner template with its own licence terms, for instance) while still running on Cloud.

```json
"audio_yue2_text2music": {
  "uid": "…",
  "slug": "…",
  "works_on_cloud": false
}
```

When `works_on_cloud` is present on the map entry it wins over the derivation. The same helper
(`ccc_common.works_on_cloud_for`) drives both the sync write and `mirror.py`'s `platform.agree`
verdict.

### Template surfaces and `sort_order` (policy 2026-12-09)

`available_surfaces` carries five values; two of them are the **template lists**: `cloud_templates`
(the Templates dialog in Comfy Cloud) and `local_templates` (the Templates window in Local ComfyUI
and Desktop). The website maps them in `catalog-surfaces.ts` (`templateListIds`), and the endpoint
that serves them is `GET /api/v1/catalog/templates?surface=…` — it answers
`503 CATALOG_NOT_READY` until at least one published template carries the surface.

`ccc_common.available_surfaces_for` derives them from `includeOnDistributions`, mirroring the
importer (`templates-parity.mjs::onSurface`) and the catalog's `distributionSurface` table, so a
save is never refused with "include_on_distributions keeps this template off <surface>":

| entry | `cloud_templates` | `local_templates` | `desktop_starters` |
|---|---|---|---|
| absent / `null` / `[]` | yes | yes (unless custom nodes) | default on create (unless custom nodes) |
| `["cloud"]` | yes | no | no |
| `["local"]` / `["mac"]` / `["windows"]` / `["desktop"]` | no | yes (unless custom nodes) | default on create (unless custom nodes) |
| needs custom nodes | yes (unless local-only) | **no**, except Desktop-only (`["desktop"]`) templates referencing only pinned `Comfy-Org/desktop-nodes` (currently an empty allowlist stub until pinned) | no |

On update, `ccc_common.reconcile_available_surfaces` reconciles the two derived template surfaces
(`cloud_templates` and `local_templates`) against `available_surfaces_for` and `works_on_cloud`:
it adds missing derived surfaces AND removes a derived template surface when it is disallowed (for
example, removing `cloud_templates` when `works_on_cloud: false` or `includeOnDistributions`
excludes `"cloud"`, or removing `local_templates` when `includeOnDistributions` excludes local
distributions or the template requires custom nodes) so `/draft/publish` never rejects the record.
Non-template surfaces (`hub`, `desktop_starters`, and any other human-curated surface ticked in the
admin) are never removed by an update.

`sort_order` is the template's position inside its category in `templates/index.json` (the Windows
order). It is fill-only: a curator's value stays, a missing one is filled.

The catalog also caps a template's `long_description` at 2000 characters; a longer snapshot value
is skipped with a warning instead of being written (the whole save would be refused).

`records.json` is the reason long copy survives: the sync used to write the 160-character index
blurb into `long_description`, which is lossy for the ~450 mapped records that carry 1 KB+ of
prose, FAQ and use cases. Editing `long_description` in `records.json` and running the sync is
now how that copy changes in the catalog; the pull is idempotent, so a scheduled refresh leaves
the file byte-identical (and `_source.pulled_at` untouched) when nothing moved.

## Ownership: the same ledger decides which fields the repo may write

Identity alone is not enough. `description`, `tags`, `title`, `model_labels` and the workflow pair
also exist on records a person has edited in `comfy.org/admin`, and the repo's text is often the
*older* of the two — it kept `Sbugraph Guide` where the catalog says `Subgraph`, and `Tuotrial`
where the catalog says `Tutorial`. Writing those fields again would undo that work.

A map entry may therefore carry `catalog_owned`, a list of fields this tool must never write:

```json
"image_netayume_lumina_t2i": {
  "uid": "…",
  "slug": "…",
  "catalog_owned": ["description", "tags"]
}
```

- The default is the opposite of "hold": a field not listed is repo-owned and gets written, so
  nothing freezes unless the ledger says so.
- `graph` holds the whole workflow pair (`workflow-ui-v1.json` + `workflow-api-v1.json`), because
  a media file cannot be merged field by field. A held graph is never re-uploaded, whatever
  `--force-media` says.
- `template_name` is identity and cannot be held.
- Each run prints `held <fields>` next to the record it touched; a typo in a field name is
  reported at startup instead of silently holding nothing.

Where the 2026-11-22 seed came from: a read-only drift audit of all 494 mapped records compared
every copy field and every UI-graph string against the repo, then ran `git log -S<literal>` on
each of the 662 deltas to establish which side had moved later. 403 deltas proved the **repo**
was newer (stale catalog → the field stays repo-owned), 12 were pulled back into the repo by
hand, and 126 stems got `catalog_owned` for the fields whose catalog text never appears in the
repo's history (`tags` 99, `description` 25, `model_labels` 6, `title` 3) plus one held graph.
Delete an entry once the two sides are reconciled: the ledger is the record of that decision,
not a permanent veto.

## Identity: the committed ledger decides, the script just writes

`scripts/ccc/template-map.json` is the single source of truth for *which catalog record a
template is*:

```json
{
  "api_ideogram_v4_5_t2i": { "uid": "46a8ce16-…", "slug": "ideogram-4-5-text-to-image" },
  "utility_topaz_illustration_upscale": {"uid": "…"},
  "audio_license_restricted": {
    "uid": "…", "slug": "…", "works_on_cloud": false
  }
}
```

Optional per-entry keys beyond `uid`/`slug`: `catalog_owned` (fields the sync must not write)
and `works_on_cloud` (bool override of the 2026-12-03 platform derivation).

### Multiple CCC records with the same template name

Only the top-level `uid` is writable. For reviewed duplicates, keep the earlier
CCC `first_published_at` record. On an exact tie, keep the existing primary UID.
Store the other UIDs, slugs and publication times in `same_name_records` for
manual review. These UIDs are reserved across the map and excluded from import.
Rebuilding the map preserves the decision. A legacy Hub link alone does not
establish a duplicate.

`graph_match_at_review` compares the two CCC records at review time. Values
are `both`, `ui_only`, `api_only` and `neither`. Before considering deletion,
recheck the current graphs, assets, metadata and inbound links. Matching graph
hashes alone do not authorize deletion.

Each UID can belong to only one stem. Duplicate JSON keys, case variants of the
same stem and repeated UIDs fail validation before sync. When multiple live UIDs
claim an unmapped name, `pull` leaves it unbound for human review.
Push reads the draft by UID and rejects a conflicting
`template_name`, a deleted record or an unavailable record. A slug cannot redirect an update.
An existing mapped draft is excluded from create candidates even before publication.
A remote workflow hash for another UID cannot authorize a graph replacement.

Preview a mapping audit before replacing the ledger.

```bash
python3 scripts/ccc/audit_map.py --all --jobs 8 --out .ccc-work/proposed.json
git diff --no-index scripts/ccc/template-map.json .ccc-work/proposed.json
```

The audit reads the repository map even with `--out`. It keeps unselected rows,
confirmed hashes for unchanged UIDs and reviewed duplicates. Check
`.ccc-work/pending.json` for ambiguous matches and failed conversions. An incomplete
conversion run exits nonzero and leaves the source map unchanged. Without `--out`,
a successful audit updates the local map in place.

It claims records with five rules, strongest first:

1. **`template_name == stem`** — the record was written by this tool for this template;
2. **exact slug** — a live slug minus its trailing `-<12 hex>` share id equals the template
   title's slug (`qwen-image-2-1-image-edit-5fbe136ba6f9` → `image_qwen_image_2_1_image_edit`);
3. **exact title** — normalized titles equal, and only one live record has that title (when the
   catalog holds duplicate titles, the graph fingerprint has to pick one);
4. **graph fingerprint** — node class-type multiset + model weight filenames, for records whose
   slug and title were both renamed;
5. **version successor** — same title family once version tokens are stripped (`1.1` vs `1.2`,
   `2.5` vs `2.6`, `3.5` vs `4`), same output modality, and the family's newest record is older
   than the template.

Claims are resolved globally: one record belongs to one stem, and an entry already committed in
the ledger outranks a fresh heuristic. Anything unresolved lands in `.ccc-work/pending.json`;
`scripts/ccc/template-map.proposed.json` is no longer produced. Conversion happens in-process via
`comfy_cli.workflow_to_api` against one cached `object_info` (1-3 ms per template instead of
2-20 s through the CLI, byte-identical output). That plus `--jobs` is what lets `--all` finish
inside the 60-minute job.

## What it deliberately does not do

- **Publish.** The catalog refuses API keys on `/draft/staging` and `/draft/publish`
  (`403 API keys cannot stage or publish catalog changes`). A human opens
  `https://comfy.org/admin/catalog`, filters by the change ID, then Approve (staging) →
  Final review → Publish. Publish applies the **whole** shared draft, not a selection.
- **Examples.** An honest example is a real output of that graph, i.e. a paid Cloud run. Existing
  `examples` are preserved untouched on update; new examples still need a run.
- **Deletions.** Nothing is discarded or archived here.

## Concurrency and limits

- Run one writer at a time. Media uploads advance the shared draft token. The writer checks
  the individual workflow revision before uploads, before saving and before retrying a save.
  If the workflow changed, review the current draft and re-run the preview.
- Media: one uid and one `name` per field (`thumbnail` and `hero` cannot share an upload), ~8 MiB
  per upload, `.svg`/`.wav`/`.flac` are refused by the catalog.
- Use `--report` to inspect per-record failures after the batch.
- `--jobs N` (default 4) parallelises only the read/convert phase — graph conversion, record
  lookup, document composition. Every catalog write stays in one sequential loop, because
  `expected_draft_rev` is a single token for the whole draft.
- `--shard 2/4` processes a deterministic slice of the sorted stems, so a long run can be split
  across invocations. Shards cannot write at the same time (same CAS token): run one at a time,
  or run them dry and write once.
## Mirroring the catalog and diffing it against the library

`mirror.py` is the read side of the sync: it pulls every live record plus its stored graphs into
`_mirror/`, writes one index file per template, and reports what drifted. It is what you look at
before deciding whether `sync_to_ccc.py` should write anything.

```bash
python scripts/ccc/mirror.py pull --jobs 10      # 951 records, ~25 min, ~215 MB
python scripts/ccc/mirror.py index               # per-template index + map.json
python scripts/ccc/mirror.py diff                # _mirror/diff.json + REPORT.md
python scripts/ccc/mirror.py status              # one line
```

Layout under `_mirror/` (git-ignored — it is a cache, not a deliverable):

| path | what |
|---|---|
| `records/<slug>/document.json` | the catalog record exactly as served |
| `records/<slug>/workflow-ui.json` / `workflow-api.json` | the stored graphs |
| `records/<slug>/meta.json` | per-file sha256 + canonical hash, node types, model files |
| `index/<stem>.json` | repo entry + record fields + both graphs' hashes + `drift` verdict |
| `index/_unmapped/<slug>.json` | records no template claims |
| `map.json` | `stem -> {uid, slug, rule, confidence}` plus `orphans` |
| `diff.json` / `REPORT.md` | machine-readable and human-readable drift |

Platform flags are carried explicitly, because the catalog and the library spell the same idea
differently: the record has `works_on_cloud` (and `available_surfaces`), while `index.json`
entries use `includeOnDistributions: ["cloud"] | ["local"]`. Each index file gets a `platform`
block with both sides, and `diff` reports a `platform` verdict per template. `agree` uses the
same 2026-12-03 derivation the sync writes (`works_on_cloud_for`); `agree: null` only when the
catalog side is still silent.

Two hashes per graph, and the difference matters: `sha256` is the file on disk (moves on any
editor re-save), `canonical` strips key order and whitespace, and `semantic` (`semantic_ui`)
compares node type + widget values + mode while ignoring node ids and canvas positions. That is
why `diff` can separate a re-save (`layout-only`) from a real edit (`graph-differs`).

`graph-differs` is bucketed so it can be triaged instead of eyeballed:

| kind | meaning |
|---|---|
| `widget-values` | same nodes, same models, default values changed |
| `nodes-changed` | a node class exists on one side only |
| `model-weights` | same graph, different checkpoint/LoRA filename |
| `structural` | node multiset shifted (j ≥ 0.6) |
| `representation` | node multiset barely overlaps (j < 0.6) — usually a subgraph-expanded copy, occasionally a wrong mapping; check the pairing before calling it drift |

Mapping rules applied by `index` (strongest first): committed ledger, `template_name`, slug with
the legacy share id stripped, unique normalized title, then graph fingerprint ≥ 0.9.

## Open follow-ups

- Templates whose graph only emits a GLB (3D) have no viewable artefact, so they publish without
  an example.
- `output_type`/`generation_type` are inferred from `io.outputs`; templates without `io` keep
  whatever the record had (or nothing), and can be corrected in the admin.
- Records created by older imports carry `template_name: null` until the first sync adopts them;
  until then a second record for the same workflow can still be created by a different tool.
