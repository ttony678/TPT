# ADR-0027: Whole-system bootstrap and AI brief

Date: 2026-12-20. Status: accepted (Tony, Dec 20 2026).

## Context

After ADR-0025 (user files under TPT_HOME) and ADR-0026 (chart
core packaged in the repo), a fresh clone had three partial entry
points: `execution/tpt_home.py doctor|migrate` for the layout and
legacy bridge, `chart/bootstrap.py init|doctor` for the chart,
and prose in the README Mirroring section for everything else
(credentials, Space creation, schedules). Another Muse setting
up its own copy had to assemble the order itself, and the
dangerous steps (enabling the monitor, handling credentials,
forking the chart wrapper) were exactly the ones prose leaves
ambiguous.

## Decision

- `execution/bootstrap.py` is the whole-system fresh-clone entry
  point: `init | doctor | ai-brief`. It aggregates the existing
  checks instead of reimplementing them: `init` creates the full
  `$TPT_HOME` layout directories only (idempotent, no setup /
  config / chart JSON, so absent config stays valid and a Space
  seed is never blocked) and refuses a `TPT_HOME` inside the
  clone; `doctor` is read-only, folds in the tpt_home and chart
  doctors plus the Python floor (>= 3.10, stdlib only), and
  separates problems (exit 1) from warnings for unconfigured
  optional pieces (unset `TPT_HOME` env, absent publisher
  credential names, missing SSH signer-host alias).
- `ai-brief` generates a self-contained markdown setup brief for
  another AI: clone/read order, init/doctor, verification
  commands, TPT_HOME rules, credential boundaries, core-first
  chart + Space creation with the separate-host/filesystem
  platform fact and mirror-bridge caveats, cron / monitor setup
  caveats, and first-trade safety, with a doctor
  snapshot of the generating machine embedded. It contains env
  var names only: no secret values, chat/account IDs, or
  deployment hostnames, pinned by test with fake secrets in the
  environment. `--output` refuses to overwrite without `--force`.
- `BOOTSTRAP.md` at the repo root is the static map pointing at
  the CLI and the brief; README Mirroring, `skill.md`, and
  `AGENTS.md` point at it.
- Bootstrap never creates accounts, keys, SSH aliases, or
  schedules, never enables the monitor, and never touches live
  data or venues. Those remain explicit owner steps, in the
  order the brief gives.

## Alternatives discarded

- A shell install script: it would grow credential and cron
  side effects, the exact things that must stay explicit and
  owner-approved. A read-only doctor plus a brief keeps the
  human/AI in the loop where money is involved.
- Extending `chart/bootstrap.py` to the whole system: the chart
  entry point stays chart-scoped (ADR-0026); the whole-system
  one lives with the other execution CLIs and delegates to it.
- A committed static brief only: deployment paths and health
  differ per machine, so the brief is generated with a doctor
  snapshot; `BOOTSTRAP.md` stays the stable map.

## Consequences

- A fresh clone plus `TPT_HOME` plus `bootstrap.py init|doctor`
  is a verified, empty system; `ai-brief` hands another AI the
  rest of the setup without this deployment's private details.
- Doctor warnings make the unconfigured pieces (publishing,
  signer transport, env agreement across crons) visible before
  the monitor is enabled, instead of failing at first trade.
- The brief is generated from code, so setup instructions move
  with the system; a behavior change that alters setup updates
  the brief template in the same PR.
- Platform fact (verified Dec 20, 2026): each Space runs on a
  separate host/container with its own filesystem and DB, not the
  agent VM filesystem. Same absolute paths are shadow copies.
  Symlinks resolve inside the Space host and never reach VM user
  files. Bridges must export/import explicitly with hashes and
  conflict handling until a shared mount or hosted server exists.
  Setting the same `TPT_HOME` string in a Space does not share
  files. The brief states this in its TPT_HOME and Space
  sections so another AI never wires a Space to VM paths and
  calls it shared.
