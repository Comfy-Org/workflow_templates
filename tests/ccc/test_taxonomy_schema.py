"""Schema and hygiene validation tests for root taxonomy.toml."""

from __future__ import annotations

import math
import re
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TAXONOMY_PATH = REPO_ROOT / "taxonomy.toml"

ID_RE = re.compile(r"^[a-z0-9_]{1,64}$")
VALID_ACTIONS = {"prefer", "handoff_to_agent", "closest_alternatives", "demote"}
VALID_MODALITIES = {"image", "video", "audio", "3d", "vector", "text"}
VALID_INPUTS = {
    "none",
    "any",
    "image",
    "2 images",
    "3 images",
    "image, mask",
    "image, audio",
    "image, video",
    "video",
    "video, audio",
    "audio",
}

FORBIDDEN_PATTERNS = (
    re.compile(r"/home/[a-zA-Z0-9._-]+/"),
    re.compile(r"/Users/[a-zA-Z0-9._-]+/"),
    re.compile(r"[A-Za-z]:\\Users\\"),
    re.compile(r"\bspike/\d+"),
    re.compile(r"\b(ghp_|github_pat_|sk-[A-Za-z0-9]{16,}|xox[baprs]-)"),
    re.compile(r"(?i)(api_key|secret_key|access_token|password)\s*="),
)


def _load_taxonomy() -> tuple[str, dict]:
    raw = TAXONOMY_PATH.read_text(encoding="utf-8")
    data = tomllib.loads(raw)
    return raw, data


def test_taxonomy_parses_with_tomllib_and_has_expected_top_level_sections():
    assert TAXONOMY_PATH.is_file(), "taxonomy.toml must exist at repository root"
    _, data = _load_taxonomy()
    assert data.get("schema_version") == "router-intent/1"
    for section in ("ranking", "policy", "catalog", "region"):
        assert section in data, f"missing top-level section [{section}]"
    assert isinstance(data["ranking"], dict)
    assert isinstance(data["policy"], dict)
    assert isinstance(data["catalog"], dict)
    assert isinstance(data["region"], list) and len(data["region"]) >= 18


def test_taxonomy_regions_have_unique_ids_and_valid_schema():
    _, data = _load_taxonomy()
    seen_ids: set[str] = set()
    prefer_count = 0

    for region in data["region"]:
        rid = region.get("id")
        assert isinstance(rid, str) and ID_RE.match(rid), f"invalid region id: {rid!r}"
        assert rid not in seen_ids, f"duplicate region id: {rid}"
        seen_ids.add(rid)

        action = region.get("action")
        assert action in VALID_ACTIONS, f"region {rid}: invalid action {action!r}"

        inputs = region.get("inputs")
        assert isinstance(inputs, list) and inputs, f"region {rid}: inputs must be non-empty list"
        for inp in inputs:
            assert inp in VALID_INPUTS, f"region {rid}: invalid input {inp!r}"

        describe = region.get("describe")
        assert isinstance(describe, list) and describe and all(
            isinstance(s, str) and s.strip() for s in describe
        ), f"region {rid}: describe must be a non-empty list of strings"

        anti = region.get("anti", [])
        assert isinstance(anti, list) and all(
            isinstance(s, str) and s.strip() for s in anti
        ), f"region {rid}: anti must be a list of non-empty strings (may be empty when using region hull)"

        if action == "prefer":
            prefer_count += 1
            modalities = region.get("output_modalities")
            assert isinstance(modalities, list) and modalities, (
                f"prefer region {rid}: output_modalities must be non-empty"
            )
            for mod in modalities:
                assert mod in VALID_MODALITIES, f"region {rid}: invalid modality {mod!r}"

            boost = region.get("boost")
            assert isinstance(boost, (int, float)) and math.isfinite(boost) and boost > 0, (
                f"prefer region {rid}: invalid boost {boost!r}"
            )
            assert isinstance(region.get("prefer_local"), list)
            assert isinstance(region.get("prefer_partner"), list)

    assert prefer_count >= 18


def test_taxonomy_overrides_are_well_formed():
    _, data = _load_taxonomy()
    overrides = data.get("override", [])
    assert isinstance(overrides, list)
    for ov in overrides:
        assert isinstance(ov.get("template"), str) and ov["template"].strip()
        penalty = ov.get("penalty")
        assert isinstance(penalty, (int, float)) and math.isfinite(penalty) and penalty > 0
        assert isinstance(ov.get("reason"), str) and ov["reason"].strip()


def test_taxonomy_contains_no_private_paths_or_secrets():
    raw, _ = _load_taxonomy()
    for pattern in FORBIDDEN_PATTERNS:
        match = pattern.search(raw)
        assert match is None, f"taxonomy.toml matched forbidden pattern {pattern.pattern}: {match.group(0)!r}"
