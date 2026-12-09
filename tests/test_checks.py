import unittest

import helpers

ERR, WARN = "error", "warning"


def codes(ctx, severity):
    return {c["code"] for c in ctx["mechanicalChecks"] if c["severity"] == severity}


def ws(plan, wid):
    return next(w for w in plan["workstreams"] if w["id"] == wid)


class TestChecks(unittest.TestCase):
    def run_with(self, mutate=None, brief=True):
        with helpers.Fixture() as fx:
            return fx.prepare(mutate=mutate, brief=brief)

    def test_clean(self):
        ctx = self.run_with()
        self.assertEqual(codes(ctx, ERR), set())
        self.assertEqual(ctx["computedWaves"], helpers.PLAN["waves"])

    def test_ownership_overlap(self):
        def m(p):
            ws(p, "ws2")["filesOwned"].append({"path": "./src/pricing/cache.ts", "action": "create"})
        self.assertIn("ownership_overlap", codes(self.run_with(m), ERR))

    def test_cycle(self):
        def m(p):
            ws(p, "ws1")["dependsOn"] = ["ws3"]
            p.pop("waves")
            for w in p["workstreams"]:
                w.pop("wave")
        ctx = self.run_with(m)
        self.assertIn("dependency_cycle", codes(ctx, ERR))
        self.assertIsNone(ctx["computedWaves"])

    def test_unknown_and_self_dependency(self):
        def m(p):
            ws(p, "ws1")["dependsOn"] = ["ws1", "ws9"]
        ctx = self.run_with(m)
        self.assertEqual([c["code"] for c in ctx["mechanicalChecks"]].count("bad_dependency"), 2)

    def test_wave_mismatch(self):
        def m(p):
            p["waves"] = [{"wave": 1, "parallel": True, "workstreams": ["ws1", "ws2", "ws3"]}]
        self.assertIn("wave_mismatch", codes(self.run_with(m), ERR))

    def test_wave_mismatch_from_workstream_field(self):
        def m(p):
            p.pop("waves")
            ws(p, "ws3")["wave"] = 1
        self.assertIn("wave_mismatch", codes(self.run_with(m), ERR))

    def test_waves_absent_are_computed(self):
        def m(p):
            p.pop("waves")
            for w in p["workstreams"]:
                w.pop("wave")
        ctx = self.run_with(m)
        self.assertEqual(codes(ctx, ERR), set())
        self.assertEqual(len(ctx["computedWaves"]), 2)

    def test_unmapped_ac(self):
        def m(p):
            ws(p, "ws2")["acceptanceCriteria"] = []
            ws(p, "ws3")["acceptanceCriteria"] = ["AC1"]
        self.assertIn("ac_unmapped", codes(self.run_with(m), ERR))

    def test_uncovered_ac_is_warning(self):
        def m(p):
            ws(p, "ws2")["acceptanceCriteria"] = []
            ws(p, "ws3")["acceptanceCriteria"] = ["AC1"]
            p["uncoveredAcceptanceCriteria"] = [{"id": "AC2", "reason": "follow-up"}]
        ctx = self.run_with(m)
        self.assertNotIn("ac_unmapped", codes(ctx, ERR))
        self.assertIn("ac_uncovered", codes(ctx, WARN))

    def test_missing_path_and_create_exists(self):
        def m(p):
            ws(p, "ws1")["filesOwned"] = [{"path": "src/pricing/service.ts", "action": "create"}]
            ws(p, "ws2")["filesOwned"] = [{"path": "src/nope.ts", "action": "modify"}]
            ws(p, "ws3")["filesOwned"] = [{"path": "../escape.ts", "action": "create"}]
        c = codes(self.run_with(m), ERR)
        self.assertTrue({"create_exists", "file_missing", "unsafe_path"} <= c, c)

    def test_no_verification(self):
        def m(p):
            ws(p, "ws1")["verification"] = []
        self.assertIn("no_verification", codes(self.run_with(m), ERR))

        def m2(p):
            ws(p, "ws1")["verification"] = []
            ws(p, "ws1")["manualVerification"] = "click it"
        self.assertNotIn("no_verification", codes(self.run_with(m2), ERR))

    def test_high_churn_early(self):
        def m(p):
            ws(p, "ws2")["filesOwned"].append({"path": "src/index.ts", "action": "modify"})
        self.assertIn("high_churn_early", codes(self.run_with(m), WARN))

    def test_split_suggestion(self):
        def m(p):
            p.pop("waves")
            for i in range(4, 10):
                p["workstreams"].append(helpers._ws(f"ws{i}", "x", [(f"src/n{i}.ts", "create")], [], [], 1))
            for w in p["workstreams"]:
                w.pop("wave")
        self.assertIn("suggest_split", codes(self.run_with(m), WARN))

    def test_warnings_carried(self):
        def m(p):
            ws(p, "ws1")["risk"] = {"level": "high", "reason": "auth"}
            ws(p, "ws1")["securitySensitive"] = True
            p["openQuestions"] = [{"question": "TTL?", "whyItMatters": "x"}]
            p["reviewFlags"] = [{"target": "ws1", "reason": "check", "source": "fallback"}]
            p["repository"]["gitHead"] = "0" * 40
        self.assertTrue({"high_risk", "security_sensitive", "open_question", "review_flag", "head_moved"}
                        <= codes(self.run_with(m), WARN))

    def test_proposed_ac(self):
        with helpers.Fixture() as fx:
            fx.write_brief({**helpers.BRIEF, "proposedAcceptanceCriteria": [{"id": "PAC1", "assertion": "x"}]})
            fx.write_plan(mutate=lambda p: ws(p, "ws3")["acceptanceCriteria"].append("PAC1"))
            from gatelib import prepare
            ctx = prepare.run(helpers.KEY, fx.repo)
            self.assertIn("proposed_ac", codes(ctx, WARN))


if __name__ == "__main__":
    unittest.main()
