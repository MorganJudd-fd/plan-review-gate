import unittest

import helpers  # noqa: F401  (sets sys.path)
from gatelib.common import glob_match, plan_hash, require_key, risky_git_config, validate, GateError


class TestCommon(unittest.TestCase):
    def test_key(self):
        self.assertEqual(require_key("AB2-77"), "AB2-77")
        for bad in ("proj-1", "P-1", "PROJ1", "../x", None):
            with self.assertRaises(GateError):
                require_key(bad)

    def test_plan_hash_stable(self):
        self.assertEqual(plan_hash({"a": 1, "b": [1, 2]}), plan_hash({"b": [1, 2], "a": 1}))
        self.assertNotEqual(plan_hash({"a": 1}), plan_hash({"a": 2}))
        self.assertRegex(plan_hash({}), r"^sha256:[0-9a-f]{64}$")

    def test_glob(self):
        self.assertTrue(glob_match("a/b/index.ts", ["**/index.ts"]))
        self.assertTrue(glob_match("index.ts", ["**/index.ts"]))
        self.assertFalse(glob_match("a/b.ts", ["*.ts"]))

    def test_validate_unknown_keyword(self):
        with self.assertRaises(ValueError):
            validate({}, {"maxLength": 3})

    def test_validate_anyof_null(self):
        s = {"anyOf": [{"type": "null"}, {"type": "object", "required": ["x"]}]}
        self.assertEqual(validate(None, s), [])
        self.assertEqual(validate({"x": 1}, s), [])
        self.assertTrue(validate({}, s))

    def test_risky_config(self):
        with helpers.Fixture() as fx:
            self.assertEqual(risky_git_config(fx.repo), [])
            with open(f"{fx.repo}/.git/config", "a") as f:
                f.write('[core]\n\tfsmonitor = /bin/x\n[diff "y"]\n\ttextconv = cat\n')
            self.assertEqual(risky_git_config(fx.repo), ["core.fsmonitor", "diff.textconv"])


if __name__ == "__main__":
    unittest.main()
