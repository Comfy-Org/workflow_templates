#!/usr/bin/env python3
"""Snapshot and compare remote workflow JSON hashes for guard checks.

The Cloud catalog stores each template's UI graph (`workflow_versions[0].download`) and API
prompt (`workflow_versions[0].api`) as catalog media. This script hashes their parsed JSON with
the same canonical SHA-256 used by `graphs.py` and keeps a compact, committed baseline in
`scripts/ccc/workflow-hashes.json` so `sync_to_ccc.py` can stop before overwriting a workflow
JSON that a colleague changed on CCC.

Usage:
  python scripts/ccc/workflow_hashes.py snapshot --write          # refresh baseline from live
  python scripts/ccc/workflow_hashes.py snapshot --stems a b --write
  python scripts/ccc/workflow_hashes.py check [--stems a b]       # exit 1 on drift
"""
from __future__ import annotations

import argparse
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import ccc_common as common

DEFAULT_OUT = Path("scripts/ccc/workflow-hashes.json")


def graph_sha(data) -> str:
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def load_baseline(path: Path) -> dict:
    if not path.exists():
        return {}
    raw = json.loads(path.read_text())
    return {k: v for k, v in raw.items() if not k.startswith("_") and isinstance(v, dict)}


def _remote_hashes(client: common.Client, uid: str) -> dict:
    doc = client.record(uid)
    version = (doc.get("workflow_versions") or [{}])[0]
    out = {"uid": uid, "slug": doc.get("slug")}
    for key in ("api", "download"):
        ref = version.get(key) or {}
        out[f"{key}_file_version_uid"] = ref.get("file_version_uid")
        out[f"{key}_sha"] = None
        if not ref.get("id"):
            continue
        graph = client.media(ref)
        if graph is None:
            raise ValueError(f"unreadable {key} graph for {uid}")
        out[f"{key}_sha"] = graph_sha(graph)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Snapshot and compare remote workflow JSON hashes.")
    ap.add_argument("command", choices=("snapshot", "check"))
    ap.add_argument("--stems", nargs="*", default=[],
                    help="limit to these template stems (default: every mapped template)")
    ap.add_argument("--map", type=Path, default=Path("scripts/ccc/template-map.json"))
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--write", action="store_true",
                    help="snapshot: write the baseline file (otherwise print only)")
    ap.add_argument("--jobs", type=int, default=8)
    args = ap.parse_args(argv)

    client = common.Client()
    ledger = json.loads(args.map.read_text())
    common.validate_ledger(ledger)
    wanted = set(args.stems or [])
    targets = [(stem, entry["uid"]) for stem, entry in ledger.items()
               if not stem.startswith("_") and (not wanted or stem in wanted)]
    missing = wanted - ledger.keys()
    if missing:
        print(f"not mapped: {sorted(missing)}")
        return 1
    targets.sort()
    print(f"workflow JSON targets: {len(targets)}", flush=True)

    baseline = load_baseline(args.out)
    results = {}
    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        futures = {pool.submit(_remote_hashes, client, uid): (stem, uid) for stem, uid in targets}
        for done, fut in enumerate(as_completed(futures), 1):
            stem, uid = futures[fut]
            try:
                results[stem] = fut.result()
            except Exception as exc:  # noqa: BLE001
                results[stem] = {"uid": uid, "error": str(exc)[:200]}
            if done % 25 == 0 or done == len(targets):
                print(f"  hashed {done}/{len(targets)}", flush=True)

    if args.command == "snapshot":
        for stem, entry in sorted(results.items()):
            if entry.get("error"):
                print(f"  ! {stem}: {entry['error']}")
        if args.write:
            merged = dict(baseline)
            merged.update({k: v for k, v in results.items() if not v.get("error")})
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(dict(sorted(merged.items())), indent=1, sort_keys=True) + "\n")
            print(f"wrote {len(results)} hashes -> {args.out} (total {len(merged)})")
        else:
            print(json.dumps(dict(sorted(results.items())), indent=1, sort_keys=True))
        return 0 if not any(v.get("error") for v in results.values()) else 1

    drifts = []
    for stem, entry in sorted(results.items()):
        base = baseline.get(stem) or {}
        diffs = []
        if entry.get("error"):
            diffs.append(entry["error"])
        elif base and base.get("uid") != entry["uid"]:
            diffs.append("uid changed")
        elif not base:
            diffs.append("no baseline")
        else:
            for key in ("api", "download"):
                b_sha = base.get(f"{key}_sha")
                l_sha = entry.get(f"{key}_sha")
                if b_sha != l_sha:
                    diffs.append(f"{key}_sha {str(b_sha)[:12]} -> {str(l_sha)[:12]}")
            if entry.get("api_file_version_uid") != base.get("api_file_version_uid"):
                diffs.append("api_file_version_uid changed")
            if entry.get("download_file_version_uid") != base.get("download_file_version_uid"):
                diffs.append("download_file_version_uid changed")
        if diffs:
            drifts.append((stem, "; ".join(diffs)))
    for stem, reason in drifts:
        print(f"DRIFT {stem}: {reason}")
    print(f"summary: {len(targets)} checked / {len(drifts)} drifted")
    return 1 if drifts else 0


if __name__ == "__main__":
    raise SystemExit(main())
