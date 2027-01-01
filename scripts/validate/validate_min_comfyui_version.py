#!/usr/bin/env python3
"""Fail when a changed template declares minComfyUIVersion below its real floor.

For every workflow under the templates directory, look up ``minComfyUIVersion``
in ``index.json`` and compare it with the earliest ComfyUI release that contains
every core node the graph uses and every statically-known COMBO value it saves.
With ``--blocking-files``, only the listed templates are checked and their
findings fail the run. Without ``--blocking-files``, the whole library is
scanned and every finding is reported as a warning (informational sweep).

Node types are collected from top-level ``nodes`` and nested
``definitions.subgraphs[].nodes``. Frontend-only nodes (``MarkdownNote``,
``Note``, ``Reroute``, ``PrimitiveNode``) and subgraph instance nodes are
skipped. A type that never appears in any ``v*`` tag and is absent from master
is treated as a custom node and ignored.

Unreleased core support (present on master, missing from every tag) raises the
floor to the next minor ``x.(y+1).0``. Unreleased partner API support (defined
under ``comfy_api_nodes/``) raises it to the next patch ``x.y.(z+1)``.

Declared versions higher than the true floor are allowed. A declared version
newer than the latest release tag is allowed when every node and option exists
on master. Missing or empty ``minComfyUIVersion`` is an error on a changed
template, and a warning in a library-wide sweep.

    python scripts/validate/validate_min_comfyui_version.py \\
        --comfyui-dir ../ComfyUI templates --blocking-files changed.txt
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_SCRIPT_DIR = Path(__file__).resolve().parent
_lib_dir = _SCRIPT_DIR.parent / "lib"
_compat_dir = _SCRIPT_DIR.parent / "comfyui_node_compat"
for _extra in (_lib_dir, _compat_dir, _SCRIPT_DIR):
    if str(_extra) not in sys.path:
        sys.path.insert(0, str(_extra))

from locale_index_files import TEMPLATES_NON_WORKFLOW_FILES  # noqa: E402
from static_registry import (  # noqa: E402
    _call_keyword,
    _class_attr_value,
    _class_method,
    _class_name,
    _dict_string_keys,
    _input_types_return_dict,
    _is_dynamic_combo_option_call,
    _is_schema_call,
    _schema_call_meta,
    _string_value,
    class_static_env,
    extract_static_combos_from_source,
    lookup_static_combo_options,
    method_class_names,
    module_static_env,
    registered_node_ids_from_source,
    resolve_static_value,
    static_combo_options,
)
from check_widget_types import (  # noqa: E402
    combo_value_in_options,
    named_input_spec,
    positional_widgets,
)

SEMVER_TAG_RE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
SEMVER_VALUE_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
FRONTEND_ONLY_NODES = frozenset({"MarkdownNote", "Note", "Reroute", "PrimitiveNode"})
SCAN_PATHS = ("nodes.py", "comfy_extras", "comfy_api_nodes")
V3_WIDGET_TYPES = {
    "Int": "INT",
    "Float": "FLOAT",
    "String": "STRING",
    "Boolean": "BOOLEAN",
    "Combo": "COMBO",
    "DynamicCombo": "COMFY_DYNAMICCOMBO_V3",
}


@dataclass(frozen=True)
class Finding:
    path: str
    template: str
    current: str
    required: str
    evidence: str
    message: str


@dataclass
class NodeRecord:
    path: str
    api_node: bool


@dataclass
class Floor:
    version: tuple[int, int, int] | None = None
    evidence: list[str] = field(default_factory=list)
    missing_on_master: list[str] = field(default_factory=list)

    def raise_to(self, version: tuple[int, int, int], evidence: str) -> None:
        if self.version is None or version > self.version:
            self.version = version
            self.evidence = [evidence]
        elif version == self.version and evidence not in self.evidence:
            self.evidence.append(evidence)


def parse_semver_tag(tag: str) -> tuple[int, int, int] | None:
    match = SEMVER_TAG_RE.match(tag)
    if not match:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def parse_semver_value(value: str) -> tuple[int, int, int] | None:
    text = value.strip()
    if text.startswith("v"):
        text = text[1:]
    match = SEMVER_VALUE_RE.match(text)
    if not match:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def format_semver(version: tuple[int, int, int]) -> str:
    return f"{version[0]}.{version[1]}.{version[2]}"


def next_minor(version: tuple[int, int, int]) -> tuple[int, int, int]:
    return version[0], version[1] + 1, 0


def next_patch(version: tuple[int, int, int]) -> tuple[int, int, int]:
    return version[0], version[1], version[2] + 1


def default_comfyui_dir() -> Path:
    env = os.environ.get("COMFYUI_DIR")
    if env:
        return Path(env).expanduser()
    return Path("../ComfyUI")


class GitRepo:
    def __init__(self, path: Path) -> None:
        self.path = path.resolve()
        self._show_cache: dict[tuple[str, str], str | None] = {}
        self._tree_cache: dict[str, tuple[str, ...]] = {}
        self._node_cache: dict[str, dict[str, NodeRecord]] = {}
        self._combo_cache: dict[tuple[str, str], dict[str, dict[str, list[Any]]]] = {}
        self._schema_cache: dict[tuple[str, str], dict[str, dict[str, Any]]] = {}
        self._first_node_tag: dict[str, tuple[tuple[int, int, int], str] | None] = {}
        self._first_option_tag: dict[
            tuple[str, str, str], tuple[tuple[int, int, int], str] | None
        ] = {}
        self._batch: subprocess.Popen[bytes] | None = None

    def close(self) -> None:
        proc = self._batch
        self._batch = None
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
            if proc.stdout:
                proc.stdout.close()
            proc.kill()
            proc.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            pass

    def _batch_proc(self) -> subprocess.Popen[bytes]:
        if self._batch is None or self._batch.poll() is not None:
            self._batch = subprocess.Popen(
                ["git", "-C", str(self.path), "cat-file", "--batch"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
        return self._batch

    def run(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", "-C", str(self.path), *args],
            check=check,
            capture_output=True,
            text=True,
        )

    def ref_exists(self, ref: str) -> bool:
        result = self.run("rev-parse", "--verify", "--quiet", ref, check=False)
        return result.returncode == 0

    def resolve_master_ref(self, requested: str | None) -> str:
        if requested:
            if not self.ref_exists(requested):
                raise SystemExit(f"::error::ComfyUI ref not found: {requested}")
            return requested
        for candidate in ("origin/master", "master", "HEAD"):
            if self.ref_exists(candidate):
                return candidate
        raise SystemExit("::error::Could not resolve a ComfyUI master ref")

    def list_semver_tags(self) -> list[tuple[tuple[int, int, int], str]]:
        result = self.run("tag", "-l", "v*")
        tags: list[tuple[tuple[int, int, int], str]] = []
        for line in result.stdout.splitlines():
            parsed = parse_semver_tag(line.strip())
            if parsed:
                tags.append((parsed, line.strip()))
        tags.sort(key=lambda item: item[0])
        return tags

    def show(self, ref: str, path: str) -> str | None:
        key = (ref, path)
        if key in self._show_cache:
            return self._show_cache[key]
        proc = self._batch_proc()
        assert proc.stdin is not None and proc.stdout is not None
        proc.stdin.write(f"{ref}:{path}\n".encode("utf-8"))
        proc.stdin.flush()
        header = proc.stdout.readline().decode("utf-8", "replace").strip()
        if not header or header.endswith(" missing") or " missing" in header:
            self._show_cache[key] = None
            return None
        parts = header.split()
        if len(parts) < 3 or parts[1] != "blob":
            self._show_cache[key] = None
            return None
        size = int(parts[2])
        data = proc.stdout.read(size)
        proc.stdout.read(1)
        text = data.decode("utf-8-sig", "replace")
        self._show_cache[key] = text
        return text

    def python_files(self, ref: str) -> tuple[str, ...]:
        if ref in self._tree_cache:
            return self._tree_cache[ref]
        result = self.run("ls-tree", "-r", "--name-only", ref, "--", *SCAN_PATHS, check=False)
        files = tuple(
            line.strip()
            for line in result.stdout.splitlines()
            if line.strip().endswith(".py")
        )
        self._tree_cache[ref] = files
        return files

    def candidate_files(self, ref: str) -> list[str]:
        files: set[str] = set()
        for needle in ("NODE_CLASS_MAPPINGS", "node_id="):
            result = self.run(
                "grep",
                "-l",
                needle,
                ref,
                "--",
                *SCAN_PATHS,
                check=False,
            )
            if result.returncode not in (0, 1):
                continue
            for line in result.stdout.splitlines():
                path = line.split(":", 1)[-1].strip()
                if path.endswith(".py"):
                    files.add(path)
        if files:
            return sorted(files)
        return list(self.python_files(ref))

    def node_index(self, ref: str) -> dict[str, NodeRecord]:
        cached = self._node_cache.get(ref)
        if cached is not None:
            return cached
        index: dict[str, NodeRecord] = {}
        for path in self.candidate_files(ref):
            source = self.show(ref, path)
            if source is None:
                continue
            try:
                ids = registered_node_ids_from_source(source, filename=path)
            except (SyntaxError, TypeError, ValueError):
                continue
            api_node = path.startswith("comfy_api_nodes/")
            for node_id in ids:
                previous = index.get(node_id)
                if previous is None or (api_node and not previous.api_node):
                    index[node_id] = NodeRecord(path=path, api_node=api_node)
        self._node_cache[ref] = index
        return index

    def combos_in_file(self, ref: str, path: str) -> dict[str, dict[str, list[Any]]]:
        key = (ref, path)
        cached = self._combo_cache.get(key)
        if cached is not None:
            return cached
        source = self.show(ref, path)
        parsed: dict[str, dict[str, list[Any]]] = {}
        if source is not None:
            try:
                parsed = extract_static_combos_from_source(source, filename=path)
            except (SyntaxError, TypeError, ValueError):
                parsed = {}
        self._combo_cache[key] = parsed
        return parsed

    def schemas_in_file(self, ref: str, path: str) -> dict[str, dict[str, Any]]:
        key = (ref, path)
        cached = self._schema_cache.get(key)
        if cached is not None:
            return cached
        source = self.show(ref, path)
        parsed: dict[str, dict[str, Any]] = {}
        if source is not None:
            try:
                parsed = extract_widget_schemas_from_source(source, filename=path)
            except (SyntaxError, TypeError, ValueError):
                parsed = {}
        self._schema_cache[key] = parsed
        return parsed


def _legacy_input_spec(
    field_node: ast.AST,
    env: dict[str, object],
    class_env: dict[str, object],
    class_names: frozenset[str] | None = None,
) -> Any:
    if not isinstance(field_node, ast.Tuple) or not field_node.elts:
        return None
    first = field_node.elts[0]
    meta: dict[str, Any] = {}
    if len(field_node.elts) > 1 and isinstance(field_node.elts[1], ast.Dict):
        resolved_meta = resolve_static_value(field_node.elts[1], env, class_env, class_names)
        if isinstance(resolved_meta, dict):
            meta = {str(k): v for k, v in resolved_meta.items()}
    type_name = _string_value(first)
    if type_name:
        return [type_name, meta]
    options = static_combo_options(first, env, class_env, class_names)
    if options is not None:
        return [options, meta]
    if isinstance(first, (ast.List, ast.Tuple, ast.Name, ast.Attribute, ast.Call, ast.BinOp)):
        return ["COMBO", meta]
    return None


def _v3_input_kind(call: ast.Call) -> str | None:
    func = call.func
    if not isinstance(func, ast.Attribute) or func.attr != "Input":
        return None
    owner = func.value
    if isinstance(owner, ast.Attribute):
        return owner.attr
    if isinstance(owner, ast.Name):
        return owner.id
    return None


def _v3_input_name(call: ast.Call) -> str | None:
    if call.args:
        return _string_value(call.args[0])
    return _string_value(_call_keyword(call, "id") or _call_keyword(call, "name"))


def _v3_bool_kw(call: ast.Call, name: str) -> bool:
    node = _call_keyword(call, name)
    return isinstance(node, ast.Constant) and node.value is True


def _resolve_input_call(
    node: ast.AST,
    ast_env: dict[str, ast.AST],
) -> ast.Call | None:
    if isinstance(node, ast.Call):
        return node
    if isinstance(node, ast.Name) and node.id in ast_env:
        value = ast_env[node.id]
        if isinstance(value, ast.Call):
            return value
    return None


def _v3_widget_spec(
    call: ast.Call,
    env: dict[str, object],
    class_env: dict[str, object],
    ast_env: dict[str, ast.AST] | None = None,
    class_names: frozenset[str] | None = None,
) -> tuple[str, Any] | None:
    kind = _v3_input_kind(call)
    name = _v3_input_name(call)
    if not kind or not name:
        return None
    optional = _v3_bool_kw(call, "optional")
    meta: dict[str, Any] = {}
    if _v3_bool_kw(call, "control_after_generate"):
        meta["control_after_generate"] = True
    if kind == "Combo":
        options_node = _call_keyword(call, "options")
        if options_node is None and len(call.args) >= 2:
            options_node = call.args[1]
        options = static_combo_options(options_node, env, class_env, class_names)
        spec: Any = ["COMBO", {**meta, **({"options": options} if options else {})}]
        return ("optional" if optional else "required", (name, spec))
    if kind == "DynamicCombo":
        branches = []
        options_node = _call_keyword(call, "options")
        if options_node is None and len(call.args) >= 2:
            options_node = call.args[1]
        incomplete = False
        if isinstance(options_node, (ast.List, ast.Tuple)):
            for option in options_node.elts:
                option_call = option if isinstance(option, ast.Call) else None
                if option_call is None or not _is_dynamic_combo_option_call(option_call):
                    incomplete = True
                    continue
                key_node = (
                    option_call.args[0]
                    if option_call.args
                    else _call_keyword(option_call, "key")
                )
                key = _string_value(key_node)
                if key is None:
                    resolved = resolve_static_value(key_node, env, class_env, class_names)
                    if isinstance(resolved, str):
                        key = resolved
                nested = option_call.args[1] if len(option_call.args) >= 2 else _call_keyword(
                    option_call, "inputs"
                )
                nested_inputs = _v3_inputs_to_schema(
                    nested, env, class_env, ast_env, class_names
                )
                if nested_inputs.get("_incomplete"):
                    incomplete = True
                if key:
                    branches.append({"key": key, "inputs": nested_inputs["input"]})
                else:
                    incomplete = True
        else:
            incomplete = True
        spec = ["COMFY_DYNAMICCOMBO_V3", {"options": branches, "_incomplete": incomplete}]
        return ("optional" if optional else "required", (name, spec))
    widget = V3_WIDGET_TYPES.get(kind)
    if widget:
        return ("optional" if optional else "required", (name, [widget, meta]))
    # Socket-style inputs still occupy input_order in /object_info, but they are
    # not widgets. Keep the name so positional mapping stays aligned.
    return ("optional" if optional else "required", (name, [kind.upper(), meta]))


def _v3_inputs_to_schema(
    inputs_node: ast.AST | None,
    env: dict[str, object],
    class_env: dict[str, object],
    ast_env: dict[str, ast.AST] | None = None,
    class_names: frozenset[str] | None = None,
) -> dict[str, Any]:
    schema: dict[str, Any] = {
        "input": {"required": {}, "optional": {}},
        "input_order": {"required": [], "optional": []},
        "_incomplete": False,
    }
    ast_env = ast_env or {}
    if inputs_node is None:
        schema["_incomplete"] = True
        return schema
    if isinstance(inputs_node, ast.Name) and inputs_node.id in ast_env:
        inputs_node = ast_env[inputs_node.id]
    if not isinstance(inputs_node, (ast.List, ast.Tuple)):
        schema["_incomplete"] = True
        return schema
    for elt in inputs_node.elts:
        call = _resolve_input_call(elt, ast_env)
        if call is None:
            schema["_incomplete"] = True
            continue
        parsed = _v3_widget_spec(call, env, class_env, ast_env, class_names)
        if parsed is None:
            schema["_incomplete"] = True
            continue
        group, (name, spec) = parsed
        if (
            isinstance(spec, list)
            and spec
            and spec[0] == "COMFY_DYNAMICCOMBO_V3"
            and isinstance(spec[1], dict)
            and spec[1].get("_incomplete")
        ):
            schema["_incomplete"] = True
        schema["input"][group][name] = spec
        schema["input_order"][group].append(name)
    return schema


def extract_widget_schemas_from_source(
    source: str, filename: str = "<unknown>"
) -> dict[str, dict[str, Any]]:
    tree = ast.parse(source.lstrip("\ufeff"), filename=filename)
    if not isinstance(tree, ast.Module):
        return {}
    env = module_static_env(tree)
    ast_env: dict[str, ast.AST] = {}
    for stmt in tree.body:
        if (
            isinstance(stmt, ast.Assign)
            and len(stmt.targets) == 1
            and isinstance(stmt.targets[0], ast.Name)
        ):
            ast_env[stmt.targets[0].id] = stmt.value
        elif (
            isinstance(stmt, ast.AnnAssign)
            and isinstance(stmt.target, ast.Name)
            and stmt.value is not None
        ):
            ast_env[stmt.target.id] = stmt.value
    classes = {node.name: node for node in tree.body if isinstance(node, ast.ClassDef)}
    for class_name, class_def in classes.items():
        class_values = class_static_env(class_def, env)
        for attr, value in class_values.items():
            env[f"{class_name}.{attr}"] = value
    mappings: dict[str, str] = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if isinstance(target, ast.Name) and target.id == "NODE_CLASS_MAPPINGS":
                parsed = _dict_string_keys(node.value)
                if parsed:
                    for node_type, class_node in parsed.items():
                        class_name = _class_name(class_node)
                        if class_name:
                            mappings[node_type] = class_name
    schemas: dict[str, dict[str, Any]] = {}
    for node_type, class_name in mappings.items():
        class_def = classes.get(class_name)
        if class_def is None:
            continue
        class_env = class_static_env(class_def, env)
        class_names = method_class_names(_class_method(class_def, "INPUT_TYPES"))
        input_types = _input_types_return_dict(class_def)
        if input_types is None:
            continue
        groups = _dict_string_keys(input_types) or {}
        schema: dict[str, Any] = {
            "input": {"required": {}, "optional": {}},
            "input_order": {"required": [], "optional": []},
        }
        for group_name in ("required", "optional"):
            group_node = groups.get(group_name)
            group = _dict_string_keys(group_node)
            if not group:
                continue
            # Preserve source order from the dict node when possible.
            names = list(group)
            if isinstance(group_node, ast.Dict):
                ordered = []
                for key in group_node.keys:
                    key_str = _string_value(key)
                    if key_str:
                        ordered.append(key_str)
                if ordered:
                    names = ordered
            for input_name in names:
                spec = _legacy_input_spec(group[input_name], env, class_env, class_names)
                if spec is None:
                    continue
                schema["input"][group_name][input_name] = spec
                schema["input_order"][group_name].append(input_name)
        schemas[node_type] = schema

    for class_def in classes.values():
        class_env = class_static_env(class_def, env)
        node_id = _string_value(_class_attr_value(class_def, "node_id"))
        schema_id = None
        schema = None
        for item in class_def.body:
            if (
                not isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
                or item.name != "define_schema"
            ):
                continue
            class_names = method_class_names(item)
            for child in ast.walk(item):
                if not isinstance(child, ast.Call) or not _is_schema_call(child):
                    continue
                meta = _schema_call_meta(child)
                if meta is not None:
                    schema_id = meta[0]
                local_ast = dict(ast_env)
                for stmt in item.body:
                    if (
                        isinstance(stmt, ast.Assign)
                        and len(stmt.targets) == 1
                        and isinstance(stmt.targets[0], ast.Name)
                    ):
                        local_ast[stmt.targets[0].id] = stmt.value
                schema = _v3_inputs_to_schema(
                    _call_keyword(child, "inputs"), env, class_env, local_ast, class_names
                )
        node_type = schema_id or node_id
        if node_type and schema is not None:
            schemas[node_type] = schema
    return schemas


def load_index_versions(templates_dir: Path) -> dict[str, str | None]:
    index_path = templates_dir / "index.json"
    data = json.loads(index_path.read_text(encoding="utf-8"))
    versions: dict[str, str | None] = {}
    categories = data if isinstance(data, list) else data.get("templates") or []
    if isinstance(data, dict) and "templates" not in data:
        categories = []
        for value in data.values():
            if isinstance(value, list):
                categories.extend(value)
    for category in categories:
        if not isinstance(category, dict):
            continue
        entries = category.get("templates")
        if not isinstance(entries, list):
            if category.get("name"):
                entries = [category]
            else:
                continue
        for entry in entries:
            if isinstance(entry, dict) and entry.get("name"):
                raw = entry.get("minComfyUIVersion")
                versions[str(entry["name"])] = str(raw).strip() if raw else None
    return versions


def iter_template_files(templates_dir: Path) -> list[Path]:
    return sorted(
        path
        for path in templates_dir.glob("*.json")
        if path.name not in TEMPLATES_NON_WORKFLOW_FILES and not path.name.startswith("index.")
    )


def _subgraph_ids(data: dict[str, Any]) -> set[str]:
    ids: set[str] = set()

    def walk(container: Any) -> None:
        if not isinstance(container, dict):
            return
        definitions = container.get("definitions")
        subgraphs = definitions.get("subgraphs") if isinstance(definitions, dict) else None
        for subgraph in subgraphs or []:
            if isinstance(subgraph, dict) and subgraph.get("id"):
                ids.add(str(subgraph["id"]))
                walk(subgraph)

    walk(data)
    return ids


def iter_template_nodes(data: Any) -> list[dict[str, Any]]:
    nodes: list[dict[str, Any]] = []

    def walk_graph(graph: Any) -> None:
        if not isinstance(graph, dict):
            return
        for node in graph.get("nodes") or []:
            if isinstance(node, dict):
                nodes.append(node)
        definitions = graph.get("definitions")
        subgraphs = definitions.get("subgraphs") if isinstance(definitions, dict) else None
        for subgraph in subgraphs or []:
            walk_graph(subgraph)

    walk_graph(data)
    return nodes


def collect_core_nodes(data: Any) -> list[dict[str, Any]]:
    subgraph_ids = _subgraph_ids(data) if isinstance(data, dict) else set()
    collected = []
    for node in iter_template_nodes(data):
        node_type = node.get("type")
        if not isinstance(node_type, str):
            continue
        if node_type in FRONTEND_ONLY_NODES or node_type in subgraph_ids:
            continue
        collected.append(node)
    return collected


def earliest_ref_with(
    tags: list[tuple[tuple[int, int, int], str]],
    predicate,
) -> tuple[tuple[int, int, int], str] | None:
    """First tag matching ``predicate``, then verify the previous tag does not."""
    if not tags:
        return None
    lo, hi = 0, len(tags)
    while lo < hi:
        mid = (lo + hi) // 2
        if predicate(tags[mid][1]):
            hi = mid
        else:
            lo = mid + 1
    if lo >= len(tags):
        return None
    # Verify the previous release tag so a backport is not missed, and walk
    # further back only when that previous tag also matches.
    index = lo
    while index > 0 and predicate(tags[index - 1][1]):
        index -= 1
    return tags[index]


def _spec_is_combo(spec: Any) -> bool:
    if not isinstance(spec, list) or not spec:
        return False
    head = spec[0]
    if isinstance(head, list):
        return True
    meta = spec[1] if len(spec) > 1 and isinstance(spec[1], dict) else {}
    return head in {"COMBO", "COMFY_DYNAMICCOMBO_V3"} or meta.get("widgetType") in {
        "COMBO",
        "COMFY_DYNAMICCOMBO_V3",
    }


def mapped_combo_values(
    node: dict[str, Any],
    schema: dict[str, Any] | None,
) -> list[tuple[str, Any]]:
    """Map saved widgets to COMBO inputs. Skip the node when mapping is not confident."""
    if schema is None:
        return []
    values: list[tuple[str, Any]] = []
    named = node.get("widgets_values_named")
    if isinstance(named, dict) and named:
        for key, value in named.items():
            if key == "control_after_generate":
                continue
            spec = named_input_spec(schema, str(key), named)
            if spec is None or not _spec_is_combo(spec):
                continue
            if isinstance(value, (dict, list)):
                continue
            values.append((str(key), value))
        if values or not isinstance(node.get("widgets_values"), list):
            return values
    if schema.get("_incomplete"):
        return []
    mapped = positional_widgets(node, schema)
    widgets_values = node.get("widgets_values")
    if isinstance(widgets_values, list) and widgets_values and not mapped:
        return []
    for name, (value, spec) in mapped.items():
        if _spec_is_combo(spec) and not isinstance(value, (dict, list)):
            values.append((name, value))
    return values


def schema_input_spec(
    schema: dict[str, Any] | None,
    input_name: str,
    parent_value: Any,
) -> Any:
    if schema is None:
        return None
    values: dict[str, Any] = {}
    if parent_value is not None and "." in input_name:
        values[input_name.rsplit(".", 1)[0]] = parent_value
    return named_input_spec(schema, input_name, values)


def _parent_widget_value(
    node: dict[str, Any],
    schema: dict[str, Any] | None,
    input_name: str,
) -> Any:
    if "." not in input_name:
        return None
    parent = input_name.rsplit(".", 1)[0]
    named = node.get("widgets_values_named")
    if isinstance(named, dict) and parent in named:
        return named[parent]
    if schema is None or schema.get("_incomplete"):
        return None
    mapped = positional_widgets(node, schema)
    if parent in mapped:
        return mapped[parent][0]
    return None


def load_blocking_files(path: Path) -> set[str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    blocking: set[str] = set()
    for line in lines:
        text = line.strip()
        if not text:
            continue
        posix = Path(text).as_posix()
        blocking.add(posix)
        blocking.add(Path(text).name)
    return blocking


def path_is_blocking(path: Path, templates_dir: Path, blocking: set[str] | None) -> bool:
    if blocking is None:
        return False
    posix = path.as_posix()
    rel = None
    try:
        rel = path.resolve().relative_to(templates_dir.resolve().parent).as_posix()
    except ValueError:
        rel = None
    candidates = {posix, path.name, f"{templates_dir.name}/{path.name}"}
    if rel:
        candidates.add(rel)
    return bool(candidates & blocking)


def schema_for_node(
    repo: GitRepo, ref: str, record: NodeRecord, node_type: str
) -> dict[str, Any] | None:
    schemas = repo.schemas_in_file(ref, record.path)
    if node_type in schemas:
        return schemas[node_type]
    return None


def combos_for_node(
    repo: GitRepo, ref: str, record: NodeRecord | None, node_type: str
) -> dict[str, list[Any]]:
    if record is None:
        return {}
    return repo.combos_in_file(ref, record.path).get(node_type) or {}


def compute_template_floor(
    repo: GitRepo,
    master_ref: str,
    tags: list[tuple[tuple[int, int, int], str]],
    nodes: list[dict[str, Any]],
) -> Floor:
    floor = Floor()
    latest = tags[-1][0] if tags else (0, 0, 0)
    master_index = repo.node_index(master_ref)

    def node_at(ref: str, node_type: str) -> NodeRecord | None:
        return repo.node_index(ref).get(node_type)

    unique_types = []
    seen_types: set[str] = set()
    nodes_by_type: dict[str, list[dict[str, Any]]] = {}
    for node in nodes:
        node_type = str(node.get("type"))
        nodes_by_type.setdefault(node_type, []).append(node)
        if node_type not in seen_types:
            seen_types.add(node_type)
            unique_types.append(node_type)

    for node_type in unique_types:
        master_record = master_index.get(node_type)
        if master_record is None:
            # Absent from master: a hit in any tag means a removed core node.
            # No tag hit means a custom/third-party node, which is skipped.
            if node_type in repo._first_node_tag:
                earliest = repo._first_node_tag[node_type]
            else:
                earliest = earliest_ref_with(
                    tags, lambda ref, nt=node_type: node_at(ref, nt) is not None
                )
                repo._first_node_tag[node_type] = earliest
            if earliest is None:
                continue
            floor.missing_on_master.append(f"{node_type} is not on {master_ref}")
            continue
        if node_type in repo._first_node_tag:
            earliest = repo._first_node_tag[node_type]
        else:
            earliest = earliest_ref_with(
                tags, lambda ref, nt=node_type: node_at(ref, nt) is not None
            )
            repo._first_node_tag[node_type] = earliest
        if earliest is None:
            required = next_patch(latest) if master_record.api_node else next_minor(latest)
            kind = "partner API node" if master_record.api_node else "core node"
            floor.raise_to(
                required,
                (
                    f"{node_type} is unreleased ({kind} on master only); "
                    f"floor {format_semver(required)}"
                ),
            )
        else:
            floor.raise_to(earliest[0], f"{node_type} first appears in {earliest[1]}")

        schema = schema_for_node(repo, master_ref, master_record, node_type)
        master_combos = combos_for_node(repo, master_ref, master_record, node_type)
        for node in nodes_by_type[node_type]:
            for input_name, value in mapped_combo_values(node, schema):
                if value is None or value == "":
                    continue
                parent_value = _parent_widget_value(node, schema, input_name)
                options_at_master = lookup_static_combo_options(
                    master_combos, input_name, parent_value
                )
                if not options_at_master:
                    continue  # runtime-populated or unknown: skip

                def option_accepted(
                    ref: str,
                    nt=node_type,
                    inp=input_name,
                    val=value,
                    parent=parent_value,
                ) -> bool:
                    record = node_at(ref, nt)
                    if record is None:
                        return False
                    schema = schema_for_node(repo, ref, record, nt)
                    spec = schema_input_spec(schema, inp, parent)
                    # A later COMBO does not make an earlier INT/FLOAT/STRING
                    # reject the same saved value. Only a missing input, or a
                    # combo whose static list lacks the value, raises the floor.
                    if spec is not None and not _spec_is_combo(spec):
                        return True
                    if spec is None and schema is not None and not schema.get("_incomplete"):
                        return False
                    combos = combos_for_node(repo, ref, record, nt)
                    options = lookup_static_combo_options(combos, inp, parent)
                    if not options:
                        return False
                    return combo_value_in_options(val, options)

                option_key = (node_type, input_name, repr(value))
                if option_key in repo._first_option_tag:
                    accepted_tag = repo._first_option_tag[option_key]
                else:
                    accepted_tag = earliest_ref_with(tags, option_accepted)
                    repo._first_option_tag[option_key] = accepted_tag
                accepted_master = combo_value_in_options(value, options_at_master)
                evidence_name = f"{node_type}.{input_name}={value}"
                if accepted_tag is None:
                    if not accepted_master:
                        floor.missing_on_master.append(
                            (
                                f"{evidence_name} does not exist in ComfyUI core; "
                                "typo or removed option"
                            )
                        )
                        continue
                    required = next_patch(latest) if master_record.api_node else next_minor(latest)
                    floor.raise_to(
                        required,
                        f"{evidence_name} is unreleased (present on master only); "
                        f"floor {format_semver(required)}",
                    )
                    continue
                if not accepted_master:
                    floor.missing_on_master.append(
                        f"{evidence_name} does not exist in ComfyUI core; typo or removed option"
                    )
                    continue
                node_floor_tag = earliest[1] if earliest is not None else None
                node_floor = earliest[0] if earliest else accepted_tag[0]
                if node_floor_tag is None or accepted_tag[0] > node_floor:
                    floor.raise_to(
                        accepted_tag[0],
                        f"{evidence_name} first appears in {accepted_tag[1]}",
                    )
                elif not option_accepted(node_floor_tag):
                    floor.raise_to(
                        accepted_tag[0],
                        f"{evidence_name} first appears in {accepted_tag[1]}",
                    )
    return floor


def templates_to_check(templates_dir: Path, blocking: set[str] | None) -> list[Path]:
    files = iter_template_files(templates_dir)
    if blocking is None:
        return files
    return [path for path in files if path_is_blocking(path, templates_dir, blocking)]


def check_templates(
    templates_dir: Path,
    repo: GitRepo,
    master_ref: str,
    files: list[Path] | None = None,
) -> tuple[list[Finding], int]:
    versions = load_index_versions(templates_dir)
    tags = repo.list_semver_tags()
    findings: list[Finding] = []
    workflow_files = files if files is not None else iter_template_files(templates_dir)
    for path in workflow_files:
        template = path.stem
        rel = f"{templates_dir.name}/{path.name}"
        declared_raw = versions.get(template)
        if template not in versions:
            findings.append(
                Finding(
                    path=rel,
                    template=template,
                    current="",
                    required="",
                    evidence="template is missing from templates/index.json",
                    message=f"{rel}: template is missing from templates/index.json",
                )
            )
            continue
        if not declared_raw:
            findings.append(
                Finding(
                    path=rel,
                    template=template,
                    current="",
                    required="",
                    evidence="minComfyUIVersion is required",
                    message=f"{rel}: missing minComfyUIVersion in templates/index.json",
                )
            )
            continue
        declared = parse_semver_value(declared_raw)
        if declared is None:
            findings.append(
                Finding(
                    path=rel,
                    template=template,
                    current=declared_raw,
                    required="",
                    evidence="minComfyUIVersion must be semver x.y.z",
                    message=f"{rel}: minComfyUIVersion {declared_raw!r} is not semver x.y.z",
                )
            )
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            findings.append(
                Finding(
                    path=rel,
                    template=template,
                    current=declared_raw,
                    required="",
                    evidence=str(exc),
                    message=f"{rel}: could not read workflow: {exc}",
                )
            )
            continue
        floor = compute_template_floor(repo, master_ref, tags, collect_core_nodes(data))
        required = format_semver(floor.version) if floor.version else declared_raw
        evidence = "; ".join(floor.evidence) if floor.evidence else "no core node/option floor"
        if floor.missing_on_master:
            detail = "; ".join(floor.missing_on_master)
            findings.append(
                Finding(
                    path=rel,
                    template=template,
                    current=declared_raw,
                    required=required,
                    evidence=detail,
                    message=f"{rel}: {detail}",
                )
            )
            continue
        if floor.version is not None and declared < floor.version:
            suggestion = format_semver(floor.version)
            findings.append(
                Finding(
                    path=rel,
                    template=template,
                    current=declared_raw,
                    required=suggestion,
                    evidence=evidence,
                    message=(
                        f"{rel}: minComfyUIVersion {declared_raw} is below the required "
                        f"{suggestion} ({evidence}). Set minComfyUIVersion to {suggestion}."
                    ),
                )
            )
    return findings, len(workflow_files)


def emit_findings(
    findings: list[Finding], blocking: set[str] | None, templates_dir: Path
) -> tuple[int, int]:
    errors = warnings = 0
    for finding in findings:
        path = Path(finding.path)
        # Reconstruct a filesystem path for blocking match.
        fs_path = templates_dir / Path(finding.path).name
        is_error = path_is_blocking(fs_path, templates_dir, blocking)
        if is_error:
            errors += 1
            level = "error"
        else:
            warnings += 1
            level = "warning"
        print(f"::{level} file={finding.path}::{finding.message}")
    return errors, warnings


def write_json_report(
    path: Path,
    findings: list[Finding],
    checked: int,
    errors: int,
    warnings: int,
    *,
    blocking: set[str] | None,
    templates_dir: Path,
) -> None:
    report_findings = findings
    if blocking is not None:
        report_findings = [
            item
            for item in findings
            if path_is_blocking(templates_dir / Path(item.path).name, templates_dir, blocking)
        ]
    payload = {
        "checked": checked,
        "errors": errors,
        "warnings": warnings,
        "blocking": blocking is not None,
        "findings": [
            {
                "path": item.path,
                "template": item.template,
                "current": item.current,
                "required": item.required,
                "evidence": item.evidence,
                "message": item.message,
                "level": (
                    "error"
                    if path_is_blocking(
                        templates_dir / Path(item.path).name, templates_dir, blocking
                    )
                    else "warning"
                ),
            }
            for item in report_findings
        ],
    }
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "templates",
        nargs="?",
        type=Path,
        default=Path("templates"),
        help="Templates directory (default: templates).",
    )
    parser.add_argument(
        "--comfyui-dir",
        type=Path,
        default=None,
        help="ComfyUI git checkout (default: $COMFYUI_DIR or ../ComfyUI).",
    )
    parser.add_argument(
        "--blocking-files",
        type=Path,
        help=(
            "When set, validate only the listed template basenames or repo-relative "
            "paths and fail on their findings. Omit to scan the whole library and "
            "report findings as warnings."
        ),
    )
    parser.add_argument(
        "--ref",
        help="ComfyUI master ref (default: origin/master if present, else master/HEAD).",
    )
    parser.add_argument("--json", dest="json_out", type=Path, help="Write a JSON findings report.")
    args = parser.parse_args(argv)

    templates_dir = args.templates
    if not templates_dir.is_dir():
        raise SystemExit(f"::error::templates dir not found: {templates_dir}")
    comfyui_dir = (args.comfyui_dir or default_comfyui_dir()).expanduser()
    if not comfyui_dir.is_dir():
        raise SystemExit(f"::error::ComfyUI dir not found: {comfyui_dir}")

    repo = GitRepo(comfyui_dir)
    try:
        master_ref = repo.resolve_master_ref(args.ref)
        blocking = (
            load_blocking_files(args.blocking_files) if args.blocking_files is not None else None
        )
        files = templates_to_check(templates_dir, blocking)
        findings, checked = check_templates(templates_dir, repo, master_ref, files=files)
        errors, warnings = emit_findings(findings, blocking, templates_dir)
        print(f"Checked {checked} template(s): {errors} error(s), {warnings} warning(s)")
        if args.json_out is not None:
            write_json_report(
                args.json_out,
                findings,
                checked,
                errors,
                warnings,
                blocking=blocking,
                templates_dir=templates_dir,
            )
        return 1 if errors else 0
    finally:
        repo.close()


if __name__ == "__main__":
    sys.exit(main())
