#!/usr/bin/env python3
"""Fail when a saved widget value has the wrong JSON type for its node input.

Catches values that *look* right on the canvas but are stored as the wrong JSON
type, e.g. ``"1536"`` (string) or ``true`` for an ``INT`` widget, ``1024`` for a
``STRING``, ``"false"``/``0`` for a ``BOOLEAN``, or ``8`` (number) for a COMBO
whose options are the strings ``"8"``/``"10"``. The frontend restores
``widgets_values`` verbatim, so such a value survives load and save unchanged
and only fails later: the ComfyUI server coerces INT/FLOAT/STRING/BOOLEAN but
rejects a COMBO type mismatch (``value_not_in_list``), and the Comfy agent's
``validate`` (comfy-cli) rejects most of them as ``shape_mismatch`` (PM-2173).

Covered: regular nodes (positional and named values), subgraph instances
(promoted widgets), and frontend ``PrimitiveNode``s (checked against the
widget they drive).

The check reports (1) values that would be valid after a type coercion, and
(2) widget slot/schema drift against the same ``/object_info`` baseline:
missing required widget tails (e.g. Kling seed + control_after_generate),
invalid DynamicCombo branch keys (e.g. Seedream Pro layout on a Lite node),
and non-ignorable extra ``widgets_values`` tails. On ordinary pull requests,
``--blocking-files`` lists the changed workflows that fail the job. Omit
``--blocking-files`` (push to main, manual runs) to fail on coercible type
findings library-wide while slot/schema drift is reported as warnings until the
backlog is cleared. Pass ``--full-scan`` with ``--blocking-files`` to fail
on slot/schema drift in **all** templates while keeping coercible type findings
PR-scoped (opt-in via the ``full-scan`` PR label in CI). Static
``report-comfyui-node-compat.yml`` (``--static-scan``) skips these slot checks
— runtime ``/object_info`` is required. Node types missing from the baseline
(custom nodes) are skipped.

When ``--comfyui-dir`` is set, a static AST scan of that checkout also flags a
regular COMBO value that is not in the node's option list (for example a typo
that is not a type-coercion of a real option). Only fully static lists are
checked: literal lists, module-level constants, and simple expressions of
literals. Runtime-populated lists (``folder_paths.get_filename_list``,
``os.listdir``, comprehensions over runtime data) and custom nodes are skipped.
Omitting ``--comfyui-dir`` keeps the previous behaviour.

Needs a node baseline from a running ComfyUI (``/object_info``):

    python scripts/validate/check_widget_types.py \\
        --object-info http://127.0.0.1:8188/object_info templates blueprints
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
import urllib.request
from collections.abc import Iterator
from dataclasses import dataclass, replace
from itertools import chain
from pathlib import Path
from typing import Any

_lib_dir = Path(__file__).resolve().parent.parent / "lib"
if str(_lib_dir) not in sys.path:
    sys.path.insert(0, str(_lib_dir))

_compat_dir = Path(__file__).resolve().parent.parent / "comfyui_node_compat"
if str(_compat_dir) not in sys.path:
    sys.path.insert(0, str(_compat_dir))

from locale_index_files import TEMPLATES_NON_WORKFLOW_FILES  # noqa: E402
from static_registry import lookup_static_combo_options  # noqa: E402

NUMERIC_STRING_RE = re.compile(r"^\s*[-+]?(\d+(\.\d*)?|\.\d+)([eE][-+]?\d+)?\s*$")
INTEGER_STRING_RE = re.compile(r"^\s*[-+]?\d+\s*$")

# Input types the frontend renders as a widget, i.e. that own a slot in a
# positional ``widgets_values``: ComfyWidgets in src/scripts/widgets.ts plus the
# types core extensions register through getCustomWidgets. Any other type is a
# socket and owns no slot.
WIDGET_TYPES = frozenset(
    {
        "INT",
        "FLOAT",
        "BOOLEAN",
        "STRING",
        "MARKDOWN",
        "COMBO",
        "COLOR",
        "IMAGECOMPARE",
        "BOUNDING_BOX",
        "CHART",
        "GALLERIA",
        "PAINTER",
        "COMPOSITOR",
        "TEXTAREA",
        "CURVE",
        "RANGE",
        "VIDEO_EDIT",
        "RESOLUTION_PREVIEW",
        "BOUNDING_BOXES",
        "LIGHT_INFO_PREVIEW",
        "COLORS",
        "CAMERA_ANGLE_VIEW",
        "CAMERA_INFO_STATE",
        "COMFY_BRANCH_INPUT_NAMES",
        "COMFY_BRANCH_SELECTOR",
        "LOAD_3D",
        "LOAD_3D_ADVANCED",
        "PREVIEW_3D",
        "AUDIO_UI",
        "AUDIOUPLOAD",
        "AUDIO_RECORD",
        "WEBCAM",
    }
)
DYNAMIC_COMBO = "COMFY_DYNAMICCOMBO_V3"
DYNAMIC_GROUP = "COMFY_DYNAMICGROUP_V3"
CONTROL_VALUES = frozenset({"fixed", "increment", "increment-wrap", "decrement", "randomize"})
UPLOAD_FLAGS = ("image_upload", "video_upload", "audio_upload")
UPLOAD_VALUES = frozenset({"image", "video", "audio"})
# Buttons load3d.ts adds right before a LOAD_3D widget; their values are saved.
LOAD_3D_BUTTON_VALUES = frozenset({"upload3dmodel", "uploadExtraResources", "clear"})
PRIMITIVE_NODE = "PrimitiveNode"
# Widget types the frontend creates with ``serialize = false``: a workflow it saves
# has no slot for them, so a missing one is not drift (useImageCompareWidget.ts).
UNSERIALIZED_WIDGET_TYPES = frozenset({"IMAGECOMPARE"})
# Nodes the frontend gives UI-only widgets (text preview, audio player, 3D viewer)
# that older frontends saved as null or "" after the input widgets.
UI_ONLY_WIDGET_NODES = frozenset(
    {
        "PreviewAny",
        "LoadAudio",
        "RecordAudio",
        "SaveAudio",
        "SaveAudioMP3",
        "SaveAudioOpus",
        "SaveAudioAdvanced",
        "PreviewAudio",
        "SaveGLB",
        "Preview3D",
    }
)


@dataclass(frozen=True)
class Finding:
    path: str
    scope: str
    node_id: Any
    node_type: str
    input_name: str
    value: Any
    expected: Any
    reason: str
    fields: tuple[str, ...]
    # "slot" = schema/layout drift (#1387-class; PR-scoped via --blocking-files by default).
    # "coercion" = coercible JSON type mismatch (PR-scoped via --blocking-files).
    kind: str = "coercion"

    def format(self) -> str:
        where = f"node {self.node_id}" + (f" ({self.scope})" if self.scope else "")
        return (
            f"{self.path}: {where} `{self.node_type}`.{self.input_name} = {self.value!r} "
            f"in {' and '.join(self.fields)} — {self.reason}; store it as {self.expected!r}"
        )

    @property
    def is_slot(self) -> bool:
        return self.kind == "slot"


def load_object_info(source: str) -> dict[str, Any]:
    if source.startswith(("http://", "https://")):
        with urllib.request.urlopen(source, timeout=120) as response:
            return json.loads(response.read().decode("utf-8"))
    return json.loads(Path(source).read_text(encoding="utf-8"))


def _meta(spec: Any) -> dict[str, Any]:
    if isinstance(spec, list) and len(spec) > 1 and isinstance(spec[1], dict):
        return spec[1]
    return {}


def _widget_type(spec: Any) -> Any:
    head = spec[0] if isinstance(spec, list) and spec else spec
    if isinstance(head, list):
        return "COMBO"
    return _meta(spec).get("widgetType") or head


def _ordered_inputs(inputs_def: Any, order: Any = None) -> list[tuple[str, Any]]:
    """``(name, spec)`` for the required then optional inputs, in ``input_order``
    when given. ``hidden`` inputs never render, so they are left out."""
    items: list[tuple[str, Any]] = []
    if not isinstance(inputs_def, dict):
        return items
    for group in ("required", "optional"):
        section = inputs_def.get(group)
        if not isinstance(section, dict):
            continue
        names = (order or {}).get(group) if isinstance(order, dict) else None
        items.extend((n, section[n]) for n in (names or section) if n in section)
    return items


def _selected_branch(spec: Any, key: Any) -> Any:
    for option in _meta(spec).get("options") or []:
        if isinstance(option, dict) and str(option.get("key")) == str(key):
            return option.get("inputs")
    return None


def _is_widget(spec: Any) -> bool:
    widget_type = _widget_type(spec)
    return (widget_type in WIDGET_TYPES or widget_type == DYNAMIC_COMBO) and not _meta(spec).get(
        "forceInput"
    )


def _walk_positional(
    items: list[tuple[str, Any]],
    values: list[Any],
    index: int,
    prefix: str,
    out: dict[str, tuple[Any, Any]],
    controls_present: dict[str, bool] | None = None,
) -> int:
    for name, spec in items:
        if index >= len(values):
            break
        full = prefix + name
        widget_type = _widget_type(spec)
        meta = _meta(spec)
        if widget_type == DYNAMIC_COMBO:
            out[full] = (values[index], spec)
            branch = _selected_branch(spec, values[index])
            index = _walk_positional(
                _ordered_inputs(branch), values, index + 1, full + ".", out, controls_present
            )
            continue
        # DynamicGroup: count byte first, then rows × template fields, mirroring
        # the named keys <group>, <group>.<i>.<field>. Not a WIDGET_TYPES entry
        # and must not be treated as forceInput / skipped as a socket.
        if widget_type == DYNAMIC_GROUP:
            fields = _ordered_inputs(meta.get("template"))
            max_rows = meta.get("max", 20)
            if not isinstance(max_rows, int) or isinstance(max_rows, bool):
                max_rows = 20
            n = values[index]
            # bool is not an int here (isinstance(True, int) is True in Python).
            if (
                type(n) is int
                and 0 <= n <= max_rows
                and index + 1 + n * len(fields) <= len(values)
            ):
                out[full] = (n, spec)
                index += 1
                for i in range(n):
                    for field_name, field_spec in fields:
                        out[f"{full}.{i}.{field_name}"] = (values[index], field_spec)
                        index += 1
            continue
        if not _is_widget(spec):
            continue
        if widget_type in ("LOAD_3D", "LOAD_3D_ADVANCED"):
            while (
                index < len(values)
                and isinstance(values[index], str)
                and values[index] in LOAD_3D_BUTTON_VALUES
            ):
                index += 1
            if index >= len(values):
                break
        out[full] = (values[index], spec)
        index += 1
        if widget_type == "INT" and "control_after_generate" not in meta:
            # useIntWidget matches the full input name, and a dynamic-combo branch
            # input is named `<combo>.seed`, so only a top-level seed gets one.
            has_control = not prefix and name in ("seed", "noise_seed")
        else:
            has_control = bool(meta.get("control_after_generate"))
        if has_control and controls_present is not None:
            controls_present[full] = False
        following = values[index] if index < len(values) else None
        if isinstance(following, str) and following in CONTROL_VALUES:
            if has_control:
                index += 1
                if controls_present is not None:
                    controls_present[full] = True
                # A COMBO's value control also gets a control_filter_list widget.
                if widget_type == "COMBO" and index < len(values):
                    index += 1
        following = values[index] if index < len(values) else None
        if isinstance(following, str) and following in UPLOAD_VALUES:
            if any(meta.get(flag) for flag in UPLOAD_FLAGS):
                index += 1
    return index


def positional_widgets(node: dict[str, Any], node_def: dict[str, Any]) -> dict[str, Any]:
    """``{input_name: (value, spec)}`` for a list ``widgets_values``, assigned the
    way the frontend creates widgets: one slot per widget-backed input in
    ``input_order`` (linked ones included), the selected dynamic-combo branch
    inlined after its combo at any depth, plus the frontend-only seed control
    and upload slots. Branch children are parent-qualified (``model.fps``)."""
    values = node.get("widgets_values")
    out: dict[str, tuple[Any, Any]] = {}
    if isinstance(values, list):
        items = _ordered_inputs(node_def.get("input"), node_def.get("input_order"))
        _walk_positional(items, values, 0, "", out)
    return out


def named_input_spec(node_def: dict[str, Any], input_name: str, values: dict[str, Any]) -> Any:
    """The spec a ``widgets_values_named`` key addresses, following the selected
    dynamic-combo branch for a dotted key (``model.duration``)."""
    items = dict(_ordered_inputs(node_def.get("input")))
    parts = input_name.split(".")
    for depth, part in enumerate(parts):
        spec = items.get(part)
        if spec is None or depth == len(parts) - 1:
            return spec
        branch = _selected_branch(spec, values.get(".".join(parts[: depth + 1])))
        items = dict(_ordered_inputs(branch))
    return None


def coerced_value(value: Any, spec: Any) -> tuple[Any, str] | None:
    """``(fixed_value, reason)`` when ``value`` is the wrong JSON type for
    ``spec`` but a type coercion makes it valid, else ``None``."""
    if not isinstance(spec, list) or not spec:
        return None
    widget_type = _widget_type(spec)
    meta = _meta(spec)

    if isinstance(value, bool):
        if widget_type == "INT":
            return int(value), "boolean in an INT widget"
        if widget_type == "FLOAT":
            return float(value), "boolean in a FLOAT widget"
        return None

    if widget_type in ("INT", "FLOAT") and isinstance(value, str):
        if INTEGER_STRING_RE.match(value):
            article = "an" if widget_type == "INT" else "a"
            return int(value), f"numeric string in {article} {widget_type} widget"
        if not NUMERIC_STRING_RE.match(value):
            return None
        number = float(value)
        if not math.isfinite(number):
            return None
        if widget_type == "INT":
            if number != int(number):
                return None
            return int(number), "numeric string in an INT widget"
        return number, "numeric string in a FLOAT widget"

    if widget_type == "BOOLEAN":
        if isinstance(value, str) and value.strip().lower() in ("true", "false"):
            return value.strip().lower() == "true", "string in a BOOLEAN widget"
        if type(value) is int and value in (0, 1):
            return bool(value), "number in a BOOLEAN widget"
        return None

    if widget_type == "STRING":
        if type(value) in (int, float):
            return str(value), "number in a STRING widget"
        return None

    if widget_type == DYNAMIC_COMBO:
        options = [o.get("key") for o in meta.get("options") or [] if isinstance(o, dict)]
    elif widget_type == "COMBO" and not meta.get("multiselect"):
        head = spec[0]
        options = head if isinstance(head, list) else meta.get("options")
    else:
        return None
    if not isinstance(options, list) or not options:
        return None
    if not isinstance(value, (str, int, float)) or value in options:
        return None
    for option in options:
        if isinstance(option, bool) or not isinstance(option, (str, int, float)):
            continue
        if type(option) is type(value):
            continue
        integral = isinstance(value, float) and value.is_integer()
        if str(option) == str(value) or (integral and str(option) == str(int(value))):
            return option, (
                f"{type(value).__name__} in a COMBO whose options are {type(option).__name__}s"
            )
    return None


def combo_value_in_options(value: Any, options: list[Any]) -> bool:
    """True when ``value`` is an allowed COMBO option.

    Exact membership wins. A number matches a numeric-string option (and the
    reverse) only through that numeric-string form; a plain string must match
    an option exactly.
    """
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return False
    for option in options:
        if isinstance(option, bool) or not isinstance(option, (str, int, float)):
            continue
        if option == value:
            return True
        value_integral = isinstance(value, float) and value.is_integer()
        option_integral = isinstance(option, float) and option.is_integer()
        value_keys = {str(value)}
        option_keys = {str(option)}
        if value_integral:
            value_keys.add(str(int(value)))
        if option_integral:
            option_keys.add(str(int(option)))
        if isinstance(value, str) and not NUMERIC_STRING_RE.match(value):
            continue
        if isinstance(option, str) and not NUMERIC_STRING_RE.match(option):
            continue
        if value_keys & option_keys:
            return True
    return False


def _preview_options(options: list[Any], limit: int = 8) -> list[Any]:
    return list(options[:limit])


@dataclass
class WidgetTarget:
    """Keep the core widget identity even when the serialized key is an alias."""

    node_type: str
    name: str
    spec: Any
    values: dict[str, Any]
    inner: dict[str, Any]
    # Subgraph instance nodes traversed to reach ``inner``. Two instances of the
    # same nested subgraph definition share the inner node dict but not selections.
    instance_path: tuple[str, ...] = ()


def static_combo_membership_findings(
    path: Path,
    scope: str,
    node: dict[str, Any],
    node_type: str,
    widgets: dict[str, tuple[Any, Any]],
    fields: tuple[str, ...],
    static_combos: dict[str, dict[str, list[Any]]] | None,
) -> list[Finding]:
    if not static_combos:
        return []
    findings: list[Finding] = []
    values = {k: v for k, (v, _) in widgets.items()}
    for input_name, (value, spec) in widgets.items():
        target_type, name, selections = node_type, input_name, values
        if isinstance(spec, WidgetTarget):
            target_type, name, selections, spec = spec.node_type, spec.name, spec.values, spec.spec
        if _widget_type(spec) != "COMBO" or _meta(spec).get("multiselect"):
            continue
        options = lookup_static_combo_options(static_combos.get(target_type), name, selections)
        if not options:
            continue
        if value is None or value == "":
            continue
        if combo_value_in_options(value, options):
            continue
        # Type-coercion mismatches (8 vs "8") stay with coerced_value.
        if coerced_value(value, spec) is not None:
            continue
        preview = _preview_options(options)
        findings.append(
            Finding(
                path=str(path),
                scope=scope,
                node_id=node.get("id"),
                node_type=node_type,
                input_name=input_name,
                value=value,
                expected=preview,
                reason=(
                    f"value is not in the node's static option list "
                    f"(allowed includes {preview!r})"
                ),
                fields=fields,
                kind="slot",
            )
        )
    return findings


def _subgraph_links(subgraph: dict[str, Any]) -> dict[Any, tuple[Any, Any]]:
    """``{link_id: (target_node_id, target_slot)}`` for both link encodings."""
    links: dict[Any, tuple[Any, Any]] = {}
    for link in subgraph.get("links") or []:
        if isinstance(link, dict):
            links[link.get("id")] = (link.get("target_id"), link.get("target_slot"))
        elif isinstance(link, list) and len(link) >= 5:
            links[link[0]] = (link[3], link[4])
    return links


def _inner_widget_spec(
    inner: dict[str, Any],
    widget_name: Any,
    object_info: dict[str, Any],
    instance_path: tuple[str, ...] = (),
) -> WidgetTarget | None:
    node_def = object_info.get(inner.get("type"))
    if not isinstance(node_def, dict) or not isinstance(widget_name, str):
        return None
    mapped = positional_widgets(inner, node_def)
    values = {k: v for k, (v, _) in mapped.items()}
    named = inner.get("widgets_values_named")
    if isinstance(named, dict):
        values = {**named, **values}
    spec = named_input_spec(node_def, widget_name, values)
    if spec is None and widget_name in mapped:
        spec = mapped[widget_name][1]
    if spec is None:
        # A promoted selector can introduce a child absent from the default branch.
        root = widget_name.partition(".")[0]
        spec = named_input_spec(node_def, root, values)
        if _widget_type(spec) != DYNAMIC_COMBO:
            return None
    return WidgetTarget(inner["type"], widget_name, spec, values, inner, instance_path)


def _resolve_targets(
    field: str,
    widgets: dict[str, tuple[Any, WidgetTarget]],
    object_info: dict[str, Any],
    promoted: dict[str, tuple[Any, WidgetTarget]] | None = None,
) -> dict[str, tuple[Any, WidgetTarget]]:
    """Apply all promoted values to their target names before resolving any child."""
    contexts: dict[tuple[int, tuple[str, ...]], dict[str, Any]] = {}
    for value, target in chain((promoted or {}).values(), widgets.values()):
        key = (id(target.inner), target.instance_path)
        if key not in contexts:
            values = target.values.copy()
            named = target.inner.get("widgets_values_named")
            if field == "widgets_values_named" and isinstance(named, dict):
                values.update(named)
            contexts[key] = values
        contexts[key][target.name] = value

    resolved = {}
    for alias, (value, target) in widgets.items():
        values = contexts[(id(target.inner), target.instance_path)]
        spec = named_input_spec(object_info[target.node_type], target.name, values)
        if spec is None and "." not in target.name:
            spec = target.spec
        if spec is not None and _is_widget(spec):
            resolved[alias] = (value, replace(target, spec=spec, values=values))
    return resolved


def _subgraph_input_targets(subgraph: dict[str, Any], input_name: str) -> list[tuple[Any, Any]]:
    """``(inner_node, inner_input)`` pairs a subgraph input is linked to."""
    entry = next(
        (
            i
            for i in subgraph.get("inputs") or []
            if isinstance(i, dict) and i.get("name") == input_name
        ),
        None,
    )
    links = _subgraph_links(subgraph)
    nodes = {n.get("id"): n for n in subgraph.get("nodes") or [] if isinstance(n, dict)}
    targets = []
    for link_id in (entry or {}).get("linkIds") or []:
        target_id, target_slot = links.get(link_id, (None, None))
        inner = nodes.get(target_id)
        inner_inputs = (inner or {}).get("inputs") or []
        if isinstance(target_slot, int) and 0 <= target_slot < len(inner_inputs):
            if isinstance(inner_inputs[target_slot], dict):
                targets.append((inner, inner_inputs[target_slot]))
    return targets


def subgraph_input_spec(
    subgraph: dict[str, Any],
    input_name: str,
    subgraphs: dict[str, dict[str, Any]],
    object_info: dict[str, Any],
    seen: frozenset[str] = frozenset(),
    instance_path: tuple[str, ...] = (),
) -> WidgetTarget | None:
    """The widget spec a subgraph input is promoted from: follow its links to an
    inner node's widget input, recursing into nested subgraphs. ``None`` when it
    cannot be resolved (socket-only, or an inner node missing from the baseline)."""
    for inner, target in _subgraph_input_targets(subgraph, input_name):
        inner_type = inner.get("type")
        if inner_type in subgraphs:
            if inner_type in seen:
                continue
            spec = subgraph_input_spec(
                subgraphs[inner_type],
                target.get("name"),
                subgraphs,
                object_info,
                seen | {inner_type},
                instance_path + (str(inner.get("id")),),
            )
        else:
            widget_name = (target.get("widget") or {}).get("name") or target.get("name")
            spec = _inner_widget_spec(inner, widget_name, object_info, instance_path)
        if spec is not None and _is_widget(spec.spec):
            return spec
    return None


def _instance_slots(
    subgraph: dict[str, Any],
    subgraphs: dict[str, dict[str, Any]],
    object_info: dict[str, Any],
    proxy_widgets: Any,
) -> list[tuple[str, Any]]:
    """``(name, spec)`` per slot of an instance's positional ``widgets_values``.

    ``properties.proxyWidgets`` lists the promoted widgets in order when present:
    ``["-1", name]`` is a subgraph input, ``[node_id, widget]`` an interior widget.
    Otherwise there is one slot per subgraph input that is linked to an inner
    widget input (the frontend marks those with ``widget``). ``spec`` is ``None``
    for a slot the baseline cannot resolve; the slot is kept so later values stay
    aligned."""
    seen = frozenset({str(subgraph.get("id"))})
    if isinstance(proxy_widgets, list) and proxy_widgets:
        nodes = {str(n.get("id")): n for n in subgraph.get("nodes") or [] if isinstance(n, dict)}
        slots = []
        for entry in proxy_widgets:
            # [source_node_id, widget_name] or, since the promotion migration,
            # [source_node_id, widget_name, disambiguating_source_node_id].
            if not (isinstance(entry, list) and len(entry) in (2, 3)):
                slots.append(("", None))
            elif str(entry[0]) == "-1":
                name = str(entry[1])
                slots.append(
                    (name, subgraph_input_spec(subgraph, name, subgraphs, object_info, seen))
                )
            else:
                inner = nodes.get(str(entry[0]))
                inner_type = (inner or {}).get("type")
                if inner_type in subgraphs and inner_type not in seen:
                    spec = subgraph_input_spec(
                        subgraphs[inner_type],
                        str(entry[1]),
                        subgraphs,
                        object_info,
                        seen | {inner_type},
                        (str(entry[0]),),
                    )
                else:
                    spec = _inner_widget_spec(inner, entry[1], object_info) if inner else None
                slots.append((f"{entry[0]}/{entry[1]}", spec))
        return slots
    slots = []
    for entry in subgraph.get("inputs") or []:
        name = entry.get("name") if isinstance(entry, dict) else None
        if not isinstance(name, str):
            continue
        if any(t.get("widget") for _, t in _subgraph_input_targets(subgraph, name)):
            slots.append((name, subgraph_input_spec(subgraph, name, subgraphs, object_info, seen)))
    return slots


def instance_widgets(
    node: dict[str, Any],
    subgraph: dict[str, Any],
    subgraphs: dict[str, dict[str, Any]],
    object_info: dict[str, Any],
) -> list[tuple[str, dict[str, tuple[Any, Any]]]]:
    """Both serialized forms of a subgraph instance's promoted widgets. On load
    the frontend writes them into the inner widgets, so a bad value on the
    instance overrides a correctly typed one in the definition."""
    forms: list[tuple[str, dict[str, tuple[Any, Any]]]] = []
    values = node.get("widgets_values")
    if isinstance(values, list) and values:
        proxy = (node.get("properties") or {}).get("proxyWidgets")
        slots = _instance_slots(subgraph, subgraphs, object_info, proxy)
        forms.append(
            (
                "widgets_values",
                {name: (v, spec) for (name, spec), v in zip(slots, values) if spec is not None},
            )
        )
    named = node.get("widgets_values_named")
    if isinstance(named, dict):
        seen = frozenset({str(subgraph.get("id"))})
        specs = {k: subgraph_input_spec(subgraph, k, subgraphs, object_info, seen) for k in named}
        forms.append(
            (
                "widgets_values_named",
                {k: (v, specs[k]) for k, v in named.items() if specs[k] is not None},
            )
        )
    return forms


def iter_graphs(data: Any) -> list[tuple[str, dict[str, Any]]]:
    """``(scope, graph)`` for the top-level graph and every subgraph definition."""
    if not isinstance(data, dict):
        return []
    graphs = [("", data)]
    definitions = data.get("definitions")
    subgraphs = definitions.get("subgraphs") if isinstance(definitions, dict) else None
    for subgraph in subgraphs or []:
        if isinstance(subgraph, dict):
            graphs.append((f"subgraph {subgraph.get('id', 'unknown')}", subgraph))
    return graphs


def primitive_targets(
    node: dict[str, Any], graph: dict[str, Any]
) -> Iterator[tuple[dict[str, Any], dict[str, Any]]]:
    """Resolve direct links in the current graph, including subgraph-local IDs."""
    links = _subgraph_links(graph)
    nodes = {n.get("id"): n for n in graph.get("nodes") or [] if isinstance(n, dict)}
    for output in node.get("outputs") or []:
        for link_id in (output or {}).get("links") or []:
            target_id, target_slot = links.get(link_id, (None, None))
            target = nodes.get(target_id)
            inputs = (target or {}).get("inputs") or []
            if isinstance(target_slot, int) and 0 <= target_slot < len(inputs):
                if isinstance(inputs[target_slot], dict):
                    yield target, inputs[target_slot]


def _primitive_values(node: dict[str, Any]) -> dict[str, Any]:
    values = node.get("widgets_values")
    named = node.get("widgets_values_named")
    forms = {}
    if isinstance(values, list) and values:
        forms["widgets_values"] = values[0]
    if isinstance(named, dict) and "value" in named:
        forms["widgets_values_named"] = named["value"]
    return forms


PrimitiveOverrides = dict[int, dict[str, dict[str, Any]]]


def primitive_overrides(graph: dict[str, Any]) -> PrimitiveOverrides:
    """Group all linked controls by target instance, restore form and widget name."""
    driven: PrimitiveOverrides = {}
    for node in graph.get("nodes") or []:
        if not isinstance(node, dict) or node.get("type") != PRIMITIVE_NODE:
            continue
        values = _primitive_values(node)
        if not values:
            continue
        # A primitive with just one representation supplies both restore paths.
        fallback = next(iter(values.values()))
        for target, slot in primitive_targets(node, graph):
            name = (slot.get("widget") or {}).get("name") or slot.get("name")
            if not isinstance(name, str):
                continue
            forms = driven.setdefault(id(target), {})
            for field in ("widgets_values", "widgets_values_named"):
                forms.setdefault(field, {})[name] = values.get(field, fallback)
    return driven


def primitive_widgets(
    node: dict[str, Any],
    graph: dict[str, Any],
    driven: PrimitiveOverrides,
    subgraphs: dict[str, dict[str, Any]],
    object_info: dict[str, Any],
) -> list[tuple[str, dict[str, tuple[Any, Any]]]]:
    """A frontend ``PrimitiveNode``'s value, keyed by the widget it drives.

    It is not in ``/object_info``: its value (``widgets_values[0]``, or
    ``widgets_values_named["value"]``) is copied into every widget input its
    output links to, so it is checked against the first linked target whose spec
    resolves (a node widget or a subgraph instance input)."""
    candidates = _primitive_values(node)
    if not candidates:
        return []
    for target, target_input in primitive_targets(node, graph):
        target_id = target.get("id")
        widget_name = (target_input.get("widget") or {}).get("name") or target_input.get("name")
        subgraph = subgraphs.get(target.get("type"))
        if subgraph is not None:
            spec = subgraph_input_spec(subgraph, target_input.get("name"), subgraphs, object_info)
        else:
            spec = _inner_widget_spec(target, widget_name, object_info)
        if spec is not None and _is_widget(spec.spec):
            key = f"value (drives {target_id}.{widget_name})"
            promoted = (
                dict(instance_widgets(target, subgraph, subgraphs, object_info))
                if subgraph is not None
                else {}
            )
            # Prefer the matching serialization. A primitive may store both forms
            # even when its target has only one. Apply the driven value last.
            fallback = next(iter(promoted.values()), {})
            forms = []
            for field, value in candidates.items():
                context = promoted.get(field, fallback).copy()
                for name, selection in driven.get(id(target), {}).get(field, {}).items():
                    if name == widget_name:
                        continue
                    sibling = (
                        subgraph_input_spec(subgraph, name, subgraphs, object_info)
                        if subgraph is not None
                        else _inner_widget_spec(target, name, object_info)
                    )
                    if sibling is not None:
                        context[name] = (selection, sibling)
                widgets = _resolve_targets(field, {key: (value, spec)}, object_info, context)
                forms.append((field, widgets))
            return forms
    return []


def iter_workflow_files(paths: list[Path]) -> list[Path]:
    files: list[Path] = []
    for path in paths:
        if not path.exists():
            raise SystemExit(f"::error::workflow path not found: {path}")
        candidates = sorted(path.glob("*.json")) if path.is_dir() else [path]
        files.extend(p for p in candidates if p.name not in TEMPLATES_NON_WORKFLOW_FILES)
    return files


def _linked_input_names(node: dict[str, Any]) -> set[str]:
    names: set[str] = set()
    for item in node.get("inputs") or []:
        if isinstance(item, dict) and item.get("link") is not None and item.get("name"):
            names.add(str(item["name"]))
    return names


def _is_ignorable_tail(value: Any, node_type: str = "") -> bool:
    # None and "" are what older frontends saved for UI-only widgets (PreviewAny's
    # text preview, the audio player, the 3D viewer). The frontend restores only
    # its serializable widgets, in order, so an empty value past them is never read.
    if (value is None or value == "") and node_type in UI_ONLY_WIDGET_NODES:
        return True
    # PreviewAny's Markdown/Plain text toggle (textPreviewWidgets.ts) is UI-only too.
    if node_type == "PreviewAny" and isinstance(value, bool):
        return True
    return isinstance(value, str) and (
        value in CONTROL_VALUES or value in UPLOAD_VALUES or value in LOAD_3D_BUTTON_VALUES
    )


def _is_legacy_bounding_box_fields(mapped: dict[str, tuple[Any, Any]], tail: list[Any]) -> bool:
    """Older frontends saved the x/y/width/height number widgets drawn under a
    BOUNDING_BOX right after it; the current one marks them unserialized."""
    if len(tail) != 4 or not mapped:
        return False
    _, last_spec = list(mapped.values())[-1]
    return _widget_type(last_spec) == "BOUNDING_BOX" and all(
        type(item) in (int, float) for item in tail
    )


def _is_custom_combo_tail(tail: list[Any], node_type: str) -> bool:
    """CustomCombo (customWidgets.ts) adds a hidden ``index`` widget and one text
    widget per option after ``choice``; the last option widget is always empty."""
    return (
        node_type == "CustomCombo"
        and len(tail) >= 2
        and type(tail[0]) is int
        and all(isinstance(item, str) for item in tail[1:])
        and tail[-1] == ""
    )


def _missing_required_widget_findings(
    path: Path,
    scope: str,
    node: dict[str, Any],
    node_type: str,
    node_def: dict[str, Any],
    linked: set[str],
    present_keys: set[str],
    fields: tuple[str, ...],
) -> list[Finding]:
    findings: list[Finding] = []
    required = (node_def.get("input") or {}).get("required") or {}
    if not isinstance(required, dict):
        return findings
    for name, spec in required.items():
        if name in linked or not _is_widget(spec):
            continue
        if _widget_type(spec) in UNSERIALIZED_WIDGET_TYPES:
            continue
        if name in present_keys or any(key.startswith(f"{name}.") for key in present_keys):
            continue
        findings.append(
            Finding(
                path=str(path),
                scope=scope,
                node_id=node.get("id"),
                node_type=node_type,
                input_name=name,
                value=None,
                expected="required widget slot present in widgets_values",
                reason=(
                    "widget_slot_mismatch — required widget missing from widgets_values "
                    "(e.g. omitted seed / control_after_generate tail)"
                ),
                fields=fields,
                kind="slot",
            )
        )
    return findings


def slot_schema_findings(
    path: Path,
    scope: str,
    node: dict[str, Any],
    node_type: str,
    node_def: dict[str, Any],
) -> list[Finding]:
    """Fail on widget_slot_mismatch / invalid DynamicCombo keys (#1387-class drift).

    Uses the same positional walker as the coercible-type check so CI that already
    starts ComfyUI for PM-2173 also blocks Seedream Lite↔Pro and Kling missing-seed
    patterns without a separate workflow step.
    """
    values = node.get("widgets_values")
    if not isinstance(values, list):
        return []
    items = _ordered_inputs(node_def.get("input"), node_def.get("input_order"))
    if not items:
        return []
    mapped: dict[str, tuple[Any, Any]] = {}
    controls_present: dict[str, bool] = {}
    consumed = _walk_positional(items, values, 0, "", mapped, controls_present)
    findings: list[Finding] = []
    linked = _linked_input_names(node)

    for input_name, present in controls_present.items():
        if present:
            continue
        findings.append(
            Finding(
                path=str(path),
                scope=scope,
                node_id=node.get("id"),
                node_type=node_type,
                input_name=f"{input_name}.control_after_generate",
                value=None,
                expected="control_after_generate string after seed/control widget",
                reason=(
                    "widget_slot_mismatch — required widget missing from widgets_values "
                    "(e.g. omitted seed / control_after_generate tail)"
                ),
                fields=("widgets_values",),
                kind="slot",
            )
        )

    for input_name, (value, spec) in mapped.items():
        if _widget_type(spec) != DYNAMIC_COMBO:
            continue
        if _selected_branch(spec, value) is not None:
            continue
        findings.append(
            Finding(
                path=str(path),
                scope=scope,
                node_id=node.get("id"),
                node_type=node_type,
                input_name=input_name,
                value=value,
                expected="<valid DynamicCombo branch key>",
                reason=(
                    "invalid_combo_value / widget schema drift — DynamicCombo key is not "
                    "in current /object_info (e.g. Pro branch value on a Lite node)"
                ),
                fields=("widgets_values",),
                kind="slot",
            )
        )

    if consumed < len(values):
        tail = values[consumed:]
        if _is_legacy_bounding_box_fields(mapped, tail) or _is_custom_combo_tail(tail, node_type):
            tail = []
        if tail and not all(_is_ignorable_tail(item, node_type) for item in tail):
            findings.append(
                Finding(
                    path=str(path),
                    scope=scope,
                    node_id=node.get("id"),
                    node_type=node_type,
                    input_name="widgets_values",
                    value=tail,
                    expected=f"{consumed} schema-consumed slot(s)",
                    reason=(
                        f"widget_slot_mismatch — widgets_values has {len(values)} slot(s) but "
                        f"schema walk consumed {consumed} (extra tail not ignorable)"
                    ),
                    fields=("widgets_values",),
                    kind="slot",
                )
            )

    findings.extend(
        _missing_required_widget_findings(
            path,
            scope,
            node,
            node_type,
            node_def,
            linked,
            set(mapped.keys()),
            ("widgets_values",),
        )
    )
    return findings


def check_workflow(
    path: Path,
    data: Any,
    object_info: dict[str, Any],
    static_combos: dict[str, dict[str, list[Any]]] | None = None,
) -> list[Finding]:
    """Check BOTH serialized forms of every node: the frontend restores the
    positional ``widgets_values`` by default and the named map when
    ``Comfy.Workflow.NamedValuesRestore`` is on, so either can be the one loaded."""
    findings: list[Finding] = []
    definitions = data.get("definitions") if isinstance(data, dict) else None
    subgraphs = {
        str(sg.get("id")): sg
        for sg in (definitions.get("subgraphs") if isinstance(definitions, dict) else None) or []
        if isinstance(sg, dict)
    }
    graphs = iter_graphs(data)
    driven = {id(graph): primitive_overrides(graph) for _, graph in graphs}
    nodes = [
        (node, scope, graph)
        for scope, graph in graphs
        for node in graph.get("nodes") or []
        if isinstance(node, dict)
    ]
    for node, scope, graph in nodes:
        node_type = node.get("type")
        if not isinstance(node_type, str):
            continue
        node_def = object_info.get(node_type)
        if node_type == PRIMITIVE_NODE and not isinstance(node_def, dict):
            forms = primitive_widgets(node, graph, driven[id(graph)], subgraphs, object_info)
        elif node_type in subgraphs:
            forms = instance_widgets(node, subgraphs[node_type], subgraphs, object_info)
        elif isinstance(node_def, dict):
            findings.extend(slot_schema_findings(path, scope, node, node_type, node_def))
            forms = [("widgets_values", positional_widgets(node, node_def))]
            named = node.get("widgets_values_named")
            if isinstance(named, dict):
                # Named-only nodes skip positional slot_schema_findings (needs widgets_values list).
                linked = _linked_input_names(node)
                if not isinstance(node.get("widgets_values"), list):
                    findings.extend(
                        _missing_required_widget_findings(
                            path,
                            scope,
                            node,
                            node_type,
                            node_def,
                            linked,
                            set(named.keys()),
                            ("widgets_values_named",),
                        )
                    )
                for key, value in named.items():
                    spec = named_input_spec(node_def, key, named)
                    if (
                        _widget_type(spec) != DYNAMIC_COMBO
                        or _selected_branch(spec, value) is not None
                    ):
                        continue
                    findings.append(
                        Finding(
                            path=str(path),
                            scope=scope,
                            node_id=node.get("id"),
                            node_type=node_type,
                            input_name=key,
                            value=value,
                            expected="<valid DynamicCombo branch key>",
                            reason=(
                                "invalid_combo_value / widget schema drift — DynamicCombo "
                                "key is not in current /object_info"
                            ),
                            fields=("widgets_values_named",),
                            kind="slot",
                        )
                    )
                forms.append(
                    (
                        "widgets_values_named",
                        {k: (v, named_input_spec(node_def, k, named)) for k, v in named.items()},
                    )
                )
        else:
            continue
        by_key: dict[tuple[str, str], tuple[Any, tuple[Any, str], list[str]]] = {}
        for field, widgets in forms:
            if node_type in subgraphs:
                widgets = _resolve_targets(field, widgets, object_info)
            for input_name, (value, spec) in widgets.items():
                if isinstance(spec, WidgetTarget):
                    spec = spec.spec
                result = coerced_value(value, spec)
                if result is not None:
                    entry = by_key.setdefault((input_name, repr(value)), (value, result, []))
                    entry[2].append(field)
            findings.extend(
                static_combo_membership_findings(
                    path, scope, node, node_type, widgets, (field,), static_combos
                )
            )
        for (input_name, _), (value, (fixed, reason), fields) in by_key.items():
            findings.append(
                Finding(
                    path=str(path),
                    scope=scope,
                    node_id=node.get("id"),
                    node_type=node_type,
                    input_name=input_name,
                    value=value,
                    expected=fixed,
                    reason=reason,
                    fields=tuple(fields),
                )
            )
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "paths",
        nargs="*",
        type=Path,
        default=[Path("templates"), Path("blueprints")],
        help="Workflow JSON files or directories (default: templates blueprints).",
    )
    parser.add_argument(
        "--object-info",
        required=True,
        help="Path or URL of a ComfyUI /object_info JSON document.",
    )
    parser.add_argument(
        "--comfyui-dir",
        type=Path,
        help=(
            "ComfyUI checkout used to AST-scan static COMBO option lists. "
            "When omitted, values that are simply absent from a combo are not flagged."
        ),
    )
    parser.add_argument(
        "--blocking-files",
        type=Path,
        help=(
            "File listing workflow paths (one per line) whose findings fail the run; "
            "other files are skipped unless --full-scan is set. An empty file fails nothing "
            "(scripts-only PR). Omit to fail on coercible type findings library-wide; "
            "slot/schema findings are warnings unless this file or --full-scan is set."
        ),
    )
    parser.add_argument(
        "--full-scan", "--full-slot-scan",  # Keep the old local CLI spelling as an alias.
        action="store_true",
        help=(
            "With --blocking-files, fail on slot/schema findings in every template "
            "while coercible type findings stay limited to the blocking file list. "
            "CI sets this when a PR has the full-scan label."
        ),
    )
    args = parser.parse_args(argv)
    blocking: set[str] | None = None
    if args.blocking_files is not None:
        lines = args.blocking_files.read_text(encoding="utf-8").splitlines()
        blocking = {Path(line.strip()).as_posix() for line in lines if line.strip()}

    object_info = load_object_info(args.object_info)
    static_combos = None
    if args.comfyui_dir is not None:
        from static_registry import build_static_combo_map  # noqa: E402

        static_combos = build_static_combo_map(args.comfyui_dir)
    findings: list[Finding] = []
    files = iter_workflow_files(args.paths)
    if blocking is not None and not args.full_scan:
        files = [path for path in files if path.as_posix() in blocking]
    for path in files:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"::warning file={path}::could not read workflow: {exc}")
            continue
        findings.extend(check_workflow(path, data, object_info, static_combos))

    errors = 0
    slot_errors = 0
    for finding in findings:
        path_key = Path(finding.path).as_posix()
        if finding.is_slot:
            if blocking is None:
                is_error = False
            elif args.full_scan:
                is_error = True
            else:
                is_error = path_key in blocking
        elif blocking is None:
            is_error = True
        else:
            is_error = path_key in blocking
        errors += is_error
        slot_errors += is_error and finding.is_slot
        print(f"::{'error' if is_error else 'warning'} file={finding.path}::{finding.format()}")
    scope_note = "full-repo (coercions block; slot warnings)"
    if blocking is not None:
        scope_note = (
            "PR-changed + all slot templates"
            if args.full_scan
            else f"PR-changed ({len(blocking)} file(s))"
        )
    print(
        f"Checked {len(files)} workflow files against {len(object_info)} node types: "
        f"{len(findings)} widget type/slot finding(s), {errors} blocking "
        f"({slot_errors} slot; scope: {scope_note})."
    )
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
