# ADR-0025: User files live under TPT_HOME, outside the repo
Date: 2026-12-20 · Status: accepted

Supersedes the data half of ADR-0008 (the live system ran the
clone's code against the clone's `data/`). The code half stands:
the repo is the source of truth for code and the live system runs
from a clone of it.

## Context
Setup files, run state, the outbox database, the journal mirror,
and non-secret config lived in the clone under `data/`, gitignored.
That made the clone both code and trade state: `git clean -fdx`
in the repo would delete live setups, watermarks, locks, and the
outbox; a fresh clone and a production clone differed only by
ignored files; and every reader (monitor, CLIs, outbox, journal,
chart Manage pane, crons) hardcoded its own slice of the repo
layout. The owner directed the move Dec 20, 2026: user files out
of the repo, behind one env variable.

## Decision
One resolver, `lib/paths.py`: `TPT_HOME` from the environment
when set and non-empty, else the generic default
`~/tpt_user_files`. A deployment sets `TPT_HOME` in the
environment of every cron and shell; the location is never
hardcoded. Layout: `setups/<venue>/`, `chart/`, `journal/`
(local mirror / sync staging), `state/` (handoff, handoffs,
run logs, locks, outbox.db), `config/` (bitunix-defaults.json,
display-timezone.json, ignore-ibkr). Every runtime path resolves
through it at call time; specific env overrides (TPT_HANDOFF,
TPT_OUTBOX_DB, ...) still win over the derived defaults. Secrets
stay in secure storage outside both repo and TPT_HOME.

`execution/tpt_home.py` is the explicit bridge: `doctor`
(read-only) reports the resolved home, missing layout dirs,
absent optional config, and legacy repo `data/` files not yet
landed; `migrate` (with `--dry-run`) creates the layout and
copies + verifies each legacy file under the monitor lock on
both sides, preserving mtimes, never deleting the source and
never overwriting differing content. Lock files, SQLite
sidecars, secret-looking files, and committed `examples/` never
copy. The journal host's synced payload dir is unchanged
(`TPT_JOURNAL_DATA_DIR`, default `/opt/journal/data`); locally
the journal reads `$TPT_HOME/journal` when `TPT_HOME` is set.

## Alternatives discarded
- Keeping `data/` and documenting "never git clean": the hazard
  is structural, not a knowledge gap; one command should not be
  able to delete trade state.
- A config file naming the home: env is what crons already
  carry, and a file inside the repo reintroduces a repo path.
- Symlinking `data/` to the home: every reader keeps the old
  layout, the link itself is invisible state a clean clone
  lacks, and `git clean -fdx` still removes the link.
- Auto-migrating on first run: a live setup, its venue order,
  watermarks, and the outbox must move in a coordinated pause
  window with verification, never as a side effect of a run.

## Tradeoffs accepted
- Every cron and shell must carry `TPT_HOME`; a job missing it
  resolves the generic default and finds no setups. Doctor
  names the resolved home so this is checkable, and the cron
  definitions say to flag an unset variable.
- The legacy `data/` tree stays on disk after migration until
  the owner deletes it on his word; doctor keeps reporting it
  as detected-but-migrated. Rollback before cutover completes
  is the previous code against that untouched tree.
- External readers (chart Manage pane) are not in this repo;
  they must be pointed at `$TPT_HOME/setups` at cutover.

## Consequences
- `git clean -fdx` in the repo cannot remove user files, by
  construction: no runtime path resolves into the repo.
- A mirror is: clone, own VM, own credentials, own TPT_HOME.
- Tests run against temp homes; the suite pins the resolver,
  the layout, and the doctor/migrate semantics.
