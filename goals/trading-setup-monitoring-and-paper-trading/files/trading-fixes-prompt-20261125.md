# Prompt: Finish the trading system fixes (evaluation follow-up, Nov 25, 2026)

Give this prompt to one agent (the agent building the new trading skill, or a fresh agent with access to this workspace). One agent owns the whole pass. Do not split it across agents: the skill and the monitor's saved instructions drifted precisely because they were edited in separate passes by different agents.

## Context

The user trades per-setup plans. A setup is a JSON file that authorizes one trade: trigger, size, target, exit. The system watches and executes exactly that. It never invents a trade.

- Trader chat: `5238b4ce-e5ba-480f-8999-9b2a759476fc` (all trade reporting goes here; main chat gets one-line notes only)
- Current skill (the governing doc today): `~/workspace/custom-skills/local-trading/SKILL.md`
- New trading spec (draft, the target the other agent is building): `~/workspace/goals/trading-setup-monitoring-and-paper-trading/files/trading-spec-draft-20261125.md` — read it in full before starting. It has 10 core rules, instrument classes, bar grids, a watermark, a schema with `chart_feed` + `anchor_check`, and a build queue (§9). Your work implements the parts of it listed below.
- Monitor cron: `trading-monitor`, every 30 min at :01 and :31 PT. Its saved instructions live at `~/workspace/goals/trading-setup-monitoring-and-paper-trading/crons/minutely/trading-monitor__interval@30m.md` (read-only copy; edit only via `cron.view` / `cron.update` with the complete revised body).
- Checkers: Bitunix `~/workspace/custom-connectors/custom.bitunix/bin/check_setup.py`, IBKR `~/workspace/custom-connectors/custom.ibkr/bin/check_setup.py`
- Setups: `~/workspace/custom-connectors/custom.bitunix/setups/` and `~/workspace/custom-connectors/custom.ibkr/setups/` (top level only; `completed/` holds finished setups)
- Current state (verified Nov 25, 11:35 AM PT): no active setups, no open positions on either venue, 5 completed setups (3 Bitunix, 2 IBKR), monitor healthy (last run succeeded, 0 consecutive failures). Bitunix available ~1312.60 USDT. IBKR paper account DUA190049, ledger flat.
- Daily heartbeat: once a day at the **20:01 PT** monitor run, the monitor posts `Heartbeat: alive, N watching, M in trade` to the Trader chat. Do not change this time. First one fires Nov 25, 8:01 PM PT.
- Parked: the prior BTC setup (`btc-1h-downtrend-20261124`, closed_exit, -0.2938 USDT). The user parked its corrected-line trigger. Do not re-flag it, do not re-arm it, do not act on it.

## How to work

- Read the current skill and the new spec draft in full before changing anything. Re-read the skill after any edit that touches it.
- The skill is the single source of truth. The monitor's saved instructions must point at the skill and carry only the schedule, never restate the skill's rules. Any place the two disagree, the skill wins and the cron body is fixed to match.
- Every fix below has an acceptance test. A fix is not done when the edit is written; it is done when the test passes. Report each item as done only with its test result. If a test cannot be run, say so explicitly and do not mark the item done.
- Do not place any real order and do not arm any setup. Test entries only on throwaway test setups in `/tmp`, deleted afterward. The only live calls allowed are read-only checks (positions, orders, history, ledger, market data).
- Do not change the monitor schedule, the heartbeat time, or any setup file. Do not delete any setup file.
- the user's standing rules that bind this work: every purchase/checkout uses his connected Gmail (not relevant here, but do not carry any other email into anything); never use em dashes in anything drafted for him; money threads close only on his word.

## P0 — live instruction bugs (do first)

### P0-1. Bitunix close side is wrong in the monitor instructions (and possibly the skill)
The cron body tells the monitor to close a Bitunix position with the "opposite side." That is wrong. Verified live Nov 25, 04:01 PT, against position history: the BTC long (positionId 2886664903245933505, position side BUY, entry 59263.3, close 58587.8) was closed with **side BUY (the position side) + tradeSide CLOSE + positionId**. Closing a short uses side SELL + tradeSide CLOSE + positionId. The side in a CLOSE order is the position's side, never the opposite side.
- Fix the cron body wording to say position side.
- Check the skill §5 close example, which shows `"side":"SELL"` without saying which direction it closes. If that example is meant for a long, it is wrong; correct it or label it as closing a short, with a matching long example.
- Acceptance: grep the cron body and the skill for "opposite side" returns zero hits; the close instruction in both places states position side, tradeSide CLOSE, positionId required. Read both back after editing and confirm.

### P0-2. Report format drift: cron body still has the old format
The skill (§4) has the new succinct format the user approved Nov 25: a two-line message (exits line first as `Ticker DIRECTION (W/L)`, direction first then win/loss; in-progress line second as `Ticker LONG/SHORT`), then a blank line, then one detail block per transaction, exits first, full empty line between blocks. The cron body still carries the old EXIT/IP format (`EXIT: BTC(W), MES(L)` / `IP: BTC LONG, MES SHORT` with `TP 59400 SL 58945.2` detail lines). The monitor follows the cron body, so the user is receiving old-format reports.
- Fix by doing P1-1 (below) properly: the cron body should point at the skill for the report format, not restate it. If a full P1-1 is not possible in this pass, at minimum rewrite the cron body's report-format section to match the skill's §4 exactly, and verify by reading both side by side.
- Acceptance: the cron body's report format and the skill's §4 describe the same format (same succinct lines, same block order, same W/L placement). Quote both in your report-back.

### P0-3. Holiday handling — Thanksgiving is tomorrow
Nov 26, 2026 is Thanksgiving (US markets closed) and Nov 27 is an early close. The system has no holiday handling, so the monitor will see truncated or missing MES bars on those days and has no way to tell a holiday truncation from a data fault.
- Minimum: add a note to the skill and the cron body stating that Nov 26-27, 2026 are market holidays/early closes, that truncated or missing MES bars on those dates are expected, and that the monitor should note them as holidays rather than reporting a data fault or trading them.
- Better (if quick): a small holiday list the checker/monitor consults before flagging a truncated bar. Do not build a full holiday calendar in this pass; the note plus the two dates is enough.
- Acceptance: the skill and cron body both carry the Nov 26-27 note; the Nov 26 08:01 PT run (or the first run after this fix) does not report a data fault for missing MES bars. If the fix lands after Nov 26, verify by inspection that the note is present and correct.

## P1 — structural fixes

### P1-1. Reconcile the monitor body with the skill (new spec build-queue item 9)
The cron body is ~200 lines restating the skill. That is why it drifted on format and close-side. Rewrite the cron body so it points at the skill and carries only the schedule, the delivery target, and the heartbeat — no restated rules, no restated report format, no restated entry/exit mechanics. Keep the heartbeat paragraph (20:01 PT) in the body since it is schedule, not rules.
- Acceptance: `cron.view` read-back shows a short body (schedule, delivery, heartbeat, pointer to the skill); the body contains no report-format section, no entry/exit mechanics, and no close-side wording. The monitor's next run after the change succeeds (check `cron.status`, 0 consecutive failures). Note: this subsumes P0-2 if done fully; if P1-1 is done, P0-2 is done by construction.

### P1-2. Breakeven guard (new spec build-queue item 8)
A position sitting exactly at its fill price reports `unrealizedpnl` 0.0 in the IBKR ledger, which the current skill and cron body read as "flat." The monitor would conclude the position closed when it has not, and misclassify the setup.
- Implement the guard in the skill and the cron body (via the P1-1 pointer): before concluding flat from `unrealizedpnl == 0`, confirm an exit order filled (TP or stop order status "Filled") or the orders are gone. If neither is confirmed, treat the position as still open and keep reporting it.
- Acceptance: write the rule into the skill; describe the exact check (ledger + TP/stop order status) in one paragraph; verify by reading the rule back. A live test is not possible without an open position at breakeven; state that explicitly in your report-back rather than claiming a live verification.

## P2 — new-spec build-queue items

Do these in order. Each one: implement in the skill, then in the checker or monitor where it lives, then verify live where possible.

### P2-1. Watermark (item 3)
Per setup per timeframe, store the `open_utc` of the last bar evaluated. Each run, fetch the last 3 bars, drop the forming bar, compare the newest closed bar's open to the watermark: same means silent, different means evaluate and write back. Entry triggers evaluate the newest bar only; exits walk all missed bars in order. This gives missed-run self-healing and visible gaps.
- Acceptance: the skill documents the watermark (fields, compare rule, entry vs exit behavior); a test setup run through the checker twice shows the second run detecting "same bar, already evaluated" (or the equivalent silent outcome) and a run with a skipped bar detecting the gap. Report the exact test output.

### P2-2. chart_feed + anchor_check schema and arming gate (item 5)
Add to the setup schema: `instrument_class`, `chart_symbol`, `chart_feed` (required, the exact TradingView feed string, e.g. `BITUNIX:BTCUSDT`, `CME_MINI:MES1!`), and `anchor_check` (required, covers both anchors: each anchor price must match an exact OHLC value on its own bar from the declared chart_feed, to the cent). Arming refuses on a chart_feed mismatch or a failed anchor_check, and reports the refusal. Backfill every existing setup; retire (move to `completed/` with status `discarded`, do not delete) any that cannot be backfilled. Never guess a chart_feed.
- The magnets assumption is already in the skill (§1): the user places anchors with TradingView magnets, so each anchor price is an exact OHLC value on its bar by construction. Use that as the basis for anchor_check.
- Acceptance: the skill documents both fields and the arming gate; the 5 completed setups are backfilled or retired with the reason recorded; a test setup with a deliberately wrong anchor fails arming with a clear refusal message (report the message verbatim).

### P2-3. Bar feed in the connectivity check, with loud blind reporting (item 6)
Add a third connectivity dependency per class: the bar feed. A class is blind when its newest closed bar is more than one interval old. A blind class trades nothing, and the monitor reports it on every run it stays blind, with the duration, overriding quiet-by-default.
- Acceptance: the skill documents the blind check and the every-run reporting rule; a test that simulates a stale feed (or a read of the checker error path) shows the blind report. Report the exact output.

### P2-4. Timeframe-conditional max_wait defaults (new spec §5)
Replace the single 48h default with: 1W → 2 months (~8 closes), 1D → 2 weeks (~14), 4H/1H/30m → 2 days (12/48/96). An explicit max_wait in the setup file always wins.
- Acceptance: the skill documents the table; the monitor's expiry check uses the setup's timeframe when no explicit max_wait is present. Verify by reading the skill and, if the expiry logic lives in code, by a test setup with a 1W timeframe and no max_wait showing the correct computed expiry.

### P2-5. Pairing check at entry (new spec §7)
Add a pairing check as a step in the entry flow: the setup's chart_feed must match the class bar source, and anchor_check must match to the cent. Mismatch means refuse to arm and report the refusal. This is the check that would have caught the Nov 25 pairing bug (line from one book, bars from another).
- Acceptance: the skill documents the pairing check as an entry-flow step; a test setup with a mismatched chart_feed is refused with a clear message (report it verbatim).

## P3 — reporting and display (do after P2)

### P3-1. Reporting inversion and Bar line (new spec §7)
The new spec inverts the reporting culture: speak by default, silent only when everything is verifiably normal. Always report: any dependency unreachable/stale (every run), any status change, expiry, any order placed/filled/failed/refused, any chart_feed/anchor_check refusal, any truncated bar skipped, any open position (every run), any setup archived. Deliberately silent: no_trigger on a complete bar, no new bar, a bucket still forming. Add a Bar line to each report block (timeframe + local window; crypto also shows the current spot-to-perp basis).
- Acceptance: the skill documents the always-report list and the silent list; a report block example in the skill shows the Bar line. Do not change the heartbeat; it stays the one-line daily check at 20:01 PT.

### P3-2. Setup-list display gains Bars and Feed lines (new spec §5)
The friendly setup-list format (skill §1) gains a Bars line and a Feed line per setup. PT times are computed at render, never pasted.
- Acceptance: the skill's display-format example shows Bars and Feed lines.

## Explicitly deferred — do not build in this pass

- Kill-switch execution path (semantics only, skill §8). The user deferred it. Do not build it.
- Blind class + no stop = uncapped downside (skill §7 invariant 8). The user accepted the risk Nov 25 and deferred it with the kill switch. Do not add a loss limit or a stop.
- Daily loss limit, cumulative-loss stop, max-slippage close-to-fill, time bound on in_trade. Deferred.
- Notional-based position cap. The current cap is 5 positions per venue (count-based). The new spec notes 5 Bitunix positions are ~$125 notional while 5 MES are ~$180,000, so the cap does not reflect risk. Flag it in your report-back, but do not change the cap in this pass.
- Net-of-commission W/L flags. IBKR realized P&L is gross (MES round trip ~$1.22 flips small wins); Bitunix realized appears net. The (W)/(L) labels do not currently mean the same thing across venues. Note it, do not change the reporting in this pass.
- us_equity 1h bars (item 11) and option target mechanism (item 12). Both are blocked: the equity grid is unverified (IBKR aligns intraday bars to the clock hour with a 09:30-10:00 stub; TradingView aligns to session open) and the option target has no mechanism (targets are underlying prices, so a simple limit at the target does not work). Do not build either. Record them as blocked with the reason.
- Open question 1 from the new spec: whether the user's BTC-USD chart genuinely respects his lines better than Bitunix spot, or is just more familiar. Proposed test is to draw the same line on both charts for the next few setups and watch which the closes respect. Do not decide this in this pass; leave it as an open question for the user.

## Also fix (small, while you are in there)

- SSH fragility: `/root/.ssh/config` was wiped by VM replacements three times on Nov 25 (07:32, 09:31, 11:31 runs), and the monitor worker had to restore it by copying `~/.ssh/config` to `/root/.ssh/config` each time. The IBKR side of the monitor depends on this config surviving. Make the restore durable if there is a clean way (e.g. a startup check, a cron that verifies it, or documenting the restore as a runbook step the monitor worker follows). If there is no clean durable fix, document the restore command in the skill or the monitor notes and say so in your report-back. Do not change the SSH proxy or the host config.
- IBKR multiplier: the checker already resolves the multiplier from secdef/info, but the cron body's P&L formula still hardcodes MES multiplier 5. As part of P1-1, make sure the multiplier comes from the checker output, not a hardcoded value.

## Report back

When done, report back to the Trader chat in this order:
1. One line per item (P0-1 through P3-2, plus the SSH fix): done / not done / blocked, with the acceptance-test result for each done item (quote the key output, do not summarize a pass as "verified" without the evidence).
2. The deferred and blocked items, confirmed as untouched.
3. Anything you found that this prompt did not cover.
4. The exact files you changed, and the current heartbeat time (should still be 20:01 PT).

Do not present the work as complete if any P0 or P1 item is not done. If you cannot finish an item, say which one, why, and what it needs.
