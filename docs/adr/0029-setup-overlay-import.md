# ADR-0029: TPT setups auto-overlay the chart; stale labeled on-chart

Date: 2026-12-20. Status: accepted (Tony, Dec 20 2026).

## Context

Active TPT setups reached the Chart Space only as Manage-pane
rows (ADR-0028 mirror). Painting one on the chart meant a
hand-saved chart-local copy (Make setup Save, or the Dec 20
`importLiveTrade` for the BTC long): a second copy that could
drift from the setup file, and watching setups never painted
at all unless Tony drew and saved them himself. The setup
file is truth; the chart should show it without being told.

## Decision

- **One extractor** (`lib/setup_overlay.py`):
  `overlay_for_setup(setup)` projects entry/TP/SL/exit
  geometry only: state (live only for `in_trade`; watching
  and trigger_retry paint watching, status preserved),
  direction, timeframe, entry kind/price/line anchors +
  line-limit buffer, TP, SL, exit price/line/timeframe.
  Terminal setups project to None. No size, margin,
  leverage, quantity, or P&L field exists in the shape, so
  no renderer can paint them (emotional control by
  construction, not by client filter).
- **Mirror rows carry `overlay`** beside the Manage wording.
  Both formatters (VM `tpt_setups_rows.py`, Space privileged
  reader) call the extractor; the action/privileged schemas
  validate the shape, optional on the row so a pre-contract
  mirror still serves Manage (chart paints nothing for those
  rows; the stale label covers why). Freshness metadata is
  unchanged (ADR-0028): same hash, same announcements, same
  same-turn agent re-mirror.
- **Core first**: `render(..., tpt_overlay=...)` embeds the
  payload and `drawTptSetups` paints it; the static CLI
  builds the payload from `$TPT_HOME/setups` directly
  (`tpt_overlay_payload`, matching symbol only, terminal
  excluded, missing home labeled STALE, never silent-empty).
  The Space template ports the same drawing from its mirror
  rows; `PORTED_FROM` re-stamps in the same PR.
- **Visuals** (setup-visuals ADR): watching = direction glow
  on the entry line/price, line-limit twin at the stored
  buffer, 👁 WATCHING/RETRY badge; live = solid direction
  entry ray + blue axis entry price, no LIVE badge, TP/SL
  longer dashes, Positions toggle hides live only; TP green
  / SL red axis prices; exit amber line/price + Exit C-/C+
  badge. Anchors paint by epoch (log-price vs time), so the
  ray is timeframe-independent and extrapolates outside the
  loaded window instead of clamping.
- **Stale on the chart**: the Space mirror query runs on
  chart load and polls every 30s; a stale/unknown mirror
  paints a red STALE label on the chart itself (not only in
  Manage) and auto-requests one sync per stale snapshot.
- **No double-paint**: a chart-local live copy matching an
  imported live setup (direction + entry price + TP) is
  suppressed; the imported overlay is the one that paints.

## Alternatives discarded

- **Chart-local copies as the overlay source**: the status
  quo; drifts from setup files and needs manual import per
  trade.
- **Client-side derivation from Manage text rows**: parsing
  `entryPriceText`/`triggerText` back into geometry drifts
  exactly when wording changes. Numeric geometry crosses
  the bridge instead.
- **Fill-time-anchored live ray**: setup files store no fill
  timestamp, and `order_checked_at`/`created` are not the
  fill. The live ray spans the pane; inventing a fill point
  would paint a fact the system does not hold. (The manual
  `importLiveTrade` path keeps its exact fill anchoring for
  chart-local copies.)

## Tradeoffs accepted

- The overlay is only as fresh as the mirror; ADR-0028
  announcements + the on-chart STALE label + auto-sync are
  the mitigation, same as Manage.
- A watching setup whose entry line anchors are malformed
  paints TP/SL/exit only; geometry is never guessed.
- Duplicate suppression is exact-match on direction/entry/TP;
  a local copy edited away from the file paints beside the
  imported one, visibly, rather than being silently hidden.

## Consequences

- Setup files stay truth; the overlay is display-only. No
  venue, order, or setup-file write is added anywhere.
- When TPT-hosted charting reads `$TPT_HOME/setups`
  directly, the mirror deletes (ADR-0028) and the extractor
  feeds the renderer without the bridge.
- Tests: `execution/tests/test_setup_overlay.py`, rows
  payload overlay in `test_setup_mirror.py`, core render +
  payload builder in `chart/tests/test_analysis_chart.py`,
  client helpers in `manage.test.ts`, template check.
