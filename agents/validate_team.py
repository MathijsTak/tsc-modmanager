#!/usr/bin/env python3
"""Validate the strict team charter and print the roster.

Exit non-zero if the manifest has fewer than 10 roles, duplicate ids, missing
tasks/skills/skill tests, implementers with approval authority, or the rules
document is missing a required gate section.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "agents" / "team-manifest.json"
RULES = ROOT / "agents" / "AGILE-RULES.md"
REQUIRED_ROLES = {
    "coordinator", "product_owner", "scrum_master", "client", "head_developer",
    "backend_senior", "frontend_senior", "data_integration", "qa_engineer",
    "security_reviewer", "ux_accessibility", "release_engineer", "intern",
}
REQUIRED_RULE_SECTIONS = (
    "Non-negotiable rules",
    "Definition of Ready",
    "Definition of Done",
    "Subagent task contract template",
    "Mandatory reviewer report format",
    "Gate ownership matrix",
)


def validate() -> tuple[list[str], dict]:
    errors: list[str] = []
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    roles = manifest.get("roles", [])
    minimum = int(manifest.get("min_team_size", 10))
    if len(roles) < minimum:
        errors.append(f"only {len(roles)} roles; minimum is {minimum}")
    ids = [role.get("id") for role in roles]
    if len(set(ids)) != len(ids):
        errors.append("duplicate role ids")
    missing_roles = REQUIRED_ROLES - set(ids)
    if missing_roles:
        errors.append("missing required roles: " + ", ".join(sorted(missing_roles)))
    for role in roles:
        rid = role.get("id", "?")
        for key in ("title", "level", "missions", "tasks", "skills", "skill_tests",
                    "write_scope", "deliverable", "may_implement", "may_approve"):
            if key not in role:
                errors.append(f"{rid}: missing field {key}")
        if len(role.get("tasks", [])) < 2:
            errors.append(f"{rid}: needs at least 2 standing tasks")
        if len(role.get("skills", [])) < 2:
            errors.append(f"{rid}: needs at least 2 skills")
        if len(role.get("skill_tests", [])) < 2:
            errors.append(f"{rid}: needs at least 2 skill tests")
        if role.get("may_implement") and role.get("may_approve"):
            errors.append(f"{rid}: implementer cannot also be an approver")
        if role.get("may_implement") and role.get("can_veto"):
            errors.append(f"{rid}: implementer cannot hold veto")
    rules_text = RULES.read_text(encoding="utf-8")
    for section in REQUIRED_RULE_SECTIONS:
        if section not in rules_text:
            errors.append(f"AGILE-RULES.md missing section: {section}")
    return errors, manifest


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    errors, manifest = validate()
    if args.json:
        print(json.dumps({"valid": not errors, "errors": errors,
                          "roles": [r["id"] for r in manifest["roles"]]}, indent=2))
    else:
        print(f"Team: {manifest.get('team_name')} — {len(manifest['roles'])} roles")
        for role in manifest["roles"]:
            print(f"  {role['id']:20} {role['title']:38} {role['level']:18} "
                  f"tasks={len(role['tasks'])} skill_tests={len(role['skill_tests'])}")
        print("VALID" if not errors else "INVALID:\n- " + "\n- ".join(errors))
    return 0 if not errors else 1


if __name__ == "__main__":
    sys.exit(main())
