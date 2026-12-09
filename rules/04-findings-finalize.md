# Step 4: Write Findings and Finalize

## Write `<target>/.claude/reviews/<KEY>.findings.json`

Matching `schemas/findings-draft.schema.json`:

```json
{
  "ticketKey": "<KEY>",
  "planHash": "<context.planHash>",
  "round": <context.round>,
  "boardMode": "parallel",
  "findings": [
    {"id": "F1", "source": "board", "lens": "structure", "dimension": "ownership",
     "severity": "major", "target": "ws2",
     "claim": "…", "evidence": "src/pricing/repo.ts:12",
     "recommendation": "…", "ruling": "upheld", "rulingReason": "…"}
  ],
  "reviewerInput": []
}
```

Copy `planHash` and `round` from the context exactly. Every finding carries the
challenger's `ruling` and `rulingReason`. You write findings; you never write
the verdict — the script computes it.

## Finalize

```
python3 scripts/gate.py finalize <KEY>
```

The script validates the findings (schema; ticketKey/planHash/round match the
context; every finding ruled; evidence path[:line] exists in the repo or the
`plan:` pointer resolves; target is a real ws/AC/AMB id or `plan`; unique ids),
then computes the verdict:

- any mechanical error or upheld `blocker` → `block`
- else any upheld `major`, reviewer-directed change, or open question → `revise`
- else → `accept-recommended`

and writes `<target>/.claude/reviews/<KEY>.review.json` with `requiredChanges`
(mechanical errors + upheld blockers/majors + reviewer changes + open questions)
and `suggestions` (upheld minors).

## Fix Loop

| Exit | Meaning | Do |
|------|---------|-----|
| 0 | review written | Go to step 5 |
| 1 | `errors[]` returned | Fix **every** error in the findings file (each has `code`, `path`, `message`, `fix`), rerun finalize. For `bad_evidence` with no real evidence, delete the finding |
| 1 | `stale_plan` / `stale_findings` | The plan changed: rerun prepare and the board |
| 2 | environment | Report and stop |
| 3 | attempts exhausted / already approved | Stop. Show the user the last errors and ask how to proceed |

Attempts are counted by the script (`policy.json` `limits.maxFinalizeAttempts`).
