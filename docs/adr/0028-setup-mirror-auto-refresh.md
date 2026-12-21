# ADR-0028: Setup mirror auto-refresh; stale is labeled, never silent

Date: 2026-12-20. Status: accepted (Tony, Dec 20 2026).

## Context

The Chart Space runs on a separate host with its own filesystem
and DB (ADR-0026 platform fact): it cannot see
`$TPT_HOME/setups`, so the Manage pane reads setup rows the
agent mirrors into the Space DB (`tpt_setups_rows.py` on the VM
-> `importTptSetups`). That bridge refreshed only when someone
tapped Sync in the pane. Between taps the mirror aged silently:
the pane labeled it with an import time and nothing else, so a
setup created, edited, filled, or closed after the last import
simply did not show, with no signal that the list was old.
Tony approved auto-refresh after monitor/setup changes.

## Decision

- **Canonical source hash** (`lib/setup_mirror.py`): sha256 over
  the active setup files (top level of `setups/<venue>/`,
  terminal statuses excluded because the pane never shows them,
  unreadable files included because they change the unreadable
  count), over the exact raw bytes, length-framed and sorted.
  Every path that announces or formats the mirror hashes
  through this one module, so hashes are comparable across
  monitor, CLIs, rows payload, and pane.
- **Freshness metadata rides the payload**: the rows script
  prints `generated_at` / `source_hash` / `trigger` beside the
  rows (hash of the exact bytes formatted, no re-read);
  `importTptSetups` preserves them (back-compat: a payload
  without them still imports, labeled unknown) and
  `listTptSetups` returns them as `generatedAt` / `sourceHash`
  / `trigger` for both the files and mirror sources.
- **Refresh announcements at every mutation point**: the
  monitor handoff carries `setup_mirror {source_hash,
  generated_at, trigger, refresh_needed, previous_source_hash,
  marker_updated}` computed after the run's mutations; the
  create/edit/close CLI results carry the same verdict, and
  the close CLI's queued handoff carries it too. The report
  text and run log are untouched (goldens byte-identical); the
  verdict rides machine outputs only.
- **Marker dedupes announcements**: `$TPT_HOME/state/
  setup-mirror.json` records the last hash a refresh was
  announced for. A live monitor run and a successful CLI
  mutation record a changed hash; dry-runs and refusals never
  mark. `refresh_needed` is hash != marker (corrupt/absent
  marker reads as needed, never assumed fresh).
- **Agent refreshes same turn**: after a monitor handoff with
  `refresh_needed`, and after every successful create/edit/
  close, the agent runs the rows script (with the matching
  `--trigger`), passes its output verbatim to
  `importTptSetups`, and verifies the imported `sourceHash`
  matches the announced `source_hash`. A mismatch is a failed
  sync, reported, never called fresh.
- **Pane labels and self-heals**: the Manage header shows
  mirrored time + short hash; a mirror older than 35 minutes
  (the monitor cadence is 30) or with missing hash/generatedAt
  is labeled STALE in the header and a banner, and opening
  Manage auto-requests one sync per stale snapshot through the
  existing deduped `requestTptSetupsSync`. A direct files read
  is fresh by construction. Manual Sync remains.

## Alternatives discarded

- **Poll/import on a new cron**: another schedule to own, and
  it still races the mutation it is refreshing for. The
  mutation points already know; announce there.
- **Marker as proof of import**: the marker is written by the
  announcer before the agent imports, so it cannot prove the
  Space DB updated. Proof is the hash verification after
  import; the pane's stale label is the backstop when an
  announcement is missed. Pretending otherwise would rebuild
  the silent-stale bug with better paperwork.
- **Hash only displayed fields**: a second formatter to keep in
  step with the rows, drifting exactly when it matters. Raw
  bytes are canonical; a watermark-only save announcing a
  refresh is harmless (display-only import, idempotent).
- **Shared filesystem / symlink**: impossible on the Space host
  (ADR-0026); the explicit bridge stays until TPT-hosted
  charting reads `$TPT_HOME/setups` directly, at which point
  this mirror and ADR delete together.

## Tradeoffs accepted

- A missed announcement (agent down, import failed) leaves the
  marker ahead of the mirror until the pane's 35-minute stale
  label + auto-request, or the next change, re-triggers. The
  stale is visible the whole time; that is the point.
- Refresh imports happen on watermark-only file changes too.
  Cheap, idempotent, display-only; correctness over frugality.
- The hash covers file bytes, so it says "same snapshot", not
  "same displayed rows". Two byte-different files with identical
  rows announce a refresh that changes nothing visible.

## Consequences

- Setup files stay truth; the mirror stays display-only. No
  venue, order, or setup-file write is added anywhere.
- `skill.md`, `monitor-runbook.md`, README, and the chart docs
  carry the same-turn refresh instruction; the runbook stays
  lean (procedure only, ADR-0014).
- Tests: `execution/tests/test_setup_mirror.py` (hash, marker,
  rows payload, monitor handoff, create/edit/close triggers),
  client freshness tests in `manage.test.ts`, report goldens
  unchanged, incident entry for the silent-stale mirror.
