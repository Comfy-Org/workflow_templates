#!/usr/bin/env python3
"""Backfill Hub categories (`compatibility.website.categories`) on live workflow records.

Evidence order follows ccc-workspace/references/hub-page-completeness.md §6:
  1. same `template_name` already categorized elsewhere in the live corpus
  2. unambiguous sibling slug family (`image-upscale-*`, `api-kling45-*`, ...)
  3. explicit task/keyword rules from the house convention table
  4. repo template section majority fallback (only when unambiguous)
Records authored by another actor are listed and skipped. Dry-run by default; `--write`
PUTs the whole draft document with one change id, preserving compatibility.website fields in place.

Usage:
  python scripts/ccc/backfill_categories.py [--write --change-id fix-ccc-categories-YYYYMMDD]
"""
import argparse
import collections
import json
import os
import re
import time
from pathlib import Path
import requests

BASE = "https://cloud.comfy.org/api/v1/catalog"
VALID = {
    "generate-video", "generate-images", "edit-images", "edit-video",
    "controlnet-and-tools", "upscale-and-restore", "3d-models-and-textures",
    "product-fashion-and-ads", "vfx-and-motion-transfer", "music-and-sound",
    "voice-and-speech", "lip-sync-and-avatars", "animate-characters",
    "swap-faces-and-characters", "storyboards", "sprite-sheets-and-game-assets",
    "anime-pixel-art-and-comics", "architecture-and-interiors",
}
SERVER = {
    "expected_draft_rev", "expected_revision_uid", "uid", "owner_uid", "saved_by_uid",
    "revision_uid", "catalog_rev", "edit_sequence", "digest", "draft_generation",
    "is_deleted", "saved_at", "change_id", "byte_size", "content_hash", "hash_algorithm",
}
SCRATCH = os.path.expanduser("~/.hermes/cache/scratch")


def api():
    key = os.environ.get("CCC_API_KEY")
    if not key:
        raise SystemExit("CCC_API_KEY is required")
    s = requests.Session(); s.trust_env = False
    s.headers.update({"X-API-Key": key, "Accept": "application/json"})
    return s


def fetch_workflows(s):
    out = []; cur = None
    while True:
        params = {"kind": "WORKFLOW", "limit": 100}
        if cur: params["cursor"] = cur
        r = s.get(BASE + "/items", params=params, timeout=120); r.raise_for_status()
        j = r.json()
        out.extend(j.get("items") or j.get("data") or [])
        if not j.get("has_more"): break
        cur = j.get("next_cursor")
    return out


def doc(x): return x.get("data") or x


def cats(d):
    return (((d.get("compatibility") or {}).get("website") or {}).get("categories") or [])


def section(d):
    tc = d.get("template_category") or {}
    return tc.get("title") if isinstance(tc, dict) else None


def slug_family_keys(slug):
    parts = [p for p in (slug or "").split("-") if p]
    return ["-".join(parts[:n]) for n in range(2, min(5, len(parts)) + 1)]


def build_model(items):
    exact = collections.defaultdict(set)
    fam = collections.defaultdict(collections.Counter)
    sec = collections.defaultdict(collections.Counter)
    for x in items:
        d = doc(x); c = tuple(sorted(cats(d)))
        if not c: continue
        if d.get("template_name"): exact[d["template_name"]].add(c)
        for k in slug_family_keys(d.get("slug")):
            fam[k][c] += 1
        st = section(d)
        if st: sec[st][c] += 1
    return exact, fam, sec


RULES = [
    ("try-on/product", r"\btry[- ]?on\b|product[- ]?(photo|mockup|placement|ad|shoot)|\b(?:product|fashion)\b|virtual try", ["product-fashion-and-ads", "edit-images"]),
    ("music", r"\b(music|song|soundtrack|sfx|stem separation|text to music|music cover|text to audio)\b", ["music-and-sound"]),
    ("voice", r"\b(tts|text[- ]to[- ]speech|voice clone|speech|dubbing|video translation|dialogue)\b", ["voice-and-speech"]),
    ("avatar", r"\b(lip[- ]?sync|talking|avatar|omnihuman)\b", ["lip-sync-and-avatars"]),
    ("upscale", r"\b(upscale|upscaler|imagesr|restore|hdr|enhance|seedvr2|topaz|relayvsr|image upscal)\b", ["upscale-and-restore"]),
    ("control", r"\b(depth|pose|segmentation|controlnet|face[- ]detection|union control)\b", ["controlnet-and-tools"]),
    ("3d", r"\b(3d|mesh|texture|pbr|splat|tripo|hunyuan[- ]?3d|rodin|meshy|direct3d|refine|mesh refinement|model to uv|rigging)\b", ["3d-models-and-textures"]),
    ("vector", r"\b(svg|vector|icon set)\b", ["generate-images"]),
    ("edit-video", r"\b(video edit|video[- ]edit|extend video|reframe|video inpaint|matte export|vfx|shot edit|video remix|restyle|character replacement)\b", ["edit-video"]),
    ("image-edit", r"\b(image edit|image[- ]edit|precise edit|inpaint|outpaint|object[- ]removal|remove[- ]background|relight)\b", ["edit-images"]),
    ("t2v/i2v", r"\b(text[- ]to[- ]video|image[- ]to[- ]video|reference[- ]to[- ]video|\bt2v\b|\bi2v\b|omniref)\b", ["generate-video"]),
    ("t2i", r"\b(text[- ]to[- ]image|text[- ]to[- ]image|image creation|text to image)\b", ["generate-images"]),
    ("storyboard", r"\bstoryboard", ["storyboards"]),
    ("architecture", r"\b(architecture|interior|room|floor plan)\b", ["architecture-and-interiors"]),
    ("anime", r"\b(anime|pixel art|comic)\b", ["anime-pixel-art-and-comics"]),
    ("game-assets", r"\b(sprite sheet|game asset|icon set)\b", ["sprite-sheets-and-game-assets"]),
    ("llm", r"\b(llm|language model|prompt enhancer|qwen[- ]?vl|claude|gpt|gemini|gemma|grok|kimi|seed[- ]2)\b", ["controlnet-and-tools"]),
    ("vfx", r"\b(motion transfer|animate)\b", ["vfx-and-motion-transfer"]),
    ("swap", r"\b(face swap|character swap|swap faces|character replacement)\b", ["swap-faces-and-characters"]),
]


def rule_match(d):
    text = " ".join([
        d.get("title") or "", d.get("slug") or "", d.get("template_name") or "",
        " ".join(d.get("tags") or []),
    ]).lower()
    for name, pat, out in RULES:
        if re.search(pat, text):
            return name, out
    return None


OVERRIDES = {
    # 8 titles the automatic evidence order leaves unresolved; decided against categorized siblings
    "Muse Video 2.0: Video Extend": ["edit-video"],
    "HappyWan: Video Extension": ["edit-video"],
    "Wan 2.1 ID-V2V: Video Restyling": ["edit-video"],
    "Surface Normal Estimation: Marigold V2": ["controlnet-and-tools"],
    "Albedo Estimation: Marigold V2": ["3d-models-and-textures"],
    "Frame Interpolation: FILM or RIFE": ["upscale-and-restore", "edit-video"],
    "Krea-2 Int8: Image Style Reference": ["edit-images"],
    "Layer Decomposition: Nano Banana 3": ["edit-images"],
}


def choose(d, exact, fam, sec):
    tn = d.get("template_name")
    if d.get("title") in OVERRIDES:
        return "override", list(OVERRIDES[d["title"]])
    if tn and exact.get(tn) and len(exact[tn]) == 1:
        return "same-template", list(next(iter(exact[tn])))
    best = None
    for k in slug_family_keys(d.get("slug")):
        c = fam.get(k)
        if c:
            top, n = c.most_common(1)[0]
            total = sum(c.values())
            if total >= 2 and n / total >= 0.8 and (best is None or len(k) > len(best[0])):
                best = (k, list(top))
    if best:
        return f"family:{best[0]}", best[1]
    r = rule_match(d)
    if r:
        return f"rule:{r[0]}", r[1]
    st = section(d)
    if st and sec.get(st):
        top, n = sec[st].most_common(1)[0]
        if n / sum(sec[st].values()) >= 0.75:
            return f"section:{st}", list(top)
    return None, None


def get_state(s):
    r = s.get(BASE + "/draft/staging", params={"representation": "page", "limit": 1}, timeout=60)
    r.raise_for_status(); return r.json()["state"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--change-id")
    ap.add_argument("--report", default=os.path.join(SCRATCH, "backfill_categories_report.jsonl"))
    args = ap.parse_args()
    report = Path(args.report)
    report.parent.mkdir(parents=True, exist_ok=True)
    report.touch()
    s = api()
    ctx = s.get(BASE + "/authoring-context", timeout=60).json()
    actor = ctx.get("actor_uid")
    rows = fetch_workflows(s); exact, fam, sec = build_model(rows)
    missing = [doc(x) for x in rows if not cats(doc(x))]
    rows_out = []
    for d in missing:
        if d.get("author_uid") != actor:
            rows_out.append({"uid": d.get("uid"), "title": d.get("title"), "status": "skip-other-author"})
            continue
        src, picked = choose(d, exact, fam, sec)
        if not picked:
            rows_out.append({"uid": d.get("uid"), "title": d.get("title"), "status": "unresolved"})
            continue
        picked = [c for c in picked if c in VALID]
        if not picked:
            rows_out.append({"uid": d.get("uid"), "title": d.get("title"), "status": "unresolved"})
            continue
        rec = {"uid": d.get("uid"), "title": d.get("title"), "slug": d.get("slug"),
               "categories": picked, "source": src, "status": "dry-run"}
        if args.write:
            if not args.change_id:
                raise SystemExit("--change-id required with --write")
            r = s.get(BASE + f"/draft/items/{d['uid']}", timeout=60)
            if r.status_code != 200:
                rec.update(status="error", reason=f"draft GET {r.status_code}"); rows_out.append(rec); continue
            draft = r.json()
            cid = (draft.get("change_id") or "").strip()
            OUR_PREFIXES = ("ccc-", "ci-ccc-", "fix-ccc-", "sync-ccc-", "feat-ccc-")
            if cid and not cid.startswith(OUR_PREFIXES):
                rec.update(status="skip-foreign", reason=f"draft holds {cid} (an edit we did not write)")
                rows_out.append(rec); print(json.dumps(rec, ensure_ascii=False), flush=True); continue
            saved = draft.get("saved_by_uid")
            if saved and actor and saved != actor:
                rec.update(status="skip-foreign", reason=f"draft saved_by_uid {saved} is not our actor")
                rows_out.append(rec); print(json.dumps(rec, ensure_ascii=False), flush=True); continue
            existing = cats(draft)
            if existing:
                if existing == picked:
                    rec.update(status="already")
                else:
                    rec.update(status="skip-existing", reason=f"categories already set to {existing}")
                rows_out.append(rec); print(json.dumps(rec, ensure_ascii=False), flush=True); continue
            lr = s.get(BASE + f"/items/{d['uid']}", timeout=60)
            if lr.status_code == 200:
                ld = lr.json(); ld = ld.get("data") or ld
                if cats(ld):
                    rec.update(status="skip-existing", reason=f"live categories already set to {cats(ld)}")
                    rows_out.append(rec); print(json.dumps(rec, ensure_ascii=False), flush=True); continue
            else:
                rec.update(status="error", reason=f"live GET {lr.status_code}")
                rows_out.append(rec)
                continue
            out = {k: v for k, v in draft.items() if k not in SERVER}
            comp = dict(out.get("compatibility") or {})
            website = dict(comp.get("website") or {})
            website["categories"] = picked
            comp["website"] = website; out["compatibility"] = comp
            out["change_id"] = args.change_id
            st = get_state(s)
            out["expected_draft_rev"] = st["draft_rev"]
            out["expected_revision_uid"] = draft.get("expected_revision_uid")
            for attempt in range(4):
                if attempt:
                    current = s.get(BASE + f"/draft/items/{d['uid']}", timeout=60)
                    revision = out["expected_revision_uid"]
                    if (current.status_code != 200 or not revision
                            or current.json().get("expected_revision_uid") != revision):
                        rec.update(status="error", reason="cannot confirm unchanged category draft")
                        break
                    out["expected_draft_rev"] = get_state(s)["draft_rev"]
                pr = s.put(BASE + f"/draft/items/{d['uid']}", json=out, timeout=120)
                if pr.status_code == 200:
                    rec.update(status="updated", change_id=args.change_id); break
                if pr.status_code in (409, 429, 503):
                    time.sleep(2 + attempt); continue
                rec.update(status="error", reason=f"PUT {pr.status_code}: {pr.text[:160]}"); break
            else:
                rec.update(status="error", reason="PUT conflict after retries")
        rows_out.append(rec)
        print(json.dumps(rec, ensure_ascii=False), flush=True)
    with open(args.report, "a") as f:
        for r in rows_out: f.write(json.dumps(r, ensure_ascii=False) + "\n")
    c = collections.Counter(r["status"] for r in rows_out)
    print("SUMMARY", dict(c), "total missing", len(missing), "actor", actor)
    return int(bool(c["error"] or c["failed"]))


if __name__ == "__main__":
    raise SystemExit(main())
