# Template note copy: brevity budget

The note is read on a canvas beside a 400 px node. Past ~1,800 characters it is taller than the graph it describes, and the user calls that out as "why is there so much stuff in here" — the complaint is about size on screen as much as word count.

## Budget

- Target **1,300–1,600 characters** for a simple 3-node api template. Hard ceiling ~1,800.
- Sections, in this order, nothing else: one-line intro (what it does + the one thing that is non-obvious) → numbered graph steps → input asset link → controls table → how to write the `prompt`, with the demo prompt quoted so the user has a working example.
- Multi-node graphs (switches, subgraphs, 6+ parameters) earn the extra length; a loader → node → save chain does not.

## Cut on sight

- **"What the demo run produced" narration** — output resolution, whether the seam banded, which pixels changed, "a two-shot source is the interesting case because…". The user watches the output; prose about it is filler.
- **The same mechanism explained twice** — intro says "nothing is stretched, only the surrounds are generated", then the paragraph under the table says it again.
- **Adjectives that carry no information** — "stay untouched", "keep your frame exactly where it is", "the interesting case".
- **Promotional intro sentences** — one sentence of what it does, not a hook plus a second sentence restating it.

## Measure before shipping

```bash
python3 .claude/skills/editing-workflow-json/scripts/note_length_audit.py templates
```

Prints chars + note box size per template, shortest to longest, with the median and every note over the ceiling. Judge against the **median across the corpus**, not the nearest sibling family: a family that is all 2.4k+ is a shared mistake, not a standard to match. Never defend a long note with "the others are like this too".

## One note per node, framed as what it does + how to use

When a graph has **two nodes that each need explaining**, that is two notes — one anchored beside each node, titled
with the node's display name and its one-line purpose (`ACE Music Flash Generate Music — text to audio`). One merged
note covering both gets rejected: each note is titled with its own node's name and says what that node does.

Body shape that survived, per node:

1. `# <node display name>` + one bold line saying what it is (`**Writes the score. No audio.**`).
2. One or two sentences on the role and what its outputs feed.
3. **How to use** — 2–4 bullets: what to wire, which switch changes what, what to do when you don't want the node
   (bypass key).
4. One closing line for the coupling rule that bites (e.g. `abc` wired forces `use_abc = true`).

Cut on sight: a settings-by-settings inventory (one bullet per widget), measured-timing tables, and capability essays.
A capability number belongs in the note only where a user plans around it (max length, cost), as **one line**.

Working budget from a real pass on a two-node music graph: each node note ≈ **1,000 chars**, page-level note ≈ 950.
Rejected sizes on the same graph: 6,100 chars (capability essay) → 2,200 (two nodes merged into one note) → 994. Expect
"too long, too wordy" at anything above ~1,200 for a canvas note — the complaint already starts at half the 1,800 ceiling
above when the note sits next to big nodes.

## Resize the box with the text

Stored `size` matters — a narrow tall box (e.g. 560 x 979) next to small nodes dominates the canvas even when the text is reasonable. Keep the note box roughly proportional to the text (about 1,100 px wide in the leftmost notes column) and check the re-exported copy too: re-exports often carry a hand-stretched size while the repo file kept the original.

## Debug notes inside a working graph

A troubleshooting note is read mid-run, not studied: budget **400–600 characters**, and expect to be asked to cut it twice. The shape that survived:

1. H1 = the symptom (`Empty "Generated caption"`), then one line saying what that means in practice (the video comes out as noise).
2. Three numbered cheap fixes, one line each — another seed / temperature, the numeric limit to raise, how to shorten the request.
3. A `## ` heading that introduces the last-resort swap (a partner text node: OpenAI ChatGPT, Anthropic Claude, Google Gemini, OpenRouter LLM, same request + policy, bypassed because it spends credits).
4. One closing line on the real budget (encoder clips beyond ~1,480 tokens).

- **Give the fallback its own heading.** Buried as the closing paragraph of another section it gets reported as missing — "why doesn't the note mention the partner node" — even though the text is there and correct.
- **Do not describe inner nodes, steps or subgraph internals** in the note; the graph is on screen next to it. Rewire the chain and the enumerated steps instantly become wrong. Say *what the user sees* (`the caption is empty`), not *which guard returned empty*.
- **Resize the box with the text** (~520×420 for ~470 characters) and re-run the overlap check after shrinking or growing it — a debug note parked at column x ≈ note_width + 120 next to the prompt group stays clear of the graph.
