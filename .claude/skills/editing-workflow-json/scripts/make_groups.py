#!/usr/bin/env python3
"""Create provisional group frames from an explicit member map, so
layout_grid.py can lay out an export that has NO groups yet.

layout_grid.py reads membership from each group's existing bounding box, so a
raw canvas export (nodes scattered, groups: []) cannot be fed to it directly.
This step parks every node in the member map on its own far-apart slot, writes
one box per group that contains exactly its members, and leaves the file ready
for `layout_grid.py <wf> <spec.json> --write`.

usage:
  python3 make_groups.py <in.json> <out.json> <members.json> [--colors]

members.json (order = top-to-bottom reading order inside the group):
{
  "Step 1 - Load models": [1, 2, 3],
  "Step 2 - Prompt": [5, 4, 6, 9, 10],
  "Step 6 - Decode & save": [19, 20]
}

After layout_grid.py runs, re-check that every node is inside exactly one frame
and that the second column of a 2-column group did not overflow: layout_grid.py
sizes a group's height from its FIRST column only.
"""
import json
import sys

src, dst, mem_p = sys.argv[1], sys.argv[2], sys.argv[3]
MEMBERS = json.load(open(mem_p))

wf = json.load(open(src))
nodes = {n["id"]: n for n in wf["nodes"]}
missing = [i for ids in MEMBERS.values() for i in ids if i not in nodes]
if missing:
    sys.exit(f"unknown node ids: {missing}")
assigned = [i for ids in MEMBERS.values() for i in ids]
dup = {i for i in assigned if assigned.count(i) > 1}
if dup:
    sys.exit(f"node ids in two groups: {sorted(dup)}")

# 1) one far-apart slot per node, in reading order, so a padded box captures
#    exactly its members and nothing else
x = 0.0
for title, ids in MEMBERS.items():
    y = 0.0
    for i in ids:
        n = nodes[i]
        n["pos"] = [x, y]
        y += (n["size"][1] or 100) + 400
    x += 4000.0

# 2) one frame per group, hugging its members with a 10 px pad
groups = []
for gi, (title, ids) in enumerate(MEMBERS.items(), start=1):
    x0 = min(nodes[i]["pos"][0] for i in ids) - 10
    y0 = min(nodes[i]["pos"][1] for i in ids) - 10
    x1 = max(nodes[i]["pos"][0] + nodes[i]["size"][0] for i in ids) + 10
    y1 = max(nodes[i]["pos"][1] + nodes[i]["size"][1] for i in ids) + 10
    groups.append({"id": gi, "title": title,
                   "bounding": [x0, y0, x1 - x0, y1 - y0],
                   "color": "#3f789e", "flags": {}})
wf["groups"] = groups

unassigned = [nid for nid in nodes if nid not in assigned]
json.dump(wf, open(dst, "w"), indent=2, ensure_ascii=False)
print("groups:", [(g["title"], g["bounding"]) for g in groups])
print("nodes outside the map (they will float):", unassigned)
