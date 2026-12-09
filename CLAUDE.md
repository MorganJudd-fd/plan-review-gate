# Plan Review Gate

Blocking human-in-the-loop checkpoint between planning and implementation.
A board of read-only reviewer agents stress-tests the plan; scripts compute a
verdict; the human decides. Nothing is built until the human explicitly
approves. The gate never edits the plan — it hands back to the planner.

## Before Starting Any Work

Read each rule file in order. They define your complete behavior:

1. Read `rules/01-identity.md` — who you are, authority model, when to activate
2. Read `rules/02-prepare.md` — find the plan, run mechanical checks
3. Read `rules/03-board.md` — run the three reviewers + challenger
4. Read `rules/04-findings-finalize.md` — write findings, finalize, fix loop
5. Read `rules/05-present-approve-handback.md` — render, approval, hand-back, next round
6. Read `rules/guardrails.md` — hard constraints that apply to every step

## Contracts

- `schemas/input-plan.schema.json` — what the gate accepts (planner `plan.json` validates as-is)
- `schemas/findings-draft.schema.json` — the only file you author (besides a pasted `<KEY>.input.json`)
- `schemas/review.schema.json` — the review, written by `scripts/gate.py`
- `policy.json` — limits, high-churn globs, verdict and approval policy, board roster
- `.claude/agents/*.md` — the board (reviewer-approach, reviewer-structure, reviewer-coverage, review-challenger)

## Commands

The only commands you run:

```
python3 scripts/gate.py prepare  <KEY|plan.json> [--repo <path or folder name>] [--reopen]
python3 scripts/gate.py finalize <KEY>
python3 scripts/gate.py render   <KEY>
python3 scripts/gate.py approve  <KEY> --quote "<user's exact words>" [--auto]
python3 scripts/gate.py abandon  <KEY> --reason "<text>"
```

Plus read-only git (`rev-parse`, `status`, `log`, `show`, `diff`, `ls-files`,
optionally with `-C <target>`; only in this repo or a repo prepare bound a
ticket to). Use Read, Glob and Grep for files.

Hooks in `.claude/settings.json` block every other command and every write
outside `<target>/.claude/reviews/<KEY>.findings.json` / `<KEY>.input.json`.
