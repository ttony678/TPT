# Monitor runbook

Incident (suspected compromise, unauthorized order): stop, alert the owner, take no other action; do not re-run the monitor. Owner procedure: [docs/INCIDENT.md](docs/INCIDENT.md).

Lean instructions for the periodic `trading-monitor` job, and nothing else. The full rulebook is `skill.md` (setup schema, creation flow, safety invariants); the human-readable spec is `README.md`; why decisions were made is in `docs/adr/`. A routine run needs only this file. Read `skill.md` when a run escalates, as described below.

## The run

- Every 30 minutes at :01 and :31 PT, run the deterministic script from the repo root: `python3 execution/monitor.py`, with `TPT_HOME` set in the job environment (user files live there, ADR-0025; `python3 execution/tpt_home.py doctor` reports the resolved home). No flags in a live run. Testing flags (`--dry-run`, `--setup-dir`, `--mock-checker`, and the rest) are for verification only, when the user asks.
- Feed retry (ADR-0036): the `trading-monitor-feed-retry` job runs every five minutes with `python3 execution/monitor.py --feed-retry-only`. When no feed-down retry window is pending it exits skipped with no errors and writes nothing: stay silent, do not run the feed. When a window is due it runs the full monitor; publish and escalate exactly like a regular run. A still-down feed repeats its ERROR block each retry; that is intended.
- Then publish the run to Telegram, the monitor feed destination: `set -a; . "$HOME/.config/tpt/credentials.env"; set +a; python3 outbox/feed.py`. It reads the handoff (`$TPT_HOME/state/last-run.json`), applies the silence, report, and heartbeat rules below, enqueues the report verbatim as a telegram-only outbox message, and delivers it immediately. Routine reports no longer go to the Trade Monitor chat; main chat gets nothing from the monitor, and setups, decorations, and analysis belong to the Trade Assistant chat, never here.
- Setup mirror refresh (ADR-0028): if the handoff's `setup_mirror.refresh_needed` is true, refresh the Chart Space Manage mirror the same turn, after the feed: run the Space's `scripts/tpt_setups_rows.py --trigger monitor` on the VM, pass its JSON output verbatim to the chart Space action `importTptSetups`, then invoke `listTptSetups` and verify its `sourceHash` matches the handoff's `setup_mirror.source_hash` exactly. A mismatch or a failed import is an escalation (surface it in Trade Monitor); never call the mirror fresh unverified, and never edit setup files to make hashes match. `refresh_needed` false needs nothing; the pane labels and auto-requests a stale mirror itself as backstop.
- The scripts decide; the agent relays only escalations. Never re-decide a decision a script made, never reformat the report. The report format is frozen; it changes only on the user's word, with any proposed change presented as at least three options. The report body goes to Telegram with its wording verbatim; the publisher renders bold markers as HTML bold at send time.
- Silence when nothing is happening: 0 watching, 0 in trade, no errors, and all venues ok or paused means emit nothing, no report and no message. The feed enforces this; a silent run publishes nothing and needs no chat message.
- Heartbeat: at the 20:01 PT run, one line goes to Telegram even if the run would otherwise be silent: `Heartbeat: alive, N watching, M in trade` (N counts `watching` plus `trigger_retry`; M counts `in_trade`). If that run already has a report, the heartbeat is a separate one-line message alongside it.
- Errors always speak. Any error, NEEDS AGENT flag, or venue fault (offline, expired, stale) reports immediately to Telegram, even with no setups, and escalates in the Trade Monitor chat as below.
- A run lock guarantees one run at a time. The script waits up to 120 seconds for the lock; a run that still exits as skipped carries an error in its handoff and writes no handoff file: surface it like any other error, never stay silent. The feed cannot see a skipped run (it reads the previous run's handoff and dedupes it), so the chat escalation is that run's only report.
- A feed failure (nonzero exit: missing, stale, or malformed handoff, missing Telegram credentials, a failed send) is an escalation: surface its stderr in the Trade Monitor chat exactly as reported. Trading already happened; never re-run the monitor to fix a feed failure.

## Never

- Never invent a trade. The setup file is the authorization: the user defined the trigger, size, price rule, target, and exit, and the monitor executes exactly that. Active setups live in `$TPT_HOME/setups/<venue>/` (top level only); never read `$TPT_HOME/setups/<venue>/completed/`.
- Never create or edit a setup file, and never place, cancel, or modify an order by hand. Execution belongs to the script; setup edits belong to the edit CLI in the Trade Assistant chat, not to this job.
- Never place a second order for a setup. Retries are the script's business, gated by its idempotency checks; the agent does not retry placements.
- Never guess on unknown state, and never treat an error or an unreachable venue as a signal.

## Venue states

- `ok`: reachable, bar feeds fresh.
- `paused`: deliberately off (for IBKR, the ignore flag; the user has taken over its positions). Normal; silent unless there is other news.
- `offline`: cannot reach the venue. Its setups are skipped this run, never traded blind.
- `expired`: the session dropped (IBKR 401). Re-authentication is the user's; report it, do not attempt it.
- `stale`: the API answers but a timeframe's bar feed is behind. That timeframe trades nothing and is reported on every run it stays blind, with the duration; an open position on it renders in ERROR (exit not checked) and the monitor retries every five minutes until the next poll; an open Bitunix position on it can still be reported closed by its TP/SL; fresh timeframes on the same venue still process. Blindness is loud, never silently skipped.

## Escalation

On a NEEDS AGENT flag, a script crash, a missing or stale handoff, a feed failure, or any state this file does not cover:

1. Surface it in the Trade Monitor chat exactly as the script reported it, in addition to the Telegram report the feed already sent. Do not soften, summarize away, or hold it for the next run.
2. Then read `skill.md` (monitor loop and safety invariants) before acting further. The routine-run savings end here; an anomaly gets the full context.
3. Stop rather than guess. The script leaves flagged setups in a safe state and retries under its own guards next run. The kill switch is manual only and always the user's call.
