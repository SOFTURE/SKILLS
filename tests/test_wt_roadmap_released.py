"""Tests for `wt-roadmap.py released <tag>`: settle the context after a release and its deploy.

    python3 -m unittest discover -s tests

Each test builds a throwaway repository on its main branch: a roadmap whose rows wait for a release, the archived
changes behind them, and a tag that carries some of them. The script runs locally (not as a cloud session).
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
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(ROOT, "skills", "softure-doctor", "scripts"))
import context_state  # noqa: E402
import doctor  # noqa: E402

GIT_ENV = {
    "GIT_AUTHOR_NAME": "test", "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "test", "GIT_COMMITTER_EMAIL": "test@example.com",
    "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
}


def roadmap(rows: list[tuple[str, str, str]], owner: list[str], release: list[str], archive_order: str = "at the end",
            done: list[str] | None = None) -> str:
    table = "".join(f"| **{rid}** | `{cid}` | {cid} works | — | autonomous | {status} |\n" for rid, cid, status in rows)
    blocks = "".join(f"### {rid}: {cid.title()}\n- **Change ID:** `{cid}`\n- **Status:** {status.replace('**', '')}\n\n"
                     for rid, cid, status in rows)
    return ("---\nproject: \"Shop\"\nroadmap: search\nversion: 1\nstatus: ready\nupdated: 2026-01-01\n---\n\n"
            "# Roadmap search: visitors find things\n\n"
            f"> - Archive roadmap: {archive_order}\n> - Release: at the end\n\n"
            "## At a glance\n\n| ID | Change | Outcome | Depends on | Mode | Status |\n"
            "| --- | --- | --- | --- | --- | --- |\n" + table + "\n## Items\n\n" + blocks
            + "## Before the next release\n" + "".join(f"{line}\n" for line in release)
            + "\n## Owner decisions and checks\n" + "".join(f"{line}\n" for line in owner)
            + "\n## Done\n" + "".join(f"{line}\n" for line in (done or [])))


class ReleasedTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = self._tmp.name
        self.git("init", "-q", "-b", "main")
        self.write("context/workflow.json", json.dumps({"mode": "autonomous", "mainBranch": "main"}) + "\n")
        self.write("context/changes/README.md", "# Changes\n")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def git(self, *args: str) -> str:
        return subprocess.run(["git", *args], cwd=self.repo, env={**os.environ, **GIT_ENV}, check=True,
                              capture_output=True, text=True).stdout

    def write(self, path: str, content: str) -> None:
        full = os.path.join(self.repo, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as fh:
            fh.write(content)

    def archive(self, change_id: str, date: str = "2026-01-02") -> None:
        self.write(f"context/archive/{date}-{change_id}/change.md",
                   f"---\nchange_id: {change_id}\nstatus: archived\n---\n# {change_id}\n\n## Notes\n"
                   f"Archived {date}: {change_id} works.\n")

    def commit(self, message: str) -> str:
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD").strip()

    def run_script(self, *args: str) -> subprocess.CompletedProcess:
        env = {**os.environ, **GIT_ENV}
        env.pop("CLAUDE_CODE_REMOTE", None)
        return subprocess.run([sys.executable, SCRIPT, *args], cwd=self.repo, env=env, capture_output=True, text=True)

    def show(self, path: str) -> str:
        return self.git("show", f"HEAD:{path}")

    def state(self) -> dict:
        return json.loads(self.show("context/state.json"))

    def test_released_settles_the_rows_and_entries_the_tag_carries(self) -> None:
        self.write("context/foundation/roadmap.md", roadmap(
            [("WK-8", "search-titles", "done_code (2026-01-02; waiting: release)"),
             ("WK-9", "search-filters", "done_code (2026-01-03; waiting: release)"),
             ("WK-7", "search-index", "done_code (2026-01-02; waiting: release; owner step: set INDEX_KEY)")],
            owner=["- [ ] **WK-8**: run the release once the copy is final",
                   "- [ ] **WK-9**: deploy after the filters are reviewed",
                   "- [ ] **WK-5**: pick the ranking provider. Gates WK-5."],
            release=["- [ ] Set `SEARCH_URL` in production (**WK-8**)",
                     "- [ ] Rebuild the filter index (**WK-9**)"],
            done=["- **WK-8** `search-titles`: titles are found; archived in `archive/2026-01-02-search-titles/`"]))
        self.archive("search-titles")
        self.archive("search-index")
        self.commit("WK-8 and WK-7 merged")
        self.git("tag", "-a", "v1.2.0", "-m", "v1.2.0")
        self.archive("search-filters", "2026-01-03")
        self.commit("WK-9 merged after the release")

        result = self.run_script("released", "v1.2.0")
        self.assertEqual(result.returncode, 0, result.stderr)
        text = self.show("context/foundation/roadmap.md")
        self.assertIn("| autonomous | done |", text.split("**WK-8**", 1)[1].splitlines()[0])
        self.assertRegex(text, r"\| \*\*WK-9\*\* .*\| done_code \(2026-01-03; waiting: release\) \|")
        self.assertRegex(text, r"\| \*\*WK-7\*\* .*\| done_code \(2026-01-02; waiting: owner step: set INDEX_KEY\) \|")
        self.assertIn("- **Change ID:** `search-titles`\n- **Status:** done\n", text)
        self.assertIn("titles are found; released: v1.2.0; archived in", text)
        self.assertIn("- [x] **WK-8**: run the release once the copy is final — done: v1.2.0", text)
        self.assertIn("- [x] Set `SEARCH_URL` in production (**WK-8**) — done: v1.2.0", text)
        self.assertIn("- [ ] **WK-9**: deploy after the filters are reviewed", text)
        self.assertIn("- [ ] Rebuild the filter index (**WK-9**)", text)
        self.assertIn("- [ ] **WK-5**: pick the ranking provider.", text)
        self.assertTrue(os.path.exists(os.path.join(self.repo, "context/foundation/roadmap.md")))  # WK-9 is open

        files = sorted(self.git("show", "--name-only", "--format=", "HEAD").split())
        self.assertEqual(files, ["context/foundation/roadmap.md", "context/state.json"])
        self.assertIsNone(context_state.staleness(context_state.GitReader(self.repo, "HEAD")))
        texts = [entry["text"] for entry in self.state()["owner_queue"]]
        self.assertEqual(self.state()["release_pending"]["items"], ["WK-9"])
        self.assertFalse(any("WK-8" in text for text in texts), texts)
        self.assertEqual(self.git("status", "--porcelain"), "")

        again = self.run_script("released", "v1.2.0")
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertIn("nothing to commit", again.stdout)

    def test_released_closes_a_finished_roadmap_ordered_to_be_archived(self) -> None:
        self.write("context/foundation/roadmap.md", roadmap(
            [("WK-1", "search-index", "done"),
             ("WK-8", "search-titles", "done_code (2026-01-02; waiting: release)")],
            owner=["- [x] **WK-1**: decided the engine.", "- [ ] **WK-8**: release word for the titles"],
            release=["- [ ] Set `SEARCH_URL` in production (**WK-8**)"]))
        self.archive("search-index", "2026-01-01")
        first = self.commit("WK-1 merged")
        self.archive("search-titles")
        second = self.commit("WK-8 merged")
        self.git("tag", "-a", "v1.2.0", "-m", "v1.2.0")

        result = self.run_script("released", "v1.2.0")
        self.assertEqual(result.returncode, 0, result.stderr)
        tree = self.git("ls-tree", "-r", "--name-only", "HEAD", "context/foundation").split()
        self.assertNotIn("context/foundation/roadmap.md", tree)
        archived = [path for path in tree if re.match(r"context/foundation/archive/\d{4}-\d{2}-\d{2}-roadmap\.md$", path)]
        self.assertEqual(len(archived), 1, tree)
        text = self.show(archived[0])
        self.assertIn("## Summary", text)
        self.assertIn("| ID | Item | What changed | Merge |", text)
        self.assertIn(f"| **WK-1** | `search-index` | search-index works | {first[:8]} |", text)
        self.assertIn(f"| **WK-8** | `search-titles` | search-titles works | {second[:8]} |", text)
        self.assertRegex(text, r"(?m)^Release: v1\.2\.0 \(\d{4}-\d{2}-\d{2}\)$")
        self.assertNotIn("- [ ]", text)
        self.assertIn("docs(roadmap): close search", self.git("log", "-1", "--format=%s"))

        state = self.state()
        self.assertIsNone(state["active_roadmap"])
        self.assertEqual(state["last_release"]["version"], "v1.2.0")
        self.assertEqual(state["owner_queue"], [])
        reader = context_state.GitReader(self.repo, "HEAD")
        self.assertIsNone(context_state.staleness(reader))
        self.assertEqual([f.code for f in doctor.run_checks(reader, None) if f.severity == "fail"], [])
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_released_settles_a_row_carried_to_an_item_it_closes(self) -> None:
        """The release makes WK-8 done and closes its roadmap; the later row carried to WK-8 settles in the same
        commit, pointing at the archive the item now lives in (#132)."""
        self.finished_roadmap()
        self.write("context/foundation/roadmaps/roadmap-later.md",
                   "---\nproject: \"Shop\"\nroadmap: later\nversion: 1\nstatus: waiting\nbacklog: null\n"
                   "trigger: \"the owner picks an item up\"\n---\n\n# Roadmap later\n\n## At a glance\n\n"
                   "| ID | Change | Outcome | Depends on | Mode | Status |\n| --- | --- | --- | --- | --- | --- |\n"
                   "| **LA-1** | `titles-later` | titles found | — | autonomous | carried (to roadmap.md WK-8, #3) |\n"
                   "| **LA-2** | `other-later` | other | — | autonomous | proposed |\n")
        self.commit("WK-8 merged")
        self.git("tag", "-a", "v1.2.0", "-m", "v1.2.0")
        result = self.run_script("released", "v1.2.0")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("settled LA-1 done (carried)", result.stdout)
        archived = [path for path in self.git("ls-tree", "-r", "--name-only", "HEAD", "context/foundation").split()
                    if re.match(r"context/foundation/archive/\d{4}-\d{2}-\d{2}-roadmap\.md$", path)]
        self.assertEqual(len(archived), 1)
        later = self.show("context/foundation/roadmaps/roadmap-later.md")
        where = archived[0][len("context/foundation/"):]
        self.assertIn(f"| done (in {where} WK-8, #3) |", later)
        reader = context_state.GitReader(self.repo, "HEAD")
        self.assertIsNone(context_state.staleness(reader))
        self.assertEqual([f.code for f in doctor.run_checks(reader, None) if f.severity == "fail"], [])

    def test_released_settles_a_legacy_carried_row(self) -> None:
        """#134: a hand-written `carried -> WK-8` row settles with the release like the standard form."""
        self.finished_roadmap()
        self.write("context/foundation/roadmaps/roadmap-later.md",
                   "---\nproject: \"Shop\"\nroadmap: later\nversion: 1\nstatus: waiting\nbacklog: null\n"
                   "trigger: \"the owner picks an item up\"\n---\n\n# Roadmap later\n\n## At a glance\n\n"
                   "| ID | Change | Outcome | Depends on | Mode | Status |\n| --- | --- | --- | --- | --- | --- |\n"
                   "| **LA-1** | `titles-later` | titles found | — | autonomous | carried -> WK-8 |\n"
                   "| **LA-2** | `other-later` | other | — | autonomous | proposed |\n")
        self.commit("WK-8 merged")
        self.git("tag", "-a", "v1.2.0", "-m", "v1.2.0")
        result = self.run_script("released", "v1.2.0")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("settled LA-1 done (carried)", result.stdout)
        later = self.show("context/foundation/roadmaps/roadmap-later.md")
        self.assertRegex(later, r"\| done \(in archive/\d{4}-\d{2}-\d{2}-roadmap\.md WK-8\) \|")
        reader = context_state.GitReader(self.repo, "HEAD")
        self.assertEqual([f.code for f in doctor.run_checks(reader, None) if f.severity == "fail"], [])

    def queue_later_roadmap(self, link: str = "frontmatter") -> None:
        """A queued roadmap `later` whose only item already has its open change in `context/changes/`."""
        self.write("context/foundation/roadmaps/roadmap-later.md",
                   "---\nproject: \"Shop\"\nroadmap: later\nversion: 1\nstatus: waiting\nbacklog: null\n"
                   "trigger: \"the owner at the computer\"\n---\n\n# Roadmap later\n\n## At a glance\n\n"
                   "| ID | Change | Outcome | Depends on | Mode | Status |\n| --- | --- | --- | --- | --- | --- |\n"
                   "| **LA-1** | `bucket-credentials` | the bucket has its token | — | autonomous | "
                   "blocked (owner at the computer) |\n")
        meta = "roadmap_item: LA-1\nroadmap: later\n" if link == "frontmatter" else ""
        self.write("context/changes/bucket-credentials/change.md",
                   f"---\nchange_id: bucket-credentials\nstatus: new\n{meta}---\n\n## Intent\nThe token.\n")

    def finished_roadmap(self) -> None:
        self.write("context/foundation/roadmap.md", roadmap(
            [("WK-8", "search-titles", "done_code (2026-01-02; waiting: release)")], owner=[], release=[]))
        self.archive("search-titles")

    def test_released_closes_the_roadmap_beside_a_queued_roadmaps_open_change(self) -> None:
        for link in ("frontmatter", "row"):
            with self.subTest(link=link):
                self.tearDown()
                self.setUp()
                self.finished_roadmap()
                self.queue_later_roadmap(link)
                self.commit("WK-8 merged, LA-1 queued")
                self.git("tag", "v1.2.0")
                result = self.run_script("released", "v1.2.0")
                self.assertEqual(result.returncode, 0, result.stderr)
                tree = self.git("ls-tree", "-r", "--name-only", "HEAD", "context").split()
                self.assertNotIn("context/foundation/roadmap.md", tree)
                self.assertTrue(any(re.match(r"context/foundation/archive/\d{4}-\d{2}-\d{2}-roadmap\.md$", path)
                                    for path in tree), tree)
                self.assertIn("context/changes/bucket-credentials/change.md", tree)
                self.assertIn("context/foundation/roadmaps/roadmap-later.md", tree)
                self.assertNotIn("archive them first", result.stdout + result.stderr)

    def test_released_keeps_the_roadmap_open_while_an_unlinked_change_is_left(self) -> None:
        self.finished_roadmap()
        self.queue_later_roadmap()
        self.write("context/changes/stray-fix/change.md", "---\nchange_id: stray-fix\nstatus: new\n---\n")
        self.commit("WK-8 merged, a stray change left")
        self.git("tag", "v1.2.0")
        result = self.run_script("released", "v1.2.0")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("| autonomous | done |", self.show("context/foundation/roadmap.md"))
        self.assertIn("context/changes/ holds stray-fix (archive them first)", result.stdout + result.stderr)

    def test_released_leaves_a_roadmap_without_the_archive_order_open(self) -> None:
        self.write("context/foundation/roadmap.md", roadmap(
            [("WK-8", "search-titles", "done_code (2026-01-02; waiting: release)")], owner=[], release=[],
            archive_order="no"))
        self.archive("search-titles")
        self.commit("WK-8 merged")
        self.git("tag", "v1.2.0")
        result = self.run_script("released", "v1.2.0")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("| autonomous | done |", self.show("context/foundation/roadmap.md"))

    def test_released_records_the_release_of_a_roadmap_closed_before_it(self) -> None:
        closed = roadmap([("WK-8", "search-titles", "done_code (2026-01-02; waiting: release)")], owner=[],
                         release=["- [ ] Set `SEARCH_URL` in production (**WK-8**)"])
        closed += ("\n## Summary\n\n| ID | Item | What changed | Merge |\n| --- | --- | --- | --- |\n"
                   "| **WK-8** | `search-titles` | titles are found | abc12345 |\n\nintegration: covered by the release\n")
        self.write("context/foundation/archive/2026-01-03-roadmap.md", closed)
        self.archive("search-titles")
        self.commit("closed before the release")
        self.git("tag", "-a", "v1.2.0", "-m", "v1.2.0")
        self.assertIn("SEARCH_URL", json.dumps(context_state.build_state(context_state.GitReader(self.repo, "HEAD"))))

        result = self.run_script("released", "v1.2.0")
        self.assertEqual(result.returncode, 0, result.stderr)
        text = self.show("context/foundation/archive/2026-01-03-roadmap.md")
        self.assertRegex(text, r"\| \*\*WK-8\*\* .*\| done \|")
        self.assertIn("- [x] Set `SEARCH_URL` in production (**WK-8**) — done: v1.2.0", text)
        self.assertRegex(text, r"(?m)^Release: v1\.2\.0 \(\d{4}-\d{2}-\d{2}\)$")
        state = self.state()
        self.assertEqual(state["owner_queue"], [])
        self.assertEqual(state["last_release"]["version"], "v1.2.0")
        reader = context_state.GitReader(self.repo, "HEAD")
        self.assertEqual([f.code for f in doctor.run_checks(reader, None) if f.severity == "fail"], [])

    def test_released_settles_every_roadmap_closed_before_it(self) -> None:
        summary = ("\n## Summary\n\n| ID | Item | What changed | Merge |\n| --- | --- | --- | --- |\n"
                   "| **{rid}** | `{cid}` | works | abc12345 |\n\nintegration: covered by the release\n")
        shipped = roadmap([("WK-1", "search-index", "done")], owner=[], release=[])
        shipped += summary.format(rid="WK-1", cid="search-index") + "\nRelease: v1.1.0 (2026-01-01)\n"
        self.write("context/foundation/archive/2026-01-01-roadmap.md", shipped)
        self.archive("search-index", "2026-01-01")
        same_day = [("2026-01-03-roadmap.md", "WK-7", "search-titles"),
                    ("2026-01-03-roadmap-2.md", "WK-8", "search-filters"),
                    ("2026-01-03-roadmap-3.md", "WK-9", "search-ranking")]
        for name, rid, cid in same_day:
            closed = roadmap([(rid, cid, "done_code (2026-01-03; waiting: release)")], owner=[],
                             release=[f"- [ ] Rebuild the index for `{cid}` (**{rid}**)"])
            self.write(f"context/foundation/archive/{name}", closed + summary.format(rid=rid, cid=cid))
            self.archive(cid, "2026-01-03")
        self.commit("three roadmaps closed on one day")
        self.git("tag", "-a", "v1.2.0", "-m", "v1.2.0")
        queued = json.dumps(context_state.build_state(context_state.GitReader(self.repo, "HEAD"))["owner_queue"])
        for _, _, cid in same_day:
            self.assertIn(f"Rebuild the index for `{cid}`", queued)
        self.assertEqual([path.rsplit("/", 1)[-1] for path in
                          context_state.archived_roadmap_files(context_state.GitReader(self.repo, "HEAD"))],
                         ["2026-01-01-roadmap.md"] + [name for name, _, _ in same_day])

        result = self.run_script("released", "v1.2.0")
        self.assertEqual(result.returncode, 0, result.stderr)
        files = sorted(self.git("show", "--name-only", "--format=", "HEAD").split())
        self.assertEqual(files, sorted([f"context/foundation/archive/{name}" for name, _, _ in same_day]
                                       + ["context/state.json"]))
        for name, rid, cid in same_day:
            text = self.show(f"context/foundation/archive/{name}")
            self.assertRegex(text, rf"\| \*\*{rid}\*\* .*\| done \|")
            self.assertIn(f"- [x] Rebuild the index for `{cid}` (**{rid}**) — done: v1.2.0", text)
            self.assertRegex(text, r"(?m)^Release: v1\.2\.0 \(\d{4}-\d{2}-\d{2}\)$")
        self.assertNotIn("v1.2.0", self.show("context/foundation/archive/2026-01-01-roadmap.md"))
        state = self.state()
        self.assertEqual(state["owner_queue"], [])
        self.assertEqual(state["last_release"]["version"], "v1.2.0")
        self.assertEqual(state["last_release"]["source"], "context/foundation/archive/2026-01-03-roadmap-3.md")
        reader = context_state.GitReader(self.repo, "HEAD")
        self.assertIsNone(context_state.staleness(reader))
        self.assertEqual([f.code for f in doctor.run_checks(reader, None) if f.severity == "fail"], [])

        again = self.run_script("released", "v1.2.0")
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertIn("nothing to commit", again.stdout)

    def test_cloud_mode_fetches_the_tag_and_pushes_the_settle_to_origin(self) -> None:
        self.write("context/foundation/roadmap.md", roadmap(
            [("WK-8", "search-titles", "done_code (2026-01-02; waiting: release)"),
             ("WK-9", "search-filters", "ready")], owner=[], release=[]))
        self.archive("search-titles")
        self.commit("WK-8 merged")
        origin = tempfile.TemporaryDirectory()
        self.addCleanup(origin.cleanup)
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", origin.name], check=True, capture_output=True)
        self.git("remote", "add", "origin", origin.name)
        self.git("tag", "-a", "v1.2.0", "-m", "v1.2.0")
        self.git("push", "-q", "origin", "main", "v1.2.0")
        self.git("tag", "-d", "v1.2.0")  # the session's clone does not have the tag yet
        self.git("checkout", "-q", "-b", "claude/release")
        result = self.run_script("released", "v1.2.0", "--cloud")
        self.assertEqual(result.returncode, 0, result.stderr)
        pushed = subprocess.run(["git", "--git-dir", origin.name, "show", "main:context/foundation/roadmap.md"],
                                check=True, capture_output=True, text=True).stdout
        self.assertRegex(pushed, r"\*\*WK-8\*\* .*\| done \|")
        self.assertIsNone(context_state.staleness(context_state.GitReader(origin.name, "main")))

    def released_line(self, tag: str, committed: str, zone: str | None) -> str:
        """Release a lightweight `tag` on a commit dated `committed` (with its own offset); the recorded line."""
        config = {"mode": "autonomous", "mainBranch": "main", **({"timezone": zone} if zone else {})}
        self.write("context/workflow.json", json.dumps(config) + "\n")
        self.write("context/foundation/roadmap.md", roadmap(
            [("WK-8", "search-titles", "done_code (2026-01-02; waiting: release)")], owner=[], release=[]))
        self.archive("search-titles")
        self.git("add", "-A")
        subprocess.run(["git", "commit", "-q", "-m", "WK-8 merged on the forge"], cwd=self.repo, check=True,
                       env={**os.environ, **GIT_ENV, "GIT_COMMITTER_DATE": committed, "GIT_AUTHOR_DATE": committed})
        self.git("tag", tag)
        result = self.run_script("released", tag)
        self.assertEqual(result.returncode, 0, result.stderr)
        return self.state()["last_release"]["date"]

    def test_released_dates_a_lightweight_tag_in_the_project_zone(self) -> None:
        # 2026-12-23 02:30 +0700 is 2026-12-22 20:30 in Warsaw: the day the release was cut there.
        self.assertEqual(self.released_line("v1.2.0", "2026-12-23T02:30:08+07:00", "Europe/Warsaw"), "2026-12-22")

    def test_released_takes_the_day_a_date_tag_names(self) -> None:
        self.assertEqual(self.released_line("v2026.12.22-3", "2026-12-23T02:30:08+07:00", "Asia/Tokyo"),
                         "2026-12-22")

    def test_released_refuses_an_unknown_tag(self) -> None:
        self.write("context/foundation/roadmap.md", roadmap(
            [("WK-8", "search-titles", "done_code (2026-01-02; waiting: release)")], owner=[], release=[]))
        self.archive("search-titles")
        head = self.commit("WK-8 merged")
        result = self.run_script("released", "v9.9.9")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("v9.9.9", result.stderr)
        self.assertEqual(self.git("rev-parse", "HEAD").strip(), head)


if __name__ == "__main__":
    unittest.main()
