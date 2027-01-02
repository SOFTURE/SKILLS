#!/usr/bin/env python3
"""ci_estimate: a roadmap's CI minutes and cost, estimated before it starts and measured after (WORKFLOW.md §5.4).

    ci_estimate.py [--roadmap <path>] [--write] [--json]            estimate (default: the newest roadmap without one)
    ci_estimate.py --actual [--roadmap <path>] [--write] [--json]   measure the merged items (default: roadmap.md)
    ci_estimate.py --check [--json]                                 the active roadmap's actual against its estimate

Common options: `--root <dir>`, `--repo <owner/name>`, `--max-requests <n>` (default 600, never past the remaining
rate limit). Everything reads the forge through `gh api` (read-only; `$SOFTURE_GH` names another binary) and the
project's git history.

**Estimate.** The samples are this project's merged items: first the `## CI cost` tables that `--actual --write`
recorded in archived roadmaps, then (while fewer than 8 samples) items of older archived roadmaps measured through the
API from their `## Summary` merge SHAs. An item's minutes are every job of every run on its pull request's branch
while the pull request was open, plus the runs on its merge commit (the push to the main branch: checks, deploys,
the roadmap sync). A release's minutes are the runs of the workflows named like release, deploy or publish on one
commit. The roadmap's estimate is `items x the per-item median` with the 25th to 75th percentile as its range, plus one
release's median when its header orders "Release: at the end". With `--write` it goes into the roadmap's frontmatter
(`ci_estimate: "<low>-<high> min; $<low>-<high>; <basis>"`) and into every open item block
(`- **CI estimate:** <median> min (<low>-<high>), $<cost>`). Without history it writes
`ci_estimate: "unknown; no merged item measured yet"`: still an estimate, so the start word says so.

**Actual.** For each done or done_code row: its merge commit (the `## Summary` merge SHA, else the commit that added
the change's archive folder to the main branch), measured as above. With `--write`: `ci_actual` in the frontmatter and
one `## CI cost` table (ID, change, job minutes, cost, merge). `softure-roadmap --close` runs it on the roadmap it
archives, so later estimates read the recorded numbers instead of the API.

**Check.** The active roadmap's actual minutes so far against its estimate's upper bound times
`1 + ciUsage.estimateMargin` (default 0.25): `FAIL roadmap-ci-over-estimate`. `doctor --ci-cost` and the weekly
`ci-usage` report run it. Exit 0 within it, 1 over it, 75 when it cannot tell (no forge, no estimate).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import subprocess
import sys
from datetime import datetime, timedelta, timezone

sys.dont_write_bytecode = True  # no __pycache__ inside the consumer's .claude/skills

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ci_usage  # noqa: E402
import context_state  # noqa: E402

ROADMAP_PATH = context_state.ROADMAP_PATH
QUEUED_DIR = context_state.QUEUED_DIR
ARCHIVE_DIR = context_state.ARCHIVE_ROADMAPS_DIR
ARCHIVE_CHANGES = "context/archive"
MIN_SAMPLES = 8
MAX_MEASURED_ITEMS = 20
DEFAULT_MARGIN = 0.25
RELEASE_WORKFLOW_RE = re.compile(r"release|deploy|publish", re.IGNORECASE)
SHA_RE = re.compile(r"\b[0-9a-f]{7,40}\b")
COST_RE = re.compile(r"\$(?P<low>\d+(?:\.\d+)?)(?:\s*-\s*\$?(?P<high>\d+(?:\.\d+)?))?")
ACTUAL_RE = re.compile(r"(?P<minutes>\d+)\s*min")
EXIT_UNKNOWN = 75


# ---------------------------------------------------------------- reading roadmaps


def read(root: str, path: str) -> str | None:
    try:
        with open(os.path.join(root, path), encoding="utf-8") as handle:
            return handle.read()
    except OSError:
        return None


def parse_estimate(value: str | None) -> dict | None:
    """`ci_estimate` as {"minutes": [low, high] | None, "cost": [low, high] | None, "text"}; None when absent."""
    return context_state.parse_ci_estimate(value)


def parse_actual(value: str | None) -> dict | None:
    if not value:
        return None
    minutes = ACTUAL_RE.search(value)
    cost = COST_RE.search(value)
    return {"minutes": int(minutes["minutes"]) if minutes else None,
            "cost": float(cost["low"]) if cost else None, "text": value}


def section(text: str, heading: str) -> list[str]:
    lines = text.splitlines()
    start = next((k for k, line in enumerate(lines) if line.rstrip() == f"## {heading}"), None)
    if start is None:
        return []
    end = next((k for k in range(start + 1, len(lines)) if lines[k].startswith("## ")), len(lines))
    return lines[start + 1:end]


def table_rows(lines: list[str]) -> list[list[str]]:
    rows = []
    for line in lines:
        if not line.startswith("|") or re.match(r"^\|\s*-", line):
            continue
        parts = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if parts and context_state.ID_RE.search(parts[0]):
            rows.append(parts)
    return rows


def recorded_samples(text: str) -> list[dict]:
    """The `## CI cost` rows an earlier `--actual --write` recorded: {"id", "minutes", "cost"}."""
    samples = []
    for parts in table_rows(section(text, "CI cost")):
        if len(parts) < 4 or not parts[2].isdigit():
            continue
        cost = COST_RE.search(parts[3])
        samples.append({"id": context_state.ID_RE.search(parts[0]).group(0), "minutes": int(parts[2]),
                        "cost": float(cost["low"]) if cost else None})
    return samples


def summary_merges(text: str) -> dict[str, str]:
    """ID -> merge SHA from an archived roadmap's `## Summary` table."""
    merges = {}
    for parts in table_rows(section(text, "Summary")):
        match = SHA_RE.search(parts[-1]) if parts else None
        if match:
            merges[context_state.ID_RE.search(parts[0]).group(0)] = match.group(0)
    return merges


def archived_roadmaps(root: str) -> list[str]:
    folder = os.path.join(root, ARCHIVE_DIR)
    if not os.path.isdir(folder):
        return []
    names = sorted(name for name in os.listdir(folder) if re.match(r"^\d{4}-\d{2}-\d{2}-roadmap.*\.md$", name))
    return [f"{ARCHIVE_DIR}/{name}" for name in reversed(names)]  # newest first


def releases_at_end(text: str) -> bool:
    return bool(re.search(r"(?im)^>?\s*-?\s*Release:\s*at the end", text))


def open_rows(text: str) -> list[dict]:
    return [row for row in context_state.roadmap_rows(text)
            if not row["status"].startswith(("done", "dropped", "carried"))]


# ---------------------------------------------------------------- measuring on the forge


class Meter:
    """Job minutes and cost of runs, within a request budget."""

    def __init__(self, api, repo: str, rates: dict, max_requests: int):
        self.api, self.repo, self.rates = api, repo, rates
        meta = api.get(f"repos/{repo}")
        if meta is None:
            raise ci_usage.ForgeError(f"cannot read {repo} (gh needs a token with actions: read)")
        self.private = bool(meta.get("private", True))
        limit = api.get("rate_limit")
        remaining = ((limit or {}).get("resources") or {}).get("core", {}).get("remaining")
        budget = max_requests if remaining is None else min(max_requests, max(0, remaining - ci_usage.RATE_LIMIT_RESERVE))
        self.stop_at = api.requests + budget

    def exhausted(self) -> bool:
        return self.api.requests >= self.stop_at

    def runs_usage(self, runs: list[dict]) -> dict | None:
        """{"minutes", "cost"} of the runs' jobs (every attempt); None when the budget runs out."""
        minutes, cost = 0, 0.0
        for run in {run["id"]: run for run in runs}.values():
            if self.exhausted():
                return None
            jobs = ci_usage.list_jobs(self.api, self.repo, run["id"]) or []
            for job in jobs:
                billed = ci_usage.billed_minutes(job.get("started_at"), job.get("completed_at"))
                if not billed or job.get("status") != "completed":
                    continue
                runner = ci_usage.runner_of(job.get("labels") or [], job.get("runner_group_name"), job.get("runner_name"))
                rate = ci_usage.rate_of(runner, self.rates, self.private)
                minutes += billed
                cost += billed * (rate or 0.0)
        return {"minutes": minutes, "cost": round(cost, 2)}

    def item(self, merge_sha: str) -> dict | None:
        """An item's usage from its merge commit: its pull request's branch runs while open, plus the merge's runs."""
        runs = list((self.api.get(f"repos/{self.repo}/actions/runs?head_sha={merge_sha}&per_page=100") or {})
                    .get("workflow_runs") or [])
        pulls = self.api.get(f"repos/{self.repo}/commits/{merge_sha}/pulls") or []
        pull = next((pull for pull in pulls if pull.get("merged_at")), None)
        if pull:
            opened = ci_usage.parse_time(pull.get("created_at"))
            merged = ci_usage.parse_time(pull.get("merged_at"))
            branch = (pull.get("head") or {}).get("ref")
            if branch and opened and merged:
                window = f"{opened.date().isoformat()}..{(merged + timedelta(days=1)).date().isoformat()}"
                data = self.api.get(f"repos/{self.repo}/actions/runs?branch={branch}&created={window}&per_page=100")
                runs += [run for run in (data or {}).get("workflow_runs") or []
                         if opened - timedelta(minutes=5) <= (ci_usage.parse_time(run.get("created_at")) or opened)
                         <= merged + timedelta(minutes=5)]
        if self.exhausted():
            return None
        usage = self.runs_usage(runs)
        return {**usage, "pull": pull.get("number") if pull else None} if usage else None

    def releases(self, limit: int = 8) -> list[dict]:
        """The newest releases' usage: runs of the release, deploy and publish workflows grouped by commit."""
        workflows = (self.api.get(f"repos/{self.repo}/actions/workflows?per_page=100") or {}).get("workflows") or []
        by_sha: dict[str, list[dict]] = {}
        for workflow in workflows:
            if not RELEASE_WORKFLOW_RE.search(f"{workflow.get('name')} {workflow.get('path')}"):
                continue
            data = self.api.get(f"repos/{self.repo}/actions/workflows/{workflow['id']}/runs?status=completed&per_page=20")
            for run in (data or {}).get("workflow_runs") or []:
                by_sha.setdefault(run.get("head_sha") or str(run["id"]), []).append(run)
        newest = sorted(by_sha.values(), key=lambda runs: max(run.get("created_at") or "" for run in runs),
                        reverse=True)[:limit]
        out = []
        for runs in newest:
            usage = self.runs_usage(runs)
            if usage is None:
                break
            out.append(usage)
        return out


def merge_of_change(root: str, change_id: str | None) -> str | None:
    """The commit that added the change's archive folder to the checked-out branch (its merge on the main branch)."""
    if not change_id:
        return None
    try:
        out = subprocess.run(["git", "log", "--format=%H", "--diff-filter=A", "-1", "--",
                              f":(glob){ARCHIVE_CHANGES}/*-{change_id}/change.md"],
                             cwd=root, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    sha = out.stdout.strip()
    return sha or None


# ---------------------------------------------------------------- estimate


def percentile(values: list[float], share: float) -> float:
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * share
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def history(root: str, meter: Meter | None, exclude: str | None = None) -> dict:
    """Per-item and per-release samples: recorded `## CI cost` tables first, then measured archived items."""
    samples: list[dict] = []
    unrecorded: list[tuple[str, str]] = []
    for path in archived_roadmaps(root):
        if path == exclude:
            continue
        text = read(root, path) or ""
        recorded = recorded_samples(text)
        samples += recorded
        if not recorded:
            unrecorded += [(path, sha) for sha in summary_merges(text).values()]
    measured = 0
    if meter:
        for _, sha in unrecorded:
            if len(samples) >= MIN_SAMPLES or measured >= MAX_MEASURED_ITEMS or meter.exhausted():
                break
            usage = meter.item(sha)
            if usage and usage["minutes"]:
                samples.append({"id": sha[:7], "minutes": usage["minutes"], "cost": usage["cost"]})
                measured += 1
    releases = meter.releases() if meter and not meter.exhausted() else []
    return {"items": samples, "releases": [release for release in releases if release["minutes"]],
            "measured": measured}


def estimate(item_count: int, with_release: bool, past: dict, today: str) -> dict:
    items = past["items"]
    if not items:
        return {"text": f"unknown; no merged item measured yet; {today}", "minutes": None, "cost": None,
                "per_item": None}
    minutes = [sample["minutes"] for sample in items]
    costs = [sample["cost"] for sample in items if sample.get("cost") is not None]
    per_item = {"median": round(statistics.median(minutes)), "low": round(percentile(minutes, 0.25)),
                "high": round(percentile(minutes, 0.75)),
                "cost": round(statistics.median(costs), 2) if costs else None}
    low, high = item_count * per_item["low"], item_count * per_item["high"]
    cost_low = item_count * percentile(costs, 0.25) if costs else None
    cost_high = item_count * percentile(costs, 0.75) if costs else None
    basis = f"{item_count} items x median {per_item['median']} min ({per_item['low']}-{per_item['high']}) " \
            f"from {len(items)} merged items"
    if with_release and past["releases"]:
        release = statistics.median(release["minutes"] for release in past["releases"])
        release_cost = statistics.median(release["cost"] for release in past["releases"])
        low, high = low + round(release), high + round(release)
        if cost_low is not None:
            cost_low, cost_high = cost_low + release_cost, cost_high + release_cost
        basis += f", 1 release x {round(release)} min"
    cost_text = f"${cost_low:.2f}-{cost_high:.2f}" if cost_low is not None else "cost unknown"
    return {"text": f"{round(low)}-{round(high)} min; {cost_text}; {basis}; {today}",
            "minutes": [round(low), round(high)],
            "cost": [round(cost_low, 2), round(cost_high, 2)] if cost_low is not None else None,
            "per_item": per_item}


def item_line(per_item: dict | None) -> str:
    if not per_item:
        return "- **CI estimate:** unknown (no merged item measured yet)"
    cost = f", ${per_item['cost']:.2f}" if per_item.get("cost") is not None else ""
    return f"- **CI estimate:** {per_item['median']} min ({per_item['low']}-{per_item['high']}){cost}"


def set_frontmatter(text: str, key: str, value: str) -> str:
    quoted = '"' + value.replace('"', "'") + '"'
    match = re.match(r"^---\n(.*?)\n---", text, re.DOTALL)
    if not match:
        return f"---\n{key}: {quoted}\n---\n\n{text}"
    block = match.group(1)
    if re.search(rf"(?m)^{key}:", block):
        block = re.sub(rf"(?m)^{key}:.*$", lambda _: f"{key}: {quoted}", block, count=1)
    else:
        block = f"{block}\n{key}: {quoted}"
    return f"---\n{block}\n---" + text[match.end():]


def write_item_estimates(text: str, open_ids: set[str], line: str) -> str:
    """Put `line` into every open item block: replace an earlier `CI estimate`, else add it after `Touches`/`Size`."""
    lines = text.splitlines()
    out: list[str] = []
    k = 0
    while k < len(lines):
        heading = re.match(r"^### (?P<id>[A-Z]+-\d+)\b", lines[k])
        if not heading or heading["id"] not in open_ids:
            out.append(lines[k])
            k += 1
            continue
        end = next((j for j in range(k + 1, len(lines)) if lines[j].startswith(("### ", "## "))), len(lines))
        block = [existing for existing in lines[k:end] if not existing.startswith("- **CI estimate:**")]
        fields = [j for j, existing in enumerate(block) if existing.startswith("- **")]
        anchor = next((j for j in fields if block[j].startswith(("- **Size:**", "- **Touches"))), None)
        anchor = anchor if anchor is not None else (fields[-1] if fields else 0)
        block.insert(anchor + 1, line)
        out += block
        k = end
    return "\n".join(out) + ("\n" if text.endswith("\n") else "")


# ---------------------------------------------------------------- actual


def actual(root: str, text: str, meter: Meter) -> dict:
    merges = summary_merges(text)
    rows = []
    for row in context_state.roadmap_rows(text):
        if not row["status"].startswith("done"):
            continue
        sha = merges.get(row["id"]) or merge_of_change(root, row["change_id"])
        usage = meter.item(sha) if sha and not meter.exhausted() else None
        rows.append({"id": row["id"], "change_id": row["change_id"], "merge": sha,
                     "minutes": usage["minutes"] if usage else None, "cost": usage["cost"] if usage else None})
    measured = [row for row in rows if row["minutes"] is not None]
    return {"items": rows, "minutes": sum(row["minutes"] for row in measured),
            "cost": round(sum(row["cost"] or 0 for row in measured), 2), "measured": len(measured),
            "unmeasured": [row["id"] for row in rows if row["minutes"] is None]}


def write_actual(text: str, result: dict, today: str) -> str:
    value = f"{result['minutes']} min; ${result['cost']:.2f}; {result['measured']} items measured; {today}"
    if result["unmeasured"]:
        value += f"; not measured: {', '.join(result['unmeasured'])}"
    text = set_frontmatter(text, "ci_actual", value)
    table = ["## CI cost", "", f"Estimate: {context_state.frontmatter(text).get('ci_estimate') or 'none'}. "
             f"Actual: {value}.", "", "| ID | Change | Job minutes | Cost | Merge |", "| --- | --- | --- | --- | --- |"]
    for row in result["items"]:
        minutes = str(row["minutes"]) if row["minutes"] is not None else "—"
        cost = f"${row['cost']:.2f}" if row["cost"] is not None else "—"
        table.append(f"| **{row['id']}** | `{row['change_id']}` | {minutes} | {cost} | {(row['merge'] or '—')[:7]} |")
    lines = text.rstrip("\n").splitlines()
    start = next((k for k, line in enumerate(lines) if line.rstrip() == "## CI cost"), None)
    if start is not None:
        end = next((k for k in range(start + 1, len(lines)) if lines[k].startswith("## ")), len(lines))
        lines[start:end] = table + ([""] if end < len(lines) else [])
    else:
        lines += ["", *table]
    return "\n".join(lines) + "\n"


def check(text: str, result: dict, margin: float) -> list[str]:
    """`roadmap-ci-over-estimate` messages for the active roadmap."""
    meta = context_state.frontmatter(text)
    parsed = parse_estimate(meta.get("ci_estimate"))
    if not parsed or not parsed["minutes"]:
        return []
    limit = parsed["minutes"][1] * (1 + margin)
    if result["minutes"] <= limit:
        return []
    return [f"roadmap {meta.get('roadmap') or ROADMAP_PATH} used {result['minutes']} job minutes on "
            f"{result['measured']} merged items, over its estimate of {parsed['minutes'][0]}-{parsed['minutes'][1]} "
            f"min by more than {round(margin * 100)}%"]


# ---------------------------------------------------------------- main


def default_estimate_target(root: str) -> str | None:
    """The roadmap to estimate: roadmap.md when it has none, else the first queued roadmap without one."""
    queued = os.path.join(root, QUEUED_DIR)
    candidates = [ROADMAP_PATH] + ([f"{QUEUED_DIR}/{name}" for name in sorted(os.listdir(queued)) if name.endswith(".md")]
                                   if os.path.isdir(queued) else [])
    for path in candidates:
        text = read(root, path)
        if text and not context_state.is_idle_placeholder(text) and not context_state.frontmatter(text).get("ci_estimate"):
            return path
    return None


def check_active(root: str, meter: Meter, config: dict) -> tuple[int, list[str], str | None]:
    """(exit code, `roadmap-ci-over-estimate` messages, one summary line) for the active roadmap."""
    text = read(root, ROADMAP_PATH)
    if not text or context_state.is_idle_placeholder(text):
        return 0, [], None
    meta = context_state.frontmatter(text)
    parsed = parse_estimate(meta.get("ci_estimate"))
    if not parsed:
        return EXIT_UNKNOWN, [], f"the active roadmap {meta.get('roadmap') or ''} has no `ci_estimate`".replace("  ", " ")
    margin = config.get("estimateMargin")
    margin = float(margin) if isinstance(margin, (int, float)) else DEFAULT_MARGIN
    result = actual(root, text, meter)
    findings = check(text, result, margin)
    line = (f"active roadmap {meta.get('roadmap') or ROADMAP_PATH}: {result['minutes']} job minutes, "
            f"${result['cost']:.2f} on {result['measured']} merged items; estimate {parsed['text']}")
    if result["unmeasured"]:
        line += f"; not measured: {', '.join(result['unmeasured'])}"
    return (1 if findings else 0), findings, line


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    root = "."
    if "--root" in argv:
        k = argv.index("--root")
        root = argv[k + 1] if k + 1 < len(argv) else "."
        del argv[k:k + 2]
    root = os.path.abspath(root)
    return main_with(root, ci_usage.GhApi(root), argv)


def main_with(root: str, api, argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="ci-estimate",
                                     description="A roadmap's CI minutes and cost: estimate, actual, check.")
    parser.add_argument("--repo")
    parser.add_argument("--roadmap")
    parser.add_argument("--actual", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--max-requests", type=int, default=ci_usage.DEFAULT_MAX_REQUESTS)
    args = parser.parse_args(argv)
    today = datetime.now(timezone.utc).date().isoformat()
    repo = ci_usage.repository(root, args.repo)
    if not repo:
        print("ci-estimate: no GitHub repository (pass --repo owner/name)", file=sys.stderr)
        return EXIT_UNKNOWN
    config = ci_usage.config_of(root)
    try:
        meter = Meter(api, repo, config.get("rates") or {}, args.max_requests)
        if args.check:
            code, findings, line = check_active(root, meter, config)
            if line and code != EXIT_UNKNOWN:
                print(line)
            for finding in findings:
                print(f"FAIL roadmap-ci-over-estimate {ROADMAP_PATH}: {finding}")
            if code == EXIT_UNKNOWN:
                print(f"ci-estimate: {ROADMAP_PATH} has no ci_estimate to check against", file=sys.stderr)
            return code
        path = args.roadmap or (ROADMAP_PATH if args.actual else default_estimate_target(root))
        text = read(root, path) if path else None
        if not text:
            print(f"ci-estimate: no roadmap to {'measure' if args.actual else 'estimate'}", file=sys.stderr)
            return 1
        if args.actual:
            result = actual(root, text, meter)
            if args.write:
                with open(os.path.join(root, path), "w", encoding="utf-8") as handle:
                    handle.write(write_actual(text, result, today))
            print(json.dumps(result, indent=2) if args.json else
                  f"{path}: {result['minutes']} job minutes, ${result['cost']:.2f} on {result['measured']} merged "
                  f"items" + (f" (not measured: {', '.join(result['unmeasured'])})" if result["unmeasured"] else ""))
            return 0
        rows = open_rows(text)
        result = estimate(len(rows), releases_at_end(text), history(root, meter, exclude=path), today)
        if args.write:
            updated = set_frontmatter(text, "ci_estimate", result["text"])
            updated = write_item_estimates(updated, {row["id"] for row in rows}, item_line(result["per_item"]))
            with open(os.path.join(root, path), "w", encoding="utf-8") as handle:
                handle.write(updated)
        print(json.dumps(result, indent=2) if args.json else f"{path}: ci_estimate: {result['text']}")
        return 0
    except ci_usage.ForgeError as error:
        print(f"ci-estimate: {error}", file=sys.stderr)
        return EXIT_UNKNOWN


if __name__ == "__main__":
    sys.exit(main())
