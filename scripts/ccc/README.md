# CCC draft sync

Uploads template metadata + graphs to the Comfy Content Catalog (CCC) as **drafts**, from
`templates/index.json` + `templates/<stem>.json`.

## Manual commands

Everyday work is three explicit commands via `ccc_sync.py` (dry-run unless `--write`; never
publishes, stages, or deletes). They own two committed files: `scripts/ccc/template-map.json`
(stem → `{uid, slug, …}` ledger) and `scripts/ccc/records.json` (catalog long-form copy).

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
state is only a few JSON files: `template-map.json` (identity ledger), `records.json`
(long-form copy), `last-sync.json` (watermark), `workflow-hashes.json` (remote graph SHA-256
baseline), and `catalog-fields.json` (field snapshot).

| command | touches |
|---|---|
| `status` | reads index, ledger, live catalog, `records.json`; writes nothing |
| `create` | drafts new CCC records; with `--write` also appends uids to `template-map.json` |
| `pull` | with `--write`: appends exact `template_name` mappings to the ledger, rewrites `records.json` |
| `push` | updates existing draft records from the repo; does not edit the ledger |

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

**Remote workflow-JSON hash guard (`scripts/ccc/workflow-hashes.json`).** Before a graph push,
`sync_to_ccc.py` hashes the live remote UI (`download`) and API graphs and compares them with the
committed baseline:

```bash
python3 scripts/ccc/ccc_sync.py hashes --write   # refresh baseline from live (admin/API key)
python3 scripts/ccc/ccc_sync.py hashes           # check for drift; exit 1 when changed
python3 scripts/ccc/ccc_sync.py push --stems …   # skips any drifted/missing-baseline stem
```

A stem is skipped with `remote workflow JSON changed since baseline …` (or `no workflow-hash
baseline …`) and **no PUT is issued**; the report lists it under skipped. Pull/compare the live
graph before overwriting, then rerun with `--accept-remote-graph-change` only after that decision.
Cloud media records carry `content_hash`/`byte_size`/`file_version_uid`; the baseline file is the
piece committed in the PR. A batch summary with skipped drift rows is an operator hand-off: decide
per stem whether to pull the remote change into the repo, or explicitly overwrite it, then refresh
`workflow-hashes.json`.

Lower-level tools (`sync_to_ccc.py`, `pull_records.py`, `audit_map.py`) remain available; CI
and one-off audits still call them directly.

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

## Where the key comes from, and what CI does

The sync runs **from a person's machine**, with the catalog key in the environment
(`CCC_API_KEY`, the `comfyui-…` key; also passed to `comfy` as `COMFY_CLOUD_API_KEY` for the
UI→API conversion). It is never a GitHub repository secret and nothing syncs automatically: an
earlier shape ran the sync on push to main behind `CCC_SYNC_ENABLED` + `secrets.CCC_API_KEY`,
which was never set, so every run only printed "CCC_API_KEY is not set — the sync was skipped".

`.github/workflows/sync-to-ccc.yml` is therefore an offline check on pull requests: the scripts
must compile, `pytest tests/ccc` (covering surface reconciliation and `taxonomy.toml`) must pass,
the ledger must load, every ledger stem must still exist in `templates/index.json`, and every
entry must carry a uid. It never talks to the catalog.

## Repository configuration

Nothing is required in GitHub: no secret, no variable. The key lives in the environment of the
machine that runs the sync. Optional overrides, set in that environment only:

| name | value |
|---|---|
| `CCC_API_KEY` | the catalog key (`comfyui-…`); required for any read of the draft or any write |
| `COMFY_CLOUD_API_KEY` | same key, used by `comfy` for the UI→API conversion |
| `CCC_API_BASE_URL` | default `https://cloud.comfy.org` |
| `CCC_PUBLIC_ORIGIN` | default `https://comfy.org` (only used for human-readable output) |

## What it does per template

1. Converts `templates/<stem>.json` to an API graph with `comfy --json run --print-prompt`
   (prints only — no job, no credits). An empty/failed conversion ships `api: null` and is
   reported, never faked.
2. Finds the record that owns this template (see *Identity* below), creating a draft if there is
   none: `schema_version 2`, `visibility: public`, `enabled`, `source_locale: en`,
   `available_surfaces: ["hub"]`, `template_name = <stem>`. New slugs are derived from the
   template **title** (`ideogram-4-5-text-to-image`), matching how the existing public URLs are
   built; existing records keep whatever slug they have.
3. Uploads the graph pair as `src: r2` (`<slug>/workflow-ui-v1.json`, `<slug>/workflow-api-v1.json`).
   Three WebP covers from `templates/<stem>-1.webp` (downscaled to ≤960 px and ≤160 KiB, the
   ceilings the publication rules enforce) are written **only when the record has none**, or with
   `--refresh-covers`. A cover is content a person can replace in the admin, so a graph change
   never costs the published hero/thumbnail.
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
  "utility_topaz_illustration_upscale": "08b94833-…",
  "audio_license_restricted": {
    "uid": "…", "slug": "…", "works_on_cloud": false
  }
}
```

Optional per-entry keys beyond `uid`/`slug`: `catalog_owned` (fields the sync must not write)
and `works_on_cloud` (bool override of the 2026-12-03 platform derivation).

Lookup is deterministic, in this order:

1. **map entry** for the stem → write to that record, whatever its slug or title is;
2. **`template_name == stem`** — records this tool already wrote are found by exact field match,
   through the catalog's search filters (`search` on staging, `q` on items; a full live sweep
   only on bulk runs);
3. **create** a new draft, with `template_name` stamped on it, and print the new entry for the
   ledger (`new-mappings.json`, also in the job summary). No human gate: a stem the ledger does
   not name is a template the catalog does not have.

The sync itself adopts nothing by similarity — that heuristic can silently pair the wrong
record, which is how duplicates got created before. `audit_map.py` is the one place where
evidence (including exact titles) is allowed to pick a record, and it writes the answer into the
ledger; `--adopt-unmapped` remains for a one-time bootstrap only.

Why a ledger and not a heuristic: of 775 template files and 704 live records, **4** records carry
`template_name`, and most public slugs still end in a legacy 12-hex share id that the repo does
not store anywhere. The slugs are the public URLs (`/hub/workflows/<slug>`), so this file is
also what a future migration must consume to keep those URLs alive — preserve the slug, or emit
a redirect from it.

### Current ledger state

`scripts/ccc/template-map.json` holds **494 entries** (494 distinct records) against 775 template
files and 704 live records:

| evidence | entries |
|---|---|
| `template_name` — the record was written for this stem | 2 |
| carried over from the committed ledger (record still live) | 461 |
| exact slug after stripping the legacy 12-hex share id | 17 |
| exact normalized title, unique across the live set | 11 |
| graph fingerprint only (slug renamed, graph identical) | 1 |
| version successor (`"version_successor": true`) | 2 |

The two version successors are `api_ideogram_v4_5_t2i` and
`api_google_gemini_omni_flash_1_2_t2v`: the catalog's newest record of their title family is an
older version, so the sync updates that record instead of creating a duplicate. A successor only
fires when that older record is not already owned by another template file — when both versions
exist in the repo, the older one keeps its record and the newer one becomes a new record.

Left for a human in `.ccc-work/pending.json` (gitignored, gates nothing — an unmapped stem is
created as a new record): 95 `ambiguous` (best candidate not clearly ahead of the runner-up, or
the graph disagrees) and 186 `none` (no live record matched: new models, or records with no API
graph).

`audit_map.py` rebuilds the ledger in place:

```bash
python3 scripts/ccc/audit_map.py --all --jobs 8   # 775 conversions + 704 record graphs, read-only
```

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

- `expected_draft_rev` is one global CAS token for the whole draft, so the workflow uses a single
  concurrency group (`ccc-catalog-draft`, `cancel-in-progress: false`) and the tool retries
  409/503 with backoff. Two syncs running at once would 409 each other; do not remove the group.
- Media: one uid and one `name` per field (`thumbnail` and `hero` cannot share an upload), ~8 MiB
  per upload, `.svg`/`.wav`/`.flac` are refused by the catalog.
- A batch never aborts on one record: failures are collected and reported, and the summary is
  written to the job's step summary (and a PR comment on dry runs).
- `--jobs N` (default 4) parallelises only the read/convert phase — graph conversion, record
  lookup, document composition. Every catalog write stays in one sequential loop, because
  `expected_draft_rev` is a single token for the whole draft.
- `--shard 2/4` processes a deterministic slice of the sorted stems, so a long run can be split
  across invocations. Shards cannot write at the same time (same CAS token): run one at a time,
  or run them dry and write once.
- An unchanged record costs one `GET` and no write, so re-running `--all` is safe: the second
  run reports `unchanged` for every record the first one wrote. A template edit that only changes
  the graph leaves every field identical, so CI passes `--force-media` for the files a push or PR
  touched; `--all` does not, because re-uploading 775 graph pairs is not something to do by
  accident.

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
