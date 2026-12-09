"""Regressions found in review: git-config bypass, path guards, evidence, reviewer input, state transitions."""

import unittest

import helpers
from gatelib import approve, finalize, prepare, render
from gatelib.common import GateError, check_repo_path, load_json, normalize_rel, risky_git_config

KEY = helpers.KEY
F = helpers.finding


class TestGuards(unittest.TestCase):
    def test_key_on_section_line(self):
        with helpers.Fixture() as fx:
            with open(f"{fx.repo}/.git/config", "a") as f:
                f.write('[core] fsmonitor = "echo x"\n')
            self.assertEqual(risky_git_config(fx.repo), ["core.fsmonitor"])

    def test_dotgit_anywhere_any_case(self):
        with helpers.Fixture() as fx:
            for p in (".GIT/hooks/pre-commit", "vendor/lib/.git/config"):
                self.assertTrue(check_repo_path(fx.repo, p), p)

    def test_normalize(self):
        self.assertEqual(normalize_rel("./src/./a.py"), "src/a.py")
        self.assertEqual(normalize_rel("."), "")

    def test_directory_owner_overlaps(self):
        with helpers.Fixture() as fx:
            ctx = fx.prepare(mutate=lambda p: p["workstreams"][0]["filesOwned"].append({"path": "src/pricing", "action": "modify"}))
            self.assertIn("ownership_overlap", {c["code"] for c in ctx["mechanicalChecks"]})


class TestEvidence(unittest.TestCase):
    def test_empty_pointer_dir_and_bad_index(self):
        with helpers.Fixture() as fx:
            fx.prepare()
            for ev in ("plan:", "src", ".", "plan:/workstreams/01", "plan:/workstreams/²"):
                res = fx.finalize([F(evidence=ev)])
                self.assertIn("bad_evidence", {e["code"] for e in res["errors"]}, ev)
                fx.prepare()  # reset attempts


class TestReviewerInput(unittest.TestCase):
    def test_board_cannot_fake_or_dismiss_reviewer(self):
        with helpers.Fixture() as fx:
            fx.prepare()
            res = fx.finalize([F(source="reviewer", evidence="reviewer:chat")])
            self.assertIn("bad_reviewer_input", {e["code"] for e in res["errors"]})
            fx.prepare()
            res = fx.finalize([F(source="reviewer", evidence="reviewer:chat", ruling="dismissed")],
                              reviewer_input=[{"text": "x", "dimension": "scope", "appliedAs": "F1"}])
            self.assertIn("bad_reviewer_input", {e["code"] for e in res["errors"]})


class TestTransitions(unittest.TestCase):
    def test_finalize_does_not_undo_abandon(self):
        with helpers.Fixture() as fx:
            fx.prepare()
            fx.write_findings()
            approve.abandon(KEY, "descoped", repo=fx.repo)
            with self.assertRaises(GateError):
                finalize.run(KEY, fx.repo)
            fx.prepare(reopen=True)
            self.assertTrue(fx.finalize()["ok"])

    def test_render_after_early_abandon(self):
        with helpers.Fixture() as fx:
            fx.prepare()
            approve.abandon(KEY, "descoped", repo=fx.repo)
            self.assertIn("no verdict · status ABANDONED", render.run(KEY, fx.repo))

    def test_already_approved_but_plan_changed(self):
        with helpers.Fixture() as fx:
            fx.prepare()
            fx.finalize()
            approve.approve(KEY, "ship it", repo=fx.repo)
            fx.write_plan(mutate=lambda p: p.update(summary="edited after approval"))
            with self.assertRaises(GateError):
                approve.approve(KEY, "ship it", repo=fx.repo)

    def test_round_survives_missing_context(self):
        import os
        with helpers.Fixture() as fx:
            fx.prepare()
            fx.finalize([F(severity="major")])
            fx.prepare(mutate=lambda p: p.update(summary="v2"))
            fx.finalize()
            os.unlink(fx.path("context"))
            self.assertEqual(prepare.run(KEY, fx.repo)["round"], 2)
            self.assertEqual(len(load_json(fx.finalize()["reviewPath"])["history"]), 2)

    def test_corrupt_brief_falls_through(self):
        with helpers.Fixture() as fx:
            fx.write(f"{fx.repo}/.claude/jira-cycle/{KEY}.json", "{nope")
            fx.write(fx.path("input", "plans"), helpers.BRIEF)
            fx.write_plan()
            self.assertTrue(prepare.run(KEY, fx.repo)["briefSource"].endswith(f"plans/{KEY}.input.json"))

    def test_plan_naming_other_repo_asks(self):
        with helpers.Fixture() as fx, helpers.Fixture() as other:
            p = fx.write(f"{fx.repo}/elsewhere.json", {**helpers.PLAN, "repository": {"toplevel": other.repo}})
            with self.assertRaises(GateError):
                prepare.run(p)


if __name__ == "__main__":
    unittest.main()
