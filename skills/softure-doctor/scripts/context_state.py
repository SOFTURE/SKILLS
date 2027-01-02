#!/usr/bin/env python3
"""Build `context/state.json`: the machine-readable state of a project (WORKFLOW.md §12).

    context_state.py write  [--root <dir>] [--staged]   regenerate context/state.json (with `--staged` and
                                                        `worktree.cloudState: "action"`: write nothing, see below)
    context_state.py print  [--root <dir>] [--staged]   print what `write` would write
    context_state.py check  [--root <dir>]              exit 1 when the file is missing or stale
    context_state.py pin-project [--root <dir>]         write the derived `project` into context/workflow.json

The file is written only by scripts, never by hand: `wt-roadmap.py` (every mode) commits it together
with `roadmap.md`, and `softure-archive` and `softure-roadmap` (record, promote, close) run
`write --staged` right before their commit. `--staged` reads what is staged (the index) instead of
the working tree, so someone else's uncommitted edits never leak into the file, and stages the result.
With `worktree.cloudState: "action"` the roadmap-sync workflow writes the file on the main branch after every merge
and no branch commits it (the doctor's `state-written-on-branch`), so `write --staged` writes and stages nothing
there and says so; the skills that call it before their commit then only run the doctor.

Everything in the file is derived from the markdown under `context/` (and `context/workflow.json`):
the active roadmap, the queued roadmaps, the change folders, and one `owner_queue` that lists every
entry that waits for the owner. The queue is built only from what is live: the active roadmap, the
queued roadmaps, the open changes, the pre-release steps of the newest closed roadmap until its
release is recorded, and the owner work of package bumps in `context/workflow.json` (`routines.packageUpdates`:
holds with `owner`, `ownerSteps` without `confirmed`). An unticked entry left in any other archived roadmap is history to settle
(the doctor's `archived-roadmap-open-checks`), never an owner-queue item. An entry that names items of its roadmap
not merged yet waits under `owner_queue_pending` (with `after`) and enters the queue, keeping its `id`, once they are
(`unbuilt_items`); an `owner step (after release):` waits there until its items are released (`unreleased_items`).
Rows merged and waiting for a release are `release_pending`, status, never an owner-queue entry (`release_rows`).
The schema ships next to this script
(`../references/state.schema.json`). A reader needs this one file per repository instead of parsing
the markdown.

An owner entry may carry owner fields as sub-items under its checkbox (`- why:`, `- steps:`, `- done:` / `- no:` /
`- later:`, `- refs:`, `- title:`, …; WORKFLOW §12.1.1), prose in `chatLanguage`: they become the entry's `title`,
`why`, `steps`, `answers`, `refs` and `origin`, while `text` stays the checkbox line alone. Text written for people
comes without HTML comments (`strip_comments`); an entry's `id` is still derived from its text as written.

Every owner-queue entry has an `id`: a short hash of its `source`, `item` and text, taken when the entry first
appears. `id` and `since` are kept from the previous file for an entry that is still there, also when only its
wording changed or its heading moved within the same file (the same item, or text that is still close enough),
so a reader can follow one entry across rewrites and "oldest first" stays true. `updated_at` changes only when the
content does.

`project` is workflow.json's `project`, else the active roadmap's, else the repository name. The repository name
depends on how the checkout was cloned (`owner/REPO` or `owner/repo`), so the first `write` that falls back to it
pins it in `context/workflow.json` (`project`), and `check` compares a name that came from the repository without
regard to letter case. `pin-project` does only the pinning (the installer runs it).

Importable: `from context_state import build_state, render_state, FsReader, GitReader, IndexReader`.
"""
from __future__ import annotations

import datetime as dt
import difflib
import hashlib
import json
import os
import re
import subprocess
import sys

sys.dont_write_bytecode = True  # no __pycache__ inside the consumer's .claude/skills

SCHEMA_VERSION = 5
STATE_PATH = "context/state.json"
WORKFLOW_PATH = "context/workflow.json"
ROADMAP_PATH = "context/foundation/roadmap.md"
QUEUED_DIR = "context/foundation/roadmaps"
ARCHIVE_ROADMAPS_DIR = "context/foundation/archive"
CHANGES_DIR = "context/changes"
# Fields a script rewrites without the markdown changing: never a reason to call the file stale.
VOLATILE_FIELDS = ("updated_at", "open_changes")
# Owner-queue entries from these sources are refreshed like open_changes: a change branch edits them.
VOLATILE_SOURCES = ("context/changes/",)
HANDOFF_SECTION = "Roadmap handoff"
# A key line of the handoff section, as `wt-roadmap.py` reads it (`- **Status:** …`, or a hand-written `- Status: …`).
# The same patterns as there, so `doctor` and `roadmap-sync` agree on whether an archived change carries a handoff.
HANDOFF_LINE_RE = re.compile(r"^- \*\*(?P<key>[^*]+):\*\* ?(?P<value>.*)$")
PLAIN_HANDOFF_LINE_RE = re.compile(r"^- (?P<key>Status|Done|Owner check|Owner step \(after release\)|Owner step|"
                                   r"Before the next release): ?(?P<value>.*)$", re.IGNORECASE)
# The `Status:` values `wt-roadmap.py` accepts in a handoff: `done`, a bare `done_code`, or
# `done_code ([<date>; ]waiting: <what>)`. Any other value makes `done` and `roadmap-sync` refuse the item (#164).
HANDOFF_STATUS_RE = re.compile(r"^(?:done|done_code|done_code \((?:[0-9-]+; )?waiting: .+\))$")
HANDOFF_OWNER_RE = re.compile(r"^- (?:\*\*)?Owner (?P<what>step|check)(?P<after>\s*\(after release\))?:(?:\*\*)?\s*"
                              r"(?P<text>.+)$", re.IGNORECASE)
# The marker of an owner step: `owner step:`, or `owner step (after release):` for a step the owner can only take once a
# release carrying its items is out (WORKFLOW §12.1): it waits under owner_queue_pending until then.
OWNER_STEP_RE = re.compile(r"owner step(?P<after>\s*\(after release\))?:", re.IGNORECASE)
# The items one merged owner step serves, at the end of its first line: `(**XX-1**, **XX-2**)`.
ITEM_TAIL_RE = re.compile(r"\s*\((?P<ids>\*\*[A-Z]+-\d+\*\*(?:\s*,\s*\*\*[A-Z]+-\d+\*\*)*)\)\s*$")
# The archive files a one-line owner entry cites after its text: `. archive/<date>-<id>/change.md; archive/…`.
ORIGIN_TAIL_RE = re.compile(r"\.?\s+(?P<paths>(?:[\w.-]+/)*[\w.-]+\.md(?:;\s*(?:[\w.-]+/)*[\w.-]+\.md)*)\s*$")

ROW_RE = re.compile(r"^\|\s*\*\*(?P<id>[A-Z]+-\d+)\*\*\s*\|")
ID_RE = re.compile(r"\b[A-Z]+-\d+\b")
DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
STATUS_RE = re.compile(r"^(proposed|ready_to_merge|ready|blocked|in_progress|done_code|done|dropped|carried)\b")
SINCE_RE = re.compile(r"since (\d{4}-\d{2}-\d{2})")
DONE_CODE_DATE_RE = re.compile(r"^done_code \((\d{4}-\d{2}-\d{2})")
CHECKBOX_RE = re.compile(r"^\s*- \[(?P<mark>[ xX])\] (?P<text>.+)$")
ITEM_REF_RE = re.compile(r"\*\*(?P<id>[A-Z]+-\d+)\*\*")
# Word boundaries that also split environment variable names (`SOFTURE_EMAIL_KEY_SECRET`, `STRIPE_API_KEY`).
SECRET_RE = re.compile(r"(?<![A-Za-z0-9])(secret|api[ _-]?key|token|credential|password|private[ _]key)s?(?![A-Za-z0-9])",
                       re.IGNORECASE)
RELEASE_LINE_RE = re.compile(
    r"^(?:- )?\**Release:?\**:?\s*(?P<version>v?\d+\.\d+\.\d+[0-9A-Za-z.+-]*)(?:\s*\((?P<date>\d{4}-\d{2}-\d{2})\))?")
OWNER_SECTION = "Owner decisions and checks"
RELEASE_SECTION = "Before the next release"
DONE_STATUSES = ("done", "done_code")
# A package bump's owner work that the package-update routine records in workflow.json (routines/package-updates.md).
# Owner fields of an owner entry: sub-items under its checkbox, prose in chatLanguage (WORKFLOW §12.1):
#   - [ ] **VC-17** <title>
#     - why: <what it unblocks; what waits without it>
#     - steps:
#       1. <one action>
#     - done: <what a yes / done starts>    - no: <…>    - later: <…>
#     - refs: `docs/deployment.md` (Owner steps 13)
#     - origin: <the roadmap or change it was carried from>
# `title:` (when the checkbox line itself stays, as written before), `what:` (free markdown) and `kind:`
# (step, decision or secret) are optional.
OWNER_FIELD_KEYS = ("title", "kind", "why", "what", "steps", "done", "yes", "no", "later", "refs", "origin")
ANSWER_KEYS = ("yes", "done", "no", "later")
# The order state.json writes them in, after `text`.
OWNER_FIELDS = ("title", "why", "what", "steps", "answers", "refs", "origin")
OWNER_FIELD_RE = re.compile(r"^(?P<indent>\s+)[-*+]\s+(?P<key>" + "|".join(OWNER_FIELD_KEYS) + r"):\s*(?P<value>.*)$",
                            re.IGNORECASE)
CARRIED_FROM_RE = re.compile(r"\(carried over from (?P<origin>[^)]+)\)", re.IGNORECASE)
STEP_RE = re.compile(r"^\s*(?:\d+[.)]|[-*+])\s+(?P<text>.+)$")
LINK_REF_RE = re.compile(r"\[(?P<label>[^\]]+)\]\((?P<path>[^)\s]+)\)")
CODE_REF_RE = re.compile(r"`(?P<path>[^`]+)`\s*(?:\((?P<label>[^)]*)\))?")
# An owner entry's title is one list line; longer than this it is a paragraph (the doctor's owner-entry-incomplete).
TITLE_MAX = 80
# Text written for people (WORKFLOW §12): HTML comments are markup, never shown. A project may wrap its owner texts in
# language markers (`<!-- language: pl -->…<!-- /language -->`); state.json carries the text without them. A comment
# quoted in a code span or a fenced block is text and stays (`CODE_SPAN_RE` is matched first).
HUMAN_TEXT_KEYS = ("text", "title", "why", "what", "steps", "answers", "refs", "label", "origin", "outcome",
                   "start_condition", "detail")
CODE_SPAN_RE = re.compile(r"(`+)[\s\S]*?\1")
HTML_COMMENT_RE = re.compile(r"<!--[\s\S]*?-->")
HOLD_SOURCE = f"{WORKFLOW_PATH}#routines.packageUpdates.hold"
OWNER_STEPS_SOURCE = f"{WORKFLOW_PATH}#routines.packageUpdates.ownerSteps"


# ---------------------------------------------------------------- readers


class FsReader:
    """Reads the working tree under `root`; `overrides` maps a path to replacement text (None: absent)."""

    def __init__(self, root: str, overrides: dict | None = None) -> None:
        self.root = os.path.abspath(root)
        self.overrides = dict(overrides or {})

    def read(self, rel: str) -> str | None:
        if rel in self.overrides:
            return self.overrides[rel]
        try:
            with open(os.path.join(self.root, rel), encoding="utf-8") as fh:
                return fh.read()
        except (FileNotFoundError, NotADirectoryError, IsADirectoryError, UnicodeDecodeError):
            return None

    def listdir(self, rel: str) -> list[tuple[str, bool]]:
        """Entries of a directory as (name, is_dir), sorted; [] when it does not exist."""
        full = os.path.join(self.root, rel)
        entries: dict[str, bool] = {}
        if os.path.isdir(full):
            for name in os.listdir(full):
                entries[name] = os.path.isdir(os.path.join(full, name))
        _merge_overrides(entries, rel, self.overrides)
        return sorted(entries.items())

    def exists(self, rel: str) -> bool:
        if rel in self.overrides:
            return self.overrides[rel] is not None
        return os.path.exists(os.path.join(self.root, rel))


class GitReader:
    """Reads a commit (`rev`) of the repository at `repo`, plus `overrides`."""

    def __init__(self, repo: str, rev: str, overrides: dict | None = None) -> None:
        self.repo = repo
        self.rev = rev
        self.overrides = dict(overrides or {})
        self._tree: dict[str, str] | None = None

    def _git(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["git", "-C", self.repo, *args], capture_output=True, text=True)

    def _paths(self) -> dict[str, str]:
        if self._tree is None:
            listed = self._git("ls-tree", "-r", "-t", self.rev, "--", "context").stdout
            tree: dict[str, str] = {}
            for line in listed.splitlines():
                meta, _, path = line.partition("\t")
                fields = meta.split()
                tree[path] = fields[1] if len(fields) > 1 else "blob"
            self._tree = tree
        return self._tree

    def read(self, rel: str) -> str | None:
        if rel in self.overrides:
            return self.overrides[rel]
        if self._paths().get(rel) != "blob":
            return None
        shown = self._git("show", f"{self.rev}:{rel}")
        return shown.stdout if shown.returncode == 0 else None

    def listdir(self, rel: str) -> list[tuple[str, bool]]:
        prefix = rel.rstrip("/") + "/"
        entries: dict[str, bool] = {}
        for path, kind in self._paths().items():
            if path.startswith(prefix) and "/" not in path[len(prefix):]:
                entries[path[len(prefix):]] = kind == "tree"
        _merge_overrides(entries, rel, self.overrides)
        return sorted(entries.items())

    def exists(self, rel: str) -> bool:
        if rel in self.overrides:
            return self.overrides[rel] is not None
        return rel in self._paths()


class IndexReader(GitReader):
    """Reads what is staged (the index) of the repository at `repo`."""

    def __init__(self, repo: str, overrides: dict | None = None) -> None:
        super().__init__(repo, "", overrides)

    def _paths(self) -> dict[str, str]:
        if self._tree is None:
            files = self._git("ls-files", "--", "context").stdout.splitlines()
            tree: dict[str, str] = {}
            for path in files:
                tree[path] = "blob"
                parts = path.split("/")
                for depth in range(1, len(parts)):
                    tree.setdefault("/".join(parts[:depth]), "tree")
            self._tree = tree
        return self._tree

    def read(self, rel: str) -> str | None:
        if rel in self.overrides:
            return self.overrides[rel]
        if self._paths().get(rel) != "blob":
            return None
        shown = self._git("show", f":{rel}")
        return shown.stdout if shown.returncode == 0 else None


def _merge_overrides(entries: dict[str, bool], rel: str, overrides: dict) -> None:
    prefix = rel.rstrip("/") + "/"
    for path, text in overrides.items():
        if not path.startswith(prefix):
            continue
        rest = path[len(prefix):]
        name, _, deeper = rest.partition("/")
        if deeper:
            entries[name] = True
        elif text is None:
            entries.pop(name, None)
        else:
            entries[name] = False


# ---------------------------------------------------------------- markdown parsing


def frontmatter(text: str) -> dict:
    """The `key: value` lines of a leading `---` block; quotes stripped, `null` -> None.

    An unquoted value wraps onto the indented lines under it (a YAML plain scalar): they are joined with single
    spaces, so a long `trigger:` is read whole.
    """
    match = re.match(r"^---\n(.*?)\n---", text or "", re.DOTALL)
    fields: dict = {}
    if not match:
        return fields
    key = None  # the key whose unquoted value the next indented lines continue
    for line in match.group(1).splitlines():
        if key is not None and line[:1].isspace() and line.strip() and not line.lstrip().startswith(("#", "- ")):
            fields[key] = f"{fields[key]} {scalar_value(line)}".strip()
            continue
        key = None
        pair = re.match(r"^([A-Za-z_][\w-]*):(.*)$", line)
        if not pair:
            continue
        value = scalar_value(pair.group(2))
        fields[pair.group(1)] = None if value in ("", "null", "~") else value
        if fields[pair.group(1)] is not None and not re.match(r"^\s*[\"'|>]", pair.group(2)):
            key = pair.group(1)
    return fields


def scalar_value(raw: str) -> str:
    """A one-line YAML scalar: a quoted value keeps everything inside its quotes (`#` included); an unquoted
    value is cut at a comment, that is `#` preceded by whitespace (or opening the value)."""
    value = raw.strip()
    quoted = re.match(r"^(\"([^\"]*)\"|'([^']*)')(?:\s+#.*)?\s*$", value)
    if quoted:
        return quoted.group(2) if quoted.group(2) is not None else quoted.group(3)
    return re.sub(r"(?:^|\s+)#.*$", "", value).strip()


def sections(text: str) -> dict[str, list[str]]:
    """Lines under each `## <heading>` (the heading itself excluded); later duplicates append."""
    result: dict[str, list[str]] = {}
    current = None
    for line in (text or "").splitlines():
        if line.startswith("## "):
            current = line[3:].strip()
            result.setdefault(current, [])
            continue
        if current is not None:
            result[current].append(line)
    return result


def has_roadmap_handoff(change_md: str) -> bool:
    """True when an archived change.md carries a `## Roadmap handoff` with at least one key line: the condition
    `roadmap-sync` (`wt-roadmap.py sync`) settles a row on; without it the row stays as it is."""
    return any(HANDOFF_LINE_RE.match(line.strip()) or PLAIN_HANDOFF_LINE_RE.match(line.rstrip())
               for line in sections(change_md).get(HANDOFF_SECTION, []))


def handoff_status_problems(change_md: str) -> list[tuple[int, str]]:
    """(line number, value) of each `Status:` line in the `## Roadmap handoff` section whose value `wt-roadmap.py`
    refuses (HANDOFF_STATUS_RE), so the doctor flags the archive before the roadmap-sync fails on it."""
    problems: list[tuple[int, str]] = []
    section = None
    for number, line in enumerate((change_md or "").splitlines(), start=1):
        if line.startswith("## "):
            section = line[3:].strip()
            continue
        if section != HANDOFF_SECTION:
            continue
        match = HANDOFF_LINE_RE.match(line.strip()) or PLAIN_HANDOFF_LINE_RE.match(line.rstrip())
        if not match or re.sub(r"\s+", " ", match["key"].strip().lower()) != "status":
            continue
        value = match["value"].strip()
        if not HANDOFF_STATUS_RE.match(value.strip("`").strip()):
            problems.append((number, value))
    return problems


def is_empty_queued_roadmap(text: str | None) -> bool:
    """True for a queued roadmap with no row and no open owner entry (`## Owner decisions and checks`,
    `## Before the next release`): every item left it, so it is removed in the same commit (WORKFLOW §5.1, #165).
    It is not listed under `queued` in state.json, and the doctor fails it (`queued-roadmap-empty`)."""
    if text is None or roadmap_rows(text):
        return False
    parts = sections(text)
    return not any(open_checkboxes(parts.get(name, [])) for name in (OWNER_SECTION, RELEASE_SECTION))


def title_of(text: str) -> str | None:
    for line in (text or "").splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return None


def cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def parse_status(raw: str) -> dict:
    """`**in_progress** (plan, since 2026-10-01; …)` -> keyword, detail, stage, since."""
    text = raw.replace("**", "").strip()
    match = STATUS_RE.match(text)
    keyword = match.group(1) if match else (text.split(" ", 1)[0] if text else "unknown")
    detail = None
    paren = re.search(r"\((.*)\)\s*$", text)
    if paren:
        detail = paren.group(1).strip()
    stage = None
    if keyword == "in_progress" and detail:
        stage = re.split(r"[,;]", detail, maxsplit=1)[0].strip() or None
    since = None
    found = SINCE_RE.search(text) or DONE_CODE_DATE_RE.match(text)
    if found:
        since = found.group(1)
    return {"status": keyword, "detail": detail, "stage": stage, "since": since}


def roadmap_rows(text: str) -> list[dict]:
    """Table rows `| **ID** | `change-id` | outcome | depends on | mode | status |` (WORKFLOW §5)."""
    rows = []
    seen = set()
    for line in (text or "").splitlines():
        if not ROW_RE.match(line):
            continue
        parts = cells(line)
        if len(parts) < 3:
            continue
        rid = ID_RE.search(parts[0]).group(0)
        if rid in seen:
            continue
        seen.add(rid)
        change = parts[1].strip("` ") if len(parts) > 1 else None
        status = parse_status(parts[-1])
        rows.append({
            "id": rid,
            "change_id": change or None,
            "outcome": parts[2] if len(parts) > 3 else None,
            "prerequisites": ID_RE.findall(parts[3]) if len(parts) > 4 else [],
            "mode": parts[4] if len(parts) > 5 else None,
            **status,
        })
    return rows


# A line that starts another list item (a checkbox, a bullet or a numbered item), indented or not.
LIST_ITEM_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s")


def _collapse(parts: list[str]) -> str:
    return re.sub(r"\s+", " ", " ".join(parts)).strip()


def list_blocks(lines: list[str], head) -> list[dict]:
    """Every list item whose line `head` accepts, with its continuation lines and its owner fields.

    `head(line)` returns the item's text (None: not such an item, and it ends the one before). The item goes on in
    indented lines up to the next list item, heading or blank line; those lines are part of the text, with whitespace
    collapsed to single spaces. Indented `- <key>:` sub-items (OWNER_FIELD_KEYS) are its owner fields (WORKFLOW
    §12.1); a field goes on in the lines indented deeper than its own bullet, nested lists included, kept as
    markdown. Any other line ends the item. Each block: {"head": str, "fields": {key: str}, "line": int} (0-based).
    """
    out: list[dict] = []
    current: dict | None = None
    field: str | None = None
    field_indent = 0
    for number, line in enumerate(lines):
        text = head(line)
        if text is not None:
            current = {"head": [text.strip()], "fields": {}, "line": number}
            field = None
            out.append(current)
            continue
        if current is None:
            continue
        sub = OWNER_FIELD_RE.match(line)
        if sub:
            field = sub.group("key").lower()
            field_indent = len(sub.group("indent").expandtabs())
            current["fields"].setdefault(field, []).append(sub.group("value").strip())
            continue
        indent = len(line) - len(line.lstrip())
        if field is not None and line.strip() and indent > field_indent:
            current["fields"][field].append(line[min(indent, field_indent + 2):].rstrip())
            continue
        if field is None and line[:1].isspace() and line.strip() and not LIST_ITEM_RE.match(line) \
                and not line.lstrip().startswith("#"):
            current["head"].append(line.strip())
            continue
        current = None
        field = None
    for block in out:
        block["head"] = _collapse(block["head"])
        block["fields"] = {key: "\n".join(value).strip() for key, value in block["fields"].items()}
        block["fields"] = {key: value for key, value in block["fields"].items() if value}
    return out


def _open_checkbox_text(line: str) -> str | None:
    match = CHECKBOX_RE.match(line)
    return match.group("text") if match else None


def derived_title(head: str) -> str:
    """A first line without its `**<ID>**:` lead, an `owner step:` / `owner check:` label and a `(**<ID>**)` tail."""
    title = re.sub(r"^\s*" + ITEM_REF_RE.pattern + r"\s*:?\s*", "", head)
    title = re.sub(r"^owner (?:step|check)(?:\s*\(after release\))?:\s*", "", title, flags=re.IGNORECASE)
    return ITEM_TAIL_RE.sub("", title).strip()


def parse_steps(value: str) -> list[str]:
    """A `steps:` field as one string per action: its list items (numbered or bulleted), else the one line."""
    steps: list[str] = []
    listed = False
    for line in value.splitlines():
        match = STEP_RE.match(line)
        if match:
            steps.append(match.group("text").strip())
            listed = True
        elif line.strip() and listed:
            steps[-1] = f"{steps[-1]} {line.strip()}"
        elif line.strip():
            steps.append(line.strip())
    return steps


def parse_refs(value: str) -> list[dict]:
    """A `refs:` field as [{"label", "path"}]: list items, or `;`-separated; `[label](path)` or `` `path` (label) ``."""
    parts = [STEP_RE.match(line).group("text") if STEP_RE.match(line) else line for line in value.splitlines()]
    refs = []
    for part in (piece.strip() for line in parts for piece in line.split(";")):
        if not part:
            continue
        link = LINK_REF_RE.search(part)
        code = CODE_REF_RE.search(part)
        if link:
            refs.append({"label": link.group("label").strip(), "path": link.group("path")})
        elif code:
            label = (code.group("label") or "").strip()
            refs.append({"label": label or code.group("path"), "path": code.group("path")})
        else:
            refs.append({"label": part})
    return refs


def strip_comments(text: str) -> str:
    """`text` without HTML comments outside code spans; a line left empty by them goes, and so does the space
    they leave between two words (`HUMAN_TEXT_KEYS`)."""
    if "<!--" not in text:
        return text
    out, last = [], 0
    for match in CODE_SPAN_RE.finditer(text):
        out.append(HTML_COMMENT_RE.sub("\0", text[last:match.start()]))
        out.append(match.group(0))
        last = match.end()
    out.append(HTML_COMMENT_RE.sub("\0", text[last:]))
    joined = "".join(out)
    lines = []
    for line in joined.split("\n"):
        if "\0" in line:
            line = re.sub(r"(?<=\S)[ \t]*\0[\0 \t]*(?=\S)", _joined, line)
            line = line.replace("\0", "")
            if not line.strip():
                continue
            line = line.rstrip()
        lines.append(line)
    return "\n".join(lines).strip()


def _joined(match: re.Match) -> str:
    """What stays between two words where comments stood: one space when there was any, else nothing."""
    return " " if match.group(0).replace("\0", "") else ""


def strip_human_text(value, human: bool = False):
    """`value` with `strip_comments` applied to every string under a `HUMAN_TEXT_KEYS` key, at any depth."""
    if isinstance(value, str):
        return strip_comments(value) if human else value
    if isinstance(value, list):
        return [strip_human_text(item, human) for item in value]
    if isinstance(value, dict):
        return {key: strip_human_text(item, human or key in HUMAN_TEXT_KEYS) for key, item in value.items()}
    return value


def owner_fields(head: str, fields: dict, what: str | None = None) -> dict:
    """`text`, and the owner fields the entry has, of one owner entry (WORKFLOW §12.1).

    `text` is always the entry's first line, as written before schema version 3, so adding fields under an entry
    keeps its `id` and never shows it as re-worded. An entry is structured when it has any field but `origin`: its
    `title` is the `title:` field, else its first line (`derived_title`); `steps` and `refs` are lists, the answer
    fields (`done:` or `yes:`, `no:`, `later:`) one `answers` object. `origin` is the `origin:` field, else the
    roadmap a `(carried over from <slug>)` tail names. `what` (a default for the `what:` field) is the step itself
    where the source has no checkbox of its own (a handoff line, a package-update entry). `kind` is internal: the
    caller turns it into the entry's kind.
    """
    result: dict = {"text": head}
    if any(key in fields for key in OWNER_FIELD_KEYS if key != "origin"):
        title = _collapse([fields["title"]]) if fields.get("title") else derived_title(head)
        if title:
            result["title"] = title
        if fields.get("why"):
            result["why"] = fields["why"]
        if fields.get("what") or what:
            result["what"] = fields.get("what") or what
        if fields.get("steps"):
            result["steps"] = parse_steps(fields["steps"])
        answers = {key: _collapse([fields[key]]) for key in ANSWER_KEYS if fields.get(key)}
        if answers:
            result["answers"] = answers
        if fields.get("refs"):
            result["refs"] = parse_refs(fields["refs"])
        if fields.get("kind"):
            result["kind"] = fields["kind"].strip().lower()
    carried = CARRIED_FROM_RE.search(head)
    origin = _collapse([fields["origin"]]) if fields.get("origin") else (carried.group("origin").strip() if carried else None)
    if origin:
        result["origin"] = origin
    return result


def open_owner_blocks(lines: list[str]) -> list[dict]:
    """Every unticked checkbox of `lines` as {"text", "line"} plus the owner fields it has (`owner_fields`)."""
    out = []
    for block in list_blocks(lines, _open_checkbox_text):
        if CHECKBOX_RE.match(lines[block["line"]]).group("mark") != " ":
            continue
        out.append({**owner_fields(block["head"], block["fields"]), "line": block["line"]})
    return out


def open_checkboxes(lines: list[str]) -> list[str]:
    """The text of every unticked checkbox, joined with the indented lines that continue it.

    A roadmap wraps long items at a fixed width; the item goes on in indented lines up to the next list item,
    heading or blank line. Those lines are part of the text, with whitespace collapsed to single spaces. Owner
    fields under it (`- why:`, `- steps:`, …) are not part of the text (`owner_fields`).
    """
    return [block["text"] for block in open_owner_blocks(lines)]


def _owner_step_parts(head: str) -> tuple[bool, str, list[str], list[str]] | None:
    """(after release, action, item IDs, origins) of an open owner step's first line; None for any other entry.

    The IDs are the `**<ID>**:` lead and a `(**<ID>**, …)` tail; the origins the archive files a one-line entry
    cites after its text (`. archive/<date>-<id>/change.md`).
    """
    lead = re.match(r"^\s*" + ITEM_REF_RE.pattern + r"\s*:\s*", head)
    rest = head[lead.end():] if lead else head
    marker = re.match(r"^" + OWNER_STEP_RE.pattern + r"\s*", rest, re.IGNORECASE)
    if not marker:
        return None
    action = rest[marker.end():]
    origins: list[str] = []
    origin = ORIGIN_TAIL_RE.search(action)
    if origin:
        origins = [path.strip() for path in origin.group("paths").split(";")]
        action = action[:origin.start()]
    ids = [lead.group("id")] if lead else []
    tail = ITEM_TAIL_RE.search(action)
    if tail:
        ids += [match.group("id") for match in ITEM_REF_RE.finditer(tail.group("ids"))]
        action = action[:tail.start()]
    return bool(marker.group("after")), action.strip().rstrip(".").strip(), list(dict.fromkeys(ids)), origins


def merge_owner_steps(text: str) -> tuple[str, list[dict]]:
    """Merge the open owner steps of `## Owner decisions and checks` that ask the same action (WORKFLOW §12.1).

    Several items that need one owner action (refresh the connector's tools after the release) each write their own
    step; one action settles them all, so they become one entry that lists the items:
    `- [ ] owner step: <action> (**XX-1**, **XX-2**)`. The same action means the same `after release` marker and the
    same text, compared without case, spacing and a closing period. The merged entry keeps the first one's place and
    sub-items (WORKFLOW §12.1.1); a one-line entry keeps every cited archive file after the item list. Returns (new
    text, [{"action", "items", "line"}] per merged group, `line` 1-based in the old text); the same text when there
    is nothing to merge. A re-run changes nothing.
    """
    lines = text.split("\n")
    start = next((k for k, line in enumerate(lines) if line.rstrip() == f"## {OWNER_SECTION}"), None)
    if start is None:
        return text, []
    end = next((k for k in range(start + 1, len(lines)) if lines[k].startswith("## ")), len(lines))
    groups: dict[tuple[bool, str], list[dict]] = {}
    k = start + 1
    while k < end:
        match = re.match(r"^- \[ \] (?P<head>.+)$", lines[k])
        if not match:
            k += 1
            continue
        stop = k + 1
        while stop < end and lines[stop].strip() and lines[stop][:1].isspace():
            stop += 1
        parts = _owner_step_parts(match.group("head").rstrip())
        if parts and parts[1]:
            later, action, ids, origins = parts
            key = (later, re.sub(r"\s+", " ", action).casefold())
            groups.setdefault(key, []).append({"start": k, "stop": stop, "action": action, "ids": ids,
                                               "origins": origins, "later": later})
        k = stop
    merged: list[dict] = []
    replace: dict[int, list[str]] = {}
    drop: set[int] = set()
    for blocks in groups.values():
        if len(blocks) < 2:
            continue
        first = blocks[0]
        ids = list(dict.fromkeys(ident for block in blocks for ident in block["ids"]))
        origins = list(dict.fromkeys(path for block in blocks for path in block["origins"]))
        marker = "owner step (after release): " if first["later"] else "owner step: "
        head = f"- [ ] {marker}{first['action']}"
        if ids:
            head += " (" + ", ".join(f"**{ident}**" for ident in ids) + ")"
        structured = first["stop"] > first["start"] + 1
        if origins and not structured:
            head += ". " + "; ".join(origins)
        replace[first["start"]] = [head, *lines[first["start"] + 1:first["stop"]]]
        for block in blocks[1:]:
            drop.update(range(block["start"], block["stop"]))
        merged.append({"action": first["action"], "items": ids, "line": first["start"] + 1})
    if not merged:
        return text, []
    stops = {block["start"]: block["stop"] for blocks in groups.values() for block in blocks}
    result: list[str] = []
    skip_until = -1
    for index, line in enumerate(lines):
        if index in drop or index < skip_until:
            continue
        if index in replace:
            result.extend(replace[index])
            skip_until = stops[index]
            continue
        result.append(line)
    return "\n".join(result), merged


def unbuilt_items(block: dict, statuses: dict[str, str], release: bool) -> list[str]:
    """The items of this roadmap an owner entry waits for: named and not yet `done` / `done_code` (WORKFLOW §12.1).

    An owner check of an item that is not merged yet asks the owner to verify something that does not exist. So an
    entry naming items (`**XX-N**` in its line, `what` or `steps`) waits until every one of them is merged; an item
    another roadmap owns is not counted. Under `## Owner decisions and checks` (`release` False) only a step waits,
    and never for a `blocked` item: a step that unblocks its item is what the build waits for. An entry that names no
    item never waits: it belongs to work already merged (a package bump, a migration), and the release word itself
    is derived from the `done_code` rows, never written by hand.
    """
    named = " ".join([block["text"], block.get("what") or "", *(block.get("steps") or [])])
    ids = list(dict.fromkeys(match.group("id") for match in ITEM_REF_RE.finditer(named)))
    waiting = []
    for ident in ids:
        status = statuses.get(ident)
        if status is None or status in DONE_STATUSES or status in ("dropped", "carried"):
            continue
        if not release and status == "blocked":
            continue
        waiting.append(ident)
    return waiting


def unreleased_items(block: dict, statuses: dict[str, str]) -> list[str]:
    """The items an `owner step (after release):` entry waits for: named and not yet released (WORKFLOW §12.1).

    Such a step can only be taken once a release carrying its items is out, so it waits while any of them is still
    open or `done_code` (merged, not released); `done` (released) and `dropped` / `carried` items no longer hold it.
    """
    named = " ".join([block["text"], block.get("what") or "", *(block.get("steps") or [])])
    ids = list(dict.fromkeys(match.group("id") for match in ITEM_REF_RE.finditer(named)))
    return [ident for ident in ids
            if statuses.get(ident) is not None and statuses[ident] not in ("done", "dropped", "carried")]


def after_release(text: str) -> bool:
    """Whether an owner entry's first line is an `owner step (after release):` (WORKFLOW §12.1)."""
    match = OWNER_STEP_RE.search(text)
    return bool(match and match.group("after"))


def _held(block: dict, kind: str, statuses: dict[str, str], release: bool) -> dict:
    """`after` (and `after_release`) of an owner entry that is not for the owner yet; {} when it is."""
    if after_release(block["text"]):
        after = unreleased_items(block, statuses)
        return {"after_release": True, **({"after": after} if after else {})}
    after = unbuilt_items(block, statuses, release=release) if release or kind == "step" else []
    return {"after": after} if after else {}


def _kind(block: dict, default: str) -> str:
    """The kind of an owner entry: its `kind:` field, else `default`; a step that names a secret is a `secret`."""
    kind = block.get("kind") if block.get("kind") in ("step", "decision", "secret") else default
    named = " ".join([block["text"], block.get("what") or "", *(block.get("steps") or [])])
    return "secret" if kind == "step" and SECRET_RE.search(named) else kind


# ---------------------------------------------------------------- state


def _today() -> str:
    return dt.datetime.now(dt.timezone.utc).date().isoformat()


def _owner_entries(path: str, text: str, rows: list[dict], fallback_since: str,
                   archived: bool = False) -> list[dict]:
    """Every open entry of one live roadmap file that waits for the owner.

    With `archived` (only the newest closed roadmap whose `## Summary` records no release yet), just its
    open `## Before the next release` steps count: the close comes before the release (WORKFLOW §5.2).
    An entry that waits for items still to be built carries `after` (`unbuilt_items`), an `owner step (after
    release):` one while its items are not released (`unreleased_items`): `build_state` lists it under
    `owner_queue_pending`, not in the queue. Rows waiting for a release are status, not an entry (`release_rows`).
    """
    entries: list[dict] = []
    parts = sections(text)
    ids_with_entry: set[str] = set()
    statuses = {row["id"]: row["status"] for row in rows}
    for block in ([] if archived else open_owner_blocks(parts.get(OWNER_SECTION, []))):
        line = block["text"]
        ref = ITEM_REF_RE.search(line)
        item = ref.group("id") if ref else None
        named = " ".join([line, block.get("what") or "", *(block.get("steps") or [])])
        kind = _kind(block, "step" if OWNER_STEP_RE.search(named) or re.search(r"\(Manual \d", named)
                     else "decision")
        if item:
            ids_with_entry.add(item)
        entry = {"kind": kind, "source": f"{path}#{OWNER_SECTION}", "item": item,
                 "since": _date_in(line) or fallback_since, **_fields_of(block)}
        entries.append({**entry, **_held(block, kind, statuses, release=False)})
    for block in open_owner_blocks(parts.get(RELEASE_SECTION, [])):
        line = block["text"]
        ref = ITEM_REF_RE.search(line)
        entry = {"kind": _kind(block, "step"),
                 "source": f"{path}#{RELEASE_SECTION}", "item": ref.group("id") if ref else None,
                 "since": _date_in(line) or fallback_since, **_fields_of(block)}
        entries.append({**entry, **_held(block, entry["kind"], statuses, release=True)})
    for row in ([] if archived else rows):
        waiting = _waiting(row)
        if waiting is None or "release" in waiting.lower():
            continue
        if "owner" in waiting.lower() and row["id"] not in ids_with_entry:
            entries.append({"kind": "secret" if SECRET_RE.search(waiting) else "step",
                            "source": f"{path}#At a glance", "item": row["id"],
                            "since": row["since"] or fallback_since, "text": f"{row['id']}: {waiting}"})
    return entries


def _waiting(row: dict) -> str | None:
    """What a `done_code` row waits for (`release`, `owner step: …`); None for any other row."""
    if row["status"] != "done_code":
        return None
    waiting = re.sub(r"^\d{4}-\d{2}-\d{2};\s*", "", row["detail"] or "")
    return re.sub(r"^waiting:\s*", "", waiting)


def release_rows(rows: list[dict]) -> list[dict]:
    """The `done_code (…; waiting: release)` rows of one roadmap: merged and waiting for a release (WORKFLOW §12.1)."""
    return [row for row in rows if "release" in (_waiting(row) or "").lower()]


def release_pending(found: list[tuple[str, dict]], fallback_since: str) -> dict | None:
    """`release_pending` of state.json: the merged items that wait for a release, as status (WORKFLOW §12.1).

    The owner orders a release when a project has enough worth shipping; it is never an entry to answer item by
    item, so it is not in `owner_queue`. `found` is (roadmap path, row) for every live roadmap's waiting row.
    """
    if not found:
        return None
    dates = [row["since"] for _, row in found if row["since"]]
    return {"items": [row["id"] for _, row in found], "since": min(dates) if dates else fallback_since,
            "sources": list(dict.fromkeys(path for path, _ in found))}


def _fields_of(block: dict) -> dict:
    """`text` and the owner fields of a parsed block, in the order state.json writes them."""
    return {key: block[key] for key in ("text", *OWNER_FIELDS) if block.get(key)}


def _package_update_entries(workflow: dict, fallback_since: str) -> list[dict]:
    """Owner work the package-update routine recorded in `routines.packageUpdates` (routines/package-updates.md).

    A `hold` entry with `owner` (a bump held until the owner decides, its issue in the project's repository) is a
    `decision`; a `hold` entry without it waits for a fix in SOFTURE, not for the owner. An `ownerSteps` entry (a
    merged bump whose owner step has no live roadmap to sit in) stays until it carries `confirmed`. Either is a
    `secret` when its text names one.
    """
    updates = ((workflow.get("routines") or {}) if isinstance(workflow.get("routines"), dict) else {})
    updates = updates.get("packageUpdates") if isinstance(updates.get("packageUpdates"), dict) else {}
    entries: list[dict] = []

    def listed(key: str) -> list[dict]:
        value = updates.get(key)
        return [entry for entry in value if isinstance(entry, dict) and isinstance(entry.get("package"), str)] \
            if isinstance(value, list) else []

    def ref(entry: dict) -> str:
        return f" ({entry['issue']})" if isinstance(entry.get("issue"), str) and entry["issue"] else ""

    def since(entry: dict) -> str:
        return entry["since"] if isinstance(entry.get("since"), str) and DATE_RE.fullmatch(entry["since"]) \
            else fallback_since

    for entry in listed("hold"):
        what = entry.get("owner")
        if not isinstance(what, str) or not what.strip():
            continue
        text = f"hold {entry['package']}: {what.strip()}{ref(entry)}"
        entries.append({"kind": "secret" if SECRET_RE.search(what) else "decision", "source": HOLD_SOURCE,
                        "item": None, "since": since(entry), **_fields_of(_recorded(entry, text, what))})
    for entry in listed("ownerSteps"):
        step = entry.get("step")
        if entry.get("confirmed") or not isinstance(step, str) or not step.strip():
            continue
        version = f" {entry['version']}" if isinstance(entry.get("version"), str) and entry["version"] else ""
        text = f"{entry['package']}{version}: {step.strip()}{ref(entry)}"
        entries.append({"kind": "secret" if SECRET_RE.search(step) else "step", "source": OWNER_STEPS_SOURCE,
                        "item": None, "since": since(entry), **_fields_of(_recorded(entry, text, step))})
    return entries


def _recorded(entry: dict, text: str, what: str) -> dict:
    """The owner fields of a package-update entry (§12.1): its optional `title`, `why`, `steps` (strings),
    `answers` (`done` or `yes`, `no`, `later`), `refs` ({label, path}) and `origin` keys; `what` is the step."""
    result: dict = {"text": text}
    for key in ("title", "why"):
        if isinstance(entry.get(key), str) and entry[key].strip():
            result[key] = entry[key].strip()
    steps = entry.get("steps")
    if isinstance(steps, list) and all(isinstance(step, str) for step in steps) and steps:
        result["steps"] = [step.strip() for step in steps if step.strip()]
    answers = entry.get("answers")
    if isinstance(answers, dict):
        answers = {key: answers[key].strip() for key in ANSWER_KEYS
                   if isinstance(answers.get(key), str) and answers[key].strip()}
        if answers:
            result["answers"] = answers
    refs = entry.get("refs")
    if isinstance(refs, list):
        refs = [{key: ref[key] for key in ("label", "path") if isinstance(ref.get(key), str)}
                for ref in refs if isinstance(ref, dict) and isinstance(ref.get("label"), str)]
        if refs:
            result["refs"] = refs
    if len(result) > 1:
        result["what"] = what.strip()
    if isinstance(entry.get("origin"), str) and entry["origin"].strip():
        result["origin"] = entry["origin"].strip()
    return result


def released(text: str) -> bool:
    """Whether an archived roadmap's `## Summary` records the release that shipped it."""
    return any(RELEASE_LINE_RE.match(line.strip()) for line in sections(text).get("Summary", []))


def archive_order_key(path: str) -> tuple[str, int, str]:
    """Sort key of an archived roadmap: its date, then the numeric suffix of a same-day archive.

    One day's archives are `<date>-roadmap.md`, `<date>-roadmap-2.md`, `<date>-roadmap-3.md`; a plain name sort puts
    `<date>-roadmap.md` last (`.` sorts after `-`), so it would count as the newest although it was closed first.
    """
    name = path.rsplit("/", 1)[-1]
    match = re.match(r"^(?P<date>\d{4}-\d{2}-\d{2})-roadmap(?:-(?P<n>\d+))?\.md$", name)
    if match:
        return match["date"], int(match["n"] or 1), ""
    return name[:10], 1, name


def archived_roadmap_files(reader) -> list[str]:
    """Archived roadmaps (`<date>-roadmap*.md` in foundation/archive/), oldest first."""
    return sorted(_roadmap_files(reader, ARCHIVE_ROADMAPS_DIR, r"^\d{4}-\d{2}-\d{2}-roadmap.*\.md$"),
                  key=archive_order_key)


def pending_release_roadmaps(reader) -> list[str]:
    """Archived roadmaps closed before their release, oldest first: their pre-release steps are live.

    Every archived roadmap with rows after the newest one whose `## Summary` records a release, and without such a
    line itself: several roadmaps closed before one release all wait for it. When no archived roadmap records a
    release yet (archives older than the `Release:` line), only the newest one counts.
    """
    paths = [path for path in archived_roadmap_files(reader) if roadmap_rows(reader.read(path) or "")]
    flags = [released(reader.read(path) or "") for path in paths]
    if True not in flags:
        return paths[-1:] if paths and not flags[-1] else []
    last = len(flags) - 1 - flags[::-1].index(True)
    return paths[last + 1:]


# ---------------------------------------------------------------- carried rows (WORKFLOW §5.3)

# The detail of a carried row in the standard form (WORKFLOW §5.3): `carried (to roadmap.md XX-1, #123)`,
# `carried (to roadmaps/roadmap-later.md LT-1, #12)`.
CARRIED_TARGET_RE = re.compile(r"^to\s+`?(?P<path>(?:[\w.-]+/)*roadmap[\w.-]*\.md)`?\s+\**(?P<id>[A-Z]+-\d+)\**"
                               r"(?P<rest>(?:\s*,.*)?)$")
# A roadmap path and an issue or PR reference anywhere in a carried row written in another (legacy) form.
CARRIED_PATH_RE = re.compile(r"(?P<path>(?:[\w.-]+/)*roadmap[\w.-]*\.md)")
CARRIED_REF_RE = re.compile(r"(?<![\w&])#\d+\b")
ITEM_HEADING_RE = re.compile(r"^###\s+\*{0,2}(?P<id>[A-Z]+-\d+)\*{0,2}\s*:")
BLOCK_STATUS_LINE_RE = re.compile(r"^- \*\*Status:\*\*\s*(?P<status>.+)$")
FOUNDATION_PREFIX = "context/foundation/"
CARRY_HOPS = 5


def live_roadmap_files(reader) -> list[str]:
    """The live roadmaps: `roadmap.md` (when it is no idle placeholder), then the queued ones, sorted by path."""
    paths = []
    text = reader.read(ROADMAP_PATH)
    if text is not None and not is_idle_placeholder(text):
        paths.append(ROADMAP_PATH)
    return paths + sorted(_roadmap_files(reader, QUEUED_DIR, r"^roadmap-.+\.md$"))


def _foundation_path(path: str) -> str:
    path = path.strip("`")
    return path if path.startswith(FOUNDATION_PREFIX) else FOUNDATION_PREFIX + path.lstrip("./")


def carried_target(detail: str | None, own_id: str | None = None) -> dict | None:
    """Where a carried row says its work went: `{"path": <context/foundation/...> or None, "id": <target ID> or None,
    "refs": <issue/PR refs, e.g. "#123">, "legacy": <not the standard form>}`, or None when the text names nothing.

    The standard form is `to <roadmap> <ID>, #N`. Rows written by hand before it keep other forms, read generically:
    `AG-6, done 2026-10-05`, `moved to AG-6`, `-> AG-6`, a bare `AG-6`, `to roadmaps/roadmap-x.md`: the first item
    ID other than the row's own, the first roadmap path and every `#N` reference in the text. `path` None means the
    row names no roadmap (look the ID up everywhere); `id` None means it names a roadmap but no item (the item moved
    there under its own ID).
    """
    text = (detail or "").strip()
    match = CARRIED_TARGET_RE.match(text)
    if match and match["id"] != own_id:
        return {"path": _foundation_path(match["path"]), "id": match["id"],
                "refs": match["rest"].strip().lstrip(",").strip(), "legacy": False}
    path = CARRIED_PATH_RE.search(text)
    ids = [rid for rid in ID_RE.findall(text) if rid != own_id]
    if not path and not ids:
        return None
    return {"path": _foundation_path(path["path"]) if path else None, "id": ids[0] if ids else None,
            "refs": ", ".join(dict.fromkeys(CARRIED_REF_RE.findall(text))), "legacy": True}


def _carried_text(status_cell: str) -> str:
    """What a carried status cell says after the keyword: the parenthesised detail, or the bare tail
    (`carried -> AG-6`, `carried: moved to AG-6`)."""
    text = status_cell.replace("**", "").strip()
    text = re.sub(r"^carried\b", "", text).strip()
    return text[1:-1].strip() if text.startswith("(") and text.endswith(")") else text


def _find_item(reader, path: str | None, rid: str, skip: tuple[str, str] | None = None) -> tuple[str, dict] | None:
    """The roadmap file and row of item `rid`: the roadmap the carry names first, then the live roadmaps, then the
    archived ones, newest first (a closed roadmap moved there). `skip` (path, ID) is the carried row itself."""
    seen = []
    for candidate in [*([path] if path else []), *live_roadmap_files(reader), *reversed(archived_roadmap_files(reader))]:
        if candidate in seen:
            continue
        seen.append(candidate)
        for row in roadmap_rows(reader.read(candidate) or ""):
            if row["id"] == rid and (candidate, rid) != skip:
                return candidate, row
    return None


def _status_cells(text: str) -> dict[str, str]:
    """ID -> the raw status cell of each at-a-glance row (the first row of an ID wins, as in `roadmap_rows`)."""
    found: dict[str, str] = {}
    for line in (text or "").splitlines():
        if ROW_RE.match(line):
            parts = cells(line)
            if len(parts) >= 3:
                found.setdefault(ID_RE.search(parts[0]).group(0), parts[-1])
    return found


def carried_rows(reader) -> list[dict]:
    """Every carried row of a live roadmap, with where its target stands.

    `verdict` is `done` (the target is done), `dropped` (the target was dropped or declined), `missing` (no roadmap,
    live or archived, has the target ID), `unknown` (the row names no item that can be followed: no ID, or a roadmap
    that does not hold the row's own ID) or `open` (the target still waits; `done_code` counts as open until the
    release settles it). A target that was itself carried on is followed to the item that finally holds the work.
    Rows in a legacy form (`carried (AG-6, done 2026-10-05)`, `moved to AG-6`, ...) resolve the same way (`legacy`).
    """
    found = []
    for path in live_roadmap_files(reader):
        text = reader.read(path) or ""
        raw = _status_cells(text)
        for row in roadmap_rows(text):
            if row["status"] != "carried":
                continue
            stated = _carried_text(raw.get(row["id"], ""))
            target = carried_target(stated, row["id"])
            base = {"path": path, "id": row["id"], "stated": stated}
            if target is None or (target["id"] is None and target["path"] in (None, path)):
                found.append({**base, "target_path": None, "target_id": None, "target_status": None, "refs": "",
                              "legacy": True, "verdict": "unknown"})
                continue
            legacy = target["legacy"]
            if target["id"] is None:
                # `carried (to roadmaps/roadmap-x.md)`: the item moved there under its own ID, or it names no item.
                where, item, refs = target["path"], row["id"], target["refs"]
                hits = [r for r in roadmap_rows(reader.read(where) or "") if r["id"] == item]
                if not hits:
                    found.append({**base, "target_path": where, "target_id": None, "target_status": None,
                                  "refs": refs, "legacy": True, "verdict": "unknown"})
                    continue
                hit = (where, hits[0])
            else:
                where, item, refs = target["path"], target["id"], target["refs"]
                hit = _find_item(reader, where, item, skip=(path, row["id"]))
            for _ in range(CARRY_HOPS):
                if not hit or hit[1]["status"] != "carried":
                    break
                onward = carried_target(_carried_text(_status_cells(reader.read(hit[0]) or "").get(item, "")), item)
                if not onward or onward["id"] is None:
                    break
                where, item = onward["path"], onward["id"]
                refs = refs or onward["refs"]
                hit = _find_item(reader, where, item, skip=(hit[0], hit[1]["id"]))
            if hit is None:
                verdict, status, where = "missing", None, where or None
            else:
                where, status = hit[0], hit[1]["status"]
                verdict = status if status in ("done", "dropped") else "open"
            found.append({**base, "target_path": where, "target_id": item, "target_status": status, "refs": refs,
                          "legacy": legacy, "verdict": verdict})
    return found


def carried_unknown_message(entry: dict) -> str:
    """What the doctor says about a carried row it cannot follow, with the exact text the owner or thread writes."""
    stated = entry.get("stated") or ""
    said = f" (`carried ({stated})`)" if stated else ""
    return (f"{entry['id']} is carried{said} but names no item the tool can follow; write the item that took the "
            f"work: `carried (to <roadmap> <ID>, #N)` (e.g. `carried (to roadmap.md XX-1, #12)`), or "
            f"`dropped (<reason>)` if nothing took it")


def settled_carried_status(entry: dict) -> str | None:
    """The status a carried row takes once its target settled, or None while the target is open or missing."""
    if entry["verdict"] not in ("done", "dropped"):
        return None
    where = entry["target_path"]
    where = where[len(FOUNDATION_PREFIX):] if where.startswith(FOUNDATION_PREFIX) else where
    refs = f", {entry['refs']}" if entry["refs"] else ""
    if entry["verdict"] == "done":
        return f"done (in {where} {entry['target_id']}{refs})"
    if entry["verdict"] == "dropped":
        return f"dropped (target {where} {entry['target_id']} dropped{refs})"
    return None


def settle_carried_text(text: str, statuses: dict[str, str]) -> str:
    """`text` with the rows (and item blocks) of `statuses` (ID -> new status) rewritten; every other line kept."""
    lines = text.split("\n")
    current = None
    for index, line in enumerate(lines):
        row = ROW_RE.match(line)
        if row and row["id"] in statuses:
            head = line.rstrip()
            body = head[:-1] if head.endswith("|") else head
            cut = body.rfind("|")
            lines[index] = f"{body[:cut + 1]} {statuses[row['id']]} |" + line[len(head):]
            continue
        heading = ITEM_HEADING_RE.match(line)
        if heading:
            current = heading["id"]
            continue
        if line.startswith("#"):
            current = None
            continue
        block = BLOCK_STATUS_LINE_RE.match(line)
        if block and current in statuses and parse_status(block["status"])["status"] == "carried":
            lines[index] = f"- **Status:** {statuses[current]}"
            current = None
    return "\n".join(lines)


def settle_carried(reader) -> tuple[dict[str, str], list[dict]]:
    """(files to write, the settled rows as `{"path", "id", "status"}`) that settle every carried row whose target is done or dropped.

    Rows whose target still waits (or cannot be found) stay as they are; the doctor names the missing ones
    (`carried-target-settled`). Idempotent: a settled row is no longer carried.
    """
    by_path: dict[str, dict[str, str]] = {}
    settled = []
    for entry in carried_rows(reader):
        status = settled_carried_status(entry)
        if status:
            by_path.setdefault(entry["path"], {})[entry["id"]] = status
            settled.append({"path": entry["path"], "id": entry["id"], "status": status})
    files = {}
    for path, statuses in by_path.items():
        text = reader.read(path) or ""
        new = settle_carried_text(text, statuses)
        if new != text:
            files[path] = new
    return files, settled


# ---------------------------------------------------------------- settled entries of queued roadmaps (WORKFLOW §8.6)

# Where a settled owner entry's outcome starts: the first ` — done:`, ` — declined:`, ` — later:`, ` — obsolete:`,
# ` — dropped:` or ` — carried to …` of its line.
OUTCOME_START_RE = re.compile(r"\s+[—–-]{1,2}\s+(?=(?:done|declined|later|obsolete|dropped)(?:\s*:|\s*$)|carried\s+to\b)",
                              re.IGNORECASE)
LATER_ROADMAP = f"{QUEUED_DIR}/roadmap-later.md"


def split_outcome(head: str) -> tuple[str, str | None]:
    """(the entry's text, its outcome without the dash) of a ticked entry's first line; outcome None without one."""
    match = OUTCOME_START_RE.search(head)
    if not match:
        return head.strip(), None
    outcome = head[match.end():].strip()
    return head[:match.start()].strip(), outcome or None


def _entry_key_text(text: str) -> str:
    """An entry's text compared across roadmaps: without a `(carried over from …)` tail, spacing, case or a final dot."""
    text = CARRIED_FROM_RE.sub("", text)
    return re.sub(r"\s+", " ", text).strip().rstrip(".").strip().casefold()


def _section_span(lines: list[str], name: str) -> tuple[int, int] | None:
    """(first line after the `## <name>` heading, the line that ends the section) of the first such section."""
    for index, line in enumerate(lines):
        if line.startswith("## ") and line[3:].strip() == name:
            end = index + 1
            while end < len(lines) and not lines[end].startswith("## "):
                end += 1
            return index + 1, end
    return None


def _ticked_checkbox_text(line: str) -> str | None:
    match = CHECKBOX_RE.match(line)
    return match.group("text") if match and match.group("mark") in "xX" else None


def _head_end(lines: list[str], start: int, limit: int) -> int:
    """The last line of the entry's text (the checkbox line and the indented lines that continue it)."""
    index = start
    while index + 1 < limit:
        line = lines[index + 1]
        if not (line[:1].isspace() and line.strip()) or LIST_ITEM_RE.match(line) or line.lstrip().startswith("#"):
            break
        index += 1
    return index


def _block_end(lines: list[str], start: int, limit: int) -> int:
    """The line after the entry: its text, its owner fields and anything else indented under it."""
    index = start + 1
    while index < limit and lines[index].strip() and lines[index][:1].isspace():
        index += 1
    return index


def _origin_archives(reader, origin: str) -> list[str]:
    """The archived roadmaps an `origin:` names (a path, a file name or a roadmap slug), newest first."""
    value = origin.strip().strip("`").strip()
    name = value.rsplit("/", 1)[-1]
    slug = name[:-3] if name.endswith(".md") else name
    slug = slug[len("roadmap-"):] if slug.startswith("roadmap-") else slug
    found = []
    for path in reversed(archived_roadmap_files(reader)):
        if path == value or path.endswith("/" + value) or path.rsplit("/", 1)[-1] == name \
                or frontmatter(reader.read(path) or "").get("roadmap") == slug:
            found.append(path)
    return found


def _origin_line(reader, archives: list[str], text: str, queued: str) -> tuple[str, int, str] | None:
    """(archive, 0-based line of the entry's text end, its outcome) of the archived owner entry `text` was carried
    from: ticked, the same text, and its outcome a carry to `queued`."""
    wanted = _entry_key_text(text)
    queued_name = queued.rsplit("/", 1)[-1]
    for path in archives:
        lines = (reader.read(path) or "").split("\n")
        span = _section_span(lines, OWNER_SECTION)
        if not span:
            continue
        start, end = span
        for block in list_blocks(lines[start:end], _ticked_checkbox_text):
            own, outcome = split_outcome(block["head"])
            if _entry_key_text(own) != wanted or not outcome:
                continue
            if not re.match(r"carried\s+to\b", outcome, re.IGNORECASE):
                continue
            if queued_name not in outcome and queued_name[:-3] not in outcome:
                continue
            return path, _head_end(lines, start + block["line"], end), outcome
    return None


def queued_settled_entries(reader) -> list[dict]:
    """Ticked owner entries left in queued roadmaps that belong elsewhere (WORKFLOW §8.6).

    An entry with an `origin` (a `- origin:` field or a `(carried over from …)` tail) was carried from a closed roadmap;
    once it is settled, its outcome goes on the archived line it came from and the entry leaves the queued roadmap.
    The later roadmap is never promoted, so a ticked entry without an origin would stay there for good too. Each:
    {"path", "line" (0-based), "end", "text", "outcome", "origin", "verdict"} with `verdict` `settle` (plus
    "origin_path", "origin_line", "origin_outcome"), `origin-unknown` (no archived line matches) or `no-origin`.
    """
    out = []
    for path in sorted(_roadmap_files(reader, QUEUED_DIR, r"^roadmap-.+\.md$")):
        lines = (reader.read(path) or "").split("\n")
        span = _section_span(lines, OWNER_SECTION)
        if not span:
            continue
        start, end = span
        for block in list_blocks(lines[start:end], _ticked_checkbox_text):
            fields = owner_fields(block["head"], block["fields"])
            origin = fields.get("origin")
            if not origin and path != LATER_ROADMAP:
                continue
            text, outcome = split_outcome(block["head"])
            line = start + block["line"]
            entry = {"path": path, "line": line, "end": _block_end(lines, line, end), "text": text,
                     "outcome": outcome or "done", "origin": origin}
            if not origin:
                entry["verdict"] = "no-origin"
            else:
                found = _origin_line(reader, _origin_archives(reader, origin), text, path)
                if found:
                    entry.update(verdict="settle", origin_path=found[0], origin_line=found[1],
                                 origin_outcome=found[2])
                else:
                    entry["verdict"] = "origin-unknown"
            out.append(entry)
    return out


def queued_settled_message(entry: dict) -> str:
    """What a ticked entry left in a queued roadmap needs, for the doctor and `--fix`'s skips."""
    if entry["verdict"] == "settle":
        return (f"settled entry \"{entry['text']}\" ({entry['outcome']}) is still here; `doctor --fix --write` writes "
                f"the outcome on its line in {entry['origin_path']} and removes the entry (WORKFLOW §8.6)")
    if entry["verdict"] == "origin-unknown":
        return (f"settled entry \"{entry['text']}\" ({entry['outcome']}) names origin `{entry['origin']}`, but no "
                "archived roadmap holds its line ticked `— carried to` this roadmap: write the outcome on the line it "
                "came from by hand, then remove the entry (WORKFLOW §8.6)")
    return (f"settled entry \"{entry['text']}\" ({entry['outcome']}) has no `origin:` and the later roadmap is never "
            "archived: record the outcome where the entry came from (or on its cockpit issue), then remove the entry "
            "(WORKFLOW §8.6)")


def settle_queued_entries(reader) -> tuple[dict[str, str], list[dict]]:
    """(files to write, the entries moved) for every settled entry of a queued roadmap whose origin line is known.

    The outcome is appended to the archived line (`— carried to <queued> — <outcome>`, unless that line already
    ends with it) and the entry, its fields included, is removed from the queued roadmap. Idempotent.
    """
    entries = [entry for entry in queued_settled_entries(reader) if entry["verdict"] == "settle"]
    texts: dict[str, list[str]] = {}

    def lines_of(path: str) -> list[str]:
        if path not in texts:
            texts[path] = (reader.read(path) or "").split("\n")
        return texts[path]

    for entry in entries:
        lines = lines_of(entry["origin_path"])
        index = entry["origin_line"]
        if not entry["origin_outcome"].rstrip().endswith(entry["outcome"]):
            lines[index] = lines[index].rstrip() + f" — {entry['outcome']}"
    for entry in sorted(entries, key=lambda item: (item["path"], -item["line"])):
        lines = lines_of(entry["path"])
        del lines[entry["line"]:entry["end"]]
        if 0 < entry["line"] < len(lines) and not lines[entry["line"]].strip() and not lines[entry["line"] - 1].strip():
            del lines[entry["line"]]
    files = {}
    for path, lines in texts.items():
        new = "\n".join(lines)
        if new != (reader.read(path) or ""):
            files[path] = new
    return files, entries


def _handoff_entries(path: str, text: str, item: str | None, since: str) -> list[dict]:
    """Owner steps and checks an open change records in its `## Roadmap handoff` (WORKFLOW §4)."""
    entries = []

    def owner_line(line: str) -> str | None:
        match = HANDOFF_OWNER_RE.match(line.strip())
        if not match:
            return None
        after = " (after release)" if match.group("after") and match.group("what").lower() == "step" else ""
        return f"owner {match.group('what').lower()}{after}: {match.group('text').strip()}"

    for block in list_blocks(sections(text).get(HANDOFF_SECTION, []), owner_line):
        fields = owner_fields(block["head"], block["fields"],
                              what=block["head"].split(": ", 1)[1] if block["fields"] else None)
        entry = {"kind": _kind(fields, "step"), "source": f"{path}#{HANDOFF_SECTION}", "item": item,
                 "since": _date_in(fields["text"]) or since, **_fields_of(fields)}
        if after_release(fields["text"]):
            # The change is not even merged: its after-release step waits for the release that will carry it.
            entry.update({"after_release": True, "after": [item or path.split("/")[-2]]})
        entries.append(entry)
    return entries


def _date_in(text: str) -> str | None:
    match = DATE_RE.search(text)
    return match.group(1) if match else None


def _summary(rows: list[dict]) -> tuple[int, int]:
    """(done, total) of a roadmap's rows. A carried row is not counted: its work counts once, at its target."""
    counted = _counted(rows)
    return sum(1 for row in counted if row["status"] in DONE_STATUSES), len(counted)


def _counted(rows: list[dict]) -> list[dict]:
    """The rows that hold their own work: every row but the carried ones (their work moved to the target item)."""
    return [row for row in rows if row["status"] != "carried"]


def _roadmap_files(reader, directory: str, pattern: str) -> list[str]:
    return [f"{directory}/{name}" for name, is_dir in reader.listdir(directory)
            if not is_dir and re.match(pattern, name)]


def _last_release(reader) -> dict | None:
    for path in reversed(archived_roadmap_files(reader)):
        text = reader.read(path) or ""
        for line in reversed(sections(text).get("Summary", [])):
            match = RELEASE_LINE_RE.match(line.strip())
            if match:
                return {"version": match.group("version"), "date": match.group("date"), "source": path}
    return None


def synced_by_action(reader) -> bool:
    """`worktree.cloudState: "action"`: branches never write state.json; the roadmap-sync workflow does on main."""
    worktree = read_workflow(reader).get("worktree")
    return isinstance(worktree, dict) and worktree.get("cloudState") == "action"


def read_workflow(reader) -> dict:
    """`context/workflow.json` as a dict; {} when it is absent or not a JSON object."""
    raw = reader.read(WORKFLOW_PATH)
    if not raw:
        return {}
    try:
        loaded = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return loaded if isinstance(loaded, dict) else {}


def resolve_project(reader, workflow: dict | None = None, roadmap_text: str | None = None,
                    prior: dict | None = None) -> tuple[str, bool]:
    """`(project, from_repository)`: workflow.json `project`, else the active roadmap's, else the repository name.

    `from_repository` is True for the last fallback. Its letter case depends on the clone, so when `prior` (the
    state.json already written) holds the same name in another case, that spelling is kept.
    """
    workflow = read_workflow(reader) if workflow is None else workflow
    if workflow.get("project"):
        return workflow["project"], False
    if roadmap_text is None:
        roadmap_text = reader.read(ROADMAP_PATH)
    if roadmap_text and frontmatter(roadmap_text).get("project"):
        return frontmatter(roadmap_text)["project"], False
    name = repository_name(reader)
    previous = (prior or {}).get("project")
    if isinstance(previous, str) and previous.casefold() == name.casefold():
        name = previous
    return name, True


def chat_language(workflow: dict) -> str | None:
    """The language of every message to the owner: workflow.json `chatLanguage`, else `language` (§12.1)."""
    for key in ("chatLanguage", "language"):
        if isinstance(workflow.get(key), str) and workflow[key].strip():
            return workflow[key].strip()
    return None


def build_state(reader, prior: dict | None = None, now: str | None = None) -> dict:
    """The state of the project that `reader` sees. `prior` keeps the `since` of entries still present."""
    today = _today()
    workflow = read_workflow(reader)

    owner_queue: list[dict] = []
    waiting_release: list[tuple[str, dict]] = []
    active = None
    roadmap_text = reader.read(ROADMAP_PATH)
    rows_by_change: dict[str, dict] = {}
    if roadmap_text is not None and not is_idle_placeholder(roadmap_text):
        meta = frontmatter(roadmap_text)
        rows = roadmap_rows(roadmap_text)
        done, total = _summary(rows)
        rows_by_change = {row["change_id"]: row for row in rows if row["change_id"]}
        active = {
            "slug": meta.get("roadmap"),
            "title": title_of(roadmap_text),
            "status": meta.get("status"),
            "version": meta.get("version"),
            "path": ROADMAP_PATH,
            "done": done,
            "total": total,
            "items": [{key: row[key] for key in ("id", "change_id", "outcome", "status", "stage", "since",
                                                  "detail", "prerequisites", "mode")}
                      for row in _counted(rows) if row["status"] not in DONE_STATUSES],
        }
        active = _with_ci_estimate(active, meta)
        owner_queue += _owner_entries(ROADMAP_PATH, roadmap_text, rows, meta.get("updated") or today)
        waiting_release += [(ROADMAP_PATH, row) for row in release_rows(rows)]
    elif roadmap_text is not None:
        # The idle placeholder is no active roadmap, but a project between roadmaps still has owner steps:
        # its open `## Owner decisions and checks` and `## Before the next release` entries stay in the queue.
        meta = frontmatter(roadmap_text)
        owner_queue += _owner_entries(ROADMAP_PATH, roadmap_text, [], meta.get("updated") or today)

    queued = []
    for path in _roadmap_files(reader, QUEUED_DIR, r"^roadmap-.+\.md$"):
        text = reader.read(path) or ""
        if is_empty_queued_roadmap(text):
            continue  # every item left it: no waiting roadmap (the doctor fails the file, §5.1)
        meta = frontmatter(text)
        rows = roadmap_rows(text)
        done, total = _summary(rows)
        slug = meta.get("roadmap") or os.path.basename(path)[len("roadmap-"):-len(".md")]
        condition = meta.get("trigger") or _start_order(text)
        queued.append(_with_ci_estimate({
            "slug": slug,
            "title": title_of(text),
            "status": meta.get("status"),
            "path": path,
            "start_condition": condition,
            "done": done,
            "total": total,
            "items": [{key: row[key] for key in ("id", "change_id", "outcome", "status")} for row in _counted(rows)],
        }, meta))
        # A queued roadmap waits for the owner's word by definition: it is listed in `queued`, never in owner_queue
        # (WORKFLOW §12.1). Only its own owner entries block work.
        owner_queue += _owner_entries(path, text, rows, meta.get("updated") or today)
        waiting_release += [(path, row) for row in release_rows(rows)]

    for pending in pending_release_roadmaps(reader):
        text = reader.read(pending) or ""
        meta = frontmatter(text)
        owner_queue += _owner_entries(pending, text, roadmap_rows(text),
                                      meta.get("updated") or pending.split("/")[-1][:10], archived=True)

    open_changes = []
    for name, is_dir in reader.listdir(CHANGES_DIR):
        if not is_dir:
            continue
        text = reader.read(f"{CHANGES_DIR}/{name}/change.md")
        if text is None:
            continue
        meta = frontmatter(text)
        change_id = meta.get("change_id") or name
        row = rows_by_change.get(change_id)
        open_changes.append({
            "change_id": change_id,
            "title": meta.get("title"),
            "status": meta.get("status"),
            "roadmap_item": meta.get("roadmap_item"),
            "updated": meta.get("updated"),
            "stage": (row["stage"] or row["status"]) if row else None,
        })
        owner_queue += _handoff_entries(f"{CHANGES_DIR}/{name}/change.md", text, meta.get("roadmap_item"),
                                        meta.get("updated") or today)

    owner_queue += _package_update_entries(workflow, today)

    prior_entries = [*((prior or {}).get("owner_queue") or []), *((prior or {}).get("owner_queue_pending") or [])]
    # Ids come from the text as written (comments included), so ids and the answers given to them stay as they were.
    owner_queue = [{**strip_human_text(entry), RAW_TEXT: entry.get("text")} for entry in owner_queue]
    entries = carry_identity(owner_queue, prior_entries)
    entries.sort(key=lambda entry: (entry["since"] or "", entry["source"], entry["text"]))
    owner_queue = [entry for entry in entries if not entry.get("after")]
    owner_queue_pending = [entry for entry in entries if entry.get("after")]

    state = {
        "schema_version": SCHEMA_VERSION,
        "project": resolve_project(reader, workflow, roadmap_text, prior)[0],
        "mode": workflow.get("mode") or "manual",
        "main_branch": workflow.get("mainBranch"),
        "chat_language": chat_language(workflow),
        "updated_at": now or dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "active_roadmap": active,
        "queued": queued,
        "open_changes": open_changes,
        "owner_queue": owner_queue,
        "owner_queue_pending": owner_queue_pending,
        "release_pending": release_pending(waiting_release, today),
        "last_release": _last_release(reader),
    }
    return strip_human_text(state)


CI_RANGE_RE = re.compile(r"(?P<low>\d+)\s*-\s*(?P<high>\d+)\s*min")
CI_COST_RE = re.compile(r"\$(?P<low>\d+(?:\.\d+)?)(?:\s*-\s*\$?(?P<high>\d+(?:\.\d+)?))?")


def parse_ci_estimate(value: str | None) -> dict | None:
    """A roadmap's `ci_estimate` (WORKFLOW §5.4) as {"minutes": [low, high] | None, "cost": [low, high] | None,
    "text"}; None when the roadmap has none."""
    if not value:
        return None
    minutes = CI_RANGE_RE.search(value)
    cost = CI_COST_RE.search(value)
    return {
        "minutes": [int(minutes["low"]), int(minutes["high"])] if minutes else None,
        "cost": [float(cost["low"]), float(cost["high"] or cost["low"])] if cost else None,
        "text": value,
    }


def _with_ci_estimate(entry: dict, meta: dict) -> dict:
    """The roadmap's CI estimate on its state entry, only when it has one (older state files stay as they were)."""
    parsed = parse_ci_estimate(meta.get("ci_estimate"))
    return {**entry, "ci_estimate": parsed} if parsed else entry


def is_idle_placeholder(text: str) -> bool:
    """A `roadmap.md` that only says there is no active roadmap (`status: idle` or `roadmap: none`)."""
    meta = frontmatter(text)
    return (meta.get("status") or "").lower() == "idle" or (meta.get("roadmap") or "").lower() == "none"


def repository_name(reader) -> str:
    """The repository's name: the last segment of `origin`'s URL, else the checkout's folder name.

    The last fallback for `project`, so a project between roadmaps without `project` in workflow.json still
    has a name. The URL comes first because a checkout's folder can be named anything (a worktree, a clone
    into a temporary folder). The URL's letter case is the clone's, not the forge's: in GitHub Actions the
    forge's spelling (`GITHUB_REPOSITORY`) wins when it names the same repository.
    """
    folder = getattr(reader, "root", None) or getattr(reader, "repo", None) or os.getcwd()
    url = subprocess.run(["git", "-C", folder, "remote", "get-url", "origin"], capture_output=True,
                         text=True).stdout.strip()
    name = re.split(r"[/:]", url.rstrip("/"))[-1] if url else os.path.basename(os.path.abspath(folder))
    name = re.sub(r"\.git$", "", name) or "unnamed"
    canonical = os.environ.get("GITHUB_REPOSITORY", "").rsplit("/", 1)[-1]
    return canonical if canonical and canonical.casefold() == name.casefold() else name


def pin_project(root: str, staged: bool = False) -> str | None:
    """Write the repository-derived `project` into `context/workflow.json`; the name written, else None.

    Nothing is written when `project` does not come from the repository name (workflow.json or the active
    roadmap names it). The spelling is the one `context/state.json` already holds when it matches, so the
    pin never flips a committed name. With `staged` the file is read from and added to the index; a
    workflow.json with unstaged edits is left alone, so nobody's uncommitted work is committed.
    """
    reader = IndexReader(root) if staged else FsReader(root)
    project, from_repository = resolve_project(reader, prior=load_prior(reader))
    if not from_repository:
        return None
    target = os.path.join(root, WORKFLOW_PATH)
    raw = reader.read(WORKFLOW_PATH)
    if staged:
        on_disk = None
        if os.path.exists(target):
            with open(target, encoding="utf-8") as fh:
                on_disk = fh.read()
        if on_disk != raw:
            return None
    workflow: dict = {}
    if raw:
        try:
            loaded = json.loads(raw)
        except json.JSONDecodeError:
            return None  # a broken file is the doctor's to report, not ours to overwrite
        if not isinstance(loaded, dict):
            return None
        workflow = loaded
    workflow = {**workflow, "project": project} if "project" in workflow else {"project": project, **workflow}
    with open(target, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(workflow, indent=2, ensure_ascii=False) + "\n")
    if staged:
        subprocess.run(["git", "-C", root, "add", "--", WORKFLOW_PATH], check=True)
    return project


def _start_order(text: str) -> str | None:
    """A run-wide order about starting the roadmap (`> - Start: …`), with the quoted lines it wraps onto, when the
    header has one. The order ends at the next list item, an empty quoted line or the end of the quote."""
    parts: list[str] | None = None
    for line in (text or "").splitlines():
        if parts is None:
            match = re.match(r"^>\s*-\s*(Start[^:]*):\s*(.+)$", line, re.IGNORECASE)
            if match:
                parts = [match.group(2).strip()]
        elif re.match(r"^>\s+(?![-*+]\s)\S", line):
            parts.append(line[1:].strip())
        else:
            break
    return " ".join(parts) if parts else None


# The entry's text as written, before `strip_comments`: what `entry_id` hashes. Never written to state.json.
RAW_TEXT = "_raw_text"


def _entry_key(entry: dict) -> tuple:
    return (entry.get("kind"), entry.get("source"), strip_comments(entry.get("text") or ""))


# Text of an unmatched entry this close to a prior entry's text (difflib ratio) is the same entry reworded.
REWORD_RATIO = 0.6
# The same, across headings of one file (a moved entry): stricter, because the section changed too.
MOVED_RATIO = 0.8


def entry_id(entry: dict) -> str:
    """A short id for a new owner-queue entry: a hash of its source, item and first line."""
    text = (entry.get(RAW_TEXT) or entry.get("text") or "").strip()
    first_line = text.splitlines()[0] if text else ""
    seed = "\n".join((entry.get("source") or "", entry.get("item") or "", first_line))
    return "oq-" + hashlib.sha1(seed.encode("utf-8")).hexdigest()[:10]


def _file_of(source: str | None) -> str:
    return (source or "").split("#", 1)[0]


def _same_entry_score(new: dict, old: dict) -> float | None:
    """How surely `old` (prior file) is `new` reworded or moved; None when it is not."""
    if _file_of(new.get("source")) != _file_of(old.get("source")):
        return None
    same_section = new.get("source") == old.get("source")
    ratio = difflib.SequenceMatcher(None, strip_comments(new.get("text") or ""),
                                    strip_comments(old.get("text") or "")).ratio()
    if new.get("item") and new.get("item") == old.get("item") and new.get("kind") == old.get("kind"):
        return 1.0 + ratio + (1.0 if same_section else 0.0)
    if new.get("item") != old.get("item"):
        return None
    if ratio >= (REWORD_RATIO if same_section else MOVED_RATIO):
        return ratio + (1.0 if same_section else 0.0)
    return None


def carry_identity(entries: list[dict], prior: list[dict]) -> list[dict]:
    """Give every entry an `id` and keep `id` and `since` of the prior entry it continues.

    An entry with the same kind, source and text as a prior one continues it. Each remaining entry continues the
    prior one it matches best: the same file, and the same item and kind, or (without an item) text that is still
    close enough (`REWORD_RATIO` under the same heading, `MOVED_RATIO` under another). A prior entry is continued
    at most once. Anything else is new and gets a fresh id; ids stay unique within the queue.
    """
    unmatched = list(prior)
    exact: dict[tuple, list[dict]] = {}
    for old in unmatched:
        exact.setdefault(_entry_key(old), []).append(old)
    pending = []
    for entry in entries:
        candidates = exact.get(_entry_key(entry))
        if candidates:
            old = candidates.pop(0)
            unmatched.remove(old)
            _continue(entry, old)
        else:
            pending.append(entry)
    pairs = []
    for new_index, entry in enumerate(pending):
        for old_index, old in enumerate(unmatched):
            score = _same_entry_score(entry, old)
            if score is not None:
                pairs.append((score, new_index, old_index))
    taken_new: set[int] = set()
    taken_old: set[int] = set()
    for _score, new_index, old_index in sorted(pairs, key=lambda pair: (-pair[0], pair[1], pair[2])):
        if new_index in taken_new or old_index in taken_old:
            continue
        taken_new.add(new_index)
        taken_old.add(old_index)
        _continue(pending[new_index], unmatched[old_index])
    used: set[str] = set()
    result = []
    for entry in entries:
        ident = entry.get("id") if entry.get("id") not in used else None
        if not ident:
            base = entry_id(entry)
            ident, suffix = base, 2
            while ident in used:
                ident, suffix = f"{base}-{suffix}", suffix + 1
        used.add(ident)
        result.append({"id": ident, **{key: value for key, value in entry.items() if key not in ("id", RAW_TEXT)}})
    return result


def _continue(entry: dict, old: dict) -> None:
    if old.get("id"):
        entry["id"] = old["id"]
    entry["since"] = old.get("since") or entry["since"]


def comparable(state: dict | None) -> dict | None:
    """The state without what a rewrite may change on its own (VOLATILE_FIELDS, VOLATILE_SOURCES)."""
    if state is None:
        return None
    kept = {key: value for key, value in state.items() if key not in VOLATILE_FIELDS}
    for key in ("owner_queue", "owner_queue_pending"):
        kept[key] = [entry for entry in kept.get(key) or []
                     if not str(entry.get("source", "")).startswith(VOLATILE_SOURCES)]
    return kept


def serialize(state: dict) -> str:
    return json.dumps(state, indent=2, ensure_ascii=False) + "\n"


def load_prior(reader) -> dict | None:
    raw = reader.read(STATE_PATH)
    if not raw:
        return None
    try:
        loaded = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return loaded if isinstance(loaded, dict) else None


def render_state(reader) -> str:
    """The text of `context/state.json` for what `reader` sees; the previous text when nothing changed."""
    prior = load_prior(reader)
    state = build_state(reader, prior)
    if prior is not None and prior.get("updated_at") and json.dumps(_stable(prior)) == json.dumps(_stable(state)):
        state["updated_at"] = prior["updated_at"]
    return serialize(state)


def _stable(state: dict) -> dict:
    return {key: value for key, value in state.items() if key != "updated_at"}


def staleness(reader) -> str | None:
    """None when `context/state.json` matches the markdown; otherwise why not."""
    prior = load_prior(reader)
    if prior is None:
        return "missing or not valid JSON" if reader.exists(STATE_PATH) else "missing"
    if prior.get("schema_version") != SCHEMA_VERSION:
        return f"schema_version {prior.get('schema_version')!r}, expected {SCHEMA_VERSION}"
    fresh = build_state(reader, prior)
    old, new = comparable(prior), comparable(fresh)
    if old == new:
        return None
    changed = sorted(key for key in set(old) | set(new) if old.get(key) != new.get(key))
    return "out of date with the markdown (" + ", ".join(changed) + ")"


# ---------------------------------------------------------------- command line


def repo_root(start: str) -> str:
    out = subprocess.run(["git", "-C", start, "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    return out.stdout.strip() if out.returncode == 0 else os.path.abspath(start)


def quiet_broken_pipe(run) -> int:
    """Run a CLI entry point; when stdout is closed early (`doctor --sweep | head`), stop quietly with 141.

    141 is what a shell reports for a process ended by SIGPIPE; no traceback, no "Exception ignored".
    """
    try:
        code = run()
        sys.stdout.flush()
        return code
    except BrokenPipeError:
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, sys.stdout.fileno())  # the interpreter's final flush must not fail again
        return 141


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    root = None
    if "--root" in args:
        k = args.index("--root")
        root = args[k + 1]
        del args[k:k + 2]
    staged = "--staged" in args
    args = [arg for arg in args if arg != "--staged"]
    if len(args) != 1 or args[0] not in ("write", "print", "check", "pin-project"):
        print(__doc__, file=sys.stderr)
        return 2
    root = os.path.abspath(root) if root else repo_root(os.getcwd())
    if not os.path.isdir(os.path.join(root, "context")):
        print(f"no context/ directory in {root}: nothing to do", file=sys.stderr)
        return 0 if args[0] != "check" else 1
    if args[0] == "pin-project":
        pinned = pin_project(root, staged)
        if pinned:
            print(f"wrote {WORKFLOW_PATH}: \"project\": {json.dumps(pinned, ensure_ascii=False)}"
                  + " (staged)" * staged)
        return 0
    if args[0] == "write":
        pinned = pin_project(root, staged)
        if pinned:
            print(f"wrote {WORKFLOW_PATH}: \"project\": {json.dumps(pinned, ensure_ascii=False)} "
                  "(the repository name, fixed so it no longer depends on the clone)" + " (staged)" * staged)
    if args[0] == "write" and staged and synced_by_action(FsReader(root)):
        print(f'{STATE_PATH}: not written: worktree.cloudState is "action", so the roadmap-sync workflow writes it '
              "on the main branch after the merge and no branch commits it")
        return 0
    reader = IndexReader(root) if staged else FsReader(root)
    if args[0] == "check":
        problem = staleness(FsReader(root))
        if problem:
            print(f"{STATE_PATH}: {problem}", file=sys.stderr)
            return 1
        print(f"{STATE_PATH}: up to date")
        return 0
    text = render_state(reader)
    if args[0] == "print":
        sys.stdout.write(text)
        return 0
    target = os.path.join(root, STATE_PATH)
    with open(target, "w", encoding="utf-8") as fh:
        fh.write(text)
    if staged:
        subprocess.run(["git", "-C", root, "add", "--", STATE_PATH], check=True)
    print(f"wrote {STATE_PATH}" + (" (staged)" if staged else ""))
    return 0


if __name__ == "__main__":
    sys.exit(quiet_broken_pipe(main))
