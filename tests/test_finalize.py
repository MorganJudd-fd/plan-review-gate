import os
import unittest

import helpers
from gatelib import finalize
from gatelib.common import EXIT_ASK_USER, GateError, load_json, load_schema, validate

KEY = helpers.KEY
F = helpers.finding


def codes(res):
    return {e["code"] for e in res.get("errors", [])}


class TestVerdict(unittest.TestCase):
    def verdict(self, findings=(), mutate=None, **kw):
        with helpers.Fixture() as fx:
            fx.prepare(mutate=mutate)
            res = fx.finalize(findings, **kw)
            self.assertTrue(res["ok"], res)
            review = load_json(res["reviewPath"])
            self.assertEqual(validate(review, load_schema("review.schema.json")), [])
            return review

    def test_minors_only_accept(self):
        r = self.verdict([F(severity="minor")])
        self.assertEqual(r["verdict"], "accept-recommended")
        self.assertEqual(r["requiredChanges"], [])
        self.assertEqual(len(r["suggestions"]), 1)
        self.assertEqual(r["status"], "pending")

    def test_no_findings_accept(self):
        self.assertEqual(self.verdict()["verdict"], "accept-recommended")

    def test_major_revise(self):
        r = self.verdict([F(severity="major")])
        self.assertEqual(r["verdict"], "revise")
        self.assertEqual(r["requiredChanges"][0]["from"], "F1")

    def test_blocker_block(self):
        self.assertEqual(self.verdict([F(severity="blocker")])["verdict"], "block")

    def test_dismissed_blocker_ignored(self):
        r = self.verdict([F(severity="blocker", ruling="dismissed", rulingReason="contradicts repo")])
        self.assertEqual(r["verdict"], "accept-recommended")
        self.assertEqual(r["dismissed"][0]["id"], "F1")
        self.assertEqual(r["findings"], [])

    def test_mechanical_error_block(self):
        def m(p):
            p["workstreams"][1]["filesOwned"].append({"path": "src/pricing/cache.ts", "action": "create"})
        r = self.verdict(mutate=m)
        self.assertEqual(r["verdict"], "block")
        self.assertEqual(r["requiredChanges"][0]["from"], "check:ownership_overlap")

    def test_open_questions_revise(self):
        r = self.verdict(mutate=lambda p: p.update(openQuestions=[{"question": "TTL?", "whyItMatters": "x"}]))
        self.assertEqual(r["verdict"], "revise")
        self.assertEqual(r["requiredChanges"][0]["from"], "check:open_question")

    def test_reviewer_input_revise_even_if_minor(self):
        r = self.verdict([F(source="reviewer", severity="minor", evidence="reviewer:chat",
                            dimension="assumptions", lens="approach")],
                         reviewer_input=[{"text": "TTL should be 5 minutes", "dimension": "assumptions", "appliedAs": "F1"}])
        self.assertEqual(r["verdict"], "revise")
        self.assertEqual(r["history"][-1]["reviewerInput"][0]["text"], "TTL should be 5 minutes")

    def test_downgrade_recorded(self):
        r = self.verdict([F(severity="minor", originalSeverity="major")])
        self.assertEqual(r["verdict"], "accept-recommended")
        self.assertEqual(r["findings"][0]["originalSeverity"], "major")


class TestRejections(unittest.TestCase):
    def errors(self, findings=(), **kw):
        with helpers.Fixture() as fx:
            fx.prepare()
            res = fx.finalize(findings, **kw)
            self.assertFalse(res["ok"])
            return codes(res)

    def test_missing_ruling(self):
        f = F()
        del f["ruling"]
        self.assertIn("missing_ruling", self.errors([f]))
        self.assertIn("missing_ruling", self.errors([F(rulingReason=" ")]))

    def test_bad_evidence(self):
        for ev in ("src/none.ts:1", "src/pricing/repo.ts:99", "/etc/passwd", "plan:/workstreams/9", "reviewer:x"):
            self.assertIn("bad_evidence", self.errors([F(evidence=ev)]), ev)

    def test_good_evidence(self):
        with helpers.Fixture() as fx:
            fx.prepare()
            for ev in ("src/pricing/repo.ts", "src/pricing/service.ts:3", "plan:/workstreams/0/filesOwned", "plan:/summary"):
                self.assertTrue(fx.finalize([F(evidence=ev)])["ok"], ev)

    def test_unknown_target(self):
        self.assertIn("unknown_target", self.errors([F(target="ws9")]))
        with helpers.Fixture() as fx:
            fx.prepare()
            for t in ("plan", "AC1", "AMB1", "ws1,ws2"):
                self.assertTrue(fx.finalize([F(target=t)])["ok"], t)

    def test_duplicate_ids(self):
        self.assertIn("duplicate_id", self.errors([F(), F()]))

    def test_schema(self):
        self.assertIn("schema", self.errors([F(severity="critical")]))
        self.assertIn("schema", self.errors([F(lens="challenger")]))

    def test_stale_findings(self):
        self.assertIn("stale_findings", self.errors(planHash="sha256:" + "0" * 64))
        self.assertIn("stale_findings", self.errors(round=7))

    def test_bad_reviewer_input(self):
        self.assertIn("bad_reviewer_input", self.errors(
            [F()], reviewer_input=[{"text": "x", "dimension": "scope", "appliedAs": "F1"}]))

    def test_stale_plan(self):
        with helpers.Fixture() as fx:
            fx.prepare()
            fx.write_plan(mutate=lambda p: p.update(summary="changed"))
            self.assertIn("stale_plan", codes(fx.finalize()))

    def test_malformed(self):
        with helpers.Fixture() as fx:
            fx.prepare()
            fx.write(fx.path("findings"), "{nope")
            self.assertIn("malformed_json", codes(finalize.run(KEY, fx.repo)))

    def test_attempts_counter(self):
        with helpers.Fixture() as fx:
            fx.prepare()
            for n in (1, 2, 3):
                self.assertEqual(fx.finalize([F(target="ws9")])["attempt"], n)
            with self.assertRaises(GateError) as cm:
                fx.finalize()
            self.assertEqual(cm.exception.code, EXIT_ASK_USER)
            fx.prepare()  # resets
            self.assertFalse(os.path.exists(fx.path("attempts")))
            self.assertTrue(fx.finalize()["ok"])


class TestRounds(unittest.TestCase):
    def test_round_increments_with_history(self):
        with helpers.Fixture() as fx:
            fx.prepare()
            fx.finalize([F(severity="major")])
            # same plan re-prepared: still round 1
            self.assertEqual(fx.prepare()["round"], 1)

            def revised(p):
                p["revision"] = 2
                p["workstreams"][1]["dependsOn"] = ["ws1"]
                p["waves"] = [{"wave": 1, "parallel": False, "workstreams": ["ws1"]},
                              {"wave": 2, "parallel": True, "workstreams": ["ws2", "ws3"]}]
                p["reviewResponses"] = [{"changeId": "RC1", "action": "applied", "note": "serialized"}]
            ctx = fx.prepare(mutate=revised)
            self.assertEqual(ctx["round"], 2)
            self.assertEqual(ctx["previousReview"]["requiredChanges"][0]["id"], "RC1")
            self.assertEqual(ctx["previousPlan"]["summary"], helpers.PLAN["summary"])
            self.assertNotIn("review_change_unaddressed", {c["code"] for c in ctx["mechanicalChecks"]})
            self.assertEqual(fx.prepare(mutate=revised)["round"], 2)  # rerun within round 2
            r = load_json(fx.finalize()["reviewPath"])
            self.assertEqual([h["round"] for h in r["history"]], [1, 2])
            self.assertEqual([h["verdict"] for h in r["history"]], ["revise", "accept-recommended"])
            self.assertEqual(r["planRevision"], 2)

    def test_unaddressed_change_warned(self):
        with helpers.Fixture() as fx:
            fx.prepare()
            fx.finalize([F(severity="major")])
            ctx = fx.prepare(mutate=lambda p: p.update(summary="v2"))
            self.assertIn("review_change_unaddressed", {c["code"] for c in ctx["mechanicalChecks"]})

    def test_finalize_after_approval_refused(self):
        from gatelib import approve
        with helpers.Fixture() as fx:
            fx.prepare()
            fx.finalize()
            approve.approve(KEY, "approved", repo=fx.repo)
            with self.assertRaises(GateError):
                fx.finalize()


if __name__ == "__main__":
    unittest.main()
