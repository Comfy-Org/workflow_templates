#!/usr/bin/env python3
"""Validate subgraph display labels against loaded main-model files.

Subgraph definitions sometimes carry a ``name`` copied from a different model
variant than the UNET/checkpoint they actually load, and instance node
``title`` values can drift from the definition ``name`` the same way.

Ordinary PRs use --changed-only. In --compare-base mode, violations already
present on the base ref are reported as pre-existing and do not fail a PR.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from decimal import Decimal
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))
from paths import REPO_ROOT  # noqa: E402

MODEL_EXTENSIONS = ("safetensors", "ckpt", "pth", "pt", "onnx", "bin", "gguf")
MODEL_BASENAME_RE = re.compile(
    r"^[A-Za-z0-9_\-.+]+\.(?:" + "|".join(MODEL_EXTENSIONS) + r")$",
    re.IGNORECASE,
)
MAIN_MODEL_LOADERS = frozenset(
    {
        "UNETLoader",
        "CheckpointLoaderSimple",
        "UNETLoaderGGUF",
        "DiffusionModelLoader",
    }
)
SIZE_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9])(\d+(?:\.\d+)?)\s*[bB](?![A-Za-z0-9])")


@dataclass(frozen=True)
class Issue:
    """One validation finding for a template."""

    kind: str
    message: str


@dataclass(frozen=True)
class FileIssues:
    """Issues grouped per template file name (e.g. ``foo.json``)."""

    filename: str
    issues: Tuple[Issue, ...]


def _model_basename(value: str) -> Optional[str]:
    """Return the model file basename if ``value`` names a model file."""
    basename = re.split(r"[\\/]", value)[-1]
    if any(ch.isspace() for ch in basename):
        return None
    if MODEL_BASENAME_RE.match(basename):
        return basename
    return None


def extract_size_tokens(text: str) -> Set[str]:
    """Return normalized size tokens (e.g. ``4b``, ``14b``) found in ``text``."""
    tokens: Set[str] = set()
    for match in SIZE_TOKEN_RE.finditer(text):
        size = Decimal(match.group(1))
        if size == size.to_integral_value():
            tokens.add(f"{int(size)}b")
        else:
            tokens.add(f"{size.normalize():f}b")
    return tokens


def format_size_token(token: str) -> str:
    """Pretty-print a normalized size token as ``4B`` / ``14B``."""
    if token.endswith("b") and len(token) > 1:
        return f"{token[:-1]}B"
    return token.upper()


DISTILLED_LABEL_RE = re.compile(r"\bdistilled\b", re.IGNORECASE)
BASE_LABEL_RE = re.compile(r"\bbase\b", re.IGNORECASE)
DISTILLED_FILENAME_RE = re.compile(r"(?:^|[-_.+])distilled(?:$|[-_.+])")
BASE_FILENAME_RE = re.compile(r"(?:^|[-_.+])base(?:$|[-_.+])")


def label_variant_flags(label: str) -> Tuple[bool, bool]:
    """Return ``(distilled, base)`` flags for a display label."""
    distilled = DISTILLED_LABEL_RE.search(label) is not None
    base = BASE_LABEL_RE.search(label) is not None
    return distilled, base


def filename_variant_flags(basename: str) -> Tuple[bool, bool]:
    """Return ``(distilled, base)`` flags for a model filename basename."""
    low = basename.lower()
    distilled = DISTILLED_FILENAME_RE.search(low) is not None
    base = BASE_FILENAME_RE.search(low) is not None
    return distilled, base


def _exclusive_variant(flags: Tuple[bool, bool]) -> Tuple[bool, bool]:
    """Keep only unambiguous variant flags; both-set labels are comparisons."""
    distilled, base = flags
    if distilled and base:
        return False, False
    return distilled, base


def _append_unique(items: List[str], value: str) -> None:
    if value not in items:
        items.append(value)


def model_filenames_from_loader(node: Dict) -> List[str]:
    """Collect main-model basenames from a loader node's widgets and properties."""
    found: List[str] = []

    widgets = node.get("widgets_values")
    values: Iterable[object]
    if isinstance(widgets, list):
        values = widgets
    elif isinstance(widgets, dict):
        values = widgets.values()
    else:
        values = ()

    for value in values:
        if isinstance(value, str):
            basename = _model_basename(value)
            if basename:
                _append_unique(found, basename)

    properties = node.get("properties")
    models = properties.get("models") if isinstance(properties, dict) else None
    if isinstance(models, list):
        for entry in models:
            if not isinstance(entry, dict):
                continue
            name = entry.get("name")
            if isinstance(name, str):
                basename = _model_basename(name)
                if basename:
                    _append_unique(found, basename)

    return found


def subgraph_main_models(subgraph: Dict) -> List[str]:
    """Deduped main-model basenames loaded inside a subgraph definition."""
    found: List[str] = []
    nodes = subgraph.get("nodes") or []
    if not isinstance(nodes, list):
        return found
    for node in nodes:
        if not isinstance(node, dict):
            continue
        if node.get("type") not in MAIN_MODEL_LOADERS:
            continue
        for basename in model_filenames_from_loader(node):
            _append_unique(found, basename)
    return found


def size_conflict(left: str, right: str) -> Optional[Tuple[str, str]]:
    """If both sides have exactly one size token and they differ, return them."""
    left_sizes = extract_size_tokens(left)
    right_sizes = extract_size_tokens(right)
    if not left_sizes or not right_sizes:
        return None
    if len(left_sizes) != 1 or len(right_sizes) != 1:
        return None
    if left_sizes.isdisjoint(right_sizes):
        return next(iter(left_sizes)), next(iter(right_sizes))
    return None


def label_vs_model_variant_conflict(label: str, basename: str) -> bool:
    """True when label distilled/base disagrees with model filename markers."""
    label_distilled, label_base = _exclusive_variant(label_variant_flags(label))
    file_distilled, file_base = _exclusive_variant(filename_variant_flags(basename))
    return (label_distilled and file_base) or (label_base and file_distilled)


def label_vs_label_variant_conflict(left: str, right: str) -> bool:
    """True when two labels disagree on distilled vs base flags."""
    left_distilled, left_base = _exclusive_variant(label_variant_flags(left))
    right_distilled, right_base = _exclusive_variant(label_variant_flags(right))
    return (left_distilled and right_base) or (left_base and right_distilled)


def _labels_conflict(left: str, right: str) -> bool:
    """Rule A/B shared comparison between two label strings."""
    return size_conflict(left, right) is not None or label_vs_label_variant_conflict(
        left, right
    )


def analyze_template(template_data: Dict) -> List[Issue]:
    """Validate subgraph labels in one parsed workflow template."""
    issues: List[Issue] = []

    definitions = template_data.get("definitions") or {}
    subgraphs = definitions.get("subgraphs") if isinstance(definitions, dict) else None
    if not isinstance(subgraphs, list):
        subgraphs = []

    subgraphs_by_id: Dict[str, Dict] = {}
    for subgraph in subgraphs:
        if not isinstance(subgraph, dict) or subgraph.get("id") is None:
            continue
        sg_id = str(subgraph["id"])
        subgraphs_by_id[sg_id] = subgraph

        name = subgraph.get("name")
        if not isinstance(name, str) or not name:
            continue

        for model in subgraph_main_models(subgraph):
            conflict = size_conflict(name, model)
            if conflict is not None:
                left, right = conflict
                issues.append(
                    Issue(
                        "name_model_size",
                        (
                            f"subgraph {sg_id}: name {name!r} conflicts with loaded "
                            f"model {model!r} (size {format_size_token(left)} vs "
                            f"{format_size_token(right)})"
                        ),
                    )
                )
            elif label_vs_model_variant_conflict(name, model):
                issues.append(
                    Issue(
                        "name_model_variant",
                        (
                            f"subgraph {sg_id}: name {name!r} conflicts with loaded "
                            f"model {model!r} (distilled/base variant)"
                        ),
                    )
                )

    nodes = template_data.get("nodes")
    if not isinstance(nodes, list):
        return issues

    for node in nodes:
        if not isinstance(node, dict):
            continue
        node_type = node.get("type")
        if node_type is None:
            continue
        sg_id = str(node_type)
        subgraph = subgraphs_by_id.get(sg_id)
        if subgraph is None:
            continue

        title = node.get("title")
        if not isinstance(title, str) or not title.strip():
            continue
        def_name = subgraph.get("name")
        if not isinstance(def_name, str) or not def_name:
            continue
        if title == def_name:
            continue
        if not _labels_conflict(title, def_name):
            continue

        node_id = node.get("id", "?")
        issues.append(
            Issue(
                "title_name_conflict",
                (
                    f"subgraph node {node_id}: title {title!r} conflicts with "
                    f"subgraph definition name {def_name!r}"
                ),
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
    """All workflow JSON files, skipping index*.json and *.schema.json."""
    if not templates_dir.is_dir():
        return []
    return sorted(
        path
        for path in templates_dir.glob("*.json")
        if path.is_file()
        and not path.name.startswith("index")
        and not path.name.endswith(".schema.json")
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


def classify_against_base(
    head_issues: Sequence[Issue],
    base_issues: Sequence[Issue],
) -> Tuple[List[Issue], List[Issue]]:
    """Split head issues into ``(new_errors, pre_existing)`` vs a base scan."""
    base_keys = {(issue.kind, issue.message) for issue in base_issues}
    new_errors: List[Issue] = []
    pre_existing: List[Issue] = []
    for issue in head_issues:
        if (issue.kind, issue.message) in base_keys:
            pre_existing.append(issue)
        else:
            new_errors.append(issue)
    return new_errors, pre_existing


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
    "name_model_size": (
        "Rename the subgraph to match the main model size token, or load the "
        "model the label describes."
    ),
    "name_model_variant": (
        "Align the subgraph name distilled/base wording with the loaded model file."
    ),
    "title_name_conflict": (
        "Make the instance node title agree with the subgraph definition name "
        "(or clear the title)."
    ),
    "json_parse_error": "Repair the workflow JSON and re-run validation.",
}


def _report_row(status: str, filename: str, issue: Issue) -> str:
    def cell(value: str) -> str:
        return " ".join(value.split()).replace("`", "'").replace("|", r"\|")

    return (
        f"| {status} | `templates/{cell(filename)}` | `{cell(issue.message)}` "
        f"| {_FIXES.get(issue.kind, 'Fix the reported subgraph label conflict.')} |"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Validate subgraph labels against main model files and instance titles."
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
        "--changed-only",
        action="store_true",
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
            changed = set(
                _git(
                    "diff",
                    "--name-only",
                    "-z",
                    "--no-renames",
                    base,
                    "HEAD",
                    "--",
                    "templates/",
                ).split("\0")
            )

        head_results = [
            FileIssues(path.name, tuple(validate_template_file(path)))
            for path in discover_template_files(templates_dir)
            if not args.changed_only or f"templates/{path.name}" in changed
        ]
        if changed is not None:
            candidates = [result.filename for result in head_results if result.issues]
            base_issues = scan_base_templates(base, candidates) if candidates else {}
    except subprocess.CalledProcessError as exc:
        print(
            f"Git infrastructure error comparing base {args.compare_base!r}: "
            f"{exc.stderr.strip()}",
            file=sys.stderr,
        )
        return 2

    report = {"New error": [], "Existing": []}
    new_error_count = 0
    pre_existing_count = 0
    total_errors = 0

    for result in head_results:
        filename = result.filename
        base_error_keys: Set[Tuple[str, str]] = set()
        if base_issues is not None:
            base_error_keys = {
                (issue.kind, issue.message) for issue in base_issues.get(filename, [])
            }

        lines: List[str] = []
        annotations: List[Tuple[str, str, str]] = []

        for issue in result.issues:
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
        details = ["", "### Subgraph label consistency", ""]
        if not any(report.values()):
            details.append("No findings.")
        for status, findings in report.items():
            if not findings:
                continue
            details.extend(
                [
                    f"<details{' open' if status == 'New error' else ''}>",
                    f"<summary>{status} ({len(findings)})</summary>",
                    "",
                    "| Status | Workflow | Finding | Suggested fix |",
                    "| --- | --- | --- | --- |",
                ]
            )
            details.extend(_report_row(status, name, issue) for name, issue in findings)
            details.extend(["", "</details>", ""])
        args.markdown_output.write_text("\n".join(details) + "\n", encoding="utf-8")

    print()
    print("=" * 50)
    print(f"Templates scanned: {len(head_results)}")
    print(f"Total errors: {total_errors}")
    if base_issues is not None:
        print(f"Pre-existing errors (ignored): {pre_existing_count}")
        print(f"New errors: {new_error_count}")
    else:
        print(f"Errors: {new_error_count}")

    if new_error_count:
        print("❌ Subgraph label validation failed with new error(s).")
        return 1
    print("✅ Subgraph label validation passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
