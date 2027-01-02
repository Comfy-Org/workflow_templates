"""Offline checks for the read-only tools and optional draft backfills."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts/ccc"))
import audit_map
import backfill_categories as categories
import backfill_page_layer as page
import ccc_common as common
import graphs
import mirror
import snapshot_fields as snapshots
import sync_translations as translations


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    client = Mock(base="https://example.invalid")
    monkeypatch.setattr(common, "Client", lambda: client)
    ledger = Path("scripts/ccc/template-map.json")
    ledger.parent.mkdir(parents=True)
    ledger.write_text(
        json.dumps(
            {
                "a": {"uid": "one", "catalog_owned": ["graph"], "synced": {"uid": "one"}},
                "b": {"uid": "two", "same_name_records": [{"uid": "secondary"}]},
                "c": {"uid": "three", "catalog_owned": ["attachments"]},
            }
        )
    )
    Path("templates").mkdir()
    Path("templates/index.json").write_text('[{"templates":[{"name":"a","title":"A"}]}]')
    return client


def test_local_converter_has_no_catalog_headers(catalog, tmp_path, monkeypatch):
    catalog.root = catalog.base
    catalog.abs_get.return_value = 200, "bad response"
    get = Mock(return_value=Mock(status_code=200, text='{"LoadImage":{"input":{}}}'))
    monkeypatch.setattr(common.requests, "get", get)
    monkeypatch.setenv("COMFYUI_URL", "http://localhost:8188")
    assert common.object_info(catalog, tmp_path) == {"LoadImage": {"input": {}}}
    catalog.abs_get.assert_called_once_with(catalog.base + "/api/object_info")
    get.assert_called_once_with("http://localhost:8188/api/object_info", timeout=(5, 60))
    assert common.title_version("Flux 2.5") > common.title_version("Flux 2.1")
    assert common.title_version("Model v4") == (4,)


def test_partial_audit_reads_committed_ledger(catalog, monkeypatch):
    catalog.live.return_value = [{"uid": "one", "slug": "old", "data": {"template_name": "a"}}]
    monkeypatch.setattr(common, "object_info", lambda *_: {})
    monkeypatch.setattr(common, "ui_to_api", lambda *a, **kw: {"1": {"class_type": "SaveImage"}})
    monkeypatch.setattr(sys, "argv", ["audit", "--stems", "a", "--out", "new/map.json"])
    assert audit_map.main() == 0
    old = json.loads(Path("scripts/ccc/template-map.json").read_text())
    result = json.loads(Path("new/map.json").read_text())
    for stem in old:
        assert old[stem].items() <= result[stem].items()


def test_snapshot_missing_and_mode(catalog):
    args = ["--out", "snapshot.json", "--stems", "a"]
    path = Path("snapshot.json")
    catalog.get.return_value = {"title": "A"}
    assert snapshots.main(args) == 0
    original = path.read_bytes()
    assert snapshots.main([*args, "--draft"]) == 1
    catalog.get.side_effect = common.CatalogError("GET", "/404", 403)
    assert snapshots.main(args) == 1
    assert path.read_bytes() == original
    catalog.get.side_effect = common.CatalogError("GET", "/one", 404)
    assert snapshots.main(args) == 0
    assert snapshots.main([*args[:-1], "b"]) == 0
    assert json.loads(path.read_text())["_source"]["missing"] == ["a", "b"]
    catalog.get.side_effect = None
    assert snapshots.main(args) == 0
    assert json.loads(path.read_text())["_source"]["missing"] == ["b"]


def test_graph_failure_keeps_other_results(catalog, monkeypatch):
    catalog.live.return_value = [{"uid": "one"}]
    catalog.record.return_value = {
        "template_name": "a",
        "workflow_versions": [{"download": {"id": "ui"}, "api": {"id": "api"}}],
    }
    catalog.media.side_effect = [TimeoutError(), {"nodes": []}]
    monkeypatch.setattr(sys, "argv", ["graphs"])
    assert graphs.main() == 1
    row = json.loads(Path("_graphs/map.json").read_text())["a"]
    assert row["api_sha"] is None and row["ui_sha"]


def test_mirror_diff_and_retirement(catalog, tmp_path, monkeypatch):
    graph = {"nodes": [{"id": 1, "type": "A"}], "links": []}
    fingerprint = mirror.semantic_ui(graph)["hash"]
    assert mirror.semantic_ui(dict(graph, links=[[1, 2, 3]]))["hash"] != fingerprint
    assert (
        mirror.semantic_ui(dict(graph, definitions={"subgraphs": [graph]}))["hash"] != fingerprint
    )
    args = SimpleNamespace(stems=[], limit=0, jobs=1, report_limit=10)
    catalog.live.return_value = [{"uid": "one"}]
    catalog.record.return_value = {
        "slug": "a",
        "uid": "one",
        "title": "Previous",
        "workflow_versions": [{"download": {"id": "ui"}}],
    }
    catalog.media.return_value = graph
    assert mirror.pull(args, tmp_path) == 0
    Path("_mirror/map.json").write_text('{"templates":{"a":{"slug":"a"}}}')
    monkeypatch.setattr(
        mirror,
        "repo_graphs",
        lambda _: {
            "a": {"entry": {"title": "New"}, "graph": {"canonical": mirror.canonical(graph)}}
        },
    )
    assert mirror.diff(args, tmp_path) == 0
    assert "in-sync) — title" in Path("_mirror/REPORT.md").read_text()
    catalog.live.return_value = []
    args.limit = 1
    assert mirror.pull(args, tmp_path) == 0 and mirror.record_meta(tmp_path)
    args.limit = 0
    assert mirror.pull(args, tmp_path) == 0 and not mirror.record_meta(tmp_path)


def response(data, status=200):
    r = Mock(status_code=status)
    r.json.return_value = data
    return r


def test_pending_translations(catalog, monkeypatch):
    monkeypatch.setattr(translations, "KEY", "dummy")
    monkeypatch.setattr(translations, "session", lambda: catalog)
    monkeypatch.setattr(
        translations, "load_repo_translations", lambda *_: {"ja": {"a": {"title": "A"}}}
    )
    catalog.get.side_effect = [
        response({}),
        response({"uid": "one", "translations": {"ja": {}}}),
        response({"data": {"translations": {}}}),
    ]
    assert translations.main(["--repo", ".", "--write", "--report", "out/tr", "--stems", "a"]) == 0
    assert json.loads(Path("out/tr").read_text())["status"] == "skip-pending"
    catalog.put.assert_not_called()


def test_category_retry_checks_revision(catalog, monkeypatch):
    monkeypatch.setattr(categories, "api", lambda: catalog)
    monkeypatch.setattr(categories.time, "sleep", lambda *_: None)
    monkeypatch.setattr(categories, "choose", lambda *_: ("test", [next(iter(categories.VALID))]))
    monkeypatch.setattr(
        sys, "argv", ["categories", "--report", "out/log", "--write", "--change-id", "ccc-test"]
    )
    catalog.get.side_effect = [
        response({"actor_uid": "me"}),
        response({"items": [{"uid": "one", "author_uid": "me"}]}),
        response({"expected_revision_uid": "v1"}),
        response({}),
        response({"state": {"draft_rev": "r1"}}),
        response({"expected_revision_uid": "v2"}),
    ]
    catalog.put.return_value = response({}, 409)
    assert categories.main() == 1
    catalog.put.assert_called_once()
    assert json.loads(Path("out/log").read_text())["status"] == "error"


def test_page_retry_stops_on_concurrent_edit(monkeypatch):
    monkeypatch.setattr(page, "state", lambda: {"draft_rev": "r"})
    monkeypatch.setattr(page, "draft_doc", lambda _: {"expected_revision_uid": "v2"})
    monkeypatch.setattr(page.time, "sleep", lambda *_: None)
    put = Mock(return_value=response({}, 409))
    monkeypatch.setattr(page.op, "put", put)
    with pytest.raises(ValueError, match="unchanged"):
        page.put_doc("one", {}, "v1")
    put.assert_called_once()


@pytest.mark.parametrize("mode", ["existing", "missing", "refresh", "examples"])
def test_page_dry_run(tmp_path, monkeypatch, mode):
    args = SimpleNamespace(write=False, change_id="test", refresh_api=mode == "refresh")
    monkeypatch.setattr(page, "KEY", "dummy")
    monkeypatch.setattr(page, "SCRATCH", tmp_path / "nested/work")
    monkeypatch.setattr(page, "ROOT", tmp_path)
    monkeypatch.setattr(page, "load_index", lambda: {"a": {"title": "A"}})
    monkeypatch.setattr(page, "load_oi", lambda: {})
    monkeypatch.setattr(page, "load_target_uids", lambda _: ["one"])
    version = {} if mode == "missing" else {"api": {"id": "api"}}
    draft = dict(
        template_name="a",
        workflow_versions=[version],
        works_on_cloud=True,
        available_surfaces=["cloud_templates"],
        outputs=[{"kind": "image"}],
    )
    monkeypatch.setattr(page, "draft_doc", lambda _: draft)
    api = {"1": {"class_type": "LoadImage", "inputs": {"image": "input.png"}}}
    monkeypatch.setattr(page, "outputs_from_api", lambda *_: [{"kind": "image"}])
    local, remote = Mock(return_value=api), Mock(return_value=api)
    monkeypatch.setattr(page, "template_api_graph", local)
    monkeypatch.setattr(page, "record_api_graph", remote)
    write = Mock(side_effect=AssertionError("unexpected remote mutation"))
    for name in ("upload_media", "replace_api_media", "put_doc"):
        monkeypatch.setattr(page, name, write)
    if mode == "examples":
        asset = tmp_path / "output/a.png"
        asset.parent.mkdir()
        asset.touch()
        monkeypatch.setattr(page, "repair_file_paths", lambda _: {})
        monkeypatch.setattr(page, "prepare_example_files", lambda *_: (asset, asset))
        assert page.cmd_examples(args) == 0
    else:
        assert page.cmd_forms(args) == 0
        assert remote.called == (mode == "existing")
    report = next(page.SCRATCH.glob("*.jsonl"))
    assert json.loads(report.read_text())["status"] == "dry"
    write.assert_not_called()
