#!/usr/bin/env python3
"""Unit tests for validate_template_notes.py."""

import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import validate_template_notes as validator

from validate_template_notes import analyze_template


def _note(text):
    return {
        "id": 99,
        "type": "MarkdownNote",
        "widgets_values": [text],
        "widgets_values_named": {"text": text},
    }


def _loader(
    node_id=1,
    node_type="LoadCheckpoint",
    widgets_values=None,
    widgets_values_named=None,
):
    node = {"id": node_id, "type": node_type}
    if widgets_values is not None:
        node["widgets_values"] = widgets_values
    if widgets_values_named is not None:
        node["widgets_values_named"] = widgets_values_named
    return node


def _workflow(nodes, subgraphs=None):
    data: dict = {"nodes": list(nodes)}
    if subgraphs is not None:
        data["definitions"] = {"subgraphs": list(subgraphs)}
    return data


def _errors(issues):
    return [issue for issue in issues if not issue.hint]


class TemplateNoteValidationTests(unittest.TestCase):
    def test_missing_loaded_model_in_model_note_is_error(self):
        wf = _workflow(
            [
                _note("## Model Links\n\n- [a.safetensors](https://example.com/a.safetensors)"),
                _loader(
                    1,
                    widgets_values=["a.safetensors"],
                    widgets_values_named={"ckpt_name": "a.safetensors"},
                ),
                _loader(
                    2,
                    "UNETLoader",
                    widgets_values=["b.safetensors", "default"],
                    widgets_values_named={"unet_name": "b.safetensors", "weight_dtype": "default"},
                ),
            ]
        )

        issues = analyze_template(wf)
        errors = _errors(issues)
        self.assertEqual(len(errors), 1, issues)
        self.assertEqual(errors[0].kind, "note_missing_model")
        self.assertIn("b.safetensors", errors[0].message)

    def test_no_notes_with_models_is_hint_only(self):
        wf = _workflow(
            [
                _loader(
                    1,
                    widgets_values=["a.safetensors"],
                    widgets_values_named={"ckpt_name": "a.safetensors"},
                )
            ]
        )

        issues = analyze_template(wf)
        self.assertEqual(_errors(issues), [])
        self.assertEqual(len(issues), 1, issues)
        self.assertTrue(issues[0].hint)
        self.assertEqual(issues[0].kind, "note_not_written")
        self.assertIn("a.safetensors", issues[0].message)

    def test_notes_without_model_info_is_hint_only(self):
        wf = _workflow(
            [
                _note("## Quick Start\n\n1. Load an image\n2. Queue the workflow"),
                _loader(
                    1,
                    widgets_values=["a.safetensors"],
                    widgets_values_named={"ckpt_name": "a.safetensors"},
                ),
            ]
        )

        issues = analyze_template(wf)
        self.assertEqual(_errors(issues), [])
        self.assertEqual(len(issues), 1, issues)
        self.assertTrue(issues[0].hint)
        self.assertEqual(issues[0].kind, "note_not_written")

    def test_extra_variant_model_in_note_is_ok(self):
        wf = _workflow(
            [
                _note(
                    "## Model Links\n\n"
                    "- [a.safetensors](https://example.com/a.safetensors)\n"
                    "- [a-variant.safetensors](https://example.com/a-variant.safetensors)"
                ),
                _loader(
                    1,
                    widgets_values=["a.safetensors"],
                    widgets_values_named={"ckpt_name": "a.safetensors"},
                ),
            ]
        )

        self.assertEqual(analyze_template(wf), [])

    def test_widget_values_named_mismatch_is_error(self):
        wf = _workflow(
            [
                _note("## Model Links\n\n- a.safetensors\n- b.safetensors"),
                _loader(
                    1,
                    widgets_values=["a.safetensors"],
                    widgets_values_named={"ckpt_name": "b.safetensors"},
                ),
            ]
        )

        issues = analyze_template(wf)
        errors = _errors(issues)
        self.assertEqual(len(errors), 1, issues)
        self.assertEqual(errors[0].kind, "widget_named_mismatch")
        self.assertIn("a.safetensors", errors[0].message)
        self.assertIn("b.safetensors", errors[0].message)

    def test_dual_clip_slots_are_checked_by_name(self):
        node = _loader(
            1, "DualCLIPLoader", ["a.pt", "b.pt", "ace", "default"],
            {"clip_name2": "a.pt", "clip_name1": "b.pt", "type": "ace", "device": "default"},
        )
        wf = _workflow([node, _note("a.pt and b.pt")])
        self.assertEqual([i.kind for i in analyze_template(wf)], ["widget_named_mismatch"])
        node["widgets_values_named"].update(clip_name1="a.pt", clip_name2="b.pt")
        self.assertEqual(analyze_template(wf), [])

    def test_mirror_paths_preserve_directories_and_normalize_separators(self):
        node = _loader(1, "VAELoader", ["models/x.pt"], {"vae_name": "other/x.pt"})
        wf = _workflow([node, _note("x.pt")])
        self.assertEqual([i.kind for i in analyze_template(wf)], ["widget_named_mismatch"])
        node["widgets_values_named"]["vae_name"] = r"models\x.pt"
        self.assertEqual(analyze_template(wf), [])

    def test_note_requires_complete_basename(self):
        node = _loader(widgets_values=["vae.safetensors"])
        for name in ("custom_vae.safetensors", "vae.safetensors.bak"):
            with self.subTest(name=name):
                wf = _workflow([node, _note("## Model Links\n" + name)])
                self.assertEqual([i.kind for i in analyze_template(wf)], ["note_missing_model"])

    def test_note_accepts_exact_filename_in_link_target(self):
        node = _loader(widgets_values=["vae.safetensors"])
        note = _note("[download](https://example.com/models/VAE.safetensors?download=true)")
        self.assertEqual(analyze_template(_workflow([node, note])), [])

    def test_matching_widget_values_named_is_ok(self):
        wf = _workflow(
            [
                _note("## Model Links\n\n- a.safetensors"),
                _loader(
                    1,
                    widgets_values=["a.safetensors"],
                    widgets_values_named={"ckpt_name": "a.safetensors"},
                ),
            ]
        )

        self.assertEqual(analyze_template(wf), [])

    def test_ignored_auto_download_node_does_not_require_note_mention(self):
        wf = _workflow(
            [
                _note("## Model Links\n\n- [a.safetensors](https://example.com/a.safetensors)"),
                _loader(
                    1,
                    widgets_values=["a.safetensors"],
                    widgets_values_named={"ckpt_name": "a.safetensors"},
                ),
                _loader(
                    2,
                    "DWPreprocessor",
                    widgets_values=["yolox_l.onnx", "detect_hand", "enable", "enable"],
                ),
            ]
        )

        self.assertEqual(analyze_template(wf), [])

    def test_note_inside_subgraph_definition_is_collected(self):
        subgraph = {
            "id": "11111111-1111-1111-1111-111111111111",
            "inputs": [],
            "links": [],
            "nodes": [
                _note("## Model Links\n\n- a.safetensors"),
            ],
        }
        wf = _workflow(
            [
                _loader(
                    1,
                    widgets_values=["a.safetensors"],
                    widgets_values_named={"ckpt_name": "a.safetensors"},
                )
            ],
            subgraphs=[subgraph],
        )

        self.assertEqual(analyze_template(wf), [])

    def test_proxy_widgets_override_inferred_input_order(self):
        sg = {"id": "sg", "inputs": [{"name": "a"}, {"name": "b"}]}
        node = _loader(1, "sg", ["b.pt", "a.pt"], {"a": "a.pt", "b": "b.pt"})
        node["inputs"] = [{"widget": {"name": key}} for key in ("a", "b")]
        node["properties"] = {"proxyWidgets": [["-1", "b", "7"], [-1, "a"]]}
        workflow = _workflow([node, _note("a.pt and b.pt")], [sg])
        self.assertEqual(analyze_template(workflow), [])
        node["widgets_values"].reverse()
        self.assertEqual([i.kind for i in analyze_template(workflow)], ["widget_named_mismatch"])

    def test_interior_ignored_loader_keeps_neighboring_slots(self):
        sg = {"id": "sg", "nodes": [
            {"id": 10, "type": "SeedVR2LoadDiTModel"},
            {"id": 11, "type": "DualCLIPLoader"},
        ]}
        named = {"10/model": "auto.pt", "11/a": "a.pt", "11/b": "b.pt"}
        node = _loader(1, "sg", ["auto.pt", "a.pt", "b.pt"], named)
        node["properties"] = {"proxyWidgets": [[10, "model"], [11, "a"], [11, "b"]]}
        workflow = _workflow([node, _note("a.pt and b.pt")], [sg])
        self.assertEqual(analyze_template(workflow), [])
        named["11/a"], named["11/b"] = "b.pt", "a.pt"
        issues = analyze_template(workflow)
        self.assertEqual([i.kind for i in issues], ["widget_named_mismatch"])
        self.assertIn("widgets_values[1]", issues[0].message)

    def test_unknown_proxy_keeps_later_interior_widget_positions(self):
        node = _loader(1, "sg", [0, "a.pt", "b.pt"], {"7/a": "b.pt", "8/b": "a.pt"})
        node["properties"] = {"proxyWidgets": [None, [7, "a"], ["8", "b"]]}
        issues = analyze_template(_workflow([node, _note("a.pt and b.pt")], [{"id": "sg"}]))
        self.assertEqual([i.kind for i in issues], ["widget_named_mismatch"])
        self.assertIn("widgets_values[1]", issues[0].message)

    def test_ignored_promoted_slot_preserves_indices_and_ignores_named_key_order(self):
        subgraph = {
            "id": "sg",
            "inputs": [
                {"name": "model", "type": "COMBO", "linkIds": [1]},
                {"name": "a", "type": "COMBO"},
                {"name": "b", "type": "COMBO"},
            ],
            "links": [{"id": 1, "origin_id": -10, "target_id": 10}],
            "nodes": [{"id": 10, "type": "SeedVR2LoadDiTModel"}],
        }
        named = {"b": "b.pt", "model": "auto.pt", "a": "a.pt"}
        node = _loader(1, "sg", ["auto.pt", "a.pt", "b.pt"], named)
        workflow = _workflow([node, _note("a.pt and b.pt")], [subgraph])
        self.assertEqual(analyze_template(workflow), [])
        node["inputs"] = [{"widget": {"name": key}} for key in ("model", "a", "b")]
        named.update(a="b.pt", b="a.pt")
        issues = analyze_template(workflow)
        self.assertEqual([issue.kind for issue in issues], ["widget_named_mismatch"])
        self.assertIn("widgets_values[1]", issues[0].message)

    def test_promoted_value_from_ignored_inner_loader_is_excluded(self):
        subgraph_id = "22222222-2222-2222-2222-222222222222"
        subgraph = {
            "id": subgraph_id,
            "inputs": [
                {"id": "in-1", "name": "model", "type": "COMBO", "linkIds": [1]}
            ],
            "links": [
                {
                    "id": 1,
                    "origin_id": -10,
                    "origin_slot": 0,
                    "target_id": 10,
                    "target_slot": 0,
                    "type": "COMBO",
                }
            ],
            "nodes": [
                {
                    "id": 10,
                    "type": "SeedVR2LoadDiTModel",
                    "widgets_values": ["seedvr2.safetensors"],
                    "widgets_values_named": {"model": "seedvr2.safetensors"},
                }
            ],
        }
        wf = _workflow(
            [
                _note("## Model Links\n\n- a.safetensors"),
                _loader(
                    1,
                    widgets_values=["a.safetensors"],
                    widgets_values_named={"ckpt_name": "a.safetensors"},
                ),
                _loader(
                    2,
                    subgraph_id,
                    widgets_values=["seedvr2.safetensors"],
                    widgets_values_named={"model": "seedvr2.safetensors"},
                ),
            ],
            subgraphs=[subgraph],
        )

        self.assertEqual(analyze_template(wf), [])

    def test_model_from_named_fallback_and_nested_widgets(self):
        wf = _workflow(
            [
                _note("## Model Links\n\n- a.safetensors"),
                _loader(1, widgets_values_named={"ckpt_name": "a.safetensors"}),
                _loader(2, "NestedLoader", widgets_values=[{"file": "b.safetensors"}]),
            ]
        )

        errors = _errors(analyze_template(wf))
        self.assertEqual(len(errors), 1, errors)
        self.assertEqual(errors[0].kind, "note_missing_model")
        self.assertIn("b.safetensors", errors[0].message)


class TemplateScopeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.templates = self.root / "templates"
        self.templates.mkdir()
        self.git("init", "-q")
        for filename in ("untouched.json", "edited.json", "deleted.json"):
            self.write(filename, "a.pt")
        self.commit()
        self.write("edited.json", "b.pt")
        (self.templates / "deleted.json").unlink()
        (self.templates / "index.json").write_text("[]")
        self.commit()

    def git(self, *args):
        subprocess.run(
            ["git", "-c", "user.name=Test", "-c", "user.email=test@example.org",
             "-c", "commit.gpgSign=false", *args],
            cwd=self.root, check=True, capture_output=True,
        )

    def commit(self):
        self.git("add", ".")
        self.git("commit", "-qm", "fixture")

    def write(self, name, model):
        data = _workflow([_loader(widgets_values=[model])])
        (self.templates / name).write_text(json.dumps(data))

    def validate(self, *args):
        log = io.StringIO()
        with (
            patch.object(validator, "REPO_ROOT", self.root),
            patch.dict(os.environ, GITHUB_ACTIONS="true"),
            redirect_stdout(log),
            redirect_stderr(log),
        ):
            code = validator.main(list(args))
        return code, log.getvalue()

    def test_pr_only_scans_edited_workflows(self):
        code, log = self.validate("--compare-base", "HEAD^", "--changed-only")
        self.assertEqual(code, 0, log)
        self.assertIn("Templates scanned: 1", log)
        self.assertIn("::warning file=templates/edited.json", log)
        self.assertNotIn("untouched.json", log)

    def test_release_logs_all_but_only_annotates_changes(self):
        code, log = self.validate("--compare-base", "HEAD^")
        self.assertEqual(code, 0, log)
        self.assertIn("Templates scanned: 2", log)
        self.assertIn("templates/untouched.json", log)
        self.assertEqual(log.count("::warning"), 1)
        self.assertIn("::warning file=templates/edited.json", log)

    def test_new_loader_without_note_fails(self):
        self.write("new.json", "x.pt")
        self.commit()
        code, log = self.validate("--compare-base", "HEAD^", "--changed-only")
        self.assertEqual(code, 1, log)
        self.assertIn("::error file=templates/new.json,title=note_not_written", log)
        self.assertIn("New errors: 1", log)

    def test_report_prioritizes_new_errors_and_includes_fixes(self):
        self.write("new.json", "x.pt")
        self.commit()
        report = self.root / "notes.md"
        code, log = self.validate("--compare-base", "HEAD^", "--markdown-output", str(report))
        self.assertEqual(code, 1, log)
        body = report.read_text()
        self.assertLess(body.index("New error (1)"), body.index("Hint (2)"))
        self.assertIn("templates/new.json", body)
        self.assertIn("x.pt", body)
        self.assertIn("Add a MarkdownNote", body)
        self.assertIn("templates/untouched.json", body)
        self.assertNotIn("::warning", log)

    def test_invalid_base_is_an_infrastructure_error(self):
        code, log = self.validate("--compare-base", "origin/no-such-ref")
        self.assertEqual(code, 2, log)
        self.assertIn("Git infrastructure error", log)
        self.assertNotIn("New errors:", log)

    def test_no_changes_does_not_fall_back_to_full_scan(self):
        code, log = self.validate("--compare-base", "HEAD", "--changed-only")
        self.assertEqual(code, 0, log)
        self.assertIn("Templates scanned: 0", log)
        self.assertNotIn("::warning", log)


if __name__ == "__main__":
    unittest.main()
