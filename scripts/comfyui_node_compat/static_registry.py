"""Statically scan a ComfyUI checkout for node definitions (no torch import)."""

from __future__ import annotations

import ast
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from models import NodeSpec

SCAN_RELATIVE_PATHS = (
    Path("nodes.py"),
    Path("comfy_extras"),
    Path("comfy_api_nodes"),
)


def _string_value(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _dict_string_keys(node: ast.AST | None) -> dict[str, ast.AST] | None:
    if not isinstance(node, ast.Dict):
        return None
    parsed: dict[str, ast.AST] = {}
    for key, value in zip(node.keys, node.values):
        key_str = _string_value(key)
        if key_str is not None:
            parsed[key_str] = value
    return parsed


def _class_name(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _extract_combo_options(field_node: ast.AST) -> list[str] | None:
    if isinstance(field_node, ast.Tuple) and field_node.elts:
        first = field_node.elts[0]
    elif isinstance(field_node, ast.List) and field_node.elts:
        first = field_node
    else:
        return None

    if isinstance(first, ast.List):
        options: list[str] = []
        for item in first.elts:
            value = _string_value(item)
            if value is not None:
                options.append(value)
        return options or None
    return None


def _apply_input_field(spec: NodeSpec, input_name: str, field_node: ast.AST) -> None:
    spec.inputs.add(input_name)
    options = _extract_combo_options(field_node)
    if options:
        spec.combo_options[input_name] = options


def _apply_input_group(spec: NodeSpec, group_node: ast.AST | None) -> None:
    group = _dict_string_keys(group_node)
    if not group:
        return
    for input_name, field_node in group.items():
        _apply_input_field(spec, input_name, field_node)


def _class_method(
    class_def: ast.ClassDef, name: str
) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    for node in class_def.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return node
    return None


def _input_types_return_dict(class_def: ast.ClassDef) -> ast.Dict | None:
    node = _class_method(class_def, "INPUT_TYPES")
    if not isinstance(node, ast.FunctionDef):
        return None
    for stmt in node.body:
        if isinstance(stmt, ast.Return) and isinstance(stmt.value, ast.Dict):
            return stmt.value
    return None


def input_types_return_dict_with_bases(
    class_def: ast.ClassDef, classes: dict[str, ast.ClassDef]
) -> tuple[ast.FunctionDef | ast.AsyncFunctionDef | None, ast.Dict | None]:
    """The effective ``INPUT_TYPES`` method (including inherited ones) and its dict."""
    resolved = class_method_with_bases(class_def, "INPUT_TYPES", classes)
    method = resolved[1] if resolved is not None else None
    if not isinstance(method, ast.FunctionDef):
        return method, None
    for stmt in method.body:
        if isinstance(stmt, ast.Return) and isinstance(stmt.value, ast.Dict):
            return method, stmt.value
    return method, None


def _const_bool(node: ast.AST | None) -> bool | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, bool):
        return node.value
    return None


def _display_name_is_deprecated(display_name: str | None) -> bool:
    return bool(display_name and "DEPRECATED" in display_name.upper())


def _is_schema_call(node: ast.Call) -> bool:
    return _class_name(node.func) == "Schema"


def _class_attr_value(class_def: ast.ClassDef, attr: str) -> ast.AST | None:
    for node in class_def.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == attr:
                    return node.value
        elif isinstance(node, ast.AnnAssign):
            if isinstance(node.target, ast.Name) and node.target.id == attr:
                return node.value
    return None


def class_mro(
    class_def: ast.ClassDef, classes: dict[str, ast.ClassDef]
) -> list[ast.ClassDef]:
    """Class + its in-module ancestors, Python C3 order (best effort)."""

    def linearize(cls: ast.ClassDef, active: frozenset[str]) -> list[ast.ClassDef]:
        if cls.name in active:
            return [cls]
        bases = [
            classes[name]
            for name in (_class_name(base) for base in cls.bases)
            if name in classes
        ]
        seqs: list[list[ast.ClassDef]] = [[cls]]
        seqs.extend(linearize(base, active | {cls.name}) for base in bases)
        seqs.append(list(bases))
        seqs = [list(seq) for seq in seqs if seq]
        merged: list[ast.ClassDef] = []
        while seqs:
            for seq in seqs:
                head = seq[0]
                if not any(head in other[1:] for other in seqs):
                    break
            else:
                # Inconsistent hierarchy: keep the first sequence's order.
                merged.append(seqs[0][0])
                seqs[0] = seqs[0][1:]
                seqs = [seq for seq in seqs if seq]
                continue
            merged.append(head)
            seqs = [[item for item in seq if item is not head] for seq in seqs]
            seqs = [seq for seq in seqs if seq]
        return merged

    result: list[ast.ClassDef] = []
    for cls in linearize(class_def, frozenset()):
        if cls not in result:
            result.append(cls)
    return result


def class_method_with_bases(
    class_def: ast.ClassDef, name: str, classes: dict[str, ast.ClassDef]
) -> tuple[ast.ClassDef, ast.FunctionDef | ast.AsyncFunctionDef] | None:
    """The effective method and the class in the hierarchy that defines it."""
    for cls in class_mro(class_def, classes):
        method = _class_method(cls, name)
        if method is not None:
            return cls, method
    return None


def class_attr_with_bases(
    class_def: ast.ClassDef, attr: str, classes: dict[str, ast.ClassDef]
) -> ast.AST | None:
    for cls in class_mro(class_def, classes):
        value = _class_attr_value(cls, attr)
        if value is not None:
            return value
    return None


def _class_is_api_node(class_def: ast.ClassDef, *, file_path: Path) -> bool:
    if "comfy_api_nodes" in file_path.parts:
        return True
    if _const_bool(_class_attr_value(class_def, "API_NODE")) is True:
        return True
    if _const_bool(_class_attr_value(class_def, "is_api_node")) is True:
        return True
    for node in class_def.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if node.name != "define_schema":
            continue
        for child in ast.walk(node):
            if not isinstance(child, ast.Call) or not _is_schema_call(child):
                continue
            for kw in child.keywords:
                if kw.arg == "is_api_node" and _const_bool(kw.value) is True:
                    return True
    return False


def _class_marks_deprecated(class_def: ast.ClassDef) -> bool:
    """True if the class marks itself deprecated via V3 Schema or class attrs."""
    if _const_bool(_class_attr_value(class_def, "is_deprecated")) is True:
        return True
    if _const_bool(_class_attr_value(class_def, "DEPRECATED")) is True:
        return True
    display_name = _string_value(_class_attr_value(class_def, "display_name"))
    if _display_name_is_deprecated(display_name):
        return True

    for node in class_def.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if node.name != "define_schema":
            continue
        for child in ast.walk(node):
            if not isinstance(child, ast.Call) or not _is_schema_call(child):
                continue
            meta = _schema_call_meta(child)
            if meta is not None and meta[2]:
                return True
    return False


def _schema_call_meta(call: ast.Call) -> tuple[str, str | None, bool, bool] | None:
    """Extract (node_id, display_name, deprecated, is_api_node) from IO.Schema(...)."""
    kwargs = {kw.arg: kw.value for kw in call.keywords if kw.arg}
    node_id = _string_value(kwargs.get("node_id"))
    if not node_id:
        return None
    display_name = _string_value(kwargs.get("display_name"))
    deprecated = _const_bool(kwargs.get("is_deprecated")) is True
    deprecated = deprecated or _display_name_is_deprecated(display_name)
    is_api_node = _const_bool(kwargs.get("is_api_node")) is True
    return node_id, display_name, deprecated, is_api_node


def _upsert_node_spec(
    specs: dict[str, NodeSpec],
    node_id: str,
    *,
    display_name: str | None,
    deprecated: bool,
    api_node: bool | None = None,
) -> None:
    existing = specs.get(node_id)
    if existing is None:
        specs[node_id] = NodeSpec(
            node_type=node_id,
            api_node=bool(api_node),
            deprecated=deprecated,
            display_name=display_name,
        )
        return
    if display_name:
        existing.display_name = display_name
    if deprecated:
        existing.deprecated = True
    if api_node is True:
        existing.api_node = True


def _parse_python_file(
    path: Path,
) -> tuple[dict[str, str], dict[str, str], dict[str, ast.ClassDef]]:
    source = path.read_text(encoding="utf-8-sig")
    tree = ast.parse(source, filename=str(path))

    mappings: dict[str, str] = {}
    display_mappings: dict[str, str] = {}
    classes: dict[str, ast.ClassDef] = {}

    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            classes[node.name] = node

    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if not isinstance(target, ast.Name):
                    continue
                if target.id == "NODE_CLASS_MAPPINGS":
                    parsed = _dict_string_keys(node.value)
                    if parsed:
                        for node_type, class_node in parsed.items():
                            class_name = _class_name(class_node)
                            if class_name:
                                mappings[node_type] = class_name
                elif target.id == "NODE_DISPLAY_NAME_MAPPINGS":
                    parsed = _dict_string_keys(node.value)
                    if parsed:
                        for node_type, display_node in parsed.items():
                            display_name = _string_value(display_node)
                            if display_name:
                                display_mappings[node_type] = display_name

    return mappings, display_mappings, classes


def _iter_scan_files(comfyui_dir: Path) -> list[Path]:
    files: list[Path] = []
    nodes_py = comfyui_dir / "nodes.py"
    if nodes_py.is_file():
        files.append(nodes_py)

    for relative in SCAN_RELATIVE_PATHS[1:]:
        root = comfyui_dir / relative
        if root.is_dir():
            files.extend(sorted(root.rglob("*.py")))
    return files


def _register_v3_nodes(path: Path, specs: dict[str, NodeSpec], warnings: list[str]) -> None:
    """Register ComfyUI V3 nodes from Schema(...) and class-level node_id attrs.

    Deprecation is detected from:
    - Schema(..., is_deprecated=True)  — preferred modern flag
    - class attribute is_deprecated / DEPRECATED = True
    - display_name containing "DEPRECATED" (legacy)
    """
    try:
        source = path.read_text(encoding="utf-8-sig")
        tree = ast.parse(source, filename=str(path))
    except OSError as exc:
        warnings.append(f"{path}: {exc}")
        return
    except SyntaxError as exc:
        warnings.append(f"{path}: syntax error: {exc}")
        return

    api_default = "comfy_api_nodes" in path.parts

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not _is_schema_call(node):
            continue
        meta = _schema_call_meta(node)
        if meta is None:
            continue
        node_id, display_name, deprecated, schema_api_node = meta
        _upsert_node_spec(
            specs,
            node_id,
            display_name=display_name,
            deprecated=deprecated,
            api_node=True if api_default or schema_api_node else None,
        )

    for class_def in (n for n in tree.body if isinstance(n, ast.ClassDef)):
        node_id = _string_value(_class_attr_value(class_def, "node_id"))
        if not node_id:
            continue
        display_name = _string_value(_class_attr_value(class_def, "display_name"))
        deprecated = _class_marks_deprecated(class_def)
        _upsert_node_spec(
            specs,
            node_id,
            display_name=display_name,
            deprecated=deprecated,
            api_node=True if api_default or _class_is_api_node(class_def, file_path=path) else None,
        )


def build_specs_static(comfyui_dir: Path) -> tuple[dict[str, NodeSpec], list[str]]:
    """Parse ComfyUI Python sources without importing them."""
    warnings: list[str] = []
    comfyui_dir = comfyui_dir.resolve()
    if not (comfyui_dir / "nodes.py").is_file():
        raise FileNotFoundError(f"Could not find nodes.py under {comfyui_dir}")

    specs: dict[str, NodeSpec] = {}
    pending: list[tuple[str, str, ast.ClassDef | None, Path]] = []

    for path in _iter_scan_files(comfyui_dir):
        try:
            mappings, display_mappings, classes = _parse_python_file(path)
        except SyntaxError as exc:
            warnings.append(f"{path}: syntax error: {exc}")
            continue

        for node_type, class_name in mappings.items():
            pending.append((node_type, class_name, classes.get(class_name), path))

        for node_type, display_name in display_mappings.items():
            _upsert_node_spec(
                specs,
                node_type,
                display_name=display_name,
                deprecated=_display_name_is_deprecated(display_name),
            )

        # V3 Schema / class-level node_id (comfy_api_nodes + comfy_extras, etc.)
        _register_v3_nodes(path, specs, warnings)

    for node_type, _class_name, class_def, path in pending:
        existing = specs.get(node_type)
        if existing is not None and existing.inputs:
            if class_def is not None and _class_marks_deprecated(class_def):
                existing.deprecated = True
            continue

        display_name = existing.display_name if existing is not None else None
        if class_def is not None:
            class_display = _string_value(_class_attr_value(class_def, "display_name"))
            if class_display:
                display_name = class_display

        deprecated = bool(existing.deprecated) if existing is not None else False
        deprecated = deprecated or _display_name_is_deprecated(display_name)
        if class_def is not None:
            deprecated = deprecated or _class_marks_deprecated(class_def)

        api_node = (
            _class_is_api_node(class_def, file_path=path)
            if class_def
            else "comfy_api_nodes" in path.parts
        )
        if existing is not None and existing.api_node:
            api_node = True

        spec = NodeSpec(
            node_type=node_type,
            api_node=api_node,
            deprecated=deprecated,
            display_name=display_name,
        )

        if class_def is not None:
            input_types = _input_types_return_dict(class_def)
            if input_types is None:
                # V3 nodes use define_schema instead of INPUT_TYPES — already registered.
                if not any(
                    isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and n.name == "define_schema"
                    for n in class_def.body
                ):
                    warnings.append(
                        f"{node_type}: static scan could not parse INPUT_TYPES in {path.name}"
                    )
            else:
                groups = _dict_string_keys(input_types)
                if groups:
                    _apply_input_group(spec, groups.get("required"))
                    _apply_input_group(spec, groups.get("optional"))
        else:
            warnings.append(f"{node_type}: class not found while scanning {path}")

        # Preserve any earlier schema-driven deprecation/api flags if we replace the spec.
        if existing is not None:
            if existing.deprecated:
                spec.deprecated = True
            if existing.api_node:
                spec.api_node = True
            if existing.display_name and not spec.display_name:
                spec.display_name = existing.display_name
            if existing.inputs and not spec.inputs:
                spec.inputs = existing.inputs
                spec.combo_options = existing.combo_options

        specs[node_type] = spec

    return specs, warnings


# ---------------------------------------------------------------------------
# Static COMBO option lists (no torch, no /object_info)
# ---------------------------------------------------------------------------

_UNKNOWN = object()
_DEFAULT_CLASS_NAMES = frozenset({"cls", "self"})


def method_class_names(
    func: ast.FunctionDef | ast.AsyncFunctionDef | None,
) -> frozenset[str]:
    """Names that refer to the class inside ``INPUT_TYPES`` / ``define_schema``.

    Legacy nodes often write ``def INPUT_TYPES(s):`` and then ``s.CONST``.
    """
    names = set(_DEFAULT_CLASS_NAMES)
    if func is not None:
        args = [*func.args.posonlyargs, *func.args.args]
        if args:
            names.add(args[0].arg)
    return frozenset(names)


def _const_scalar(node: ast.AST | None) -> object:
    if isinstance(node, ast.Constant) and isinstance(node.value, (str, int, float)):
        if isinstance(node.value, bool):
            return _UNKNOWN
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        inner = _const_scalar(node.operand)
        if isinstance(inner, (int, float)):
            return -inner
    return _UNKNOWN


def resolve_static_value(
    node: ast.AST | None,
    env: dict[str, object],
    class_env: dict[str, object] | None = None,
    class_names: frozenset[str] | None = None,
) -> object:
    """Resolve a literal / constant expression, or ``_UNKNOWN`` if it is runtime-only."""
    if node is None:
        return _UNKNOWN
    owners = class_names if class_names is not None else _DEFAULT_CLASS_NAMES
    scalar = _const_scalar(node)
    if scalar is not _UNKNOWN:
        return scalar
    if isinstance(node, ast.Name):
        if node.id in {"True", "False", "None"}:
            return _UNKNOWN
        # A method does not close over its class namespace. Only explicit
        # attributes (cls.X, s.X) can read it. Class bodies merge scopes below.
        return env.get(node.id, _UNKNOWN)
    if isinstance(node, ast.Attribute):
        owner = node.value
        if isinstance(owner, ast.Name) and owner.id in owners and class_env is not None:
            return class_env.get(node.attr, _UNKNOWN)
        if isinstance(owner, ast.Name):
            keyed = env.get(f"{owner.id}.{node.attr}", _UNKNOWN)
            if keyed is not _UNKNOWN:
                return keyed
        return _UNKNOWN
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        items: list[object] = []
        for elt in node.elts:
            if isinstance(elt, ast.Starred):
                inner = resolve_static_value(elt.value, env, class_env, owners)
                if not isinstance(inner, (list, tuple)):
                    return _UNKNOWN
                items.extend(inner)
                continue
            value = resolve_static_value(elt, env, class_env, owners)
            if value is _UNKNOWN:
                return _UNKNOWN
            items.append(value)
        return items
    if isinstance(node, ast.Dict):
        parsed: dict[object, object] = {}
        for key_node, value_node in zip(node.keys, node.values):
            if key_node is None:
                return _UNKNOWN
            key = resolve_static_value(key_node, env, class_env, owners)
            value = resolve_static_value(value_node, env, class_env, owners)
            if key is _UNKNOWN or value is _UNKNOWN:
                return _UNKNOWN
            try:
                parsed[key] = value
            except TypeError:
                return _UNKNOWN
        return parsed
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = resolve_static_value(node.left, env, class_env, owners)
        right = resolve_static_value(node.right, env, class_env, owners)
        if isinstance(left, list) and isinstance(right, list):
            return left + right
        if isinstance(left, str) and isinstance(right, str):
            return left + right
        return _UNKNOWN
    if isinstance(node, ast.JoinedStr):
        parts: list[str] = []
        for value in node.values:
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                parts.append(value.value)
                continue
            if isinstance(value, ast.FormattedValue):
                if value.conversion != -1 or value.format_spec is not None:
                    return _UNKNOWN
                resolved = resolve_static_value(value.value, env, class_env, owners)
                if resolved is _UNKNOWN:
                    return _UNKNOWN
                parts.append(str(resolved))
                continue
            return _UNKNOWN
        return "".join(parts)
    if isinstance(node, ast.Call):
        func_name = _class_name(node.func)
        if func_name in {"list", "tuple"} and len(node.args) == 1 and not node.keywords:
            inner = resolve_static_value(node.args[0], env, class_env, owners)
            if isinstance(inner, (list, tuple)):
                return list(inner)
            return _UNKNOWN
        if func_name == "sorted" and len(node.args) == 1:
            inner = resolve_static_value(node.args[0], env, class_env, owners)
            if isinstance(inner, list) and all(
                isinstance(item, (str, int, float)) for item in inner
            ):
                try:
                    return sorted(inner)
                except TypeError:
                    return _UNKNOWN
            return _UNKNOWN
        if func_name == "range" and 1 <= len(node.args) <= 3 and not node.keywords:
            args = [_const_scalar(arg) for arg in node.args]
            if any(not isinstance(arg, int) for arg in args):
                return _UNKNOWN
            try:
                return list(range(*args))  # type: ignore[arg-type]
            except (TypeError, ValueError):
                return _UNKNOWN
        return _UNKNOWN
    if isinstance(node, (ast.ListComp, ast.GeneratorExp, ast.SetComp)):
        return _resolve_comprehension(node, env, class_env, owners)
    return _UNKNOWN


def _resolve_comprehension(
    node: ast.ListComp | ast.GeneratorExp | ast.SetComp,
    env: dict[str, object],
    class_env: dict[str, object] | None,
    class_names: frozenset[str] | None = None,
) -> object:
    if len(node.generators) != 1:
        return _UNKNOWN
    gen = node.generators[0]
    if gen.ifs or gen.is_async or not isinstance(gen.target, ast.Name):
        return _UNKNOWN
    iterable = resolve_static_value(gen.iter, env, class_env, class_names)
    if not isinstance(iterable, (list, tuple)):
        return _UNKNOWN
    items: list[object] = []
    local = dict(env)
    for item in iterable:
        local[gen.target.id] = item
        value = resolve_static_value(node.elt, local, class_env, class_names)
        if value is _UNKNOWN:
            return _UNKNOWN
        items.append(value)
    return items


@dataclass
class _SchemaInputs:
    """Construction-time bindings, including references to mutable option lists."""

    node_id: str | None
    inputs: ast.AST | None
    env: dict[str, object]
    class_env: dict[str, object]
    ast_env: InputBindings


InputBindings = dict[str, ast.AST | _SchemaInputs]


def input_bindings(
    node: ast.AST | None,
    env: dict[str, object],
    class_env: dict[str, object],
    ast_env: InputBindings,
) -> _SchemaInputs:
    """Resolve stored input constructors with the bindings they actually received."""
    if isinstance(node, ast.Name):
        stored = ast_env.get(node.id)
        if isinstance(stored, _SchemaInputs):
            return stored
        if stored is not None:
            node = stored
    return _SchemaInputs(None, node, env, class_env, ast_env)


def _walk_bindings(
    node: ast.AST, shadowed: frozenset[str] = frozenset()
) -> Iterator[tuple[ast.AST, frozenset[str]]]:
    """Walk expressions with the loop variables local to each comprehension."""
    if isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
        for gen in node.generators:
            # The iterable runs before the loop target is bound. Filters and
            # later generators see that target, including unpacked names.
            yield from _walk_bindings(gen.iter, shadowed)
            shadowed = shadowed.union(
                t.id
                for t in ast.walk(gen.target)
                if isinstance(t, ast.Name) and isinstance(t.ctx, ast.Store)
            )
            yield from _walk_bindings(gen.target, shadowed)
            for condition in gen.ifs:
                yield from _walk_bindings(condition, shadowed)
        if isinstance(node, ast.DictComp):
            yield from _walk_bindings(node.key, shadowed)
            yield from _walk_bindings(node.value, shadowed)
        else:
            yield from _walk_bindings(node.elt, shadowed)
        return
    yield node, shadowed
    for child in ast.iter_child_nodes(node):
        yield from _walk_bindings(child, shadowed)


def _assign_env_from_body(
    body: list[ast.stmt],
    env: dict[str, object],
    class_env: dict[str, object] | None = None,
    *,
    attr_env: dict[str, object] | None = None,
    attr_owners: frozenset[str] | None = None,
    ast_env: InputBindings | None = None,
    captured: list[_SchemaInputs] | None = None,
) -> None:
    bindings = env if class_env is None else class_env
    owners = attr_owners if attr_owners is not None else _DEFAULT_CLASS_NAMES

    def class_attr_ref(node: ast.AST) -> str | None:
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id in owners
        ):
            return node.attr
        return None

    def invalidate(target: ast.AST, shadowed: frozenset[str], *, mutation: bool) -> None:
        owner = target.value if isinstance(target, ast.Attribute) else target
        if isinstance(owner, ast.Name) and owner.id in shadowed:
            return
        if isinstance(target, ast.Name):
            scope, key = bindings, target.id
            if ast_env is not None:
                # Input lists containing calls have no literal value. Track their
                # initializer identity separately, including aliases of the list.
                expr = ast_env.pop(key, None)
                if mutation and expr is not None:
                    for mapping in [ast_env, *(s.ast_env for s in captured or ())]:
                        for alias in [k for k, v in mapping.items() if v is expr]:
                            del mapping[alias]
        else:
            attr = class_attr_ref(target)
            if attr is None or attr_env is None:
                return
            scope, key = attr_env, attr
        old = scope.get(key)
        scope[key] = _UNKNOWN
        # Rebinding or deleting one name leaves other references intact.
        if mutation and isinstance(old, (list, dict)):
            namespaces = [bindings, attr_env or {}]
            for schema in captured or ():
                namespaces.extend((schema.env, schema.class_env))
            for namespace in namespaces:
                for name, value in namespace.items():
                    if value is old:
                        namespace[name] = _UNKNOWN

    for stmt in body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        # Evaluate the right-hand side (including calls such as inputs.pop())
        # before rebinding simple names. Conditional writes remain unknown.
        expression: ast.AST = stmt
        targets = []
        if isinstance(stmt, (ast.Assign, ast.AnnAssign)) and stmt.value is not None:
            lhs = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
            if all(isinstance(t, ast.Name) for t in lhs):
                targets = lhs
                expression = stmt.value
        for node, shadowed in _walk_bindings(expression):
            if isinstance(node, ast.AugAssign):
                invalidate(node.target, shadowed, mutation=True)
            elif isinstance(node, (ast.Name, ast.Attribute, ast.Subscript)) and isinstance(
                node.ctx, (ast.Store, ast.Del)
            ):
                if isinstance(node, ast.Subscript):
                    invalidate(node.value, shadowed, mutation=True)
                else:
                    invalidate(node, shadowed, mutation=False)
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if node.func.attr in {
                    "append",
                    "extend",
                    "insert",
                    "remove",
                    "pop",
                    "clear",
                    "update",
                    "reverse",
                    "sort",
                    "setdefault",
                    "popitem",
                }:
                    invalidate(node.func.value, shadowed, mutation=True)
        if targets:
            scope = env if class_env is None else {**env, **class_env}
            value = resolve_static_value(expression, scope, attr_env, owners)
            initializer = expression
            if ast_env is not None and isinstance(expression, ast.Name):
                initializer = ast_env.get(expression.id)
            elif (
                ast_env is not None
                and attr_env is not None
                and captured is not None
                and isinstance(expression, (ast.List, ast.Tuple, ast.Call))
            ):
                # The list or individual input is constructed now, possibly
                # long before Schema(inputs=...) reads it. Keep aliases shared.
                initializer = _SchemaInputs(
                    None, expression, bindings.copy(), attr_env.copy(), ast_env.copy()
                )
                captured.append(initializer)
            for target in targets:
                bindings[target.id] = value
                if ast_env is not None:
                    if initializer is None:
                        ast_env.pop(target.id, None)
                    else:
                        ast_env[target.id] = initializer


def module_static_env(
    tree: ast.AST, ast_env: InputBindings | None = None
) -> dict[str, object]:
    env: dict[str, object] = {}
    if isinstance(tree, ast.Module):
        _assign_env_from_body(tree.body, env, ast_env=ast_env)
    return env


def iter_schema_inputs(
    method: ast.FunctionDef | ast.AsyncFunctionDef,
    env: dict[str, object],
    class_env: dict[str, object],
    class_names: frozenset[str],
    ast_env: InputBindings | None = None,
) -> Iterator[_SchemaInputs]:
    """Keep call-time bindings but discard lists mutated before the method returns."""
    captured: list[_SchemaInputs] = []
    schemas: list[_SchemaInputs] = []
    local_env = env.copy()
    local_ast = dict(ast_env or {})

    def apply_writes(stmt: ast.stmt) -> None:
        _assign_env_from_body(
            [stmt],
            local_env,
            attr_env=class_env,
            attr_owners=class_names,
            ast_env=local_ast,
            captured=captured,
        )

    for stmt in method.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        # A nested call may follow a write in the same conditional block.
        # Discard uncertain bindings before reading schemas in that block.
        compound = hasattr(stmt, "body") or isinstance(stmt, ast.Match)
        if compound:
            apply_writes(stmt)
        for call in ast.walk(stmt):
            if not isinstance(call, ast.Call) or not _is_schema_call(call):
                continue
            node_id = resolve_static_value(
                _call_keyword(call, "node_id"), local_env, class_env, class_names
            )
            # Combo.Input retains the list by reference. Shallow copies protect
            # bindings from reassignment while preserving identity for mutations.
            schema = _SchemaInputs(
                node_id if isinstance(node_id, str) else None,
                _call_keyword(call, "inputs"),
                local_env.copy(),
                class_env.copy(),
                local_ast.copy(),
            )
            captured.append(schema)
            schemas.append(schema)
        if isinstance(stmt, ast.Return):
            break
        if not compound:
            apply_writes(stmt)
    yield from schemas


def class_static_env(class_def: ast.ClassDef, module_env: dict[str, object]) -> dict[str, object]:
    class_env: dict[str, object] = {}
    _assign_env_from_body(class_def.body, module_env, class_env)
    return class_env


def class_env_with_bases(
    class_def: ast.ClassDef,
    module_env: dict[str, object],
    classes: dict[str, ast.ClassDef],
) -> dict[str, object]:
    """Class attributes visible on ``class_def``, including inherited ones."""
    class_env: dict[str, object] = {}
    for cls in reversed(class_mro(class_def, classes)):
        class_env.update(class_static_env(cls, module_env))
    return class_env


def static_combo_options(
    node: ast.AST | None,
    env: dict[str, object],
    class_env: dict[str, object] | None = None,
    class_names: frozenset[str] | None = None,
) -> list[object] | None:
    """Return a fully static option list, or ``None`` when the list is runtime-populated."""
    resolved = resolve_static_value(node, env, class_env, class_names)
    if not isinstance(resolved, list) or not resolved:
        return None
    options: list[object] = []
    for item in resolved:
        if isinstance(item, bool) or not isinstance(item, (str, int, float)):
            return None
        options.append(item)
    return options


def _legacy_combo_list_node(field_node: ast.AST) -> ast.AST | None:
    if isinstance(field_node, ast.Tuple) and field_node.elts:
        first = field_node.elts[0]
        if isinstance(
            first, (ast.List, ast.Tuple, ast.Name, ast.Attribute, ast.Call, ast.BinOp, ast.ListComp)
        ):
            return first
        return None
    if isinstance(field_node, ast.List):
        return field_node
    return None


def _call_keyword(call: ast.Call, name: str) -> ast.AST | None:
    for kw in call.keywords:
        if kw.arg == name:
            return kw.value
    return None


def _is_combo_input_call(call: ast.Call) -> bool:
    func = call.func
    if not isinstance(func, ast.Attribute) or func.attr != "Input":
        return False
    owner = func.value
    if isinstance(owner, ast.Attribute) and owner.attr == "Combo":
        return True
    return isinstance(owner, ast.Name) and owner.id == "Combo"


def _is_dynamic_combo_input_call(call: ast.Call) -> bool:
    func = call.func
    if not isinstance(func, ast.Attribute) or func.attr != "Input":
        return False
    owner = func.value
    if isinstance(owner, ast.Attribute) and owner.attr == "DynamicCombo":
        return True
    return isinstance(owner, ast.Name) and owner.id == "DynamicCombo"


def _is_dynamic_combo_option_call(call: ast.Call) -> bool:
    func = call.func
    if not isinstance(func, ast.Attribute) or func.attr != "Option":
        return False
    owner = func.value
    if isinstance(owner, ast.Attribute) and owner.attr == "DynamicCombo":
        return True
    return isinstance(owner, ast.Name) and owner.id == "DynamicCombo"


def _combo_input_name(call: ast.Call) -> str | None:
    if call.args:
        return _string_value(call.args[0])
    return _string_value(_call_keyword(call, "id") or _call_keyword(call, "name"))


def _merge_combo_options(out: dict[str, list[object]], name: str, options: list[object]) -> None:
    existing = out.get(name)
    if not existing:
        out[name] = list(options)
        return
    for option in options:
        if option not in existing:
            existing.append(option)


def _record_combo(
    out: dict[str, list[object]],
    name: str,
    options_node: ast.AST | None,
    env: dict[str, object],
    class_env: dict[str, object] | None,
    class_names: frozenset[str] | None = None,
) -> None:
    options = static_combo_options(options_node, env, class_env, class_names)
    if options:
        out[name] = options


def _dynamic_combo_option_key(call: ast.Call) -> str | None:
    if call.args:
        return _string_value(call.args[0])
    return _string_value(_call_keyword(call, "key") or _call_keyword(call, "id"))


def _dynamic_combo_option_keys(options_node: ast.AST | None) -> list[str] | None:
    if not isinstance(options_node, (ast.List, ast.Tuple)):
        return None
    keys: list[str] = []
    for elt in options_node.elts:
        if not isinstance(elt, ast.Call) or not _is_dynamic_combo_option_call(elt):
            return None
        key = _dynamic_combo_option_key(elt)
        if key is None:
            return None
        keys.append(key)
    return keys


def _collect_v3_combos_from_inputs(
    inputs_node: ast.AST | None,
    env: dict[str, object],
    class_env: dict[str, object],
    out: dict[str, list[object]],
    ast_env: InputBindings,
    class_names: frozenset[str] | None = None,
) -> None:
    group = input_bindings(inputs_node, env, class_env, ast_env)
    if not isinstance(group.inputs, (ast.List, ast.Tuple)):
        return
    for item in group.inputs.elts:
        bound = input_bindings(item, group.env, group.class_env, group.ast_env)
        elt = bound.inputs
        if not isinstance(elt, ast.Call):
            continue
        name = _combo_input_name(elt)
        if not name:
            continue
        if _is_combo_input_call(elt):
            options_node = _call_keyword(elt, "options")
            if options_node is None and len(elt.args) >= 2:
                options_node = elt.args[1]
            _record_combo(out, name, options_node, bound.env, bound.class_env, class_names)
            continue
        if _is_dynamic_combo_input_call(elt):
            options_node = _call_keyword(elt, "options")
            if options_node is None and len(elt.args) >= 2:
                options_node = elt.args[1]
            keys = _dynamic_combo_option_keys(options_node)
            if keys:
                out[name] = keys
            if not isinstance(options_node, (ast.List, ast.Tuple)):
                continue
            for option in options_node.elts:
                if not isinstance(option, ast.Call) or not _is_dynamic_combo_option_call(option):
                    continue
                nested = None
                if len(option.args) >= 2:
                    nested = option.args[1]
                nested = nested or _call_keyword(option, "inputs")
                key = _dynamic_combo_option_key(option)
                nested_found: dict[str, list[object]] = {}
                _collect_v3_combos_from_inputs(
                    nested, bound.env, bound.class_env, nested_found, bound.ast_env, class_names
                )
                for nested_name, nested_options in nested_found.items():
                    if key:
                        out[f"{name}.{key}.{nested_name}"] = list(nested_options)
                    # Parent-qualified union matches saved widget names (``format.bit_depth``).
                    _merge_combo_options(out, f"{name}.{nested_name}", nested_options)


def extract_static_combos_from_tree(tree: ast.AST) -> dict[str, dict[str, list[object]]]:
    """``{node_type: {input_name: [options...]}}`` for fully static COMBO inputs."""
    if not isinstance(tree, ast.Module):
        return {}
    env = module_static_env(tree)
    classes = {node.name: node for node in tree.body if isinstance(node, ast.ClassDef)}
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

    combos: dict[str, dict[str, list[object]]] = {}

    def add(node_type: str, inputs: dict[str, list[object]]) -> None:
        if not inputs:
            return
        combos.setdefault(node_type, {}).update(inputs)

    for node_type, class_name in mappings.items():
        class_def = classes.get(class_name)
        if class_def is None:
            continue
        class_env = class_env_with_bases(class_def, env, classes)
        input_fn, input_types = input_types_return_dict_with_bases(class_def, classes)
        class_names = method_class_names(input_fn)
        local_env = env.copy()
        if input_fn:
            _assign_env_from_body(
                input_fn.body, local_env, attr_env=class_env, attr_owners=class_names
            )
        if input_types is None:
            continue
        groups = _dict_string_keys(input_types) or {}
        found: dict[str, list[object]] = {}
        for group_name in ("required", "optional"):
            group = _dict_string_keys(groups.get(group_name))
            if not group:
                continue
            for input_name, field_node in group.items():
                list_node = _legacy_combo_list_node(field_node)
                if list_node is None:
                    continue
                _record_combo(found, input_name, list_node, local_env, class_env, class_names)
        add(node_type, found)

    for class_def in classes.values():
        node_id = _string_value(class_attr_with_bases(class_def, "node_id", classes))
        schema_id = None
        class_env = class_env_with_bases(class_def, env, classes)
        found = {}
        resolved = class_method_with_bases(class_def, "define_schema", classes)
        if resolved is None:
            continue
        item = resolved[1]
        class_names = method_class_names(item)
        for call in iter_schema_inputs(item, env, class_env, class_names):
            schema_id = call.node_id or schema_id
            _collect_v3_combos_from_inputs(
                call.inputs, call.env, call.class_env, found, call.ast_env, class_names
            )
        node_type = schema_id or node_id
        if node_type:
            add(node_type, found)

    # Schema(...) calls that are not inside a scanned class still register node_id;
    # combo extraction needs the class body, so those are covered above.
    return combos


def selected_ancestors(input_name: str, values: dict[str, object]) -> dict[str, object]:
    """Selections keyed by saved names, e.g. outer and outer.inner."""
    parts = input_name.split(".")
    prefixes = (".".join(parts[:i]) for i in range(1, len(parts)))
    return {key: values[key] for key in prefixes if key in values}


def lookup_static_combo_options(
    node_map: dict[str, list[object]] | None,
    input_name: str,
    selections: dict[str, object] | None = None,
) -> list[object] | None:
    """Never substitute a sibling's static list for an unknown runtime branch."""
    if not node_map:
        return None
    if "." not in input_name:
        return node_map.get(input_name)
    parts = input_name.split(".")
    path = []
    for i, part in enumerate(parts[:-1], 1):
        key = (selections or {}).get(".".join(parts[:i]))
        if not isinstance(key, str):
            return None
        path.extend((part, key))
    return node_map.get(".".join([*path, parts[-1]]))


def extract_static_combos_from_source(
    source: str, filename: str = "<unknown>"
) -> dict[str, dict[str, list[object]]]:
    tree = ast.parse(source.lstrip("\ufeff"), filename=filename)
    return extract_static_combos_from_tree(tree)


def merge_combo_maps(
    dest: dict[str, dict[str, list[object]]],
    src: dict[str, dict[str, list[object]]],
) -> None:
    for node_type, inputs in src.items():
        dest.setdefault(node_type, {}).update(inputs)


def build_static_combo_map(comfyui_dir: Path) -> dict[str, dict[str, list[object]]]:
    """Scan a ComfyUI checkout for COMBO inputs whose options are fully static."""
    comfyui_dir = comfyui_dir.resolve()
    if not (comfyui_dir / "nodes.py").is_file():
        raise FileNotFoundError(f"Could not find nodes.py under {comfyui_dir}")
    combos: dict[str, dict[str, list[object]]] = {}
    for path in _iter_scan_files(comfyui_dir):
        try:
            source = path.read_text(encoding="utf-8-sig")
            merge_combo_maps(combos, extract_static_combos_from_source(source, filename=str(path)))
        except (OSError, SyntaxError, TypeError, ValueError):
            continue
    return combos


def registered_node_ids_from_source(source: str, filename: str = "<unknown>") -> set[str]:
    """Node type names registered in a source file (legacy mappings + V3 node_id)."""
    tree = ast.parse(source.lstrip("\ufeff"), filename=filename)
    ids: set[str] = set()
    if not isinstance(tree, ast.Module):
        return ids
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "NODE_CLASS_MAPPINGS":
                    parsed = _dict_string_keys(node.value)
                    if parsed:
                        ids.update(parsed)
        if isinstance(node, ast.Call) and _is_schema_call(node):
            meta = _schema_call_meta(node)
            if meta is not None:
                ids.add(meta[0])
    # Some V3 families register cls.NODE_ID through an inherited schema.
    schema_families = set()
    for class_def in (n for n in tree.body if isinstance(n, ast.ClassDef)):
        method = _class_method(class_def, "define_schema")
        if method:
            for call in ast.walk(method):
                if isinstance(call, ast.Call) and _is_schema_call(call):
                    expr = _call_keyword(call, "node_id")
                    if isinstance(expr, ast.Attribute) and expr.attr == "NODE_ID":
                        if isinstance(expr.value, ast.Name) and expr.value.id in method_class_names(
                            method
                        ):
                            schema_families.add(class_def.name)
        elif any(_class_name(base) in schema_families for base in class_def.bases):
            schema_families.add(class_def.name)
        if class_def.name in schema_families:
            constant = _string_value(_class_attr_value(class_def, "NODE_ID"))
            if constant:
                ids.add(constant)
        node_id = _string_value(_class_attr_value(class_def, "node_id"))
        if node_id:
            ids.add(node_id)
    return ids
