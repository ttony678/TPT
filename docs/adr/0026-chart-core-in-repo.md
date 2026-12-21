# ADR-0026: Chart core packaged in the repo, user files in TPT_HOME

Date: 2026-12-20. Status: accepted (Tony, Dec 20 2026).

## Context

The analysis chart engine grew up outside the repo
(`~/workspace/tools/chart`): `analysis_chart.py` (engine +
`render()`), `chart_store.py` (user-data store over
`$TPT_HOME/chart`), `chart_sync.py` (Space host/VM mirror
bridge), `theme.json`, the vendored Lightweight Charts library,
tests, fixtures, and chart ADRs. The Chart Space wraps that core:
it runs core calculations live, its client JS is a checked port
of `render()` (PORTED_FROM sha gate), and a verbatim synced copy
runs inside the Space because the workspace is not mounted there.

Tony, Dec 20 2026: initial hosting is fully baked into the agent
VM. Another Muse clones TPT, creates its own Space on top of
the TPT chart core. Later, host the web app + server outside a
Space. Platform fact (verified Dec 20, 2026): each Space runs on a
separate host/container with its own filesystem and DB, not the
agent VM filesystem. Same absolute paths are shadow copies.
Symlinks resolve inside the Space host and never reach VM user
files. Bridges must export/import explicitly with hashes and
conflict handling until a shared mount or hosted server exists.
Setting the same `TPT_HOME` string in a Space does not share
files. That requires the core to travel with the clone, with a
bootstrap a fresh copy can run, while user files stay outside
the repo under `TPT_HOME` (ADR-0025).

## Decision

- The core moves into the repo at `chart/core/` (engine, store,
  sync bridge, theme, vendored library, Pine port), tests and
  fixtures at `chart/tests/`, chart ADRs at `chart/docs/adr/`,
  pins at `chart/PINS.md`, and `chart/bootstrap.py` as the
  fresh-clone entry point (`init` creates `$TPT_HOME/chart`
  directories only; `doctor` is read-only and prints core +
  `render()` sha256 fingerprints). `chart/README.md` is the
  packaging spec: layout, bootstrap, wrapper sync.
- No `chart/data/` in the repo, ever. Drawings, chart setup
  copies, prefs, caches, and renders are user files under
  `$TPT_HOME/chart/`; `doctor` refuses a repo `chart/data/`,
  and `.gitignore` guards it. `git clean -fdx` in the clone
  cannot remove chart user files.
- `render()` in `chart/core/analysis_chart.py` is the one render
  source. A Space wrapper never forks: dataset/theme/favorites/
  store rules come from core verbatim, the client JS is a
  checked port stamped with the `render()` sha, and the synced
  copy inside the Space (required, not a fallback: no shared
  mount exists) is byte-identical and never hand-edited.
  Changes land in core first, then sync the wrapper same turn.
- Home resolution delegates to `lib/paths.py` in the repo. The
  `~/workspace/tpt_user_files` deployment guard in the old core
  is deleted: a verbatim Space copy mirrors the same
  env-or-generic-default semantics. A `TPT_HOME` value inside a
  Space names only its shadow tree; VM chart files cross solely
  through the explicit hash/conflict-checked export/import
  bridge, never through paths or symlinks.
- The standalone CLI's default output moves from a
  deployment-specific path to `$TPT_HOME/chart/renders/`.
  Behavior otherwise preserved: same engine, store rules,
  bridge protocol, and tests (paths updated to the new layout).

## Consequences

- A fresh clone plus `TPT_HOME` plus `bootstrap.py init` is a
  working chart core; another Muse builds its own Space
  wrapper against `chart/README.md` without this deployment's
  workspace.
- The live Space wrapper still points at the old workspace core
  until its sync script and core resolution are repointed at
  the clone's `chart/core/`; that repoint is wrapper-side work,
  tracked separately, and the old copy must not be edited once
  the clone core is canonical (two editable cores is the fork
  this ADR exists to prevent).
- When hosting moves outside a Space, the app reads the same
  core and `$TPT_HOME/chart` directly; the host/VM bridge and
  seed plumbing delete then, per `chart/docs/adr/chart-data-home.md`.
