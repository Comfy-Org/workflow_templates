#!/usr/bin/env python3
"""Fail when a changed template declares minComfyUIVersion below its real floor.

For every workflow under the templates directory, look up ``minComfyUIVersion``
in ``index.json`` and compare it with the earliest ComfyUI release that contains
every core node the graph uses and every statically-known COMBO value it saves.
With ``--base-ref``, workflow edits and index-only version edits block the PR.
Add --full-scan to include other templates as warnings.
Use ``--blocking-files`` for an explicit list. Without either, the whole library is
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
    _UNKNOWN,
    _assign_env_from_body,
    _call_keyword,
    _class_name,
    _dict_string_keys,
    _is_dynamic_combo_option_call,
    _is_schema_call,
    _schema_call_meta,
    _string_value,
    class_attr_with_bases,
    class_env_with_bases,
    class_method_with_bases,
    extract_static_combos_from_source,
    input_types_return_dict_with_bases,
    lookup_static_combo_options,
    method_class_names,
    module_static_env,
    registered_node_ids_from_source,
    resolve_static_value,
    selected_ancestors,
    static_combo_options,
)
from check_widget_types import (  # noqa: E402
    combo_value_in_options,
    named_input_spec,
    positional_widgets,
    primitive_targets,
)

SEMVER_TAG_RE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
SEMVER_VALUE_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
FRONTEND_ONLY_NODES = frozenset({"MarkdownNote", "Note", "Reroute", "PrimitiveNode"})
VIDEO_TYPES = ("comfy_api/latest/_util/video_types.py", "comfy_api/util/video_types.py")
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
        # Many tags point at identical source. Cache by blob, not by tag,
        # so searching the complete (possibly non-monotonic) history is cheap.
        self._blobs: dict[str, dict[str, str]] = {}
        self._sources: dict[str, str] = {}
        self._ids: dict[str, set[str]] = {}
        self._node_cache: dict[str, dict[str, NodeRecord]] = {}
        self._combo_cache: dict[str, dict[str, dict[str, list[Any]]]] = {}
        self._schema_cache: dict[tuple[str, str | None], dict[str, dict[str, Any]]] = {}
        self.node_support: dict[str, frozenset[str]] = {}
        self.option_support: dict[tuple, dict[str, bool | None]] = {}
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

    def blobs(self, ref: str) -> dict[str, str]:
        if ref not in self._blobs:
            files = {}
            result = self.run("ls-tree", "-r", ref, "--", *SCAN_PATHS, *VIDEO_TYPES)
            for line in result.stdout.splitlines():
                info, path = line.split("\t", 1)
                _, kind, oid = info.split()
                if kind == "blob" and path.endswith(".py"):
                    files[path] = oid
            self._blobs[ref] = files
        return self._blobs[ref]

    def source(self, oid: str) -> str:
        if oid in self._sources:
            return self._sources[oid]
        proc = self._batch_proc()
        assert proc.stdin is not None and proc.stdout is not None
        proc.stdin.write(f"{oid}\n".encode("ascii"))
        proc.stdin.flush()
        parts = proc.stdout.readline().decode("ascii").split()
        if len(parts) != 3 or parts[1] != "blob":
            raise RuntimeError(f"Could not read ComfyUI blob {oid}")
        size = int(parts[2])
        data = proc.stdout.read(size)
        if len(data) != size or proc.stdout.read(1) != b"\n":
            raise RuntimeError(f"Truncated ComfyUI blob {oid}")
        self._sources[oid] = data.decode("utf-8-sig", "replace")
        return self._sources[oid]

    def node_index(self, ref: str) -> dict[str, NodeRecord]:
        cached = self._node_cache.get(ref)
        if cached is not None:
            return cached
        index: dict[str, NodeRecord] = {}
        for path, oid in self.blobs(ref).items():
            if path in VIDEO_TYPES:
                continue
            if oid not in self._ids:
                source = self.source(oid)
                self._ids[oid] = set()
                if "NODE_CLASS_MAPPINGS" in source or "node_id" in source:
                    try:
                        self._ids[oid] = registered_node_ids_from_source(source, filename=path)
                    except (SyntaxError, TypeError, ValueError):
                        continue
            api_node = path.startswith("comfy_api_nodes/")
            for node_id in self._ids[oid]:
                previous = index.get(node_id)
                if previous is None or (api_node and not previous.api_node):
                    index[node_id] = NodeRecord(path=path, api_node=api_node)
        self._node_cache[ref] = index
        return index

    def combos_in_file(self, ref: str, path: str) -> dict[str, dict[str, list[Any]]]:
        key = self.blobs(ref)[path]
        cached = self._combo_cache.get(key)
        if cached is not None:
            return cached
        source = self.source(key)
        parsed: dict[str, dict[str, list[Any]]] = {}
        try:
            parsed = extract_static_combos_from_source(source, filename=path)
        except (SyntaxError, TypeError, ValueError):
            parsed = {}
        self._combo_cache[key] = parsed
        return parsed

    def schemas_in_file(self, ref: str, path: str) -> dict[str, dict[str, Any]]:
        blobs = self.blobs(ref)
        source = self.source(blobs[path])
        # VideoContainer.as_input() predates literal DynamicCombo branches.
        # Read the enum at this tag, not from the current master checkout.
        enum_oid = None
        if "VideoContainer.as_input()" in source:
            enum_oid = next((blobs[p] for p in VIDEO_TYPES if p in blobs), None)
        key = (blobs[path], enum_oid)
        if key not in self._schema_cache:
            try:
                enums = literal_enums(ast.parse(self.source(enum_oid))) if enum_oid else {}
                self._schema_cache[key] = extract_widget_schemas_from_source(source, path, enums)
            except (SyntaxError, TypeError, ValueError):
                self._schema_cache[key] = {}
        return self._schema_cache[key]


def literal_enums(tree: ast.Module) -> dict[str, list[str]]:
    """Only simple string enums with no computed members."""
    result = {}
    for cls in tree.body:
        if not isinstance(cls, ast.ClassDef) or not any(
            _class_name(b) == "Enum" for b in cls.bases
        ):
            continue
        members = []
        for stmt in cls.body:
            if isinstance(stmt, (ast.FunctionDef, ast.Expr, ast.Pass)):
                continue
            if not isinstance(stmt, ast.Assign) or not isinstance(stmt.value, ast.Constant):
                break
            if not isinstance(stmt.value.value, str):
                break
            members.append(stmt.value.value)
        else:
            if members:
                result[cls.name] = members
    return result


def enum_options(node: ast.AST | None, env: dict[str, object]) -> list[str] | None:
    if isinstance(node, ast.Name):
        name = node.id
    elif isinstance(node, ast.ListComp) and len(node.generators) == 1:
        gen = node.generators[0]
        if (
            gen.ifs
            or gen.is_async
            or not isinstance(gen.target, ast.Name)
            or not isinstance(gen.iter, ast.Name)
            or not isinstance(node.elt, ast.Attribute)
            or node.elt.attr != "value"
            or not isinstance(node.elt.value, ast.Name)
            or node.elt.value.id != gen.target.id
        ):
            return None
        name = gen.iter.id
    elif isinstance(node, ast.Call) and ast.unparse(node) in (
        "Types.VideoContainer.as_input()",
        "VideoContainer.as_input()",
    ):
        name = "VideoContainer"
    else:
        return None
    values = env.get(f"enum:{name}")
    return values if isinstance(values, list) else None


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
        # A runtime default or tooltip must not hide literal bounds or layout flags.
        metadata = field_node.elts[1]
        for key, expr in zip(metadata.keys, metadata.values):
            name = _string_value(key)
            if not name:
                continue
            if isinstance(expr, ast.Constant) and isinstance(expr.value, bool):
                meta[name] = expr.value
            else:
                value = resolve_static_value(expr, env, class_env, class_names)
                if value is not _UNKNOWN:
                    meta[name] = value
    type_name = _string_value(first)
    if type_name:
        return [type_name, meta]
    options = static_combo_options(first, env, class_env, class_names) or enum_options(first, env)
    if options is not None:
        return [options, meta]
    if isinstance(
        first, (ast.List, ast.Tuple, ast.Name, ast.Attribute, ast.Call, ast.BinOp, ast.ListComp)
    ):
        return ["COMBO", meta]
    return None


def _v3_input_kind(call: ast.Call) -> str | None:
    func = call.func
    if not isinstance(func, ast.Attribute) or func.attr != "Input":
        return None
    owner = func.value
    if isinstance(owner, ast.Call) and _class_name(owner.func) == "Custom":
        # IO.Custom("TYPE").Input("name") is a known socket. Its presence
        # does not make the other input names unknowable.
        return "Custom"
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
        if isinstance(node.func, ast.Name):
            helper = ast_env.get(f"call:{node.func.id}")
            if isinstance(helper, ast.Call):
                return helper
        return node
    if isinstance(node, ast.Name) and node.id in ast_env:
        value = ast_env[node.id]
        if isinstance(value, ast.Call):
            return value
    return None


def _dynamic_options(
    node: ast.AST | None,
    env: dict[str, object],
    class_env: dict[str, object],
    class_names: frozenset[str] | None,
) -> list[tuple[ast.AST, dict[str, object]]] | None:
    """Expand only unfiltered single loops over static values, without executing source."""
    if isinstance(node, (ast.List, ast.Tuple)):
        return [(item, env) for item in node.elts]
    if isinstance(node, ast.ListComp) and len(node.generators) == 1:
        gen = node.generators[0]
        if not gen.is_async and not gen.ifs and isinstance(gen.target, ast.Name):
            items = static_combo_options(gen.iter, env, class_env, class_names)
            if items:
                return [(node.elt, {**env, gen.target.id: item}) for item in items]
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
    control = _call_keyword(call, "control_after_generate")
    if isinstance(control, ast.Constant) and isinstance(control.value, bool):
        meta["control_after_generate"] = control.value
    if _v3_bool_kw(call, "force_input"):
        meta["forceInput"] = True
    for bound in ("min", "max"):
        value = resolve_static_value(_call_keyword(call, bound), env, class_env, class_names)
        if type(value) in (int, float):
            meta[bound] = value
    if kind == "Combo":
        upload = _call_keyword(call, "upload")
        flag = upload.attr if isinstance(upload, ast.Attribute) else _string_value(upload)
        if flag in ("image", "video", "audio"):
            flag = f"{flag}_upload"
        if flag == "model":
            flag = "file_upload"
        if flag in ("image_upload", "video_upload", "audio_upload", "file_upload"):
            meta[flag] = True
        options_node = _call_keyword(call, "options")
        if options_node is None and len(call.args) >= 2:
            options_node = call.args[1]
        options = static_combo_options(options_node, env, class_env, class_names) or enum_options(
            options_node, env
        )
        spec: Any = ["COMBO", {**meta, **({"options": options} if options else {})}]
        return ("optional" if optional else "required", (name, spec))
    if kind == "DynamicCombo":
        branches = []
        options_node = _call_keyword(call, "options")
        if options_node is None and len(call.args) >= 2:
            options_node = call.args[1]
        options = _dynamic_options(options_node, env, class_env, class_names)
        keys_incomplete = options is None
        children_incomplete = False
        for option, scope in options or []:
            if not isinstance(option, ast.Call) or not _is_dynamic_combo_option_call(option):
                keys_incomplete = True
                continue
            key_node = option.args[0] if option.args else _call_keyword(option, "key")
            key = resolve_static_value(key_node, scope, class_env, class_names)
            if not isinstance(key, str) or not key:
                keys_incomplete = True
                continue
            nested = option.args[1] if len(option.args) >= 2 else _call_keyword(option, "inputs")
            child = _v3_inputs_to_schema(nested, scope, class_env, ast_env, class_names)
            children_incomplete |= child["_incomplete"]
            branches.append({"key": key, "inputs": child["input"]})
        # Unknown child layouts prevent positional mapping, but known branch keys
        # still prove whether a model was available at this tag.
        spec = [
            "COMFY_DYNAMICCOMBO_V3",
            {
                "options": branches,
                "_keys_incomplete": keys_incomplete,
                "_incomplete": keys_incomplete or children_incomplete,
            },
        ]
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
    source: str, filename: str = "<unknown>", enums: dict[str, list[str]] | None = None
) -> dict[str, dict[str, Any]]:
    tree = ast.parse(source.lstrip("\ufeff"), filename=filename)
    if not isinstance(tree, ast.Module):
        return {}
    env = module_static_env(tree)
    for name, members in {**(enums or {}), **literal_enums(tree)}.items():
        env[f"enum:{name}"] = members
    ast_env: dict[str, ast.AST] = {}
    for stmt in tree.body:
        # A helper returning one literal DynamicCombo can expose its branch
        # keys even if its child inputs are constructed at runtime.
        if isinstance(stmt, ast.FunctionDef) and len(stmt.body) == 1:
            ret = stmt.body[0]
            if isinstance(ret, ast.Return) and isinstance(ret.value, ast.Call):
                if _v3_input_kind(ret.value) == "DynamicCombo":
                    ast_env[f"call:{stmt.name}"] = ret.value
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
        class_values = class_env_with_bases(class_def, env, classes)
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
        class_env = class_env_with_bases(class_def, env, classes)
        method, input_types = input_types_return_dict_with_bases(class_def, classes)
        class_names = method_class_names(method)
        local_env = env.copy()
        if method:
            _assign_env_from_body(
                method.body, local_env, attr_env=class_env, attr_owners=class_names
            )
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
            if group_node is not None and (
                not isinstance(group_node, ast.Dict) or len(group or {}) != len(group_node.keys)
            ):
                schema["_incomplete"] = True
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
                spec = _legacy_input_spec(group[input_name], local_env, class_env, class_names)
                if spec is None:
                    schema["_incomplete"] = True
                    continue
                schema["input"][group_name][input_name] = spec
                schema["input_order"][group_name].append(input_name)
        schemas[node_type] = schema

    for class_def in classes.values():
        class_env = class_env_with_bases(class_def, env, classes)
        node_id_expr = class_attr_with_bases(class_def, "node_id", classes)
        node_id = _string_value(node_id_expr)
        schema_id = None
        schema = None
        resolved = class_method_with_bases(class_def, "define_schema", classes)
        if resolved is None:
            continue
        item = resolved[1]
        class_names = method_class_names(item)
        local_env = env.copy()
        _assign_env_from_body(
            item.body, local_env, attr_env=class_env, attr_owners=class_names
        )
        local_ast = dict(ast_env)
        for stmt in item.body:
            if (
                isinstance(stmt, ast.Assign)
                and len(stmt.targets) == 1
                and isinstance(stmt.targets[0], ast.Name)
            ):
                local_ast[stmt.targets[0].id] = stmt.value
        for child in ast.walk(item):
            if not isinstance(child, ast.Call) or not _is_schema_call(child):
                continue
            meta = _schema_call_meta(child)
            if meta is not None:
                schema_id = meta[0]
            else:
                raw_id = resolve_static_value(
                    _call_keyword(child, "node_id"), local_env, class_env, class_names
                )
                if isinstance(raw_id, str):
                    schema_id = raw_id
            schema = _v3_inputs_to_schema(
                _call_keyword(child, "inputs"), local_env, class_env, local_ast, class_names
            )
        node_type = schema_id or node_id
        if node_type and schema is not None:
            schemas[node_type] = schema
    return schemas


def load_index_versions(templates_dir: Path) -> dict[str, str | None]:
    index_path = templates_dir / "index.json"
    return index_versions(json.loads(index_path.read_text(encoding="utf-8")))


def index_versions(data: Any) -> dict[str, str | None]:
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
        local = [n for n in graph.get("nodes") or [] if isinstance(n, dict)]
        driven: dict[int, dict[str, Any]] = {}
        for node in local:
            if node.get("type") != "PrimitiveNode":
                continue
            named = node.get("widgets_values_named")
            values = node.get("widgets_values")
            if isinstance(named, dict) and "value" in named:
                value = named["value"]
            elif isinstance(values, list) and values:
                value = values[0]
            else:
                continue
            for target, slot in primitive_targets(node, graph):
                name = (slot.get("widget") or {}).get("name") or slot.get("name")
                if isinstance(name, str):
                    driven.setdefault(id(target), {})[name] = value
        for node in local:
            nodes.append({**node, "_driven": driven.get(id(node), {})})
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


def primitive_accepts(spec: list[Any], value: Any) -> bool:
    """A primitive replaced by a COMBO only counts for compatible saved values."""
    kind = spec[0]
    if kind == "STRING":
        return isinstance(value, str)
    if kind == "BOOLEAN":
        return isinstance(value, bool)
    if kind not in ("INT", "FLOAT") or type(value) not in (int, float):
        return False
    if kind == "INT" and type(value) is not int:
        return False
    meta = spec[1] if len(spec) > 1 and isinstance(spec[1], dict) else {}
    return not (
        (isinstance(meta.get("min"), (int, float)) and value < meta["min"])
        or (isinstance(meta.get("max"), (int, float)) and value > meta["max"])
    )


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

    def selections(values: dict[str, Any]) -> list[tuple[str, Any]]:
        effective = {**values, **node.get("_driven", {})}
        return [
            (name, value)
            for name, value in effective.items()
            if not isinstance(value, (dict, list))
            and _spec_is_combo(named_input_spec(schema, name, effective))
        ]

    # A newly added input may reuse a removed widget's position. Do not infer
    # additional selections from old slots when named selections are available.
    named = node.get("widgets_values_named")
    if isinstance(named, dict) and named:
        mapped = selections(named)
        if mapped:
            return mapped
    if schema.get("_incomplete"):
        return selections({})
    return selections({k: v for k, (v, _) in positional_widgets(node, schema).items()})


def changed_templates(templates_dir: Path, base_ref: str) -> set[str]:
    """Diff the PR merge against its first parent, including index-only edits."""

    def git(*args: str) -> str:
        return subprocess.check_output(["git", "-C", str(templates_dir), *args], encoding="utf-8")

    diff = git(
        "diff",
        "--relative",
        "--no-renames",
        "--name-only",
        "-z",
        "--diff-filter=AMT",
        base_ref,
        "HEAD",
        "--",
        "*.json",
    )
    changed = set(diff.split("\0"))
    if "index.json" in changed:
        before = index_versions(json.loads(git("show", f"{base_ref}:./index.json")))
        after = load_index_versions(templates_dir)
        changed.update(
            f"{name}.json"
            for name in before.keys() | after.keys()
            if name not in before or name not in after or before[name] != after[name]
        )
    return {path.name for path in iter_template_files(templates_dir) if path.name in changed}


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


def schema_options(spec: Any) -> list[Any] | None:
    """Return only a complete static set. An unknown list proves no exclusions."""
    if not spec:
        return None
    kind, meta = spec
    if isinstance(kind, list):
        return kind
    if kind == "COMBO":
        return meta.get("options")
    if kind == "COMFY_DYNAMICCOMBO_V3" and not meta.get("_keys_incomplete"):
        return [branch["key"] for branch in meta["options"]]
    return None


def option_supported(
    repo: GitRepo, ref: str, node_type: str, name: str, value: Any, ancestors: dict[str, Any]
) -> bool | None:
    """True/False for proven membership/absence, None for opaque historical code."""
    record = repo.node_index(ref).get(node_type)
    if record is None:
        return False
    schema = schema_for_node(repo, ref, record, node_type)
    if schema is not None:
        spec = named_input_spec(schema, name, ancestors)
        if spec is not None and not _spec_is_combo(spec):
            return primitive_accepts(spec, value)
        options = schema_options(spec)
        if options is not None:
            return combo_value_in_options(value, options)
        if spec is None and not schema.get("_incomplete"):
            return False
    combos = combos_for_node(repo, ref, record, node_type)
    options = lookup_static_combo_options(combos, name, ancestors)
    return combo_value_in_options(value, options) if options else None


def compute_template_floor(
    repo: GitRepo,
    master_ref: str,
    tags: list[tuple[tuple[int, int, int], str]],
    nodes: list[dict[str, Any]],
) -> Floor:
    floor = Floor()
    master_index = repo.node_index(master_ref)
    latest, latest_ref = tags[-1] if tags else ((0, 0, 0), "")
    common = {ref for _, ref in tags}
    missing_latest: dict[str, bool] = {}

    def require(
        label: str,
        supported: frozenset[str],
        api_node: bool,
        history: dict[str, bool | None] | None = None,
    ) -> None:
        common.intersection_update(supported)
        if latest_ref not in supported:
            missing_latest[label] = api_node
        first = next((tag for tag in tags if tag[1] in supported), None)
        if first and (floor.version is None or first[0] > floor.version):
            if history is not None and history[first[1]] is None:
                floor.raise_to(first[0], f"{label} unavailable before {first[1]}")
            else:
                floor.raise_to(first[0], f"{label} first appears in {first[1]}")

    nodes_by_type: dict[str, list[dict[str, Any]]] = {}
    for node in nodes:
        nodes_by_type.setdefault(str(node.get("type")), []).append(node)

    for node_type, instances in nodes_by_type.items():
        if node_type not in repo.node_support:
            repo.node_support[node_type] = frozenset(
                ref for _, ref in tags if node_type in repo.node_index(ref)
            )
        releases = repo.node_support[node_type]
        record = master_index.get(node_type)
        if record is None:
            if releases:  # Removed core node, not a third-party node.
                floor.missing_on_master.append(f"{node_type} is not on {master_ref}")
            continue
        require(node_type, releases, record.api_node)
        schema = schema_for_node(repo, master_ref, record, node_type)
        combos = combos_for_node(repo, master_ref, record, node_type)
        for node in instances:
            saved = dict(mapped_combo_values(node, schema))
            for name, value in saved.items():
                if value is None or value == "":
                    continue
                ancestors = selected_ancestors(name, saved)
                options = schema_options(named_input_spec(schema, name, ancestors))
                if options is None:
                    options = lookup_static_combo_options(combos, name, ancestors)
                if not options:
                    continue
                label = f"{node_type}.{name}={value}"
                if not combo_value_in_options(value, options):
                    floor.missing_on_master.append(
                        f"{label} does not exist in ComfyUI core; typo or removed option"
                    )
                    continue
                key = (node_type, name, repr(value), tuple(ancestors.items()))
                if key not in repo.option_support:
                    repo.option_support[key] = {
                        ref: option_supported(repo, ref, node_type, name, value, ancestors)
                        for ref in releases
                    }
                # Exclude only proven absences. A rewrite into static literals
                # does not establish when the feature was introduced.
                history = repo.option_support[key]
                possible = frozenset(ref for ref, state in history.items() if state is not False)
                require(label, possible, record.api_node, history)

    if floor.missing_on_master:
        return floor
    # Individual first appearances are lower bounds only. Releases can lose
    # and later regain a node, option, or branch.
    if common and floor.version is not None:
        version, ref = next(tag for tag in tags if tag[1] in common)
        if version > floor.version:
            floor.raise_to(version, f"first joint support for all nodes and options in {ref}")
    elif not common and missing_latest:
        # All requirements were verified on master. Only changes still needed
        # after the latest tag determine the unreleased minor/patch policy.
        for label, api_node in missing_latest.items():
            required = next_patch(latest) if api_node else next_minor(latest)
            kind = "partner API" if api_node else "core"
            floor.raise_to(
                required,
                f"{label} needs unreleased {kind} support; floor {format_semver(required)}",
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
        evidence = "; ".join(floor.evidence) if floor.evidence else "no core node/option floor"
        if floor.missing_on_master:
            detail = "; ".join(floor.missing_on_master)
            findings.append(
                Finding(
                    path=rel,
                    template=template,
                    current=declared_raw,
                    required="",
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
            for item in findings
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
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--base-ref", help="Block on workflows or index versions changed since REF.")
    scope.add_argument(
        "--blocking-files",
        type=Path,
        help=(
            "When set, validate only the listed template basenames or repo-relative "
            "paths and fail on their findings. Omit to scan the whole library and "
            "report findings as warnings."
        ),
    )
    parser.add_argument(
        "--full-scan",
        action="store_true",
        help="Also check unchanged templates as warnings, retaining PR errors.",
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
        if args.base_ref:
            blocking = changed_templates(templates_dir, args.base_ref)
        files = templates_to_check(templates_dir, None if args.full_scan else blocking)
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
