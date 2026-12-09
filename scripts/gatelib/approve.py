"""`approve` / `abandon`: record the human decision on the current review round."""

from .common import EXIT_ASK_USER, GateError, load_json_or, load_policy, now_iso, require_key, review_file
from .finalize import ACCEPT, BLOCK, REVISE, base_review, current_plan_hash, load_context, write_review
from .target import bound_target


def _current_review(top, key):
    review = load_json_or(review_file(top, key, "review"), None)
    if not review:
        raise GateError(f"no review for {key}; run prepare, the board and finalize first", EXIT_ASK_USER)
    return review


def approve(key, quote, auto=False, repo=None):
    top = bound_target(require_key(key), repo)
    review = _current_review(top, key)
    context = load_context(top, key)
    if not isinstance(quote, str) or not quote.strip():
        raise GateError("approval needs the user's exact words (--quote); none given. Ask the user.", EXIT_ASK_USER)
    if review["status"] == "abandoned":
        raise GateError(f"{key} review was abandoned; reopen with `gate.py prepare {key} --reopen`", EXIT_ASK_USER)
    if review["verdict"] == BLOCK:
        raise GateError(f"{key} round {review['round']} verdict is block; it cannot be approved. Hand back to the "
                        f"planner (`plan {key}`).", EXIT_ASK_USER)
    if context["planHash"] != review["planHash"] or current_plan_hash(context) != review["planHash"]:
        raise GateError(f"the plan changed since round {review['round']} was finalized; rerun prepare, the board "
                        f"and finalize before approving", EXIT_ASK_USER)
    if review["status"] == "approved":
        return {"ok": True, "alreadyApproved": True, "approval": review["approval"]}
    if auto:
        if not load_policy()["approval"]["allowAuto"]:
            raise GateError("auto-approval is disabled by policy.json approval.allowAuto; ask the user", EXIT_ASK_USER)
        if review["verdict"] != ACCEPT:
            raise GateError(f"auto-approval needs verdict {ACCEPT}, not {review['verdict']}; ask the user", EXIT_ASK_USER)
    overrode = review["verdict"] == REVISE
    review["status"] = "approved"
    review["approval"] = {
        "approvedAt": now_iso(), "approvalQuote": quote, "mode": "auto" if auto else "human",
        "round": review["round"], "planHash": review["planHash"],
        "overrodeVerdict": overrode,
        "overriddenChanges": [r["id"] for r in review["requiredChanges"]] if overrode else [],
    }
    path = write_review(top, key, review)
    plan = context["plan"]
    return {"ok": True, "reviewPath": path, "round": review["round"], "planRevision": review.get("planRevision"),
            "workstreams": len(plan["workstreams"]), "waves": len(context["computedWaves"] or []),
            "overrodeVerdict": overrode}


def abandon(key, reason, repo=None):
    top = bound_target(require_key(key), repo)
    if not isinstance(reason, str) or not reason.strip():
        raise GateError("abandon needs a reason (--reason)", EXIT_ASK_USER)
    review = load_json_or(review_file(top, key, "review"), None)
    if review is None:
        review = base_review(load_context(top, key), load_policy(), None)
    review["status"] = "abandoned"
    review["approval"] = None
    review["abandoned"] = {"at": now_iso(), "reason": reason}
    return {"ok": True, "reviewPath": write_review(top, key, review), "status": "abandoned"}
