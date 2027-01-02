#!/usr/bin/env python3
"""Audit / backfill the runnable page layer and sample examples for workflow records.

Commands:
  audit    Classify live workflow records that lack a complete Run form or examples.
  forms    Derive inputs/inputSchema/inputBindings/outputs/runnable from the API graph.
  examples Add one example from the template repo's own input/output files.

Facts come only from the workflow graph (template UI -> API conversion or the record's stored
API graph), templates/index.json, object_info.json and the repo's input/output files.

Examples:
  python scripts/ccc/backfill_page_layer.py audit
  python scripts/ccc/backfill_page_layer.py forms --uids-file /tmp/uids.json --change-id fix-ccc-page-layer-20261222
  python scripts/ccc/backfill_page_layer.py examples --uids-file /tmp/uids.json --change-id fix-ccc-page-layer-20261222 --write
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[2]
SCRATCH = Path(os.environ.get("HERMES_SCRATCH", Path.home() / ".hermes/cache/scratch"))
sys.path.insert(0, str(ROOT / "scripts" / "ccc"))
import ccc_common as common  # noqa: E402

BASE = "https://cloud.comfy.org/api/v1/catalog"
KEY = os.environ.get("CCC_API_KEY", "")
H = {"X-API-Key": KEY, "Accept": "application/json"}
SERVER = {
    "uid", "creator_uid", "owner_uid", "author_uid", "saved_by_uid", "digest", "edit_sequence",
    "revision_uid", "catalog_rev", "saved_at", "is_deleted", "expected_draft_rev",
    "expected_revision_uid", "byte_size", "content_hash", "hash_algorithm", "file_version_uid",
    "draft_generation", "first_published_at", "template_first_published_at",
}
PROMPT_TOKENS = {"prompt", "prompts", "text", "caption", "instructions", "instruction", "description", "question", "lyrics"}
SKIP_EXT = {".txt", ".svg"}
UPLOAD_MAX = int(os.environ.get("PAGE_LAYER_MAX_UPLOAD", str(7_500_000)))
COMMIT = os.environ.get("TEMPLATES_CDN_COMMIT", "0805a5fd8701985515e2893b040d670e897ebdcd")

op = requests.Session()
op.trust_env = False


def require_key():
    if not KEY:
        raise SystemExit("CCC_API_KEY is not set")


_STATE_CACHE = {"st": None}

def state(force=False):
    if _STATE_CACHE["st"] is not None and not force:
        return _STATE_CACHE["st"]
    for attempt in range(4):
        r = op.get(BASE + "/draft/staging", headers=H, params={"representation": "page", "limit": 1}, timeout=60)
        if r.status_code == 200:
            _STATE_CACHE["st"] = r.json()["state"]
            return _STATE_CACHE["st"]
        time.sleep(2 + attempt * 2)
    r.raise_for_status()


def draft_doc(uid):
    r = op.get(f"{BASE}/draft/items/{uid}", headers=H, timeout=60)
    r.raise_for_status()
    return r.json()


def put_doc(uid, out, rev_uid=None):
    for attempt in range(5):
        st = state()
        if not rev_uid or (attempt and draft_doc(uid).get("expected_revision_uid") != rev_uid):
            raise ValueError("cannot confirm unchanged page draft")
        payload = dict(out)
        payload["expected_draft_rev"] = st["draft_rev"]
        payload["expected_revision_uid"] = rev_uid
        idem = "ccc-put-" + hashlib.sha256((uid + str(rev_uid) + json.dumps(payload, sort_keys=True)).encode()).hexdigest()[:32]
        r = op.put(f"{BASE}/draft/items/{uid}", headers={**H, "Idempotency-Key": idem}, json=payload, timeout=120)
        if r.status_code == 200:
            return r
        if r.status_code in (409, 429, 503):
            _STATE_CACHE["st"] = None
            time.sleep(2 + attempt * 2)
            continue
        return r
    return r


def upload_media(uid, role, name, path, change):
    st = state()
    sha = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    idem = "ccc-media-" + hashlib.sha256((uid + role + name + sha + str(st["draft_rev"]) + change).encode()).hexdigest()[:32]
    with open(path, "rb") as fh:
        r = op.post(
            BASE + "/draft/media",
            headers={**H, "Idempotency-Key": idem},
            data={"expected_draft_rev": str(st["draft_rev"]), "originating_entity_uid": uid,
                  "role": role, "name": name, "change_id": change},
            files={"file": (Path(path).name, fh)},
            timeout=300,
        )
    if r.status_code != 201:
        raise RuntimeError(f"upload media {r.status_code}: {r.text[:250]}")
    resp = r.json()
    return {"src": "r2", "id": resp["uid"],
            "file_version_uid": resp.get("revision_uid") or resp.get("file_version_uid"),
            "name": resp.get("name") or name}


def replace_api_media(uid, api_ref, api_path, change):
    md = op.get(f"{BASE}/draft/items/{api_ref['id']}", headers=H, timeout=60).json()
    md = md.get("data") or md
    sha = hashlib.sha256(api_path.read_bytes()).hexdigest()
    if md.get("content_hash") == sha:
        return md.get("revision_uid") or md.get("expected_revision_uid")
    st = state()
    idem = "ccc-media-put-" + hashlib.sha256((api_ref["id"] + api_ref["name"] + sha + str(st["draft_rev"]) + str(md.get("expected_revision_uid"))).encode()).hexdigest()[:32]
    with open(api_path, "rb") as fh:
        r = op.put(
            f"{BASE}/draft/media/{api_ref['id']}/file",
            headers={**H, "Idempotency-Key": idem},
            data={"expected_draft_rev": str(st["draft_rev"]),
                  "expected_revision_uid": md.get("expected_revision_uid"),
                  "name": api_ref["name"], "change_id": change},
            files={"file": (api_path.name, fh)},
            timeout=300,
        )
    if r.status_code != 200:
        raise RuntimeError(f"replace api media {r.status_code}: {r.text[:250]}")
    resp = r.json()
    return resp.get("revision_uid") or resp.get("file_version_uid")


def load_json(path):
    return json.loads(Path(path).read_text())


def load_index():
    ents = {}
    def walk(n):
        if isinstance(n, dict):
            if isinstance(n.get("name"), str) and ("description" in n or "title" in n):
                ents[n["name"]] = n
            for v in n.values():
                walk(v)
        elif isinstance(n, list):
            for x in n:
                walk(x)
    walk(load_json(ROOT / "templates" / "index.json"))
    return ents


def load_oi():
    p = ROOT / ".ccc-work" / "object_info.json"
    if not p.exists():
        raise SystemExit(f"missing {p}; cache object_info from a local ComfyUI: curl http://127.0.0.1:8188/api/object_info > {p}")
    return load_json(p)


def fetch_media(ref):
    if not isinstance(ref, dict) or not ref.get("id") or not ref.get("file_version_uid"):
        return None
    r = op.get(f"{BASE}/media/{ref['id']}/{ref['file_version_uid']}", headers=H, timeout=120)
    if r.status_code != 200:
        raise RuntimeError(f"fetch media {r.status_code}")
    return r.json()


def record_api_graph(d):
    wv = (d.get("workflow_versions") or [{}])[0] if d.get("workflow_versions") else {}
    ref = wv.get("api") if isinstance(wv, dict) else None
    return fetch_media(ref) if ref else None


def template_api_graph(stem, oi, change, cache_dir):
    if not stem or not (ROOT / "templates" / f"{stem}.json").exists():
        return None
    return common.ui_to_api(ROOT, stem, cache_dir, oi, cache=True)


def kind_map(mt):
    mt = (mt or "").lower()
    if mt == "video":
        return ("video", "images", "video")
    if mt == "audio":
        return ("audio", "audio", "audio")
    if mt == "text":
        return ("text", "text", "text")
    if mt in ("3d", "mesh", "glb", "gltf"):
        return ("mesh", "3d", "3d")
    return ("image", "images", "image")


def media_inputs_from_api(api):
    ins, props, binds, vals, files = {}, {}, {}, {}, {}
    items = []
    for nid, node in (api or {}).items():
        if not isinstance(node, dict):
            continue
        ct = node.get("class_type") or ""
        mt = target = None
        if ct.startswith("LoadImage"):
            mt = "image"
            target = "image" if "image" in (node.get("inputs") or {}) else None
        elif ct.startswith("LoadVideo") or ct.startswith("VHS_LoadVideo"):
            mt = "video"
        elif ct.startswith("LoadAudio"):
            mt = "audio"
            target = "audio" if "audio" in (node.get("inputs") or {}) else None
        if not mt:
            continue
        inp = node.get("inputs") or {}
        if target is None:
            for k, v in inp.items():
                if isinstance(v, str) and v.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".mp4", ".mov", ".webm", ".mp3", ".wav", ".flac", ".ogg", ".m4a")):
                    target = k
                    break
        if target is None:
            for k in ("image", "file", "video", "video_path", "audio", "audio_file", "images"):
                if k in inp:
                    target = k
                    break
        if target is None:
            continue
        if not isinstance(inp.get(target), str):
            continue
        items.append((str(nid), mt, target, inp.get(target)))
    try:
        items.sort(key=lambda x: int(x[0]))
    except Exception:
        pass
    counts = Counter()
    for nid, mt, target, fn in items:
        counts[mt] += 1
        n = counts[mt]
        name = mt if n == 1 else f"{mt}_{n}"
        label = {"image": "Image", "video": "Source video" if n == 1 else f"Video {n}", "audio": "Audio"}.get(mt, mt.title())
        if mt != "video" and n > 1:
            label = f"{label} {n}"
        ins[name] = {"advanced": False, "control": "media", "help": "", "hidden": False,
                     "label": label, "maxUploadBytes": 26214400, "urlUpload": mt}
        props[name] = {"format": "uri", "pattern": "^https://", "type": "string"}
        binds[name] = {"encoding": "cloud-asset", "mediaKind": mt,
                       "targets": [{"inputName": target, "nodeId": nid}]}
        if fn:
            vals[name] = f"https://cdn.jsdelivr.net/gh/Comfy-Org/workflow_templates@{COMMIT}/input/{fn}"
            files[name] = fn
    return ins, props, binds, vals, files


def find_prompt_from_api(api):
    cands = []
    skip = {"SaveImage", "SaveVideo", "SaveAudio", "PreviewImage", "SaveGLB", "LoadImage", "LoadVideo", "LoadAudio"}
    def add(nodeid, key, val, cls, promptish=True, weight=0):
        cands.append({"nodeId": str(nodeid), "inputName": key, "default": val, "score": (1000 if promptish else 0) + weight + min(len(val), 5000), "nid_int": int(nodeid) if str(nodeid).isdigit() else 999999})
    for nid, n in (api or {}).items():
        if not isinstance(n, dict):
            continue
        ct = n.get("class_type") or ""
        inp = n.get("inputs") or {}
        if ct in skip:
            continue
        # direct literal prompt-like keys
        for k, v in inp.items():
            kl = k.lower()
            toks = set(kl.replace("-", "_").split("_")) | set(re.split(r"[^a-z0-9]+", kl))
            if not (toks & PROMPT_TOKENS):
                continue
            if "negative" in kl or "system" in kl:
                continue
            if isinstance(v, str) and not v.startswith("http") and not v.lower().endswith((".png", ".jpg", ".jpeg", ".mp4", ".webp", ".json", ".safetensors", ".glb", ".mp3", ".wav", ".flac")):
                add(nid, k, v, ct, weight=50)
            elif isinstance(v, list) and len(v) == 2:
                src = (api or {}).get(str(v[0]))
                if isinstance(src, dict):
                    sinp = src.get("inputs") or {}
                    sval = sinp.get("value") if isinstance(sinp.get("value"), str) else sinp.get("text") if isinstance(sinp.get("text"), str) else None
                    if sval is not None:
                        add(v[0], "value" if "value" in sinp else "text", sval, src.get("class_type") or "", weight=60)
        # primitive text nodes (local templates keep prompts in PrimitiveStringMultiline.value)
        if "String" in ct or "Text" in ct:
            for k in ("value", "text"):
                v = inp.get(k)
                if isinstance(v, str) and not v.startswith("http"):
                    add(nid, k, v, ct, weight=20)
    if not cands:
        return None
    # winner: highest score; ties prefer earlier node id (caption before lyrics)
    cands.sort(key=lambda c: (-c["score"], c["nid_int"]))
    best = cands[0]
    # avoid obvious tiny junk unless it is an explicit prompt key
    if len(best["default"]) < 4 and best["score"] < 1000:
        return None
    return {"nodeId": best["nodeId"], "inputName": best["inputName"], "default": best["default"]}

def outputs_from_api(api, entry=None, d=None):
    pri = []
    for nid, node in (api or {}).items():
        if not isinstance(node, dict):
            continue
        ct = node.get("class_type") or ""
        kind = None
        if ct.startswith(("SaveVideo", "SaveWEBM", "SaveAnimatedVideo")) or ct == "VHS_VideoCombine":
            kind = "video"
        elif ct.startswith(("SaveImage", "SaveSVG", "SaveAnimatedWEBP", "SaveAnimatedPNG")):
            kind = "image"
        elif ct.startswith("SaveAudio"):
            kind = "audio"
        elif ct.startswith(("SaveGLB", "SaveMesh", "Save3D")):
            kind = "3d"
        elif ct.startswith("SaveText"):
            kind = "text"
        elif ct.startswith("Preview3D"):
            kind = "3d"
        elif ct.startswith("PreviewImage"):
            kind = "image"
        if kind:
            is_save = ct.startswith("Save") or ct == "VHS_VideoCombine"
            pri.append((0 if is_save else 1, int(nid) if str(nid).isdigit() else 99999, str(nid), kind))
    pri.sort(key=lambda x: (x[0], x[1]))
    save_pri = [x for x in pri if x[0] == 0]
    preview_pri = [x for x in pri if x[0] == 1]
    # Prefer explicit Save* nodes, then repo io outputs, then Preview fallbacks.
    pri = save_pri
    if not pri and entry:
        io_out = []
        for o in (entry.get("io") or {}).get("outputs") or []:
            nid = str(o.get("nodeId"))
            oid, okey, okind = kind_map(o.get("mediaType") or o.get("nodeType"))
            kc = sum(1 for x in io_out if x.get("kind") == okind) + 1
            io_out.append({"id": oid if kc == 1 else f"{oid}-{kc}", "key": okey, "kind": okind, "nodeId": nid})
        if io_out:
            return io_out[:4]
    if not pri:
        pri = preview_pri
    out = []
    kind_counts = Counter()
    for _, _, nid, kind in pri:
        oid, okey, okind = kind_map(kind)
        if any(x["kind"] == okind and str(x["nodeId"]) == nid for x in out):
            continue
        kind_counts[okind] += 1
        unique_id = oid if kind_counts[okind] == 1 else f"{oid}-{kind_counts[okind]}"
        out.append({"id": unique_id, "key": okey, "kind": okind, "nodeId": nid})
    if out:
        return out[:4]
    # last resort: existing generation/output type
    if d:
        gen = (d.get("output_type") or d.get("generation_type") or "").lower()
        for k in ("video", "audio", "image", "3d", "text"):
            if k in gen:
                oid, okey, okind = kind_map(k)
                return [{"id": oid, "key": okey, "kind": okind, "nodeId": "0"}]
    return []


def form_complete(d):
    return bool(d.get("runnable") and isinstance(d.get("inputs"), dict) and d["inputs"]
                and isinstance(d.get("inputSchema"), dict) and (d["inputSchema"].get("properties") or {})
                and isinstance(d.get("inputBindings"), dict) and d["inputBindings"]
                and isinstance(d.get("outputs"), list) and d["outputs"])


def remove_bogus_prompt(out, api=None):
    props = (out.get("inputSchema") or {}).get("properties") or {}
    binds = out.get("inputBindings") or {}
    for field in ("prompt",):
        b = binds.get(field)
        if not b:
            continue
        targets = b.get("targets") or []
        ok = True
        for t in targets:
            iname = t.get("inputName") or ""
            toks = set(re.split(r"[^a-z0-9]+", iname.lower().replace("-", "_")))
            if toks & PROMPT_TOKENS:
                continue
            # UI-converted local templates keep prompts in PrimitiveString*.value
            node = (api or {}).get(str(t.get("nodeId"))) or {}
            ct = node.get("class_type") or ""
            if iname == "value" and any(x in ct for x in ("String", "Text")):
                continue
            ok = False
        if not ok:
            binds.pop(field, None)
            props.pop(field, None)
            ins = out.get("inputs")
            if isinstance(ins, dict):
                ins.pop(field, None)
            req = (out.get("inputSchema") or {}).get("required")
            if isinstance(req, list) and field in req:
                req.remove(field)


def repair_file_paths(entry):
    """Return available repo output/input files keyed by basename."""
    out = {}
    for p in (ROOT / "output").rglob("*"):
        if p.is_file():
            out.setdefault(p.name, p)
    return out


def prepare_example_files(stem, out_path, workdir):
    from PIL import Image
    workdir.mkdir(parents=True, exist_ok=True)
    ext = out_path.suffix.lower()
    if ext in (".txt", ".svg"):
        raise RuntimeError(f"unsupported output media type {ext}")
    # audio uploads only accept verified codecs (MP3/MP4/WebM); convert FLAC/WAV/OGG/M4A -> MP3
    if ext in (".flac", ".wav", ".ogg", ".m4a"):
        out_file = workdir / f"{stem}-example.mp3"
        subprocess.run(["ffmpeg", "-y", "-i", str(out_path), "-b:a", "192k", str(out_file)],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if out_file.stat().st_size > UPLOAD_MAX:
            subprocess.run(["ffmpeg", "-y", "-i", str(out_path), "-b:a", "96k", str(out_file)],
                           check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if out_file.stat().st_size > UPLOAD_MAX:
            raise RuntimeError("audio still oversized after conversion")
    elif out_path.stat().st_size > UPLOAD_MAX:
        if ext in (".mp4", ".mov", ".webm"):
            target = workdir / f"{stem}-example.mp4"
            for crf in (23, 26, 29, 32, 35):
                subprocess.run(
                    ["ffmpeg", "-y", "-i", str(out_path), "-c:v", "libx264", "-crf", str(crf),
                     "-preset", "medium", "-vf", "scale='min(1280,iw)':-2", "-c:a", "aac",
                     "-b:a", "128k", "-movflags", "+faststart", str(target)],
                    check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
                if target.stat().st_size <= UPLOAD_MAX:
                    break
            if target.stat().st_size > UPLOAD_MAX:
                raise RuntimeError("video still oversized after re-encode")
            out_file = target
        elif ext in (".mp3", ".wav", ".flac", ".ogg", ".m4a"):
            out_file = workdir / f"{stem}-example.mp3"
            subprocess.run(["ffmpeg", "-y", "-i", str(out_path), "-b:a", "128k", str(out_file)],
                           check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if out_file.stat().st_size > UPLOAD_MAX:
                raise RuntimeError("audio still oversized")
        elif ext in (".png", ".jpg", ".jpeg", ".webp"):
            im = Image.open(out_path).convert("RGB")
            im.thumbnail((1600, 1600))
            out_file = workdir / f"{stem}-example.jpg"
            im.save(out_file, "JPEG", quality=88)
            if out_file.stat().st_size > UPLOAD_MAX:
                out_file = workdir / f"{stem}-example.webp"
                im.save(out_file, "WEBP", quality=80)
            if out_file.stat().st_size > UPLOAD_MAX:
                raise RuntimeError("image still oversized")
        else:
            raise RuntimeError(f"output too large for upload: {out_path.name} {out_path.stat().st_size}")
    else:
        out_file = workdir / f"{stem}-example{ext}"
        shutil.copyfile(out_path, out_file)
    # still thumbnail
    still = workdir / f"{stem}-still.webp"
    def save_webp(im):
        im = im.convert("RGB")
        im.thumbnail((960, 960))
        for q in (90, 85, 80, 75, 70, 65, 60, 55, 50, 45, 40):
            im.save(still, "WEBP", quality=q)
            if still.stat().st_size <= 160 * 1024:
                break
    if ext in (".mp4", ".mov", ".webm"):
        frame = workdir / f"{stem}-frame.png"
        subprocess.run(["ffmpeg", "-y", "-ss", "1", "-i", str(out_path), "-frames:v", "1", str(frame)],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        save_webp(Image.open(frame))
    elif ext in (".png", ".jpg", ".jpeg", ".webp"):
        save_webp(Image.open(out_path))
    else:
        cover = ROOT / "templates" / f"{stem}-1.webp"
        if not cover.exists():
            raise RuntimeError("no template cover for example still")
        save_webp(Image.open(cover))
    return out_file, still


def build_example_values(d, api, entry, slug):
    props = (d.get("inputSchema") or {}).get("properties") or {}
    binds = d.get("inputBindings") or {}
    values = {}
    input_files = []
    required = (d.get("inputSchema") or {}).get("required") or []
    node_file = {str(x.get("nodeId")): x.get("file") for x in ((entry.get("io") or {}).get("inputs") or []) if isinstance(x, dict) and x.get("file")}
    for name, prop in props.items():
        if not isinstance(prop, dict):
            continue
        if prop.get("format") == "uri":
            b = binds.get(name) or {}
            fn = None
            for t in b.get("targets") or []:
                node = (api or {}).get(str(t.get("nodeId"))) or {}
                lit = (node.get("inputs") or {}).get(t.get("inputName"))
                if isinstance(lit, str) and (ROOT / "input" / lit).exists():
                    fn = lit
                    break
                fn2 = node_file.get(str(t.get("nodeId")))
                if fn2 and (ROOT / "input" / fn2).exists():
                    fn = fn2
                    break
                if lit: fn = lit if (ROOT / "input" / lit).exists() else None
            if fn and (ROOT / "input" / fn).exists():
                values[name] = f"https://cdn.jsdelivr.net/gh/Comfy-Org/workflow_templates@{COMMIT}/input/{fn}"
                if fn not in input_files:
                    input_files.append(fn)
        elif name == "prompt" and isinstance(prop.get("default"), str):
            values[name] = prop["default"]
    for name in required:
        if name in values:
            continue
        prop = props.get(name)
        if not isinstance(prop, dict) or prop.get("format") == "uri":
            continue
        if prop.get("default") not in (None, ""):
            values[name] = prop.get("default")
            continue
        b = binds.get(name) or {}
        for t in b.get("targets") or []:
            node = (api or {}).get(str(t.get("nodeId"))) or {}
            lit = (node.get("inputs") or {}).get(t.get("inputName"))
            if isinstance(lit, str) and lit and not lit.startswith("http") and not lit.lower().endswith((".png", ".jpg", ".mp4", ".webp", ".mp3", ".wav", ".flac")):
                values[name] = lit
                break
    return values, input_files


def cmd_audit(args):
    require_key()
    ents = load_index()
    items = []
    cursor = ""
    while True:
        q = {"kind": "WORKFLOW", "limit": 100}
        if cursor:
            q["cursor"] = cursor
        r = op.get(BASE + "/items", headers=H, params=q, timeout=120)
        r.raise_for_status()
        d = r.json()
        batch = d.get("items") or []
        items += batch
        cursor = d.get("next_cursor") or ""
        if not cursor or not batch:
            break
    rows = []
    for it in items:
        d = it.get("data") or it
        tn = d.get("template_name")
        rows.append({
            "uid": it.get("uid"), "slug": d.get("slug"), "title": d.get("title"),
            "template_name": tn, "mapped": bool(tn and tn in ents),
            "form_complete": form_complete(d), "has_examples": bool(d.get("examples")),
            "surfaces": d.get("available_surfaces") or [],
        })
    nf = [r for r in rows if not r["form_complete"]]
    ne = [r for r in rows if not r["has_examples"]]
    print(json.dumps({"total": len(rows), "missing_form": len(nf), "missing_examples": len(ne),
                      "missing_both": sum(1 for r in rows if not r["form_complete"] and not r["has_examples"])}, indent=1))
    if args.json:
        Path(args.json).write_text(json.dumps(rows, ensure_ascii=False, indent=1))
    return 0


def load_target_uids(args):
    if args.uids_file:
        x = load_json(args.uids_file)
        return x.get("uids") if isinstance(x, dict) else x
    return None


def cmd_forms(args):
    require_key()
    SCRATCH.mkdir(parents=True, exist_ok=True)
    ents = load_index(); oi = load_oi()
    change = args.change_id
    uids = load_target_uids(args)
    if not uids:
        raise SystemExit("forms requires --uids-file")
    cache_dir = SCRATCH / "page_layer_cache"
    report = open(SCRATCH / os.environ.get("PAGE_LAYER_FORMS_REPORT", "page_layer_forms_report.jsonl"), "a")
    def log(o):
        report.write(json.dumps(o, ensure_ascii=False) + "\n"); report.flush()
    stats = Counter()
    for i, uid in enumerate(uids):
        try:
            d = draft_doc(uid)
            if form_complete(d):
                stats["already"] += 1; log({"uid": uid, "status": "already"}); continue
            # Cloud Run form is only valid for templates offered on Cloud (cloud_templates surface +
            # works_on_cloud). Local-only / license-restricted templates may carry examples but no form.
            if not ("cloud_templates" in (d.get("available_surfaces") or []) and d.get("works_on_cloud") is True):
                stats["skip_not_cloud_runnable"] += 1
                log({"uid": uid, "title": d.get("title"), "status": "skip", "reason": "not cloud-runnable (no cloud_templates surface or works_on_cloud != true)"})
                continue
            # complete form except runnable flag: no graph work needed
            if (d.get("inputs") and d.get("inputBindings") and (d.get("inputSchema") or {}).get("properties")
                    and isinstance(d.get("outputs"), list) and d.get("outputs") and d.get("runnable") is not True):
                wv0 = (d.get("workflow_versions") or [{}])[0] if d.get("workflow_versions") else {}
                if not (isinstance(wv0, dict) and wv0.get("api")):
                    stats["skip_download_only"] += 1
                    log({"uid": uid, "title": d.get("title"), "status": "skip", "reason": "no API workflow file (download-only page cannot offer Run)"})
                    continue
                out = {k: v for k, v in d.items() if k not in SERVER}
                out["runnable"] = True
                out["change_id"] = change
                if args.write:
                    r = put_doc(uid, out, d.get("expected_revision_uid"))
                    stats["updated" if r.status_code == 200 else "failed"] += 1
                    log({"uid": uid, "title": d.get("title"), "status": "updated" if r.status_code == 200 else "failed", "changed": ["runnable"]})
                else:
                    stats["would_update"] += 1
                    log({"uid": uid, "title": d.get("title"), "status": "dry", "changed": ["runnable"]})
                continue
            stem = d.get("template_name")
            entry = ents.get(stem) if stem else None
            versions = d.get("workflow_versions") or []
            if not versions or not isinstance(versions[0], dict):
                stats["skip_no_version"] += 1
                log({"uid": uid, "status": "skip", "reason": "no workflow version"})
                continue
            wv = versions[0]
            update_api = args.refresh_api or not wv.get("api")
            if update_api:
                api = template_api_graph(stem, oi, change, cache_dir) if entry else None
            else:
                api = record_api_graph(d)
            if not api:
                stats["skip_no_graph"] += 1
                log({"uid": uid, "title": d.get("title"), "status": "skip", "reason": "no API graph / conversion failed"})
                continue
            out = {k: v for k, v in d.items() if k not in SERVER}
            changed = []
            # Rebuild only missing form parts; keep existing inputs if present.
            needs_inputs = update_api or not (out.get("inputs") and out.get("inputBindings")
                                              and (out.get("inputSchema") or {}).get("properties"))
            if needs_inputs:
                ins, props, binds, vals, _files = media_inputs_from_api(api)
                pr = find_prompt_from_api(api)
                if pr:
                    pval = pr["default"][:16384]
                    ins["prompt"] = {"advanced": False, "control": "text-area", "help": "", "hidden": False, "label": "Prompt"}
                    props["prompt"] = {"default": pval, "maxLength": max(16384, len(pval)), "type": "string"}
                    binds["prompt"] = {"encoding": "scalar", "targets": [{"inputName": pr["inputName"], "nodeId": pr["nodeId"]}]}
                    vals["prompt"] = pval
                if not ins:
                    stats["skip_no_controls"] += 1
                    log({"uid": uid, "title": d.get("title"), "status": "skip", "reason": "no media/prompt input in graph"})
                    continue
                out["inputs"] = ins
                req = [k for k in ins if k != "prompt" or (props.get("prompt") or {}).get("default")]
                out["inputSchema"] = {"additionalProperties": False, "properties": props,
                                      "required": req, "type": "object"}
                out["inputBindings"] = binds
                out["existing_values"] = vals  # used only for example values below
                changed += ["inputs", "inputSchema", "inputBindings"]
            outs = None if update_api else out.get("outputs")
            outs = outs or outputs_from_api(api, entry, d)
            if not outs:
                stats["skip_no_output"] += 1
                log({"uid": uid, "title": d.get("title"), "status": "skip", "reason": "no output node in graph"})
                continue
            if out.get("outputs") != outs:
                out["outputs"] = outs; changed.append("outputs")
            remove_bogus_prompt(out, api)
            if out.get("runnable") is not True:
                out["runnable"] = True; changed.append("runnable")
            kinds = sorted({o.get("kind") for o in outs if isinstance(o, dict) and o.get("kind")})
            out["output_type"] = kinds[0] if len(kinds) == 1 else ("mixed" if kinds else out.get("output_type") or "image")
            if len(kinds) == 1:
                out["generation_type"] = {"image": "generate-images", "video": "generate-videos", "audio": "audio", "text": "text", "3d": "3d"}.get(kinds[0], "mixed")
            changed += ["output_type", "generation_type"]
            if update_api:
                changed.append("workflow_versions[0].api")
                if args.write:
                    api_path = SCRATCH / f"conv_{stem}.api.json"
                    api_path.write_text(json.dumps(api, ensure_ascii=False, indent=1) + "\n")
                    if wv.get("api"):
                        new_fv = replace_api_media(uid, wv["api"], api_path, change)
                        ref = {**wv["api"], "file_version_uid": new_fv}
                    else:
                        name = f"{out.get('slug') or stem}/workflow-api-v1.json"
                        ref = upload_media(uid, "workflow-api-0", name, api_path, change)
                    out["workflow_versions"] = [{**wv, "api": ref}, *versions[1:]]
            # example values for already-present examples that lack values
            # (only when the form now exists; use literal defaults/media URLs)
            vals = out.pop("existing_values", None)
            if vals and out.get("examples"):
                exs = []
                for ex in out["examples"]:
                    if not ex.get("values"):
                        ex = dict(ex); ex["values"] = vals
                    exs.append(ex)
                if exs != out["examples"]:
                    out["examples"] = exs; changed.append("examples")
            out["change_id"] = change
            if args.write:
                r = put_doc(uid, out, d.get("expected_revision_uid"))
                if r.status_code == 200:
                    stats["updated"] += 1
                    log({"uid": uid, "title": d.get("title"), "status": "updated", "changed": changed,
                         "inputs": list((out.get("inputs") or {}).keys()), "outputs": [o.get("kind") for o in outs]})
                else:
                    stats["failed"] += 1
                    log({"uid": uid, "title": d.get("title"), "status": "failed", "code": r.status_code, "reason": r.text[:300], "changed": changed})
            else:
                stats["would_update"] += 1
                log({"uid": uid, "title": d.get("title"), "status": "dry", "changed": changed,
                     "inputs": list((out.get("inputs") or {}).keys()), "outputs": [o.get("kind") for o in outs]})
        except Exception as e:
            stats["error"] += 1
            log({"uid": uid, "status": "error", "reason": f"{type(e).__name__}: {str(e)[:250]}"})
        if (i + 1) % 10 == 0:
            print(i + 1, "/", len(uids), dict(stats), flush=True)
    report.close()
    print("DONE forms", dict(stats), flush=True)
    return int(bool(stats["failed"] or stats["error"]))


def cmd_examples(args):
    require_key()
    SCRATCH.mkdir(parents=True, exist_ok=True)
    ents = load_index(); oi = load_oi()
    change = args.change_id
    uids = load_target_uids(args)
    if not uids:
        raise SystemExit("examples requires --uids-file")
    workdir = SCRATCH / "page_layer_examples"; workdir.mkdir(exist_ok=True)
    report = open(SCRATCH / os.environ.get("PAGE_LAYER_EXAMPLES_REPORT", "page_layer_examples_report.jsonl"), "a")
    def log(o):
        report.write(json.dumps(o, ensure_ascii=False) + "\n"); report.flush()
    stats = Counter()
    outputs_by_name = repair_file_paths(None)
    cache_dir = SCRATCH / "page_layer_cache"
    for i, uid in enumerate(uids):
        try:
            d = draft_doc(uid)
            if d.get("examples"):
                stats["already"] += 1; log({"uid": uid, "status": "already"}); continue
            stem = d.get("template_name")
            entry = ents.get(stem) if stem else None
            if not entry:
                stats["skip_unmapped"] += 1; log({"uid": uid, "title": d.get("title"), "status": "skip", "reason": "no repo template entry"}); continue
            candidates = []
            for o in ((entry.get("io") or {}).get("outputs") or []):
                if isinstance(o, dict) and o.get("file"):
                    p = outputs_by_name.get(Path(o["file"]).name)
                    if p:
                        candidates.append(p)
            if not candidates:
                for p in (ROOT / "output").glob(f"{stem}.*"):
                    if p.is_file():
                        candidates.append(p)
            # prefer non-svg/txt, first existing
            candidates = sorted(set(candidates), key=lambda p: (p.suffix.lower() in (".svg", ".txt"), p.name))
            if not candidates:
                stats["skip_no_output_asset"] += 1
                log({"uid": uid, "title": d.get("title"), "stem": stem, "status": "skip", "reason": "no repo output asset"}); continue
            out_path = candidates[0]
            if out_path.suffix.lower() in SKIP_EXT:
                stats["skip_unsupported_output"] += 1
                log({"uid": uid, "title": d.get("title"), "stem": stem, "status": "skip", "reason": f"unsupported output type {out_path.suffix}"}); continue
            out_file, still_file = prepare_example_files(stem, out_path, workdir)
            ext = out_path.suffix.lower()
            kind = ("video" if ext in (".mp4", ".mov", ".webm") else
                    "audio" if ext in (".mp3", ".wav", ".flac", ".ogg", ".m4a") else
                    "3d" if ext in (".glb", ".gltf", ".obj") else "image")
            slug = d.get("slug") or stem
            media_ref = still_ref = None
            if args.write:
                media_ref = upload_media(uid, "example-0-media",
                                         f"{slug}/example-1-output{out_file.suffix}", out_file, change)
                still_ref = upload_media(uid, "example-0-static-thumb",
                                         f"{slug}/example-1-output-still.webp", still_file, change)
            api = None
            try:
                api = template_api_graph(stem, oi, change, cache_dir)
            except Exception:
                api = None
            if api is None:
                try:
                    api = record_api_graph(d)
                except Exception:
                    api = None
            values, input_files = build_example_values(d, api, entry, slug)
            prompt = values.get("prompt")
            parts = [f"Output: {out_path.relative_to(ROOT).as_posix()}"]
            if input_files:
                parts.append("Input: " + ", ".join(input_files))
            if prompt:
                parts.append("Prompt:\n" + prompt)
            ex = {
                "title": entry.get("title") or d.get("title") or stem,
                "description": "\n\n".join(parts),
                "media": media_ref,
                "static_thumb": still_ref,
                "name": f"workflows/{slug}-example-1",
                "presentation": {"mediaKind": kind, "sampleOnly": False},
                "tags": [],
            }
            if values:
                ex["values"] = values
            out = {k: v for k, v in d.items() if k not in SERVER}
            out["examples"] = [ex]
            out["change_id"] = change
            if args.write:
                r = put_doc(uid, out, d.get("expected_revision_uid"))
                if r.status_code == 200:
                    stats["updated"] += 1
                    log({"uid": uid, "title": d.get("title"), "stem": stem, "status": "updated", "media": media_ref["id"], "kind": kind, "values": list(values.keys())})
                else:
                    stats["failed"] += 1
                    log({"uid": uid, "title": d.get("title"), "stem": stem, "status": "failed", "code": r.status_code, "reason": r.text[:300]})
            else:
                stats["would_update"] += 1
                log({"uid": uid, "title": d.get("title"), "stem": stem, "status": "dry", "output": out_path.name, "kind": kind})
        except Exception as e:
            stats["error"] += 1
            log({"uid": uid, "title": d.get("title"), "status": "error", "reason": f"{type(e).__name__}: {str(e)[:250]}"})
        if (i + 1) % 5 == 0:
            print(i + 1, "/", len(uids), dict(stats), flush=True)
    report.close()
    print("DONE examples", dict(stats), flush=True)
    return int(bool(stats["failed"] or stats["error"]))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    pa = sub.add_parser("audit", help="classify live workflow pages missing forms/examples")
    pa.add_argument("--json", default="", help="write full audit rows to this JSON file")
    for name in ("forms", "examples"):
        p = sub.add_parser(name, help=("backfill runnable form fields" if name == "forms" else "add sample outputs from repo files"))
        p.add_argument("--uids-file", default="", help="JSON array or {uids:[...]}")
        p.add_argument("--change-id", required=True)
        p.add_argument("--write", action="store_true")
        if name == "forms":
            p.add_argument("--refresh-api", action="store_true")
    args = ap.parse_args()
    if args.command == "audit":
        return cmd_audit(args)
    if args.command == "forms":
        return cmd_forms(args)
    return cmd_examples(args)


if __name__ == "__main__":
    sys.exit(main())
