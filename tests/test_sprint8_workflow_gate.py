"""Static gate for redistributable workflow artifacts (SECURITY-12 finding 3).

The workflow is parsed as indentation-structured text so this check works in
minimal release environments where PyYAML is not installed.
"""

from __future__ import annotations

from pathlib import Path
import re
import shutil
import subprocess
import textwrap
import unittest


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "hub-image.yml"
PUSH_TAG = "github.event_name == 'push' && github.ref_type == 'tag'"
RELEASE_TAG = (
    "github.event_name == 'push' && github.ref_type == 'tag' && "
    "github.ref == format('refs/tags/v{0}', steps.source.outputs.version)"
)


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _job_blocks(lines: list[str]) -> dict[str, list[str]]:
    start = next(i for i, line in enumerate(lines) if line == "jobs:")
    jobs: dict[str, list[str]] = {}
    name = None
    block: list[str] = []
    for line in lines[start + 1:]:
        if line and not line.startswith((" ", "#")):
            break
        match = re.match(r"^  ([A-Za-z0-9_-]+):\s*(?:#.*)?$", line)
        if match:
            if name is not None:
                jobs[name] = block
            name = match.group(1)
            block = [line]
        elif name is not None:
            block.append(line)
    if name is not None:
        jobs[name] = block
    return jobs


def _job_keys(block: list[str]) -> dict[str, str]:
    keys: dict[str, str] = {}
    for line in block[1:]:
        if line.strip() and not line.lstrip().startswith("#") and _indent(line) == 4:
            match = re.match(r"^    ([A-Za-z0-9_-]+):(?:\s+(.*))?$", line)
            if match:
                keys[match.group(1)] = (match.group(2) or "").rstrip()
    return keys


def _nested_mapping(block: list[str], key: str, parent_indent: int = 4) -> dict[str, str]:
    result: dict[str, str] = {}
    active = False
    for line in block[1:]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if _indent(line) == parent_indent:
            active = bool(re.match(rf"^ {{{parent_indent}}}{re.escape(key)}:\s*$", line))
            continue
        if active and _indent(line) > parent_indent:
            match = re.match(r"^\s+([A-Za-z0-9_-]+):\s+(.*?)\s*$", line)
            if match:
                result[match.group(1)] = match.group(2)
        elif active:
            active = False
    return result


def _parse_step(lines: list[str], raw: list[str]) -> dict:
    keys: dict[str, str] = {}
    blocks: dict[str, str] = {}
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip() or line.lstrip().startswith("#"):
            i += 1
            continue
        match = re.match(r"^ {8}([A-Za-z0-9_-]+):(?:\s+(.*))?$", line)
        if _indent(line) == 8 and match:
            key = match.group(1)
            keys[key] = (match.group(2) or "").rstrip()
            nested: list[str] = []
            i += 1
            while i < len(lines) and (not lines[i].strip() or _indent(lines[i]) > 8):
                nested.append(lines[i])
                i += 1
            blocks[key] = "\n".join(nested)
            continue
        i += 1
    return {"raw": "\n".join(raw), "keys": keys, "blocks": blocks}


def _steps(block: list[str]) -> list[dict]:
    start = None
    for i, line in enumerate(block):
        if re.match(r"^    steps:\s*(?:#.*)?$", line):
            start = i + 1
            break
    if start is None:
        return []
    raw_steps: list[list[str]] = []
    current: list[str] | None = None
    for line in block[start:]:
        if not line.strip() or line.lstrip().startswith("#"):
            if current is not None:
                current.append(line)
            continue
        ind = _indent(line)
        if ind <= 4:
            break
        item = line.lstrip()
        if ind == 6 and (item.startswith("- ") or item == "-"):
            if current is not None:
                raw_steps.append(current)
            current = [line]
        elif current is not None:
            current.append(line)
    if current is not None:
        raw_steps.append(current)

    parsed: list[dict] = []
    for raw in raw_steps:
        first = raw[0].lstrip()
        remaining = first[1:].lstrip() if first.startswith("-") else first
        normalized = ["        " + remaining, *raw[1:]]
        parsed.append(_parse_step(normalized, raw))
    return parsed


def _run_text(step: dict) -> str | None:
    value = step["keys"].get("run")
    if value is None:
        return None
    if value in {"|", "|-", ">", ">-"}:
        return textwrap.dedent(step["blocks"].get("run", "")).strip("\n") + "\n"
    return value + "\n"


def _guard_terms(conditions: list[str | None]) -> list[str] | None:
    terms: list[str] = []
    for condition in conditions:
        if not condition:
            continue
        expression = condition.strip()
        if expression.startswith("${{") and expression.endswith("}}"):
            expression = expression[3:-2].strip()
        expression = re.sub(r"\s+", " ", expression)
        if "||" in expression:
            return None
        terms.extend(part.strip() for part in expression.split("&&"))
    return terms


class ReleaseWorkflowGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = WORKFLOW.read_text(encoding="utf-8")
        cls.lines = cls.text.splitlines()
        cls.jobs = _job_blocks(cls.lines)
        cls.job_keys = {name: _job_keys(block) for name, block in cls.jobs.items()}
        cls.job_steps = {name: _steps(block) for name, block in cls.jobs.items()}
        cls.all_steps = [
            (job, step)
            for job, steps in cls.job_steps.items()
            for step in steps
        ]

    def step(self, name: str) -> dict:
        for step in self.job_steps["candidate"]:
            if step["keys"].get("name") == name:
                return step
        self.fail(f"candidate step not found: {name}")

    def assert_tag_gate(self, source: str, conditions: list[str | None]) -> list[str]:
        terms = _guard_terms(conditions)
        self.assertIsNotNone(terms, f"{source} allows an OR alternative path")
        self.assertIn(
            "github.event_name == 'push'", terms,
            f"{source} does not require the push event",
        )
        self.assertIn(
            "github.ref_type == 'tag'", terms,
            f"{source} does not require a tag ref",
        )
        return terms

    def test_upload_artifact_of_real_release_inputs_is_tag_only(self):
        workflow_header = self.text.split("jobs:", 1)[0]
        self.assertRegex(workflow_header, r"(?m)^  pull_request:\s*$")
        self.assertRegex(workflow_header, r"(?m)^  workflow_dispatch:\s*$")
        self.assertIn('  push:\n    tags:\n      - "v*"', workflow_header)

        uploads = [
            (job, step) for job, step in self.all_steps
            if step["keys"].get("uses", "").startswith("actions/upload-artifact@")
        ]
        self.assertEqual(len(uploads), 1, "only the release staging step may upload artifacts")
        job, step = uploads[0]
        self.assertEqual(job, "candidate")
        self.assertEqual(step["keys"].get("name"), "Stage matched release inputs")
        self.assertEqual(step["keys"].get("uses"), "actions/upload-artifact@v4")

        terms = self.assert_tag_gate(
            "Stage matched release inputs",
            [self.job_keys[job].get("if"), step["keys"].get("if")],
        )
        release_ref = (
            "github.ref == format('refs/tags/v{0}', steps.source.outputs.version)"
        )
        self.assertIn(
            release_ref, terms,
            "upload must be tied to the tag for the verified release version",
        )

        with_block = step["blocks"].get("with", "")
        for path in (
            "${{ runner.temp }}/release-bundle/"
            "TSC-ModManager-${{ steps.source.outputs.version }}-windows-x64.zip",
            "${{ runner.temp }}/release-bundle/7z2606-src.tar.xz",
            "${{ runner.temp }}/release-bundle/RELEASE.json",
            "${{ runner.temp }}/release-bundle/MANIFEST.sha256",
            "${{ runner.temp }}/release-bundle/hub-image.tar",
        ):
            self.assertIn(path, with_block)
        self.assertIn("if-no-files-found: error", with_block)

    def test_non_tag_runs_keep_local_build_health_and_smoke_validation(self):
        self.assertFalse(self.job_keys["candidate"].get("if"))
        self.assertFalse(
            "if" in self.step("Check revision and build matching Windows x64 ZIP and source attachment")["keys"]
        )
        self.assertFalse("if" in self.step("Build candidate Hub image")["keys"])
        self.assertFalse("if" in self.step("Smoke test Hub image and disposable data volume")["keys"])

        source = _run_text(self.step(
            "Check revision and build matching Windows x64 ZIP and source attachment"
        ))
        for expected in (
            'if [[ "$GITHUB_EVENT_NAME" == push ]]; then',
            'test "$GITHUB_REF_TYPE" = tag',
            'test "$GITHUB_REF" = "refs/tags/v$version"',
            'test "$commit" = "$(git -C "$GITHUB_WORKSPACE" rev-parse "$GITHUB_REF^{commit}")"',
            "tools/prepare_7zip_bundle.py --stage-dir",
            "tools/make_release.py --check --expected-version",
            "tools/make_release.py --expected-version",
            "--windows-7zip-stage",
            'test -f "$bundle/TSC-ModManager-$version-windows-x64.zip"',
            'test -f "$bundle/7z2606-src.tar.xz"',
        ):
            self.assertIn(expected, source)

        build = _run_text(self.step("Build candidate Hub image"))
        self.assertIn("docker build", build)
        self.assertIn("hub/Dockerfile", build)

        smoke = _run_text(self.step("Smoke test Hub image and disposable data volume"))
        for expected in ("/healthz", "no-new-privileges:true", 'docker("restart"', "568 568"):
            self.assertIn(expected, smoke)

    def test_publish_and_image_save_remain_tag_gated_with_publish_only_packages_write(self):
        publication = self.jobs["publish"]
        self.assert_tag_gate("publish job", [self.job_keys["publish"].get("if")])
        self.assertEqual(self.job_keys["publish"].get("needs"), "candidate")
        permissions = _nested_mapping(publication, "permissions")
        self.assertEqual(permissions, {"contents": "read", "packages": "write"})
        self.assertEqual(_nested_mapping(self.jobs["candidate"], "permissions"), {})

        top_permissions = re.search(r"(?m)^permissions:\n((?:  [^\n]+\n)+)", self.text)
        self.assertIsNotNone(top_permissions)
        self.assertEqual(top_permissions.group(1).strip(), "contents: read")

        save = self.step("Save the tested image for the tag publish job")
        self.assert_tag_gate("Save the tested image", [save["keys"].get("if")])
        self.assertIn("hub-image.tar", _run_text(save))

    def test_run_blocks_pass_bash_syntax(self):
        if shutil.which("bash") is None:
            self.skipTest("bash is not available")
        checked = 0
        for job, step in self.all_steps:
            script = _run_text(step)
            if script is None:
                continue
            name = step["keys"].get("name") or step["keys"].get("uses") or "unnamed"
            result = subprocess.run(
                ["bash", "-n"], input=script, text=True, capture_output=True, check=False,
            )
            self.assertEqual(
                result.returncode, 0,
                f"{job} / {name}: {result.stderr}",
            )
            checked += 1
        self.assertGreaterEqual(checked, 7)

    def test_embedded_python_compiles(self):
        checked = 0
        for job, step in self.all_steps:
            script = _run_text(step)
            if script is None:
                continue
            name = step["keys"].get("name") or step["keys"].get("uses") or "unnamed"
            for match in re.finditer(
                r"python3\s+-\s+<<'PY'\n(.*?)\nPY(?:\n|$)", script, re.DOTALL
            ):
                compile(match.group(1), f"{job}/{name}: embedded Python", "exec")
                checked += 1
        self.assertGreaterEqual(checked, 1)


if __name__ == "__main__":
    unittest.main()
