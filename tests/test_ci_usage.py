"""Tests for the weekly CI usage report (skills/softure-doctor/scripts/ci_usage.py, issue #167), the installer's
`ci-usage` workflow and the doctor's `ci-usage-missing` note.

    python3 -m unittest discover -s tests

The report reads workflow runs and their jobs through the forge (a fake API here), adds up job minutes per workflow,
job and runner for the last 7 days and the month so far, estimates the cost, names the likely causes of the top
consumers, and raises a finding above the `ciUsage` threshold of context/workflow.json.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "skills", "softure-doctor", "scripts")
sys.dont_write_bytecode = True
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ci_usage  # noqa: E402
from test_ci_config import Tree  # noqa: E402

NOW = datetime(2027, 1, 9, 12, 0, tzinfo=timezone.utc)
REPO = "acme/app"

CHECKS = """name: checks
on:
  pull_request:
  push:
    branches: [main]
jobs:
  checks:
    runs-on: ubuntu-latest
    steps:
      - run: npm ci
"""
CHEAP = """name: checks
on:
  pull_request:
    paths-ignore: ["context/**", "**/*.md"]
concurrency:
  group: checks-${{ github.ref }}
  cancel-in-progress: true
jobs:
  checks:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/setup-node@v4
        with:
          cache: npm
      - run: npm ci
"""
NIGHTLY = """name: e2e
on:
  schedule:
    - cron: "*/30 * * * *"
jobs:
  e2e:
    runs-on: ubuntu-latest-8-cores
    steps:
      - run: echo e2e
"""


def run(run_id: int, day: str, path: str = ".github/workflows/checks.yml", name: str = "checks",
        event: str = "pull_request", actor: str = "dev", branch: str = "feature") -> dict:
    return {"id": run_id, "name": name, "path": path, "event": event, "status": "completed",
            "actor": {"login": actor}, "head_branch": branch, "run_attempt": 1,
            "created_at": f"{day}T10:00:00Z", "run_started_at": f"{day}T10:00:00Z", "updated_at": f"{day}T10:20:00Z"}


def job(name: str, day: str, minutes: float, labels=("ubuntu-latest",), attempt: int = 1,
        group: str = "GitHub Actions") -> dict:
    start = datetime.fromisoformat(f"{day}T10:00:00+00:00")
    end = start + timedelta(seconds=int(minutes * 60))
    return {"name": name, "status": "completed", "labels": list(labels), "runner_group_name": group,
            "runner_name": "GitHub Actions 3", "run_attempt": attempt,
            "started_at": f"{day}T10:00:00Z", "completed_at": end.strftime("%Y-%m-%dT%H:%M:%SZ")}


class FakeApi:
    """The forge as a dict of runs (id -> run, jobs); records every write."""

    def __init__(self, runs: list[tuple[dict, list[dict]]], private: bool = True, remaining: int = 5000,
                 issues: list[dict] | None = None):
        self.runs = runs
        self.private = private
        self.remaining = remaining
        self.issues = issues or []
        self.requests = 0
        self.sent: list[tuple[str, str, dict]] = []

    def get(self, path: str):
        self.requests += 1
        if path == f"repos/{REPO}":
            return {"private": self.private}
        if path == "rate_limit":
            return {"resources": {"core": {"remaining": self.remaining}}}
        if path.startswith(f"repos/{REPO}/actions/runs?"):
            day = path.split("created=")[1].split("&")[0]
            return {"workflow_runs": [item for item, _ in self.runs if item["created_at"].startswith(day)]}
        if "/jobs?" in path:
            run_id = int(path.split("/runs/")[1].split("/")[0])
            return {"jobs": next(jobs for item, jobs in self.runs if item["id"] == run_id)}
        if path.startswith(f"repos/{REPO}/issues?"):
            return self.issues
        raise AssertionError(path)

    def send(self, method: str, path: str, body: dict):
        self.requests += 1
        self.sent.append((method, path, body))
        return {"number": 99}


class Project:
    def __init__(self, workflows: dict[str, str], ci_usage_config: dict | None = None):
        self.root = tempfile.mkdtemp(prefix="ci-usage-")
        os.makedirs(os.path.join(self.root, "context"))
        with open(os.path.join(self.root, "context", "workflow.json"), "w", encoding="utf-8") as fh:
            json.dump({"mainBranch": "main", **({"ciUsage": ci_usage_config} if ci_usage_config is not None else {})}, fh)
        for name, text in workflows.items():
            target = os.path.join(self.root, ".github", "workflows", name)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "w", encoding="utf-8") as fh:
                fh.write(text)

    def report(self, api: FakeApi, max_requests: int = 600) -> dict:
        config = ci_usage.config_of(self.root)
        collected = ci_usage.collect(api, REPO, NOW, max_requests, config.get("rates") or {})
        return ci_usage.analyse(collected, NOW, self.root, config)

    def cleanup(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)


class RunnerTest(unittest.TestCase):
    def test_runner_kinds_and_sizes(self) -> None:
        hosted = ci_usage.runner_of(["ubuntu-latest"], "GitHub Actions", "GitHub Actions 2")
        self.assertEqual((hosted["kind"], hosted["os"], hosted["cores"]), ("hosted", "linux", 2))
        large = ci_usage.runner_of(["ubuntu-latest-8-cores"], "GitHub Actions", "GitHub Actions 9")
        self.assertEqual(large["cores"], 8)
        slim = ci_usage.runner_of(["ubuntu-slim"], "GitHub Actions", "GitHub Actions 1")
        self.assertEqual(slim["cores"], 1)
        third = ci_usage.runner_of(["blacksmith-4vcpu-ubuntu-2404"], "blacksmith", "bs-1")
        self.assertEqual((third["kind"], third["cores"]), ("third-party", 4))
        own = ci_usage.runner_of(["self-hosted", "linux"], "Default", "box-1")
        self.assertEqual(own["kind"], "self-hosted")

    def test_rates(self) -> None:
        standard = ci_usage.runner_of(["ubuntu-latest"], "GitHub Actions", "GitHub Actions 2")
        self.assertEqual(ci_usage.rate_of(standard, {}, private=True), 0.006)
        self.assertEqual(ci_usage.rate_of(standard, {}, private=False), 0.0)
        large = ci_usage.runner_of(["ubuntu-latest-8-cores"], "GitHub Actions", "GitHub Actions 9")
        self.assertEqual(ci_usage.rate_of(large, {}, private=False), 0.022)
        windows = ci_usage.runner_of(["windows-latest"], "GitHub Actions", "GitHub Actions 4")
        self.assertEqual(ci_usage.rate_of(windows, {}, private=True), 0.010)
        third = ci_usage.runner_of(["blacksmith-4vcpu-ubuntu-2404"], "blacksmith", "bs-1")
        self.assertIsNone(ci_usage.rate_of(third, {}, private=True))
        self.assertEqual(ci_usage.rate_of(third, {"blacksmith-4vcpu-ubuntu-2404": 0.008}, private=True), 0.008)

    def test_minutes_round_up_per_job(self) -> None:
        self.assertEqual(ci_usage.billed_minutes("2027-01-01T10:00:00Z", "2027-01-01T10:00:01Z"), 1)
        self.assertEqual(ci_usage.billed_minutes("2027-01-01T10:00:00Z", "2027-01-01T10:02:00Z"), 2)
        self.assertEqual(ci_usage.billed_minutes("2027-01-01T10:00:00Z", "2027-01-01T10:00:00Z"), 0)
        self.assertEqual(ci_usage.billed_minutes(None, "2027-01-01T10:00:00Z"), 0)

    def test_cron_frequency(self) -> None:
        self.assertEqual(ci_usage.cron_per_day("*/15 * * * *"), 96)
        self.assertEqual(ci_usage.cron_per_day("0 */6 * * *"), 4)
        self.assertEqual(ci_usage.cron_per_day("17 6 * * *"), 1)
        self.assertLess(ci_usage.cron_per_day("17 6 * * 1"), 1)


class ReportTest(unittest.TestCase):
    def setUp(self) -> None:
        self.project: Project | None = None

    def tearDown(self) -> None:
        if self.project:
            self.project.cleanup()

    def make(self, workflows: dict[str, str], config: dict | None = None) -> Project:
        self.project = Project(workflows, config)
        return self.project

    def test_windows_totals_and_cost(self) -> None:
        project = self.make({"checks.yml": CHECKS})
        api = FakeApi([
            (run(1, "2027-01-08"), [job("checks", "2027-01-08", 10), job("e2e", "2027-01-08", 4.5)]),
            (run(2, "2027-01-03"), [job("checks", "2027-01-03", 3)]),
            (run(3, "2027-01-01"), [job("checks", "2027-01-01", 7)]),  # this month, before the last 7 days
            (run(4, "2026-12-20"), [job("checks", "2026-12-20", 50)]),  # outside both windows
        ])
        report = project.report(api)
        self.assertEqual(report["week"]["minutes"], 10 + 5 + 3)
        self.assertEqual(report["month"]["minutes"], 10 + 5 + 3 + 7)
        self.assertEqual(report["month"]["runs"], 3)
        self.assertAlmostEqual(report["month"]["cost"], 25 * 0.006, places=2)
        self.assertEqual(report["pace"]["minutes"], round(18 * 31 / 7))
        self.assertEqual(report["jobs"]["month"][0], {"job": "checks / checks", "minutes": 20, "runs": 3,
                                                      "cost": 0.12, "unpriced_minutes": 0})
        self.assertEqual(report["findings"], [])
        markdown = ci_usage.render(report, REPO)
        self.assertIn("| Month so far | 25 | 3 | $0.15 |", markdown)
        self.assertIn("hosted 2-core linux x64 (ubuntu-latest)", markdown)

    def test_threshold_on_the_month_and_on_the_pace(self) -> None:
        project = self.make({"checks.yml": CHECKS}, {"monthMinutes": 100})
        over = FakeApi([(run(1, "2027-01-08"), [job("checks", "2027-01-08", 120)])])
        self.assertIn("120 job minutes this month, over the threshold of 100", project.report(over)["findings"][0])
        pace = FakeApi([(run(1, "2027-01-08"), [job("checks", "2027-01-08", 40)])])
        self.assertIn("the last 7 days run at 177 job minutes a month", project.report(pace)["findings"][0])
        quiet = FakeApi([(run(1, "2027-01-08"), [job("checks", "2027-01-08", 10)])])
        self.assertEqual(project.report(quiet)["findings"], [])

    def test_threshold_off_and_cost_threshold(self) -> None:
        project = self.make({"checks.yml": CHECKS}, {"monthMinutes": None, "monthCost": 1})
        api = FakeApi([(run(1, "2027-01-08"), [job("checks", "2027-01-08", 200)])])
        findings = project.report(api)["findings"]
        self.assertEqual(len(findings), 1)
        self.assertIn("$1.20 estimated this month", findings[0])

    def test_causes_of_a_costly_workflow(self) -> None:
        project = self.make({"checks.yml": CHECKS, "e2e.yml": NIGHTLY})
        api = FakeApi([
            (run(1, "2027-01-08", actor="dependabot[bot]", branch="dependabot/npm/x"),
             [job("checks", "2027-01-08", 20)]),
            (run(2, "2027-01-07"), [job("checks", "2027-01-07", 10), job("checks", "2027-01-07", 10, attempt=2)]),
            (run(3, "2027-01-06", path=".github/workflows/e2e.yml", name="e2e", event="schedule"),
             [job("e2e", "2027-01-06", 5, labels=("ubuntu-latest-8-cores",))]),
        ])
        consumers = {item["workflow"]: item for item in project.report(api)["consumers"]}
        checks = "\n".join(consumers["checks"]["causes"])
        self.assertIn("dependency-bump pull requests: 20 min (50%)", checks)
        self.assertIn("re-runs: 10 min (25%)", checks)
        self.assertIn("no `concurrency` with `cancel-in-progress`", checks)
        self.assertIn("no dependency cache", checks)
        self.assertIn("`context/`-only and docs-only changes", checks)
        e2e = "\n".join(consumers["e2e"]["causes"])
        self.assertIn("larger runners: 5 min on more than 2 cores", e2e)
        self.assertIn("frequent schedule: about 48 runs a day", e2e)

    def test_cost_defaults_leave_no_static_cause(self) -> None:
        project = self.make({"checks.yml": CHEAP})
        api = FakeApi([(run(1, "2027-01-08"), [job("checks", "2027-01-08", 5)])])
        self.assertEqual(project.report(api)["consumers"][0]["causes"], [])

    def test_budget_estimates_the_oldest_runs(self) -> None:
        project = self.make({"checks.yml": CHECKS})
        api = FakeApi([
            (run(1, "2027-01-08"), [job("checks", "2027-01-08", 3)]),
            (run(2, "2027-01-02"), [job("checks", "2027-01-02", 3)]),
        ])
        # repos/<repo>, rate_limit and one runs query per day (Jan 9 back to Jan 1) come first: 11 requests.
        report = project.report(api, max_requests=1)
        self.assertEqual(report["estimated_runs"], 1)
        self.assertEqual(report["month"]["minutes"], 3 + 20)
        self.assertEqual(report["month"]["unpriced_minutes"], 20)
        self.assertIn("1 older runs were past the API budget", ci_usage.render(report, REPO))

    def test_rate_limit_caps_the_budget(self) -> None:
        project = self.make({"checks.yml": CHECKS})
        api = FakeApi([(run(1, "2027-01-08"), [job("checks", "2027-01-08", 3)])], remaining=50)
        self.assertEqual(project.report(api)["estimated_runs"], 1)


class IssueTest(unittest.TestCase):
    REPORT = {"findings": ["120 job minutes this month, over the threshold of 100"]}

    def test_opens_then_comments_then_closes(self) -> None:
        api = FakeApi([])
        self.assertEqual(ci_usage.sync_issue(api, REPO, self.REPORT, "report"), "opened #99")
        self.assertEqual(api.sent[0][:2], ("POST", f"repos/{REPO}/issues"))
        self.assertEqual(api.sent[0][2]["title"], ci_usage.ISSUE_TITLE)
        open_issue = [{"number": 7, "title": ci_usage.ISSUE_TITLE}]
        api = FakeApi([], issues=open_issue)
        self.assertEqual(ci_usage.sync_issue(api, REPO, self.REPORT, "report"), "commented on #7")
        api = FakeApi([], issues=open_issue)
        self.assertEqual(ci_usage.sync_issue(api, REPO, {"findings": []}, "report"), "closed #7")
        self.assertEqual(api.sent[-1], ("PATCH", f"repos/{REPO}/issues/7", {"state": "closed", "state_reason": "completed"}))
        self.assertEqual(ci_usage.sync_issue(FakeApi([]), REPO, {"findings": []}, "report"), "")


USAGE_WORKFLOW = """name: ci-usage
on:
  schedule:
    - cron: "17 6 * * 1"
jobs:
  ci-usage:
    runs-on: ubuntu-latest
    steps:
      - run: npx --yes --ignore-scripts --package @softure-ai/skills@0.59.0 softure-skills ci-usage --issue
"""


class InstallerAndDoctorTest(unittest.TestCase):
    def tree(self, workflows: dict[str, str]) -> Tree:
        tree = Tree(workflows)
        self.addCleanup(tree.cleanup)
        return tree

    def test_installer_prints_the_workflow_until_one_runs_the_report(self) -> None:
        out = self.tree({"ci.yml": CHECKS}).install()
        self.assertIn("CI usage: add this workflow under .github/workflows/", out)
        self.assertIn("name: ci-usage", out)
        self.assertIn("  actions: read", out)
        self.assertIn("  issues: write", out)
        self.assertRegex(out, r"npx --yes --ignore-scripts --package @softure-ai/skills@\d+\.\d+\.\d+ softure-skills "
                              r"ci-usage --issue")
        self.assertNotIn("CI usage: add", self.tree({"ci.yml": CHECKS, "usage.yml": USAGE_WORKFLOW}).install())
        self.assertNotIn("CI usage: add", self.tree({}).install())

    def test_doctor_notes_a_missing_report(self) -> None:
        code, report = self.tree({"ci.yml": CHECKS}).doctor()
        self.assertIn("ci-usage-missing", [note["code"] for note in report["notes"]])
        self.assertNotIn("ci-usage-missing", [failure["code"] for failure in report["failures"]])
        _, report = self.tree({"ci.yml": CHECKS, "usage.yml": USAGE_WORKFLOW}).doctor()
        self.assertNotIn("ci-usage-missing", [note["code"] for note in report["notes"]])


if __name__ == "__main__":
    unittest.main()
