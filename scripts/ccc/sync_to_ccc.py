#!/usr/bin/env python3
"""Upsert workflow_templates entries into the Comfy Content Catalog (CCC) as DRAFTS.

Design notes (read before changing anything)
--------------------------------------------
* This tool can only write DRAFTS. The catalog refuses API keys on /draft/staging and
  /draft/publish (403 "API keys cannot stage or publish catalog changes"). A human clicks
  Approve -> Final review -> Publish in https://comfy.org/admin/catalog.
* A record is identified by `template_name` (the template file stem). Records created by an
  older import carry `template_name: null`; this tool never touches those, and never creates a
  second record for a stem it already finds.
* `expected_draft_rev` is ONE global CAS token for the whole draft, so two syncs running at the
  same time 409 each other. Run one local writer at a time. This tool
  retries 409/503 with backoff.
* The catalog does not dedupe slugs. The slug is derived deterministically from the stem and is
  only used on create; an existing record keeps its slug.
* Examples are NOT produced here: an honest example has to be a real output of the graph, which
  means a paid Cloud run. This tool only writes the record document (copy, tags, graph pair,
  covers). Existing `examples` on an update are preserved untouched.
* Copy is split by authorship. Short copy (title/description/tags/model_labels) comes from
  `templates/index.json`, which the site renders. Long-form copy (`long_description`, `faq`,
  `use_cases`, `runnable`, `compatibility`) is authored in the catalog and snapshotted into
  `scripts/ccc/records.json` by `pull_records.py`; the sync writes that snapshot back verbatim
  and never invents a value for it. Until this, every sync overwrote `long_description` with the
  160-character index blurb.
* A record whose composed document equals what the catalog already holds is left alone: no
  media upload, no PUT, status `unchanged`. That is what makes a 494-record `--all` safe to run
  repeatedly (`--force-media` re-uploads the graphs when only the template file changed).

Environment
-----------
CCC_API_KEY            catalog key (X-API-Key).  Cannot publish.
CCC_API_BASE_URL       default https://cloud.comfy.org
CCC_PUBLIC_ORIGIN      default https://comfy.org        (used in human-readable output only)
COMFY_CLOUD_API_KEY    same key, used by `comfy` for the UI->API conversion
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

import ccc_common as common

# Populated by main() for callers that import and invoke us (ccc_sync.py).
LAST_RUN: dict = {}

SERVER_FIELDS = {
    "uid", "creator_uid", "owner_uid", "author_uid", "saved_by_uid", "digest", "edit_sequence",
    "revision_uid", "catalog_rev", "saved_at", "is_deleted", "expected_draft_rev",
    "expected_revision_uid", "byte_size", "content_hash", "hash_algorithm", "file_version_uid",
}
MAX_THUMB_BYTES = 160 * 1024
MAX_THUMB_SIDE = 960
MAX_MEDIA_BYTES = 8 * 1024 * 1024
DESCRIPTION_LIMIT = 160
TITLE_LIMIT = 80
# The catalog refuses a template whose long_description exceeds this (see
# services/catalog/ccc/template_publication.go, maxTemplateLongDescription).
MAX_LONG_DESCRIPTION = 2000

MEDIA_KIND = {"image": "image", "video": "video", "audio": "audio", "text": "text"}

# Cover uploads: document field ← catalog media role ← templates/<stem><suffix>.
# -1.webp feeds the three primary slots; -2.webp is the compare-slider "after" image.
COVER_FIELDS = (
    ("static_thumb", "card_thumb", "-1.webp"),
    ("thumbnail", "thumbnail", "-1.webp"),
    ("hero", "hero", "-1.webp"),
    ("thumbnail_comparison", "thumbnail_comparison", "-2.webp"),
)
PRIMARY_COVER_FIELDS = tuple(f for f, _r, s in COVER_FIELDS if s == "-1.webp")

# Everything `build_fields` can write, plus the `graph` pseudo-field that holds the workflow
# pair. A `catalog_owned` list may only name these; anything else is a typo that would silently
# hold nothing.
MANAGED_FIELDS = frozenset({
    "title", "description", "template_name", "tags", "model_labels", "template_category",
    "io", "output_type", "generation_type", "long_description", "faq", "use_cases", "runnable",
    "compatibility", "graph",
    # index.json metadata (see _FILL_ONLY_FIELDS / _REPO_AUTHORITATIVE_FIELDS)
    "date", "size", "open_source", "requires_custom_nodes", "search_rank", "usage", "is_app",
    "include_on_distributions", "media_subtype", "thumbnail_variant", "logos",
    "meta_description", "how_to_use", "suggested_use_cases", "min_comfyui_version",
    "works_on_cloud", "available_surfaces", "sort_order", "attachments",
})


# ----------------------------------------------------------------------------- catalog client
class StaleCursorError(RuntimeError):
    """Paged GET got 409 because the catalog publication/cursor changed mid-sweep."""

    def __init__(self, path: str, detail: str = ""):
        self.path = path
        self.detail = detail
        super().__init__(f"GET {path} -> 409 {detail}"[:400])


class Catalog:
    def __init__(self, base_url: str, key: str, dry_run: bool = False):
        self.root = base_url.rstrip("/")
        self.base = self.root + "/api/v1/catalog"
        self.key = key
        self.dry_run = dry_run
        self._local = threading.local()

    @property
    def s(self) -> requests.Session:
        """One session per thread: reads run in parallel, writes never do."""
        session = getattr(self._local, "session", None)
        if session is None:
            session = requests.Session()
            session.headers.update({"X-API-Key": self.key, "Accept": "application/json"})
            self._local.session = session
        return session

    def abs_get(self, url: str):
        """(status, text) for a URL outside /api/v1/catalog (object_info, media)."""
        r = self.s.get(url, timeout=120)
        return r.status_code, r.text

    def call(self, method: str, path: str, *, json_body=None, files=None, data=None,
             idem: str | None = None, retries: int = 6):
        url = self.base + path
        if self.dry_run and method in ("POST", "PUT", "DELETE"):
            return {"_dry_run": True, "method": method, "path": path}
        headers = {"Idempotency-Key": idem} if idem else {}
        for attempt in range(retries):
            try:
                t0 = time.time()
                r = self.s.request(method, url, json=json_body, files=files, data=data,
                                   headers=headers, timeout=(15, 90))
            except requests.RequestException as exc:
                if attempt == retries - 1:
                    raise SystemExit(f"{method} {path} transport error: {exc}")
                time.sleep(3 * (attempt + 1))
                continue
            if r.status_code == 409:
                body = r.text or ""
                # GET list cursors: never retry the same stale cursor — the pager restarts.
                # Empty-body 409 is only treated as stale on the draft staging cursor pages
                # (observed there); live `/items` always carries `STALE_CURSOR` in the body.
                # Write 409s (CAS / lock / idempotency) still back off below.
                if method == "GET":
                    allow_empty = (
                        path.startswith("/draft/staging") and "cursor=" in path
                    )
                    if common.is_stale_cursor(409, body, allow_empty=allow_empty):
                        detail = body[:400] if body.strip() else "STALE_CURSOR"
                        raise StaleCursorError(path, detail)
                    raise SystemExit(f"{method} {path} -> 409: {body[:400]}")
                if attempt == retries - 1:
                    raise SystemExit(f"{method} {path} -> 409: {body[:400]}")
                time.sleep(min(30, 4 * (attempt + 1)))
                continue
            if r.status_code in (429, 502, 503, 504):
                if attempt == retries - 1:
                    raise SystemExit(f"{method} {path} -> {r.status_code}: {r.text[:400]}")
                time.sleep(min(30, 4 * (attempt + 1)))
                continue
            if r.status_code >= 400:
                raise SystemExit(f"{method} {path} -> {r.status_code}: {r.text[:800]}")
            elapsed = time.time() - t0
            if elapsed > 10:
                print(f"  · slow {method} {path} {r.status_code} {elapsed:.0f}s {len(r.content) // 1024}KB")
            return r.json() if r.content else {}
        raise SystemExit("unreachable")

    # --- reads
    def state(self):
        return self.call("GET", "/state")

    def authoring(self):
        return self.call("GET", "/authoring-context")

    def live_workflows(self):
        """Every live WORKFLOW record. Restarts from page 1 on `409 STALE_CURSOR`."""
        endpoint = "/items?kind=WORKFLOW"
        restarts = 0
        while True:
            out, cursor = [], None
            page = 0
            try:
                while True:
                    page += 1
                    path = (
                        "/items?kind=WORKFLOW&limit=100"
                        + (f"&cursor={cursor}" if cursor else "")
                    )
                    d = self.call("GET", path)
                    print(f"  · live page {page}: {len(d.get('items', []))} records")
                    out += d.get("items", [])
                    if not d.get("has_more"):
                        return out
                    cursor = d.get("next_cursor")
                    if not cursor:
                        return out
            except StaleCursorError:
                restarts += 1
                if restarts > common.STALE_CURSOR_RESTARTS:
                    raise SystemExit(
                        f"catalog changed mid-sweep on {endpoint}; "
                        f"abort after {common.STALE_CURSOR_RESTARTS} restarts"
                    )
                print("live sweep restarted (publication changed)", flush=True)

    def live_search(self, term: str, limit: int = 50):
        """Cheap live lookup; the list payload already carries template_name when set."""
        term = (term or "").strip()
        if not term:
            return []
        if not hasattr(self, "_live_search_cache"):
            self._live_search_cache = {}
        if term in self._live_search_cache:
            return self._live_search_cache[term]
        d = self.call("GET", f"/items?kind=WORKFLOW&limit={limit}&q={term}")
        rows = d.get("items", [])
        self._live_search_cache[term] = rows
        return rows

    def draft_search(self, term: str, limit: int = 100):
        """Server-side filter over the staging view. `q` is rejected (400); `search` works."""
        term = (term or "").strip()
        if not term:
            return []
        if not hasattr(self, "_search_cache"):
            self._search_cache = {}
        if term in self._search_cache:
            return self._search_cache[term]
        try:
            d = self.call("GET", f"/draft/staging?representation=page&limit={limit}&search={term}")
        except (SystemExit, StaleCursorError):
            return []
        rows = d.get("items", [])
        self._search_cache[term] = rows
        return rows

    def draft_rows(self):
        """Every staging-view row. Restarts from page 1 on stale-cursor 409 (incl. empty body)."""
        endpoint = "/draft/staging"
        restarts = 0
        while True:
            out, cursor = [], None
            page = 0
            try:
                while True:
                    page += 1
                    path = (
                        "/draft/staging?representation=page&limit=100"
                        + (f"&cursor={cursor}" if cursor else "")
                    )
                    d = self.call("GET", path)
                    print(f"  · draft page {page}: {len(d.get('items', []))} rows")
                    out += d.get("items", [])
                    cursor = (d.get("page") or {}).get("next_cursor")
                    if not cursor:
                        return out
            except StaleCursorError:
                restarts += 1
                if restarts > common.STALE_CURSOR_RESTARTS:
                    raise SystemExit(
                        f"catalog changed mid-sweep on {endpoint}; "
                        f"abort after {common.STALE_CURSOR_RESTARTS} restarts"
                    )
                print("draft sweep restarted (publication changed)", flush=True)

    def draft_record(self, uid):
        return self.call("GET", f"/draft/items/{uid}")

    def live_record(self, uid):
        return self.call("GET", f"/items/{uid}")

    # --- writes
    def create(self, body, idem):
        return self.call("POST", "/draft/items", json_body=body, idem=idem)

    def put(self, uid, doc, idem):
        return self.call("PUT", f"/draft/items/{uid}", json_body=doc, idem=idem)

    def upload(self, uid, role, name, path: Path, change_id, idem):
        rev = self.state()["draft_rev"]
        # The body carries `expected_draft_rev`, so the idempotency key must too: a key reused
        # across two runs with a different rev is an idempotency conflict, and the media API
        # answers 409 for it (the same key + same body would just replay the cached 201).
        idem = "ccc-media-" + hashlib.sha256(
            (uid + role + name + sha256_file(path) + str(rev) + str(change_id)).encode()).hexdigest()[:32]
        with open(path, "rb") as fh:
            files = {"file": (path.name, fh.read())}
        return self.call("POST", "/draft/media", files=files, idem=idem, data={
            "expected_draft_rev": rev, "originating_entity_uid": uid, "role": role,
            "name": name, "change_id": change_id,
        })

    def replace_media(self, record_uid, media_uid, name, path: Path, change_id):
        """Replace the bytes of a logical media use the record already carries.

        `POST /draft/media` creates; creating a use that exists answers 409 (empty body), so a
        re-upload goes through `PUT /draft/media/{uid}/file`. That endpoint pins the MEDIA item's
        own head (`expected_revision_uid` read from the media draft item, not the owning
        record's — the record's token answers 409 RECORD_CHANGED naming the media's
        current_revision_uid) plus the draft CAS token.
        """
        fresh = self.draft_record(media_uid)
        fresh = fresh.get("data") or fresh
        data = {
            "expected_draft_rev": self.state()["draft_rev"],
            "expected_revision_uid": fresh["expected_revision_uid"],
            "name": name,
        }
        if change_id:
            data["change_id"] = change_id
        idem = "ccc-media-put-" + hashlib.sha256(
            (media_uid + name + sha256_file(path) + str(data["expected_draft_rev"])
             + str(data["expected_revision_uid"])).encode()).hexdigest()[:32]
        with open(path, "rb") as fh:
            files = {"file": (path.name, fh.read())}
        return self.call("PUT", f"/draft/media/{media_uid}/file", files=files, idem=idem, data=data)

    def media(self, ref):
        """Fetch a catalog media JSON (workflow graph) for hash verification."""
        if not isinstance(ref, dict) or not ref.get("id") or not ref.get("file_version_uid"):
            return None
        status, text = self.abs_get(
            f"{self.base}/media/{ref['id']}/{ref['file_version_uid']}"
        )
        if status != 200:
            return None
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return None

    def preview_ok(self, draft_rev, ref) -> bool:
        fv = ref.get("file_version_uid")
        if not fv:
            # Legacy refs (src r2, id only) predate file versions: there is no preview to
            # fetch and nothing of ours to verify, so they must not fail the record.
            return True
        url = f"{self.base}/preview-media/{draft_rev}/{ref['id']}/{fv}"
        try:
            r = self.s.get(url, timeout=60)
        except requests.RequestException:
            return False
        return r.status_code == 200 and len(r.content) > 0


# ----------------------------------------------------------------------------- helpers
def kebab(text: str) -> str:
    return common.kebab(text)


def slug_for_title(title: str, stem: str) -> str:
    """Public slugs in the catalog are title-based (`ideogram-4-5-text-to-image`)."""
    return (kebab(title or "") or slug_for(stem))[:60].strip("-")


def slug_for(stem: str) -> str:
    for prefix in ("api_", "utility_", "video_", "image_", "3d_", "audio_", "llm_"):
        if stem.startswith(prefix):
            stem = stem[len(prefix):]
            break
    return kebab(stem)[:60].strip("-")


def norm_title(text: str) -> str:
    return common.norm_title(text)


def word_key(title: str) -> frozenset:
    """Same words in any order / casing / punctuation: 'Video Edit: X' == 'X: Video Edit'."""
    return frozenset(re.findall(r"[a-z0-9]+", (title or "").lower()))


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def draft_fingerprints(cat, doc):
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
        result[key + "_sha"] = graph_sha(json.loads(text))
    return result


def baseline_pair(base, uid):
    """Only compare hashes for the same mapped record."""
    if not base or base.get("uid") != uid:
        return None
    return {key: base.get(key) for key in ("download_sha", "api_sha")}


def graph_sha(graph) -> str:
    """Canonical SHA-256 of a parsed workflow JSON (same shape as workflow_hashes.py)."""
    return hashlib.sha256(
        json.dumps(graph, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


# index.json → catalog field pairs. Fill-only: write the index value only when the catalog
# record has no value yet (catalog also maintains usage/search_rank/logos itself).
# Repo-authoritative: the repo wins; always written when the index key is present.
# Presence of 0 / False is meaningful; only None / "" / [] / {} count as absent.
_FILL_ONLY_FIELDS = (
    ("date", "date"),
    ("size", "size"),
    ("openSource", "open_source"),
    ("requiresCustomNodes", "requires_custom_nodes"),
    ("searchRank", "search_rank"),
    ("usage", "usage"),
    ("isApp", "is_app"),
    ("mediaSubtype", "media_subtype"),
    ("thumbnailVariant", "thumbnail_variant"),
    ("logos", "logos"),
    ("metaDescription", "meta_description"),
    ("howToUse", "how_to_use"),
    ("suggestedUseCases", "suggested_use_cases"),
)
_REPO_AUTHORITATIVE_FIELDS = (
    ("minComfyUIVersion", "min_comfyui_version"),
    ("includeOnDistributions", "include_on_distributions"),
)
_INDEX_PASSTHROUGH = tuple(
    index_key for index_key, _ in (_FILL_ONLY_FIELDS + _REPO_AUTHORITATIVE_FIELDS)
)


def _field_absent(value) -> bool:
    """True when a fill-only field has nothing to keep (0 / False are present values)."""
    return value in (None, "", [], {})


def load_index(repo: Path, *, index=None):
    """Walk templates/index.json; return {stem: entry fields + section}."""
    if index is None:
        index = json.loads((repo / "templates" / "index.json").read_text())
    found: dict[str, dict] = {}

    def walk(node, section=None, position=None):
        if isinstance(node, dict):
            name = node.get("name")
            if isinstance(name, str) and "title" in node:
                entry = {
                    "title": node.get("title"),
                    "description": node.get("description") or node.get("short_description") or "",
                    "tags": node.get("tags") or [],
                    "models": node.get("models") or [],
                    "io": node.get("io"),
                    "section": section,
                }
                if position is not None:
                    entry["position"] = position
                if "thumbnail" in node:
                    entry["thumbnail"] = node["thumbnail"]
                for key in _INDEX_PASSTHROUGH:
                    if key in node:
                        entry[key] = node[key]
                found[name] = entry
            for key, value in node.items():
                if key == "templates":
                    child = {k: v for k, v in node.items() if k != "templates"}
                    for ordinal, item in enumerate(value or [], start=1):
                        walk(item, child, ordinal)
                else:
                    walk(value, section)
        elif isinstance(node, list):
            for item in node:
                walk(item, section)

    walk(index)
    return found


def convert_to_api(repo: Path, stem: str, work: Path, oi=None) -> Path | None:
    """UI -> API. In process when possible (~1 ms), the comfy CLI as the fallback (2-20 s).

    `common.ui_to_api` is the same converter comfy-cli calls, so the prompt is identical; the
    CLI is only spawned for graphs the in-process path cannot resolve. Prints only: no job
    is queued and no credits are spent either way.
    """
    ui = repo / "templates" / f"{stem}.json"
    out = work / f"{stem}.api.json"
    if oi is not None:
        api = common.ui_to_api(repo, stem, work, oi)
        if api:
            out.write_text(json.dumps(api, indent=1))
            return out
    cmd = ["comfy", "--json", "run", "--workflow", str(ui), "--where", "cloud", "--print-prompt"]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    except FileNotFoundError:
        print(f"  ! comfy CLI not found — cannot convert {stem}")
        return None
    except subprocess.TimeoutExpired:
        print(f"  ! conversion timed out for {stem}")
        return None
    try:
        env = json.loads(proc.stdout)
    except json.JSONDecodeError:
        print(f"  ! conversion produced no JSON for {stem}: {proc.stdout[:200]}")
        return None
    if not env.get("ok"):
        err = (env.get("error") or {}).get("code", "?")
        print(f"  ! conversion refused {stem}: {err}")
        return None
    prompt = (env.get("data") or {}).get("prompt")
    if not prompt:
        print(f"  ! conversion returned an empty prompt for {stem}")
        return None
    out.write_text(json.dumps(prompt, indent=1))
    return out


def _require_pillow():
    try:
        from PIL import Image  # local: keep module importable without Pillow for read-only callers
    except ImportError as exc:
        raise SystemExit(
            "Pillow is required to build cover images "
            "(static_thumb / thumbnail / hero / thumbnail_comparison). "
            "Re-run with an interpreter that has it, e.g. "
            "~/.hermes/venvs/comfy-cli/bin/python3"
        ) from exc
    return Image


def webp_meta(src: Path) -> tuple[int, int]:
    """`(frame_count, size_bytes)` for a readable WebP. Raises ValueError otherwise.

    Used to gate as-is cover uploads: a non-WebP or unreadable file must fail the stem
    loudly, never fall through to a silent re-encode.
    """
    Image = _require_pillow()
    try:
        img = Image.open(src)
        img.load()
    except Exception as exc:
        raise ValueError(f"unreadable cover image: {src.name}: {exc}") from exc
    if (img.format or "").upper() != "WEBP":
        raise ValueError(f"cover is not WebP ({img.format or 'unknown'}): {src.name}")
    frames = int(getattr(img, "n_frames", 1) or 1)
    return frames, src.stat().st_size


def make_static_thumb(src: Path, dst: Path) -> Path:
    """Card no-motion fallback from `templates/<stem>-1.webp`.

    Still source: return the repo file as-is (byte-identical). Animated source: encode a
    single middle frame into `dst`, kept ≤960 px / ≤160 KiB like today's publication ceiling.
    Raises ValueError on unreadable input or when the still cannot be fit under the ceiling.
    """
    Image = _require_pillow()
    try:
        img = Image.open(src)
        img.load()
    except Exception as exc:
        raise ValueError(f"unreadable cover image: {src.name}: {exc}") from exc
    if (img.format or "").upper() != "WEBP":
        raise ValueError(f"cover is not WebP ({img.format or 'unknown'}): {src.name}")
    frames = int(getattr(img, "n_frames", 1) or 1)
    animated = bool(getattr(img, "is_animated", False)) and frames > 1
    if animated:
        img.seek(frames // 2)
        frame = img.convert("RGBA")
    else:
        # A still that already satisfies the static_thumb rules (WebP, ≤960 px a side, ≤160 KiB)
        # goes up byte-identically; one that does not must be re-encoded, because the API rejects
        # an oversized static thumbnail outright even though the hero has no such ceiling.
        if max(img.size) <= MAX_THUMB_SIDE and src.stat().st_size <= MAX_THUMB_BYTES:
            return src
        frame = img.convert("RGBA")
    try:
        resample = Image.Resampling.LANCZOS
    except AttributeError:  # Pillow < 9.1
        resample = Image.LANCZOS
    frame.thumbnail((MAX_THUMB_SIDE, MAX_THUMB_SIDE), resample)
    for quality in (85, 78, 70, 62, 55, 45):
        buf = io.BytesIO()
        frame.save(buf, "WEBP", quality=quality, method=6)
        if buf.tell() <= MAX_THUMB_BYTES:
            dst.write_bytes(buf.getvalue())
            return dst
    raise ValueError(
        f"static_thumb for {src.name} exceeds {MAX_THUMB_BYTES} bytes even at lowest quality"
    )


def wants_comparison_cover(entry: dict) -> bool:
    """True when the index marks a before/after pair (compareSlider or two thumbnail paths)."""
    if entry.get("thumbnailVariant") == "compareSlider":
        return True
    thumbs = entry.get("thumbnail")
    return isinstance(thumbs, list) and len(thumbs) >= 2


def derived_types(io_block):
    """Map the declared outputs to `output_type`/`generation_type`.

    The API requires `output_type` to agree with the declared outputs: one media kind maps to
    that kind, two or more map to `mixed`. Reading only the first output (and inheriting a stale
    snapshot value) produced `mixed` documents with a single declared output, which the API
    rejects with `output type must agree with declared outputs`.
    """
    if not io_block:
        return None, None
    kinds = []
    for out in io_block.get("outputs") or []:
        kind = MEDIA_KIND.get((out or {}).get("mediaType", ""))
        if kind and kind not in kinds:
            kinds.append(kind)
    if not kinds:
        return None, None
    generation = {"image": "generate-images", "video": "generate-videos",
                  "audio": "audio", "text": "text", "3d": "3d"}.get(kinds[0])
    if len(kinds) > 1:
        return "mixed", generation
    return kinds[0], generation


def trim(text: str, limit: int) -> str:
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    cut = text[: limit - 1]
    return cut.rsplit(" ", 1)[0] + "…"


# ----------------------------------------------------------------------------- the sync
OUR_CHANGE_PREFIXES = ("ccc-", "ci-ccc-", "fix-ccc-", "sync-ccc-", "feat-ccc-")


def is_our_change_id(cid: str) -> bool:
    """True when a draft's `change_id` was written by this tool, not by a person in admin.

    Every save in the shared draft carries the id of whoever touched it last, so a page holding
    `maanil-...` has an unpublished edit that a push would silently absorb into our change.
    """
    return (cid or "").startswith(OUR_CHANGE_PREFIXES)


class Syncer:
    def __init__(self, repo: Path, cat: Catalog, change_id: str, dry_run: bool,
                 template_map: dict | None = None, adopt_unmapped: bool = False,
                 mode: str = "upsert", changed_graphs: set[str] | None = None,
                 records: dict | None = None, force_media: bool = False,
                 refresh_covers: bool = False, allow_foreign: bool = False,
                 no_graph: bool = False, no_media: bool = False,
                 no_samples: bool = False, hash_baseline: dict | None = None,
                 accept_remote_graph_change: bool = False):
        self.repo = repo
        self.cat = cat
        self.change_id = change_id
        self.dry_run = dry_run
        self.index = load_index(repo)
        self.work = repo / ".ccc-work"
        self.work.mkdir(exist_ok=True)
        self._live = None
        self._live_lock = threading.Lock()
        self.template_map = template_map or {}
        common.validate_ledger(self.template_map)
        self.mode = mode
        self.changed_graphs = changed_graphs or set()
        self.adopt_unmapped = adopt_unmapped
        self.bulk = False  # one live sweep instead of per-stem searches
        self.new_mappings: dict[str, str] = {}
        self.records = records or {}   # long-form copy, from scripts/ccc/records.json
        # Per-record field ownership from the ledger: a field listed under `catalog_owned` is
        # authored on comfy.org and must never be written by this tool.
        self.owned = {stem: set(v.get("catalog_owned") or ())
                      for stem, v in (template_map or {}).items() if isinstance(v, dict)}
        self.held: dict[str, list] = {}   # stem -> fields kept from the catalog (for the report)
        self.draft_bulk = False        # one staging sweep instead of per-stem `search=`
        self.draft_index_cache = None
        self.force_media = force_media  # re-upload graphs even when the document matches
        # Covers are content a person may have replaced in the admin. They are only written
        # when the record has none (or when the caller asks): a graph change must not cost
        # the published hero/thumbnail.
        self.refresh_covers = refresh_covers
        self.allow_foreign = allow_foreign
        # Metadata-only runs (field backfill) do not need the UI -> API conversion: it costs a
        # `comfy` CLI spawn per template without an object_info, which is minutes per template,
        # and the result is only used when the graph itself is being uploaded.
        self.no_graph = no_graph
        # A field backfill writes one PUT per record; uploading its sample inputs and covers
        # first costs 13-25 s each from a normal connection, which turns 380 records into
        # overnight. `--no-media` leaves every attachment and cover ref alone and rewrites only
        # the fields, so those batches can run separately (and re-runnably).
        self.no_media = no_media
        # Sample inputs go through the same media endpoint as covers; a 31 MB .glb is refused
        # ("empty or oversized upload"), which would block the field write for that record.
        # `--no-samples` (implied by `--no-media`) records the fields and leaves attachments be.
        self.no_samples = no_samples or no_media
        # Remote workflow-JSON hash guard (scripts/ccc/workflow-hashes.json from workflow_hashes.py).
        # A remote UI/API graph that differs from the last baseline is skipped, never overwritten
        # unless the operator explicitly passes --accept-remote-graph-change.
        self.hash_baseline = hash_baseline or {}
        self.accept_remote_graph_change = accept_remote_graph_change
        self._oi = None
        self._oi_loaded = False
        self._oi_lock = threading.Lock()
        self._print_lock = threading.Lock()

    def print(self, message: str):
        with self._print_lock:
            print(message, flush=True)

    def object_info(self):
        """object_info for the in-process converter; fetched once per run, cached on disk."""
        if not self._oi_loaded:
            with self._oi_lock:
                if not self._oi_loaded:
                    self._oi = common.object_info(self.cat, self.work)
                    self._oi_loaded = True
        return self._oi

    # --- lookup (deterministic: the map file decides, never a name heuristic)
    def _live_rows(self):
        """One live sweep per run, shared by every lookup."""
        if self._live is None:
            with self._live_lock:
                if self._live is None:
                    self._live = self.cat.live_workflows()
        return self._live

    def _draft_index(self):
        """One staging sweep per run, indexed by title and slug.

        The staging view holds thousands of pending changes, and `search=` over it costs up to
        40 s per term — a per-stem search is what made `--all` unable to finish. The sweep is
        23 pages (~30 s) once, and only the rows whose title or slug can be ours are fetched.
        """
        if self.draft_index_cache is None:
            with self._live_lock:
                if self.draft_index_cache is None:
                    by_title, by_slug = {}, {}
                    for row in self.cat.draft_rows():
                        document = (row.get("content") or {}).get("document") or {}
                        title_key = norm_title(document.get("title") or "")
                        slug_key = common.slug_core(document.get("slug") or "")
                        if title_key:  # an empty key would bucket every untitled row together
                            by_title.setdefault(title_key, []).append(row)
                        if slug_key:
                            by_slug.setdefault(slug_key, []).append(row)
                    self.draft_index_cache = (by_title, by_slug)
        return self.draft_index_cache

    def _draft_candidates(self, term: str, title: str | None = None):
        """Draft rows that could belong to this template: same title wording or same slug core."""
        if not self.draft_bulk:
            return self.cat.draft_search(term)
        by_title, by_slug = self._draft_index()
        rows, seen = [], set()
        for row in (by_title.get(norm_title(title or ""), [])
                    + by_slug.get(common.slug_core(term or ""), [])):
            uid = (row.get("content") or {}).get("uid")
            if uid and uid not in seen:
                seen.add(uid)
                rows.append(row)
        return rows

    def resolve_mapped(self, stem: str):
        """The draft endpoint returns the editable view, including published records."""
        mapped = self.template_map.get(stem)
        uid = mapped.get("uid") if isinstance(mapped, dict) else mapped
        if not uid:
            return None
        draft = self.cat.draft_record(uid)
        doc = draft.get("data") or draft
        if not doc or doc.get("is_deleted") or doc.get("uid", uid) != uid:
            raise ValueError(f"missing or deleted mapped record {uid}")
        return "draft", uid, doc

    def find_by_template_name(self, stem: str, entry: dict):
        """Records this tool already wrote carry template_name == stem: exact, no guessing.

        Looked up through the server-side filters (`search` on staging, `q` on items — `q` is
        rejected with 400 on staging). A full live sweep only happens on bulk runs, where its
        16 pages are amortised; per-stem searches keep a single-template CI run to seconds. On
        bulk runs the staging view is read as one paginated sweep and prefiltered by title/slug,
        because a `search=` over its thousands of rows costs up to 40 s per stem.
        """
        term = slug_for_title(entry.get("title") or "", stem)

        live_rows = self._live_rows() if self.bulk else self.cat.live_search(term)
        for row in live_rows:
            data = row.get("data") or {}
            if data.get("template_name") != stem:
                continue
            if "workflow_versions" in data:
                return "live", row.get("uid"), data
            doc = self.cat.live_record(row.get("uid"))
            return "live", row.get("uid"), (doc.get("data") or doc)

        for row in self._draft_candidates(term, entry.get("title")):
            content = row.get("content") or {}
            uid = content.get("uid")
            if not uid:
                continue
            doc = self.cat.draft_record(uid)
            doc = doc.get("data") or doc
            if doc.get("is_deleted") or doc.get("template_name") != stem:
                continue
            return "draft", uid, doc
        return None, None, None

    def find_record(self, stem: str, entry: dict):
        """(kind, uid, doc, via) — 'map' | 'template_name' | None. Legacy adoption is opt-in."""
        hit = self.resolve_mapped(stem)
        if hit:
            return hit[0], hit[1], hit[2], "map"
        kind, uid, doc = self.find_by_template_name(stem, entry)
        if uid:
            return kind, uid, doc, "template_name"
        if self.adopt_unmapped:
            kind, uid, doc = self.adopt_legacy(stem, entry)
            if uid:
                return kind, uid, doc, "adopted-legacy"
        return None, None, None, None

    def adopt_legacy(self, stem: str, entry: dict):
        """Opt-in only (--adopt-unmapped): match an old record by slug prefix or exact title."""
        want_slug = slug_for(stem)
        want_title = norm_title(entry.get("title") or "")
        rows = self._live_rows()
        for row in rows:
            slug = (row.get("slug") or "").split("/")[-1]
            title = norm_title((row.get("data") or {}).get("title") or "")
            if not (slug.startswith(want_slug) or (want_title and title == want_title)):
                continue
            doc = self.cat.live_record(row.get("uid"))
            doc = doc.get("data") or doc
            if doc.get("template_name") in (None, "", stem):
                print(f"  · adopting legacy live record {slug} (unverified pairing)")
                return "live", row.get("uid"), doc
        for row in self._draft_candidates(want_slug, entry.get("title")):
            content = row.get("content") or {}
            document = content.get("document") or {}
            slug = (document.get("slug") or "").split("/")[-1]
            title = norm_title(document.get("title") or "")
            if not (slug.startswith(want_slug) or (want_title and title == want_title)):
                continue
            doc = self.cat.draft_record(content.get("uid"))
            doc = doc.get("data") or doc
            if doc.get("is_deleted") or doc.get("template_name") not in (None, "", stem):
                continue
            print(f"  · adopting legacy draft record {slug} (unverified pairing)")
            return "draft", content.get("uid"), doc
        return None, None, None

    # --- document
    def build_fields(self, stem: str, entry: dict, record: dict | None = None) -> dict:
        """The fields the repo owns, merged from the two authoring surfaces.

        Short copy (title/description/tags/model_labels) comes from templates/index.json, which
        the site renders. Long-form copy comes from the `records.json` snapshot and is written
        back verbatim; when the snapshot has none, the field is omitted so the catalog keeps the
        value it already holds. The old code wrote the 160-character index blurb into
        `long_description` here, which is what destroyed ~450 records' copy.

        Index metadata is split (see `_FILL_ONLY_FIELDS` / `_REPO_AUTHORITATIVE_FIELDS`):
        fill-only fields take the index value only when `record` is None (create) or the catalog
        value is absent (`None`/`""`/`[]`/`{}`; `0`/`False` count as present), otherwise the
        existing catalog value is kept — the catalog also maintains `usage`/`search_rank`/`logos`
        itself. Repo-authoritative fields (`min_comfyui_version`, `include_on_distributions`)
        always take the index value when present. `works_on_cloud` is derived
        (see `common.works_on_cloud_for`); a ledger `works_on_cloud` override wins.
        `available_surfaces` is derived (see `common.available_surfaces_for` and
        `common.reconcile_available_surfaces`): on create the full list is written; on update the
        derived template surfaces (`cloud_templates`, `local_templates`) are reconciled (adding
        missing ones and stripping disallowed ones so `/draft/publish` never rejects the record),
        while never removing `hub`, `desktop_starters`, or any human-curated surface. `sort_order`
        is the template's position inside its category in index.json, fill-only, because the
        Templates windows order by it.

        A map entry may additionally say `catalog_owned: [...]`: those fields are authored on
        comfy.org and are dropped here, so the sync can never replace them with older repo text.
        `template_name` is identity and is never dropped.
        """
        snapshot = (getattr(self, "records", None) or {}).get(stem) or {}
        title = trim(entry["title"] or stem, TITLE_LIMIT)
        description = trim(entry["description"] or f"{entry['title']} workflow template.", DESCRIPTION_LIMIT)
        tags = [t for t in (entry["tags"] or []) if isinstance(t, str)][:10]
        if stem.startswith("api_") and "API" not in tags:
            tags = ["API"] + tags
        labels = [{"display_name": m, "name": kebab(m)} for m in (entry["models"] or []) if isinstance(m, str)]
        output_type, generation_type = derived_types(entry.get("io"))
        fields = {
            "title": title,
            "description": description,
            "template_name": stem,
            "tags": tags,
            "model_labels": labels,
        }
        for field in common.LONG_FORM_FIELDS:
            value = snapshot.get(field)
            if field == "long_description":
                text = (value or "").strip()
                if text and len(text) > MAX_LONG_DESCRIPTION:
                    # The catalog refuses the whole save over this ceiling, including when the
                    # over-long text is already the live copy. Clip at a word boundary and mark
                    # the cut so the record can still be saved.
                    clipped = text[:MAX_LONG_DESCRIPTION - 1]
                    if " " in clipped[-200:]:
                        clipped = clipped[:clipped.rfind(" ")]
                    clipped = clipped.rstrip() + "…"
                    if len(clipped) > MAX_LONG_DESCRIPTION:
                        clipped = text[:MAX_LONG_DESCRIPTION - 1] + "…"
                    self.print(f"  ! {stem}: long_description is {len(text)} characters, over the "
                               f"catalog's {MAX_LONG_DESCRIPTION} ceiling — clipped to "
                               f"{len(clipped)}")
                    fields[field] = clipped
                elif text:
                    fields[field] = value
            elif value not in (None, "", [], {}):
                fields[field] = value
        # taxonomy: derived from the index, and never replaced by an empty value
        if entry.get("section"):
            fields["template_category"] = entry["section"]
        elif snapshot.get("template_category") is not None:
            fields["template_category"] = snapshot["template_category"]
        if entry.get("io"):
            fields["io"] = entry["io"]
        elif snapshot.get("io") is not None:
            fields["io"] = snapshot["io"]
        # `output_type` must agree with the outputs actually being written: when io comes from the
        # index, derive from that io and never inherit a stale snapshot value (which produced
        # "mixed" documents with a single declared output, rejected by the API).
        if fields.get("io"):
            io_output_type, io_generation_type = derived_types(fields["io"])
            if io_output_type:
                fields["output_type"] = io_output_type
            elif output_type or snapshot.get("output_type") is not None:
                fields["output_type"] = output_type or snapshot["output_type"]
            if io_generation_type:
                fields["generation_type"] = io_generation_type
        elif output_type or snapshot.get("output_type") is not None:
            fields["output_type"] = output_type or snapshot["output_type"]
        if generation_type or snapshot.get("generation_type") is not None:
            fields["generation_type"] = generation_type or snapshot["generation_type"]
        # fill-only: keep a present catalog value; otherwise fill from the index when known
        for index_key, catalog_key in _FILL_ONLY_FIELDS:
            existing = None if record is None else (record or {}).get(catalog_key)
            if record is not None and not _field_absent(existing):
                fields[catalog_key] = existing
                continue
            if index_key not in entry:
                continue
            value = entry[index_key]
            if catalog_key == "requires_custom_nodes" and not value:
                continue  # only when the list is non-empty
            fields[catalog_key] = value
        # repo-authoritative: the repo wins whenever the index key is present
        for index_key, catalog_key in _REPO_AUTHORITATIVE_FIELDS:
            if index_key in entry:  # present-but-empty [] stays distinct from missing
                fields[catalog_key] = entry[index_key]
        ledger = (getattr(self, "template_map", None) or {}).get(stem)
        fields["works_on_cloud"] = common.works_on_cloud_for(entry, ledger)
        # sort_order is the template's position inside its category in templates/index.json, which
        # is the order the Templates window shows. Fill-only: a curator's value stays.
        position = entry.get("position")
        if position is not None:
            existing_order = None if record is None else (record or {}).get("sort_order")
            if record is None or _field_absent(existing_order):
                fields["sort_order"] = position
        want_surfaces = common.available_surfaces_for(self._effective_entry(entry, fields, record))
        if record is None:
            fields["available_surfaces"] = common.reconcile_available_surfaces(
                None, want_surfaces, works_on_cloud=fields["works_on_cloud"]
            )
        else:
            existing_surfaces = list((record or {}).get("available_surfaces") or [])
            # Reconcile derived template surfaces (`cloud_templates`, `local_templates`) against
            # `want_surfaces` and `works_on_cloud`, while preserving opt-in surfaces ticked in the
            # admin (notably `desktop_starters`).
            reconciled = common.reconcile_available_surfaces(
                existing_surfaces, want_surfaces, works_on_cloud=fields["works_on_cloud"]
            )
            if not existing_surfaces or reconciled != existing_surfaces:
                fields["available_surfaces"] = reconciled
        held = sorted(f for f in ((getattr(self, "owned", None) or {}).get(stem) or ())
                      if f != "template_name")
        for field in held:
            fields.pop(field, None)
        if held and hasattr(self, "held"):
            self.held[stem] = held
        return fields

    def _effective_entry(self, entry: dict, fields: dict, record: dict | None) -> dict:
        """The entry the surface rule must read: distributions the document will actually carry.

        The index rarely declares `includeOnDistributions`, while the record may hold `["cloud"]`
        or `["local"]` from a person; deriving from the index alone then writes a surface the
        catalog refuses ("include_on_distributions keeps this template off local_templates").
        """
        effective = dict(entry or {})
        dist = fields.get("include_on_distributions")
        if dist is None:
            dist = (record or {}).get("include_on_distributions")
        if dist is not None:
            effective["includeOnDistributions"] = dist
        custom = fields.get("requires_custom_nodes")
        if custom is None:
            custom = (record or {}).get("requires_custom_nodes")
        if custom is not None:
            effective["requiresCustomNodes"] = custom
        return effective

    def sample_input_file(self, stem: str, file_name: str | None) -> Path | None:
        """The repo file that holds a template's sample input, or None when it ships none.

        Named after the graph's own file when the repo keeps that name; otherwise the library
        keeps one `input/<stem>_input.<ext>` copy per template.
        """
        if file_name:
            exact = self.repo / "input" / os.path.basename(file_name)
            if exact.is_file():
                return exact
        base = stem[:-4] if stem.endswith(".app") else stem
        for pattern in (f"{base}_input.*", f"{base}.*"):
            hits = sorted((self.repo / "input").glob(pattern))
            for hit in hits:
                if hit.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".mp4", ".webm",
                                          ".mp3", ".wav", ".flac", ".obj", ".glb"):
                    return hit
        return None

    def _pinned(self, doc: dict) -> bool:
        """True when the record already carries both graph refs and a cover."""
        versions = doc.get("workflow_versions") or []
        version = versions[0] if versions else {}
        return bool(version.get("download") and version.get("api") and doc.get("static_thumb")
                    and doc.get("thumbnail"))

    def plan(self, stem: str) -> dict:
        """Phase 1 — reads only: convert the graph, find the record, compose the document.

        Safe to run in parallel; `plan()` never writes to the catalog.
        """
        try:
            return self._plan(stem)
        except SystemExit as exc:
            return {"stem": stem, "status": "failed", "reason": str(exc)[:400]}
        except Exception as exc:  # noqa: BLE001 - one record must not kill the batch
            return {"stem": stem, "status": "failed",
                    "reason": f"{type(exc).__name__}: {exc}"[:400]}

    def live_clash(self, slug: str, title: str):
        """Live or draft records that already own this slug or title — creating another
        would duplicate.

        The catalog does not dedupe slugs or titles, so an unmatched template whose title
        (or slug core) is already on a live or unpublished draft row is a *pairing*
        question, not a create. Draft hits reuse `_draft_candidates` / the staging sweep.
        Each hit carries `source` (`live` | `draft`) so the conflict reason can name the
        uid and point at adoption (template_name + ledger), not a second page.
        """
        core = common.slug_core(slug)
        tkey = norm_title(title)
        wkey = word_key(title)
        hits = []
        seen: set[str] = set()
        for row in self._live_rows():
            document = row.get("data") or row.get("document") or {}
            live_slug = (row.get("slug") or document.get("slug") or "").split("/")[-1]
            live_title = document.get("title") or ""
            if (common.slug_core(live_slug) == core
                    or norm_title(live_title) == tkey
                    or (wkey and word_key(live_title) == wkey)):
                uid = row.get("uid")
                if uid and uid not in seen:
                    seen.add(uid)
                    hits.append({"uid": uid, "slug": live_slug, "title": live_title,
                                 "source": "live"})
        # Per-stem draft_search only takes a slug term and misses title-only clashes on
        # small --stems runs. Force the staging-sweep index (via `_draft_candidates` /
        # `_draft_index`) so slug-core, normalised-title, and word-key (reordered title)
        # clashes all surface without a new query.
        prev_bulk = self.draft_bulk
        self.draft_bulk = True
        try:
            draft_rows = list(self._draft_candidates(slug, title))
            by_title, _by_slug = self._draft_index()
        finally:
            self.draft_bulk = prev_bulk
        # `_draft_candidates` buckets by exact norm_title / slug_core; word-key hits
        # (same words, different order) live in other title buckets — pull those too.
        if wkey:
            extra_uids = {(r.get("content") or {}).get("uid") for r in draft_rows}
            for title_key, rows in by_title.items():
                if word_key(title_key) != wkey:
                    continue
                for row in rows:
                    uid = (row.get("content") or {}).get("uid")
                    if uid and uid not in extra_uids:
                        draft_rows.append(row)
                        extra_uids.add(uid)
        for row in draft_rows:
            content = row.get("content") or {}
            # Draft rows cover every catalog type; a MODEL (or media) draft owning the same
            # title/slug is not a workflow pairing and must not block creating the workflow.
            if content.get("type") not in (None, "workflow"):
                continue
            document = content.get("document") or {}
            uid = content.get("uid")
            if not uid or uid in seen:
                continue
            draft_slug = (document.get("slug") or "").split("/")[-1]
            draft_title = document.get("title") or ""
            if (common.slug_core(draft_slug) == core
                    or norm_title(draft_title) == tkey
                    or (wkey and word_key(draft_title) == wkey)):
                seen.add(uid)
                hits.append({"uid": uid, "slug": draft_slug, "title": draft_title,
                             "source": "draft"})
        return hits

    graph_view = "live"

    def _remote_graph_drift(self, stem: str, uid: str, doc: dict, observed: dict) -> str | None:
        base = (self.hash_baseline or {}).get(stem)
        before = baseline_pair(base, uid)
        try:
            live = self.cat.live_record(uid)
        except BaseException as exc:  # noqa: BLE001 - a read failure must stop this record
            return f"cannot read live workflow JSON for hash check: {exc}"
        if isinstance(live, dict) and isinstance(live.get("data"), dict):
            live = live["data"]
        versions = live.get("workflow_versions") or []
        version = versions[0] if versions else {}
        diffs = [] if before else ["missing or mismatched workflow-hash baseline"]
        for key in ("api", "download"):
            ref = version.get(key) if isinstance(version, dict) else None
            b_sha = (before or {}).get(f"{key}_sha")
            if not ref:
                observed[key + "_sha"] = None
                if b_sha:
                    diffs.append(f"{key} graph removed since baseline")
                continue
            if not ref.get("id") or not ref.get("file_version_uid"):
                diffs.append(f"{key} graph reference is incomplete")
                continue
            fv = ref.get("file_version_uid")
            if b_sha and fv and base.get(f"{key}_file_version_uid") == fv:
                observed[key + "_sha"] = b_sha
                continue
            graph = self.cat.media(ref)
            if graph is None:
                diffs.append(f"{key} graph unreadable")
                continue
            cur = graph_sha(graph)
            observed[key + "_sha"] = cur
            if b_sha is None:
                diffs.append(f"{key} graph has no baseline hash")
            elif cur != b_sha:
                diffs.append(f"{key} SHA-256 changed on CCC ({b_sha[:12]} -> {cur[:12]})")
        if not diffs:
            return None
        return ("remote workflow JSON changed since baseline: " + "; ".join(diffs)
                + " — pull/compare before overwriting; rerun with "
                  "--accept-remote-graph-change only after an explicit decision")

    def _plan(self, stem: str) -> dict:
        entry = self.index.get(stem)
        if not entry:
            return {"stem": stem, "status": "skipped", "reason": "not in templates/index.json"}
        ui = self.repo / "templates" / f"{stem}.json"
        if not ui.exists():
            return {"stem": stem, "status": "skipped", "reason": "template json missing"}

        if self.mode == "push" and stem not in self.template_map:
            return {"stem": stem, "status": "conflict", "reason": "not mapped; use create"}
        kind, uid, doc, via = self.find_record(stem, entry)
        if self.mode == "push" and (not uid or via != "map"):
            return {"stem": stem, "status": "conflict", "reason": "no mapped record"}
        if self.mode == "create" and uid:
            return {"stem": stem, "status": "conflict", "uid": uid,
                    "reason": "record already exists; reconcile the ledger before pushing"}
        if uid and (doc or {}).get("template_name") not in (None, "", stem):
            return {"stem": stem, "status": "conflict", "uid": uid,
                    "reason": f"record belongs to {doc['template_name']}"}
        graph_owned = self.no_graph or "graph" in self.owned.get(stem, ())
        replace_graph = not graph_owned and (self.force_media or stem in self.changed_graphs)
        fields = self.build_fields(stem, entry, doc)
        doc = doc or {}
        slug = doc.get("slug") or slug_for_title(fields["title"], stem)
        held_by = (doc.get("change_id") or "").strip()
        if held_by and not self.allow_foreign and not is_our_change_id(held_by):
            try:
                observed = draft_fingerprints(self.cat, doc)
            except (ValueError, KeyError, TypeError, requests.RequestException):
                observed = {}
            return {"stem": stem, "status": "skipped", "uid": uid, "slug": slug,
                    "before": baseline_pair(self.hash_baseline.get(stem), uid),
                    "observed": observed, "view": "draft",
                    "reason": f"draft holds {held_by} (an unpublished edit we did not write)"}
        if uid and not graph_owned and not self.accept_remote_graph_change:
            observed = {}
            drift = self._remote_graph_drift(stem, uid, doc, observed)
            if drift:
                return {"stem": stem, "status": "skipped", "uid": uid, "slug": slug,
                        "before": baseline_pair(self.hash_baseline.get(stem), uid),
                        "observed": observed, "view": self.graph_view, "reason": drift}
        if uid is None:
            clash = self.live_clash(slug_for_title(fields["title"], stem), fields["title"])
            if clash:
                listed = ", ".join(
                    f"{c['source']} {c['uid']} ({c['slug']}, {c['title']})" for c in clash[:3]
                )
                first = clash[0]
                self.print(f"  ! {stem}: a {first['source']} record already owns this "
                           f"title/slug — {listed}")
                reason = (
                    f"{first['source']} uid {first['uid']} already carries this title/slug "
                    f"({first['slug']}); adopt it (set template_name + ledger entry), "
                    f"do not create a new page"
                )
                return {"stem": stem, "status": "conflict", "slug": slug,
                        "candidates": clash[:5], "reason": reason}
        changed = sorted(k for k, v in fields.items() if doc.get(k) != v)
        comparison_src = self.repo / "templates" / f"{stem}-2.webp"
        wants_comparison = wants_comparison_cover(entry)
        if wants_comparison and not comparison_src.exists():
            self.print(f"  · {stem}: no second cover")
        elif wants_comparison and comparison_src.exists() and (
                not doc.get("thumbnail_comparison") or self.refresh_covers):
            # media-only gap: build_fields never owns this ref, so surface it in `changed`
            changed = sorted(set(changed) | {"thumbnail_comparison"})
        # A sample input the record names but does not carry: `io.inputs` plus an attachment
        # named `input/<file>`. Detected here so a record that is otherwise current still gets
        # its bytes uploaded instead of reporting "unchanged".
        have = {a.get("name") for a in (doc.get("attachments") or []) if isinstance(a, dict)}
        lacking = [] if (self.no_media or self.no_samples) else [p.get("file") for p in ((fields.get("io") or {}).get("inputs") or [])
                   if isinstance(p, dict) and p.get("file")
                   and f"input/{p['file']}" not in have
                   and self.sample_input_file(stem, p.get("file")) is not None]
        if lacking:
            changed = sorted(set(changed) | {"attachments"})
        started = time.time()
        api_path = None if graph_owned else convert_to_api(
            self.repo, stem, self.work, self.object_info())
        converted = time.time() - started
        version = (doc.get("workflow_versions") or [{}])[0]
        if not graph_owned and not api_path and version.get("api") and (
                replace_graph or not version.get("download")):
            return {"stem": stem, "status": "failed", "uid": uid,
                    "reason": "conversion failed; refusing to pair new UI with stale API"}
        held = self.held.get(stem) or []
        # an unchanged document is left alone; media is only re-uploaded on a real change, on
        # create, when the record has no pins yet, when covers are being refreshed, or when the
        # caller says the file changed
        pinned = self._pinned(doc)
        if graph_owned:
            # the workflow pair belongs to the catalog, so only copy/covers can justify a write
            pinned = bool(doc.get("static_thumb") and doc.get("thumbnail"))
        write = (uid is None or bool(changed) or not pinned
                 or self.refresh_covers
                 or replace_graph)
        note = f" · held {','.join(held)}" if held else ""
        if graph_owned:
            note += " · graph=catalog"
        if not write:
            action = "unchanged"
        elif changed:
            action = "update " + ",".join(changed)
        elif self.refresh_covers:
            action = "refresh covers"
        else:
            action = "refresh media"
        self.print(f"  · {stem}: {'api ok' if api_path else 'no api graph'} "
                   f"{converted * 1000:.0f} ms · "
                   f"{'new record' if uid is None else f'{kind} {slug}'} · "
                   f"{action}{note}")
        return {"stem": stem, "api_path": api_path, "kind": kind, "uid": uid, "doc": doc,
                "via": via, "fields": fields, "slug": slug, "changed": changed,
                "held": held, "graph_owned": graph_owned,
                "write": write, "ui": ui, "replace_graph": replace_graph,
                "wants_comparison": wants_comparison}

    def checked_draft(self, uid, planned):
        """Media uploads change the global draft token, never the workflow revision."""
        response = self.cat.draft_record(uid)
        current = response.get("data") or response
        for key in ("revision_uid", "expected_revision_uid", "change_id", "template_name",
                    "saved_by_uid", "is_deleted"):
            if current.get(key) != planned.get(key):
                raise ValueError(f"draft {uid} changed since planning ({key}); re-plan")
        if not current.get("expected_revision_uid"):
            raise ValueError(f"draft {uid} lacks a revision token")
        return current

    def commit(self, plan: dict) -> dict:
        """Phase 2 — the only phase that writes, and only ever one record at a time.

        `expected_draft_rev` is one global CAS token for the whole draft, so two concurrent
        writers 409 each other; callers must keep this loop sequential.
        """
        if plan.get("status"):
            return plan
        stem, fields, slug = plan["stem"], plan["fields"], plan["slug"]
        api_path, ui, doc = plan["api_path"], plan["ui"], plan["doc"]
        created = plan["uid"] is None
        uid = plan["uid"]

        if not plan["write"]:
            return {"stem": stem, "status": "unchanged", "uid": uid, "slug": slug,
                    "api": bool(api_path), "via": plan["via"], "source": plan["kind"]}

        # Covers are prepared even on dry-run so invalid WebP fails loudly and the
        # "cover as-is" line shows what would be uploaded. Uploads / PUT stay below.
        no_primary = any(not doc.get(f) for f in PRIMARY_COVER_FIELDS)
        need_primary = (no_primary or self.refresh_covers) and not self.no_media
        wants_comparison = plan.get("wants_comparison")
        if wants_comparison is None:
            wants_comparison = wants_comparison_cover(self.index.get(stem) or {})
        comparison_src = self.repo / "templates" / f"{stem}-2.webp"
        need_comparison = (
            wants_comparison and comparison_src.exists()
            and (not doc.get("thumbnail_comparison") or self.refresh_covers)
            and not self.no_media
        )
        # hero / thumbnail / thumbnail_comparison = repo WebP as-is (byte-identical).
        # static_thumb = still as-is, or one middle frame kept small when animated.
        # Never silently re-encode an as-is slot.
        cover_uploads: list[tuple[str, str, Path]] = []  # (field, role, path)
        if need_primary:
            primary_src = self.repo / "templates" / f"{stem}-1.webp"
            if not primary_src.exists():
                return {"stem": stem, "status": "failed", "uid": uid, "slug": slug,
                        "reason": f"missing cover {primary_src.name}"}
            try:
                frames, size_b = webp_meta(primary_src)
                static = make_static_thumb(
                    primary_src, self.work / f"{stem}-static_thumb.webp")
            except ValueError as exc:
                return {"stem": stem, "status": "failed", "uid": uid, "slug": slug,
                        "reason": str(exc)}
            self.print(f"  · {stem}: cover as-is: {frames} frames, "
                       f"{size_b // 1024} KB")
            for field, role, suffix in COVER_FIELDS:
                if suffix != "-1.webp":
                    continue
                path = static if field == "static_thumb" else primary_src
                cover_uploads.append((field, role, path))
        if need_comparison:
            try:
                webp_meta(comparison_src)
            except ValueError as exc:
                return {"stem": stem, "status": "failed", "uid": uid, "slug": slug,
                        "reason": str(exc)}
            cover_uploads.append(
                ("thumbnail_comparison", "thumbnail_comparison", comparison_src))

        # Sample inputs: the bytes for every `io.inputs` entry. The admin shows one row per
        # `io.inputs` port and pairs it with the attachment named `input/<file>`, so a record
        # whose port names a file but has no attachment renders an empty drop zone.
        sample_uploads: list[tuple[int, str, str, Path]] = []  # (index, role, attachment name, path)
        for index, port in enumerate((fields.get("io") or {}).get("inputs") or []):
            if not isinstance(port, dict):
                continue
            file_name = port.get("file")
            src = self.sample_input_file(stem, file_name)
            if not file_name or src is None:
                continue
            sample_uploads.append((index, f"template-input-{index}", f"input/{file_name}", src))

        if created:
            ledger_entry = self.template_map.get(stem)
            wanted_slug = ""
            if isinstance(ledger_entry, dict) and not ledger_entry.get("uid"):
                # A ledger entry with a slug but no uid is an explicit route request: the page
                # this stem gets should live at that slug (the template file name, kebab-cased),
                # not at the slug its title happens to produce.
                wanted_slug = (ledger_entry.get("slug") or "").strip()
            body = {
                "type": "workflow",
                "slug": wanted_slug or slug_for_title(fields["title"], stem),
                "schema_version": 2,
                "visibility": "public",
                "enabled": True,
                "source_locale": "en",
                "available_surfaces": fields.get("available_surfaces")
                or common.available_surfaces_for(self.index.get(stem)),
                "change_id": self.change_id,
                "expected_draft_rev": self.cat.state()["draft_rev"],
                **fields,  # full authored document (same fields the update path PUTs)
            }
            if self.dry_run:
                return {"stem": stem, "status": "dry-run-create", "slug": body["slug"],
                        "api": bool(api_path), "changed": plan["changed"],
                        "held": plan.get("held") or [],
                        "available_surfaces": body.get("available_surfaces")}
            idem = "ccc-create-" + hashlib.sha256(
                (stem + sha256_file(ui) + self.change_id).encode()).hexdigest()[:32]
            resp = self.cat.create(body, idem)
            uid = resp.get("uid") or (resp.get("data") or {}).get("uid")
            if not uid:
                return {"stem": stem, "status": "failed", "reason": "create returned no uid"}
            self.new_mappings[stem] = uid
            doc = self.cat.draft_record(uid)
            doc = doc.get("data") or doc
            slug = doc.get("slug") or body["slug"]

        if self.dry_run:
            dry = {"stem": stem, "status": "dry-run-update", "uid": uid, "slug": slug,
                   "api": bool(api_path), "changed": plan["changed"],
                   "held": plan.get("held") or [],
                   "covers": bool(cover_uploads),
                   "samples": [u[2] for u in sample_uploads]}
            if "available_surfaces" in fields:
                dry["available_surfaces"] = fields["available_surfaces"]
            return dry

        if not created:
            self.checked_draft(uid, doc)
        # media: graph pair (r2) + covers (media), one uid and one name per field.
        # A record whose entry says `catalog_owned: [graph]` keeps its published pair: the repo
        # has no authority over that file, and a media ref cannot be merged field by field.
        refs = {}
        uploads = []
        # A record that already carries the graph pair keeps it: re-creating media that exists
        # answers 409 on this API, and a copy-only change has no business re-uploading bytes.
        # `--force-media` (a template file the caller says changed) still replaces them.
        current_version = ((doc or {}).get("workflow_versions") or [{}])[0]
        existing_refs = {}
        if current_version.get("download"):
            existing_refs["workflow_graph"] = current_version["download"]
        if current_version.get("api"):
            existing_refs["api_workflow"] = current_version["api"]
        if not self.no_graph and not plan.get("graph_owned"):
            if current_version.get("download") and not plan["replace_graph"]:
                refs["workflow_graph"] = current_version["download"]
            else:
                uploads.append(("workflow_graph", "r2", f"{slug}/workflow-ui-v1.json", ui))
            if api_path:
                if current_version.get("api") and not plan["replace_graph"]:
                    refs["api_workflow"] = current_version["api"]
                else:
                    uploads.append(("api_workflow", "r2", f"{slug}/workflow-api-v1.json", api_path))
            elif current_version.get("api"):
                # no-graph (or a conversion that could not run): never drop the API twin the
                # record already carries — only the UI graph may change.
                refs["api_workflow"] = current_version["api"]
        for role, src, name, path in uploads:
            existing = existing_refs.get(role)
            if existing and existing.get("id"):
                resp = self.cat.replace_media(uid, existing["id"], existing.get("name") or name, path,
                                              self.change_id)
                refs[role] = {"src": src, "id": existing["id"],
                              "file_version_uid": resp.get("revision_uid") or resp.get("file_version_uid"),
                              "name": resp.get("name") or existing.get("name") or name}
                continue
            idem = "ccc-media-" + hashlib.sha256(
                (uid + role + name + sha256_file(path)).encode()).hexdigest()[:32]
            resp = self.cat.upload(uid, role, name, path, self.change_id, idem)
            refs[role] = {"src": src, "id": resp["uid"],
                          "file_version_uid": resp["revision_uid"], "name": resp["name"]}
        for field, role, cover in cover_uploads:
            name = f"{slug}/{role}-{cover.name}"
            existing = (doc or {}).get(field)
            if isinstance(existing, dict) and existing.get("id"):
                if not self.refresh_covers:
                    # The record already carries this logical use (the Cloud importer named its
                    # covers after the slug, so the name differs from ours): keep its ref.
                    refs[role] = existing
                    continue
                resp = self.cat.replace_media(uid, existing["id"], existing.get("name") or name, cover,
                                              self.change_id)
                refs[role] = {"src": "media", "id": existing["id"],
                              "file_version_uid": resp.get("revision_uid") or resp.get("file_version_uid"),
                              "name": resp.get("name") or existing.get("name") or name}
                continue
            idem = "ccc-media-" + hashlib.sha256(
                (uid + role + name + sha256_file(cover)).encode()).hexdigest()[:32]
            resp = self.cat.upload(uid, role, name, cover, self.change_id, idem)
            refs[role] = {"src": "media", "id": resp["uid"],
                          "file_version_uid": resp["revision_uid"], "name": resp["name"]}

        # Sample inputs: upload the bytes and keep an attachment named `input/<file>` per port.
        if sample_uploads and not (self.no_media or self.no_samples):
            attachments = [a for a in (doc.get("attachments") or []) if isinstance(a, dict)]
            by_name = {a.get("name"): a for a in attachments if a.get("name")}
            for index, role, name, src in sample_uploads:
                existing = by_name.get(name)
                if isinstance(existing, dict) and isinstance(existing.get("file"), dict) \
                        and existing["file"].get("id"):
                    continue
                idem = "ccc-media-" + hashlib.sha256(
                    (uid + role + name + sha256_file(src)).encode()).hexdigest()[:32]
                resp = self.cat.upload(uid, role, name, src, self.change_id, idem)
                by_name[name] = {"name": name, "file": {
                    "src": "media", "id": resp["uid"],
                    "file_version_uid": resp["revision_uid"], "name": resp.get("name") or name}}
            fields["attachments"] = [by_name[k] for k in by_name if k]

        # Uploads advance the draft CAS token; re-read before PUT so expected_* match.
        fresh = self.checked_draft(uid, doc)
        if not fresh.get("expected_draft_rev"):
            raise SystemExit(
                f"draft {uid} ({stem}) has no expected_draft_rev after media upload; "
                "refusing to PUT a body the API will reject"
            )

        # one full-document PUT: server fields stripped, only managed fields replaced
        out = {k: v for k, v in fresh.items() if k not in SERVER_FIELDS}
        out.update(fields)
        # The server validates the whole document on save; an existing live/draft copy that
        # predates the 2000-character ceiling would block every future save of this record.
        _ld = out.get("long_description")
        if isinstance(_ld, str) and len(_ld.strip()) > MAX_LONG_DESCRIPTION:
            _t = _ld.strip()
            _clip = _t[:MAX_LONG_DESCRIPTION - 1]
            if " " in _clip[-200:]:
                _clip = _clip[:_clip.rfind(" ")]
            _clip = _clip.rstrip() + "…"
            if len(_clip) > MAX_LONG_DESCRIPTION:
                _clip = _t[:MAX_LONG_DESCRIPTION - 1] + "…"
            self.print(f"  ! {stem}: existing long_description is {len(_t)} characters — clipped "
                       f"to {len(_clip)}")
            out["long_description"] = _clip
        out["change_id"] = self.change_id
        existing = fresh.get("workflow_versions") or []
        top = existing[0] if existing else {}
        want_dl = refs.get("workflow_graph")
        want_api = refs.get("api_workflow")
        if self.no_graph or plan.get("graph_owned"):
            pass
        elif top and top.get("download") == want_dl and top.get("api") == want_api:
            # refs identical (metadata-only / --no-graph): keep the existing version list
            # untouched (newer drafts can carry V2 at the top; re-wrapping it as a second
            # V1 duplicates media reference names and the API rejects the PUT)
            pass
        elif top and top.get("name") and top.get("name") != "V1":
            newv = dict(top)
            if want_dl:
                newv["download"] = want_dl
            if want_api:
                newv["api"] = want_api
            out["workflow_versions"] = [newv] + existing[1:]
        else:
            version = {"name": "V1"}
            if want_dl:
                version["download"] = want_dl
            if want_api:
                version["api"] = want_api
            if len(version) > 1:
                out["workflow_versions"] = [version] + [
                    v for v in existing if v.get("name") != "V1"]
        for field, role, _suffix in COVER_FIELDS:
            if role in refs:
                out[field] = refs[role]
        out["expected_draft_rev"] = fresh["expected_draft_rev"]
        out["expected_revision_uid"] = fresh["expected_revision_uid"]
        idem = "ccc-put-" + hashlib.sha256(
            (uid + str(fresh.get("revision_uid")) + json.dumps(out, sort_keys=True)).encode()).hexdigest()[:32]
        try:
            self.cat.put(uid, out, idem)
        except SystemExit as exc:
            # `output_type` is validated against the outputs the server derives from the graph, not
            # against `io.outputs`, so a value derived from the index can still be refused (a
            # single declared video output with speech + image inputs must stay `mixed`). Keep the
            # record's own value, then fall back to `mixed`, before giving up.
            if "output_type" not in str(exc):
                raise
            for candidate in (fresh.get("output_type"), "mixed"):
                if not candidate or candidate == out.get("output_type"):
                    continue
                retry = dict(out)
                retry["output_type"] = candidate
                current = self.checked_draft(uid, doc)
                retry["expected_draft_rev"] = current["expected_draft_rev"]
                try:
                    self.cat.put(uid, retry, idem + "-ot-" + candidate)
                except SystemExit as exc2:
                    if "output_type" not in str(exc2):
                        raise
                    continue
                out = retry
                break
            else:
                raise

        # verify: every pinned ref must serve bytes
        after = self.cat.draft_record(uid)
        after = after.get("data") or after
        draft_rev = self.cat.state()["draft_rev"]
        bad = []
        for path, ref in iter_refs(after):
            if not self.cat.preview_ok(draft_rev, ref):
                bad.append(path)
        if bad:
            return {"stem": stem, "uid": uid, "slug": slug, "status": "failed",
                    "bad_refs": bad, "reason": "draft saved but preview failed: " + ", ".join(bad)}
        return {
            "stem": stem, "status": "created" if created else "updated", "uid": uid, "slug": slug,
            "api": bool(api_path), "covers": bool("static_thumb" in refs or after.get("static_thumb")), "bad_refs": bad,
            "via": plan["via"], "source": plan["kind"], "changed": plan["changed"],
            "held": plan.get("held") or [],
            "preview": f"{os.environ.get('CCC_PUBLIC_ORIGIN', 'https://comfy.org')}/admin/catalog",
        }


def iter_refs(node, path="$"):
    if isinstance(node, dict):
        if isinstance(node.get("id"), str) and node.get("src") in ("media", "r2"):
            yield path, node
            return
        for key, value in node.items():
            yield from iter_refs(value, f"{path}.{key}")
    elif isinstance(node, list):
        for idx, value in enumerate(node):
            yield from iter_refs(value, f"{path}[{idx}]")


def shard_of(stems, spec: str):
    """`--shard 1/4` -> slice 1 of 4 of the sorted, de-duplicated stem list."""
    m = re.fullmatch(r"\s*(\d+)\s*/\s*(\d+)\s*", spec or "")
    if not m:
        raise SystemExit("--shard must look like 1/4")
    index, total = int(m.group(1)), int(m.group(2))
    if not 1 <= index <= total:
        raise SystemExit(f"--shard {index}/{total}: the index must be between 1 and {total}")
    ordered = sorted(dict.fromkeys(stems))
    return [stem for position, stem in enumerate(ordered) if position % total == index - 1]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--repo", default=".", type=Path)
    ap.add_argument("--stems", nargs="*", default=[])
    ap.add_argument("--changed-files", nargs="*", default=[],
                    help="paths from a push/PR; stems are derived from templates/<stem>.json")
    ap.add_argument("--mode", choices=("create", "push", "upsert"), default="upsert")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--change-id", default="ci-ccc-sync")
    ap.add_argument("--summary", default=os.environ.get("GITHUB_STEP_SUMMARY"))
    ap.add_argument("--map", default="scripts/ccc/template-map.json", type=Path,
                    help="committed stem -> uid/slug ledger; the only source of identity")
    ap.add_argument("--records", default="scripts/ccc/records.json", type=Path,
                    help="committed snapshot of the catalog's long-form copy (pull_records.py)")
    ap.add_argument("--jobs", type=int, default=4,
                    help="workers for the read/convert phase; catalog writes stay sequential")
    ap.add_argument("--shard", default="", metavar="I/N",
                    help="process only slice I of N of the stems (1-based), for splitting a run")
    ap.add_argument("--force-media", action="store_true",
                    help="re-upload the graphs even when the composed document is unchanged")
    ap.add_argument("--adopt-unmapped", action="store_true",
                    help="bootstrap only: pair an unmapped template with a legacy record by slug "
                         "prefix / exact title. Off by default because it can pair the wrong record.")
    ap.add_argument("--no-samples", action="store_true",
                    help="skip sample-input uploads (oversized ones are refused by the API)")
    ap.add_argument("--no-media", action="store_true",
                    help="field backfill only: leave attachments and covers untouched")
    ap.add_argument("--no-graph", action="store_true",
                    help="preserve both UI and API graphs")
    ap.add_argument("--allow-foreign", action="store_true",
                    help="write a record whose draft holds an unpublished edit we did not write")
    ap.add_argument("--hashes", default="scripts/ccc/workflow-hashes.json", type=Path,
                    help="committed workflow JSON SHA-256 baseline (workflow_hashes.py)")
    ap.add_argument("--accept-remote-graph-change", action="store_true",
                    help="overwrite a remote workflow JSON whose SHA-256 differs from the "
                         "baseline (only after the operator inspected/pulled the remote change)")
    ap.add_argument("--refresh-covers", action="store_true",
                    help="re-upload covers from templates/<stem>-1.webp (and -2.webp as "
                         "thumbnail_comparison when the template is a compareSlider). Off by "
                         "default: an existing cover may be one a person set in the admin.")
    args = ap.parse_args(argv)
    LAST_RUN.clear()
    changed_graphs = set()
    stems = list(args.stems)
    for path in args.changed_files:
        m = re.match(r"templates/([^/]+)\.json$", path)
        if m and not m.group(1).startswith("index"):
            changed_graphs.add(m.group(1))
            stems.append(m.group(1))
    if args.all:
        stems = [s for s in load_index(args.repo) if (args.repo / "templates" / f"{s}.json").exists()]
    stems = list(dict.fromkeys(stems))
    if args.shard:
        stems = shard_of(stems, args.shard)
        print(f"shard {args.shard}: {len(stems)} template(s)")
    if not stems:
        print("nothing to do: pass --stems, --changed-files or --all")
        return 0

    key = os.environ.get("CCC_API_KEY")
    if not key:
        print("CCC_API_KEY is not set — the sync was skipped")
        if args.summary:
            with open(args.summary, "a") as fh:
                fh.write("\n## CCC draft sync\n\n")
                fh.write("Skipped: `CCC_API_KEY` is not configured for this repository, so the "
                         "catalog could not be read. Nothing was written.\n")
        return 2
    base = os.environ.get("CCC_API_BASE_URL", "https://cloud.comfy.org")
    cat = Catalog(base, key, dry_run=args.dry_run)
    ctx = cat.authoring()
    if not ctx.get("can_edit"):
        print("key cannot edit — aborting")
        return 2

    template_map = {}
    map_path = args.repo / args.map if not args.map.is_absolute() else args.map
    if map_path.exists():
        raw = json.loads(map_path.read_text())
        template_map = {k: v for k, v in raw.items()
                        if not k.startswith("_") and isinstance(v, (str, dict))}
        print(f"template map: {len(template_map)} entry/entries from {map_path}")
        typos = sorted({f"{stem}:{field}" for stem, entry in template_map.items()
                        if isinstance(entry, dict)
                        for field in (entry.get("catalog_owned") or ())
                        if field not in MANAGED_FIELDS})
        if typos:
            print("WARNING catalog_owned names fields this tool never writes: "
                  + ", ".join(typos[:10]))

    hash_path = args.hashes if args.hashes.is_absolute() else args.repo / args.hashes
    hash_baseline = {}
    if hash_path.exists():
        raw = json.loads(hash_path.read_text())
        hash_baseline = {k: v for k, v in raw.items()
                         if not k.startswith("_") and isinstance(v, dict)}
        print(f"workflow-hash baseline: {len(hash_baseline)} template(s) from {hash_path}")
    else:
        print(f"workflow-hash baseline: {hash_path} missing — existing workflow JSON pushes "
              "will be skipped pending human review of both graphs")

    records = {}
    records_path = args.records if args.records.is_absolute() else args.repo / args.records
    if records_path.exists():
        raw = json.loads(records_path.read_text())
        records = {k: v for k, v in raw.items() if not k.startswith("_")}
        print(f"records snapshot: {len(records)} record(s) from {records_path}")
    else:
        # without the snapshot nothing long-form is written, and nothing long-form is lost
        print(f"records snapshot: {records_path} missing — long-form copy left untouched")

    syncer = Syncer(args.repo, cat, args.change_id, args.dry_run, template_map,
                    adopt_unmapped=args.adopt_unmapped, records=records,
                    force_media=args.force_media, changed_graphs=changed_graphs, mode=args.mode,
                    refresh_covers=args.refresh_covers,
                    allow_foreign=args.allow_foreign, no_graph=args.no_graph,
                    no_media=args.no_media, no_samples=args.no_samples,
                    hash_baseline=hash_baseline,
                    accept_remote_graph_change=args.accept_remote_graph_change)
    syncer.bulk = len(stems) > 10          # one live sweep instead of a search per stem
    syncer.draft_bulk = len(stems) > 3     # one staging sweep instead of a search per stem
    if not args.no_graph:
        print(f"object_info: {'loaded' if syncer.object_info() else 'UNAVAILABLE'}")

    # phase 1 reads in parallel, phase 2 writes one record at a time (one draft CAS token)
    started = time.time()
    if args.jobs > 1 and len(stems) > 1:
        with ThreadPoolExecutor(max_workers=args.jobs) as pool:
            plans = list(pool.map(syncer.plan, stems))
    else:
        plans = [syncer.plan(stem) for stem in stems]
    print(f"planned {len(plans)} template(s) in {time.time() - started:.1f}s "
          f"({args.jobs} worker(s)); writing sequentially")

    results = []
    for plan in plans:
        try:
            results.append(syncer.commit(plan))
        except SystemExit as exc:
            results.append({"stem": plan["stem"], "status": "failed", "reason": str(exc)[:400]})
        except Exception as exc:  # noqa: BLE001 - one record must not kill the batch
            results.append({"stem": plan["stem"], "status": "failed",
                            "reason": f"{type(exc).__name__}: {exc}"[:400]})

    if syncer.new_mappings:
        ledger = syncer.work / "new-mappings.json"
        ledger.write_text(json.dumps(syncer.new_mappings, indent=1, sort_keys=True))
        print("new records created — add these to scripts/ccc/template-map.json:\n"
              + json.dumps(syncer.new_mappings, indent=1, sort_keys=True))

    written = [r for r in results if r["status"] in ("created", "updated")]
    unchanged = [r for r in results if r["status"] == "unchanged"]
    dry = [r for r in results if r["status"].startswith("dry-run")]
    bad = [r for r in results if r["status"] in ("failed", "skipped", "conflict")]
    print(json.dumps({"written": len(written), "unchanged": len(unchanged),
                      "dry_run": len(dry), "failed_or_skipped": len(bad),
                      "results": results}, indent=1))

    LAST_RUN.clear()
    LAST_RUN.update({
        "results": results,
        "new_mappings": dict(syncer.new_mappings),
        "change_id": args.change_id,
        "dry_run": bool(args.dry_run),
    })

    if args.summary:
        with open(args.summary, "a") as fh:
            fh.write("\n## CCC draft sync\n\n")
            fh.write(f"{len(written)} record(s) written as drafts, {len(unchanged)} unchanged, "
                     f"{len(bad)} skipped/failed. Change ID: `{args.change_id}`\n\n")
            fh.write("| template | status | slug | notes |\n|---|---|---|---|\n")
            for r in results:
                note = r.get("reason") or (", ".join(r.get("bad_refs") or []) or
                                           (", ".join(r.get("changed") or [])) or
                                           ("no API graph" if r.get("api") is False else ""))
                if r["status"] == "created":
                    note = (note + " " if note else "") + "**add to template-map.json**"
                fh.write(f"| `{r['stem']}` | {r['status']} | {r.get('slug', '')} | {note} |\n")
            fh.write("\nPublishing is manual: https://comfy.org/admin/catalog → filter by the change ID "
                     "→ Approve (staging) → Final review → Publish.\n")
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
