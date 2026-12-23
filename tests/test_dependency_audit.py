"""Tests for the dependency audit (`doctor --audit`, skills/softure-doctor/scripts/dependency_audit.py).

    python3 -m unittest discover -s tests

Every dependency of an adopting app is audited for high or critical advisories, not only `@softure-ai/*`. The audit
runs `npm audit --audit-level=high --json` (`$SOFTURE_NPM` names a fake binary here), prints one
`FAIL dependency-advisory` line per vulnerable package with the fix, exits 1 on any, 0 on none, and 75 when it cannot
tell. It is not part of the default doctor run, whose result depends on the commit alone.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCTOR_SCRIPTS = os.path.join(ROOT, "skills", "softure-doctor", "scripts")
sys.path.insert(0, DOCTOR_SCRIPTS)
import dependency_audit  # noqa: E402

# An npm audit report (auditReportVersion 2) shaped like the advisory that sat unnoticed in an adopting app.
REPORT = {
    "auditReportVersion": 2,
    "vulnerabilities": {
        "astro": {
            "name": "astro", "severity": "critical", "isDirect": True, "range": "<=7.4.6",
            "via": [{"source": 1, "name": "astro", "title": "XSS and remote code execution",
                     "url": "https://github.com/advisories/GHSA-xxxx", "severity": "critical", "range": "<=7.4.6"}],
            "fixAvailable": {"name": "astro", "version": "7.4.13", "isSemVerMajor": False},
        },
        "undici": {
            "name": "undici", "severity": "high", "isDirect": False, "range": "<6.2.0",
            "via": [{"source": 2, "name": "undici", "title": "Header injection",
                     "url": "https://github.com/advisories/GHSA-yyyy", "severity": "high", "range": "<6.2.0"}],
            "fixAvailable": True,
        },
        "vite": {
            "name": "vite", "severity": "high", "isDirect": False, "range": "*", "via": ["esbuild"],
            "fixAvailable": {"name": "astro", "version": "8.0.0", "isSemVerMajor": True},
        },
        "esbuild": {
            "name": "esbuild", "severity": "moderate", "isDirect": False, "range": "<=0.24.2",
            "via": [{"title": "Dev server request forgery", "severity": "moderate"}], "fixAvailable": False,
        },
    },
    "metadata": {"vulnerabilities": {"info": 0, "low": 0, "moderate": 1, "high": 2, "critical": 1, "total": 4}},
}
CLEAN = {"auditReportVersion": 2, "vulnerabilities": {},
         "metadata": {"vulnerabilities": {"info": 0, "low": 1, "moderate": 2, "high": 0, "critical": 0, "total": 3}}}
FAKE_NPM = """#!/usr/bin/env python3
import os, sys
sys.stdout.write(open(os.environ["FAKE_NPM_REPORT"]).read())
sys.exit(int(os.environ.get("FAKE_NPM_EXIT", "1")))
"""


def project(tmp: str, *files: str) -> str:
    root = os.path.join(tmp, "app")
    os.makedirs(root)
    for name in ("package.json", *files):
        with open(os.path.join(root, name), "w", encoding="utf-8") as fh:
            fh.write("{}")
    return root


def doctor(root: str, tmp: str, report, *args: str, exit_code: int = 1) -> subprocess.CompletedProcess:
    npm = os.path.join(tmp, "npm")
    with open(npm, "w", encoding="utf-8") as fh:
        fh.write(FAKE_NPM)
    os.chmod(npm, 0o755)
    answer = os.path.join(tmp, "report.json")
    with open(answer, "w", encoding="utf-8") as fh:
        fh.write(report if isinstance(report, str) else json.dumps(report))
    return subprocess.run([sys.executable, os.path.join(DOCTOR_SCRIPTS, "doctor.py"), "--root", root, "--audit", *args],
                          env={**os.environ, "SOFTURE_NPM": npm, "FAKE_NPM_REPORT": answer,
                               "FAKE_NPM_EXIT": str(exit_code)},
                          capture_output=True, text=True)


class AdvisoriesTest(unittest.TestCase):
    def test_high_and_critical_advisories_of_any_package_are_listed_worst_first(self) -> None:
        found = dependency_audit.advisories(REPORT)
        self.assertEqual([(item["package"], item["severity"]) for item in found],
                         [("astro", "critical"), ("undici", "high"), ("vite", "high")])

    def test_moderate_and_low_are_never_listed(self) -> None:
        self.assertNotIn("esbuild", [item["package"] for item in dependency_audit.advisories(REPORT)])
        self.assertEqual(dependency_audit.advisories(CLEAN), [])

    def test_each_advisory_names_its_fix(self) -> None:
        fixes = {item["package"]: item["fix"] for item in dependency_audit.advisories(REPORT)}
        self.assertEqual(fixes["astro"], "bump astro to 7.4.13")
        self.assertIn("npm audit fix", fixes["undici"])
        self.assertEqual(fixes["vite"], "bump astro to 8.0.0 (a semver-major bump: read its release notes), "
                                        "which brings a fixed vite")

    def test_a_package_with_no_fix_says_so(self) -> None:
        report = {"vulnerabilities": {"left-pad": {"name": "left-pad", "severity": "high", "via": [],
                                                   "fixAvailable": False}}}
        self.assertIn("no fixed version is published yet", dependency_audit.advisories(report)[0]["fix"])

    def test_a_transitive_advisory_names_the_package_it_comes_through(self) -> None:
        vite = next(item for item in dependency_audit.advisories(REPORT) if item["package"] == "vite")
        self.assertEqual(vite["through"], ["esbuild"])
        self.assertIn("through esbuild", dependency_audit.line("package-lock.json", vite))


class AuditCommandTest(unittest.TestCase):
    def test_advisories_fail_with_one_line_each(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = doctor(project(tmp, "package-lock.json"), tmp, REPORT)
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("FAIL dependency-advisory package-lock.json: astro critical (<=7.4.6, direct): XSS and remote "
                      "code execution https://github.com/advisories/GHSA-xxxx; fix: bump astro to 7.4.13", out.stdout)
        self.assertEqual(out.stdout.count("FAIL dependency-advisory"), 3)
        self.assertIn("each is a Critical finding until it is bumped", out.stdout)

    def test_no_high_advisory_passes_and_counts_the_rest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = doctor(project(tmp, "package-lock.json"), tmp, CLEAN, exit_code=0)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("no high or critical advisory in package-lock.json (2 moderate, 1 low below the bar)", out.stdout)

    def test_json_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = doctor(project(tmp, "package-lock.json"), tmp, REPORT, "--json")
        report = json.loads(out.stdout)
        self.assertEqual(out.returncode, 1)
        self.assertEqual(report["code"], "dependency-advisory")
        self.assertEqual(report["counts"]["critical"], 1)
        self.assertEqual(len(report["advisories"]), 3)

    def test_unknown_without_an_npm_lockfile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = doctor(project(tmp), tmp, REPORT)
        self.assertEqual(out.returncode, 75)
        self.assertIn("UNKNOWN dependency-advisory: no package-lock.json", out.stdout)

    def test_another_package_managers_lockfile_names_its_own_audit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = doctor(project(tmp, "pnpm-lock.yaml"), tmp, REPORT)
        self.assertEqual(out.returncode, 75)
        self.assertIn("run `pnpm audit --audit-level high` instead", out.stdout)

    def test_unknown_when_npm_cannot_reach_the_registry(self) -> None:
        error = {"error": {"code": "ENOTFOUND", "summary": "request to registry failed"}}
        with tempfile.TemporaryDirectory() as tmp:
            out = doctor(project(tmp, "package-lock.json"), tmp, error)
        self.assertEqual(out.returncode, 75)
        self.assertIn("npm audit failed: request to registry failed", out.stdout)

    def test_unknown_when_npm_prints_no_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = doctor(project(tmp, "package-lock.json"), tmp, "npm ERR! something broke")
        self.assertEqual(out.returncode, 75)
        self.assertIn("without a JSON report", out.stdout)

    def test_the_default_run_never_asks_the_registry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = project(tmp, "package-lock.json")
            os.makedirs(os.path.join(root, "context"))
            npm = os.path.join(tmp, "npm")
            with open(npm, "w", encoding="utf-8") as fh:
                fh.write("#!/bin/sh\ntouch \"$MARKER\"\nexit 1\n")
            os.chmod(npm, 0o755)
            marker = os.path.join(tmp, "called")
            subprocess.run([sys.executable, os.path.join(DOCTOR_SCRIPTS, "doctor.py"), "--root", root],
                           env={**os.environ, "SOFTURE_NPM": npm, "MARKER": marker}, capture_output=True, text=True)
            self.assertFalse(os.path.exists(marker))

    def test_audit_is_its_own_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = doctor(project(tmp, "package-lock.json"), tmp, REPORT, "--sweep")
        self.assertEqual(out.returncode, 2)


class InstructionsTest(unittest.TestCase):
    def read(self, rel: str) -> str:
        with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
            return fh.read()

    def test_package_updates_audit_every_dependency_and_bump_what_it_finds(self) -> None:
        routine = self.read("routines/package-updates.md")
        self.assertIn("### 3. Audit every dependency", routine)
        self.assertIn("npx --no softure-skills doctor --audit", routine)
        self.assertIn("bump the affected package to the lowest fixed version", routine)
        self.assertIn("file a follow-up issue in the project's repository", routine)
        self.assertIn("Advisories: ", routine[routine.index("### 8. Report"):])

    def test_code_review_grades_every_high_advisory_critical(self) -> None:
        review = self.read("skills/softure-code-review/SKILL.md")
        self.assertIn("**Dependencies**", review)
        self.assertIn("npx --no softure-skills doctor --audit", review)
        self.assertIn("at `high` or `critical` is a **Critical** finding", review)

    def test_workflow_and_doctor_skill_document_the_audit(self) -> None:
        self.assertIn("**Dependency advisories.** `npx --no softure-skills doctor --audit`", self.read("WORKFLOW.md"))
        self.assertIn("doctor.py --audit [--json]", self.read("skills/softure-doctor/SKILL.md"))


if __name__ == "__main__":
    unittest.main()
