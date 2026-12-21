#!/usr/bin/env python3
"""Lay out a multi-case template as a grid of blocks: one note above its own group.

Why: in a "4 cases, pick one" graph the generic notes-leftmost grid puts case 2's
note two screens below case 2's frame. A block = [caption note] + [its frame],
blocks arranged on a 2-D grid, keeps every note attached to the thing it explains
and keeps the canvas roughly 3:2 instead of 3:5.

usage:
    python3 layout_cases_grid.py <workflow.json> <spec.json> <geo.json> [--write]

geo.json comes from measure_nodes.py (rendered DOM boxes at scale 1). Stored
`node.size` under-reports by 30-58 px, which is how a 70 px gap renders as an
overlap; this script spaces by the DOM box and leaves `size` untouched.

spec.json:
{
  "note_w": 560, "note_gap": 20, "block_gap": 130, "row_gap": 90,
  "margin": [70, 100, 70, 40], "node_gap": 70, "col_gap": 80,
  "note_heights": {"7": 195},
  "blocks": [
    [{"note": 7, "group": "Case 1 · ...", "columns": [[2], [3], [4,5,6]]},
     {"note": 15, "group": "Case 2 · ...", "columns": [[8,9], [10,11], [12,13], [14]]}],
    [...]
  ]
}
"""
import json
import sys


def main():
    wf_path, spec_path, geo_path = sys.argv[1], sys.argv[2], sys.argv[3]
    write = "--write" in sys.argv
    w = json.load(open(wf_path))
    spec = json.load(open(spec_path))
    geo = {int(r["id"]): r for r in json.load(open(geo_path))}
    nodes = {n["id"]: n for n in w["nodes"]}
    groups = {g.get("title"): g for g in w.get("groups", [])}

    def eff(nid):
        g = geo.get(nid) or {}
        dom = g.get("dom")
        return tuple(dom) if dom else tuple(nodes[nid]["size"])

    ml, mt, mr, mb = spec.get("margin", [70, 100, 70, 40])
    node_gap = spec.get("node_gap", 70)
    col_gap = spec.get("col_gap", 80)
    note_w = spec.get("note_w", 560)
    note_gap = spec.get("note_gap", 20)
    block_gap = spec.get("block_gap", 130)
    row_gap = spec.get("row_gap", 90)
    note_h = {int(k): v for k, v in (spec.get("note_heights") or {}).items()}

    y = 0
    header = spec.get("header")
    if header:
        hn = nodes[header["note"]]
        hw = header.get("width", 3200)
        hh = note_h.get(int(header["note"])) or header.get("height") or eff(header["note"])[1]
        hn["pos"] = [0, y]
        hn["size"] = [hw, hh]
        y += max(hh, eff(header["note"])[1]) + row_gap

    for row in spec["blocks"]:
        # every frame in a row starts at the same y: use the tallest caption in the row
        row_note_h = max(max(note_h.get(int(b["note"])) or eff(b["note"])[1], eff(b["note"])[1])
                         for b in row)
        row_h = 0
        x = 0
        for blk in row:
            cols = blk["columns"]
            col_ws = [max(eff(i)[0] for i in c) for c in cols]
            col_hs = [sum(eff(i)[1] for i in c) + node_gap * (len(c) - 1) for c in cols]
            content_w = sum(col_ws) + col_gap * (len(cols) - 1)
            content_h = max(col_hs)
            gw = content_w + ml + mr
            gh = content_h + mt + mb

            nn = nodes[blk["note"]]
            nh = note_h.get(int(blk["note"])) or eff(blk["note"])[1]
            nn["pos"] = [x, y]
            nn["size"] = [note_w, nh]
            # rendered box = stored + chrome, so advance by the DOM height, not `size`
            nh_eff = row_note_h

            g = groups.get(blk["group"])
            if g is None:
                raise SystemExit("group not found: %r" % blk["group"])
            gy = y + nh_eff + note_gap
            g["bounding"] = [x, gy, gw, gh]

            cx = x + ml
            for ci, col in enumerate(cols):
                ny = gy + mt + (content_h - col_hs[ci]) // 2
                for nid in col:
                    nw, nh2 = eff(nid)
                    nodes[nid]["pos"] = [cx + (col_ws[ci] - nw) // 2, ny]
                    ny += nh2 + node_gap
                cx += col_ws[ci] + col_gap

            row_h = max(row_h, nh_eff + note_gap + gh)
            x += gw + block_gap
        y += row_h + row_gap

    json.dump(w, open(wf_path, "w"), indent=2, ensure_ascii=False)
    open(wf_path, "a").write("\n")
    print("wrote", wf_path)


if __name__ == "__main__":
    main()
