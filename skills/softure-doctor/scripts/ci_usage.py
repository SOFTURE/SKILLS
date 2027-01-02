#!/usr/bin/env python3
"""ci_usage: the project's GitHub Actions consumption, for the weekly CI usage report (WORKFLOW.md §2, CI minutes).

    ci_usage.py [--root <dir>] [--repo <owner/name>] [--json] [--issue] [--max-requests <n>] [--now <ISO time>]

Reads the workflow runs and their jobs through `gh api` (read-only unless `--issue`; `$SOFTURE_GH` names another
binary) and prints one Markdown report, also appended to `$GITHUB_STEP_SUMMARY` when that is set:

  - job minutes and run counts per workflow and per job, for the last 7 days and for the calendar month so far (UTC);
    every job is rounded up to whole minutes, as GitHub bills it, re-run attempts included;
  - the runner of each job: GitHub-hosted (with its size), third-party (Blacksmith, Namespace, Depot, ...) or
    self-hosted, and an estimated cost from GitHub's published per-minute rates (hosted standard runners are free on
    public repositories) or from `ciUsage.rates` in `context/workflow.json` for the runners it has no rate for;
  - the top consumers with their likely causes: dependency-bump pull requests, re-runs, no `concurrency` cancel,
    no dependency cache, no paths filter for `context/`-only or docs-only changes, larger runners, frequent schedules.

The threshold lives in `context/workflow.json` -> "ciUsage" (all optional):

  "monthMinutes": 2000     job minutes in a calendar month; null turns the minute threshold off
  "monthCost": null        estimated USD in a calendar month; null (default) turns the cost threshold off
  "rates": {}              runner label -> USD per minute, for runners without a published rate
  "estimateMargin": 0.25   how far the active roadmap may pass its `ci_estimate` before it is a finding

The report also measures the active roadmap's merged items against its `ci_estimate` (ci_estimate.py, WORKFLOW.md
§5.4); passing it by more than the margin is a finding too.

The report raises a finding when the month so far, or the month at the pace of the last 7 days, passes a threshold:
`::warning` in the log, exit 1 (a red run), and with `--issue` one open issue titled "CI usage above threshold"
(created, or commented on when it is already open; closed with a comment once a report is back under it).

GITHUB_TOKEN allows 1,000 REST requests an hour per repository, and every run costs one request for its jobs, so
the report spends at most `--max-requests` (default 600, never more than the remaining rate limit); runs past that
budget, the oldest first, are counted from their run duration and marked as estimates.

Exit 0 under the threshold, 1 above it, 75 when the forge cannot be read (no `gh`, no token, no repository).
"""
from __future__ import annotations

import argparse
import calendar
import json
import math
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone

sys.dont_write_bytecode = True  # no __pycache__ inside the consumer's .claude/skills

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ci_config  # noqa: E402

WORKFLOW_CONFIG = "context/workflow.json"
WORKFLOWS_DIR = ".github/workflows"
ISSUE_TITLE = "CI usage above threshold"
DEFAULT_MONTH_MINUTES = 2000
DEFAULT_MAX_REQUESTS = 600
RATE_LIMIT_RESERVE = 100
EXIT_UNKNOWN = 75
TOP_CONSUMERS = 5

# GitHub-hosted per-minute rates in USD (docs.github.com/billing/reference/actions-runner-pricing, 2026).
HOSTED_RATES = {
    ("linux", "x64", 1): 0.002, ("linux", "x64", 2): 0.006, ("linux", "x64", 4): 0.012,
    ("linux", "x64", 8): 0.022, ("linux", "x64", 16): 0.042, ("linux", "x64", 32): 0.082,
    ("linux", "x64", 64): 0.162, ("linux", "x64", 96): 0.252,
    ("linux", "arm64", 2): 0.005, ("linux", "arm64", 4): 0.008, ("linux", "arm64", 8): 0.014,
    ("linux", "arm64", 16): 0.026, ("linux", "arm64", 32): 0.050, ("linux", "arm64", 64): 0.098,
    ("windows", "x64", 2): 0.010, ("windows", "x64", 4): 0.022, ("windows", "x64", 8): 0.042,
    ("windows", "x64", 16): 0.082, ("windows", "x64", 32): 0.162, ("windows", "x64", 64): 0.322,
    ("windows", "x64", 96): 0.552,
    ("windows", "arm64", 2): 0.010, ("windows", "arm64", 4): 0.014, ("windows", "arm64", 8): 0.026,
    ("windows", "arm64", 16): 0.050, ("windows", "arm64", 32): 0.098, ("windows", "arm64", 64): 0.194,
    ("macos", "x64", 4): 0.062, ("macos", "arm64", 3): 0.062, ("macos", "x64", 12): 0.077,
    ("macos", "arm64", 5): 0.102,
}
THIRD_PARTY_PREFIXES = ("blacksmith", "namespace", "nscloud", "depot", "ubicloud", "buildjet", "warp", "runs-on",
                        "cirun", "actuated", "cirrus")
DEPENDENCY_BOTS = ("dependabot[bot]", "renovate[bot]", "dependabot", "renovate")
DEPENDENCY_BRANCHES = ("dependabot/", "renovate/")
INSTALL_RE = re.compile(r"\b(?:npm (?:ci|install|i)\b|pnpm (?:install|i)\b|yarn(?: install)?\s*$|yarn install|bun install|"
                        r"pip3? install|poetry install|uv sync|bundle install|go mod download|dotnet restore|"
                        r"composer install|cargo (?:build|test|fetch))", re.MULTILINE)
CACHE_RE = re.compile(r"actions/cache@|^\s*cache\s*:|cache-dependency-path|setup-uv@.*|enable-cache", re.MULTILINE)


# ---------------------------------------------------------------- time


def parse_time(value) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(timezone.utc)
    except ValueError:
        return None


def billed_minutes(started, completed) -> int:
    """Whole minutes, rounded up per job as GitHub bills them; 0 for a job that never ran."""
    start, end = parse_time(started), parse_time(completed)
    if not start or not end or end <= start:
        return 0
    return math.ceil((end - start).total_seconds() / 60)


def month_start(now: datetime) -> datetime:
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


# ---------------------------------------------------------------- runners


def runner_of(labels: list[str], group: str | None, runner_name: str | None) -> dict:
    """{"kind": hosted|third-party|self-hosted, "label", "os", "arch", "cores"} from a job's runner fields."""
    labels = [str(label) for label in labels or []]
    lowered = [label.lower() for label in labels]
    label = labels[0] if labels else (runner_name or "unknown")
    text = " ".join(lowered)
    os_name = "windows" if "windows" in text else "macos" if "macos" in text or "mac" in lowered else "linux"
    arch = "arm64" if re.search(r"arm|aarch64", text) else "x64"
    cores = None
    match = re.search(r"(\d+)[-_ ]?(?:cores?|vcpus?|cpus?)\b", text) or re.search(r"\b(\d+)x\b", text)
    if match:
        cores = int(match.group(1))
    if any(label.startswith(THIRD_PARTY_PREFIXES) for label in lowered):
        return {"kind": "third-party", "label": label, "os": os_name, "arch": arch, "cores": cores}
    if "self-hosted" in lowered:
        return {"kind": "self-hosted", "label": label, "os": os_name, "arch": arch, "cores": cores}
    hosted = group in (None, "", "GitHub Actions") or (runner_name or "").startswith("GitHub Actions")
    standard = any(re.match(r"^(ubuntu|windows|macos)-[\w.-]+$", label) for label in lowered)
    if not hosted and not standard:
        return {"kind": "self-hosted", "label": label, "os": os_name, "arch": arch, "cores": cores}
    if cores is None:
        if "ubuntu-slim" in lowered:
            cores = 1
        elif os_name == "macos":
            cores = 3 if arch == "arm64" else 4
        else:
            cores = 2
        if os_name == "macos" and re.search(r"-(?:large)$", text):
            cores = 12
        if os_name == "macos" and re.search(r"-xlarge$", text):
            arch, cores = "arm64", 5
    return {"kind": "hosted", "label": label, "os": os_name, "arch": arch, "cores": cores}


def rate_of(runner: dict, rates: dict, private: bool) -> float | None:
    """USD per minute; None when nothing says (a third-party or self-hosted runner without `ciUsage.rates`)."""
    if runner["label"] in rates:
        return float(rates[runner["label"]])
    if runner["kind"] != "hosted":
        return None
    standard = runner["cores"] <= (4 if runner["os"] == "macos" else 2) and runner["cores"] != 12
    if standard and not private:
        return 0.0
    rate = HOSTED_RATES.get((runner["os"], runner["arch"], runner["cores"]))
    if rate is None:
        rate = HOSTED_RATES.get((runner["os"], "x64", runner["cores"]))
    return rate


def runner_text(runner: dict) -> str:
    size = f"{runner['cores']}-core " if runner.get("cores") else ""
    return f"{runner['kind']} {size}{runner['os']} {runner['arch']} ({runner['label']})"


# ---------------------------------------------------------------- the forge


class GhApi:
    """`gh api` as GET and POST/PATCH calls, counting the requests."""

    def __init__(self, root: str):
        self.root = root
        self.requests = 0

    def _run(self, args: list[str], body=None):
        self.requests += 1
        try:
            out = subprocess.run([os.environ.get("SOFTURE_GH", "gh"), "api", *args], cwd=self.root,
                                 input=json.dumps(body) if body is not None else None,
                                 capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            return None
        if out.returncode != 0:
            return None
        try:
            return json.loads(out.stdout) if out.stdout.strip() else {}
        except ValueError:
            return None

    def get(self, path: str):
        return self._run([path])

    def send(self, method: str, path: str, body: dict):
        return self._run(["-X", method, path, "--input", "-"], body)


def repository(root: str, explicit: str | None) -> str | None:
    if explicit:
        return explicit
    if os.environ.get("GITHUB_REPOSITORY"):
        return os.environ["GITHUB_REPOSITORY"]
    try:
        url = subprocess.run(["git", "remote", "get-url", "origin"], cwd=root, capture_output=True, text=True,
                             timeout=10).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = re.search(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?/?$", url)
    return match.group(1) if match else None


def list_runs(api, repo: str, since: datetime, now: datetime) -> list[dict]:
    """Every workflow run created from `since` to `now`, newest first; one query per day (the API caps one at 1,000)."""
    runs: dict[int, dict] = {}
    day = now.date()
    while day >= since.date():
        page = 1
        while True:
            data = api.get(f"repos/{repo}/actions/runs?created={day.isoformat()}&per_page=100&page={page}")
            if data is None:
                raise ForgeError(f"cannot read the workflow runs of {repo}")
            batch = data.get("workflow_runs") or []
            for run in batch:
                runs[run["id"]] = run
            if len(batch) < 100 or page >= 10:
                break
            page += 1
        day -= timedelta(days=1)
    return sorted(runs.values(), key=lambda run: run.get("created_at") or "", reverse=True)


def list_jobs(api, repo: str, run_id: int) -> list[dict] | None:
    jobs: list[dict] = []
    page = 1
    while True:
        data = api.get(f"repos/{repo}/actions/runs/{run_id}/jobs?filter=all&per_page=100&page={page}")
        if data is None:
            return None
        batch = data.get("jobs") or []
        jobs.extend(batch)
        if len(batch) < 100:
            return jobs
        page += 1


class ForgeError(RuntimeError):
    pass


def collect(api, repo: str, now: datetime, max_requests: int, rates: dict) -> dict:
    """Job records for the window (month start or 7 days back, whichever is earlier) and what was estimated."""
    meta = api.get(f"repos/{repo}")
    if meta is None:
        raise ForgeError(f"cannot read {repo} (gh needs a token with actions: read)")
    private = bool(meta.get("private", True))
    limit = api.get("rate_limit")
    remaining = ((limit or {}).get("resources") or {}).get("core", {}).get("remaining")
    budget = max_requests if remaining is None else min(max_requests, max(0, remaining - RATE_LIMIT_RESERVE))
    since = min(month_start(now), now - timedelta(days=7))
    runs = list_runs(api, repo, since, now)
    records: list[dict] = []
    estimated = 0
    start_requests = api.requests
    for run in runs:
        path = run.get("path") or ""
        base = {
            # A dynamic workflow (code scanning, Dependabot) names each run after its trigger ("PR #12"): its path
            # is the stable name.
            "workflow": path if path.startswith("dynamic/") else (run.get("name") or path or "?"),
            "path": path,
            "run_id": run.get("id"),
            "event": run.get("event") or "",
            "actor": ((run.get("triggering_actor") or run.get("actor") or {}).get("login") or ""),
            "branch": run.get("head_branch") or "",
        }
        jobs = None
        if api.requests - start_requests < budget:
            jobs = list_jobs(api, repo, run["id"])
        if jobs is None:
            if run.get("status") != "completed":
                continue
            estimated += 1
            runner = {"kind": "unknown", "label": "unknown", "os": "linux", "arch": "x64", "cores": None}
            records.append({**base, "job": "(whole run, estimated)", "attempt": run.get("run_attempt") or 1,
                            "minutes": billed_minutes(run.get("run_started_at"), run.get("updated_at")),
                            "at": run.get("run_started_at") or run.get("created_at"), "runner": runner,
                            "rate": None, "estimated": True})
            continue
        for job in jobs:
            if job.get("status") != "completed":
                continue
            minutes = billed_minutes(job.get("started_at"), job.get("completed_at"))
            if minutes == 0:
                continue
            runner = runner_of(job.get("labels") or [], job.get("runner_group_name"), job.get("runner_name"))
            records.append({**base, "job": job.get("name") or "?", "attempt": job.get("run_attempt") or 1,
                            "minutes": minutes, "at": job.get("started_at"), "runner": runner,
                            "rate": rate_of(runner, rates, private), "estimated": False})
    return {"records": records, "runs": len(runs), "estimated_runs": estimated, "private": private}


# ---------------------------------------------------------------- the report


def in_window(record: dict, start: datetime, now: datetime) -> bool:
    at = parse_time(record.get("at"))
    return bool(at and start <= at <= now)


def totals(records: list[dict]) -> dict:
    minutes = sum(record["minutes"] for record in records)
    known = [record for record in records if record["rate"] is not None]
    cost = sum(record["minutes"] * record["rate"] for record in known)
    unpriced = minutes - sum(record["minutes"] for record in known)
    return {"minutes": minutes, "runs": len({record["run_id"] for record in records}), "cost": round(cost, 2),
            "unpriced_minutes": unpriced}


def group(records: list[dict], key) -> list[tuple[str, dict]]:
    buckets: dict[str, list[dict]] = {}
    for record in records:
        buckets.setdefault(key(record), []).append(record)
    return sorted(((name, totals(items)) for name, items in buckets.items()), key=lambda item: -item[1]["minutes"])


def cron_per_day(cron: str) -> float:
    """How many times a day a five-field cron expression fires (approximately: steps, lists and ranges)."""
    fields = cron.split()
    if len(fields) != 5:
        return 0.0

    def count(field: str, size: int) -> int:
        total = 0
        for part in field.split(","):
            base, _, step = part.partition("/")
            if base == "*":
                span = size
            elif "-" in base:
                low, _, high = base.partition("-")
                span = int(high) - int(low) + 1 if low.isdigit() and high.isdigit() else 1
            elif step and base.isdigit():
                span = size - int(base)  # "5/15": from 5 to the end, every 15
            else:
                span = 1
            total += math.ceil(span / int(step)) if step.isdigit() and int(step) > 0 else span
        return total

    per_day = count(fields[0], 60) * count(fields[1], 24)
    days_of_week = fields[4]
    if days_of_week not in ("*", "?"):
        per_day *= count(days_of_week, 7) / 7
    return per_day


def workflow_facts(root: str, path: str) -> dict:
    """What the workflow file says about the cost defaults; empty when it cannot be read."""
    full = os.path.join(root, path) if path else ""
    if not path or not os.path.isfile(full):
        return {}
    with open(full, encoding="utf-8") as handle:
        text = handle.read()
    try:
        document = ci_config.load(text)
    except ci_config.YamlError:
        document = None
    if not isinstance(document, dict):
        return {"text": text}
    triggers = ci_config._triggers(document.get("on", document.get("true")))
    concurrency = [document.get("concurrency")] + [job.get("concurrency") for job in
                                                   (document.get("jobs") or {}).values() if isinstance(job, dict)]
    cancels = any(isinstance(item, dict) and str(item.get("cancel-in-progress")).lower() not in ("false", "none", "")
                  for item in concurrency)
    filtered = any(isinstance(triggers.get(event), dict) and any(key in triggers[event] for key in ci_config.PATH_FILTERS)
                   for event in ("push", "pull_request", "pull_request_target"))
    schedule = triggers.get("schedule")
    schedules = [item.get("cron") for item in schedule if isinstance(item, dict)] if isinstance(schedule, list) else []
    jobs = document.get("jobs") or {}
    only_doctor = bool(jobs) and all(name == ci_config.CI_JOB or (isinstance(job, dict) and job.get("name") == ci_config.CI_JOB)
                                     for name, job in jobs.items())
    return {
        "text": text,
        "events": set(triggers),
        "cancels": cancels,
        "paths_filter": filtered,
        "schedules": [cron for cron in schedules if cron],
        "installs": bool(INSTALL_RE.search(text)),
        "caches": bool(CACHE_RE.search(text)),
        "only_doctor": only_doctor,
    }


def causes(records: list[dict], facts: dict) -> list[str]:
    """Likely causes of one workflow's minutes, the largest first."""
    minutes = sum(record["minutes"] for record in records) or 1
    found: list[tuple[float, str]] = []
    bumps = sum(record["minutes"] for record in records
                if record["actor"].lower() in DEPENDENCY_BOTS or record["branch"].startswith(DEPENDENCY_BRANCHES))
    if bumps / minutes >= 0.2:
        found.append((bumps, f"dependency-bump pull requests: {bumps} min ({bumps * 100 // minutes}%), every bump "
                             "runs the full workflow (group the bumps, or give bump PRs a cheaper path)"))
    reruns = sum(record["minutes"] for record in records if (record["attempt"] or 1) > 1)
    if reruns / minutes >= 0.1:
        found.append((reruns, f"re-runs: {reruns} min ({reruns * 100 // minutes}%) on attempts after the first "
                              "(flaky jobs?)"))
    events = facts.get("events") or set()
    on_changes = events & {"push", "pull_request", "pull_request_target"}
    if facts and on_changes and not facts.get("cancels"):
        found.append((minutes * 0.3, "no `concurrency` with `cancel-in-progress`: superseded runs on the same branch "
                                     "or pull request keep running"))
    if facts and facts.get("installs") and not facts.get("caches"):
        found.append((minutes * 0.2, "no dependency cache: every job installs from scratch"))
    if facts and on_changes and not facts.get("paths_filter") and not facts.get("only_doctor"):
        found.append((minutes * 0.2, "runs on `context/`-only and docs-only changes too (no paths filter)"))
    large = sum(record["minutes"] for record in records
                if (record["runner"].get("cores") or 0) > 2 and record["runner"]["os"] != "macos")
    if large / minutes >= 0.2:
        found.append((large, f"larger runners: {large} min on more than 2 cores (is the size needed?)"))
    schedules = facts.get("schedules") or []
    per_day = sum(cron_per_day(cron) for cron in schedules)
    scheduled = sum(record["minutes"] for record in records if record["event"] == "schedule")
    if per_day > 1:
        found.append((max(scheduled, 1), f"frequent schedule: about {per_day:g} runs a day "
                                         f"({', '.join(f'`{cron}`' for cron in schedules)}), {scheduled} min"))
    return [text for _, text in sorted(found, key=lambda item: -item[0])]


def config_of(root: str) -> dict:
    path = os.path.join(root, WORKFLOW_CONFIG)
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    value = data.get("ciUsage") if isinstance(data, dict) else None
    return value if isinstance(value, dict) else {}


def thresholds(config: dict) -> dict:
    minutes = config.get("monthMinutes", DEFAULT_MONTH_MINUTES)
    return {"monthMinutes": minutes if isinstance(minutes, (int, float)) else None,
            "monthCost": config.get("monthCost") if isinstance(config.get("monthCost"), (int, float)) else None}


def analyse(collected: dict, now: datetime, root: str, config: dict) -> dict:
    records = collected["records"]
    month = [record for record in records if in_window(record, month_start(now), now)]
    week = [record for record in records if in_window(record, now - timedelta(days=7), now)]
    days_in_month = calendar.monthrange(now.year, now.month)[1]
    month_totals, week_totals = totals(month), totals(week)
    pace = {"minutes": round(week_totals["minutes"] * days_in_month / 7),
            "cost": round(week_totals["cost"] * days_in_month / 7, 2)}
    limits = thresholds(config)
    findings: list[str] = []
    if limits["monthMinutes"] is not None:
        if month_totals["minutes"] >= limits["monthMinutes"]:
            findings.append(f"{month_totals['minutes']} job minutes this month, over the threshold of "
                            f"{limits['monthMinutes']}")
        elif pace["minutes"] >= limits["monthMinutes"]:
            findings.append(f"the last 7 days run at {pace['minutes']} job minutes a month, over the threshold of "
                            f"{limits['monthMinutes']}")
    if limits["monthCost"] is not None:
        if month_totals["cost"] >= limits["monthCost"]:
            findings.append(f"${month_totals['cost']:.2f} estimated this month, over the threshold of "
                            f"${limits['monthCost']:.2f}")
        elif pace["cost"] >= limits["monthCost"]:
            findings.append(f"the last 7 days run at ${pace['cost']:.2f} a month, over the threshold of "
                            f"${limits['monthCost']:.2f}")
    consumers = []
    by_path: dict[str, list[dict]] = {}
    for record in month:
        by_path.setdefault(record["path"] or record["workflow"], []).append(record)
    for path, items in sorted(by_path.items(), key=lambda item: -sum(r["minutes"] for r in item[1]))[:TOP_CONSUMERS]:
        facts = workflow_facts(root, path)
        consumers.append({"workflow": items[0]["workflow"], "path": path, **totals(items),
                          "top_jobs": [{"job": name, **values} for name, values in
                                       group(items, lambda record: record["job"])[:3]],
                          "causes": causes(items, facts)})
    return {
        "now": now.isoformat(timespec="seconds"),
        "private": collected["private"],
        "month": month_totals, "week": week_totals, "pace": pace, "thresholds": limits, "findings": findings,
        "workflows": {"month": [{"workflow": name, **values} for name, values in group(month, lambda r: r["workflow"])],
                      "week": [{"workflow": name, **values} for name, values in group(week, lambda r: r["workflow"])]},
        "jobs": {"month": [{"job": name, **values} for name, values in
                           group(month, lambda r: f"{r['workflow']} / {r['job']}")],
                 "week": [{"job": name, **values} for name, values in
                          group(week, lambda r: f"{r['workflow']} / {r['job']}")]},
        "runners": [{"runner": name, **values} for name, values in group(month, lambda r: runner_text(r["runner"]))],
        "consumers": consumers,
        "estimated_runs": collected["estimated_runs"],
    }


def _cost(values: dict) -> str:
    text = f"${values['cost']:.2f}"
    return text + (f" + {values['unpriced_minutes']} min without a rate" if values["unpriced_minutes"] else "")


def _runs(count: int) -> str:
    return f"{count} run" + ("" if count == 1 else "s")


def render(report: dict, repo: str) -> str:
    lines = [f"## CI usage: {repo}", "",
             f"{report['now']} (UTC). Job minutes are rounded up per job, as GitHub bills them; cost is an estimate "
             f"({'private' if report['private'] else 'public'} repository).", ""]
    findings = report["findings"]
    if findings:
        lines += ["**Above the threshold:** " + "; ".join(findings) + ".", ""]
    limits = report["thresholds"]
    shown = ", ".join(filter(None, [f"{limits['monthMinutes']} min" if limits["monthMinutes"] is not None else None,
                                    f"${limits['monthCost']:.2f}" if limits["monthCost"] is not None else None]))
    lines += ["| Window | Job minutes | Runs | Estimated cost |", "| --- | ---: | ---: | --- |",
              f"| Last 7 days | {report['week']['minutes']} | {report['week']['runs']} | {_cost(report['week'])} |",
              f"| Month so far | {report['month']['minutes']} | {report['month']['runs']} | {_cost(report['month'])} |",
              f"| Month at the 7-day pace | {report['pace']['minutes']} | | ${report['pace']['cost']:.2f} |",
              "", f"Threshold per month: {shown or 'none'} (`ciUsage` in {WORKFLOW_CONFIG}).", ""]
    for window, title in (("week", "last 7 days"), ("month", "month so far")):
        rows = report["workflows"][window]
        if not rows:
            continue
        lines += [f"### Workflows, {title}", "", "| Workflow | Job minutes | Runs | Estimated cost |",
                  "| --- | ---: | ---: | --- |"]
        lines += [f"| {row['workflow']} | {row['minutes']} | {row['runs']} | {_cost(row)} |" for row in rows]
        lines.append("")
        jobs = report["jobs"][window][:10]
        lines += [f"### Jobs, {title} (top 10)", "", "| Workflow / job | Job minutes | Runs | Estimated cost |",
                  "| --- | ---: | ---: | --- |"]
        lines += [f"| {row['job']} | {row['minutes']} | {row['runs']} | {_cost(row)} |" for row in jobs]
        lines.append("")
    if report["runners"]:
        lines += ["### Runners, month so far", "", "| Runner | Job minutes | Estimated cost |", "| --- | ---: | --- |"]
        lines += [f"| {row['runner']} | {row['minutes']} | {_cost(row)} |" for row in report["runners"]]
        lines.append("")
    if report["consumers"]:
        lines += ["### Top consumers and likely causes", ""]
        for index, consumer in enumerate(report["consumers"], 1):
            jobs = ", ".join(f"{job['job']} ({job['minutes']} min)" for job in consumer["top_jobs"])
            lines.append(f"{index}. **{consumer['workflow']}** (`{consumer['path']}`): {consumer['minutes']} min, "
                         f"{_runs(consumer['runs'])}, {_cost(consumer)}; jobs: {jobs}")
            for cause in consumer["causes"] or ["no likely cause found in the workflow file or its runs"]:
                lines.append(f"   - {cause}")
        lines.append("")
    if report.get("roadmap"):
        lines += ["### The active roadmap against its CI estimate", "", report["roadmap"]["line"] + ".", ""]
    if report["estimated_runs"]:
        lines += [f"{report['estimated_runs']} older runs were past the API budget and are counted from their run "
                  "duration (marked \"whole run, estimated\"), without a runner or a rate.", ""]
    lines.append("CI cost defaults: WORKFLOW.md §2, CI minutes.")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- the active roadmap against its estimate


ROADMAP_REQUESTS = 150


def roadmap_estimate(root: str, repo: str, api, config: dict) -> dict | None:
    """The active roadmap's CI minutes so far against its `ci_estimate` (ci_estimate.py, WORKFLOW.md §5.4)."""
    import ci_estimate  # imports this module: loaded here, not at the top

    try:
        meter = ci_estimate.Meter(api, repo, config.get("rates") or {}, ROADMAP_REQUESTS)
        code, findings, line = ci_estimate.check_active(root, meter, config)
    except ForgeError:
        return None
    return {"line": line, "findings": findings} if line else None


# ---------------------------------------------------------------- the finding issue


def open_issue(api, repo: str) -> dict | None:
    data = api.get(f"repos/{repo}/issues?state=open&per_page=100")
    for issue in data or []:
        if issue.get("title") == ISSUE_TITLE and not issue.get("pull_request"):
            return issue
    return None


def sync_issue(api, repo: str, report: dict, markdown: str) -> str:
    issue = open_issue(api, repo)
    if report["findings"]:
        if issue:
            api.send("POST", f"repos/{repo}/issues/{issue['number']}/comments", {"body": markdown})
            return f"commented on #{issue['number']}"
        created = api.send("POST", f"repos/{repo}/issues", {"title": ISSUE_TITLE, "body": markdown})
        return f"opened #{(created or {}).get('number', '?')}"
    if issue:
        api.send("POST", f"repos/{repo}/issues/{issue['number']}/comments",
                 {"body": "Back under the threshold.\n\n" + markdown})
        api.send("PATCH", f"repos/{repo}/issues/{issue['number']}", {"state": "closed", "state_reason": "completed"})
        return f"closed #{issue['number']}"
    return ""


# ---------------------------------------------------------------- main


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Weekly CI usage report (GitHub Actions).")
    parser.add_argument("--root", default=".")
    parser.add_argument("--repo")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--issue", action="store_true", help="open, update or close the threshold issue")
    parser.add_argument("--max-requests", type=int, default=DEFAULT_MAX_REQUESTS)
    parser.add_argument("--now", help="ISO time to report at (default: now)")
    args = parser.parse_args(argv)
    root = os.path.abspath(args.root)
    now = parse_time(args.now) if args.now else datetime.now(timezone.utc)
    repo = repository(root, args.repo)
    if not repo:
        print("ci-usage: no GitHub repository (pass --repo owner/name)", file=sys.stderr)
        return EXIT_UNKNOWN
    config = config_of(root)
    api = GhApi(root)
    try:
        collected = collect(api, repo, now, args.max_requests, config.get("rates") or {})
    except ForgeError as error:
        print(f"ci-usage: {error}", file=sys.stderr)
        return EXIT_UNKNOWN
    report = analyse(collected, now, root, config)
    report["roadmap"] = roadmap_estimate(root, repo, api, config)
    report["findings"] += (report["roadmap"] or {}).get("findings") or []
    markdown = render(report, repo)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(markdown)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(markdown)
    if args.issue:
        action = sync_issue(api, repo, report, markdown)
        if action:
            print(f"ci-usage: {action}", file=sys.stderr)
    for finding in report["findings"]:
        print(f"::warning title=CI usage above threshold::{finding}")
    return 1 if report["findings"] else 0


if __name__ == "__main__":
    sys.exit(main())
