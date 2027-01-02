#!/usr/bin/env python3
"""Shared, read-only helpers for the CCC scripts.

`audit_map.py` (builds the identity ledger), `pull_records.py` (snapshots the live records)
and `sync_to_ccc.py` (writes drafts) all import this module, so they can never disagree
about what a slug, a title family or a graph fingerprint means.

Nothing in here writes to the catalog: every request is a GET. The UI->API converter is the
same one `comfy-cli` shells out to, called in process because the subprocess costs 2-20 s per
template while the call itself costs ~1 ms.
"""

from __future__ import annotations

import collections
import hashlib
import json
import logging
import os
import re
import threading
import time
from pathlib import Path
from uuid import UUID

import requests

DEFAULT_BASE = "https://cloud.comfy.org"

MODEL_KEYS = ("ckpt_name", "unet_name", "vae_name", "clip_name", "lora_name", "model",
              "model_name", "checkpoint", "weights")
SHARE_ID = re.compile(r"-[0-9a-f]{12}$")          # legacy Hub share id appended to public slugs
VERSION_TOKEN = re.compile(r"^v?\d+(?:\.\d+)*$")  # `1.1`, `2.5`, `4`, `v3`

# The fields `pull_records.py` snapshots. Short copy (title/description/tags/model_labels) is
# authored in templates/index.json; the long-form half is authored in the catalog and must
# survive a sync, so it lives in scripts/ccc/records.json and is read back from there.
RECORD_FIELDS = (
    "uid", "slug", "template_name", "title", "description", "long_description",
    "tags", "model_labels", "template_category", "io", "output_type", "generation_type",
    "faq", "use_cases", "runnable", "compatibility",
)
LONG_FORM_FIELDS = ("long_description", "faq", "use_cases", "runnable", "compatibility")

# Which node classes mean which output modality. Used to check that a version successor is
# still the same kind of workflow (an image workflow must not adopt a video record).
_OUTPUT_CLASSES = (
    ("video", ("SaveVideo", "SaveWEBM", "VHS_VideoCombine", "CreateVideo", "SaveAnimatedWEBP",
               "SaveSVGToVideo")),
    ("audio", ("SaveAudio", "PreviewAudio", "SaveAudioMP3", "SaveAudioOpus")),
    ("image", ("SaveImage", "PreviewImage", "Image Save", "SaveImageWebsocket")),
    ("3d", ("SaveGLB", "SaveMesh", "Preview3D", "ExportGLB", "Save3D")),
)


# ---------------------------------------------------------------------- graph ledger
def draft_fingerprints(cat, doc):
    """Hash the editable draft, which can be newer than the published graph."""
    version = (doc.get("workflow_versions") or [{}])[0]
    result = {}
    rev = doc.get("expected_draft_rev")
    if not rev and any(version.get(k) for k in ("api", "download")):
        raise ValueError("missing draft revision")
    for key in ("api", "download"):
        ref = version.get(key)
        if not ref:
            result[key + "_sha"] = None
            continue
        base = cat.base.rstrip("/")
        if not base.endswith("/api/v1/catalog"):
            base += "/api/v1/catalog"
        url = f"{base}/preview-media/{rev}/{ref['id']}/{ref['file_version_uid']}"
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


def matches(expected, uid, observed):
    """Only the last confirmed CCC pair can authorize graph replacement."""
    return bool(observed.get("download_sha") and baseline_pair(expected, uid) == observed)


def record(previous, result):
    """Preserve mapping policy and the last verified pair across repeated skips."""
    row = dict(previous)
    if result.get("synced") and result["status"] in ("created", "updated"):
        row["synced"] = result["synced"]
        row.pop("conflict", None)
    elif result["status"] in ("skipped", "conflict") and "observed" in result:
        row["conflict"] = {"reason": result.get("reason", "graph drift"), **result["observed"]}
    return row


def parse_ledger(raw: str | bytes) -> dict:
    """Reject repeated JSON keys before the decoder silently keeps the last value."""
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate template-map key: {key}")
            result[key] = value
        return result

    ledger = json.loads(raw, object_pairs_hook=unique)
    validate_ledger(ledger)
    return ledger


def uid_key(uid: str) -> str:
    if not isinstance(uid, str) or not uid or uid.strip() != uid:
        raise ValueError("invalid CCC uid")
    try:
        return str(UUID(uid))
    except ValueError:
        return uid.casefold()


def reserved_uids(ledger: dict) -> set[str]:
    """Secondary records are for review only, even if the primary is missing remotely."""
    return {
        uid_key(row["uid"])
        for stem, entry in ledger.items()
        if not stem.startswith("_") and isinstance(entry, dict)
        for row in entry.get("same_name_records", [])
    }


def validate_ledger(ledger: dict) -> None:
    """Reserve both primary and secondary UIDs across the whole map."""
    owners = {}
    names = set()

    def claim(uid, stem):
        key = uid_key(uid)
        if key in owners:
            raise ValueError(f"duplicate CCC uid {uid}: {owners[key]} and {stem}")
        owners[key] = stem

    for stem, entry in ledger.items():
        if stem.startswith("_"):
            continue
        if stem.casefold() in names:
            raise ValueError(f"duplicate template name: {stem}")
        names.add(stem.casefold())
        uid = entry.get("uid") if isinstance(entry, dict) else entry
        if isinstance(entry, dict):
            if "synced" in entry and entry["synced"].get("uid") != uid:
                raise ValueError(f"baseline UID mismatch: {stem}")
            secondary = entry.get("same_name_records", [])
            if not isinstance(secondary, list) or (secondary and not uid):
                raise ValueError(f"invalid same_name_records: {stem}")
            for row in secondary:
                if not isinstance(row, dict) or not row.get("uid"):
                    raise ValueError(f"missing secondary UID: {stem}")
                claim(row["uid"], stem)
        if uid:
            claim(uid, stem)


def kebab(text: str) -> str:
    s = (text or "").lower().replace("&", " and ")
    s = re.sub(r"[^a-z0-9]+", "-", s)
    return re.sub(r"-{2,}", "-", s).strip("-")


def slug_core(slug: str) -> str:
    """Public slugs end in `-<12 hex>`; the part before it is the readable, stable half."""
    return SHARE_ID.sub("", (slug or "").strip("-/").split("/")[-1])


def norm_title(text: str) -> str:
    """Lowercase, punctuation-free, whitespace-collapsed — the identity of a title's wording."""
    s = (text or "").lower().replace("&", " and ")
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", s).split())


def title_family(text: str) -> str:
    """A title with its version tokens removed: `Flux 1.1 Pro` and `Flux 1.2 Pro` agree."""
    words = [w for w in norm_title(text).split() if not VERSION_TOKEN.match(w)]
    return " ".join(words)


def title_version(text: str) -> tuple:
    """The leading version number of a title as a comparable tuple: `2.5` -> (2, 5), `v4` -> (4,).

    `()` when the title carries no version at all, which makes it the oldest of its family.
    """
    for word in re.findall(r"[a-z0-9]+(?:\.\d+)*", (text or "").lower()):
        if VERSION_TOKEN.match(word):
            nums = word.lstrip("v").split(".")
            try:
                return tuple(int(n) for n in nums)
            except ValueError:
                return ()
    return ()


# ----------------------------------------------------------------------------- graphs
def signature(graph: dict):
    """(node class-type multiset, model weight filenames) — what survives a rename."""
    classes = collections.Counter()
    models = set()
    for node in (graph or {}).values():
        if not isinstance(node, dict):
            continue
        classes[node.get("class_type") or "?"] += 1
        for key, value in (node.get("inputs") or {}).items():
            if key in MODEL_KEYS or key.endswith(("_name", "_file")):
                if isinstance(value, str) and value.lower().endswith(
                        (".safetensors", ".ckpt", ".pth", ".pt", ".bin", ".gguf", ".onnx")):
                    models.add(value)
    return classes, frozenset(models)


def jaccard(a: collections.Counter, b: collections.Counter) -> float:
    inter = sum((a & b).values())
    union = sum((a | b).values())
    return inter / union if union else 0.0


def set_jaccard(a: frozenset, b: frozenset) -> float:
    if not a and not b:
        return 1.0
    return len(a & b) / len(a | b) if (a | b) else 1.0


def graph_modalities(classes: collections.Counter) -> frozenset:
    """Crude but stable output modality of a graph, from the saver classes it contains."""
    kinds = set()
    for kind, names in _OUTPUT_CLASSES:
        if any(classes.get(name) for name in names):
            kinds.add(kind)
    return frozenset(kinds)


def io_modalities(entry: dict) -> frozenset:
    """Output modalities the template file declares (`io.outputs[].mediaType`, else mediaType)."""
    io_block = (entry or {}).get("io") or {}
    kinds = {(out or {}).get("mediaType") for out in (io_block.get("outputs") or [])}
    kinds = {k for k in kinds if k}
    if not kinds and (entry or {}).get("mediaType"):
        kinds = {entry["mediaType"]}
    return frozenset(kinds)


def works_on_cloud_for(entry: dict | None, ledger=None) -> bool:
    """Whether a template is Cloud-runnable (policy 2026-12-03).

    A template counts as Cloud-runnable unless the library marks it local-only
    (`includeOnDistributions == ["local"]`). Absent flag, `["cloud"]`, or a mixed list
    containing `"cloud"` all mean True.

    A ledger entry may carry an explicit `works_on_cloud` bool next to `uid`/`slug`; when
    present it wins. That is an escape hatch for a decision a person makes, not a rule: the only
    automatic signal is `includeOnDistributions == ["local"]`, and a template's absence from the
    Cloud template library says nothing about whether it runs on Cloud.
    """
    if isinstance(ledger, dict) and "works_on_cloud" in ledger:
        return bool(ledger["works_on_cloud"])
    dist = (entry or {}).get("includeOnDistributions")
    if dist == ["local"]:
        return False
    return True


LOCAL_DISTRIBUTIONS = ("local", "desktop", "mac", "windows")
TEMPLATE_SURFACES = ("cloud_templates", "local_templates")

# Pinned Comfy-Org/desktop-nodes package IDs (lowercased) and node classes allowed on
# Desktop-only `local_templates` workflows (`includeOnDistributions == ["desktop"]`),
# mirroring `services/catalog/ccc/desktopnodes/nodes.json` in Comfy-Org/cloud.
# Intentionally ships empty (fail-closed) until a real `Comfy-Org/desktop-nodes` release
# is pinned in both repos.
DESKTOP_CUSTOM_NODE_PACKAGES: frozenset[str] = frozenset()
DESKTOP_CUSTOM_NODE_CLASSES: frozenset[str] = frozenset()


def _is_desktop_custom_node_ref(
    item: object,
    *,
    desktop_node_packages: frozenset[str] = DESKTOP_CUSTOM_NODE_PACKAGES,
    desktop_node_classes: frozenset[str] = DESKTOP_CUSTOM_NODE_CLASSES,
) -> bool:
    if not isinstance(item, str):
        return False
    trimmed = item.strip()
    if not trimmed:
        return False
    return (
        trimmed.lower() in desktop_node_packages
        or trimmed in desktop_node_classes
    )


def _allows_desktop_custom_nodes(
    listed: list[str],
    requires: object,
    custom: object,
    *,
    desktop_node_packages: frozenset[str] = DESKTOP_CUSTOM_NODE_PACKAGES,
    desktop_node_classes: frozenset[str] = DESKTOP_CUSTOM_NODE_CLASSES,
) -> bool:
    if not listed or any(d != "desktop" for d in listed):
        return False
    if requires is True:
        return False
    declared: list[object] = []
    if isinstance(requires, (list, tuple)):
        declared.extend(requires)
    if isinstance(custom, (list, tuple)):
        declared.extend(custom)
    return bool(declared) and all(
        _is_desktop_custom_node_ref(
            pkg,
            desktop_node_packages=desktop_node_packages,
            desktop_node_classes=desktop_node_classes,
        )
        for pkg in declared
    )


def available_surfaces_for(
    entry: dict | None,
    *,
    desktop_node_packages: frozenset[str] = DESKTOP_CUSTOM_NODE_PACKAGES,
    desktop_node_classes: frozenset[str] = DESKTOP_CUSTOM_NODE_CLASSES,
) -> list[str]:
    """Catalog surfaces a template should appear on (policy 2026-12-09).

    Base is `["hub"]`, plus up to two derived template surfaces:

    * `cloud_templates` — the Templates dialog in Comfy Cloud; `local_templates` — the Templates
      window in Local ComfyUI and Desktop. These are the schema's `template: true` surfaces: the
      website maps them in `catalog-surfaces.ts` (`templateListIds`) and the endpoint that serves
      them is `GET /api/v1/catalog/templates?surface=…`.

    The template-surface rule mirrors the importer
    (`databases/catalog/tools/templates-parity.mjs::onSurface`) and the catalog's own
    `distributionSurface` table, so a save is never refused as
    "include_on_distributions keeps this template off <surface>":

    * a missing / null / empty `includeOnDistributions` puts a template on both lists;
    * otherwise `cloud_templates` needs `"cloud"`, and `local_templates` needs one of
      local/desktop/mac/windows;
    * `local_templates` excludes templates that require custom nodes, except Desktop-only
      templates (`includeOnDistributions == ["desktop"]`) whose declared packages/classes are
      in the pinned `Comfy-Org/desktop-nodes` allowlist (currently an empty stub until pinned).

    `desktop_starters` (the starter list on the Comfy Desktop Home screen) is checked by default
    per operator policy: every template gets it unless it needs custom nodes or is cloud-only.
    Records created before the policy were backfilled separately; the update merge only adds a
    missing surface, never removes one.

    Pure function of the index entry; no I/O.
    """
    entry = entry or {}
    requires = entry.get("requiresCustomNodes")
    custom = entry.get("customNodes")
    needs_custom = (
        requires is True
        or (isinstance(requires, (list, tuple)) and len(requires) > 0)
        or (isinstance(custom, (list, tuple)) and len(custom) > 0)
    )
    distributions = entry.get("includeOnDistributions")
    listed = (
        [d.strip().lower() for d in distributions if isinstance(d, str) and d.strip()]
        if isinstance(distributions, (list, tuple))
        else []
    )
    allows_local = not listed or any(d in LOCAL_DISTRIBUTIONS for d in listed)
    allows_cloud = not listed or "cloud" in listed
    allows_desktop_custom = _allows_desktop_custom_nodes(
        listed,
        requires,
        custom,
        desktop_node_packages=desktop_node_packages,
        desktop_node_classes=desktop_node_classes,
    )
    surfaces = ["hub"]
    if allows_cloud:
        surfaces.append("cloud_templates")
    if allows_local and (not needs_custom or allows_desktop_custom):
        surfaces.append("local_templates")
    if not needs_custom and listed != ["cloud"]:
        surfaces.append("desktop_starters")
    return surfaces


def reconcile_available_surfaces(
    existing: list[str] | None,
    want: list[str],
    *,
    works_on_cloud: bool = True,
) -> list[str]:
    """Merge derived template surfaces onto an existing record's `available_surfaces`.

    * Always restores missing wanted surfaces (`hub`, `cloud_templates`, `local_templates`) so
      legacy records that only carry `["hub", "desktop_starters"]` gain `local_templates` and
      `cloud_templates` on sync.
    * Removes a template surface (`cloud_templates`, `local_templates`) when it is disallowed by
      `works_on_cloud` or `want` (e.g. `include_on_distributions` or custom-node restrictions), so
      CCC `/draft/publish` never rejects the record.
    * Preserves `desktop_starters` (defaulted for non-cloud-only, non-custom-node templates per
      operator policy; never stripped once present) and any other human-curated surfaces already
      on the record.
    """
    effective_want = [
        s for s in want
        if not (s == "cloud_templates" and works_on_cloud is False)
    ]
    if not existing:
        return list(effective_want)

    deduped: list[str] = []
    for surface in existing:
        if not isinstance(surface, str) or surface in deduped:
            continue
        if surface in TEMPLATE_SURFACES and surface not in effective_want:
            continue
        deduped.append(surface)

    for surface in effective_want:
        if surface not in deduped:
            deduped.append(surface)
    return deduped


def sha8(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:12]


# ----------------------------------------------------------------------------- client
# Opaque list cursors die when someone publishes mid-sweep. Cap restarts so a flapping
# catalog cannot loop the pager forever.
STALE_CURSOR_RESTARTS = 3


def is_stale_cursor(status: int, detail: str = "", *, allow_empty: bool = False) -> bool:
    """True when a paged list response says the opaque cursor was invalidated mid-sweep.

    Live `/items` returns JSON `{"code":"STALE_CURSOR",...}`. The draft `/draft/staging`
    pager has been observed to answer the same condition with an empty 409 body — pass
    `allow_empty=True` only for that sweep. Other 409s (CAS, lock, idempotency) stay false.
    """
    if status != 409:
        return False
    text = detail or ""
    if "STALE_CURSOR" in text:
        return True
    return allow_empty and not text.strip()


class CatalogError(RuntimeError):
    def __init__(self, method: str, path: str, status: int, detail: str = ""):
        super().__init__(f"{method} {path} -> {status} {detail}"[:400])
        self.method = method
        self.path = path
        self.status = status
        self.detail = detail


class Client:
    """GET-only catalog client. One `requests.Session` per thread (sessions are not shareable)."""

    def __init__(self, base: str | None = None, key: str | None = None, retries: int = 4):
        self.base = (base or os.environ.get("CCC_API_BASE_URL") or DEFAULT_BASE).rstrip("/")
        self.key = key or os.environ.get("CCC_API_KEY") or ""
        if not self.key:
            raise SystemExit("CCC_API_KEY is not set")
        self.retries = retries
        self._local = threading.local()

    @property
    def session(self) -> requests.Session:
        s = getattr(self._local, "session", None)
        if s is None:
            s = requests.Session()
            s.headers.update({"X-API-Key": self.key, "Accept": "application/json"})
            self._local.session = s
        return s

    def abs_get(self, url: str):
        """(status, text) for an absolute URL that is not under /api/v1/catalog."""
        r = self.session.get(url, timeout=120)
        return r.status_code, r.text

    def get(self, path: str, params: dict | None = None, retries: int | None = None):
        """GET /api/v1/catalog<path> with backoff on 429/5xx. Raises CatalogError."""
        url = self.base + "/api/v1/catalog" + path
        attempts = retries or self.retries
        last = None
        for attempt in range(attempts):
            try:
                r = self.session.get(url, params=params, timeout=(15, 120))
            except requests.RequestException as exc:
                last = CatalogError("GET", path, 0, str(exc))
                if attempt == attempts - 1:
                    raise last
                time.sleep(min(20, 2 * (attempt + 1)))
                continue
            if r.status_code in (429, 500, 502, 503, 504):
                last = CatalogError("GET", path, r.status_code, r.text[:200])
                if attempt == attempts - 1:
                    raise last
                time.sleep(min(20, 2 * (attempt + 1)))
                continue
            if r.status_code >= 400:
                raise CatalogError("GET", path, r.status_code, r.text[:400])
            return r.json() if r.content else {}
        raise last or CatalogError("GET", path, 0, "unreachable")

    # --- higher-level reads
    def live(self):
        """Every live WORKFLOW record, one page at a time.

        A publish mid-sweep invalidates the opaque cursor (`409 STALE_CURSOR`). Discard the
        partial list, restart from page 1, and cap restarts so a flapping catalog fails clear.
        """
        endpoint = "/items?kind=WORKFLOW"
        restarts = 0
        while True:
            out, cursor = [], None
            try:
                while True:
                    path = (
                        "/items?kind=WORKFLOW&limit=100"
                        + (f"&cursor={cursor}" if cursor else "")
                    )
                    d = self.get(path)
                    out += d.get("items", [])
                    if not d.get("has_more") or not d.get("next_cursor"):
                        return out
                    cursor = d["next_cursor"]
            except CatalogError as exc:
                if not is_stale_cursor(exc.status, exc.detail):
                    raise
                restarts += 1
                if restarts > STALE_CURSOR_RESTARTS:
                    raise CatalogError(
                        "GET",
                        endpoint,
                        409,
                        f"catalog changed mid-sweep on {endpoint}; "
                        f"abort after {STALE_CURSOR_RESTARTS} restarts",
                    ) from exc
                print("live sweep restarted (publication changed)", flush=True)

    def record(self, uid: str) -> dict:
        """The full record document for one uid (`data` when the API wraps it)."""
        d = self.get(f"/items/{uid}")
        return d.get("data") or d

    def media(self, ref: dict) -> dict | None:
        if not ref or not ref.get("id"):
            return None
        url = f"{self.base}/api/v1/catalog/media/{ref['id']}/{ref['file_version_uid']}"
        status, text = self.abs_get(url)
        if status != 200:
            return None
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return None


# ----------------------------------------------------------------------------- conversion
def object_info(source, work: Path) -> dict | None:
    """One fetch of the Cloud object_info, cached in `.ccc-work/object_info.json` (shared)."""
    cached = work / "object_info.json"
    def parse(text):
        try:
            data = json.loads(text)
        except ValueError:
            return None
        if isinstance(data, dict) and any(isinstance(v, dict) and "input" in v
                                          for v in data.values()):
            return data
        return None

    if cached.exists() and (data := parse(cached.read_text())):
        return data
    try:
        status, text = source.abs_get(getattr(source, "root", source.base) + "/api/object_info")
        data = parse(text) if status == 200 else None
    except requests.RequestException:
        data = None
    if not data:
        # Never use a credentialed catalog session for a local converter.
        local = os.environ.get("COMFYUI_URL", "http://127.0.0.1:8188").rstrip("/")
        try:
            response = requests.get(local + "/api/object_info", timeout=(5, 60))
        except requests.RequestException:
            return None
        data = parse(response.text) if response.status_code == 200 else None
    if data:
        work.mkdir(parents=True, exist_ok=True)
        cached.write_text(json.dumps(data))
    return data


def ui_to_api(repo: Path, stem: str, work: Path, oi, cache: bool = False) -> dict | None:
    """`templates/<stem>.json` -> API prompt, in process. None when it cannot be converted."""
    if oi is None:
        return None
    ui = repo / "templates" / f"{stem}.json"
    cache_file = None
    if cache:
        # content addressed: a stale graph can never be served for an edited template
        cache_file = work / "api" / f"{stem}-{sha8(ui)}.api.json"
        if cache_file.exists():
            try:
                return json.loads(cache_file.read_text())
            except json.JSONDecodeError:
                pass
    try:
        from comfy_cli.workflow_to_api import convert_ui_to_api
    except Exception:  # comfy-cli not installed: the caller falls back to the CLI
        return None
    # the converter logs a warning per unmapped widget on unknown node types; the conversion
    # is still correct, and 775 templates of that would bury the run log
    logging.getLogger("comfy_cli.workflow_to_api").setLevel(logging.ERROR)
    try:
        api = convert_ui_to_api(json.loads(ui.read_text()), oi)
    except Exception:
        return None
    if not api:
        return None
    if cache_file is not None:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(json.dumps(api, indent=1))
    return api
