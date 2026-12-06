"""`frontmatter()` keeps `#` inside quoted values and strips only real YAML comments (issue #123).

    python3 -m unittest discover -s tests

A `change.md` title with an issue reference (`"Drop it (#296)"`) must reach `context/state.json` whole. An unquoted
value is cut only at a comment, that is `#` preceded by whitespace.
"""
from __future__ import annotations

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(ROOT, "tests"))
from test_doctor import Project  # noqa: E402,F401  (puts the doctor scripts on sys.path)
import context_state  # noqa: E402


def parse(body: str) -> dict:
    return context_state.frontmatter(f"---\n{body}\n---\n")


class FrontmatterValueTest(unittest.TestCase):
    def test_double_quoted_value_keeps_hash(self) -> None:
        self.assertEqual(parse('title: "Drop it (#296)"')["title"], "Drop it (#296)")

    def test_single_quoted_value_keeps_hash(self) -> None:
        self.assertEqual(parse("title: 'Fix #12 and #13'")["title"], "Fix #12 and #13")

    def test_quoted_value_followed_by_comment(self) -> None:
        self.assertEqual(parse('title: "Drop it (#296)"  # issue ref')["title"], "Drop it (#296)")

    def test_unquoted_value_keeps_hash_without_whitespace(self) -> None:
        self.assertEqual(parse("id: a#b")["id"], "a#b")

    def test_unquoted_value_is_cut_at_comment(self) -> None:
        self.assertEqual(parse("id: a # note")["id"], "a")

    def test_comment_only_value_is_none(self) -> None:
        self.assertIsNone(parse("roadmap_item: # none yet")["roadmap_item"])

    def test_null_and_empty_values_are_none(self) -> None:
        fields = parse("a: null\nb: ~\nc:\nd: \"\"")
        self.assertEqual(fields, {"a": None, "b": None, "c": None, "d": None})

    def test_unterminated_quote_is_kept_as_written(self) -> None:
        self.assertEqual(parse('title: "half open')["title"], '"half open')


if __name__ == "__main__":
    unittest.main()
