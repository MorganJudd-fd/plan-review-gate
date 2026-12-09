import unittest

import helpers
from gatelib import render

KEY = helpers.KEY


class TestRender(unittest.TestCase):
    def test_order_and_question(self):
        with helpers.Fixture() as fx:
            fx.prepare()
            fx.finalize([helpers.finding(severity="major")])
            out = render.run(KEY, fx.repo)
            heads = ["Approach", "Assumptions", "Open questions", "Workstreams", "Waves (computed",
                     "Verification", "Gaps and flags", "Board", "Required changes", "You can push back"]
            pos = [out.index("\n" + h) for h in heads]
            self.assertEqual(pos, sorted(pos))
            self.assertTrue(out.rstrip().endswith(render.QUESTION))
            self.assertIn("verdict REVISE", out)
            self.assertIn("AC coverage  AC1→ws1,ws3  AC2→ws2,ws3", out)

    def test_before_finalize(self):
        with helpers.Fixture() as fx:
            fx.prepare()
            self.assertIn("not finalized yet", render.run(KEY, fx.repo))

    def test_control_chars_stripped(self):
        with helpers.Fixture() as fx:
            fx.prepare(mutate=lambda p: p.update(summary="evil\x1b[2J\x1b]0;t\x07 text\x00\x9b"))
            out = render.run(KEY, fx.repo)
            self.assertNotIn("\x1b", out)
            self.assertNotIn("\x00", out)
            self.assertNotIn("\x9b", out)
            self.assertIn("evil", out)

    def test_round_diff(self):
        with helpers.Fixture() as fx:
            fx.prepare()
            fx.finalize([helpers.finding(severity="major")])

            def revised(p):
                p["assumptions"][0]["decision"] = "5 minutes"
                p["workstreams"][1]["dependsOn"] = ["ws1"]
                p["waves"] = [{"wave": 1, "parallel": False, "workstreams": ["ws1"]},
                              {"wave": 2, "parallel": True, "workstreams": ["ws2", "ws3"]}]
            fx.prepare(mutate=revised)
            out = render.run(KEY, fx.repo)
            self.assertIn("Changed since round 1", out)
            self.assertIn("~ Assumption   AMB1 60s, configurable → 5 minutes", out)
            self.assertIn("~ Wave 1       ws1 · ws2 → ws1", out)
            self.assertIn("~ ws2", out)
            self.assertIn("not finalized yet", out)  # round-1 review is not shown as current


if __name__ == "__main__":
    unittest.main()
