#!/usr/bin/env python3
"""Mark one roadmap item on the main branch and commit ONLY that edit.

    wt-roadmap.py open  <change-id> [--note "…"] [--dry-run]
    wt-roadmap.py stage <change-id> "<stage>"      [--dry-run]
    wt-roadmap.py ready <change-id>                [--dry-run]
    wt-roadmap.py done  <change-id> [--verified "<evidence>"] [--dry-run]
    wt-roadmap.py done_code <change-id> --waiting "<what>" [--verified "<evidence>"] [--dry-run]
    wt-roadmap.py released <tag>                   [--dry-run]
    wt-roadmap.py sync [--push]                    [--dry-run]
    (cloud sessions additionally: [--cloud] [--branch <branch>] — see below)

`open`  — status -> **in_progress** (research, since <today>; worktree `../<repo>-<id>`, branch `<id>`[; note])
`stage` — replaces only the stage inside the parentheses: research -> frame -> plan -> plan-review ->
          implement N/M -> impl-review -> integration -> archive (WORKFLOW.md §5)
`ready` — **in_progress** (<stage>, since …; <where>) -> **ready_to_merge** (since <today>; <where>)
`done`  — run right after the change's merge: the row and the item block -> `done` (or
          `done_code (<today>; waiting: <what>)`), plus the `## Done`, `## Owner decisions and checks`
          and `## Before the next release` lines. All of it comes from the `## Roadmap handoff`
          section that `softure-archive --handoff` wrote into the archived change.md
          (`context/archive/<created>-<id>/change.md` on the main branch). `done` follows the
          handoff's status; `done_code --waiting "…"` forces `done_code` with that text. Lines
          already present are not added twice, so a re-run is safe. `Owner step:` lines (what only the
          owner can do, with the reason) go to `## Owner decisions and checks` as tracked items.
          A `done` also settles, in the same commit, every carried row of a live roadmap whose target item is now
          done or dropped (`carried (to roadmap.md XX-1, #N)` -> `done (in roadmap.md XX-1, #N)`, WORKFLOW §5.3).

`released` — run by the session that saw a release through, right after the deploy's checks pass (never by
          the package-update routine): every `done_code (…; waiting: release)` row whose change the tag carries
          (its archived change folder is in the tag's tree) -> `done` with `released: <tag>` on its `## Done`
          line; the open owner entries that release answered (release and deploy words) and the pre-release
          steps of those items are ticked `— done: <tag>`; when every row is then `done` and the header orders
          "Archive roadmap: at the end", the roadmap is closed (`## Summary`, `Release: <tag> (<date>)`, moved to
          `foundation/archive/`). A roadmap closed before its release gets the same settling and its `Release:`
          line. One commit, `context/state.json` included; a re-run commits nothing (wt_release.py).

`sync` — the post-merge step of `worktree.cloudState: "action"`, run by the `roadmap-sync` workflow on every push
          to the main branch (`npx --yes --ignore-scripts --package @softure-ai/skills@<version> softure-skills roadmap-sync --push`): every row of the active roadmap and of each
          queued roadmap (`foundation/roadmaps/roadmap-<name>.md`, settled in its own file) whose change is archived
          on the main branch but whose status is not yet `done`, `done_code`, `dropped` or `carried` gets the `done`
          edit from its `## Roadmap handoff`, and `context/state.json` is regenerated. One commit on top of
          `origin/<main>` (`--push`; a lost race refetches and recomputes) or of HEAD (without it). Idempotent: a
          run with nothing to settle commits nothing, and a merge the workflow missed is caught by the next one.
          An item it cannot settle (no single archive folder, an `Owner check:` in autonomous mode) is reported
          and the run exits 1 after committing the rest. A row is settled only when the archive really is its
          change: the archived change.md's `roadmap_item` names the row's ID, it carries a `## Roadmap handoff`,
          and no open folder (`context/changes/<id>/`, `context/backlog/<slug>/<id>/`) has the same change id;
          otherwise the row stays as it is and the reused or unlinked change id is reported. Carried rows whose
          target item is done or dropped are settled in the same commit (WORKFLOW §5.3), and so are they by
          `released`.

Autonomous mode (`mode: "autonomous"` in context/workflow.json): the run verifies its own checks, so
`done` refuses a handoff that still carries `Owner check:` lines or a `waiting: owner check …`
status, and `done_code --waiting` refuses an owner-check text. Verify the checks, then re-run with
`--verified "<evidence>"`: the owner checks are dropped, the owner-check part of the waiting text is
removed (nothing left -> `done`), and the evidence is appended to the `## Done` line.
`--verified` also closes an item that is already `done_code` (e.g. after the owner-approved deploy,
once the run checked the pipeline, health endpoint and logs): `done --verified "…"` sets `done`,
`done_code --waiting "…" --verified "…"` sets the new waiting text, the `## Done` line gets the
evidence, and this item's open `(Manual N.M)` entries under `## Owner decisions and checks` are
ticked with it.

With `worktree.cloudState: "action"` no session writes the roadmap or `context/state.json` at all: cloud
sessions' `open`, `stage`, `ready` and plain `done` print a note and commit nothing, branches carry only their
own change folders, and the `roadmap-sync` workflow (`sync --push`, above) writes both on the main branch after
each merge. Parallel pull requests then never conflict on those two files. `done --verified`, `done_code` and
`released` (after a deploy) still commit on the session branch, as with "branch".

Branches never edit roadmap.md (unless `worktree.cloudState` is "branch"): the roadmap state lives
on the main branch, written only by this script, so merging the main branch into a change branch
never conflicts on it.

Why a script instead of editing the file: sessions in worktrees used to edit the main tree's
roadmap without committing. Someone else's uncommitted rows then sat in `roadmap.md`, every
following session had to work around them, and merges conflicted. Here the commit is built
from HEAD plus one edit (hash-object -> update-index), so other sessions' uncommitted lines in
the working file never ride along; the same edit is applied to the working file too, so it does
not look like it reverts the commit.

Every commit also carries `context/state.json` (WORKFLOW.md §12), regenerated from the same tree
plus the new roadmap, so the machine-readable state never lags the markdown. A project without the
file gets it on the first run.

Always works on the main worktree (first entry of `git worktree list`), whichever worktree
calls it. The main branch name comes from context/workflow.json (`mainBranch`).

**Cloud session** (`CLAUDE_CODE_REMOTE=true` or `--cloud`): there is no main tree on the main
branch and no other session in this container — the other sessions are other containers that
see only `origin`. The commit is then built directly on `origin/<main>` (fetch -> one edit ->
`commit-tree` on a temporary index) and **pushed at once**; the working tree and the current
branch stay untouched. A rejected push (someone pushed meanwhile) -> fetch and retry from the
fresh state. `--branch <name>` overrides the branch written into the row (default: current).

With `worktree.cloudState: "branch"` in context/workflow.json, a cloud session instead commits
the edit **on its own branch** (the checkout) and pushes nothing: the branch carries the state
and `<main>` changes only through the merge. Every merge of `<main>` into such a branch then
conflicts on the roadmap, so prefer the default and give the project's pre-push hook a cheap path
for pushes that touch only `context/` (WORKFLOW.md §2, CI minutes). Use "branch" only when a
coordinator assigns the items (so nobody needs to see a claim on `<main>`) and a push to `<main>`
stays expensive or contended by many sessions.
"""
from __future__ import annotations

import datetime as dt
import difflib
import os
import re
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True  # no __pycache__ inside the consumer's .claude/skills
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from wt_config import load_config, main_branch, main_root  # noqa: E402
import wt_release  # noqa: E402

try:  # the state writer ships in the softure-doctor skill, installed next to this one
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "softure-doctor", "scripts"))
    import context_state  # noqa: E402
except ImportError:  # pragma: no cover - an install without softure-doctor still marks the roadmap
    context_state = None

ROADMAP = "context/foundation/roadmap.md"
STATE = "context/state.json"
COAUTHOR = "Co-Authored-By: Claude <noreply@anthropic.com>"

ROW_RE = re.compile(r"^(?P<head>\|.*\|\s*)(?P<status>[^|]*?)(?P<tail>\s*\|\s*)$")
ID_RE = re.compile(r"^\| \*\*([A-Z]+-\d+)\*\* \|")
STAGE_RE = re.compile(r"(in_progress\*{0,2} \()([^,;)]*)(, since )")
READY_RE = re.compile(r"(\*{0,2})in_progress(\*{0,2}) \([^,;)]*, since [0-9-]+; ")
HANDOFF_RE = re.compile(r"^- \*\*(?P<key>[^*]+):\*\* ?(?P<value>.*)$")
# The same keys written without bold (`- Status: …`), as hand-written handoffs often are. Only unindented lines and
# only the handoff's own keys, so an owner field (`  - why: …`) or a wrapped value never reads as a key.
PLAIN_HANDOFF_RE = re.compile(r"^- (?P<key>Status|Done|Owner check|Owner step \(after release\)|Owner step|"
                              r"Before the next release): ?(?P<value>.*)$", re.IGNORECASE)
# Owner fields under a handoff line (WORKFLOW §12.1): `  - title: …`, `  - why: …`, `  - steps:` with a numbered list,
# `  - done: …`, `  - no: …`, `  - later: …`, `  - refs: …`, and the optional `kind`, `what`, `origin`.
FIELD_ORDER = ("kind", "why", "what", "steps", "done", "yes", "no", "later", "refs", "origin")
FIELD_RE = re.compile(r"^(?P<indent>\s+)[-*+]\s+(?P<key>title|" + "|".join(FIELD_ORDER) + r"):\s*(?P<value>.*)$",
                      re.IGNORECASE)
FIELD_KEYS = ("owner check", "owner step", "owner step (after release)", "before the next release")
ROADMAP_ITEM_RE = re.compile(r"^roadmap_item:(.*)$", re.MULTILINE)
ARCHIVED_RE = re.compile(r"^Archived [0-9-]+: (?P<outcome>.+?)\.?$")
DONE_CODE_RE = re.compile(r"^done_code \((?:[0-9-]+; )?waiting: (?P<waiting>.+)\)$")
# The `Status:` values a handoff may give (WORKFLOW §4): `done`, a bare `done_code` (waiting for the release, as a
# handoff without a status line), or `done_code ([<date>; ]waiting: <what>)`. Anything else is refused, never read
# as `done` (#164). context_state.handoff_status_problems applies the same rule for the doctor.
HANDOFF_STATUSES = "`done`, `done_code` or `done_code (waiting: <what>)`"


def parse_handoff_status(value: str) -> tuple[str, str | None] | None:
    """(status, waiting) of a handoff's `Status:` value, or None when it is not one of HANDOFF_STATUSES."""
    value = value.strip().strip("`").strip()
    if value == "done":
        return "done", None
    if value == "done_code":
        return "done_code", "release"
    waiting = DONE_CODE_RE.match(value)
    return ("done_code", waiting["waiting"]) if waiting else None
OWNER_CHECK_RE = re.compile(r"owner[ -]check", re.IGNORECASE)


def git(repo: str, *args: str, env: dict[str, str] | None = None) -> str:
    return subprocess.run(
        ["git", "-C", repo, *args], check=True, capture_output=True, text=True, env=env
    ).stdout


def find_row(lines: list[str], change_id: str) -> int:
    needle = f"| `{change_id}` |"
    hits = [i for i, line in enumerate(lines) if line.startswith("|") and needle in line]
    if len(hits) != 1:
        sys.exit(f"the roadmap table has {len(hits)} rows with `{change_id}` — expected exactly 1")
    return hits[0]


def set_row_status(line: str, new_status: str) -> str:
    match = ROW_RE.match(line.rstrip("\n"))
    if not match:
        sys.exit(f"cannot parse table row: {line[:120]}")
    return f"{match['head']}{new_status}{match['tail']}\n"


def row_status(line: str) -> str:
    match = ROW_RE.match(line.rstrip("\n"))
    return match["status"] if match else ""


def item_id(line: str, change_id: str) -> str:
    match = ID_RE.match(line)
    return match.group(1) if match else change_id


def roadmap_item_of(change_md: str) -> str | None:
    """The `roadmap_item` of a change.md's frontmatter (None when missing or `null`)."""
    front = re.match(r"^---\n(.*?)\n---", change_md, re.DOTALL)
    found = ROADMAP_ITEM_RE.search(front.group(1)) if front else None
    value = re.sub(r"(?:^|\s+)#.*$", "", found.group(1)).strip().strip("\"'") if found else ""
    return None if value in ("", "null", "~") else value


def read_handoff(repo: str, rev: str, change_id: str) -> dict:
    """Read the archived change folder of `change_id` at `rev` and its `## Roadmap handoff` section.

    Returns {"archive", "status", "waiting", "outcome", "owner": [...], "steps": [...], "after_release": [...],
    "release": [...]}; `after_release` holds the `Owner step (after release):` lines (WORKFLOW §4).
    Without a
    handoff section (an archive written before it existed) the outcome falls back to the
    `Archived <date>: <outcome>.` line under `## Notes`, the status to `done`.
    """
    names = git(repo, "ls-tree", "-d", "--name-only", rev, "context/archive/").splitlines()
    pattern = re.compile(rf"^context/archive/[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}-{re.escape(change_id)}$")
    hits = [name for name in names if pattern.match(name)]
    if len(hits) != 1:
        sys.exit(f"{len(hits)} archive folders for `{change_id}` on {rev} — expected exactly 1 "
                 f"(run `done` only after the change's merge, which carries its archive commit)")
    text = git(repo, "show", f"{rev}:{hits[0]}/change.md")
    handoff = {"archive": hits[0][len("context/"):] + "/", "status": "done", "waiting": None,
               "outcome": None, "owner": [], "steps": [], "after_release": [], "release": [], "verified": None,
               "found": False,
               "fields": {}, "roadmap_item": roadmap_item_of(text)}
    section = None
    last: tuple[str, str] | None = None  # the owner line the next field lines belong to
    field: str | None = None
    field_indent = 0
    for number, line in enumerate(text.splitlines(), start=1):
        if line.startswith("## "):
            section = line[3:].strip()
            last = None
            continue
        if section == "Roadmap handoff" and last is not None:
            sub = FIELD_RE.match(line)
            if sub:
                field, field_indent = sub["key"].lower(), len(sub["indent"])
                handoff["fields"].setdefault(last, {})[field] = sub["value"].strip()
                continue
            indent = len(line) - len(line.lstrip())
            if field is not None and line.strip() and indent > field_indent:
                fields = handoff["fields"][last]
                fields[field] = f"{fields[field]}\n{line[min(indent, field_indent + 2):].rstrip()}"
                continue
            last, field = None, None
        if section == "Notes" and handoff["outcome"] is None:
            archived = ARCHIVED_RE.match(line.strip())
            if archived:
                handoff["outcome"] = archived["outcome"]
        if section != "Roadmap handoff":
            continue
        match = HANDOFF_RE.match(line.strip()) or PLAIN_HANDOFF_RE.match(line.rstrip())
        if not match:
            continue
        handoff["found"] = True
        key, value = re.sub(r"\s+", " ", match["key"].strip().lower()), match["value"].strip()
        last, field = ((key, value) if key in FIELD_KEYS else None), None
        if key == "status":
            handoff["status_given"] = True
            parsed = parse_handoff_status(value)
            if parsed is None:
                sys.exit(f"`{change_id}`: {hits[0]}/change.md line {number} gives `Status: {value}` — expected "
                         f"{HANDOFF_STATUSES}; fix the handoff (nothing is marked done from it)")
            handoff["status"], handoff["waiting"] = parsed
        elif key == "done":
            handoff["outcome"] = value
        elif key == "owner check":
            handoff["owner"].append(value)
        elif key == "owner step":
            handoff["steps"].append(value)
        elif key == "owner step (after release)":
            handoff["after_release"].append(value)
        elif key == "before the next release":
            handoff["release"].append(value)
    return handoff


def owner_block(head: str, fields: dict | None, what: str, origin: str) -> str:
    """One owner entry for the roadmap: the one-line `head` + `<what>. <origin>` as before, or, when the handoff
    gave it owner fields, the structured block of WORKFLOW §12.1 (prose in `chatLanguage`):

        - [ ] <head><title>
          - why: <why>
          - steps:
            1. <one action>
          - done: / - no: / - later: <what each answer starts>
          - refs: <docs>
          - origin: <origin>

    `what` stays the `what:` field when the handoff gave no `steps:` and no `what:` of its own.
    """
    fields = {key: value for key, value in (fields or {}).items() if value}
    if not any(key != "origin" for key in fields):
        return f"{head}{what}. {origin}"
    if not fields.get("steps") and not fields.get("what"):
        fields["what"] = what
    fields.setdefault("origin", origin)
    lines = [f"{head}{fields.get('title') or what}"]
    for key in FIELD_ORDER:
        if key not in fields:
            continue
        first, *rest = fields[key].rstrip().split("\n")
        lines.append(f"  - {key}: {first}".rstrip())
        lines += [f"    {line}" if line.strip() else "" for line in rest]
    return "\n".join(lines)


def append_to_section(lines: list[str], heading: str, entry: str, before: tuple[str, ...]) -> None:
    """Append `entry` at the end of `## <heading>`; create the section in front of the first of `before`
    that exists (else at the end of the file). An entry already present (its first line) is not added again;
    a several-line entry goes in as one element of `lines`."""
    first = entry.split("\n", 1)[0]
    if any(line.split("\n", 1)[0].rstrip("\n") == first for line in lines):
        return
    start = next((k for k, line in enumerate(lines) if line.rstrip() == f"## {heading}"), None)
    if start is None:
        at = next((k for k, line in enumerate(lines) if line.rstrip() in {f"## {b}" for b in before}), None)
        block = [f"## {heading}\n", f"{entry}\n", "\n"]
        if at is None:
            if lines and not lines[-1].endswith("\n"):
                lines[-1] += "\n"
            if lines and lines[-1].strip():
                block.insert(0, "\n")
            lines.extend(block[:-1])
        else:
            lines[at:at] = block
        return
    end = next((k for k in range(start + 1, len(lines)) if lines[k].startswith("## ")), len(lines))
    while end > start + 1 and not lines[end - 1].strip():
        end -= 1
    if end == len(lines) and lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    lines.insert(end, f"{entry}\n")


def strip_owner_checks(waiting: str | None) -> str | None:
    """Remove the owner-check parts of a `waiting:` text ("release; owner check 2.4" -> "release")."""
    if not waiting:
        return None
    parts = [part.strip() for part in re.split(r"[;,]", waiting)]
    kept = [part for part in parts if part and not OWNER_CHECK_RE.search(part)]
    return "; ".join(kept) or None


def apply_autonomy(handoff: dict, mode: str, arg: str | None, autonomous: bool,
                   verified: str | None) -> tuple[dict, str, str | None]:
    """In autonomous mode no item waits for an owner check: refuse them, or drop them once verified.

    Returns the (possibly adjusted) handoff, mode and `--waiting` text. Manual mode passes through.
    """
    if not autonomous:
        if verified:
            handoff = {**handoff, "verified": verified}
        return handoff, mode, arg
    pending = list(handoff["owner"])
    if handoff["status"] == "done_code" and OWNER_CHECK_RE.search(handoff["waiting"] or ""):
        pending.append(f"status: waiting: {handoff['waiting']}")
    if mode == "done_code" and OWNER_CHECK_RE.search(arg or ""):
        pending.append(f"--waiting: {arg}")
    if not pending:
        if verified:
            handoff = {**handoff, "verified": verified}
        return handoff, mode, arg
    if not verified:
        listed = "\n".join(f"  - {item}" for item in pending)
        sys.exit("autonomous mode: no item waits for an owner check, and this handoff still has:\n"
                 f"{listed}\nVerify each one yourself (test, script, screenshot, pipeline run, health check, logs), "
                 "then re-run with --verified \"<evidence>\". What only the owner can do (a paid call, a secret, "
                 "a release, a reserved taste call) is an `Owner step:` line with its reason, not an owner check.")
    waiting = strip_owner_checks(handoff["waiting"])
    handoff = {**handoff, "owner": [], "verified": verified, "waiting": waiting,
               "status": "done_code" if waiting else "done"}
    if mode == "done_code":
        arg = strip_owner_checks(arg)
        if not arg:
            mode, arg = ("done_code", waiting) if waiting else ("done", None)
    return handoff, mode, arg


def tick_verified_checks(lines: list[str], rid: str, evidence: str) -> None:
    """Close this item's open owner-check entries (`(Manual N.M)`) once the run has verified them."""
    section = None
    for k, line in enumerate(lines):
        if line.startswith("## "):
            section = line[3:].strip()
            continue
        if section != "Owner decisions and checks" or not line.startswith(f"- [ ] **{rid}**: "):
            continue
        # A structured entry (WORKFLOW §12.1) carries `(Manual N.M)` in its `what:` field, on the lines below.
        block = line.split("\n")
        for below in lines[k + 1:]:
            if not below.strip() or not below[:1].isspace():
                break
            block.append(below)
        text = " ".join(block)
        if "(Manual " in text and "owner step:" not in text:
            first, _, rest = line.partition("\n")
            lines[k] = f"- [x] {first[6:].rstrip()} — verified: {evidence}" + (f"\n{rest}" if rest else "\n")


def done_status(handoff: dict, mode: str, arg: str | None, today: str) -> str:
    if mode == "done_code" or handoff["status"] == "done_code":
        return f"done_code ({today}; waiting: {arg or handoff['waiting']})"
    return "done"


def render_state(reader) -> str | None:
    """`context/state.json` for the tree `reader` sees, or None when softure-doctor is not installed."""
    if context_state is None:
        print("note: softure-doctor is not installed next to softure-worktree; context/state.json not written",
              file=sys.stderr)
        return None
    return context_state.render_state(reader)


def settle_carried(reader) -> tuple[dict[str, str], list[str]]:
    """The live roadmaps whose carried rows settle in this commit (WORKFLOW §5.3): a row carried to an item that is
    now done (or dropped) takes that outcome. ({path: new text}, ["<ID> <status>"]); nothing without softure-doctor."""
    if context_state is None:
        return {}, []
    files, rows = context_state.settle_carried(reader)
    return files, [f"{row['id']} {row['status'].split(' ', 1)[0]} (carried)" for row in rows]


def carried_edits(reader, mode: str) -> dict[str, str]:
    """What `done` settles besides the row itself: the carried rows whose target is now done (WORKFLOW §5.3)."""
    if mode != "done":
        return {}
    files, labels = settle_carried(reader)
    for label in labels:
        print(f"settles {label}")
    return files


def print_state_diff(old: str | None, new: str | None, label: str) -> None:
    if new is not None and old != new:
        sys.stdout.writelines(difflib.unified_diff((old or "").splitlines(True), new.splitlines(True),
                                                   f"{label}:{STATE}", f"commit:{STATE}"))


def unchanged(old: str, new: str, target: str) -> bool:
    """A re-run (e.g. `done` after a retry) whose edit is already in place commits nothing."""
    if re.sub(r"(?m)^updated: .*$", "", old) != re.sub(r"(?m)^updated: .*$", "", new):
        return False
    print(f"roadmap on {target} already up to date — nothing to commit")
    return True


def edit(text: str, mode: str, change_id: str, arg: str | None, repo_name: str,
         cloud_branch: str | None = None, handoff: dict | None = None) -> str:
    lines = text.splitlines(keepends=True)
    i = find_row(lines, change_id)
    today = dt.date.today().isoformat()
    body_status = None

    if mode == "open":
        current = row_status(lines[i])
        if any(word in current for word in ("in_progress", "ready_to_merge", "done")):
            sys.exit(f"item `{change_id}` already has status: {current.strip()[:100]}")
        note = f"; {arg}" if arg else ""
        if cloud_branch:
            where = f"cloud session, branch `{cloud_branch}` — do not take in another session"
        else:
            where = f"worktree `../{repo_name}-{change_id}`, branch `{change_id}`"
        lines[i] = set_row_status(lines[i], f"**in_progress** (research, since {today}; {where}{note})")
        body_status = f"- **Status:** in_progress (research, since {today}; {where}{note})\n"
    elif mode in ("done", "done_code"):
        status = done_status(handoff, mode, arg, today)
        current = row_status(lines[i]).strip()
        if current.startswith(("done", "**done")):
            if not handoff.get("verified"):
                status = current.replace("**", "")  # a re-run keeps the recorded date and text
            elif mode == "done":
                status = "done"  # verified after the merge (e.g. post-deploy checks): the item is closed
        lines[i] = set_row_status(lines[i], status)
        body_status = f"- **Status:** {status}\n"
    elif mode == "stage":
        new, count = STAGE_RE.subn(lambda m: f"{m[1]}{arg}{m[3]}", lines[i], count=1)
        if count != 1:
            sys.exit(f"row `{change_id}` has no `in_progress (<stage>, since …)` status — run `open` first")
        lines[i] = new
    else:  # ready
        new, count = READY_RE.subn(lambda m: f"{m[1]}ready_to_merge{m[2]} (since {today}; ", lines[i], count=1)
        if count != 1:
            sys.exit(f"row `{change_id}` is not `in_progress (<stage>, since …; …)` — nothing to mark ready")
        lines[i] = new

    # Item block (if present): the `- **Status:**` line under `- **Change ID:** `<id>``.
    cid = next((k for k, line in enumerate(lines) if line.strip() == f"- **Change ID:** `{change_id}`"), None)
    if cid is not None:
        end = next(
            (k for k in range(cid + 1, len(lines)) if lines[k].startswith(("#", "- **Change ID:**"))),
            len(lines),
        )
        sidx = next((k for k in range(cid + 1, end) if lines[k].startswith("- **Status:**")), None)
        if mode in ("open", "done", "done_code"):
            if sidx is None:
                lines.insert(cid + 1, body_status)
            else:
                lines[sidx] = body_status
        elif sidx is not None and mode == "stage":
            lines[sidx] = STAGE_RE.sub(lambda m: f"{m[1]}{arg}{m[3]}", lines[sidx], count=1)
        elif sidx is not None:
            lines[sidx] = READY_RE.sub(lambda m: f"{m[1]}ready_to_merge{m[2]} (since {today}; ", lines[sidx], count=1)

    if mode in ("done", "done_code"):
        rid = item_id(lines[i], change_id)
        outcome = handoff["outcome"] or "delivered"
        fields = handoff.get("fields", {})
        for check in handoff["owner"]:
            append_to_section(lines, "Owner decisions and checks",
                              owner_block(f"- [ ] **{rid}**: ", fields.get(("owner check", check)), check,
                                          f"{handoff['archive']}plan.md"), ("Done", "Decisions (auto)"))
        for step in handoff.get("steps", []):
            append_to_section(lines, "Owner decisions and checks",
                              owner_block(f"- [ ] **{rid}**: owner step: ", fields.get(("owner step", step)), step,
                                          f"{handoff['archive']}change.md"), ("Done", "Decisions (auto)"))
        for step in handoff.get("after_release", []):
            append_to_section(lines, "Owner decisions and checks",
                              owner_block(f"- [ ] **{rid}**: owner step (after release): ",
                                          fields.get(("owner step (after release)", step)), step,
                                          f"{handoff['archive']}change.md"), ("Done", "Decisions (auto)"))
        if handoff.get("verified"):
            outcome = f"{outcome}; verified: {handoff['verified']}"
            tick_verified_checks(lines, rid, handoff["verified"])
            prefix = f"- **{rid}** `{change_id}`: "
            done_line = f"{prefix}{outcome}; archived in `{handoff['archive']}`"
            hit = next((k for k, line in enumerate(lines) if line.startswith(prefix)), None)
            if hit is not None:
                lines[hit] = f"{done_line}\n"
        for step in handoff["release"]:
            given = fields.get(("before the next release", step))
            entry = (owner_block("- [ ] ", {**given, "title": f"{given.get('title') or step} (**{rid}**)"}, step,
                                 f"{handoff['archive']}change.md")
                     if given and any(key != "origin" for key in given) else f"- [ ] {step} (**{rid}**)")
            append_to_section(lines, "Before the next release", entry,
                              ("Owner decisions and checks", "Done", "Decisions (auto)"))
        append_to_section(lines, "Done", f"- **{rid}** `{change_id}`: {outcome}; archived in `{handoff['archive']}`",
                          ("Decisions (auto)",))

    out = "".join(lines)
    if context_state is not None and mode in ("done", "done_code"):
        # One owner action that several items need is one entry listing them (WORKFLOW §12.1).
        out = context_state.merge_owner_steps(out)[0]
    return re.sub(r"(?m)^updated: .*$", f"updated: {today}", out, count=1)


def commit_message(text: str, mode: str, change_id: str, arg: str | None, where: str,
                   new_text: str | None = None) -> str:
    lines = text.splitlines(keepends=True)
    rid = item_id(lines[find_row(lines, change_id)], change_id)
    label = {"open": f"in_progress ({where})", "stage": arg or "", "ready": "ready_to_merge",
             "done": "done", "done_code": "done_code"}[mode]
    if mode in ("done", "done_code") and new_text is not None:
        new_lines = new_text.splitlines(keepends=True)
        label = row_status(new_lines[find_row(new_lines, change_id)]).strip().split(" ")[0]
    return f"docs(roadmap): {rid} {label}\n\n{COAUTHOR}"


def load_handoff(repo: str, rev: str, mode: str, change_id: str, arg: str | None = None,
                 verified: str | None = None) -> tuple[dict | None, str, str | None]:
    """Read the handoff (for `done` / `done_code`) and apply the autonomous-mode rule to it."""
    if mode not in ("done", "done_code"):
        return None, mode, arg
    handoff = read_handoff(repo, rev, change_id)
    config = load_config(repo)
    if not handoff.get("status_given") and (config.get("release") or {}).get("owner", True):
        # Without a status the item cannot be called released: with `release.owner` it waits for the owner's release.
        handoff["status"], handoff["waiting"] = "done_code", "release"
    if not handoff["found"]:
        print(f"note: {handoff['archive']}change.md has no `## Roadmap handoff` — status "
              f"`{done_status(handoff, 'done', None, 'today').split(' (')[0]}` unless forced, "
              f"no owner-check or release lines", file=sys.stderr)
    elif not handoff.get("status_given"):
        print(f"note: {handoff['archive']}change.md's handoff has no `Status:` line — status "
              f"`{done_status(handoff, 'done', None, 'today').split(' (')[0]}`", file=sys.stderr)
    autonomous = config.get("mode") == "autonomous"
    return apply_autonomy(handoff, mode, arg, autonomous, verified)


def push_roadmap_commit(repo: str, sha: str, main: str, env: dict[str, str]) -> subprocess.CompletedProcess:
    """Push `sha` to `origin/<main>` from a throwaway worktree, never from the session checkout.

    Pre-push hooks commonly compute the pushed files as `git diff HEAD @{push}` — from HEAD, not
    from the commit being sent. From the session checkout HEAD is a branch full of code, so the
    hook would run the whole test suite for a roadmap-only commit; from a detached HEAD
    `@{push}` does not resolve and hooks treat the push as "all files". Here HEAD = `sha`,
    upstream = `origin/<main>` and `push.default=upstream`, so the diff is the roadmap alone.
    Hooks stay enabled — nothing here uses `--no-verify`.
    """
    tmpdir = tempfile.mkdtemp(prefix="wt-roadmap-")
    branch = f"wt-roadmap-{os.getpid()}"
    try:
        git(repo, "worktree", "add", "-q", "-b", branch, tmpdir, sha)
        git(tmpdir, "branch", "-q", f"--set-upstream-to=origin/{main}")
        return subprocess.run(
            ["git", "-C", tmpdir, "-c", "push.default=upstream", "push", "-q", "origin", f"{branch}:{main}"],
            capture_output=True, text=True, env=env,
        )
    finally:
        subprocess.run(["git", "-C", repo, "worktree", "remove", "--force", tmpdir], capture_output=True)
        subprocess.run(["git", "-C", repo, "branch", "-D", branch], capture_output=True)


def run_cloud(mode: str, change_id: str, arg: str | None, branch: str | None, dry: bool,
              verified: str | None = None) -> None:
    """Commit one roadmap edit directly on `origin/<main>` and push it — no working tree involved."""
    repo = git(".", "rev-parse", "--show-toplevel").strip()
    repo_name = os.path.basename(repo)
    main = main_branch(repo)
    if branch is None:
        branch = git(repo, "rev-parse", "--abbrev-ref", "HEAD").strip()
    env = dict(os.environ)
    push = None
    for attempt in range(6):
        git(repo, "fetch", "-q", "origin", main)
        base = git(repo, "rev-parse", f"origin/{main}").strip()
        old = git(repo, "show", f"{base}:{ROADMAP}")
        handoff, run_mode, run_arg = load_handoff(repo, base, mode, change_id, arg, verified)
        new = edit(old, run_mode, change_id, run_arg, repo_name, cloud_branch=branch if mode == "open" else None,
                   handoff=handoff)
        extra = carried_edits(context_state.GitReader(repo, base, {ROADMAP: new}), mode) if context_state else {}
        state = render_state(context_state.GitReader(repo, base, {ROADMAP: new, **extra})) if context_state else None
        if dry:
            sys.stdout.writelines(difflib.unified_diff(old.splitlines(True), new.splitlines(True), f"origin/{main}", "commit"))
            print_release_plan(repo, base, extra, [])
            print_state_diff(context_state.GitReader(repo, base).read(STATE) if context_state else None, state,
                             f"origin/{main}")
            return
        if not extra and unchanged(old, new, f"origin/{main}"):
            return
        msg = commit_message(old, run_mode, change_id, run_arg, f"cloud session, branch {branch}", new)
        session = os.environ.get("CLAUDE_CODE_REMOTE_SESSION_ID", "")
        if session.startswith("cse_"):
            msg += f"\nClaude-Session: https://claude.ai/code/session_{session[4:]}"
        with tempfile.TemporaryDirectory() as tmpdir:
            index_env = {**env, "GIT_INDEX_FILE": os.path.join(tmpdir, "index")}
            blob_path = os.path.join(tmpdir, "roadmap.md")
            with open(blob_path, "w", encoding="utf-8") as fh:
                fh.write(new)
            git(repo, "read-tree", base, env=index_env)
            blob = git(repo, "hash-object", "-w", blob_path, env=index_env).strip()
            git(repo, "update-index", "--cacheinfo", f"100644,{blob},{ROADMAP}", env=index_env)
            stage_files(repo, extra, index_env)
            if state is not None:
                state_path = os.path.join(tmpdir, "state.json")
                with open(state_path, "w", encoding="utf-8") as fh:
                    fh.write(state)
                state_blob = git(repo, "hash-object", "-w", state_path, env=index_env).strip()
                git(repo, "update-index", "--add", "--cacheinfo", f"100644,{state_blob},{STATE}", env=index_env)
            tree = git(repo, "write-tree", env=index_env).strip()
            sha = git(repo, "commit-tree", tree, "-p", base, "-m", msg, env=index_env).strip()
        push = push_roadmap_commit(repo, sha, main, env)
        if push.returncode == 0:
            # Move the local main branch forward only when this session is not standing on it.
            if git(repo, "rev-parse", "--abbrev-ref", "HEAD").strip() != main:
                subprocess.run(["git", "-C", repo, "update-ref", f"refs/heads/{main}", sha], capture_output=True)
            subprocess.run(["git", "-C", repo, "fetch", "-q", "origin", main], capture_output=True)
            print(f"{sha[:8]} {msg.splitlines()[0]} -> origin/{main}")
            return
        time.sleep(2 + attempt * 2)
    sys.exit(f"push to origin/{main} failed after 6 attempts: {push.stderr.strip()[:300] if push else ''}")


def run_cloud_branch(mode: str, change_id: str, arg: str | None, branch: str | None, dry: bool,
                     verified: str | None = None) -> None:
    """Commit one roadmap edit on the session's own branch (the checkout); push nothing."""
    repo = git(".", "rev-parse", "--show-toplevel").strip()
    repo_name = os.path.basename(repo)
    current = git(repo, "rev-parse", "--abbrev-ref", "HEAD").strip()
    if current == main_branch(repo):
        sys.exit(f"cloudState=branch: the session stands on `{current}` — switch to the change branch first")
    if branch is None:
        branch = current
    work_path = os.path.join(repo, ROADMAP)
    with open(work_path, encoding="utf-8") as fh:
        old = fh.read()
    handoff, mode, arg = load_handoff(repo, "HEAD", mode, change_id, arg, verified)
    new = edit(old, mode, change_id, arg, repo_name, cloud_branch=branch if mode == "open" else None,
               handoff=handoff)
    extra = carried_edits(context_state.FsReader(repo, {ROADMAP: new}), mode) if context_state else {}
    state = render_state(context_state.FsReader(repo, {ROADMAP: new, **extra})) if context_state else None
    if dry:
        sys.stdout.writelines(difflib.unified_diff(old.splitlines(True), new.splitlines(True), current, "commit"))
        for path, text in extra.items():
            before = context_state.FsReader(repo).read(path) or ""
            sys.stdout.writelines(difflib.unified_diff(before.splitlines(True), text.splitlines(True),
                                                       f"{current}:{path}", f"commit:{path}"))
        print_state_diff(context_state.FsReader(repo).read(STATE) if context_state else None, state, current)
        return
    if not extra and unchanged(old, new, current):
        return
    with open(work_path, "w", encoding="utf-8") as fh:
        fh.write(new)
    paths = [ROADMAP, *extra]
    for path, text in extra.items():
        with open(os.path.join(repo, path), "w", encoding="utf-8") as fh:
            fh.write(text)
    if state is not None:
        with open(os.path.join(repo, STATE), "w", encoding="utf-8") as fh:
            fh.write(state)
        git(repo, "add", "--", STATE)
        paths.append(STATE)
    msg = commit_message(old, mode, change_id, arg, f"cloud session, branch {branch}", new)
    session = os.environ.get("CLAUDE_CODE_REMOTE_SESSION_ID", "")
    if session.startswith("cse_"):
        msg += f"\nClaude-Session: https://claude.ai/code/session_{session[4:]}"
    git(repo, "commit", "-q", "-m", msg, "--", *paths)
    sha = git(repo, "rev-parse", "--short", "HEAD").strip()
    print(f"{sha} {msg.splitlines()[0]} -> {current} (not pushed; the branch carries the state)")


def hash_text(repo: str, text: str) -> str:
    with tempfile.NamedTemporaryFile("w", delete=False, encoding="utf-8") as tmp:
        tmp.write(text)
    try:
        return git(repo, "hash-object", "-w", tmp.name).strip()
    finally:
        os.unlink(tmp.name)


def run_local(mode: str, change_id: str, arg: str | None, dry: bool, verified: str | None = None) -> None:
    main_wt = main_root()
    repo_name = os.path.basename(main_wt)
    main = main_branch(main_wt)
    current = git(main_wt, "symbolic-ref", "--short", "HEAD").strip()
    if current != main:
        sys.exit(f"the main tree is on `{current}`, not on `{main}` — not committing")

    work_path = os.path.join(main_wt, ROADMAP)
    if dry:
        head_text = git(main_wt, "show", f"HEAD:{ROADMAP}")
        handoff, mode, arg = load_handoff(main_wt, "HEAD", mode, change_id, arg, verified)
        new_head = edit(head_text, mode, change_id, arg, repo_name, handoff=handoff)
        sys.stdout.writelines(difflib.unified_diff(head_text.splitlines(True), new_head.splitlines(True), "HEAD", "commit"))
        if context_state:
            extra = carried_edits(context_state.GitReader(main_wt, "HEAD", {ROADMAP: new_head}), mode)
            print_release_plan(main_wt, "HEAD", extra, [])
            print_state_diff(context_state.GitReader(main_wt, "HEAD").read(STATE),
                             render_state(context_state.GitReader(main_wt, "HEAD", {ROADMAP: new_head, **extra})),
                             "HEAD")
        return

    # Several sessions commit stages on the main branch at once. Every attempt re-reads HEAD,
    # checks right before committing that it did not move, and every failure removes its own
    # index entry (`reset -- ROADMAP`) before retrying or exiting — otherwise a lost race leaves
    # a blob staged on the main tree and every later call (of every session) refuses.
    for attempt in range(8):
        staged = subprocess.run(["git", "-C", main_wt, "diff", "--cached", "--quiet"])
        if staged.returncode != 0:
            if attempt < 7:
                time.sleep(3)
                continue
            sys.exit(f"the index on `{main}` holds someone else's staged changes — not committing under them; retry shortly")

        head_sha = git(main_wt, "rev-parse", "HEAD").strip()
        head_text = git(main_wt, "show", f"{head_sha}:{ROADMAP}")
        handoff, run_mode, run_arg = load_handoff(main_wt, head_sha, mode, change_id, arg, verified)
        new_head = edit(head_text, run_mode, change_id, run_arg, repo_name, handoff=handoff)
        extra = carried_edits(context_state.GitReader(main_wt, head_sha, {ROADMAP: new_head}), mode) \
            if context_state else {}
        if not extra and unchanged(head_text, new_head, main):
            return
        msg = commit_message(head_text, run_mode, change_id, run_arg, "separate worktree", new_head)
        with open(work_path, encoding="utf-8") as fh:
            work_text = fh.read()
        new_work = new_head if work_text == head_text else edit(work_text, run_mode, change_id, run_arg, repo_name,
                                                                handoff=handoff)

        state = render_state(context_state.GitReader(main_wt, head_sha, {ROADMAP: new_head, **extra})) \
            if context_state else None
        blob = hash_text(main_wt, new_head)
        state_blob = hash_text(main_wt, state) if state is not None else None
        expected = {path: git(main_wt, "show", f"{head_sha}:{path}") for path in extra}

        try:
            git(main_wt, "update-index", "--cacheinfo", f"100644,{blob},{ROADMAP}")
            stage_files(main_wt, extra)
            if state_blob:
                git(main_wt, "update-index", "--add", "--cacheinfo", f"100644,{state_blob},{STATE}")
            if git(main_wt, "rev-parse", "HEAD").strip() != head_sha:
                raise subprocess.CalledProcessError(1, "rev-parse", stderr="HEAD moved")
            git(main_wt, "commit", "-q", "-m", msg)
            break
        except subprocess.CalledProcessError as exc:
            subprocess.run(["git", "-C", main_wt, "reset", "-q", "--", ROADMAP, *extra], capture_output=True)
            if state_blob:
                subprocess.run(["git", "-C", main_wt, "reset", "-q", "--", STATE], capture_output=True)
            if attempt < 7:
                time.sleep(2)
                continue
            sys.exit(f"commit failed (index restored): {exc.stderr}")
    with open(work_path, "w", encoding="utf-8") as fh:
        fh.write(new_work)
    write_files(main_wt, extra, expected)
    if state is not None:
        with open(os.path.join(main_wt, STATE), "w", encoding="utf-8") as fh:
            fh.write(state)
    sha = git(main_wt, "rev-parse", "--short", "HEAD").strip()
    print(f"{sha} {msg.splitlines()[0]}")
    if work_text != head_text:
        print(f"note: roadmap.md on `{main}` holds someone else's uncommitted edits — left untouched, outside the commit")


# ---------------------------------------------------------------- released <tag>


DATE_TAG = re.compile(r"^v?(?P<y>[0-9]{4})[.-](?P<m>[0-9]{2})[.-](?P<d>[0-9]{2})(?:-[0-9]+)?$")


def project_zone(repo: str):
    """`workflow.json` → `timezone` as a tzinfo; the machine's zone when unset or unknown."""
    name = str((load_config(repo).get("timezone") or "")).strip()
    if name:
        try:
            from zoneinfo import ZoneInfo
            return ZoneInfo(name)
        except Exception:  # noqa: BLE001 - an unknown zone or a missing tz database falls back to the machine's zone
            print(f"note: unknown `timezone` {name!r} in context/workflow.json — using the machine's zone",
                  file=sys.stderr)
    return None


def project_today(repo: str) -> str:
    """Today's date in the project's time zone."""
    return dt.datetime.now(dt.timezone.utc).astimezone(project_zone(repo)).date().isoformat()


def release_date(repo: str, tag: str) -> str:
    """The day `tag` was cut, in the project's time zone.

    A date tag (`vYYYY.MM.DD[-n]`) names its day. Otherwise the tag's creator time (the tagger date of an annotated
    tag, the committer date of a lightweight one) is converted to `timezone`: the date git prints keeps the offset
    the commit was made in, which a merge on the forge takes from the merging account, one day off late at night."""
    named = DATE_TAG.match(tag)
    if named:
        try:
            return dt.date(int(named["y"]), int(named["m"]), int(named["d"])).isoformat()
        except ValueError:
            pass
    stamp = git(repo, "for-each-ref", "--format=%(creatordate:unix)", f"refs/tags/{tag}").strip()
    if not stamp.isdigit():
        return project_today(repo)
    return dt.datetime.fromtimestamp(int(stamp), dt.timezone.utc).astimezone(project_zone(repo)).date().isoformat()


def resolve_tag(repo: str, tag: str, cloud: bool) -> tuple[str, str]:
    """(commit of `tag`, its date in the project's zone). A cloud session fetches the tag first; an unknown tag stops
    the run."""
    if cloud:
        subprocess.run(["git", "-C", repo, "fetch", "-q", "origin", f"refs/tags/{tag}:refs/tags/{tag}"],
                       capture_output=True)
    found = subprocess.run(["git", "-C", repo, "rev-parse", "--verify", "-q", f"refs/tags/{tag}^{{commit}}"],
                           capture_output=True, text=True)
    if found.returncode != 0:
        sys.exit(f"tag `{tag}` not found (fetch it first: git fetch origin tag {tag})")
    return found.stdout.strip(), release_date(repo, tag)


def carried_changes(repo: str, rev: str) -> dict[str, str]:
    """change ID -> archive folder of every change archived in the tree of `rev`."""
    listed = git(repo, "ls-tree", "-d", "--name-only", rev, "context/archive/").splitlines()
    out = {}
    for path in listed:
        match = re.match(r"^context/archive/[0-9]{4}-[0-9]{2}-[0-9]{2}-(?P<id>.+)$", path)
        if match:
            out[match["id"]] = path
    return out


def merge_shas(repo: str, rev: str, folders: dict[str, str]):
    """For the close's `## Summary`: the first-parent commit on `rev` that brought each change's archive folder."""
    def lookup(cids: set[str]) -> dict[str, str]:
        out = {}
        for cid in cids:
            if cid in folders:
                sha = git(repo, "log", "--first-parent", "--diff-filter=A", "--format=%H", "-1", rev, "--",
                          folders[cid]).strip()
                if sha:
                    out[cid] = sha[:8]
        return out
    return lookup


def plan_release(repo: str, rev: str, tag: str, cloud: bool) -> tuple[dict, list[str], str | None, str]:
    """The files a release of `tag` changes on `rev`, the report, the new state.json, the commit message."""
    tag_sha, tag_date = resolve_tag(repo, tag, cloud)
    carried = set(carried_changes(repo, tag_sha))
    reader = context_state.GitReader(repo, rev) if context_state else None

    def read(path: str) -> str | None:
        shown = subprocess.run(["git", "-C", repo, "show", f"{rev}:{path}"], capture_output=True, text=True)
        return shown.stdout if shown.returncode == 0 else None

    def listdir(path: str) -> list[tuple[str, bool]]:
        listed = git(repo, "ls-tree", rev, f"{path.rstrip('/')}/").splitlines()
        return [(line.split("\t", 1)[1].rsplit("/", 1)[-1], line.split()[1] == "tree") for line in listed]

    def exists(path: str) -> bool:
        return bool(git(repo, "ls-tree", rev, path).strip())

    today = project_today(repo)
    changes, report = wt_release.settle(read, listdir, exists, carried, tag, tag_date, today,
                                        merge_shas(repo, rev, carried_changes(repo, rev)))
    if reader and changes:
        extra, labels = settle_carried(context_state.GitReader(repo, rev, changes))
        changes = {**changes, **extra}
        report += [f"settled {label}" for label in labels]
    state = render_state(context_state.GitReader(repo, rev, changes)) if changes and reader else None
    closed = wt_release.ROADMAP in changes and changes[wt_release.ROADMAP] is None
    slug = wt_release.frontmatter_value(read(wt_release.ROADMAP) or "", "roadmap") or "roadmap"
    subject = f"docs(roadmap): close {slug} after release {tag}" if closed else f"docs(roadmap): released {tag}"
    body = "\n".join(f"- {line}" for line in report)
    return changes, report, state, f"{subject}\n\n{body}\n\n{COAUTHOR}" if body else f"{subject}\n\n{COAUTHOR}"


def stage_files(repo: str, files: dict[str, str | None], env: dict[str, str] | None = None) -> None:
    for path, text in files.items():
        if text is None:
            git(repo, "update-index", "--force-remove", "--", path, env=env)
        else:
            blob = hash_text(repo, text)
            git(repo, "update-index", "--add", "--cacheinfo", f"100644,{blob},{path}", env=env)


def write_files(root: str, files: dict[str, str | None], expected: dict[str, str | None]) -> None:
    """Mirror the commit into the working tree, but only where the file still matches what the commit replaced."""
    for path, text in files.items():
        full = os.path.join(root, path)
        try:
            with open(full, encoding="utf-8") as fh:
                current = fh.read()
        except FileNotFoundError:
            current = None
        if current != expected.get(path):
            print(f"note: {path} holds uncommitted edits — left untouched, outside the commit")
            continue
        if text is None:
            if current is not None:
                os.remove(full)
        else:
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as fh:
                fh.write(text)


def print_release_plan(repo: str, rev: str, files: dict[str, str | None], report: list[str]) -> None:
    for path, text in files.items():
        old = subprocess.run(["git", "-C", repo, "show", f"{rev}:{path}"], capture_output=True, text=True)
        before = old.stdout if old.returncode == 0 else ""
        sys.stdout.writelines(difflib.unified_diff(before.splitlines(True), (text or "").splitlines(True),
                                                   f"{rev[:8]}:{path}", f"commit:{path}"))
    for line in report:
        print(line)


def run_released(tag: str, dry: bool, cloud: bool) -> None:
    branch_mode = cloud and cloud_state() in ("branch", "action")
    if cloud and not branch_mode:
        repo = git(".", "rev-parse", "--show-toplevel").strip()
        main = main_branch(repo)
        push = None
        for attempt in range(6):
            git(repo, "fetch", "-q", "origin", main)
            base = git(repo, "rev-parse", f"origin/{main}").strip()
            changes, report, state, msg = plan_release(repo, base, tag, cloud=True)
            files = {**changes, **({STATE: state} if state is not None else {})}
            if dry:
                print_release_plan(repo, base, files, report)
                return
            if not changes:
                print(f"nothing the release {tag} settles on origin/{main} — nothing to commit")
                return
            with tempfile.TemporaryDirectory() as tmpdir:
                env = {**os.environ, "GIT_INDEX_FILE": os.path.join(tmpdir, "index")}
                git(repo, "read-tree", base, env=env)
                stage_files(repo, files, env)
                tree = git(repo, "write-tree", env=env).strip()
                sha = git(repo, "commit-tree", tree, "-p", base, "-m", msg, env=env).strip()
            push = push_roadmap_commit(repo, sha, main, dict(os.environ))
            if push.returncode == 0:
                subprocess.run(["git", "-C", repo, "fetch", "-q", "origin", main], capture_output=True)
                print(f"{sha[:8]} {msg.splitlines()[0]} -> origin/{main}")
                for line in report:
                    print(line)
                return
            time.sleep(2 + attempt * 2)
        sys.exit(f"push to origin/{main} failed after 6 attempts: {push.stderr.strip()[:300] if push else ''}")

    repo = git(".", "rev-parse", "--show-toplevel").strip() if branch_mode else main_root()
    if not branch_mode:
        current = git(repo, "symbolic-ref", "--short", "HEAD").strip()
        if current != main_branch(repo):
            sys.exit(f"the main tree is on `{current}`, not on `{main_branch(repo)}` — not committing")
    head = git(repo, "rev-parse", "HEAD").strip()
    changes, report, state, msg = plan_release(repo, head, tag, cloud=cloud)
    files = {**changes, **({STATE: state} if state is not None else {})}
    if dry:
        print_release_plan(repo, head, files, report)
        return
    if not changes:
        print(f"nothing the release {tag} settles — nothing to commit")
        return
    if subprocess.run(["git", "-C", repo, "diff", "--cached", "--quiet"]).returncode != 0:
        sys.exit("the index holds someone else's staged changes — not committing under them; retry shortly")
    expected = {}
    for path in files:
        shown = subprocess.run(["git", "-C", repo, "show", f"HEAD:{path}"], capture_output=True, text=True)
        expected[path] = shown.stdout if shown.returncode == 0 else None
    try:
        stage_files(repo, files)
        git(repo, "commit", "-q", "-m", msg)
    except subprocess.CalledProcessError as exc:
        subprocess.run(["git", "-C", repo, "reset", "-q", "--", *files], capture_output=True)
        sys.exit(f"commit failed (index restored): {exc.stderr}")
    write_files(repo, files, expected)
    print(f"{git(repo, 'rev-parse', '--short', 'HEAD').strip()} {msg.splitlines()[0]}")
    for line in report:
        print(line)


# ---------------------------------------------------------------- sync (cloudState "action")

CLOSED_STATUSES = ("done", "dropped", "carried")
ROW_CHANGE_RE = re.compile(r"^\| \*\*[A-Z]+-\d+\*\* \| `(?P<cid>[^`]+)` \|")
QUEUED_DIR = "context/foundation/roadmaps"
QUEUED_RE = re.compile(r"^context/foundation/roadmaps/roadmap-[^/]+\.md$")
ARCHIVE_DIR_RE = re.compile(r"^context/archive/[0-9]{4}-[0-9]{2}-[0-9]{2}-(?P<cid>.+)$")
OPEN_CHANGE_RE = re.compile(r"^context/(?:changes|backlog/[^/]+)/(?P<cid>[^/]+)/change\.md$")


def cloud_state() -> str:
    return str((load_config().get("worktree") or {}).get("cloudState") or "main")


def archived_change_ids(repo: str, rev: str) -> set[str]:
    listed = subprocess.run(["git", "-C", repo, "ls-tree", "-d", "--name-only", rev, "context/archive/"],
                            capture_output=True, text=True)
    return {m["cid"] for m in (ARCHIVE_DIR_RE.match(name) for name in listed.stdout.splitlines()) if m}


def pending_change_ids(roadmap: str, archived: set[str]) -> list[str]:
    """Change ids whose row is still open although the change is archived on the main branch."""
    out = []
    for line in roadmap.splitlines():
        match = ROW_CHANGE_RE.match(line)
        if not match or match["cid"] not in archived:
            continue
        if row_status(line).replace("*", "").strip().startswith(CLOSED_STATUSES):
            continue
        out.append(match["cid"])
    return out


def open_change_ids(repo: str, rev: str) -> set[str]:
    """Change ids that still have an open folder at `rev`: `context/changes/<id>/` or a backlog entry
    `context/backlog/<roadmap-slug>/<id>/`."""
    listed = subprocess.run(["git", "-C", repo, "ls-tree", "-r", "--name-only", rev, "context/changes/",
                             "context/backlog/"], capture_output=True, text=True)
    return {m["cid"] for m in (OPEN_CHANGE_RE.match(name) for name in listed.stdout.splitlines()) if m}


def sync_refusal(handoff: dict, cid: str, rid: str, open_ids: set[str]) -> str | None:
    """Why the sync must not settle row `rid` from the archived change `cid`, or None when the archive is this row's.

    A change id can be reused: an old, unrelated change archived months ago and a new backlog entry or row with the
    same id. Settling then marks work done that never happened, so the sync settles a row only when the archived
    change.md names this row in `roadmap_item`, carries a `## Roadmap handoff`, and no open folder has the same id.
    """
    archive = f"context/{handoff['archive']}"
    if cid in open_ids:
        return (f"`{cid}` is archived in {archive} but still open in context/changes/ or context/backlog/ "
                f"(a reused change id); give the open change a unique id, the row stays as it is")
    if handoff.get("roadmap_item") != rid:
        named = f"`{handoff['roadmap_item']}`" if handoff.get("roadmap_item") else "no roadmap item"
        return (f"{archive}change.md names {named}, not {rid} (a reused change id or a missing `roadmap_item`); "
                f"the row stays as it is")
    if not handoff.get("found"):
        return f"{archive}change.md has no `## Roadmap handoff`; the row stays as it is"
    return None


def roadmap_paths(repo: str, rev: str) -> list[str]:
    """The roadmap files at `rev` whose rows the sync settles: the active roadmap first, then every queued
    thematic roadmap (`context/foundation/roadmaps/roadmap-<name>.md`), sorted by path. Items of a queued roadmap
    run beside the active one, so their rows are settled in their own file after the merge too."""
    listed = subprocess.run(["git", "-C", repo, "ls-tree", "--name-only", rev, f"{QUEUED_DIR}/"],
                            capture_output=True, text=True)
    queued = sorted(name for name in listed.stdout.splitlines() if QUEUED_RE.match(name))
    return [ROADMAP, *queued]


def plan_sync(repo: str, rev: str) -> tuple[dict[str, str], list[str], list[str]]:
    """(files to write, `<ID> <status>` labels of the settled items, problems) for the tree at `rev`."""
    archived = archived_change_ids(repo, rev)
    open_ids = open_change_ids(repo, rev)
    repo_name = os.path.basename(repo)
    files: dict[str, str] = {}
    settled: list[str] = []
    problems: list[str] = []
    for path in roadmap_paths(repo, rev):
        shown = subprocess.run(["git", "-C", repo, "show", f"{rev}:{path}"], capture_output=True, text=True)
        if shown.returncode != 0:
            continue
        old = new = shown.stdout
        for cid in pending_change_ids(old, archived):
            where = "" if path == ROADMAP else f" ({os.path.basename(path)})"
            try:
                lines = new.splitlines(keepends=True)
                rid = item_id(lines[find_row(lines, cid)], cid)
                handoff = read_handoff(repo, rev, cid)
                refusal = sync_refusal(handoff, cid, rid, open_ids)
                if refusal:
                    problems.append(f"{cid}{where}: {refusal}")
                    continue
                handoff, run_mode, run_arg = load_handoff(repo, rev, "done", cid)
                candidate = edit(new, run_mode, cid, run_arg, repo_name, handoff=handoff)
            except SystemExit as exc:  # the script's own refusals: report the item, settle the others
                problems.append(f"{cid}{where}: {exc.code}")
                continue
            new = candidate
            lines = new.splitlines(keepends=True)
            row = lines[find_row(lines, cid)]
            settled.append(f"{item_id(row, cid)} {row_status(row).strip().split(' ')[0]}")
        if new != old:
            files[path] = new
    if context_state is not None:
        carried, labels = settle_carried(context_state.GitReader(repo, rev, dict(files)))
        files.update(carried)
        settled += labels
        reader = context_state.GitReader(repo, rev, dict(files))
        if reader.exists("context"):
            state = context_state.render_state(reader)
            if state != reader.read(STATE):
                files[STATE] = state
    return files, settled, problems


def commit_on(repo: str, base: str, files: dict[str, str], msg: str) -> str:
    with tempfile.TemporaryDirectory() as tmpdir:
        env = {**os.environ, "GIT_INDEX_FILE": os.path.join(tmpdir, "index")}
        git(repo, "read-tree", base, env=env)
        stage_files(repo, dict(files), env)
        tree = git(repo, "write-tree", env=env).strip()
        return git(repo, "commit-tree", tree, "-p", base, "-m", msg, env=env).strip()


def sync_message(settled: list[str]) -> str:
    what = ", ".join(settled) if settled else "context/state.json"
    return f"docs(roadmap): sync after merge: {what}"


def write_output(**values: str) -> None:
    """Step outputs for the workflow (`pushed`, `sha`), when it runs in GitHub Actions."""
    path = os.environ.get("GITHUB_OUTPUT")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as fh:
        for key, value in values.items():
            fh.write(f"{key}={value}\n")


def report_problems(problems: list[str]) -> int:
    for problem in problems:
        prefix = "::error title=roadmap-sync::" if os.environ.get("GITHUB_ACTIONS") == "true" else "problem: "
        print(f"{prefix}{problem}")
    return 1 if problems else 0


def run_sync(dry: bool, push: bool) -> int:
    repo = git(".", "rev-parse", "--show-toplevel").strip()
    main = main_branch(repo)
    result = None
    for attempt in range(6):
        if push:
            git(repo, "fetch", "-q", "origin", main)
            base = git(repo, "rev-parse", f"origin/{main}").strip()
        else:
            base = git(repo, "rev-parse", "HEAD").strip()
        files, settled, problems = plan_sync(repo, base)
        if dry:
            print_release_plan(repo, base, files, [f"settles {label}" for label in settled])
            return report_problems(problems)
        if not files:
            print(f"roadmap and context/state.json on {main} already in sync — nothing to commit")
            write_output(pushed="false")
            return report_problems(problems)
        msg = sync_message(settled)
        sha = commit_on(repo, base, files, msg)
        if not push:
            git(repo, "merge", "-q", "--ff-only", sha)
            print(f"{sha[:8]} {msg}")
            return report_problems(problems)
        result = subprocess.run(["git", "-C", repo, "push", "-q", "origin", f"{sha}:refs/heads/{main}"],
                                capture_output=True, text=True)
        if result.returncode == 0:
            print(f"{sha[:8]} {msg} -> origin/{main}")
            write_output(pushed="true", sha=sha)
            return report_problems(problems)
        time.sleep(2 + attempt * 2)
    sys.exit(f"push to origin/{main} failed after 6 attempts: {result.stderr.strip()[:300] if result else ''}")


def main() -> None:
    argv = sys.argv[1:]
    dry = "--dry-run" in argv
    cloud = "--cloud" in argv or os.environ.get("CLAUDE_CODE_REMOTE") == "true"
    args = [a for a in argv if a not in ("--dry-run", "--cloud")]
    if args[:1] == ["sync"]:
        if any(a not in ("sync", "--push") for a in args):
            sys.exit(__doc__)
        sys.exit(run_sync(dry, "--push" in args))
    if args[:1] == ["released"]:
        if len(args) != 2:
            sys.exit(__doc__)
        run_released(args[1], dry, cloud)
        return
    note = branch = waiting = verified = None
    if "--verified" in args:
        k = args.index("--verified")
        verified = args[k + 1]
        del args[k:k + 2]
    if "--waiting" in args:
        k = args.index("--waiting")
        waiting = args[k + 1]
        del args[k:k + 2]
    if "--note" in args:
        k = args.index("--note")
        note = args[k + 1]
        del args[k:k + 2]
    if "--branch" in args:
        k = args.index("--branch")
        branch = args[k + 1]
        del args[k:k + 2]
    valid = (
        len(args) >= 2 and args[0] in ("open", "stage", "ready", "done", "done_code")
        and (args[0] != "stage" or len(args) == 3)
        and (args[0] == "stage" or len(args) == 2)
        and (args[0] != "done_code" or bool(waiting))
    )
    if not valid:
        sys.exit(__doc__)
    mode, change_id = args[0], args[1]
    arg = {"open": note, "stage": args[2] if mode == "stage" else None, "done_code": waiting}.get(mode)
    state_mode = cloud_state() if cloud else "local"
    if state_mode == "action" and (mode in ("open", "stage", "ready") or (mode == "done" and not verified)):
        print(f"cloudState=action: the roadmap-sync workflow writes `{mode}` of `{change_id}` on the main branch "
              f"after the merge (from the archived change's handoff); nothing to commit here")
        return
    if state_mode in ("branch", "action"):
        run_cloud_branch(mode, change_id, arg, branch, dry, verified)
    elif cloud:
        run_cloud(mode, change_id, arg, branch, dry, verified)
    else:
        run_local(mode, change_id, arg, dry, verified)


if __name__ == "__main__":
    main()
