"""Owner steps after a release, merged duplicates and the release as status (issue #137); a wrapped start
condition of a queued roadmap (issue #138); reports switched off in autonomous mode (issue #136).

    python3 -m unittest discover -s tests

- Owner steps of several items that ask the same action are one entry listing the items, when `wt-roadmap.py done`
  writes them and by `doctor --fix`; the doctor fails `owner-step-duplicate` on duplicates.
- An `owner step (after release):` waits under `owner_queue_pending` until a release carries its items, and
  `wt-roadmap.py released` leaves it open (the release makes it the owner's to take).
- Rows merged and waiting for a release are `release_pending`, never an `owner_queue` entry.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(ROOT, "tests"))
from test_doctor import Project, SCHEMA, validate  # noqa: E402
import context_state  # noqa: E402

sys.path.insert(0, os.path.join(ROOT, "skills", "softure-worktree", "scripts"))
import wt_release  # noqa: E402

sys.path.insert(0, os.path.join(ROOT, "scripts"))
import portfolio  # noqa: E402

ROADMAP = """---
project: "Example clinic"
roadmap: connector
version: 1
status: ready
updated: 2026-12-01
---

# Roadmap connector: new tools

## At a glance

| ID | Change | Outcome | Depends on | Mode | Status |
| --- | --- | --- | --- | --- | --- |
| **XX-446** | `tool-a` | tool a | — | autonomous | {a} |
| **XX-447** | `tool-b` | tool b | — | autonomous | {b} |
| **XX-448** | `tool-c` | tool c | — | autonomous | {c} |

## Owner decisions and checks
{owner}
"""

DUPLICATES = """- [ ] **XX-446**: owner step: refresh the connector's tools in Claude. archive/2026-12-01-tool-a/change.md
- [ ] **XX-447**: owner step: Refresh the connector's tools in Claude.  archive/2026-12-02-tool-b/change.md
- [ ] **XX-448**: owner step (after release): refresh the connector's tools in Claude. archive/2026-12-03-tool-c/change.md
- [ ] **XX-447**: owner step: rotate the key. archive/2026-12-02-tool-b/change.md
"""

WAITING = "done_code (2026-12-02; waiting: release)"


def roadmap(owner: str, a: str = WAITING, b: str = WAITING, c: str = WAITING) -> str:
    return ROADMAP.format(owner=owner.rstrip("\n"), a=a, b=b, c=c)


class MergeOwnerStepsTest(unittest.TestCase):
    def test_same_action_merges_into_one_entry_listing_the_items(self) -> None:
        text, groups = context_state.merge_owner_steps(roadmap(DUPLICATES))
        self.assertEqual([(group["action"], group["items"]) for group in groups],
                         [("refresh the connector's tools in Claude", ["XX-446", "XX-447"])])
        self.assertIn("- [ ] owner step: refresh the connector's tools in Claude (**XX-446**, **XX-447**). "
                      "archive/2026-12-01-tool-a/change.md; archive/2026-12-02-tool-b/change.md\n", text)
        self.assertNotIn("**XX-447**: owner step: Refresh", text)
        # An after-release step is another action; a different step stays as it is.
        self.assertIn("- [ ] **XX-448**: owner step (after release): refresh", text)
        self.assertIn("- [ ] **XX-447**: owner step: rotate the key.", text)
        self.assertEqual(context_state.merge_owner_steps(text), (text, []), "a re-run changes nothing")

    def test_a_new_duplicate_folds_into_a_merged_entry(self) -> None:
        merged = context_state.merge_owner_steps(roadmap(DUPLICATES))[0]
        again = merged.rstrip("\n") + ("\n- [ ] **XX-447**: owner step: refresh the connector's tools in Claude. "
                                       "archive/2026-12-02-tool-b/change.md\n")
        self.assertEqual(context_state.merge_owner_steps(again)[0], merged)

    def test_after_release_steps_merge_with_their_like_and_keep_the_first_sub_items(self) -> None:
        owner = ("- [ ] **XX-446**: owner step (after release): Refresh the tools\n"
                 "  - why: Claude still shows the old tools.\n"
                 "  - steps:\n    1. Open the connector settings.\n"
                 "- [ ] **XX-447**: owner step (after release): refresh the tools\n"
                 "  - why: other words.\n"
                 "- [x] **XX-448**: owner step (after release): refresh the tools — done\n")
        text, groups = context_state.merge_owner_steps(roadmap(owner))
        self.assertEqual(groups[0]["items"], ["XX-446", "XX-447"])
        self.assertIn("- [ ] owner step (after release): Refresh the tools (**XX-446**, **XX-447**)\n"
                      "  - why: Claude still shows the old tools.\n  - steps:\n    1. Open the connector settings.\n"
                      "- [x] **XX-448**", text)
        self.assertNotIn("other words", text)
        self.assertEqual(context_state.derived_title("owner step (after release): Refresh the tools "
                                                     "(**XX-446**, **XX-447**)"), "Refresh the tools")


class DoctorDuplicateTest(unittest.TestCase):
    def setUp(self) -> None:
        self.project = Project()
        self.project.write(context_state.ROADMAP_PATH, roadmap(DUPLICATES))
        self.project.state("write")

    def tearDown(self) -> None:
        self.project.cleanup()

    def test_the_doctor_fails_and_fix_merges(self) -> None:
        _code, report = self.project.doctor()
        failures = [failure for failure in report["failures"] if failure["code"] == "owner-step-duplicate"]
        self.assertEqual(len(failures), 1)
        self.assertIn("XX-446, XX-447", failures[0]["message"])
        self.project.doctor("--fix", "--write")
        text = self.project.read(context_state.ROADMAP_PATH)
        self.assertIn("owner step: refresh the connector's tools in Claude (**XX-446**, **XX-447**)", text)
        self.assertNotIn("owner-step-duplicate", self.project.codes())
        self.assertNotIn("state-stale", self.project.codes())


class AfterReleaseTest(unittest.TestCase):
    def setUp(self) -> None:
        self.project = Project()

    def tearDown(self) -> None:
        self.project.cleanup()

    def state(self, **statuses: str) -> dict:
        owner = ("- [ ] owner step (after release): refresh the tools (**XX-446**, **XX-447**). "
                 "archive/2026-12-01-tool-a/change.md\n"
                 "- [ ] **XX-448**: owner step: add the provider account.\n")
        self.project.write(context_state.ROADMAP_PATH, roadmap(owner, **statuses))
        result = self.project.state("write")
        self.assertEqual(result.returncode, 0, result.stderr)
        state = json.loads(self.project.read(context_state.STATE_PATH))
        with open(SCHEMA, encoding="utf-8") as fh:
            self.assertEqual(validate(state, json.load(fh)), [])
        return state

    @staticmethod
    def refresh(entries: list[dict]) -> dict | None:
        return next((entry for entry in entries if "refresh the tools" in entry["text"]), None)

    def test_waits_until_a_release_carries_its_items(self) -> None:
        state = self.state()
        pending = self.refresh(state["owner_queue_pending"])
        self.assertEqual(pending["after"], ["XX-446", "XX-447"])
        self.assertTrue(pending["after_release"])
        self.assertEqual(pending["kind"], "step")
        self.assertIsNone(self.refresh(state["owner_queue"]))
        # Merged and waiting for a release is status, not an entry to answer.
        self.assertEqual(state["release_pending"]["items"], ["XX-446", "XX-447", "XX-448"])
        self.assertEqual(state["release_pending"]["since"], "2026-12-02")
        self.assertFalse(any(entry["text"].startswith("release:") for entry in state["owner_queue"]))
        self.assertFalse(any(entry["kind"] == "word" for entry in state["owner_queue"]))
        # The step of a merged item that does not wait for a release reaches the owner at once.
        self.assertIn("**XX-448**: owner step: add the provider account.",
                      [entry["text"] for entry in state["owner_queue"]])
        _code, report = self.project.doctor()
        self.assertFalse([note for note in report["notes"] if note["code"] == "owner-entry-before-item"])

    def test_becomes_one_actionable_entry_after_the_release(self) -> None:
        before = self.refresh(self.state(c="ready")["owner_queue_pending"])
        state = self.state(a="done", b="done", c="ready")
        entry = self.refresh(state["owner_queue"])
        self.assertEqual(entry["id"], before["id"])
        self.assertTrue(entry["after_release"])
        self.assertNotIn("after", entry)
        self.assertEqual(len([e for e in state["owner_queue"] if "refresh the tools" in e["text"]]), 1)
        self.assertIsNone(state["release_pending"])

    def test_the_release_leaves_it_open(self) -> None:
        owner = ("- [ ] **XX-446**: owner step (after release): refresh the tools after the release\n"
                 "- [ ] **XX-447**: run the release once the copy is final\n")
        text, settled = wt_release.settle_text(roadmap(owner, c="ready"), {"tool-a", "tool-b"}, "v1.2.0")
        self.assertEqual(settled, ["XX-446", "XX-447"])
        self.assertIn("- [ ] **XX-446**: owner step (after release): refresh the tools after the release\n", text)
        self.assertIn("- [x] **XX-447**: run the release once the copy is final — done: v1.2.0", text)


class WrittenOnDoneTest(unittest.TestCase):
    def test_done_writes_after_release_steps_and_merges_duplicates(self) -> None:
        spec = importlib.util.spec_from_file_location(
            "wt_roadmap", os.path.join(ROOT, "skills", "softure-worktree", "scripts", "wt-roadmap.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        text = roadmap("- [ ] **XX-446**: owner step: refresh the tools. archive/2026-12-01-tool-a/change.md\n",
                       b="**in_progress** (implement 1/1, since 2026-12-01; worktree)", c="ready")
        handoff = {"archive": "archive/2026-12-02-tool-b/", "status": "done_code", "waiting": "release",
                   "outcome": "tool b", "owner": [], "steps": ["refresh the tools"],
                   "after_release": ["check the tool list in Claude"], "release": [], "verified": None,
                   "found": True, "status_given": True, "fields": {}}
        out = module.edit(text, "done", "tool-b", None, "repo", handoff=handoff)
        self.assertIn("- [ ] owner step: refresh the tools (**XX-446**, **XX-447**). "
                      "archive/2026-12-01-tool-a/change.md; archive/2026-12-02-tool-b/change.md\n", out)
        self.assertIn("- [ ] **XX-447**: owner step (after release): check the tool list in Claude. "
                      "archive/2026-12-02-tool-b/change.md\n", out)


class PortfolioReleaseTest(unittest.TestCase):
    def test_an_older_state_word_entry_is_read_as_status(self) -> None:
        old = {"owner_queue": [{"kind": "word", "since": "2026-11-09", "text": "release: SR-4 merged and waiting for a "
                                "release"}, {"kind": "step", "since": "2026-11-10", "text": "a step"}]}
        self.assertEqual(portfolio.waiting_release(old), (["SR-4"], "2026-11-09"))
        self.assertEqual([entry["text"] for entry in portfolio.owner_queue(old)], ["a step"])
        new = {"owner_queue": [], "release_pending": {"items": ["SR-4"], "since": "2026-11-09", "sources": []}}
        self.assertEqual(portfolio.waiting_release(new), (["SR-4"], "2026-11-09"))


class StartConditionTest(unittest.TestCase):
    """Issue #138: a start condition that wraps is read whole."""

    def test_a_wrapped_start_order_is_read_whole(self) -> None:
        header = ("# Roadmap: payments\n\n> - Start: after the auth roadmap is archived\n"
                  ">   and the owner confirms the pricing\n")
        expected = "after the auth roadmap is archived and the owner confirms the pricing"
        self.assertEqual(context_state._start_order(header + "> - Release: one release at the end\n"), expected)
        self.assertEqual(context_state._start_order(header + ">\n> more\n"), expected)
        self.assertEqual(context_state._start_order(header), expected)
        self.assertEqual(context_state._start_order("> - Start: now\n"), "now")
        self.assertIsNone(context_state._start_order("> - Release: at the end\n"))

    def test_a_wrapped_trigger_is_read_whole(self) -> None:
        meta = context_state.frontmatter("---\nroadmap: payments\ntrigger: after the auth roadmap is archived\n"
                                         "  and the owner confirms the pricing\nstatus: waiting\n---\n")
        self.assertEqual(meta["trigger"], "after the auth roadmap is archived and the owner confirms the pricing")
        self.assertEqual(meta["status"], "waiting")

    def test_the_state_carries_the_whole_condition(self) -> None:
        project = Project()
        try:
            path = f"{context_state.QUEUED_DIR}/roadmap-payments.md"
            text = project.read(path)
            start = next(line for line in text.splitlines() if line.startswith("trigger:"))
            project.write(path, text.replace(start, "trigger: the owner opens a payment provider account\n"
                                                    "  and the owner confirms the pricing"))
            project.state("write")
            queued = json.loads(project.read(context_state.STATE_PATH))["queued"][0]
            self.assertTrue(queued["start_condition"].endswith(" and the owner confirms the pricing"),
                            queued["start_condition"])
        finally:
            project.cleanup()


class ReportsOffRulesTest(unittest.TestCase):
    """Issue #136: the rules a coordinator reads say what `autonomy.reports.every: 0` means."""

    def read(self, rel: str) -> str:
        with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
            return fh.read()

    def test_the_rules_cover_reports_off(self) -> None:
        rules = self.read("rules/AGENTS.md")
        self.assertIn("4. unless `autonomy.reports.every` is `0`", rules)
        self.assertIn("**Reports off**", rules)
        self.assertIn("**The owner drops the reports**", rules)
        heartbeat = self.read("routines/roadmap-heartbeat.md")
        self.assertIn("**Never created** while reports are off", heartbeat)
        self.assertIn("If it prints nothing, reports are off", heartbeat)


if __name__ == "__main__":
    unittest.main()
