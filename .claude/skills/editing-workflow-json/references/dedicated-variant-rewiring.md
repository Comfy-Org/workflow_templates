# Dedicated single-model variant: drop the switches, rewire straight through

When a template is dedicated to **one specific model or adapter** (a partner post-train adapter, a single-checkpoint
variant, …), do not keep the "switch + fallback branch" pattern. The rule is explicit: **a dedicated template is one
straight wired path** — no `ComfySwitchNode` + `PrimitiveBoolean` + fallback `BasicScheduler` / spare sampler. A
fallback path is a general-template pattern, and mixing the two gets the work sent back.

Remove every node of that semantics in one pass: `ComfySwitchNode`, the `PrimitiveBoolean` driving it, any
`PrimitiveInt` that only fed the fallback branch, `BasicScheduler`, and the second `KSamplerSelect` for the
non-target sampler.

## Take the source file from git HEAD, not an outside working copy

The repo's copy of a template often carries node metadata an outside copy lacks (`properties.models` download URLs,
`Node name for S&R`). Regenerating from an earlier exported working copy silently wipes that metadata, and then
`analyze_models` reports a wall of `missing properties.models`.

```bash
git -C <repo> show HEAD:templates/<old name>.json > /tmp/base.json
```

## The rewrite order that works (the wrong order overwrites its own work)

1. Fix the drop set, and read where `on_true` comes from: `ComfySwitchNode`'s input with `name == "on_true"` maps to
   its link's `(src_node, src_slot)`.
2. Rewire: walk the links and **test the target first** (`dst in drop` → drop the link), then the source:
   - `src in on_true` → re-point that link's `src`/`src_slot` at the `on_true` source (keep the link id);
   - `elif src in drop` → drop the link.
   Reversed order (checking `src in drop` first and continuing) drops **every** link the switch emits, so
   `SamplerCustomAdvanced`'s `sampler`/`sigmas` inputs disappear — the symptom is a graph that loads with a dangling
   sampler/sigmas.
3. Renumber the link ids (contiguous) and remap `inputs[].link` with them.
4. **Rebuild every node's `outputs[].links` from the final link table**: clear every output slot's `links`, append
   from the link table, then set empty arrays to `None`. Deleting or editing the link array without rebuilding this
   column leaves "the source slot does not register that link" inconsistencies (the frontend cannot draw the wire,
   and may report MissingLink).
5. Fix the note / template description sentences that mention a switch, fallback or toggle — if the copy does not
   change, the user opens the file, reads "turn the switch off" and assumes the edit was wrong.

## File-operation order around a rename

**Delete or rename the old file first, then write the new one.** The reversed version (write the new file, then
`os.rename(old, new)`) overwrites the file you just wrote with the old content and raises no error — the symptom is
"the edited file has the same node count and the switch is back".

## Structural self-check (must run)

Run `scripts/check_wf_links.py` (in this pack). Four criteria: both endpoints of every link exist; the target slot and
`inputs[].link` point at each other; the source slot's `outputs[].links` contains the link; no input/output reference
points at a non-existent link. A template schema check alone is not enough — the schema does not check consistency of
the link registry.
