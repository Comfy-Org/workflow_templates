"""Compare recent ComfyUI node IDs with registered templates and open template PRs.

Requires git, authenticated gh and a ComfyUI clone with history. Never imports PR code.
Results describe node use, not coverage of individual models or modes within a node.
"""

import argparse
import ast
import io
import json
import re
import subprocess
import sys
import tarfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

_lib_dir = Path(__file__).resolve().parent.parent / "lib"
sys.path.insert(0, str(_lib_dir))
from paths import REPO_ROOT, SCRIPTS_ROOT, resolve_comfyui_dir  # noqa: E402

OUTPUT = SCRIPTS_ROOT / ".output" / "coverage"
LIBRARY = "Comfy-Org/workflow_templates"
SOURCE = "Comfy-Org/ComfyUI"
MODULES = ["nodes.py", "comfy_extras/nodes_*.py", "comfy_api_nodes/nodes_*.py"]


def run(*args, cwd=REPO_ROOT):
    return subprocess.check_output(args, cwd=cwd)


def archive(repo, ref, paths):
    data = run("git", "archive", ref, "--", *paths, cwd=repo)
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        return {f.name: tar.extractfile(f).read() for f in tar if f.isfile()}


def workflow_ids(graph):
    groups = {g["id"]: g for g in graph.get("definitions", {}).get("subgraphs", [])}
    seen = set()
    pending = [(graph, False)]
    while pending:
        group, disabled = pending.pop()
        for node in group.get("nodes", []):
            key = node["type"]
            off = disabled or node.get("mode") in (2, 4)
            if (key, off) in seen:
                continue
            seen.add((key, off))
            if key in groups:
                pending.append((groups[key], off))
            else:
                yield key, off


def registered(index):
    return {
        f"templates/{item['name']}.json"
        for group in json.loads(index)
        for item in group["templates"]
        if item.get("status") != "archived"
    }


def coverage(paths, read):
    found = defaultdict(list)
    optional = defaultdict(list)
    for path in sorted(paths):
        for key, off in workflow_ids(json.loads(read(path))):
            (optional if off else found)[key].append(Path(path).stem)
    return found, optional


def pr_file(sha, path):
    cache = OUTPUT / sha / Path(path).name
    if not cache.exists():
        local = subprocess.run(["git", "show", f"{sha}:{path}"], cwd=REPO_ROOT, capture_output=True)
        data = (
            local.stdout
            if not local.returncode
            else run(
                "gh",
                "api",
                "-H",
                "Accept: application/vnd.github.raw+json",
                f"repos/{LIBRARY}/contents/{path}?ref={sha}",
            )
        )
        json.loads(data)
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_bytes(data)
    return cache.read_bytes()


def pr_coverage(pr):
    files = pr["files"]
    if len(files) < pr.get("changedFiles", 0):
        pages = json.loads(
            run(
                "gh",
                "api",
                "--paginate",
                "--slurp",
                f"repos/{LIBRARY}/pulls/{pr['number']}/files?per_page=100",
            )
        )
        files = [{"path": f["filename"]} for page in pages for f in page]
        if len(files) < pr["changedFiles"]:
            raise ValueError(f"Incomplete file list for #{pr['number']}")
    changed = {
        f["path"] for f in files if re.fullmatch(r"templates/(?!index\.)[^/]+\.json", f["path"])
    }
    index_changed = any(f["path"] == "templates/index.json" for f in files)
    if not changed and not index_changed:
        return {}, {}

    def read(path):
        return pr_file(pr["headRefOid"], path)

    active = registered(read("templates/index.json"))
    if index_changed:
        base = registered(pr_file(pr["baseRefOid"], "templates/index.json"))
        changed.update(active - base)
    return coverage(changed & active, read)


def open_prs():
    prs = json.loads(
        run(
            "gh",
            "pr",
            "list",
            "-R",
            LIBRARY,
            "--state",
            "open",
            "-L",
            "1000",
            "--json",
            "number,baseRefOid,headRefOid,title,files,changedFiles",
        )
    )
    if len(prs) == 1000:
        raise ValueError("PR list may be truncated")
    with ThreadPoolExecutor(5) as pool:
        for pr, result in zip(prs, pool.map(pr_coverage, prs)):
            pr["nodes"], pr["optional"] = result
            del pr["files"]
    return prs


def literal(expr):
    return expr.value if isinstance(expr, ast.Constant) else None


def node_ids(data):
    """Read static legacy mappings and V3 schemas, including positional schema helpers."""
    tree = ast.parse(data)
    ids = set()
    classes = set()
    for item in ast.walk(tree):
        if (
            isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
            and item.name == "get_node_list"
        ):
            classes.update(n.id for n in ast.walk(item) if isinstance(n, ast.Name))
        if isinstance(item, (ast.Assign, ast.AnnAssign)) and isinstance(item.value, ast.Dict):
            targets = item.targets if isinstance(item, ast.Assign) else [item.target]
            if any(getattr(t, "id", None) == "NODE_CLASS_MAPPINGS" for t in targets):
                ids.update(literal(k) for k in item.value.keys if isinstance(literal(k), str))
    for cls in tree.body:
        if not isinstance(cls, ast.ClassDef) or cls.name not in classes:
            continue
        for method in cls.body:
            if getattr(method, "name", "") != "define_schema":
                continue
            for call in ast.walk(method):
                if not isinstance(call, ast.Call):
                    continue
                kw = {k.arg: literal(k.value) for k in call.keywords}
                if kw.get("is_deprecated"):
                    continue
                key = kw.get("node_id")
                if not key and call.args and getattr(call.func, "id", "").endswith("schema"):
                    key = literal(call.args[0])
                if isinstance(key, str):
                    ids.add(key)
    return ids


def recent_nodes(repo, ref, since):
    files = {p: node_ids(data) for p, data in archive(repo, ref, MODULES).items()}
    current = {key: path for path, keys in files.items() for key in keys}
    history = run(
        "git",
        "log",
        ref,
        "--first-parent",
        f"--since={since}T00:00:00",
        "--format=%H%x09%cs%x09%s",
        "--",
        *MODULES,
        cwd=repo,
    )
    added = {}
    # Walk backwards. Compare the whole ID set so module moves don't look like additions.
    for line in history.decode().splitlines():
        sha, day, title = line.split("\t", 2)
        before = set().union(*files.values())
        diff = run(
            "git", "diff", "--name-status", "--no-renames", sha + "^", sha, "--", *MODULES, cwd=repo
        )
        for change in diff.decode().splitlines():
            status, path = change.split("\t")
            if status == "A":
                files.pop(path, None)
            else:
                files[path] = node_ids(run("git", "show", f"{sha}^:{path}", cwd=repo))
        match = re.search(r"\(#(\d+)\)$", title)
        for key in sorted((before - set().union(*files.values())) & current.keys()):
            added.setdefault(
                key, dict(date=day, title=title, sha=sha, pr=match[1] if match else None)
            )
    return current, added


def report(repo, days):
    since = (date.today() - timedelta(days=days - 1)).isoformat()
    base = run("git", "rev-parse", "origin/main").decode().strip()
    tip = run("git", "rev-parse", "origin/master", cwd=repo).decode().strip()
    files = archive(REPO_ROOT, base, ["templates/*.json"])
    main, main_off = coverage(registered(files["templates/index.json"]), files.__getitem__)
    local, local_off = coverage(
        registered((REPO_ROOT / "templates/index.json").read_bytes()),
        lambda p: (REPO_ROOT / p).read_bytes(),
    )
    prs = open_prs()
    current, added = recent_nodes(repo, tip, since)
    rows = []
    for key in [*added, *sorted(current.keys() - added.keys())]:
        partner = current[key].startswith("comfy_api_nodes/")
        if not partner and key not in added:
            continue
        pending = {p["number"]: p["nodes"][key] for p in prs if key in p["nodes"]}
        optional = (
            main_off[key]
            or local_off[key]
            or [f"PR #{p['number']}" for p in prs if key in p["optional"]]
        )
        status = (
            "main"
            if main[key]
            else "PR"
            if pending
            else "local"
            if local[key]
            else "optional"
            if optional
            else "missing"
        )
        rows.append(
            dict(
                node=key,
                group="API" if partner else "Core",
                path=current[key],
                source=added.get(key),
                main=main[key],
                pending=pending,
                local=local[key],
                optional=optional,
                status=status,
            )
        )
    return dict(since=since, main=base, master=tip, templates_prs=prs, rows=rows)


def markdown(data):
    lines = [
        "# ComfyUI 节点模板覆盖",
        "",
        f"从 {data['since']} 起合入的新增节点，另附更早的 API 节点缺口。"
        f"检查了 {len(data['templates_prs'])} 个开放模板 PR 的变更工作流。",
        f"ComfyUI master `{data['master'][:10]}` · 模板 main `{data['main'][:10]}`。",
        "按节点 ID 静态匹配，含启用的子图。动态注册可能遗漏，未区分同节点的不同模型和模式。",
        "PR 和本地表示已有工作流，尚未进入 main。",
        "",
    ]
    for status, title in [
        ("missing", "近期缺模板"),
        ("optional", "仅旁路或禁用"),
        ("PR", "已有开放 PR"),
        ("local", "仅本地"),
        ("main", "主分支已有"),
        ("older", "其他 API 缺口"),
    ]:
        rows = [
            r
            for r in data["rows"]
            if (r["status"] == status and r["source"])
            or (status == "older" and not r["source"] and r["status"] == "missing")
        ]
        lines.extend(
            [
                f"## {title}（{len(rows)}）",
                "",
                "日期 | 类型 | ComfyUI | 节点 | 模板",
                "---|---|---|---|---",
            ]
        )
        for row in rows:
            src = row["source"] or {}
            pr = src.get("pr")
            link = f"[#{pr}](https://github.com/{SOURCE}/pull/{pr})" if pr else row["path"]
            evidence = (
                ", ".join(f"[#{n}](https://github.com/{LIBRARY}/pull/{n})" for n in row["pending"])
                if status == "PR"
                else ", ".join(row["main"] or row["local"] or row["optional"])
            )
            lines.append(
                f"{src.get('date', '')} | {row['group']} | {link} | `{row['node']}`"
                f" | {evidence or '—'}"
            )
        lines.append("")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--comfyui-dir", type=Path, default=resolve_comfyui_dir())
    parser.add_argument("--days", type=int, default=30)
    args = parser.parse_args()
    if not args.comfyui_dir or args.days < 1:
        parser.error("Provide --comfyui-dir or COMFYUI_DIR and positive --days")
    for repo, branch in [(REPO_ROOT, "main"), (args.comfyui_dir, "master")]:
        run("git", "fetch", "origin", branch, cwd=repo)
    data = report(args.comfyui_dir, args.days)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    (OUTPUT / "nodes.json").write_text(json.dumps(data, indent=2, ensure_ascii=False))
    (OUTPUT / "nodes.md").write_text(markdown(data))
    print(OUTPUT / "nodes.md")


if __name__ == "__main__":
    main()
