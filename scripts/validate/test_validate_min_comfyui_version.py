#!/usr/bin/env python3
"""Unit tests for validate_min_comfyui_version.py (offline, synthetic git history)."""

from __future__ import annotations

import json
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

from validate_min_comfyui_version import main


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )


def _commit(repo: Path, message: str) -> None:
    _git(repo, "add", "-A")
    subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=test",
            "-c",
            "user.email=test@example.com",
            "commit",
            "-q",
            "-m",
            message,
        ],
        check=True,
        capture_output=True,
        text=True,
    )


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(content).lstrip(), encoding="utf-8")


OLD_NODE = '''
class OldNode:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"mode": (["alpha", "beta"],)}}

NODE_CLASS_MAPPINGS = {"OldNode": OldNode}
'''

NEW_NODE_V1 = '''
RESOLUTIONS = ["480p"]

class NewNode:
    @classmethod
    def define_schema(cls):
        return IO.Schema(
            node_id="NewNode",
            inputs=[
                IO.Combo.Input("resolution", options=RESOLUTIONS, default="480p"),
            ],
        )
'''

NEW_NODE_V2 = '''
RESOLUTIONS = ["480p", "768p"]

class NewNode:
    @classmethod
    def define_schema(cls):
        return IO.Schema(
            node_id="NewNode",
            inputs=[
                IO.Combo.Input("resolution", options=RESOLUTIONS, default="480p"),
            ],
        )
'''

SAVE_NODE = '''
class SaveLike:
    @classmethod
    def define_schema(cls):
        return IO.Schema(
            node_id="SaveLike",
            inputs=[
                IO.DynamicCombo.Input(
                    "format",
                    options=[
                        IO.DynamicCombo.Option("png", [
                            IO.Combo.Input("bit_depth", options=["8-bit", "16-bit"], default="8-bit"),
                        ]),
                        IO.DynamicCombo.Option("avif", [
                            IO.Combo.Input("bit_depth", options=["auto", "8-bit YUV420"], default="auto"),
                        ]),
                    ],
                ),
            ],
        )
'''

UNRELEASED_CORE = '''
class FutureCoreNode:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"steps": ("INT", {"default": 1})}}

NODE_CLASS_MAPPINGS = {"FutureCoreNode": FutureCoreNode}
'''

UNRELEASED_API = '''
class FutureApiNode:
    @classmethod
    def define_schema(cls):
        return IO.Schema(
            node_id="FutureApiNode",
            inputs=[IO.Combo.Input("tier", options=["fast"], default="fast")],
            is_api_node=True,
        )
'''

SCALE_LIKE_S = '''
class ScaleLike:
    upscale_methods = ["area", "lanczos"]

    @classmethod
    def INPUT_TYPES(s):
        return {"required": {"upscale_method": (s.upscale_methods,)}}

NODE_CLASS_MAPPINGS = {"ScaleLike": ScaleLike}
'''

SCALE_LIKE_CLS = '''
class ScaleLike:
    upscale_methods = ["area", "lanczos"]

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"upscale_method": (cls.upscale_methods,)}}

NODE_CLASS_MAPPINGS = {"ScaleLike": ScaleLike}
'''

CREATE_LIKE_INT = '''
class CreateLike:
    @classmethod
    def define_schema(cls):
        return IO.Schema(
            node_id="CreateLike",
            inputs=[
                IO.Int.Input("bit_depth", default=8, min=8, max=10, optional=True),
            ],
        )
'''

CREATE_LIKE_COMBO = '''
class CreateLike:
    @classmethod
    def define_schema(cls):
        return IO.Schema(
            node_id="CreateLike",
            inputs=[
                IO.Combo.Input("bit_depth", options=[8, 10], default=8, optional=True),
            ],
        )
'''


class MinComfyVersionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.comfy = self.root / "comfyui"
        self.templates = self.root / "templates"
        self.templates.mkdir()
        self._build_comfy_history()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _build_comfy_history(self) -> None:
        self.comfy.mkdir()
        _git(self.comfy, "init", "-q")
        _write(self.comfy / "nodes.py", "NODE_CLASS_MAPPINGS = {}\n")
        _write(self.comfy / "comfy_extras" / "nodes_old.py", OLD_NODE)
        _write(self.comfy / "comfy_extras" / "nodes_save.py", SAVE_NODE)
        _write(self.comfy / "comfy_extras" / "nodes_scale.py", SCALE_LIKE_S)
        _write(self.comfy / "comfy_extras" / "nodes_create.py", CREATE_LIKE_INT)
        _commit(self.comfy, "v0.49.0")
        _git(self.comfy, "tag", "v0.49.0")

        _write(self.comfy / "comfy_extras" / "nodes_new.py", NEW_NODE_V1)
        _write(self.comfy / "comfy_extras" / "nodes_scale.py", SCALE_LIKE_CLS)
        _write(self.comfy / "comfy_extras" / "nodes_create.py", CREATE_LIKE_COMBO)
        _commit(self.comfy, "v0.50.0")
        _git(self.comfy, "tag", "v0.50.0")

        _write(self.comfy / "comfy_extras" / "nodes_new.py", NEW_NODE_V2)
        _commit(self.comfy, "v0.50.3")
        _git(self.comfy, "tag", "v0.50.3")
        _git(self.comfy, "branch", "-M", "master")

        _write(self.comfy / "comfy_extras" / "nodes_future.py", UNRELEASED_CORE)
        _write(self.comfy / "comfy_api_nodes" / "nodes_future.py", UNRELEASED_API)
        _commit(self.comfy, "master unreleased")

    def _write_index(self, entries: list[dict]) -> None:
        payload = [{"category": "test", "templates": entries}]
        (self.templates / "index.json").write_text(json.dumps(payload), encoding="utf-8")

    def _write_workflow(self, name: str, nodes: list[dict]) -> Path:
        path = self.templates / f"{name}.json"
        path.write_text(json.dumps({"nodes": nodes}), encoding="utf-8")
        return path

    def _run(self, *extra: str) -> tuple[int, str]:
        from io import StringIO
        from unittest.mock import patch

        argv = [
            str(self.templates),
            "--comfyui-dir",
            str(self.comfy),
            "--ref",
            "master",
            *extra,
        ]
        buf = StringIO()
        with patch("sys.stdout", buf):
            code = main(argv)
        return code, buf.getvalue()

    def test_node_added_in_later_tag_errors_with_suggestion(self):
        self._write_index([{"name": "uses_new", "minComfyUIVersion": "0.49.0"}])
        self._write_workflow("uses_new", [{"id": 1, "type": "NewNode", "widgets_values": ["480p"]}])
        report = self.root / "library.json"
        code, out = self._run("--json", str(report))
        self.assertEqual(code, 0, out)
        self.assertIn("::warning file=templates/uses_new.json::", out)
        self.assertNotIn("::error", out)
        self.assertIn("templates/uses_new.json", out)
        self.assertIn("0.50.0", out)
        self.assertIn("NewNode first appears in v0.50.0", out)
        self.assertIn("Checked 1 template(s): 0 error(s), 1 warning(s)", out)
        payload = json.loads(report.read_text(encoding="utf-8"))
        self.assertFalse(payload["blocking"])
        self.assertEqual(payload["errors"], 0)
        self.assertEqual(payload["warnings"], 1)
        self.assertEqual(payload["findings"][0]["level"], "warning")

        blocking = self.root / "changed.txt"
        blocking.write_text("uses_new.json\n", encoding="utf-8")
        code, out = self._run("--blocking-files", str(blocking))
        self.assertEqual(code, 1)
        self.assertIn("::error file=templates/uses_new.json::", out)

    def test_future_unreleased_declared_version_allowed(self):
        self._write_index([{"name": "future_ok", "minComfyUIVersion": "0.51.0"}])
        self._write_workflow(
            "future_ok",
            [{"id": 1, "type": "FutureCoreNode", "widgets_values": [1]}],
        )
        code, out = self._run()
        self.assertEqual(code, 0, out)
        self.assertIn("Checked 1 template(s): 0 error(s), 0 warning(s)", out)

    def test_unreleased_core_node_requires_next_minor(self):
        self._write_index([{"name": "core_unreleased", "minComfyUIVersion": "0.50.3"}])
        self._write_workflow(
            "core_unreleased",
            [{"id": 1, "type": "FutureCoreNode", "widgets_values": [1]}],
        )
        code, out = self._run()
        self.assertEqual(code, 0, out)
        self.assertIn("::warning file=templates/core_unreleased.json::", out)
        self.assertIn("0.51.0", out)
        self.assertIn("unreleased", out)

    def test_unreleased_api_node_requires_next_patch(self):
        self._write_index([{"name": "api_unreleased", "minComfyUIVersion": "0.50.3"}])
        self._write_workflow(
            "api_unreleased",
            [{"id": 1, "type": "FutureApiNode", "widgets_values": ["fast"]}],
        )
        code, out = self._run()
        self.assertEqual(code, 0, out)
        self.assertIn("::warning file=templates/api_unreleased.json::", out)
        self.assertIn("0.50.4", out)
        self.assertNotIn("0.51.0", out)

    def test_option_added_in_later_tag_errors(self):
        self._write_index([{"name": "late_option", "minComfyUIVersion": "0.50.0"}])
        self._write_workflow("late_option", [{"id": 1, "type": "NewNode", "widgets_values": ["768p"]}])
        code, out = self._run()
        self.assertEqual(code, 0, out)
        self.assertIn("::warning file=templates/late_option.json::", out)
        self.assertIn("NewNode.resolution=768p first appears in v0.50.3", out)
        self.assertIn("0.50.3", out)

    def test_unknown_option_errors(self):
        self._write_index([{"name": "typo_option", "minComfyUIVersion": "0.50.3"}])
        self._write_workflow("typo_option", [{"id": 1, "type": "NewNode", "widgets_values": ["1080p"]}])
        code, out = self._run()
        self.assertEqual(code, 0, out)
        self.assertIn("::warning file=templates/typo_option.json::", out)
        self.assertIn("does not exist in ComfyUI core", out)

    def test_custom_node_skipped(self):
        self._write_index([{"name": "custom_ok", "minComfyUIVersion": "0.49.0"}])
        self._write_workflow(
            "custom_ok",
            [
                {"id": 1, "type": "OldNode", "widgets_values": ["alpha"]},
                {"id": 2, "type": "TotallyCustomNode", "widgets_values": ["nope"]},
            ],
        )
        code, out = self._run()
        self.assertEqual(code, 0, out)

    def test_missing_min_version_errors(self):
        self._write_index([{"name": "missing_ver"}])
        self._write_workflow("missing_ver", [{"id": 1, "type": "OldNode", "widgets_values": ["alpha"]}])
        code, out = self._run()
        self.assertEqual(code, 0, out)
        self.assertIn("::warning file=templates/missing_ver.json::", out)
        self.assertIn("missing minComfyUIVersion", out)

    def test_blocking_files_scopes_exit_code(self):
        self._write_index(
            [
                {"name": "changed_bad", "minComfyUIVersion": "0.49.0"},
                {"name": "other_bad", "minComfyUIVersion": "0.49.0"},
            ]
        )
        self._write_workflow("changed_bad", [{"id": 1, "type": "NewNode", "widgets_values": ["480p"]}])
        self._write_workflow("other_bad", [{"id": 1, "type": "NewNode", "widgets_values": ["480p"]}])
        blocking = self.root / "changed.txt"
        blocking.write_text("changed_bad.json\n", encoding="utf-8")
        report = self.root / "findings.json"
        code, out = self._run("--blocking-files", str(blocking), "--json", str(report))
        self.assertEqual(code, 1)
        self.assertIn("::error file=templates/changed_bad.json::", out)
        self.assertNotIn("other_bad", out)
        self.assertIn("Checked 1 template(s)", out)
        payload = json.loads(report.read_text(encoding="utf-8"))
        self.assertTrue(payload["blocking"])
        self.assertEqual([item["template"] for item in payload["findings"]], ["changed_bad"])
        self.assertEqual(payload["warnings"], 0)
        self.assertEqual(payload["findings"][0]["level"], "error")

        blocking.write_text("unrelated.json\n", encoding="utf-8")
        code, out = self._run("--blocking-files", str(blocking))
        self.assertEqual(code, 0, out)
        self.assertIn("Checked 0 template(s)", out)
        self.assertNotIn("other_bad", out)
        self.assertNotIn("changed_bad", out)

    def test_dynamic_combo_branch_option_is_not_treated_as_missing(self):
        self._write_index([{"name": "save_png", "minComfyUIVersion": "0.49.0"}])
        self._write_workflow(
            "save_png",
            [
                {
                    "id": 1,
                    "type": "SaveLike",
                    "widgets_values": ["png", "8-bit"],
                    "widgets_values_named": {"format": "png", "format.bit_depth": "8-bit"},
                }
            ],
        )
        code, out = self._run()
        self.assertEqual(code, 0, out)

    def test_legacy_input_types_param_resolves_class_constants(self):
        self._write_index([{"name": "scale_area", "minComfyUIVersion": "0.49.0"}])
        self._write_workflow(
            "scale_area",
            [{"id": 1, "type": "ScaleLike", "widgets_values": ["area"]}],
        )
        code, out = self._run()
        self.assertEqual(code, 0, out)
        self.assertNotIn("first appears in v0.50.0", out)

    def test_int_input_accepted_before_combo_conversion(self):
        self._write_index([{"name": "create_int", "minComfyUIVersion": "0.49.0"}])
        self._write_workflow(
            "create_int",
            [
                {
                    "id": 1,
                    "type": "CreateLike",
                    "widgets_values": [8],
                    "widgets_values_named": {"bit_depth": 8},
                }
            ],
        )
        code, out = self._run()
        self.assertEqual(code, 0, out)
        self.assertNotIn("CreateLike.bit_depth=8 first appears in v0.50.0", out)

    def test_declared_version_above_floor_passes(self):
        self._write_index([{"name": "conservative", "minComfyUIVersion": "0.50.3"}])
        self._write_workflow(
            "conservative",
            [{"id": 1, "type": "OldNode", "widgets_values": ["beta"]}],
        )
        code, out = self._run()
        self.assertEqual(code, 0, out)

    def test_frontend_and_subgraph_nodes_are_ignored(self):
        self._write_index([{"name": "graph_skip", "minComfyUIVersion": "0.49.0"}])
        path = self.templates / "graph_skip.json"
        path.write_text(
            json.dumps(
                {
                    "nodes": [
                        {"id": 1, "type": "MarkdownNote", "widgets_values": ["hi"]},
                        {"id": 2, "type": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa", "widgets_values": []},
                        {"id": 3, "type": "OldNode", "widgets_values": ["alpha"]},
                    ],
                    "definitions": {
                        "subgraphs": [
                            {
                                "id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
                                "nodes": [{"id": 9, "type": "OldNode", "widgets_values": ["beta"]}],
                            }
                        ]
                    },
                }
            ),
            encoding="utf-8",
        )
        code, out = self._run()
        self.assertEqual(code, 0, out)


if __name__ == "__main__":
    unittest.main()
