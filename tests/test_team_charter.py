"""The strict team charter must stay valid and have at least 10 roles."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "agents"))

from validate_team import validate  # noqa: E402


class TeamCharterTests(unittest.TestCase):
    def test_manifest_has_at_least_ten_roles_and_required_fields(self):
        errors, manifest = validate()
        self.assertEqual(errors, [])
        self.assertGreaterEqual(len(manifest["roles"]), 10)
        for role in manifest["roles"]:
            self.assertGreaterEqual(len(role["tasks"]), 2)
            self.assertGreaterEqual(len(role["skill_tests"]), 2)
            self.assertFalse(role["may_implement"] and role["may_approve"])

    def test_rules_document_covers_required_gates(self):
        text = (ROOT / "agents" / "AGILE-RULES.md").read_text(encoding="utf-8")
        for needle in ("Non-negotiable rules", "Definition of Ready",
                       "Definition of Done", "Subagent task contract template",
                       "Mandatory reviewer report format", "Gate ownership matrix"):
            self.assertIn(needle, text)


if __name__ == "__main__":
    unittest.main()
