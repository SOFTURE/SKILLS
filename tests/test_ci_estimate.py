"""Tests for a roadmap's CI estimate (skills/softure-doctor/scripts/ci_estimate.py, issue #168): the estimate from past
items, the actual after the merges, the check against the estimate, state.json and the doctor's note.

    python3 -m unittest discover -s tests

An item's minutes are the jobs of its pull request's branch runs while it was open plus the runs on its merge commit.
The estimate reads recorded `## CI cost` tables first and measures archived items from their `## Summary` merge SHAs
while it has fewer than 8 samples.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "skills", "softure-doctor", "scripts")
sys.dont_write_bytecode = True
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ci_estimate  # noqa: E402
import context_state  # noqa: E402
from test_ci_config import Tree  # noqa: E402

REPO = "acme/app"
TODAY = "2027-01-02"


def job(minutes: int, labels=("ubuntu-latest",)) -> dict:
    start = datetime.fromisoformat("2026-12-01T10:00:00+00:00")
    end = start + timedelta(minutes=minutes)
    return {"status": "completed", "labels": list(labels), "runner_group_name": "GitHub Actions",
            "runner_name": "GitHub Actions 1", "started_at": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "completed_at": end.strftime("%Y-%m-%dT%H:%M:%SZ")}


class FakeApi:
    """Merged items by merge SHA: {sha: (branch minutes, merge-commit minutes)}; release runs by commit."""

    def __init__(self, items: dict[str, tuple[int, int]], releases: list[int] | None = None, remaining: int = 5000):
        self.items = items
        self.releases = releases or []
        self.remaining = remaining
        self.requests = 0
        self.jobs: dict[int, list[dict]] = {}
        self.next_id = 1

    def _run(self, minutes: int, created: str = "2026-12-01T12:00:00Z", sha: str = "x") -> dict:
        run_id = self.next_id
        self.next_id += 1
        self.jobs[run_id] = [job(minutes)]
        return {"id": run_id, "created_at": created, "head_sha": sha, "status": "completed"}

    def get(self, path: str):
        self.requests += 1
        if path == f"repos/{REPO}":
            return {"private": True}
        if path == "rate_limit":
            return {"resources": {"core": {"remaining": self.remaining}}}
        if "/commits/" in path and path.endswith("/pulls"):
            sha = path.split("/commits/")[1].split("/")[0]
            if sha not in self.items:
                return []
            return [{"number": 10, "merged_at": "2026-12-02T10:00:00Z", "created_at": "2026-12-01T09:00:00Z",
                     "head": {"ref": f"item-{sha}"}}]
        if "actions/runs?head_sha=" in path:
            sha = path.split("head_sha=")[1].split("&")[0]
            return {"workflow_runs": [self._run(self.items[sha][1], sha=sha)] if sha in self.items else []}
        if "actions/runs?branch=" in path:
            sha = path.split("branch=item-")[1].split("&")[0]
            inside = self._run(self.items[sha][0])
            outside = self._run(500, created="2026-11-01T12:00:00Z")  # an older run of a reused branch name
            return {"workflow_runs": [inside, outside]}
        if path.startswith(f"repos/{REPO}/actions/workflows?"):
            return {"workflows": [{"id": 1, "name": "release", "path": ".github/workflows/release.yml"},
                                  {"id": 2, "name": "checks", "path": ".github/workflows/checks.yml"}]}
        if path.startswith(f"repos/{REPO}/actions/workflows/1/runs"):
            return {"workflow_runs": [self._run(minutes, sha=f"r{k}") for k, minutes in enumerate(self.releases)]}
        if "/jobs?" in path:
            return {"jobs": self.jobs[int(path.split("/runs/")[1].split("/")[0])]}
        raise AssertionError(path)


ARCHIVED = """---
project: "Shop"
roadmap: first
status: done
updated: 2026-12-10
---

# Roadmap first: the shop

## At a glance

| ID | Change | Outcome | Depends on | Mode | Status |
| --- | --- | --- | --- | --- | --- |
{rows}

## Summary

| ID | Item | What changed | Merge |
| --- | --- | --- | --- |
{summary}
"""

QUEUED = """---
project: "Shop"
roadmap: payments
version: 1
status: waiting
trigger: "the owner opens a provider account"
updated: 2027-01-01
---

# Roadmap payments: deposits

> Run-wide orders, read by orchestrators (not parsed):
> - Release: at the end

## At a glance

| ID | Change | Outcome | Depends on | Mode | Status |
| --- | --- | --- | --- | --- | --- |
| **PY-1** | `deposit` | a deposit | — | autonomous | ready |
| **PY-2** | `refund` | a refund | PY-1 | autonomous | ready |
| **PY-3** | `old` | gone | — | autonomous | dropped (not needed) |

## Items

### PY-1: Deposit
- **Change ID:** `deposit`
- **Status:** ready
- **Touches (estimate):** checkout
- **Risk:** low

### PY-2: Refund
- **Change ID:** `refund`
- **Status:** ready
- **Size:** M
- **CI estimate:** 1 min (1-1)
- **Risk:** low
"""


def archived(shas: list[str], prefix: str = "AA") -> str:
    rows = "\n".join(f"| **{prefix}-{k}** | `c{k}` | x | — | autonomous | done |" for k, _ in enumerate(shas, 1))
    summary = "\n".join(f"| {prefix}-{k} | Item | x | {sha} |" for k, sha in enumerate(shas, 1))
    return ARCHIVED.format(rows=rows, summary=summary)


class Project:
    def __init__(self, files: dict[str, str]):
        self.root = tempfile.mkdtemp(prefix="ci-estimate-")
        for path, text in files.items():
            full = os.path.join(self.root, path)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as handle:
                handle.write(text)

    def read(self, path: str) -> str:
        with open(os.path.join(self.root, path), encoding="utf-8") as handle:
            return handle.read()

    def cleanup(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)


QUEUED_PATH = "context/foundation/roadmaps/roadmap-payments.md"
ARCHIVE_PATH = "context/foundation/archive/2026-12-10-roadmap.md"
SHAS = ["aaaaaa1", "aaaaaa2", "aaaaaa3", "aaaaaa4"]


class EstimateTest(unittest.TestCase):
    def project(self, files: dict[str, str]) -> Project:
        project = Project(files)
        self.addCleanup(project.cleanup)
        return project

    def meter(self, api: FakeApi, budget: int = 600) -> ci_estimate.Meter:
        return ci_estimate.Meter(api, REPO, {}, budget)

    def test_estimate_from_measured_archived_items_and_a_release(self) -> None:
        project = self.project({QUEUED_PATH: QUEUED, ARCHIVE_PATH: archived(SHAS)})
        api = FakeApi({"aaaaaa1": (20, 5), "aaaaaa2": (40, 5), "aaaaaa3": (60, 5), "aaaaaa4": (80, 5)},
                      releases=[6, 10])
        past = ci_estimate.history(project.root, self.meter(api), exclude=QUEUED_PATH)
        self.assertEqual(sorted(sample["minutes"] for sample in past["items"]), [25, 45, 65, 85])
        result = ci_estimate.estimate(2, True, past, TODAY)
        # Per item: median 55, 25th-75th percentile 40-70; two items plus one release (median 8).
        self.assertEqual(result["per_item"], {"median": 55, "low": 40, "high": 70, "cost": 0.33})
        self.assertEqual(result["minutes"], [2 * 40 + 8, 2 * 70 + 8])
        self.assertTrue(result["text"].startswith("88-148 min; $0.53-0.89; 2 items x median 55 min (40-70) from 4 "
                                                  "merged items, 1 release x 8 min; 2027-01-02"), result["text"])

    def test_write_puts_the_estimate_into_the_frontmatter_and_the_open_items(self) -> None:
        project = self.project({QUEUED_PATH: QUEUED, ARCHIVE_PATH: archived(SHAS)})
        api = FakeApi({sha: (10, 0) for sha in SHAS})
        code = ci_estimate.main_with(project.root, api, ["--repo", REPO, "--roadmap", QUEUED_PATH, "--write"])
        self.assertEqual(code, 0)
        text = project.read(QUEUED_PATH)
        meta = context_state.frontmatter(text)
        self.assertTrue(meta["ci_estimate"].startswith("20-20 min; $0.12-0.12; 2 items x median 10 min (10-10) from 4"),
                        meta["ci_estimate"])
        self.assertIn("- **Touches (estimate):** checkout\n- **CI estimate:** 10 min (10-10), $0.06\n- **Risk:**", text)
        self.assertIn("- **Size:** M\n- **CI estimate:** 10 min (10-10), $0.06\n- **Risk:**", text)
        self.assertEqual(text.count("**CI estimate:**"), 2)
        self.assertEqual(meta["trigger"], "the owner opens a provider account")

    def test_no_history_is_an_unknown_estimate(self) -> None:
        result = ci_estimate.estimate(3, False, {"items": [], "releases": [], "measured": 0}, TODAY)
        self.assertEqual(result["text"], "unknown; no merged item measured yet; 2027-01-02")
        self.assertEqual(ci_estimate.item_line(result["per_item"]),
                         "- **CI estimate:** unknown (no merged item measured yet)")

    def test_actual_is_recorded_and_read_back_without_the_api(self) -> None:
        project = self.project({ARCHIVE_PATH: archived(SHAS[:2])})
        api = FakeApi({"aaaaaa1": (30, 2), "aaaaaa2": (50, 2)})
        text = project.read(ARCHIVE_PATH)
        result = ci_estimate.actual(project.root, text, self.meter(api))
        self.assertEqual((result["minutes"], result["measured"], result["unmeasured"]), (84, 2, []))
        written = ci_estimate.write_actual(text, result, TODAY)
        self.assertIn('ci_actual: "84 min; $0.50; 2 items measured; 2027-01-02"', written)
        self.assertIn("| **AA-1** | `c1` | 32 | $0.19 | aaaaaa1 |", written)
        self.assertEqual(ci_estimate.write_actual(written, result, TODAY).count("## CI cost"), 1)
        with open(os.path.join(project.root, ARCHIVE_PATH), "w", encoding="utf-8") as handle:
            handle.write(written)
        quiet = FakeApi({})
        past = ci_estimate.history(project.root, None)
        self.assertEqual([sample["minutes"] for sample in past["items"]], [32, 52])
        self.assertEqual(quiet.requests, 0)

    def test_branch_runs_outside_the_pull_request_are_left_out(self) -> None:
        api = FakeApi({"aaaaaa1": (30, 2)})
        self.assertEqual(self.meter(api).item("aaaaaa1")["minutes"], 32)

    def test_budget_stops_the_measuring(self) -> None:
        project = self.project({ARCHIVE_PATH: archived(SHAS)})
        api = FakeApi({sha: (10, 0) for sha in SHAS}, remaining=105)
        past = ci_estimate.history(project.root, self.meter(api))
        self.assertLess(len(past["items"]), 4)

    def test_check_passes_within_the_margin_and_fails_past_it(self) -> None:
        text = "---\nroadmap: shop\nci_estimate: \"100-200 min; $1-2; x\"\n---\n"
        within = {"minutes": 250, "measured": 3, "cost": 1.5, "unmeasured": [], "items": []}
        self.assertEqual(ci_estimate.check(text, within, 0.25), [])
        over = {**within, "minutes": 251}
        self.assertEqual(ci_estimate.check(text, over, 0.25),
                         ["roadmap shop used 251 job minutes on 3 merged items, over its estimate of 100-200 min by "
                          "more than 25%"])
        self.assertEqual(ci_estimate.check("---\nroadmap: shop\n---\n", over, 0.25), [])


class StateAndDoctorTest(unittest.TestCase):
    def test_state_carries_the_estimate_only_when_the_roadmap_has_one(self) -> None:
        self.assertIsNone(context_state.parse_ci_estimate(None))
        self.assertEqual(context_state.parse_ci_estimate("88-148 min; $0.53-0.89; basis"),
                         {"minutes": [88, 148], "cost": [0.53, 0.89], "text": "88-148 min; $0.53-0.89; basis"})
        tree = Tree({})
        self.addCleanup(tree.cleanup)
        queued = os.path.join(tree.root, QUEUED_PATH)
        with open(queued, encoding="utf-8") as handle:
            text = handle.read()
        reader = context_state.FsReader(tree.root)
        entry = context_state.build_state(reader)["queued"][0]
        self.assertNotIn("ci_estimate", entry)
        with open(queued, "w", encoding="utf-8") as handle:
            handle.write(text.replace("updated: 2026-10-15\n", "updated: 2026-10-15\nci_estimate: \"10-20 min; $0.06-0.12; x\"\n"))
        entry = context_state.build_state(context_state.FsReader(tree.root))["queued"][0]
        self.assertEqual(entry["ci_estimate"]["minutes"], [10, 20])

    def test_doctor_notes_a_queued_roadmap_without_an_estimate(self) -> None:
        tree = Tree({})
        self.addCleanup(tree.cleanup)
        _, report = tree.doctor()
        notes = [(note["code"], note["path"]) for note in report["notes"]]
        self.assertIn(("roadmap-ci-estimate-missing", QUEUED_PATH), notes)
        queued = os.path.join(tree.root, QUEUED_PATH)
        with open(queued, encoding="utf-8") as handle:
            text = handle.read()
        with open(queued, "w", encoding="utf-8") as handle:
            handle.write(text.replace("updated: 2026-10-15\n", "updated: 2026-10-15\nci_estimate: \"unknown; x\"\n"))
        _, report = tree.doctor()
        self.assertNotIn("roadmap-ci-estimate-missing", [note["code"] for note in report["notes"]])
        # The estimate is part of state.json, so the committed state is stale until it is regenerated.
        self.assertEqual([failure["code"] for failure in report["failures"]], ["state-stale"])


if __name__ == "__main__":
    unittest.main()
