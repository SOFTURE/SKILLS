#!/usr/bin/env python3
"""Dependency audit: open high or critical security advisories in a project's npm dependencies.

    doctor.py --audit [--root <dir>] [--json]
    npx --no softure-skills doctor --audit [--json]

Every dependency counts, not only `@softure-ai/*`: a framework or third-party package with a published advisory is
as much the project's problem as a SOFTURE one. The check runs `npm audit --audit-level=high --json` in the project
(`$SOFTURE_NPM` names another binary) and prints one line per vulnerable package at `high` or `critical`:

    FAIL dependency-advisory <lockfile>: <package> <severity> (<range>): <title> <url>; fix: <how>

Exit 0 when there is none, 1 when there is at least one, 75 when it cannot tell (npm missing, the registry
unreachable, no npm lockfile, another package manager's lockfile). `low` and `moderate` advisories are counted in
the summary line, never a failure.

It asks the registry, so it is not part of the default doctor run (whose result must depend on the commit alone): the
package-update routine and `softure-code-review` run it, and a project may add it as a CI job of its own.
"""
from __future__ import annotations

import json
import os
import subprocess

AUDIT_CODE = "dependency-advisory"
BLOCKING = ("critical", "high")
NPM_LOCKFILES = ("package-lock.json", "npm-shrinkwrap.json")
# Lockfiles of other package managers and the audit command each of them has.
OTHER_LOCKFILES = (("pnpm-lock.yaml", "pnpm audit --audit-level high"),
                   ("yarn.lock", "yarn npm audit --severity high (Yarn 2+) or yarn audit --level high (Yarn 1)"),
                   ("bun.lock", "bun audit --audit-level=high"),
                   ("bun.lockb", "bun audit --audit-level=high"))
UNKNOWN = 75


def _fix_text(name: str, fix) -> str:
    if isinstance(fix, dict) and fix.get("name") and fix.get("version"):
        major = " (a semver-major bump: read its release notes)" if fix.get("isSemVerMajor") else ""
        if fix["name"] == name:
            return f"bump {name} to {fix['version']}{major}"
        return f"bump {fix['name']} to {fix['version']}{major}, which brings a fixed {name}"
    if fix is True:
        return "`npm audit fix` updates it within the declared ranges"
    return "no fixed version is published yet: remove or replace the package, or record why it stays"


def advisories(report: dict) -> list[dict]:
    """The vulnerable packages at `high` or `critical` in an `npm audit --json` report (auditReportVersion 2)."""
    found = []
    for name, entry in sorted((report.get("vulnerabilities") or {}).items()):
        if not isinstance(entry, dict) or entry.get("severity") not in BLOCKING:
            continue
        own = [via for via in entry.get("via") or [] if isinstance(via, dict)]
        through = sorted({via for via in entry.get("via") or [] if isinstance(via, str)})
        found.append({
            "package": entry.get("name") or name,
            "severity": entry["severity"],
            "range": entry.get("range") or "",
            "direct": bool(entry.get("isDirect")),
            "titles": [via.get("title") for via in own if via.get("title")],
            "urls": [via.get("url") for via in own if via.get("url")],
            "through": through,
            "fix": _fix_text(entry.get("name") or name, entry.get("fixAvailable")),
        })
    found.sort(key=lambda item: (BLOCKING.index(item["severity"]), item["package"]))
    return found


def counts(report: dict) -> dict:
    meta = ((report.get("metadata") or {}).get("vulnerabilities") or {})
    return {level: int(meta.get(level) or 0) for level in ("critical", "high", "moderate", "low", "info")}


def run_npm_audit(root: str) -> tuple[dict | None, str | None]:
    """(report, None) from `npm audit --json` in `root`, or (None, why it cannot tell)."""
    try:
        out = subprocess.run([os.environ.get("SOFTURE_NPM", "npm"), "audit", "--audit-level=high", "--json"],
                             cwd=root, capture_output=True, text=True, timeout=300)
    except OSError as error:
        return None, f"npm could not be started ({error.strerror or error})"
    except subprocess.TimeoutExpired:
        return None, "npm audit did not answer within 5 minutes"
    try:
        report = json.loads(out.stdout)
    except ValueError:
        detail = (out.stderr or out.stdout).strip().splitlines()
        return None, f"npm audit exited {out.returncode} without a JSON report" + (f": {detail[-1]}" if detail else "")
    if not isinstance(report, dict):
        return None, "npm audit returned an unexpected report"
    if report.get("error"):
        error = report["error"]
        summary = error.get("summary") if isinstance(error, dict) else str(error)
        return None, f"npm audit failed: {summary or error}"
    if "vulnerabilities" not in report:
        return None, "npm audit returned no `vulnerabilities` (npm 7 or newer is needed)"
    return report, None


def audit_report(root: str, run=run_npm_audit) -> tuple[int, dict]:
    """(exit code, report): 0 nothing at high or above, 1 advisories, 75 unknown."""
    result = {"code": AUDIT_CODE, "lockfile": None, "advisories": [], "counts": {}, "unknown": None}
    lockfile = next((name for name in NPM_LOCKFILES if os.path.isfile(os.path.join(root, name))), None)
    if lockfile is None:
        other = next(((name, command) for name, command in OTHER_LOCKFILES
                      if os.path.isfile(os.path.join(root, name))), None)
        if other:
            result["unknown"] = f"{other[0]} is not an npm lockfile: run `{other[1]}` instead"
        elif os.path.isfile(os.path.join(root, "package.json")):
            result["unknown"] = "no package-lock.json: npm audit needs a lockfile (`npm i --package-lock-only`)"
        else:
            result["unknown"] = "no package.json: nothing to audit"
        return UNKNOWN, result
    result["lockfile"] = lockfile
    report, problem = run(root)
    if report is None:
        result["unknown"] = problem
        return UNKNOWN, result
    result["advisories"] = advisories(report)
    result["counts"] = counts(report)
    return (1 if result["advisories"] else 0), result


def line(lockfile: str, item: dict) -> str:
    where = "direct" if item["direct"] else f"through {', '.join(item['through'])}" if item["through"] else "transitive"
    title = "; ".join(item["titles"]) or "advisory"
    url = f" {' '.join(item['urls'])}" if item["urls"] else ""
    return (f"FAIL {AUDIT_CODE} {lockfile}: {item['package']} {item['severity']} ({item['range'] or 'any'}, {where}): "
            f"{title}{url}; fix: {item['fix']}")


def audit_main(root: str, as_json: bool) -> int:
    code, report = audit_report(root)
    if as_json:
        print(json.dumps(report, indent=2))
        return code
    if report["unknown"]:
        print(f"UNKNOWN {AUDIT_CODE}: {report['unknown']}")
        return code
    for item in report["advisories"]:
        print(line(report["lockfile"], item))
    tally = report["counts"]
    summary = ", ".join(f"{tally[level]} {level}" for level in ("critical", "high", "moderate", "low") if tally[level])
    if code:
        print(f"softure-doctor: {len(report['advisories'])} package(s) with a high or critical advisory "
              f"({summary}); each is a Critical finding until it is bumped")
    else:
        print(f"softure-doctor: no high or critical advisory in {report['lockfile']}"
              + (f" ({summary} below the bar)" if summary else ""))
    return code
