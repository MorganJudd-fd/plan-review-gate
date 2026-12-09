# Step 2: Prepare

Run:

```
python3 scripts/gate.py prepare <KEY|plan.json> [--repo <path or folder name>]
```

Pass the repo the user named as `--repo`. If they named none, omit it: prepare
finds the repo the planner or intake agent used. Never guess from the current
directory.

The script:

1. Resolves the target repo and binds KEY to it (`--repo`, the plan's
   `repository.toplevel`, an existing binding, a search for
   `.claude/plans/<KEY>.plan.json` or `.claude/jira-cycle/<KEY>.json`).
2. Finds the plan: explicit path → `<target>/.claude/plans/<KEY>.plan.json` →
   `<target>/.claude/reviews/<KEY>.input.json`.
3. Loads the brief (optional, for AC ids): `.claude/jira-cycle/<KEY>.json` →
   `.claude/plans/<KEY>.input.json`.
4. Runs the **mechanical checks** (ownership overlap, dependencies, waves,
   AC mapping, owned paths, verification; plus warnings) and computes waves.
5. Computes `planHash` and the review **round** (a changed plan after a
   finalized review is round + 1; the previous plan is kept for the diff).
6. Writes `<target>/.claude/reviews/<KEY>.context.json` and ignores
   `.claude/reviews/` via `.git/info/exclude`.

Report to the user: `repo`, `resolvedVia`, `round`, `dirty` (if true, say so),
and every entry in `mechanicalErrors`. Mechanical errors already force `block`;
still run the board — the planner benefits from the full picture.

## Exit Codes

| Code | Meaning | Do |
|------|---------|-----|
| 0 | ok | Continue to step 3 |
| 1 | plan invalid | Show the errors. If it came from the planner, hand back: "Run the planner: `plan <KEY>`". If pasted, ask the user to fix it |
| 2 | environment | Report the message and stop |
| 3 | which repo? | Ask the user which repo the ticket is for; rerun with `--repo` |
| 3 | no plan | Ask the user to run the planner (`plan <KEY>`) or paste the plan. Write a pasted plan to `<target>/.claude/reviews/<KEY>.input.json` in the input-plan shape (do not invent fields they did not give), then rerun |
| 3 | abandoned | Ask whether to reopen; if yes rerun with `--reopen` |
| 3 | risky git config | Show the user; stop |
