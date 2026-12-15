"""Unit tests of the close gates a release checks before it archives the live roadmap (WORKFLOW §5.2, gate 2).

    python3 -m unittest discover -s tests

A queued roadmap's open change waits in `context/changes/` for its own roadmap and never holds the live one's close;
the live roadmap's own folders and unlinked leftovers still do.
"""
from __future__ import annotations

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(ROOT, "skills", "softure-worktree", "scripts"))
import wt_release  # noqa: E402

LIVE = ("---\nroadmap: search\nstatus: ready\n---\n\n> - Archive roadmap: at the end\n\n## At a glance\n\n"
        "| ID | Change | Outcome | Depends on | Mode | Status |\n| --- | --- | --- | --- | --- | --- |\n"
        "| **WK-1** | `search-index` | works | — | autonomous | done |\n")
LATER = ("---\nroadmap: later\nstatus: waiting\n---\n\n## At a glance\n\n"
         "| ID | Change | Outcome | Depends on | Mode | Status |\n| --- | --- | --- | --- | --- | --- |\n"
         "| **LA-1** | `bucket-credentials` | token | — | autonomous | blocked (owner) |\n")


def change(roadmap: str | None) -> str:
    return "---\nchange_id: x\nstatus: new\n" + (f"roadmap: {roadmap}\n" if roadmap else "") + "---\n"


class FakeTree:
    def __init__(self, files: dict[str, str]) -> None:
        self.files = files

    def read(self, path: str) -> str | None:
        return self.files.get(path)

    def listdir(self, path: str) -> list[tuple[str, bool]]:
        prefix = path.rstrip("/") + "/"
        names: dict[str, bool] = {}
        for file in self.files:
            if file.startswith(prefix):
                head, _, rest = file[len(prefix):].partition("/")
                names[head] = names.get(head, False) or bool(rest)
        return sorted(names.items())


def gates(files: dict[str, str]) -> list[str]:
    tree = FakeTree({"context/changes/README.md": "# Changes\n", **files})
    return wt_release.close_gates(LIVE, tree.listdir, tree.read)


class CloseGatesTest(unittest.TestCase):
    def test_no_change_folders_left_closes(self) -> None:
        self.assertEqual(gates({}), [])

    def test_queued_change_linked_by_frontmatter_does_not_hold_the_close(self) -> None:
        self.assertEqual(gates({
            "context/foundation/roadmaps/roadmap-later.md": LATER,
            "context/changes/bucket-credentials/change.md": change("later"),
        }), [])

    def test_queued_change_named_by_a_queued_row_does_not_hold_the_close(self) -> None:
        self.assertEqual(gates({
            "context/foundation/roadmaps/roadmap-later.md": LATER,
            "context/changes/bucket-credentials/change.md": change(None),
        }), [])

    def test_change_naming_a_roadmap_without_a_queued_file_holds_the_close(self) -> None:
        self.assertEqual(gates({"context/changes/bucket-credentials/change.md": change("later")}),
                         ["context/changes/ holds bucket-credentials (archive them first)"])

    def test_change_naming_the_live_roadmap_holds_the_close(self) -> None:
        self.assertEqual(gates({
            "context/foundation/roadmaps/roadmap-later.md": LATER,
            "context/changes/search-tweak/change.md": change("search"),
        }), ["context/changes/ holds search-tweak (archive them first)"])

    def test_live_rows_change_holds_the_close_even_when_it_claims_a_queued_roadmap(self) -> None:
        self.assertEqual(gates({
            "context/foundation/roadmaps/roadmap-later.md": LATER,
            "context/changes/search-index/change.md": change("later"),
        }), ["context/changes/ holds search-index (archive them first)"])

    def test_unlinked_leftover_holds_the_close_beside_a_queued_change(self) -> None:
        self.assertEqual(gates({
            "context/foundation/roadmaps/roadmap-later.md": LATER,
            "context/changes/bucket-credentials/change.md": change("later"),
            "context/changes/stray-fix/change.md": change(None),
        }), ["context/changes/ holds stray-fix (archive them first)"])

    def test_change_folder_without_change_md_holds_the_close(self) -> None:
        self.assertEqual(gates({
            "context/foundation/roadmaps/roadmap-later.md": LATER,
            "context/changes/queued-by-orchestrator/backlog-input.md": "input\n",
        }), ["context/changes/ holds queued-by-orchestrator (archive them first)"])

    def test_queued_roadmaps_readme_is_not_a_roadmap(self) -> None:
        self.assertEqual(gates({
            "context/foundation/roadmaps/README.md": "| `bucket-credentials` |\n",
            "context/changes/bucket-credentials/change.md": change("README"),
        }), ["context/changes/ holds bucket-credentials (archive them first)"])


if __name__ == "__main__":
    unittest.main()
