"""Exercise CCC imports against a small, offline repository."""

import io
import json
import sys
from pathlib import Path
from unittest.mock import Mock
from uuid import UUID

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts/ccc"))
import ccc_sync as cli  # noqa: E402
import import_workflow as importer  # noqa: E402

UID = str(UUID(int=100))
GRAPH = {"nodes": [{"type": "LoadImage", "id": 4, "widgets_values": ["photo.png"]}]}


def ref(n):
    return {"id": str(UUID(int=n)), "file_version_uid": str(UUID(int=10 + n))}


@pytest.fixture
def repo(tmp_path, monkeypatch):
    for path, value in (
        (importer.INDEX, [{"title": "Image", "templates": []}]),
        (importer.BUNDLES, {"media-assets-04": []}),
        (cli.MAP_REL, {}),
        (cli.RECORDS_REL, {}),
        (Path("scripts/data/version_policy.json"), {"recommended_asset_bundle": "media-assets-04"}),
    ):
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(json.dumps(value))
    doc = dict(
        uid=UID,
        type="workflow",
        slug="new-image",
        title="New image",
        description="Example",
        min_comfyui_version="0.1.0",
        output_type="image",
        workflow_versions=[{"download": ref(1), "api": ref(2)}],
        thumbnail=ref(3),
        thumbnail_comparison=ref(4),
        attachments=[{"name": "input/photo.png", "file": ref(5)}],
        examples=[{"media": ref(6)}],
    )
    image = io.BytesIO()
    Image.new("RGB", (4, 4)).save(image, "PNG")
    responses = {1: json.dumps(GRAPH).encode(), 2: b'{"1":{}}'}

    def get(url, **kwargs):
        assert kwargs["allow_redirects"] is False
        item = UUID(url.split("/")[-2]).int
        return Mock(
            status_code=200,
            content=responses.get(item, image.getvalue()),
            headers={"Content-Type": "image/png"},
        )

    client = Mock(base="https://catalog.invalid")
    client.session.get.side_effect = get
    client.record.return_value = doc
    client.get.return_value = dict(doc, expected_draft_rev="version")
    client.live.return_value = [{"uid": UID, "data": doc}]
    monkeypatch.setattr(importer.common, "Client", lambda: client)
    monkeypatch.chdir(tmp_path)
    return client


def test_discover_and_preview(repo, capsys):
    assert cli.main(["pull", "--missing"]) == 0
    assert UID in capsys.readouterr().out
    repo.session.get.assert_not_called()
    assert cli.main(["pull", "--uid", UID]) == 0
    assert not Path("templates/new_image.json").exists()
    assert importer.read(cli.MAP_REL) == {}
    repo.get.assert_not_called()


def test_import_and_repeat(repo):
    args = ["pull", "--uid", UID, "--write"]
    assert cli.main(args) == 0
    assert importer.read(Path("templates/new_image.json")) == GRAPH
    assert importer.read(importer.BUNDLES)["media-assets-04"] == ["new_image"]
    assert importer.read(cli.MAP_REL)["new_image"]["uid"] == UID
    assert importer.read(cli.MAP_REL)["new_image"]["synced"]["download_sha"] == importer.sync.graph_sha(
        GRAPH
    )
    assert importer.read(cli.RECORDS_REL)["new_image"]["title"] == "New image"
    assert Path("input/photo.png").is_file()
    assert Path("output/new_image.png").is_file()
    assert Image.open("templates/new_image-1.webp").format == "WEBP"
    assert Image.open("templates/new_image-2.webp").format == "WEBP"
    assert cli.main(args) == 1
    assert len(importer.read(importer.INDEX)[0]["templates"]) == 1


def test_draft_opt_in(repo):
    assert cli.main(["pull", "--uid", UID, "--include-drafts"]) == 0
    repo.record.assert_not_called()
    repo.get.assert_called_once_with(f"/draft/items/{UID}")
    for call in repo.session.get.call_args_list:
        assert "/preview-media/version/" in call.args[0]


def test_legacy_file(repo):
    doc = repo.record.return_value
    del doc["workflow_versions"]
    doc["workflow_files"] = [{"file": {"id": ref(1)["id"]}}]
    doc["website_media"] = {
        "$.workflow_files[0].file": f"/catalog-media/{ref(1)['id']}/{ref(1)['file_version_uid']}"
    }
    assert cli.main(["pull", "--uid", UID]) == 0


@pytest.mark.parametrize("bad", ["collision", "unsafe", "unavailable", "duplicate", "missing"])
def test_refuse_partial_import(repo, bad):
    doc = repo.record.return_value
    if bad == "collision":
        Path("input").mkdir()
        Path("input/photo.png").write_bytes(b"original")
    elif bad == "unsafe":
        doc["attachments"][0]["name"] = "input/../outside.png"
    elif bad == "unavailable":
        repo.session.get.side_effect = None
        repo.session.get.return_value = Mock(status_code=404)
    elif bad == "duplicate":
        synced = {"uid": "other", "download_sha": importer.sync.graph_sha(GRAPH)}
        cli.MAP_REL.write_text(json.dumps({"other": {"uid": "other", "synced": synced}}))
    else:
        doc["attachments"] = []
    original = cli.MAP_REL.read_bytes()
    assert cli.main(["pull", "--uid", UID, "--write"]) == 1
    assert not Path("templates/new_image.json").exists()
    assert cli.MAP_REL.read_bytes() == original
    assert importer.read(importer.INDEX)[0]["templates"] == []
    if bad == "collision":
        assert Path("input/photo.png").read_bytes() == b"original"


def test_missing_cannot_write(repo):
    with pytest.raises(SystemExit):
        cli.main(["pull", "--missing", "--write"])


def test_draft_discovery_excludes_deletions(repo, monkeypatch, capsys):
    catalog = Mock()
    catalog.draft_rows.return_value = [
        {"content": {"uid": UID, "type": "workflow", "is_deleted": True}},
        {"content": {"uid": "new", "type": "workflow", "document": {"slug": "new-draft"}}},
        {"content": {"uid": "other", "type": "media", "document": {"slug": "other"}}},
    ]
    monkeypatch.setattr(importer.sync, "Catalog", lambda *args, **kwargs: catalog)
    assert cli.main(["pull", "--missing", "--include-drafts"]) == 0
    text = capsys.readouterr().out
    assert "new_draft" in text and UID not in text and "other" not in text


def test_all_examples_saved_but_index_has_two_thumbnails_at_most(repo):
    doc = repo.record.return_value
    del doc["thumbnail_comparison"]
    doc["examples"] = [{"media": ref(i)} for i in range(6, 10)]
    assert cli.main(["pull", "--uid", UID, "--write"]) == 0
    assert len(list(Path("output").iterdir())) == 4
    assert len(importer.read(importer.INDEX)[0]["templates"][0]["thumbnail"]) == 2


def test_rollback_after_late_failure(tmp_path):
    (tmp_path / "existing").write_bytes(b"newer")
    with pytest.raises(ValueError, match="changed during import"):
        importer.apply(
            tmp_path,
            {Path("added"): b"new", Path("existing"): b"update"},
            {Path("existing"): b"old"},
        )
    assert not (tmp_path / "added").exists()
    assert (tmp_path / "existing").read_bytes() == b"newer"


def test_renamed_input_requires_explicit_binding(repo):
    repo.record.return_value["attachments"][0]["name"] = "different.png"
    args = ["pull", "--uid", UID, "--write"]
    assert cli.main(args) == 1
    assert cli.main([*args, "--bind-input", "4", "different.png"]) == 0
    assert Path("input/photo.png").exists()
    assert not Path("input/different.png").exists()


def test_warn_about_stale_subgraph_metadata(capsys):
    node = {
        "id": 42,
        "type": "CLIPLoader",
        "widgets_values": ["new.safetensors"],
        "properties": {"models": [{"name": "old.safetensors"}]},
    }
    graph = {"definitions": {"subgraphs": [{"nodes": [node]}]}}
    importer.warn_model_mismatches(graph)
    assert "old.safetensors" in capsys.readouterr().out
    assert node["widgets_values"] == ["new.safetensors"]


def test_legacy_route_points_to_existing_template(repo, capsys):
    doc = repo.record.return_value
    doc["slug"] = "change-material"
    stem = "image_qwen_image_edit_2511"
    doc["compatibility"] = {"website": {"workflow": {"template": {"id": stem}}}}
    path = Path(f"templates/{stem}.json")
    path.write_text("{}")
    assert cli.main(["pull", "--missing"]) == 0
    captured = capsys.readouterr()
    assert UID not in captured.out
    assert UID in captured.err and stem in captured.err
    assert cli.main(["pull", "--uid", UID, "--name", "other", "--write"]) == 1
    repo.session.get.assert_not_called()
    assert path.read_text() == "{}"
    assert importer.read(cli.MAP_REL) == {}


def test_secondary_uid_excluded_from_discovery_and_direct_import(repo, capsys):
    ledger = {"a": {"uid": "primary", "same_name_records": [{"uid": UID}]}}
    cli.MAP_REL.write_text(json.dumps(ledger))
    assert cli.main(["pull", "--missing"]) == 0
    assert UID not in capsys.readouterr().out
    assert cli.main(["pull", "--uid", UID, "--name", "another", "--write"]) == 1
    repo.session.get.assert_not_called()
    assert importer.read(cli.MAP_REL) == ledger


def test_missing_subgraph_input(tmp_path, monkeypatch):
    media = Mock(doc={"thumbnail": ref(1)})
    media.get.return_value = b"image", "png"
    monkeypatch.setattr(importer, "cover", lambda data: data)
    graph = {"nodes": [], "definitions": {"subgraphs": [GRAPH]}}
    with pytest.raises(ValueError, match="unresolved inputs"):
        importer.artifacts(media, "a", graph, tmp_path, {}, {}, {})
