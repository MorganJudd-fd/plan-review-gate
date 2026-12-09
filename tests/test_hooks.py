import json
import os
import subprocess
import unittest

import helpers
from gatelib.hooks import check_bash, check_write

ROOT = helpers.ROOT


def denied(result):
    return result is not None and result["hookSpecificOutput"]["permissionDecision"] == "deny"


class Bound(unittest.TestCase):
    """PROJ-1 and AB2-77 bound to /r (as prepare would) via a throwaway targets file."""

    def setUp(self):
        self.fx = helpers.Fixture().__enter__()
        self.addCleanup(self.fx.__exit__)
        self.fx.bind("PROJ-1", "/r")
        self.fx.bind("AB2-77", "/r")


class TestWrites(Bound):
    def test_allowed(self):
        for p in ("/r/.claude/reviews/PROJ-1.findings.json", "/r/.claude/reviews/AB2-77.input.json"):
            self.assertIsNone(check_write({"file_path": p}), p)

    def test_unbound_repo_or_key_denied(self):
        for p in ("/tmp/.claude/reviews/PROJ-1.findings.json", "/other/.claude/reviews/PROJ-1.findings.json",
                  "/r/.claude/reviews/ZZ-9.findings.json"):
            self.assertTrue(denied(check_write({"file_path": p})), p)

    def test_denied(self):
        for p in ("/r/src/x.ts", "/r/.claude/reviews/PROJ-1.review.json", "/r/.claude/reviews/PROJ-1.context.json",
                  "/r/.claude/reviews/PROJ-1.attempts.json", "/r/.claude/plans/PROJ-1.plan.json",
                  "/r/.claude/plans/PROJ-1.draft.json", "/r/.claude/reviews/../../src/PROJ-1.findings.json",
                  "/r/.claude/reviews/proj-1.findings.json", "/r/.claude/reviews/x/PROJ-1.findings.json", "",
                  "/r/.claude/reviews/PROJ-1.findings.json\n"):
            self.assertTrue(denied(check_write({"file_path": p})), p)

    def test_symlinked_reviews_dir(self):
        with helpers.Fixture() as fx:
            os.makedirs(os.path.join(fx.repo, ".claude"), exist_ok=True)
            os.symlink(os.path.join(fx.repo, "src"), fx.reviews)
            fx.bind("PROJ-1", fx.repo)
            self.assertTrue(denied(check_write({"file_path": os.path.join(fx.reviews, "PROJ-1.findings.json")})))


class TestBash(Bound):
    def test_allowed(self):
        for c in ("python3 scripts/gate.py prepare PROJ-1 --repo /r",
                  f"python3 {ROOT}/scripts/gate.py finalize PROJ-1",
                  "python3 scripts/gate.py approve PROJ-1 --quote 'approved, go ahead'",
                  "git status", "git ls-files", "git show HEAD:README.md", "git rev-parse --show-toplevel"):
            self.assertIsNone(check_bash({"command": c}, ROOT), c)

    def test_git_in_bound_repo(self):
        # /r is not a real repo, so git -C needs a bound fixture repo
        self.fx.bind("PROJ-3", self.fx.repo)
        for c in (f"git -C {self.fx.repo} log --oneline -5", f"git -C {self.fx.repo} diff --stat",
                  f"git -C {self.fx.repo}/src ls-files"):
            self.assertIsNone(check_bash({"command": c}, ROOT), c)
        self.assertTrue(denied(check_bash({"command": f"git -C {self.fx.tmp} status"}, ROOT)))

    def test_denied(self):
        for c in ("rm -rf /", "cat a > b", "ls | head", "ls\nrm x", "git status; rm x", "git status && rm x",
                  "echo $(id)", "echo `id`", "git diff --output=x", "git log --output x",
                  "git -c core.pager=sh log", "git grep -Ocat foo", "git push", "git commit -m x",
                  "git -C /r checkout .", "python3 other.py", "python3 -c 'import os'", "git diff --ext-diff",
                  "python3 scripts/planner.py prepare X-1", "python3 scripts/gate.py prepare X-1 &",
                  "git -C /etc status", "git -C /r/../tmp log", "git diff --outp=x", "git show --textcon",
                  "curl https://x"):
            self.assertTrue(denied(check_bash({"command": c}, ROOT)), c)

    def test_risky_repo_git_blocked(self):
        with helpers.Fixture() as fx:
            fx.bind("PROJ-2", fx.repo)
            self.assertIsNone(check_bash({"command": f"git -C {fx.repo} status"}, ROOT))
            with open(f"{fx.repo}/.git/config", "a") as f:
                f.write("[core]\n\tfsmonitor = /bin/x\n")
            self.assertTrue(denied(check_bash({"command": f"git -C {fx.repo} status"}, ROOT)))


class TestWrappers(unittest.TestCase):
    """The .sh wrappers must exit 0 and emit deny JSON on stdout (exit 2 would drop the reason)."""

    def run_hook(self, name, payload):
        env = dict(os.environ, CLAUDE_PROJECT_DIR=ROOT)
        return subprocess.run(["bash", os.path.join(ROOT, "hooks", name)],
                              input=payload if isinstance(payload, str) else json.dumps(payload),
                              capture_output=True, text=True, env=env)

    def test_bash_deny(self):
        p = self.run_hook("guard-bash.sh", {"tool_name": "Bash", "cwd": ROOT, "tool_input": {"command": "rm -rf x"}})
        self.assertEqual(p.returncode, 0, p.stderr)
        out = json.loads(p.stdout)["hookSpecificOutput"]
        self.assertEqual((out["hookEventName"], out["permissionDecision"]), ("PreToolUse", "deny"))
        self.assertIn("plan-review-gate", out["permissionDecisionReason"])

    def test_bash_allow(self):
        p = self.run_hook("guard-bash.sh", {"tool_name": "Bash", "cwd": ROOT,
                                            "tool_input": {"command": "python3 scripts/gate.py render PROJ-1"}})
        self.assertEqual((p.returncode, p.stdout), (0, ""))

    def test_write_deny(self):
        p = self.run_hook("guard-writes.sh", {"tool_name": "Write", "tool_input": {"file_path": "/r/src/a.ts"}})
        self.assertEqual(p.returncode, 0)
        self.assertEqual(json.loads(p.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_bad_input_denies(self):
        for raw in ("not json", "[]", '{"tool_input": "x"}', '{"tool_input": {"command": 5}}'):
            p = self.run_hook("guard-bash.sh", raw)
            self.assertEqual(p.returncode, 0, raw)
            self.assertEqual(json.loads(p.stdout)["hookSpecificOutput"]["permissionDecision"], "deny", raw)
        p = self.run_hook("guard-writes.sh", "[]")
        self.assertEqual(json.loads(p.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")


class TestCli(unittest.TestCase):
    def test_exit_codes(self):
        with helpers.Fixture() as fx:
            gate = ["python3", os.path.join(ROOT, "scripts", "gate.py")]
            p = subprocess.run(gate + ["prepare", helpers.KEY, "--repo", fx.repo], capture_output=True, text=True)
            self.assertEqual(p.returncode, 3, p.stdout)  # no plan yet
            fx.write_plan()
            p = subprocess.run(gate + ["prepare", helpers.KEY, "--repo", fx.repo], capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stdout)
            self.assertEqual(json.loads(p.stdout)["round"], 1)
            p = subprocess.run(gate + ["finalize", helpers.KEY], capture_output=True, text=True)
            self.assertEqual(p.returncode, 1)  # no findings file
            fx.write_findings()
            self.assertEqual(subprocess.run(gate + ["finalize", helpers.KEY], capture_output=True).returncode, 0)
            self.assertEqual(subprocess.run(gate + ["render", helpers.KEY], capture_output=True).returncode, 0)
            p = subprocess.run(gate + ["approve", helpers.KEY, "--quote", "ship it"], capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stdout)
            p = subprocess.run(gate + ["approve", "bad-key", "--quote", "x"], capture_output=True, text=True)
            self.assertEqual(p.returncode, 1)


if __name__ == "__main__":
    unittest.main()
