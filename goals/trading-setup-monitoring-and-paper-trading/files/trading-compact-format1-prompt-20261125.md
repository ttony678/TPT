# Build prompt: Compact message Format 1 — labeled states + conditional venue health

## Context

The user asked to update the monitor's compact report (the Trader chat report, skill §4). The current format has two problems he named: the three states (exits, in-progress, waiting) are only implied by their position in the message (line 1 is exits, line 2 is in-progress, line 3 is waiting), and venue health only shows up as an event line when something breaks — there is no consistent health indicator. He proposed adding explicit LIVE / EXIT / WAIT states and incorporating venue health, then the transactions as a list, and asked for three format proposals. He picked **Format 1 (labeled lines)** with one change: **if both venues are ok, the health line is omitted entirely** (no health line, no placeholder). This prompt implements that chosen format.

The skill is the single source of truth: `~/workspace/custom-skills/local-trading/SKILL.md`. Read it in full before starting, especially §4 (Monitor loop, Reporting — compact format). The monitor is the cron `trading-monitor` (every 30 min at :01 and :31 PT, delivery to the Trader chat). The checkers and the state machine are untouched by this build.

## What to build

Change the monitor's compact report rendering to Format 1 (labeled lines) with the conditional health line. This is a **reporting-format change only**. Do not change the checkers, the state machine, the entry/exit evaluation, the monitor loop, the cron body or schedule, the heartbeat, or the main-chat one-liners.

### The new report shape

The report is: an optional health line, then the labeled state lines, then a blank line, then one detail block per transaction, in the same order as the state lines, with a full empty line between blocks.

```
EXIT: BTC LONG (W)
LIVE: MES LONG
WAIT: BTC LONG @59500 waiting

**BTC long closed (W) — Bitunix**
Bar: 1h, Wed 3:00 PM - 4:00 PM PT, spot→perp basis +22.40
Entry: 59045.2, Close: 59408.1
Realized: +0.1215 USDT

**MES long — IBKR**
Bar: 1h, Wed 3:00 PM - 4:00 PM PT
Entry: 7191.872
TP: 7225 (+33.1)
Unrealized: +137.61 (paper)

**BTC long — Bitunix (waiting)**
Limit: 59500
TP: 60600 (+469.4)
Status: limit order placed, waiting for fill
```

### The health line (conditional — the key rule)

- **If both venues are ok, the health line is omitted entirely.** No health line, no placeholder, no "all ok" line. The report starts directly with the state lines. This is the user's explicit call (Nov 25): when everything is healthy, the health line is noise and does not appear.
- **If at least one venue is not ok, the health line appears as the first line of the report** (before the state lines), showing the status of BOTH venues, so the user can see which is down and that the other is fine. Format: `IBKR <status> · Bitunix <status>`.
  - Example (IBKR session dead): `IBKR DOWN since 4:21 PM · Bitunix ok`
  - Example (Bitunix signer down): `IBKR ok · Bitunix DOWN since 2:05 PM`
  - Example (IBKR bar feed stale/blind): `IBKR blind 45m · Bitunix ok`
- **What counts as "ok" vs "not ok" for each venue** (use the monitor's existing connectivity check, §4 run order — connectivity first):
  - **IBKR ok** = the accounts endpoint returns the account (session alive) AND the bar feed for its classes is fresh (newest closed bar no more than one interval old). **Not ok** = the session is dead (401), the accounts endpoint is unreachable, or the bar feed is stale/blind.
  - **Bitunix ok** = the signer responds AND the bar feed for its classes is fresh. **Not ok** = the signer is unreachable or the bar feed is stale/blind.
  - A venue that is unreachable is `DOWN since <time>` where the time is when the monitor first observed it down (the first run that found it unreachable), in PT, e.g. `DOWN since 4:21 PM`. A venue whose bar feed is stale but whose API is reachable is `blind <duration>` where the duration is how long it has been blind, e.g. `blind 45m`. Use the monitor's existing blindness tracking (§4 blind class) for the duration. If a venue is both unreachable and blind, `DOWN` wins (unreachable is the stronger signal).
- **Positions on a down venue are marked unverified.** When a venue is not ok, any position on that venue that the monitor could not verify this run is marked `(unverified)` in its state line (e.g. `LIVE: MES LONG (unverified)`) and in its detail block (an "Unverified this run" line, or the existing unverified wording — keep whatever the monitor already uses for this, do not invent a new block shape). Positions on a healthy venue are unaffected. This is the existing behavior for an unverified position; the format change only adds the `(unverified)` marker to the state line so it is visible at a glance.

### The state lines (labeled, in order)

Three labeled lines, in this order: `EXIT`, `LIVE`, `WAIT`. Each line is `STATE: <comma-separated tickers>` using the existing succinct wording:
- `EXIT: BTC LONG (W)` — each position that closed this run as `Ticker DIRECTION (W)` / `Ticker DIRECTION (L)`, comma-separated, direction first then win/loss (unchanged from the current Succinct Exits line).
- `LIVE: MES LONG` — each in-progress position as `Ticker LONG` / `Ticker SHORT`, comma-separated (unchanged from the current Succinct In Progress line).
- `WAIT: BTC LONG @59500 waiting` — each waiting limit order as `Ticker DIRECTION @LIMIT waiting`, comma-separated (unchanged from the current Succinct Waiting line).
- **Omit a state line when it has nothing** (same as today: no exits means no EXIT line, no live positions means no LIVE line, no waiting limit orders means no WAIT line). The order is always EXIT, then LIVE, then WAIT.
- If none of the state lines has anything (nothing closed, nothing in progress, nothing waiting, nothing else happened), stay silent — **except** that the health line rule still applies: if a venue is not ok, the monitor speaks (it reports the venue health and the blindness, per the §4 reporting culture "speak by default" and the blind-class rule "blindness is loud"). So a run with no positions but a down venue still produces a report consisting of the health line (and any blind-class event lines), not silence. A run with no positions and both venues ok stays silent, as today.

### The detail blocks (unchanged shape, ordered by state)

One friendly block per transaction, **exits first, then live, then waiting, in the same order as the state lines**, with a full empty line between blocks. The block shapes are unchanged from the current §4 format:
- Closed block: `**Ticker direction closed (W/L) — Venue**` with a Bar line, Entry/Close and Realized.
- In-progress block: `**Ticker direction — Venue**` with a Bar line, Entry, TP and SL (omit absent levels, signed distance in parentheses), and Unrealized P&L.
- Waiting block: `**Ticker direction — Venue (waiting)**` with Limit, TP (omit if no target), Exit (omit if no exit), and Status ("limit order placed, waiting for fill").
- The Bar line, the signed distances, the spot→perp basis on crypto blocks, and the waiting-block wording are all unchanged. Do not change any block content; only the state lines above them and the conditional health line are new.

### Entries, failures, expiry, cap skips, blind classes, pairing refusals (unchanged)

These are still included as a compact event line in the same run report, plus a one-line note to the main chat, exactly as today (§4). The health line does not replace the blind-class event line: when a class is blind, the monitor still reports it as an event line with how long it has been blind (per the §4 blind-class rule), AND the health line shows the venue as `blind <duration>`. Both appear; they are not duplicates, they are the same fact in two places (the health line for the at-a-glance status, the event line for the detail).

### What does NOT change

- The heartbeat (daily 20:01 PT, `Heartbeat: alive, N watching, M in trade`) is unchanged. Do not add venue health to the heartbeat.
- The main-chat one-liners (entries, closes, failures, expiry, cap skips) are unchanged.
- The state machine, the checkers, the entry/exit evaluation, the monitor loop, the cron body and schedule, and the "speak by default / silent only when everything is verifiably normal" reporting culture are unchanged. The only change is the report rendering (the health line and the labeled state lines).
- The friendly setup-list format (§1) is unchanged (it is a different format from the compact run report).

### Skill updates

Update the skill §4 Reporting — compact format section to document the new shape:
- Replace the current succinct-message description (two lines by default, three when a limit order is waiting, positional) with the labeled state lines (`EXIT:`, `LIVE:`, `WAIT:`) in that order, each omitted when empty.
- Document the conditional health line: omitted entirely when both venues are ok; shown as the first line when at least one venue is not ok, format `IBKR <status> · Bitunix <status>`, with the status values (`ok`, `DOWN since <time>`, `blind <duration>`) and what counts as ok/not ok for each venue (per the connectivity check).
- Document the `(unverified)` marker on the state line for positions on a down venue.
- Document that a run with no positions but a down venue still reports (health line + event lines), while a run with no positions and both venues ok stays silent.
- Update the report-shape example in §4 to the new format (the example above, with the health line shown in a venue-down variant and omitted in the both-ok variant). Keep the existing block-shape documentation unchanged.
- Record that this format landed Nov 25 (Format 1, the user's pick) and that the health line is omitted when both venues are ok (his explicit call).

## Verification (all must pass)

Report each check with the exact result. Do not place any live orders. Do not modify any live setup file. Use throwaway setup files and delete them after. The live BTC setup `btc-long-tp61000-20261125.json` (price entry, watching, trigger 60810) is live — do not modify it, do not place an order for it, and do not treat its `no_trigger` as an error.

1. **Both venues ok → no health line.** Render a report for a run where both venues are ok and there is at least one live position and one exit. Confirm the report has NO health line (the first line is a state line, e.g. `EXIT:`), the state lines are labeled (`EXIT:`, `LIVE:`, `WAIT:`) in that order, and the detail blocks follow in the same order with a full empty line between them. Show the exact rendered report.
2. **One venue down → health line appears.** Render a report for a run where IBKR is down (simulate the session dead / 401) and Bitunix is ok, with a live MES position that could not be verified. Confirm the first line is the health line (e.g. `IBKR DOWN since 4:21 PM · Bitunix ok`), the MES state line reads `LIVE: MES LONG (unverified)`, and the MES detail block notes it is unverified. Show the exact rendered report.
3. **All three states present.** Render a report with an exit, a live position, and a waiting limit order. Confirm the state lines appear in the order EXIT, LIVE, WAIT, and the detail blocks appear in the same order (closed block, in-progress block, waiting block). Show the exact rendered report.
4. **Only some states present.** Render a report with only a live position (no exits, no waiting). Confirm only the `LIVE:` line appears (no `EXIT:` or `WAIT:` line), and only the in-progress block follows. Then render a report with only an exit. Confirm only the `EXIT:` line appears. Show both exact rendered reports.
5. **No positions, both venues ok → silent.** Confirm a run with no positions, no events, and both venues ok produces no report (silent), same as today.
6. **No positions, one venue down → speaks.** Confirm a run with no positions but IBKR down produces a report consisting of the health line (and the blind/down event line), not silence. Show the exact rendered report.
7. **Live setup untouched.** Confirm the live BTC setup `btc-long-tp61000-20261125.json` is unchanged (status `watching`, trigger_price 60810, no orders placed), the setups dirs hold only the live setup (no throwaways), and no orders were placed. Confirm the MES setup (closed_tp, in completed/) was not touched.
8. **Skill docs.** Confirm §4 documents the labeled state lines, the conditional health line (omitted when both ok, shown when a venue is not ok, with the status values and the ok/not-ok definitions), the `(unverified)` marker, and the no-positions rules (silent when both ok, speaks when a venue is down). Confirm the heartbeat, the main-chat one-liners, the block shapes, the state machine, and the friendly setup-list format (§1) are unchanged. List the skill sections changed.

## Constraints

- Do not place any live orders. Do not modify any live setup file. Do not delete any setup file. Use throwaway setup files for all checks and delete them after.
- Do not change the checkers, the state machine, the entry/exit evaluation, the monitor loop, the cron body or schedule, the heartbeat, or the main-chat one-liners. This is a reporting-format change only.
- Do not change `SETTLEMENT_EXCEPTION_ACTIVE`.
- The build agent reports back with the checks numbered 1-8, each pass/fail with the exact rendered report or result, and the skill sections changed. The Trader agent independently verifies before telling the user it is done.
