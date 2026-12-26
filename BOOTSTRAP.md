# Bootstrap: a fresh TPT copy, end to end

For another Muse (or any assistant) cloning TPT onto a new
machine. The executable path is `execution/bootstrap.py`
(ADR-0027); this file is the map. The generated brief is the
detailed, deployment-specific version:

```bash
git clone <this repo> tpt && cd tpt
export TPT_REPO=$PWD               # this clone (code, ADR-0041)
export TPT_HOME=~/tpt_user_files   # or the deployment's home
python3 execution/bootstrap.py init
python3 execution/bootstrap.py doctor
python3 execution/bootstrap.py ai-brief --output /tmp/tpt-brief.md
```

Hand `/tmp/tpt-brief.md` to the AI doing the setup, or follow it
yourself. It embeds a doctor snapshot of this machine and covers
every step below with the caveats. It contains no secret values,
chat/account IDs, or hostnames: env var names only.

## The order

1. **Clone and read.** `README.md` (the spec), `AGENTS.md`,
   `docs/PRODUCT.md`, `docs/DESIGN.md`, `docs/SECURITY.md`,
   `skill.md` (setup rulebook), `monitor-runbook.md`,
   `docs/adr/` index + records touching your area,
   `chart/README.md` before chart/Space work. Changes build on a
   branch in a worktree off `main`, never in a live clone's tree.
2. **Init.** `execution/bootstrap.py init` creates the full
   `$TPT_HOME` layout, directories only, idempotent. No setup,
   config, or chart user JSON is created: absent config is valid
   and an empty chart file would block a Space seed migration.
   A `TPT_HOME` inside the clone is refused (`git clean -fdx`
   must never remove user files, ADR-0025).
3. **Doctor.** `execution/bootstrap.py doctor` is read-only and
   reports both resolved paths with sources (`TPT_REPO` code,
   `TPT_HOME` user files, ADR-0041): an explicit `TPT_REPO` that
   is not this clone is a PROBLEM, unset derives from the running
   code with a warning (hosted/external processes must set it
   explicitly and fail loud without it, never guess). It
   aggregates `execution/tpt_home.py doctor` (layout, unmigrated
   legacy `data/`) and `chart/bootstrap.py doctor` (packaged
   core, template manifest byte-identity). Fix every PROBLEM.
   Warnings
   name unconfigured optional pieces: unset `TPT_REPO`/`TPT_HOME` env,
   absent publisher credential names, missing SSH signer-host
   alias. Dependencies: Python >= 3.10, stdlib only, nothing to
   install; the chart library is vendored, no CDN.
4. **Verify the clone.** Run the test files and
   `python3 evals/run_incident_eval.py` (commands in the brief).
   A fresh copy starts with zero setups; that is correct.
5. **Credentials, by boundary.** Exchange keys live on the
   signer host's secure storage, reached over SSH (the transport
   expects a signer-host alias in `~/.ssh/config`, see
   `lib/venue.py`). Publisher credentials
   (`TPT_CHANNELS`, `TPT_DISCORD_WEBHOOK_URL`,
   `TPT_TELEGRAM_BOT_TOKEN`, `TPT_TELEGRAM_CHAT_ID`) come from a
   mode-600 credentials file outside the repo and outside
   TPT_HOME. Publishing is optional. No secret value ever enters
   the repo, chat, TPT_HOME, briefs, or logs.
6. **Chart core first, then the Space.** `chart/core/` is the
   one calculation source (ADR-0026); App.tsx + client modules
   are the one UI source, shared byte-identical by template,
   Space, and hosted (manifest hashes are the sync proof,
   `chart/docs/adr/render-removal.md`; no standalone HTML).
   A Chart Space is a lightweight wrapper, never a fork: core
   functions verbatim, synced core copy byte-identical and
   cmp-checked. Platform fact (verified
   Dec 20, 2026): each Space runs on a separate host/container
   with its own filesystem and DB, not the agent VM filesystem.
   Same absolute paths are shadow copies. Symlinks resolve inside
   the Space host and never reach VM user files. Bridges must
   export/import explicitly with hashes and conflict handling
   until a shared mount or hosted server exists. Setting the same
   `TPT_HOME` string in a Space does not share files.
   Until hosting moves out of the Space, the Space-host store is
   UI truth and the VM `$TPT_HOME/chart` is a hash-guarded mirror;
   a bridge conflict overwrites nothing. Do not rebuild the
   wrapper from docs (the Dec 20 2026 POC chrome came back
   different, make-setup pane missing): create the TypeScript
   Space, install the packaged wrapper with
   `python3 chart/app/template.py install`, sync core, and
   compare against `chart/app/screenshots/`. Full spec:
   `chart/README.md` + `chart/app/README.md`.
7. **Schedules last, owner-enabled.** Bootstrap creates no
   crons. The shape is monitor :01/:31 (+ feed), watcher
   :10/:40, worker every 5 min, digest 20:00, sync :15/:45,
   heartbeat 20:01, every job with the same `TPT_HOME` in its
   environment and logs under `$TPT_HOME/state/`. Do not enable
   the monitor until doctor is clean, the signer alias works,
   and `execution/monitor.py --dry-run` shows the expected
   state: enabling it is enabling live trading.
8. **First trade small.** Setups only through
   `execution/create_setup.py` / `edit_setup.py` / `close.py` /
   `kill_switch.py` (close-all, dry-run first).
   No daily loss limit, no automatic kill switch; say so before
   the first live setup.

What bootstrap never does: create accounts, keys, aliases, or
schedules; enable the monitor; place an order; copy secrets; or
touch live data. Each of those is an explicit owner step.
