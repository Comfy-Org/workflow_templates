#!/usr/bin/env python3
"""Validate that workflow template model notes list the model files loaded.

Templates ship a MarkdownNote / Note with model links. When a template has a
model note, every model file loaded by its nodes must be mentioned in the note,
and a node's positional ``widgets_values`` must agree with its
``widgets_values_named`` mirror on the model file names.

Ordinary PRs use --changed-only. Adding full-scan or release scans all templates.
New workflows loading models must include a model note.
In --compare-base mode, violations already present on main are
reported as pre-existing and do not fail a PR, so only newly introduced
violations break the build.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Sequence, Set, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))
from paths import REPO_ROOT  # noqa: E402

NOTE_NODE_TYPES = frozenset({"MarkdownNote", "Note"})

# Loader nodes that download or resolve their model files automatically, so the
# workflow author cannot (and need not) list them in the model note.
IGNORED_NODE_TYPES = frozenset(
    {
        "DownloadAndLoadSAM2Model",
        "DownloadAndLoadDepthAnythingV2Model",
        "DownloadAndLoadGIMMVFIModel",
        "OnnxDetectionModelLoader",
        "DWPreprocessor",
        "RIFE VFI",
        "FILM VFI",
        "BBoxDetectorLoader(FaceParsing)",
        "LoadSAM3Model",
        "WanVideoLoraSelectMulti",
        "WanVideoModelLoader",
        "WanVideoVAELoader",
        "LoadWanVideoT5TextEncoder",
        "MelBandRoFormerModelLoader",
        "SeedVR2LoadDiTModel",
        "SeedVR2LoadVAEModel",
    }
)

MODEL_EXTENSIONS = ("safetensors", "ckpt", "pth", "pt", "onnx", "bin", "gguf")
MODEL_BASENAME_RE = re.compile(
    r"^[A-Za-z0-9_\-.+]+\.(?:" + "|".join(MODEL_EXTENSIONS) + r")$"
)
MODEL_IN_TEXT_RE = re.compile(
    r"[A-Za-z0-9_\-.+]+\.(?:" + "|".join(MODEL_EXTENSIONS) + r")\b",
    re.IGNORECASE,
)
# Keep broad model-note detection separate from exact filename matching.
MODEL_FILENAME_RE = re.compile(MODEL_IN_TEXT_RE.pattern + r"(?![.+-]\w)", re.IGNORECASE)
MODEL_MARKDOWN_LINK_RE = re.compile(
    r"\[[^\]]*\]\([^)]*\.(?:" + "|".join(MODEL_EXTENSIONS) + r")(?:[?#][^)]*)?\)",
    re.IGNORECASE,
)
MODEL_HEADING_RE = re.compile(r"(?im)^#{1,6}\s*model\s*links?\b")

# Input types that are connection sockets rather than widgets. Used when a
# subgraph instance lacks a complete widget layout.
SOCKET_INPUT_TYPES = frozenset(
    {
        "IMAGE",
        "MASK",
        "LATENT",
        "CLIP",
        "CLIP_VISION",
        "VAE",
        "MODEL",
        "CONDITIONING",
        "AUDIO",
        "VIDEO",
        "SPLAT",
        "BACKGROUND_REMOVAL",
        "CONTROL_NET",
        "UPSCALE_MODEL",
        "STYLE_MODEL",
        "GLIGEN",
        "SAMPLER",
        "NOISE",
        "SIGMAS",
        "GUIDANCE",
    }
)


@dataclass(frozen=True)
class Issue:
    """One validation finding for a template."""

    kind: str
    message: str
    hint: bool = False


@dataclass(frozen=True)
class FileIssues:
    """Issues grouped per template file name (e.g. ``foo.json``)."""

    filename: str
    issues: Tuple[Issue, ...]


def _iter_strings(value: object) -> Iterator[str]:
    """Yield every string inside a widgets_values structure, recursively."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from _iter_strings(item)
    elif isinstance(value, dict):
        for item in value.values():
            yield from _iter_strings(item)


def _model_basename(value: str) -> Optional[str]:
    """Return the model file basename if ``value`` names a model file."""
    if any(ch.isspace() for ch in value):
        return None
    basename = re.split(r"[\\/]", value)[-1]
    if MODEL_BASENAME_RE.match(basename):
        return basename
    return None


def extract_model_basenames(value: object) -> Set[str]:
    """Collect model file basenames from a widgets_values structure."""
    found: Set[str] = set()
    for item in _iter_strings(value):
        basename = _model_basename(item)
        if basename:
            found.add(basename)
    return found


def _iter_nodes(template_data: Dict) -> Iterator[Dict]:
    """Yield all nodes, including those inside subgraph definitions."""
    nodes = template_data.get("nodes")
    if isinstance(nodes, list):
        for node in nodes:
            if isinstance(node, dict):
                yield node

    definitions = template_data.get("definitions") or {}
    if not isinstance(definitions, dict):
        return
    subgraphs = definitions.get("subgraphs") or []
    if not isinstance(subgraphs, list):
        return
    for subgraph in subgraphs:
        if not isinstance(subgraph, dict):
            continue
        sg_nodes = subgraph.get("nodes") or []
        if not isinstance(sg_nodes, list):
            continue
        for node in sg_nodes:
            if isinstance(node, dict):
                yield node


def _subgraphs_by_id(template_data: Dict) -> Dict[str, Dict]:
    """Map subgraph id -> subgraph definition."""
    definitions = template_data.get("definitions") or {}
    if not isinstance(definitions, dict):
        return {}
    subgraphs = definitions.get("subgraphs") or []
    if not isinstance(subgraphs, list):
        return {}
    result: Dict[str, Dict] = {}
    for subgraph in subgraphs:
        if isinstance(subgraph, dict) and subgraph.get("id") is not None:
            result[str(subgraph["id"])] = subgraph
    return result


def _proxy_widgets(node: Dict) -> List:
    properties = node.get("properties")
    proxy = properties.get("proxyWidgets") if isinstance(properties, dict) else None
    return proxy if isinstance(proxy, list) else []


def _ignored_promoted_inputs(template_data: Dict) -> Dict[str, Set[str]]:
    """Map subgraph id -> promoted input names wired to an ignored inner node.

    A subgraph instance node repeats the values of widgets promoted to it. If
    the inner widget belongs to an auto-download loader in IGNORED_NODE_TYPES,
    the outer value must be ignored too. Subgraph links use ``origin_id == -10``
    for the subgraph input boundary, so link id -> target node id -> node type
    identifies the inner loader.
    """
    result: Dict[str, Set[str]] = {}
    interior_proxies: Dict[str, Set[Tuple[str, str]]] = {}
    for instance in _iter_nodes(template_data):
        for entry in _proxy_widgets(instance):
            if isinstance(entry, list) and len(entry) in (2, 3) and str(entry[0]) != "-1":
                sg_id = str(instance.get("type"))
                interior_proxies.setdefault(sg_id, set()).add((str(entry[0]), str(entry[1])))

    for sg_id, subgraph in _subgraphs_by_id(template_data).items():
        node_types: Dict[str, str] = {}
        for node in subgraph.get("nodes") or []:
            if isinstance(node, dict) and node.get("id") is not None:
                node_types[str(node["id"])] = str(node.get("type", ""))

        links_by_id: Dict[object, Dict] = {}
        for link in subgraph.get("links") or []:
            if isinstance(link, dict) and "id" in link:
                links_by_id[link["id"]] = link

        ignored_names = {
            f"{source}/{name}"
            for source, name in interior_proxies.get(sg_id, set())
            if node_types.get(source) in IGNORED_NODE_TYPES
        }
        for sg_input in subgraph.get("inputs") or []:
            if not isinstance(sg_input, dict):
                continue
            for link_id in sg_input.get("linkIds") or []:
                link = links_by_id.get(link_id)
                if not isinstance(link, dict) or link.get("origin_id") != -10:
                    continue
                target_type = node_types.get(str(link.get("target_id")))
                if target_type in IGNORED_NODE_TYPES:
                    ignored_names.add(str(sg_input.get("name", "")))
        if ignored_names:
            result[sg_id] = ignored_names
    return result


def _is_widget_input(sg_input: Dict) -> bool:
    input_type = sg_input.get("type")
    return not (isinstance(input_type, str) and input_type in SOCKET_INPUT_TYPES)


def _widget_slots(node: Dict, subgraph: Dict) -> Sequence[str]:
    """Resolve positional slots before masking any promoted widgets."""
    known = _MODEL_SLOTS.get(node.get("type"))
    if known:
        return known
    values = node.get("widgets_values")
    if not isinstance(values, list):
        return ()
    proxy = _proxy_widgets(node)
    if proxy:
        # Match check_widget_types._instance_slots. Keep unknown slots in place.
        slots = []
        for entry in proxy:
            if not isinstance(entry, list) or len(entry) not in (2, 3):
                slots.append("")
            elif str(entry[0]) == "-1":
                slots.append(str(entry[1]))
            else:
                slots.append(f"{entry[0]}/{entry[1]}")
        return slots
    instance_slots = [
        inp["widget"].get("name") or inp.get("name")
        for inp in node.get("inputs") or []
        if isinstance(inp, dict) and isinstance(inp.get("widget"), dict)
    ]
    definition_slots = [
        inp.get("name")
        for inp in subgraph.get("inputs") or []
        if isinstance(inp, dict) and _is_widget_input(inp)
    ]
    for slots in (instance_slots, definition_slots):
        if (
            len(slots) == len(values)
            and all(isinstance(key, str) and key for key in slots)
            and len(set(slots)) == len(slots)
        ):
            return slots
    return ()


def _filtered_node_values(
    node: Dict, slots: Sequence[str], ignored_names: Set[str]
) -> Tuple[object, object]:
    """Mask ignored slots in place so retained indices still match the node layout."""
    values = node.get("widgets_values")
    named = node.get("widgets_values_named")
    if not ignored_names:
        return values, named
    if isinstance(named, dict):
        named = {key: value for key, value in named.items() if key not in ignored_names}
    if isinstance(values, list):
        values = [
            None if index < len(slots) and slots[index] in ignored_names else value
            for index, value in enumerate(values)
        ]
    elif isinstance(values, dict):
        values = {key: value for key, value in values.items() if key not in ignored_names}
    return values, named


def _collect_note_texts(template_data: Dict) -> List[str]:
    """Collect deduplicated note text from every MarkdownNote/Note node."""
    texts: List[str] = []
    seen: Set[str] = set()

    def add(text: str) -> None:
        if text and text not in seen:
            seen.add(text)
            texts.append(text)

    for node in _iter_nodes(template_data):
        if node.get("type") not in NOTE_NODE_TYPES:
            continue

        wv = node.get("widgets_values")
        if isinstance(wv, str):
            add(wv)
        elif isinstance(wv, list):
            for item in wv:
                if isinstance(item, str):
                    add(item)

        wvn = node.get("widgets_values_named")
        if isinstance(wvn, dict):
            text = wvn.get("text")
            if isinstance(text, str):
                add(text)
            else:
                for value in wvn.values():
                    if isinstance(value, str):
                        add(value)
        elif isinstance(wvn, str):
            add(wvn)

    return texts


def _note_has_model_info(note_text: str) -> bool:
    """True when the note reads like a model note (heading, file, or model link)."""
    return bool(
        MODEL_HEADING_RE.search(note_text)
        or MODEL_IN_TEXT_RE.search(note_text)
        or MODEL_MARKDOWN_LINK_RE.search(note_text)
    )


def _model_paths(values: object) -> List[str]:
    return sorted(
        value.replace("\\", "/") for value in _iter_strings(values) if _model_basename(value)
    )


# These loaders can omit widget inputs from the serialized node. JSON object
# key order does not define which positional slot a named value mirrors.
_MODEL_SLOTS = {
    "DualCLIPLoader": ("clip_name1", "clip_name2"),
    "TripleCLIPLoader": ("clip_name1", "clip_name2", "clip_name3"),
    "QuadrupleCLIPLoader": ("clip_name1", "clip_name2", "clip_name3", "clip_name4"),
    "LTXAVTextEncoderLoader": ("text_encoder", "ckpt_name"),
}


def _mirror_difference(slots: Sequence[str], values: List, named: Dict) -> Optional[str]:
    positional_paths = _model_paths(values)
    named_paths = _model_paths(named)
    if positional_paths != named_paths:
        return (
            f"widgets_values models {positional_paths} != widgets_values_named models {named_paths}"
        )

    for index, key in enumerate(slots):
        if not key or index >= len(values) or key not in named:
            continue
        left = _model_paths(values[index])
        right = _model_paths(named[key])
        if left != right:
            return f"widgets_values[{index}] {left} != widgets_values_named[{key}] {right}"
    return None


def analyze_template(template_data: Dict) -> List[Issue]:
    """Validate one parsed workflow template and return its issues."""
    issues: List[Issue] = []
    subgraphs = _subgraphs_by_id(template_data)
    ignored_promoted = _ignored_promoted_inputs(template_data)

    loaded_models: Set[str] = set()

    for node in _iter_nodes(template_data):
        node_type = node.get("type")
        if node_type in NOTE_NODE_TYPES:
            continue
        if node_type in IGNORED_NODE_TYPES:
            continue

        raw_wv = node.get("widgets_values")
        raw_wvn = node.get("widgets_values_named")
        has_wv_list_and_wvn_dict = isinstance(raw_wv, list) and isinstance(raw_wvn, dict)

        slots = _widget_slots(node, subgraphs.get(node_type, {}))
        filtered_wv, filtered_wvn = _filtered_node_values(
            node, slots, ignored_promoted.get(node_type, set())
        )
        models_from_wv = extract_model_basenames(filtered_wv)
        models_from_wvn = (
            extract_model_basenames(filtered_wvn)
            if isinstance(filtered_wvn, dict)
            else set()
        )

        if has_wv_list_and_wvn_dict and (models_from_wv | models_from_wvn):
            difference = _mirror_difference(slots, filtered_wv, filtered_wvn)
            if difference:
                node_id = node.get("id", "?")
                issues.append(
                    Issue(
                        "widget_named_mismatch",
                        f"node {node_id} ({node_type}) {difference}",
                    )
                )

        if models_from_wv:
            loaded_models.update(models_from_wv)
        else:
            loaded_models.update(models_from_wvn)

    note_texts = _collect_note_texts(template_data)
    note_text = "\n".join(note_texts)
    has_note = bool(note_texts)
    has_model_info = has_note and _note_has_model_info(note_text)

    if not has_model_info:
        if loaded_models:
            issues.append(
                Issue(
                    "note_not_written",
                    "template has no model note listing loaded models: "
                    + ", ".join(sorted(loaded_models)),
                    hint=True,
                )
            )
        return issues

    # Include Markdown link targets, but reject suffixes such as .safetensors.bak.
    noted_models = {name.lower() for name in MODEL_FILENAME_RE.findall(note_text)}
    for model in sorted(loaded_models):
        if model.lower() not in noted_models:
            issues.append(
                Issue(
                    "note_missing_model",
                    f"model note is missing loaded model file: {model}",
                )
            )

    return issues


def validate_template_file(path: Path) -> List[Issue]:
    """Load and validate a single template JSON file."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 - report any parse/read failure
        return [Issue("json_parse_error", f"failed to parse JSON: {exc}")]
    if not isinstance(data, dict):
        return [Issue("json_parse_error", "template root must be a JSON object")]
    return analyze_template(data)


def discover_template_files(templates_dir: Path) -> List[Path]:
    """All workflow JSON files, skipping index*.json."""
    if not templates_dir.is_dir():
        return []
    return sorted(
        path
        for path in templates_dir.glob("*.json")
        if path.is_file() and not path.name.startswith("index")
    )


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    ).stdout


def scan_base_templates(git_ref: str, filenames: Sequence[str]) -> Dict[str, List[Issue]]:
    """Distinguish files absent at base from failures reading existing blobs."""
    base_files = set(_git("ls-tree", "-z", "--name-only", git_ref, "templates/").split("\0"))
    base_issues: Dict[str, List[Issue]] = {}
    for filename in filenames:
        path = f"templates/{filename}"
        if path not in base_files:
            continue
        text = _git("show", f"{git_ref}:{path}")
        try:
            data = json.loads(text)
        except Exception as exc:  # noqa: BLE001
            base_issues[filename] = [
                Issue("json_parse_error", f"failed to parse JSON: {exc}")
            ]
            continue
        if not isinstance(data, dict):
            base_issues[filename] = [
                Issue("json_parse_error", "template root must be a JSON object")
            ]
            continue
        base_issues[filename] = analyze_template(data)
    return base_issues


def _gh_escape(text: str) -> str:
    """Escape GitHub Actions workflow command data."""
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _emit_annotation(level: str, filename: str, title: str, message: str) -> None:
    print(
        f"::{level} file=templates/{filename},title={title}::"
        f"{_gh_escape(message)}"
    )


def _print_group(filename: str, lines: List[str]) -> None:
    print(f"templates/{filename}")
    for line in lines:
        print(f"  {line}")


_FIXES = {
    "note_missing_model": "Add the exact filename and download link to the model note.",
    "note_not_written": "Add a MarkdownNote listing the required model files and download links.",
    "widget_named_mismatch": (
        "Align each named widget with its positional model path and re-export the workflow."
    ),
    "json_parse_error": "Repair the workflow JSON and re-run validation.",
}


def _report_row(status: str, filename: str, issue: Issue) -> str:
    def cell(value: str) -> str:
        # Keep workflow-supplied values inside one inline-code table cell.
        return " ".join(value.split()).replace("`", "'").replace("|", r"\|")

    return (
        f"| {status} | `templates/{cell(filename)}` | `{cell(issue.message)}` "
        f"| {_FIXES[issue.kind]} |"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Validate workflow template model notes and widget mirrors."
    )
    parser.add_argument(
        "--templates-dir",
        default=None,
        help="Directory containing template JSON files (default: repo templates/)",
    )
    parser.add_argument(
        "--compare-base",
        metavar="GIT_REF",
        default=None,
        help="Compare against templates at GIT_REF; only new errors fail.",
    )
    parser.add_argument(
        "--changed-only", action="store_true",
        help="Scan only templates changed between the base commit and HEAD.",
    )
    parser.add_argument("--markdown-output", type=Path, help="Write PR findings and fixes.")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    is_github_actions = os.environ.get("GITHUB_ACTIONS") == "true"
    if args.changed_only and not args.compare_base:
        parser.error("--changed-only requires --compare-base")
    templates_dir = (
        Path(args.templates_dir)
        if args.templates_dir is not None
        else REPO_ROOT / "templates"
    )

    if not templates_dir.is_dir():
        print(f"Error: templates directory not found: {templates_dir}", file=sys.stderr)
        return 1

    changed = None
    base_issues = None
    try:
        if args.compare_base is not None:
            base = _git(
                "rev-parse", "--verify", "--end-of-options", f"{args.compare_base}^{{commit}}"
            ).strip()
            # GitHub checks out the synthetic merge commit. Its first parent is
            # the event base, so a two-tree diff works even in a shallow clone.
            changed = set(_git(
                "diff", "--name-only", "-z", "--no-renames", base, "HEAD", "--", "templates/"
            ).split("\0"))

        head_results = [
            FileIssues(path.name, tuple(validate_template_file(path)))
            for path in discover_template_files(templates_dir)
            if not args.changed_only or f"templates/{path.name}" in changed
        ]
        if changed is not None:
            # Clean templates need no historical comparison, even in a full scan.
            candidates = [result.filename for result in head_results if result.issues]
            base_issues = scan_base_templates(base, candidates) if candidates else {}
    except subprocess.CalledProcessError as exc:
        print(
            f"Git infrastructure error comparing base {args.compare_base!r}: "
            f"{exc.stderr.strip()}", file=sys.stderr,
        )
        return 2

    report = {"New error": [], "Existing": [], "Hint": []}
    new_error_count = 0
    pre_existing_count = 0
    hint_count = 0
    total_errors = 0

    for result in head_results:
        filename = result.filename
        base_error_keys: Set[Tuple[str, str]] = set()
        if base_issues is not None:
            base_error_keys = {
                (issue.kind, issue.message)
                for issue in base_issues.get(filename, [])
                if not issue.hint
            }

        lines: List[str] = []
        annotations: List[Tuple[str, str, str]] = []

        for issue in result.issues:
            missing_new_note = (
                issue.kind == "note_not_written"
                and base_issues is not None
                and filename not in base_issues
            )
            if issue.hint and not missing_new_note:
                report["Hint"].append((filename, issue))
                hint_count += 1
                lines.append(f"HINT [{issue.kind}] {issue.message}")
                annotations.append(("warning", issue.kind, issue.message))
                continue

            total_errors += 1
            key = (issue.kind, issue.message)
            if base_issues is not None and key in base_error_keys:
                report["Existing"].append((filename, issue))
                pre_existing_count += 1
                lines.append(
                    f"PRE-EXISTING ERROR [{issue.kind}] {issue.message} (non-blocking)"
                )
                annotations.append(
                    ("warning", f"{issue.kind} (pre-existing)", issue.message)
                )
            else:
                report["New error"].append((filename, issue))
                new_error_count += 1
                lines.append(f"ERROR [{issue.kind}] {issue.message}")
                annotations.append(("error", issue.kind, issue.message))

        if lines:
            _print_group(filename, lines)
            if is_github_actions and (changed is None or f"templates/{filename}" in changed):
                for level, title, message in annotations:
                    _emit_annotation(level, filename, title, message)

    if args.markdown_output:
        details = ["", "### Template model notes", ""]
        if not any(report.values()):
            details.append("No findings.")
        for status, findings in report.items():
            if not findings:
                continue
            details.extend([
                f"<details{' open' if status == 'New error' else ''}>",
                f"<summary>{status} ({len(findings)})</summary>", "",
                "| Status | Workflow | Finding | Suggested fix |",
                "| --- | --- | --- | --- |",
            ])
            details.extend(_report_row(status, name, issue) for name, issue in findings)
            details.extend(["", "</details>", ""])
        args.markdown_output.write_text("\n".join(details) + "\n", encoding="utf-8")

    # Summary
    print()
    print("=" * 50)
    print(f"Templates scanned: {len(head_results)}")
    print(f"Total errors: {total_errors}")
    if base_issues is not None:
        print(f"Pre-existing errors (ignored): {pre_existing_count}")
        print(f"New errors: {new_error_count}")
    else:
        print(f"Errors: {new_error_count}")
    print(f"Hints: {hint_count}")

    if new_error_count:
        print("❌ Template note validation failed with new error(s).")
        return 1
    print("✅ Template note validation passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
