# Outbox crons

The outbox jobs are deterministic scripts. They run as agent crons on
the agent VM (the schedule below, all times America/Los_Angeles), not
in the system crontab. The old `crontab.txt` (a system-crontab install
that was never used) was retired with the TPT-as-source-of-truth
migration; the agent crons are the real schedule.

## Schedule

| Job id | When | What |
|---|---|---|
| `outbox-watcher` | :10 and :40 | Reads the monitor handoff, inserts entry/exit rows. Runs after the monitor's :01/:31 runs. Idempotent and deduped. |
| `outbox-worker` | every 5 min | Sends pending deliveries via the configured publishers. Does nothing when no publisher is configured. Never resends. |
| `outbox-digest` | 20:00 daily | Inserts an 8pm holdings row, only when positions are open. Not the 20:01 monitor heartbeat. |
| (monitor job) | :01 and :31, right after the monitor run | Runs `outbox/feed.py` with the credentials file sourced, publishing the report/heartbeat to Telegram only. Not a separate cron; part of the `trading-monitor` job per `monitor-runbook.md`. |
| `outbox-sync` | :15 and :45 | Copies setups, images, defaults, and the outbox mirror to the journal host. |

## Before the first install

1. Backfill the live outbox once, so the historical entries and exits
   are in it before the watcher starts:
   `python3 ~/workspace/tpt/outbox/watcher.py --backfill`
   (Idempotent; it only inserts rows that are missing.)
2. Confirm the journal host and data dir in `outbox/config.py`
   (TPT_JOURNAL_HOST, TPT_JOURNAL_DATA_DIR). The sync will fail
   harmlessly until the journal host is reachable, but the watcher,
   worker, and digest do not depend on it.
3. The worker sends nothing until publisher credentials arrive
   (TPT_DISCORD_WEBHOOK_URL, TPT_TELEGRAM_BOT_TOKEN + TPT_TELEGRAM_CHAT_ID).
   Delivery rows are created only for channels with credentials.

## Logs

Each job runs with `TPT_HOME` set in its environment (ADR-0025)
and appends to a log in `$TPT_HOME/state/`, next to
the monitor's run logs: outbox-watcher.log, outbox-worker.log,
outbox-digest.log, outbox-sync.log. A job that fails leaves its error
there; the monitor itself is unaffected (the watcher only reads the
handoff, it never writes to the monitor).
