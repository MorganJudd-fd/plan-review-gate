"""Test helpers: a throwaway git repo with a planner-shaped plan, a brief, and valid findings."""

import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

KEY = "PROJ-1234"

FILES = {
    "package.json": json.dumps({"name": "fx", "scripts": {"test": "vitest run"}}, indent=2),
    "pnpm-lock.yaml": "lockfileVersion: 9\n",
    "src/pricing/service.ts": "export function price() {\n  return 1\n}\n",
    "src/pricing/repo.ts": "export function save() {}\n",
    "src/index.ts": "export * from './pricing/service'\n",
    "test/pricing/service.spec.ts": "test('x', () => {})\n",
    "README.md": "# fx\n",
}

BRIEF = {
    "ticket": {"key": KEY, "summary": "Cache pricing reads"},
    "description": "Add a read-through cache in front of pricing.",
    "acceptanceCriteria": [
        {"id": "AC1", "assertion": "Repeated reads hit the cache"},
        {"id": "AC2", "assertion": "Writes invalidate the cache"},
    ],
    "ambiguities": [{"question": "TTL?", "whyItMatters": "Staleness"}],
}


def _ws(wid, title, owns, acs, deps, wave, verify=("pnpm test",)):
    return {
        "id": wid, "title": title, "specialty": "general-purpose", "specialtySource": "baseline",
        "objective": title, "filesOwned": [{"path": p, "action": a} for p, a in owns], "filesRead": [],
        "steps": [f"Edit {owns[0][0]}"], "verification": list(verify), "acceptanceCriteria": acs,
        "dependsOn": deps, "risk": {"level": "low", "reason": "small"}, "securitySensitive": False, "wave": wave,
    }


# shaped like implementation-planner-agent's <KEY>.plan.json
PLAN = {
    "schemaVersion": "1.0",
    "planner": {"name": "implementation-planner-agent", "version": "1.0.0"},
    "generatedAt": "2026-11-01T00:00:00+00:00",
    "ticket": {"key": KEY, "summary": "Cache pricing reads", "url": None},
    "repository": {"toplevel": "/ignored", "resolvedVia": "path", "originUrl": None, "gitHead": None, "dirty": False},
    "summary": "Read-through cache in front of the pricing service.",
    "codebaseFindings": [{"finding": "uncached read path", "evidence": "src/pricing/service.ts:1"}],
    "workstreams": [
        _ws("ws1", "Add cache wrapper", [("src/pricing/cache.ts", "create")], ["AC1"], [], 1),
        _ws("ws2", "Invalidate on write", [("src/pricing/repo.ts", "modify")], ["AC2"], [], 1),
        _ws("ws3", "Cache tests", [("test/pricing/cache.spec.ts", "create")], ["AC1", "AC2"], ["ws1"], 2),
    ],
    "waves": [
        {"wave": 1, "parallel": True, "workstreams": ["ws1", "ws2"]},
        {"wave": 2, "parallel": False, "workstreams": ["ws3"]},
    ],
    "verification": {"fullSuite": ["pnpm test"], "acCoverage": {"AC1": ["ws1", "ws3"], "AC2": ["ws2", "ws3"]},
                     "manualChecks": [], "rollback": "revert branch"},
    "assumptions": [{"ambiguityId": "AMB1", "ambiguity": "TTL?", "decision": "60s, configurable"}],
    "openQuestions": [],
    "uncoveredAcceptanceCriteria": [],
    "reviewFlags": [],
}


def finding(fid="F1", severity="minor", ruling="upheld", **kw):
    f = {"id": fid, "lens": "structure", "dimension": "ownership", "severity": severity, "target": "ws2",
         "claim": "repo.ts is imported by service.ts", "evidence": "src/pricing/service.ts:2",
         "recommendation": "serialize ws2 after ws1", "ruling": ruling, "rulingReason": "evidence checks out"}
    f.update(kw)
    return f


def git(cwd, *args):
    # ignore the developer's global config (e.g. commit.gpgsign) so fixtures are fast and hermetic
    return subprocess.run(["git", "-C", cwd, *args], check=True, capture_output=True, text=True,
                          env=dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
                                   GIT_COMMITTER_EMAIL="t@t", GIT_CONFIG_NOSYSTEM="1",
                                   GIT_CONFIG_GLOBAL=os.devnull)).stdout


class Fixture:
    """Temp git repo with a planner plan and brief. Use as a context manager."""

    def __enter__(self):
        self.tmp = tempfile.mkdtemp(prefix="gate-test-")
        self._prev_targets = os.environ.get("GATE_TARGETS_FILE")
        os.environ["GATE_TARGETS_FILE"] = os.path.join(self.tmp, "targets.json")
        self.repo = os.path.join(self.tmp, "repo")
        for rel, text in FILES.items():
            path = os.path.join(self.repo, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                f.write(text)
        git(self.repo, "init", "-q")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "init")
        self.repo = os.path.realpath(self.repo)
        self.reviews = os.path.join(self.repo, ".claude", "reviews")
        self.plans = os.path.join(self.repo, ".claude", "plans")
        return self

    def __exit__(self, *exc):
        if self._prev_targets is None:
            os.environ.pop("GATE_TARGETS_FILE", None)
        else:
            os.environ["GATE_TARGETS_FILE"] = self._prev_targets
        shutil.rmtree(self.tmp, ignore_errors=True)

    def path(self, kind, where="reviews"):
        return os.path.join(self.repo, ".claude", where, f"{KEY}.{kind}.json")

    def write(self, path, data):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(data if isinstance(data, str) else json.dumps(data))
        return path

    def write_plan(self, plan=None, mutate=None):
        plan = copy.deepcopy(PLAN if plan is None else plan)
        if mutate:
            mutate(plan)
        return self.write(self.path("plan", "plans"), plan)

    def write_brief(self, brief=None):
        return self.write(os.path.join(self.repo, ".claude", "jira-cycle", f"{KEY}.json"), brief or BRIEF)

    def prepare(self, mutate=None, brief=True, **kw):
        from gatelib import prepare
        self.write_plan(mutate=mutate)
        if brief:
            self.write_brief()
        return prepare.run(KEY, self.repo, **kw)

    def context(self):
        with open(self.path("context")) as f:
            return json.load(f)

    def write_findings(self, findings=(), reviewer_input=(), **override):
        ctx = self.context()
        doc = {"ticketKey": KEY, "planHash": ctx["planHash"], "round": ctx["round"],
               "findings": list(findings), "reviewerInput": list(reviewer_input)}
        doc.update(override)
        return self.write(self.path("findings"), doc)

    def finalize(self, findings=(), **kw):
        from gatelib import finalize
        self.write_findings(findings, **kw)
        return finalize.run(KEY, self.repo)

    def bind(self, key, toplevel):
        from gatelib.common import bind_target
        bind_target(key, toplevel, "path")
