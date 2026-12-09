# Plan Review Gate

Blocking human approval gate between planning and implementation in the
Plan → Implement → Verify cycle. Nothing gets built until a human explicitly
approves the plan.

- **Board recommends, human decides.** Three read-only reviewer agents
  (approach, structure, coverage) run in parallel; a challenger rules on each
  finding. `scripts/gate.py` computes the verdict deterministically.
- **Gate never edits the plan.** On `block` / `revise` it writes
  `requiredChanges` to `<KEY>.review.json`; `implementation-planner-agent`
  ingests them on its next run.
- **No LLM in scripts, no API key.** The harness (Claude Code's Agent tool)
  runs the board; scripts are stdlib Python.

## Prerequisites

- [Claude Code](https://claude.ai/code)
- Git and Python 3.9+ on PATH (stdlib only)

## Quick Start

```bash
cd ~/Source/Workflow/plan-review-gate
claude --add-dir /path/to/target-repo
```

Then:

```
review plan PROJ-1234                 # finds the planner's plan
review plan PROJ-1234 --repo commerce # folder name under ~/Source, or absolute path
review /path/to/plan.json
```

**Launch Claude from this repo** (not from inside another agent repo — their
hooks block these writes). `--add-dir` lets Read/Glob/Grep see the target.

## Flow

```
prepare ──► board (3 reviewers ∥) ──► challenger ──► findings.json ──► finalize ──► render
                                                                                     │
               ┌──────────── "approved, ship it" ◄───────────────────────────────────┤
               ▼                                                                     │
           approve --quote                       feedback / block / revise ──► hand back to planner
                                                                                     │
                                                    planner revises ──► prepare (round + 1) ──► …
```

## Input

Any JSON matching `schemas/input-plan.schema.json`; required: `ticket{key,summary}`,
`summary`, `workstreams[]` each with `id`, `title`, `filesOwned[{path,action}]`,
`acceptanceCriteria[]`, `dependsOn[]`, `verification[]`. The planner's
`<KEY>.plan.json` validates as-is; extra fields are ignored. If `waves` are
absent the gate computes them.

Lookup: explicit path → `<target>/.claude/plans/<KEY>.plan.json` →
`<target>/.claude/reviews/<KEY>.input.json` (a plan pasted in chat) → ask.
Brief (optional, for AC ids): `.claude/jira-cycle/<KEY>.json` →
`.claude/plans/<KEY>.input.json`.

## Target Repository

`prepare` binds `KEY → repo` in `.claude/targets.json` (git-ignored;
`GATE_TARGETS_FILE` overrides). Order: `--repo`, the plan's
`repository.toplevel`, an existing binding, a search of `repoSearch.roots` for
`.claude/plans/<KEY>.plan.json` or `.claude/jira-cycle/<KEY>.json`, else ask.

## Output

`<target>/.claude/reviews/` (ignored via `.git/info/exclude`):

| File | Writer | Purpose |
|------|--------|---------|
| `<KEY>.input.json` | LLM (only for a pasted plan) | hand-supplied plan |
| `<KEY>.context.json` | prepare | normalized plan, brief, mechanical checks, computed waves, planHash, round, previous round |
| `<KEY>.findings.json` | LLM | board findings + challenger rulings + reviewer input (verbatim) |
| `<KEY>.review.json` | finalize / approve / abandon | verdict, requiredChanges, status, approval, history |
| `<KEY>.attempts.json` | finalize | fix-loop counter |

**Downstream contract:** before acting, the next phase must check
`review.status == "approved"` and `review.planHash` equals the hash of the
current plan file (`sha256` of the plan JSON with sorted keys, compact
separators — see `gatelib.common.plan_hash`).

## Mechanical Checks (prepare)

Errors (force `block`): ownership overlap; dependsOn unknown / self / cycle;
declared waves disagree with computed; AC from the brief neither mapped nor
reported uncovered; owned path unsafe, missing (modify/delete) or existing
(create); workstream with no verification and no manualVerification.

Warnings (briefed to the board and rendered): high-churn file outside the last
wave; more than `limits.suggestSplitWorkstreams` workstreams; proposed AC;
risk high / security-sensitive; open questions; plan review flags; repo HEAD
moved since the plan; previous round's required changes unaddressed or declined.

## Verdict (finalize)

| Condition | Verdict |
|-----------|---------|
| any mechanical error, or upheld `blocker` | `block` (cannot be approved) |
| else upheld `major`, reviewer-directed change, or open question (`verdict.openQuestionsForceRevise`) | `revise` |
| else | `accept-recommended` |

`requiredChanges` = mechanical errors + upheld blockers/majors + reviewer
changes + open questions. Upheld minors are `suggestions`.

## Approve / Abandon

`approve` refuses (exit 3) with no review, verdict `block`, a plan changed since
finalize, or an empty quote. `--auto` needs `approval.allowAuto: true` **and**
`accept-recommended`. Approving a `revise` verdict is allowed and recorded as
`overrodeVerdict: true` with the overridden change ids. `abandon` records the
reason; prepare refuses an abandoned review until `--reopen`.

## Exit Codes

0 ok · 1 fixable errors (JSON list) · 2 environment/IO · 3 needs the user
(which repo?, no plan, blocked, stale, abandoned, attempts exhausted, risky git config).

## Safety

- PreToolUse hooks (`hooks/*.sh` → `scripts/gatelib/hooks.py`) allow only
  `python3 scripts/gate.py …` and read-only git in this repo or a bound repo;
  shell metacharacters, `-c`, `--output`, `-O`, `--ext-diff`, `--textconv`
  are denied; repos whose own git config can run programs are refused. Writes
  are limited to `<bound repo>/.claude/reviews/<KEY>.(findings|input).json`.
  Hooks fail closed and deny via `hookSpecificOutput` JSON with exit 0.
- Board agents have Read, Glob, Grep only.
- `render` strips control characters and ANSI escapes from plan text.

## Tests

```bash
python3 -m unittest discover -s tests
```
