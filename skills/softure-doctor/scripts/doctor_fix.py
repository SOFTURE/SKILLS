#!/usr/bin/env python3
"""softure-doctor --fix: the mechanical repairs of history, as a dry run unless `--write` is given.

    doctor.py --fix [--write] [--json] [--root <dir>]
    npx --no softure-skills doctor --fix [--write]

These shapes are mechanical, and only files under `context/` are edited:

  archived-change-status   an archived change.md gets `status: archived`; the old value is kept as
                           `legacy_status` in its front matter (a missing status gets none)
  index-missing-file       a row of an index inside an archive folder (`context/archive/`,
                           `context/foundation/archive/`) that links a missing file is rewritten to the
                           file's current path when git history shows where it moved (rename detection,
                           followed across several moves); a file that was deleted on purpose (git shows
                           the deletion, no rename) is marked `(removed in <sha>)` with the deleting commit

  dropped Progress item    an unticked item of an archived plan's `## Progress` that is struck through or
                           carries a dropped/cancelled/not-applicable note is normalised to
                           `- [x] ~~<item>~~ — dropped: <note>` (the doctor already reads it as dropped)
  carried entry            an unticked owner check or pre-release step of an archived roadmap, or an open row,
                           whose text carries a carry marker (`→ roadmap-<slug>`, `carried to <roadmap>`) naming a
                           roadmap that exists (queued, archived or the live one): the check is ticked
                           `- [x] <text> — carried to <path>`, the row (and its item block) becomes
                           `carried (to <path>)`; a marker whose roadmap does not exist is left alone and named
  carried target           a carried row of a live roadmap that names its target item (`carried (to roadmap.md
                           XX-1, #N)`) whose target is done becomes `done (in <roadmap> XX-1, #N)`, one whose target
                           was dropped becomes `dropped (target <roadmap> XX-1 dropped, #N)` (its item block too);
                           the target is looked up in the named roadmap, then in the archived ones (a closed
                           roadmap moved there); a target no roadmap holds is left alone and named. Rows in a
                           legacy form (`carried (XX-1, done <date>)`, `moved to XX-1`, `-> XX-1`, a bare ID) settle
                           the same way, normalised to the standard form; a carried row that names no item it can
                           follow is left alone, and the skip says exactly what to write (`carried-target-unknown`)
  settled queued entry     a ticked owner entry of a queued roadmap carried from a closed one (`- origin:` or a
                           `(carried over from …)` tail): its outcome is written on the archived line it came from
                           (`— carried to <queued> — done: #N`) and the entry, with its fields, leaves the queued
                           roadmap; one whose archived line is not found, or a ticked entry without an origin in
                           the later roadmap, is left alone and named (`queued-roadmap-settled-entry`)
  empty queued roadmap     a queued roadmap with no row and no open owner entry (`queued-roadmap-empty`) is
                           removed, with the files of its `context/backlog/roadmap-<slug>/` folder when that holds no
                           entry folder; a backlog folder that still holds entries is left alone and named
  block status             an item block of a live roadmap (roadmap.md, a queued one) whose `- **Status:**`
                           contradicts its at-a-glance row takes the row's status cell (scripts write the row;
                           the block mirrors it, WORKFLOW §5)
  state.json               regenerated when the edits above change what it derives (a project that keeps it)

Everything else (an index row whose target is not in the history this checkout holds, a live index)
is a judgement case: `doctor.py --sweep` lists it with evidence. A shallow clone works: what it cannot
see is skipped and named, never guessed.
Every edit is printed; a second run after `--write` changes nothing.

Importable: `from doctor_fix import plan_fixes, apply_fixes`.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from context_state import _merge_overrides, frontmatter  # noqa: E402

ARCHIVE_PREFIXES = ("context/archive/", "context/foundation/archive/")
REMOVED_MARK = "removed in"
MAX_HOPS = 10


# ---------------------------------------------------------------- git history


class History:
    """Where files under a git checkout went. `usable` is False without git; `shallow` marks a shallow
    clone, whose answers cover only the commits it holds."""

    def __init__(self, root: str | None) -> None:
        self.root = root
        self.usable = False
        self.shallow = False
        if root:
            probe = self._git("rev-parse", "--is-shallow-repository")
            self.usable = probe.returncode == 0
            self.shallow = probe.stdout.strip() == "true"

    def _git(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["git", "-C", self.root or ".", *args], capture_output=True, text=True)

    def short(self, sha: str) -> str:
        out = self._git("rev-parse", "--short", sha)
        return out.stdout.strip() if out.returncode == 0 else sha[:7]

    def exists_now(self, rel: str) -> bool:
        return os.path.exists(os.path.join(self.root or ".", rel))

    def trace(self, rel: str) -> tuple[str, str] | None:
        """("moved", <current path>) or ("removed", <short sha of the commit that deleted it>); None when
        the history this checkout holds shows neither (never there, or past a shallow clone's edge)."""
        if not self.usable:
            return None
        current = rel.rstrip("/")
        last = None
        for _ in range(MAX_HOPS):
            if current != rel.rstrip("/") and self.exists_now(current):
                return "moved", current
            log = self._git("log", "-1", "--no-merges", "--format=%H", "--", current)
            sha = log.stdout.strip()
            if log.returncode != 0 or not sha:
                break
            last = (sha, current)
            moved_to = self._renamed_in(sha, current)
            if not moved_to or moved_to == current:
                break
            current = moved_to
        if last is None:
            return None
        if current != rel.rstrip("/") and self.exists_now(current):
            return "moved", current
        sha, path = last
        if self.exists_now(path) or not self._deleted_in(sha, path):
            return None
        return "removed", self.short(sha)

    def _deleted_in(self, sha: str, path: str) -> bool:
        """Whether commit `sha` deletes `path` (a file, or every file under a folder)."""
        shown = self._git("show", "-M", "--name-status", "--format=", sha)
        statuses = [line.split("\t") for line in shown.stdout.splitlines()]
        hits = [parts[0] for parts in statuses if len(parts) >= 2
                and (parts[1] == path or parts[1].startswith(path + "/"))]
        return bool(hits) and all(status == "D" for status in hits)

    def _renamed_in(self, sha: str, path: str) -> str | None:
        shown = self._git("show", "-M", "--name-status", "--format=", sha)
        moves: dict[str, int] = {}
        for line in shown.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) != 3 or not parts[0].startswith("R"):
                continue
            old, new = parts[1], parts[2]
            if old == path:
                return new
            if old.startswith(path + "/"):  # a folder: where most of its files went
                rest = old[len(path):]
                if new.endswith(rest):
                    target = new[: len(new) - len(rest)]
                    moves[target] = moves.get(target, 0) + 1
        return max(moves, key=moves.get) if moves else None


# ---------------------------------------------------------------- the edits


def fix_change_status(text: str) -> tuple[str, str] | None:
    """The change.md text with `status: archived` (and `legacy_status`), and what changed; None when fine."""
    match = re.match(r"^---\n(.*?)\n---", text, re.DOTALL)
    if not match:
        return "---\nstatus: archived\n---\n\n" + text, "status missing -> archived (front matter added)"
    lines = match.group(1).split("\n")
    meta = frontmatter(text)
    old = meta.get("status")
    if old == "archived":
        return None
    index = next((i for i, line in enumerate(lines) if re.match(r"^status:", line)), None)
    if index is None:
        lines.append("status: archived")
        what = "status missing -> archived"
    else:
        raw = re.sub(r"^status:\s*", "", lines[index]).split(" #", 1)[0].strip()
        lines[index] = "status: archived"
        if "legacy_status" not in meta and raw:
            lines.insert(index + 1, f"legacy_status: {raw}")
        what = f"status {old or 'empty'} -> archived" + (f" (legacy_status: {raw})" if raw else "")
    body = "---\n" + "\n".join(lines) + "\n---" + text[match.end():]
    return body, what


def _relative(new_path: str, missing: dict, original_candidate: str) -> str:
    """`new_path` written the way the row wrote the old one (relative to the index, context/ or the root)."""
    target = missing["target"]
    anchor = ""
    if missing["kind"] == "link" and "#" in target:
        anchor = "#" + target.split("#", 1)[1]
    trailing = "/" if target.split("#", 1)[0].endswith("/") else ""
    if missing["kind"] == "link":
        start = missing["base"]
    else:
        base = missing["base"]
        joined = os.path.normpath(os.path.join(base, target)).replace(os.sep, "/").rstrip("/")
        context_joined = os.path.normpath(os.path.join("context", target)).replace(os.sep, "/").rstrip("/")
        start = base if joined == original_candidate else ("context" if context_joined == original_candidate else ".")
    rel = os.path.relpath(new_path, start).replace(os.sep, "/") if start != "." else new_path
    return rel + trailing + anchor


def _replace_target(line: str, missing: dict, replacement: str | None, gone_note: str | None) -> str:
    target = missing["target"]
    if missing["kind"] == "link":
        pattern = re.compile(r"\[([^\]]*)\]\(" + re.escape(target) + r"((?:\s+\"[^\"]*\")?)\)")
        if replacement is not None:
            return pattern.sub(lambda m: f"[{m.group(1)}]({replacement}{m.group(2)})", line, count=1)
        return pattern.sub(lambda m: f"{m.group(1)} ({gone_note}: {target})", line, count=1)
    cell = re.compile(r"(\|\s*)`?" + re.escape(target) + r"`?(\s*\|)")
    if replacement is not None:
        return cell.sub(lambda m: f"{m.group(1)}`{replacement}`{m.group(2)}", line, count=1)
    return cell.sub(lambda m: f"{m.group(1)}{target} ({gone_note}){m.group(2)}", line, count=1)


def plan_fixes(reader, root: str | None) -> dict:
    """The edits `--fix` would make: {"edits": [...], "skipped": [...], "files": {path: new text}}."""
    import doctor  # noqa: E402  (doctor imports this module lazily too)

    edits: list[dict] = []
    skipped: list[dict] = []
    files: dict[str, str] = {}

    for name, is_dir in reader.listdir(doctor.ARCHIVE_DIR):
        if not is_dir:
            continue
        rel = f"{doctor.ARCHIVE_DIR}/{name}/change.md"
        text = reader.read(rel)
        if text is None:
            continue
        fixed = fix_change_status(text)
        if fixed:
            files[rel] = fixed[0]
            edits.append({"code": "archived-change-status", "path": rel, "what": fixed[1]})

    for name, is_dir in reader.listdir(doctor.ARCHIVE_DIR):
        if not is_dir:
            continue
        rel = f"{doctor.ARCHIVE_DIR}/{name}/plan.md"
        text = reader.read(rel)
        if text is None:
            continue
        lines = text.split("\n")
        in_progress = False
        for index, line in enumerate(lines):
            if line.startswith("## "):
                in_progress = line[3:].strip() == "Progress"
                continue
            box = re.match(r"^(\s*)- \[ \] (.+)$", line) if in_progress else None
            normalised = doctor.dropped_line(box.group(2)) if box else None
            if normalised:
                lines[index] = f"{box.group(1)}- [x] {normalised}"
                edits.append({"code": "archived-change-progress", "path": rel, "line": index + 1,
                              "what": f"dropped item normalised: {normalised}"})
        if lines != text.split("\n"):
            files[rel] = "\n".join(lines)

    _plan_carried(reader, files, edits, skipped)
    _plan_carried_targets(reader, files, edits, skipped)
    _plan_queued_settled(reader, files, edits, skipped)
    _plan_block_status(reader, files, edits)

    history = History(root)
    for missing in doctor.missing_index_targets(reader):
        if not missing["path"].startswith(ARCHIVE_PREFIXES):
            skipped.append({"code": "index-missing-file", "path": missing["path"], "target": missing["target"],
                            "why": "a live index: fix or drop the row by hand (--sweep)"})
            continue
        if not history.usable:
            skipped.append({"code": "index-missing-file", "path": missing["path"], "target": missing["target"],
                            "why": "not a git checkout"})
            continue
        found = None
        for candidate in missing["candidates"]:
            traced = history.trace(candidate)
            if traced:
                found = (candidate, traced)
                break
        if not found:
            why = ("not moved or deleted in the history this shallow clone holds (fetch more with "
                   "`git fetch --deepen`), or never in git: fix or drop the row (--sweep)" if history.shallow
                   else "git shows no move or deletion (never in git?): fix or drop the row (--sweep)")
            skipped.append({"code": "index-missing-file", "path": missing["path"], "target": missing["target"],
                            "why": why})
            continue
        candidate, (kind, value) = found
        text = files.get(missing["path"], reader.read(missing["path"]) or "")
        lines = text.split("\n")
        index = missing["line"] - 1
        if index >= len(lines):
            continue
        if kind == "moved":
            new_target = _relative(value, missing, candidate)
            lines[index] = _replace_target(lines[index], missing, new_target, None)
            what = f"`{missing['target']}` -> `{new_target}` (moved to {value})"
        else:
            note = f"{REMOVED_MARK} {value}"
            lines[index] = _replace_target(lines[index], missing, None, note)
            what = f"`{missing['target']}` marked ({note})"
        files[missing["path"]] = "\n".join(lines)
        edits.append({"code": "index-missing-file", "path": missing["path"], "line": missing["line"], "what": what})
    _plan_owner_steps(reader, files, edits)
    _plan_empty_queued(reader, files, edits, skipped)
    _plan_state(reader, files, edits)
    return {"edits": edits, "skipped": skipped, "files": files}


def _plan_state(reader, files: dict[str, str], edits: list[dict]) -> None:
    """A project that keeps context/state.json gets it regenerated when the edits change what it derives (a settled
    carried row changes the roadmap counts), so the fix leaves no `state-stale` behind."""
    from context_state import STATE_PATH, render_state

    old = reader.read(STATE_PATH)
    if not files or old is None:
        return
    new = render_state(_Overlay(reader, files))
    if new != old:
        files[STATE_PATH] = new
        edits.append({"code": "state-stale", "path": STATE_PATH, "what": "regenerated after the edits above"})


def _plan_owner_steps(reader, files: dict[str, str], edits: list[dict]) -> None:
    """Open owner steps of a live roadmap that ask the same action become one entry listing the items (§12.1)."""
    import doctor  # noqa: E402

    from context_state import QUEUED_DIR, ROADMAP_PATH, merge_owner_steps

    for path in [ROADMAP_PATH, *doctor._files(reader, QUEUED_DIR, r"^roadmap-.+\.md$")]:
        text = files.get(path, reader.read(path))
        if text is None:
            continue
        new, groups = merge_owner_steps(text)
        if not groups:
            continue
        files[path] = new
        for group in groups:
            edits.append({"code": "owner-step-duplicate", "path": path, "line": group["line"],
                          "what": f"merged \"{group['action']}\" for {', '.join(group['items']) or 'no item'}"})


def _foundation_relative(path: str) -> str:
    prefix = "context/foundation/"
    return path[len(prefix):] if path.startswith(prefix) else path


def _plan_carried(reader, files: dict[str, str], edits: list[dict], skipped: list[dict]) -> None:
    """Tick carry-marked checks and close carry-marked rows of archived roadmaps whose target roadmap exists."""
    import doctor  # noqa: E402

    from context_state import CHECKBOX_RE, OWNER_SECTION, RELEASE_SECTION, pending_release_roadmaps, roadmap_rows

    pending = pending_release_roadmaps(reader)
    for path in doctor._archived_roadmaps(reader):
        text = files.get(path, reader.read(path) or "")
        lines = text.split("\n")
        wanted = {OWNER_SECTION} | ({RELEASE_SECTION} if path not in pending else set())
        open_rows = {row["id"]: row for row in roadmap_rows(text) if row["status"] not in doctor.CLOSED_STATUSES}
        section = None
        for index, line in enumerate(lines):
            if line.startswith("## "):
                section = line[3:].strip()
                continue
            box = CHECKBOX_RE.match(line)
            row = re.match(r"^\|\s*\*\*([A-Z]+-\d+)\*\*\s*\|", line)
            if box and box.group("mark") == " " and section in wanted:
                subject = box.group("text")
            elif row and row.group(1) in open_rows:
                subject = [cell.strip() for cell in line.strip().strip("|").split("|")][-1]
            else:
                continue
            target = doctor.carry_target(subject)
            if not target:
                continue
            found = doctor.resolve_carry(reader, target)
            if not found:
                skipped.append({"code": "archived-roadmap-open-checks" if box else "archived-roadmap-open-items",
                                "path": path, "line": index + 1,
                                "why": f"carry marker names `{target}`, which is no queued, archived or live roadmap"})
                continue
            where = _foundation_relative(found)
            if box:
                lines[index] = line.replace("- [ ] ", "- [x] ", 1).rstrip() + f" — carried to {where}"
                edits.append({"code": "archived-roadmap-open-checks", "path": path, "line": index + 1,
                              "what": f"carried check ticked: carried to {where}"})
            else:
                old_status = subject
                new_status = f"carried (to {where})"
                head = line.rstrip()
                cut = head.rstrip("|").rstrip().rfind(old_status)
                lines[index] = head[:cut] + new_status + head[cut + len(old_status):]
                for block_index, block_line in enumerate(lines):
                    if block_line.strip() == f"- **Status:** {old_status}":
                        lines[block_index] = block_line.replace(old_status, new_status, 1)
                edits.append({"code": "archived-roadmap-open-items", "path": path, "line": index + 1,
                              "what": f"{row.group(1)} {old_status} -> {new_status}"})
        if lines != text.split("\n"):
            files[path] = "\n".join(lines)


class _Overlay:
    """A reader that sees the edits planned so far on top of `reader`."""

    def __init__(self, reader, files: dict[str, str]) -> None:
        self.reader, self.files = reader, files

    def read(self, rel: str) -> str | None:
        return self.files[rel] if rel in self.files else self.reader.read(rel)

    def listdir(self, rel: str) -> list[tuple[str, bool]]:
        entries = dict(self.reader.listdir(rel))
        _merge_overrides(entries, rel, self.files)
        return sorted(entries.items())

    def exists(self, rel: str) -> bool:
        if rel in self.files:
            return self.files[rel] is not None
        return self.reader.exists(rel)


def _plan_carried_targets(reader, files: dict[str, str], edits: list[dict], skipped: list[dict]) -> None:
    """Carried rows of live roadmaps whose target item is done or dropped take the target's outcome."""
    from context_state import carried_rows, carried_unknown_message, settle_carried

    overlay = _Overlay(reader, files)
    for entry in carried_rows(overlay):
        if entry["verdict"] == "unknown":
            skipped.append({"code": "carried-target-unknown", "path": entry["path"], "target": entry["id"],
                            "why": carried_unknown_message(entry)})
        elif entry["verdict"] == "missing":
            skipped.append({"code": "carried-target-settled", "path": entry["path"], "target": entry["target_id"],
                            "why": f"{entry['id']} is carried to {entry['target_id']}, which no roadmap holds: "
                                   "point the row at the item that took the work, or mark it dropped"})
    settled, rows = settle_carried(overlay)
    files.update(settled)
    for row in rows:
        edits.append({"code": "carried-target-settled", "path": row["path"],
                      "what": f"{row['id']} carried -> {row['status']}"})


def _plan_queued_settled(reader, files: dict[str, str], edits: list[dict], skipped: list[dict]) -> None:
    """Settled owner entries of queued roadmaps go back to the archived line they were carried from (§8.6)."""
    from context_state import queued_settled_entries, queued_settled_message, settle_queued_entries

    overlay = _Overlay(reader, files)
    for entry in queued_settled_entries(overlay):
        if entry["verdict"] != "settle":
            skipped.append({"code": "queued-roadmap-settled-entry", "path": entry["path"], "target": entry["text"],
                            "line": entry["line"] + 1, "why": queued_settled_message(entry)})
    settled, entries = settle_queued_entries(overlay)
    files.update(settled)
    for entry in entries:
        edits.append({"code": "queued-roadmap-settled-entry", "path": entry["path"], "line": entry["line"] + 1,
                      "what": f"\"{entry['text']}\" removed; `— {entry['outcome']}` written on its line in "
                              f"{entry['origin_path']}"})


def _plan_empty_queued(reader, files: dict[str, str | None], edits: list[dict], skipped: list[dict]) -> None:
    """A queued roadmap every item left is removed, with its backlog folder when that holds no entry (§5.1)."""
    import doctor  # noqa: E402
    from context_state import QUEUED_DIR, is_empty_queued_roadmap

    overlay = _Overlay(reader, files)
    for name, is_dir in overlay.listdir(QUEUED_DIR):
        path = f"{QUEUED_DIR}/{name}"
        if is_dir or not re.match(r"^roadmap-.+\.md$", name) or not is_empty_queued_roadmap(overlay.read(path)):
            continue
        files[path] = None
        edits.append({"code": "queued-roadmap-empty", "path": path,
                      "what": "removed: no item and no open owner entry left (its history is in the archives)"})
        backlog = f"{doctor.BACKLOG_DIR}/{name[:-len('.md')]}"
        entries = overlay.listdir(backlog)
        if any(is_sub for _, is_sub in entries):
            skipped.append({"code": "backlog-without-roadmap", "path": f"{backlog}/", "target": backlog,
                            "why": "the backlog folder still holds entries: move them to a queued roadmap or "
                                   "archive them, then remove the folder"})
            continue
        for entry, _ in entries:
            files[f"{backlog}/{entry}"] = None
        if entries:
            edits.append({"code": "queued-roadmap-empty", "path": f"{backlog}/",
                          "what": "removed with its empty queued roadmap"})


def _plan_block_status(reader, files: dict[str, str], edits: list[dict]) -> None:
    """Item blocks of live roadmaps take the status of their row when the two contradict."""
    import doctor  # noqa: E402

    from context_state import QUEUED_DIR, ROADMAP_PATH, cells, parse_status

    for path in [ROADMAP_PATH, *doctor._files(reader, QUEUED_DIR, r"^roadmap-.+\.md$")]:
        text = files.get(path, reader.read(path))
        if text is None:
            continue
        rows = {}
        for line in text.split("\n"):
            row = re.match(r"^\|\s*\*\*([A-Z]+-\d+)\*\*\s*\|", line)
            if row and row.group(1) not in rows:
                rows[row.group(1)] = cells(line)[-1]
        lines = text.split("\n")
        current = None
        for index, line in enumerate(lines):
            heading = doctor.ITEM_BLOCK_RE.match(line)
            if heading:
                current = heading.group("id")
                continue
            if line.startswith("#"):
                current = None
                continue
            status = doctor.BLOCK_STATUS_RE.match(line)
            if current is None or not status or current not in rows:
                continue
            row_status = rows[current]
            if parse_status(status.group("status"))["status"] != parse_status(row_status)["status"]:
                lines[index] = f"- **Status:** {row_status}"
                edits.append({"code": "roadmap-item-shape", "path": path, "line": index + 1,
                              "what": f"{current} block status `{status.group('status').strip()}` -> `{row_status}`"})
            current = None
        if lines != text.split("\n"):
            files[path] = "\n".join(lines)


def apply_fixes(root: str, files: dict[str, str]) -> None:
    for rel, text in files.items():
        if not rel.startswith("context/"):
            raise ValueError(f"--fix writes only under context/, not {rel}")
        target = os.path.join(root, rel)
        if text is None:  # a removal: the file, then the backlog folders it leaves empty
            if os.path.exists(target):
                os.remove(target)
            folder = os.path.dirname(target)
            while folder.startswith(os.path.join(root, "context", "backlog", "")) and os.path.isdir(folder) \
                    and not os.listdir(folder):
                os.rmdir(folder)
                folder = os.path.dirname(folder)
            continue
        with open(target, "w", encoding="utf-8") as fh:
            fh.write(text)
