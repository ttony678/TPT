# ADR-0031: TPT_REPO names the clone; TPT_HOME names user files
Date: 2026-12-21 · Status: accepted

Extends ADR-0025 (user files under TPT_HOME). The owner directed
Dec 21, 2026, ahead of a hosted chart webapp: add the TPT_REPO
env variable next, so a process outside the clone can find the
code the same way TPT_HOME finds the data.

## Context
Every in-clone process derived the repo root from its own file
location, which works for crons and CLIs run from the clone and
breaks for a hosted chart webapp: it lives outside the clone,
must invoke the sanctioned CLIs (`execution/create_setup.py`,
`edit_setup.py`, `close.py`) itself, and must never guess where
the clone is. Guessing wrong means running stale or foreign
code against live setups. The hosted design (captured Dec 21,
2026, not built) requires: webapp finds the clone through a
custom env variable, user files through TPT_HOME, credentials
outside both, missing env fails loud at startup/doctor.

## Decision
One resolver, `lib/paths.py`, for both halves of the env
contract:

```text
paths.tpt_repo(env=None, require=False)
  TPT_REPO set      -> expand ~, resolve, validate as a clone
                       (marker files: README.md, skill.md,
                       lib/paths.py, execution/bootstrap.py,
                       execution/monitor.py,
                       chart/core/analysis_chart.py);
                       invalid raises TptRepoError naming the
                       missing markers, never guesses nearby
  TPT_REPO unset    -> derived from lib/paths.py location
                       (existing in-clone crons/CLIs unchanged)
  require=True      -> unset/empty raises TptRepoError
                       (hosted/external processes)
paths.repo_root(...)  same resolver (existing callers keep working)
paths.repo_source()   "env TPT_REPO" vs derived, for doctors
paths.tpt_home()      unchanged (ADR-0025)
```

Bootstrap (`execution/bootstrap.py init|doctor|ai-brief`) and
chart doctor report the resolved repo and its source. An
explicit TPT_REPO that is invalid, or that names a different
clone than the one running bootstrap, is a PROBLEM (exit 1;
init creates nothing): doctor must check the code that will
run. Unset TPT_REPO is a warning, not a problem, naming the
hosted requirement. `execution/deploy_pull.py` pulls TPT_REPO
when set (validated; invalid refuses before the lock), else
the derived clone. `execution/tpt_home.py` resolves its legacy
repo the same way and reports an invalid TPT_REPO as a clean
PROBLEM, not a traceback.

## Alternatives discarded
- Requiring TPT_REPO everywhere immediately: breaks every
  existing cron/shell that runs from the clone for no safety
  gain; the derived root there is exact, not a guess.
- Accepting any existing directory as TPT_REPO: a parent or
  subdirectory would run the wrong entry points or none;
  marker validation makes the failure loud and specific.
- A config file naming the clone: same reasoning as ADR-0025;
  env is what services and crons already carry.
- Hardcoding the deployment clone path: deployment choice,
  never in code.

## Tradeoffs accepted
- Two resolution modes (explicit vs derived) must stay
  distinguishable: doctors print the source so a deployment
  can prove which mode it is in.
- Marker list is a contract: renaming a marker file updates
  `REPO_MARKERS` in the same PR or every explicit TPT_REPO
  fails loud (by design, but still a coupling).
- `lib/health.py` resolves ROOT at import through the same
  resolver, so an invalid explicit TPT_REPO fails its import
  loudly instead of silently reporting the wrong clone.

## Consequences
- A hosted webapp sets `TPT_REPO=<clone>` + `TPT_HOME=<user
  files>`, calls `tpt_repo(require=True)` at startup, and
  spawns allowlisted CLIs under `$TPT_REPO/execution/`; missing
  or invalid env stops it before it can act.
- Existing deployments need no change until they choose to set
  TPT_REPO; setting it to the clone they already run from is
  a no-op doctor verifies.
- Tests pin unset-derived, explicit-valid, required-missing,
  invalid/non-clone/subdirectory, and doctor/init refusal.
