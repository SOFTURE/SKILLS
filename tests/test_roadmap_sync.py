"""Tests for `worktree.cloudState: "action"`: `wt-roadmap.py sync` (the post-merge roadmap-sync workflow), the
no-op session commands, the doctor's view of the mode and the installer's `roadmap-sync` subcommand.

    python3 -m unittest discover -s tests

Each test builds a throwaway repository with a bare `origin`, two items on the roadmap and their open changes, then
lets two "pull requests" archive their change on branches cut from the same commit, as parallel threads do.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "skills", "softure-worktree", "scripts", "wt-roadmap.py")
DOCTOR = os.path.join(ROOT, "skills", "softure-doctor", "scripts", "doctor.py")
INSTALL = os.path.join(ROOT, "scripts", "install.mjs")
sys.dont_write_bytecode = True  # the package ships skills/, so no __pycache__ may land there
sys.path.insert(0, os.path.join(ROOT, "skills", "softure-doctor", "scripts"))
import context_state  # noqa: E402

GIT_ENV = {
    "GIT_AUTHOR_NAME": "test", "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "test", "GIT_COMMITTER_EMAIL": "test@example.com",
    "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
}
ROADMAP = """---
updated: 2026-01-01
---
# Roadmap

| ID | Change | Outcome | Prerequisites | Mode | Status |
| --- | --- | --- | --- | --- | --- |
| **WK-1** | `search-titles` | a title search finds the page | — | autonomous | ready |
| **WK-2** | `export-pages` | pages export as PDF | — | autonomous | ready |
| **WK-3** | `old-item` | an item released earlier | — | autonomous | done |

### WK-1: Search titles
- **Change ID:** `search-titles`
- **Status:** ready

### WK-2: Export pages
- **Change ID:** `export-pages`
- **Status:** ready

### WK-3: Old item
- **Change ID:** `old-item`
- **Status:** done

## Owner decisions and checks

## Done
- **WK-3** `old-item`: an item released earlier; archived in `archive/2025-12-01-old-item/`
"""
QUEUED_ROADMAP = """---
updated: 2026-01-01
---
# Roadmap search-v2

| ID | Change | Outcome | Prerequisites | Mode | Status |
| --- | --- | --- | --- | --- | --- |
| **SV-1** | `fuzzy-search` | typos still find the page | — | autonomous | ready |
| **SV-2** | `search-ranking` | the best match comes first | SV-1 | autonomous | ready |

### SV-1: Fuzzy search
- **Change ID:** `fuzzy-search`
- **Status:** ready

### SV-2: Search ranking
- **Change ID:** `search-ranking`
- **Status:** ready
"""
LATER_ROADMAP = """---
roadmap: later
status: waiting
trigger: "the owner picks an item up"
updated: 2026-01-01
---
# Roadmap later

| ID | Change | Outcome | Prerequisites | Mode | Status |
| --- | --- | --- | --- | --- | --- |
| **LT-1** | `search-titles-later` | a title search | — | autonomous | carried (to roadmap.md WK-1, #12) |
| **LT-2** | `export-pages-later` | a PDF export | — | autonomous | carried (to roadmap.md WK-2, #13) |

### LT-1: Search titles
- **Change ID:** `search-titles-later`
- **Status:** carried (to roadmap.md WK-1, #12)

### LT-2: Export pages
- **Change ID:** `export-pages-later`
- **Status:** carried (to roadmap.md WK-2, #13)
"""
SYNC_WORKFLOW = """name: roadmap-sync
on:
  push:
    branches: [main]
jobs:
  roadmap-sync:
    runs-on: ubuntu-latest
    steps:
      - run: npx softure-skills roadmap-sync --push
"""


ITEMS = {"search-titles": "WK-1", "export-pages": "WK-2", "old-item": "WK-3", "fuzzy-search": "SV-1",
         "search-ranking": "SV-2"}


def change_md(change_id: str, status: str, handoff: list[str] | None = None, item: str | None = "") -> str:
    """A change.md; `item` overrides the `roadmap_item` (default: the row ID in ITEMS, None writes `null`)."""
    item = ITEMS.get(change_id) if item == "" else item
    text = (f"---\nchange_id: {change_id}\ncreated: 2026-01-01\nstatus: {status}\n"
            f"roadmap_item: {item or 'null'}\n---\n# {change_id}\n\n## Notes\n")
    if handoff is not None:
        text += f"Archived 2026-01-02: {change_id} delivered.\n\n## Roadmap handoff\n" + "".join(
            f"{line}\n" for line in handoff)
    return text


class RoadmapSyncTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.origin = os.path.join(self._tmp.name, "origin.git")
        self.repo = os.path.join(self._tmp.name, "repo")
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", self.origin], check=True, capture_output=True)
        os.makedirs(self.repo)
        self.git("init", "-q", "-b", "main")
        self.git("remote", "add", "origin", self.origin)

    # ------------------------------------------------------------ helpers

    def git(self, *args: str, cwd: str | None = None) -> str:
        env = {**os.environ, **GIT_ENV}
        return subprocess.run(["git", *args], cwd=cwd or self.repo, env=env, check=True,
                              capture_output=True, text=True).stdout

    def write(self, path: str, content: str) -> None:
        full = os.path.join(self.repo, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as fh:
            fh.write(content)

    def run_py(self, script: str, *args: str, cloud: bool = False, extra: dict | None = None,
               cwd: str | None = None) -> subprocess.CompletedProcess:
        env = {**os.environ, **GIT_ENV, **(extra or {})}
        env.pop("CLAUDE_CODE_REMOTE", None)
        env.pop("GITHUB_ACTIONS", None)
        env.pop("GITHUB_OUTPUT", None)
        env.update(extra or {})
        if cloud:
            env["CLAUDE_CODE_REMOTE"] = "true"
        return subprocess.run([sys.executable, script, *args], cwd=cwd or self.repo, env=env,
                              capture_output=True, text=True)

    def setup_main(self, mode: str = "autonomous", workflow: bool = True) -> None:
        config = {"mode": mode, "mainBranch": "main", "worktree": {"cloudState": "action"}}
        self.write("context/workflow.json", json.dumps(config) + "\n")
        self.write("context/foundation/roadmap.md", ROADMAP)
        self.write("context/changes/search-titles/change.md", change_md("search-titles", "implementing"))
        self.write("context/changes/export-pages/change.md", change_md("export-pages", "implementing"))
        self.write("context/archive/2025-12-01-old-item/change.md",
                   change_md("old-item", "archived", ["- **Status:** done_code (waiting: release)"]))
        if workflow:
            self.write(".github/workflows/roadmap-sync.yml", SYNC_WORKFLOW)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "initial")
        self.assertEqual(self.run_py(os.path.join(ROOT, "skills", "softure-doctor", "scripts", "context_state.py"),
                                     "write").returncode, 0)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "state")
        self.git("push", "-q", "origin", "main")

    def archive_on_branch(self, branch: str, change_id: str, handoff: list[str]) -> None:
        """What an item thread's pull request carries in action mode: only its own change folder moves."""
        self.git("checkout", "-q", "-b", branch, "main")
        self.git("mv", f"context/changes/{change_id}", f"context/archive/2026-01-01-{change_id}")
        self.write(f"context/archive/2026-01-01-{change_id}/change.md", change_md(change_id, "archived", handoff))
        self.write(f"src/{change_id}.txt", f"code of {change_id}\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", f"chore(archive): close {change_id}")
        self.git("checkout", "-q", "main")

    def merge_both(self) -> None:
        self.archive_on_branch("search-titles", "search-titles",
                               ["- **Status:** done", "- **Done:** a title search finds the page"])
        self.archive_on_branch("export-pages", "export-pages",
                               ["- **Status:** done_code (waiting: release)", "- **Done:** pages export as PDF"])
        self.git("merge", "-q", "--no-ff", "-m", "merge search-titles", "search-titles")
        self.git("merge", "-q", "--no-ff", "-m", "merge export-pages", "export-pages")
        self.git("push", "-q", "origin", "main")

    def origin_file(self, path: str) -> str:
        return self.git("--git-dir", self.origin, "show", f"main:{path}", cwd=self._tmp.name)

    # ------------------------------------------------------------ sync

    def test_parallel_item_branches_merge_without_conflicts(self) -> None:
        self.setup_main()
        self.archive_on_branch("search-titles", "search-titles", ["- **Status:** done"])
        self.archive_on_branch("export-pages", "export-pages", ["- **Status:** done"])
        self.git("merge", "-q", "--no-ff", "-m", "merge search-titles", "search-titles")
        # The second branch was cut before the first merge; it merges cleanly with no back-merge of main.
        merged = subprocess.run(["git", "merge", "--no-ff", "-m", "merge export-pages", "export-pages"],
                                cwd=self.repo, env={**os.environ, **GIT_ENV}, capture_output=True, text=True)
        self.assertEqual(merged.returncode, 0, merged.stdout + merged.stderr)
        changed = self.git("diff", "--name-only", "main~2", "main").split()
        self.assertNotIn("context/foundation/roadmap.md", changed)
        self.assertNotIn("context/state.json", changed)

    def test_sync_push_marks_every_merged_item_and_regenerates_state(self) -> None:
        self.setup_main()
        self.merge_both()
        output = os.path.join(self._tmp.name, "github_output")
        result = self.run_py(SCRIPT, "sync", "--push", extra={"GITHUB_OUTPUT": output})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("docs(roadmap): sync after merge: WK-1 done, WK-2 done_code", result.stdout)
        roadmap = self.origin_file("context/foundation/roadmap.md")
        self.assertIn("| autonomous | done |", roadmap.split("\n")[7])
        self.assertRegex(roadmap, r"\| \*\*WK-2\*\* .*\| done_code \(\d{4}-\d{2}-\d{2}; waiting: release\) \|")
        self.assertIn("- **WK-1** `search-titles`: a title search finds the page; archived in "
                      "`archive/2026-01-01-search-titles/`", roadmap)
        self.assertIn("- **WK-2** `export-pages`: pages export as PDF", roadmap)
        self.assertIn("| **WK-3** | `old-item` | an item released earlier | — | autonomous | done |", roadmap)
        self.git("fetch", "-q", "origin", "main")
        self.assertIsNone(context_state.staleness(context_state.GitReader(self.repo, "origin/main")))
        self.assertEqual(self.git("diff", "--name-only", "main", "origin/main").split(),
                         ["context/foundation/roadmap.md", "context/state.json"])
        with open(output, encoding="utf-8") as fh:
            written = fh.read()
        self.assertIn("pushed=true\n", written)
        self.assertIn(f"sha={self.git('rev-parse', 'origin/main').strip()}\n", written)

    def test_sync_is_idempotent(self) -> None:
        self.setup_main()
        self.merge_both()
        self.assertEqual(self.run_py(SCRIPT, "sync", "--push").returncode, 0)
        head = self.git("ls-remote", self.origin, "refs/heads/main").split()[0]
        output = os.path.join(self._tmp.name, "github_output")
        again = self.run_py(SCRIPT, "sync", "--push", extra={"GITHUB_OUTPUT": output})
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertIn("already in sync", again.stdout)
        self.assertEqual(self.git("ls-remote", self.origin, "refs/heads/main").split()[0], head)
        with open(output, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "pushed=false\n")

    def test_sync_builds_on_origin_not_on_a_stale_checkout(self) -> None:
        self.setup_main()
        self.merge_both()
        other = os.path.join(self._tmp.name, "other")
        self.git("clone", "-q", self.origin, other, cwd=self._tmp.name)
        with open(os.path.join(other, "NOTES.txt"), "w", encoding="utf-8") as fh:
            fh.write("pushed meanwhile\n")
        self.git("add", "NOTES.txt", cwd=other)
        self.git("commit", "-q", "-m", "a later merge", cwd=other)
        self.git("push", "-q", "origin", "main", cwd=other)
        result = self.run_py(SCRIPT, "sync", "--push")
        self.assertEqual(result.returncode, 0, result.stderr)
        log = self.git("--git-dir", self.origin, "log", "--format=%s", "-3", "main", cwd=self._tmp.name).splitlines()
        self.assertEqual(log[:2], ["docs(roadmap): sync after merge: WK-1 done, WK-2 done_code", "a later merge"])

    def test_sync_without_push_fast_forwards_the_checkout(self) -> None:
        self.setup_main()
        self.merge_both()
        result = self.run_py(SCRIPT, "sync")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("WK-1 done", self.git("log", "-1", "--format=%s"))
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertNotEqual(self.git("rev-parse", "main"), self.git("rev-parse", "origin/main"))

    def test_sync_reports_an_item_it_cannot_settle_and_settles_the_rest(self) -> None:
        self.setup_main()
        self.archive_on_branch("search-titles", "search-titles", ["- **Status:** done"])
        self.archive_on_branch("export-pages", "export-pages",
                               ["- **Status:** done_code (waiting: owner check 2.1)",
                                "- **Owner check:** the PDF reads well (Manual 2.1)"])
        self.git("merge", "-q", "--no-ff", "-m", "m1", "search-titles")
        self.git("merge", "-q", "--no-ff", "-m", "m2", "export-pages")
        self.git("push", "-q", "origin", "main")
        result = self.run_py(SCRIPT, "sync", "--push", extra={"GITHUB_ACTIONS": "true"})
        self.assertEqual(result.returncode, 1)
        self.assertIn("::error title=roadmap-sync::export-pages:", result.stdout)
        roadmap = self.origin_file("context/foundation/roadmap.md")
        self.assertIn("docs(roadmap): sync after merge: WK-1 done",
                      self.git("--git-dir", self.origin, "log", "-1", "--format=%s", "main", cwd=self._tmp.name))
        self.assertRegex(roadmap, r"\| \*\*WK-2\*\* .*\| ready \|")

    # ------------------------------------------------------------ handoff status forms (#164)

    def sync_status(self, status: str) -> tuple[subprocess.CompletedProcess, str]:
        self.setup_main()
        self.archive_on_branch("search-titles", "search-titles", ["- **Status:** done"])
        self.archive_on_branch("export-pages", "export-pages", [f"- **Status:** {status}", "- **Done:** pages export"])
        self.git("merge", "-q", "--no-ff", "-m", "m1", "search-titles")
        self.git("merge", "-q", "--no-ff", "-m", "m2", "export-pages")
        self.git("push", "-q", "origin", "main")
        result = self.run_py(SCRIPT, "sync", "--push", extra={"GITHUB_ACTIONS": "true"})
        return result, self.origin_file("context/foundation/roadmap.md")

    def test_sync_reads_a_bare_done_code_as_waiting_for_the_release(self) -> None:
        result, roadmap = self.sync_status("done_code")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("sync after merge: WK-1 done, WK-2 done_code", result.stdout)
        self.assertRegex(roadmap, r"\| \*\*WK-2\*\* .*\| done_code \(\d{4}-\d{2}-\d{2}; waiting: release\) \|")

    def test_sync_keeps_the_dated_done_code_form(self) -> None:
        result, roadmap = self.sync_status("done_code (2027-01-01; waiting: release)")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertRegex(roadmap, r"\| \*\*WK-2\*\* .*\| done_code \([0-9-]+; waiting: release\) \|")

    def test_sync_refuses_an_unknown_status_and_settles_the_rest(self) -> None:
        result, roadmap = self.sync_status("done_code - waiting for release")
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("::error title=roadmap-sync::export-pages:", result.stdout)
        self.assertIn("gives `Status: done_code - waiting for release`", result.stdout)
        self.assertRegex(roadmap, r"\| \*\*WK-1\*\* .*\| done \|")
        self.assertRegex(roadmap, r"\| \*\*WK-2\*\* .*\| ready \|")

    def test_doctor_flags_an_unknown_handoff_status_on_the_pull_request(self) -> None:
        self.setup_main()
        self.archive_on_branch("export-pages", "export-pages", ["- **Status:** shipped"])
        self.git("checkout", "-q", "export-pages")
        result = self.run_py(DOCTOR)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("FAIL archive-handoff-status context/archive/2026-01-01-export-pages/change.md: WK-2 "
                      "(context/foundation/roadmap.md): line 13 gives `Status: shipped`", result.stdout)
        for status in ("done", "done_code", "done_code (waiting: release)", "done_code (2027-01-01; waiting: x)"):
            with self.subTest(status=status):
                self.assertEqual(context_state.handoff_status_problems(
                    f"## Roadmap handoff\n- **Status:** {status}\n"), [])
        self.assertEqual(context_state.handoff_status_problems("# x\n## Roadmap handoff\n- Status: released\n"),
                         [(3, "released")])

    # ------------------------------------------------------------ reused change ids (#130)

    def add_reused(self, archived: str, open_entry: bool = True) -> subprocess.CompletedProcess:
        """A blocked row WK-4 `reused-id` whose change id an old, unrelated archive folder already uses; run the sync."""
        self.setup_main()
        roadmap = ROADMAP.replace(
            "| **WK-3** |", "| **WK-4** | `reused-id` | a later idea | — | autonomous | blocked |\n| **WK-3** |").replace(
            "### WK-3: Old item", "### WK-4: Later idea\n- **Change ID:** `reused-id`\n- **Status:** blocked\n\n"
                                 "### WK-3: Old item")
        self.write("context/foundation/roadmap.md", roadmap)
        self.write("context/archive/2025-09-24-reused-id/change.md", archived)
        if open_entry:
            self.write("context/backlog/roadmap-later/reused-id/change.md", change_md("reused-id", "backlog", item="WK-4"))
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "reused id")
        self.git("push", "-q", "origin", "main")
        return self.run_py(SCRIPT, "sync", "--push")

    def assert_untouched(self, result: subprocess.CompletedProcess, reason: str) -> None:
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("problem: reused-id:", result.stdout)
        self.assertIn(reason, result.stdout)
        roadmap = self.origin_file("context/foundation/roadmap.md")
        self.assertRegex(roadmap, r"\| \*\*WK-4\*\* .*\| blocked \|")
        self.assertNotIn("**WK-4** `reused-id`", roadmap)
        state = json.loads(self.origin_file("context/state.json"))
        self.assertFalse(any("reused-id" in json.dumps(entry) for entry in state.get("owner_queue", [])))

    def test_sync_leaves_a_row_whose_change_id_is_still_open_in_the_backlog(self) -> None:
        old = change_md("reused-id", "archived", ["- **Status:** done", "- **Done:** an old thing"], item="WK-4")
        self.assert_untouched(self.add_reused(old), "still open in context/changes/ or context/backlog/")

    def test_sync_leaves_a_row_whose_archive_names_another_item(self) -> None:
        old = change_md("reused-id", "archived", ["- **Status:** done"], item="OL-7")
        self.assert_untouched(self.add_reused(old, open_entry=False), "names `OL-7`, not WK-4")

    def test_sync_leaves_a_row_whose_archive_names_no_item(self) -> None:
        old = change_md("reused-id", "archived", ["- **Status:** done"], item=None)
        self.assert_untouched(self.add_reused(old, open_entry=False), "names no roadmap item, not WK-4")

    def test_sync_leaves_a_row_whose_archive_has_no_handoff(self) -> None:
        old = change_md("reused-id", "archived", None, item="WK-4")
        self.assert_untouched(self.add_reused(old, open_entry=False), "has no `## Roadmap handoff`")

    def test_sync_settles_the_other_rows_next_to_a_reused_id(self) -> None:
        self.setup_main()
        self.archive_on_branch("search-titles", "search-titles", ["- **Status:** done"])
        self.git("merge", "-q", "--no-ff", "-m", "m1", "search-titles")
        self.write("context/archive/2025-09-24-export-pages/change.md",
                   change_md("export-pages", "archived", ["- **Status:** done"], item=None))
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "old archive with the same id")
        self.git("push", "-q", "origin", "main")
        result = self.run_py(SCRIPT, "sync", "--push")
        self.assertEqual(result.returncode, 1)
        self.assertIn("problem: export-pages:", result.stdout)
        roadmap = self.origin_file("context/foundation/roadmap.md")
        self.assertRegex(roadmap, r"\| \*\*WK-1\*\* .*\| done \|")
        self.assertRegex(roadmap, r"\| \*\*WK-2\*\* .*\| ready \|")

    # ------------------------------------------------------------ queued roadmaps

    def setup_queued(self, extra_queued: dict[str, str] | None = None) -> None:
        """Main with the two active items plus a queued roadmap `search-v2` whose two items run beside them."""
        self.setup_main()
        self.write("context/foundation/roadmaps/roadmap-search-v2.md", QUEUED_ROADMAP)
        for path, text in (extra_queued or {}).items():
            self.write(path, text)
        self.write("context/changes/fuzzy-search/change.md", change_md("fuzzy-search", "implementing"))
        self.write("context/changes/search-ranking/change.md", change_md("search-ranking", "implementing"))
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "queue search-v2")
        self.assertEqual(self.run_py(os.path.join(ROOT, "skills", "softure-doctor", "scripts", "context_state.py"),
                                     "write").returncode, 0)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "state")
        self.git("push", "-q", "origin", "main")

    def setup_later(self) -> None:
        """A later roadmap whose rows were raised into the active roadmap as WK-1 and WK-2 (#132)."""
        self.setup_main()
        self.write("context/foundation/roadmaps/roadmap-later.md", LATER_ROADMAP)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "later roadmap")
        self.assertEqual(self.run_py(os.path.join(ROOT, "skills", "softure-doctor", "scripts", "context_state.py"),
                                     "write").returncode, 0)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "state")
        self.git("push", "-q", "origin", "main")

    def test_sync_settles_a_carried_row_once_its_target_is_done(self) -> None:
        self.setup_later()
        self.merge_both()
        result = self.run_py(SCRIPT, "sync", "--push")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("docs(roadmap): sync after merge: WK-1 done, WK-2 done_code, LT-1 done (carried)", result.stdout)
        later = self.origin_file("context/foundation/roadmaps/roadmap-later.md")
        self.assertIn("| **LT-1** | `search-titles-later` | a title search | — | autonomous | "
                      "done (in roadmap.md WK-1, #12) |", later)
        self.assertIn("- **Status:** done (in roadmap.md WK-1, #12)", later)
        # WK-2 waits for the release (done_code): the row carried to it stays carried.
        self.assertIn("| carried (to roadmap.md WK-2, #13) |", later)
        self.git("fetch", "-q", "origin", "main")
        self.assertIsNone(context_state.staleness(context_state.GitReader(self.repo, "origin/main")))
        state = json.loads(self.origin_file("context/state.json"))
        entry = next(q for q in state["queued"] if q["slug"] == "later")
        self.assertEqual((entry["done"], entry["total"]), (1, 1))
        self.assertEqual([item["id"] for item in entry["items"]], ["LT-1"])
        # A second run settles nothing more.
        again = self.run_py(SCRIPT, "sync", "--push")
        self.assertIn("already in sync", again.stdout)

    def test_sync_settles_a_carried_row_left_behind_before_the_upgrade(self) -> None:
        """A target done before this version: the next sync (any merge) settles the carried row."""
        self.setup_later()
        self.write("context/foundation/roadmaps/roadmap-later.md",
                   LATER_ROADMAP.replace("carried (to roadmap.md WK-2, #13)", "carried (to roadmap.md WK-3, #9)"))
        self.git("commit", "-q", "-am", "carry to WK-3")
        self.git("push", "-q", "origin", "main")
        result = self.run_py(SCRIPT, "sync", "--push")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("LT-2 done (carried)", result.stdout)
        self.assertIn("| done (in roadmap.md WK-3, #9) |", self.origin_file("context/foundation/roadmaps/roadmap-later.md"))

    def test_sync_settles_a_carried_row_in_a_legacy_form(self) -> None:
        """#134: a row written by hand before the standard form (`carried (WK-3, done <date>)`) settles too."""
        self.setup_later()
        self.write("context/foundation/roadmaps/roadmap-later.md",
                   LATER_ROADMAP.replace("carried (to roadmap.md WK-2, #13)", "carried (WK-3, done 2026-10-05)"))
        self.git("commit", "-q", "-am", "legacy carry to WK-3")
        self.git("push", "-q", "origin", "main")
        result = self.run_py(SCRIPT, "sync", "--push")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("LT-2 done (carried)", result.stdout)
        later = self.origin_file("context/foundation/roadmaps/roadmap-later.md")
        self.assertIn("| done (in roadmap.md WK-3) |", later)
        self.assertIn("- **Status:** done (in roadmap.md WK-3)", later)

    def test_sync_settles_a_queued_roadmap_row_in_its_own_file(self) -> None:
        self.setup_queued()
        self.archive_on_branch("fuzzy-search", "fuzzy-search",
                               ["- **Status:** done_code (waiting: release)", "- **Done:** typos still find the page"])
        self.git("merge", "-q", "--no-ff", "-m", "merge fuzzy-search", "fuzzy-search")
        self.git("push", "-q", "origin", "main")
        result = self.run_py(SCRIPT, "sync", "--push")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("docs(roadmap): sync after merge: SV-1 done_code", result.stdout)
        queued = self.origin_file("context/foundation/roadmaps/roadmap-search-v2.md")
        self.assertRegex(queued, r"\| \*\*SV-1\*\* .*\| done_code \(\d{4}-\d{2}-\d{2}; waiting: release\) \|")
        self.assertRegex(queued, r"\| \*\*SV-2\*\* .*\| autonomous \| ready \|")
        self.assertIn("- **SV-1** `fuzzy-search`: typos still find the page; archived in "
                      "`archive/2026-01-01-fuzzy-search/`", queued)
        self.assertRegex(queued, r"(?m)^- \*\*Status:\*\* done_code \(")
        # The active roadmap is untouched: the row lives in the queued file only.
        self.assertEqual(self.origin_file("context/foundation/roadmap.md"), ROADMAP)
        self.git("fetch", "-q", "origin", "main")
        reader = context_state.GitReader(self.repo, "origin/main")
        self.assertIsNone(context_state.staleness(reader))
        state = json.loads(self.origin_file("context/state.json"))
        entry = next(q for q in state["queued"] if q["path"].endswith("roadmap-search-v2.md"))
        self.assertEqual(entry["done"], 1)

    def test_sync_settles_the_active_and_a_queued_roadmap_in_one_commit(self) -> None:
        self.setup_queued()
        self.archive_on_branch("search-titles", "search-titles", ["- **Status:** done"])
        self.archive_on_branch("search-ranking", "search-ranking", ["- **Status:** done"])
        self.git("merge", "-q", "--no-ff", "-m", "m1", "search-titles")
        self.git("merge", "-q", "--no-ff", "-m", "m2", "search-ranking")
        self.git("push", "-q", "origin", "main")
        before = self.git("ls-remote", self.origin, "refs/heads/main").split()[0]
        result = self.run_py(SCRIPT, "sync", "--push")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("docs(roadmap): sync after merge: WK-1 done, SV-2 done", result.stdout)
        self.assertEqual(self.git("--git-dir", self.origin, "rev-parse", "main~1", cwd=self._tmp.name).strip(), before)
        self.assertEqual(sorted(self.git("--git-dir", self.origin, "diff", "--name-only", "main~1", "main",
                                         cwd=self._tmp.name).split()),
                         ["context/foundation/roadmap.md", "context/foundation/roadmaps/roadmap-search-v2.md",
                          "context/state.json"])
        self.assertRegex(self.origin_file("context/foundation/roadmaps/roadmap-search-v2.md"),
                         r"\| \*\*SV-2\*\* .*\| autonomous \| done \|")
        again = self.run_py(SCRIPT, "sync", "--push")
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertIn("already in sync", again.stdout)

    def test_sync_reports_a_queued_item_it_cannot_settle_with_its_file(self) -> None:
        self.setup_queued()
        self.archive_on_branch("fuzzy-search", "fuzzy-search",
                               ["- **Status:** done_code (waiting: owner check 1.1)",
                                "- **Owner check:** typos read well (Manual 1.1)"])
        self.archive_on_branch("search-ranking", "search-ranking", ["- **Status:** done"])
        self.git("merge", "-q", "--no-ff", "-m", "m1", "fuzzy-search")
        self.git("merge", "-q", "--no-ff", "-m", "m2", "search-ranking")
        self.git("push", "-q", "origin", "main")
        result = self.run_py(SCRIPT, "sync", "--push")
        self.assertEqual(result.returncode, 1)
        self.assertIn("problem: fuzzy-search (roadmap-search-v2.md):", result.stdout)
        queued = self.origin_file("context/foundation/roadmaps/roadmap-search-v2.md")
        self.assertRegex(queued, r"\| \*\*SV-1\*\* .*\| autonomous \| ready \|")
        self.assertRegex(queued, r"\| \*\*SV-2\*\* .*\| autonomous \| done \|")

    def test_sync_ignores_files_in_the_queued_folder_that_are_not_roadmaps(self) -> None:
        notes = "# Queued roadmaps\n\n| **SV-1** | `fuzzy-search` | a copy in the index | ready |\n"
        self.setup_queued({"context/foundation/roadmaps/README.md": notes})
        self.archive_on_branch("fuzzy-search", "fuzzy-search", ["- **Status:** done"])
        self.git("merge", "-q", "--no-ff", "-m", "m1", "fuzzy-search")
        self.git("push", "-q", "origin", "main")
        result = self.run_py(SCRIPT, "sync", "--push")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.origin_file("context/foundation/roadmaps/README.md"), notes)

    def test_sync_settles_a_queued_roadmap_without_an_active_one(self) -> None:
        self.setup_queued()
        self.git("rm", "-q", "context/foundation/roadmap.md")
        self.git("commit", "-q", "-m", "close the active roadmap")
        self.git("push", "-q", "origin", "main")
        self.archive_on_branch("fuzzy-search", "fuzzy-search", ["- **Status:** done"])
        self.git("merge", "-q", "--no-ff", "-m", "m1", "fuzzy-search")
        self.git("push", "-q", "origin", "main")
        result = self.run_py(SCRIPT, "sync", "--push")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("SV-1 done", result.stdout)

    def merge_one(self, handoff: list[str], config_extra: dict | None = None) -> str:
        """Merge only `search-titles` with `handoff`, run the sync, and return WK-1's row on origin."""
        self.setup_main()
        if config_extra:
            config = {"mode": "autonomous", "mainBranch": "main", "worktree": {"cloudState": "action"}, **config_extra}
            self.write("context/workflow.json", json.dumps(config) + "\n")
            self.git("commit", "-q", "-am", "config")
            self.git("push", "-q", "origin", "main")
        self.archive_on_branch("search-titles", "search-titles", handoff)
        self.git("merge", "-q", "--no-ff", "-m", "merge search-titles", "search-titles")
        self.git("push", "-q", "origin", "main")
        result = self.run_py(SCRIPT, "sync", "--push")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.roadmap_text = self.origin_file("context/foundation/roadmap.md")
        return next(line for line in self.roadmap_text.splitlines() if line.startswith("| **WK-1**"))

    def test_sync_reads_a_handoff_written_without_bold_keys(self) -> None:
        row = self.merge_one(["- Status: done_code (2026-12-14; waiting: release)",
                              "- Done: a title search finds the page, wrapped over",
                              "  two lines",
                              "- Owner step: set SEARCH_KEY in production (secret only the owner has)",
                              "  - why: only the owner holds the key",
                              "- Before the next release: check the search on staging"])
        # The sync stamps the row with the day of the merge, not the handoff's date, so the test holds on any day.
        self.assertRegex(row, r"\| done_code \(\d{4}-\d{2}-\d{2}; waiting: release\) \|$")
        self.assertIn("- **WK-1** `search-titles`: a title search finds the page, wrapped over; archived in",
                      self.roadmap_text)
        self.assertIn("- [ ] **WK-1**: owner step: set SEARCH_KEY in production (secret only the owner has)",
                      self.roadmap_text)
        self.assertIn("- [ ] check the search on staging (**WK-1**)", self.roadmap_text)
        state = json.loads(self.origin_file("context/state.json"))
        self.assertTrue(any("SEARCH_KEY" in entry["text"] for entry in state["owner_queue"]))

    def test_sync_without_a_status_waits_for_the_release_when_the_owner_releases(self) -> None:
        row = self.merge_one(["- Done: a title search finds the page"])
        self.assertRegex(row, r"\| done_code \(\d{4}-\d{2}-\d{2}; waiting: release\) \|$")

    def test_sync_without_a_status_is_done_when_the_project_releases_itself(self) -> None:
        row = self.merge_one(["- Done: a title search finds the page"], {"release": {"owner": False}})
        self.assertTrue(row.endswith("| autonomous | done |"), row)

    def test_an_indented_field_is_not_read_as_a_handoff_key(self) -> None:
        row = self.merge_one(["- **Status:** done", "- **Owner step:** rotate the key",
                              "  - done: the key is rotated"])
        self.assertTrue(row.endswith("| autonomous | done |"), row)
        self.assertNotIn("- **WK-1** `search-titles`: the key is rotated", self.roadmap_text)

    def test_sync_with_nothing_merged_only_refreshes_a_stale_state(self) -> None:
        self.setup_main()
        self.write("context/state.json", "{}\n")
        self.git("commit", "-q", "-am", "break the state")
        self.git("push", "-q", "origin", "main")
        result = self.run_py(SCRIPT, "sync", "--push")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("docs(roadmap): sync after merge: context/state.json", result.stdout)
        self.assertEqual(self.origin_file("context/foundation/roadmap.md"), ROADMAP)

    def test_sync_dry_run_commits_nothing(self) -> None:
        self.setup_main()
        self.merge_both()
        head = self.git("rev-parse", "HEAD")
        result = self.run_py(SCRIPT, "sync", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("settles WK-1 done", result.stdout)
        self.assertEqual(self.git("rev-parse", "HEAD"), head)

    def test_sync_rejects_unknown_arguments(self) -> None:
        self.setup_main()
        result = self.run_py(SCRIPT, "sync", "--force")
        self.assertNotEqual(result.returncode, 0)

    # ------------------------------------------------------------ session commands in action mode

    def test_cloud_session_commands_commit_nothing(self) -> None:
        self.setup_main()
        self.git("checkout", "-q", "-b", "search-titles")
        head = self.git("rev-parse", "HEAD")
        for args in (("open", "search-titles"), ("stage", "search-titles", "plan"), ("ready", "search-titles"),
                     ("done", "search-titles")):
            result = self.run_py(SCRIPT, *args, cloud=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("roadmap-sync workflow", result.stdout)
        self.assertEqual(self.git("rev-parse", "HEAD"), head)
        self.assertEqual(self.git("ls-remote", self.origin, "refs/heads/main").split()[0],
                         self.git("rev-parse", "main").strip())

    # ------------------------------------------------------------ doctor

    def test_doctor_notes_a_stale_state_in_action_mode_and_fails_when_strict(self) -> None:
        self.setup_main()
        self.write("context/foundation/roadmap.md", ROADMAP.replace("a title search finds the page | —",
                                                                     "a title search finds any page | —", 1))
        relaxed = self.run_py(DOCTOR)
        self.assertEqual(relaxed.returncode, 0, relaxed.stdout)
        self.assertIn("note state-stale", relaxed.stdout.replace("note  ", "note "))
        strict = self.run_py(DOCTOR, "--strict-state")
        self.assertEqual(strict.returncode, 1, strict.stdout)
        self.assertIn("FAIL state-stale", strict.stdout)

    def commit_state_on_branch(self, branch: str) -> None:
        """A bump pull request that regenerated and committed context/state.json (the 0.53.0 routine)."""
        self.git("checkout", "-q", "-b", branch, "main")
        self.write("package.json", '{"devDependencies": {"@softure-ai/skills": "0.54.0"}}\n')
        state = json.loads(self.git("show", "main:context/state.json"))
        state["updated_at"] = "2026-01-05T00:00:00Z"
        self.write("context/state.json", json.dumps(state, indent=2) + "\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "chore(deps): bump SOFTURE packages")

    def test_doctor_fails_on_a_branch_that_commits_the_state_against_its_base(self) -> None:
        self.setup_main()
        self.commit_state_on_branch("bump")
        result = self.run_py(DOCTOR, "--base", "main")
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("FAIL state-written-on-branch context/state.json", result.stdout)
        self.assertNotIn("state-written-on-branch", self.run_py(DOCTOR).stdout, "without a base it is not checked")
        # Restoring the file from where the branch left main settles it.
        self.git("checkout", "main", "--", "context/state.json")
        self.git("commit", "-q", "-m", "restore state")
        settled = self.run_py(DOCTOR, "--base", "main")
        self.assertNotIn("state-written-on-branch", settled.stdout)

    def test_doctor_passes_an_item_branch_that_merged_main_after_sync_commits(self) -> None:
        self.setup_main()
        self.archive_on_branch("export-pages", "export-pages", ["- **Status:** done"])
        self.archive_on_branch("search-titles", "search-titles", ["- **Status:** done"])
        self.git("merge", "-q", "--no-ff", "-m", "merge search-titles", "search-titles")
        self.git("push", "-q", "origin", "main")
        self.assertEqual(self.run_py(SCRIPT, "sync", "--push").returncode, 0)
        self.git("pull", "-q", "origin", "main")
        self.git("checkout", "-q", "export-pages")
        self.git("merge", "-q", "--no-edit", "main")
        result = self.run_py(DOCTOR, "--base", "main")
        self.assertNotIn("state-written-on-branch", result.stdout)

    def ci_env(self) -> dict:
        return {"GITHUB_ACTIONS": "true", "GITHUB_EVENT_NAME": "pull_request", "GITHUB_BASE_REF": "main"}

    def test_doctor_fails_in_a_shallow_pull_request_run_that_changes_the_state(self) -> None:
        """GitHub's checkout: the merge commit alone (depth 1), no base branch; the doctor fetches the base."""
        self.setup_main()
        for branch, touch_state in (("bump", True), ("item", False)):
            with self.subTest(branch=branch):
                self.git("checkout", "-q", "main")
                if touch_state:
                    self.commit_state_on_branch(branch)
                else:
                    self.archive_on_branch(branch, "search-titles", ["- **Status:** done"])
                self.git("checkout", "-q", "--detach", "main")
                self.git("merge", "-q", "--no-ff", "-m", f"Merge {branch} into main", branch)
                self.git("push", "-q", "origin", f"HEAD:refs/pull/{branch}/merge")
                self.git("checkout", "-q", "main")
                clone = os.path.join(self._tmp.name, f"ci-{branch}")
                os.makedirs(clone)
                self.git("init", "-q", cwd=clone)
                self.git("remote", "add", "origin", "file://" + self.origin, cwd=clone)
                self.git("fetch", "-q", "--depth=1", "origin", f"refs/pull/{branch}/merge", cwd=clone)
                self.git("checkout", "-q", "FETCH_HEAD", cwd=clone)
                result = self.run_py(DOCTOR, extra=self.ci_env(), cwd=clone)
                if touch_state:
                    self.assertEqual(result.returncode, 1, result.stdout)
                    self.assertIn("FAIL state-written-on-branch context/state.json", result.stdout)
                    self.assertIn("context-doctor failure codes: state-written-on-branch (1)", result.stdout)
                else:
                    self.assertNotIn("state-written-on-branch", result.stdout)
                    self.assertEqual(result.returncode, 0, result.stdout)

    def pull_request_checkout(self, branch: str, depth: int, move_base: bool = False) -> str:
        """GitHub's pull-request checkout of `branch`: its merge commit at `depth`, from an origin the run cannot
        fetch from afterwards (a private repository checked out with `persist-credentials: false`). With
        `move_base` the base branch moves on after GitHub built the merge commit."""
        self.git("checkout", "-q", "--detach", "main")
        self.git("merge", "-q", "--no-ff", "-m", f"Merge {branch} into main", branch)
        self.git("push", "-q", "origin", f"HEAD:refs/pull/{branch}/merge")
        self.git("checkout", "-q", "main")
        if move_base:
            self.write(f"src/later-{branch}.txt", "a later commit on main\n")
            self.git("add", "-A")
            self.git("commit", "-q", "-m", "later on main")
            self.git("push", "-q", "origin", "main")
        clone = os.path.join(self._tmp.name, f"ci-{branch}-{depth}")
        os.makedirs(clone)
        self.git("init", "-q", cwd=clone)
        self.git("remote", "add", "origin", "file://" + self.origin, cwd=clone)
        self.git("fetch", "-q", f"--depth={depth}", "origin", f"refs/pull/{branch}/merge", cwd=clone)
        self.git("checkout", "-q", "FETCH_HEAD", cwd=clone)
        self.git("remote", "set-url", "origin", "file://" + os.path.join(self._tmp.name, "no-access.git"), cwd=clone)
        return clone

    def test_doctor_fails_a_depth_1_pull_request_run_that_cannot_read_the_base(self) -> None:
        """The note of 0.54.0 passed this run green; a gate that cannot look now fails and names the fix (#158)."""
        self.setup_main()
        self.archive_on_branch("item", "search-titles", ["- **Status:** done"])
        clone = self.pull_request_checkout("item", depth=1)
        result = self.run_py(DOCTOR, extra=self.ci_env(), cwd=clone)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("FAIL state-written-on-branch context/state.json: cannot tell what this pull request changed",
                      result.stdout)
        self.assertIn("fetch-depth: 2", result.stdout)
        self.assertIn("fetching it failed (", result.stdout, "the fetch error is reported")
        local = self.run_py(DOCTOR, "--base", "main", cwd=clone)
        self.assertNotIn("FAIL state-written-on-branch", local.stdout, "a local --base run keeps the note")

    def test_doctor_reads_the_merge_parent_in_a_depth_2_run_without_fetching(self) -> None:
        """`fetch-depth: 2` holds the base tip; no credentials, no base ref, and a base that moved on since."""
        self.setup_main()
        self.commit_state_on_branch("bump")
        self.git("checkout", "-q", "main")
        self.archive_on_branch("item", "search-titles", ["- **Status:** done"])
        for branch, touch_state in (("bump", True), ("item", False)):
            with self.subTest(branch=branch):
                clone = self.pull_request_checkout(branch, depth=2, move_base=True)
                env = {**self.ci_env(), "GITHUB_BASE_REF": ""}
                result = self.run_py(DOCTOR, extra=env, cwd=clone)
                if touch_state:
                    self.assertEqual(result.returncode, 1, result.stdout)
                    self.assertIn("FAIL state-written-on-branch context/state.json: worktree.cloudState", result.stdout)
                else:
                    self.assertNotIn("state-written-on-branch", result.stdout)
                    self.assertEqual(result.returncode, 0, result.stdout)

    def test_doctor_asks_for_fetch_depth_2_on_the_doctor_checkout_in_action_mode(self) -> None:
        self.setup_main()
        job = ("on:\n  pull_request:\n  push:\n    branches: [main]\njobs:\n  context-doctor:\n"
               "    runs-on: ubuntu-latest\n    steps:\n      - uses: actions/checkout@abc # v7.0.1\n{with}"
               "      - run: npx --yes --ignore-scripts --package @softure-ai/skills@0.55.0 softure-skills doctor\n")
        for with_block, flagged in (("", True), ("        with:\n          persist-credentials: false\n", True),
                                    ("        with:\n          fetch-depth: 1\n", True),
                                    ("        with:\n          fetch-depth: 2\n", False),
                                    ("        with:\n          fetch-depth: 0\n", False)):
            with self.subTest(with_block=with_block):
                self.write(".github/workflows/doctor.yml", job.format(**{"with": with_block}))
                result = self.run_py(DOCTOR)
                found = "FAIL ci-doctor-checkout-depth .github/workflows/doctor.yml" in result.stdout
                self.assertEqual(found, flagged, result.stdout)
        self.write(".github/workflows/doctor.yml", job.format(**{"with": ""}))
        self.write("context/workflow.json", json.dumps({"mode": "autonomous", "mainBranch": "main"}) + "\n")
        self.assertNotIn("ci-doctor-checkout-depth", self.run_py(DOCTOR).stdout, "other modes are not checked")

    def test_doctor_ignores_a_branch_state_outside_action_mode_and_on_a_push_run(self) -> None:
        self.setup_main()
        self.commit_state_on_branch("bump")
        push_run = self.run_py(DOCTOR, extra={**self.ci_env(), "GITHUB_EVENT_NAME": "push"})
        self.assertNotIn("state-written-on-branch", push_run.stdout)
        self.write("context/workflow.json", json.dumps({"mode": "autonomous", "mainBranch": "main"}) + "\n")
        self.git("commit", "-q", "-am", "leave action mode")
        self.assertNotIn("state-written-on-branch", self.run_py(DOCTOR, "--base", "main").stdout)

    def test_state_write_staged_writes_nothing_in_action_mode(self) -> None:
        self.setup_main()
        self.git("checkout", "-q", "-b", "roadmap-edit")
        self.write("context/foundation/roadmap.md", ROADMAP.replace("pages export as PDF", "pages export as PDF/A"))
        self.git("add", "-A")
        before = self.git("show", "HEAD:context/state.json")
        script = os.path.join(ROOT, "skills", "softure-doctor", "scripts", "context_state.py")
        result = self.run_py(script, "write", "--staged")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("not written", result.stdout)
        self.assertEqual(self.git("diff", "--cached", "--name-only").split(), ["context/foundation/roadmap.md"])
        with open(os.path.join(self.repo, "context/state.json"), encoding="utf-8") as fh:
            self.assertEqual(fh.read(), before)
        # A plain `write` (a person regenerating it on purpose) still writes.
        self.assertEqual(self.run_py(script, "write").returncode, 0)
        self.assertIn("context/state.json", self.git("status", "--porcelain"))

    def test_doctor_fails_without_a_sync_workflow(self) -> None:
        self.setup_main(workflow=False)
        result = self.run_py(DOCTOR)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("FAIL roadmap-sync-missing .github/workflows", result.stdout)

    def test_doctor_fails_on_the_pull_request_that_archives_without_a_handoff(self) -> None:
        self.setup_main()
        self.archive_on_branch("export-pages", "export-pages", None)
        self.git("checkout", "-q", "export-pages")
        on_branch = self.run_py(DOCTOR)
        self.assertEqual(on_branch.returncode, 1, on_branch.stdout)
        self.assertIn("FAIL archive-handoff-missing context/archive/2026-01-01-export-pages/change.md: WK-2 "
                      "(context/foundation/roadmap.md)", on_branch.stdout)
        # The sync refuses the very same row after the merge: the two agree.
        self.git("checkout", "-q", "main")
        self.git("merge", "-q", "--no-ff", "-m", "merge export-pages", "export-pages")
        self.git("push", "-q", "origin", "main")
        sync = self.run_py(SCRIPT, "sync", "--push")
        self.assertEqual(sync.returncode, 1, sync.stdout)
        self.assertIn("has no `## Roadmap handoff`; the row stays as it is", sync.stdout + sync.stderr)

    def test_doctor_passes_an_archive_with_a_handoff_and_a_settled_row_without_one(self) -> None:
        self.setup_main()
        self.archive_on_branch("search-titles", "search-titles", ["- Status: done"])
        self.git("checkout", "-q", "search-titles")
        # WK-3 is done: an older archive without the section (cloudState "branch" days) stays quiet.
        self.write("context/archive/2025-12-01-old-item/change.md", change_md("old-item", "archived"))
        result = self.run_py(DOCTOR)
        self.assertNotIn("archive-handoff-missing", result.stdout)

    def test_doctor_ignores_a_missing_handoff_outside_action_mode(self) -> None:
        self.setup_main()
        self.archive_on_branch("export-pages", "export-pages", None)
        self.git("checkout", "-q", "export-pages")
        self.write("context/workflow.json", json.dumps({"mode": "autonomous", "mainBranch": "main"}) + "\n")
        result = self.run_py(DOCTOR)
        self.assertNotIn("archive-handoff-missing", result.stdout)

    def test_doctor_and_sync_read_a_handoff_line_the_same_way(self) -> None:
        sys.path.insert(0, os.path.dirname(SCRIPT))
        import importlib.util
        spec = importlib.util.spec_from_file_location("wt_roadmap", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module.HANDOFF_RE.pattern, context_state.HANDOFF_LINE_RE.pattern)
        self.assertEqual(module.PLAIN_HANDOFF_RE.pattern, context_state.PLAIN_HANDOFF_LINE_RE.pattern)
        self.assertEqual(module.PLAIN_HANDOFF_RE.flags, context_state.PLAIN_HANDOFF_LINE_RE.flags)
        self.assertFalse(context_state.has_roadmap_handoff("## Roadmap handoff\n\n## Notes\n- **Status:** done\n"))
        self.assertTrue(context_state.has_roadmap_handoff("## Roadmap handoff\n- **Done:** shipped\n"))

    def test_doctor_ignores_the_sync_outside_action_mode(self) -> None:
        self.setup_main(workflow=False)
        self.write("context/workflow.json", json.dumps({"mode": "autonomous", "mainBranch": "main"}) + "\n")
        result = self.run_py(DOCTOR)
        self.assertNotIn("roadmap-sync-missing", result.stdout)

    # ------------------------------------------------------------ installer

    def test_installer_subcommand_runs_the_sync(self) -> None:
        self.setup_main()
        self.merge_both()
        env = {**os.environ, **GIT_ENV}
        env.pop("CLAUDE_CODE_REMOTE", None)
        result = subprocess.run(["node", INSTALL, "roadmap-sync", "--push"], cwd=self.repo, env=env,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("WK-1 done", result.stdout)

    def test_installer_prints_the_sync_workflow_when_it_is_missing(self) -> None:
        self.setup_main(workflow=False)
        self.write(".github/workflows/doctor.yml", "jobs:\n  context-doctor:\n    runs-on: x\n")
        env = {**os.environ, **GIT_ENV, "CI": "true"}
        result = subprocess.run(["node", INSTALL, "--target", self.repo, "--dry-run"], cwd=self.repo, env=env,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("softure-skills roadmap-sync --push", result.stdout)
        self.assertIn("actions/workflows/doctor.yml/dispatches", result.stdout)
        self.assertIn("group: roadmap-sync", result.stdout)
        self.write(".github/workflows/roadmap-sync.yml", SYNC_WORKFLOW)
        again = subprocess.run(["node", INSTALL, "--target", self.repo, "--dry-run"], cwd=self.repo, env=env,
                               capture_output=True, text=True)
        self.assertNotIn("roadmap-sync --push", again.stdout)


    # ------------------------------------------------------------ deploy-key push (protected main branch)

    def set_sync_push(self, push: str) -> None:
        config = {"mode": "autonomous", "mainBranch": "main",
                  "worktree": {"cloudState": "action", "syncPush": push}}
        self.write("context/workflow.json", json.dumps(config) + "\n")

    def run_installer(self) -> subprocess.CompletedProcess:
        env = {**os.environ, **GIT_ENV, "CI": "true"}
        return subprocess.run(["node", INSTALL, "--target", self.repo, "--dry-run"], cwd=self.repo, env=env,
                              capture_output=True, text=True)

    def test_doctor_fails_when_a_deploy_key_sync_pushes_with_the_token(self) -> None:
        self.setup_main()
        self.set_sync_push("deploy-key")
        result = self.run_py(DOCTOR)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("FAIL roadmap-sync-push .github/workflows/roadmap-sync.yml", result.stdout)
        self.write(".github/workflows/roadmap-sync.yml", SYNC_WORKFLOW.replace(
            "    steps:\n", "    steps:\n      - uses: actions/checkout@v4\n        with:\n"
            "          ssh-key: ${{ secrets.ROADMAP_SYNC_DEPLOY_KEY }}\n"))
        self.assertNotIn("roadmap-sync-push", self.run_py(DOCTOR).stdout)

    def test_doctor_fails_on_an_unknown_sync_push(self) -> None:
        self.setup_main()
        self.set_sync_push("app")
        result = self.run_py(DOCTOR)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("FAIL roadmap-sync-push context/workflow.json", result.stdout)

    def test_doctor_accepts_the_token_sync_by_default(self) -> None:
        self.setup_main()
        self.assertNotIn("roadmap-sync-push", self.run_py(DOCTOR).stdout)
        self.set_sync_push("token")
        self.assertNotIn("roadmap-sync-push", self.run_py(DOCTOR).stdout)

    def test_installer_prints_the_deploy_key_workflow_and_the_owner_steps(self) -> None:
        self.setup_main(workflow=False)
        self.set_sync_push("deploy-key")
        self.git("remote", "set-url", "origin", "git@github.com:acme/notes.git")
        result = self.run_installer()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ssh-key: ${{ secrets.ROADMAP_SYNC_DEPLOY_KEY }}", result.stdout)
        self.assertIn("contents: read", result.stdout)
        self.assertNotIn("contents: write", result.stdout)
        self.assertNotIn("/dispatches", result.stdout)
        self.assertIn("https://github.com/acme/notes/settings/keys/new", result.stdout)
        self.assertIn("https://github.com/acme/notes/settings/secrets/actions/new: name ROADMAP_SYNC_DEPLOY_KEY",
                      result.stdout)
        self.assertIn('add "Deploy keys" to the bypass list', result.stdout)

    def test_installer_asks_to_replace_a_token_sync_when_the_deploy_key_is_set(self) -> None:
        self.setup_main()
        self.set_sync_push("deploy-key")
        result = self.run_installer()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('worktree.syncPush is "deploy-key" but the roadmap-sync workflow pushes without', result.stdout)
        self.assertIn("ssh-key: ${{ secrets.ROADMAP_SYNC_DEPLOY_KEY }}", result.stdout)

    def test_installer_keeps_the_token_workflow_by_default(self) -> None:
        self.setup_main(workflow=False)
        result = self.run_installer()
        self.assertIn("contents: write", result.stdout)
        self.assertIn("/dispatches", result.stdout)
        self.assertNotIn("ROADMAP_SYNC_DEPLOY_KEY", result.stdout)

    def test_installer_pins_the_actions_of_the_printed_workflows_to_a_commit_sha(self) -> None:
        """The sync job holds a token that can push to the main branch: a movable tag must not run with it."""
        self.setup_main(workflow=False)
        result = self.run_installer()
        uses = re.findall(r"uses: (\S+)", result.stdout)
        self.assertTrue(uses, result.stdout)
        for action in uses:
            self.assertRegex(action, r"^[\w.-]+/[\w.-]+@[0-9a-f]{40}$")

    def test_installer_does_not_pin_a_node20_release_of_actions_checkout(self) -> None:
        """actions/checkout up to v4 runs on Node.js 20, which GitHub deprecated on its runners (v5+ run on Node.js 24)."""
        self.setup_main(workflow=False)
        result = self.run_installer()
        tags = re.findall(r"uses: actions/checkout@[0-9a-f]{40} # v(\d+)\.", result.stdout)
        self.assertTrue(tags, result.stdout)
        for major in tags:
            self.assertGreaterEqual(int(major), 5, result.stdout)

    def test_installer_runs_npx_without_install_scripts(self) -> None:
        """Both printed workflows fetch the pinned package with `--ignore-scripts` (#151); the doctor accepts that form
        and notes the older one."""
        self.setup_main(workflow=False)
        result = self.run_installer()
        npx = re.findall(r"npx [^\n]*", result.stdout)
        self.assertTrue(any("roadmap-sync --push" in line for line in npx), result.stdout)
        self.assertTrue(any(line.endswith("softure-skills doctor") for line in npx), result.stdout)
        for line in npx:
            if "--package" in line:
                self.assertTrue(line.startswith("npx --yes --ignore-scripts --package @softure-ai/skills@"), line)
        self.write(".github/workflows/roadmap-sync.yml", SYNC_WORKFLOW.replace(
            "npx softure-skills roadmap-sync --push",
            "npx --yes --ignore-scripts --package @softure-ai/skills@0.52.0 softure-skills roadmap-sync --push"))
        clean = self.run_py(DOCTOR)
        self.assertNotIn("ci-npx-install-scripts", clean.stdout)
        self.assertNotIn("roadmap-sync-missing", clean.stdout)
        self.write(".github/workflows/roadmap-sync.yml", SYNC_WORKFLOW.replace(
            "npx softure-skills roadmap-sync --push",
            "npx --yes --package @softure-ai/skills@0.51.1 softure-skills roadmap-sync --push"))
        noted = self.run_py(DOCTOR)
        self.assertIn("note ci-npx-install-scripts .github/workflows/roadmap-sync.yml", noted.stdout.replace("note  ", "note "))
        self.assertNotIn("FAIL ci-npx-install-scripts", noted.stdout)


if __name__ == "__main__":
    unittest.main()
