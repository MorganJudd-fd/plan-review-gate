"""`prepare`: find + validate the plan, load the brief, run mechanical checks, write <KEY>.context.json."""

import os

from .checks import ERROR, run_checks
from .common import (
    EXIT_ASK_USER, EXIT_INVALID, JIRA_CYCLE, PLANS, REVIEWS, GateError, bind_target, git, glob_match,
    intake_state_file, load_json, load_json_or, load_policy, load_schema, plan_hash, planner_file, read_text,
    require_key, review_file, risky_git_config, unlink_quiet, validate, write_json_atomic,
)
from .target import resolve_for_prepare


def is_path(source):
    return source.endswith(".json") or os.sep in source


def _load_object(path, what):
    try:
        raw = load_json(path)
    except ValueError as e:
        raise GateError(f"{what} is not valid JSON ({path}): {e}", EXIT_INVALID)
    if not isinstance(raw, dict):
        raise GateError(f"{what} must be a JSON object ({path})", EXIT_INVALID)
    return raw


def find_plan(key, top):
    """Planner output first, then a hand-supplied plan. Exit 3 when neither exists."""
    for candidate in (planner_file(top, key, "plan"), review_file(top, key, "input")):
        if os.path.isfile(candidate):
            return candidate
    raise GateError(
        f"no plan found for {key}. Looked in {PLANS}/{key}.plan.json and {REVIEWS}/{key}.input.json. "
        f"Ask the user to run the planner (`plan {key}`) or paste the plan; write a pasted plan to "
        f"{review_file(top, key, 'input')} in the schemas/input-plan.schema.json shape, then rerun prepare.",
        EXIT_ASK_USER)


def load_plan(path):
    plan = _load_object(path, "plan")
    errors = validate(plan, load_schema("input-plan.schema.json"), "plan")
    if errors:
        raise GateError(f"plan at {path} is invalid:\n  " + "\n  ".join(errors), EXIT_INVALID)
    return plan


def load_brief(key, top):
    """Optional ticket brief for AC text. Returns (brief|None, source|None). Unreadable briefs are ignored."""
    for path in (intake_state_file(top, key), planner_file(top, key, "input")):
        if not os.path.isfile(path):
            continue
        try:
            raw = load_json(path)
        except ValueError:
            continue
        if not isinstance(raw, dict):
            continue
        acs = [{"id": a["id"], "assertion": str(a.get("assertion", "")), "proposed": proposed}
               for field, proposed in (("acceptanceCriteria", False), ("proposedAcceptanceCriteria", True))
               for a in raw.get(field) or [] if isinstance(a, dict) and isinstance(a.get("id"), str)]
        return {"acceptanceCriteria": acs}, path
    return None, None


def ensure_excluded(top):
    """Ignore .claude/reviews/ via .git/info/exclude so no tracked file changes. Returns True if added."""
    # --git-path resolves to the common dir, which is where git reads info/exclude in a worktree
    exclude = os.path.join(top, git(top, "rev-parse", "--git-path", "info/exclude"))
    entry = "/.claude/reviews/"
    try:
        existing = read_text(exclude)
    except FileNotFoundError:
        existing = ""
    if entry in existing.splitlines():
        return False
    os.makedirs(os.path.dirname(exclude), exist_ok=True)
    with open(exclude, "a", encoding="utf-8") as f:
        if existing and not existing.endswith("\n"):
            f.write("\n")
        f.write(f"# plan-review-gate scratch output\n{entry}\n")
    return True


def next_round(top, key, digest, reopen):
    """(round, previousPlan, previousReview). A changed plan after a finalized review starts a new round."""
    review = load_json_or(review_file(top, key, "review"), None)
    ctx = load_json_or(review_file(top, key, "context"), None) or {}
    if not review:
        return ctx.get("round", 1), ctx.get("previousPlan"), ctx.get("previousReview")
    kept = ctx.get("round", review["round"]), ctx.get("previousPlan"), ctx.get("previousReview", review.get("previousReview"))
    if review["status"] == "abandoned" and not reopen:
        raise GateError(f"the review of {key} was abandoned ({review['abandoned']['reason']}). Ask the user whether "
                        f"to reopen it; if yes rerun prepare with --reopen.", EXIT_ASK_USER)
    if review["planHash"] == digest or ctx.get("round", 0) > review["round"]:
        return kept  # same plan re-prepared, or a new round already opened and not finalized yet
    prev_plan = ctx.get("plan") if ctx.get("planHash") == review["planHash"] else None
    return review["round"] + 1, prev_plan, {
        "round": review["round"], "verdict": review["verdict"], "requiredChanges": review["requiredChanges"]}


def run(source, repo=None, reopen=False):
    policy = load_policy()
    plan = plan_path = hint = None
    if is_path(source):
        plan_path = os.path.abspath(os.path.expanduser(source))
        if not os.path.isfile(plan_path):
            raise GateError(f"plan file not found: {plan_path}")
        plan = load_plan(plan_path)
        key = require_key(plan["ticket"]["key"])
        hint = (plan.get("repository") or {}).get("toplevel")
        holder = git(os.path.dirname(plan_path), "rev-parse", "--show-toplevel", check=False)
        if hint and holder and not repo and os.path.realpath(holder) != os.path.realpath(hint):
            # plan text is data: it may not pick a repo the plan file does not live in without the user
            raise GateError(f"{plan_path} lives in {holder} but names repository {hint}. Ask the user which repo "
                            f"to review against and rerun with --repo.", EXIT_ASK_USER)
    else:
        key = require_key(source)
    top, via = resolve_for_prepare(key, repo, hint, policy)
    risky = risky_git_config(top)
    if risky:
        raise GateError(f"{top}/.git/config sets {', '.join(risky)}, which can make git run programs. Show the "
                        f"user; review is refused until they remove it.", EXIT_ASK_USER)
    # bound before the plan lookup: when none exists the hook must let the agent write <KEY>.input.json
    bind_target(key, top, via)
    if plan is None:
        plan_path = find_plan(key, top)
        plan = load_plan(plan_path)
        if plan["ticket"]["key"] != key:
            raise GateError(f"plan at {plan_path} is for {plan['ticket']['key']}, not {key}", EXIT_INVALID)

    digest = plan_hash(plan)
    round_, previous_plan, previous_review = next_round(top, key, digest, reopen)
    brief, brief_source = load_brief(key, top)
    head = git(top, "rev-parse", "HEAD", check=False)
    checks, waves = run_checks(plan, brief, top, policy, head, previous_review)
    excluded = ensure_excluded(top)
    files = [f for f in git(top, "ls-files", "-z", "--cached", "--others", "--exclude-standard").split("\0") if f]
    context = {
        "ticketKey": key,
        "round": round_,
        "planSource": plan_path,
        "planHash": digest,
        "plan": plan,
        "previousPlan": previous_plan,
        "previousReview": previous_review,
        "computedWaves": waves,
        "brief": brief,
        "briefSource": brief_source,
        "repository": {
            "toplevel": top,
            "resolvedVia": via,
            "gitHead": head,
            "dirty": bool(git(top, "status", "--porcelain", "--", ".", f":!{PLANS}", f":!{REVIEWS}",
                              f":!{JIRA_CYCLE}")),
        },
        "mechanicalChecks": checks,
        "highChurnFiles": sorted(f for f in files if glob_match(f, policy["highChurn"])),
        "excludeAdded": excluded,
        "policyVersion": policy["version"],
        "reopened": reopen,
    }
    write_json_atomic(review_file(top, key, "context"), context)
    unlink_quiet(review_file(top, key, "attempts"))
    return context


def summary(ctx):
    """Compact JSON the CLI prints after prepare."""
    top, key = ctx["repository"]["toplevel"], ctx["ticketKey"]
    return {
        "ok": True, "ticketKey": key, "round": ctx["round"], "repo": top,
        "resolvedVia": ctx["repository"]["resolvedVia"], "dirty": ctx["repository"]["dirty"],
        "planSource": ctx["planSource"], "planHash": ctx["planHash"],
        "contextPath": review_file(top, key, "context"),
        "findingsPath": review_file(top, key, "findings"),
        "briefSource": ctx["briefSource"],
        "workstreams": [w["id"] for w in ctx["plan"]["workstreams"]],
        "mechanicalErrors": [c for c in ctx["mechanicalChecks"] if c["severity"] == ERROR],
        "mechanicalWarnings": sum(c["severity"] != ERROR for c in ctx["mechanicalChecks"]),
        "previousRound": (ctx["previousReview"] or {}).get("round"),
        "excludeAdded": ctx["excludeAdded"],
    }
