# ADR-0008: The repo is the source of truth; the live system runs from the clone
Date: 2026-12-11 · Status: accepted, data half superseded by ADR-0025 (2026-12-20: user files moved from the clone's `data/` to `TPT_HOME` outside the repo; the code half stands) · Backfilled 2026-12-12.

## Context
Code, skill, and docs were drifting between a workspace layout and the repo, with a sync step copying one to the other. Sync drift caused real bugs, and a mirror could not tell which copy was authoritative.

## Decision
The repo is the single source of truth and the live system runs from a clone of it: monitor and outbox jobs run the clone's code against the clone's `data/` (setups, state, journal mirror), and the trading skill is symlinked to the clone's `skill.md`, so editing the skill changes what the assistant reads immediately. Runtime state under `data/` is gitignored except committed example setups. Changes flow branch, PR, squash merge on the owner's word, then deploy by pulling main into the clone under the run lock, so code never lands mid-run.

## Alternatives discarded
- Keeping the workspace authoritative and syncing to the repo: two sources of truth with a copy step between them is the drift that caused the bugs.
- Deploying from a branch or editing the live clone directly: unreviewed code deciding real entries and exits.
- Committing runtime state: setup files are user data, never checked in.

## Tradeoffs accepted
- The clone is production: a bad merge is live on the next pull, so the PR gate and suite discipline carry real weight.
- Cron definitions, credentials, and host services still live outside the repo; the repo documents them but does not contain them.

## Consequences
- A mirror is: clone, own VM, own credentials, own setups. Nothing else to reconcile.
- Worktree builds never disturb the live clone; verification happens before push, merge only on the owner's word.
