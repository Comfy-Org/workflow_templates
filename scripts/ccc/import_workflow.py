"""Discover and import CCC-only workflow templates. Never write to the catalog."""

import hashlib
import io
import json
import re
import sys
from pathlib import Path
from uuid import UUID

import requests

import ccc_common as common
import pull_records
import sync_to_ccc as sync

_lib_dir = Path(__file__).resolve().parent.parent / "lib"
if str(_lib_dir) not in sys.path:
    sys.path.insert(0, str(_lib_dir))
from index_format import dumps_index  # noqa: E402

INDEX = Path("templates/index.json")
BUNDLES = Path("bundles.json")
TYPES = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/webp": "webp",
    "image/gif": "gif",
    "video/mp4": "mp4",
    "video/webm": "webm",
    "video/quicktime": "mov",
    "audio/mpeg": "mp3",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/flac": "flac",
    "audio/ogg": "ogg",
    "model/gltf-binary": "glb",
    "text/plain": "txt",
}
LOADERS = {
    "LoadImage": "image",
    "LoadImageMask": "image",
    "LoadAudio": "audio",
    "LoadVideo": "video",
    "VHS_LoadVideo": "video",
    "Load3D": "3d",
}


def read(path):
    return json.loads(path.read_bytes())


def proposed_name(doc):
    return doc.get("template_name") or common.kebab(common.slug_core(doc["slug"])).replace("-", "_")


def existing_website_template(doc, names):
    """A legacy Hub route can reference a repo workflow with a different name and UID."""
    value = doc
    for key in ("compatibility", "website", "workflow", "template", "id"):
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    if isinstance(value, str) and value.casefold() in names:
        return value
    return None


def catalog_rows(client, drafts):
    rows = {
        row["uid"]: ("live", row.get("data") or row)
        for row in client.live()
        if not row.get("deleted")
    }
    if drafts:
        catalog = sync.Catalog(client.base, client.key, dry_run=True)
        for row in catalog.draft_rows():
            content = row.get("content") or {}
            if content.get("type") != "workflow":
                continue
            uid = content["uid"]
            if content.get("is_deleted"):
                rows.pop(uid, None)
            else:
                rows[uid] = ("draft", content["document"])
    return rows


def document(client, uid, drafts):
    uid = str(UUID(uid))
    if drafts:
        response = client.get(f"/draft/items/{uid}")
        doc = response.get("data") or response
        rev = doc["expected_draft_rev"]
        if not rev:
            raise ValueError("missing draft revision")
    else:
        doc, rev = client.record(uid), None
    if doc.get("uid") != uid or doc.get("type") != "workflow" or doc.get("is_deleted"):
        raise ValueError("expected an active workflow record for this UID")
    return doc, rev


class Media:
    """Read only version-pinned catalog bytes. Never forward credentials to external URLs."""

    def __init__(self, client, doc, rev):
        self.client, self.doc, self.rev = client, doc, rev
        self.cache = {}

    def get(self, ref, field):
        uid = str(UUID(ref["id"]))
        version = ref.get("file_version_uid")
        if not version:
            # Legacy R2 references keep the version in website_media, keyed by JSON path.
            path = self.doc.get("website_media", {}).get(field, "")
            if not path.startswith(f"/catalog-media/{uid}/"):
                raise ValueError(f"unversioned media at {field}")
            version = path.split("/")[-1]
        version = str(UUID(version))
        if (uid, version) not in self.cache:
            prefix = f"preview-media/{self.rev}" if self.rev else "media"
            url = f"{self.client.base}/api/v1/catalog/{prefix}/{uid}/{version}"
            response = self.client.session.get(url, timeout=(15, 120), allow_redirects=False)
            if response.status_code != 200 or not response.content:
                raise ValueError(f"cannot read {field} (HTTP {response.status_code})")
            mime = response.headers.get("Content-Type", "").split(";")[0]
            self.cache[uid, version] = response.content, mime
        data, mime = self.cache[uid, version]
        mime = self.doc.get("website_media_types", {}).get(field) or mime
        return data, TYPES.get(mime, Path(ref.get("name", "")).suffix.lower().lstrip("."))

    def graph(self, field, ref):
        data, _ = self.get(ref, field)
        return json.loads(data)


def cover(data):
    from PIL import Image

    with Image.open(io.BytesIO(data)) as im:
        im.load()
        if im.format == "WEBP":
            return data
        buf = io.BytesIO()
        im.save(buf, "WEBP", quality=92)
        return buf.getvalue()


def filename(name):
    if (
        not isinstance(name, str)
        or not name
        or name.startswith(".")
        or "/" in name
        or "\\" in name
        or any(ord(c) < 32 for c in name)
        or Path(name).suffix.lower()[1:] not in set(TYPES.values()) | {"jpeg", "m4a", "mkv"}
    ):
        raise ValueError(f"invalid asset filename: {name!r}")
    return name


def warn_model_mismatches(graph):
    """Keep the downloaded graph intact and report stale model links for review."""
    for scope in [graph, *((graph.get("definitions") or {}).get("subgraphs") or [])]:
        for node in scope.get("nodes") or []:
            values = node.get("widgets_values") or []
            for model in (node.get("properties") or {}).get("models") or []:
                if isinstance(model, dict) and model.get("name") and model["name"] not in values:
                    print(
                        f"  warning: {node.get('type')} node {node.get('id')} declares "
                        f"{model['name']} but its widget values differ; review model metadata"
                    )


def artifacts(media, stem, graph, repo, files, entry, bindings):
    doc = media.doc
    # Draft records may omit website_media_types. A video hero needs its still.
    for key in ("thumbnail", "hero", "static_thumb"):
        if not doc.get(key):
            continue
        mime = doc.get("website_media_types", {}).get("$." + key, "")
        if mime and not mime.startswith("image/"):
            continue
        data, ext = media.get(doc[key], "$." + key)
        if ext in {"mp4", "mov", "webm", "mp3", "wav", "ogg", "flac"}:
            continue
        files[Path(f"templates/{stem}-1.webp")] = cover(data)
        break
    else:
        raise ValueError("no cover image")
    if doc.get("thumbnail_comparison"):
        data, _ = media.get(doc["thumbnail_comparison"], "$.thumbnail_comparison")
        files[Path(f"templates/{stem}-2.webp")] = cover(data)
        entry["thumbnailVariant"] = doc.get("thumbnail_variant") or "compareSlider"
    elif doc.get("thumbnail_variant") in ("compareSlider", "hoverDissolve"):
        raise ValueError("missing comparison cover")

    assets = {}
    previews = []
    for i, item in enumerate(doc.get("attachments") or []):
        name = item["name"]
        if name.startswith("output/"):
            dest = Path("output") / filename(name.removeprefix("output/"))
        else:
            dest = Path("input") / filename(name.removeprefix("input/"))
        data, _ = media.get(item["file"], f"$.attachments[{i}].file")
        if dest in assets and assets[dest] != data:
            raise ValueError(f"conflicting attachments: {dest}")
        assets[dest] = data

    for i, example in enumerate(doc.get("examples") or [], 1):
        refs = example.get("reference_media") or []
        for j, ref in enumerate(refs, 1):
            data, ext = media.get(ref, f"$.examples[{i - 1}].reference_media[{j - 1}]")
            if data not in assets.values():
                target = Path("input") / filename(f"{stem}_example_{i}_input_{j}.{ext}")
                if target in assets:
                    raise ValueError(f"conflicting reference: {target}")
                assets[target] = data
        if example.get("media"):
            data, ext = media.get(example["media"], f"$.examples[{i - 1}].media")
            suffix = "" if i == 1 else f"_{i}"
            dest = Path("output") / filename(f"{stem}{suffix}.{ext}")
            if dest in assets and assets[dest] != data:
                raise ValueError(f"conflicting example: {dest}")
            assets[dest] = data
            if (example.get("presentation") or {}).get("sampleOnly"):
                print(f"  {dest}: CCC marks this as a sample only")
            previews.append(str(dest))

    # Keep the original UI graph intact. Some CCC files were renamed to their SHA-256.
    pending = {p for p in assets if p.parent == Path("input")}
    inputs = []
    missing = []
    scopes = [graph, *((graph.get("definitions") or {}).get("subgraphs") or [])]
    for node in (node for scope in scopes for node in scope.get("nodes", [])):
        kind = LOADERS.get(node["type"])
        if not kind:
            continue
        values = node.get("widgets_values") or []
        name = values.get(kind) if isinstance(values, dict) else values[0] if values else None
        if not name:
            continue
        dest = Path("input") / filename(name)
        inputs.append(dict(nodeId=node["id"], nodeType=node["type"], mediaType=kind, file=name))
        match = next(
            (p for p in pending if hashlib.sha256(assets[p]).hexdigest() == dest.stem), None
        )
        manual = bindings.pop(str(node["id"]), None)
        if manual:
            match = Path("input") / filename(manual.removeprefix("input/"))
            if match not in pending or match.suffix.lower() != dest.suffix.lower():
                raise ValueError(f"no compatible input for node {node['id']}: {manual}")
            if dest in assets and match != dest:
                raise ValueError(f"conflicting input for {dest}")
        if dest in assets:
            pending.discard(dest)
        elif match:
            assets[dest] = assets.pop(match)
            pending.remove(match)
        elif not (repo / dest).is_file():
            missing.append(f"{node['id']} ({name})")
    if bindings:
        raise ValueError(f"unused input bindings: {sorted(bindings)}")
    if missing:
        choices = ", ".join(sorted(p.name for p in pending)) or "none"
        raise ValueError(
            f"unresolved inputs: {', '.join(missing)}. "
            f"Use --bind-input NODE_ID ASSET. Available: {choices}"
        )
    for output in previews:
        if any(
            assets[Path(output)] == data for p, data in assets.items() if p.parent == Path("input")
        ):
            print(f"  warning: {output} is identical to a CCC input; review before submitting")
    if inputs:
        ports = entry.setdefault("io", {}).setdefault("inputs", inputs)
        by_id = {str(item["nodeId"]): item["file"] for item in inputs}
        for port in ports:
            if str(port.get("nodeId")) in by_id:
                port["file"] = by_id[str(port["nodeId"])]
    for path, data in assets.items():
        if path in files and files[path] != data:
            raise ValueError(f"asset collision: {path}")
        files[path] = data
    if previews:
        entry["thumbnail"] = previews[:2]
        if inputs and entry.get("thumbnailVariant") in ("compareSlider", "hoverDissolve"):
            entry["thumbnail"] = ["input/" + inputs[0]["file"], previews[0]]
        out_ports = entry.get("io", {}).get("outputs") or []
        if len(out_ports) == len(previews) == 1:
            out_ports[0]["file"] = Path(previews[0]).name


def encode(data, indent=1):
    return (json.dumps(data, indent=indent, sort_keys=True) + "\n").encode()


def apply(repo, files, old):
    """Stage everything before changing the checkout. Roll back a partial install."""
    import tempfile

    with tempfile.TemporaryDirectory(dir=repo) as tmp:
        staged = Path(tmp)
        for path, data in files.items():
            (staged / path).parent.mkdir(parents=True, exist_ok=True)
            (staged / path).write_bytes(data)
        done = []
        try:
            for path in files:
                dst = repo / path
                dst.parent.mkdir(parents=True, exist_ok=True)
                if path in old:
                    if dst.read_bytes() != old[path]:
                        raise ValueError(f"changed during import: {path}")
                    (staged / path).replace(dst)
                else:
                    dst.hardlink_to(staged / path)
                done.append(path)
        except BaseException:
            for path in reversed(done):
                if path in old:
                    (repo / path).write_bytes(old[path])
                else:
                    (repo / path).unlink()
            raise


def run(args, client):
    repo = args.repo.resolve()
    paths = (INDEX, BUNDLES, args.map, args.records)
    for path in paths:
        if path.is_absolute() or ".." in path.parts or (repo / path).resolve() != repo / path:
            raise ValueError(f"expected an in-repo path: {path}")
    old = {p: (repo / p).read_bytes() for p in paths}
    index, bundles, records = (json.loads(old[p]) for p in (INDEX, BUNDLES, args.records))
    ledger = common.parse_ledger(old[args.map])
    archive = repo / "archived/index.json"
    sections = index + (read(archive) if archive.exists() else [])
    names = {t["name"].casefold() for s in sections for t in s["templates"]}
    names.update(n.casefold() for n in ledger)
    names.update(p.stem.casefold() for p in (repo / "templates").glob("*.json"))
    names.update(n.casefold() for items in bundles.values() for n in items)
    uids = {v["uid"] for k, v in ledger.items() if not k.startswith("_")}
    uids.update(common.reserved_uids(ledger))
    slugs = {
        common.slug_core(v["slug"])
        for v in ledger.values()
        if isinstance(v, dict) and v.get("slug")
    }
    if args.missing:
        for uid, (source, item) in catalog_rows(client, args.include_drafts).items():
            if uid in uids or not item.get("slug") or common.slug_core(item["slug"]) in slugs:
                continue
            linked = existing_website_template(item, names)
            if linked:
                print(f"review alias: {uid} ({item['slug']}) references {linked}", file=sys.stderr)
                continue
            name = proposed_name(item)
            if name.casefold() not in names:
                print(f"{source}\t{uid}\t{name}\t{item.get('title', '')}")
        return 0

    doc, revision = document(client, args.uid, args.include_drafts)
    uid = doc["uid"]
    linked = existing_website_template(doc, names)
    if linked:
        raise ValueError(f"review alias: {uid} references existing template {linked}")
    stem = args.name or proposed_name(doc)
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", stem) or stem.startswith("index."):
        raise ValueError("invalid template name; provide --name")
    if doc.get("template_name") and doc["template_name"] != stem:
        raise ValueError("cannot override an existing CCC template_name")
    if uid in uids or stem.casefold() in names or stem in records:
        raise ValueError(f"already mapped, registered or archived: {stem} / {uid}")
    if (repo / f"templates/{stem}.json").exists():
        raise ValueError("workflow file already exists")
    if common.slug_core(doc["slug"]) in slugs:
        raise ValueError("slug already linked to another workflow")
    category = doc.get("template_category") or {}
    title = args.section or (category.get("title") if isinstance(category, dict) else category)
    if not title:
        kind = doc.get("output_type") or (doc.get("outputs") or [{}])[0].get("kind")
        title = {"image": "Image", "video": "Video", "3d": "3D & Textures"}.get(kind)
    section = next((s for s in index if s["title"] == title), None)
    if section is None:
        raise ValueError("choose a repository category with --section")
    minimum = args.min_version or doc.get("min_comfyui_version")
    if not minimum or not re.fullmatch(r"\d+\.\d+\.\d+", minimum):
        raise ValueError("CCC has no minimum ComfyUI version; supply --min-version")
    entry = dict(
        name=stem,
        title=doc["title"],
        description=doc["description"],
        mediaType="image",
        mediaSubtype="webp",
        minComfyUIVersion=minimum,
        usage=0,
        searchRank=0,
    )
    for key, source in (
        ("tags", "tags"),
        ("openSource", "open_source"),
        ("io", "io"),
        ("date", "date"),
        ("includeOnDistributions", "include_on_distributions"),
        ("requiresCustomNodes", "requires_custom_nodes"),
        ("size", "size"),
        ("logos", "logos"),
        ("tutorialUrl", "documentation_url"),
    ):
        if doc.get(source) is not None:
            entry[key] = doc[source]
    if doc.get("model_labels"):
        entry["models"] = [m.get("display_name") or m["name"] for m in doc["model_labels"]]

    media = Media(client, doc, revision)
    version = (doc.get("workflow_versions") or [{}])[0]
    download = version.get("download")
    field = "$.workflow_versions[0].download"
    if not download:
        download = (doc.get("workflow_files") or [{}])[0].get("file")
        field = "$.workflow_files[0].file"
    if not download:
        raise ValueError("no downloadable UI graph")
    graph = media.graph(field, download)
    if (
        not isinstance(graph, dict)
        or not isinstance(graph.get("nodes"), list)
        or not graph["nodes"]
    ):
        raise ValueError("not a UI workflow")
    warn_model_mismatches(graph)
    if (graph.get("extra") or {}).get("linearMode") is True:
        entry["isApp"] = True
    sha = sync.graph_sha(graph)
    for name, row in ledger.items():
        if isinstance(row, dict) and row.get("synced", {}).get("download_sha") == sha:
            raise ValueError(f"identical CCC workflow already mapped to {name}")
    for path in (repo / "templates").glob("*.json"):
        if path.stem == "index" or path.stem.startswith("index.") or path.is_symlink():
            continue
        if sync.graph_sha(read(path)) == sha:
            raise ValueError(f"identical local workflow: {path.stem}")
    api = version.get("api")
    api_sha = sync.graph_sha(media.graph("$.workflow_versions[0].api", api)) if api else None
    files = {
        Path(f"templates/{stem}.json"): (
            json.dumps(graph, indent=2, ensure_ascii=False) + "\n"
        ).encode()
    }
    bindings = dict(args.bind_input)
    if len(bindings) != len(args.bind_input):
        raise ValueError("duplicate --bind-input node ID")
    artifacts(media, stem, graph, repo, files, entry, bindings)
    for path in list(files):
        dst = repo / path
        if dst.resolve() != dst or dst.is_symlink():
            raise ValueError(f"unsafe destination: {path}")
        if dst.exists():
            if path.parent != Path("input") or dst.read_bytes() != files[path]:
                raise ValueError(f"refusing to overwrite {path}")
            del files[path]

    bundle = read(repo / "scripts/data/version_policy.json")["recommended_asset_bundle"]
    bundles[bundle].append(stem)
    section["templates"].append(entry)
    ledger[stem] = {"uid": uid, "slug": doc["slug"]}
    records[stem] = pull_records.pick(doc)
    if "_source" in records:
        records["_source"]["records"] = sum(not k.startswith("_") for k in records)
    ledger[stem]["synced"] = dict(
        uid=uid, view="draft" if revision else "live", download_sha=sha, api_sha=api_sha
    )
    files.update(
        {
            INDEX: dumps_index(index).encode(),
            BUNDLES: json.dumps(bundles, indent=2).encode(),
            args.map: encode(ledger),
            args.records: encode(records),
        }
    )
    print(f"{'draft view' if revision else 'live'} {uid} -> {stem} ({title}, {bundle})")
    for path, data in files.items():
        print(f"  {path} ({len(data)} bytes)")
    if args.write:
        apply(repo, files, old)
        print("Imported locally. Review asset and model warnings, then run:")
        print("  python3 scripts/sync/sync_data.py --templates-dir templates --index-only")
        print("  npm run sync")
        print("  npm run validate:templates")
    else:
        print("Dry run. No files changed.")
    return 0


def command(args):
    try:
        return run(args, common.Client())
    except (
        ValueError,
        KeyError,
        OSError,
        TypeError,
        common.CatalogError,
        requests.RequestException,
    ) as exc:
        print(f"Import failed: {exc}", file=sys.stderr)
        return 1
