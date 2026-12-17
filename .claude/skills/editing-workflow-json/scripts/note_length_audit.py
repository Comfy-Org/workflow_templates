#!/usr/bin/env python3
"""Audit MarkdownNote length + box size across workflow templates.

Usage:
    python3 scripts/note_length_audit.py [templates_dir] [--max 1800]

Prints one row per note (chars, box w x h, file) shortest to longest, plus the
median and every note over --max. Run it before shipping a template note: the
median across the corpus is the baseline, and one note far above its siblings is
what the user calls out as "why is there so much stuff in here".
"""
import glob
import json
import os
import statistics
import sys


def main(argv):
    d = argv[0] if argv and not argv[0].startswith("--") else "templates"
    ceiling = 1800
    if "--max" in argv:
        ceiling = int(argv[argv.index("--max") + 1])

    rows = []
    for path in sorted(glob.glob(os.path.join(d, "*.json"))):
        if os.path.basename(path) == "index.json":
            continue
        try:
            data = json.load(open(path, encoding="utf-8"))
        except Exception:
            continue
        for node in data.get("nodes", []):
            if node.get("type") not in ("MarkdownNote", "Note"):
                continue
            text = (node.get("widgets_values") or [""])[0] or ""
            size = list(node.get("size") or [0, 0]) + [0, 0]
            rows.append((len(text), int(size[0]), int(size[1]), os.path.basename(path)))

    if not rows:
        print("no notes found under %s" % d)
        return 1

    rows.sort()
    for chars, w, h, name in rows:
        flag = "  <-- over %d" % ceiling if chars > ceiling else ""
        print("%5d chars  %4dx%-4d  %s%s" % (chars, w, h, name, flag))

    counts = [r[0] for r in rows]
    print("\nnotes: %d   median: %d   max: %d" % (len(counts), statistics.median(counts), max(counts)))
    for chars, w, h, name in [r for r in rows if r[0] > ceiling]:
        print("trim: %s (%d chars, %dx%d)" % (name, chars, w, h))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
