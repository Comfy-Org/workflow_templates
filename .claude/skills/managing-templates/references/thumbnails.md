# Template thumbnails

Use this guide for the thumbnail step in a new template or for standalone cover work.
For an audit, run the thumbnail validator and report missing primary files, missing
second images and orphaned files. Only change assets when asked to fix them.

## Choose the source

Prefer the workflow's actual output. Review the first frame and motion at card size
with room for corner badges. Keep the input, generated output and cover distinct.

- [Layered SVG](layered-svg-cover.md) includes the Nano Banana prompt, group checks,
  and a script for an exploded PNG and a looping WebP.
- [3D covers](3d-covers.md) covers synchronized motion transfer, skeleton overlays,
  and a texture-to-wireframe comparison using the exported GLB.

## Add or replace a cover

Find the entry in `templates/index.json`. Use its exact `name` for the filename.
Place covers beside the workflow in `templates/`. Prefer WebP, starting around 65%
quality. Existing PNG and JPEG files may use their original format. When changing
formats, check `mediaSubtype` and remove obsolete files for this entry.

| `thumbnailVariant` | WebP files | Behavior |
|---|---|---|
| Unset | `{name}-1.webp` | Single still or self-contained animation |
| `hoverZoom` or `zoomHover` | `{name}-1.webp` | Zoom on hover |
| `compareSlider` | `{name}-1.webp`, `{name}-2.webp` | Before/after slider |
| `hoverDissolve` | `{name}-1.webp`, `{name}-2.webp` | Crossfade on hover |

For a direct replacement, keep the filename and existing variant. If switching to a
single animation, remove the dual variant and its unused second file. Sync locale
indexes when metadata changes. Check any separate `thumbnail` paths before replacing
static previews. Leave workflow settings alone for cover-only work.

Check the template's owner in `bundles.json` against `scripts/data/version_policy.json`.
Keep active assignments. For a replacement in a frozen bundle, move the template ID
to `recommended_asset_bundle` (currently `media-assets-04`) exactly once so the new
cover ships with the next release. Run `python3 scripts/sync/sync_frozen_inventory.py`
before bundle sync. Verify that the manifest points to the new bundle for all of the
template's media. For an intentional legacy wheel release, follow the
[frozen bundle policy](../../../../scripts/docs/frozen_bundles.md#intentional-frozen-media-release).

The Astro site's `pnpm run generate:previews` command generates workflow graph images.
Keep template covers out of `site/`.

## Validate from the repository root

```bash
python3 scripts/validate/validate_thumbnails.py
python3 scripts/validate/validate_templates.py
npm run sync
```

Run validation and sync after the template entry and assets are in place. The sync
target includes `scripts/sync/sync_bundles.py`. Inspect the diff for unrelated changes.
