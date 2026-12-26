"""PR input, drift and writeback tests. No external API calls."""

import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts/ccc"))
import pr_sync as pr  # noqa: E402


def test_only_content_edits_select_templates():
    before = {"a": {"usage": 10, "title": "A"}, "b": {"title": "B"}}
    after = {"a": {"usage": 11, "title": "A"}, "b": {"title": "New"}}
    assert list(pr.cli.index_changes(before, after)) == ["b"]


def test_observations_never_approve_drift():
    verified = {"uid": "one", "download_sha": "old", "api_sha": "api"}
    changed = {"download_sha": "new", "api_sha": "api"}
    skipped = {"status": "skipped", "uid": "one", "observed": changed}
    state = pr.record({"synced": verified}, skipped)
    assert state["conflict"]["download_sha"] == "new"
    assert not pr.matches(state["synced"], "one", changed)
    assert pr.record(state, skipped) == state
    assert pr.record(state, {"status": "failed"}) == state
    assert "synced" not in pr.record({}, skipped)
    assert "conflict" not in pr.record(state, {"status": "updated", "synced": verified})


@pytest.mark.parametrize("prefix", ["", "/api/v1/catalog"])
def test_read_draft_graphs(prefix):
    cat = Mock(base="https://example.invalid" + prefix)
    cat.abs_get.return_value = 200, '{"nodes": []}'
    doc = {
        "expected_draft_rev": "r",
        "workflow_versions": [{"download": {"id": "ui", "file_version_uid": "v"}}],
    }
    hashed = pr.fingerprints(cat, doc)
    cat.abs_get.assert_called_once_with("https://example.invalid/api/v1/catalog/preview-media/r/ui/v")
    assert hashed == {"api_sha": None, "download_sha": pr.sync.graph_sha({"nodes": []})}
    cat.abs_get.return_value = 404, ""
    with pytest.raises(ValueError):
        pr.fingerprints(cat, doc)


@pytest.fixture
def branch(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def git(*args):
        return subprocess.check_output(["git", *args], text=True).strip()

    git("init", "-q")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.org")
    git("config", "commit.gpgsign", "false")
    base_pair = {"uid": "one", "download_sha": "base", "api_sha": None}
    pr.save(pr.cli.MAP_REL, {"a": {"uid": "one", "synced": base_pair}})
    pr.save(Path("templates/index.json"), [{"templates": [{"name": "a", "title": "One"}]}])
    pr.save(Path("templates/a.json"), {"nodes": []})
    git("add", ".")
    git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    pr.save(Path("templates/a.json"), {"nodes": [1]})
    Path("scripts/ccc/untrusted.py").write_text("raise Exception()")
    git("add", ".")
    git("commit", "-qm", "head")
    head = git("rev-parse", "HEAD")
    (tmp_path / "data").mkdir()
    return git, base, head, tmp_path / "data"


def test_data_only(branch):
    git, base, head, repo = branch
    assert pr.prepare(repo, base, head) == ({"a"}, {"a"}, set(), {"a"}, set())
    assert not (repo / "scripts").exists()
    Path("templates/a.json").unlink()
    Path("templates/a.json").symlink_to("../scripts/ccc/untrusted.py")
    git("commit", "-qam", "symlink")
    with pytest.raises(ValueError, match="regular"):
        pr.prepare(repo, base, "HEAD")


def test_skipped_hash_round_trip(branch, monkeypatch):
    git, base, head, repo = branch
    args = pr.argparse.Namespace(base=base, head=head, pr=12, dry_run=False)
    monkeypatch.setenv("CCC_API_KEY", "mock")
    cat = Mock()
    cat.authoring.return_value = {"can_edit": True}
    cat.draft_record.return_value = {"uid": "one", "template_name": "a"}
    monkeypatch.setattr(pr.sync, "Catalog", lambda *a, **kw: cat)
    monkeypatch.setattr(pr, "fingerprints", lambda *_: {"download_sha": "new", "api_sha": None})
    assert pr.run(args, repo) == 1
    output = pr.OUTPUT / pr.cli.MAP_REL
    state = json.loads(output.read_text())
    assert state["a"] == {
        "uid": "one",
        "synced": {"uid": "one", "download_sha": "base", "api_sha": None},
        "conflict": {"reason": "CCC graph drift", "download_sha": "new", "api_sha": None},
    }
    output.rename(pr.cli.MAP_REL)
    git("add", str(pr.cli.MAP_REL))
    git("commit", "-qm", "bot")
    args.head = git("rev-parse", "HEAD")
    assert pr.run(args, repo) == 1
    assert not output.exists()
    cat.put.assert_not_called()
    cat.create.assert_not_called()
    cat.replace_media.assert_not_called()


def test_successful_creation_records_identity(branch, monkeypatch):
    git, base, head, repo = branch
    pr.save(Path("templates/index.json"), [{"templates": [{"name": "new", "title": "New"}]}])
    pr.save(Path("templates/new.json"), {})
    git("add", "templates")
    git("commit", "-qm", "new")
    args = pr.argparse.Namespace(base=base, head=git("rev-parse", "HEAD"), pr=12, dry_run=False)
    monkeypatch.setenv("CCC_API_KEY", "mock")
    cat = Mock()
    cat.authoring.return_value = {"can_edit": True}
    monkeypatch.setattr(pr.sync, "Catalog", lambda *a, **kw: cat)
    result = {
        "status": "created",
        "uid": "two",
        "slug": "new",
        "synced": {"uid": "two", "download_sha": "ok"},
    }
    monkeypatch.setattr(pr, "sync_one", lambda *_: result)
    assert pr.run(args, repo) == 0
    assert json.loads((pr.OUTPUT / pr.cli.MAP_REL).read_text())["new"]["synced"] == result["synced"]
    assert json.loads((pr.OUTPUT / pr.cli.MAP_REL).read_text())["new"]["uid"] == "two"


@pytest.mark.parametrize("revision, expected", [("v1", "unchanged"), ("v2", "skipped")])
def test_follow_up_requires_matching_draft_revision(monkeypatch, revision, expected):
    hashes = {"download_sha": "ui", "api_sha": "api"}
    saved = dict(hashes, uid="one", revision="v1", change_id="ci-ccc-pr-42-abc")
    writer = Mock(template_map={"a": {"uid": "one"}}, no_graph=False)
    doc = {"expected_revision_uid": revision, "change_id": saved["change_id"]}
    writer.resolve_mapped.return_value = ("draft", "one", doc)
    writer.plan.return_value = {"doc": doc, "replace_graph": False}
    writer.commit.return_value = {"status": "unchanged"}
    monkeypatch.setattr(pr, "fingerprints", lambda *_: hashes)
    result = pr.sync_one(writer, "a", {"synced": saved}, 42, False, None, True)
    assert result["status"] == expected
    if expected == "skipped":
        writer.commit.assert_not_called()
    else:
        assert writer.no_graph
        writer.commit.assert_called_once()


@pytest.mark.parametrize("remote, api, blocked", [(1, 1, False), (2, 1, True), (1, 2, True)])
def test_only_upstream_edits_block_graph_push(tmp_path, monkeypatch, remote, api, blocked):
    (tmp_path / "templates").mkdir()
    (tmp_path / "templates/a.json").write_text('{"nodes": [2]}')
    sha = pr.sync.graph_sha
    base = dict(uid="one", download_sha=sha({"nodes": [1]}), api_sha=sha({"prompt": 1}))
    current = dict(download_sha=sha({"nodes": [remote]}), api_sha=sha({"prompt": api}))
    writer = Mock(repo=tmp_path, template_map={"a": {"uid": "one", "synced": base}})
    writer.resolve_mapped.return_value = ("draft", "one", {"expected_revision_uid": "v1"})
    writer.plan.return_value = {"status": "ready"}
    monkeypatch.setattr(pr, "fingerprints", lambda *_: current)
    # A proposed hash in a PR cannot grant permission, even if it matches the draft.
    proposed = {"synced": dict(current, uid="one")}
    result = pr.sync_one(writer, "a", proposed, 42, True, None, False)
    assert result["status"] == ("skipped" if blocked else "ready")
    assert writer.plan.called == (not blocked)
    if not blocked:
        assert writer.changed_graphs == {"a"}


def test_input_metadata_only(monkeypatch):
    pair = dict(download_sha="ui", api_sha="api")
    writer = Mock(template_map={"a": {"uid": "one", "synced": dict(pair, uid="one")}})
    writer.resolve_mapped.return_value = ("draft", "one", {})
    writer.plan.return_value = {"doc": {}}
    writer.commit.return_value = {"status": "updated"}
    monkeypatch.setattr(pr, "fingerprints", lambda *_: pair)
    pr.sync_one(writer, "a", {}, 42, False, None, False, inputs_changed=True)
    assert writer.no_graph and writer.no_media and not writer.no_samples
