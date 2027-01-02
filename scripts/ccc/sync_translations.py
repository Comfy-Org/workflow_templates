#!/usr/bin/env python3
"""Sync localized title/description from `templates/index.<locale>.json` into CCC translations.

Only the 10 locales the Hub actually serves are written (`zh` -> `zh-CN`; skip it/he/fa/de).
Existing per-locale long fields and review_state are preserved; `review_state` is set to
`reviewed` for entries this script creates or updates. A description byte-identical to the
English source description is omitted rather than passed off as a translation.

Draft writes are guarded: foreign `change_id`, non-actor `saved_by_uid`, or live translations that
already differ from the draft cause a skip. Dry-run unless `--write`.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests

import ccc_common as common

ROOT = Path(__file__).resolve().parents[2]
BASE = "https://cloud.comfy.org/api/v1/catalog"
KEY = os.environ.get("CCC_API_KEY", "")
H = {"X-API-Key": KEY, "Accept": "application/json"}
SCRATCH = Path(os.environ.get("HERMES_SCRATCH", Path.home() / ".hermes/cache/scratch"))
SERVER = {
    "uid", "creator_uid", "owner_uid", "author_uid", "saved_by_uid", "digest", "edit_sequence",
    "revision_uid", "catalog_rev", "saved_at", "is_deleted", "expected_draft_rev",
    "expected_revision_uid", "byte_size", "content_hash", "hash_algorithm", "file_version_uid",
    "draft_generation", "first_published_at", "template_first_published_at",
}
OUR_PREFIXES = ("ccc-", "ci-ccc-", "fix-ccc-", "sync-ccc-", "feat-ccc-")
LOCALE_FILES = [
    ("zh", "zh-CN"), ("zh-TW", "zh-TW"), ("ja", "ja"), ("ko", "ko"),
    ("fr", "fr"), ("es", "es"), ("pt-BR", "pt-BR"), ("ru", "ru"),
    ("ar", "ar"), ("tr", "tr"),
]


def require_key():
    if not KEY:
        raise SystemExit("CCC_API_KEY is not set")


def index_entries(path: Path) -> dict[str, dict]:
    out: dict[str, dict] = {}

    def walk(node):
        if isinstance(node, dict):
            name = node.get("name")
            if isinstance(name, str) and ("title" in node or "description" in node):
                out[name] = node
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(json.loads(path.read_text()))
    return out


def load_repo_translations(repo: Path, wanted: set[str] | None = None) -> dict[str, dict]:
    """{locale_key: {stem: {title, description}}} for the 10 served locales."""
    result: dict[str, dict] = {}
    for file_loc, ccc_loc in LOCALE_FILES:
        if wanted and ccc_loc not in wanted:
            continue
        path = repo / "templates" / f"index.{file_loc}.json"
        result[ccc_loc] = index_entries(path) if path.exists() else {}
    return result


def session():
    s = requests.Session()
    s.trust_env = False
    s.headers.update(H)
    return s


def get_state(s):
    for attempt in range(4):
        try:
            r = s.get(BASE + "/draft/staging", headers=H,
                      params={"representation": "page", "limit": 1}, timeout=60)
            if r.status_code == 200:
                return r.json()["state"]
        except Exception:
            pass
        time.sleep(1 + attempt)
    raise RuntimeError("could not read draft state")


def merge_entry(existing: dict | None, title: str, desc: str, en_desc: str) -> tuple[dict, list[str]]:
    loc = dict(existing) if isinstance(existing, dict) else {}
    changed: list[str] = []
    if title and loc.get("title") != title:
        loc["title"] = title
        changed.append("title")
    usable_desc = bool(desc and desc.strip() and desc != en_desc)
    if usable_desc:
        if loc.get("description") != desc:
            loc["description"] = desc
            changed.append("description")
    else:
        if "description" in loc:
            loc.pop("description", None)
            changed.append("description-cleared")
    if loc and loc.get("review_state") != "reviewed":
        loc["review_state"] = "reviewed"
        changed.append("review_state")
    return loc, changed


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Sync repo localized title/description into CCC translations.")
    ap.add_argument("--repo", type=Path, default=ROOT)
    ap.add_argument("--stems", nargs="*", default=[])
    ap.add_argument("--locales", nargs="*", default=[],
                    help="limit to these CCC locale keys (e.g. zh-CN ja)")
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--change-id", default="")
    ap.add_argument("--jobs", type=int, default=6)
    ap.add_argument("--report", type=Path,
                    default=SCRATCH / "translation_sync_report.jsonl")
    args = ap.parse_args(argv)
    require_key()
    change = args.change_id or "fix-ccc-translations-" + time.strftime("%Y%m%d")
    wanted_locales = set(args.locales or [])
    unknown = wanted_locales - {ccc for _file, ccc in LOCALE_FILES}
    if unknown:
        raise SystemExit(f"unsupported locale(s): {', '.join(sorted(unknown))}")

    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.touch()
    repo_tr = load_repo_translations(args.repo, wanted_locales or None)
    en_entries = index_entries(args.repo / "templates" / "index.json")
    ledger = common.parse_ledger((args.repo / "scripts/ccc/template-map.json").read_text())
    ledger = {k: v for k, v in ledger.items() if not k.startswith("_") and isinstance(v, dict)}
    stems = list(dict.fromkeys(args.stems or sorted(ledger)))
    stems = [s for s in stems if s in ledger and ledger[s].get("uid")]

    s0 = session()
    ctx = s0.get(BASE + "/authoring-context", timeout=60).json()
    actor = ctx.get("actor_uid")
    print(f"stems: {len(stems)}", flush=True)

    local = threading.local()

    def sess():
        if not hasattr(local, "s"):
            local.s = session()
        return local.s

    def work(stem: str):
        uid = ledger[stem]["uid"]
        # Which locale entries would change for this stem?
        desired = {}
        for ccc_loc, entries in repo_tr.items():
            ent = entries.get(stem)
            if not ent:
                continue
            en_desc = (en_entries.get(stem) or {}).get("description") or ""
            desired[ccc_loc] = (ent.get("title") or "", ent.get("description") or "", en_desc)
        if not desired:
            return {"stem": stem, "uid": uid, "status": "skip-no-repo-locales"}

        s = sess()
        last = ""
        for attempt in range(6):
            try:
                r = s.get(f"{BASE}/draft/items/{uid}", timeout=60)
                if r.status_code != 200:
                    return {"stem": stem, "uid": uid, "status": "error", "reason": f"draft GET {r.status_code}"}
                draft = r.json()
                draft = draft.get("data") or draft
                if (draft.get("uid") != uid or draft.get("type", "workflow") != "workflow"
                        or draft.get("template_name") not in (None, "", stem)):
                    return {"stem": stem, "uid": uid, "status": "error",
                            "reason": "draft belongs to another template"}
                cid = (draft.get("change_id") or "").strip()
                if cid and not cid.startswith(OUR_PREFIXES):
                    return {"stem": stem, "uid": uid, "status": "skip-foreign",
                            "reason": f"draft holds {cid}"}
                saved = draft.get("saved_by_uid")
                if saved and actor and saved != actor:
                    return {"stem": stem, "uid": uid, "status": "skip-foreign",
                            "reason": f"draft saved_by_uid {saved} != actor"}
                draft_tr = draft.get("translations") if isinstance(draft.get("translations"), dict) else {}
                live = s.get(f"{BASE}/items/{uid}", timeout=60)
                if live.status_code != 200:
                    return {"stem": stem, "uid": uid, "status": "error",
                            "reason": f"live GET {live.status_code}"}
                published = live.json()
                published = published.get("data") or published
                if (published.get("translations") or {}) != draft_tr:
                    return {"stem": stem, "uid": uid, "status": "skip-pending",
                            "reason": "draft translations differ from live"}
                new_tr = dict(draft_tr)
                changed_locs = []
                for ccc_loc, (title, desc, en_desc) in desired.items():
                    merged, changed = merge_entry(new_tr.get(ccc_loc), title, desc, en_desc)
                    if changed:
                        new_tr[ccc_loc] = merged
                        changed_locs.append(f"{ccc_loc}:{'+'.join(changed)}")
                if not changed_locs:
                    return {"stem": stem, "uid": uid, "status": "unchanged"}
                rec = {"stem": stem, "uid": uid, "status": "dry-run" if not args.write else "updating",
                       "changed": changed_locs}
                if not args.write:
                    return rec
                out = {k: v for k, v in draft.items() if k not in SERVER}
                out["translations"] = new_tr
                out["change_id"] = change
                st = get_state(s)
                out["expected_draft_rev"] = st["draft_rev"]
                out["expected_revision_uid"] = draft.get("expected_revision_uid")
                idem = "ccc-put-" + hashlib.sha256(
                    (uid + str(draft.get("expected_revision_uid")) +
                     json.dumps(out, sort_keys=True)).encode()).hexdigest()[:32]
                pr = s.put(f"{BASE}/draft/items/{uid}",
                           headers={**H, "Idempotency-Key": idem}, json=out, timeout=120)
                if pr.status_code == 200:
                    rec.update(status="updated", change_id=change)
                    return rec
                if pr.status_code in (409, 429, 503):
                    time.sleep(1 + attempt * 0.5)
                    continue
                rec.update(status="error", reason=f"PUT {pr.status_code}: {pr.text[:160]}")
                return rec
            except Exception as exc:  # noqa: BLE001
                time.sleep(1 + attempt * 0.5)
                last = str(exc)[:160]
        return {"stem": stem, "uid": uid, "status": "error", "reason": last or "retries"}

    rows_out = []
    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        futs = {pool.submit(work, stem): stem for stem in stems}
        for done, fut in enumerate(as_completed(futs), 1):
            try:
                rec = fut.result()
            except Exception as exc:  # noqa: BLE001
                rec = {"stem": futs[fut], "status": "error", "reason": str(exc)[:160]}
            rows_out.append(rec)
            if done % 25 == 0 or done == len(stems):
                print(f"  processed {done}/{len(stems)}", flush=True)

    with open(args.report, "w") as fh:
        for row in sorted(rows_out, key=lambda r: r.get("stem") or ""):
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    counts = collections.Counter(r["status"] for r in rows_out)
    print("SUMMARY", dict(counts), "change_id", change, "report", args.report)
    return 0 if not any(r["status"] == "error" for r in rows_out) else 1


if __name__ == "__main__":
    raise SystemExit(main())
