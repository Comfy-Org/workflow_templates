# LLM → JSON caption pipelines (structured-prompt models)

Graphs where a text-generation node writes a JSON caption and a later node extracts one key before encoding
(PAN2 world-state captions, any "rewriter" node). The encoder receives free text, so a malformed caption is not
an error the graph can see — it silently becomes a bad video.

## Why the key-extraction node fails

- `JsonExtractString` walks every `{` in the text, `raw_decode`s at each, and returns **the first object that parses**.
  If that object lacks the key it returns `""` and stops — it does not try the next candidate, and it never validates
  the *value* (a nested JSON string is returned as-is even when its own braces are unbalanced).
- `TextGenerateV2` returns only the text **after `</think>`**. If generation is cut by `max_length` while still inside a
  reasoning block, the node's output is empty and it looks like "the model returned nothing".
- `max_length` is a cap, not a target. Measured on one prompt: 600 → reply truncated mid-string → extracted caption
  empty; 900 / 1200 / 1600 / 8192 → identical 2,953-char reply. Raising the limit can never empty the output; only
  lowering it truncates. ~1,480 encoder tokens is the caption's real budget (soft), 1,536 the hard cap.
- Malformations that are **not** truncation: double- or triple-escaped inner quotes, one missing `}` in the inner
  object, a stray `"` after the wrapper, ```` ```json ```` fences plus a trailing sentence, a second JSON object
  after the wrapper.

## Guard chain (core nodes only, verified end to end)

Insert between the text generator and `Encode positive`; keep the old extractor in place but bypassed (`mode: 4`) so
users can compare, and retitle it so it reads as legacy.

| # | node | widget values |
|---|---|---|
| 1 | `RegexReplace` | pattern `(?s)^(.*\}).*$` · replace `\1` · dotall ✅ |
| 2 | `RegexExtract` | pattern `"refined_prompt"\s*:\s*"(.*)"` · mode `First Group` · dotall ✅ |
| 3 | `RegexReplace` | pattern `\\+"` · replace `"` |
| 4 | `RegexReplace` | pattern `[\\}"\s]+$` · replace `}}` |

Why this order: step 1 drops everything after the last `}` (fences, prose, stray quotes) so step 2's greedy `(.*)`
lands on the wrapper's closing quote; step 3 collapses any escaping depth back to one level; step 4 forces the tail
to the two braces the schema always ends with (last key is `quality`).

Measured coverage: normal · double-escaped · one missing `}` · fenced + trailing prose · trailing stray quote → all
parse with the expected 7 keys and contiguous event ranges. Not coverable: a reply cut before its closing quote
(max_length problem), or a reply with no wrapper at all (the policy prompt owns that).

## Verify without a full render

Build a mini API prompt that keeps only the rewriter chain (clip loader, prompt + policy strings, `Format Text`
request, the text generator, one `PreviewAny` on its output and one after each guard) and `POST /prompt`; read
`/history/<id>` → `outputs["<id>"]["text"][0]`. That shows the raw reply and every intermediate string in ~6 s,
before spending a one-minute video render. Then `json.loads` the final caption and assert key count and the event
time ranges against the requested duration.

## Pitfalls

- `RegexReplace` is Python `re.sub`: backreferences are `\1`, never `$1`; `case_insensitive` defaults to **true**
  (harmless for symbolic patterns, not for words); `count` 0 replaces all.
- Greedy `(.*)` without step 1 swallows a second JSON object or a `"quoted"` sentence that follows the wrapper.
- Collapsing all backslashes before quotes (step 3) corrupts a caption that legitimately contains an escaped quote
  inside a string value; the alternative single-level `\\"` → `"` instead fails on double-escaped replies. Pick one
  per model and say which in the note.
- Do not "clean" the wrapper's own tail: `{"refined_prompt": "…"}` legitimately ends `}}"}` when the inner JSON is
  complete. Only an unbalanced inner object is a defect — count braces, don't eyeball a preview.
- Label previews by stage (`raw reply` / `caption sent to encoder`). A preview still showing the wrapper is not the
  encoder input; debugging the wrong one sends users chasing a non-bug.
- Rewiring this chain obsoletes the graph's debug note: step numbers, symptoms and the failure table inside the note
  describe the old path. Rewrite the note in the same edit and re-size it —
  ~1.8k characters of copy needs ~520x900 px, not 420x510, or the tail is clipped.
- "The caption is empty" and "the caption parses but the video is noise" are different failures: the first is
  extraction/truncation, the second is a caption that lost required keys or event time coverage.
- Any regex written into a node must be mirrored into `widgets_values_named` (see `references/pitfalls.md`).
- The user may wrap the four guards into a subgraph. Name it by what it does (`Extract Caption JSON`), not by its
  position, and expect the offline path to stop working: an offline API-prompt converter refuses the file
  with `workflow contains subgraph definitions; this offline converter only handles flat graphs`. Validate that
  revision by JSON invariants instead — every `links` endpoint resolves to a node id, the subgraph instance's `type`
  equals `definitions.subgraphs[].id`, no `inputs[].link` dangles — and say plainly that the headless conversion is
  unavailable rather than claiming a run was verified. Subgraph expansion in the converter is the real fix.
- A debug note that describes guard internals ages badly: the moment the chain becomes a subgraph, rewrite the note
  to "caption is empty → the rewriter returned nothing usable" plus the three cheap fixes and the API-model fallback,
  without naming the inner nodes (see `references/note-copy-brevity.md`).
