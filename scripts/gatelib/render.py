"""`render`: the review artifact shown to the human. This module *is* the output format.

Order follows the skill: Approach, Assumptions, Open questions, Workstreams, Waves, Verification,
Gaps/flags, then the board verdict and required changes, then the approval question.
"""

import re

from .checks import ERROR, ac_universe, compute_waves
from .common import EXIT_INVALID, GateError, load_json_or, require_key, review_file
from .finalize import BLOCK, load_context
from .target import bound_target

_CTRL = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b[@-_]|[\x00-\x08\x0b-\x1f\x7f-\x9f]")
QUESTION = "Approve this plan, or tell me what to change?"
DIMENSIONS = [
    ("Approach", "Use the existing in-process cache, not Redis"),
    ("Assumptions", "TTL should be 5 minutes, not 60 seconds"),
    ("Decomposition", "ws1 and ws2 are one change, merge them"),
    ("Specialty", "Have security-auditor own the token handling"),
    ("Ownership", "Don't touch repo.ts, it's mid-refactor on another branch"),
    ("Parallelism", "Run these serially, that file conflicts"),
    ("Scope", "Drop AC3, it's a follow-up ticket"),
    ("Verification", "Needs an integration test, not just unit"),
    ("Manual input", "Freeform: pasted code, a doc link, a constraint"),
]


def _c(text):
    """Strip control chars / ANSI so plan and ticket text cannot repaint the terminal."""
    return _CTRL.sub("", str(text))


def _owns(w):
    return {f["path"]: f["action"] for f in w["filesOwned"]}


def diff_lines(prev, plan, prev_waves, waves):
    """`~ / + / -` lines describing what changed since the previous round's plan."""
    out = []
    if prev["summary"] != plan["summary"]:
        out.append("~ Approach     revised")
    pa = {a.get("ambiguityId") or a["decision"]: a["decision"] for a in prev.get("assumptions", [])}
    for a in plan.get("assumptions", []):
        k = a.get("ambiguityId") or a["decision"]
        if k not in pa:
            out.append(f"+ Assumption   {_c(k)} {_c(a['decision'])}")
        elif pa[k] != a["decision"]:
            out.append(f"~ Assumption   {_c(k)} {_c(pa[k])} → {_c(a['decision'])}")
    old = {w["id"]: w for w in prev["workstreams"]}
    new = {w["id"]: w for w in plan["workstreams"]}
    for wid in new:
        if wid not in old:
            out.append(f"+ {wid:<12} {_c(new[wid]['title'])}")
        elif old[wid] != new[wid]:
            what = [k for k in ("title", "filesOwned", "acceptanceCriteria", "dependsOn", "verification", "steps")
                    if old[wid].get(k) != new[wid].get(k)]
            o, n = _owns(old[wid]), _owns(new[wid])
            if o != n:
                gone, added = sorted(set(o) - set(n)), sorted(set(n) - set(o))
                what.append(" ".join([f"+{_c(p)}" for p in added] + [f"-{_c(p)}" for p in gone]))
            out.append(f"~ {wid:<12} {', '.join(what) or 'details'}")
    out += [f"- {wid:<12} {_c(old[wid]['title'])}" for wid in old if wid not in new]
    pw = {w["wave"]: w["workstreams"] for w in prev_waves or []}
    nw = {w["wave"]: w["workstreams"] for w in waves or []}
    for n in sorted(set(pw) | set(nw)):
        if n not in pw:
            out.append(f"+ Wave {n:<7} {' · '.join(nw[n])}")
        elif n not in nw:
            out.append(f"- Wave {n:<7} {' · '.join(pw[n])}")
        elif pw[n] != nw[n]:
            out.append(f"~ Wave {n:<7} {' · '.join(pw[n])} → {' · '.join(nw[n])}")
    return out or ["  no plan changes since the previous round"]


def render(context, review):
    plan = context["plan"]
    checks = context["mechanicalChecks"]
    waves = context["computedWaves"]
    key = context["ticketKey"]
    rev = plan.get("revision")
    L = [f"PLAN REVIEW · {key} · {_c(plan['ticket']['summary'])}",
         f"round {context['round']}" + (f" · plan revision {rev}" if rev else "") + f" · {context['planSource']}"]

    prev_plan = context.get("previousPlan")
    if prev_plan:
        try:
            prev_waves = compute_waves(prev_plan["workstreams"])
        except (ValueError, KeyError):
            prev_waves = None
        L += ["", f"Changed since round {context['previousReview']['round']}"]
        L += ["  " + d for d in diff_lines(prev_plan, plan, prev_waves, waves)]
    if plan.get("reviewResponses"):
        L += ["", "Planner responses to required changes"]
        L += [f"  {r['changeId']:<5} {r['action']:<9} {_c(r.get('note', ''))}" for r in plan["reviewResponses"]]

    L += ["", "Approach", f"  {_c(plan['summary'])}"]
    L += ["", "Assumptions"]
    L += [f"  {_c(a.get('ambiguityId', '-'))} {_c(a.get('ambiguity', ''))} → {_c(a['decision'])}"
          for a in plan.get("assumptions", [])] or ["  none"]
    L += ["", "Open questions"]
    L += [f"  {_c(q.get('ambiguityId', '?'))} {_c(q['question'])}" + (f" — {_c(q['whyItMatters'])}" if q.get("whyItMatters") else "")
          for q in plan.get("openQuestions", [])] or ["  none"]

    L += ["", "Workstreams"]
    w_spec = max([len(_c(w.get("specialty", "-"))) for w in plan["workstreams"]])
    for w in plan["workstreams"]:
        owns = ", ".join(_c(f["path"]) + ("" if f["action"] == "modify" else f" ({f['action']})") for f in w["filesOwned"])
        risk = w.get("risk") or {}
        tags = (f"   risk {risk['level']}" if risk else "") + ("  [security]" if w.get("securitySensitive") else "")
        L.append(f"  {_c(w['id']):<4} {_c(w.get('specialty', '-')):<{w_spec}}  {_c(w['title'])}")
        L.append(f"       owns {owns or '-'}")
        L.append(f"       AC {' '.join(_c(a) for a in w['acceptanceCriteria']) or '-'}{tags}")
        verify = "; ".join(f"`{_c(v)}`" for v in w["verification"]) or f"manual: {_c(w.get('manualVerification', '-'))}"
        L.append(f"       verify {verify}")

    L += ["", "Waves (computed from dependsOn)"]
    if waves:
        by_id = {w["id"]: w for w in plan["workstreams"]}
        for wave in waves:
            deps = sorted({d for wid in wave["workstreams"] for d in by_id[wid]["dependsOn"]})
            kind = "parallel" if wave["parallel"] else "serial"
            L.append(f"  Wave {wave['wave']} ({kind})  {' · '.join(wave['workstreams'])}   "
                     + (f"needs {', '.join(deps)}" if deps else "no dependencies"))
    else:
        L.append("  cannot compute: dependencies are broken (see mechanical checks)")

    v = plan.get("verification") or {}
    L += ["", "Verification"]
    L.append("  full gate " + (" && ".join(f"`{_c(c)}`" for c in v.get("fullSuite", [])) or "none"))
    cov = {}
    for w in plan["workstreams"]:
        for ac in w["acceptanceCriteria"]:
            cov.setdefault(ac, []).append(w["id"])
    acs = ac_universe(plan, context["brief"]) or sorted(cov)
    L.append("  AC coverage  " + "  ".join(f"{_c(ac)}→{','.join(cov.get(ac, [])) or '—'}" for ac in acs))
    for u in plan.get("uncoveredAcceptanceCriteria", []):
        L.append(f"  ! {_c(u['id'])} not covered: {_c(u['reason'])}")
    for m in v.get("manualChecks", []):
        L.append(f"  manual: {_c(m)}")
    if v.get("rollback"):
        L.append(f"  rollback: {_c(v['rollback'])}")

    errs = [c for c in checks if c["severity"] == ERROR]
    warns = [c for c in checks if c["severity"] != ERROR and c["code"] != "open_question"]
    L += ["", "Gaps and flags"]
    L += [f"  ✗ {c['code']:<22} {_c(c['target'])}: {_c(c['message'])}" for c in errs]
    L += [f"  ! {c['code']:<22} {_c(c['target'])}: {_c(c['message'])}" for c in warns]
    if not errs and not warns:
        L.append("  none")

    L += ["", "Board"]
    if review and review["verdict"] is None:
        L.append(f"  no verdict · status {review['status'].upper()}")
    elif not review:
        L.append("  not finalized yet — run the board, then `gate.py finalize`")
    else:
        L.append(f"  verdict {review['verdict'].upper()}   ({'; '.join(_c(r) for r in review['verdictReasons'])})")
        L.append(f"  {len(review['findings'])} upheld · {len(review['dismissed'])} dismissed · board {review['boardMode']}")
        for f in review["findings"]:
            sev = f["severity"] + (f" (was {f['originalSeverity']})" if f.get("originalSeverity") else "")
            src = " [reviewer]" if f.get("source") == "reviewer" else ""
            L.append(f"  {f['id']:<4} {sev:<8} {f['dimension']:<13} {_c(f['target'])}{src}: {_c(f['claim'])}")
            L.append(f"       evidence {_c(f['evidence'])}")
        if review["requiredChanges"]:
            L += ["", "Required changes"]
            L += [f"  {r['id']:<4} [{r['from']}] {_c(r['target'])}: {_c(r['change'])}" for r in review["requiredChanges"]]
        if review["suggestions"]:
            L += ["", "Suggestions (minor, optional)"]
            L += [f"  [{s['from']}] {_c(s['target'])}: {_c(s['change'])}" for s in review["suggestions"]]
        if review["status"] != "pending":
            L += ["", f"Status: {review['status'].upper()}"]

    L += ["", "You can push back on any of:"]
    L += [f"  {d:<14} e.g. {e}" for d, e in DIMENSIONS]
    if review and review["verdict"] == BLOCK:
        L += ["", "This round is blocked: the plan must go back to the planner before it can be approved."]
    L += ["", QUESTION]
    return "\n".join(L)


def run(key, repo=None):
    top = bound_target(require_key(key), repo)
    context = load_context(top, key)
    review = load_json_or(review_file(top, key, "review"), None)
    if review and (review["planHash"] != context["planHash"] or review["round"] != context["round"]):
        review = None  # review belongs to an earlier round
    if review is None and not context.get("plan"):
        raise GateError(f"context for {key} has no plan; rerun prepare", EXIT_INVALID)
    return render(context, review)
