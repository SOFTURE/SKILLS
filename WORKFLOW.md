# SOFTURE workflow: the contract every `softure-*` skill follows

This file is the single source of truth for the delivery workflow. Every skill in `skills/`
reads and writes **only** the artifacts defined here, in the formats defined here. Orchestrators
(`softure-worktree`, `softure-worktree-manager`) and scripts parse these formats. Change the
format here first, then in every skill that touches it.

## 1. The chain

```
discovery (once per product / per roadmap)
  softure-init → softure-shape → softure-prd → softure-roadmap
                     ↑ softure-frame (challenge the problem at any point)

delivery (once per change)
  softure-new → softure-research → [softure-frame] → softure-plan → softure-plan-review
              → softure-implement (phase by phase) → softure-impl-review → softure-lesson? → softure-archive

orchestration
  softure-worktree          one change, end to end, in its own git worktree; merges on the owner's signal
  softure-worktree-manager  several changes in parallel, merging them one by one

hygiene (any time)
  softure-code-review   review a diff against the project conventions
  softure-rule-review   audit AI rule files (AGENTS.md, CLAUDE.md, skills) for drift and contradictions
  softure-lesson        turn a repeated mistake into a numbered rule
  softure-evidence      store screenshots and recordings outside git, by name, on one evidence page (§11)
  softure-doctor        check the context/ contract and keep context/state.json current (§12)
```

Each step produces a durable artifact the next step reads. A step never starts without its
upstream artifact. When the artifact is missing, the skill says which skill produces it and stops.

**Every change goes through the delivery chain**, however small: a one-line fix reported in chat is a
change too (`roadmap_item: null`). Mandatory steps: `new`, `plan`, `plan-review`, `implement`,
`impl-review`, `archive`. `research` and `frame` are optional; skipping one needs a one-line reason
under `## Notes` in change.md. The planning artifacts exist before the first edit of source code.
In manual mode (§8.3) the owner may waive this for one named change; in autonomous mode nobody does.

## 2. Project configuration: `context/workflow.json`

`softure-init` creates it. Every skill reads it. No skill hard-codes commands, branch names
or languages.

```jsonc
{
  "mode": "manual",                 // "manual" (default when absent): the owner checks every step; "autonomous": the agent
                                    // decides, merges and coordinates on its own. Rules for both: §8 and rules/AGENTS.md
  "language": "en",                 // ISO code (e.g. "pl"): prose of the workflow artifacts under context/ only.
                                    // Code, comments, commits and docs are always English (rules/AGENTS.md → Language)
  "chatLanguage": "pl",             // language of every message to the owner: chat, questions, thread results, reports;
                                    // default: `language`. softure-init always writes it
  "timezone": "Europe/Warsaw",      // optional IANA zone for every time shown in reports and for the release date that
                                    // `wt-roadmap.py released` records; default: the machine's zone
  "mainBranch": "master",
  "gates": {                        // run before every implementation commit; all must pass
    "typecheck": "npx tsc --noEmit",
    "lint": "npm run lint",
    "test": "npm test"
  },
  "integration": {                  // optional: the slow, full suite
    "local": "npm run test:integration:full",
    "remote": null,                 // e.g. a script that runs the suite on CI and waits: "bash scripts/ci-integration.sh"
    "cadence": "change",            // "change": every change runs it before archive (default);
                                    // "roadmap": once on the main branch when the roadmap is realised (softure-worktree-manager M7)
    "lookup": null,                 // optional: command printing the stored result for INTEGRATION_SHA (exit 0 green, 1 red, 3 none);
                                    // wt-integration.sh reuses a green result for the same commit instead of starting a run
    "coveredByRelease": false       // true: the release pipeline runs the same full suite on the released commit, so a roadmap
                                    // whose header orders "Release: at the end" gets no separate run at M7 and closes
                                    // without waiting for the release (§5.2)
  },
  "migrations": {                   // optional: lets orchestrators detect collisions between parallel changes;
                                    // null or this object, never a bare string (the doctor fails with workflow-shape)
    "dir": "drizzle",
    "pattern": "^[0-9]{4}_.*\\.sql$",
    "regenerate": "npm run db:generate"
  },
  "worktree": {
    "setup": ["npm ci", "cp ../{repo}/.env .env"],   // run inside a fresh worktree
    "maxParallel": 4,
    "cloudState": "main",           // cloud sessions: "main" pushes the claim, every stage and the final done to origin/<main>
                                    // at once (default; branches never edit roadmap.md, so merging <main> in never conflicts
                                    // on it); "branch" commits them on the session branch only, <main> changes only by the merge;
                                    // "action": no session writes roadmap.md or context/state.json; the `roadmap-sync` workflow
                                    // (`npx --yes --ignore-scripts --package @softure-ai/skills@<version> softure-skills roadmap-sync --push` on every push to <main>, one run at a time)
                                    // marks each merged item done from its archived handoff (rows of the active roadmap and of
                                    // every queued foundation/roadmaps/roadmap-<name>.md, each in its own file) and
                                    // regenerates the state on <main>,
                                    // so parallel pull requests never conflict on those two files and no session pushes <main>;
                                    // a pull request that changes state.json fails the doctor (`state-written-on-branch`)
    "syncPush": "token"             // how the roadmap-sync commit reaches <main> ("action" only): "token" (default) pushes with
                                    // the workflow's GITHUB_TOKEN, for a <main> that requires no status checks; "deploy-key"
                                    // pushes over SSH with a write deploy key in the secret ROADMAP_SYNC_DEPLOY_KEY, for a
                                    // <main> whose ruleset requires checks and lists "Deploy keys" as a bypass actor (GitHub
                                    // Actions cannot be one); the installer prints the matching workflow and the owner's steps
  },
  "roadmap": { "sizes": false },    // optional: true lets softure-roadmap write a relative size (S / M / L) per item and
                                    // a `### Slices` block (§5); default: only when the owner asks for sizes
  "release": { "owner": true },     // releases and deploys are never done by skills when true; false lets an autonomous
                                    // project release through its own pipeline (never a production deploy, §8.4)
  "autonomy": {                     // optional, read only when mode is "autonomous" (§8.4)
    "source": "roadmap",            // "roadmap": items come from roadmap.md; "issues": the forge's open issues are the queue
    "merge": "pr",                  // "pr": pull request, merged on the forge after green checks (default);
                                    // "push": local --no-ff merge, then push <main> through the pre-push hook
    "remergeMain": "when-needed",   // "when-needed" (default): merge <main> into the branch before the merge only when
                                    // wt-merge-check.py finds an overlapping file, a migration or a dependency change;
                                    // "on-conflict": only when the merge would conflict (the forge reports the PR not
                                    // mergeable, or a local trial merge conflicts); the merged result is then not tested
                                    // before the merge, so an incompatible but non-conflicting change surfaces on <main>
                                    // or in the release gate; "always": before every merge
    "relatedTests": null,           // e.g. "npx vitest related --run {files}": the test gate after a merge of <main>, for the
                                    // files the branch changes; null = the full test gate
    "fullGatePaths": [],            // extra globs that force the full gates after a merge of <main> (built in: lockfiles,
                                    // package manifests, test runner and TypeScript config, test setup, hook config, CI)
    "reports": { "every": 60, "hours": null, "idleHours": 24 }   // coordinator status reports: minutes (default 60, 0 = off: no report routine, the heartbeat's duties run on events, rules/AGENTS.md), optional "10:00-22:30"
                                    // window; one recurring routine on full hours, `every` rounded up to a multiple of 60.
                                    // `hours: null` = around the clock (24/7), recommended for autonomous runs: the routine
                                    // is also the heartbeat that starts unblocked items and nudges stalled threads
                                    // (routines/roadmap-heartbeat.md, a fresh session per fire). `idleHours` (issue mode):
                                    // the heartbeat is deleted after this many hours with an empty queue; null keeps it
  },
  "research": {                     // optional: extra knowledge sources softure-research should consult
    "sources": ["docs/", "context/foundation/prd.md"]
  },
  "evidence": {                     // optional: where screenshots, frame grabs and recordings live (§11); never git
    "store": "artifact",            // "artifact": the asset store of one evidence page (`url`), hosted cloud sessions;
                                    // "project-files": the hosted project's shared files (`path`); "dir": a folder outside
                                    // the repository (`path`), local runs; "command": object storage behind `upload`
    "url": "https://claude.ai/code/artifact/<id>",   // artifact: the per-project evidence page
    "path": null,                   // project-files: "<project-slug>/evidence"; dir: e.g. "~/softure-evidence/<repo>"
    "upload": null,                 // command: e.g. "scripts/evidence-upload.sh {file} {key}", prints the link last
    "retainMonths": null            // null: keep forever (default); N: prune evidence of changes archived N months ago
  },
  "install": {                      // optional: read by the installer on every `npm install`
    "gitignore": true,              // false: commit the installed skills (e.g. cloud sessions that never run npm install)
    "rules": ["language", "workflow", "conventions"],  // sections of rules/AGENTS.md to inject; default: all.
                                    // "language" ships even when omitted here
    "allowNonEnglishCode": false    // true only on the owner's explicit word for a codebase that stays non-English
  },
  "ciUsage": {                      // optional: the weekly CI usage report (`softure-skills ci-usage`, CI minutes below)
    "monthMinutes": 2000,           // job minutes in a calendar month; the report raises a finding when the month so far,
                                    // or the month at the last 7 days' pace, passes it; null turns it off
    "monthCost": null,              // the same for the estimated cost in USD; null (default) = off
    "rates": {},                    // runner label -> USD per minute, for third-party or self-hosted runners without a
                                    // published rate, e.g. { "blacksmith-4vcpu-ubuntu-2404": 0.008 }
    "estimateMargin": 0.25          // how far the active roadmap's CI minutes may pass its `ci_estimate` (§5.4)
  },
  "routines": {                     // optional: state a routine keeps between runs (§13); a fresh session reads it here
    "packageUpdates": {
      "hold": [                     // packages the nightly update leaves alone: until the fix is published (a
                                    // package defect, issue in SOFTURE), or until the owner decides ("owner": the
                                    // decision, issue in this repository; an owner_queue entry, §12.1)
        { "package": "@softure-ai/mailing", "issue": "SOFTURE/AI#123", "since": "2026-11-20" },
        { "package": "@softure-ai/billing", "issue": "#41", "since": "2026-11-22",
          "owner": "choose how existing invoices are treated" }
      ],
      "ownerSteps": [               // owner steps of merged bumps with no live roadmap to hold them (an owner_queue
                                    // entry until "confirmed" is set: the owner's #N or date)
        { "package": "@softure-ai/mailing", "version": "0.3.0", "issue": "#42", "since": "2026-11-24",
          "step": "set the production secret SOFTURE_EMAIL_KEY_SECRET", "confirmed": null }
      ]
    }
  }
}
```

Green gates do not cover a release's post-deploy verify (routes, statuses, headers and redirects a
deploy config checks after the deploy). A change that adds or changes a route updates that check in the
same change: `softure-research` lists the matches, `softure-plan-review` flags a plan that misses them.

Every key beyond `language`, `mainBranch` and `gates` is optional (`mode` included: absent means `"manual"`), and a missing key means the default
behaviour described where the key is used. A project adopts a convention by setting its key; nothing here
forces one on a project that already has its own.

### CI minutes

Parallel sessions push often, and every push can start the project's CI. The skills keep their share small:

- a session branch is pushed at READY (and again only to sync with `<main>` before the merge), never per phase
  or per commit;
- the full integration suite runs once per item (`cadence: "change"`) or once per roadmap (`"roadmap"`), never
  twice on the same commit: `integration.lookup` lets `wt-integration.sh` reuse a stored green result, and
  `integration.coveredByRelease` hands the roadmap's run to the release pipeline when a release follows anyway;
- a "finish" item does not start a run of its own under `cadence: "roadmap"`;
- before a merge, `<main>` is merged into the branch only when needed (`autonomy.remergeMain`), and such a merge
  re-runs only what it can break (`autonomy.relatedTests`), so a merge without overlap costs no push and no hook.
  In a busy repository nearly every merge sees a migration or a dependency change from the one before it, and
  `"when-needed"` then re-merges almost every time; `"on-conflict"` merges a pull request on its green-at-READY
  checks unless the merge would conflict. It trades a CI run per merge for testing the merged result only on
  `<main>` and in the release gate.

The project's side: when the git hooks already run the gates (`pre-commit`, `pre-push`), CI does not need to
repeat them on every pushed branch. A pre-push hook needs a cheap path for a push whose changed files are all
under `context/` (the roadmap commits of `wt-roadmap.py`): skip typecheck, lint and tests, keep the language
check. Without it every stage costs a full suite, which is what `cloudState: "branch"` works around, at the price of
a conflict on `roadmap.md` and `context/state.json` in every pair of parallel pull requests. `cloudState: "action"`
removes both costs: sessions push only their own branches, and a workflow writes the roadmap state on `<main>` after
each merge (the installer prints it; the doctor's `roadmap-sync-missing` fails without it). The workflow settles a row
only when the archived change is that row's: its change.md names the row's ID in `roadmap_item`, carries a
`## Roadmap handoff`, and no open folder in `changes/` or `backlog/` has the same id; otherwise the row stays as it is
and the run reports the reused or unlinked change id (exit 1). The doctor's `archive-handoff-missing` fails on the pull
request that archives a change without the section, before that merge. A `<main>` that requires
status checks refuses the workflow token's push, so such a project sets `worktree.syncPush: "deploy-key"`: the workflow
pushes with a write deploy key and the ruleset lists "Deploy keys" as a bypass actor (the doctor's `roadmap-sync-push`
fails while the workflow does not read the key). Stages are then not
visible on `<main>` between the claim and the merge: the coordinator's thread list carries them. Run CI on pull requests, on the main branch or on demand, skip
the gates for changes that touch only documents, and cancel superseded runs (`concurrency`). The one step that
does run on documentation-only changes is `npx --yes --ignore-scripts --package @softure-ai/skills@<version> softure-skills doctor` (§12): it takes seconds and checks exactly
the files those changes edit.

#### The weekly CI usage report

A provider's billing alert comes late: after a month rollover one account passed its monthly alert within two days,
two projects alone at over 3,000 job minutes. The installer prints a `ci-usage` workflow (Mondays and on demand; the
doctor's `ci-usage-missing` note stays until a workflow runs it). It runs
`npx --yes --ignore-scripts --package @softure-ai/skills@<version> softure-skills ci-usage --issue` with `actions: read`,
`contents: read` and `issues: write`, costs about a minute a week, and writes its report to the run's summary:

- job minutes and runs per workflow and per job, for the last 7 days and the month so far (UTC), each job rounded up
  to whole minutes as GitHub bills it, re-run attempts included;
- the runner of each job (GitHub-hosted with its size, third-party, self-hosted) and an estimated cost: GitHub's
  published per-minute rates (standard hosted runners are free on public repositories), `ciUsage.rates` for the rest;
- the top consumers, each with its likely causes: dependency-bump pull requests, re-runs, no `concurrency` cancel, no
  dependency cache, no paths filter for `context/`-only and docs-only changes, runners above 2 cores, schedules that
  fire more than once a day.

Above `ciUsage.monthMinutes` (default 2000) or `ciUsage.monthCost`, for the month so far or at the last 7 days' pace,
the run is red, logs a warning and opens one issue titled "CI usage above threshold" (a later report comments on it;
the first report back under the threshold closes it). The report reads the API within a budget (`--max-requests`,
600 by default, never past the token's remaining limit); older runs beyond it are counted from their run duration
and marked as estimates. Run it by hand with `npx --no softure-skills ci-usage` (needs `gh` signed in).

#### CI cost defaults

What the report's causes point at, and what a new workflow starts with:

- **Cancel superseded runs.** Every workflow that runs on `pull_request` or `push` gets
  `concurrency: { group: ${{ github.workflow }}-${{ github.event.pull_request.number || github.ref }}, cancel-in-progress: ${{ github.event_name == 'pull_request' }} }`:
  a new push to a pull request cancels the run it replaces, and `<main>` keeps one run per commit.
- **Skip the heavy jobs on `context/`-only and docs-only changes.** A workflow-level `paths-ignore` is fine for a job
  that is not a required check. A required check must still report, or the pull request waits forever: give the
  workflow a first, cheap job that compares the changed files (`git diff --name-only` against the base, or a
  paths-filter action pinned to a commit SHA) and put `if: needs.changes.outputs.code == 'true'` on the heavy jobs, so
  they end as skipped, which satisfies a required check. The `context-doctor` job is the exception: it always runs
  (§12.2).
- **Smallest runner by default.** `ubuntu-latest` (2 cores) unless a measured build needs more; a larger runner is a
  per-job decision with its reason in a comment. Light jobs (labels, notifications, the doctor) can use the 1-core
  `ubuntu-slim` where the account offers it.
- **Cache dependencies.** `actions/setup-node` with `cache: npm` (or the pnpm/yarn equivalent), `setup-python` with
  `cache: pip`, and so on; `npm ci` without a cache downloads everything on every job.
- **Cheaper dependency bumps.** Group routine updates (Dependabot `groups`, Renovate `groupName` or a schedule) so a
  week of bumps is one pull request, not ten, and let bump pull requests skip end-to-end and deploy-preview jobs
  (`if: github.actor != 'dependabot[bot]'` on those jobs, keeping typecheck, lint and unit tests).
- **Rare schedules.** A scheduled workflow runs at most daily unless it must; every `*/15` cron is close to 3,000 runs
  a month.
- **Time limits.** Every job sets `timeout-minutes`, so a hung job stops at minutes, not at GitHub's 6 hours.

## 3. Artifacts

```
context/
  workflow.json
  state.json            machine-readable project state, written by scripts only (§12)
  foundation/
    shape-notes.md      softure-shape     (frontmatter: session, status, context_type: greenfield | brownfield, created, updated; optional `## Frame` from softure-frame)
    prd.md              softure-prd       (frontmatter: version, status: draft | accepted, context_type, source, updated)
    roadmap.md          softure-roadmap   (§5) the ONE active (main) roadmap
    roadmaps/roadmap-<slug>.md            queued thematic roadmaps, status: waiting (§5.1)
    archive/<YYYY-MM-DD>-roadmap.md       finished roadmaps (also old prd.md / shape-notes.md versions)
    lessons.md          softure-lesson    (§7)
  changes/<change-id>/
    change.md           softure-new       (§4)
    research.md         softure-research
    frame.md            softure-frame     (optional)
    plan.md             softure-plan      (§6)
    reviews/
      plan-review.md    softure-plan-review
      impl-review.md    softure-impl-review
      impl-review-p<N>.md  softure-impl-review phase <N> (optional, per-phase; leaves the status alone)
      code-review.md    softure-code-review (when run on a change)
  archive/<YYYY-MM-DD>-<change-id>/   softure-archive (date = change.md `created`)
  backlog/              everything planned for "later", never what is in flight:
    roadmap-<slug>/     one folder per queued roadmap (§5.1): README.md + <change-id>/change.md (status: backlog)
    <topic>.md          flat list of deferred findings and loose ideas (see below)
```

`change-id` is kebab-case, ASCII, at most 40 characters, unique across `changes/`, `backlog/` and `archive/` (the doctor's `change-id-reused` fails on an open id that an archived change already uses).

**No binaries under `context/`.** Screenshots, frame grabs and recordings go to the evidence store and
are linked, never committed; owner material stays in the project files and is referenced by path (§11).

**Headings are fixed English** in every artifact (`## Intent`, `## Progress`, `## Done`, `## Owner decisions and checks`, …),
regardless of `language`. Scripts and orchestrators find sections by these headings. Only the prose under them is
written in `language`.

**Backlog** (`context/backlog/<topic>.md`) collects deferred review findings and ideas that are not roadmap items yet.
Append entries as `- [ ] <YYYY-MM-DD> <source change-id or review>: <finding> (<severity>) <evidence path>`.

## 4. `change.md`

```markdown
---
change_id: pending-states
title: "One sentence: the outcome, not the activity"
status: new
roadmap_item: FC-10          # or null
branch: null                 # set by softure-worktree: change branch / worktree path
created: 2026-10-01
updated: 2026-10-01
archived_at: null
---

## Intent
What must be true when this change is done, and for whom.

## Context
Where it comes from (roadmap item, feedback quoted verbatim, incident), what is known today.

## Constraints
Files this change owns exclusively, things it must not touch, deadlines.

## Notes
Free-form. Orchestrators append signals here.

## Roadmap handoff            (only on a change branch, written by softure-archive --handoff)
- **Status:** done | done_code (waiting: <what>)
- **Done:** <the `## Done` outcome, one line>
- **Owner check:** <item text> (Manual N.M)          (one line per check; manual mode only)
- **Owner step:** <exact step> (<reason>)             (one line per thing only the owner can do)
- **Owner step (after release):** <exact step> (<reason>)  (a step the owner can take only once it is released)
- **Before the next release:** <step>                  (one line per step)
```

`## Roadmap handoff` carries the roadmap transition of a change archived on its branch: the branch never edits
`roadmap.md`, and `wt-roadmap.py done <change-id>` applies these lines on `<main>` right after the merge (§5).
`Status:` takes exactly `done`, `done_code (waiting: <what>)` (optionally `done_code (<date>; waiting: <what>)`), or a
bare `done_code`, which reads as `done_code (waiting: release)`. Any other value is refused by `wt-roadmap.py done`
and the roadmap-sync (naming the change and the line), never read as `done`; the doctor flags it as
`archive-handoff-status` on the pull request.

**Status values (exact strings, in this order):**

| status | set by | meaning / resume point |
|---|---|---|
| `backlog` | softure-roadmap | prepared entry in `context/backlog/roadmap-<slug>/`; not in flight |
| `new` | softure-new | next: research |
| `preparing` | softure-research | research written; next: frame (optional) or plan |
| `planned` | softure-plan | next: plan review |
| `plan_reviewed` | softure-plan-review | next: implement phase 1 |
| `implementing` | softure-implement | resume at the first `- [ ]` in plan.md Progress |
| `implemented` | softure-implement | all phases done; next: impl review |
| `impl_reviewed` | softure-impl-review | next: triage, integration, archive |
| `archived` | softure-archive | folder moved to archive |

Every skill that changes `status` also sets `updated`.
Statuses move forward, with one exception: a refine or re-plan of the remaining phases moves `plan_reviewed` or
`implementing` back to `planned`, so the revised phases get a plan review before more code is written. Ticked
Progress items stay ticked.
`softure-frame` leaves the status unchanged (`preparing`). When `softure-plan-review` finds a CRITICAL issue the plan
cannot fix, the status stays `planned` and the finding names the step to redo (`research` or `plan`). Orchestrators
read that finding before re-running plan-review.

## 5. `roadmap.md`

```markdown
---
project: "Name"
roadmap: short-slug
version: 1
status: draft | waiting | ready | done
prd_version: 4
updated: 2026-10-01
ci_estimate: "900-1400 min; $5.40-8.40; 12 items x median 95 min (70-120) from 18 merged items, 1 release x 6 min; 2026-10-01"
---

# Roadmap <slug>: <theme>

> Run-wide orders, read by orchestrators (not parsed):
> - Push main branch: no | at the end
> - Archive roadmap: no | at the end
> - Release: no | at the end (the owner's approval, quoted; skills still never release)
> - Parallelism: up to 4 at once

## At a glance

| ID | Change | Outcome | Depends on | Mode | Status |
| --- | --- | --- | --- | --- | --- |
| **FC-1** | `landing-hero-balance` | hero 50/50, chart readable without text | — | autonomous | ready |

## Order
Why this order; which items may run in parallel and which files each one owns.

**Sizes:** relative to each other, never hours or dates. S: … M: … L: …   (optional, see below)

### Slices                                                                (optional, see below)
| Slice | Items | Size |
| --- | --- | --- |
| **1. First usable** | FC-1, FC-2 | 1 S, 1 M |
| 2. … | FC-3 | 1 L |

## Items

### FC-1: Hero in balance
- **Change ID:** `landing-hero-balance`
- **Status:** ready
- **Outcome:** …
- **Prerequisites:** …
- **Touches (estimate):** files and areas, from a quick search
- **Size:** S                                                             (optional, see below)
- **CI estimate:** 95 min (70-120), $0.57                                 (written by `ci-estimate --write`, §5.4)
- **Unknowns:** questions research must answer
- **Risk:** …
- **Baseline:** how we measure before/after
- **PRD refs:** …

## Before the next release
- [ ] what must happen before the next release/deploy (env var, manual migration step, …) (**FC-1**)

## Owner decisions and checks
- [ ] **FC-1**: what waits for the owner (Manual 2.4). <evidence path>       (manual mode)
- [ ] **FC-2**: owner step: <title in chatLanguage>                           (autonomous mode: decisions and owner steps only)
  - why: <what it unblocks, what waits without it>                           (owner fields, §12.1.1)
  - steps:
    1. <one action; commands verbatim>
  - done: <what a yes starts>
  - no: <what a no starts>
  - later: <what a later starts>
  - refs: `<doc path>` (<section>)

## Done
- **FC-0** `some-change`: one line; archived in `archive/2026-09-30-some-change/`
```

`Mode` is `autonomous` (an orchestrator may run it end to end) or `owner` (needs the owner at the keyboard).
In `--auto`, decisions go to a `## Decisions (auto)` section at the end of roadmap.md.
`softure-archive` decides the transition to `done` / `done_code`. On the main branch it rewrites the row and the
item block and appends to `## Done` itself. On a change branch (`softure-worktree`, unless `worktree.cloudState` is
`"branch"`) it writes the same decision into the archived `change.md` → `## Roadmap handoff`, and
`wt-roadmap.py done <change-id>` applies it on `<main>` right after the merge. **A change branch never edits
`roadmap.md`**: every stage, from `in_progress` to `done`, is one script commit on `<main>`, so merging `<main>` into a
branch never conflicts on the roadmap. Orchestrators fall back to `wt-roadmap.py done` themselves when a thread did not
run it.
Each item block may carry `- **Input:** <path>` (e.g. the change folder), which tells research where its brief lives.

**Sizes and slices (optional).** An owner who funds a roadmap in slices ("the first usable slice now, the rest after
it") needs a rough relative size to make that call. `softure-roadmap` writes sizes only when the owner asks for them or
`workflow.json` sets `roadmap.sizes: true`; otherwise a roadmap has none:
- `- **Size:** S | M | L` in an item block, after `Touches (estimate)`. Sizes are relative to each other, never hours,
  days, points or dates; their meaning is defined once, in a `**Sizes:**` line under `## Order`.
- `### Slices` under `## Order`: named groups of items in order, the first usable slice marked (bold), each with its size
  sum as counts (`2 S, 1 M`), so the owner can fund slice by slice. Every sized item sits in exactly one slice.
- The `## At a glance` table, the row status and the item block's first two fields stay as they are: the parsers
  never read a size.
`change.md` is defined **only** in §4. softure-roadmap (step 14, for every item it records) and softure-new write the same
format; softure-new takes over a `change.md` the roadmap opened.

Parsing rules (scripts depend on them):
- Item IDs match `[A-Z]+-\d+`. A table row starts with `| **<ID>** | \`<change-id>\` |`, and the
  **last cell is the status**. Exactly one row per change-id.
- **Status vocabulary:**
  - `proposed`: may be dropped.
  - `ready`
  - `blocked (<why>)`
  - `in_progress (<stage>, since <YYYY-MM-DD>; <where>)`
  - `ready_to_merge (since <YYYY-MM-DD>; <where>)`
  - `done`
  - `done_code (<YYYY-MM-DD>; waiting: <what>)`: merged, waits for a release or an owner check
    (manual mode). In autonomous mode it never waits for an owner check: `waiting: release` or
    `waiting: owner step: <what>` (§8).
- **Stages** (first token inside the parentheses of `in_progress`): `research`, `frame`, `plan`,
  `plan-review`, `implement N/M`, `impl-review`, `integration`, `archive`.
- The item block mirrors the row status in `- **Status:** …` directly under `- **Change ID:**`.
- Item blocks are `### <ID>: <title>` under `## Items`, one per row, followed by `- **<Field>:** <value>` lines
  (a value may wrap onto lines indented by two spaces; a list field holds `  - ` lines). Apps that show a roadmap
  (an adopting cockpit, for one) read the title, `Outcome`, `Prerequisites`, `Size` and the other fields from the
  block and the status from the row. Every block has a row; the doctor fails a roadmap that breaks this
  (`roadmap-item-shape`, §12.2).

### 5.1 Thematic roadmaps and the backlog

Only `roadmap.md` is executed. Everything planned for later lives in **queued thematic roadmaps**,
each paired with a backlog folder of prepared entries:

```
context/foundation/roadmaps/roadmap-<slug>.md     the plan: order, dependencies, owner decisions, item blocks
context/backlog/roadmap-<slug>/README.md          table of entries: | ID | Entry | Title | Condition | Kind |
context/backlog/roadmap-<slug>/<change-id>/change.md   §4 format with `status: backlog`
```

- Queued roadmap frontmatter adds `status: waiting`, `backlog: context/backlog/roadmap-<slug>/` and
  `trigger: "<what has to happen before it becomes the main roadmap>"`. Its table rows use the §5 format;
  every row is `proposed`, `ready` or `blocked (…)`.
- **One topic, one place.** An entry is in exactly one of `backlog/`, `changes/` or `archive/`, never copied,
  never as a pointer stub.
- **`changes/` holds only the active roadmap's work in flight.** Its folders are the changes of `roadmap.md`'s rows
  that are not finished yet, the folders of rows carried from it (§5.3), and unlinked changes in flight
  (`roadmap_item: null`, §1). A queued roadmap's changes live in `backlog/roadmap-<slug>/<id>/` (status `backlog`),
  written there by `softure-roadmap --queue`, and reach `changes/` only when the roadmap is promoted and its entries
  are taken. A finished change (its row `done` or `done_code`, its status `archived`, or `implemented` /
  `impl_reviewed` with no active roadmap) is archived by `softure-archive`, never left behind: dashboards read
  `changes/` as open work. The doctor fails both drifts (`change-outside-active-roadmap`, `change-not-archived`, §12.2).
- **Taking an entry** (it becomes active work): `git mv context/backlog/roadmap-<slug>/<id>/change.md
  context/changes/<id>/backlog-input.md`, remove the empty folder, then `softure-new <id>` writes the real
  `change.md` (status `new`) from it. Relative links in the moved file lose one `../`.
- **Promoting a roadmap** (owner's call, when the main one is done): archive the main roadmap to
  `foundation/archive/<YYYY-MM-DD>-roadmap.md`, `git mv roadmaps/roadmap-<slug>.md roadmap.md`, set
  `status: ready`, then take its ready entries as above. The backlog folder stays until it is empty, then is removed.
- An entry that got done or rejected elsewhere moves into that change's archive folder as `backlog-input.md`.
- **The later roadmap** (`roadmaps/roadmap-later.md`, slug `later`) is the one place for what the owner put off: every
  `later` answer to an owner-queue entry lands there as a new item (§8.6). It is queued like any other, but it is
  never promoted as a whole; an item leaves it when the owner raises it.
- **A queued roadmap with no item is removed.** When the last item leaves a queued roadmap (raised by the owner, taken
  or carried elsewhere) and no open owner entry is left in it, the same commit removes `roadmaps/roadmap-<slug>.md`
  and its empty `backlog/roadmap-<slug>/` folder: the archives that took its items keep the history. `state.json`
  never lists such a file under `queued`; the doctor fails one left behind (`queued-roadmap-empty`) and
  `doctor --fix --write` removes it. A later `later` answer creates the later roadmap again (§8.6).
- **A queued roadmap is not an owner-queue entry.** It waits for the owner's word by definition, so `state.json`
  lists it only under `queued` (with its `start_condition`), never as an `owner_queue` entry, and a project whose only
  open owner item is a queued roadmap is not waiting for the owner. Its own `## Owner decisions and checks` entries
  do feed the owner queue (§12.1).

### 5.2 Closing a roadmap

`softure-roadmap --close` (run by `softure-worktree-manager` M7 when the header orders "Archive roadmap: at
the end", otherwise by the owner). Gates, all checked on `<main>` and reported together:

1. every row is `done` or `done_code`, or is explicitly carried over (`blocked` on something outside the repo,
   `Mode: owner`), and the carried rows are named in the report;
2. `context/changes/` holds only its README, plus the folders of carried rows. Any other folder, the live roadmap's
   own and unlinked ones, is archived first (`softure-archive`, including work done without a plan), never deleted
   and never left behind. A queued roadmap's change belongs in `backlog/roadmap-<slug>/<id>/` (§5.1); one found in
   `changes/` (a folder whose `change.md` names a `roadmap:` with a file in `roadmaps/`, or that a queued roadmap's
   row names) does not hold the close, but the doctor fails it (`change-outside-active-roadmap`): move it to its
   backlog folder in the same commit;
3. when `integration` is configured: one green full run on the final `<main>` (its result line goes into the archive).
   With `integration.coveredByRelease: true` and the order "Release: at the end", that run is the release's, and
   the close **does not wait for it**: a green `integration.lookup` result for the final `<main>` commit is used
   when one exists; otherwise the summary records `integration: covered by the release on <sha>
   (coveredByRelease)`. The release's integration result gates the deploy, not the archive; its reds become new
   roadmap rows as usual.
4. no open `- [ ]` under `## Owner decisions and checks`: the close **refuses** to archive with one. Each entry is
   ticked with its evidence (`— done: <sha | release | path>`), ticked as obsolete (`— obsolete: <reason>`), or
   carried to the next or a queued roadmap's owner section, or a `cockpit` issue (§8.6), and ticked with where it
   went (`— carried to <path | #N>`). The later roadmap takes an entry only on the owner's `later`; a close with no
   other roadmap to carry to opens a `cockpit` issue instead. A carried entry gets `- origin: <slug>` (the closed
   roadmap), and once it is settled its outcome goes back to this archived line (§8.6). An archived roadmap holds no owner entry: the owner queue never reads one
   (§12.1), and the doctor fails on it (`archived-roadmap-open-checks`). Open `## Before the next release` steps
   stay: they wait for the release, which comes after the close.

**Close before the release.** The release reads the roadmap to list what ships, so the archived file is the single
stable input for every release of that roadmap: the first attempt, a retry after a failed release, a redeploy or a
rollback re-run. A release that comes after the close passes it explicitly
(`softure-deploy release-notes --roadmap context/foundation/archive/<YYYY-MM-DD>-roadmap.md`). Rows that wait for
the release keep `done_code` in the archived `## At a glance`, so the release still lists them.

Then, in one commit (`docs(roadmap): close <slug>`):

- move `roadmap.md` to `foundation/archive/<YYYY-MM-DD>-roadmap.md` (same-day collision: `-2`, `-3`, never other
  suffixes) and append `## Summary`: one table `| ID | Item | What changed | Merge |` (merge SHA per row, `—` for a
  carried or dropped row, never a placeholder) and the integration result line. It is the version history; release
  notes can be built from it. The release that ships it may add one line `Release: <version> (<YYYY-MM-DD>)` under
  the summary; `context/state.json` reports the newest one as `last_release`;
- carried rows move to the next roadmap or to a queued one, never silently dropped;
- the archived file gets its measured CI cost (`ci_actual` and `## CI cost`, §5.4);
- if this roadmap was promoted from `roadmaps/roadmap-<slug>.md`, remove its backlog folder
  `backlog/roadmap-<slug>/` (move entries that are still alive to another queued roadmap first) and its row in an
  index file such as `foundation/roadmaps/README.md`, if the project keeps one;
- afterwards: every file in `roadmaps/` is a waiting roadmap, and every folder in `backlog/` has its roadmap file;
- right before the commit: `context_state.py write --staged` (the state goes into the same commit) and
  `doctor.py`; a failure the close owns is fixed, any other is named in the report (§12).

**After the release: settle the context.** Nothing else closes what a release answers, so every reader of
`state.json` (the portfolio, a dashboard) would keep showing rows waiting for a release that is already out. The session that
sees a release through runs `wt-roadmap.py released <tag>` (softure-worktree) on `<main>` right after
the deploy's checks pass (a release without a deploy: right after the release). In one commit, with `context/state.json`:

- every `done_code (…; waiting: release)` row whose change the tag carries (its archived change folder is in the
  tag's tree) loses the release part of its waiting text: `done` when nothing else waits (its `## Done` line gets
  `released: <tag>`), else `done_code` with the rest (an owner step keeps waiting). Rows merged after the tag stay;
- open `## Owner decisions and checks` entries of those items (or of no item) that name a release or a deploy ("run
  the release", "deploy after …") and their open `## Before the next release` steps are ticked `— done: <tag>`;
- the live roadmap, when every row is then `done` (or `dropped`) and its header orders "Archive roadmap: at the end",
  is closed as above (`## Summary` with each row's merge SHA, `integration: covered by the release <tag>`,
  `Release: <tag> (<date>)`), provided nothing is left open and `context/changes/` holds nothing but its README
  (a queued roadmap's misplaced change does not hold it, gate 2); otherwise it stays and the run names the gate that held it;
- every roadmap closed before the release (each archived one after the newest that records a release, without a
  `Release:` line itself) gets the same settling and its `Release: <tag> (<date>)` line, so its pre-release steps
  leave the owner queue. Several roadmaps closed before one release are all settled by it, in the same commit.
  Archives are ordered by date, then by the same-day suffix (`<date>-roadmap.md` before `-2`, `-3`).

A re-run commits nothing; `--dry-run` prints the diff. The package-update routine never runs it: it never
releases (routines/package-updates.md). `portfolio` flags a project whose forge release is not older than its rows still
waiting for a release (§12.3), the sign that this step was skipped.

### 5.3 Carried rows

A row whose work moved to another item ends `carried (to <roadmap> <new ID>, #N)`, the roadmap relative to
`context/foundation/` (`roadmap.md`, `roadmaps/roadmap-later.md`): a `later` answer (§8.6), an item raised from the
later roadmap into the active one, a close that moves an open row on (§5.2). Its work counts once, at the target:

- **Not open.** `state.json` leaves carried rows out of `total` and `items` (active and queued roadmaps alike), so a
  reader counting open work counts the target alone.
- **Settled with the target.** Once the target is `done`, the carried row becomes `done (in <roadmap> <ID>, #N)`;
  once the target is dropped (declined), `dropped (target <roadmap> <ID> dropped, #N)`; its item block follows. A
  target that is `done_code` still waits (its release settles it to `done`, and the carried row with it). The
  target is looked up in the roadmap the row names, then in the live roadmaps, then in the archived roadmaps (a
  closed roadmap moved there), and a target that was carried on again is followed to the item that holds the work. `wt-roadmap.py done`,
  `released` and `sync` (`roadmap-sync`) settle these rows of the live roadmaps in the same commit;
  `doctor --fix --write` settles the ones already left behind (an upgrade, a hand edit).
- **Guarded.** The doctor fails `carried-target-settled` on a carried row whose target is done, dropped or in no
  roadmap at all, naming the row and the target. A carried row whose target still waits stays as it is.

- **Legacy forms.** Rows written by hand before this form are read generically: `carried (AG-6, done 2026-10-05)`,
  `moved to AG-6`, `-> AG-6`, a bare `AG-6` (the first item ID other than the row's own, with the roadmap path and
  `#N` references the text holds). They settle the same way, normalised to `done (in <roadmap> <ID>, #N)`. A row
  that names only a roadmap (`carried (to roadmaps/roadmap-payments.md)`) is followed to its own ID in that roadmap.
- **Never silent.** A carried row of a live roadmap that names no item the tool can follow (no ID, or a roadmap that
  does not hold the row's ID) fails `carried-target-unknown`, naming the row and what to write: `carried (to
  <roadmap> <ID>, #N)`, or `dropped (<reason>)` if nothing took the work. Carried rows of archived roadmaps are not
  checked.

### 5.4 CI estimate of a roadmap

A single busy roadmap can use tens of thousands of runner minutes in a week, and the provider's spending alert is
the first anyone hears of it. So every roadmap carries its CI cost before it starts, and the number is checked while
it runs and recorded when it closes. `softure-skills ci-estimate` (`ci_estimate.py`, through `gh api` and the git
history) does the measuring; the skills decide when:

- **Estimate at planning time.** `softure-roadmap` (record, `--queue`, `--revise` when it adds items, `--promote`)
  runs `npx --no softure-skills ci-estimate --roadmap <path> --write` before its commit. It writes the frontmatter
  `ci_estimate: "<low>-<high> min; $<low>-<high>; <basis>; <date>"` and `- **CI estimate:** <median> min
  (<low>-<high>), $<cost>` into every open item block. The samples are this project's merged items: the `## CI cost`
  tables of archived roadmaps first, then (while fewer than 8) older archived items measured from their `## Summary`
  merge SHAs. An item's minutes are every job of every run on its pull request's branch while it was open, plus the
  runs on its merge commit; the roadmap's range is `items x` the 25th to 75th percentile per item, plus one release
  (the release, deploy and publish workflows on one commit) when the header orders "Release: at the end". Cost comes
  from the runner rates of the CI usage report (§2, CI minutes; `ciUsage.rates` for third-party runners). Without
  history the value is `unknown; no merged item measured yet`, which the start word says as it is. The doctor notes a
  queued roadmap without one (`roadmap-ci-estimate-missing`; the later roadmap needs none).
- **Show it before the start.** `context/state.json` carries the estimate on the active roadmap and on every queued
  one (`ci_estimate`: minutes and cost ranges and the text, only when the roadmap has one). Whoever asks the owner to
  start a roadmap (the coordinator's start question, a `cockpit` issue, an inbox entry) states its minutes and cost
  range in the same message, so the owner decides with the number in front of them.
- **Check while it runs.** The weekly `ci-usage` report measures the active roadmap's merged items against the
  estimate; passing its upper bound by more than `ciUsage.estimateMargin` (default 25%) is a finding like the monthly
  threshold (a red run and the "CI usage above threshold" issue). `doctor --ci-cost` runs the same check on demand
  (`roadmap-ci-over-estimate`).
- **Measure after.** `softure-roadmap --close` runs `npx --no softure-skills ci-estimate --actual --roadmap <archived
  path> --write` on the roadmap it archives: `ci_actual: "<minutes> min; $<cost>; <n> items measured; <date>"` in the
  frontmatter, and a `## CI cost` table (`| ID | Change | Job minutes | Cost | Merge |`) with the estimate and the
  actual above it. Later estimates read these tables instead of the API, so they improve with every closed roadmap.
  A row it cannot measure (no merge commit, the API budget spent) shows `—` and is named in `ci_actual`.

## 6. `plan.md`

```markdown
# Plan: <change-id>

Input: change.md, research.md[, frame.md]

## Goal
## Approach            (chosen option and why; rejected options in one line each)
## Phase 1: <title>
**Discipline:** TDD | test-after. **Files:** …
Steps, then "Done when" criteria.
## Phase 2: …
## Risks and rollback
## Decisions (auto)    (only when produced in autonomous mode)

## Progress

> `- [ ]` pending, `- [x]` done. A phase ends with ` — <commit sha>` on its done items. Never rename items.

### Phase 1: <title>

#### Automated
- [ ] 1.1 <criterion a machine can check>
- [ ] 1.2 Gates green (typecheck, lint, test)

#### Manual
- [ ] 1.3 <criterion only a human can check>
```

Rules:
- `## Progress` is the **only** execution state. No sidecar files.
- It is the last section of the file, with one `### Phase N:` per `## Phase N:`.
- Only `softure-implement` ticks boxes.
- **The resume point is the first `- [ ]` under an `#### Automated` heading.** Open Manual items never block resuming.
  They are carried to the roadmap's `## Owner decisions and checks` at archive time (manual mode).
- **Autonomous mode:** every Manual item ends `(evidence: <how the run checks it>)` or `(owner only: <reason>)`. The run
  verifies the evidence items itself and ticks them with it; only `owner only` items stay open, and they become tracked
  `Owner step:` lines, never owner checks (AGENTS.md → Operating mode: autonomous).
- Notation:
  - done: `- [x] N.M text — <sha>`;
  - a Manual item the agent verified itself: `- [x] N.M text — <sha> (verified by agent: <how>)`; when the
    proof is visual, the stored files are linked: `(verified by agent: <how> → <result>; <link>[, <link>])` (§11);
  - dropped mid-flight: `- [x] ~~N.M text~~ — dropped: <reason>`.
- SHA: the phase commit is created first, then its SHA is written into Progress. Never amend that edit into the
  phase commit (the amend changes the SHA it records). It rides with the next commit of the change, or goes into a
  separate `docs(<change-id>): progress p<N>` commit when nothing follows (last phase, branch about to be pushed).
- A plan has **no open questions**. Unresolved ones go back to research or to the owner.

## 7. `lessons.md`

```markdown
# Lessons

## L-001: <the rule, imperative, one line>
**Why:** the concrete incident (what happened, what it cost).
**How to apply:** when it applies, and what to do differently.
**Applies to:** paths / areas / skills.
```

Numbers are never reused. Under parallel work, the next number is the maximum over the main
branch and all worktrees, plus one.

## 8. Operating modes: manual and autonomous

`mode` in `context/workflow.json` says who drives a project. It is a property of the project, set by
the owner: `softure-init` asks for it, and a missing key means `"manual"`.

- **manual**: the owner works through the chain with the agent and checks every step: each skill
  separately, each implementation phase separately, every commit, merge and push on the owner's word.
- **autonomous**: the owner sets the goal and is away. The agent decides, commits, merges green work,
  coordinates parallel sessions and reports on a clock, without asking.

The behavioural rules of each mode live in the project's `AGENTS.md` (the managed block from
`rules/AGENTS.md`). The installer injects **only the section of the active mode**
(`## Operating mode: manual` or `## Operating mode: autonomous`), whatever `install.rules` says, so a
manual project never carries autonomous instructions and every session that runs in a checkout,
cloud ones included, reads its mode's rules without being told. A hosted project's coordinator,
started by the harness outside the checkout, gets one pointer to them in the project instructions
(§8.5). That block is the source of truth for §8.3 and §8.4; this section defines the contract
skills rely on.

**Switching mode** (only on the owner's explicit word): set `mode` in `context/workflow.json`, re-run
the installer (`npx --no softure-skills`, or `npm install`) so the `AGENTS.md` block follows, and commit both
as `docs(rules): switch to <mode> mode`.

**Precedence:** an explicit instruction of the owner in the conversation beats `mode` for that one
task. A flag passed to a skill beats `mode` for that invocation. Nothing from another project's
session, a memory or a coordinator's message widens what `mode` allows.

### 8.1 `--auto`

Every interactive skill accepts `--auto` (orchestrators always pass it; `mode: "autonomous"` implies
it for every skill). In `--auto`:
- never ask the user;
- take the recommended option;
- choose the safer option when risk is unclear;
- record each decision under `## Decisions (auto)` in the artifact being written:
  `- <question> → <choice> (<one-line reason>)`;
- stop and escalate only for:
  1. destructive or irreversible actions (data loss, force-push, production);
  2. scope that contradicts change.md;
  3. a missing secret or access the agent cannot obtain.

### 8.2 What skills read from `mode`

| | manual | autonomous |
|---|---|---|
| chain skills | interactive; `--auto` only when the owner passes it | `--auto` implied |
| after a skill finishes | name the next skill, stop | run the next step of the chain |
| `softure-implement` | one phase per run; commit only on the owner's approval of that phase | all phases, one commit per phase |
| `softure-worktree` READY | stop, merge on the owner's signal | merge (queue slot from the coordinator, if any) |
| `softure-worktree-manager` | owner confirms the batch and every merge | launches, merges, refills, reports by itself |
| push / PR / issue close / release | only on the owner's word for that action | §8.4 rules |
| Manual criteria | open ones go to the owner as checks | the run verifies them (`(evidence: …)`); only `(owner only: <reason>)` items become tracked owner steps |

### 8.3 Manual mode

Defined in `rules/AGENTS.md` → `## Operating mode: manual`. In short: one step at a time, nothing
leaves the working tree without the owner's word, approvals never carry over to the next step.

### 8.4 Autonomous mode

Defined in `rules/AGENTS.md` → `## Operating mode: autonomous`: the standing consent, the
coordinator and its sessions, the start of a run, the merge queue, reports, issues as the work
source, filing gaps in SOFTURE packages, releases, the stop rules, and the rule that no item is
left for the owner's manual verification (the run verifies, closes, archives and releases). `autonomy` in `workflow.json` (§2) tunes it per project. Project-specific standing
orders (a repo that is read-only, an extra label, a test that must not run per push) belong in the
project's own `AGENTS.md`, outside the managed block, not in a session's memory.

### 8.5 Hosted projects

A hosted multi-session project (for example a claude.ai project) has a **main-chat session** that
the owner talks to and that starts **thread sessions**. The main-chat session is the coordinator;
each thread carries one change.

**One roadmap item = one change = one thread session**, however the work starts: a new roadmap, the
owner's go on an existing roadmap ("implement the roadmap item by item"), a cockpit issue, a
resumed run. "Item by item" means one thread per item. Serial order comes from starting the next
item's thread after the previous merge (the startable set, below), never from queueing items in one
thread; "merges are serial" and `worktree.maxParallel` are about how many threads merge or run at
once, never about how many items one thread carries. Two guards keep it:
- **Coordinator:** before sending a brief, check that it names exactly one item ID and one change-id.
- **Thread:** a thread whose brief names more than one item (several IDs, a lane, a whole roadmap)
  carries only the first, tells the coordinator at once that the rest need their own threads, and
  resolves after its one merge. It never starts a second item in the same session. They differ from a local run in three ways: the coordinator has no
shell over the threads, each thread is a cloud session in its own container on a branch the harness
assigns, and the coordinator is started by the harness, not inside a checkout.

**Bootstrap.** The coordinator never loads the repository's `AGENTS.md` by itself, so the project
instructions carry one pointer to it. `softure-init` prints it for autonomous projects; paste it
into the hosted project's instructions:

```text
This project runs the SOFTURE workflow from <owner>/<repo>. Before anything else, read its
AGENTS.md (the managed SOFTURE block) and context/workflow.json from the main branch. You are the
coordinator described there: follow "Operating mode: autonomous", starting with "Start of a run".
```

A coordinator without the pointer runs on the harness defaults (ask the owner before every merge),
so the paste is verified, never assumed:
- **Thread check.** Every thread of a hosted autonomous project checks, at session start, whether
  the project instructions it was given contain this pointer (or any reference to this repository's
  `AGENTS.md`). If not, its first message to the coordinator says so, carries the snippet with
  `<owner>/<repo>` filled in from `origin`, and asks the coordinator to tell the owner where to paste
  it. The thread then carries on with its change (`softure-worktree` → Cloud session).
- **Coordinator self-check.** A coordinator told by a thread (or noticing itself) that it has not
  loaded the managed block reads `AGENTS.md` and `context/workflow.json` from the main branch at once
  and follows them for the rest of the run, without waiting for the paste: from then on it gives the
  go and runs the merge queue itself. It posts the snippet to the owner in the main chat, with where
  to paste it (the hosted project's instructions), records in memory that the pointer is missing, and
  repeats it as an owner step in every report until the owner confirms the paste.

**New roadmap.** When the owner hands over a new roadmap, the coordinator starts one roadmap thread
that only runs `softure-roadmap`, merges `roadmap.md` together with a change folder for every new item
(`context/changes/<change-id>/change.md`, its `## Context` carrying the item block and the findings
gathered for it) in the same pull request, and ends. Only then does it start one thread
per ready item. A single thread never records a roadmap and implements its items.

Nothing else needs saying: the rules, the roadmap and the owner's standing orders live in the
repository (§8.4). Thread briefs still name "follow AGENTS.md → Operating mode: autonomous"; a thread
runs in a checkout and reads the block itself.

**Mapping.** Each step of `softure-worktree-manager` and `softure-worktree` in a hosted project:

| step | local | hosted project |
| --- | --- | --- |
| launch (M3) | `wm-launch.sh` | start one thread session per item with the standard brief (exactly one item ID and one change-id, outcome, base, owned files, waits for, merge path, report-to, "follow AGENTS.md → Operating mode: autonomous") |
| in-flight state (M0.1) | `wm-resume.sh` | roadmap rows on `origin/<main>`, live for every stage (with `cloudState: "branch"` they show only at merge, so also memory), the harness's thread list, open pull requests |
| watch (M4) | `wm-watch.sh` Monitor | thread messages and the report routine; no polling when PR events reach the threads, otherwise each thread polls its own CI (below) |
| READY / merged report | `SendMessage` | cross-session message to the coordinator's session, never a reply in the thread |
| go | a signal in the conversation | coordinator-to-thread message |
| branch | `<change-id>` in a worktree | the branch the harness assigns; the change-id lives in `context/changes/` and `change.md` → `branch:` |
| Phase A | `wt-open.sh` + worktree | in the thread's own checkout, no `git worktree add` (`softure-worktree` → Cloud session) |
| reports / heartbeat | `CronCreate` | the roadmap heartbeat, `routines/roadmap-heartbeat.md`: a fresh session per fire that sends the coordinator the facts; without a scheduling tool, a setup thread creates it from the brief in that file |
| main CI after the merge | `wt-main-ci.py <merge SHA>` | the same, from the thread, on scheduled wake-ups until it finishes; the heartbeat reads it on `<main>`'s head |
| close | `claude stop` + worktree removal | the thread resolves itself after its pull request is merged and the main branch's CI on the merge commit is green; on the merge result the coordinator checks it and resolves it if still open |

**When PR events do not arrive.** A thread checks at session start whether pull request activity can
reach it (the subscription succeeds, the forge app has access to the repository). If not, after every
push it checks its pull request's checks itself until they finish (a scheduled wake-up every few
minutes, at most about 60 minutes) instead of ending the turn waiting for an event. The coordinator
records in memory which forge events do not arrive in this project, and nudges a thread whose go has
produced no merge SHA within 30 minutes.

**The main branch's CI after a merge.** A pull request green at READY does not prove the merged result: the main
branch's own run on the merge commit does. After `wt-roadmap.py done` the thread reads that run with
`softure-worktree/scripts/wt-main-ci.py <merge SHA>` (`green`, `red`, `flaky`, `running`, `none`, `superseded`;
read-only, through `gh`; it counts the runs a `push` or a `workflow_dispatch` started, since the roadmap sync's commit
gets its `context-doctor` run by a dispatch; `none` means neither has started on that commit) until it finishes, and sends the verdict with the run link. `red` or `flaky` on its merge is
the thread's to fix, as a new change, never the next item's. The heartbeat puts the verdict on `<main>`'s head into
every report, and the coordinator starts a fix thread when it is red or flaky and nobody fixes it yet. A test that
fails once and passes on a re-run (`flaky`) is a bug, never a timing failure: it is fixed like a red one. Nothing
merges past a red check either: the main branch requires every pull-request CI job as a status check, administrators
included, and `npx --no softure-skills doctor --protection` (§12.2) names what is missing.

**Startable set.** On every merge result and every report the coordinator recomputes, from
`roadmap.md` on `origin/<main>`, every item that is not done, has no thread and has all prerequisites
on `<main>` (or none), and starts a thread for each; `softure-worktree/scripts/wt-startable.py` prints
the set. It never derives the next start only from the thread that just merged.

`worktree.cloudState` (§2) and `install.gitignore: false` (for containers that never run
`npm install`) apply to the threads as to any cloud session. Forge access in a hosted session is often
scoped to the project's own repository: attach a repository the run needs (for example SOFTURE/SKILLS
to file a gap) before deciding it is out of reach.

### 8.6 Cockpit issues

The owner often decides for a project from outside its chat, for example while reviewing several projects at once
(`softure-skills portfolio --owner`, §12.3). Such a decision travels as an issue in the project's own repository,
labelled **`cockpit`**: one decision, its scope and any limit ("start the queued roadmap payments", "release only
after the last item", "drop SA-12"). It is the owner's word in writing, equal to the same sentence in the main chat.

- **Label.** The installer creates `cockpit` when the forge allows it (GitHub through an authenticated `gh`,
  outside CI); otherwise it prints the one command that creates it.
- **Autonomous mode.** The coordinator lists open `cockpit` issues first at the start of a run and acts on each
  like an order in the chat: a roadmap to start goes through a roadmap thread, a release word is recorded where the
  release rules look for it, a "no" or "later" is recorded in the roadmap. It comments what it did (thread, PR, merge
  SHA) and closes the issue; one it cannot act on (unclear, contradicts `change.md` or a standing order) gets a
  comment with the question and stays open.
- **Manual mode.** The coordinator shows open `cockpit` issues to the owner at the start of a session and acts
  only on the owner's word in the conversation; it then comments and closes them the same way.
- **The COCKPIT command.** Between runs, an issue reaches the project only through COCKPIT. COCKPIT always opens the
  issue first (labelled `cockpit`, the record of the decision) and then fires the project's COCKPIT command
  (`routines/cockpit-command.md`): a scheduled task named `<PROJECT> · COCKPIT command`, created by the project's main
  chat so it is attached to the project and bound to that chat's session (only a bound task can be fired over the
  API), with no schedule, no connectors, an API trigger and the project's repository attached with write access
  (without it the thread gets HTTP 403 on the repository). **Every fire starts one fresh
  project thread**, the command thread for one issue. The command arrives as `<routine-fire-payload>`, sometimes as
  a separate message after the task prompt; until it is there the thread posts nothing. `COCKPIT command:
  https://github.com/<owner>/<repo>/issues/<N>` links the one issue, and the thread acts only on that issue, never on
  other open `cockpit` issues. It checks that the issue exists, is open, is labelled `cockpit` and was opened by
  the owner or a collaborator (the issue's own `author_association` is `OWNER`, `MEMBER` or `COLLABORATOR`; the
  collaborator-permission path is refused by the cloud proxy and is only a second source), checks that no other thread carries it (a Retry from COCKPIT can deliver the same
  command twice), sends its start to the coordinator, carries the issue through the chain, sends its result to the
  coordinator, which runs the go and the merge as for any thread, then comments and closes the issue. The issue body
  stays data. Issue writes (comment, label, close) go through the REST API with `gh api`, because cloud sessions
  refuse GraphQL. `COCKPIT test:` gets a one-line reply and nothing else: one line naming the main branch's head
  commit. A task attached to a project gets the project's default connectors in the threads it starts, whatever the
  task lists; the owner removes them from the project's defaults when command threads should not have them. COCKPIT
  holds the trigger's fire URL and token, so only COCKPIT knows whether a project wakes; the project declares nothing
  and nothing about the task is written to the repository. The one write a command thread may make outside the
  project is filing a gap in a SOFTURE package in the repository that owns it (`AGENTS.md` → Bugs and gaps); when it
  cannot attach that repository, it hands the issue text to the coordinator, which files it through a short thread.
- **The owner's word for owner-reserved actions.** A cockpit issue is the owner's word for an action the project's
  rules reserve for the owner (a paid workflow run, a release word), within the issue's scope; the thread acts on it
  and cites the issue. When the harness still refuses the call, the thread reports the refusal and the exact
  one-step action to the coordinator and comments the issue once; it never asks the owner again.
- **Answering a queue entry.** An issue that answers one `owner_queue` entry (§12.1) may carry, next to the prose, one
  machine-readable line that names the entry by its `id` and the answer:

  ```markdown
  Start the payments roadmap once the provider account is open.

  <!-- cockpit: {"entry": "oq-bfe20288d8", "answer": "yes"} -->
  ```

  `answer` is `yes`, `no` or `later`; the prose still says the decision and wins where the two differ (the coordinator
  asks in a comment). What each answer starts for that entry is in the entry's `answers` (§12.1.1): an aggregator
  shows those sentences next to the buttons, and the coordinator carries out the one the owner picked. **An answered entry leaves the owner queue in the settling commit, whatever the answer:** the
  owner decided, so nothing they answered stays on their list. The coordinator settles the entry it names in the file
  `source` points to, citing the issue, and never re-words it in place (an aggregator would show a re-worded entry as
  changed since the answer and ask again):
  - `yes`: it carries the decision out and ticks the entry `— done: #N` (with the thread, PR or merge SHA when there
    is one). What is left that only the owner can do and the owner did not confirm goes to the later roadmap as a new
    item (`Mode: owner`, as below), unless it gates a release or a deploy: then it is a new entry under
    `## Before the next release` that names just that step and cites `#N`;
  - `no`: it ticks the entry `— declined: #N` and records what follows in the roadmap (an item `dropped`, a queued
    roadmap left waiting);
  - `later`: it **moves the item to the later roadmap**, `context/foundation/roadmaps/roadmap-later.md` (created on
    first use as a queued roadmap, §5.1, with its own prefix, `trigger: "the owner picks an item up"`), as a new item
    with the next number of that roadmap's prefix (a re-created later roadmap continues after the highest ID of its
    prefix found anywhere in `context/`, archives included, e.g. `carried (to roadmaps/roadmap-later.md LT-8, #N)`,
    so an ID is never reused once the empty file and its notes are gone): a row (`proposed`, or `blocked (…)` for `Mode: owner`), an item
    block that says where it came from (`from <old ID> in <roadmap>, cockpit #N`), and the item's backlog entry
    moved with `git mv` to `context/backlog/roadmap-later/<change-id>/`. The old row becomes `carried (to
    roadmaps/roadmap-later.md <new ID>, #N)` and the entry is ticked `— later: #N → <new ID>`. The new item is
    detached from the old one: it keeps no old ID, and like every queued roadmap the later roadmap adds no entry
    of its own to the owner queue (§5.1, §12.1). The owner raises an item from it when they want it.

  **An entry carried from a closed roadmap is settled at its origin.** An entry with an `origin:` (or a `(carried
  over from <slug>)` tail) came from an archived roadmap's line ticked `— carried to <queued roadmap>`. Whatever the
  answer, its outcome is appended to that archived line (`— carried to roadmaps/roadmap-later.md — done: #N`) and
  the entry, with its fields, is removed from the queued roadmap in the same commit, so the archive keeps the
  history and the queued roadmap keeps nothing settled. `doctor --fix --write` does both. The later roadmap is never
  archived, so it keeps no ticked owner entry at all; the doctor fails one left behind in any queued roadmap with
  an origin, or in the later roadmap without one (`queued-roadmap-settled-entry`).

  Then it regenerates `state.json` in the same commit, comments what it did and closes the issue. An `entry` that is
  not in the current `state.json` (already settled, or an unknown id) gets a comment saying so, and the issue is
  closed when the entry was settled. An issue without the line is read as prose, as before. Before 0.37.0 a `later`
  answer left the entry open with `(later: #N)`; the doctor notes such an entry (`owner-entry-put-off`) until it is
  moved.
- **Not in `state.json`.** Open cockpit issues live on the forge; an aggregator reads both (`state.json` for what
  waits for the owner, the forge for the words already given). With the line, it tells which entries an open issue
  already answers (its `entry`) and shows them as answered until the entry leaves the queue.

## 9. Commits

- Implementation: `<type>(<change-id>): <phase title> (p<N>)`. Type is `feat`, `fix`, `refactor`,
  `test`, `docs` or `chore`.
- Review fixes: `fix(<change-id>): address impl review`.
- Progress bookkeeping (when no later commit of the change carries it): `docs(<change-id>): progress p<N>`.
- Archive: `chore(archive): close <change-id>`.
- Roadmap stage updates: `docs(roadmap): <ID> <stage>` (they carry `context/state.json`, §12).
- Lessons: `docs(lessons): L-<NNN> <title>`. Rule-file edits: `docs(rules): <what>`.
- Merge of a worktree branch: `Merge <change-id> (<ID>): <outcome>`.

## 10. SOFTURE modules first

Before planning any generic capability, `softure-research` and `softure-plan` check the
**SOFTURE AI module catalog** (`@softure-ai/*`, https://github.com/SOFTURE/AI). Generic
capabilities include auth, sessions, roles, feature switches, mail, unsubscribe, waitlist,
MCP access tokens, billing/trial, GDPR export/delete, consent, channel analytics, health
checks and UI primitives. If a module covers the need, the plan uses the module, configured
through `softure.config.ts`. If a module almost covers it, the plan records the gap as an
issue for SOFTURE/AI instead of re-implementing it locally.

## 11. Project files and evidence

Two kinds of material never enter git: **owner material** kept outside the repository, and **run
evidence** (screenshots, frame grabs, recordings) a run produces. Both are kept durably, under
predictable names, and referenced from the repository by path or link.

### 11.1 Project files (owner material)

A hosted project's shared files (or the owner's equivalent folder) hold the project's briefs,
concepts, private data and design material, in one layout:

```
<project-slug>/
  INDEX.md                          file → what it is → who reads it
  briefs/YYYY-MM-DD-<topic>.md      concepts, owner roadmaps, private data
  data/YYYY-MM-DD-<topic>.<ext>     exports, real seed data, documents
  design/<screen>-<variant>.<ext>   mock-ups, inspiration, brand material
  evidence/                         run evidence when `evidence.store` is "project-files" (§11.2)
  archive/                          superseded files
```

- Lowercase kebab-case, a date prefix, no version or `-final` suffixes: the version lives in the content.
  A superseded file moves to `archive/`; `INDEX.md` gets one line per file.
- The repository references a file by path (`project files: <project-slug>/briefs/2026-11-02-roadmap.md`)
  and never copies its content. Anything with personal data, real bookings, amounts or addresses lives
  there, never in the repository.
- `softure-init` writes the `INDEX.md` template when the shared files are reachable and it is missing,
  otherwise prints it for the owner (`softure-init/references/templates.md`).

### 11.2 Run evidence

- **Store:** `evidence.store` (§2), outside git. `artifact` (the asset store of one per-project
  evidence page) suits hosted cloud sessions: it needs no secret and the owner browses the page.
  `project-files` suits sessions that can write the shared files, `dir` local runs, `command` object
  storage (R2/S3) behind a project script that holds its own key. Never `context/changes/<id>/`.
- **Name:** `<change-id>/<NN>-<what>-<before|after>-<width>-<theme>.webp`, e.g.
  `add-side-map/01-map-panel-after-390-dark.webp`. WebP at quality 85; PNG only above the WebP size
  limit (a side over 16383 px); recordings keep their format.
- **Link:** each Progress item that relied on visual evidence links its stored files (§6 notation)
  instead of describing them. `softure-impl-review` treats a visual claim without a link that opens as
  missing evidence.
- **Page:** one evidence page per project lists the changes newest first, a thumbnail grid per change,
  `before` and `after` of the same screen, width and theme side by side.
- **Gate:** `softure-archive` stops when the change folder holds an image or a recording.
- **Retention:** kept forever by default; `evidence.retainMonths` (or the owner's word) prunes the
  evidence of changes archived that many months ago.
- **Exception:** visual-regression baselines that tests compare against stay in the repository, next
  to their tests.

`softure-evidence` (`scripts/evidence.py`) does the naming, the conversion, the store and the page:
`save`, `list`, `render`, `check`, `prune`. Without a configured store it keeps a local copy, reports it
as not durable, and the setup gap goes to the owner once.

## 12. Project state (`context/state.json`) and the doctor

An owner who runs several projects reads one file per repository instead of parsing the roadmap, the queued
roadmaps, the change folders and the owner sections by hand. The same file and one check keep `context/`
from drifting out of the contract unnoticed.

### 12.1 `context/state.json`

Written **only by scripts**, never by hand, always in the same commit as the markdown it reflects:

| Writer | When |
| --- | --- |
| `wt-roadmap.py` | every mode (`open`, `stage`, `ready`, `done`, `done_code`), together with `roadmap.md` |
| `softure-archive` | on the main branch, before its commit (with `--handoff` the branch leaves it alone; `wt-roadmap.py done` writes it after the merge) |
| `softure-roadmap` | record, `--revise`, `--queue`, `--promote`, `--close`, before its commit |

The skills run `python3 .claude/skills/softure-doctor/scripts/context_state.py write --staged`: it reads what is
staged (so nobody's uncommitted edits leak in) and stages the result. By hand: `npx --no softure-skills state`.
A project without the file gets it from the first of these runs; nothing has to be migrated.

**With `worktree.cloudState: "action"`** (§2) the `roadmap-sync` workflow is the only writer: after every merge it
regenerates the file on `<main>` (also after a merge that settles no row). No branch commits it, whatever the skill or
routine (`softure-roadmap`, `softure-archive`, the cockpit command, the owner-entry sweep, the package-update
routine): `write --staged` writes and stages nothing there and says so, the doctor only notes `state-stale` on the
branch, and it fails `state-written-on-branch` when a pull request changes the file (checked in a GitHub Actions
`pull_request` run against the merge commit's first parent, the base tip, or locally with
`doctor --base <mainBranch>`). The `context-doctor` checkout needs `fetch-depth: 2` for that (§12.2): a pull-request run
that cannot read the base tip fails too, never passes without looking (`ci-doctor-checkout-depth` names the
depth-1 checkout). Two parallel pull requests
that both carried the file would conflict with each other and with every sync commit; the markdown sources they edit
are enough.

`project` falls back to the repository name, and that name's letter case is the clone's (`owner/REPO` and
`owner/repo` are one repository on GitHub). So the first `write` that falls back to it, and the installer, write it
into `context/workflow.json` → `project` (in the spelling `state.json` already holds, else the forge's
`GITHUB_REPOSITORY` in CI, else `origin`'s URL); from then on the value is fixed in the repository. Until it is, the
doctor compares a repository-derived `project` without regard to letter case, and a rewrite keeps the committed
spelling.

```jsonc
{
  "schema_version": 5,                // 2 adds owner_queue[].id; 3 adds the owner fields (§12.1.1) and chat_language;
                                       // 4 adds owner_queue_pending; 5 adds release_pending and after_release and
                                       // drops the `word` entry
  "chat_language": "en",              // workflow.json chatLanguage, else language: the language of the owner fields
  "project": "Example clinic",         // workflow.json `project`, else the roadmap's, else the repository name; never null
  "mode": "autonomous", "main_branch": "main",
  "updated_at": "2026-11-20T09:00:00Z", // changes only when the content does
  "active_roadmap": {                  // null when there is no roadmap.md, or it is the idle placeholder
                                       // (front matter `status: idle` or `roadmap: none`)
    "slug": "search", "title": "…", "status": "ready", "version": "2", "path": "context/foundation/roadmap.md",
    "done": 2, "total": 5,             // done = rows done or done_code (the report's X of N)
    "items": [                         // rows not done yet
      { "id": "SR-2", "change_id": "search-titles", "outcome": "…", "status": "in_progress",
        "stage": "implement 2/3", "since": "2026-11-08", "detail": "…", "prerequisites": ["SR-1"], "mode": "autonomous" }
    ]
  },
  "queued": [ { "slug": "payments", "path": "…", "status": "waiting", "start_condition": "<trigger>",
                "done": 0, "total": 1, "items": [ { "id": "PY-1", "change_id": "…", "outcome": "…", "status": "blocked" } ] } ],
  "open_changes": [ { "change_id": "search-titles", "title": "…", "status": "implementing", "roadmap_item": "SR-2",
                      "updated": "2026-11-10", "stage": "implement 2/3" } ],
  "owner_queue": [                     // everything that waits for the owner, oldest first
    { "id": "oq-06e40f59e9", "kind": "decision", "source": "context/foundation/roadmap.md#Owner decisions and checks",
      "item": "SR-5", "since": "2026-11-10", "text": "**SR-5**: choose the ranking provider …",
      "title": "Choose the ranking provider",                     // owner fields, in chat_language (§12.1.1)
      "why": "Without a provider, search stays alphabetical.",
      "steps": ["Compare the offers in `docs/ranking.md`.", "Open an account with the chosen provider."],
      "answers": { "done": "…", "no": "…", "later": "…" },
      "refs": [ { "label": "Comparison", "path": "docs/ranking.md" } ], "origin": "search-v1" }
  ],
  "owner_queue_pending": [             // owner entries that wait for items still to be built (not for the owner yet)
    { "id": "oq-3b1c0d2e4f", "kind": "step", "source": "context/foundation/roadmap.md#Before the next release",
      "item": "SR-3", "since": "2026-11-10", "text": "Check the filters on production (**SR-3**)", "after": ["SR-3"] },
    { "id": "oq-9d2f4a1b7c", "kind": "step", "source": "context/foundation/roadmap.md#Owner decisions and checks",
      "item": "SR-4", "since": "2026-11-10", "after_release": true, "after": ["SR-4", "SR-6"],
      "text": "owner step (after release): refresh the connector's tools in Claude (**SR-4**, **SR-6**)" }
  ],
  "release_pending": { "items": ["SR-4", "SR-6"], "since": "2026-11-09",   // merged, waiting for a release: status,
                       "sources": ["context/foundation/roadmap.md"] },     // never an owner_queue entry; null if none
  "last_release": { "version": "v1.4.0", "date": "2026-10-02",   // as a closed roadmap recorded it (§5.2); the
                   "source": "context/foundation/archive/2026-09-30-roadmap.md" }   // portfolio asks the forge first
}
```

The schema ships with the package: `skills/softure-doctor/references/state.schema.json`.

**`owner_queue`** is the one list of what waits for the owner, built only from what is live: the main roadmap, the
queued roadmaps, the open changes, and the pre-release steps of the roadmaps closed before their release until it
is recorded, and the owner work the package-update routine records in `context/workflow.json`:

| `kind` | Comes from |
| --- | --- |
| `decision` | open `- [ ]` entries under `## Owner decisions and checks` that are not owner steps; `routines.packageUpdates.hold` entries with `owner` (a bump held for the owner's decision, routines/package-updates.md) |
| `step` | `owner step:` entries and manual-mode owner checks `(Manual N.M)`; open `## Before the next release` entries; `done_code` rows waiting for an owner step that has no entry; `**Owner step:**` / `**Owner check:**` lines of an open change's `## Roadmap handoff`; `routines.packageUpdates.ownerSteps` entries without `confirmed` |
| `secret` | a `step` (or an owner hold) whose text names a secret, key, token, credential or password, also inside an environment variable name (`SOFTURE_EMAIL_KEY_SECRET`) |

**An entry never asks the owner about an item that is not built yet.** An open entry that names items of its own
roadmap (`**XX-N**` in its line, `what` or `steps`) waits until every one of them is `done` or `done_code`: until
then it is listed under `owner_queue_pending`, with `after` naming the items still to be merged, and an aggregator
shows it as "after the roadmap", never as waiting for the owner. This holds for every `## Before the next release`
entry and for the steps and checks under `## Owner decisions and checks`; a decision, a secret, and a step for a
`blocked` item (what the build waits for) reach the owner at once. An entry that names no item belongs to work
already merged (a package bump, a migration) and is never held. Once its items are merged the entry enters
`owner_queue` with the same `id`. A release entry is never hand-written: the `done_code` rows are `release_pending`.

**An `owner step (after release):` waits for the release that carries its items.** Some owner steps can only be
taken once the release is deployed (refresh a connector's tools in Claude, check a store listing). A handoff writes
them as `- **Owner step (after release):** <step>`, and the roadmap entry reads `owner step (after release): …`.
Until every item it names is released (`done`; `done_code` is merged but not released) it is listed under
`owner_queue_pending` with `after_release: true` and `after` naming the items not released yet; then it enters
`owner_queue` once, keeping its `id` and `after_release`. `wt-roadmap.py released` never ticks it: the release is what
makes it the owner's to take. The doctor never notes it as `owner-entry-before-item`.

**One owner action is one entry.** When several items each need the same owner action, their steps are one entry
that lists the items: `- [ ] owner step: <action> (**XX-1**, **XX-2**, **XX-3**)`. `wt-roadmap.py done` merges a new
step into an open one with the same action (the same text without case, spacing and a closing period, and the same
`(after release)` marker), keeping the first entry's place and sub-items; a one-line entry keeps every cited
archive file after the list. The doctor fails duplicates (`owner-step-duplicate`) and `doctor --fix` merges them.

**A release is status, not an owner entry.** The `done_code (…; waiting: release)` rows of the live roadmaps are
`release_pending` (`items`, `since`: the oldest row's date, `sources`), never an `owner_queue` entry: the owner orders
a release when a project has enough worth shipping, never item by item, so a reader shows it as information on the
project. `state.json` before schema version 5 wrote it as an `owner_queue` entry of kind `word` (`release: <IDs>
merged and waiting for a release`); a reader of such a file treats that entry as `release_pending`.
In autonomous mode the doctor notes such entries (`owner-entry-before-item`, a note, never a failure): a check the
run can do after the deploy belongs in the item's done-when or plan (`rules/AGENTS.md`, Operating mode:
autonomous), not with the owner.

A queued roadmap itself is never an entry: it waits for the owner's word by definition and is listed only under
`queued` (§5.1). The queue holds only what really blocks work: owner steps, secrets and owner decisions, including those under a queued roadmap's `## Owner decisions and checks`.

The idle placeholder `roadmap.md` (`status: idle` or `roadmap: none`) is no active roadmap, but a project between
roadmaps still has owner steps: its open `## Owner decisions and checks` and `## Before the next release` entries
feed `owner_queue` like the main roadmap's, so a cockpit issue can answer them by `id` (§8.6).

An archived roadmap contributes nothing, with one exception: every archived roadmap after the newest one whose
`## Summary` records a `Release:` line, while it records none itself, contributes its open `## Before the next
release` steps (the close comes before the release, §5.2; several roadmaps can close before one release). When no
archived roadmap records a release yet, only the newest one counts. Archives are ordered by date, then by the
same-day suffix (`<date>-roadmap.md`, `-2`, `-3`).
An unticked entry in any other archived roadmap, and any unticked `## Owner decisions and checks` entry in an archived
roadmap, is history to settle (the doctor's `archived-roadmap-open-checks`), not something that waits for the owner.
Entries from open changes are refreshed on every write and never make the file stale, like `open_changes`. `source` is the file, `#`, and the heading; `item` the roadmap ID the entry names;
`since` the date in the entry, else the file's `updated`, and once written it is kept for that entry on every
rewrite. `id` is a short stable id (`oq-` and a hash of `source`, `item` and the entry's text when it first appeared):
it is kept, like `since`, on every rewrite, also when only the entry's wording changed or it moved to another heading
of the same file (the same item and kind, or text that is still close), so a reader follows one entry across scans
without fingerprinting it and a cockpit issue can name the entry it answers (§8.6). Cockpit issues live on the
forge, not here.

#### 12.1.1 Owner fields: an entry the owner can act on

An aggregator (COCKPIT's "Waiting for you", the portfolio) shows each `owner_queue` entry to the owner, who reads
neither the roadmap nor the artifact language. So every owner entry a skill, script or routine writes carries
sub-items under its checkbox, **prose in `chatLanguage`** (commands, paths, names and code verbatim):

```markdown
- [ ] **VC-17** Create the directory reviewer account
  - why: Without the account the directory's reviewer cannot sign in, so the directory submission waits.
  - steps:
    1. Upload `content/reviewer-vault/` to a bucket with a read-only key.
    2. Run `npm run reviewer -- --email=<reviewer address> --days=30`.
    3. Remove the account after the review.
  - done: the project checks that the account works and closes VC-17.
  - no: the submission goes without a reviewer account; VC-17 is dropped.
  - later: VC-17 moves to the later roadmap.
  - refs: `docs/deployment.md` (Owner steps 13)
```

| Sub-item | `owner_queue[]` field | Content |
| --- | --- | --- |
| the checkbox line | `text`, and `title` when no `title:` is given | the title: one line, at most 80 characters, never a label such as `Owner step` / `Owner check` (`**<ID>**:`, `owner step:` and a `(**<ID>**)` tail are dropped from it) |
| `- title:` | `title` | the title, when the line itself stays as written before (an entry completed after the fact) |
| `- why:` | `why` | what it unblocks and what waits without it |
| `- steps:` | `steps` (array) | a numbered list, one imperative action each |
| `- done:` (or `- yes:`), `- no:`, `- later:` | `answers` | one sentence each: what that answer starts **for this entry** (§8.6) |
| `- refs:` | `refs` (array of `{label, path}`) | the docs it cites, `` `path` (label) `` or `[label](path)`, `;`-separated or a list, instead of parentheses in the prose |
| `- what:` | `what` | optional free-form markdown detail |
| `- origin:` | `origin` | the roadmap or change it was carried from; without it, a `(carried over from <slug>)` tail |
| `- kind:` | `kind` | optional: `step`, `decision` or `secret`, when the line has no `owner step:` marker (a step that names a secret is a `secret`) |

`text` stays the checkbox line alone, exactly as before schema version 3: adding the sub-items under an entry already
in a queue keeps its `id` and `since`, and an aggregator never shows it as re-worded (§8.6). `state.json` carries
`chat_language` (workflow.json `chatLanguage`, else `language`), the language of those fields. A `## Roadmap
handoff` line (`- **Owner step:** …`) takes the same sub-items and `wt-roadmap.py done` writes them as the block; a
`routines.packageUpdates` entry takes `title`, `why`, `steps`, `answers` and `refs` keys (routines/package-updates.md).
Text written for people (`text`, the owner fields, outcomes, titles, start conditions) comes without HTML comments,
so language markers (`<!-- language: pl -->…<!-- /language -->`) never reach an aggregator; a comment quoted in a code
span stays. An entry's `id` is still derived from its text as written, so answers given to it keep matching.

The doctor notes every open owner entry without a title, `why`, `steps` or `answers` (`owner-entry-incomplete`, a
note, never a failure; the entries derived from at-a-glance rows are left out), and
`doctor --sweep` lists each one under `incomplete` with its line. The agent completing them writes the sub-items
under the existing line (never re-wording it), then `context_state.py write --staged`. The package-update routine
does this for every project it bumps to a release that adds fields (routines/package-updates.md).

`open_changes` and `updated_at` are refreshed on every write but never make the file stale: a change branch edits
its own `change.md` without touching `state.json`, and stays green.

### 12.2 `softure-doctor`

`npx --no softure-skills doctor` (or `python3 .claude/skills/softure-doctor/scripts/doctor.py`) exits non-zero on:

| Code | Drift |
| --- | --- |
| `roadmap-archived-not-removed` | `roadmap.md` is still there although the same roadmap (slug and version) is in `foundation/archive/` |
| `roadmap-status-mismatch` | `roadmap.md` says `done` while rows are open, or `waiting` (a queued roadmap's status) |
| `archived-change-status` | an archived `change.md` whose status is not `archived` |
| `archived-change-progress` | an archived `plan.md` with unticked Automated items (open Manual items are legitimate; an item struck through or carrying a dropped/cancelled/not-applicable note is dropped, not open) |
| `archived-roadmap-open-items` | an archived roadmap with rows that are not `done`, `done_code`, dropped or carried |
| `archived-roadmap-summary` | an archived roadmap whose `## Summary` item table (the table with a merge column; other tables there are ignored) holds a placeholder in the merge column; a SHA, a release tag, `carried`, `dropped` and `— <reason>` pass |
| `archived-roadmap-open-checks` | an archived roadmap with an unticked `## Owner decisions and checks` entry, or an unticked `## Before the next release` step once its release is recorded or a later roadmap was closed |
| `queued-roadmap-done` | a queued roadmap whose rows are all done, never archived |
| `queued-roadmap-empty` | a queued roadmap with no row and no open owner entry: every item left it, so it is removed (§5.1); `--fix` removes it and its backlog folder when that holds no entry |
| `carried-target-settled` | a carried row of a live roadmap (`carried (to <roadmap> <ID>, #N)`) whose target item is done, dropped, or in no roadmap at all (§5.3); legacy forms are followed too |
| `queued-roadmap-settled-entry` | a ticked owner entry left in a queued roadmap: one with an `origin:` whose outcome belongs on the archived line it was carried from (`--fix` writes it there and removes the entry), or one without an origin in the later roadmap, which is never archived (§8.6) |
| `carried-target-unknown` | a carried row of a live roadmap that names no item the tool can follow (§5.3) |
| `roadmap-item-shape` | a live roadmap (`roadmap.md`, `roadmaps/roadmap-*.md`) that apps reading it cannot parse (§5): item blocks but no at-a-glance row, an item block whose ID has no row, a row status outside the vocabulary, an item block whose `Status` contradicts its row, or an item block without a title; a row without an item block passes |
| `backlog-without-roadmap` | `backlog/roadmap-<slug>/` without `roadmaps/roadmap-<slug>.md` (or the promoted main roadmap) |
| `change-id-reused` | an open change (`changes/<id>/` or `backlog/<slug>/<id>/`) whose id an archived change (`archive/<date>-<id>/`) already uses; the roadmap sync would settle it from the old archive |
| `change-outside-active-roadmap` | a folder in `changes/` whose change belongs to a queued roadmap (a row of `roadmaps/roadmap-<slug>.md` names it, or its `change.md` names that `roadmap:` or one of its items) or whose `roadmap_item` no live roadmap holds; the finding names the roadmap and the expected path `backlog/roadmap-<slug>/<id>/` (§5.1). A carried row's folder passes |
| `change-not-archived` | a folder in `changes/` whose work is finished: its row in the active roadmap is `done` or `done_code`, its `change.md` says `archived`, or it is `implemented` or `impl_reviewed` while no roadmap is active; `softure-archive` moves it to `archive/<date>-<id>/` |
| `archive-handoff-missing` | `worktree.cloudState: "action"`: an archived `change.md` whose `roadmap_item` names a row of a live roadmap that is not `done`, `done_code`, dropped or carried, without a `## Roadmap handoff` (§4); the roadmap sync would leave the row as it is and fail on `<main>` after the merge, so the pull request fails first |
| `index-missing-file` | a table row of a `README.md` or `INDEX.md` under `context/` that links a missing file: a markdown link, or a cell that is only a path in a file column (`File`, `Path`, `Document`, `Link`); a path mentioned in a description cell is not a link |
| `state-missing` | `context/state.json` is gone although git history holds it |
| `state-stale` | `context/state.json` does not match the markdown (with `worktree.cloudState: "action"` a note: the roadmap sync writes it on `<main>`) |
| `state-written-on-branch` | `worktree.cloudState: "action"`: the pull request changes `context/state.json` (against the merge commit's first parent in a GitHub Actions `pull_request` run, or `doctor --base <ref>`); the roadmap sync writes it on `<main>` after the merge, so restore the file from the base (§12.1). A pull-request run that cannot read the base tip (a depth-1 checkout of a private repository) fails with the same code: give the checkout `fetch-depth: 2`; never baselined |
| `baseline-stale` | `context/doctor-baseline.json` lists a failure that no longer occurs (remove it), or is unreadable |
| `ci-doctor-trigger` | a workflow's `context-doctor` job does not run on every push to `mainBranch` (no `push` trigger for it, a `paths`/`paths-ignore` filter, an `if:` on the job), so the main branch's head has no check run; never baselined |
| `ci-doctor-checkout-depth` | `worktree.cloudState: "action"`: the `context-doctor` job's `actions/checkout` fetches one commit (no `fetch-depth`, or 1), so a pull-request run cannot read the base tip `state-written-on-branch` measures against; add `with: fetch-depth: 2` (§12.2) |
| `ci-npx-install-scripts` | a note, not a failure: a workflow fetches a pinned `@softure-ai/<pkg>@<version>` with npx but without `--ignore-scripts`, so the install scripts of the dependencies npx resolves run in CI |
| `ci-usage-missing` | a note, not a failure: the project has workflows under `.github/workflows/` but none runs the weekly CI usage report (`softure-skills ci-usage`, §2 CI minutes) |
| `roadmap-ci-estimate-missing` | a note, not a failure: a queued roadmap (not the later one) has no `ci_estimate` in its frontmatter, so the start word comes without its CI minutes and cost (§5.4). Run `npx --no softure-skills ci-estimate --roadmap <path> --write` |
| `roadmap-ci-over-estimate` | only with `--ci-cost` (asks the forge through `gh`; exit 75 when it cannot tell): the active roadmap's merged items used more CI job minutes than its `ci_estimate` range allows, plus `ciUsage.estimateMargin` (default 25%). The weekly `ci-usage` report runs the same check |
| `workflow-shape` | `context/workflow.json` is not a JSON object, or a key the scripts read has the wrong shape: `migrations` must be `null` or `{ "dir", "pattern", "regenerate" }` with a non-empty `dir` (a plain string stops `wt-merge-check` and `wt-status`) |

**Required checks.** `npx --no softure-skills doctor --protection` asks the forge, read-only through `gh`, whether a pull
request can merge into `mainBranch` with a failing check. Every job of a workflow that runs on `pull_request` must be
a required status check (classic branch protection or a ruleset; a matrix job's `<name> (<values>)` checks count), and
nobody may bypass them: classic protection with "include administrators" on, a ruleset with an empty bypass list.
Each gap is `FAIL main-checks-not-required <branch>: <what>` (exit 1); exit 75 when it cannot tell (no forge, or a
token without admin on the repository, which reading classic protection needs). It is not part of the CI run, whose
token cannot read branch protection: `softure-init` runs it and lists each gap as an owner step, and it runs again
whenever a red check reached the main branch through a merge.

**Dependency advisories.** `npx --no softure-skills doctor --audit` runs `npm audit --audit-level=high` in the project and
prints `FAIL dependency-advisory <lockfile>: <package> <severity> (<range>, direct | through …): <title> <url>; fix:
<how>` for every package with a high or critical advisory, whatever the package: a framework or third-party dependency
counts as much as a SOFTURE one (exit 1); `low` and `moderate` are counted, never a failure; exit 75 when it cannot
tell (no npm lockfile, another package manager's lockfile, the registry unreachable). Its answer depends on the
registry, not on the commit, so it is not part of the default run or the `context-doctor` job: the package-update
routine runs it every night and bumps what it finds (§13), and `softure-code-review` grades every finding Critical.

**Mechanical repairs.** `npx --no softure-skills doctor --fix` prints the edits that need no judgement, and the failures
left after them; `--fix --write` applies them, only under `context/`, and a second run changes nothing:

- an archived change's `status` becomes `archived`; the old value is kept as `legacy_status` in its front matter;
- an index row inside `context/archive/` or `context/foundation/archive/` that links a missing file is rewritten to
  the file's current path when git history shows where it moved (rename detection, followed across moves); a file
  deleted on purpose (git shows the deletion, no rename) is marked `(removed in <sha>)` with the deleting commit;
- an unticked Progress item of an archived plan that is struck through or carries a dropped/cancelled/not-applicable
  note is normalised to `- [x] ~~<item>~~ — dropped: <note>`;
- an unticked owner check or pre-release step of an archived roadmap, or an open row, whose text carries a carry
  marker (`→ roadmap-<slug>`, `carried to <roadmap>`) naming a roadmap that exists (queued, archived or the live one)
  is ticked `- [x] <text> — carried to <path>` (a row becomes `carried (to <path>)`); the sweep shows such an entry
  with that roadmap as its evidence. A marker whose roadmap does not exist stays a failure;
- a carried row of a live roadmap whose target item is done or dropped takes the target's outcome (§5.3);
- an item block of a live roadmap whose `- **Status:**` contradicts its at-a-glance row takes the row's status cell.

A row whose move or deletion the history does not show, and a live index, are left alone and named. A shallow clone
works on the commits it holds and names what lies past its edge. Everything else is a judgement case.

**Judgement cases: the sweep.** `npx --no softure-skills doctor --sweep [--json]` (read-only) lists every remaining failure
as one worklist entry per thing to settle (an unticked Progress item, a `## Summary` placeholder, an open row, an open
owner check), with `path`, `line`, the exact `text`, and evidence pointers found in the repository alone: for unticked
Progress items the commits that touched the phase's files after the plan's date (and the SHA the phase's ticked items
cite); for `## Summary` placeholders the merge commit of the item's change (first-parent log, branch name, change ID in
the message); for open rows and owner checks the item's archived change, merge commit, the release that contains it,
and later roadmaps that mention the item. Each entry has a class. `evidence`: the repository settles it. `superseded`:
no direct evidence, but later work made it obsolete (for an owner check or open row of an archived roadmap, a later
roadmap was closed and a release shipped after it, or the same item ID or file area appears in a later archived change;
for a Progress item, a later phase of the same plan is ticked); its evidence names that roadmap, release or change, and
the agent closes it as `obsolete: superseded by <ref>` itself, never forwards it. Post-merge steps that git history
cannot prove (a release after the merge, `close #N`, the Dependabot pull requests) are asked of the forge through `gh`
when it is reachable (a GitHub remote and credentials): a release published on or after the merge date, the state of
each `#N`, the open Dependabot pull requests; when every check holds the entry is `evidence` with those pointers.
`forge`: the same steps when the forge cannot be reached from where the sweep runs (or with `--no-forge`); an agent
checks them with `gh` before anything goes to the owner. `owner`: only for what is still
meaningful today, a decision about future work, a secret, account or connector, or a step outside the repository whose
effect the agent cannot see; the entry says which (`owner_reason`) and what the sweep looked for (`tried`). The
`softure-doctor` skill ("Sweep history to zero") tells an agent how to work it: every entry is settled with its evidence
written into the line, never without; the owner entries are carried to the live roadmap's `## Owner decisions and
checks` or a `cockpit` issue and collected in one short list for the owner; nothing else is left open.

**Baseline: a last resort.** For a project that cannot finish the sweep at once, `doctor --baseline` writes the failures
that remain to `context/doctor-baseline.json` (`{ "note", "created", "entries": [ { "code", "path", "message" } ] }`).
The check then reports those as `baselined` and fails only on a new failure (a code and path not in the file) and on an
entry that was fixed but not removed (`baseline-stale`). The file only shrinks: running `--baseline` again drops the
fixed entries, never adds one (it names them and exits 1), and removes the file once it is empty. State findings and `ci-doctor-trigger` are
never baselined; `--fix` and `--sweep` ignore it. It is the owner's call, recorded in the commit; the recommended path
is the sweep to zero.

A project that has never written `state.json` gets a note, not a failure. **Adopting projects run the doctor in a CI
job named `context-doctor`, on `pull_request` and on `push` to the main branch**, with no paths filter and no
condition, so documentation-only changes are checked too and an outside reader finds the result by that name: the check
run `context-doctor` on the main branch's head says whether
the project's context contract is green (`portfolio --source api` reads it). In GitHub Actions the doctor also leaves
its failure codes on that check run: the first annotation, titled `context-doctor failure codes`, lists every code with
its count (`archived-change-progress (3), state-stale (1)`), one annotation per failure follows (as many as GitHub
keeps), and the job summary holds the same table. The job's log carries the same list as one plain line,
`context-doctor failure codes: archived-change-progress (3), state-stale (1)`: check runs and their annotations need
the Checks permission, which a fine-grained token cannot hold, so on a private repository a least-privilege reader
(Actions: read) finds the job through the Actions API and the codes in its log. Keep the job name, whatever the rest of
the workflow looks like. **The push trigger is what puts the check run on the main branch's head:** a job that runs on
`pull_request` only checks every change, yet the main branch never gets a `context-doctor` check run, and
`portfolio --source api` (or any outside reader) finds no doctor result. A merge commit is a new head; only a run on
that push answers for it. The installer prints the workflow below until a workflow under `.github/workflows/` runs the
doctor, asks to rename the job while the job that runs it has another name, and prints the `on:` block while the
`context-doctor` job has no `push` trigger for `mainBranch`, a `paths`/`paths-ignore` filter or an `if:`. The doctor
fails on the same with `ci-doctor-trigger` (never baselined). The checkout fetches two commits (`fetch-depth: 2`): in a
pull-request run HEAD is GitHub's merge commit, and `state-written-on-branch` diffs it against its first parent, the
base tip, without a fetch or credentials (with `cloudState: "action"` a depth-1 checkout is `ci-doctor-checkout-depth`):

```yaml
name: context-doctor

on:
  pull_request:
  push:
    branches: [main]  # your mainBranch (context/workflow.json)

jobs:
  context-doctor:  # keep this name: readers look for the check run "context-doctor"
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          fetch-depth: 2  # the merge commit and its base tip: state-written-on-branch reads the pull request's diff
      - run: npx --yes --ignore-scripts --package @softure-ai/skills@<version> softure-skills doctor
```

`--ignore-scripts` keeps the install scripts of the dependencies npx resolves out of CI, here and in the
`roadmap-sync` workflow (whose token can push to `<main>`); a guard such as `findUnpinnedNpx` of
`@softure-ai/deploy/testing` passes both files as the installer prints them. The doctor notes a pinned npx fetch of
`@softure-ai/…` without the flag as `ci-npx-install-scripts`.

`softure-archive` and `softure-roadmap --close` run the doctor before their commit and fix what they own.

Actions are pinned to a full commit SHA with the release tag as a comment, in this job, in the `roadmap-sync`
workflow the installer prints (it holds a token that can push to `mainBranch`) and, as a rule, in the project's own
workflows: a tag can be moved, a commit cannot. The package-update routine keeps the pins current.

### 12.3 Portfolio: many projects at once

`softure-skills portfolio` reads the state of several projects and writes nothing anywhere (a remote is read
through a shallow, sparse clone into a temporary folder; a local checkout at `origin/<mainBranch>` without a fetch).
It is usually run outside any one project, so it is always started from the scoped package, pinned to a version
(`npx` with only the bin name, outside a project that has the package installed, would fetch an unscoped
package of that name from the registry, which anyone could publish):

```bash
P="npx --yes --ignore-scripts --package @softure-ai/skills@<version> softure-skills"
$P portfolio acme/shop ~/code/api      # or list them in ~/.config/softure/portfolio.json
$P portfolio --owner                   # only the owner queue, oldest first
$P portfolio --json                    # the same data for another tool
```

Inside an adopting project the docs write `npx --no softure-skills …`: `--no` makes `npx` fail when the package is
not installed (run `npm ci` first) instead of fetching anything from the registry.

The config file lives outside every project (`--config <file>`, `$SOFTURE_PORTFOLIO`, default
`~/.config/softure/portfolio.json`): `{ "projects": [ { "name": "shop", "repo": "acme/shop", "branch": "main" } ] }`,
where `repo` is `owner/name`, a git URL or a local path. One row per project:
`project | active roadmap X/N | queued | open changes | owner queue | last release | doctor`. The doctor runs on the
same tree; a project without `state.json` yet gets one built in memory (marked `*`). `--source api` reads only
`state.json` through `gh api` and runs no doctor; its doctor column is the `context-doctor` check run on the main
branch's head (`ok`, `failing` with the doctor's failure codes from that run's annotations, `pending`, or `missing` when
the project has no job by that name). When the checks API answers 403 (a fine-grained token), it reads the
`context-doctor` job of the head's workflow runs through the Actions API instead, and the codes from the job's log. **Last release comes from the forge** when it can: the latest GitHub
release through `gh api` (both modes, for a GitHub repository; a local checkout counts when its `origin` is on GitHub),
else the highest `v*` tag (git mode), else `state.json` → `last_release`, which only records what a closed roadmap
wrote and is shown labelled: `v1.4.0 (roadmap, 2026-10-02)`. `--json` gives `last_release`, `last_release_date` and
`last_release_source` (`release`, `tag` or `roadmap`). **Release drift:** when the forge's release is dated on or after
the day the main roadmap's rows started `waiting: release` (`release_pending.since`; the `word` entry of a state.json
before schema version 5) and they still wait, the
last-release cell adds `drift: <IDs> wait for a release since <date>` and `--json` sets `release_drift` (`release`,
`release_date`, `items`, `waiting_since`, `settle`): nobody ran `wt-roadmap.py released <tag>` after the deploy
(§5.2). A version only a roadmap recorded never counts as drift.

### 12.4 Rolling out the doctor to an existing project

A project that adopted the package before the doctor existed usually fails on history: archived changes with old
status values, archive indexes that link moved files, unticked Progress items and owner checks in roadmaps closed
long ago. The history is put right, not hidden. One pass per repository, in this order:

0. **Name the project once.** Set `project` in `context/workflow.json` (the name the project calls itself), or let
   `npx --no softure-skills state` pin the repository name there, and commit it. Without it `state.json` → `project`
   depends on how each checkout was cloned (§12.1).

1. **Mechanical fixes.** Update the package, then `npx --no softure-skills doctor --fix` (review the printed edits) and
   `npx --no softure-skills doctor --fix --write`. Commit: `docs(context): mechanical history fixes (doctor --fix)`.
2. **The sweep, worked by an agent.** `npx --no softure-skills doctor --sweep --json`, settled entry by entry as the
   `softure-doctor` skill describes ("Sweep history to zero"): every tick, SHA, status and obsolete mark carries its
   evidence (commit, release, file), never without. Regenerate the state, re-run the doctor until it exits 0, and land it
   as one change: `docs(context): settle history to zero`.
3. **The owner's list.** What only the owner can settle (a decision about future work, a secret, account or connector,
   a step outside the repository that nothing shows done) was carried to the live roadmap's `## Owner decisions and checks` or a `cockpit` issue; the
   agent's report lists it once, short: `ID | what the owner decides or does | where it lives now`. Nothing else
   waits, so `portfolio --owner` shows only these and the live roadmaps' entries.
4. **The CI job at zero.** Once `npx --no softure-skills doctor` exits 0 on the main branch, add the `context-doctor` job
   (§12.2), or rename the job that already runs the doctor to `context-doctor`. Its workflow runs on `pull_request`
   and on `push` to the main branch, with no paths filter, and the job has no condition:

   ```yaml
   on:
     pull_request:
     push:
       branches: [main]  # your mainBranch
   ```

   After the first merge, check that the main branch's head has a `context-doctor` check run
   (`gh api repos/<owner>/<repo>/commits/<mainBranch>/check-runs?check_name=context-doctor`). From then on every new
   drift is red where it happens, and an outside reader sees the result.

A project that cannot finish step 2 in one change may, on the owner's word, use `doctor --baseline` (§12.2) and add the
`context-doctor` job with it; the baseline only shrinks, and the sweep continues until the file is gone.

## 13. Routines

A routine is a scheduled session that keeps a project healthy without the owner. Its steps ship in this package under
`routines/` (one file per routine, written for the session that runs it); the project's scheduled task holds only a
short pointer prompt, so a routine follows the installed `@softure-ai/skills` version and is never re-created to pick
up a fix. `routines/README.md` lists the routines, the prompt that sets one up, and the standard every routine follows:

- **a fresh session on every fire** for every routine, never one persistent session: a persistent session re-reads its whole history on
  every run, gets more expensive each night and carries stale beliefs. The one difference is the COCKPIT command:
  its task is bound to the session of the chat that sets it up, because only a bound task can be fired over the
  API, and each fire still starts its own fresh project thread (§8.6);
- **never release, tag, publish or deploy**, without conditions: a dependency bump rides the next release the owner
  orders (§8, Releases);
- **state in the repository**, not in memory (`routines.*` in `workflow.json`, §2);
- **one pull request at most per run**, merged on green through the project's merge path;
- **a report on every run**, quiet ones included, in `chatLanguage`, as the run's last message; no artifacts;
- **one routine per purpose per project**; a routine never disables, edits or deletes itself.

| Routine | File | Schedule |
| --- | --- | --- |
| Package updates | `routines/package-updates.md` | nightly, 03:00 in `timezone` |
| Roadmap heartbeat | `routines/roadmap-heartbeat.md` | `autonomy.reports.every`, only while an autonomous run works |
| COCKPIT command | `routines/cockpit-command.md` | no schedule: an API trigger COCKPIT fires; each fire starts a fresh project thread for one issue (§8.6) |

## 14. Infrastructure and deploy work

Binding in both modes (§8), for every session that writes or changes a host inventory, a deploy config, an edge or
Access setting, or tells the owner what to run on a server. The deploy tools have their own checks; these rules apply
whatever the tools do, because a wrong server step costs more than a wrong line of code: it changes a machine other
apps may depend on, and the owner has to undo it.

1. **Survey before you write.** Before writing or changing an inventory, a deploy config or any server step, run a
   read-only survey of the target and record what it found in the change's `research.md` (`## Infrastructure survey`,
   with the commands and their output). Use `softure-host survey` once the installed `@softure-ai/host` has it; until
   then, this fixed list of read-only commands, over the owner's SSH access or by asking the owner to run them and
   paste the output:

   ```sh
   id; getent passwd | awk -F: '$3 >= 1000 {print $1}'          # users
   sudo -l -U <deploy-user>; ls /etc/sudoers.d/                   # sudo rights
   sudo sshd -T | grep -Ei '^(allowusers|allowgroups|permitrootlogin|passwordauthentication)'
   docker network ls; docker ps --format '{{.Names}}\t{{.Image}}\t{{.Ports}}'
   docker inspect --format '{{.Name}} {{json .Config.Labels}}' $(docker ps -q)   # edge containers and their labels
   ls -la /srv/; ls /srv/*/                                       # apps already on the server
   sudo ufw status verbose || sudo nft list ruleset               # firewall
   ```

   Never assume a server is empty, and never guess a name the survey can read (the deploy user, the edge's network,
   its certificate resolver, its compose project).
2. **A shared server is someone else's too.** When the survey shows other apps on the server: `edge.manage: false`
   (the existing edge stays as it is), never run `softure-host server` on it, a dedicated deploy user without sudo,
   and no change to sshd, Traefik or the firewall beyond a drop-in file the tool's README documents. Read how the
   apps already there are set up (sshd `AllowUsers`, sudo rights, the edge and its compose project) before proposing
   any change to what they share.
3. **Only verified commands.** Every command given to the owner is copied from the README of the pinned package
   version (`node_modules/@softure-ai/<pkg>/README.md` at the version in the lockfile), never from memory. Outside an
   app's checkout it uses the scoped, pinned form `npx --yes --ignore-scripts --package @softure-ai/<pkg>@<version> <bin> …`; a bare
   `npx <bin>` resolves to no package there. The agent ran it itself with `--check` (or `--help` where there is no
   check mode) wherever it can reach the target, and says when it could not.
4. **`--check` before every real run.** Every step that changes a server runs with `--check` first; its output is
   read, and the real run follows only a clean check. A check that reports a change nobody expected stops the step.
5. **Verify and Access follow the public paths.** The post-deploy verify checks only paths that answer without a login.
   Every public path (health, OAuth callbacks, MCP, unsubscribe, webhooks) is in the Access bypass list. A plan that
   adds or moves a public route updates both in the same change; `softure-plan-review` flags one that does not.
6. **One list for the owner.** The owner's steps for a deploy are given once, complete and in order, each with the
   exact command and its expected output, after the agent checked everything it can itself. A correction replaces the
   whole list (marked as replacing the previous one); it is never a new message that patches one step.
7. **A failed infrastructure step stops the chain.** Report what changed on the server before anything else, from the
   tool's output and a fresh survey. Never retry a real run that changed something without understanding why it
   failed; never continue to the next step on a server in an unknown state.

`softure-research` treats the survey as a required input for such a change (§14 rule 1), and `softure-plan-review`
reviews the plan with the **Infrastructure and deploy** lens (rules 3 to 5). The deploy onboarding checklist in the
`@softure-ai/host` README links back to this section (SOFTURE/AI#1432).
