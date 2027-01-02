"""Unit tests for CCC available_surfaces derivation and Syncer.build_fields."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
CCC_DIR = REPO_ROOT / "scripts" / "ccc"
if str(CCC_DIR) not in sys.path:
    sys.path.insert(0, str(CCC_DIR))

import ccc_common as common  # noqa: E402
import sync_to_ccc  # noqa: E402


def _make_syncer(*, template_map: dict | None = None, owned: dict | None = None):
    """Build a lightweight Syncer instance without touching network or filesystem."""
    syncer = object.__new__(sync_to_ccc.Syncer)
    syncer.records = {}
    syncer.template_map = template_map or {}
    syncer.owned = owned or {}
    syncer.held = {}
    syncer.print = lambda *_a, **_kw: None
    return syncer


def _base_entry(**overrides) -> dict:
    entry = {
        "name": "image_flux2",
        "title": "Flux 2 Text to Image",
        "description": "Generate photorealistic images with Flux 2.",
        "tags": ["Image", "Flux"],
        "models": ["Flux 2"],
        "section": "Image Generation",
        "io": {"inputs": [], "outputs": [{"mediaType": "image"}]},
    }
    entry.update(overrides)
    return entry


class TestAvailableSurfacesFor:
    @pytest.mark.parametrize("distributions", [None, [], ()])
    def test_default_distributions_include_all_derived_surfaces(self, distributions):
        entry = {} if distributions is None else {"includeOnDistributions": distributions}
        assert common.available_surfaces_for(entry) == [
            "hub",
            "cloud_templates",
            "local_templates",
            "desktop_starters",
        ]

    @pytest.mark.parametrize("distributions", [["cloud"], ("cloud",), ["CLOUD"]])
    def test_cloud_only_excludes_local_and_desktop_starters(self, distributions):
        assert common.available_surfaces_for({"includeOnDistributions": distributions}) == [
            "hub",
            "cloud_templates",
        ]

    @pytest.mark.parametrize("dist", ["local", "desktop", "mac", "windows", "LOCAL"])
    def test_local_distributions_exclude_cloud_templates(self, dist):
        assert common.available_surfaces_for({"includeOnDistributions": [dist]}) == [
            "hub",
            "local_templates",
            "desktop_starters",
        ]

    def test_mixed_cloud_and_local_includes_all_derived_surfaces(self):
        assert common.available_surfaces_for(
            {"includeOnDistributions": ["cloud", "desktop"]}
        ) == ["hub", "cloud_templates", "local_templates", "desktop_starters"]

    @pytest.mark.parametrize(
        "custom_fields",
        [
            {"requiresCustomNodes": True},
            {"requiresCustomNodes": ["ComfyUI-AnimateDiff"]},
            {"customNodes": ["ComfyUI-VideoHelperSuite"]},
        ],
    )
    def test_custom_nodes_exclude_local_templates_and_desktop_starters(self, custom_fields):
        assert common.available_surfaces_for(custom_fields) == ["hub", "cloud_templates"]

    def test_local_only_with_custom_nodes_is_hub_only(self):
        assert common.available_surfaces_for(
            {"includeOnDistributions": ["local"], "requiresCustomNodes": ["pkg"]}
        ) == ["hub"]

    def test_default_desktop_allowlist_is_empty_stub(self):
        assert common.DESKTOP_CUSTOM_NODE_PACKAGES == frozenset()
        assert common.DESKTOP_CUSTOM_NODE_CLASSES == frozenset()
        assert common.available_surfaces_for(
            {
                "includeOnDistributions": ["desktop"],
                "requiresCustomNodes": ["desktop-nodes"],
            }
        ) == ["hub"]

    @pytest.mark.parametrize(
        "desktop_pkg",
        [
            "desktop-nodes",
            "comfyui-desktop-nodes",
            "comfy-org/desktop-nodes",
            "Comfy-Org/desktop-nodes",
            "FixtureDesktopLoadImage",
        ],
    )
    def test_desktop_only_with_desktop_nodes_keeps_local_templates_eligible(self, desktop_pkg):
        fixture_pkgs = frozenset({
            "desktop-nodes",
            "comfyui-desktop-nodes",
            "comfy-org/desktop-nodes",
        })
        fixture_classes = frozenset({"FixtureDesktopLoadImage"})
        assert common.available_surfaces_for(
            {
                "includeOnDistributions": ["desktop"],
                "requiresCustomNodes": [desktop_pkg],
            },
            desktop_node_packages=fixture_pkgs,
            desktop_node_classes=fixture_classes,
        ) == ["hub", "local_templates"]

    @pytest.mark.parametrize(
        "entry,expected",
        [
            (
                {"requiresCustomNodes": ["desktop-nodes"]},
                ["hub", "cloud_templates"],
            ),
            (
                {
                    "includeOnDistributions": ["local", "desktop"],
                    "requiresCustomNodes": ["desktop-nodes"],
                },
                ["hub"],
            ),
            (
                {
                    "includeOnDistributions": ["desktop"],
                    "requiresCustomNodes": ["desktop-nodes", "comfyui-kjnodes"],
                },
                ["hub"],
            ),
            (
                {
                    "includeOnDistributions": ["desktop"],
                    "requiresCustomNodes": ["desktop-nodes"],
                    "customNodes": ["ComfyUI-VideoHelperSuite"],
                },
                ["hub"],
            ),
            (
                {
                    "includeOnDistributions": ["desktop"],
                    "requiresCustomNodes": True,
                },
                ["hub"],
            ),
        ],
    )
    def test_desktop_nodes_rejected_from_local_templates_when_not_exclusively_desktop(
        self, entry, expected
    ):
        fixture_pkgs = frozenset({"desktop-nodes"})
        assert common.available_surfaces_for(
            entry, desktop_node_packages=fixture_pkgs
        ) == expected


class TestReconcileAvailableSurfaces:
    def test_restores_local_and_cloud_templates_on_legacy_record(self):
        want = ["hub", "desktop_starters", "cloud_templates", "local_templates"]
        reconciled = common.reconcile_available_surfaces(
            ["hub", "desktop_starters"], want, works_on_cloud=True
        )
        assert reconciled == [
            "hub",
            "desktop_starters",
            "cloud_templates",
            "local_templates",
        ]

    def test_preserves_custom_admin_surfaces(self):
        want = ["hub", "desktop_starters", "cloud_templates", "local_templates"]
        reconciled = common.reconcile_available_surfaces(
            ["hub", "desktop_starters", "featured_banner"], want, works_on_cloud=True
        )
        assert reconciled == [
            "hub",
            "desktop_starters",
            "featured_banner",
            "cloud_templates",
            "local_templates",
        ]

    def test_strips_cloud_templates_when_works_on_cloud_is_false(self):
        want = ["hub", "desktop_starters", "cloud_templates", "local_templates"]
        reconciled = common.reconcile_available_surfaces(
            ["hub", "desktop_starters", "cloud_templates"], want, works_on_cloud=False
        )
        assert reconciled == ["hub", "desktop_starters", "local_templates"]

    def test_strips_disallowed_local_templates_on_cloud_only_or_custom_node_record(self):
        want = ["hub", "cloud_templates"]
        reconciled = common.reconcile_available_surfaces(
            ["hub", "local_templates"], want, works_on_cloud=True
        )
        assert reconciled == ["hub", "cloud_templates"]


class TestSyncerBuildFieldsSurfaces:
    def test_create_populates_local_and_cloud_templates(self):
        syncer = _make_syncer()
        fields = syncer.build_fields("image_flux2", _base_entry(), record=None)
        assert fields["available_surfaces"] == [
            "hub",
            "cloud_templates",
            "local_templates",
            "desktop_starters",
        ]

    def test_update_restores_missing_template_surfaces_on_legacy_record(self):
        syncer = _make_syncer()
        legacy_record = {"available_surfaces": ["hub", "desktop_starters"]}
        fields = syncer.build_fields("image_flux2", _base_entry(), record=legacy_record)
        assert fields["available_surfaces"] == [
            "hub",
            "desktop_starters",
            "cloud_templates",
            "local_templates",
        ]

    def test_update_skips_available_surfaces_when_already_synced(self):
        syncer = _make_syncer()
        synced_record = {
            "available_surfaces": [
                "hub",
                "desktop_starters",
                "cloud_templates",
                "local_templates",
            ]
        }
        fields = syncer.build_fields("image_flux2", _base_entry(), record=synced_record)
        assert "available_surfaces" not in fields

    def test_update_respects_ledger_works_on_cloud_false(self):
        syncer = _make_syncer(template_map={"image_flux2": {"uid": "u1", "works_on_cloud": False}})
        record = {"available_surfaces": ["hub", "desktop_starters", "cloud_templates"]}
        fields = syncer.build_fields("image_flux2", _base_entry(), record=record)
        assert fields["works_on_cloud"] is False
        assert fields["available_surfaces"] == ["hub", "desktop_starters", "local_templates"]

    def test_update_respects_record_include_on_distributions_cloud_only(self):
        syncer = _make_syncer()
        record = {
            "include_on_distributions": ["cloud"],
            "available_surfaces": ["hub", "local_templates"],
        }
        fields = syncer.build_fields("image_flux2", _base_entry(), record=record)
        assert fields["available_surfaces"] == ["hub", "cloud_templates"]

    def test_update_respects_catalog_owned_available_surfaces(self):
        syncer = _make_syncer(owned={"image_flux2": {"available_surfaces"}})
        record = {"available_surfaces": ["hub"]}
        fields = syncer.build_fields("image_flux2", _base_entry(), record=record)
        assert "available_surfaces" not in fields
        assert syncer.held["image_flux2"] == ["available_surfaces"]

    def test_update_preserves_local_templates_for_desktop_only_desktop_nodes_record(
        self, monkeypatch
    ):
        monkeypatch.setattr(
            common,
            "DESKTOP_CUSTOM_NODE_PACKAGES",
            frozenset({"comfy-org/desktop-nodes"}),
        )
        # Rebind default parameter via wrapper or patch helper for Syncer call
        orig = common.available_surfaces_for
        monkeypatch.setattr(
            common,
            "available_surfaces_for",
            lambda e: orig(e, desktop_node_packages=frozenset({"comfy-org/desktop-nodes"})),
        )
        syncer = _make_syncer()
        entry = _base_entry(
            includeOnDistributions=["desktop"],
            requiresCustomNodes=["Comfy-Org/desktop-nodes"],
        )
        legacy_record = {
            "include_on_distributions": ["desktop"],
            "requires_custom_nodes": ["Comfy-Org/desktop-nodes"],
            "available_surfaces": ["hub"],
        }
        fields = syncer.build_fields("desktop_screen_capture", entry, record=legacy_record)
        assert fields["available_surfaces"] == ["hub", "local_templates"]

        already_synced = dict(legacy_record, available_surfaces=["hub", "local_templates"])
        fields_noop = syncer.build_fields("desktop_screen_capture", entry, record=already_synced)
        assert "available_surfaces" not in fields_noop
