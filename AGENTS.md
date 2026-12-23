# AGENTS.md

Instructions for any coding agent working in this repo.

## Read first

- Read `README.md` first: it is the human-readable spec of how the system behaves. When code and README disagree, the code is fixed to match the README.
- Read the ADR index (`docs/adr/README.md`) and the decision records touching your area before proposing or building. A proposal either fits them, or explicitly supersedes one with a new ADR recording why the old reasoning no longer holds. History is never edited silently.
- `skill.md` is the operative rulebook for the assistant that creates and edits setups. It is symlinked into the live deployment, so wording changes take effect on merge and pull; keep it accurate.
- `monitor-runbook.md` is the lean instruction set the periodic monitor job reads every run (ADR-0014). Keep it lean: procedure and prohibitions only, mechanics stay in `skill.md` and this README.

## How changes land

- The live system runs from a clone of this repo. Never edit a live clone's working tree directly, and never build in it: a monitor run deciding real entries and exits reads that tree every 30 minutes.
- Build on a branch in a git worktree off `main`, commit on the branch, open a PR, and squash-merge only on the owner's word. Re-verify the PR head SHA immediately before merging.
- Deploy by pulling `main` into the live clone with `execution/deploy_pull.py`, which takes the monitor run lock first, so code never lands mid-run. No lock, no pull.
- Explain changes with high-level pseudocode snippets showing the shape of the change (interfaces, callers, before/after), not just prose.

## Invariants

- The full test suite stays green with zero tests deleted. Report goldens stay byte-identical unless a format change was explicitly approved.
- The monitor report format is frozen. It changes only on the owner's word, and any proposed change is presented as at least three options to pick from.
- Agents read freely and write their own artifacts, but mutations of shared runtime state or venue state go through a CLI that locks, validates, executes, and reports (ADR-0011). Do not mutate files unless absolutely necessary.
- Setup files are user data, never committed. User files live under `TPT_HOME` outside the repo (ADR-0025; `lib/paths.py` is the one resolver for `TPT_HOME` and `TPT_REPO`, ADR-0041: explicit `TPT_REPO` must validate as a clone or fail loud, unset derives from the running code, hosted/external processes require it explicitly; `execution/tpt_home.py doctor|migrate` the bridge from legacy `data/`); only the committed example setups remain under `data/`.
- Chart core lives in `chart/core/` (ADR-0026; `chart/README.md` is the packaging spec, `render()` the one render source, Space wrappers sync verbatim and never fork). The reference Space wrapper ships as the `chart/app/` template (`template.py package|install|check`, manifest + screenshots): fresh clones install it instead of rebuilding chrome from docs, and wrapper changes re-package in the same PR. Chart user files live under `$TPT_HOME/chart/`; never create `chart/data/` in the repo. Each Space is a separate host/container with its own filesystem and DB: identical paths are shadow copies, symlinks never reach VM user files, and files cross only via explicit hash/conflict-checked export/import until a shared mount or hosted server exists. The Manage pane setup mirror auto-refreshes (ADR-0028): monitor handoff + create/edit/close results announce `setup_mirror.refresh_needed` with the canonical active-file hash (`lib/setup_mirror.py`); the agent re-mirrors same turn (rows script -> `importTptSetups`) and verifies the imported hash; the pane labels stale mirrors STALE, never silent. Indicators compute lazily (chart ADR lazy-indicators): only selected groups (`fvg`/`trends`/`opens` server-side, midpoints client-side; sub-toggles share a group), trends off by default, cached per symbol/timeframe/barKey/group, toggle-on computes just the missing group from cached bars, a new closed bar invalidates by barKey. History prepends in 180-bar chunks at the left edge up to 1980 bars (chart ADR history-prepend): core `history_payload` merges/dedupes and computes selected groups over merged rows, trend compute bounded to the latest 540 bars. Future projection (chart ADR future-projection): 500 dated whitespace slots on a separate invisible series, never the candle series; every cursor/anchor snaps to an integer bar slot, future slots have no OHLC or price snap, future anchor times extrapolate and never clamp to the live bar, and >> shows only 15+ bars back in history.
- Fresh-copy setup goes through `execution/bootstrap.py init|doctor|ai-brief` and `BOOTSTRAP.md` (ADR-0027): dirs-only init, read-only aggregate doctor, generated AI brief with env var names only. Bootstrap never creates credentials or schedules or enables the monitor; a setup-behavior change updates the brief template in the same PR.
- Secrets never enter this repo: no exchange keys, webhook URLs, bot tokens, hostnames, account IDs, or chat IDs. This repo is public; when in doubt, generalize.
