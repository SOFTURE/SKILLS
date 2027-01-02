"""Tests for a queued roadmap every item left (WORKFLOW.md §5.1, #165).

    python3 -m unittest discover -s tests

When the last item leaves a queued roadmap (the later roadmap above all), the file is removed in the same commit. One
left behind is not listed under `queued` in state.json, the doctor fails it (`queued-roadmap-empty`), and
`doctor --fix --write` removes it with its backlog folder when that holds no entry.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "skills", "softure-doctor", "scripts")
ENV = {"SOFTURE_GH": os.path.join(os.sep, "nonexistent", "gh")}
sys.dont_write_bytecode = True  # the package ships skills/, so no __pycache__ may land there
sys.path.insert(0, SCRIPTS)
import context_state  # noqa: E402

LATER = "context/foundation/roadmaps/roadmap-later.md"
BACKLOG = "context/backlog/roadmap-later"
HEAD = "| ID | Change | Outcome | Depends on | Mode | Status |\n| --- | --- | --- | --- | --- | --- |\n"
FRONT = ("---\nroadmap: later\nstatus: waiting\nbacklog: context/backlog/roadmap-later/\n"
         "trigger: \"the owner picks an item up\"\nupdated: 2026-12-02\n---\n# Roadmap later\n\n")
EMPTY = (FRONT + "The next free ID is LT-9.\n\n## At a glance\n\n" + HEAD
         + "\n## Owner decisions and checks\n\n- [x] An old entry — done: #4\n\n## Items\n")
ONE_ROW = (FRONT + "## At a glance\n\n" + HEAD + "| **LT-9** | `lt-nine` | outcome | — | owner | proposed |\n\n"
           "## Items\n\n### LT-9: Nine\n- **Change ID:** `lt-nine`\n- **Status:** proposed\n")
OPEN_ENTRY = (FRONT + "## At a glance\n\n" + HEAD
              + "\n## Owner decisions and checks\n\n- [ ] Sign the hosting contract\n  - why: The servers need it.\n")


class Tree:
    def __init__(self, files: dict[str, str]) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        for rel, text in files.items():
            full = os.path.join(self.root, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as fh:
                fh.write(text)

    def exists(self, rel: str) -> bool:
        return os.path.exists(os.path.join(self.root, rel))

    def doctor(self, *args: str) -> tuple[int, str]:
        result = subprocess.run([sys.executable, os.path.join(SCRIPTS, "doctor.py"), "--root", self.root, *args],
                                env={**os.environ, **ENV}, capture_output=True, text=True)
        return result.returncode, result.stdout + result.stderr

    def cleanup(self) -> None:
        self._tmp.cleanup()


class EmptyQueuedRoadmapTest(unittest.TestCase):
    def tree(self, files: dict[str, str]) -> Tree:
        tree = Tree(files)
        self.addCleanup(tree.cleanup)
        return tree

    def test_only_a_roadmap_without_rows_and_open_entries_is_empty(self) -> None:
        self.assertTrue(context_state.is_empty_queued_roadmap(EMPTY))
        self.assertFalse(context_state.is_empty_queued_roadmap(ONE_ROW))
        self.assertFalse(context_state.is_empty_queued_roadmap(OPEN_ENTRY))
        self.assertFalse(context_state.is_empty_queued_roadmap(None))

    def test_state_does_not_list_an_empty_queued_roadmap(self) -> None:
        tree = self.tree({LATER: EMPTY})
        state = json.loads(context_state.render_state(context_state.FsReader(tree.root)))
        self.assertEqual(state["queued"], [])
        tree = self.tree({LATER: ONE_ROW})
        state = json.loads(context_state.render_state(context_state.FsReader(tree.root)))
        self.assertEqual([q["slug"] for q in state["queued"]], ["later"])

    def test_doctor_fails_an_empty_queued_roadmap(self) -> None:
        code, out = self.tree({LATER: EMPTY}).doctor()
        self.assertEqual(code, 1, out)
        self.assertIn(f"FAIL queued-roadmap-empty {LATER}", out)

    def test_doctor_passes_a_roadmap_with_a_row_or_an_open_entry(self) -> None:
        for text in (ONE_ROW, OPEN_ENTRY):
            with self.subTest(text=text[-40:]):
                _, out = self.tree({LATER: text}).doctor()
                self.assertNotIn("queued-roadmap-empty", out)

    def test_fix_removes_the_roadmap_and_its_empty_backlog_folder(self) -> None:
        tree = self.tree({LATER: EMPTY, f"{BACKLOG}/README.md": "# later backlog\n"})
        code, out = tree.doctor("--fix")
        self.assertEqual(code, 0, out)
        self.assertIn(f"edit {LATER}: removed", out)
        self.assertTrue(tree.exists(LATER))  # a dry run changes nothing
        code, out = tree.doctor("--fix", "--write")
        self.assertEqual(code, 0, out)
        self.assertFalse(tree.exists(LATER))
        self.assertFalse(tree.exists(BACKLOG))
        self.assertTrue(tree.exists("context/foundation"))
        _, again = tree.doctor("--fix")
        self.assertIn("0 edit(s)", again)
        _, checked = tree.doctor()
        self.assertNotIn("queued-roadmap-empty", checked)
        self.assertNotIn("backlog-without-roadmap", checked)

    def test_fix_keeps_a_backlog_folder_that_still_holds_entries(self) -> None:
        tree = self.tree({LATER: EMPTY, f"{BACKLOG}/lt-nine/change.md": "---\nstatus: backlog\n---\n"})
        code, out = tree.doctor("--fix", "--write")
        self.assertEqual(code, 0, out)
        self.assertFalse(tree.exists(LATER))
        self.assertTrue(tree.exists(f"{BACKLOG}/lt-nine/change.md"))
        self.assertIn(f"skip {BACKLOG}/", out)


if __name__ == "__main__":
    unittest.main()
