"""Tests for carried rows (WORKFLOW.md §5.3, #132): a row whose work moved to another item under a new ID.

    python3 -m unittest discover -s tests

A carried row (`carried (to roadmap.md XX-1, #N)`) is not open work: `state.json` leaves it out of the counts, and it
settles with its target (`done (in roadmap.md XX-1, #N)`, or `dropped (...)`) through `wt-roadmap.py done`, the
roadmap sync and `doctor --fix`. The doctor fails `carried-target-settled` on one whose target is done, dropped or
missing. The sync path is covered in test_roadmap_sync.py; here the resolution rules, the doctor and the local `done`.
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
WT_ROADMAP = os.path.join(ROOT, "skills", "softure-worktree", "scripts", "wt-roadmap.py")
GIT_ENV = {
    "GIT_AUTHOR_NAME": "test", "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "test", "GIT_COMMITTER_EMAIL": "test@example.com",
    "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
    "SOFTURE_GH": os.path.join(os.sep, "nonexistent", "gh"),
}
sys.dont_write_bytecode = True  # the package ships skills/, so no __pycache__ may land there
sys.path.insert(0, SCRIPTS)
import context_state  # noqa: E402
import doctor  # noqa: E402

HEAD = "| ID | Change | Outcome | Depends on | Mode | Status |\n| --- | --- | --- | --- | --- | --- |\n"


def roadmap(slug: str, rows: list[tuple[str, str, str]], status: str = "ready", blocks: bool = True) -> str:
    """A roadmap with `(ID, change id, status)` rows and, with `blocks`, an item block per row."""
    text = f"---\nroadmap: {slug}\nstatus: {status}\nupdated: 2026-12-01\n---\n# Roadmap {slug}\n\n## At a glance\n\n"
    text += HEAD + "".join(f"| **{rid}** | `{cid}` | outcome of {cid} | — | autonomous | {st} |\n" for rid, cid, st in rows)
    if blocks:
        text += "\n## Items\n" + "".join(f"\n### {rid}: Item {cid}\n- **Change ID:** `{cid}`\n- **Status:** {st}\n"
                                         for rid, cid, st in rows)
    return text


class Tree:
    """A throwaway project: files under `context/`, read through FsReader."""

    def __init__(self, files: dict[str, str]) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        for rel, text in files.items():
            self.write(rel, text)

    def write(self, rel: str, text: str) -> None:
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

    def cleanup(self) -> None:
        self._tmp.cleanup()


LATER = "context/foundation/roadmaps/roadmap-later.md"
ACTIVE = "context/foundation/roadmap.md"


class CarriedRowsTest(unittest.TestCase):
    def project(self, active: str, later_status: str, extra: dict[str, str] | None = None) -> Tree:
        tree = Tree({
            "context/workflow.json": json.dumps({"mode": "autonomous", "mainBranch": "main"}) + "\n",
            ACTIVE: active,
            LATER: roadmap("later", [("LT-1", "fuzzy-later", later_status), ("LT-2", "other-later", "proposed")],
                           status="waiting"),
            **(extra or {}),
        })
        self.addCleanup(tree.cleanup)
        return tree

    def entry(self, tree: Tree) -> dict:
        entries = context_state.carried_rows(tree.reader())
        self.assertEqual(len(entries), 1, entries)
        return entries[0]

    # ------------------------------------------------------------ resolution

    def test_a_target_done_in_the_active_roadmap_settles_the_row(self) -> None:
        tree = self.project(roadmap("search", [("SR-1", "fuzzy", "done")]), "carried (to roadmap.md SR-1, #12)")
        entry = self.entry(tree)
        self.assertEqual((entry["verdict"], entry["target_id"], entry["refs"]), ("done", "SR-1", "#12"))
        files, rows = context_state.settle_carried(tree.reader())
        self.assertEqual(rows, [{"path": LATER, "id": "LT-1", "status": "done (in roadmap.md SR-1, #12)"}])
        text = files[LATER]
        self.assertIn("| **LT-1** | `fuzzy-later` | outcome of fuzzy-later | — | autonomous | "
                      "done (in roadmap.md SR-1, #12) |", text)
        self.assertIn("### LT-1: Item fuzzy-later\n- **Change ID:** `fuzzy-later`\n- **Status:** done (in roadmap.md "
                      "SR-1, #12)\n", text)
        self.assertIn("| **LT-2** | `other-later` | outcome of other-later | — | autonomous | proposed |", text)
        self.assertIn("- **Status:** proposed", text)

    def test_a_target_whose_roadmap_was_archived_is_found_in_the_archive(self) -> None:
        archived = roadmap("search", [("SR-1", "fuzzy", "done")], status="done")
        tree = self.project(roadmap("next", [("NX-1", "next-thing", "ready")]), "carried (to roadmap.md SR-1, #12)",
                            {"context/foundation/archive/2026-12-10-roadmap.md": archived})
        entry = self.entry(tree)
        self.assertEqual((entry["verdict"], entry["target_path"]),
                         ("done", "context/foundation/archive/2026-12-10-roadmap.md"))
        self.assertEqual(context_state.settled_carried_status(entry),
                         "done (in archive/2026-12-10-roadmap.md SR-1, #12)")

    def test_a_target_that_waits_for_the_release_keeps_the_row_carried(self) -> None:
        tree = self.project(roadmap("search", [("SR-1", "fuzzy", "done_code (2026-12-01; waiting: release)")]),
                            "carried (to roadmap.md SR-1, #12)")
        self.assertEqual(self.entry(tree)["verdict"], "open")
        self.assertEqual(context_state.settle_carried(tree.reader()), ({}, []))
        self.assertEqual(doctor.check_carried_targets(tree.reader()), [])

    def test_a_dropped_target_drops_the_row_and_says_so(self) -> None:
        tree = self.project(roadmap("search", [("SR-1", "fuzzy", "dropped (owner said no, #20)")]),
                            "carried (to roadmap.md SR-1, #12)")
        self.assertEqual(self.entry(tree)["verdict"], "dropped")
        _, rows = context_state.settle_carried(tree.reader())
        self.assertEqual(rows[0]["status"], "dropped (target roadmap.md SR-1 dropped, #12)")

    def test_a_target_carried_on_again_is_followed(self) -> None:
        tree = self.project(roadmap("search", [("SR-1", "fuzzy", "carried (to roadmaps/roadmap-v2.md VT-3, #30)")]),
                            "carried (to roadmap.md SR-1, #12)",
                            {"context/foundation/roadmaps/roadmap-v2.md": roadmap("v2", [("VT-3", "fuzzy-v2", "done")],
                                                                                   status="waiting")})
        entries = {entry["id"]: entry for entry in context_state.carried_rows(tree.reader())}
        self.assertEqual((entries["LT-1"]["target_id"], entries["LT-1"]["verdict"]), ("VT-3", "done"))
        self.assertEqual(context_state.settled_carried_status(entries["LT-1"]),
                         "done (in roadmaps/roadmap-v2.md VT-3, #12)")
        self.assertEqual(entries["SR-1"]["verdict"], "done")

    def test_a_carried_row_without_a_target_id_cannot_be_followed(self) -> None:
        """#134: a carried row the tool cannot follow is a defect, not an exemption."""
        tree = self.project(roadmap("search", [("SR-1", "fuzzy", "done")]), "carried (to roadmaps/roadmap-v2.md)")
        entry = self.entry(tree)
        self.assertEqual((entry["verdict"], entry["target_id"]), ("unknown", None))
        self.assertEqual(context_state.settle_carried(tree.reader()), ({}, []))

    def test_a_roadmap_only_carry_follows_the_same_id_in_that_roadmap(self) -> None:
        tree = self.project(roadmap("search", [("SR-1", "fuzzy", "done")]), "carried (to roadmaps/roadmap-v2.md)",
                            {"context/foundation/roadmaps/roadmap-v2.md": roadmap("v2", [("LT-1", "fuzzy-v2", "done")],
                                                                                   status="waiting")})
        entry = self.entry(tree)
        self.assertEqual((entry["verdict"], entry["target_id"]), ("done", "LT-1"))
        self.assertEqual(context_state.settled_carried_status(entry), "done (in roadmaps/roadmap-v2.md LT-1)")

    # ------------------------------------------------------------ legacy forms (#134)

    def assert_legacy_settles(self, status: str, expected: str, extra: dict[str, str] | None = None,
                              active: str | None = None) -> Tree:
        tree = self.project(active or roadmap("search", [("SR-1", "fuzzy", "done")]), status, extra)
        entry = self.entry(tree)
        self.assertEqual((entry["verdict"], entry["legacy"]), ("done", True), entry)
        _, rows = context_state.settle_carried(tree.reader())
        self.assertEqual(rows, [{"path": LATER, "id": "LT-1", "status": expected}])
        return tree

    def test_legacy_id_with_a_done_date_is_followed(self) -> None:
        self.assert_legacy_settles("carried (SR-1, done 2026-10-05)", "done (in roadmap.md SR-1)")

    def test_legacy_moved_to_is_followed(self) -> None:
        self.assert_legacy_settles("carried (moved to SR-1, #7)", "done (in roadmap.md SR-1, #7)")

    def test_legacy_arrow_without_parentheses_is_followed(self) -> None:
        self.assert_legacy_settles("carried -> SR-1", "done (in roadmap.md SR-1)")
        self.assert_legacy_settles("carried (→ SR-1)", "done (in roadmap.md SR-1)")

    def test_legacy_bare_id_is_followed(self) -> None:
        self.assert_legacy_settles("**carried** (SR-1)", "done (in roadmap.md SR-1)")

    def test_legacy_target_in_an_archive_is_found(self) -> None:
        """The issue's example: the target was done in the main roadmap, since archived."""
        archived = roadmap("search", [("SR-1", "fuzzy", "done")], status="done")
        self.assert_legacy_settles("carried (SR-1, done 2026-10-05)", "done (in archive/2026-11-01-roadmap.md SR-1)",
                                   {"context/foundation/archive/2026-11-01-roadmap.md": archived},
                                   active=roadmap("next", [("NX-1", "next-thing", "ready")]))

    def test_legacy_target_in_another_queued_roadmap_is_found(self) -> None:
        self.assert_legacy_settles("carried (VT-3)", "done (in roadmaps/roadmap-v2.md VT-3)",
                                   {"context/foundation/roadmaps/roadmap-v2.md":
                                    roadmap("v2", [("VT-3", "fuzzy-v2", "done")], status="waiting")})

    def test_legacy_chain_is_followed(self) -> None:
        tree = self.project(roadmap("search", [("SR-1", "fuzzy", "carried (moved to VT-3)")]),
                            "carried (SR-1, done 2026-10-05)",
                            {"context/foundation/roadmaps/roadmap-v2.md": roadmap("v2", [("VT-3", "fuzzy-v2", "done")],
                                                                                   status="waiting")})
        entries = {entry["id"]: entry for entry in context_state.carried_rows(tree.reader())}
        self.assertEqual((entries["LT-1"]["target_id"], entries["LT-1"]["verdict"]), ("VT-3", "done"))
        self.assertEqual((entries["SR-1"]["target_id"], entries["SR-1"]["verdict"]), ("VT-3", "done"))

    def test_legacy_target_that_still_waits_keeps_the_row(self) -> None:
        tree = self.project(roadmap("search", [("SR-1", "fuzzy", "ready")]), "carried (SR-1, done 2026-10-05)")
        self.assertEqual(self.entry(tree)["verdict"], "open")
        self.assertEqual(doctor.check_carried_targets(tree.reader()), [])

    def test_legacy_missing_target_fails(self) -> None:
        tree = self.project(roadmap("search", [("SR-1", "fuzzy", "done")]), "carried (SR-9, done 2026-10-05)")
        self.assertEqual(self.entry(tree)["verdict"], "missing")
        self.assertEqual([f.code for f in doctor.check_carried_targets(tree.reader())], ["carried-target-settled"])

    def test_a_carried_row_naming_nothing_is_unknown(self) -> None:
        for status in ("carried", "carried (later)", "carried (to the next roadmap)"):
            with self.subTest(status=status):
                tree = self.project(roadmap("search", [("SR-1", "fuzzy", "done")]), status)
                self.assertEqual(self.entry(tree)["verdict"], "unknown")

    def test_the_row_own_id_is_not_its_target(self) -> None:
        tree = self.project(roadmap("search", [("SR-1", "fuzzy", "done")]), "carried (LT-1 moved on)")
        self.assertEqual(self.entry(tree)["verdict"], "unknown")

    # ------------------------------------------------------------ state.json

    def test_a_carried_row_is_not_open_work_in_state(self) -> None:
        active = roadmap("search", [("SR-1", "fuzzy", "in_progress (implement 1/2, since 2026-12-01; here)"),
                                    ("SR-2", "titles", "carried (to roadmaps/roadmap-later.md LT-2, #4)")])
        tree = self.project(active, "carried (to roadmap.md SR-1, #12)")
        state = context_state.build_state(tree.reader(), now="2026-12-20T00:00:00Z")
        self.assertEqual((state["active_roadmap"]["done"], state["active_roadmap"]["total"]), (0, 1))
        self.assertEqual([item["id"] for item in state["active_roadmap"]["items"]], ["SR-1"])
        later = state["queued"][0]
        self.assertEqual((later["done"], later["total"]), (0, 1))
        self.assertEqual([item["id"] for item in later["items"]], ["LT-2"])

    # ------------------------------------------------------------ doctor

    def test_doctor_fails_on_a_settled_target_and_fix_settles_it(self) -> None:
        tree = self.project(roadmap("search", [("SR-1", "fuzzy", "done")]), "carried (to roadmap.md SR-1, #12)")
        code, out = tree.doctor()
        self.assertEqual(code, 1, out)
        self.assertIn(f"FAIL carried-target-settled {LATER}: LT-1 is still carried but its target SR-1 "
                      f"({ACTIVE}) is done", out)
        code, out = tree.doctor("--fix")
        self.assertIn(f"edit {LATER}: LT-1 carried -> done (in roadmap.md SR-1, #12)", out)
        self.assertIn("carried (to roadmap.md SR-1, #12)", tree.read(LATER), "a dry run writes nothing")
        tree.doctor("--fix", "--write")
        self.assertIn("| done (in roadmap.md SR-1, #12) |", tree.read(LATER))
        code, out = tree.doctor()
        self.assertNotIn("carried-target-settled", out)
        _, again = tree.doctor("--fix")
        self.assertIn("0 edit(s)", again)

    def test_doctor_fails_on_a_missing_target_and_fix_names_it(self) -> None:
        tree = self.project(roadmap("search", [("SR-1", "fuzzy", "done")]), "carried (to roadmap.md SR-9, #12)")
        code, out = tree.doctor()
        self.assertEqual(code, 1, out)
        self.assertIn("LT-1 is carried to SR-9, which no live or archived roadmap holds", out)
        _, out = tree.doctor("--fix")
        self.assertIn(f"skip {LATER}: `SR-9`: LT-1 is carried to SR-9, which no roadmap holds", out)
        self.assertIn("carried (to roadmap.md SR-9, #12)", tree.read(LATER))

    def test_doctor_fails_on_a_legacy_row_and_fix_normalises_it(self) -> None:
        tree = self.project(roadmap("search", [("SR-1", "fuzzy", "done")]), "carried (SR-1, done 2026-10-05)")
        code, out = tree.doctor()
        self.assertEqual(code, 1, out)
        self.assertIn(f"FAIL carried-target-settled {LATER}: LT-1 is still carried but its target SR-1", out)
        tree.doctor("--fix", "--write")
        later = tree.read(LATER)
        self.assertIn("| done (in roadmap.md SR-1) |", later)
        self.assertIn("- **Status:** done (in roadmap.md SR-1)\n", later)
        _, out = tree.doctor()
        self.assertNotIn("carried-target", out)

    def test_doctor_fails_on_an_unknown_target_and_fix_says_what_to_write(self) -> None:
        tree = self.project(roadmap("search", [("SR-1", "fuzzy", "done")]), "carried (to the next roadmap)")
        code, out = tree.doctor()
        self.assertEqual(code, 1, out)
        self.assertIn(f"FAIL carried-target-unknown {LATER}: LT-1 is carried (`carried (to the next roadmap)`) but "
                      "names no item the tool can follow", out)
        self.assertIn("`carried (to <roadmap> <ID>, #N)`", out)
        _, out = tree.doctor("--fix", "--write")
        self.assertIn(f"skip {LATER}: `LT-1`: LT-1 is carried", out)
        self.assertIn("`dropped (<reason>)`", out)
        self.assertIn("carried (to the next roadmap)", tree.read(LATER))

    def test_doctor_passes_a_carried_row_whose_target_still_waits(self) -> None:
        tree = self.project(roadmap("search", [("SR-1", "fuzzy", "ready")]), "carried (to roadmap.md SR-1, #12)")
        self.assertEqual(doctor.check_carried_targets(tree.reader()), [])


class DoneSettlesCarriedTest(unittest.TestCase):
    """`wt-roadmap.py done` on the main branch settles the carried rows of its item in the same commit."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.repo = self._tmp.name
        self.git("init", "-q", "-b", "main")

    def git(self, *args: str) -> str:
        return subprocess.run(["git", *args], cwd=self.repo, env={**os.environ, **GIT_ENV}, check=True,
                              capture_output=True, text=True).stdout

    def write(self, rel: str, text: str) -> None:
        full = os.path.join(self.repo, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as fh:
            fh.write(text)

    def test_done_settles_the_carried_row_and_the_state_in_one_commit(self) -> None:
        self.write("context/workflow.json", json.dumps({"mode": "autonomous", "mainBranch": "main"}) + "\n")
        self.write(ACTIVE, roadmap("search", [("SR-1", "fuzzy", "ready_to_merge (since 2026-12-01; here)")])
                   + "\n## Owner decisions and checks\n\n## Done\n")
        self.write(LATER, roadmap("later", [("LT-1", "fuzzy-later", "carried (to roadmap.md SR-1, #12)"),
                                            ("LT-2", "other-later", "proposed")], status="waiting"))
        self.write("context/archive/2026-12-02-fuzzy/change.md",
                   "---\nchange_id: fuzzy\ncreated: 2026-12-01\nstatus: archived\nroadmap_item: SR-1\n---\n# fuzzy\n\n"
                   "## Notes\nArchived 2026-12-02: typos find the page.\n\n## Roadmap handoff\n- **Status:** done\n"
                   "- **Done:** typos find the page\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "initial")
        env = {**os.environ, **GIT_ENV}
        env.pop("CLAUDE_CODE_REMOTE", None)
        result = subprocess.run([sys.executable, WT_ROADMAP, "done", "fuzzy"], cwd=self.repo, env=env,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("settles LT-1 done (carried)", result.stdout)
        files = sorted(self.git("show", "--name-only", "--format=", "HEAD").split())
        self.assertEqual(files, [ACTIVE, LATER, "context/state.json"])
        later = self.git("show", f"HEAD:{LATER}")
        self.assertIn("| done (in roadmap.md SR-1, #12) |", later)
        self.assertIn("- **Status:** done (in roadmap.md SR-1, #12)", later)
        self.assertIsNone(context_state.staleness(context_state.GitReader(self.repo, "HEAD")))
        self.assertEqual(self.git("status", "--porcelain"), "")


if __name__ == "__main__":
    unittest.main()
