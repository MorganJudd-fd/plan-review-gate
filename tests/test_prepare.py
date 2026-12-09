import copy
import json
import os
import unittest

import helpers
from gatelib import prepare
from gatelib.common import EXIT_ASK_USER, EXIT_INVALID, GateError, load_json, load_schema, validate

KEY = helpers.KEY


class TestPlanInput(unittest.TestCase):
    def test_planner_plan_validates(self):
        self.assertEqual(validate(helpers.PLAN, load_schema("input-plan.schema.json")), [])

    def test_real_planner_fixture_shape(self):
        # the planner's own schema-valid plan carries extra fields; they must be ignored
        p = copy.deepcopy(helpers.PLAN)
        p.update({"decisions": [], "decisionSource": "fallback", "speedup": {"serialSteps": 3, "waves": 2}})
        self.assertEqual(validate(p, load_schema("input-plan.schema.json")), [])


class TestLookup(unittest.TestCase):
    def test_planner_plan_first(self):
        with helpers.Fixture() as fx:
            fx.write(fx.path("input"), {**helpers.PLAN, "summary": "hand"})
            ctx = fx.prepare()
            self.assertEqual(ctx["planSource"], fx.path("plan", "plans"))
            self.assertEqual(ctx["round"], 1)
            self.assertEqual(ctx["briefSource"], os.path.join(fx.repo, ".claude", "jira-cycle", f"{KEY}.json"))

    def test_input_fallback(self):
        with helpers.Fixture() as fx:
            fx.write(fx.path("input"), helpers.PLAN)
            ctx = prepare.run(KEY, fx.repo)
            self.assertEqual(ctx["planSource"], fx.path("input"))
            self.assertIsNone(ctx["brief"])
            self.assertIn("no_brief", {c["code"] for c in ctx["mechanicalChecks"]})

    def test_explicit_path(self):
        with helpers.Fixture() as fx:
            p = fx.write(os.path.join(fx.tmp, "elsewhere.json"),
                         {**helpers.PLAN, "repository": {"toplevel": fx.repo}})
            ctx = prepare.run(p)
            self.assertEqual((ctx["planSource"], ctx["repository"]["resolvedVia"]), (p, "plan"))

    def test_no_plan_asks_user_and_binds(self):
        with helpers.Fixture() as fx:
            with self.assertRaises(GateError) as cm:
                prepare.run(KEY, fx.repo)
            self.assertEqual(cm.exception.code, EXIT_ASK_USER)
            from gatelib.common import bound_toplevel
            self.assertEqual(bound_toplevel(KEY), fx.repo)

    def test_invalid_plan(self):
        with helpers.Fixture() as fx:
            fx.write_plan(mutate=lambda p: p.pop("workstreams"))
            with self.assertRaises(GateError) as cm:
                prepare.run(KEY, fx.repo)
            self.assertEqual(cm.exception.code, EXIT_INVALID)

    def test_key_mismatch(self):
        with helpers.Fixture() as fx:
            fx.write_plan(mutate=lambda p: p["ticket"].update(key="OTHER-1"))
            with self.assertRaises(GateError):
                prepare.run(KEY, fx.repo)

    def test_risky_git_config_refused(self):
        with helpers.Fixture() as fx:
            with open(f"{fx.repo}/.git/config", "a") as f:
                f.write("[core]\n\tpager = sh\n")
            with self.assertRaises(GateError) as cm:
                fx.prepare()
            self.assertEqual(cm.exception.code, EXIT_ASK_USER)

    def test_search_finds_planner_plan(self):
        from gatelib.target import find_ticket_repos
        with helpers.Fixture() as fx:
            fx.write_plan()
            self.assertEqual(find_ticket_repos(KEY, [fx.tmp], 2), [fx.repo])

    def test_exclude_and_context(self):
        with helpers.Fixture() as fx:
            ctx = fx.prepare()
            self.assertTrue(ctx["excludeAdded"])
            with open(f"{fx.repo}/.git/info/exclude") as f:
                self.assertIn("/.claude/reviews/", f.read().splitlines())
            self.assertFalse(ctx["repository"]["dirty"])
            self.assertEqual(load_json(fx.path("context"))["planHash"], ctx["planHash"])
            self.assertFalse(fx.prepare()["excludeAdded"])
            self.assertEqual(json.loads(json.dumps(prepare.summary(ctx)))["mechanicalErrors"], [])


if __name__ == "__main__":
    unittest.main()
