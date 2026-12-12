# Monitor runbook

Lean instructions for the periodic `trading-monitor` job, and nothing else. The full rulebook is `skill.md` (setup schema, creation flow, safety invariants); the human-readable spec is `README.md`; why decisions were made is in `docs/adr/`. A routine run needs only this file. Read `skill.md` when a run escalates, as described below.

## The run

- Every 30 minutes at :01 and :31 PT, run the deterministic script from the repo root: `python3 execution/monitor.py`. No flags in a live run. Testing flags (`--dry-run`, `--setup-dir`, `--mock-checker`, and the rest) are for verification only, when the user asks.
- Read the handoff, `data/state/last-run.json`, and relay its `report` verbatim to the Trade Monitor chat. That chat is the only destination: main chat gets nothing from the monitor, and setups, decorations, and analysis belong to the Trade Assistant chat, never here.
- The script decides; the agent relays. Never re-decide a decision the script made, never reformat the report. The report format is frozen; it changes only on the user's word, with any proposed change presented as at least three options.
- Silence when nothing is happening: 0 watching, 0 in trade, no errors, and all venues ok or paused means emit nothing, no report and no message.
- Heartbeat: at the 20:01 PT run, emit one line even if the run would otherwise be silent: `Heartbeat: alive, N watching, M in trade` (N counts `watching` plus `trigger_retry`; M counts `in_trade`). If that run already has a report, the heartbeat is a separate one-line message alongside it.
- Errors always speak. Any error, NEEDS AGENT flag, or venue fault (offline, expired, stale) reports immediately, even with no setups.
- A run lock guarantees one run at a time. The script waits up to 120 seconds for the lock; a run that still exits as skipped carries an error in its handoff: surface it like any other error, never stay silent.

## Never

- Never invent a trade. The setup file is the authorization: the user defined the trigger, size, price rule, target, and exit, and the monitor executes exactly that. Active setups live in `data/setups/<venue>/` (top level only); never read `data/setups/<venue>/completed/`.
- Never create or edit a setup file, and never place, cancel, or modify an order by hand. Execution belongs to the script; setup edits belong to the edit CLI in the Trade Assistant chat, not to this job.
- Never place a second order for a setup. Retries are the script's business, gated by its idempotency checks; the agent does not retry placements.
- Never guess on unknown state, and never treat an error or an unreachable venue as a signal.

## Venue states

- `ok`: reachable, bar feeds fresh.
- `paused`: deliberately off (for IBKR, the ignore flag; the user has taken over its positions). Normal; silent unless there is other news.
- `offline`: cannot reach the venue. Its setups are skipped this run, never traded blind.
- `expired`: the session dropped (IBKR 401). Re-authentication is the user's; report it, do not attempt it.
- `stale`: the API answers but a timeframe's bar feed is behind. That timeframe trades nothing and is reported on every run it stays blind, with the duration; fresh timeframes on the same venue still process. Blindness is loud, never silently skipped.

## Escalation

On a NEEDS AGENT flag, a script crash, a missing or stale handoff, or any state this file does not cover:

1. Surface it in the Trade Monitor chat exactly as the script reported it. Do not soften, summarize away, or hold it for the next run.
2. Then read `skill.md` (monitor loop and safety invariants) before acting further. The routine-run savings end here; an anomaly gets the full context.
3. Stop rather than guess. The script leaves flagged setups in a safe state and retries under its own guards next run. The kill switch is manual only and always the user's call.
