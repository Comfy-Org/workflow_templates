"""Sync changed PR data using the base branch's code and identity ledger.

The PR tree is never checked out. Only regular data blobs are materialized in a
temporary directory. A skipped observation never becomes permission for a write.
"""

import argparse
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

import ccc_sync as cli
import sync_to_ccc as sync

OUTPUT = Path(".ccc-work/output")
STEM = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*")


def git(*args):
    return subprocess.check_output(["git", *map(str, args)])


def read_json(ref, path, default=None):
    if default is not None and not git("ls-tree", ref, "--", path):
        return default
    raw = git("show", f"{ref}:{path}")
    return sync.common.parse_ledger(raw) if path == cli.MAP_REL else json.loads(raw)


def save(path, value):
    path.parent.mkdir(exist_ok=True, parents=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, indent=1, sort_keys=True) + "\n")
    tmp.replace(path)


def prepare(repo, base, head):
    """Select by merge-base diff. Copy blob bytes only, never symlinks or PR code."""
    index = "templates/index.json"
    old = sync.load_index(repo, index=read_json(base, index))
    new = sync.load_index(repo, index=read_json(head, index))
    metadata = set(cli.index_changes(old, new))
    paths = (
        git(
            "diff",
            "--no-renames",
            "--name-only",
            "--diff-filter=AMT",
            "-z",
            base,
            head,
            "--",
            "templates/",
        )
        .decode()
        .split("\0")
    )
    graphs, covers = set(), set()
    for name in paths:
        path = Path(name)
        if path.parent != Path("templates"):
            continue
        if path.suffix == ".json" and path.stem in new:
            graphs.add(path.stem)
        elif path.suffix == ".webp" and path.stem.endswith(("-1", "-2")):
            covers.add(path.stem[:-2])
    stems = (graphs | covers | metadata) & new.keys()
    wanted = {index}
    for stem in stems:
        if not STEM.fullmatch(stem):
            raise ValueError("invalid template name")
        wanted.update(f"templates/{stem}{suffix}" for suffix in (".json", "-1.webp", "-2.webp"))
        for port in (new[stem].get("io") or {}).get("inputs", []):
            if isinstance(port, dict) and port.get("file"):
                wanted.add("input/" + Path(port["file"]).name)

    input_bases = {stem.removesuffix(".app") for stem in stems}
    for row in git("ls-tree", "-rz", head, "--", "templates/", "input/").split(b"\0"):
        if not row:
            continue
        info, name = row.decode().split("\t", 1)
        path = Path(name)
        if name not in wanted and not (
            path.parent == Path("input") and path.stem.removesuffix("_input") in input_bases
        ):
            continue
        mode, kind, oid = info.split()
        if mode not in {"100644", "100755"} or kind != "blob":
            raise ValueError("expected a regular data file")
        dst = repo / path
        dst.parent.mkdir(exist_ok=True)
        dst.write_bytes(git("cat-file", "blob", oid))
    inputs = {s for s in stems if (old.get(s, {}).get("io") or {}).get("inputs")
              != (new[s].get("io") or {}).get("inputs")}
    return stems, graphs, covers, set(old), inputs


fingerprints = sync.common.draft_fingerprints
matches = sync.common.matches
record = sync.common.record


def sync_one(writer, stem, previous, pr, graph, cover, created_here, inputs_changed=False):
    writer.mode = "push" if stem in writer.template_map else "create"
    writer.refresh_covers = bool(cover)
    writer.changed_graphs = {stem} if graph else set()
    writer.no_graph = False
    writer.no_media = False
    writer.no_samples = False
    saved = previous.get("synced", {})
    if writer.mode == "push":
        uid = writer.template_map[stem]["uid"]
        _, _, doc = writer.resolve_mapped(stem)
        owner = doc.get("change_id") or ""
        observed = fingerprints(writer.cat, doc)
        # Only a receipt for this exact server revision may authorize a follow-up.
        if (
            saved.get("revision")
            and saved["revision"] == doc.get("expected_revision_uid")
            and saved.get("change_id") == owner
            and owner.startswith(f"ci-ccc-pr-{pr}-")
            and matches(saved, uid, observed)
        ):
            writer.template_map[stem] = dict(writer.template_map[stem], synced=saved)
        elif (
            created_here
            or (owner and not sync.is_our_change_id(owner))
            or (
                owner.startswith("ci-ccc-pr-")
                and not owner.startswith(f"ci-ccc-pr-{pr}-")
                and writer.template_map[stem].get("synced", {}).get("change_id") != owner
            )
        ):
            return {
                "status": "skipped",
                "uid": uid,
                "reason": "unconfirmed draft owner",
                "observed": observed,
            }
        baseline = writer.template_map[stem].get("synced")
        if not matches(baseline, uid, observed):
            return {
                "status": "skipped",
                "uid": uid,
                "reason": "CCC graph drift" if baseline else "missing baseline",
                "observed": observed,
            }
        if cover and baseline.get("covers") == cover:
            writer.refresh_covers = False
        if (
            graph
            and sync.graph_sha(json.loads((writer.repo / "templates" / f"{stem}.json").read_text()))
            == observed["download_sha"]
        ):
            writer.changed_graphs.clear()
        # Index-only edits must never upload the workflow pair.
        writer.no_graph = not writer.changed_graphs
        writer.no_media = not cover and not graph
        # Keep cover writes disabled for metadata-only edits. Samples have a separate guard.
        writer.no_samples = writer.no_media and not inputs_changed
    plan = writer.plan(stem)
    if plan.get("status"):
        return plan
    if writer.mode == "push" and plan["doc"].get("expected_revision_uid") != doc.get(
        "expected_revision_uid"
    ):
        return {
            "status": "conflict", "reason": "draft changed during planning",
            "uid": uid, "observed": fingerprints(writer.cat, plan["doc"]),
        }
    if writer.mode == "push":
        plan["checked_graphs"] = observed
    result = writer.commit(plan)
    if "synced" in result:
        result["synced"]["covers"] = cover
    return result


def identity(row):
    return {k: v for k, v in row.items() if k not in ("synced", "conflict")}


def run(args, repo):
    merge = git("merge-base", args.base, args.head).decode().strip()
    stems, graphs, covers, existing, inputs = prepare(repo, merge, args.head)
    if not stems:
        print("No workflow or metadata changes")
        return 0
    ledger = read_json(args.base, cli.MAP_REL)
    head_map = read_json(args.head, cli.MAP_REL)
    # New mappings in the PR are candidates only. Require server confirmation before use.
    added = set()
    for stem in stems:
        if not STEM.fullmatch(stem):
            raise ValueError("invalid template name")
        if stem in ledger and identity(ledger[stem]) != identity(head_map.get(stem, {})):
            raise ValueError(f"ledger change requires separate review: {stem}")
        if stem not in ledger and stem in head_map:
            uid = head_map[stem]["uid"]
            if not re.fullmatch(r"[0-9a-f-]{36}", uid):
                raise ValueError("invalid record uid")
            ledger[stem] = {"uid": uid}
            added.add(stem)

    key = os.environ.get("CCC_API_KEY")
    if not key:
        raise SystemExit("CCC_API_KEY is required")
    cat = sync.Catalog("https://cloud.comfy.org", key, dry_run=args.dry_run)
    if not cat.authoring().get("can_edit"):
        raise SystemExit("CCC key cannot edit drafts")
    writer = sync.Syncer(
        repo,
        cat,
        f"ci-ccc-pr-{args.pr}-{args.head[:12]}",
        args.dry_run,
        ledger,
    )
    failed = False
    summary = []
    for stem in sorted(stems):
        try:
            if stem not in ledger and stem in existing:
                result = {"status": "conflict", "reason": "existing template needs mapping"}
            else:
                cover = None
                if stem in covers:
                    cover = sync.graph_sha(
                        [
                            sync.sha256_file(p)
                            for p in sorted((repo / "templates").glob(f"{stem}-[12].webp"))
                        ]
                    )
                result = sync_one(
                    writer, stem, head_map.get(stem, {}), args.pr, stem in graphs, cover,
                    stem in added, stem in inputs
                )
            previous = head_map.get(stem)
            if result["status"] == "created":
                previous = {"uid": result["uid"], "slug": result["slug"]}
            if previous:
                updated = record(previous, result)
                if not args.dry_run and updated != head_map.get(stem):
                    candidate = {**head_map, stem: updated}
                    sync.common.validate_ledger(candidate)
                    save(OUTPUT / cli.MAP_REL, candidate)
                    head_map = candidate
                    print(stem, "checkpoint", updated["uid"], result.get("synced", {}).get("revision"),
                          flush=True)
        except (Exception, SystemExit) as exc:
            result = {"status": "failed", "reason": str(exc)[:240]}
        status = result["status"]
        failed |= status in ("failed", "conflict", "skipped")
        summary.append(f"- `{stem}` — {status}")
        if status in ("skipped", "conflict") and "observed" in result:
            summary.append("  - Review the hash comparison in `scripts/ccc/template-map.json`. "
                           "Download separately and verify both graphs before replacing either.")
        print(stem, status, result.get("reason", ""))
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as out:
            print("## CCC drafts", *summary, sep="\n", file=out)
    return int(failed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--pr", type=int, required=True)
    parser.add_argument("--write", action="store_false", dest="dry_run")
    with tempfile.TemporaryDirectory() as tmp:
        raise SystemExit(run(parser.parse_args(), Path(tmp)))
