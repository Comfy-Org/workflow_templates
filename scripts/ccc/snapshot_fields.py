#!/usr/bin/env python3
"""Snapshot every authored and metadata field of each mapped catalog record into
`scripts/ccc/catalog-fields.json`.

Why this exists: `records.json` only carries the long-form copy (`long_description`, `faq`,
`use_cases`, `runnable`, `compatibility`), because those fields have no home in the repo. The
rest of a record (taxonomy, `io`, model labels, surfaces, size, usage, publication metadata)
is derived at push time and therefore never visible in a diff. This snapshot keeps the catalog
side of every template in a local, gitignored file so a later sync can answer "what does CCC hold for this
stem?" without a live read, and compare consecutive runs.

Only GETs are issued. The file is a mirror: nothing here is pushed back. Volatile state
(`revision_uid`, `digest`, `change_id`, publication timestamps, media file references) is
deliberately excluded so a snapshot only moves when authored content or metadata moves.

    python scripts/ccc/snapshot_fields.py --dry-run        # report, write nothing
    python scripts/ccc/snapshot_fields.py                  # refresh the snapshot
    python scripts/ccc/snapshot_fields.py --stems api_foo  # one record
    python scripts/ccc/snapshot_fields.py --draft          # read pending drafts instead of live
"""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import ccc_common as common
import pull_records

# Every field a record can carry that is authored copy or stable metadata. Server-owned state
# (`revision_uid`, `digest`, `catalog_rev`, `change_id`, `expected_draft_rev`, `edit_sequence`,
# `saved_at`, `saved_by_uid`, `first_published_at`, `is_deleted`, `schema_version`, author ids)
# and media references (`hero`, `thumbnail`, `static_thumb`, `attachments`,
# `workflow_versions`) are left out on purpose.
SNAPSHOT_FIELDS = (
    "uid", "slug", "template_name", "type", "title", "description",
    "tags", "model_labels", "template_category", "io",
    "output_type", "generation_type", "long_description", "faq", "use_cases",
    "runnable", "compatibility", "meta_description", "how_to_use", "suggested_use_cases",
    "open_source", "requires_custom_nodes", "is_app",
    "works_on_cloud", "available_surfaces", "include_on_distributions",
    "date", "size", "usage", "search_rank", "sort_order", "min_comfyui_version",
    "media_subtype", "thumbnail_variant", "logos",
    "enabled", "visibility", "source_locale",
)

DEFAULT_OUT = "scripts/ccc/catalog-fields.json"

# Populated by main() for callers that import and invoke us.
LAST_RUN: dict = {}


def pick(data: dict) -> dict:
    """The snapshot's slice of one record: known fields only, nulls dropped."""
    return {k: data[k] for k in SNAPSHOT_FIELDS if data.get(k) is not None}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--repo", default=".", type=Path)
    ap.add_argument("--map", default="scripts/ccc/template-map.json", type=Path)
    ap.add_argument("--out", default=DEFAULT_OUT, type=Path)
    ap.add_argument("--stems", nargs="*", default=[])
    ap.add_argument("--jobs", type=int, default=8, help="parallel GETs (reads only)")
    ap.add_argument("--draft", action="store_true",
                    help="read the pending draft copy instead of what the catalog serves")
    ap.add_argument("--dry-run", action="store_true", help="report changes, write nothing")
    args = ap.parse_args(argv)

    repo = args.repo
    map_path = args.map if args.map.is_absolute() else repo / args.map
    out_path = args.out if args.out.is_absolute() else repo / args.out
    ledger = pull_records.load_map(map_path)

    stems = list(dict.fromkeys(args.stems)) or sorted(ledger)
    if not stems:
        print("nothing to snapshot: the ledger is empty")
        return 0

    client = common.Client()
    errors: dict[str, str] = {}

    def one(stem: str):
        mapped = ledger.get(stem) or {}
        uid = mapped.get("uid") if isinstance(mapped, dict) else str(mapped)
        if not uid:
            return stem, None, "not in the ledger"
        try:
            path = f"/draft/items/{uid}" if args.draft else f"/items/{uid}"
            doc = client.get(path)
            record = doc.get("data") or doc
            return stem, pick(record), None
        except common.CatalogError as exc:
            # A uid the ledger still carries but the catalog no longer serves (deleted draft,
            # unpublished page) must not abort an 830-record sweep.
            if exc.status == 404:
                return stem, None, "404"
            return stem, None, str(exc)[:300]
        except Exception as exc:  # noqa: BLE001 - collected, reported, non-zero exit
            return stem, None, str(exc)[:300]

    snapshots: dict[str, dict] = {}
    missing: list[str] = []
    done = 0
    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        for stem, rows, err in pool.map(one, stems):
            done += 1
            if err == "404":
                missing.append(stem)
            elif err:
                errors[stem] = err
            elif rows is not None:
                snapshots[stem] = rows
            if done % 100 == 0:
                print(f"  {done}/{len(stems)} read", flush=True)

    if errors:
        print(f"\n{len(errors)} record(s) could not be read — nothing written:", file=sys.stderr)
        for stem, err in sorted(errors.items()):
            print(f"  ! {stem}: {err}", file=sys.stderr)
        return 1

    old: dict = {}
    if out_path.exists():
        try:
            old = json.loads(out_path.read_text())
        except json.JSONDecodeError:
            old = {}
    old_rows = {k: v for k, v in old.items() if not k.startswith("_")}

    mode = "draft" if args.draft else "live"
    source = old.get("_source") or {}
    mode_changed = source.get("mode") != mode
    if mode_changed and old_rows and (args.stems or set(missing).intersection(old_rows)):
        print("Cannot mix live and draft snapshots. Use a separate --out.", file=sys.stderr)
        return 1
    previous_missing = set(source.get("missing") or [])
    if args.stems and not mode_changed:
        missing.extend(previous_missing.difference(stems))

    # A 404 keeps whatever the snapshot already had for that stem; a stem that was never
    # snapshotted is listed in `_source.missing` instead of vanishing silently.
    for stem in missing:
        if stem in old_rows:
            snapshots[stem] = old_rows[stem]
    print(f"{len(missing)} uid(s) the catalog no longer serves"
          f"{' (kept their previous entry)' if missing else ''}")
    for stem in missing:
        print(f"  · {stem}", flush=True)

    # A --stems run merges, a full run replaces (same rule as pull_records.py).
    if args.stems:
        merged = dict(old_rows)
        merged.update(snapshots)
        added, _ignored, changed = pull_records.diff(
            {s: old_rows[s] for s in snapshots if s in old_rows}, snapshots)
        removed: list[str] = []
        final = merged
    else:
        added, removed, changed = pull_records.diff(old, snapshots)
        final = snapshots

    per_field = pull_records.field_diff(old_rows if not args.stems else
                                        {s: old_rows[s] for s in snapshots if s in old_rows},
                                        snapshots)

    LAST_RUN.clear()
    LAST_RUN.update({"added": added, "removed": removed, "changed": changed,
                     "records": len(final), "dry_run": bool(args.dry_run),
                     "per_field": per_field})

    if not (added or removed or changed or mode_changed or set(missing) != previous_missing):
        print(f"unchanged: {len(snapshots)} record(s) identical to {out_path} — file left as is")
        return 0

    print(f"changed: +{len(added)} added, -{len(removed)} removed, {len(changed)} changed")
    for stem in (added + removed + changed):
        print(f"  ~ {stem}: {', '.join(per_field.get(stem) or ['<removed>'])[:160]}")
    if args.dry_run:
        print("dry run: nothing written")
        return 0

    doc = {
        "_source": {
            "pulled_from": client.base,
            "mode": mode,
            "records": len(final),
            "fields": list(SNAPSHOT_FIELDS),
            "missing": sorted(missing),
            "pulled_at": (old.get("_source") or {}).get("pulled_at") or "",
        },
        **final,
    }
    doc["_source"]["pulled_at"] = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n")
    print(f"wrote {out_path} ({out_path.stat().st_size} bytes, {len(final)} records)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
