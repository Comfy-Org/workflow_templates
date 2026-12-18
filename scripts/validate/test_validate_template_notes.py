#!/usr/bin/env python3
"""Unit tests for validate_template_notes.py."""

import unittest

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
                _loader(1, widgets_values=None, widgets_values_named={"ckpt_name": "a.safetensors"}),
                _loader(2, "NestedLoader", widgets_values=[{"file": "b.safetensors"}]),
            ]
        )

        errors = _errors(analyze_template(wf))
        self.assertEqual(len(errors), 1, errors)
        self.assertEqual(errors[0].kind, "note_missing_model")
        self.assertIn("b.safetensors", errors[0].message)


if __name__ == "__main__":
    unittest.main()
