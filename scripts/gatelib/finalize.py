"""`finalize`: validate the board's findings, compute the verdict, write <KEY>.review.json."""

import os
import re

from .checks import ERROR, ac_universe
from .common import (
    EXIT_ASK_USER, EXIT_ENV, EXIT_INVALID, GATE_NAME, GATE_VERSION, GateError, check_repo_path, duplicates,
    load_json, load_json_or, load_policy, load_schema, normalize_rel, now_iso, plan_hash, read_text,
    require_key, review_file, unlink_quiet, validate, write_json_atomic,
)
from .target import bound_target

BLOCK, REVISE, ACCEPT = "block", "revise", "accept-recommended"
_INDEX = re.compile(r"0|[1-9][0-9]*")
_LINE = re.compile(r"^(?P<path>.+?)(?::(?P<line>\d+)(?:-\d+)?)?$")


def issue(code, path, message, fix):
    return {"code": code, "path": path, "message": message, "fix": fix}


def load_context(top, key):
    try:
        return load_json(review_file(top, key, "context"))
    except FileNotFoundError:
        raise GateError(f"no context for {key} in {top}; run `gate.py prepare {key}` first", EXIT_ENV)


def current_plan_hash(context):
    """Hash of the plan file as it is now (None if it is gone or unreadable)."""
    try:
        return plan_hash(load_json(context["planSource"]))
    except (OSError, ValueError):
        return None


def resolve_pointer(doc, pointer):
    """RFC 6901 JSON pointer lookup. Returns True if it resolves."""
    if not pointer.startswith("/"):  # the empty pointer (whole document) is not evidence
        return False
    for raw in pointer[1:].split("/"):
        tok = raw.replace("~1", "/").replace("~0", "~")
        if isinstance(doc, dict) and tok in doc:
            doc = doc[tok]
        elif isinstance(doc, list) and _INDEX.fullmatch(tok) and int(tok) < len(doc):
            doc = doc[int(tok)]
        else:
            return False
    return True


def evidence_problem(evidence, finding, plan, top):
    if evidence.startswith("plan:"):
        return None if resolve_pointer(plan, evidence[5:]) else f"plan pointer {evidence[5:]!r} does not resolve"
    if evidence.startswith("reviewer:"):
        return None if finding.get("source") == "reviewer" else "reviewer: evidence is only for source=reviewer findings"
    m = _LINE.match(evidence.strip())
    rel = normalize_rel(m["path"])
    err = check_repo_path(top, rel)
    if err:
        return f"{evidence!r}: {err}"
    full = os.path.join(top, rel)
    if not rel or not os.path.isfile(full):
        return f"{rel or evidence!r} is not a file in the repo"
    if m["line"] and int(m["line"]) > max(1, len(read_text(full).splitlines())):
        return f"{rel} has no line {m['line']}"
    return None


def valid_targets(context):
    plan = context["plan"]
    ids = {"plan"} | {w["id"] for w in plan["workstreams"]}
    ids |= set(ac_universe(plan, context["brief"])) | {ac for w in plan["workstreams"] for ac in w["acceptanceCriteria"]}
    ids |= {x["ambiguityId"] for k in ("assumptions", "openQuestions") for x in plan.get(k, []) if x.get("ambiguityId")}
    return ids


def validate_findings(doc, context, limits):
    errors = [issue("schema", m.split(":")[0], m, "Edit the findings to match schemas/findings-draft.schema.json.")
              for m in validate(doc, load_schema("findings-draft.schema.json"), "findings")]
    if errors:
        return errors  # structural problems make the semantic checks unreliable
    for field in ("ticketKey", "planHash", "round"):
        if doc[field] != context[field]:
            errors.append(issue("stale_findings", f"findings.{field}", f"{field} is {doc[field]!r}, context has "
                                f"{context[field]!r}", f"Set {field} from <KEY>.context.json (re-run the board if the plan changed)."))
    fs = doc["findings"]
    if len(fs) > limits["maxFindings"]:
        errors.append(issue("too_many_findings", "findings.findings", f"{len(fs)} findings exceeds {limits['maxFindings']}",
                            "Merge duplicates; drop style-only findings."))
    for dup in duplicates(f["id"] for f in fs):
        errors.append(issue("duplicate_id", "findings.findings", f"finding id {dup} used more than once", "Give every finding a unique Fn id."))
    targets = valid_targets(context)
    top = context["repository"]["toplevel"]
    for f in fs:
        p = f"findings.findings[{f['id']}]"
        if f.get("ruling") not in ("upheld", "dismissed") or not (f.get("rulingReason") or "").strip():
            errors.append(issue("missing_ruling", p, "finding has no challenger ruling + rulingReason",
                                "Run the challenger; record ruling and rulingReason for every finding."))
        if "originalSeverity" in f and f["originalSeverity"] == f["severity"]:
            errors.append(issue("bad_downgrade", p, "originalSeverity equals severity", "Drop originalSeverity unless the challenger changed severity."))
        bad = [t for t in f["target"].split(",") if t.strip() not in targets]
        if bad:
            errors.append(issue("unknown_target", f"{p}.target", f"{bad} not in the plan", f"Use one of: {sorted(targets)}."))
        err = evidence_problem(f["evidence"], f, context["plan"], top)
        if err:
            errors.append(issue("bad_evidence", f"{p}.evidence", err, "Cite a real repo path[:line] or a plan:<json-pointer>; drop findings without evidence."))
    by_id = {f["id"]: f for f in fs}
    applied = {r["appliedAs"] for r in doc["reviewerInput"]}
    for f in fs:
        if f.get("source") != "reviewer":
            continue
        if f["id"] not in applied:
            errors.append(issue("bad_reviewer_input", f"findings.findings[{f['id']}]", "source=reviewer finding has no "
                                "reviewerInput entry", "Only the human's words become reviewer findings; record them in reviewerInput."))
        if f.get("ruling") == "dismissed":
            errors.append(issue("bad_reviewer_input", f"findings.findings[{f['id']}].ruling", "the board cannot dismiss "
                                "the human reviewer's direction", "Set ruling upheld; disagreement goes in chat, not a dismissal."))
    for i, r in enumerate(doc["reviewerInput"]):
        f = by_id.get(r["appliedAs"])
        if not f or f.get("source") != "reviewer":
            errors.append(issue("bad_reviewer_input", f"findings.reviewerInput[{i}].appliedAs",
                                f"{r['appliedAs']} is not a source=reviewer finding", "Record the reviewer's words as a source=reviewer finding and point appliedAs at it."))
    return errors


def compute_verdict(mech_errors, upheld, open_questions, policy):
    """Deterministic verdict. Returns (verdict, reasons, requiredChanges, suggestions)."""
    required, suggestions, reasons = [], [], []

    def add(src, target, change, severity):
        required.append({"id": f"RC{len(required) + 1}", "from": src, "target": target, "change": change, "severity": severity})

    for c in mech_errors:
        add(f"check:{c['code']}", c["target"], c["message"], "blocker")
    for f in upheld:
        if f["severity"] in ("blocker", "major") or f.get("source") == "reviewer":
            add(f["id"], f["target"], f["recommendation"], f["severity"])
        else:
            suggestions.append({"from": f["id"], "target": f["target"], "change": f["recommendation"]})
    force_q = policy["verdict"]["openQuestionsForceRevise"] and open_questions
    if force_q:
        for q in open_questions:
            add("check:open_question", q.get("ambiguityId") or "plan", f"Resolve open question: {q['question']}", "major")

    blockers = [f["id"] for f in upheld if f["severity"] == "blocker"]
    majors = [f["id"] for f in upheld if f["severity"] == "major"]
    directed = [f["id"] for f in upheld if f.get("source") == "reviewer"]
    if mech_errors:
        reasons.append(f"{len(mech_errors)} mechanical error(s): " + ", ".join(sorted({c['code'] for c in mech_errors})))
    if blockers:
        reasons.append(f"upheld blocker(s): {', '.join(blockers)}")
    if mech_errors or blockers:
        return BLOCK, reasons, required, suggestions
    if majors:
        reasons.append(f"upheld major(s): {', '.join(majors)}")
    if directed:
        reasons.append(f"reviewer-directed change(s): {', '.join(directed)}")
    if force_q:
        reasons.append(f"{len(open_questions)} open question(s)")
    if majors or directed or force_q:
        return REVISE, reasons, required, suggestions
    return ACCEPT, ["no mechanical errors, blockers, majors or open questions"], required, suggestions


def base_review(context, policy, prior):
    plan = context["plan"]
    return {
        "schemaVersion": "1.0",
        "gate": {"name": GATE_NAME, "version": GATE_VERSION},
        "policyVersion": policy["version"],
        "generatedAt": now_iso(),
        "ticket": {"key": context["ticketKey"], "summary": plan["ticket"]["summary"], "url": plan["ticket"].get("url")},
        "repository": dict(context["repository"]),
        "planSource": context["planSource"],
        "planHash": context["planHash"],
        "planRevision": plan.get("revision"),
        "round": context["round"],
        "status": "pending",
        "verdict": None,
        "verdictReasons": [],
        "boardMode": None,
        "mechanicalChecks": context["mechanicalChecks"],
        "findings": [],
        "dismissed": [],
        "requiredChanges": [],
        "suggestions": [],
        "approval": None,
        "abandoned": None,
        "history": [h for h in (prior or {}).get("history", []) if h["round"] < context["round"]],
        "warnings": [f"{c['code']}: {c['message']}" for c in context["mechanicalChecks"] if c["severity"] != ERROR]
                    + (["working copy was dirty at prepare time"] if context["repository"]["dirty"] else []),
    }


def history_entry(review, reviewer_input):
    return {"round": review["round"], "planHash": review["planHash"], "verdict": review["verdict"],
            "requiredChanges": [r["id"] for r in review["requiredChanges"]], "reviewerInput": reviewer_input}


def write_review(top, key, review):
    errors = validate(review, load_schema("review.schema.json"), "review")
    if errors:
        raise GateError("internal error: review violates review.schema.json:\n  " + "\n  ".join(errors))
    path = review_file(top, key, "review")
    write_json_atomic(path, review)
    return path


def run(key, repo=None):
    top = bound_target(require_key(key), repo)
    context = load_context(top, key)
    policy = load_policy()
    limits = policy["limits"]
    prior = load_json_or(review_file(top, key, "review"), None)
    if prior and prior["status"] == "abandoned" and prior["round"] >= context["round"] and not context.get("reopened"):
        raise GateError(f"the review of {key} was abandoned; reopen it with `gate.py prepare {key} --reopen` "
                        f"only if the user asks", EXIT_ASK_USER)
    if prior and prior["status"] == "approved" and prior["planHash"] == context["planHash"]:
        raise GateError(f"{key} is already approved at round {prior['round']}; nothing to finalize. A new plan "
                        f"revision needs `gate.py prepare {key}` first.", EXIT_ASK_USER)

    attempts_path = review_file(top, key, "attempts")
    used = load_json_or(attempts_path, {}).get("count", 0)
    if used >= limits["maxFinalizeAttempts"]:
        raise GateError(f"finalize failed {used} times for {key}. Stop and show the user the remaining errors; "
                        f"rerun `prepare` to reset the counter after they respond.", EXIT_ASK_USER)

    findings_path = review_file(top, key, "findings")
    try:
        doc = load_json(findings_path)
    except FileNotFoundError:
        raise GateError(f"findings not found: {findings_path}; run the board first", EXIT_INVALID)
    except ValueError as e:
        errors = [issue("malformed_json", "findings", f"findings is not valid JSON: {e}", "Rewrite it as valid JSON.")]
    else:
        errors = validate_findings(doc, context, limits)
    if current_plan_hash(context) != context["planHash"]:
        errors.append(issue("stale_plan", "context.planHash", "the plan file changed since prepare",
                            f"Rerun `gate.py prepare {key}`, then re-run the board."))
    if errors:
        n = used + 1
        write_json_atomic(attempts_path, {"count": n})
        return {"ok": False, "attempt": n, "maxAttempts": limits["maxFinalizeAttempts"], "errors": errors}

    upheld = [f for f in doc["findings"] if f["ruling"] == "upheld"]
    mech_errors = [c for c in context["mechanicalChecks"] if c["severity"] == ERROR]
    verdict, reasons, required, suggestions = compute_verdict(
        mech_errors, upheld, context["plan"].get("openQuestions", []), policy)
    review = base_review(context, policy, prior)
    review.update({
        "verdict": verdict, "verdictReasons": reasons, "boardMode": doc.get("boardMode", "parallel"),
        "findings": upheld,
        "dismissed": [{"id": f["id"], "claim": f["claim"], "rulingReason": f["rulingReason"]}
                      for f in doc["findings"] if f["ruling"] == "dismissed"],
        "requiredChanges": required, "suggestions": suggestions,
    })
    review["history"].append(history_entry(review, doc["reviewerInput"]))
    path = write_review(top, key, review)
    unlink_quiet(attempts_path)
    return {"ok": True, "reviewPath": path, "round": review["round"], "verdict": verdict,
            "verdictReasons": reasons, "requiredChanges": len(required)}
