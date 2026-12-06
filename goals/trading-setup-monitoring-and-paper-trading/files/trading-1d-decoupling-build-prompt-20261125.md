# Prompt: Build 1D triggers + line decoupling

## Context

Two related pieces of trading work, described in the understanding file at `~/workspace/goals/trading-setup-monitoring-and-paper-trading/files/trading-1d-decoupling-understanding-20261125.md`. Read it in full before doing anything. The skill at `~/workspace/custom-skills/local-trading/SKILL.md` is the source of truth; if the understanding file and the skill disagree, the skill wins.

**Note: the assessment is already done.** The Trader agent tested the gateway live on Nov 25 and answered the assessment questions directly (native daily bars, settlement close, native 4h bars, MCL). There is no separate assessment report to wait for; proceed straight to the build. The live findings are summarized below and in the understanding file.

**Piece 1: 1D close triggers.** A setup whose trigger fires on a 1d close (e.g. a 1d close breaking a trend line).

**Piece 2: line decoupling.** The setup carries two timeframes instead of one: a line timeframe (where the line is drawn) and a trigger timeframe (whose closes fire the entry). They combine: a 1d line with a 1h trigger (early entry on a daily line), or a 4h line with a 1d trigger.

## Live gateway findings (Nov 25, tested by the Trader agent; do not redo)

- **Native daily bars exist (IBKR).** `GET /iserver/marketdata/history?conid=...&bar=1d&outsideRth=true`. MES Dec26 (conid 815824257): 300 rows, ~14 months back (first 2025-09-21). MCL Jan27 (conid 666754638, NYMEX, multiplier 100): 504 rows, ~2 years back (first 2024-11-27). Session-aligned (bars open 18:00 ET). Median gap 24.0h. **Use native daily bars for 1d triggers. Do NOT build 1d buckets from 1h bars.**
- **The daily close is the settlement, not the session close.** Verified on both MES and MCL across multiple sessions: open, high, and low match the 1h session bars exactly, but the close differs every time (e.g. MES Nov 24: daily close 7195.75 vs 1h session close 7187.50). MES settles 4:00 PM ET (VWAP of the last 30 seconds before 4:00 PM ET); the session runs to 5:00 PM ET. Crude settles 2:30 PM ET (session to 5:00 PM ET). The 1d trigger therefore evaluates on the settlement close.
- **Native 4h bars exist (IBKR).** `bar=4h`. MES: 1000-row cap, ~5.5 months back (first 2026-05-07 for period=1y). Median gap 4.0h. **Switch the 4h source from aggregated 1h bars to native 4h bars.** This extends the 4h line cap from ~2 months (aggregated from 1h) to ~5.5 months. Verify alignment first: the native 4h OHLC must match the aggregated 1h buckets for the same periods (same ET session grid: 18:00, 22:00, 02:00, 06:00, 10:00, 14:00 ET). If any bucket mismatches, report it and do not switch.
- **1h cap unchanged.** 1h history is capped at ~1000 bars (~2 months). This is why native 4h and native 1d matter: they are the only way a 4h or 1d line reaches back further than 2 months.
- **MCL is on NYMEX, not CME.** The secdef search for MCL returns a FUT section on NYMEX (underlying conid 500567051). The checker's conid resolution filters for CME only; for MCL it must also accept NYMEX. This is a known gap, not a blocker for the MES build, but note it if the build touches conid resolution.
- **Weekly bars are calendar-aligned, not session-aligned** (`bar=1w` opens Monday 00:00 UTC, not Monday 18:00 ET). 1w is out of scope for this build; do not build it.

## Design (from the understanding file and the skill)

### 1D triggers

**IBKR.** Use native daily bars (`bar=1d`). Add "1d" to `TRIGGER_TIMEFRAMES` and a branch that finds the last closed 1d bar. The daily bar opens 18:00 ET; its close is the settlement (4:00 PM ET for MES, 2:30 PM ET for crude). Anchor check support for 1d (verify anchors against the 1d bars). Line counting for 1d (count actual 1d bars between anchor and target, per the actual-bar counting fix of Nov 25; never timestamp hours). Handle holidays and early closes (truncated days are expected, not a data fault; do not trade a truncated bar). The 1d line rule still applies (see below).

**Bitunix.** The checker already accepts 1d (native "D"). Verify it live on a throwaway 1d setup (flat line, no entry): the last closed 1d bar, the line value, the trigger/no_trigger status. If it works, no code change is needed on Bitunix for 1d; document the verification. Crypto is 24/7, so the market-close rule never applies there and a 1d trigger can auto-enter normally.

**Rules already in the skill (enforce them, do not re-decide them).**
- Market-close rule (§4 entry flow step 3): if the triggering bar's close coincides with the market close (the session end), do NOT auto-enter; notify in the Trader chat (plus a one-line note to the main chat) that the setup triggered at market close and requires manual entry; leave the setup in `watching`. The trigger event is consumed (watermark advances), one-time notification, no retry attempt. This applies to ANY trigger timeframe (4h, 1h, 30m) whose triggering bar closes at the session end, not just 1d. MES closes 17:00 ET (halt; next session 18:00 ET); stocks close 16:00 ET (next session 9:30 AM ET).
- **Settlement exception (futures only, Nov 25, in skill §4 step 3, PENDING a gateway test Mon Nov 30):** a futures trigger or exit evaluated on the settlement close does NOT hit the market-close rule, because the market is still open when the settlement is known (MES: 4:00 PM ET settlement, session to 5:00 PM ET; crude: 2:30 PM ET settlement, session to 5:00 PM ET). The monitor may enter or exit at the next run after the settlement time. **Gate this exception on the Monday test.** A one-time cron (`settlement-availability-test`, Mon Nov 30 1:05 PM PT / 4:05 PM ET) checks whether the gateway exposes the settlement in the forming daily bar at settlement time. Implement the exception in code, but mark it clearly as pending that test: the monitor must NOT use the exception path until the test confirms the gateway exposes the settlement in the forming bar. If the test finds it does not, the exception stays inactive and 1d futures triggers stay manual-entry. Document the gate in the skill and in your report. Stocks have no settlement separate from the close (4:00 PM ET is both), so the rule still applies to stocks.
- 1d line rule (§6): when the trigger is a 1d close, the line must be on 4h or higher (4h, 1d, or 1w). A 1d close breaking a 1h or 30m line is noise. Enforce at setup creation: a 1d trigger with a line below 4h is refused, not evaluated.
- Max_wait for 1d is already defined (2 weeks). The exit is independent of the trigger timeframe and needs no change.

**1w.** Out of scope. The weekly bars are calendar-aligned (Monday 00:00 UTC), not session-aligned, so 1w needs a separate alignment decision. Leave it as a follow-up and say so in the report.

### Native 4h bars (IBKR)

Switch the 4h source from aggregated 1h bars to native `bar=4h` bars. Verify alignment first (native 4h OHLC must match the aggregated 1h buckets for the same periods on the ET session grid). This extends the 4h line cap from ~2 months to ~5.5 months. The 4h exit and 4h trigger branches use the native bars after the switch. If the alignment check fails on any bucket, report the mismatch, keep the aggregated 1h source, and do not switch.

### Line decoupling

**Schema change.** The setup carries two timeframes: `line_timeframe` (where the line is drawn, e.g. 1d/4h) and `timeframe` (the trigger timeframe, whose closes fire the entry, e.g. 1h). The existing `timeframe` field keeps its meaning as the trigger timeframe; `line_timeframe` is new. When `line_timeframe` is absent, it defaults to `timeframe` (the current coupled behavior), so every existing setup keeps working unchanged. A setup with a line must have both; a market-entry or limit-entry setup has no line and no `line_timeframe`.

**Line math.** The line keeps its own timeframe: anchors are on the line timeframe, the slope is per line-timeframe bar, the anchor check verifies on the line timeframe. The trigger evaluates the line value at each close of the trigger timeframe: compute the line's value at a trigger-timeframe close using the line's slope per line-timeframe bar, counting line-timeframe bars to that instant. A trigger-timeframe close that falls mid-line-timeframe-bucket evaluates the line value interpolated along the ray at that instant (a straight ray, not a step function; this matches how TradingView draws it). Document the interpolation rule in the skill.

**What does not change.** The exit is already independent (its own timeframe) and is untouched. The entry flow (idempotency, pairing check, placement guard, cap, retry), the exit evaluation, the watermark, the report format, and the Bar line rule are untouched. The 1d line rule still applies in the decoupled world (a 1d trigger needs a line of 4h or higher, regardless of which timeframe the line is on).

**Backwards compatibility.** Every existing setup file (which has only `timeframe`) must keep working exactly as before, with `line_timeframe` defaulting to `timeframe`. The two live setups (`mes-long-tp7225-20261125.json`, `btc-long-tp60600-20261125.json`) are market entries with no line; they must be untouched by this change.

## Build order

1. IBKR 1d trigger on native daily bars (whitelist, branch, anchor check, line counting). No aggregation; the daily close is the settlement.
2. Native 4h bars for IBKR (alignment check, then switch from aggregated 1h; extends the 4h line cap to ~5.5 months).
3. Bitunix 1d verification (throwaway only; code change only if the verification fails).
4. Enforce the market-close rule and the 1d line rule in code (they are skill-only today), with the settlement exception implemented but gated pending the Monday Nov 30 gateway test.
5. Line decoupling (schema, line math, interpolation, default behavior).
6. Skill updates (§1 schema and line rules, §4 entry flow, §5 Bitunix checker, §6 IBKR checker).

## Skill updates

Update the skill to document: the `line_timeframe` field and its default; the line-value-at-trigger-close rule including interpolation; native daily bars for 1d (settlement close) and native 4h bars (5.5-month lookback); the Bitunix 1d verification; the enforcement of the market-close rule and the 1d line rule; the settlement exception and its Monday-test gate. Do NOT restate rules in the cron body; the cron body stays a pointer to the skill.

## Verification (read-only evaluations plus throwaways; no live orders)

1. **IBKR 1d trigger.** A throwaway 1d setup with a flat line: the checker finds the last closed 1d bar (native daily bar), computes the line value, and reports trigger/no_trigger correctly. Verify the daily close used is the settlement (compare against the 1h session bars for the same day; the daily close must differ from the 5:00 PM ET session close and sit near the 4:00 PM ET price). Verify a truncated day (holiday/early close) does not trade.
2. **Native 4h alignment.** Compare native 4h OHLC against the aggregated 1h buckets for the same periods. They must match on every bucket. If any bucket mismatches, report it and do not switch.
3. **Bitunix 1d trigger.** A throwaway 1d setup: the checker evaluates a 1d trigger correctly on native "D" bars.
4. **1d line rule.** A throwaway 1d trigger with a 1h line is refused at creation with a clear error. A throwaway 1d trigger with a 4h line is accepted.
5. **Market-close rule.** A throwaway setup whose trigger fires on a session-closing bar (1d, or a 4h bar closing at 17:00 ET) is notified as requiring manual entry, not auto-entered, and stays in `watching`.
6. **Settlement exception gate.** The exception code path exists and is clearly gated on the Monday Nov 30 test result. Verify the gate is in place (the monitor does not use the exception path until the test confirms). Do not claim the exception is active; it is pending.
7. **Decoupling.** A throwaway decoupled setup (1d line, 1h trigger): the checker evaluates the line value at a 1h close correctly (interpolated), the anchor check verifies on the 1d timeframe, and a 1h close over the line value triggers. A throwaway coupled setup (no `line_timeframe`) behaves exactly as before.
8. **Interpolation check against TradingView (the user to verify manually).** For the decoupled throwaway, report to the Trader chat the exact 1h bar (timestamp in PT and UTC) and the checker's computed line value at that bar's close, and ask the user to pull up the 1h chart, find the line, and read its value at that bar. The user has offered to do this check manually. Do not call the interpolation verified until the user confirms the checker's value matches what he reads on the chart (within a point or two). If it does not match, report the discrepancy with both numbers and do not proceed to call the decoupling done.
9. **Live setups unchanged.** Run the checker on the two live setups and confirm `exit_hit` is still false with the same exit prices and watermarks, and their files are unmodified.
10. **No throwaway setup files remain.** No orders placed, no live setup files modified.

## Constraints

- Do not place, cancel, or modify any order. Do not modify any live setup file.
- Do not change the exit evaluation, the watermark, the report format, or the Bar line rule.
- Do not restate rules in the cron body; the cron body stays a pointer to the skill.
- The settlement exception must not be active until the Monday Nov 30 gateway test confirms the gateway exposes the settlement in the forming daily bar. Gate it in code and document the gate.
- If the understanding file and the skill disagree, the skill wins; note the disagreement in the report.
- Report back to the Trader chat (`5238b4ce-e5ba-480f-8999-9b2a759476fc`) with what changed and the verification results. The Trader agent verifies independently before telling the user it is done.

## Files

- Skill: `~/workspace/custom-skills/local-trading/SKILL.md`
- Understanding file: `~/workspace/goals/trading-setup-monitoring-and-paper-trading/files/trading-1d-decoupling-understanding-20261125.md`
- IBKR checker: `~/workspace/custom-connectors/custom.ibkr/bin/check_setup.py`
- Bitunix checker: `~/workspace/custom-connectors/custom.bitunix/bin/check_setup.py`
- Live setups (read-only for verification; do not modify): `~/workspace/custom-connectors/custom.ibkr/setups/mes-long-tp7225-20261125.json`, `~/workspace/custom-connectors/custom.bitunix/setups/btc-long-tp60600-20261125.json`
