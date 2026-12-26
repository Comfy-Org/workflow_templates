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

# Arm B release schema invariants:
# - Current taxonomy ships 60 regions (49 prefer + 11 handoff_to_agent) with zero anti anchors.
MIN_REGION_COUNT = 60
MIN_PREFER_REGION_COUNT = 49
MIN_HANDOFF_REGION_COUNT = 11

REQUIRED_TOP_LEVEL_SECTIONS = (
    "meta",
    "ranking",
    "policy",
    "cluster_ranking",
    "catalog",
    "region",
    "override",
    "hardware",
)
ALLOWED_TOP_LEVEL_KEYS = {"schema_version", *REQUIRED_TOP_LEVEL_SECTIONS}

# Dead/legacy keys pruned during Arm B de-cruft must not regress back into taxonomy.toml.
DISALLOWED_TOP_LEVEL_KEYS = {
    "family",
    "families",
    "anti",
    "thresholds",
    "legacy",
    "v1",
    "routes",
    "defaults",
}
DISALLOWED_RANKING_KEYS = {
    "name_override_cos",
    "prefer_mode",
    "h4_task_override_cos",
    "h4_llm_exempt_margin",
    "h4_hard_refusal_cut",
    "disable_template_anti_vecs",
    "unmatched_zero_input_bonus",
    "sample_search_cap",
    "dictionary_word_context_guard",
    "local_hw_run_guard",
    "file_compat_flex",
}
DISALLOWED_CLUSTER_RANKING_KEYS = {
    "clamp_anti_zero",
    "prefer_mode",
    "local_prefer_mode",
    "strict_model_matching",
}
DISALLOWED_REGION_KEYS = {
    "zero_input_when_no_files",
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
    for section in REQUIRED_TOP_LEVEL_SECTIONS:
        assert section in data, f"missing top-level section [{section}]"
    for section in ("meta", "ranking", "policy", "cluster_ranking", "catalog", "hardware"):
        assert isinstance(data[section], dict), f"top-level [{section}] must be a table"
    assert isinstance(data["override"], list), "top-level [[override]] must be an array of tables"
    assert isinstance(data["region"], list) and len(data["region"]) >= MIN_REGION_COUNT, (
        f"expected >= {MIN_REGION_COUNT} Arm B regions, got {len(data.get('region', []))}"
    )


def test_taxonomy_has_no_disallowed_or_legacy_dead_keys():
    _, data = _load_taxonomy()

    top_keys = set(data.keys())
    disallowed_top = top_keys & DISALLOWED_TOP_LEVEL_KEYS
    assert not disallowed_top, f"disallowed/legacy top-level keys present: {sorted(disallowed_top)}"
    unexpected_top = top_keys - ALLOWED_TOP_LEVEL_KEYS
    assert not unexpected_top, f"unexpected top-level keys present: {sorted(unexpected_top)}"

    ranking_dead = set(data["ranking"].keys()) & DISALLOWED_RANKING_KEYS
    assert not ranking_dead, f"pruned legacy keys regressed in [ranking]: {sorted(ranking_dead)}"

    cluster_dead = set(data["cluster_ranking"].keys()) & DISALLOWED_CLUSTER_RANKING_KEYS
    assert not cluster_dead, (
        f"pruned legacy keys regressed in [cluster_ranking]: {sorted(cluster_dead)}"
    )

    region_dead = {
        (region.get("id", f"index:{idx}"), key)
        for idx, region in enumerate(data["region"])
        for key in set(region.keys()) & DISALLOWED_REGION_KEYS
    }
    assert not region_dead, f"pruned legacy keys regressed in [[region]]: {sorted(region_dead)}"


def test_taxonomy_regions_have_unique_ids_and_valid_schema():
    _, data = _load_taxonomy()
    seen_ids: set[str] = set()
    prefer_count = 0
    handoff_count = 0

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
        ), f"region {rid}: anti must be a list of non-empty strings"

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
        elif action == "handoff_to_agent":
            handoff_count += 1

    assert len(seen_ids) >= MIN_REGION_COUNT, (
        f"expected >= {MIN_REGION_COUNT} unique Arm B regions, got {len(seen_ids)}"
    )
    assert prefer_count >= MIN_PREFER_REGION_COUNT, (
        f"expected >= {MIN_PREFER_REGION_COUNT} prefer regions, got {prefer_count}"
    )
    assert handoff_count >= MIN_HANDOFF_REGION_COUNT, (
        f"expected >= {MIN_HANDOFF_REGION_COUNT} handoff_to_agent regions, got {handoff_count}"
    )


def test_taxonomy_arm_b_zero_anti_invariant():
    """Arm B uses the z_task discriminative hull instead of per-region anti anchors."""
    _, data = _load_taxonomy()
    non_empty_anti = {
        region.get("id", f"index:{idx}"): region.get("anti")
        for idx, region in enumerate(data["region"])
        if region.get("anti")
    }
    assert not non_empty_anti, (
        f"Arm B zero-anti invariant violated: regions have non-empty anti anchors: {non_empty_anti}"
    )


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
        assert match is None, (
            f"taxonomy.toml matched forbidden pattern {pattern.pattern}: {match.group(0)!r}"
        )
