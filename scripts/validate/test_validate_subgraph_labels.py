#!/usr/bin/env python3
"""Unit tests for validate_subgraph_labels.py."""

import unittest

from validate_subgraph_labels import (
    Issue,
    analyze_template,
    classify_against_base,
)


def _unet(node_id, model_name, node_type="UNETLoader"):
    return {
        "id": node_id,
        "type": node_type,
        "widgets_values": [model_name, "default"],
    }


def _clip(node_id, model_name):
    return {
        "id": node_id,
        "type": "CLIPLoader",
        "widgets_values": [model_name, "default"],
    }


def _subgraph(sg_id, name, nodes):
    return {"id": sg_id, "name": name, "nodes": list(nodes)}


def _workflow(nodes, subgraphs):
    return {
        "nodes": list(nodes),
        "definitions": {"subgraphs": list(subgraphs)},
    }


class SubgraphLabelValidationTests(unittest.TestCase):
    def test_name_vs_model_size_conflict(self):
        wf = _workflow(
            nodes=[],
            subgraphs=[
                _subgraph(
                    "sg-4b",
                    "Image Edit (FLUX.2 Klein 9B)",
                    [_unet(1, "flux-2-klein-base-4b-fp8.safetensors")],
                )
            ],
        )
        issues = analyze_template(wf)
        self.assertEqual(len(issues), 1, issues)
        self.assertEqual(issues[0].kind, "name_model_size")
        self.assertIn("9B", issues[0].message)
        self.assertIn("4B", issues[0].message)
        self.assertIn("flux-2-klein-base-4b-fp8.safetensors", issues[0].message)

    def test_instance_title_vs_definition_name_conflict(self):
        wf = _workflow(
            nodes=[
                {
                    "id": 3,
                    "type": "sg-9b",
                    "title": "Image Edit (FLUX.2 Klein 4B Distilled)",
                }
            ],
            subgraphs=[
                _subgraph(
                    "sg-9b",
                    "Image Edit (FLUX.2 Klein 9B)",
                    [_unet(1, "flux-2-klein-base-9b-fp8.safetensors")],
                )
            ],
        )
        issues = analyze_template(wf)
        self.assertEqual(len(issues), 1, issues)
        self.assertEqual(issues[0].kind, "title_name_conflict")
        self.assertIn("subgraph node 3", issues[0].message)
        self.assertIn("4B Distilled", issues[0].message)
        self.assertIn("9B", issues[0].message)

    def test_clean_4b_name_and_model(self):
        wf = _workflow(
            nodes=[],
            subgraphs=[
                _subgraph(
                    "sg-4b",
                    "Image Edit (FLUX.2 Klein 4B)",
                    [_unet(1, "flux-2-klein-base-4b-fp8.safetensors")],
                )
            ],
        )
        self.assertEqual(analyze_template(wf), [])

    def test_clean_9b_name_and_model(self):
        wf = _workflow(
            nodes=[],
            subgraphs=[
                _subgraph(
                    "sg-9b",
                    "Image Edit (FLUX.2 Klein 9B)",
                    [_unet(1, "flux-2-klein-base-9b-fp8.safetensors")],
                )
            ],
        )
        self.assertEqual(analyze_template(wf), [])

    def test_distilled_label_vs_base_model(self):
        bad = _workflow(
            nodes=[],
            subgraphs=[
                _subgraph(
                    "sg-dist",
                    "Image Edit (FLUX.2 Klein 4B Distilled)",
                    [_unet(1, "flux-2-klein-base-4b-fp8.safetensors")],
                )
            ],
        )
        bad_issues = analyze_template(bad)
        self.assertEqual(len(bad_issues), 1, bad_issues)
        self.assertEqual(bad_issues[0].kind, "name_model_variant")

        ok = _workflow(
            nodes=[],
            subgraphs=[
                _subgraph(
                    "sg-dist",
                    "Image Edit (FLUX.2 Klein 4B Distilled)",
                    [_unet(1, "flux-2-klein-4b-fp8.safetensors")],
                )
            ],
        )
        self.assertEqual(analyze_template(ok), [])

    def test_equivalent_numeric_sizes_are_clean(self):
        wf = _workflow(
            nodes=[],
            subgraphs=[
                _subgraph(
                    "sg-4b",
                    "Image Edit (Model 4.0B)",
                    [_unet(1, "model-4b.safetensors")],
                )
            ],
        )
        self.assertEqual(analyze_template(wf), [])

    def test_undistilled_is_not_distilled(self):
        for model_name in (
            "flux-2-klein-4b-undistilled.safetensors",
            "flux-2-klein-base-4b-fp8.safetensors",
        ):
            with self.subTest(model_name=model_name):
                wf = _workflow(
                    nodes=[],
                    subgraphs=[
                        _subgraph(
                            "sg-undist",
                            "Image Edit (FLUX.2 Klein 4B Undistilled)",
                            [_unet(1, model_name)],
                        )
                    ],
                )
                self.assertEqual(analyze_template(wf), [])

    def test_comparison_label_with_both_variants_is_clean(self):
        wf = _workflow(
            nodes=[
                {
                    "id": 7,
                    "type": "sg-cmp",
                    "title": "4B Base / Distilled comparison",
                }
            ],
            subgraphs=[
                _subgraph(
                    "sg-cmp",
                    "4B Base / Distilled",
                    [_unet(1, "flux-2-klein-base-4b-fp8.safetensors")],
                )
            ],
        )
        self.assertEqual(analyze_template(wf), [])

    def test_directory_with_spaces_still_checked(self):
        wf = _workflow(
            nodes=[],
            subgraphs=[
                _subgraph(
                    "sg-dir",
                    "Image Edit (Model 9B)",
                    [_unet(1, "My Models/model-4b.safetensors")],
                )
            ],
        )
        issues = analyze_template(wf)
        self.assertEqual(len(issues), 1, issues)
        self.assertEqual(issues[0].kind, "name_model_size")

    def test_plus_delimited_filename_flags(self):
        wf = _workflow(
            nodes=[],
            subgraphs=[
                _subgraph(
                    "sg-plus",
                    "Image Edit (FLUX.2 Klein 4B Distilled)",
                    [_unet(1, "model+base+4b.safetensors")],
                )
            ],
        )
        issues = analyze_template(wf)
        self.assertEqual(len(issues), 1, issues)
        self.assertEqual(issues[0].kind, "name_model_variant")

    def test_unrelated_instance_titles_are_clean(self):
        wf = _workflow(
            nodes=[
                {"id": 10, "type": "sg-a", "title": "First Pass"},
                {"id": 11, "type": "sg-b", "title": "Image Upscaler (SeedVR2)"},
            ],
            subgraphs=[
                _subgraph("sg-a", "New Subgraph", [_unet(1, "model_fp8.safetensors")]),
                _subgraph(
                    "sg-b",
                    "Image Upscale(SeedVR2)",
                    [_unet(2, "seedvr2.safetensors")],
                ),
            ],
        )
        self.assertEqual(analyze_template(wf), [])

    def test_non_main_loader_size_tokens_ignored(self):
        wf = _workflow(
            nodes=[],
            subgraphs=[
                _subgraph(
                    "sg-clip",
                    "Image Edit (A 9B)",
                    [
                        _clip(1, "qwen_3_4b.safetensors"),
                        _unet(2, "model_fp8.safetensors"),
                    ],
                )
            ],
        )
        self.assertEqual(analyze_template(wf), [])

    def test_classify_against_base_preexisting_vs_new(self):
        shared = Issue("name_model_size", "shared finding")
        fresh = Issue("title_name_conflict", "brand new finding")
        new_errors, pre_existing = classify_against_base(
            [shared, fresh],
            [shared],
        )
        self.assertEqual(pre_existing, [shared])
        self.assertEqual(new_errors, [fresh])


if __name__ == "__main__":
    unittest.main()
