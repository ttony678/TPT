# Build prompt: Close-based price entries + Bitunix price-exit missed-bars fix

## Context

The user trades per-setup plans. The system currently supports three entry types, dispatched by which fields are present in the setup file (skill §1, entry-type dispatch):

1. `limit_price` → limit entry (order placed at creation, fills on an intraday touch)
2. `line` → line trigger (fires on a bar close beyond the line value)
3. Neither → market entry (immediate, on the user's word)

The user wants a fourth entry type: **close-based price entry**. "Enter long on a 1h close above $X" / "enter short on a 1h close below $X". This is a close-based trigger on a price level, with no line. It is NOT a limit entry (a limit fills on a touch/wick; this fires only on a close beyond the level). It is the price-level analogue of the line trigger.

Separately, there is a known gap in the Bitunix price exit: the Bitunix PRICE exit evaluates only the last closed bar for `exit_hit` and does NOT walk the missed bars, unlike the IBKR price exit and the line exits on both venues. The skill's §4 statement "exits walk all missed bars in order" is not true for the Bitunix price exit. The user has now asked for this to be fixed. Both changes go in this one build pass.

The skill is the single source of truth: `~/workspace/custom-skills/local-trading/SKILL.md`. Read it in full before starting. The checkers are `~/workspace/custom-connectors/custom.ibkr/bin/check_setup.py` (IBKR) and `~/workspace/custom-connectors/custom.bitunix/bin/check_setup.py` (Bitunix).

## Part A: Close-based price entry

### Schema

New field `trigger_price` (a number). A setup carries `trigger_price` and uses `timeframe` (the trigger timeframe, whose closes fire the entry). Example: a long setup with `trigger_price: 7200` and `timeframe: "1h"` fires when a 1h bar closes above 7200. A short setup with `trigger_price: 7200` and `timeframe: "1h"` fires when a 1h bar closes below 7200.

### Dispatch (extends skill §1)

The setup's entry type is expressed by which fields are present. Exactly one of `line`, `limit_price`, `trigger_price`, or none (market). If more than one of these three fields is present, the checker errors loudly, naming which fields are present (e.g. "setup has multiple entry types; only one of line, limit_price, trigger_price"). This replaces the existing pairwise "never both" error with a single rule covering all three. The existing error message for `line` + `limit_price` ("setup has both line and limit_price; never both") must keep working as a special case of this rule (the build must not regress the existing both-fields refusal; verify it in the regression checks).

Dispatch order:
1. More than one of `line`, `limit_price`, `trigger_price` present → error, refuse to evaluate.
2. `limit_price` present → limit entry (unchanged).
3. `line` present → line trigger (unchanged).
4. `trigger_price` present → **close-based price entry** (new).
5. None present → market entry (unchanged).

### Checker evaluation (both checkers)

For a price entry, the checker evaluates only the **newest closed bar** on the trigger timeframe (same as the line trigger; it does NOT walk missed bars for an entry). A trigger is a close that already happened and reversed is not chased; only the newest close counts.

- Long: the newest closed bar's close is above `trigger_price` → `trigger`. At or below → `no_trigger`.
- Short: the newest closed bar's close is below `trigger_price` → `trigger`. At or above → `no_trigger`.
- The checker returns `trigger` / `past_target` / `no_trigger`, the same three statuses as the line trigger.
- **Past-target rule applies** (§2): if the triggering close is already at or beyond the target, the checker returns `past_target` and there is no trade. The monitor treats it exactly like a line-trigger `past_target` (report once, `closed_past_target`).
- **Placement guard applies** (§2): the monitor re-reads the current price immediately before placing; if it has reached the target, treat as `past_target`.
- **Genuine retry applies** (§4): a failed entry retries on the next run while the checker still reports `trigger` and the placement guard passes, cap 3 attempts per trigger event, then `trigger_failed`. `no_trigger` during retry resets attempts to 0.
- **Max_wait applies** (§1, §4): measured from `created`, conditional on `timeframe` (1W → 2 months, 1D → 2 weeks, 4H/1H/30m → 2 days) unless an explicit `max_wait` is set. On expiry, `expired`, report once, move the file to `setups/completed/`.
- **Market-close rule (IBKR only, §4 step 3) applies** to price entries the same as to line triggers: if the triggering bar's close coincides with the market close (the session end), the monitor does NOT place the entry; it reports to the Trader chat (plus a one-line note to the main chat) that the setup triggered at market close and requires manual entry, and leaves the setup in `watching`. The checker must emit `market_close_trigger` for a price entry exactly as it does for a line trigger. **Settlement exception (futures only, gated) applies too:** a 1d price trigger evaluated on the settlement close does NOT hit the market-close rule, gated by the existing `SETTLEMENT_EXCEPTION_ACTIVE = False` constant; the monitor must not use the exception path until the Nov 30 test confirms it. When the gate is active and the checker evaluates a 1d price trigger on the forming bar's settlement close, the output carries `evaluated_on_settlement: true` and `market_close_trigger: false`, same as for a line trigger.
- **1d line rule does NOT apply** (there is no line). A 1d price trigger is allowed with no line restriction.
- **Pairing check (§4 step 2):** no line means no anchor check. For a price entry, `anchor_check` is `not_applicable` with the reason "Price entry, no line, no anchors" (same shape as a market entry and a limit entry). `chart_feed` is optional for a price entry: record it when the user provides it (provenance for which chart the price came from), null otherwise. The pairing check does not refuse a price entry on a missing `chart_feed` or a missing anchor check, because there is nothing to pair. The price level is evaluated against the checker's own bar source (IBKR gateway history for MES, Bitunix spot for crypto), which is the same source the user charts.
- **Trigger timeframes:** IBKR `TRIGGER_TIMEFRAMES` is `("30m", "1h", "4h", "1d")`; a price entry uses the same set. Bitunix accepts any timeframe in its `INTERVALS` (30m, 1h, 4h, 1d, 1w); a price entry uses the same set. A price entry on an unsupported trigger timeframe errors loudly, same as a line trigger.
- **Exit evaluation is unchanged.** A price-entry setup can carry an `exit` (price or line, never both) or no exit (TP-only or manual close). The exit is evaluated exactly as for any other entry type, with the exit watermark seeded at entry.

### Entry flow (monitor, §4)

On `trigger`, the monitor runs the same entry flow as for a line trigger, in the same order:
1. Idempotency first (check pending orders/positions; if already placed, set `in_trade`, do not place).
2. Pairing check (no-op for a price entry: no line, `anchor_check` is `not_applicable`; do not refuse on pairing).
3. Market-close trigger (IBKR only; see above).
4. Placement guard (§2).
5. Position cap (5 per venue).
6. Account state (leverage/margin mode from the setup file, §5/§6).
7. Place a bracket: market entry + TP + stop (per the setup; TP and stop each optional, same as a line trigger). IBKR: one POST with `{"orders": [entry, TP, stop]}`; entry MKT, TP LMT child (parentId = entry cOID), stop STP child (parentId, price in the `price` field). Bitunix: market order with TP attached via `tpPrice`/`tpStopType`/`tpOrderType` and stop via `slPrice`/`slStopType`/`slOrderType` (or after entry via the TP/SL endpoint).
8. Success → record `order_id`, set `in_trade`, report orderId, price, qty, TP. Failure → `trigger_retry`, increment `entry_attempts`, record `last_entry_error` and `last_entry_attempt`.

### Reporting (skill §4)

- **Setup-list format (§1).** For a price-entry setup, the Trigger line shows the close condition, e.g. `Trigger: 1h close above 7200` (long) or `Trigger: 1h close below 7200` (short). The Bars line IS shown for a price entry (the trigger is bar-based, so the grid matters): e.g. `Bars: 1h CME grid — closes hourly, 18:00 ET session anchor` for MES, `Bars: 1h UTC grid — closes hourly` for crypto. The Feed line is shown only if `chart_feed` is present. Target, Size, Exit (if any), and the status line follow the existing format. The status line is `Watching, <distance> from the trigger, expires <time>` where the distance is the signed gap between the current price and the trigger price (same convention as the line distance: positive = above, negative = below, in the setup's units).
- **Monitor run report (§4).** A price-entry trigger that places an order is reported exactly like a line-trigger entry (event line in the run report + one-line note to main chat). A price entry in `watching` with `no_trigger` is silent, same as a line trigger. The succinct message and detail blocks are unchanged (a price entry has no waiting state; it is either watching for a close or in_trade).

### Skill updates

Update the skill (§1, §4, §5, §6 as applicable):
- §1 schema table: add `trigger_price` (number; required only for close-based price-entry setups; absent for line-trigger, limit-entry, and market-entry setups). State the dispatch rule (at most one of `line`, `limit_price`, `trigger_price`; more than one is an error naming the fields).
- §1 entry-type dispatch: add the price-entry branch in the order above, and note that a price entry is the price-level analogue of the line trigger (close-based, not touch-based), distinct from the limit entry (touch-based).
- §1 setup-list format: add the price-entry rendering (Trigger line, Bars line, Feed line only if present, status line with distance to the trigger price).
- §4 entry flow: note that the price entry uses the same entry flow as the line trigger (idempotency, market-close rule, placement guard, cap, account state, bracket), with the pairing check as a no-op (no line).
- §5 (Bitunix) and §6 (IBKR): note the price-entry evaluation (newest closed bar only, direction rule, past-target, market-close/settlement for IBKR) and that the entry placement is the same bracket/market order as a line trigger.

## Part B: Bitunix price exit walks missed bars

### The gap

The Bitunix checker currently evaluates the PRICE exit only on the last closed bar. It does not walk the missed bars (bars that closed since the stored exit watermark). The IBKR price exit walks all missed bars, and the line exits on both venues walk all missed bars. The skill's §4 statement "exits walk all missed bars in order" is therefore not true for the Bitunix price exit. The user has asked for this to be fixed (Nov 25).

### The fix

Change the Bitunix checker (`~/workspace/custom-connectors/custom.bitunix/bin/check_setup.py`) so the price exit walks **all missed bars in order**, from the bar after the stored exit watermark to the last closed bar, exactly like the IBKR price exit and the line exits:

- `exit_hit` is true if ANY missed bar's close is beyond the level (below for long, above for short). The first such bar (in chronological order) is the exit bar; report it.
- An empty missed list means no exit (same as the other exits).
- The watermark semantics are unchanged: the exit only fires on a bar that closed after the entry (the exit watermark is seeded at entry to the last closed bar at entry time).
- The line exit on Bitunix is untouched (it already walks missed bars). The IBKR checker is untouched (its price exit already walks missed bars).
- After the fix, the skill's §4 statement "exits walk all missed bars in order" is true for every exit on both venues. Update the skill to remove the open-question note about the Bitunix price exit not walking missed bars (the note in §1/§4 that flags this as a known inconsistency and pending the user's call). Record that the fix landed Nov 25.

### Regression checks (both parts, all must pass)

Run each check and report the exact output. Do not place any live orders. Do not modify any live setup file. Use throwaway setup files and delete them after.

1. **Both-fields refusal still works.** A setup with both `line` and `limit_price` errors loudly with the existing message ("setup has both line and limit_price; never both") in both checkers (main dispatch and `--anchor-check`). This is a regression guard for the dispatch change.
2. **Multiple-entry-types refusal.** A setup with `line` + `trigger_price`, and a setup with `limit_price` + `trigger_price`, each error loudly naming the fields present, in both checkers. A setup with all three errors loudly.
3. **Price entry triggers (IBKR).** A throwaway MES price-entry setup (long, `trigger_price` below the last closed bar's close, timeframe 1h) reports `trigger`. The same setup with `trigger_price` above the last closed bar's close reports `no_trigger`. A short setup with `trigger_price` above the last closed bar's close reports `trigger`.
4. **Price entry past-target (IBKR).** A throwaway MES price-entry setup whose triggering close is already at/beyond the target reports `past_target`.
5. **Price entry triggers (Bitunix).** A throwaway BTC price-entry setup (long, `trigger_price` below the last closed spot bar's close, timeframe 1h) reports `trigger`; with `trigger_price` above, `no_trigger`. Short mirrors this.
6. **Price entry market-close flag (IBKR).** A throwaway MES price-entry setup evaluated on a bar whose close coincides with the session end carries `market_close_trigger: true` (same as a line trigger). Verify the flag is present in the output; do not place an order.
7. **Price entry no-anchor-check.** A throwaway price-entry setup (no line) reports `anchor_check` as `not_applicable` (or the equivalent) and does not refuse on pairing. The `--anchor-check` path accepts it.
8. **Bitunix price exit walks missed bars.** Construct a throwaway BTC setup `in_trade` with a price exit and an exit watermark set two bars back, where the *first* missed bar (not the last) closed beyond the exit level and the last closed bar closed back inside it. The checker must report `exit_hit: true` (the missed bar fired the exit). Then move the watermark so no missed bar is beyond the level and confirm `exit_hit: false`. This is the core regression for Part B.
9. **Bitunix price exit still correct on the last bar.** A throwaway BTC setup `in_trade` with a price exit where the last closed bar is beyond the level reports `exit_hit: true`; where it is inside, `exit_hit: false`. (Guards against breaking the common case while adding the walk.)
10. **Live setups untouched and still evaluate.** Run both live setup files through their checkers (MES long, BTC long) and confirm they still report `exit_hit: false` with the correct `exit_price` and no errors. Confirm the setup files' statuses are unchanged (`in_trade`) and no orders were placed. Confirm the setups dirs hold only the live setups (no throwaways left).
11. **Skill docs.** Confirm the skill documents `trigger_price` in §1 (schema + dispatch + setup-list rendering), the price-entry entry flow in §4, the price-entry evaluation in §5/§6, and that the Bitunix price-exit missed-bars note is removed/updated to record the fix.

## Constraints

- Do not place any live orders. Do not modify any live setup file (the two `in_trade` setups). Do not delete any setup file. Use throwaway setup files for all checks and delete them after.
- Do not change the limit-entry path, the line-trigger path, the market-entry path, or the IBKR checker, except where this prompt explicitly requires it (the dispatch rule and the Bitunix price-exit walk).
- Do not change the monitor cron body, the report format, or the heartbeat.
- Do not change `SETTLEMENT_EXCEPTION_ACTIVE` (it stays `False` until the Nov 30 test).
- The build agent reports back with the checks numbered 1-11, each pass/fail with the exact output, and the skill sections changed. The Trader agent independently verifies before telling the user it is done.
