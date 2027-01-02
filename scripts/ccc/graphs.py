#!/usr/bin/env python3
"""Pull only the workflow graphs out of the Content Catalog, flat and by template stem.

No mirror, no documents, no meta: `_graphs/<stem>.api.json` and `_graphs/<stem>.ui.json`
plus `_graphs/map.json` for the stem -> slug/uid/hash lookup. Re-runnable at any time;
it always reads the live catalog and overwrites what it fetches.

    python3 scripts/ccc/graphs.py                 # every live record that has a template_name
    python3 scripts/ccc/graphs.py --stems api_foo_bar api_baz
    python3 scripts/ccc/graphs.py --out ~/ccc-graphs --jobs 8
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import ccc_common as common


def sha(data) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser(description="Pull CCC workflow graphs (api + ui) per template stem.")
    ap.add_argument("--out", default="_graphs")
    ap.add_argument("--stems", nargs="*", default=None)
    ap.add_argument("--jobs", type=int, default=8)
    args = ap.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    client = common.Client()

    wanted = set(args.stems or [])
    problems, mapping = [], {}
    listing = client.live()
    uids = [it["uid"] for it in listing if it.get("uid")]
    print(f"live records: {len(uids)}", file=sys.stderr)

    def load(uid):
        try:
            return client.record(uid)
        except Exception as exc:  # noqa: BLE001 - one bad record must not kill the sweep
            problems.append(f"{uid}: {exc}")
            return None

    records = []
    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        for doc in pool.map(load, uids):
            if not doc:
                continue
            stem = doc.get("template_name")
            if not stem or (wanted and stem not in wanted):
                continue
            versions = doc.get("workflow_versions") or [{}]
            records.append((stem, doc.get("slug"), doc.get("uid"), versions[0]))
    print(f"records with a template_name: {len(records)}", file=sys.stderr)

    def one(item):
        stem, slug, uid, version = item
        entry = {"slug": slug, "uid": uid}
        for key, suffix in (("api", "api"), ("download", "ui")):
            ref = version.get(key)
            try:
                graph = client.media(ref) if ref else None
            except Exception as exc:
                problems.append(f"{stem}: {key} download failed ({type(exc).__name__})")
                entry[f"{suffix}_sha"] = None
                continue
            if graph is None:
                problems.append(f"{stem}: no {key} graph")
                entry[f"{suffix}_sha"] = None
                continue
            path = out / f"{stem}.{suffix}.json"
            path.write_text(json.dumps(graph, ensure_ascii=False, indent=1) + "\n")
            entry[f"{suffix}_sha"] = sha(graph)
            entry[f"{suffix}_bytes"] = path.stat().st_size
        return stem, entry

    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        for stem, entry in pool.map(one, records):
            mapping[stem] = entry

    (out / "map.json").write_text(json.dumps(dict(sorted(mapping.items())), ensure_ascii=False, indent=1) + "\n")
    total = sum(p.stat().st_size for p in out.glob("*.json"))
    print(f"wrote {sum(1 for p in out.glob('*.api.json'))} api + {sum(1 for p in out.glob('*.ui.json'))} ui graphs "
          f"-> {out} ({total / 1e6:.1f} MB)")
    if problems:
        print(f"{len(problems)} problem(s):", file=sys.stderr)
        for p in problems[:20]:
            print("  " + p, file=sys.stderr)
    return 0 if not problems else 1


if __name__ == "__main__":
    raise SystemExit(main())
