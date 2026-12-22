# Completion and Protect

## The completion gate

Once every task is approved, run the gate over every active step:

1. `superra repro status .`
2. Resolve each step that is not `fresh` by [the stale rule](rerun-or-accept.md).
3. `superra repro status .` again.

The gate passes when every step is `fresh`, by execution or reviewed acceptance, except the steps reported to the researcher: those the stale rule left stale, and every `unverified` step, over which `status .` still exits 0. When the researcher asks for fresh execution, build with `--force`, naming every step to rerun (`.` for all).

**No registered steps:** `status .` reports that it selects no steps. An empty selection is no evidence for a result, so the gate passes only when no `## Results` rests on retained code, as in a prose, slide, or pen-and-paper tree. Otherwise register the producers ([designing-the-graph.md](designing-the-graph.md#what-earns-a-step)) and run the gate.

A failure blocks the completion menu:

- **A step failed:** read the log its status reason names to tell producer, environment, and declaration failures apart.
- **The build succeeded and status is still not `fresh`:** [diagnosing.md](diagnosing.md).
- **A result has no producer:** register one, or agree with the researcher that its input is external.

## Protect

Guard key results against unintended changes. Permanent results documentation suffices when the researcher chooses it; [drift tests](drift-test-quality.md), registered as [check steps](designing-the-graph.md#what-earns-a-step), and other checks add automated protection where useful.

- `[BLOCKING]` Protect researcher-confirmed key results, not every intermediate number.
- `[BLOCKING]` Record a protection mechanism and durable home for every researcher-confirmed key result.
- `[BLOCKING]` A protection update that changes expected results requires the same escalation as a meaningful result change.
- **Fold one reproduction decision into the protection proposal the researcher answers:** which inputs are external.
