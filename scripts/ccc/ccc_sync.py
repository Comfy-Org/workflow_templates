#!/usr/bin/env python3
"""Manual create / pull / push loop for the Comfy Content Catalog (CCC).

Three everyday commands, all dry-run unless `--write`:

* `status` — read-only comparison of the repo, the ledger, and the live catalog
* `create` — draft records for repo templates that have no CCC record yet
* `pull`   — top up the ledger from exact `template_name` matches, then refresh
  `records.json` from the catalog
* `push`   — write local (index + records.json) changes onto existing draft records

Never publishes, stages, or deletes. Catalog writes stay sequential.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import ccc_common as common
import pull_records

MAP_REL = Path("scripts/ccc/template-map.json")
RECORDS_REL = Path("scripts/ccc/records.json")
DEFAULT_JOBS = 4


# ----------------------------------------------------------------------------- paths / IO
def resolve(repo: Path, path: Path) -> Path:
    return path if path.is_absolute() else repo / path


def dry_run_banner() -> None:
    print("DRY RUN — no catalog or ledger writes (pass --write to apply)", flush=True)


def load_ledger(path: Path) -> dict:
    if not path.exists():
        raise SystemExit(f"no ledger at {path}")
    raw = common.parse_ledger(path.read_text())
    return {k: v for k, v in raw.items() if not k.startswith("_")}


def ledger_uid(entry) -> str | None:
    if entry is None:
        return None
    if isinstance(entry, dict):
        uid = entry.get("uid")
        return str(uid) if uid else None
    return str(entry) if entry else None


def ledger_slug(entry) -> str | None:
    if isinstance(entry, dict):
        slug = entry.get("slug")
        return str(slug) if slug else None
    return None


def load_index(repo: Path) -> dict[str, dict]:
    """Every template entry in templates/index.json, keyed by stem (full node kept)."""
    index = json.loads((repo / "templates" / "index.json").read_text())
    found: dict[str, dict] = {}

    def walk(node):
        if isinstance(node, dict):
            name = node.get("name")
            if isinstance(name, str) and "title" in node:
                found[name] = node
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(index)
    return found


def write_ledger(path: Path, additions: dict[str, dict]) -> None:
    """Merge `additions` into the ledger file; preserve meta keys, rewrite sorted."""
    raw = common.parse_ledger(path.read_text()) if path.exists() else {}
    for stem, entry in additions.items():
        existing = raw.get(stem)
        if isinstance(existing, dict):
            merged = dict(existing)
            merged.update(entry)
            raw[stem] = merged
        else:
            raw[stem] = entry
    common.validate_ledger(raw)
    path.write_text(json.dumps(raw, indent=1, sort_keys=True) + "\n")


def live_index(client: common.Client) -> tuple[list[dict], dict[str, dict], dict[str, dict]]:
    """(rows, by_uid, by_template_name) from one paged live WORKFLOW sweep."""
    rows = client.live()
    by_uid: dict[str, dict] = {}
    by_tn: dict[str, dict] = {}
    for row in rows:
        uid = row.get("uid") or (row.get("data") or {}).get("uid")
        if uid:
            by_uid[uid] = row
        tn = (row.get("data") or {}).get("template_name")
        if tn:
            previous = by_tn.get(tn, {})
            previous_uid = previous.get("uid") or (previous.get("data") or {}).get("uid")
            if tn in by_tn and (not uid or previous_uid != uid):
                # Keep the name reserved for create, but never auto-bind an ambiguous UID.
                by_tn[tn] = {}
            else:
                by_tn[tn] = row
    return rows, by_uid, by_tn


def stems_without_record(
    index: dict[str, dict],
    ledger: dict,
    by_uid: dict[str, dict],
    by_tn: dict[str, dict],
) -> list[str]:
    """Repo templates with no live CCC record (ledger uid miss and no template_name hit)."""
    out = []
    for stem in sorted(index):
        uid = ledger_uid(ledger.get(stem))
        if uid:  # includes unpublished drafts
            continue
        if stem in by_tn:
            continue
        out.append(stem)
    return out


def record_doc(row: dict | None) -> dict:
    if not row:
        return {}
    return row.get("data") or row


# ----------------------------------------------------------------------------- status
def cmd_status(args: argparse.Namespace) -> int:
    repo = args.repo
    map_path = resolve(repo, args.map)
    records_path = resolve(repo, args.records)
    index = load_index(repo)
    ledger = load_ledger(map_path)
    snapshot = {}
    if records_path.exists():
        try:
            raw = json.loads(records_path.read_text())
            snapshot = {k: v for k, v in raw.items() if not k.startswith("_")}
        except json.JSONDecodeError:
            snapshot = {}

    client = common.Client()
    print("fetching live WORKFLOW records…", flush=True)
    rows, by_uid, by_tn = live_index(client)

    missing = stems_without_record(index, ledger, by_uid, by_tn)
    orphan_tn = sorted(tn for tn in by_tn if tn not in ledger)

    copy_drift = 0
    cloud_unset = 0
    cloud_contradicts = 0
    for stem, entry in sorted(ledger.items()):
        uid = ledger_uid(entry)
        live = record_doc(by_uid.get(uid)) if uid else {}
        # copy: fields pull_records.py owns
        live_copy = pull_records.pick(live) if live else {}
        snap = snapshot.get(stem)
        if snap != live_copy:
            # a stem absent from the snapshot, or any RECORD_FIELDS delta, counts as drift
            copy_drift += 1
        if not live:
            # no live record: counted under "repo templates with no CCC record", not here
            continue
        want = common.works_on_cloud_for(index.get(stem), entry if isinstance(entry, dict) else None)
        have = live.get("works_on_cloud")
        if have is None:
            cloud_unset += 1
        elif have != want:
            cloud_contradicts += 1

    rows_out = [
        ("repo templates (index.json)", len(index)),
        ("ledger entries", len(ledger)),
        ("live CCC workflow records", len(rows)),
        ("live records with template_name", len(by_tn)),
        ("repo templates with no CCC record", len(missing)),
        ("live template_name missing from ledger", len(orphan_tn)),
        ("copy drift vs records.json", copy_drift),
        ("works_on_cloud unset (needs write)", cloud_unset),
        ("works_on_cloud contradicts policy", cloud_contradicts),
    ]
    width = max(len(label) for label, _ in rows_out)
    print()
    print(f"{'metric'.ljust(width)}  count")
    print(f"{'-' * width}  -----")
    for label, count in rows_out:
        print(f"{label.ljust(width)}  {count}")
    print()
    print(
        f"summary: {len(index)} repo / {len(ledger)} ledger / {len(rows)} live / "
        f"{len(by_tn)} named; create candidates {len(missing)}; "
        f"ledger top-up candidates {len(orphan_tn)}; "
        f"copy drift {copy_drift}; "
        f"works_on_cloud unset {cloud_unset} / contradicts {cloud_contradicts}"
    )
    if missing and len(missing) <= 20:
        print("  create candidates: " + ", ".join(missing))
    elif missing:
        print(f"  create candidates (first 20): {', '.join(missing[:20])} …")
    if orphan_tn and len(orphan_tn) <= 20:
        print("  ledger top-up: " + ", ".join(orphan_tn))
    elif orphan_tn:
        print(f"  ledger top-up (first 20): {', '.join(orphan_tn[:20])} …")
    return 0


# ----------------------------------------------------------------------------- create
def run_sync_to_ccc(
    *,
    stems: list[str],
    write: bool,
    jobs: int,
    change_id: str,
    changed_files: list[str] | None = None,
    mode: str,
    refresh_covers: bool = False,
    allow_foreign: bool = False,
    accept_remote_graph_change: bool = False,
    no_graph: bool = False,
    no_media: bool = False,
    no_samples: bool = False,
    repo: Path,
    map_path: Path,
    records_path: Path,
) -> tuple[int, list[dict], dict]:
    """Delegate to sync_to_ccc.main; return (exit_code, results, new_mappings)."""
    import sync_to_ccc

    argv: list[str] = [
        "--repo", str(repo.resolve()),
        "--map", str(map_path.resolve()),
        "--records", str(records_path.resolve()),
        "--jobs", str(jobs),
        "--change-id", change_id,
    ]
    if not write:
        argv.append("--dry-run")
    argv += ["--mode", mode]
    if refresh_covers:
        argv.append("--refresh-covers")
    if allow_foreign:
        argv.append("--allow-foreign")
    if accept_remote_graph_change:
        argv.append("--accept-remote-graph-change")
    if no_graph:
        argv.append("--no-graph")
    if no_media:
        argv.append("--no-media")
    if no_samples:
        argv.append("--no-samples")
    if stems:
        argv += ["--stems", *stems]
    if changed_files:
        argv += ["--changed-files", *changed_files]
    code = sync_to_ccc.main(argv)
    run = getattr(sync_to_ccc, "LAST_RUN", {}) or {}
    return code, list(run.get("results") or []), dict(run.get("new_mappings") or {})


def ledger_additions_from_results(results: list[dict], new_mappings: dict) -> dict[str, dict]:
    """Build mappings with verified graph hashes from completed writes only.

    A create that allocated a uid but then failed the PUT must NOT get a ledger entry:
    the stem would look mapped forever while the draft document was never finished.
    """
    additions: dict[str, dict] = {}
    for row in results:
        stem = row.get("stem")
        if not stem:
            continue
        status = row.get("status")
        slug = row.get("slug")
        if status in ("created", "updated"):
            uid = row.get("uid") or new_mappings.get(stem)
            if uid and slug:
                additions[stem] = {"uid": uid, "slug": slug}
            elif uid:
                additions[stem] = {"uid": uid}
            if uid and row.get("synced"):
                additions[stem]["synced"] = row["synced"]
        elif status == "dry-run-create" and slug:
            # uid is assigned only on a real create; preview the slug half of the entry
            additions[stem] = {"slug": slug}
    # Fill missing uids from new_mappings only for stems already accepted above.
    # Do NOT promote bare new_mappings entries — those include failed mid-create uids.
    for stem, uid in new_mappings.items():
        if stem in additions and "uid" not in additions[stem]:
            additions[stem]["uid"] = uid
    return additions




def write_report(path: Path, change_id: str, results: list[dict], totals: dict) -> None:
    """Persist what a run decided, so a draft write leaves a reviewable trace in the repo.

    Only decisions belong in git: per record the status, the fields it changed, the fields the
    catalog owns, and why a record was skipped or failed. Bodies and media stay out.
    """
    keep = ("stem", "status", "slug", "uid", "changed", "held", "reason", "available_surfaces",
            "before", "observed", "view")
    rows = [{k: r.get(k) for k in keep if k in r} for r in sorted(results, key=lambda r: r["stem"])]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "change_id": change_id,
        "ran_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "totals": totals,
        "records": rows,
    }, indent=1) + "\n")


def _generated_change_id(kind: str, verb: str) -> str:
    """`<kind>-ccc-<verb>-YYYYMMDD`, e.g. `fix-ccc-push-20261211`.

    The change id is the label a save shows up under in comfy.org/admin → Changes, so it has to
    say what the save is for. `--kind fix` marks a correction of existing catalog data (wrong
    record mapped, stale title, empty field) and keeps those separate from routine `sync` runs
    and `feat` (a new page).
    """
    parts = [kind, "ccc", verb, datetime.now(timezone.utc).strftime("%Y%m%d")]
    return "-".join(p for p in parts if p)


def cmd_create(args: argparse.Namespace) -> int:
    repo = args.repo
    map_path = resolve(repo, args.map)
    records_path = resolve(repo, args.records)
    write = bool(args.write)
    if not write:
        dry_run_banner()

    index = load_index(repo)
    ledger = load_ledger(map_path)
    client = common.Client()
    print("fetching live WORKFLOW records…", flush=True)
    _rows, by_uid, by_tn = live_index(client)
    candidates = stems_without_record(index, ledger, by_uid, by_tn)

    skipped: list[tuple[str, str]] = []
    if args.stems:
        wanted = list(dict.fromkeys(args.stems))
        stems = []
        candidate_set = set(candidates)
        for stem in wanted:
            if stem not in index:
                skipped.append((stem, "not in templates/index.json"))
            elif stem not in candidate_set:
                skipped.append((stem, "already has a CCC record (ledger uid or template_name)"))
            else:
                stems.append(stem)
    else:
        stems = candidates

    if not stems:
        print("nothing to create")
        for stem, reason in skipped:
            print(f"  skipped {stem}: {reason}")
        created_label = "would create" if not write else "created"
        updated_label = "would update" if not write else "updated"
        ledger_bit = (
            "ledger entries added 0" if write else "would add 0 ledger entries"
        )
        print(f"summary: {created_label} 0 / {updated_label} 0 / conflict 0 / skipped "
              f"{len(skipped)} / failed 0; {ledger_bit}")
        return int(bool(skipped))

    print(f"create scope: {len(stems)} template(s)", flush=True)
    change_id = args.change_id or _generated_change_id(args.kind, "create")
    code, results, new_mappings = run_sync_to_ccc(
        mode="create",
        stems=stems, write=write, jobs=args.jobs, change_id=change_id,
        no_samples=bool(getattr(args, "no_samples", False)),
        repo=repo, map_path=map_path, records_path=records_path,
    )

    if code and not results:
        print(f"sync aborted before processing templates (exit {code})", file=sys.stderr)
        return code
    created = [r for r in results if r.get("status") in ("created", "dry-run-create")]
    updated = [r for r in results if r.get("status") in ("updated", "dry-run-update")]
    conflict = [r for r in results if r.get("status") == "conflict"]
    failed = [r for r in results if r.get("status") == "failed"]
    sync_skipped = [r for r in results if r.get("status") == "skipped"]
    # unchanged is rare on create (found via template_name, document already matches);
    # fold into skipped so created+updated+conflict+skipped+failed == stems processed
    for row in sync_skipped:
        skipped.append((row.get("stem") or "?", row.get("reason") or "skipped"))
    for row in results:
        if row.get("status") == "unchanged":
            skipped.append((row.get("stem") or "?", "unchanged (already matches)"))

    additions = ledger_additions_from_results(results, new_mappings)
    # Only persist real creates (entries that carry a uid)
    to_write = {stem: entry for stem, entry in additions.items() if entry.get("uid")}
    preview = additions if not write else to_write

    if preview:
        if not write:
            label = "ledger entries that would be added — uid is filled in on --write"
        else:
            label = "ledger entries added"
        print(f"\n{label}:")
        print(json.dumps(preview, indent=1, sort_keys=True))
    if write and to_write:
        write_ledger(map_path, to_write)
        print(f"updated {map_path} (+{len(to_write)})")
    elif write and not to_write:
        print("no new ledger entries to write")

    for stem, reason in skipped:
        print(f"  skipped {stem}: {reason}")
    for row in conflict:
        print(f"  conflict {row.get('stem')}: {row.get('reason') or ''}")
    for row in failed:
        print(f"  failed {row.get('stem')}: {row.get('reason') or ''}")

    created_label = "would create" if not write else "created"
    updated_label = "would update" if not write else "updated"
    if write:
        ledger_bit = f"ledger entries added {len(to_write)}"
    else:
        ledger_bit = f"would add {len(preview)} ledger entries"
    print(
        f"summary: {created_label} {len(created)} / {updated_label} {len(updated)} / "
        f"conflict {len(conflict)} / skipped {len(skipped)} / failed {len(failed)}; "
        f"{ledger_bit}"
    )
    return code or int(bool(failed or conflict or skipped))


# ----------------------------------------------------------------------------- pull
def cmd_pull(args: argparse.Namespace) -> int:
    if args.missing or args.uid:
        import import_workflow
        return import_workflow.command(args)
    repo = args.repo
    map_path = resolve(repo, args.map)
    records_path = resolve(repo, args.records)
    write = bool(args.write)
    if not write:
        dry_run_banner()

    ledger = load_ledger(map_path)
    client = common.Client()
    print("1/2 ledger top-up: fetching live WORKFLOW records…", flush=True)
    _rows, _by_uid, by_tn = live_index(client)

    index = load_index(repo)
    additions: dict[str, dict] = {}
    reserved = common.reserved_uids(ledger)
    for tn, row in sorted(by_tn.items()):
        if tn in ledger or tn not in index or (args.stems and tn not in args.stems):
            continue
        if not row:
            print(f"  skipped {tn}: multiple CCC records claim this name", file=sys.stderr)
            continue
        data = record_doc(row)
        uid = row.get("uid") or data.get("uid")
        slug = (row.get("slug") or data.get("slug") or "").split("/")[-1]
        if not uid:
            continue
        if common.uid_key(uid) in reserved:
            print(f"  skipped {tn}: secondary UID reserved for review", file=sys.stderr)
            continue
        entry = {"uid": uid}
        if slug:
            entry["slug"] = slug
        additions[tn] = entry
        print(f"  + {tn}: {json.dumps(entry, sort_keys=True)}")

    if not additions:
        print("  ledger top-up: nothing new")
    elif write:
        write_ledger(map_path, additions)
        print(f"  wrote {len(additions)} mapping(s) to {map_path}")
        ledger = load_ledger(map_path)  # refresh for the copy pull
    else:
        print(f"  ledger top-up: would add {len(additions)} mapping(s)")

    print("2/2 copy pull via pull_records.py…", flush=True)
    argv = [
        "--repo", str(repo),
        "--map", str(map_path),
        "--out", str(records_path),
        "--jobs", str(args.jobs),
    ]
    if not write:
        argv.append("--dry-run")
    if args.stems:
        argv += ["--stems", *args.stems]
    elif not write and additions:
        # dry-run top-up is not on disk yet; pull only the already-mapped stems
        pass
    code = pull_records.main(argv)
    run = getattr(pull_records, "LAST_RUN", {}) or {}
    changed = list(run.get("changed") or [])
    added = list(run.get("added") or [])
    copy_changed = len(changed) + len(added)

    if write:
        ledger_bit = f"ledger entries added {len(additions)}"
        copy_bit = f"records whose copy changed {copy_changed}"
    else:
        ledger_bit = f"would add {len(additions)} ledger entries"
        copy_bit = f"would change {copy_changed} records' copy"
    print(f"summary: {ledger_bit}; {copy_bit}")
    return code


# ----------------------------------------------------------------------------- push
def index_changes(before, after):
    """Ranking updates alone should not trigger mass draft edits."""
    for stem, entry in after.items():
        previous = before.get(stem, {})
        keys = (previous.keys() | entry.keys()) - {"position", "usage", "searchRank"}
        if any(previous.get(key) != entry.get(key) for key in keys):
            yield stem


def changed_scope(repo: Path, paths: list[str], since: str | None):
    """Separate workflow replacements from index-only edits."""
    import sync_to_ccc

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=repo, text=True)

    paths = [str(Path(name)) for name in paths]
    if since == "last" or (not since and "templates/index.json" in paths):
        watermark = repo / "scripts/ccc/last-sync.json"
        since = json.loads(watermark.read_text())["last_synced_commit"]
        if not since:
            raise ValueError("missing last_synced_commit")
    if since:
        base = git("rev-parse", "--verify", "--end-of-options", since + "^{commit}").strip()
        if not paths:
            paths = git("diff", "--name-only", "--diff-filter=ACMR", base, "--",
                        "templates/").splitlines()
    graphs = []
    metadata = []
    for name in paths:
        path = Path(name)
        if path.parent != Path("templates") or path.suffix != ".json":
            continue
        if path.stem == "index":
            old = json.loads(git("show", base + ":templates/index.json"))
            before = sync_to_ccc.load_index(repo, index=old)
            metadata.extend(index_changes(before, sync_to_ccc.load_index(repo)))
        elif not path.stem.startswith("index."):
            graphs.append(path.stem)
    return graphs, metadata


def cmd_push(args: argparse.Namespace) -> int:
    repo = args.repo
    map_path = resolve(repo, args.map)
    records_path = resolve(repo, args.records)
    write = bool(args.write)
    if not write:
        dry_run_banner()

    ledger = load_ledger(map_path)
    change_id = args.change_id or _generated_change_id(args.kind, "push")

    try:
        graphs, metadata = changed_scope(repo, args.changed_files, args.since)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        print(f"cannot determine changed templates: {exc}", file=sys.stderr)
        return 2
    scoped = args.stems or args.changed_files or args.since
    requested = list(dict.fromkeys([*args.stems, *graphs, *metadata])) if scoped else sorted(ledger)
    missing = [stem for stem in requested if not ledger_uid(ledger.get(stem))]
    stems = [stem for stem in requested if ledger_uid(ledger.get(stem))]
    if not stems:
        for stem in missing:
            print(f"  skipped {stem}: not mapped; use create or pull")
        print("nothing to push")
        return int(bool(missing))

    print(f"push scope: {len(stems)} template(s); change_id={change_id}", flush=True)
    code, results, _new = run_sync_to_ccc(
        mode="push", stems=stems, write=write, jobs=args.jobs, change_id=change_id,
        changed_files=[f"templates/{stem}.json" for stem in graphs if stem in stems],
        refresh_covers=bool(getattr(args, "refresh_covers", False)),
        allow_foreign=bool(getattr(args, "allow_foreign", False)),
        accept_remote_graph_change=bool(getattr(args, "accept_remote_graph_change", False)),
        no_graph=bool(getattr(args, "no_graph", False)),
        no_media=bool(getattr(args, "no_media", False)),
        no_samples=bool(getattr(args, "no_samples", False)),
        repo=repo, map_path=map_path, records_path=records_path,
    )

    if code and not results:
        print(f"sync aborted before processing templates (exit {code})", file=sys.stderr)
        return code
    if write:
        updates = {}
        for result in results:
            stem = result["stem"]
            if stem in ledger:
                row = common.record(ledger[stem], result)
                if row != ledger[stem]:
                    updates[stem] = row
        if updates:
            current = common.parse_ledger(map_path.read_text())
            if any(current.get(k) != ledger[k] for k in updates):
                raise ValueError("template map changed during sync, review saved drafts")
            current.update(updates)
            common.validate_ledger(current)
            map_path.write_text(json.dumps(current, indent=1, sort_keys=True) + "\n")
    results.extend({"stem": stem, "status": "skipped", "reason": "not mapped"}
                   for stem in missing)
    updated = [r for r in results if r.get("status") in ("updated", "dry-run-update")]
    unchanged = [r for r in results if r.get("status") == "unchanged"]
    conflict = [r for r in results if r.get("status") == "conflict"]
    failed = [r for r in results if r.get("status") == "failed"]
    skipped_push = [r for r in results if r.get("status") == "skipped"]
    created = [r for r in results if r.get("status") in ("created", "dry-run-create")]
    # A push must not create; surface any accidental creates as conflicts of intent
    if created:
        print(f"  note: {len(created)} create outcome(s) from sync_to_ccc "
              "(stem missing from ledger at plan time); not added to the ledger here")

    for row in skipped_push:
        print(f"  skipped {row.get('stem')}: {row.get('reason') or 'skipped'}")
    for row in conflict:
        print(f"  conflict {row.get('stem')}: {row.get('reason') or ''}")
    for row in failed:
        print(f"  failed {row.get('stem')}: {row.get('reason') or ''}")

    updated_label = "would update" if not write else "updated"
    skipped_n = len(skipped_push)
    print(
        f"summary: created {len(created)} / {updated_label} {len(updated)} / "
        f"unchanged {len(unchanged)} / conflict {len(conflict)} / "
        f"skipped {skipped_n} / failed {len(failed)}; change_id={change_id}"
    )
    if args.report:
        write_report(args.report, change_id, results, {
            "created": len(created), "updated": len(updated), "unchanged": len(unchanged),
            "conflict": len(conflict), "skipped": skipped_n, "failed": len(failed),
        })
        print(f"report: {args.report}")
    return code or int(bool(failed or conflict or skipped_push or created))


# ----------------------------------------------------------------------------- translations
def cmd_translations(args: argparse.Namespace) -> int:
    """Sync localized title/description from templates/index.<locale>.json into CCC."""
    import sync_translations
    argv = ["--repo", str(args.repo), "--jobs", str(args.jobs)]
    if args.stems:
        argv += ["--stems", *args.stems]
    if args.locales:
        argv += ["--locales", *args.locales]
    if args.report:
        argv += ["--report", str(args.report)]
    if args.write:
        change = args.change_id or _generated_change_id(args.kind, "translations")
        argv += ["--write", "--change-id", change]
    return sync_translations.main(argv)


# ----------------------------------------------------------------------------- hashes
def cmd_hashes(args: argparse.Namespace) -> int:
    """Snapshot/verify remote workflow JSON SHA-256 hashes (workflow_hashes.py)."""
    import workflow_hashes
    argv = ["snapshot" if args.write else "check", "--map", str(resolve(args.repo, args.map)),
            "--jobs", str(args.jobs)]
    if args.stems:
        argv += ["--stems", *args.stems]
    if args.write:
        argv.append("--write")
    return workflow_hashes.main(argv)


# ----------------------------------------------------------------------------- CLI
def _add_write_flags(ap: argparse.ArgumentParser) -> None:
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--write", action="store_true",
                   help="apply catalog/ledger writes (default is dry-run)")
    g.add_argument("--dry-run", action="store_true",
                   help="explicit no-op (default); rejected together with --write")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=(__doc__ or "").splitlines()[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--repo", default=".", type=Path)
    ap.add_argument("--map", default=str(MAP_REL), type=Path)
    ap.add_argument("--records", default=str(RECORDS_REL), type=Path)
    sub = ap.add_subparsers(dest="command", required=True)

    p_status = sub.add_parser("status", help="read-only repo / ledger / live comparison")
    p_status.set_defaults(func=cmd_status)

    p_create = sub.add_parser("create", help="draft CCC records for unmapped repo templates")
    p_create.add_argument("--stems", nargs="+", default=[],
                          help="limit to these stems (default: every create candidate)")
    p_create.add_argument("--jobs", type=int, default=DEFAULT_JOBS,
                          help="parallel readers; writes stay sequential")
    p_create.add_argument("--change-id", default="",
                          help="draft change id (default: [<kind>-]ccc-create-YYYYMMDD)")
    p_create.add_argument("--kind", default="", choices=["", "fix", "sync", "feat"],
                          help="label the change id: fix = correcting existing catalog data, "
                               "sync = routine, feat = new page")
    p_create.add_argument("--no-samples", action="store_true",
                          help="skip sample-input uploads (oversized ones are refused by the API)")
    _add_write_flags(p_create)
    p_create.set_defaults(func=cmd_create)

    p_pull = sub.add_parser("pull", help="top up ledger from template_name, then refresh records.json")
    scope = p_pull.add_mutually_exclusive_group()
    scope.add_argument("--missing", action="store_true", help="list CCC-only candidates by UID")
    scope.add_argument("--uid", help="import one new workflow with its covers and sample assets")
    p_pull.add_argument("--include-drafts", action="store_true", help="use editable CCC records")
    p_pull.add_argument("--section", help="index section title for the imported workflow")
    p_pull.add_argument("--name", help="local name for a legacy CCC workflow without template_name")
    p_pull.add_argument("--bind-input", nargs=2, action="append", default=[],
                        metavar=("NODE_ID", "ASSET"), help="bind a CCC input to a loader by ID")
    p_pull.add_argument("--min-version", help="minimum ComfyUI version if missing in CCC")
    scope.add_argument("--stems", nargs="+", default=[],
                        help="limit ledger top-up and copy pull to these stems")
    p_pull.add_argument("--jobs", type=int, default=DEFAULT_JOBS)
    _add_write_flags(p_pull)
    p_pull.set_defaults(func=cmd_pull)

    p_push = sub.add_parser("push", help="write local copy onto existing CCC draft records")
    p_push.add_argument("--stems", nargs="+", default=[],
                        help="limit to these ledger stems (default: every ledger stem)")
    p_push.add_argument("--since", help="compare templates with a Git commit or 'last' watermark")
    p_push.add_argument("--changed-files", nargs="+", default=[],
                        help="paths from a push/PR; stems derived like sync_to_ccc.py")
    p_push.add_argument("--jobs", type=int, default=DEFAULT_JOBS)
    p_push.add_argument("--change-id", default="",
                        help="draft change id (default: [<kind>-]ccc-push-YYYYMMDD)")
    p_push.add_argument("--kind", default="", choices=["", "fix", "sync", "feat"],
                        help="label the change id: fix = correcting existing catalog data, "
                             "sync = routine, feat = new page")
    p_push.add_argument("--report", default=None, type=Path,
                        help="write this run's per-record decisions to a local JSON file (not committed)")
    p_push.add_argument("--no-samples", action="store_true",
                        help="skip sample-input uploads (oversized ones are refused by the API)")
    p_push.add_argument("--no-media", action="store_true",
                        help="field backfill only: leave attachments and covers untouched")
    p_push.add_argument("--no-graph", action="store_true",
                        help="field backfill only: skip the UI->API conversion and graph upload")
    p_push.add_argument("--allow-foreign", action="store_true",
                        help="write a page whose draft holds an unpublished edit we did not write")
    p_push.add_argument("--accept-remote-graph-change", action="store_true",
                        help="overwrite a workflow JSON whose remote SHA-256 differs from the "
                             "baseline (only after inspecting/pulling the remote change)")
    p_push.add_argument("--refresh-covers", action="store_true",
                        help="re-upload covers from templates/<stem>-1.webp (and -2.webp "
                             "for compareSlider); repo file as-is for hero/thumbnail")
    _add_write_flags(p_push)
    p_push.set_defaults(func=cmd_push)

    p_tr = sub.add_parser("translations", help="sync localized title/description from repo index into CCC")
    p_tr.add_argument("--stems", nargs="+", default=[], help="limit to these ledger stems")
    p_tr.add_argument("--locales", nargs="+", default=[],
                      help="limit to CCC locale keys (e.g. zh-CN ja); default: all 10 served locales")
    p_tr.add_argument("--jobs", type=int, default=6)
    p_tr.add_argument("--change-id", default="",
                      help="draft change id (default: [<kind>-]ccc-translations-YYYYMMDD)")
    p_tr.add_argument("--kind", default="fix", choices=["", "fix", "sync", "feat"])
    p_tr.add_argument("--report", default=None, type=Path)
    _add_write_flags(p_tr)
    p_tr.set_defaults(func=cmd_translations)

    p_hashes = sub.add_parser("hashes", help="verify or refresh the remote workflow JSON hash baseline")
    p_hashes.add_argument("--write", action="store_true",
                          help="record reviewed draft UI/API hashes in template-map.json")
    p_hashes.add_argument("--stems", nargs="+", default=[],
                          help="limit to these template stems")
    p_hashes.add_argument("--jobs", type=int, default=8)
    p_hashes.set_defaults(func=cmd_hashes)

    args = ap.parse_args(argv)
    if args.command == "pull":
        if args.missing and args.write:
            ap.error("--missing only lists candidates; select one with --uid to write")
        if args.include_drafts and not (args.uid or args.missing):
            ap.error("--include-drafts requires --missing or --uid")
        if (args.section or args.name or args.min_version or args.bind_input) and not args.uid:
            ap.error("--section, --name, --bind-input and --min-version require --uid")
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
