"""Deterministic plan checks run by `prepare`. Errors force verdict `block`; warnings brief the board."""

import os

from .common import check_repo_path, duplicates, glob_match, normalize_rel

ERROR, WARNING = "error", "warning"


def check(severity, code, target, message):
    return {"code": code, "severity": severity, "target": target, "message": message}


def _cycle(deps):
    """Return a list of ids forming a dependency cycle, or None. `deps`: id -> known dependency ids."""
    state = {}

    def visit(node, stack):
        state[node] = "active"
        stack.append(node)
        for dep in deps[node]:
            if state.get(dep) == "active":
                return stack[stack.index(dep):] + [dep]
            if dep not in state:
                found = visit(dep, stack)
                if found:
                    return found
        stack.pop()
        state[node] = "done"
        return None

    for node in deps:
        if node not in state:
            found = visit(node, [])
            if found:
                return found
    return None


def compute_waves(workstreams):
    """Kahn layering: a workstream lands in the wave after its latest dependency. Raises ValueError on a cycle."""
    remaining = {w["id"]: set(w["dependsOn"]) for w in workstreams}
    order = [w["id"] for w in workstreams]
    waves, done = [], set()
    while remaining:
        ready = [i for i in order if i in remaining and remaining[i] <= done]
        if not ready:
            raise ValueError("dependency cycle")
        waves.append({"wave": len(waves) + 1, "parallel": len(ready) > 1, "workstreams": ready})
        done.update(ready)
        for i in ready:
            del remaining[i]
    return waves


def declared_waves(plan):
    """Waves the plan asserts: `waves[]`, else per-workstream `wave` when every workstream has one, else None."""
    if plan.get("waves"):
        return [sorted(w["workstreams"]) for w in sorted(plan["waves"], key=lambda w: w["wave"])]
    wss = plan["workstreams"]
    if all(isinstance(w.get("wave"), int) for w in wss):
        return [sorted(w["id"] for w in wss if w["wave"] == n) for n in sorted({w["wave"] for w in wss})]
    return None


def ac_universe(plan, brief):
    """AC ids a plan must cover: the brief's when there is one, else the plan's own coverage map."""
    if brief:
        return [a["id"] for a in brief["acceptanceCriteria"]]
    return list((plan.get("verification") or {}).get("acCoverage") or {})


def run_checks(plan, brief, top, policy, current_head, previous_review=None):
    """Return (checks, computed_waves). computed_waves is None when dependencies are broken."""
    out = []
    wss = plan["workstreams"]
    ids = [w["id"] for w in wss]
    for dup in duplicates(ids):
        out.append(check(ERROR, "duplicate_id", dup, f"workstream id {dup} is used more than once"))
    by_id = {w["id"]: w for w in wss}

    owners = {}
    broken_deps = False
    for w in wss:
        wid = w["id"]
        for fo in w["filesOwned"]:
            rel = normalize_rel(fo["path"])
            err = check_repo_path(top, rel)
            exists = not err and os.path.lexists(os.path.join(top, rel))
            if err:
                out.append(check(ERROR, "unsafe_path", wid, f"{fo['path']!r}: {err}"))
            elif fo["action"] == "create" and exists:
                out.append(check(ERROR, "create_exists", wid, f"{rel} already exists but is marked create"))
            elif fo["action"] != "create" and not exists:
                out.append(check(ERROR, "file_missing", wid, f"{rel} does not exist but is marked {fo['action']}"))
            owners.setdefault(rel, []).append(wid)
        for dep in w["dependsOn"]:
            if dep == wid or dep not in by_id:
                broken_deps = True
                out.append(check(ERROR, "bad_dependency", wid, f"dependsOn {dep!r} is not another workstream"))
        if not w["verification"] and not (w.get("manualVerification") or "").strip():
            out.append(check(ERROR, "no_verification", wid, "no verification command and no manualVerification"))
        if (w.get("risk") or {}).get("level") == "high":
            out.append(check(WARNING, "high_risk", wid, f"risk high: {(w.get('risk') or {}).get('reason', '')}"))
        if w.get("securitySensitive"):
            out.append(check(WARNING, "security_sensitive", wid, "workstream is security-sensitive"))

    for rel, who in sorted(owners.items()):
        # a directory owner also owns everything below it
        inner = [w for other, ws in owners.items() if other.startswith(rel + "/") for w in ws if w not in who]
        if len(who) > 1 or inner:
            ids = list(dict.fromkeys(who + inner))
            out.append(check(ERROR, "ownership_overlap", ",".join(ids), f"{rel} (or a path under it) is owned by {', '.join(ids)}"))

    waves = None
    if not broken_deps and len(by_id) == len(wss):
        cyc = _cycle({w["id"]: w["dependsOn"] for w in wss})
        if cyc:
            out.append(check(ERROR, "dependency_cycle", ",".join(dict.fromkeys(cyc)), " -> ".join(cyc)))
        else:
            waves = compute_waves(wss)
    if waves:
        declared = declared_waves(plan)
        computed = [sorted(w["workstreams"]) for w in waves]
        if declared is not None and declared != computed:
            out.append(check(ERROR, "wave_mismatch", "plan",
                             f"declared waves {declared} disagree with dependsOn, which gives {computed}"))
        if len(waves) > 1:
            wave_of = {wid: w["wave"] for w in waves for wid in w["workstreams"]}
            for w in wss:
                if wave_of[w["id"]] == len(waves):
                    continue
                for fo in w["filesOwned"]:
                    rel = normalize_rel(fo["path"])
                    if glob_match(rel, policy["highChurn"]):
                        out.append(check(WARNING, "high_churn_early", w["id"],
                                         f"{rel} is high-churn but owned outside the final wave"))

    acs = ac_universe(plan, brief)
    proposed = {a["id"] for a in (brief or {}).get("acceptanceCriteria", []) if a["proposed"]}
    mapped = {ac for w in wss for ac in w["acceptanceCriteria"]}
    uncovered = {u["id"]: u["reason"] for u in plan.get("uncoveredAcceptanceCriteria", [])}
    for ac in acs:
        if ac in uncovered:
            out.append(check(WARNING, "ac_uncovered", ac, f"{ac} reported uncovered: {uncovered[ac]}"))
        elif ac not in mapped:
            out.append(check(ERROR, "ac_unmapped", ac, f"{ac} is neither mapped to a workstream nor reported uncovered"))
    if brief:
        for ac in sorted(mapped - set(acs)):
            out.append(check(WARNING, "unknown_ac", ac, f"{ac} is mapped in the plan but is not in the brief"))
    for ac in sorted(mapped & proposed):
        out.append(check(WARNING, "proposed_ac", ac, f"{ac} is a proposed criterion, not from the ticket"))
    if not brief:
        out.append(check(WARNING, "no_brief", "plan", "no ticket brief found; AC checks use the plan's own coverage map"))

    limit = policy["limits"]["suggestSplitWorkstreams"]
    if len(wss) > limit:
        out.append(check(WARNING, "suggest_split", "plan", f"{len(wss)} workstreams (> {limit}); consider splitting the ticket"))
    for q in plan.get("openQuestions", []):
        out.append(check(WARNING, "open_question", q.get("ambiguityId") or "plan", q["question"]))
    # the planner also turns declined/question review responses into `review:RCn` flags; reported below instead
    answered = {f"review:{rc['id']}" for rc in (previous_review or {}).get("requiredChanges", [])}
    for f in plan.get("reviewFlags", []):
        if f["target"] not in answered:
            out.append(check(WARNING, "review_flag", f["target"], f["reason"]))
    planned_head = (plan.get("repository") or {}).get("gitHead")
    if planned_head and current_head and planned_head != current_head:
        out.append(check(WARNING, "head_moved", "plan", f"repo HEAD moved since the plan was generated "
                                                        f"({planned_head[:12]} -> {current_head[:12]})"))

    if previous_review and previous_review.get("requiredChanges"):
        responses = {}
        for r in plan.get("reviewResponses", []):
            responses.setdefault(r["changeId"], []).append(r)
        for rc in previous_review["requiredChanges"]:
            got = responses.get(rc["id"], [])
            if not got:
                out.append(check(WARNING, "review_change_unaddressed", rc["target"],
                                 f"previous round's {rc['id']} has no reviewResponse: {rc['change']}"))
            elif got[0]["action"] != "applied":
                out.append(check(WARNING, "review_change_" + got[0]["action"], rc["target"],
                                 f"planner {got[0]['action']} {rc['id']} ({rc['change']}): {got[0].get('note', '')}"))
    return out, waves
