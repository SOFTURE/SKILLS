"""Tests for settled owner entries of queued roadmaps (WORKFLOW.md §8.6, #162).

    python3 -m unittest discover -s tests

A roadmap close may carry an open owner entry to a queued roadmap (`— carried to roadmaps/roadmap-later.md`), where
it keeps an `origin:`. Once the owner answers it, the outcome belongs on the archived line it came from and the entry
leaves the queued roadmap. The doctor fails `queued-roadmap-settled-entry` on one left behind, and `doctor --fix
--write` moves the outcome and removes the entry.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "skills", "softure-doctor", "scripts")
GIT_ENV = {"SOFTURE_GH": os.path.join(os.sep, "nonexistent", "gh")}
sys.dont_write_bytecode = True  # the package ships skills/, so no __pycache__ may land there
sys.path.insert(0, SCRIPTS)
import context_state  # noqa: E402
import doctor  # noqa: E402

ARCHIVE = "context/foundation/archive/2026-12-01-roadmap.md"
LATER = "context/foundation/roadmaps/roadmap-later.md"
PAYMENTS = "context/foundation/roadmaps/roadmap-payments.md"
HEAD = "| ID | Change | Outcome | Depends on | Mode | Status |\n| --- | --- | --- | --- | --- | --- |\n"

ARCHIVED = (
    "---\nroadmap: launch\nstatus: done\nupdated: 2026-12-01\n---\n# Roadmap launch\n\n## At a glance\n\n" + HEAD
    + "| **LA-1** | `la-one` | outcome | — | autonomous | done |\n\n"
    "## Owner decisions and checks\n\n"
    "- [x] Open the payment provider account — carried to roadmaps/roadmap-later.md\n"
    "- [x] Confirm the support address — done: a1b2c3d\n"
    "- [x] Sign the hosting contract — carried to roadmaps/roadmap-later.md\n\n"
    "## Summary\n\n| ID | Item | What changed | Merge |\n| --- | --- | --- | --- |\n"
    "| LA-1 | One | things | abc1234 |\n"
)


def queued(slug: str, owner: str) -> str:
    return (f"---\nroadmap: {slug}\nstatus: waiting\nbacklog: context/backlog/roadmap-{slug}/\n"
            f"trigger: \"the owner picks an item up\"\nupdated: 2026-12-02\n---\n# Roadmap {slug}\n\n## At a glance\n\n"
            + HEAD + "| **LT-1** | `lt-one` | outcome | — | owner | proposed |\n\n"
            + "## Owner decisions and checks\n\n" + owner + "\n## Items\n\n### LT-1: One\n- **Change ID:** `lt-one`\n"
            "- **Status:** proposed\n")


SETTLED = ("- [x] Open the payment provider account — done: #41\n"
           "  - why: Without the account no payment can be taken.\n"
           "  - steps:\n    1. Open the account.\n"
           "  - origin: launch\n")
OPEN = ("- [ ] Sign the hosting contract\n"
        "  - why: The servers need it.\n"
        "  - origin: launch\n")


class Tree:
    def __init__(self, files: dict[str, str]) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        for rel, text in files.items():
            full = os.path.join(self.root, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as fh:
                fh.write(text)

    def read(self, rel: str) -> str:
        with open(os.path.join(self.root, rel), encoding="utf-8") as fh:
            return fh.read()

    def reader(self) -> context_state.FsReader:
        return context_state.FsReader(self.root)

    def doctor(self, *args: str) -> tuple[int, str]:
        result = subprocess.run([sys.executable, os.path.join(SCRIPTS, "doctor.py"), "--root", self.root, *args],
                                env={**os.environ, **GIT_ENV}, capture_output=True, text=True)
        return result.returncode, result.stdout + result.stderr

    def codes(self) -> list[str]:
        return [finding.code for finding in doctor.run_checks(self.reader(), self.root, baseline=False)
                if finding.code == "queued-roadmap-settled-entry"]

    def cleanup(self) -> None:
        self._tmp.cleanup()


class SettledQueuedEntriesTest(unittest.TestCase):
    def tree(self, files: dict[str, str]) -> Tree:
        tree = Tree(files)
        self.addCleanup(tree.cleanup)
        return tree

    def test_an_entry_settled_in_the_later_roadmap_is_found_with_its_origin_line(self) -> None:
        tree = self.tree({ARCHIVE: ARCHIVED, LATER: queued("later", SETTLED + OPEN)})
        entries = context_state.queued_settled_entries(tree.reader())
        self.assertEqual(len(entries), 1)
        entry = entries[0]
        self.assertEqual(entry["verdict"], "settle")
        self.assertEqual(entry["text"], "Open the payment provider account")
        self.assertEqual(entry["outcome"], "done: #41")
        self.assertEqual(entry["origin_path"], ARCHIVE)
        self.assertEqual(tree.codes(), ["queued-roadmap-settled-entry"])

    def test_the_fix_writes_the_outcome_at_the_origin_and_removes_the_entry(self) -> None:
        tree = self.tree({ARCHIVE: ARCHIVED, LATER: queued("later", SETTLED + OPEN)})
        code, out = tree.doctor("--fix", "--write")
        self.assertIn("removed; `— done: #41` written on its line", out)
        archived = tree.read(ARCHIVE)
        self.assertIn("- [x] Open the payment provider account — carried to roadmaps/roadmap-later.md — done: #41\n",
                      archived)
        self.assertIn("- [x] Sign the hosting contract — carried to roadmaps/roadmap-later.md\n", archived)
        later = tree.read(LATER)
        self.assertNotIn("payment provider", later)
        self.assertNotIn("no payment can be taken", later)
        self.assertIn(OPEN, later)
        self.assertEqual(tree.codes(), [])
        before = (tree.read(ARCHIVE), tree.read(LATER))
        tree.doctor("--fix", "--write")
        self.assertEqual((tree.read(ARCHIVE), tree.read(LATER)), before)

    def test_an_origin_line_that_already_records_the_outcome_is_not_written_twice(self) -> None:
        archived = ARCHIVED.replace("account — carried to roadmaps/roadmap-later.md",
                                    "account — carried to roadmaps/roadmap-later.md — done: #41")
        tree = self.tree({ARCHIVE: archived, LATER: queued("later", SETTLED)})
        files, entries = context_state.settle_queued_entries(tree.reader())
        self.assertEqual(len(entries), 1)
        self.assertNotIn(ARCHIVE, files)
        self.assertNotIn("payment provider", files[LATER])

    def test_a_carried_over_tail_is_an_origin_too(self) -> None:
        entry = "- [x] Open the payment provider account (carried over from launch) — declined: #42\n"
        tree = self.tree({ARCHIVE: ARCHIVED, LATER: queued("later", entry)})
        files, entries = context_state.settle_queued_entries(tree.reader())
        self.assertEqual([item["outcome"] for item in entries], ["declined: #42"])
        self.assertIn("account — carried to roadmaps/roadmap-later.md — declined: #42\n", files[ARCHIVE])

    def test_an_origin_given_as_the_archive_path_is_followed(self) -> None:
        entry = SETTLED.replace("origin: launch", "origin: foundation/archive/2026-12-01-roadmap.md")
        tree = self.tree({ARCHIVE: ARCHIVED, LATER: queued("later", entry)})
        self.assertEqual([item["verdict"] for item in context_state.queued_settled_entries(tree.reader())],
                         ["settle"])

    def test_any_queued_roadmap_with_an_origin_is_settled(self) -> None:
        archived = ARCHIVED.replace("account — carried to roadmaps/roadmap-later.md",
                                    "account — carried to roadmaps/roadmap-payments.md")
        tree = self.tree({ARCHIVE: archived, PAYMENTS: queued("payments", SETTLED)})
        files, entries = context_state.settle_queued_entries(tree.reader())
        self.assertEqual(len(entries), 1)
        self.assertIn("roadmap-payments.md — done: #41", files[ARCHIVE])

    def test_a_ticked_entry_without_origin_in_another_queued_roadmap_passes(self) -> None:
        tree = self.tree({ARCHIVE: ARCHIVED, PAYMENTS: queued("payments", "- [x] Pick the provider — done: #40\n")})
        self.assertEqual(tree.codes(), [])

    def test_a_ticked_entry_without_origin_in_the_later_roadmap_fails_and_is_not_fixed(self) -> None:
        tree = self.tree({ARCHIVE: ARCHIVED, LATER: queued("later", "- [x] Pick the provider — done: #40\n")})
        self.assertEqual(tree.codes(), ["queued-roadmap-settled-entry"])
        code, out = tree.doctor("--fix", "--write")
        self.assertIn("has no `origin:`", out)
        self.assertIn("Pick the provider", tree.read(LATER))

    def test_an_origin_whose_line_is_missing_is_named_not_guessed(self) -> None:
        entry = SETTLED.replace("Open the payment provider account", "Rotate the signing key")
        tree = self.tree({ARCHIVE: ARCHIVED, LATER: queued("later", entry)})
        entries = context_state.queued_settled_entries(tree.reader())
        self.assertEqual([item["verdict"] for item in entries], ["origin-unknown"])
        files, settled = context_state.settle_queued_entries(tree.reader())
        self.assertEqual((files, settled), ({}, []))

    def test_open_entries_stay_where_they_are(self) -> None:
        tree = self.tree({ARCHIVE: ARCHIVED, LATER: queued("later", OPEN)})
        self.assertEqual(context_state.queued_settled_entries(tree.reader()), [])

    def test_the_outcome_is_split_from_the_text(self) -> None:
        self.assertEqual(context_state.split_outcome("Decide X — later: #3 → LT-2"), ("Decide X", "later: #3 → LT-2"))
        self.assertEqual(context_state.split_outcome("Plan the later phase"), ("Plan the later phase", None))
        self.assertEqual(context_state.split_outcome("Do Y — carried to roadmap.md"), ("Do Y", "carried to roadmap.md"))


if __name__ == "__main__":
    unittest.main()
