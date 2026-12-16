# Validating a workflow against the frontend's zod schema

Use when a graph fails to load, a template loads "wrong" (widgets or links not behaving), or before delivering any
hand-assembled workflow JSON. The frontend does not trust the file: it parses it with a zod schema and any mismatch
silently demotes the graph.

## Where the validation lives

- Schema and validator: `ComfyUI_frontend/packages/graph-model/src/workflowSchema.ts`
  (`zComfyWorkflow` for `version: 0.4`, `zComfyWorkflow1` for `version: 1`, `zLegacyLoadableWorkflow` as the
  degraded fallback).
- `validateComfyWorkflow()` returns the error text `Invalid workflow against zod schema:\n<zod-validation-error>`;
  the `Validation error:` prefix and the `<path>: <issue>; …` list are `zod-validation-error` + zod v4 union wording.
- Template loading (`src/platform/workflow/templates/composables/useTemplateWorkflows.ts`) validates strictly and,
  on failure, falls back to `zLegacyLoadableWorkflow` (id + type per node) while reporting
  `error_validating_workflow_template_schema` as a **warning**. That is exactly the "it loads, but something is
  off" symptom — the graph is not rejected, it is silently degraded.

## The field that actually bites: `slot_index`

```ts
const zSlotIndex = z.union([z.number().int(), z.string().transform((v) => parseInt(v)).refine(...)])
slot_index: zSlotIndex.optional()                    // number | numeric string | absent — NOT null
links: z.array(z.number()).nullable().optional()     // neighbours do accept null
```

**Omit `slot_index`; never write `null`.** A `null` produces one issue per output, in the form
`expected number, received null at "nodes[i].outputs[j].slot_index"` (or `expected string, received null at …`, the
two members of the union), including inside `definitions.subgraphs[k].nodes[…]`.

Do not "fix" this by adding `.nullable()` to the schema — the serialisers never produce `null`, so widening the
schema only hides a generator bug. `slot_index?: SlotIndex` in `interfaces.ts`, and `outputAsSerialisable()` /
`NodeOutputSlot.toJSON()` copy `slot.slot_index`; an `undefined` value is dropped by `JSON.stringify`, giving
**absent**, not `null`.

A file with `"slot_index": null` was written by a hand-rolled generator, and its signature is unmistakable: every
optional slot property is materialised as null (`color_off`, `color_on`, `dir`, `label`, `locked`, `nameLocked`,
`removable`, `pos`, `slot_index`), while a normal app export omits all of them.

**Exception: older builds of `app.graph.serialize()` do write the nulls.** comfyui-frontend 1.59.15 (measured on a
staging backend, plain `loadGraphData` → `graph.serialize()` with no edits) materialises `color_off`, `color_on`,
`dir`, `label`, `locked`, `nameLocked`, `removable`, `shape`, `pos`, `slot_index` as `null` on every input/output,
plus `showAdvanced: null` per node and `floatingLinks`, `definitions`, `extra.reroutes` as `null` at the top level.
So "the serialiser never produces null" is not safe to assume on a browser-authored file: round-trip a pristine
copy (`load → serialize → diff`) before blaming a generator, then strip before shipping — the current schema rejects
`null` for `slot_index` **and** for `floatingLinks` / `definitions` / `extra.reroutes`
(`expected array, received null`), while dropping those keys entirely is accepted everywhere.

Lossless fix — no re-export needed:

```python
SLOT_DROP = {"color_off", "color_on", "dir", "label", "locked", "nameLocked",
             "removable", "shape", "pos", "slot_index"}
for node in nodes + [n for sg in wf.get("definitions", {}).get("subgraphs", []) for n in sg.get("nodes", [])]:
    for out in (node.get("inputs") or []) + (node.get("outputs") or []):
        for k in [k for k in out if k in SLOT_DROP and out[k] is None]:
            del out[k]
    if node.get("showAdvanced") is None:
        node.pop("showAdvanced", None)
for k in ("floatingLinks", "definitions"):     # null, not absent, on some builds
    if wf.get(k, "x") is None:
        del wf[k]
if (wf.get("extra") or {}).get("reroutes", "x") is None:
    wf["extra"].pop("reroutes", None)
```

## The other two required fields: `properties.models[].url` and a GUID `id`

Signature: `Invalid input: expected string, received undefined at "nodes[i].properties.models[0].url"` — the node's
`models` entry carries `name` + `directory` but no `url` (typically `{name, directory}` only). `zModelFile` requires
`name`, `url: z.string().url()`, `directory` (`hash`/`hash_type` optional). A template for weights that are **not
hosted anywhere yet** cannot fill it honestly: `z.string().url()` rejects `""` and a relative filename, and pointing
it at a look-alike file in a released repo installs the wrong weights. Fix = **delete that `models` entry** (keep the
loader's `widgets_values`, which is what actually runs the graph) and re-add `url` once the file is hosted; the only
loss is the missing-model card's download metadata (`missingModelScan` enriches candidates from
`properties.models`). Sweep the corpus first — if only the new files carry url-less entries, it is one authoring
pass, not a schema change.

Related, same authoring pass: **`id` must be a full GUID**, so an 8-hex-char id (`"40458d69"`) fails with
`Invalid GUID at "id"` on current main even though the export came from a frontend that accepted it. Replace with a
fresh UUID, or drop `id` (optional) if identity does not matter.

## Verify with the real schema, not by eye

`scripts/validate_workflow_schema.mts` imports `validateComfyWorkflow()` from a frontend checkout and prints
`VALID` / `INVALID` per file plus the full zod error (exit 1 if any file fails):

```bash
cd /path/to/ComfyUI_frontend
./node_modules/.bin/tsx <this pack>/scripts/validate_workflow_schema.mts path/to/wf.json
```

`COMFYUI_FRONTEND=/path/to/ComfyUI_frontend` overrides the default clone location. Reproducing the error verbatim
before touching the file proves which fields offend, and lets you re-run after the fix.

No frontend clone is required either: `workflowSchema.ts` needs only its **runtime import closure** — four files,
~45 KB: `workflowSchema.ts`, `widgets.ts`, `linkId.ts`, `rerouteId.ts` (every other specifier in the schema is
`import type` and is stripped) — plus the `zod`, `zod-validation-error` and `tsx` packages:

```bash
dir=/tmp/fe-schema && mkdir -p "$dir/packages/graph-model/src" && cd "$dir"
printf '{"name":"fe-schema","private":true,"type":"module"}\n' > package.json
for f in workflowSchema.ts widgets.ts linkId.ts rerouteId.ts; do
  curl -sSfL "https://raw.githubusercontent.com/Comfy-Org/ComfyUI_frontend/main/packages/graph-model/src/$f" \
    -o "packages/graph-model/src/$f"
done
npm install --silent --no-audit --no-fund zod zod-validation-error tsx
cd <repo> && COMFYUI_FRONTEND="$dir" "$dir/node_modules/.bin/tsx" \
  .claude/skills/editing-workflow-json/scripts/validate_workflow_schema.mts templates/<name>.json
```

- The schema's `zod` import resolves from `<dir>/node_modules`, so the deps must sit next to the fetched sources, not
  next to the script.
- Measured on the whole `workflow_templates` corpus: 786 templates in ~0.9 s, verdict byte-identical to the same run
  inside a full frontend checkout. Cloning the monorepo or running its pnpm install buys nothing for this check.
- With a frontend clone already present, `cd <frontend checkout> && ./node_modules/.bin/tsx <script> …` still works
  (`COMFYUI_FRONTEND` defaults to it) — but that checkout trails `main`, so pass a ref (tag/SHA) to the raw URLs when
  you need to test what a specific frontend release will accept.

## As a CI gate (repo-wide, cheap enough for every PR)

Because the check only needs four fetched files plus three npm packages, it belongs in CI as a real gate, not just
a pre-delivery habit — the repo's Python validator cannot see what the frontend will reject.

Shape that works (see `workflow_templates`' `.github/workflows/validate-frontend-schema.yml` as the live example):

1. **Resolve the ref to a SHA once**, before the download loop, and build every raw URL from that SHA. Fetching
each file from a branch name re-resolves per request, so the four files can come from different commits and the
validator runs against a mixed schema. Fail the job when resolution fails — never fall back to the branch name.
2. `checkout` with `persist-credentials: false` and job-level `permissions: contents: read`: the job downloads and
executes upstream code, so nothing else should be in the token's reach.
3. Iterate the names in `templates/index.json`, print `::error file=templates/<name>.json::…` per failure, and fail
for an index entry whose file is missing (that is a real break the file sweep would silently skip).
4. Cost measured end to end: fetch + `npm i` + 786 templates ≈ 4 s, so it can run on every PR touching templates.
5. **Pin the moving part.** Defaulting to the frontend's `main` is the point of a live gate, but it lets an
upstream change turn an unrelated PR red — pair it with a repo variable holding a tag/SHA as the escape hatch and
a nightly run against `main` so drift surfaces before it blocks someone.

When only a subset is in play, still run the sweep over the index: a single stale file is invisible in a spot
check, and the whole corpus costs under a second.

## Corpus sweep (one file or a whole family?)

```python
import glob, os
bad = [os.path.basename(f) for f in glob.glob("templates/*.json") if '"slot_index": null' in open(f).read()]
```

If a handful of files carry the null signature while hundreds have no `slot_index` key at all, one authoring script
is at fault — fix the files and the generator together.

**Sweep the shipped set, not every `*.json` in `templates/`.** Iterate the names listed in `templates/index.json`:
`templates/fuse_options.json` is Fuse.js search config (`keys`/`threshold`/`includeScore`), not a workflow, and it
fails with `expected number, received undefined at "version"` — a false positive that costs one glance, not an
investigation.

## Blind spot

`scripts/validate/validate_templates.py` does **not** check `slot_index` and does not run the zod schema, so a
null-carrying template passes repo CI and only surfaces in the app or in the template browser. Run this validator on
every new or regenerated template before opening the PR.

**A widgetless node must omit `widgets_values`; `"widgets_values": null` breaks the repo validator.**
`scripts/validate/validate_templates.py` does `node.get('widgets_values', [])` and then iterates the result, so a key
that exists with `null` raises `TypeError: 'NoneType' object is not iterable` — the traceback lands in the
model-metadata pass, which makes it look unrelated to the node you added. `ComfyNotNode`, `ComfyAndNode`,
`VAEDecode`, `BatchImagesNode` carry no widget values: leave the key out (the frontend accepts `null`, the validator
only accepts absent or a list/object).

## Two repo CI reds that are not about your template

- **`generate-json` → "Upload JSON is out of sync"**: the job regenerates `workflow_template_input_files.json`
  and fails on any byte diff. `check_input_assets.get_mime_type()` maps the common extensions in a fixed table, but
  anything outside it falls back to `mimetypes.guess_type()`, which is platform-dependent: `.obj` yields
  `application/x-tgif` on macOS and `model/obj` on the Ubuntu runner. Commit the **runner's** value (what
  `origin/main` already carries) and never the local one, or every push re-reds the job — do not "fix" it by running
  the generator locally and keeping the result. Find the drift with a per-entry diff against `origin/main` instead
  of trusting `git diff` (the file is identical locally, so only the CI recomputation disagrees).
- **`report` (ComfyUI Node Compatibility Report) fails on fork PRs**: the scan itself succeeds
  (`Checked workflows: N`, findings listed), then `github.rest.issues.createComment/updateComment` throws
  `RequestError [HttpError]: Resource not accessible by integration` because a fork PR's `GITHUB_TOKEN` is read-only.
  Informational only — the same workflow is green when the head branch lives in `Comfy-Org/workflow_templates`.
  Fixing it means moving the branch into the base repo, not touching the template.

## Pushing to a fork PR's branch, and merging it

A fork PR carrying `maintainer_can_modify: true` lets a base-repo maintainer push straight to it
(`git push https://github.com/<fork>/<repo>.git HEAD:<branch>`) even though that fork reports
`permissions.push: false` for your account — check that flag before saying you cannot push.

Merging: `gh api repos/<base>/<repo> --jq .permissions` tells you `maintain` vs `admin`. Without `admin` there is no
`gh pr merge --admin`, so a `REVIEW_REQUIRED` block needs an actual approving review first; with
`maintainer_can_modify` you are usually a code owner and can review the author's PR yourself. After approving,
`mergeStateStatus` may read `UNSTABLE` (a non-required check still red) and the squash merge goes through anyway.
