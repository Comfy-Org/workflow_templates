"""Offline regression tests for the local CCC writer."""

import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/ccc"))
import ccc_common as common  # noqa: E402
import ccc_sync as cli  # noqa: E402
import sync_to_ccc as sync  # noqa: E402


@pytest.fixture
def repo(tmp_path):
    directory = tmp_path / "templates"
    directory.mkdir()
    (directory / "index.json").write_text(
        json.dumps([{"title": "Images", "templates": [{"name": "a", "title": "New title"}]}])
    )
    (directory / "a.json").write_text("{}")
    ledger = tmp_path / cli.MAP_REL
    ledger.parent.mkdir(parents=True)
    ledger.write_text(json.dumps({"a": {"uid": "one", "slug": "same"}}))
    return tmp_path


@pytest.fixture
def writer(repo):
    cat = Mock()
    cat.draft_record.return_value = {
        "template_name": "a",
        "uid": "one",
        "title": "Old title",
        "slug": "same",
        "expected_draft_rev": "r1",
        "expected_revision_uid": "v1",
        "workflow_versions": [
            {
                "name": "V1",
                "download": {"src": "r2", "id": "ui"},
                "api": {"src": "r2", "id": "api"},
                "extra": "preserve",
            }
        ],
    }
    cat.state.return_value = {"draft_rev": "r2"}
    return sync.Syncer(
        repo,
        cat,
        "ccc-test",
        False,
        cli.load_ledger(repo / cli.MAP_REL),
        mode="push",
        no_graph=True,
        no_media=True,
        changed_graphs={"a"},
    )


def test_unique_ledger():
    common.validate_ledger(cli.load_ledger(ROOT / cli.MAP_REL))
    with pytest.raises(ValueError, match="duplicate"):
        common.validate_ledger({"a": {"uid": "one"}, "b": {"uid": "one"}})


def test_no_graph_preserves_entire_version(writer):
    plan = writer.plan("a")
    assert writer.commit(plan)["status"] == "updated"
    writer.cat.replace_media.assert_not_called()
    writer.cat.upload.assert_not_called()
    draft = writer.cat.draft_record.return_value
    assert writer.cat.put.call_args.args[1]["workflow_versions"] == draft["workflow_versions"]


def test_wrong_owner(writer):
    writer.cat.draft_record.return_value["template_name"] = "b"
    assert writer.plan("a")["status"] == "conflict"
    writer.cat.draft_record.assert_called_once_with("one")


def test_push_cannot_create(writer):
    writer.template_map.clear()
    assert writer.commit(writer.plan("a"))["status"] == "conflict"
    writer.cat.create.assert_not_called()


@pytest.mark.parametrize("key", ["expected_revision_uid", "change_id"])
@pytest.mark.parametrize("during_upload", [False, True])
def test_concurrent_edit(writer, key, during_upload):
    plan = writer.plan("a")
    draft = writer.cat.draft_record.return_value
    edited = {**draft, key: "other"}
    writer.cat.draft_record.side_effect = [draft, edited] if during_upload else [edited]
    with pytest.raises(ValueError, match="changed since planning"):
        writer.commit(plan)
    writer.cat.put.assert_not_called()
    writer.cat.upload.assert_not_called()


def test_preview_error_is_failure(writer):
    writer.cat.preview_ok.return_value = False
    result = writer.commit(writer.plan("a"))
    assert result["status"] == "failed"
    assert len(result["bad_refs"]) == 2


@pytest.mark.parametrize("dry_run", [False, True])
def test_missing_cover_before_create(repo, dry_run):
    cat = Mock()
    writer = sync.Syncer(repo, cat, "ccc-test", dry_run, mode="create", no_graph=True)
    writer.find_record = Mock(return_value=(None, None, None, None))
    writer.live_clash = Mock(return_value=[])
    result = writer.commit(writer.plan("a"))
    assert result["status"] == "failed" and "missing cover" in result["reason"]
    cat.create.assert_not_called()


def test_api_conversion_failure(writer, monkeypatch):
    writer.no_graph = False
    writer.object_info = Mock(return_value={})
    writer._remote_graph_drift = Mock(return_value=None)
    monkeypatch.setattr(sync, "convert_to_api", lambda *_: None)
    assert writer.plan("a")["status"] == "failed"


def test_missing_key(repo, monkeypatch):
    monkeypatch.delenv("CCC_API_KEY", raising=False)
    assert cli.main(["--repo", str(repo), "push", "--stems", "a", "--write"]) == 2


def test_scope_excludes_unmapped(repo, monkeypatch):
    run = Mock(return_value=(0, [{"stem": "a", "status": "unchanged"}], {}))
    monkeypatch.setattr(cli, "run_sync_to_ccc", run)
    assert (
        cli.main(
            ["--repo", str(repo), "push", "--changed-files", "templates/a.json", "templates/b.json"]
        )
        == 1
    )
    assert run.call_args.kwargs["changed_files"] == ["templates/a.json"]
    assert run.call_args.kwargs["stems"] == ["a"]


def test_index_only_change_does_not_replace_graph(repo):
    def git(*args):
        subprocess.run(["git", *args], cwd=repo, check=True)

    git("init", "-q")
    git("add", "templates")
    git(
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.org",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "-qm",
        "base",
    )
    index = repo / "templates/index.json"
    index.write_text(index.read_text().replace("New title", "Updated"))
    assert cli.changed_scope(repo, [], "HEAD") == ([], ["a"])
    assert cli.changed_scope(repo, ["templates/index.json"], "HEAD") == ([], ["a"])


@pytest.mark.parametrize("foreign", [True, False])
def test_graph_skip_report(writer, tmp_path, foreign):
    writer.no_graph = False
    old = {"download_sha": "a" * 64, "api_sha": "b" * 64}
    writer.hash_baseline = {"a": dict(old, uid="one")}
    doc = writer.cat.draft_record.return_value
    version = doc["workflow_versions"][0]
    for key in ("api", "download"):
        version[key]["file_version_uid"] = key
    if foreign:
        doc["change_id"] = "another-editor"
        writer.cat.abs_get.return_value = (200, '{"nodes":[]}')
    else:
        writer.cat.live_record.return_value = doc
        writer.cat.media.return_value = {"nodes": []}
    result = writer.commit(writer.plan("a"))
    report = tmp_path / "report.json"
    cli.write_report(report, "test", [result], {})
    row = json.loads(report.read_text())["records"][0]
    assert row["status"] == "skipped"
    assert row["view"] == ("draft" if foreign else "live")
    assert row["before"] == old
    sha = sync.graph_sha({"nodes": []})
    assert row["observed"] == {"download_sha": sha, "api_sha": sha}
    assert writer.hash_baseline["a"] == dict(old, uid="one")
    writer.cat.put.assert_not_called()
    writer.cat.create.assert_not_called()


def test_baseline_requires_same_uid():
    assert sync.baseline_pair({"uid": "other", "api_sha": "abc"}, "one") is None
    assert sync.baseline_pair(None, "one") is None
