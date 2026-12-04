"""Owner entries that wait for items still to be built stay out of `owner_queue` (issue #121).

    python3 -m unittest discover -s tests

A roadmap recorded but not started lists its post-deploy checks under `## Before the next release`. Until the items
they name are merged (`done` or `done_code`), `context_state.py` lists them under `owner_queue_pending` with `after`,
so an aggregator never asks the owner to verify a feature that does not exist yet. Once the items are merged the
entry enters `owner_queue`, keeping its `id`. In autonomous mode the doctor notes such entries
(`owner-entry-before-item`).
"""
from __future__ import annotations

import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(ROOT, "tests"))
from test_doctor import Project, SCHEMA, validate  # noqa: E402
import context_state  # noqa: E402

QUEUED = f"{context_state.QUEUED_DIR}/roadmap-reels.md"
QUEUED_ROADMAP = """---
project: "Example clinic"
roadmap: reels
version: 1
status: ready
updated: 2026-12-01
---

# Roadmap reels: new reel types

## At a glance

| ID | Change | Outcome | Depends on | Mode | Status |
| --- | --- | --- | --- | --- | --- |
| **RL-1** | `reel-probe` | stored clips are probed again | — | autonomous | {rl1} |
| **RL-7** | `reel-type` | a new reel type renders | — | autonomous | ready |
| **RL-8** | `reel-cover` | the new type has a cover | RL-7 | autonomous | {rl8} |
| **RL-9** | `reel-provider` | a paid provider renders | — | owner | blocked (provider account) |

## Order
RL-1 first.

## Items

### RL-1: Probe
- **Change ID:** `reel-probe`
- **Status:** {rl1}

## Before the next release
- [ ] Re-probe one stored clip after the deploy (**RL-1**)
- [ ] Free draft of the new reel type (**RL-7**, **RL-8**)
- [ ] Set `REEL_STORAGE_URL` in production

## Owner decisions and checks
- [ ] **RL-9**: owner step: open the provider account. Gates RL-9.
- [ ] **RL-8**: owner check: the cover looks right (Manual 2.1)
- [ ] **RL-7**: choose the default reel length.
"""


class PendingOwnerEntriesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.project = Project()

    def tearDown(self) -> None:
        self.project.cleanup()

    def state(self, rl1: str = "ready", rl8: str = "ready") -> dict:
        self.project.write(QUEUED, QUEUED_ROADMAP.format(rl1=rl1, rl8=rl8))
        result = self.project.state("write")
        self.assertEqual(result.returncode, 0, result.stderr)
        state = json.loads(self.project.read(context_state.STATE_PATH))
        with open(SCHEMA, encoding="utf-8") as fh:
            self.assertEqual(validate(state, json.load(fh)), [])
        return state

    @staticmethod
    def by_text(entries: list[dict]) -> dict[str, dict]:
        return {entry["text"]: entry for entry in entries if entry["source"].startswith(QUEUED)}

    def test_checks_of_unbuilt_items_wait_outside_the_queue(self) -> None:
        state = self.state()
        queue, pending = self.by_text(state["owner_queue"]), self.by_text(state["owner_queue_pending"])
        self.assertEqual(pending["Re-probe one stored clip after the deploy (**RL-1**)"]["after"], ["RL-1"])
        self.assertEqual(pending["Free draft of the new reel type (**RL-7**, **RL-8**)"]["after"], ["RL-7", "RL-8"])
        self.assertEqual(pending["**RL-8**: owner check: the cover looks right (Manual 2.1)"]["after"], ["RL-8"])
        # An entry that names no item belongs to merged work; a step that unblocks a blocked item and a decision
        # needed before the build reach the owner at once.
        self.assertIn("Set `REEL_STORAGE_URL` in production", queue)
        self.assertIn("**RL-9**: owner step: open the provider account. Gates RL-9.", queue)
        self.assertIn("**RL-7**: choose the default reel length.", queue)
        self.assertFalse(any("after" in entry for entry in state["owner_queue"]))

    def test_an_entry_enters_the_queue_with_its_id_once_its_items_are_merged(self) -> None:
        before = self.by_text(self.state()["owner_queue_pending"])
        state = self.state(rl1="done", rl8="done_code (2026-12-03; waiting: release)")
        queue, pending = self.by_text(state["owner_queue"]), self.by_text(state["owner_queue_pending"])
        probe = "Re-probe one stored clip after the deploy (**RL-1**)"
        self.assertNotIn(probe, pending)
        self.assertEqual(queue[probe]["id"], before[probe]["id"])
        self.assertNotIn("after", queue[probe])
        draft = "Free draft of the new reel type (**RL-7**, **RL-8**)"
        self.assertEqual(pending[draft]["after"], ["RL-7"])
        self.assertEqual(pending[draft]["id"], before[draft]["id"])
        self.assertIn("**RL-8**: owner check: the cover looks right (Manual 2.1)", queue)

    def test_the_state_stays_fresh_and_the_doctor_notes_them_in_autonomous_mode(self) -> None:
        self.state()
        self.assertIsNone(context_state.staleness(context_state.FsReader(self.project.root)))
        _code, report = self.project.doctor()
        notes = [note for note in report["notes"] if note["code"] == "owner-entry-before-item"]
        self.assertEqual([note["path"] for note in notes], [QUEUED])
        self.assertIn("RL-1, RL-7, RL-8", notes[0]["message"])

    def test_manual_mode_gets_no_note(self) -> None:
        workflow = json.loads(self.project.read(context_state.WORKFLOW_PATH))
        workflow["mode"] = "manual"
        self.project.write(context_state.WORKFLOW_PATH, json.dumps(workflow, indent=2) + "\n")
        self.state()
        _code, report = self.project.doctor()
        self.assertFalse([note for note in report["notes"] if note["code"] == "owner-entry-before-item"])


if __name__ == "__main__":
    unittest.main()
