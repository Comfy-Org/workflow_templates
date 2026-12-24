#!/usr/bin/env python3
"""Mirror the Content Catalog locally and diff it against this template library.

Three artefacts, all under `_mirror/` (git-ignored):

  records/<slug>/document.json      the full catalog record, byte-for-byte as served
  records/<slug>/workflow-ui.json   the stored UI graph
  records/<slug>/workflow-api.json  the stored API graph
  records/<slug>/meta.json          hashes + counts for the three files above
  index/<stem>.json                 one file per TEMPLATE: repo entry + record + graph hashes + drift
  index/_unmapped/<slug>.json       the same for records no template claims
  map.json                          stem -> record identity, with the evidence that decided it
  diff.json / REPORT.md             what the mirror says is out of sync

Reads only: every request is a GET (`ccc_common.Client`). Nothing is written to the catalog.

    python scripts/ccc/mirror.py                  # pull + index + diff
    python scripts/ccc/mirror.py pull --limit 20  # smoke test
    python scripts/ccc/mirror.py pull --stems api_foo_bar
    python scripts/ccc/mirror.py index
    python scripts/ccc/mirror.py diff
    python scripts/ccc/mirror.py status
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import ccc_common as common

MIRROR = "_mirror"
VOLATILE = ("_mirror", "_source", "_generated_from", "_comment")
COMPARE_FIELDS = ("title", "description", "tags", "model_labels", "io", "output_type",
                  "generation_type", "min_comfyui_version", "use_cases")


# --------------------------------------------------------------------------- helpers
def sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def graph_shape(graph) -> str:
    """`ui` (nodes as a list) or `api` (nodes keyed by id) or `unknown`."""
    if isinstance(graph, dict):
        nodes = graph.get("nodes")
        if isinstance(nodes, list):
            return "ui"
        if nodes is None and any(isinstance(v, dict) and "class_type" in v for v in graph.values()):
            return "api"
        if isinstance(nodes, dict):
            return "api"
    return "unknown"


def node_types(graph, shape: str) -> collections.Counter:
    types = collections.Counter()
    if shape == "ui":
        for node in graph.get("nodes") or []:
            if isinstance(node, dict):
                types[str(node.get("type") or "?")] += 1
    elif shape == "api":
        nodes = graph.get("nodes") if isinstance(graph.get("nodes"), dict) else graph
        for node in (nodes or {}).values():
            if isinstance(node, dict):
                types[str(node.get("class_type") or "?")] += 1
    return types


MODEL_SUFFIX = (".safetensors", ".ckpt", ".pth", ".pt", ".bin", ".gguf", ".onnx")


def walk_values(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, list):
        for v in obj:
            yield from walk_values(v)
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from walk_values(v)


def model_files(graph) -> set:
    return {v for v in walk_values(graph) if isinstance(v, str) and v.lower().endswith(MODEL_SUFFIX)}


def semantic_ui(graph) -> dict | None:
    """Layout-independent fingerprint of a UI graph.

    Keep identity, wiring and subgraph definitions. Ignore only known presentation fields.
    """
    if graph_shape(graph) != "ui":
        return None
    rows = []
    for node in graph.get("nodes") or []:
        if not isinstance(node, dict):
            continue
        rows.append({"type": node.get("type"), "title": node.get("title"),
                     "mode": node.get("mode"), "widgets": node.get("widgets_values")})
    semantic = {
        "nodes": [{k: v for k, v in node.items() if k not in
                   {"pos", "size", "color", "bgcolor", "order"}}
                  for node in graph["nodes"] if isinstance(node, dict)],
        "links": graph.get("links", []),
        "definitions": graph.get("definitions", {}),
    }
    blob = json.dumps(semantic, sort_keys=True, default=str)
    subs = sorted({json.dumps(r["widgets"], sort_keys=True, default=str) for r in rows})
    return {"hash": hashlib.sha256(blob.encode()).hexdigest(),
            "node_types": dict(collections.Counter(r["type"] or "?" for r in rows)),
            "nodes": len(rows), "widgets_digest": hashlib.sha256("\n".join(subs).encode()).hexdigest()}


def semantic_from_file(path: Path) -> dict | None:
    try:
        return semantic_ui(json.loads(path.read_text()))
    except Exception:  # noqa: BLE001 - a broken file is reported as unknown, not fatal
        return None


def cache_key(text: str) -> str:
    return re.sub(r"_v\d+-\d+$", "", text or "")


def slug_of(item: dict) -> str:
    return (item.get("slug") or "").rstrip("/").split("/")[-1]


def clean(d: dict) -> dict:
    return {k: v for k, v in (d or {}).items() if not k.startswith("_")}


def jaccard(a, b) -> float:
    if not a and not b:
        return 1.0
    return len(set(a) & set(b)) / len(set(a) | set(b)) if (set(a) | set(b)) else 1.0


def counter_jaccard(a, b) -> float:
    if not a and not b:
        return 1.0
    return sum((a & b).values()) / sum((a | b).values())


# --------------------------------------------------------------------------- pull
def pull(args, root: Path) -> int:
    client = common.Client()
    out = root / MIRROR / "records"
    out.mkdir(parents=True, exist_ok=True)

    stems = set(args.stems or [])
    if stems:
        ledger = clean(json.loads((root / "scripts/ccc/template-map.json").read_text()))
        uids = {}
        for stem in stems:
            mapped = ledger.get(stem) or {}
            uid = mapped.get("uid") if isinstance(mapped, dict) else str(mapped)
            if uid:
                uids[uid] = None
    else:
        items = client.live()
        if args.limit:
            items = items[: args.limit]
        uids = {it["uid"]: it for it in items if it.get("uid")}
        print(f"live records: {len(uids)}", flush=True)

    errors, done = {}, 0
    fetched = set()

    def one(uid: str):
        try:
            doc = client.record(uid)
            slug = (doc.get("slug") or "").rstrip("/").split("/")[-1] or uid[:8]
            d = out / slug
            d.mkdir(parents=True, exist_ok=True)
            (d / "document.json").write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n")
            meta = {"uid": uid, "slug": slug, "template_name": doc.get("template_name"),
                    "title": doc.get("title"), "pulled_at": datetime.now(timezone.utc)
                    .replace(microsecond=0).isoformat(), "graphs": {}}
            for kind, key in (("ui", "download"), ("api", "api")):
                refs = (doc.get("workflow_versions") or [{}])[0].get(key) or {}
                if not refs.get("id"):
                    meta["graphs"][kind] = None
                    continue
                graph = client.media(refs)
                if graph is None:
                    meta["graphs"][kind] = {"missing": True, "ref": refs}
                    continue
                path = d / f"workflow-{kind}.json"
                path.write_text(json.dumps(graph, sort_keys=True) + "\n")
                shape = graph_shape(graph)
                types = node_types(graph, shape)
                meta["graphs"][kind] = {
                    "file": path.name, "shape": shape, "sha256": sha_bytes(path.read_bytes()),
                    "canonical": canonical(graph), "nodes": sum(types.values()),
                    "node_types": dict(types), "models": sorted(model_files(graph)),
                    "ref_name": refs.get("name"), "bytes": path.stat().st_size,
                }
            meta["fields"] = {k: v for k, v in doc.items() if k not in VOLATILE}
            (d / "meta.json").write_text(json.dumps(meta, indent=1, sort_keys=True) + "\n")
            return slug, None
        except Exception as exc:  # noqa: BLE001 - collected and reported
            return uid, str(exc)[:200]

    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        for slug, err in pool.map(one, uids):
            done += 1
            if err:
                errors[slug] = err
            else:
                fetched.add(slug)
            if done % 50 == 0:
                print(f"  {done}/{len(uids)} pulled", flush=True)

    print(f"pulled {done - len(errors)}/{len(uids)} records -> {out.relative_to(root)}")
    if errors:
        print(f"{len(errors)} failed:", file=sys.stderr)
        for slug, err in list(errors.items())[:20]:
            print(f"  ! {slug}: {err}", file=sys.stderr)
        return 1
    if not stems and not args.limit:
        # Retain the files for inspection, but exclude retired and renamed slugs from indexes.
        for path in out.glob("*/meta.json"):
            if path.parent.name not in fetched:
                path.replace(path.with_name("retired-meta.json"))
    return 0


# --------------------------------------------------------------------------- index
def repo_graphs(root: Path) -> dict:
    idx_path = root / "templates" / "index.json"
    idx = json.loads(idx_path.read_text())
    # index.json is a list of category sections, each with a `templates` array.
    sections = idx if isinstance(idx, list) else (idx.get("templates") or [])
    out = {}
    for section in sections:
        if not isinstance(section, dict):
            continue
        category = section.get("title")
        for entry in section.get("templates") or []:
            if not isinstance(entry, dict):
                continue
            name = entry.get("name") or ""
            if not name:
                continue
            # index `name` is already the file stem: keep it verbatim, since
            # `Path(name).stem` truncates dotted stems (`3d_hunyuan3d-v2.1` -> `3d_hunyuan3d-v2`).
            stem = name
            path = root / "templates" / f"{stem}.json"
            item = {"entry": {**entry, "template_category": category}, "graph": None}
            if path.exists():
                raw = path.read_bytes()
                graph = json.loads(raw)
                shape = graph_shape(graph)
                types = node_types(graph, shape)
                item["graph"] = {"shape": shape, "sha256": sha_bytes(raw), "canonical": canonical(graph),
                                 "nodes": sum(types.values()), "node_types": dict(types),
                                 "models": sorted(model_files(graph))}
            out[stem] = item
    return out


def record_meta(root: Path) -> dict:
    out = {}
    for meta_path in (root / MIRROR / "records").glob("*/meta.json"):
        meta = json.loads(meta_path.read_text())
        out[meta["slug"]] = meta
    return out


def build_map(root: Path, records: dict, repo: dict) -> dict:
    """stem -> {uid, slug, rule, confidence}. Keeps the committed ledger where it still resolves."""
    ledger_path = root / "scripts/ccc/template-map.json"
    ledger = clean(json.loads(ledger_path.read_text())) if ledger_path.exists() else {}
    by_uid = {m["uid"]: m for m in records.values()}
    by_tn = {m.get("template_name"): m for m in records.values() if m.get("template_name")}
    by_slug = {slug: m for slug, m in records.items()}
    by_title = collections.defaultdict(list)
    for m in records.values():
        by_title[common.norm_title(m.get("title") or m["slug"])].append(m)

    mapped = {}
    claimed = set()
    for stem in sorted(repo):
        entry = ledger.get(stem) or {}
        uid = entry.get("uid") if isinstance(entry, dict) else str(entry or "")
        if uid and uid in by_uid:
            m = by_uid[uid]
            mapped[stem] = {"uid": uid, "slug": m["slug"], "rule": "ledger",
                            "confidence": entry.get("confidence") if isinstance(entry, dict) else None}
            claimed.add(uid)
            continue
        m = by_tn.get(stem)
        if m:
            mapped[stem] = {"uid": m["uid"], "slug": m["slug"], "rule": "template_name", "confidence": 1.0}
            claimed.add(m["uid"])
            continue
        repo_entry = (repo.get(stem) or {}).get("entry") or {}
        want = common.slug_core(common.kebab(repo_entry.get("title") or stem))
        cand = [m for slug, m in by_slug.items() if m["uid"] not in claimed and common.slug_core(slug) == want]
        if len(cand) == 1:
            mapped[stem] = {"uid": cand[0]["uid"], "slug": cand[0]["slug"], "rule": "slug", "confidence": 0.9}
            claimed.add(cand[0]["uid"])
            continue
        title = common.norm_title(repo_entry.get("title") or "")
        cand = [m for m in by_title.get(title, []) if m["uid"] not in claimed] if title else []
        if len(cand) == 1:
            mapped[stem] = {"uid": cand[0]["uid"], "slug": cand[0]["slug"], "rule": "title", "confidence": 0.8}
            claimed.add(cand[0]["uid"])
            continue
        rg = (repo.get(stem) or {}).get("graph") or {}
        if rg:
            best, score = None, 0.0
            for m in records.values():
                if m["uid"] in claimed:
                    continue
                g = (m.get("graphs") or {}).get("ui") or (m.get("graphs") or {}).get("api") or {}
                if not g or g.get("missing"):
                    continue
                s = counter_jaccard(collections.Counter(rg["node_types"]), collections.Counter(g.get("node_types") or {}))
                s *= 0.5 + 0.5 * jaccard(rg["models"], g.get("models") or [])
                if s > score:
                    best, score = m, s
            if best and score >= 0.9:
                mapped[stem] = {"uid": best["uid"], "slug": best["slug"], "rule": "graph",
                                "confidence": round(score, 3)}
                claimed.add(best["uid"])

    orphans = sorted((m["slug"] for m in records.values() if m["uid"] not in claimed))
    doc = {
        "_comment": "GENERATED by scripts/ccc/mirror.py index — stem -> catalog record. Evidence: ledger, "
                    "template_name, slug, unique title, graph fingerprint. Orphans are records no template claims.",
        "_generated_from": {
            "records": len(records), "templates": len(repo), "mapped": len(mapped),
            "by_rule": dict(collections.Counter(v["rule"] for v in mapped.values())),
            "unmapped_templates": len(repo) - len(mapped), "orphan_records": len(orphans),
            "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        },
        "templates": mapped,
        "orphans": orphans,
    }
    (root / MIRROR / "map.json").parent.mkdir(parents=True, exist_ok=True)
    (root / MIRROR / "map.json").write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n")
    return doc


def index(args, root: Path) -> int:
    records = record_meta(root)
    if not records:
        raise SystemExit("no records mirrored — run `mirror.py pull` first")
    repo = repo_graphs(root)
    m = build_map(root, records, repo)
    mapped = m["templates"]

    idx_dir = root / MIRROR / "index"
    orphan_dir = idx_dir / "_unmapped"
    for d in (idx_dir, orphan_dir):
        d.mkdir(parents=True, exist_ok=True)
        # The index is a snapshot: drop files left over from an earlier run (a record that got
        # claimed, a template that was renamed) instead of letting stale entries pile up.
        for stale in d.glob("*.json"):
            stale.unlink()

    def entry_for(stem: str, rec: dict, rule: str, confidence) -> dict:
        repo_item = repo.get(stem) or {}
        rg = repo_item.get("graph") or {}
        ccc_ui = (rec.get("graphs") or {}).get("ui") or {}
        ccc_api = (rec.get("graphs") or {}).get("api") or {}
        fields = rec.get("fields") or {}
        drift = {}
        if rg and ccc_ui and not ccc_ui.get("missing"):
            drift["graph_identical"] = rg.get("canonical") == ccc_ui.get("canonical")
            drift["node_type_jaccard"] = round(counter_jaccard(
                collections.Counter(rg.get("node_types") or {}),
                collections.Counter(ccc_ui.get("node_types") or {})), 3)
            drift["model_jaccard"] = round(jaccard(rg.get("models") or [], ccc_ui.get("models") or []), 3)
            drift["repo_nodes"], drift["ccc_nodes"] = rg.get("nodes"), ccc_ui.get("nodes")
        elif not rg:
            drift["repo_graph"] = "missing"
        return {
            "_comment": "Generated by scripts/ccc/mirror.py index — do not hand-edit.",
            "stem": stem,
            "record": {k: rec.get(k) for k in ("uid", "slug", "title", "template_name")},
            "mapping": {"rule": rule, "confidence": confidence},
            "repo": {"index_entry": repo_item.get("entry"), "graph": rg or None},
            "platform": {
                "ccc": {k: fields.get(k) for k in
                        ("works_on_cloud", "available_surfaces", "runnable", "enabled", "visibility")},
                "repo": {k: (repo_item.get("entry") or {}).get(k) for k in
                         ("includeOnDistributions", "openSource", "isApp")},
            },
            "ccc": {
                "fields": fields,
                "template_category": fields.get("template_category"),
                "categories": ((fields.get("compatibility") or {}).get("website") or {}).get("categories"),
                "use_cases": fields.get("use_cases"),
                "min_comfyui_version": fields.get("min_comfyui_version"),
                "output_type": fields.get("output_type"),
                "generation_type": fields.get("generation_type"),
                "translations": sorted((fields.get("translations") or {}).keys()),
                "examples": len((fields.get("examples") or [])),
                "media": {k: (fields.get(k) or {}).get("name") for k in ("hero", "static_thumb", "thumbnail")},
                "graphs": {"ui": ccc_ui or None, "api": ccc_api or None},
            },
            "hashes": {
                "repo_graph_sha256": (rg or {}).get("sha256"),
                "repo_graph_canonical": (rg or {}).get("canonical"),
                "ccc_ui_sha256": ccc_ui.get("sha256"),
                "ccc_ui_canonical": ccc_ui.get("canonical"),
                "ccc_api_canonical": ccc_api.get("canonical"),
            },
            "drift": drift,
        }

    written = 0
    for stem, hit in sorted(mapped.items()):
        rec = records.get(hit["slug"])
        if not rec:
            continue
        (idx_dir / f"{stem}.json").write_text(
            json.dumps(entry_for(stem, rec, hit["rule"], hit.get("confidence")), indent=1, sort_keys=True) + "\n")
        written += 1
    for slug in m["orphans"]:
        rec = records.get(slug)
        if not rec:
            continue
        (orphan_dir / f"{slug}.json").write_text(
            json.dumps(entry_for(rec.get("template_name") or slug, rec, "orphan", None), indent=1,
                       sort_keys=True) + "\n")
        written += 1

    g = m["_generated_from"]
    print(f"index: {written} files ({g['mapped']} mapped templates, {g['orphan_records']} orphans) "
          f"| rules: {g['by_rule']} | unmapped templates: {g['unmapped_templates']}")
    return 0


# --------------------------------------------------------------------------- diff
def diff(args, root: Path) -> int:
    records = record_meta(root)
    repo = repo_graphs(root)
    map_doc = json.loads((root / MIRROR / "map.json").read_text())
    mapped = map_doc["templates"]
    # committed ledger may override works_on_cloud per stem (same rule as sync_to_ccc)
    ledger: dict = {}
    ledger_path = root / "scripts" / "ccc" / "template-map.json"
    if ledger_path.exists():
        try:
            raw = json.loads(ledger_path.read_text())
            ledger = {k: v for k, v in raw.items() if not k.startswith("_")}
        except (json.JSONDecodeError, OSError):
            ledger = {}

    rows, counts = [], collections.Counter()
    for stem in sorted(repo):
        hit = mapped.get(stem)
        row = {"stem": stem, "slug": (hit or {}).get("slug")}
        rec = records.get(row["slug"]) if hit else None
        if not hit:
            row["status"] = "no-record"
        elif not rec:
            row["status"] = "record-missing-from-mirror"
        else:
            repo_graph = (repo[stem].get("graph") or {})
            ccc_ui = (rec.get("graphs") or {}).get("ui") or {}
            if not repo_graph:
                row["status"] = "repo-graph-missing"
            elif not ccc_ui or ccc_ui.get("missing"):
                row["status"] = "ccc-graph-missing"
            elif repo_graph.get("canonical") == ccc_ui.get("canonical"):
                row["status"] = "in-sync"
            else:
                rs = semantic_from_file(root / "templates" / f"{stem}.json")
                cs = semantic_from_file(root / MIRROR / "records" / row["slug"] / "workflow-ui.json")
                if rs and cs and rs["hash"] == cs["hash"]:
                    row["status"] = "layout-only"
                else:
                    nt = counter_jaccard(collections.Counter(repo_graph.get("node_types") or {}),
                                         collections.Counter(ccc_ui.get("node_types") or {}))
                    mo = jaccard(repo_graph.get("models") or [], ccc_ui.get("models") or [])
                    only_repo = sorted(set((rs or {}).get("node_types") or {}) - set((cs or {}).get("node_types") or {}))
                    only_ccc = sorted(set((cs or {}).get("node_types") or {}) - set((rs or {}).get("node_types") or {}))
                    row.update(status="graph-differs", node_type_jaccard=round(nt, 3),
                               model_jaccard=round(mo, 3),
                               widgets_differ=bool(rs and cs and rs["widgets_digest"] != cs["widgets_digest"]),
                               only_in_repo=only_repo, only_in_ccc=only_ccc,
                               repo_nodes=repo_graph.get("nodes"), ccc_nodes=ccc_ui.get("nodes"))
                    # A stored record is often a subgraph-expanded copy of a compact template (and vice
                    # versa), so a big node-count gap is a representation difference, not drift. Judge
                    # the kind first and let a human look at `representation` before calling it broken.
                    if nt < 0.6:
                        row["kind"] = "representation"
                    elif only_repo or only_ccc:
                        row["kind"] = "nodes-changed"
                    elif nt < 0.99:
                        row["kind"] = "structural"
                    elif mo < 1.0:
                        row["kind"] = "model-weights"
                    elif row.get("widgets_differ"):
                        row["kind"] = "widget-values"
                    else:
                        row["kind"] = "other"

            fields = rec.get("fields") or {}
            entry = repo[stem].get("entry") or {}
            moved = [f for f in COMPARE_FIELDS if f in entry and entry[f] != fields.get(f)]
            if moved:
                row["fields_differ"] = moved
            dist = entry.get("includeOnDistributions")
            cloud = fields.get("works_on_cloud")
            if dist is not None or cloud is not None:
                # same derivation sync_to_ccc writes (policy 2026-12-03); ledger override wins
                expect = common.works_on_cloud_for(entry, ledger.get(stem))
                row["platform"] = {
                    "repo_includeOnDistributions": dist, "ccc_works_on_cloud": cloud,
                    "ccc_available_surfaces": fields.get("available_surfaces"),
                    "agree": None if cloud is None else (expect == cloud),
                }
            row["translations"] = len(fields.get("translations") or {})
            row["min_comfyui_version"] = fields.get("min_comfyui_version")
        counts[row["status"]] += 1
        rows.append(row)

    out = {"_generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
           "counts": dict(counts), "rows": rows,
           "orphan_records": map_doc.get("orphans") or [],
           "unmapped_templates": sorted(set(repo) - set(mapped))}
    (root / MIRROR / "diff.json").write_text(json.dumps(out, indent=1, sort_keys=True) + "\n")

    lines = ["# Template library vs Content Catalog", "",
             f"generated {out['_generated_at']}", "",
             "| status | templates |", "|---|---|"]
    for status, n in sorted(counts.items()):
        lines.append(f"| `{status}` | {n} |")
    kinds = collections.Counter(r.get("kind") for r in rows if r["status"] == "graph-differs")
    if kinds:
        lines += ["", "graph drift by kind:", "", "| kind | templates |", "|---|---|"]
        lines += [f"| `{k}` | {n} |" for k, n in sorted(kinds.items(), key=lambda kv: -kv[1])]
    plat = [r for r in rows if r.get("platform")]
    plat_bad = [r for r in plat if r["platform"].get("agree") is False]
    plat_one_side = [r for r in plat if r["platform"].get("agree") is None]
    field_rows = [r for r in rows if r.get("fields_differ")]
    lines += ["", f"platform flag known on both sides: **{len(plat) - len(plat_one_side)}** of "
                  f"{len(plat)} templates · disagreeing: **{len(plat_bad)}** · one side missing: "
                  f"**{len(plat_one_side)}**",
              f"orphan records (in CCC, no template): **{len(out['orphan_records'])}**",
              f"templates with no CCC record: **{len(out['unmapped_templates'])}**", ""]
    for status in ("graph-differs", "no-record", "ccc-graph-missing", "record-missing-from-mirror"):
        picked = [r for r in rows if r["status"] == status]
        if not picked:
            continue
        picked.sort(key=lambda r: (r.get("kind") or "", r.get("node_type_jaccard") or 1))
        lines += [f"## {status} ({len(picked)})", ""]
        for r in picked[: args.report_limit]:
            extra = ""
            if r.get("kind"):
                extra += f" · {r['kind']}"
            if r.get("fields_differ"):
                extra += f" · fields: {', '.join(r['fields_differ'])}"
            if r.get("node_type_jaccard") is not None:
                extra += f" · nodes {r['repo_nodes']}→{r['ccc_nodes']} (j={r['node_type_jaccard']})"
            if r.get("only_in_repo"):
                extra += f" · only in repo: {', '.join(r['only_in_repo'][:3])}"
            if r.get("only_in_ccc"):
                extra += f" · only in CCC: {', '.join(r['only_in_ccc'][:3])}"
            lines.append(f"- `{r['stem']}` → {r.get('slug')}{extra}")
        if len(picked) > args.report_limit:
            lines.append(f"- … {len(picked) - args.report_limit} more in diff.json")
        lines.append("")
    if field_rows:
        lines += [f"## Metadata differences ({len(field_rows)})", ""]
        lines.extend(f"- `{r['stem']}` ({r['status']}) — {', '.join(r['fields_differ'])}"
                     for r in field_rows)
        lines.append("")
    if plat_bad:
        lines += [f"## platform disagrees ({len(plat_bad)})", "",
                  "`includeOnDistributions` (repo) vs `works_on_cloud` (catalog)", ""]
        for r in plat_bad:
            p = r["platform"]
            lines.append(f"- `{r['stem']}` → {r.get('slug')} · repo {p['repo_includeOnDistributions']}"
                         f" · ccc works_on_cloud={p['ccc_works_on_cloud']}"
                         f" · surfaces={p['ccc_available_surfaces']}")
        lines.append("")
    (root / MIRROR / "REPORT.md").write_text("\n".join(lines) + "\n")

    print(f"diff: {dict(counts)}")
    print(f"wrote {(root / MIRROR / 'diff.json').relative_to(root)} and REPORT.md")
    return 0


# --------------------------------------------------------------------------- status
def status(args, root: Path) -> int:
    recs = record_meta(root)
    map_path = root / MIRROR / "map.json"
    if not recs:
        print("mirror: empty — run `mirror.py pull`")
        return 1
    if map_path.exists():
        g = json.loads(map_path.read_text())["_generated_from"]
        print(f"mirror: {len(recs)} records | mapped {g['mapped']}/{g['templates']} templates "
              f"({g['by_rule']}) | orphans {g['orphan_records']}")
    else:
        print(f"mirror: {len(recs)} records | no map.json yet")
    d = root / MIRROR / "diff.json"
    if d.exists():
        print("diff:", json.loads(d.read_text())["counts"])
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--repo", default=".", type=Path)
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--stems", nargs="*", default=[])
    ap.add_argument("--report-limit", type=int, default=200)
    ap.add_argument("command", nargs="?", default="all",
                    choices=["all", "pull", "index", "diff", "status"])
    args = ap.parse_args()
    root = args.repo.resolve()
    if args.command in ("pull", "all"):
        rc = pull(args, root)
        if rc:
            return rc
    if args.command in ("index", "all"):
        rc = index(args, root)
        if rc:
            return rc
    if args.command in ("diff", "all"):
        return diff(args, root)
    if args.command == "status":
        return status(args, root)
    return 0


if __name__ == "__main__":
    sys.exit(main())
