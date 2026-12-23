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
STATE = Path("scripts/ccc/sync-state.json")
STEM = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*")


def git(*args):
    return subprocess.check_output(["git", *map(str, args)])


def read_json(ref, path, default=None):
    if default is not None and not git("ls-tree", ref, "--", path):
        return default
    return json.loads(git("show", f"{ref}:{path}"))


def save(path, value):
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(json.dumps(value, indent=1, sort_keys=True) + "\n")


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
    return stems, graphs, covers, set(old)


def fingerprints(cat, doc):
    """Hash the editable draft, which can be newer than the published graph."""
    version = (doc.get("workflow_versions") or [{}])[0]
    result = {}
    rev = doc.get("expected_draft_rev")
    for key in ("api", "download"):
        ref = version.get(key)
        if not ref:
            result[key + "_sha"] = None
            continue
        url = f"{cat.base}/preview-media/{rev}/{ref['id']}/{ref['file_version_uid']}"
        status, text = cat.abs_get(url)
        if status != 200:
            raise ValueError(f"unreadable draft {key} graph")
        result[key + "_sha"] = sync.graph_sha(json.loads(text))
    return result


def matches(expected, uid, observed):
    return bool(
        expected.get("uid") == uid
        and observed.get("download_sha")
        and all(expected.get(k) == v for k, v in observed.items())
    )


class PRSync(sync.Syncer):
    """Use the current editable graph pair, including unpublished changes."""

    def _remote_graph_drift(self, stem, uid, doc):
        observed = fingerprints(self.cat, doc)
        self.observed = observed
        if matches(self.hash_baseline.get(stem, {}), uid, observed):
            return None
        return "missing baseline or changed CCC graphs"


def sync_one(writer, stem, previous, pr, graph, cover, created_here):
    writer.observed = {}
    writer.mode = "push" if stem in writer.template_map else "create"
    writer.refresh_covers = bool(cover)
    writer.changed_graphs = {stem} if graph else set()
    writer.no_graph = False
    writer.no_media = False
    saved = previous.get("synced", {})
    if writer.mode == "push":
        uid = writer.template_map[stem]["uid"]
        _, _, doc = writer.resolve_mapped(stem)
        owner = doc.get("change_id") or ""
        observed = fingerprints(writer.cat, doc)
        # Only a receipt for this exact server revision may authorize a follow-up.
        if (
            saved.get("revision") == doc.get("expected_revision_uid")
            and saved.get("change_id") == owner
            and owner.startswith(f"ci-ccc-pr-{pr}-")
            and matches(saved, uid, observed)
        ):
            writer.hash_baseline[stem] = saved
        elif (
            created_here
            or (owner and not sync.is_our_change_id(owner))
            or (
                owner.startswith("ci-ccc-pr-")
                and not owner.startswith(f"ci-ccc-pr-{pr}-")
                and saved.get("change_id") != owner
            )
        ):
            return {
                "status": "skipped",
                "uid": uid,
                "reason": "unconfirmed draft owner",
                "observed": observed,
            }
        if not matches(writer.hash_baseline.get(stem, {}), uid, observed):
            return {
                "status": "skipped",
                "uid": uid,
                "reason": "CCC graph drift",
                "observed": observed,
            }
        if cover and matches(saved, uid, observed) and saved.get("covers") == cover:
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
    plan = writer.plan(stem)
    if plan.get("status"):
        if writer.observed:
            plan["observed"] = writer.observed
        return plan
    if writer.mode == "push" and plan["doc"].get("expected_revision_uid") != doc.get(
        "expected_revision_uid"
    ):
        return {"status": "conflict", "reason": "draft changed during planning"}
    if (writer.mode == "create" or plan["replace_graph"]) and not plan.get("api_path"):
        return {"status": "failed", "reason": "conversion failed"}
    result = writer.commit(plan)
    if result["status"] in ("created", "updated"):
        uid = result["uid"]
        response = writer.cat.draft_record(uid)
        after = response.get("data") or response
        if after.get("change_id") != writer.change_id or after.get("template_name") != stem:
            raise ValueError("draft changed after save")
        hashes = fingerprints(writer.cat, after)
        if not hashes.get("download_sha"):
            raise ValueError("saved workflow has no downloadable graph")
        if writer.mode == "push" and not plan["replace_graph"] and hashes != observed:
            raise ValueError("graph changed during metadata save")
        if writer.mode == "create" or plan["replace_graph"]:
            for field, path in (("api_sha", plan["api_path"]), ("download_sha", plan["ui"])):
                if hashes[field] != sync.graph_sha(json.loads(path.read_text())):
                    raise ValueError("saved graph does not match uploaded content")
        result["synced"] = dict(
            hashes,
            uid=uid,
            change_id=writer.change_id,
            revision=after["expected_revision_uid"],
            covers=cover,
        )
    return result


def record(previous, result):
    """Keep observations separate from the last verified save, even on repeated skips."""
    entry = dict(previous)
    status = result["status"]
    if status == "unchanged":
        entry.pop("skipped", None)
    elif status in ("created", "updated"):
        entry = {"synced": result["synced"]}
    elif status in ("skipped", "conflict"):
        entry["skipped"] = {"uid": result.get("uid"), **result.get("observed", {})}
    return entry


def run(args, repo):
    merge = git("merge-base", args.base, args.head).decode().strip()
    stems, graphs, covers, existing = prepare(repo, merge, args.head)
    if not stems:
        print("No workflow or metadata changes")
        return 0
    ledger = read_json(args.base, cli.MAP_REL)
    head_map = read_json(args.head, cli.MAP_REL)
    baseline = read_json(args.base, cli.HASHES_REL)
    trusted = read_json(args.base, STATE, {})
    state = read_json(args.head, STATE, {})
    original = json.dumps(state, sort_keys=True)
    sync.common.validate_ledger(head_map)
    # New mappings in the PR are candidates only. Require server confirmation before use.
    added = set()
    for stem in stems:
        if not STEM.fullmatch(stem):
            raise ValueError("invalid template name")
        if stem in ledger and ledger[stem] != head_map.get(stem):
            raise ValueError(f"ledger change requires separate review: {stem}")
        if stem not in ledger and stem in head_map:
            uid = head_map[stem]["uid"]
            if not re.fullmatch(r"[0-9a-f-]{36}", uid):
                raise ValueError("invalid record uid")
            ledger[stem] = {"uid": uid}
            added.add(stem)
        saved = trusted.get(stem, {}).get("synced")
        if saved and saved["uid"] == ledger.get(stem, {}).get("uid"):
            baseline[stem] = saved

    key = os.environ.get("CCC_API_KEY")
    if not key:
        raise SystemExit("CCC_API_KEY is required")
    cat = sync.Catalog("https://cloud.comfy.org", key, dry_run=args.dry_run)
    if not cat.authoring().get("can_edit"):
        raise SystemExit("CCC key cannot edit drafts")
    writer = PRSync(
        repo,
        cat,
        f"ci-ccc-pr-{args.pr}-{args.head[:12]}",
        args.dry_run,
        ledger,
        hash_baseline=baseline,
    )
    failed = False
    mapped = False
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
                    writer, stem, state.get(stem, {}), args.pr, stem in graphs, cover, stem in added
                )
            if result["status"] == "created":
                head_map[stem] = {"uid": result["uid"], "slug": result["slug"]}
                mapped = True
            entry = record(state.get(stem, {}), result)
            if entry:
                state[stem] = entry
            else:
                state.pop(stem, None)
        except (Exception, SystemExit) as exc:
            result = {"status": "failed", "reason": str(exc)[:240]}
        status = result["status"]
        failed |= status in ("failed", "conflict", "skipped")
        summary.append(f"- `{stem}` — {status}")
        print(stem, status, result.get("reason", ""))
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as out:
            print("## CCC drafts", *summary, sep="\n", file=out)
    if not args.dry_run:
        if mapped:
            sync.common.validate_ledger(head_map)
            save(OUTPUT / cli.MAP_REL, head_map)
        if json.dumps(state, sort_keys=True) != original:
            save(OUTPUT / STATE, state)
    return int(failed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--pr", type=int, required=True)
    parser.add_argument("--write", action="store_false", dest="dry_run")
    with tempfile.TemporaryDirectory() as tmp:
        raise SystemExit(run(parser.parse_args(), Path(tmp)))
