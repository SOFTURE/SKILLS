---
name: softure-doctor
description: >
  Check a project's context/ contract and keep its machine-readable state current: regenerate
  context/state.json (active roadmap, queued roadmaps, open changes, and one owner_queue of
  everything live that waits for the owner) and fail on drift: a roadmap left after its archive, archived
  changes that are not stamped or have unticked Automated items, Summary placeholders instead of
  merge SHAs, archived roadmaps with open rows, queued roadmaps that are fully done, backlog folders
  without their roadmap, index rows pointing at missing files, and a missing or stale state.json.
  Repairs history: --fix for the mechanical shapes, --sweep for a worklist with evidence that an
  agent settles to zero. Use in CI, before an archive or roadmap commit, or when the user says
  "check the context", "run the doctor", "what waits for me", "refresh the state", "clean up the
  history", "sweep the doctor to zero".
argument-hint: "[doctor [--fix [--write] | --sweep | --baseline | --protection | --audit | --ci-cost] | state write|print|check] [--root <dir>] [--json] [--staged] [--base <ref>]"
allowed-tools:
  - Read
  - Bash
---

# softure-doctor: the context/ contract as a check

Contract: `WORKFLOW.md` §12 (state.json and the doctor), §5 (roadmap), §5.1 (queued roadmaps and the
backlog), §5.2 (closing a roadmap), §6 (Progress). Two scripts next to this file (`<S>` below):

| Command | Does |
|---|---|
| `python3 <S>/doctor.py [--json]` | every check; exit 1 on a failure. Same as `npx --no softure-skills doctor` |
| `python3 <S>/doctor.py --base <ref>` | also the branch check against where the branch left `<ref>` (`state-written-on-branch`, `cloudState: "action"` only); a GitHub Actions `pull_request` run checks against the merge commit's first parent (the base tip) without the flag, and fails when its checkout cannot read it |
| `python3 <S>/doctor.py --fix [--write]` | the mechanical repairs of history, printed edit by edit; a dry run unless `--write` |
| `python3 <S>/doctor.py --sweep [--json]` | every remaining failure as a worklist entry with evidence pointers; read-only |
| `python3 <S>/doctor.py --baseline` | last resort only: accept today's failures in `context/doctor-baseline.json`; it only shrinks |
| `python3 <S>/doctor.py --protection [--json]` | asks the forge (`gh`, read-only) whether the main branch requires every pull-request CI job before a merge, administrators included (`FAIL main-checks-not-required` per gap); exit 75 when it cannot tell. Same as `npx --no softure-skills doctor --protection` |
| `python3 <S>/doctor.py --ci-cost` | asks the forge (`gh`, read-only) how many CI job minutes the active roadmap's merged items used, against its `ci_estimate` (`FAIL roadmap-ci-over-estimate`); exit 75 when it cannot tell (no forge, no estimate). Same as `npx --no softure-skills doctor --ci-cost`; `ci_estimate.py` also estimates a roadmap (`--write`) and measures one (`--actual --write`, WORKFLOW §5.4) |
| `python3 <S>/ci_usage.py [--issue] [--json]` | the weekly CI usage report (WORKFLOW §2, CI minutes): minutes, runners, estimated cost, top consumers with likely causes, the active roadmap against its estimate; exit 1 above the `ciUsage` threshold. Same as `npx --no softure-skills ci-usage` |
| `python3 <S>/doctor.py --audit [--json]` | asks the registry (`npm audit --audit-level=high`) for high or critical advisories in any dependency, not only `@softure-ai/*` (`FAIL dependency-advisory <lockfile>: <package> <severity> …; fix: <how>` per package); exit 75 when it cannot tell (no npm lockfile, the registry unreachable). Same as `npx --no softure-skills doctor --audit` |
| `python3 <S>/context_state.py write` | regenerate `context/state.json` from the working tree |
| `python3 <S>/context_state.py write --staged` | regenerate it from what is staged, and stage it (use right before a commit); with `worktree.cloudState: "action"` it writes nothing and says so (the roadmap-sync workflow writes the file on the main branch) |
| `python3 <S>/context_state.py print` / `check` | show it / exit 1 when it is missing or stale |

`<S>` is `.claude/skills/softure-doctor/scripts` in an installed project.

## When it runs

- **CI of every adopting project**, documentation-only changes included: `npx --yes --ignore-scripts --package @softure-ai/skills@<version> softure-skills doctor` in a job
  named `context-doctor`, on `pull_request` and on `push` to the main branch, with no paths filter and no condition
  (the installer prints the workflow; WORKFLOW §12.2). The doctor fails with `ci-doctor-trigger` when that job misses
  pushes to `mainBranch` (no `push` trigger for it, a `paths`/`paths-ignore` filter, an `if:`): fix the workflow's
  `on:` block and drop the condition, never baseline it.
  Keep the name: outside readers look for that check run on the main branch's head; in GitHub Actions the doctor
  writes its failure codes there as annotations (the first, `context-doctor failure codes`, lists them all), as
  one plain line of the job's log (for readers with Actions: read only) and as the job summary. A project with history adds it after the rollout (WORKFLOW §12.4):
  `--fix --write`, the sweep to zero, the owner's short list, then the CI job. Drift happens in the documents, so a CI that skips doc-only
  changes misses it.
- **`softure-init`**, and whenever a red check reached the main branch through a merge: `doctor --protection`.
  It is not part of the CI run (a CI token cannot read branch protection); a gap goes to the owner, who turns on
  the required checks (classic protection with "include administrators", or a ruleset with an empty bypass list).
- **The package-update routine and `softure-code-review`:** `doctor --audit`. Every high or critical advisory is
  bumped (the routine) or a Critical finding (the review). It is not part of the default run or the
  `context-doctor` job: its answer depends on the registry, not on the commit. A project that wants it in CI adds a
  job of its own (`npx --yes --ignore-scripts --package @softure-ai/skills@<version> softure-skills doctor --audit`).
- **`softure-archive`** (on the main branch) and **`softure-roadmap`** (record, `--queue`, `--promote`,
  `--close`): `context_state.py write --staged` right before the commit, then `doctor.py`; each fixes
  what it owns and names the rest in its report. With `cloudState: "action"` the first writes nothing, so the
  branch carries only the markdown; `doctor.py --base <main>` confirms the branch left `context/state.json` alone.
- **`wt-roadmap.py`** writes `context/state.json` itself in every mode, in the same commit as `roadmap.md`.

## Reading the result

Each problem is one line `FAIL <code> <path>: <what>`. Fix the file it names, never the check:

| Code | Fix |
|---|---|
| `roadmap-archived-not-removed` | the close moved a copy and left `roadmap.md`: remove it (promote the next one only on the owner's word) |
| `roadmap-status-mismatch` | set `status` to match the rows (`done` only when every row is closed; `waiting` belongs to queued roadmaps) |
| `archived-change-status` | stamp the archived `change.md` `status: archived` (and `archived_at`) |
| `archived-change-progress` | the change was archived with open Automated items: tick them with their SHA when the work is on the main branch, or mark them `~~dropped~~ — dropped: <reason>`. An item struck through or carrying a dropped/cancelled/not-applicable note is already dropped and never counts (`--fix` normalises it) |
| `archived-roadmap-open-items` | rows of an archived roadmap end `done`, `done_code`, dropped or carried (with where they went) |
| `archived-roadmap-open-checks` | an archived roadmap still holds unticked owner entries: tick each with its evidence (`— done: <sha / release / path>`), as obsolete (`— obsolete: <reason>`), or carry it to a live roadmap or a `cockpit` issue and tick it with where it went |
| `archived-roadmap-summary` | put the merge SHA (`git log --merges --grep "<change-id>"`) into the row's merge cell. Only the item table (the one with a merge column) is read; a SHA, a release tag (where the roadmap records a release instead of a merge), `carried`, `dropped` and `— <reason>` pass |
| `queued-roadmap-done` | archive the finished queued roadmap to `foundation/archive/` |
| `carried-target-settled` | a carried row of a live roadmap (`carried (to <roadmap> <ID>, #N)`) whose target is done or dropped is mechanical (`--fix` writes `done (in <roadmap> <ID>, #N)` or `dropped (target <roadmap> <ID> dropped, #N)`); a target no roadmap holds: point the row at the item that took the work, or mark it dropped with the reason |
| `queued-roadmap-empty` | a queued roadmap with no row and no open owner entry: every item left it (usually `roadmap-later.md` after the owner raised its last item). Mechanical: `--fix` removes it, and its `backlog/roadmap-<slug>/` folder when that holds no entry; the archives keep the history. A re-created later roadmap continues its prefix after the highest ID in the archives (WORKFLOW §5.1, §8.6) |
| `queued-roadmap-settled-entry` | a ticked owner entry left in a queued roadmap. One with an `origin:` (carried from a closed roadmap) is mechanical: `--fix` appends its outcome to the archived line it came from (`— carried to … — done: #N`) and removes the entry; one whose archived line is not found, or a ticked entry without an origin in `roadmap-later.md`, is settled by hand: write the outcome where it came from, then remove the entry (WORKFLOW §8.6) |
| `carried-target-unknown` | a carried row of a live roadmap that names no item the tool can follow (no ID, or a roadmap that does not hold the row's ID): write `carried (to <roadmap> <ID>, #N)`, or `dropped (<reason>)` if nothing took the work |
| `roadmap-item-shape` | a live roadmap (`roadmap.md` or a queued one) apps cannot read: give every `### <ID>: <title>` block its at-a-glance row, keep row statuses in the vocabulary (§5), give each block a title. A block `Status` that contradicts its row is mechanical (`--fix` copies the row's status) |
| `owner-step-duplicate` | open owner steps of a live roadmap ask the same action, one entry per item. One owner action settles them all, so it is one entry listing the items: `- [ ] owner step: <action> (**XX-1**, **XX-2**)` (an `owner step (after release):` merges only with its like). Mechanical: `--fix` merges them, keeping the first entry's place and sub-items (WORKFLOW §12.1) |
| `backlog-without-roadmap` | move live entries to a queued roadmap, then remove the folder |
| `change-id-reused` | give the open change a unique id: rename its folder, its `change_id` and its roadmap row |
| `change-outside-active-roadmap` | a folder in `context/changes/` belongs to a queued roadmap (its row, its `roadmap:` or its `roadmap_item`) or names an item no live roadmap holds. A queued roadmap's change waits in `context/backlog/roadmap-<slug>/<id>/change.md` with `status: backlog` until the roadmap is promoted: `git mv` the folder there (the finding names the path). An item no live roadmap holds: archive the change when its work is done, or record it in a live roadmap |
| `change-not-archived` | a finished change still sits in `context/changes/`: its active-roadmap item is `done` or `done_code`, its `change.md` says `archived`, or it is `implemented` / `impl_reviewed` while no roadmap is active. Archive it with `softure-archive <change-id>` (a dashboard shows the project as stalled until then) |
| `archive-handoff-missing` | `cloudState: "action"` only: the archived change.md of a row that is not settled yet has no `## Roadmap handoff`, so the roadmap-sync workflow would fail after the merge. Add the section (WORKFLOW §4, `softure-archive --handoff`) in the same pull request |
| `archive-handoff-status` | `cloudState: "action"` only: the `## Roadmap handoff` of such an archived change.md gives a `Status:` other than `done`, a bare `done_code` or `done_code (waiting: <what>)`. `wt-roadmap.py done` and the roadmap-sync refuse it (it is never read as `done`). Fix the line in the same pull request |
| `index-missing-file` | a real link (a markdown link, or a cell that is only a path in a file column) points at a missing file: fix or drop the row; a path mentioned in a description cell never fails |
| `state-missing` / `state-stale` | `context_state.py write`, commit `context/state.json` (with `cloudState: "action"` `state-stale` is a note on a branch: leave the file, the roadmap-sync workflow writes it after the merge) |
| `state-written-on-branch` | `cloudState: "action"` only: the pull request changes `context/state.json`, which only the roadmap-sync workflow writes (on the main branch, after the merge). Restore it from the base (`git checkout origin/<main> -- context/state.json`) and commit; never baseline it. "cannot tell what this pull request changed" means the CI checkout lacks the base tip: give the `context-doctor` checkout `fetch-depth: 2` |
| `baseline-stale` | a baselined failure is fixed: `doctor.py --baseline` rewrites the file without it (commit it) |
| `ci-doctor-trigger` | the workflow's `context-doctor` job misses pushes to `mainBranch`: give its `on:` `pull_request` and `push` with `branches: [<mainBranch>]`, drop any `paths`/`paths-ignore` filter and the job's `if:` (never baselined) |
| `ci-doctor-checkout-depth` | `cloudState: "action"` only: the `context-doctor` job's `actions/checkout` fetches one commit; add `with: fetch-depth: 2` so a pull-request run can read the base tip |
| `workflow-shape` | a `workflow.json` key has the wrong shape: write `migrations` as `null` or `{ "dir": "<folder>", "pattern": "<regex>", "regenerate": "<script>" }` (a plain `"supabase/migrations"` becomes `{ "dir": "supabase/migrations" }`) |
| `owner-entry-incomplete` | a note, not a failure: an open owner entry without a title, `why`, `steps` or `answers` (WORKFLOW §12.1.1), so an aggregator can only show it as a paragraph. `--sweep` lists each one under `incomplete`; complete them as below ("Complete the owner entries") |
| `owner-entry-before-item` | a note, not a failure (autonomous mode only): an open owner entry names roadmap items that are not merged yet, so `state.json` lists it under `owner_queue_pending` (WORKFLOW §12.1). If the run can do the check after the deploy, move it into the item's done-when or plan and drop the entry; keep only a paid call, a secret or account, or a reserved taste call. An `owner step (after release):` is never noted: it waits for the release by design. Never hand-write a release entry: the `done_code` rows are status (`release_pending`) |
| `ci-npx-install-scripts` | a note, not a failure: a workflow fetches a pinned `@softure-ai/<pkg>@<version>` with npx but without `--ignore-scripts`, so the install scripts of the dependencies npx resolves run in CI. Write `npx --yes --ignore-scripts --package …`, the form the installer prints |
| `ci-usage-missing` | a note, not a failure: the project has workflows under `.github/workflows/` but none runs the weekly CI usage report (`softure-skills ci-usage`, §2 CI minutes). Add the `ci-usage` workflow the installer prints |
| `roadmap-ci-estimate-missing` | a note, not a failure: a queued roadmap (not the later one) has no `ci_estimate` in its frontmatter, so the start word comes without its CI minutes and cost (§5.4). Run `npx --no softure-skills ci-estimate --roadmap <path> --write` |
| `roadmap-ci-over-estimate` | only with `--ci-cost` (asks the forge through `gh`; exit 75 when it cannot tell): the active roadmap's merged items used more CI job minutes than its `ci_estimate` range allows, plus `ciUsage.estimateMargin` (default 25%). The weekly `ci-usage` report runs the same check |
| `owner-entry-put-off` | a note, not a failure: an open `## Owner decisions and checks` entry that still carries `(later: #N)` (the settle shape before 0.37.0). Move the item to `roadmaps/roadmap-later.md` under a new ID and tick the entry `— later: #N → <new ID>` (WORKFLOW §8.6) |

## Mechanical repairs: `--fix`

`doctor.py --fix` prints every edit it would make and the failures left after them; `--fix --write`
applies them. It writes only under `context/`, and a second run changes nothing. These shapes are
mechanical:

- `archived-change-status`: the archived `change.md` gets `status: archived`, and the old value is kept
  as `legacy_status` in its front matter (`implemented`, `done`, `impl_reviewed`, … stay readable);
- `index-missing-file` in an index inside an archive folder: the link is rewritten to the file's current
  path when git history shows where it moved (renames followed across several moves); a file deleted on
  purpose (git shows the deletion, no rename) is marked `(removed in <sha>)` with the deleting commit;
- a dropped Progress item of an archived plan (unticked, but struck through or carrying an explicit
  dropped/cancelled/not-applicable note) is normalised to `- [x] ~~<item>~~ — dropped: <note>`;
- a carried entry of an archived roadmap: an unticked owner check or pre-release step, or an open row, whose
  text carries a carry marker (`→ roadmap-<slug>`, `carried to <roadmap>`) naming a roadmap that exists
  (queued, archived or the live one) is ticked `- [x] <text> — carried to <path>` (a row becomes
  `carried (to <path>)`). A marker whose roadmap does not exist is left alone and named: it stays a failure.
- a carried row of a live roadmap that names its target item (`carried (to roadmap.md XX-1, #N)`) whose target is
  `done` becomes `done (in roadmap.md XX-1, #N)`, one whose target was dropped becomes `dropped (target roadmap.md
  XX-1 dropped, #N)`, its item block too. The target is looked up in the roadmap the row names, then in the archived
  ones (a closed roadmap moved there), following a target that was carried on. A target that still waits stays
  carried; one no roadmap holds is left alone and named (`carried-target-settled`). Rows in a legacy form
  (`carried (XX-1, done <date>)`, `moved to XX-1`, `-> XX-1`, a bare ID) are followed and settled the same way; a
  carried row that names no item it can follow is left alone and the skip says what to write
  (`carried-target-unknown`).
- a settled owner entry of a queued roadmap carried from a closed one (`- origin:` or a `(carried over from …)`
  tail): its outcome is appended to the archived line ticked `— carried to <that roadmap>` and the entry, with its
  fields, is removed. An entry whose archived line is not found is left alone and named
  (`queued-roadmap-settled-entry`).
- open owner steps of a live roadmap that ask the same action (the same text, compared without case, spacing and a
  closing period, and the same `(after release)` marker) become one entry listing the items, `- [ ] owner step:
  <action> (**XX-1**, **XX-2**)`, in the first one's place with its sub-items; a one-line entry keeps every cited
  archive file (`owner-step-duplicate`);
- an item block of a live roadmap whose `- **Status:**` contradicts its at-a-glance row takes the row's status cell
  (the row is what scripts write; the block mirrors it).

It skips, and names, every row it cannot settle from history (a live index, a target whose move or
deletion the history does not show). A shallow clone works on the commits it holds and names what lies
past its edge (`git fetch --deepen <n>` reaches further). Those and every other failure are judgement cases.

## Sweep history to zero

`doctor.py --sweep --json` lists every failure left after `--fix` as one entry per thing to settle:
`code`, `path`, `line` and the exact `text` of the line, `evidence` (pointers of kind `commit`,
`release` or `file`, each with a note), `settle` (what to do), and a `class`:

| Class | Means | Who settles it |
|---|---|---|
| `evidence` | the repository holds proof (below) | the agent, with that proof |
| `superseded` | no direct proof, but later work made it obsolete: for an owner check or open row of an archived roadmap, a later roadmap was closed and a release shipped after it, or the same item ID or file area appears in a later archived change; for a Progress item, a later phase of the same plan is ticked. Its `evidence` names the roadmap, release or change | the agent, as obsolete; never forwarded |
| `owner` (`owner: true`) | still meaningful today and only the owner can settle it: a decision about future work (`owner_reason: decision`), a secret, account or connector (`secret`), a step outside the repository whose effect the agent cannot see (`outside`), or nothing found at all (`unsettled`). `tried` says what the sweep looked for | the owner |

The evidence it looks for:

| Code | Evidence |
|---|---|
| `archived-change-progress` | the SHA ticked items of the same phase cite; commits that touched the phase's files after the plan's date; the change's merge commit |
| `archived-roadmap-summary` | the merge (or squash) commit of the item's change on the main line; the last SHA of its archived plan |
| `archived-roadmap-open-items` | the item's archived change folder, its merge commit, the release that contains it, later roadmaps that mention it |
| `archived-roadmap-open-checks` | the same for the item the check names, plus the first release after the close (for pre-release steps) |
| carried entries | a check or row with a carry marker whose roadmap exists: that roadmap (`--fix --write` ticks it) |
| post-merge steps | a release after the merge, `close #N`, the Dependabot pull requests: asked of the forge through `gh` (the first release published on or after the merge date, the state of `#N`, open Dependabot pull requests); class `forge` when the forge cannot be reached (`--no-forge` skips it) |
| anything else | the file to fix (`index-missing-file`: where git history says the file went, or that it never existed) |

Work the list in one change per repository (`docs(context): settle history to zero`):

1. `doctor.py --fix --write` first, and commit it, so the sweep holds only judgement cases.
2. For every entry, open its evidence (`git show <sha>`, the file, the release notes) and decide what
   it proves. **Settle with evidence, never without:** write the proof into the line itself.
   - Progress item: `- [x] <text> — <sha>` when that commit did it; `- [x] ~~<text>~~ — dropped: <reason>`
     when the evidence shows it was never done and is no longer wanted.
   - Summary placeholder: the merge SHA in the `Merge` cell (a release tag, `carried`, `dropped` or
     `— <reason>` where there is no merge).
   - Open row: `done` (it shipped), `carried (to <path>)` (a later roadmap took it), `dropped (<reason>)`.
   - Open check: `- [x] <text> — done: <sha | release | path>`, `- [x] <text> — obsolete: <reason, with
     the evidence that made it obsolete>`, or carried (below).
   - `superseded` entry: close it yourself as obsolete, with its evidence: `- [x] <text> — obsolete:
     superseded by <release / roadmap / change>` (a row: `dropped (obsolete: superseded by <ref>)`).
     Never forward it to the owner: a screenshot review of a page rebuilt since, or "after the release,
     re-run X" for a release long gone, has no answer the owner could give.
3. **`forge` entries are yours, not the owner's.** Check each with `gh` before anything goes to the owner:
   `gh release list` (a release published after the merge), `gh issue view <N>` / `gh pr view <N>`,
   `gh pr list --author app/dependabot`. Tick it with what the forge shows (`— done: v1.5.0`,
   `— done: #12 closed`); only a step the forge shows not done, and only the owner can do, goes on.
4. **Only true owner items stay open, in one place.** An entry is the owner's when the evidence does
   not settle it, nothing later superseded it, and only the owner can: a decision about future work
   that is still open, a secret, account or connector, or a step outside the repository (a production
   setting, a real device) whose effect the agent cannot see. Before forwarding an `unsettled` entry,
   try what its `tried` lines did not, and say in the report what you tried. Carry it to the
   live roadmap's `## Owner decisions and checks` (or a `cockpit` issue, WORKFLOW §8.6) and tick
   the archived line `— carried to <path | #N>`. Never carry a check whose work the evidence shows done,
   and never tick a decision on the owner's behalf.
5. Regenerate the state (`context_state.py write`) and re-run `doctor.py` until it exits 0. Commit.
6. Report: failures per code before and after, and **one short list for the owner**: `ID | what the
   owner decides or does | where it lives now`. Nothing else is left open.

An entry the agent cannot settle and that is not the owner's (the evidence is ambiguous) is named in
the report with its evidence, not ticked.

## Complete the owner entries

`doctor.py --sweep --json` also returns `incomplete`: one entry per open owner entry the doctor notes as
`owner-entry-incomplete`, with `path`, `line`, `text` and `subject` (what it lacks). It never changes the
exit code. For each one, write the missing sub-items **under the existing line**, prose in `chatLanguage`
(context/workflow.json; default `language`), commands, paths, names and code verbatim (WORKFLOW §12.1.1):

```markdown
- [ ] **SR-4**: owner step: add the provider api key to the deploy settings (secret only the owner has). archive/…
  - title: Add the provider API key to the deploy settings
  - why: Without the key, search does not start after the deploy.
  - steps:
    1. Create the key in the provider's dashboard.
    2. Add it as `SEARCH_PROVIDER_KEY` in the `production` environment.
  - done: the project checks search in production and closes SR-4.
  - no: search stays off; SR-4 is dropped.
  - later: SR-4 moves to the later roadmap.
  - refs: `docs/deployment.md` (Secrets)
```

- **Never re-word or move the line itself**: `text` is that line, so the entry keeps its `id` and an aggregator
  does not show it as changed (WORKFLOW §8.6). The title goes into `- title:`, at most 80 characters, never a
  label such as `Owner step`.
- `steps`: split the line's chained actions into a numbered list, one action each. `why`: what it unblocks and what
  waits without it, from the item block, the change folder or the docs it cites. `done` / `no` / `later`: what that
  answer starts for this entry (a no drops or declines the item, a later moves it to `roadmaps/roadmap-later.md`,
  §8.6). `refs`: the docs the line cites in parentheses.
- An entry in `context/workflow.json` (`routines.packageUpdates`) gets `title`, `why`, `steps` (strings), `answers`
  (`done`, `no`, `later`) and `refs` (`{label, path}`) keys.
- Only what the repository shows: a reason or an outcome you cannot find stays out, and the report names it.

Then `context_state.py write --staged` (with `cloudState: "action"` it writes nothing: the roadmap-sync workflow
regenerates the state after the merge), `doctor.py --sweep` until `incomplete` is empty, one commit
(`docs(context): complete the owner entries`).

## Baseline: the last resort

`doctor.py --baseline` writes the failures that remain to `context/doctor-baseline.json`. The check
then reports them as `baselined` and fails only on a new failure and on a baseline entry that was
fixed but not removed (`baseline-stale`). It only shrinks: run again, it drops the fixed entries,
refuses to add new ones (exit 1, it names them) and removes the file once it is empty. State findings
are never baselined, and `--fix` and `--sweep` ignore the baseline.

Use it only when the owner decides a project cannot finish the sweep in one change; never to get a red
CI green, and never on your own initiative. Record why in the commit. The sweep to zero is the path.

A project that has never written `context/state.json` gets a `note`, not a failure, until the first
script run creates it.

## Rules

- `context/state.json` is written by scripts only. Never edit it by hand; regenerate it.
- Never tick, fill or close anything in the sweep without the evidence written into the line.
- The doctor never edits anything, except `--fix --write`, which is run on purpose and edits only the
  mechanical shapes above. A skill that runs it fixes only the files it owns in that run.
- `open_changes`, `updated_at` and owner-queue entries from open changes are refreshed on every write
  and never make the file stale, so a change branch that edits its own `change.md` keeps a green doctor.
- `owner_queue` reads only what is live (WORKFLOW §12.1): an unticked entry left in an archived roadmap
  is a failure to settle, not something that waits for the owner. An entry that names items not merged yet
  waits under `owner_queue_pending` (with `after`) and enters the queue, keeping its `id`, once they are.
  An `owner step (after release):` waits there (`after_release`) until a release carries its items.
- Rows merged and waiting for a release are status (`release_pending`), never an `owner_queue` entry: the owner
  orders a release when a project has enough worth shipping, not item by item.
- Cockpit issues (label `cockpit`, WORKFLOW §8.6) live on the forge, not in `state.json`;
  an aggregator reads both. The exception is a package bump's owner work, which the package-update
  routine records in `context/workflow.json` (`routines.packageUpdates`: holds with `owner`,
  `ownerSteps` until `confirmed`): those feed `owner_queue`, so editing them needs a `state` write.
