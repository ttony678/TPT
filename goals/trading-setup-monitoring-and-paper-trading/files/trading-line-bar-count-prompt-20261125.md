# Prompt: Fix line-value bar counting — count actual bars, not timestamp hours (Nov 25, 2026)

Give this prompt to one agent (the agent building the trading system, or a fresh agent with access to this workspace). One agent owns the whole pass. Do not split it across agents: the skill and the checkers drifted before precisely because they were edited in separate passes by different agents.

## Context

The user trades per-setup plans. A setup is a JSON file that authorizes one trade. The trading skill is the single source of truth: `~/workspace/custom-skills/local-trading/SKILL.md`. Read it in full at the start and follow it exactly. It carries the setup schema, the evaluation rules, the state machine, the entry and exit flows, the report format, and the safety invariants. Do not restate its rules here; if this prompt and the skill ever disagree, the skill wins.

Setup files are the source of truth for trades: `~/workspace/custom-connectors/custom.bitunix/setups/*.json` and `~/workspace/custom-connectors/custom.ibkr/setups/*.json` (top level only; never read `setups/completed/`). Never invent a trade.

Live positions right now (do NOT touch these): MES long on IBKR paper (`mes-long-tp7225-20261125.json`, in_trade, entry 7191.872, TP 7225, exit 30m close below 7168, a price level, not a line) and BTC long on Bitunix real money (`btc-long-tp60600-20261125.json`, in_trade, entry 60130.6, TP 60600, exit 30m close below 59635, a price level, not a line). Test with throwaway setups only. Neither live setup uses a line, so neither is affected by this bug — but verify that anyway.

## The bug (verified live Nov 25)

The IBKR checker computes a line's value at a bar as `anchor_price * exp(slope * bars)`, where `bars = (bar_timestamp - anchor_timestamp) / bar_seconds`. That counts **calendar hours**, including hours during which no bar printed: the daily 17:00–18:00 ET halt, weekends, and holidays. TradingView's ray counts by **bar index** — only the bars that actually printed. The slope in the setup file is per bar index (computed from TradingView bar numbers), so the checker applies too much slope and the line falls too fast.

Verified live Nov 25 with the MES downtrend ray (the worked example from the spec, now confirmed by the user's screenshot):
- Anchors: #1 7669.25 @ Nov 13 13:00 UTC (bar high, verified), #2 7440.75 @ Nov 19 11:00 UTC (bar high, verified). Both anchors match exact OHLC values to the cent — the anchor timestamps are correct; only the extrapolation is wrong.
- Slope: -0.00033714 per bar (from the 90-bar difference: bar 107 to bar 197 on the user's chart; the absolute bar numbers shifted from 131/221 as the chart view changed, but the 90-bar difference is the same).
- The checker computed the line value at the Nov 25 21:00 UTC bar (1:00–2:00 PM PT, close 7195.75) as **7064.3**.
- TradingView's ray reads **~7190** at that bar (the user's reading from the screenshot).
- Error: **~126 points**. The checker counted 154 hours from anchor 2 to the target bar, but only ~102 bars actually printed; the extra ~52 hours are halt and weekend hours that never had a bar.

The anchor check is unaffected (it verifies anchors against actual bars, which is correct). The bug is only in the line-value extrapolation. The Bitunix checker uses the same timestamp formula, but crypto trades 24/7 with no gaps, so hours equal bars there and it is unaffected — verify that claim, do not change the Bitunix checker unless you find a gap case.

## The fix

Count **actual bars**, not timestamp hours. The line value at a bar must be computed from the number of bars that exist in the venue's history between the anchor bar and the target bar. The gateway only returns bars for times the market was open, so counting the returned bars automatically skips the halt, weekends, and holidays.

Requirements:
- The slope stays per bar index (no change to the setup schema, no change to how the slope is stored or computed at setup creation). The fix is in the counting, not the slope.
- For the trigger line: when computing the line value at the last closed bar, count the bars in the gateway history with open timestamps in (anchor2_ts, target_ts]. That count is `bars`. Then `line_value = anchor2_price * exp(slope * bars)`.
- For the exit line: the same fix. The line value at each missed bar must be computed by counting actual bars from the exit line's anchor2 to that missed bar. The exit line's slope is per bar of the exit timeframe; count bars on the exit timeframe.
- For the forming-bar line (`forming_line`): the same fix. Count actual bars from anchor2 to the forming bar's open.
- The history fetch for counting must cover the anchor. The anchor can be days or weeks back (max_wait for 1W setups is 2 months). Fetch a period long enough to include the anchor bar. If the anchor is older than the longest fetchable period, error loudly rather than silently computing a wrong count — do not fall back to timestamp counting.
- Do NOT encode the trading calendar (halt hours, weekends, holidays) analytically. Fetch the actual bars and count them. The calendar changes (holidays, early closes); the data does not lie.
- Performance: the count fetch runs on every monitor run for each setup with a line. Keep it to one history request per line evaluation (reuse the bars already fetched for the trigger/exit where possible; fetch a longer range only when the anchor is outside the already-fetched window). Do not fetch the full history on every run if a cheaper correct method exists, but correctness comes first — a slow correct count beats a fast wrong one.

## Skill documentation

Update the skill in the same pass:
- §1 line rules: state that the slope is per bar index (TradingView bar numbers) and the checker counts actual bars from the venue's history, not timestamp hours. State explicitly that timestamp-based counting is wrong for instruments with non-trading hours (MES halt, weekends, holidays) and that the checker counts the bars the venue returned.
- §5 (Bitunix checker): state that the Bitunix checker is unaffected because crypto trades 24/7 (hours equal bars), and that it was verified, not changed. If the agent does change it for consistency, document why.
- §6 (IBKR checker): document the bar-counting fix (fetch the history range covering the anchor, count bars with open in (anchor_ts, target_ts], use that count as `bars`).
- Do NOT restate the fix in the cron body. The cron body stays a pointer to the skill.

## Regression checks (must pass before reporting done)

Run these and report the result for each:
1. **The MES ray test (the bug, now fixed).** Throwaway setup with the verified anchors (#1 7669.25 @ 2026-11-13 13:00 UTC, #2 7440.75 @ 2026-11-19 11:00 UTC, slope -0.00033714, 1h). The checker must compute the line value at the Nov 25 21:00 UTC bar as **~7190 (within 5 points of TradingView's ~7190 reading)**, not 7064.3. Report the exact computed value. The anchor check must still pass for both anchors.
2. **Live MES long untouched.** The IBKR checker still reports `exit_hit: false` with `exit_price: 7168` and the same watermark. Do NOT modify the file. (Its exit is a price level, not a line, so the fix must not change its evaluation.)
3. **Live BTC long untouched.** The Bitunix checker still reports `exit_hit: false` with `exit_price: 59635` and the same watermark. Do NOT modify the file.
4. **Line-trigger throwaway still evaluates correctly.** A throwaway line-trigger setup (both venues, or IBKR at minimum) still returns `trigger` / `past_target` / `no_trigger` correctly. The line math is fixed, not broken. Use a line whose anchors are recent (no gap between anchor and target) so the old and new counting agree, and confirm the result is unchanged from before the fix.
5. **Line-exit throwaway.** A throwaway setup with a line exit (IBKR) evaluates the exit correctly: `exit_line` reported for the last closed bar, `exit_hit` false when the close is on the safe side. The exit line uses bar counting too.
6. **Gap case (the point of the fix).** A throwaway line whose anchor is separated from the target bar by a known gap (a weekend, or the daily halt) computes a line value that matches a hand-computed bar-index count. Construct the case so the expected value is known independently (e.g., pick an anchor and a target bar, count the bars between them in the gateway history by hand, compute the expected line value from the slope, and compare to the checker's output). Report the hand count, the expected value, and the checker's value.
7. **Forming-bar line.** The `forming_line` in the checker output uses bar counting (it must move with the forming bar's open, not jump by halt hours).
8. **Bitunix unchanged (or justified).** The Bitunix checker either is unchanged (with the reason: crypto has no gaps, timestamp counting equals bar counting) or, if changed, the change is documented and a Bitunix line-trigger throwaway still evaluates correctly.

## Constraints

- One agent owns the whole pass. Do not split the skill edit and the checker edits across agents.
- Do NOT modify the close-based trigger evaluation logic, the market entry flow, the limit entry flow, or the exit evaluation logic (except the bar counting inside the line-value computation). Those paths are working and live. The fix is the counting, not the flow.
- Do NOT modify the live setup files (`mes-long-tp7225-20261125.json`, `btc-long-tp60600-20261125.json`). Test with throwaway setups in the same directories (or /tmp), then delete the throwaways.
- Do NOT leave a live order or position from a test. Cancel every test order and close every test position before reporting done.
- Do NOT restate rules in the cron body. The cron body (`trading-monitor`) stays a pointer to the skill. If the skill and this prompt disagree, the skill wins.
- The skill is the single source of truth. Every behavior built here must be documented in the skill in the same pass, in the sections named above.
- Verify each regression check live and report the result for each. A check that was not run is a check that failed.

## Deferred (do NOT build in this pass)

- Multi-condition exits, multiple trigger lines per setup, price-level entry triggers, kill-switch execution, blind + no-stop, daily loss limit, notional cap, net-of-commission W/L. These are deferred as before.
- Setup creation (bar number → timestamp conversion). The bar numbers on the user's chart shift as the view changes (131/221 became 107/197); the timestamps are stable and the anchor check verifies them. Converting bar numbers to timestamps at setup creation is a separate concern, not part of this fix.
- The Bitunix PRICE exit missed-bars inconsistency (the Bitunix price exit evaluates only the last closed bar, unlike the IBKR price exit and both line exits). The user's call, as before.
