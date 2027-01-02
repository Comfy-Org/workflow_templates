#!/usr/bin/env python3
"""Unit tests for check_widget_types.py (PM-2173)."""

import json
import tempfile
import unittest
from pathlib import Path

from check_widget_types import check_workflow, coerced_value, main, positional_widgets


def _dyn(*options):
    return ["COMFY_DYNAMICCOMBO_V3", {"options": [{"key": k, "inputs": i} for k, i in options]}]


OBJECT_INFO = {
    "Trellis2UpsampleStage": {
        "input": {
            "required": {
                "shape_latent": ["LATENT", {}],
                "target_resolution": ["INT", {"default": 1024, "min": 1024, "max": 2048}],
            }
        },
        "input_order": {"required": ["shape_latent", "target_resolution"]},
    },
    "CreateVideo": {
        "input": {
            "required": {"images": ["IMAGE", {}], "fps": ["FLOAT", {"default": 30.0}]},
            "optional": {
                "bit_depth": ["COMBO", {"default": "auto", "options": ["auto", 8, 10]}],
            },
        },
        "input_order": {"required": ["images", "fps"], "optional": ["bit_depth"]},
    },
    "Pruna": {
        "input": {
            "required": {
                "model": _dyn(
                    ("p-video", {"required": {"fps": ["COMBO", {"options": ["24", "48"]}]}})
                )
            }
        },
        "input_order": {"required": ["model"]},
    },
    # Flux3ImageNode shape: an autogrow socket input before the widgets.
    "Autogrow": {
        "input": {
            "required": {
                "prompt": ["STRING", {}],
                "images": ["COMFY_AUTOGROW_V3", {}],
                "safety_tolerance": ["INT", {}],
                "seed": ["INT", {"control_after_generate": True}],
            }
        },
        "input_order": {"required": ["prompt", "images", "safety_tolerance", "seed"]},
    },
    # GeminiNanoBanana2V2 shape: a socket-only child inside a dynamic combo.
    "SocketChild": {
        "input": {
            "required": {
                "model": _dyn(
                    (
                        "m",
                        {
                            "required": {"files": ["GEMINI_INPUT_FILES", {}]},
                            "optional": {"seed": ["INT", {"control_after_generate": True}]},
                        },
                    )
                ),
                "temperature": ["FLOAT", {}],
            }
        },
        "input_order": {"required": ["model", "temperature"]},
    },
    # BuildPoseFile shape: a dynamic combo nested inside a dynamic combo.
    "Nested": {
        "input": {
            "required": {
                "format": _dyn(
                    (
                        "glb",
                        {
                            "required": {
                                "mesh_style": _dyn(
                                    ("stick", {"required": {"stick_radius_m": ["FLOAT", {}]}})
                                ),
                                "smooth": ["INT", {}],
                            }
                        },
                    )
                ),
                "track_index": ["INT", {}],
            }
        },
        "input_order": {"required": ["format", "track_index"]},
    },
    "ComboControl": {
        "input": {
            "required": {
                "image": [["a.png", "b.png"], {"control_after_generate": True}],
                "steps": ["INT", {}],
            }
        },
        "input_order": {"required": ["image", "steps"]},
    },
    "SeedOff": {
        "input": {
            "required": {
                "seed": ["INT", {"control_after_generate": False}],
                "mode": ["STRING", {}],
            }
        },
        "input_order": {"required": ["seed", "mode"]},
    },
    "Load3D": {
        "input": {
            "required": {
                "model_file": ["COMBO", {"options": ["none"], "file_upload": True}],
                "image": ["LOAD_3D", {}],
                "width": ["INT", {}],
                "height": ["INT", {}],
            }
        },
        "input_order": {"required": ["model_file", "image", "width", "height"]},
    },
    "Loader": {
        "input": {
            "required": {
                "image": [["a.png"], {"image_upload": True}],
                "text": ["STRING", {"forceInput": True}],
                "rate": ["FLOAT,INT", {"widgetType": "FLOAT"}],
            }
        },
        "input_order": {"required": ["image", "text", "rate"]},
    },
    # LoadLoraModel shape: COMFY_DYNAMICGROUP_V3 with a row template.
    "LoadLoraModel": {
        "input": {
            "required": {
                "model": ["MODEL", {}],
                "loras": [
                    "COMFY_DYNAMICGROUP_V3",
                    {
                        "template": {
                            "required": {
                                "lora_name": ["COMBO", {"options": ["a.safetensors"]}],
                                "strength": ["FLOAT", {}],
                                "enabled": ["BOOLEAN", {}],
                            }
                        },
                        "min": 1,
                        "max": 20,
                    },
                ],
            }
        },
        "input_order": {"required": ["model", "loras"]},
    },
}


def _check(nodes, subgraph_nodes=None, object_info=OBJECT_INFO):
    workflow = {"nodes": nodes}
    if subgraph_nodes is not None:
        workflow["definitions"] = {"subgraphs": [{"id": "sg", "nodes": subgraph_nodes}]}
    return check_workflow(Path("t.json"), workflow, object_info)


def _pairs(findings):
    return [(f.input_name, f.expected) for f in findings]


class CoercedValueTests(unittest.TestCase):
    def test_numeric_string_in_int(self):
        self.assertEqual(coerced_value("1536", ["INT", {}])[0], 1536)

    def test_large_integer_string_keeps_precision(self):
        self.assertEqual(coerced_value("9007199254740993", ["INT", {}])[0], 9007199254740993)

    def test_non_integral_string_in_int_is_not_a_coercion(self):
        self.assertIsNone(coerced_value("1.5", ["INT", {}]))

    def test_numeric_string_in_float(self):
        self.assertEqual(coerced_value("0.75", ["FLOAT", {}])[0], 0.75)

    def test_boolean_string(self):
        self.assertIs(coerced_value("false", ["BOOLEAN", {}])[0], False)

    def test_number_in_string_combo(self):
        self.assertEqual(coerced_value(4, ["COMBO", {"options": ["2", "4"]}])[0], "4")

    def test_integral_float_in_string_combo(self):
        self.assertEqual(coerced_value(8.0, ["COMBO", {"options": ["auto", "8"]}])[0], "8")
        self.assertIsNone(coerced_value(8.5, ["COMBO", {"options": ["8"]}]))

    def test_string_in_int_combo_legacy_shape(self):
        self.assertEqual(coerced_value("5", [[5, 10], {}])[0], 5)

    def test_correct_types_pass(self):
        self.assertIsNone(coerced_value(1536, ["INT", {}]))
        self.assertIsNone(coerced_value("1536", ["STRING", {}]))
        self.assertIsNone(coerced_value(8, ["COMBO", {"options": ["auto", 8, 10]}]))
        self.assertIsNone(coerced_value(True, ["BOOLEAN", {}]))

    def test_boolean_in_numeric_widget(self):
        self.assertEqual(coerced_value(True, ["INT", {}]), (1, "boolean in an INT widget"))
        self.assertEqual(coerced_value(False, ["FLOAT", {}])[0], 0.0)

    def test_number_in_string_widget(self):
        self.assertEqual(coerced_value(1024, ["STRING", {}])[0], "1024")
        self.assertIsNone(coerced_value(True, ["STRING", {}]))

    def test_number_in_boolean_widget(self):
        self.assertIs(coerced_value(0, ["BOOLEAN", {}])[0], False)
        self.assertIsNone(coerced_value(2, ["BOOLEAN", {}]))

    def test_dynamic_combo_selector(self):
        spec = _dyn(("2", {}), ("3", {}))
        self.assertEqual(coerced_value(2, spec)[0], "2")
        self.assertIsNone(coerced_value("2", spec))

    def test_multiselect_combo_skipped(self):
        self.assertIsNone(coerced_value(4, ["COMBO", {"options": ["4"], "multiselect": True}]))


class PositionalMappingTests(unittest.TestCase):
    def _map(self, node_type, values):
        node = {"type": node_type, "widgets_values": values}
        return {k: v for k, (v, _) in positional_widgets(node, OBJECT_INFO[node_type]).items()}

    def test_autogrow_input_owns_no_slot(self):
        self.assertEqual(
            self._map("Autogrow", ["p", "4", 42, "randomize"]),
            {"prompt": "p", "safety_tolerance": "4", "seed": 42},
        )

    def test_socket_child_in_branch_owns_no_slot(self):
        self.assertEqual(
            self._map("SocketChild", ["m", "680270809813060", "randomize", 0.5]),
            {"model": "m", "model.seed": "680270809813060", "temperature": 0.5},
        )

    def test_nested_dynamic_combo(self):
        self.assertEqual(
            self._map("Nested", ["glb", "stick", "0.022", 3, 1]),
            {
                "format": "glb",
                "format.mesh_style": "stick",
                "format.mesh_style.stick_radius_m": "0.022",
                "format.smooth": 3,
                "track_index": 1,
            },
        )

    def test_list_and_dict_values_do_not_break_lookahead(self):
        self.assertEqual(
            self._map("Autogrow", ["p", 4, [1, 2], {"a": 1}]),
            {"prompt": "p", "safety_tolerance": 4, "seed": [1, 2]},
        )

    def test_combo_control_owns_control_and_filter_slots(self):
        self.assertEqual(
            self._map("ComboControl", ["a.png", "increment-wrap", "", "20"]),
            {"image": "a.png", "steps": "20"},
        )

    def test_explicit_control_false_on_seed_owns_no_control_slot(self):
        self.assertEqual(self._map("SeedOff", [7, "fixed"]), {"seed": 7, "mode": "fixed"})

    def test_load3d_buttons_precede_the_load3d_slot(self):
        values = ["toy.glb", "upload3dmodel", "uploadExtraResources", "clear", "", "1024", 768]
        self.assertEqual(
            self._map("Load3D", values),
            {"model_file": "toy.glb", "image": "", "width": "1024", "height": 768},
        )

    def test_upload_slot_force_input_and_widget_type(self):
        self.assertEqual(
            self._map("Loader", ["a.png", "image", "25"]), {"image": "a.png", "rate": "25"}
        )


class CheckWorkflowTests(unittest.TestCase):
    def test_named_values_pm_2173(self):
        node = {
            "id": 94,
            "type": "Trellis2UpsampleStage",
            "inputs": [{"name": "shape_latent", "type": "LATENT", "link": 1}],
            "widgets_values": ["1536"],
            "widgets_values_named": {"target_resolution": "1536"},
        }
        findings = _check([node])
        self.assertEqual(_pairs(findings), [("target_resolution", 1536)])
        self.assertEqual(findings[0].fields, ("widgets_values", "widgets_values_named"))

    def test_wrong_positional_value_behind_correct_named_value(self):
        node = {
            "id": 94,
            "type": "Trellis2UpsampleStage",
            "widgets_values": ["1536"],
            "widgets_values_named": {"target_resolution": 1536},
        }
        self.assertEqual([f.fields for f in _check([node])], [("widgets_values",)])

    def test_partial_named_map_does_not_hide_positional_values(self):
        node = {
            "id": 1,
            "type": "CreateVideo",
            "widgets_values": ["30", "auto"],
            "widgets_values_named": {"bogus": 1},
        }
        self.assertEqual(_pairs(_check([node])), [("fps", 30)])

    def test_positional_values_inside_subgraph(self):
        node = {"id": 7, "type": "Trellis2UpsampleStage", "widgets_values": ["1536"]}
        findings = _check([], subgraph_nodes=[node])
        self.assertEqual([(f.node_id, f.scope) for f in findings], [(7, "subgraph sg")])

    def test_int_combo_options_are_not_stringified(self):
        node = {"id": 1, "type": "CreateVideo", "widgets_values": [30, 8]}
        self.assertEqual(_check([node]), [])

    def test_dynamic_combo_branch_named_and_positional(self):
        named = {
            "id": 3,
            "type": "Pruna",
            "widgets_values_named": {"model": "p-video", "model.fps": 24},
        }
        positional = {"id": 4, "type": "Pruna", "widgets_values": ["p-video", 24]}
        self.assertEqual(_pairs(_check([named, positional])), [("model.fps", "24")] * 2)

    def test_dynamic_combo_selector_in_both_forms(self):
        object_info = {
            "Dialogue": {
                "input": {"required": {"inputs": _dyn(("1", {}), ("2", {}))}},
                "input_order": {"required": ["inputs"]},
            }
        }
        node = {
            "id": 218,
            "type": "Dialogue",
            "widgets_values": [2],
            "widgets_values_named": {"inputs": 2},
        }
        findings = _check([node], object_info=object_info)
        self.assertEqual(_pairs(findings), [("inputs", "2")])

    def test_reviewer_shapes_are_detected(self):
        nodes = [
            {"id": 1, "type": "Autogrow", "widgets_values": ["p", "4", 42, "randomize"]},
            {"id": 2, "type": "SocketChild", "widgets_values": ["m", "6802", "randomize", 0.5]},
            {"id": 3, "type": "Nested", "widgets_values": ["glb", "stick", "0.022", 3, 1]},
        ]
        self.assertEqual(
            _pairs(_check(nodes)),
            [
                ("safety_tolerance", 4),
                ("model.seed", 6802),
                ("format.mesh_style.stick_radius_m", 0.022),
            ],
        )

    def test_branch_child_does_not_collide_with_top_level_input(self):
        object_info = {
            "Node": {
                "input": {
                    "required": {
                        "mode": _dyn(("a", {"required": {"size": ["INT", {}]}})),
                        "size": ["STRING", {}],
                    }
                },
                "input_order": {"required": ["mode", "size"]},
            }
        }
        node = {"id": 1, "type": "Node", "widgets_values": ["a", "512", "512"]}
        self.assertEqual(_pairs(_check([node], object_info=object_info)), [("mode.size", 512)])

    def test_unknown_node_types_are_skipped(self):
        node = {"id": 2, "type": "SomeCustomNode", "widgets_values": ["1536"]}
        self.assertEqual(_check([node]), [])


SG = "11111111-1111-1111-1111-111111111111"
INNER_SG = "22222222-2222-2222-2222-222222222222"


def _subgraph(sg_id, inputs, nodes, links):
    return {
        "id": sg_id,
        "inputs": [{"name": n, "type": t, "linkIds": ids} for n, t, ids in inputs],
        "nodes": nodes,
        "links": [
            {"id": i, "origin_id": -10, "origin_slot": 0, "target_id": t, "target_slot": s}
            for i, t, s in links
        ],
    }


def _instance_workflow(instance, *, inner_type="Trellis2UpsampleStage", definition_value=1536):
    inner = {
        "id": 5,
        "type": inner_type,
        "inputs": [
            {"name": "shape_latent", "type": "LATENT", "link": 1},
            {
                "name": "target_resolution",
                "type": "INT",
                "widget": {"name": "target_resolution"},
                "link": 2,
            },
        ],
        "widgets_values": [definition_value],
    }
    sg = _subgraph(
        SG,
        [("latent", "LATENT", [1]), ("target_resolution", "INT", [2])],
        [inner],
        [(1, 5, 0), (2, 5, 1)],
    )
    return {"nodes": [{"id": 29, "type": SG, **instance}], "definitions": {"subgraphs": [sg]}}


class SubgraphInstanceTests(unittest.TestCase):
    def _findings(self, workflow):
        return check_workflow(Path("t.json"), workflow, OBJECT_INFO)

    def test_bad_instance_value_shadows_valid_definition_default(self):
        workflow = _instance_workflow(
            {
                "widgets_values": ["1536"],
                "widgets_values_named": {"target_resolution": "1536"},
            }
        )
        findings = self._findings(workflow)
        self.assertEqual(_pairs(findings), [("target_resolution", 1536)])
        self.assertEqual((findings[0].node_id, findings[0].node_type), (29, SG))
        self.assertEqual(findings[0].fields, ("widgets_values", "widgets_values_named"))

    def test_correct_instance_values_pass(self):
        workflow = _instance_workflow({"widgets_values": [1536]})
        self.assertEqual(self._findings(workflow), [])

    def test_proxy_widgets_order_positional_slots(self):
        workflow = _instance_workflow(
            {
                "widgets_values": [None, "2048"],
                "properties": {
                    "proxyWidgets": [["5", "target_resolution"], ["-1", "target_resolution"]]
                },
            }
        )
        self.assertEqual(_pairs(self._findings(workflow)), [("target_resolution", 2048)])

    def test_three_element_proxy_widget_entry(self):
        workflow = _instance_workflow(
            {
                "widgets_values": ["1536"],
                "properties": {"proxyWidgets": [["5", "target_resolution", "5"]]},
            }
        )
        self.assertEqual(_pairs(self._findings(workflow)), [("5/target_resolution", 1536)])

    def test_unknown_inner_node_keeps_slot_alignment(self):
        workflow = _instance_workflow({"widgets_values": ["x", "1536"]})
        sg = workflow["definitions"]["subgraphs"][0]
        custom = {
            "id": 6,
            "type": "SomeCustomNode",
            "inputs": [{"name": "mode", "widget": {"name": "mode"}, "link": 3}],
        }
        sg["nodes"].insert(0, custom)
        sg["inputs"].insert(0, {"name": "mode", "type": "COMBO", "linkIds": [3]})
        sg["links"].append(
            {"id": 3, "origin_id": -10, "origin_slot": 0, "target_id": 6, "target_slot": 0}
        )
        self.assertEqual(_pairs(self._findings(workflow)), [("target_resolution", 1536)])

    def test_nested_subgraph_input_resolves_to_inner_widget(self):
        workflow = _instance_workflow({})
        inner_sg = workflow["definitions"]["subgraphs"][0]
        inner_sg["id"] = INNER_SG
        middle = {
            "id": 9,
            "type": INNER_SG,
            "inputs": [
                {
                    "name": "target_resolution",
                    "widget": {"name": "target_resolution"},
                    "link": 4,
                }
            ],
        }
        outer = _subgraph(SG, [("res", "INT", [4])], [middle], [(4, 9, 0)])
        workflow["definitions"]["subgraphs"].append(outer)
        workflow["nodes"][0]["widgets_values"] = ["1536"]
        self.assertEqual(_pairs(self._findings(workflow)), [("res", 1536)])

    def test_two_nested_instances_keep_separate_branch_contexts(self):
        info = {
            "Demo": {
                "input": {
                    "required": {
                        "mode": _dyn(
                            ("A", {"required": {"leaf": ["COMBO", {}]}}),
                            ("B", {"required": {"leaf": ["COMBO", {}]}}),
                        )
                    }
                },
                "input_order": {"required": ["mode"]},
            }
        }
        combos = {"Demo": {"mode.A.leaf": ["a"], "mode.B.leaf": ["b"]}}
        inner_node = {
            "id": 5,
            "type": "Demo",
            "inputs": [
                {"name": "mode", "widget": {"name": "mode"}, "link": 1},
                {"name": "mode.leaf", "widget": {"name": "mode.leaf"}, "link": 2},
            ],
            "widgets_values": ["A", "a"],
        }
        inner_sg = {
            "id": INNER_SG,
            "inputs": [
                {"name": "mode", "type": "COMBO", "linkIds": [1]},
                {"name": "mode.leaf", "type": "COMBO", "linkIds": [2]},
            ],
            "nodes": [inner_node],
            "links": [
                {"id": 1, "origin_id": -10, "origin_slot": 0, "target_id": 5, "target_slot": 0},
                {"id": 2, "origin_id": -10, "origin_slot": 0, "target_id": 5, "target_slot": 1},
            ],
        }
        instances = []
        inputs = []
        links = []
        for index, node_id in enumerate((9, 10)):
            instances.append(
                {
                    "id": node_id,
                    "type": INNER_SG,
                    "inputs": [
                        {"name": "mode", "widget": {"name": "mode"}, "link": 11 + 2 * index},
                        {
                            "name": "mode.leaf",
                            "widget": {"name": "mode.leaf"},
                            "link": 12 + 2 * index,
                        },
                    ],
                }
            )
            inputs.extend(
                [
                    {"name": f"mode_{index}", "type": "COMBO", "linkIds": [11 + 2 * index]},
                    {"name": f"leaf_{index}", "type": "COMBO", "linkIds": [12 + 2 * index]},
                ]
            )
            links.extend(
                [
                    {
                        "id": 11 + 2 * index,
                        "origin_id": -10,
                        "origin_slot": 0,
                        "target_id": node_id,
                        "target_slot": 0,
                    },
                    {
                        "id": 12 + 2 * index,
                        "origin_id": -10,
                        "origin_slot": 0,
                        "target_id": node_id,
                        "target_slot": 1,
                    },
                ]
            )
        outer_sg = {"id": SG, "inputs": inputs, "nodes": instances, "links": links}
        top = {
            "id": 99,
            "type": SG,
            "properties": {
                "proxyWidgets": [
                    ["-1", "mode_0"],
                    ["-1", "leaf_0"],
                    ["-1", "mode_1"],
                    ["-1", "leaf_1"],
                ]
            },
            "widgets_values": ["A", "a", "B", "b"],
        }
        data = {"nodes": [top], "definitions": {"subgraphs": [inner_sg, outer_sg]}}
        self.assertEqual(check_workflow(Path("t.json"), data, info, combos), [])
        top["widgets_values"] = ["A", "a", "B", "a"]
        findings = check_workflow(Path("t.json"), data, info, combos)
        self.assertEqual([f.input_name for f in findings], ["leaf_1"])


class PrimitiveNodeTests(unittest.TestCase):
    def _primitive(self, value, target_type="Trellis2UpsampleStage", widget="target_resolution"):
        return [
            {
                "id": 34,
                "type": "PrimitiveNode",
                "outputs": [{"name": "INT", "type": "INT", "links": [10]}],
                "widgets_values": [value, "fixed"],
            },
            {
                "id": 27,
                "type": target_type,
                "inputs": [{"name": widget, "widget": {"name": widget}, "link": 10}],
                "widgets_values": [1536],
            },
        ]

    def test_primitive_value_checked_against_driven_widget(self):
        workflow = {"nodes": self._primitive("1536"), "links": [[10, 34, 0, 27, 0, "INT"]]}
        findings = check_workflow(Path("t.json"), workflow, OBJECT_INFO)
        self.assertEqual([(f.node_id, f.expected) for f in findings], [(34, 1536)])

    def test_correct_primitive_passes(self):
        workflow = {"nodes": self._primitive(1536), "links": [[10, 34, 0, 27, 0, "INT"]]}
        self.assertEqual(check_workflow(Path("t.json"), workflow, OBJECT_INFO), [])

    def test_primitive_inside_subgraph_definition(self):
        sg = {
            "id": SG,
            "inputs": [],
            "nodes": self._primitive("1536"),
            "links": [
                {"id": 10, "origin_id": 34, "origin_slot": 0, "target_id": 27, "target_slot": 0}
            ],
        }
        workflow = {"nodes": [], "definitions": {"subgraphs": [sg]}}
        findings = check_workflow(Path("t.json"), workflow, OBJECT_INFO)
        self.assertEqual([(f.scope, f.expected) for f in findings], [(f"subgraph {SG}", 1536)])

    def test_primitive_driving_subgraph_instance_input(self):
        workflow = _instance_workflow({"widgets_values": [1536]})
        workflow["nodes"][0]["inputs"] = [
            {"name": "target_resolution", "widget": {"name": "target_resolution"}, "link": 10}
        ]
        workflow["nodes"].append(
            {
                "id": 34,
                "type": "PrimitiveNode",
                "outputs": [{"links": [10]}],
                "widgets_values": ["2048", "fixed"],
            }
        )
        workflow["links"] = [[10, 34, 0, 29, 0, "INT"]]
        findings = check_workflow(Path("t.json"), workflow, OBJECT_INFO)
        self.assertEqual([(f.node_id, f.expected) for f in findings], [(34, 2048)])

    def test_named_only_primitive_value(self):
        nodes = self._primitive("1536")
        del nodes[0]["widgets_values"]
        nodes[0]["widgets_values_named"] = {"value": "1536"}
        workflow = {"nodes": nodes, "links": [[10, 34, 0, 27, 0, "INT"]]}
        findings = check_workflow(Path("t.json"), workflow, OBJECT_INFO)
        self.assertEqual([f.fields for f in findings], [("widgets_values_named",)])

    def test_bad_named_primitive_value_next_to_correct_positional(self):
        nodes = self._primitive(1536)
        nodes[0]["widgets_values_named"] = {"value": "1536", "control_after_generate": "fixed"}
        workflow = {"nodes": nodes, "links": [[10, 34, 0, 27, 0, "INT"]]}
        findings = check_workflow(Path("t.json"), workflow, OBJECT_INFO)
        self.assertEqual(
            [(f.fields, f.expected) for f in findings], [(("widgets_values_named",), 1536)]
        )

    def test_primitive_into_reroute_is_skipped(self):
        nodes = self._primitive("1536", target_type="Reroute", widget="")
        workflow = {"nodes": nodes, "links": [[10, 34, 0, 27, 0, "*"]]}
        self.assertEqual(check_workflow(Path("t.json"), workflow, OBJECT_INFO), [])


class MainTests(unittest.TestCase):
    def test_blocking_files_limit_which_findings_fail(self):
        """Coercible type findings stay PR-scoped via --blocking-files."""
        node = {"id": 94, "type": "Trellis2UpsampleStage", "widgets_values": ["1536"]}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "object_info.json").write_text(json.dumps(OBJECT_INFO))
            (root / "bad.json").write_text(json.dumps({"nodes": [node]}))
            args = ["--object-info", str(root / "object_info.json"), str(root / "bad.json")]
            (root / "changed.txt").write_text("other.json\n")
            self.assertEqual(main([*args, "--blocking-files", str(root / "changed.txt")]), 0)
            (root / "changed.txt").write_text(f"{root / 'bad.json'}\n")
            self.assertEqual(main([*args, "--blocking-files", str(root / "changed.txt")]), 1)
            self.assertEqual(main(args), 1)

    def test_slot_findings_respect_blocking_files_by_default(self):
        """PR-scoped CI skips workflows outside --blocking-files."""
        object_info = {
            "KlingLike": {
                "input": {
                    "required": {
                        "prompt": ["STRING", {}],
                        "duration": ["COMBO", {"options": ["5", "10"]}],
                        "seed": ["INT", {"default": 0, "control_after_generate": True}],
                    }
                },
                "input_order": {"required": ["prompt", "duration", "seed"]},
            }
        }
        node = {
            "id": 1,
            "type": "KlingLike",
            "inputs": [],
            "widgets_values": ["hi", "5"],  # missing seed + control tail
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "object_info.json").write_text(json.dumps(object_info))
            drift_path = root / "unchanged_slot_drift.json"
            drift_path.write_text(json.dumps({"nodes": [node]}))
            args = [
                "--object-info",
                str(root / "object_info.json"),
                str(drift_path),
            ]
            (root / "changed.txt").write_text("other.json\n")
            self.assertEqual(main([*args, "--blocking-files", str(root / "changed.txt")]), 0)
            (root / "changed.txt").write_text(f"{drift_path}\n")
            self.assertEqual(main([*args, "--blocking-files", str(root / "changed.txt")]), 1)

    def test_full_scan_blocks_library_wide_slot_drift(self):
        """Opt-in full-scan fails slot drift even outside --blocking-files."""
        object_info = {
            "KlingLike": {
                "input": {
                    "required": {
                        "prompt": ["STRING", {}],
                        "duration": ["COMBO", {"options": ["5", "10"]}],
                        "seed": ["INT", {"default": 0, "control_after_generate": True}],
                    }
                },
                "input_order": {"required": ["prompt", "duration", "seed"]},
            }
        }
        node = {
            "id": 1,
            "type": "KlingLike",
            "inputs": [],
            "widgets_values": ["hi", "5"],
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "object_info.json").write_text(json.dumps(object_info))
            (root / "unchanged_slot_drift.json").write_text(json.dumps({"nodes": [node]}))
            args = [
                "--object-info",
                str(root / "object_info.json"),
                str(root / "unchanged_slot_drift.json"),
            ]
            (root / "changed.txt").write_text("other.json\n")
            self.assertEqual(
                main(
                    [
                        *args,
                        "--blocking-files",
                        str(root / "changed.txt"),
                        "--full-scan",
                    ]
                ),
                1,
            )
            # Full-repo run (no --blocking-files): slot backlog is warning-only.
            self.assertEqual(main(args), 0)

    def test_full_repo_coercions_still_block_without_blocking_files(self):
        node = {"id": 94, "type": "Trellis2UpsampleStage", "widgets_values": ["1536"]}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "object_info.json").write_text(json.dumps(OBJECT_INFO))
            (root / "bad.json").write_text(json.dumps({"nodes": [node]}))
            args = ["--object-info", str(root / "object_info.json"), str(root / "bad.json")]
            self.assertEqual(main(args), 1)

    def test_missing_path_fails_instead_of_checking_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "object_info.json").write_text(json.dumps(OBJECT_INFO))
            args = ["--object-info", str(root / "object_info.json"), str(root / "templatez")]
            with self.assertRaises(SystemExit) as raised:
                main(args)
            self.assertIn("workflow path not found", str(raised.exception.code))


class DynamicGroupTests(unittest.TestCase):
    """COMFY_DYNAMICGROUP_V3: count byte then rows × template fields."""

    def test_one_row_consumes_four_slots(self):
        # Case A: [1, lora, strength, enabled] — no slot finding.
        node = {
            "id": 63,
            "type": "LoadLoraModel",
            "inputs": [{"name": "model", "type": "MODEL", "link": 1}],
            "widgets_values": [1, "a.safetensors", 1.0, True],
        }
        self.assertEqual(_check([node]), [])

    def test_two_rows_consume_seven_slots(self):
        # Case B: [2, row0…, row1…] — no slot finding.
        node = {
            "id": 63,
            "type": "LoadLoraModel",
            "inputs": [{"name": "model", "type": "MODEL", "link": 1}],
            "widgets_values": [
                2,
                "a.safetensors",
                1.0,
                True,
                "b.safetensors",
                0.5,
                False,
            ],
        }
        self.assertEqual(_check([node]), [])

    def test_row_field_type_is_still_checked(self):
        # Case C: wrong strength type still reports a coercible finding.
        node = {
            "id": 63,
            "type": "LoadLoraModel",
            "inputs": [{"name": "model", "type": "MODEL", "link": 1}],
            "widgets_values": [1, "a.safetensors", "1.0", True],
        }
        findings = _check([node])
        self.assertEqual(_pairs(findings), [("loras.0.strength", 1.0)])
        self.assertTrue(all(not f.is_slot for f in findings))

    def test_truncated_group_is_slot_mismatch(self):
        # Case D: truncated row must not be silently accepted.
        node = {
            "id": 63,
            "type": "LoadLoraModel",
            "inputs": [{"name": "model", "type": "MODEL", "link": 1}],
            "widgets_values": [1, "a.safetensors"],
        }
        findings = _check([node])
        self.assertTrue(findings)
        self.assertTrue(any(f.is_slot for f in findings))
        self.assertIn("widget_slot_mismatch", " ".join(f.reason for f in findings))


class SlotSchemaDriftTests(unittest.TestCase):
    """#1387-class drift must fail this CI check (runtime /object_info)."""

    def test_missing_required_seed_tail(self):
        from check_widget_types import slot_schema_findings

        node_def = {
            "input": {
                "required": {
                    "prompt": ["STRING", {}],
                    "duration": ["COMBO", {"options": ["5", "10"]}],
                    "seed": ["INT", {"default": 0, "control_after_generate": True}],
                }
            },
            "input_order": {"required": ["prompt", "duration", "seed"]},
        }
        node = {"id": 1, "type": "KlingLike", "inputs": [], "widgets_values": ["hi", "5"]}
        findings = slot_schema_findings(Path("kling.json"), "", node, "KlingLike", node_def)
        reasons = " ".join(f.reason for f in findings)
        self.assertTrue(findings, "expected missing-seed finding")
        self.assertIn("widget_slot_mismatch", reasons)
        self.assertTrue(all(f.is_slot for f in findings))

    def test_seed_without_control_after_generate(self):
        """CodeRabbit A: seed present but control tail omitted must still fail."""
        from check_widget_types import slot_schema_findings

        node_def = {
            "input": {
                "required": {
                    "prompt": ["STRING", {}],
                    "duration": ["COMBO", {"options": ["5", "10"]}],
                    "seed": ["INT", {"default": 0, "control_after_generate": True}],
                }
            },
            "input_order": {"required": ["prompt", "duration", "seed"]},
        }
        # Seed value 0 is present; control_after_generate string is not.
        node = {"id": 1, "type": "KlingLike", "inputs": [], "widgets_values": ["hello", "5", 0]}
        findings = slot_schema_findings(Path("kling.json"), "", node, "KlingLike", node_def)
        self.assertTrue(findings, "expected missing control_after_generate finding")
        names = {f.input_name for f in findings}
        self.assertTrue(
            any(n.endswith("control_after_generate") for n in names),
            names,
        )
        self.assertTrue(all(f.is_slot for f in findings))
        # Complete seed + control must stay clean.
        node_ok = {
            "id": 1,
            "type": "KlingLike",
            "inputs": [],
            "widgets_values": ["hello", "5", 0, "randomize"],
        }
        self.assertEqual(
            slot_schema_findings(Path("kling.json"), "", node_ok, "KlingLike", node_def),
            [],
        )

    def test_invalid_dynamic_combo_key(self):
        from check_widget_types import slot_schema_findings

        node_def = {
            "input": {
                "required": {
                    "prompt": ["STRING", {}],
                    "mode": [
                        "COMFY_DYNAMICCOMBO_V3",
                        {
                            "options": [
                                {
                                    "key": "lite",
                                    "inputs": {
                                        "required": {
                                            "max_images": ["INT", {"default": 1}],
                                        }
                                    },
                                },
                                {
                                    "key": "pro",
                                    "inputs": {
                                        "required": {
                                            "prompt_optimization": [
                                                "COMBO",
                                                {"options": ["standard", "fast"]},
                                            ],
                                        }
                                    },
                                },
                            ]
                        },
                    ],
                }
            },
            "input_order": {"required": ["prompt", "mode"]},
        }
        node = {
            "id": 1,
            "type": "SeedreamLike",
            "inputs": [],
            "widgets_values": ["p", "standard", True],
        }
        findings = slot_schema_findings(Path("lite.json"), "", node, "SeedreamLike", node_def)
        reasons = " ".join(f.reason for f in findings)
        self.assertTrue(findings)
        self.assertIn("invalid_combo_value", reasons)
        self.assertTrue(all(f.is_slot for f in findings))

    def test_invalid_dynamic_combo_key_named_only(self):
        """Named-only nodes skip slot_schema_findings; still flag bad DynamicCombo keys."""
        from check_widget_types import check_workflow

        node_def = {
            "input": {
                "required": {
                    "prompt": ["STRING", {}],
                    "mode": [
                        "COMFY_DYNAMICCOMBO_V3",
                        {
                            "options": [
                                {
                                    "key": "lite",
                                    "inputs": {
                                        "required": {
                                            "max_images": ["INT", {"default": 1}],
                                        }
                                    },
                                },
                            ]
                        },
                    ],
                }
            },
            "input_order": {"required": ["prompt", "mode"]},
        }
        data = {
            "nodes": [
                {
                    "id": 1,
                    "type": "SeedreamLike",
                    "inputs": [],
                    "widgets_values_named": {"prompt": "p", "mode": "pro"},
                }
            ]
        }
        findings = check_workflow(Path("named-only.json"), data, {"SeedreamLike": node_def})
        slot = [f for f in findings if f.is_slot]
        self.assertTrue(slot)
        self.assertIn("invalid_combo_value", " ".join(f.reason for f in slot))
        self.assertEqual(slot[0].fields, ("widgets_values_named",))

    def test_missing_required_widget_named_only(self):
        """Named-only save format must flag omitted required widgets like positional."""
        node_def = {
            "input": {
                "required": {
                    "prompt": ["STRING", {}],
                    "duration": ["COMBO", {"options": ["5", "10"]}],
                    "seed": ["INT", {"default": 0, "control_after_generate": True}],
                }
            },
            "input_order": {"required": ["prompt", "duration", "seed"]},
        }
        data = {
            "nodes": [
                {
                    "id": 1,
                    "type": "KlingLike",
                    "inputs": [],
                    "widgets_values_named": {"prompt": "hi", "duration": "5"},
                }
            ]
        }
        findings = check_workflow(Path("named-kling.json"), data, {"KlingLike": node_def})
        slot = [f for f in findings if f.is_slot]
        self.assertTrue(slot)
        self.assertIn("seed", {f.input_name for f in slot})
        self.assertEqual(slot[0].fields, ("widgets_values_named",))
        self.assertIn("widget_slot_mismatch", " ".join(f.reason for f in slot))

    def test_valid_lite_layout_clean(self):
        from check_widget_types import slot_schema_findings

        node_def = {
            "input": {
                "required": {
                    "prompt": ["STRING", {}],
                    "mode": [
                        "COMFY_DYNAMICCOMBO_V3",
                        {
                            "options": [
                                {
                                    "key": "lite",
                                    "inputs": {"required": {"max_images": ["INT", {"default": 1}]}},
                                }
                            ]
                        },
                    ],
                }
            },
            "input_order": {"required": ["prompt", "mode"]},
        }
        node = {
            "id": 1,
            "type": "SeedreamLike",
            "inputs": [],
            "widgets_values": ["p", "lite", 4],
        }
        self.assertEqual(
            slot_schema_findings(Path("lite.json"), "", node, "SeedreamLike", node_def),
            [],
        )


class FrontendUiSlotTests(unittest.TestCase):
    """Slots the frontend writes or omits on its own are not schema drift (PM-2429)."""

    def test_empty_extra_tail_is_ignorable(self):
        # Older frontends saved the value of UI-only widgets (PreviewAny's text
        # preview, LoadAudio's audio player, SaveGLB's 3D viewer) after the input
        # widgets. They hold no value and the frontend never restores them.
        from check_widget_types import slot_schema_findings

        node_def = {
            "input": {"required": {"source": ["*", {}]}},
            "input_order": {"required": ["source"]},
        }
        node = {"id": 3, "type": "PreviewAny", "inputs": [], "widgets_values": [None, None, None]}
        self.assertEqual(
            slot_schema_findings(Path("preview.json"), "", node, "PreviewAny", node_def), []
        )
        # Older frontends also saved its Markdown/Plain text toggle.
        node["widgets_values"] = [None, None, False]
        self.assertEqual(
            slot_schema_findings(Path("preview.json"), "", node, "PreviewAny", node_def), []
        )
        audio_def = {
            "input": {
                "required": {"audio": ["COMBO", {"options": ["a.mp3"], "audio_upload": True}]}
            },
            "input_order": {"required": ["audio"]},
        }
        audio = {"id": 8, "type": "LoadAudio", "inputs": [], "widgets_values": ["a.mp3", None, ""]}
        self.assertEqual(
            slot_schema_findings(Path("audio.json"), "", audio, "LoadAudio", audio_def), []
        )

    def test_extra_tail_with_a_value_still_fails(self):
        from check_widget_types import slot_schema_findings

        node_def = {
            "input": {"required": {"width": ["INT", {"default": 512}]}},
            "input_order": {"required": ["width"]},
        }
        node = {"id": 1, "type": "Crop", "inputs": [], "widgets_values": [512, "", 768]}
        findings = slot_schema_findings(Path("crop.json"), "", node, "Crop", node_def)
        self.assertEqual([f.input_name for f in findings], ["widgets_values"])

    def test_empty_extra_tail_fails_on_nodes_without_ui_only_widgets(self):
        from check_widget_types import slot_schema_findings

        node_def = {
            "input": {"required": {"width": ["INT", {"default": 512}]}},
            "input_order": {"required": ["width"]},
        }
        node = {"id": 1, "type": "Crop", "inputs": [], "widgets_values": [512, ""]}
        findings = slot_schema_findings(Path("crop.json"), "", node, "Crop", node_def)
        self.assertEqual([f.input_name for f in findings], ["widgets_values"])

    def test_unserialized_image_compare_widget_is_not_required(self):
        # The frontend creates the IMAGECOMPARE widget with serialize = false, so a
        # workflow it saves has no slot for it.
        from check_widget_types import slot_schema_findings

        node_def = {
            "input": {
                "required": {"compare_view": ["IMAGECOMPARE", {}]},
                "optional": {"image_a": ["IMAGE", {}], "image_b": ["IMAGE", {}]},
            },
            "input_order": {"required": ["compare_view"], "optional": ["image_a", "image_b"]},
        }
        node = {"id": 16, "type": "ImageCompare", "inputs": [], "widgets_values": []}
        self.assertEqual(
            slot_schema_findings(Path("compare.json"), "", node, "ImageCompare", node_def), []
        )

    def test_legacy_bounding_box_fields_after_the_box(self):
        # Older frontends also saved the x/y/width/height number widgets they draw
        # under a BOUNDING_BOX (ImageCropV2 in 3d_pixal3d_multi_views.json).
        from check_widget_types import slot_schema_findings

        node_def = {
            "input": {
                "required": {
                    "image": ["IMAGE", {}],
                    "crop_region": ["BOUNDING_BOX", {"component": "ImageCrop"}],
                }
            },
            "input_order": {"required": ["image", "crop_region"]},
        }
        box = {"x": 0, "y": 0, "width": 1669, "height": 2688}
        node = {"id": 338, "type": "ImageCropV2", "inputs": [], "widgets_values": [box, 0, 0, 0, 0]}
        node["widgets_values"] = [box, 0, 0, 512, 512]
        self.assertEqual(
            slot_schema_findings(Path("crop.json"), "", node, "ImageCropV2", node_def), []
        )
        node["widgets_values"] = [box, 0, 0, 512, 512, 7]
        findings = slot_schema_findings(Path("crop.json"), "", node, "ImageCropV2", node_def)
        self.assertEqual([f.input_name for f in findings], ["widgets_values"])

    def test_seed_inside_a_dynamic_combo_branch_owns_no_control_slot(self):
        # The frontend adds the seed control only for an input named exactly
        # seed/noise_seed (useIntWidget). A branch input is named
        # `sampling_mode.seed`, so TextGenerate saves no control value for it.
        from check_widget_types import slot_schema_findings

        node_def = {
            "input": {
                "required": {
                    "prompt": ["STRING", {}],
                    "sampling_mode": _dyn(
                        ("on", {"required": {"temperature": ["FLOAT", {}], "seed": ["INT", {}]}}),
                        ("off", {}),
                    ),
                }
            },
            "input_order": {"required": ["prompt", "sampling_mode"]},
        }
        node = {
            "id": 11,
            "type": "TextGenerate",
            "inputs": [],
            "widgets_values": ["", "on", 0.7, 0],
        }
        self.assertEqual(
            slot_schema_findings(Path("textgen.json"), "", node, "TextGenerate", node_def), []
        )
        # A branch seed that declares a control still needs its control value.
        node_def["input"]["required"]["sampling_mode"] = _dyn(
            ("on", {"required": {"seed": ["INT", {"control_after_generate": True}]}}),
        )
        node["widgets_values"] = ["", "on", 0]
        findings = slot_schema_findings(Path("textgen.json"), "", node, "TextGenerate", node_def)
        self.assertEqual(
            [f.input_name for f in findings], ["sampling_mode.seed.control_after_generate"]
        )

    def test_top_level_seed_still_owns_a_control_slot_by_name(self):
        from check_widget_types import slot_schema_findings

        node_def = {
            "input": {"required": {"seed": ["INT", {}]}},
            "input_order": {"required": ["seed"]},
        }
        node = {"id": 1, "type": "Sampler", "inputs": [], "widgets_values": [0]}
        findings = slot_schema_findings(Path("s.json"), "", node, "Sampler", node_def)
        self.assertEqual([f.input_name for f in findings], ["seed.control_after_generate"])

    def test_custom_combo_index_and_option_slots(self):
        # CustomCombo (customWidgets.ts) adds a hidden `index` widget and one text
        # widget per option, always ending in an empty one, after `choice`.
        from check_widget_types import slot_schema_findings

        node_def = {
            "input": {"required": {"choice": ["COMBO", {"options": []}]}},
            "input_order": {"required": ["choice"]},
        }
        node = {
            "id": 9,
            "type": "CustomCombo",
            "inputs": [],
            "widgets_values": ["9:16", 1, "16:9", "9:16", ""],
        }
        self.assertEqual(
            slot_schema_findings(Path("cc.json"), "", node, "CustomCombo", node_def), []
        )
        for bad in (["9:16", "1", "16:9", ""], ["9:16", 1, "16:9", 5, ""], ["9:16", 1, "16:9"]):
            node["widgets_values"] = bad
            findings = slot_schema_findings(Path("cc.json"), "", node, "CustomCombo", node_def)
            self.assertEqual([f.input_name for f in findings], ["widgets_values"], bad)
        # The rule is CustomCombo's alone.
        node["widgets_values"] = ["9:16", 1, "16:9", "9:16", ""]
        findings = slot_schema_findings(Path("cc.json"), "", node, "OtherCombo", node_def)
        self.assertEqual([f.input_name for f in findings], ["widgets_values"])


def _write_comfyui_tree(root: Path, files: dict[str, str]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "nodes.py").write_text("NODE_CLASS_MAPPINGS = {}\n", encoding="utf-8")
    (root / "comfy_extras").mkdir(exist_ok=True)
    (root / "comfy_api_nodes").mkdir(exist_ok=True)
    for relative, source in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
    return root


class StaticComboOptionTests(unittest.TestCase):
    """COMBO values missing from a static option list must fail when --comfyui-dir is set."""

    def _scan(self, files):
        from static_registry import build_static_combo_map

        with tempfile.TemporaryDirectory() as tmp:
            comfy = _write_comfyui_tree(Path(tmp) / "comfyui", files)
            return build_static_combo_map(comfy)

    def test_method_scope_and_explicit_class_reference(self):
        combos = self._scan(
            {
                "nodes.py": """
OPTIONS = ["alpha", "beta"]
class Demo:
    OPTIONS = ["gamma"]
    COPY = OPTIONS
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"a": (OPTIONS,), "b": (cls.COPY,)}}
NODE_CLASS_MAPPINGS = {"Demo": Demo}
"""
            }
        )
        self.assertEqual(combos["Demo"], {"a": ["alpha", "beta"], "b": ["gamma"]})

    def test_formatted_options_never_use_unformatted_values(self):
        combos = self._scan(
            {
                "nodes.py": """
class Demo:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "padded": ([f"{x:03d}" for x in range(1, 3)],),
            "quoted": ([f"{x!r}" for x in ["abc"]],),
            "plain": ([f"v{x}" for x in range(1, 3)],),
        }}
NODE_CLASS_MAPPINGS = {"Demo": Demo}
"""
            }
        )
        self.assertEqual(combos["Demo"], {"plain": ["v1", "v2"]})

    def test_runtime_writes_discard_static_initializer(self):
        for write in (
            "OPTIONS = files()",
            "OPTIONS += files()",
            "OPTIONS.extend(files())",
            "OPTIONS[0] = file()",
            "if runtime: OPTIONS.append(file())",
        ):
            with self.subTest(write=write):
                source = (
                    'OPTIONS = ["preset"]\n'
                    + write
                    + """
class Demo:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"file": (OPTIONS,)}}
NODE_CLASS_MAPPINGS = {"Demo": Demo}
"""
                )
                self.assertNotIn("Demo", self._scan({"nodes.py": source}))

    def test_class_attribute_mutations_discard_static_options(self):
        for write in (
            "cls.OPTIONS.extend(files())",
            "cls.OPTIONS.append(file())",
            "cls.OPTIONS = files()",
            "cls.OPTIONS[0] = file()",
        ):
            with self.subTest(write=write):
                source = f"""
class Demo:
    OPTIONS = ["preset"]
    @classmethod
    def define_schema(cls):
        {write}
        return IO.Schema(node_id="Demo", inputs=[IO.Combo.Input("mode", options=cls.OPTIONS)])
"""
                self.assertNotIn("Demo", self._scan({"nodes.py": source}))
        legacy = """
class Demo:
    OPTIONS = ["preset"]
    @classmethod
    def INPUT_TYPES(cls):
        cls.OPTIONS.extend(files())
        return {"required": {"mode": (cls.OPTIONS,)}}
NODE_CLASS_MAPPINGS = {"Demo": Demo}
"""
        self.assertNotIn("Demo", self._scan({"nodes.py": legacy}))

    def test_class_alias_rebinding_and_in_place_mutation(self):
        for write, known in (
            ("cls.OTHER = runtime_modes()", True),
            ("del cls.OTHER", True),
            ("cls.OTHER += runtime_modes()", False),
            ("cls.OTHER.extend(runtime_modes())", False),
            ("cls.OTHER[0] = runtime_mode()", False),
        ):
            with self.subTest(write=write):
                source = f"""
class Demo:
    MODES = ["old"]
    OTHER = MODES
    @classmethod
    def define_schema(cls):
        {write}
        return IO.Schema(node_id="Demo", inputs=[IO.Combo.Input("mode", options=cls.MODES)])
"""
                combos = self._scan({"nodes.py": source})
                self.assertEqual(combos, {"Demo": {"mode": ["old"]}} if known else {})

    def test_runtime_local_hides_module_constant(self):
        combos = self._scan(
            {
                "nodes.py": """
OPTIONS = ["preset"]
class Demo:
    @classmethod
    def INPUT_TYPES(cls):
        OPTIONS = files()
        return {"required": {"file": (OPTIONS,)}}
NODE_CLASS_MAPPINGS = {"Demo": Demo}
"""
            }
        )
        self.assertNotIn("Demo", combos)

    def test_runtime_branch_does_not_inherit_static_sibling(self):
        combos = self._scan(
            {
                "nodes.py": """
class Demo:
    @classmethod
    def define_schema(cls):
        return IO.Schema(node_id="Demo", inputs=[
            IO.DynamicCombo.Input("mode", options=[
                IO.DynamicCombo.Option("static", [IO.Combo.Input("file", options=["preset"])]),
                IO.DynamicCombo.Option("runtime", [IO.Combo.Input("file", options=files())]),
            ])
        ])
"""
            }
        )
        branch = {"required": {"file": ["COMBO", {}]}}
        mode = _dyn(("static", branch), ("runtime", branch))
        info = {"Demo": {"input": {"required": {"mode": mode}}}}
        for key, count in [("static", 1), ("runtime", 0)]:
            node = {"type": "Demo", "widgets_values": [key, "my.safetensors"]}
            findings = check_workflow(Path("t.json"), {"nodes": [node]}, info, combos)
            self.assertEqual([f.input_name for f in findings], ["mode.file"] * count)

    def test_nested_selections_use_all_ancestors(self):
        inner = _dyn(("same", {"required": {"leaf": ["COMBO", {}]}}))
        branch = {"required": {"inner": inner}}
        outer = _dyn(("A", branch), ("B", branch))
        info = {"Demo": {"input": {"required": {"outer": outer}}}}
        combos = {
            "Demo": {
                "outer.inner.same.leaf": ["a", "b"],
                "outer.A.inner.same.leaf": ["a"],
                "outer.B.inner.same.leaf": ["b"],
            }
        }
        for key, count in [("A", 2), ("B", 0)]:
            node = {
                "type": "Demo",
                "widgets_values": [key, "same", "b"],
                "widgets_values_named": {
                    "outer": key,
                    "outer.inner": "same",
                    "outer.inner.leaf": "b",
                },
            }
            findings = check_workflow(Path("t.json"), {"nodes": [node]}, info, combos)
            self.assertEqual([f.input_name for f in findings], ["outer.inner.leaf"] * count)

    def test_promoted_selector_overrides_definition_before_child_lookup(self):
        mode = _dyn(
            ("A", {"required": {"leaf": ["COMBO", {}]}}),
            ("B", {"required": {"leaf": ["COMBO", {}]}}),
        )
        info = {"Demo": {"input": {"required": {"mode": mode}}}}
        combos = {"Demo": {"mode.A.leaf": ["a"], "mode.B.leaf": ["b"]}}
        inner = {"id": 5, "type": "Demo", "widgets_values": ["A", "a"]}
        sub = {"id": "sub", "nodes": [inner]}
        instance = {
            "id": 7,
            "type": "sub",
            "properties": {"proxyWidgets": [["5", "mode.leaf"], ["5", "mode"]]},
        }
        data = {"nodes": [instance], "definitions": {"subgraphs": [sub]}}
        for child, count in [("b", 0), ("a", 1)]:
            instance["widgets_values"] = [child, "B"]
            findings = check_workflow(Path("t.json"), data, info, combos)
            self.assertEqual(
                [(f.node_id, f.input_name) for f in findings], [(7, "5/mode.leaf")] * count
            )

    def test_boolean_is_not_a_numeric_combo_option(self):
        from check_widget_types import combo_value_in_options

        for value in (True, False):
            self.assertFalse(combo_value_in_options(value, [0, 1]))
            self.assertFalse(combo_value_in_options(int(value), [True, False]))
        self.assertTrue(combo_value_in_options(1, [1.0]))
        self.assertTrue(combo_value_in_options(0, ["0"]))

    def test_sibling_primitives_select_the_branch_for_each_restore_form(self):
        mode = _dyn(
            ("A", {"required": {"leaf": ["COMBO", {}]}}),
            ("B", {"required": {"leaf": ["COMBO", {}]}}),
        )
        info = {"Demo": {"input": {"required": {"mode": mode}}}}
        combos = {"Demo": {"mode.A.leaf": ["a"], "mode.B.leaf": ["b"]}}
        target = {
            "id": 5,
            "type": "Demo",
            "widgets_values": ["A", "a"],
            "inputs": [{"name": k, "widget": {"name": k}} for k in ("mode", "mode.leaf")],
        }
        selector = {
            "id": 1,
            "type": "PrimitiveNode",
            "outputs": [{"links": [10]}],
            "widgets_values": ["B"],
            "widgets_values_named": {"value": "A"},
        }
        child = {
            "id": 2,
            "type": "PrimitiveNode",
            "outputs": [{"links": [11]}],
            "widgets_values": ["b"],
            "widgets_values_named": {"value": "a"},
        }
        data = {
            "nodes": [child, target, selector],
            "links": [[10, 1, 0, 5, 0, "COMBO"], [11, 2, 0, 5, 1, "COMBO"]],
        }
        self.assertEqual(check_workflow(Path("t.json"), data, info, combos), [])
        child["widgets_values"] = ["a"]
        findings = check_workflow(Path("t.json"), data, info, combos)
        self.assertEqual(
            [(f.node_id, f.fields, f.expected) for f in findings], [(2, ("widgets_values",), ["b"])]
        )

    def test_primitive_uses_target_instance_selector(self):
        mode = _dyn(
            ("A", {"required": {"leaf": ["COMBO", {}]}}),
            ("B", {"required": {"leaf": ["COMBO", {}]}}),
        )
        info = {"Demo": {"input": {"required": {"mode": mode}}}}
        combos = {"Demo": {"mode.A.leaf": ["a"], "mode.B.leaf": ["b"]}}
        inner = {
            "id": 5,
            "type": "Demo",
            "widgets_values": ["A", "a"],
            "inputs": [{"name": k, "widget": {"name": k}} for k in ("mode", "mode.leaf")],
        }
        sub = {
            "id": "sub",
            "nodes": [inner],
            "inputs": [{"name": "choice", "linkIds": [1]}, {"name": "child", "linkIds": [2]}],
            "links": [[1, -1, 0, 5, 0, "COMBO"], [2, -1, 1, 5, 1, "COMBO"]],
        }
        instance = {"id": 7, "type": "sub", "inputs": [{"name": "child", "link": 10}]}
        primitive = {"id": 34, "type": "PrimitiveNode", "outputs": [{"links": [10]}]}
        data = {
            "nodes": [instance, primitive],
            "links": [[10, 34, 0, 7, 0, "COMBO"]],
            "definitions": {"subgraphs": [sub]},
        }
        instance["widgets_values"] = ["B", "b"]
        for value in ("b", "a"):
            primitive["widgets_values"] = [value]
            primitive["widgets_values_named"] = {"value": value}
            findings = check_workflow(Path("t.json"), data, info, combos)
            self.assertEqual(
                [(f.node_id, f.expected) for f in findings],
                [] if value == "b" else [(34, ["b"])] * 2,
            )
        instance["widgets_values_named"] = {"choice": "A", "child": "a"}
        findings = check_workflow(Path("t.json"), data, info, combos)
        self.assertEqual([(f.fields, f.expected) for f in findings], [(("widgets_values",), ["b"])])

        # A linked selector overrides promoted values only on its own instance.
        selector = {
            "id": 35, "type": "PrimitiveNode", "outputs": [{"links": [11]}],
            "widgets_values": ["A"],
        }
        other = {**instance, "id": 8, "inputs": [{"name": "child", "link": 12}]}
        second = {
            "id": 36, "type": "PrimitiveNode", "outputs": [{"links": [12]}],
            "widgets_values": ["b"],
        }
        instance["inputs"].append({"name": "choice", "link": 11})
        data["nodes"].extend([other, second, selector])
        data["links"].extend([[11, 35, 0, 7, 1, "COMBO"], [12, 36, 0, 8, 0, "COMBO"]])
        self.assertEqual(check_workflow(Path("t.json"), data, info, combos), [])

    def test_promoted_named_and_positional_branches_are_independent(self):
        mode = _dyn(
            ("A", {"required": {"leaf": ["INT", {}]}}),
            ("B", {"required": {"leaf": ["STRING", {}]}}),
        )
        info = {"Demo": {"input": {"required": {"mode": mode}}}}
        inner = {
            "id": 5,
            "type": "Demo",
            "widgets_values": ["A", 1],
            "widgets_values_named": {"mode": "B", "mode.leaf": "ok"},
            "inputs": [{"name": "mode.leaf", "widget": {"name": "mode.leaf"}}],
        }
        sub = {
            "id": "sub",
            "nodes": [inner],
            "inputs": [{"name": "alias", "linkIds": [1]}],
            "links": [[1, -1, 0, 5, 0, "INT"]],
        }
        instance = {
            "id": 7,
            "type": "sub",
            "widgets_values": ["1536"],
            "widgets_values_named": {"alias": "1536"},
        }
        data = {"nodes": [instance], "definitions": {"subgraphs": [sub]}}
        findings = check_workflow(Path("t.json"), data, info)
        self.assertEqual([(f.expected, f.fields) for f in findings], [(1536, ("widgets_values",))])

    def test_promoted_and_primitive_use_driven_combo(self):
        info = {"Demo": {"input": {"required": {"target_resolution": ["COMBO", {}]}}}}
        combos = {"Demo": {"target_resolution": ["alpha", "beta"]}}
        workflow = _instance_workflow(
            {
                "widgets_values": ["gamma"],
                "properties": {"proxyWidgets": [["5", "target_resolution"]]},
            },
            inner_type="Demo",
            definition_value="alpha",
        )
        instance = workflow["nodes"][0]
        instance["inputs"] = [{"name": "target_resolution", "link": 10}]
        workflow["nodes"].append(
            {
                "id": 34,
                "type": "PrimitiveNode",
                "outputs": [{"links": [10]}],
                "widgets_values_named": {"value": "gamma"},
            }
        )
        workflow["links"] = [[10, 34, 0, 29, 0, "COMBO"]]
        findings = check_workflow(Path("t.json"), workflow, info, combos)
        self.assertEqual([(f.node_id, f.value) for f in findings], [(29, "gamma"), (34, "gamma")])

    def test_static_enum_missing_value_is_a_finding(self):
        combos = self._scan(
            {
                "comfy_extras/nodes_mode.py": '''
class ModeNode:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"mode": (["alpha", "beta"],)}}

NODE_CLASS_MAPPINGS = {"ModeNode": ModeNode}
'''
            }
        )
        self.assertEqual(combos["ModeNode"]["mode"], ["alpha", "beta"])
        object_info = {
            "ModeNode": {
                "input": {"required": {"mode": ["COMBO", {"options": ["alpha", "beta"]}]}},
                "input_order": {"required": ["mode"]},
            }
        }
        node = {"id": 1, "type": "ModeNode", "widgets_values": ["gamma"]}
        findings = check_workflow(Path("t.json"), {"nodes": [node]}, object_info, combos)
        slot = [f for f in findings if f.is_slot]
        self.assertTrue(slot)
        self.assertEqual(slot[0].input_name, "mode")
        self.assertEqual(slot[0].value, "gamma")
        self.assertIn("not in the node's static option list", slot[0].reason)

    def test_runtime_combo_missing_from_object_info_is_not_a_static_finding(self):
        combos = self._scan(
            {
                "comfy_extras/nodes_loader.py": '''
import folder_paths

class Loader:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"ckpt_name": (folder_paths.get_filename_list("checkpoints"), {})}}

NODE_CLASS_MAPPINGS = {"Loader": Loader}
'''
            }
        )
        self.assertNotIn("Loader", combos)
        object_info = {
            "Loader": {
                "input": {"required": {"ckpt_name": [["model.safetensors"], {}]}},
                "input_order": {"required": ["ckpt_name"]},
            }
        }
        node = {"id": 1, "type": "Loader", "widgets_values": ["missing.safetensors"]}
        self.assertEqual(check_workflow(Path("t.json"), {"nodes": [node]}, object_info, combos), [])
        # Without --comfyui-dir the membership check stays off.
        self.assertEqual(check_workflow(Path("t.json"), {"nodes": [node]}, object_info), [])

    def test_value_present_in_static_list_passes(self):
        combos = self._scan(
            {
                "comfy_extras/nodes_mode.py": '''
MODES = ["alpha", "beta"]

class ModeNode:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"mode": (MODES,)}}

NODE_CLASS_MAPPINGS = {"ModeNode": ModeNode}
'''
            }
        )
        object_info = {
            "ModeNode": {
                "input": {"required": {"mode": [["alpha", "beta"], {}]}},
                "input_order": {"required": ["mode"]},
            }
        }
        node = {"id": 1, "type": "ModeNode", "widgets_values": ["beta"]}
        self.assertEqual(check_workflow(Path("t.json"), {"nodes": [node]}, object_info, combos), [])

    def test_v3_combo_options_from_module_constant(self):
        combos = self._scan(
            {
                "comfy_api_nodes/nodes_demo.py": '''
RESOLUTIONS = ["480p", "768p"]

class DemoNode:
    @classmethod
    def define_schema(cls):
        return IO.Schema(
            node_id="DemoNode",
            inputs=[
                IO.Combo.Input("resolution", options=RESOLUTIONS, default="768p"),
            ],
        )
'''
            }
        )
        self.assertEqual(combos["DemoNode"]["resolution"], ["480p", "768p"])
        object_info = {
            "DemoNode": {
                "input": {"required": {"resolution": ["COMBO", {"options": ["480p", "768p"]}]}},
                "input_order": {"required": ["resolution"]},
            }
        }
        node = {"id": 3, "type": "DemoNode", "widgets_values": ["1080p"]}
        findings = check_workflow(Path("t.json"), {"nodes": [node]}, object_info, combos)
        self.assertEqual([f.input_name for f in findings if f.is_slot], ["resolution"])

    def test_dynamic_combo_keeps_each_branch_option_list(self):
        combos = self._scan(
            {
                "comfy_extras/nodes_save.py": '''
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
            }
        )
        self.assertIn("8-bit", combos["SaveLike"]["format.bit_depth"])
        self.assertEqual(combos["SaveLike"]["format.png.bit_depth"], ["8-bit", "16-bit"])
        object_info = {
            "SaveLike": {
                "input": {
                    "required": {
                        "format": [
                            "COMFY_DYNAMICCOMBO_V3",
                            {
                                "options": [
                                    {
                                        "key": "png",
                                        "inputs": {
                                            "required": {
                                                "bit_depth": [
                                                    "COMBO",
                                                    {"options": ["8-bit", "16-bit"]},
                                                ],
                                            }
                                        },
                                    },
                                    {
                                        "key": "avif",
                                        "inputs": {
                                            "required": {
                                                "bit_depth": [
                                                    "COMBO",
                                                    {"options": ["auto", "8-bit YUV420"]},
                                                ],
                                            }
                                        },
                                    },
                                ]
                            },
                        ]
                    }
                },
                "input_order": {"required": ["format"]},
            }
        }
        good = {"id": 1, "type": "SaveLike", "widgets_values": ["png", "8-bit"]}
        self.assertEqual(check_workflow(Path("t.json"), {"nodes": [good]}, object_info, combos), [])
        bad = {"id": 2, "type": "SaveLike", "widgets_values": ["png", "12-bit"]}
        findings = check_workflow(Path("t.json"), {"nodes": [bad]}, object_info, combos)
        self.assertEqual([f.input_name for f in findings if f.is_slot], ["format.bit_depth"])

    def test_existing_type_mismatch_behaviour_unchanged(self):
        node = {"id": 1, "type": "CreateVideo", "widgets_values": [30, 8]}
        self.assertEqual(_check([node]), [])
        named = {
            "id": 94,
            "type": "Trellis2UpsampleStage",
            "inputs": [{"name": "shape_latent", "type": "LATENT", "link": 1}],
            "widgets_values": ["1536"],
            "widgets_values_named": {"target_resolution": "1536"},
        }
        self.assertEqual(_pairs(_check([named])), [("target_resolution", 1536)])


if __name__ == "__main__":
    unittest.main()
