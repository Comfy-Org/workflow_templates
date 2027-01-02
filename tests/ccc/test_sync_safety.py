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
    writer.accept_remote_graph_change = True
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
    writer.template_map["a"]["synced"] = dict(old, uid="one")
    doc = writer.cat.draft_record.return_value
    version = doc["workflow_versions"][0]
    for key in ("api", "download"):
        version[key]["file_version_uid"] = key
    if foreign:
        doc["change_id"] = "another-editor"
    writer.cat.abs_get.return_value = (200, '{"nodes":[]}')
    result = writer.commit(writer.plan("a"))
    report = tmp_path / "report.json"
    cli.write_report(report, "test", [result], {})
    row = json.loads(report.read_text())["records"][0]
    assert row["status"] == "skipped"
    assert row["view"] == "draft"
    assert row["before"] == old
    sha = sync.graph_sha({"nodes": []})
    assert row["observed"] == {"download_sha": sha, "api_sha": sha}
    assert writer.template_map["a"]["synced"] == dict(old, uid="one")
    writer.cat.put.assert_not_called()
    writer.cat.create.assert_not_called()


def test_baseline_requires_same_uid():
    assert common.baseline_pair({"uid": "other", "api_sha": "abc"}, "one") is None
    assert common.baseline_pair(None, "one") is None


def test_local_push_records_only_verified_changes(repo, monkeypatch):
    path = repo / cli.MAP_REL
    old = dict(uid="one", download_sha="old", api_sha="old-api")
    row = {"uid": "one", "catalog_owned": ["tags"], "synced": old}
    path.write_text(json.dumps({"a": row}))
    pair = dict(download_sha="new", api_sha="new-api")
    result = dict(stem="a", uid="one", status="skipped", observed=pair)
    run = Mock(return_value=(1, [result], {}))
    monkeypatch.setattr(cli, "run_sync_to_ccc", run)
    args = ["--repo", str(repo), "push", "--changed-files", "templates/a.json"]
    assert cli.main(args) == 1
    assert cli.load_ledger(path)["a"] == row
    assert cli.main(args + ["--write"]) == 1
    skipped = cli.load_ledger(path)["a"]
    assert skipped["synced"] == old
    assert skipped["conflict"]["download_sha"] == "new"
    assert cli.main(args + ["--write"]) == 1
    assert cli.load_ledger(path)["a"] == skipped
    saved = dict(pair, uid="one", view="draft")
    run.return_value = (0, [dict(stem="a", uid="one", status="updated", synced=saved)], {})
    assert cli.main(args + ["--write"]) == 0
    assert cli.load_ledger(path)["a"] == dict(row, synced=saved)


def test_hash_review_refuses_moved_draft(repo, monkeypatch):
    import workflow_hashes

    path = repo / cli.MAP_REL
    row = {"uid": "one", "conflict": {"download_sha": "reviewed", "api_sha": None}}
    path.write_text(json.dumps({"a": row}))
    monkeypatch.setattr(common, "Client", Mock())
    pair = dict(uid="one", download_sha="moved", api_sha=None, view="draft")
    monkeypatch.setattr(workflow_hashes, "_remote_hashes", lambda *_: pair)
    args = ["--repo", str(repo), "hashes", "--write"]
    with pytest.raises(SystemExit):
        cli.main(args)
    assert cli.main(args + ["--stems", "a"]) == 1
    assert cli.load_ledger(path)["a"] == row
    pair["download_sha"] = "reviewed"
    assert cli.main(args + ["--stems", "a"]) == 0
    assert cli.load_ledger(path)["a"] == {"uid": "one", "synced": pair}


@pytest.mark.parametrize("moved", [False, True])
def test_metadata_receipt_requires_verified_draft_readback(writer, monkeypatch, moved):
    plan = writer.plan("a")
    pair = {"download_sha": "ui", "api_sha": "api"}
    plan["checked_graphs"] = pair
    draft = writer.cat.draft_record.return_value
    after = dict(draft, change_id=writer.change_id, expected_revision_uid="v2")
    writer.cat.draft_record.side_effect = [draft, draft, after]
    observed = dict(pair, api_sha="other") if moved else pair
    monkeypatch.setattr(common, "draft_fingerprints", lambda *_: observed)
    if moved:
        with pytest.raises(ValueError, match="graph changed during metadata save"):
            writer.commit(plan)
    else:
        result = writer.commit(plan)
        assert result["synced"] == dict(
            pair, uid="one", revision="v2", change_id=writer.change_id, view="draft"
        )


@pytest.mark.parametrize("raw", [
    '{"a":{"uid":"one"},"a":{"uid":"two"}}',
    '{"a":{"uid":"one","uid":"two"}}',
    '{"a":{"uid":"one"},"A":{"uid":"two"}}',
    '{"a":{"uid":"one"},"b":{"uid":"ONE"}}',
    '{"a":{"uid":"one","synced":{"uid":"two"}}}',
    '{"a":{"uid":"00000000-0000-0000-0000-000000000001"},'
    '"b":{"uid":"00000000000000000000000000000001"}}',
])
def test_ambiguous_map_rejected_before_sync(repo, raw):
    path = repo / cli.MAP_REL
    path.write_text(raw)
    with pytest.raises(ValueError):
        cli.load_ledger(path)


def test_ambiguous_remote_name_blocks_auto_binding_and_creation():
    cat = Mock()
    cat.live.return_value = [
        {"uid": uid, "data": {"template_name": "a"}} for uid in ("one", "two", "three")
    ]
    _, by_uid, by_name = cli.live_index(cat)
    assert by_name == {"a": {}}
    assert cli.stems_without_record({"a": {}}, {}, by_uid, by_name) == []


@pytest.mark.parametrize("uid", [None, "different"])
def test_mapped_identity_required_before_writing(writer, uid):
    writer.cat.draft_record.return_value["uid"] = uid
    assert writer.commit(writer.plan("a"))["status"] == "failed"
    writer.cat.put.assert_not_called()
    writer.cat.upload.assert_not_called()


def test_secondary_uid_never_becomes_a_write_target(writer):
    mapping = {"uid": "one", "same_name_records": [{"uid": "two"}]}
    for other in ({"uid": "TWO"}, {"uid": "three", "same_name_records": [{"uid": "two"}]}):
        with pytest.raises(ValueError, match="duplicate CCC uid"):
            common.validate_ledger({"a": mapping, "b": other})
    with pytest.raises(ValueError, match="duplicate CCC uid"):
        common.validate_ledger({"a": dict(mapping, uid="two")})
    writer.template_map = {"a": mapping}
    writer.reserved = common.reserved_uids(writer.template_map)
    writer.plan("a")
    writer.cat.draft_record.assert_called_once_with("one")
    writer.find_record = Mock(return_value=("draft", "two", {}, "adopted-legacy"))
    assert writer.commit(writer.plan("a"))["status"] == "conflict"
    writer.cat.put.assert_not_called()
    writer.cat.upload.assert_not_called()


def test_secondary_survives_graph_update():
    row = {"uid": "one", "same_name_records": [{"uid": "two", "slug": "old"}]}
    result = common.record(row, {"status": "updated", "synced": {"uid": "one"}})
    assert result["same_name_records"] == [{"uid": "two", "slug": "old"}]


def test_wrong_record_type_cannot_be_updated(writer):
    writer.cat.draft_record.return_value["type"] = "model"
    result = writer.commit(writer.plan("a"))
    assert result["status"] == "failed"
    assert "not a workflow" in result["reason"]
    writer.cat.put.assert_not_called()


def test_reviewed_primary_has_the_earliest_publication():
    from datetime import datetime

    ledger = cli.load_ledger(ROOT / cli.MAP_REL)
    for row in ledger.values():
        for secondary in row.get("same_name_records", []):
            assert datetime.fromisoformat(row["first_published_at"]) <= datetime.fromisoformat(
                secondary["first_published_at"]
            )
            assert secondary["graph_match_at_review"] in {"both", "ui_only", "api_only", "neither"}
            assert row["synced"]["uid"] == row["uid"]


def test_preserve_catalog_fields_and_copy(writer):
    writer.owned["a"] = {"works_on_cloud", "include_on_distributions"}
    draft = writer.cat.draft_record.return_value
    draft.update(works_on_cloud=False, include_on_distributions=["local"])
    fields = writer.plan("a")["fields"]
    assert "works_on_cloud" not in fields
    assert "cloud_templates" not in fields["available_surfaces"]
    draft["long_description"] = "x" * (sync.MAX_LONG_DESCRIPTION + 1)
    assert writer.commit(writer.plan("a"))["status"] == "skipped"
    writer.cat.put.assert_not_called()


@pytest.mark.parametrize("same", [True, False])
def test_fill_missing_api_requires_matching_ui_and_new_receipt(writer, monkeypatch, same):
    writer.no_graph = False
    writer.changed_graphs.clear()
    writer.object_info = Mock(return_value={})
    draft = writer.cat.draft_record.return_value
    del draft["workflow_versions"][0]["api"]
    ui_sha = common.graph_sha({}) if same else "other"
    before = dict(download_sha=ui_sha, api_sha=None)
    after = dict(download_sha=ui_sha, api_sha=common.graph_sha({"node": 1}))
    writer.template_map["a"]["synced"] = dict(before, uid="one")
    api = writer.repo / "converted.json"
    api.write_text('{"node":1}')
    monkeypatch.setattr(sync, "convert_to_api", lambda *_: api)
    monkeypatch.setattr(common, "draft_fingerprints", Mock(side_effect=[before, after]))
    plan = writer.plan("a")
    if not same:
        assert plan["status"] == "skipped"
        writer.cat.upload.assert_not_called()
        return
    saved = dict(draft, change_id=writer.change_id, expected_revision_uid="v2")
    writer.cat.draft_record.side_effect = [draft, draft, saved]
    writer.cat.upload.return_value = dict(uid="api", revision_uid="v2", name="workflow")
    result = writer.commit(plan)
    assert result["synced"]["api_sha"] == after["api_sha"]
    assert result["synced"]["download_sha"] == ui_sha
    writer.cat.upload.assert_called_once()
    writer.cat.replace_media.assert_not_called()


@pytest.mark.parametrize("held", [False, True])
def test_sample_ownership(writer, held):
    writer.no_samples = False
    writer.index["a"]["io"] = {"inputs": [{"file": "photo.png"}]}
    if held:
        writer.owned["a"] = {"attachments"}
    writer.sample_input_file = Mock(return_value=writer.repo / "templates/a.json")
    writer.cat.upload.return_value = dict(uid="asset", revision_uid="v", name="photo.png")
    assert writer.commit(writer.plan("a"))["status"] == "updated"
    assert writer.cat.upload.called == (not held)
    assert ("attachments" in writer.cat.put.call_args.args[1]) == (not held)


def test_ambiguous_renamed_identity_requires_review(writer):
    writer.cat.live_workflows.return_value = [
        {"uid": uid, "data": {"template_name": "a"}} for uid in ("one", "two")
    ]
    writer.cat.draft_rows.return_value = []
    with pytest.raises(ValueError, match="multiple"):
        writer.find_by_template_name("a", {"title": "Renamed"})


def test_failed_search_and_stale_writes_stop(monkeypatch):
    cat = sync.Catalog("https://example.invalid", "dummy")
    request = Mock(return_value=Mock(status_code=409, text="changed"))
    monkeypatch.setattr(cat.s, "request", request)
    with pytest.raises(SystemExit):
        cat.call("PUT", "/draft/items/a")
    request.assert_called_once()
    with pytest.raises(SystemExit):
        cat.draft_search("a")


def test_delegate_uses_absolute_paths(repo, monkeypatch):
    monkeypatch.chdir(repo.parent)
    run = Mock(return_value=0)
    monkeypatch.setattr(sync, "main", run)
    rel = Path(repo.name)
    cli.run_sync_to_ccc(stems=["a"], write=False, jobs=1, change_id="test", mode="push",
                        repo=rel, map_path=rel / cli.MAP_REL, records_path=rel / cli.RECORDS_REL)
    argv = run.call_args.args[0]
    assert argv[argv.index("--map") + 1] == str(repo / cli.MAP_REL)
    assert argv[argv.index("--records") + 1] == str(repo / cli.RECORDS_REL)
