import unittest
from unittest import mock

import helpers
from gatelib import approve
from gatelib.common import EXIT_ASK_USER, GateError, load_json, load_policy

KEY = helpers.KEY
F = helpers.finding


class TestApprove(unittest.TestCase):
    def setup_review(self, fx, findings=()):
        fx.prepare()
        return fx.finalize(findings)

    def assertRefused(self, fn, *a, **kw):
        with self.assertRaises(GateError) as cm:
            fn(*a, **kw)
        self.assertEqual(cm.exception.code, EXIT_ASK_USER)

    def test_success_records_quote(self):
        with helpers.Fixture() as fx:
            self.setup_review(fx)
            res = approve.approve(KEY, "  approved, ship it  ", repo=fx.repo)
            self.assertEqual((res["workstreams"], res["waves"], res["overrodeVerdict"]), (3, 2, False))
            r = load_json(fx.path("review"))
            self.assertEqual(r["status"], "approved")
            self.assertEqual(r["approval"]["approvalQuote"], "  approved, ship it  ")
            self.assertEqual(r["approval"]["mode"], "human")
            self.assertEqual(r["approval"]["planHash"], r["planHash"])
            self.assertTrue(approve.approve(KEY, "again", repo=fx.repo)["alreadyApproved"])

    def test_no_review(self):
        with helpers.Fixture() as fx:
            fx.prepare()
            self.assertRefused(approve.approve, KEY, "approved", repo=fx.repo)

    def test_block_refused(self):
        with helpers.Fixture() as fx:
            self.setup_review(fx, [F(severity="blocker")])
            self.assertRefused(approve.approve, KEY, "approved", repo=fx.repo)

    def test_empty_quote(self):
        with helpers.Fixture() as fx:
            self.setup_review(fx)
            for q in ("", "   ", None):
                self.assertRefused(approve.approve, KEY, q, repo=fx.repo)

    def test_stale_hash(self):
        with helpers.Fixture() as fx:
            self.setup_review(fx)
            fx.write_plan(mutate=lambda p: p.update(summary="changed after review"))
            self.assertRefused(approve.approve, KEY, "approved", repo=fx.repo)

    def test_revise_override(self):
        with helpers.Fixture() as fx:
            self.setup_review(fx, [F(severity="major")])
            res = approve.approve(KEY, "approved anyway, I accept the risk", repo=fx.repo)
            self.assertTrue(res["overrodeVerdict"])
            self.assertEqual(load_json(fx.path("review"))["approval"]["overriddenChanges"], ["RC1"])

    def test_auto(self):
        with helpers.Fixture() as fx:
            self.setup_review(fx)
            self.assertRefused(approve.approve, KEY, "auto", auto=True, repo=fx.repo)  # policy default
            allow = load_policy()
            allow["approval"]["allowAuto"] = True
            with mock.patch("gatelib.approve.load_policy", return_value=allow):
                self.assertEqual(approve.approve(KEY, "auto", auto=True, repo=fx.repo)["ok"], True)
            self.assertEqual(load_json(fx.path("review"))["approval"]["mode"], "auto")

    def test_auto_needs_accept(self):
        with helpers.Fixture() as fx:
            self.setup_review(fx, [F(severity="major")])
            allow = load_policy()
            allow["approval"]["allowAuto"] = True
            with mock.patch("gatelib.approve.load_policy", return_value=allow):
                self.assertRefused(approve.approve, KEY, "auto", auto=True, repo=fx.repo)


class TestAbandon(unittest.TestCase):
    def test_abandon_and_reopen(self):
        with helpers.Fixture() as fx:
            fx.prepare()
            fx.finalize()
            approve.abandon(KEY, "ticket descoped", repo=fx.repo)
            r = load_json(fx.path("review"))
            self.assertEqual((r["status"], r["abandoned"]["reason"]), ("abandoned", "ticket descoped"))
            with self.assertRaises(GateError):
                approve.approve(KEY, "approved", repo=fx.repo)
            with self.assertRaises(GateError) as cm:
                fx.prepare(mutate=lambda p: p.update(summary="v2"))
            self.assertEqual(cm.exception.code, EXIT_ASK_USER)
            self.assertEqual(fx.prepare(mutate=lambda p: p.update(summary="v2"), reopen=True)["round"], 2)

    def test_abandon_before_finalize(self):
        with helpers.Fixture() as fx:
            fx.prepare()
            self.assertEqual(approve.abandon(KEY, "not needed", repo=fx.repo)["status"], "abandoned")
            with self.assertRaises(GateError):
                approve.abandon(KEY, " ", repo=fx.repo)


if __name__ == "__main__":
    unittest.main()
