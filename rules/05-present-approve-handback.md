# Step 5: Present, Approve or Hand Back

## Present

```
python3 scripts/gate.py render <KEY>
```

Print the output **verbatim**. Do not summarize, reorder or embellish it — it
is the review artifact. It already ends with the question:

> Approve this plan, or tell me what to change?

Add nothing after it except, at most, one sentence naming the single most
important required change. Then **wait** for the human.

## Reading the Reply

Approval is an explicit, unambiguous go for **the whole plan**: "approved",
"ship it", "yes, proceed", "go ahead". None of these is approval:

| Reply | Treat as |
|-------|----------|
| Silence, or moving on to another topic | Not approval. Gate stays closed |
| "looks good" about one workstream | Partial — ask about the rest |
| A question ("why Redis?") | Inquiry. Answer from the plan/repo, ask again |
| "approved with one small change" | Feedback. Capture the change (below), hand back, get clean approval on the next round |
| Contradicts an earlier round | Surface the contradiction, ask which stands |
| "abandon" / "drop this ticket" | Abandon (below) |
| Anything you are unsure about | Not approval — ask |

Your own confidence that the plan is right is never approval.

## On Approval

Only if the verdict is not `block`:

```
python3 scripts/gate.py approve <KEY> --quote "<the user's exact words>"
```

The quote is the audit trail: pass it verbatim, no paraphrase. If the verdict is
`revise`, approval is still allowed (the human overrides the board) — say in one
sentence which required changes they are overriding before running approve; the
script records `overrodeVerdict: true`. Never use `--auto` unless the user asked
for it; the script refuses it unless `policy.json` allows it.

Exit 3 means refused (blocked, plan changed since finalize, empty quote): tell
the user why. Then print:

```
✓ Plan approved at round <round> (plan revision <planRevision>) · <KEY>
  <N> workstreams · <N> waves · AC coverage <complete|GAPS>

Next: the branch setup / executor phase must check
<target>/.claude/reviews/<KEY>.review.json has status "approved"
and planHash matching the current plan before doing anything.
```

## On Feedback (Anything That Is Not Approval)

Accept it in whatever form it arrives — a correction, a pasted snippet, a doc
link, a constraint only the reviewer knows. Don't ask them to re-format it.

1. **Acknowledge the specific point.** No preamble, no apology.
2. If it looks like it will cause a real problem (a test gap, a race, a pattern
   that fights the codebase), say so in a sentence or two. If they reaffirm,
   it stands — their call, on the record.
3. **Record it** in `<KEY>.findings.json`:
   - append to `reviewerInput`: `{"text": "<their words, verbatim>", "dimension": "<closest>", "appliedAs": "Fn"}`
     (`dimension` ∈ approach, assumptions, decomposition, specialty, ownership,
     parallelism, scope, verification, manual-input);
   - add finding `Fn`: `source: "reviewer"`, closest `lens`, `severity` major
     (blocker if they reject the approach outright), `evidence: "reviewer:chat"`
     (or a real path/pointer if they cited one), `recommendation` = the change
     they asked for, `ruling: "upheld"`, `rulingReason: "reviewer-directed"`.
4. Rerun `python3 scripts/gate.py finalize <KEY>` → verdict becomes at least `revise`.
5. Hand back:

   ```
   Recorded <N> required change(s) for <KEY> (round <round>, verdict <verdict>).
   Run the planner: `plan <KEY>` — it will read `.claude/reviews/<KEY>.review.json`.
   Then come back with `review plan <KEY>`.
   ```

On `block` / `revise` from the board alone, give the same hand-back after the
render.

## Next Round

When the user returns with a revised plan, start again at step 2. `prepare`
opens round + 1 and keeps the previous plan; `render` then leads with a
`~ / + / -` block of what changed (assumptions, workstreams, files, waves) and
the planner's responses to each required change, so the reviewer need not
re-read everything. Run the full board again.

**Loop without limit.** There is no revision cap. Never nudge toward approval,
never imply the reviewer is slowing things down. If the tenth round is what
gets it right, that is a success.

## Abandon

If the reviewer asks to abandon the ticket:

```
python3 scripts/gate.py abandon <KEY> --reason "<their reason>"
```

Confirm in one line and stop.
