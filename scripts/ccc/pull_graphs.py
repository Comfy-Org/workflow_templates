#!/usr/bin/env python3
"""Mirror every catalog record's workflow graphs to local files.

Pulls the whole catalog (all surfaces, all types) and writes, per record, the two graphs a
`workflow_versions` entry carries: the **UI** graph (`download`, the editor JSON with
`nodes[].widgets_values`) and the **API** prompt (`api`). Records without a graph (`0`
versions — Hub pages that only carry a Run form) are listed in the index instead of written.

Nothing here is committed: the output directory is gitignored, because a full sweep is
hundreds of MB of JSON that only exists to be diffed and matched locally.

    python scripts/ccc/pull_graphs.py --dry-run            # report counts, download nothing
    python scripts/ccc/pull_graphs.py                      # full sweep into .ccc-graphs/
    python scripts/ccc/pull_graphs.py --stems api_foo_bar  # only these ledger stems
    python scripts/ccc/pull_graphs.py --include-nographs   # also download pages that have no graph

Files are written as `<out>/<name>/v<N>.ui.json` and `v<N>.api.json`, where `<name>` is the
record's `template_name` when it has one, else its slug. `<out>/_index.json` maps every record
to its uid, surfaces and the files written, so a later pass can match catalog graphs against
`templates/*.json` without another read.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import ccc_common as common

DEFAULT_OUT = ".ccc-graphs"
# Populated by main() for callers that import and invoke us.
LAST_RUN: dict = {}


def local_name(rec: dict, taken: dict[str, int]) -> str:
    """Directory name for one record: `template_name` when it has one, else the slug.

    Two records can share a `template_name` (a Hub page that reuses a template's name — that is
    exactly the duplicate-page case worth seeing), so a repeated name gets the slug appended
    instead of silently overwriting the other record's graphs.
    """
    base = str(rec.get("template_name") or rec.get("slug") or rec.get("uid") or "unknown")
    if taken.get(base, 0) <= 1:
        return base
    slug = str(rec.get("slug") or rec.get("uid") or "dup")
    return f"{base}__{slug}"

def sweep(client: common.Client) -> list[dict]:
    """Every record the catalog serves, via the cursor-paged items route."""
    rows: list[dict] = []
    cursor = ""
    while True:
        path = "/items?limit=100" + (f"&cursor={cursor}" if cursor else "")
        page = client.get(path)
        for item in page.get("items") or []:
            rows.append(item.get("data") or item)
        cursor = page.get("next_cursor") or ""
        if not page.get("has_more") or not cursor:
            return rows


def fetch(url: str, key: str | None) -> bytes:
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {key}"} if key else {})
    return urllib.request.urlopen(req, timeout=60).read()


def write_if_changed(path: Path, blob: bytes) -> bool:
    """True when the file was written (or created); False when it already matched."""
    if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == hashlib.sha256(blob).hexdigest():
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(blob)
    return True


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--repo", default=".", type=Path)
    ap.add_argument("--map", default="scripts/ccc/template-map.json", type=Path,
                    help="ledger used by --stems; ignored by a full sweep")
    ap.add_argument("--out", default=DEFAULT_OUT, type=Path)
    ap.add_argument("--stems", nargs="*", default=[],
                    help="only these ledger stems (still resolves through the catalog)")
    ap.add_argument("--include-nographs", action="store_true",
                    help="download the record document for pages that carry no graph")
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--dry-run", action="store_true", help="report counts, write nothing")
    args = ap.parse_args(argv)

    repo = args.repo
    out_root = args.out if args.out.is_absolute() else repo / args.out
    client = common.Client()
    key = os.environ.get("CCC_API_KEY")

    if args.stems:
        ledger = json.loads((repo / args.map).read_text())
        uids = {stem: (v.get("uid") if isinstance(v, dict) else str(v)) for stem, v in ledger.items()}
        rows = []
        for stem in dict.fromkeys(args.stems):
            uid = uids.get(stem)
            if not uid:
                print(f"  ! {stem}: not in the ledger", file=sys.stderr)
                continue
            doc = client.get(f"/items/{uid}")
            rec = doc.get("data") or doc
            rec.setdefault("template_name", stem)
            rows.append(rec)
    else:
        print("sweeping the catalog…", flush=True)
        rows = sweep(client)
        print(f"  {len(rows)} records", flush=True)

    base_counts: dict[str, int] = {}
    for rec in rows:
        b = str(rec.get("template_name") or rec.get("slug") or rec.get("uid") or "unknown")
        base_counts[b] = base_counts.get(b, 0) + 1

    index: dict[str, dict] = {}
    errors: dict[str, str] = {}
    written = skipped = files = with_graph = 0
    total_bytes = 0

    def one(rec: dict):
        name = local_name(rec, base_counts)
        versions = rec.get("workflow_versions") or []
        entry = {
            "uid": rec.get("uid"), "slug": rec.get("slug"),
            "title": rec.get("title"), "template_name": rec.get("template_name"),
            "type": rec.get("type"), "available_surfaces": rec.get("available_surfaces"),
            "works_on_cloud": rec.get("works_on_cloud"), "versions": len(versions), "files": [],
        }
        local_written = local_skipped = 0
        local_files = 0
        local_bytes = 0
        for i, ver in enumerate(versions, start=1):
            for kind in ("download", "api"):
                ref = ver.get(kind)
                if not ref or not ref.get("id"):
                    continue
                url = f"{client.base}/api/v1/catalog/media/{ref['id']}/{ref['file_version_uid']}"
                try:
                    blob = fetch(url, key)
                except Exception as exc:  # noqa: BLE001 - reported per record
                    raise RuntimeError(f"v{i}.{kind}: {exc}") from exc
                suffix = "ui" if kind == "download" else "api"
                target = out_root / name / f"v{i}.{suffix}.json"
                if args.dry_run:
                    local_files += 1
                    local_bytes += len(blob)
                    entry["files"].append(str(target.relative_to(out_root)))
                    continue
                if write_if_changed(target, blob):
                    local_written += 1
                else:
                    local_skipped += 1
                local_files += 1
                local_bytes += len(blob)
                entry["files"].append(str(target.relative_to(out_root)))
        return name, entry, local_written, local_skipped, local_files, local_bytes

    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        futures = {pool.submit(one, rec): rec for rec in rows if rec.get("workflow_versions")}
        nographs = [rec for rec in rows if not rec.get("workflow_versions")]
        for fut, rec in list(futures.items()):
            name = local_name(rec, base_counts)
            try:
                name, entry, w, s, f, b = fut.result()
            except Exception as exc:  # noqa: BLE001
                errors[name] = str(exc)[:300]
                continue
            index[name] = entry
            with_graph += 1
            written += w
            skipped += s
            files += f
            total_bytes += b
            if with_graph % 100 == 0:
                print(f"  {with_graph} graphs read", flush=True)
        for rec in nographs:
            name = local_name(rec, base_counts)
            index[name] = {
                "uid": rec.get("uid"), "slug": rec.get("slug"), "title": rec.get("title"),
                "template_name": rec.get("template_name"), "type": rec.get("type"),
                "available_surfaces": rec.get("available_surfaces"),
                "works_on_cloud": rec.get("works_on_cloud"), "versions": 0, "files": [],
            }
            if args.include_nographs and not args.dry_run:
                path = out_root / name / "record.json"
                write_if_changed(path, json.dumps(rec, indent=1, sort_keys=True).encode())
                files += 1

    LAST_RUN.clear()
    LAST_RUN.update({"records": len(index), "with_graph": with_graph, "files": files,
                     "written": written, "unchanged": skipped, "bytes": total_bytes,
                     "errors": errors, "dry_run": bool(args.dry_run)})

    print(f"\nrecords {len(index)} · with a graph {with_graph} · no graph {len(nographs)}"
          f" · files {files} ({written} written, {skipped} unchanged)"
          f" · {total_bytes/1024/1024:.1f} MB")
    if errors:
        print(f"{len(errors)} record(s) failed:", file=sys.stderr)
        for name, err in sorted(errors.items()):
            print(f"  ! {name}: {err}", file=sys.stderr)
    if args.dry_run:
        print("dry run: nothing written")
        return 0
    out_root.mkdir(parents=True, exist_ok=True)
    (out_root / "_index.json").write_text(
        json.dumps({"_source": {"pulled_from": client.base, "records": len(index)},
                    **dict(sorted(index.items()))}, indent=1, sort_keys=True) + "\n")
    print(f"index: {out_root / '_index.json'}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
