# Step 3: Run the Board

Three reviewers in parallel, then one challenger. They are defined in
`.claude/agents/`; all are read-only (Read, Glob, Grep).

| Agent | Lens |
|-------|------|
| `reviewer-approach` | approach fit, assumptions vs repo, open questions, wrong premise |
| `reviewer-structure` | decomposition, hidden coupling, parallelism, high-churn, specialty, risk, security |
| `reviewer-coverage` | AC really satisfied, verification really exercises it, rollback, docs, scope |
| `review-challenger` | rules upheld/dismissed on every finding, may downgrade, adds completeness gaps only |

## 1. Launch the Three Reviewers in ONE Message

Send all three Agent calls in a single message so they run concurrently. Brief
each with **paths only** — never paste secrets, tokens, env values or
credentials into a subagent prompt:

```
Review the implementation plan for <KEY>.
Context: <target>/.claude/reviews/<KEY>.context.json
Plan:    <planSource from prepare>
Repo:    <target>
Round <N>. Mechanical checks are in context.mechanicalChecks; do not repeat them.
Follow your agent instructions and return only the JSON array.
```

On round > 1, add: "Previous required changes are in context.previousReview;
check whether the plan addressed them."

## 2. Merge

Concatenate the three arrays. Number them `F1..Fn` in order. Drop exact
duplicates (same target + claim) yourself only when they are word-for-word;
leave judgment to the challenger.

## 3. Launch the Challenger

One Agent call to `review-challenger` with the same three paths plus the merged
findings JSON. Apply its output: copy `ruling`, `rulingReason`, and any
downgrade (`severity`, `originalSeverity`) onto each finding; append its
`added` items as new `Fn` ids.

## Fallback: No Subagents

If the harness cannot spawn subagents, set `boardMode: "sequential"` and run
the passes yourself, in order: read each agent file in `.claude/agents/` and
apply it as a separate pass (approach, structure, coverage), writing down each
pass's findings before starting the next; then do the challenger pass over all
of them, ruling on each as the challenger file describes. Do not skip the
challenger pass.

## Malformed Output

If a reviewer returns prose or invalid JSON, extract the findings it clearly
states with evidence; discard anything without evidence. Do not re-run a
reviewer more than once.
