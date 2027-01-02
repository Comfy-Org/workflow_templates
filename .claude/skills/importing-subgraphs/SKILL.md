---
name: importing-subgraphs
description: "Import, update, validate or package Comfy Cloud subgraph blueprints in workflow_templates. For built-in local blueprints, use the ComfyUI core repository."
---

# Importing Subgraph Blueprints

[Choose the target](../../../README.md#adding-new-blueprints) first. This repository
ships the Cloud blueprint package. Local built-ins live in ComfyUI core.
Cloud loads the index and subgraph JSON only. The generated `mediaSubtype` field
does not require a cover file.

## Rules

- **Never** modify scripts, build tooling, or CI configuration.
- **Always** validate after changes (Step 4).
- Blueprint filenames **must** be `snake_case` — the import script handles renaming automatically.
- Use double-quotes `"` in all JSON files.
- Blueprint JSON **must** contain a `definitions.subgraphs` array with at least one entry.

---

## Step 1 — Obtain the Blueprint JSON

Check for existing filenames and collisions after normalization. Importing can
overwrite a matching file. Include only the intended files in the source folder.

**Option A — Import from an external directory:**
```bash
python scripts/blueprints/import_blueprints.py --source /path/to/external/blueprints/
```
The script copies all `*.json` files (skipping `index*.json`) into `blueprints/`, renames them to `snake_case`, regenerates `blueprints/index.json`, and updates `blueprints_bundles.json`.

**Option B — Manual placement (single file):**
1. Export the subgraph from ComfyUI (Save → Export workflow JSON).
2. Copy the `.json` file to `blueprints/` with a `snake_case` name, e.g. `my_blueprint.json`.
3. Run the import script (no `--source` needed) to normalize and regenerate index + bundles:
   ```bash
   python scripts/blueprints/import_blueprints.py
   ```

### Required blueprint JSON structure

The file must contain `definitions.subgraphs[0]` with these fields:

| Field | Required |
|-------|----------|
| `name` | yes — display name shown in the node palette |
| `inputs` | yes — exposed input slots |
| `outputs` | yes — exposed output slots |
| `nodes` | yes — internal ComfyUI nodes |

---

## Step 2 — Embed Model Metadata (Recommended)

For every model-loading node inside `definitions.subgraphs[0].nodes` (e.g. `UNETLoader`, `VAELoader`, `CLIPLoader`), add a `"models"` array to the node's `"properties"`:

```json
"properties": {
  "Node name for S&R": "UNETLoader",
  "cnr_id": "comfy-core",
  "ver": "0.3.40",
  "models": [
    {
      "name": "flux1-dev.safetensors",
      "url": "https://huggingface.co/.../resolve/main/flux1-dev.safetensors?download=true",
      "hash": "<sha256>",
      "hash_type": "SHA256",
      "directory": "diffusion_models"
    }
  ]
}
```

The `name` field **must exactly match** the corresponding `widgets_values` entry. Keep this metadata on the loader in the subgraph JSON.

---

## Step 3 — Sync to Packages

After editing the source JSON, regenerate the index, bundle, package files and manifest in order.

```bash
python scripts/blueprints/import_blueprints.py
python scripts/sync/sync_blueprints.py
```

This writes `packages/core/src/comfyui_workflow_templates_core/blueprints_manifest.json` and copies all blueprint files into `packages/blueprints/src/comfyui_subgraph_blueprints/blueprints/`.

---

## Step 4 — Validate

```bash
python scripts/validate/validate_blueprints.py
(cd scripts/validate && python -m unittest test_validate_blueprints)
```

Checks:
- JSON syntax for all blueprint files
- `index.json` against `index.schema.json`
- Blueprint structure (`definitions.subgraphs` present with required fields)
- `blueprints_bundles.json` consistency with files on disk

Fix all errors before continuing. CI will fail if bundles or manifests are out of sync.

---

## Submit for review

Load the blueprint in ComfyUI and check its exposed inputs and outputs. Review
the source and generated diffs together. Include the index, bundle, package and
blueprint manifest changes required by [blueprint CI](../../../.github/workflows/validate-blueprints.yml).
Leave the root version and `release` label unchanged for a normal blueprint PR.
Use [managing-releases](../managing-releases/SKILL.md) only for an intentional release.

## File Quick-Reference

| File / Dir | Purpose |
|------------|---------|
| `blueprints/` | Blueprint JSON files |
| `blueprints/index.json` | Generated metadata index (do not edit manually) |
| `blueprints/index.schema.json` | JSON schema for index validation |
| `blueprints_bundles.json` | Generated list of all blueprint IDs |
| `scripts/blueprints/import_blueprints.py` | Normalize filenames, generate index.json and bundles |
| `scripts/sync/sync_blueprints.py` | Generate manifest, copy assets to package directories |
| `scripts/validate/validate_blueprints.py` | Validate all blueprints and consistency checks |
| `packages/blueprints/` | `comfyui-subgraph-blueprints` package (generated assets) |
| `packages/core/.../blueprints_manifest.json` | Generated manifest consumed by the Python API |
