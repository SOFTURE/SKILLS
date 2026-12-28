"""Text written for people in context/state.json comes without HTML comments (issue #154).

    python3 -m unittest discover -s tests

A project may wrap its owner texts in language markers (`<!-- language: pl -->…<!-- /language -->`). The owner
fields, `text`, outcomes, titles and start conditions in `state.json` carry the text without them; a comment quoted in
a code span stays. An entry's `id` is still derived from its text as written, so answers given to it still match.
"""
from __future__ import annotations

import json
import os
import sys
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_doctor import Project, SCHEMA, validate  # noqa: E402
import context_state  # noqa: E402

ROADMAP = context_state.ROADMAP_PATH
OPEN = "<!-- language: pl -->"
CLOSE = "<!-- /language -->"
PLAIN_LINE = "- [ ] **SR-5**: choose the ranking provider and open the account. Gates SR-5."
MARKED_LINE = f"- [ ] **SR-5**: {OPEN}choose the ranking provider and open the account. Gates SR-5.{CLOSE}"
FIELDS = (f"  - why: {OPEN}Without a provider, search keeps the alphabetical order.{CLOSE}\n"
          f"  - steps:\n    1. {OPEN}Compare the offers in `docs/<!-- keep -->.md`.{CLOSE}\n"
          f"  - no: {OPEN}search stays alphabetical.{CLOSE}\n")


class StateCommentsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.project = Project()

    def tearDown(self) -> None:
        self.project.cleanup()

    def state(self) -> dict:
        result = self.project.state("write")
        self.assertEqual(result.returncode, 0, result.stderr)
        state = json.loads(self.project.read(context_state.STATE_PATH))
        with open(SCHEMA, encoding="utf-8") as fh:
            self.assertEqual(validate(state, json.load(fh)), [])
        return state

    def entry(self, state: dict) -> dict:
        return next(entry for entry in state["owner_queue"] if entry.get("item") == "SR-5"
                    and entry["source"].endswith(context_state.OWNER_SECTION))

    def mark(self) -> None:
        text = self.project.read(ROADMAP)
        self.assertIn(PLAIN_LINE, text)
        self.project.write(ROADMAP, text.replace(PLAIN_LINE + "\n", MARKED_LINE + "\n" + FIELDS, 1))

    def test_owner_fields_come_without_the_markers(self) -> None:
        self.mark()
        entry = self.entry(self.state())
        self.assertEqual(entry["text"], "**SR-5**: choose the ranking provider and open the account. Gates SR-5.")
        self.assertEqual(entry["why"], "Without a provider, search keeps the alphabetical order.")
        self.assertEqual(entry["steps"], ["Compare the offers in `docs/<!-- keep -->.md`."])
        self.assertEqual(entry["answers"], {"no": "search stays alphabetical."})
        self.assertNotIn("<!-- language", json.dumps(self.state()))

    def test_the_id_is_derived_from_the_text_as_written(self) -> None:
        self.mark()
        if os.path.exists(self.project.path(context_state.STATE_PATH)):
            os.remove(self.project.path(context_state.STATE_PATH))  # no prior entry to carry an id from
        entry = self.entry(self.state())
        raw = {"source": entry["source"], "item": entry["item"], "text": MARKED_LINE[len("- [ ] "):]}
        self.assertEqual(entry["id"], context_state.entry_id(raw))

    def test_an_entry_written_before_keeps_its_id_and_since(self) -> None:
        self.mark()
        state = self.state()
        before = dict(self.entry(state))
        # A state.json written by an earlier version still holds the markers in the entry's text.
        for entry in state["owner_queue"]:
            if entry["id"] == before["id"]:
                entry["text"] = MARKED_LINE[len("- [ ] "):]
                entry["since"] = "2026-01-02"
        self.project.write(context_state.STATE_PATH, json.dumps(state, indent=2, ensure_ascii=False) + "\n")
        after = self.entry(self.state())
        self.assertEqual((after["id"], after["since"]), (before["id"], "2026-01-02"))
        self.assertEqual(after["text"], before["text"])

    def test_titles_and_outcomes_come_without_comments(self) -> None:
        text = self.project.read(ROADMAP)
        title = context_state.title_of(text)
        self.assertTrue(title)
        text = text.replace(f"# {title}", f"# {OPEN}{title}{CLOSE}", 1)
        row = next(row for row in context_state.roadmap_rows(text) if row["outcome"]
                   and row["status"] not in context_state.DONE_STATUSES)
        text = text.replace(row["outcome"], f"{OPEN}{row['outcome']}{CLOSE}", 1)
        self.project.write(ROADMAP, text)
        state = self.state()
        self.assertEqual(state["active_roadmap"]["title"], title)
        item = next(item for item in state["active_roadmap"]["items"] if item["id"] == row["id"])
        self.assertEqual(item["outcome"], row["outcome"])

    def test_strip_comments(self) -> None:
        cases = {
            f"{OPEN}Do it{CLOSE}": "Do it",
            "one <!-- note --> two": "one two",
            "one<!-- note -->two": "onetwo",
            "keep `<!-- quoted -->` here <!-- dropped -->": "keep `<!-- quoted -->` here",
            f"{OPEN}\nfirst\n  second\n{CLOSE}": "first\n  second",
            "no comment": "no comment",
        }
        for raw, expected in cases.items():
            self.assertEqual(context_state.strip_comments(raw), expected, raw)


if __name__ == "__main__":
    unittest.main()
