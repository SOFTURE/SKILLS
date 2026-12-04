"""Owner entries a reader can act on: title, why, steps, answers and refs (issues #118 and #119).

    python3 -m unittest discover -s tests

An owner entry may carry sub-items under its checkbox (WORKFLOW §12.1), prose in `chatLanguage`. `context_state.py`
copies them into `owner_queue[]` (schema version 3) and keeps `text` as the checkbox line alone, so adding the
fields to an entry already in a queue keeps its `id`. The doctor notes entries without them
(`owner-entry-incomplete`) and `--sweep` lists each one; `wt-roadmap.py done` writes a handoff's fields as the block.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(ROOT, "tests"))
from test_doctor import Project, SCHEMA, validate  # noqa: E402
from test_wt_roadmap import RoadmapDoneTest  # noqa: E402
import context_state  # noqa: E402

ROADMAP = context_state.ROADMAP_PATH
OLD_LINE = ("- [ ] **SR-5**: choose the ranking provider and open the account. Gates SR-5. "
            "(carried over from search-v1)")
BLOCK = """  - title: Choose the ranking provider
  - why: Without a provider, search keeps the alphabetical order.
  - steps:
    1. Compare the two offers in `docs/ranking.md`.
    2. Open an account with the chosen provider
       and add the key `RANKING_API_KEY` to the deploy settings.
  - done: the project connects the provider and closes SR-5.
  - no: search stays alphabetical; SR-5 is dropped.
  - later: SR-5 moves to the later roadmap.
  - refs: `docs/ranking.md` (Comparison); [Runbook](docs/runbook.md#ranking)
"""


class StateFieldsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.project = Project()
        text = self.project.read(ROADMAP).replace(
            "- [ ] **SR-5**: choose the ranking provider and open the account. Gates SR-5.", OLD_LINE)
        self.project.write(ROADMAP, text)

    def tearDown(self) -> None:
        self.project.cleanup()

    def state(self) -> dict:
        result = self.project.state("write")
        self.assertEqual(result.returncode, 0, result.stderr)
        state = json.loads(self.project.read(context_state.STATE_PATH))
        with open(SCHEMA, encoding="utf-8") as fh:
            self.assertEqual(validate(state, json.load(fh)), [])
        return state

    def entry(self, state: dict, item: str = "SR-5") -> dict:
        return next(entry for entry in state["owner_queue"] if entry["item"] == item
                    and entry["source"].endswith(context_state.OWNER_SECTION))

    def test_an_entry_without_fields_keeps_its_line_and_gets_its_origin(self) -> None:
        state = self.state()
        self.assertEqual(state["schema_version"], context_state.SCHEMA_VERSION)
        self.assertEqual(state["chat_language"], "en")
        entry = self.entry(state)
        self.assertEqual(entry["text"], OLD_LINE[len("- [ ] "):])
        self.assertEqual(entry["origin"], "search-v1")
        for key in ("title", "why", "steps", "answers", "refs"):
            self.assertNotIn(key, entry)

    def test_fields_under_the_line_keep_text_id_and_since(self) -> None:
        before = self.entry(self.state())
        self.project.write(ROADMAP, self.project.read(ROADMAP).replace(OLD_LINE + "\n", OLD_LINE + "\n" + BLOCK))
        after = self.entry(self.state())
        self.assertEqual((after["id"], after["text"], after["since"]), (before["id"], before["text"], before["since"]))
        self.assertEqual(after["title"], "Choose the ranking provider")
        self.assertEqual(after["why"], "Without a provider, search keeps the alphabetical order.")
        self.assertEqual(after["steps"], ["Compare the two offers in `docs/ranking.md`.",
                                          "Open an account with the chosen provider and add the key "
                                          "`RANKING_API_KEY` to the deploy settings."])
        self.assertEqual(after["answers"], {"done": "the project connects the provider and closes SR-5.",
                                            "no": "search stays alphabetical; SR-5 is dropped.",
                                            "later": "SR-5 moves to the later roadmap."})
        self.assertEqual(after["refs"], [{"label": "Comparison", "path": "docs/ranking.md"},
                                         {"label": "Runbook", "path": "docs/runbook.md#ranking"}])
        self.assertEqual(after["origin"], "search-v1")
        self.assertEqual(after["kind"], "decision")

    def test_a_new_entry_takes_its_title_from_the_line_and_its_kind_from_the_field(self) -> None:
        text = self.project.read(ROADMAP).replace(
            "## Done", "- [ ] **SR-7** Create the directory reviewer account\n  - kind: step\n"
                       "  - steps:\n    1. Set the `REVIEWER_VAULT_TOKEN` values.\n\n## Done", 1)
        self.project.write(ROADMAP, text.replace("## Owner decisions and checks\n",
                                                 "## Owner decisions and checks\n", 1))
        sections = context_state.sections(text)
        self.assertTrue(any("SR-7" in line for line in sections[context_state.OWNER_SECTION]))
        entry = self.entry(self.state(), "SR-7")
        self.assertEqual(entry["title"], "Create the directory reviewer account")
        self.assertEqual(entry["text"], "**SR-7** Create the directory reviewer account")
        self.assertEqual(entry["kind"], "secret")  # a step whose steps name a token

    def test_a_label_is_never_the_title(self) -> None:
        self.assertEqual(context_state.derived_title("**SR-4**: owner step: add the provider key"),
                         "add the provider key")
        self.assertEqual(context_state.derived_title("Set `SEARCH_INDEX_URL` in production (**SR-1**)"),
                         "Set `SEARCH_INDEX_URL` in production")

    def test_a_handoff_line_with_fields(self) -> None:
        rel = "context/changes/search-titles/change.md"
        self.project.write(rel, self.project.read(rel) + (
            "\n## Roadmap handoff\n- **Owner step:** upload the vault and set `REVIEWER_VAULT_TOKEN` (owner's bucket)\n"
            "  - title: Create the reviewer account\n  - steps:\n    1. Upload `content/reviewer-vault/`.\n"
            "    2. Set `REVIEWER_VAULT_TOKEN`.\n  - no: the submission goes without the account.\n"
            "- **Owner check:** the results page reads well (Manual 2.4)\n"))
        entries = [entry for entry in self.state()["owner_queue"] if entry["source"] == f"{rel}#Roadmap handoff"]
        self.assertEqual(len(entries), 2)
        step, check = entries if entries[0]["text"].startswith("owner step") else entries[::-1]
        self.assertEqual(step["kind"], "secret")
        self.assertEqual(step["text"], "owner step: upload the vault and set `REVIEWER_VAULT_TOKEN` (owner's bucket)")
        self.assertEqual(step["title"], "Create the reviewer account")
        self.assertEqual(step["steps"], ["Upload `content/reviewer-vault/`.", "Set `REVIEWER_VAULT_TOKEN`."])
        self.assertEqual(step["answers"], {"no": "the submission goes without the account."})
        self.assertNotIn("title", check)

    def test_a_package_update_entry_with_fields(self) -> None:
        workflow = json.loads(self.project.read(context_state.WORKFLOW_PATH))
        workflow["chatLanguage"] = "de"
        workflow["routines"] = {"packageUpdates": {"ownerSteps": [
            {"package": "@softure-ai/mailing", "version": "0.3.0", "issue": "#9", "since": "2026-11-24",
             "step": "set SOFTURE_EMAIL_KEY_SECRET in production", "title": "Set the mail key",
             "why": "Without the key no mail goes out.", "steps": ["Set `SOFTURE_EMAIL_KEY_SECRET`."],
             "answers": {"done": "the project checks sending.", "no": "the bump is reverted.",
                         "later": "the bump waits."}, "refs": [{"label": "Release notes", "path": "CHANGELOG.md"}]},
        ]}}
        self.project.write(context_state.WORKFLOW_PATH, json.dumps(workflow, indent=2) + "\n")
        state = self.state()
        self.assertEqual(state["chat_language"], "de")
        entry = next(entry for entry in state["owner_queue"] if entry["source"].endswith("ownerSteps"))
        self.assertEqual(entry["text"], "@softure-ai/mailing 0.3.0: set SOFTURE_EMAIL_KEY_SECRET in production (#9)")
        self.assertEqual((entry["kind"], entry["title"], entry["what"]),
                         ("secret", "Set the mail key", "set SOFTURE_EMAIL_KEY_SECRET in production"))
        self.assertEqual(entry["refs"], [{"label": "Release notes", "path": "CHANGELOG.md"}])


class DoctorIncompleteTest(unittest.TestCase):
    def setUp(self) -> None:
        self.project = Project()

    def tearDown(self) -> None:
        self.project.cleanup()

    def test_incomplete_entries_are_a_note_and_a_sweep_list(self) -> None:
        code, report = self.project.doctor()
        self.assertEqual((code, report["failures"]), (0, []))
        notes = [note for note in report["notes"] if note["code"] == "owner-entry-incomplete"]
        main = next(note for note in notes if note["path"] == ROADMAP)
        self.assertIn("3 owner entries", main["message"])
        status, swept = self.project.doctor("--sweep")
        self.assertEqual(status, 0)
        self.assertEqual(swept["entries"], [])
        lines = {entry["line"]: entry["subject"] for entry in swept["incomplete"]}
        roadmap = self.project.read(ROADMAP).splitlines()
        self.assertIn("SR-5", roadmap[next(line for line in lines if "SR-5" in roadmap[line - 1]) - 1])
        self.assertTrue(all("no title, why, steps, answers (done, no, later)" in subject for subject in lines.values()))

    def test_a_complete_entry_is_not_noted(self) -> None:
        before = len(self.project.doctor("--sweep")[1]["incomplete"])
        old = "- [ ] **SR-5**: choose the ranking provider and open the account. Gates SR-5.\n"
        text = self.project.read(ROADMAP).replace(old, old + BLOCK)
        self.project.write(ROADMAP, text)
        self.project.state("write")
        swept = self.project.doctor("--sweep")[1]
        self.assertFalse(any("SR-5" in entry["text"] for entry in swept["incomplete"]), swept["incomplete"])
        self.assertEqual(len(swept["incomplete"]), before - 1)

    def test_a_long_title_is_incomplete(self) -> None:
        import doctor
        entry = {"title": "x" * 81, "why": "w", "steps": ["s"], "answers": {"yes": "y", "no": "n", "later": "l"}}
        self.assertEqual(doctor.missing_owner_fields(entry), ["a title of at most 80 characters"])
        entry["title"] = "short"
        self.assertEqual(doctor.missing_owner_fields(entry), [])


class HandoffBlockTest(unittest.TestCase):
    """`wt-roadmap.py done` writes a handoff line's fields as the structured block (WORKFLOW §12.1)."""

    setUp, tearDown, git, write = RoadmapDoneTest.setUp, RoadmapDoneTest.tearDown, RoadmapDoneTest.git, RoadmapDoneTest.write
    setup_repo, run_script, roadmap = RoadmapDoneTest.setup_repo, RoadmapDoneTest.run_script, RoadmapDoneTest.roadmap

    def test_owner_step_fields_become_the_block(self) -> None:
        self.setup_repo("autonomous", [
            "- **Status:** done_code (waiting: owner step: reviewer account)",
            "- **Done:** a title search finds the page",
            "- **Owner step:** upload the vault and run `npm run reviewer` (owner's bucket)",
            "  - title: Create the reviewer account",
            "  - why: Without the account the directory submission waits.",
            "  - steps:",
            "    1. Upload `content/reviewer-vault/`.",
            "    2. Run `npm run reviewer -- --days=30`.",
            "  - done: the project checks the account and closes WK-8.",
            "  - no: the submission goes without the account.",
            "  - later: WK-8 moves to the later roadmap.",
            "- **Before the next release:** set `REVIEWER_VAULT_URL` in production",
        ])
        result = self.run_script("done", "search-titles")
        self.assertEqual(result.returncode, 0, result.stderr)
        text = self.roadmap()
        self.assertIn("- [ ] **WK-8**: owner step: Create the reviewer account\n"
                      "  - why: Without the account the directory submission waits.\n"
                      "  - steps:\n"
                      "    1. Upload `content/reviewer-vault/`.\n"
                      "    2. Run `npm run reviewer -- --days=30`.\n"
                      "  - done: the project checks the account and closes WK-8.\n"
                      "  - no: the submission goes without the account.\n"
                      "  - later: WK-8 moves to the later roadmap.\n"
                      "  - origin: archive/2026-01-01-search-titles/change.md\n", text)
        self.assertIn("- [ ] set `REVIEWER_VAULT_URL` in production (**WK-8**)\n", text)
        state = json.loads(self.git("show", "HEAD:context/state.json"))
        entry = next(entry for entry in state["owner_queue"] if entry.get("title") == "Create the reviewer account")
        self.assertEqual(entry["kind"], "step")
        self.assertEqual(entry["text"], "**WK-8**: owner step: Create the reviewer account")
        self.assertEqual(entry["steps"][1], "Run `npm run reviewer -- --days=30`.")
        self.assertEqual(entry["origin"], "archive/2026-01-01-search-titles/change.md")
        # a re-run adds nothing twice
        self.assertEqual(self.run_script("done", "search-titles").returncode, 0)
        self.assertEqual(self.roadmap().count("Create the reviewer account"), 1)

    def test_a_handoff_without_fields_keeps_the_one_line(self) -> None:
        self.setup_repo("autonomous", ["- **Done:** a title search finds the page",
                                       "- **Owner step:** rotate the key (owner's account)"])
        self.assertEqual(self.run_script("done", "search-titles").returncode, 0)
        self.assertIn("- [ ] **WK-8**: owner step: rotate the key (owner's account). "
                      "archive/2026-01-01-search-titles/change.md\n", self.roadmap())



class ReleaseWordTest(unittest.TestCase):
    """`wt-roadmap.py released` ticks a structured entry whose title or steps name the release, never one whose
    answers merely mention it."""

    def test_only_title_and_steps_count(self) -> None:
        sys.path.insert(0, os.path.join(ROOT, "skills", "softure-worktree", "scripts"))
        import wt_release
        text = ("| ID | Change | Outcome | Prerequisites | Mode | Status |\n| --- | --- | --- | --- | --- | --- |\n"
                "| **WK-8** | `search-titles` | x | — | autonomous | done_code (2026-01-01; waiting: release) |\n\n"
                "## Owner decisions and checks\n"
                "- [ ] **WK-8**: owner step: Publish the app\n  - steps:\n    1. Run the release workflow.\n"
                "- [ ] **WK-8**: Pick the provider\n  - why: Billing waits.\n"
                "  - later: it waits for the next release.\n")
        settled, rows = wt_release.settle_text(text, {"search-titles"}, "v1.2.0")
        self.assertEqual(rows, ["WK-8"])
        self.assertIn("- [x] **WK-8**: owner step: Publish the app — done: v1.2.0\n", settled)
        self.assertIn("- [ ] **WK-8**: Pick the provider\n", settled)


if __name__ == "__main__":
    unittest.main()
