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
                            IO.Combo.Input(
                                "bit_depth", options=["8-bit", "16-bit"], default="8-bit"
                            ),
                        ]),
                        IO.DynamicCombo.Option("avif", [
                            IO.Combo.Input(
                                "bit_depth", options=["auto", "8-bit YUV420"], default="auto"
                            ),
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
        self._write_workflow(
            "late_option", [{"id": 1, "type": "NewNode", "widgets_values": ["768p"]}]
        )
        code, out = self._run()
        self.assertEqual(code, 0, out)
        self.assertIn("::warning file=templates/late_option.json::", out)
        self.assertIn("NewNode.resolution=768p first appears in v0.50.3", out)
        self.assertIn("0.50.3", out)

    def test_unknown_option_errors(self):
        self._write_index([{"name": "typo_option", "minComfyUIVersion": "0.50.3"}])
        self._write_workflow(
            "typo_option", [{"id": 1, "type": "NewNode", "widgets_values": ["1080p"]}]
        )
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
        self.assertIn("Checked 1 template(s): 0 error(s), 0 warning(s)", out)

    def test_missing_min_version_errors(self):
        self._write_index([{"name": "missing_ver"}])
        self._write_workflow(
            "missing_ver", [{"id": 1, "type": "OldNode", "widgets_values": ["alpha"]}]
        )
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
        self._write_workflow(
            "changed_bad", [{"id": 1, "type": "NewNode", "widgets_values": ["480p"]}]
        )
        self._write_workflow(
            "other_bad", [{"id": 1, "type": "NewNode", "widgets_values": ["480p"]}]
        )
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
        self.assertIn("Checked 1 template(s): 0 error(s), 0 warning(s)", out)

    def test_legacy_input_types_param_resolves_class_constants(self):
        self._write_index([{"name": "scale_area", "minComfyUIVersion": "0.49.0"}])
        self._write_workflow(
            "scale_area",
            [{"id": 1, "type": "ScaleLike", "widgets_values": ["area"]}],
        )
        code, out = self._run()
        self.assertEqual(code, 0, out)
        self.assertIn("Checked 1 template(s): 0 error(s), 0 warning(s)", out)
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
        self.assertIn("Checked 1 template(s): 0 error(s), 0 warning(s)", out)
        self.assertNotIn("CreateLike.bit_depth=8 first appears in v0.50.0", out)

    def test_declared_version_above_floor_passes(self):
        self._write_index([{"name": "conservative", "minComfyUIVersion": "0.50.3"}])
        self._write_workflow(
            "conservative",
            [{"id": 1, "type": "OldNode", "widgets_values": ["beta"]}],
        )
        code, out = self._run()
        self.assertEqual(code, 0, out)
        self.assertIn("Checked 1 template(s): 0 error(s), 0 warning(s)", out)

    def test_frontend_and_subgraph_nodes_are_ignored(self):
        self._write_index([{"name": "graph_skip", "minComfyUIVersion": "0.49.0"}])
        path = self.templates / "graph_skip.json"
        path.write_text(
            json.dumps(
                {
                    "nodes": [
                        {"id": 1, "type": "MarkdownNote", "widgets_values": ["hi"]},
                        {
                            "id": 2,
                            "type": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
                            "widgets_values": [],
                        },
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
        self.assertIn("Checked 1 template(s): 0 error(s), 0 warning(s)", out)

    def test_index_only_version_changes_block_without_unrelated_backlog(self):
        _git(self.templates.parent, "init", "-q")
        # Keep the synthetic ComfyUI checkout outside this index.
        _write(self.root / ".gitignore", "comfyui/\n")
        for name in ("lower", "remove", "gone", "unchanged"):
            self._write_workflow(name, [{"type": "NewNode", "widgets_values": ["768p"]}])
        self._write_index(
            [{"name": name, "minComfyUIVersion": "0.50.3"} for name in ("lower", "remove", "gone")]
            + [{"name": "unchanged", "minComfyUIVersion": "0.49.0"}]
        )
        _commit(self.root, "base")
        self._write_index(
            [
                {"name": "lower", "minComfyUIVersion": "0.50.0"},
                {"name": "remove"},
                {"name": "unchanged", "minComfyUIVersion": "0.49.0", "title": "edited"},
            ]
        )
        _commit(self.root, "only index")
        code, out = self._run("--base-ref", "HEAD^1")
        self.assertEqual(code, 1, out)
        self.assertIn("3 error(s)", out)
        for name in ("lower", "remove", "gone"):
            self.assertIn(f"templates/{name}.json", out)
        self.assertNotIn("unchanged", out)
        report = self.root / "report.json"
        code, out = self._run("--base-ref", "HEAD^1", "--full-scan", "--json", str(report))
        self.assertEqual(code, 1, out)
        payload = json.loads(report.read_text())
        self.assertEqual((payload["checked"], payload["errors"], payload["warnings"]), (4, 3, 1))
        self.assertEqual(
            {item["template"]: item["level"] for item in payload["findings"]},
            {"lower": "error", "remove": "error", "gone": "error", "unchanged": "warning"},
        )
        self._write_workflow("unchanged", [{"type": "NewNode", "widgets_values": ["480p"]}])
        _commit(self.root, "workflow only")
        code, out = self._run("--base-ref", "HEAD^1")
        self.assertEqual(code, 1, out)
        self.assertIn("Checked 1 template(s)", out)
        self.assertIn("templates/unchanged.json", out)

    def _history(self, sources, *, partner=False):
        # Replace fixture tags with the exact states under test. Last state is master.
        for tag in ("v0.49.0", "v0.50.0", "v0.50.3"):
            _git(self.comfy, "tag", "-d", tag)
        directory = "comfy_api_nodes" if partner else "comfy_extras"
        for i, source in enumerate(sources):
            _write(self.comfy / directory / "demo.py", source + f"\n# state {i}\n")
            _commit(self.comfy, f"state {i}")
            if i + 1 < len(sources):
                _git(self.comfy, "tag", f"v0.50.{i}")

    def _report(self, workflows):
        self._write_index([{"name": k, "minComfyUIVersion": "0.50.0"} for k in workflows])
        for name, nodes in workflows.items():
            self._write_workflow(name, nodes)
        report = self.root / "report.json"
        code, out = self._run("--json", str(report))
        self.assertEqual(code, 0, out)
        payload = json.loads(report.read_text())
        self.assertEqual(payload["checked"], len(workflows))
        return {item["template"]: item for item in payload["findings"]}

    def test_unknown_history_does_not_raise_the_floor(self):
        old = NEW_NODE_V1.replace("NewNode", "Demo").replace(
            "options=RESOLUTIONS", "options=files()"
        )
        new = NEW_NODE_V2.replace("NewNode", "Demo")
        self._history([old, new, new])
        nodes = {v: [{"type": "Demo", "widgets_values": [v]}] for v in ("768p", "bogus")}
        result = self._report(nodes)
        self.assertEqual(set(result), {"bogus"})
        self.assertIn("does not exist", result["bogus"]["evidence"])

    def test_dynamic_comprehension_preserves_known_keys_with_opaque_children(self):
        early = """
MODELS = ["original"]
class Demo:
    @classmethod
    def define_schema(cls):
        return IO.Schema(node_id="Demo", inputs=[
            IO.DynamicCombo.Input("model", options=[
                IO.DynamicCombo.Option(model_id, make_inputs(model_id)) for model_id in MODELS
            ])
        ])
"""
        later = early.replace('["original"]', '["original", "later"]')
        master = later.replace(
            "IO.DynamicCombo.Option(model_id, make_inputs(model_id)) for model_id in MODELS",
            'IO.DynamicCombo.Option("original", []), IO.DynamicCombo.Option("later", [])',
        )
        self._history([early, later, master])
        result = self._report(
            {
                key: [{"type": "Demo", "widgets_values_named": {"model": key}}]
                for key in ("original", "later")
            }
        )
        self.assertEqual({k: v["required"] for k, v in result.items()}, {"later": "0.50.1"})

    def test_enum_on_master_and_custom_socket_before_new_option(self):
        early = """
class Resolution(str, Enum):
    LOW = "480p"

class Demo:
    @classmethod
    def define_schema(cls):
        return IO.Schema(node_id="Demo", inputs=[
            IO.Custom("TASK_ID,STRING").Input("task"),
            IO.Combo.Input("resolution", options=[item.value for item in Resolution]),
        ])
"""
        new = early.replace('LOW = "480p"', 'LOW = "480p"\n    HIGH = "768p"').replace(
            'IO.Custom("TASK_ID,STRING").Input("task"),',
            'IO.Custom("TASK_ID,STRING").Input("task"), IO.Combo.Input("mode", options=["x"]),',
        )
        self._history([early, new, new])
        result = self._report(
            {
                "enum": [{"type": "Demo", "widgets_values_named": {"resolution": "768p"}}],
                "field": [{"type": "Demo", "widgets_values_named": {"mode": "x"}}],
                "old": [{"type": "Demo", "widgets_values_named": {"resolution": "480p"}}],
            }
        )
        self.assertEqual(
            {k: v["required"] for k, v in result.items()}, {"enum": "0.50.1", "field": "0.50.1"}
        )

    def test_both_restore_forms_raise_the_floor_independently(self):
        result = self._report(
            {
                key: [
                    {
                        "type": "NewNode",
                        "widgets_values": [positional],
                        "widgets_values_named": {"resolution": named},
                    }
                ]
                for key, positional, named in (
                    ("pos", "768p", "480p"),
                    ("named", "480p", "768p"),
                    ("same", "480p", "480p"),
                )
            }
        )
        self.assertEqual(
            {k: v["required"] for k, v in result.items()}, {"pos": "0.50.3", "named": "0.50.3"}
        )

    def test_boolean_positional_value_cannot_hide_behind_named_one(self):
        source = NEW_NODE_V1.replace('["480p"]', "[0, 1]").replace("NewNode", "Demo")
        self._history([source, source])
        node = {
            "type": "Demo",
            "widgets_values": [True],
            "widgets_values_named": {"resolution": 1},
        }
        result = self._report({"invalid": [node]})
        self.assertIn("resolution=True does not exist", result["invalid"]["evidence"])

    def test_primitive_overrides_follow_each_restore_form(self):
        self._write_index([{"name": "demo", "minComfyUIVersion": "0.50.0"}])
        data = {
            "nodes": [
                {
                    "type": "PrimitiveNode",
                    "id": 1,
                    "outputs": [{"links": [7]}],
                    "widgets_values": ["768p"],
                    "widgets_values_named": {"value": "480p"},
                },
                {
                    "type": "NewNode",
                    "id": 2,
                    "inputs": [{"name": "resolution", "link": 7}],
                    "widgets_values_named": {"resolution": "480p"},
                },
            ],
            "links": [[7, 1, 0, 2, 0, "COMBO"]],
        }
        (self.templates / "demo.json").write_text(json.dumps(data))
        code, out = self._run()
        self.assertEqual(code, 0, out)
        self.assertIn("NewNode.resolution=768p first appears in v0.50.3", out)

    def test_stored_inputs_keep_constructor_bindings(self):
        from static_registry import extract_static_combos_from_source
        from validate_min_comfyui_version import extract_widget_schemas_from_source

        source = """
class Demo:
    @classmethod
    def define_schema(cls):
        choices = ["alpha"]
        alias = choices
        widget = IO.Combo.Input("other", options=choices)
        inputs = [IO.Combo.Input("mode", options=choices), widget]
        choices = ["beta"]
        return IO.Schema(node_id="Demo", inputs=inputs)
"""
        self._history([source, source])
        result = self._report(
            {k: [{"type": "Demo", "widgets_values": [k, k]}] for k in ("alpha", "beta")}
        )
        self.assertEqual(set(result), {"beta"})
        for mutation in ("", "alias.append('beta')"):
            modified = source.replace("return IO", mutation + "\n        return IO")
            fields = extract_widget_schemas_from_source(modified)["Demo"]["input"]["required"]
            options = extract_static_combos_from_source(modified).get("Demo", {})
            for name in ("mode", "other"):
                expected = None if mutation else ["alpha"]
                self.assertEqual(fields[name][1].get("options"), expected)
                self.assertEqual(options.get(name), expected)

    def test_named_selection_does_not_invent_a_new_positional_input(self):
        early = NEW_NODE_V1.replace("NewNode", "Demo")
        late = early.replace("inputs=[", 'inputs=[IO.Combo.Input("new", options=["auto"]),')
        self._history([early, late, late])
        result = self._report(
            {
                "old": [
                    {
                        "type": "Demo",
                        "widgets_values": ["auto", "480p"],
                        "widgets_values_named": {"removed": "auto", "resolution": "480p"},
                    }
                ]
            }
        )
        self.assertEqual(result, {})

    def test_legacy_flags_survive_runtime_metadata(self):
        source = """
class Demo:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "count": ("INT", {"control_after_generate": True, "default": runtime()}),
            "socket": ("INT", {"forceInput": True}),
            "mode": (["alpha"],),
        }}
NODE_CLASS_MAPPINGS = {"Demo": Demo}
"""
        new = source.replace('["alpha"]', '["alpha", "beta"]')
        self._history([source, new, new])
        result = self._report(
            {
                key: [{"type": "Demo", "widgets_values": [1, "fixed", key]}]
                for key in ("alpha", "beta")
            }
        )
        self.assertEqual({k: v["required"] for k, v in result.items()}, {"beta": "0.50.1"})

    def test_primitive_replaces_stale_target_in_both_link_encodings(self):
        self._write_index([{"name": "demo", "minComfyUIVersion": "0.50.0"}])
        path = self.templates / "demo.json"
        for value, stale, count in [("768p", "480p", 1), ("480p", "768p", 0)]:
            for nested in (False, True):
                primitive = {"id": 1, "type": "PrimitiveNode", "outputs": [{"links": [7]}]}
                if nested:
                    primitive["widgets_values_named"] = {"value": value}
                    link = {"id": 7, "target_id": 2, "target_slot": 0}
                else:
                    primitive["widgets_values"] = [value]
                    link = [7, 1, 0, 2, 0, "COMBO"]
                target = {
                    "id": 2,
                    "type": "NewNode",
                    "inputs": [{"name": "resolution", "link": 7}],
                    "widgets_values": [stale],
                    "widgets_values_named": {"resolution": stale},
                }
                graph = {"id": "sub", "nodes": [primitive, target], "links": [link]}
                data = {"definitions": {"subgraphs": [graph]}} if nested else graph
                path.write_text(json.dumps(data))
                code, out = self._run()
                self.assertEqual(code, 0, out)
                self.assertIn(f"{count} warning(s)", out)
                if count:
                    self.assertIn("0.50.3", out)

    def test_removed_core_is_not_custom(self):
        retired = OLD_NODE.replace("OldNode", "Retired")
        self._history([retired, "", ""])
        result = self._report({"retired": [{"type": "Retired"}]})
        self.assertIn("Retired is not on master", result["retired"]["evidence"])
        self.assertEqual(result["retired"]["required"], "")

    def test_v3_positional_layout_keeps_combo_after_socket_or_upload(self):
        # Exercise separately. An extra socket slot and a missed upload slot
        # would otherwise cancel each other out.
        socket = 'IO.Int.Input("socket", force_input=True)'
        upload = 'IO.Combo.Input("file", options=files(), upload=IO.UploadType.video)'
        base = ""
        for kind, prefix in (("Socket", socket), ("Upload", upload)):
            base += NEW_NODE_V1.replace("NewNode", kind).replace(
                'IO.Combo.Input("resolution"', f'{prefix}, IO.Combo.Input("resolution"'
            )
        later = base.replace('["480p"]', '["480p", "768p"]')
        self._history([base, later, later])
        result = self._report(
            {
                "socket": [{"type": "Socket", "widgets_values": ["768p"]}],
                "upload": [{"type": "Upload", "widgets_values": ["clip.mp4", "video", "768p"]}],
            }
        )
        for key in ("socket", "upload"):
            self.assertEqual(result[key]["required"], "0.50.1")
            self.assertIn("resolution=768p", result[key]["evidence"])

    def test_primitive_transition_checks_type_and_bounds(self):
        early = CREATE_LIKE_INT.replace("CreateLike", "Depth")
        late = CREATE_LIKE_COMBO.replace("CreateLike", "Depth").replace(
            "[8, 10]", '[4, 8, 10, 12, "auto"]'
        )
        self._history([early, late, late])
        result = self._report(
            {
                str(value): [{"type": "Depth", "widgets_values": [value]}]
                for value in (4, 8, 10, 12, "auto")
            }
        )
        self.assertEqual(
            {k: v["required"] for k, v in result.items()},
            {"4": "0.50.1", "12": "0.50.1", "auto": "0.50.1"},
        )

    def test_nested_history_and_cache_are_branch_specific_in_both_orders(self):
        early = """
class Demo:
    @classmethod
    def define_schema(cls):
        return IO.Schema(node_id="Demo", inputs=[
            IO.DynamicCombo.Input("outer", options=[
                IO.DynamicCombo.Option("A", [IO.DynamicCombo.Input("inner", options=[
                    IO.DynamicCombo.Option("same", [IO.Combo.Input("leaf", options=["8"])])])]),
                IO.DynamicCombo.Option("B", [IO.DynamicCombo.Input("inner", options=[
                    IO.DynamicCombo.Option("same", [IO.Combo.Input("leaf", options=["16"])])])]),
            ])
        ])
"""
        later = early.replace('["16"]', '["8", "16"]')
        self._history([early, later, later])
        for first, second in (("A", "B"), ("B", "A")):
            result = self._report(
                {
                    "a": [{"type": "Demo", "widgets_values": [first, "same", "8"]}],
                    "b": [
                        {
                            "type": "Demo",
                            "widgets_values_named": {
                                "outer": second,
                                "outer.inner": "same",
                                "outer.inner.leaf": "8",
                            },
                        }
                    ],
                }
            )
            self.assertEqual(
                {k: v["required"] for k, v in result.items()},
                {"a" if first == "B" else "b": "0.50.1"},
            )

    def test_joint_support_after_gap(self):
        left = OLD_NODE.replace("OldNode", "Left")
        right = OLD_NODE.replace("OldNode", "Right")
        gap = left.replace("alpha", "other") + right
        self._history([left, left, gap, left + right, left + right])
        nodes = [{"type": t, "widgets_values": ["alpha"]} for t in ("Left", "Right")]
        result = self._report({"both": nodes, "left": nodes[:1]})
        self.assertEqual(set(result), {"both"})
        self.assertEqual(result["both"]["required"], "0.50.3")
        self.assertIn("joint support", result["both"]["evidence"])

    def test_disjoint_partner_options_only_meet_on_master(self):
        demo = OLD_NODE.replace("OldNode", "Partner")
        self._history(
            [demo.replace("beta", "other"), demo.replace("alpha", "other"), demo], partner=True
        )
        nodes = [{"type": "Partner", "widgets_values": [s]} for s in ("alpha", "beta")]
        result = self._report(
            {"both": nodes, "invalid": nodes + [{"type": "Partner", "widgets_values": ["bad"]}]}
        )
        self.assertEqual(result["both"]["required"], "0.50.2")
        self.assertEqual(result["invalid"]["required"], "")
        self.assertIn("does not exist", result["invalid"]["evidence"])

    def test_mixed_unreleased_requires_minor(self):
        result = self._report({"both": [{"type": "FutureCoreNode"}, {"type": "FutureApiNode"}]})
        self.assertEqual(result["both"]["required"], "0.51.0")

    def test_legacy_dynamic_combo_helper_preserves_branch_keys(self):
        early = """
def model_input(**kwargs):
    return IO.DynamicCombo.Input("model", options=[IO.DynamicCombo.Option("A", inputs(**kwargs))])
class Demo:
    @classmethod
    def define_schema(cls):
        return IO.Schema(node_id="Demo", inputs=[model_input(extra=True)])
"""
        later = early.replace(
            "model_input(extra=True)",
            (
                'IO.DynamicCombo.Input("model", options=['
                'IO.DynamicCombo.Option("A", []), IO.DynamicCombo.Option("B", [])])'
            ),
        )
        self._history([early, later, later])
        result = self._report(
            {k: [{"type": "Demo", "widgets_values_named": {"model": k}}] for k in ("A", "B")}
        )
        self.assertEqual({k: v["required"] for k, v in result.items()}, {"B": "0.50.1"})

    def test_rebinding_class_alias_preserves_option_history(self):
        old = """
class Legacy:
    MODES = ["old"]
    OTHER = MODES
    @classmethod
    def INPUT_TYPES(cls):
        cls.OTHER = runtime_modes()
        return {"required": {"mode": (cls.MODES,)}}
NODE_CLASS_MAPPINGS = {"Legacy": Legacy}

class Demo:
    MODES = ["old"]
    OTHER = MODES
    @classmethod
    def define_schema(cls):
        cls.OTHER = runtime_modes()
        return IO.Schema(node_id="Demo", inputs=[IO.Combo.Input("mode", options=cls.MODES)])
"""
        new = old.replace('["old"]', '["old", "new"]')
        self._history([old, new, new])
        result = self._report(
            {k: [{"type": k, "widgets_values": ["new"]}] for k in ("Demo", "Legacy")}
        )
        self.assertEqual(
            {k: v["required"] for k, v in result.items()}, {"Demo": "0.50.1", "Legacy": "0.50.1"}
        )

    def test_inherited_mutated_input_list_does_not_shift_combo(self):
        source = """
class Base:
    NODE_ID = "Base"
    @classmethod
    def define_schema(cls):
        inputs = [IO.Combo.Input("mode", options=["old"])]
        inputs.insert(0, IO.String.Input("prompt"))
        return IO.Schema(node_id=cls.NODE_ID, inputs=inputs)

class Child(Base):
    NODE_ID = "Child"
"""
        self._history([source, source])
        result = self._report({"valid": [{"type": "Child", "widgets_values": ["hello", "old"]}]})
        self.assertEqual(result, {})

    def test_input_list_alias_mutation_and_rebinding(self):
        from validate_min_comfyui_version import extract_widget_schemas_from_source

        for write, incomplete in (
            ("alias.append(extra())", True),
            ("removed = alias.pop()", True),
            ("if enabled: alias.insert(0, extra())", True),
            ("alias += extra()", True),
            ("alias[0] = extra()", True),
            ("if enabled: alias.extend(extra())", True),
            ("alias = extra()", False),
        ):
            with self.subTest(write=write):
                source = f"""
class Demo:
    @classmethod
    def define_schema(cls):
        inputs = [IO.Combo.Input("mode", options=["old"])]
        alias = inputs
        {write}
        return IO.Schema(node_id="Demo", inputs=inputs)
"""
                schema = extract_widget_schemas_from_source(source)["Demo"]
                self.assertEqual(schema["_incomplete"], incomplete)
                self.assertEqual(schema["input_order"]["required"], [] if incomplete else ["mode"])

    def test_comprehension_does_not_erase_outer_option_history(self):
        from static_registry import extract_static_combos_from_source

        old = """
class Demo:
    MODES = ["alpha"]
    @classmethod
    def define_schema(cls):
        modes = cls.MODES
        labels = [modes for modes in ["unused"]]
        return IO.Schema(node_id="Demo", inputs=[IO.Combo.Input("mode", options=modes)])
"""
        new = old.replace('["alpha"]', '["alpha", "beta"]')
        self._history([old, new, new])
        result = self._report({"demo": [{"type": "Demo", "widgets_values": ["beta"]}]})
        self.assertEqual({k: v["required"] for k, v in result.items()}, {"demo": "0.50.1"})
        self.assertEqual(extract_static_combos_from_source(old)["Demo"]["mode"], ["alpha"])

    def test_comprehensions_keep_outer_writes_but_isolate_loop_variables(self):
        from static_registry import extract_static_combos_from_source

        for expression, known in (
            ("{modes for modes in items}", True),
            ("{k: modes for k, modes in items}", True),
            ("tuple(modes for modes in items)", True),
            ("[modes.append(x) for modes in items for x in more]", True),
            ("[modes.append(x) for x in items]", False),
            ("[(modes := x) for x in items]", False),
            ("[modes for modes in modes.pop()]", False),
        ):
            with self.subTest(expression=expression):
                source = f"""
class Demo:
    @classmethod
    def define_schema(cls):
        modes = ["alpha"]
        labels = {expression}
        return IO.Schema(node_id="Demo", inputs=[IO.Combo.Input("mode", options=modes)])
"""
                combos = extract_static_combos_from_source(source)
                self.assertEqual(combos, {"Demo": {"mode": ["alpha"]}} if known else {})

    def test_mutation_after_schema_does_not_reject_runtime_choice(self):
        source = """
class Demo:
    @classmethod
    def define_schema(cls):
        choices = ["alpha"]
        schema = IO.Schema(node_id="Demo", inputs=[IO.Combo.Input("mode", options=choices)])
        choices.append("beta")
        return schema
"""
        self._history([source, source])
        self.assertEqual(self._report({"demo": [{"type": "Demo", "widgets_values": ["beta"]}]}), {})

    def test_schema_tracks_mutations_by_identity_until_return(self):
        from static_registry import extract_static_combos_from_source
        from validate_min_comfyui_version import extract_widget_schemas_from_source

        for write, known in (
            ("alias.append('beta')", False),
            ("alias[0] = 'beta'", False),
            ("cls.MODES += ['beta']", False),
            ("choices = []; choices.append('beta')", True),
            ("cls.MODES = []; cls.MODES.append('beta')", True),
            ("other = ['alpha']; other.append('beta')", True),
        ):
            with self.subTest(write=write):
                source = f"""
class Demo:
    MODES = ["alpha"]
    @classmethod
    def define_schema(cls):
        choices = cls.MODES
        schema = IO.Schema(node_id="Demo", inputs=[
            IO.Combo.Input("mode", options=choices),
            IO.Combo.Input("second", options=cls.MODES),
            IO.Combo.Input("control", options=["static"]),
        ])
        alias = choices
        {write}
        return schema
"""
                expected = {"control": ["static"]}
                if known:
                    expected.update(mode=["alpha"], second=["alpha"])
                self.assertEqual(extract_static_combos_from_source(source)["Demo"], expected)
                fields = extract_widget_schemas_from_source(source)["Demo"]["input"]["required"]
                for name in ("mode", "second", "control"):
                    self.assertEqual(fields[name][1].get("options"), expected.get(name))

    def test_schema_drops_input_layout_mutated_through_alias_after_construction(self):
        from validate_min_comfyui_version import extract_widget_schemas_from_source

        source = """
class Demo:
    @classmethod
    def define_schema(cls):
        inputs = [IO.Combo.Input("mode", options=["alpha"])]
        schema = IO.Schema(node_id="Demo", inputs=inputs)
        alias = inputs
        inputs = []
        alias.insert(0, IO.String.Input("prompt"))
        return schema
"""
        schema = extract_widget_schemas_from_source(source)["Demo"]
        self.assertTrue(schema["_incomplete"])
        self.assertFalse(schema["input_order"]["required"])

    def test_schema_uses_locals_at_construction(self):
        from static_registry import extract_static_combos_from_source

        source = """
class Demo:
    @classmethod
    def define_schema(cls):
        choices = ["alpha"]
        schema = IO.Schema(node_id="Demo", inputs=[IO.Combo.Input("mode", options=choices)])
        choices = ["beta"]
        return schema
"""
        self._history([source, source])
        result = self._report(
            {k: [{"type": "Demo", "widgets_values": [k]}] for k in ("alpha", "beta")}
        )
        self.assertEqual(set(result), {"beta"})
        self.assertEqual(extract_static_combos_from_source(source)["Demo"]["mode"], ["alpha"])

    def test_inherited_define_schema_uses_concrete_node_id(self):
        old = """
class Base:
    NODE_ID = "DemoBase"
    @classmethod
    def define_schema(cls):
        return IO.Schema(node_id=cls.NODE_ID, inputs=[
            IO.Combo.Input("mode", options=["old"]),
        ])
class Child(Base):
    NODE_ID = "Inherited"
"""
        new = old.replace('["old"]', '["old", "new"]')
        self._history([old, new, new])
        from static_registry import extract_static_combos_from_source

        self.assertEqual(
            extract_static_combos_from_source(old)["Inherited"]["mode"], ["old"]
        )
        result = self._report(
            {
                "oldval": [{"type": "Inherited", "widgets_values": ["old"]}],
                "newval": [{"type": "Inherited", "widgets_values": ["new"]}],
            }
        )
        self.assertEqual({k: v["required"] for k, v in result.items()}, {"newval": "0.50.1"})

    def test_inherited_node_id_and_old_enums(self):
        old = """
class Mode(str, Enum):
    A = "alpha"

class Base:
    NODE_ID = "DemoBase"
    @classmethod
    def define_schema(cls):
        return IO.Schema(node_id=cls.NODE_ID, inputs=[])
class Child(Base):
    NODE_ID = "DemoChild"
class Choice:
    @classmethod
    def define_schema(cls):
        return IO.Schema(node_id="Choice", inputs=[
            IO.Combo.Input("mode", options=[x.value for x in Mode]),
            IO.Combo.Input("format", options=Types.VideoContainer.as_input()),
        ])
"""
        _write(
            self.comfy / "comfy_api/latest/_util/video_types.py",
            'class VideoContainer(str, Enum):\n    AUTO = "auto"\n',
        )
        new = old.replace("[x.value for x in Mode]", '["alpha"]').replace(
            'Types.VideoContainer.as_input()', '["auto", "mkv"]'
        )
        self._history([old, new, new])
        result = self._report(
            {
                "early": [{"type": "Choice", "widgets_values": ["alpha", "auto"]}],
                "late": [{"type": "Choice", "widgets_values": ["alpha", "mkv"]}],
            }
        )
        self.assertEqual({k: v["required"] for k, v in result.items()}, {"late": "0.50.1"})
        from static_registry import registered_node_ids_from_source

        self.assertEqual(registered_node_ids_from_source(old), {"DemoChild", "DemoBase", "Choice"})


class CommentWorkflowTests(unittest.TestCase):
    """Run the actual github-script body offline with a mock issue client."""

    def test_label_events_cannot_skip_the_relevance_check(self):
        from paths import REPO_ROOT

        workflow = REPO_ROOT / ".github/workflows/validate-min-comfyui-version.yml"
        source = workflow.read_text(encoding="utf-8")
        changes = source.split("\n  changes:\n", 1)[1].split("\n    steps:", 1)[0]
        self.assertNotRegex(changes, r"(?m)^    if:")
        self.assertIn("contains(github.event.pull_request.labels.*.name, 'full-scan')", source)
        self.assertIn("if: needs.changes.outputs.relevant == 'true'", source)

    def test_only_same_repository_comment_job_has_write_permission(self):
        from paths import REPO_ROOT

        workflow = REPO_ROOT / ".github/workflows/validate-min-comfyui-version.yml"
        validation, _, comment = workflow.read_text().partition("\n  comment:\n")
        self.assertIn("github.event.pull_request.head.repo.full_name == github.repository", comment)
        self.assertNotIn("pull-requests: write", validation)
        self.assertNotIn("actions/checkout", comment)
        self.assertIn("pull-requests: write", comment)

    def test_report_failure_never_clears_a_previous_comment(self):
        import shutil

        from paths import REPO_ROOT

        workflow = REPO_ROOT / ".github/workflows/validate-min-comfyui-version.yml"
        if not shutil.which("node"):
            self.skipTest("Node.js is needed for the github-script smoke test")
        source = workflow.read_text(encoding="utf-8")
        script = textwrap.dedent(source.split("script: |\n", 1)[1])
        harness = (
            """
const assert = require('node:assert/strict')
const fs = require('node:fs')
const context = {repo: {}, issue: {number: 1}}
const updates = []
const github = {
  paginate: async () => [{user: {login: 'github-actions[bot]'},
                          body: '<!-- validate-min-comfyui-version -->'}],
  rest: {issues: {updateComment: async ({body}) => updates.push(body)}}
}
async function run() {
"""
            + script
            + """
}
async function test() {
  const path = 'min-comfy-findings.json'
  const clean = {blocking: true, checked: 1, errors: 0, warnings: 0, findings: []}
  process.env.VALIDATION_RESULT = 'success'
  await assert.rejects(run)
  for (const raw of ['{', '{}', JSON.stringify({...clean, errors: 1})]) {
    fs.writeFileSync(path, raw)
    await assert.rejects(run)
  }
  process.env.VALIDATION_RESULT = 'failure'
  fs.writeFileSync(path, JSON.stringify(clean))
  await assert.rejects(run)
  assert.equal(updates.length, 0)
  fs.writeFileSync(path, JSON.stringify({...clean, errors: 1,
    findings: [{level: 'error', template: 'broken'}]}))
  await run()
  assert.match(updates.pop(), /broken/)
  process.env.FULL_SCAN = 'false'
  fs.writeFileSync(path, JSON.stringify({...clean, checked: 2, errors: 1, warnings: 1,
    findings: [{level: 'error', template: 'changed', required: '0.50.1'},
               {level: 'warning', template: 'unrelated'}]}))
  await assert.rejects(run)
  process.env.FULL_SCAN = 'true'
  await run()
  const mixed = updates.pop()
  assert.match(mixed, /changed.*\\n\\nSuggested fix:\\n/)
  assert.match(mixed, /0\\.50\\.1.\\n\\n1 library warning/)
  assert.match(mixed, /1 library warning/)
  assert.doesNotMatch(mixed, /unrelated/)
  process.env.VALIDATION_RESULT = 'success'
  fs.writeFileSync(path, JSON.stringify({...clean, blocking: false}))
  await assert.rejects(run)
  fs.writeFileSync(path, JSON.stringify(clean))
  await run()
  assert.match(updates.pop(), /No minComfyUIVersion findings/)
}
test().catch(error => { console.error(error); process.exitCode = 1 })
"""
        )
        with tempfile.TemporaryDirectory() as root:
            subprocess.run(["node", "-e", harness], check=True, cwd=root)


if __name__ == "__main__":
    unittest.main()
