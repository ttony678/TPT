# Journal app

The read-only journal web app. Runs on the journal host, public URL, no
login, no secrets, no write endpoints. Standard library only.

## Files

- `app.py` — the HTTP server. Routes: `/trades`, `/trade/<id>`,
  `/messages`, `/message/<id>`, `/stats`, `/images/<file>`. Reads the
  synced data dir on every request, so a new sync is visible without a
  restart. Run: `python3 -m journal.app` (from the repo root).
- `render.py` — server-side views matching the Direction B mockup
  (`docs/journal-mockup-b.html`). Same CSS and structure, real data.
  The Messages tab shows only the message log; the outbox schema lives
  in the design doc only.
- `lib.py` — the shared trade helpers (leverage, margin, test-trade
  rule, outcome, message bodies). Also used by the outbox jobs, so the
  rules never drift between the two deployments.
- `store.py` — loads the synced setup files, the outbox mirror, and the
  sync metadata. Read-only.
- `config.py` — data dir, host/port, staleness. Env-overridable:
  `TPT_JOURNAL_DATA_DIR` wins; else `$TPT_HOME/journal` when
  `TPT_HOME` is set (local mirror, ADR-0025); else the journal
  host default `/opt/journal/data`.
- `tests/test_journal.py` — renders the real setup files and a real
  backfilled outbox through the actual HTTP server.
- `tests/test_lib.py` — the trade helpers, including the margin rule
  against the real setup files (5 shown, 20 hidden).

## Data it reads (written by the sync job)

- `setups/` — setup JSON files + chart images (active and completed/).
- `outbox.db` — a mirror of the agent VM's outbox, opened read-only.
- `bitunix-defaults.json` — the global leverage defaults, for the
  margin / test-trade rule.
- `synced.json` — the last sync time and counts, for the header.

## Rules baked in

- Test trades (margin under $10, the "at or around $20" tolerance) are
  hidden from Trades and excluded from Stats.
- Outcome is price-based: entry vs exit, scratch within ±0.10%
  direction-adjusted price move. Fees and net realized P&L never
  decide win/loss/scratch (Stats counts included); they stay
  separate fields.
- Size and P&L stay visible here (Realized line, Stats, trade detail)
  but never go out in published messages.
- Unentered setups show as "Never entered". Bitunix only, no IBKR in v1.
- Entry and exit prices are shown; fees live elsewhere, not in the P&L.
