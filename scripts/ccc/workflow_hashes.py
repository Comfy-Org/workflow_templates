#!/usr/bin/env python3
"""Check editable CCC graphs or confirm reviewed templates in template-map.json."""
from __future__ import annotations

import argparse
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import ccc_common as common

def _remote_hashes(client: common.Client, stem: str, uid: str) -> dict:
    response = client.get(f"/draft/items/{uid}")
    doc = response.get("data") or response
    if doc.get("uid") != uid or doc.get("is_deleted") or not doc.get("expected_draft_rev"):
        raise ValueError("invalid draft record")
    if doc.get("type", "workflow") != "workflow":
        raise ValueError("mapped UID is not a workflow")
    if doc.get("template_name") not in (None, "", stem):
        raise ValueError("workflow belongs to another template")
    pair = common.draft_fingerprints(client, doc)
    if not pair["download_sha"]:
        raise ValueError("missing UI workflow")
    return dict(pair, uid=uid, view="draft")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Snapshot and compare remote workflow JSON hashes.")
    ap.add_argument("command", choices=("snapshot", "check"))
    ap.add_argument("--stems", nargs="*", default=[],
                    help="limit to these template stems (default: every mapped template)")
    ap.add_argument("--map", type=Path, default=Path("scripts/ccc/template-map.json"))
    ap.add_argument("--write", action="store_true",
                    help="snapshot: write the baseline file (otherwise print only)")
    ap.add_argument("--jobs", type=int, default=8)
    args = ap.parse_args(argv)

    if args.write and (args.command != "snapshot" or not args.stems):
        ap.error("select reviewed templates with snapshot --stems NAME --write")
    client = common.Client()
    original = args.map.read_bytes()
    ledger = common.parse_ledger(original)
    wanted = set(args.stems or [])
    targets = [(stem, entry["uid"]) for stem, entry in ledger.items()
               if not stem.startswith("_") and (not wanted or stem in wanted)]
    missing = wanted - ledger.keys()
    if missing:
        print(f"not mapped: {sorted(missing)}")
        return 1
    targets.sort()
    print(f"workflow JSON targets: {len(targets)}", flush=True)

    results = {}
    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        futures = {pool.submit(_remote_hashes, client, stem, uid): (stem, uid) for stem, uid in targets}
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
            if any(v.get("error") for v in results.values()):
                return 1
            for stem, pair in results.items():
                conflict = ledger[stem].get("conflict", {})
                if any(k in conflict and pair[k] != conflict[k] for k in ("download_sha", "api_sha")):
                    print(f"{stem}: CCC changed since the recorded conflict, review again")
                    return 1
                ledger[stem]["synced"] = pair
                ledger[stem].pop("conflict", None)
            if args.map.read_bytes() != original:
                raise ValueError("template map changed during review")
            args.map.write_text(json.dumps(ledger, indent=1, sort_keys=True) + "\n")
            print(f"recorded {len(results)} reviewed pairs in {args.map}")
        else:
            print(json.dumps(dict(sorted(results.items())), indent=1, sort_keys=True))
        return 0 if not any(v.get("error") for v in results.values()) else 1

    drifts = []
    for stem, entry in sorted(results.items()):
        base = ledger[stem].get("synced") or {}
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
        if diffs:
            drifts.append((stem, "; ".join(diffs)))
    for stem, reason in drifts:
        print(f"DRIFT {stem}: {reason}")
    print(f"summary: {len(targets)} checked / {len(drifts)} drifted")
    return 1 if drifts else 0


if __name__ == "__main__":
    raise SystemExit(main())
