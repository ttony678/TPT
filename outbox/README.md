# Outbox jobs

The agent-VM side of the journal: the outbox database, the jobs that
fill it and publish from it, and the sync to the journal host. Standard
library only. The monitor is never touched by any of this; the watcher
only reads the monitor's handoff.

## Files

- `db.py` — the outbox SQLite schema (messages + deliveries) and
  helpers. Messages carry a `reason` column (the log-card Reason, fixed
  at insert time); see the design doc's schema appendix.
- `watcher.py` — after each monitor run, reads `last-run.json` and
  inserts entry/exit rows. `--backfill` inserts any missing rows from
  the setup files. Idempotent (UNIQUE setup_id + kind, INSERT OR IGNORE).
- `digest.py` — the 20:00 holdings digest, only when positions are open.
  Not the 20:01 monitor heartbeat.
- `feed.py` — right after each monitor run, publishes the report
  verbatim and the 20:01 heartbeat to Telegram only (silence rule,
  run-time dedup, immediate delivery). Discord never gets reports.
- `worker.py` — sends pending deliveries via the configured publishers,
  records sent/failed per channel. Never resends. Retry is from chat only.
- `publishers.py` — Discord (webhook POST) and Telegram (bot sendMessage)
  behind one interface. Off without credentials; credentials come from
  the environment only. Published entry/exit/digest bodies carry the
  anchor pair indented under Trigger/Entry/Exit (Dec 20, 2026); both
  channels render any leading indent as a constant tab of 2 em spaces
  at send time so the pair indent survives (ADR-0030).
- `sync.py` — copies setups, images, the Bitunix defaults, and the
  outbox mirror (via the SQLite backup API) to the journal host, plus
  `synced.json`. `--dest DIR` syncs to a local dir for testing.
- `config.py` — paths and settings, env-overridable. No secrets here.
- `crons/` — the system-crontab schedule (not installed yet; see its README).
- `tests/test_outbox.py` — db, watcher, digest, publishers, worker, sync,
  against the real setup files. No network, no credentials.
- `tests/test_feed.py` — the Telegram monitor feed: silence, report,
  heartbeat, errors, dedup, telegram-only delivery.

## Data flow

```
monitor (30 min) -> last-run.json -> watcher -> outbox.db
                     last-run.json -> feed -> outbox.db -> Telegram
                                        digest (20:00) -> outbox.db
outbox.db -> worker -> Discord / Telegram (when configured)
outbox.db + setups -> sync -> journal host data dir -> journal app
```

## Configuration (env)

- `TPT_HOME` — user-files home (ADR-0025; generic default
  `~/tpt_user_files`). Defaults derive from it: handoff and
  `outbox.db` in `$TPT_HOME/state/`, setups in
  `$TPT_HOME/setups/bitunix/`, defaults/timezone in
  `$TPT_HOME/config/`, sync staging in `$TPT_HOME/journal/`.
- `TPT_OUTBOX_DB`, `TPT_HANDOFF`, `TPT_BITUNIX_SETUPS`,
  `TPT_BITUNIX_DEFAULTS`, `TPT_DISPLAY_TIMEZONE` — specific
  overrides, winning over the TPT_HOME-derived defaults.
- `TPT_DISCORD_WEBHOOK_URL`, `TPT_TELEGRAM_BOT_TOKEN`, `TPT_TELEGRAM_CHAT_ID`
- `TPT_JOURNAL_HOST`, `TPT_JOURNAL_DATA_DIR`
- `TPT_SCRATCH_BAND_USD` (default 1.0)
