# Build prompt: report format restructure + close reconciliation fix

The user, Nov 26 08:23, reacting to the 07:31 report: "I don't like all the garbled text in between compact and positions. What is this? Please we need to fix this." And: "in between compact and positions can we put the bar info? Repetitive to have Bar: 30m .... for every position. So in high level it's '{health} {compact} {bar} {positions}'." And on the misreported closes: "yes it would be great to fix mis reportings."

Two parts, both in `monitor.py` (`~/workspace/goals/trading-setup-monitoring-and-paper-trading/bin/monitor.py`) plus skill §4 updates. Skill is the source of truth: `~/workspace/custom-skills/local-trading/SKILL.md`.

## Part 1: Report format restructure

### What the garbled text is

The event-lines section in `render_report` (monitor.py ~2049-2050), fed by `ctx.event()` calls. In the 07:31 report it rendered, between the state lines and the detail blocks:

```
ada-long-limit0148-20261126 closed (closed_other): long ADAUSDT, entry 0.1480, close 0.1475, realized -0.05 USDT
btc-short-tp60200-20261126 entered: short BTCUSDT, order 2125975821386371072, TP 60200
eth-long-sl1670-20261126 closed (closed_other): long ETHUSDT, entry 1689.96, close 1683.89, realized -0.06 USDT
```

Internal setup IDs and order IDs, and the close lines duplicate the closed blocks below them. That is what the user is calling garbled.

### New structure

Report = health line (when a venue is not ok, unchanged) / compact state lines (EXIT/LIVE/WAIT/SKIP, unchanged) / Bar section (NEW, one line) / position detail blocks (exits, live, waiting, skip, in that order). Sections separated by blank lines; empty sections omitted entirely.

### Changes

1. Remove the event-lines section from between the state lines and the blocks. No setup IDs, no order IDs anywhere in the report.
2. Bar section: a single line, `Bar: {timeframe}, {window} PT`, the most significant timeframe that closed in this run (existing hierarchy 1w > 1d > 4h > 1h > 30m, from the checkers' `report_bar`). Take the most significant `report_bar` across the setups evaluated this run. Omit the Bar section when no setup reports a bar. Remove the `Bar: ...` line from every detail block (exit, live; waiting and skip have none). Note: the crypto spot-to-perp basis currently rides on the Bar line. Recommendation: keep the Bar line clean (timeframe + window only) and move the basis to the run log, since the spot rule is settled; if you keep it, it must fit a single report-level line, not a per-position one.
3. Entries: a setup that enters this run renders as a LIVE position block in the positions section on the entry run (Entry, Current, TP/SL, Unrealized), not just as an event line. This also fixes the known gap where a newly-entered setup joins LIVE only on the next run. The entry event line is removed.
4. Closes: the closed block carries Entry / Close / Realized; the duplicate close event line is removed.
5. Things with no position block (entry failure, expiry, blind class, pairing refusal, market-close manual-entry notice): render as a clean one-liner WITHOUT setup IDs or order IDs, in an Events section AFTER the position blocks, never between compact and positions. Identify by ticker + direction, e.g. `BTC short entry failed (attempt 2 of 3): gateway 403, retrying next run`. The reporting-culture rule stands: these still always report.
6. Update skill §4 (Reporting, compact format) to the new structure. The friendly setup-list format (§1) is untouched.

### Verification

- Dry-run scenarios: (a) report with exits + live + waiting (the 07:31 shape); (b) an entry run, where the entered setup appears as a LIVE block that same run; (c) failure / expiry rendering as clean one-liners with no IDs; (d) a run with no bar (Bar section omitted); (e) a run with a 4h bar (Bar section shows 4h).
- The 07:31 report re-rendered in the new format should read: health line, EXIT/LIVE/WAIT lines, `Bar: 30m, Thu 7:00 AM - 7:30 AM PT`, then the ADA closed block, ETH closed block, BTC short LIVE block (it entered that run), LTC live block, XRP waiting block.
- Determinism: same inputs produce the same output.

## Part 2: Close reconciliation from the exchange fill

### The bug

Bitunix `process_in_trade` (monitor.py ~1658-1690): when a position is gone, `close_setup` is called with the TARGET as the close price (for `closed_tp`) or the last SPOT close from the checker (for `closed_other`), and TP-vs-other is decided by comparing the last spot close to the target. The close price is never the actual fill, so realized P&L is wrong too. Same pattern in the exit-close paths (`evaluate_exit_bitunix` ~1756, `evaluate_exit_ibkr` ~1731): after the monitor itself closes at market, `close_setup` gets the checker close, not the fill.

### Evidence (four closes, all wrong, all SL fires)

- BTC long, 03:01 run: reported close 60514.35 / realized -0.14; actual SL 60672 filled at 60659.8 / -0.11.
- ADA long, 07:31 run: reported 0.1475 / -0.05; actual SL 0.1473 filled at 0.1471 / -0.10.
- ETH long, 07:31 run: reported 1683.89 / -0.06; actual SL 1670 filled at 1669 / -0.23.
- BTC short, 08:01 run: reported 60627.55 / -0.14; actual SL 60600 filled at 60620 / -0.16.

The four completed files were hand-corrected by the Trader agent (close_price, realized_pnl, close_reason). Do NOT re-correct them; the fix is forward-looking, and the corrected files are the expected outputs to verify against.

### Fix

1. Bitunix position-gone path: when the position is gone, read the actual close from `GET /api/v1/futures/position/get_history_positions?symbol=X`, match by `positionId`, and use its `closePrice` and `realizedPNL` (net, includes fee) for `close_price` and `realized_pnl`. Do not compute realized from the spot close.
2. Determine what fired from the exchange, not from the spot close: match the close order in `GET /api/v1/futures/trade/get_history_orders` against the setup's recorded TP/SL order IDs, or compare the fill to the TP/SL levels with a slippage tolerance that accounts for mark-price fills running away from spot (BTC short SL 60600 filled at 60620, $20 away). TP fill goes to `closed_tp`; SL fill goes to `closed_other` with reason `SL {level} filled at {fill}`; a monitor-placed market close goes to `closed_exit`; anything else goes to `closed_other` with a reason naming what is known. This resolves the open classification question (Nov 25 BTC tp61000 case: TP likely filled on mark while the spot close never reached it).
3. Exit-close paths (both venues): after the monitor places a market close, read the fill from the close order (Bitunix: `get_order_detail` / history; IBKR: order `average_price`) instead of the checker close. The IBKR TP/stop fill path already uses order `average_price` (correct, keep it).
4. `close_setup`: accept the exchange realized when provided (Bitunix net `realizedPNL`); otherwise compute from fill minus entry as now. `close_reason` should name the level that fired and the fill.
5. Error handling: if the history read fails or the position is not in history, do NOT guess from spot. Flag NEEDS AGENT (existing error rule), leave the setup `in_trade`, and let the next run retry. A close with an unknown fill is an error, not a signal.
6. Update skill §4 (in_trade reconcile + close paths) and the reference file's open questions (remove the close-classification open question once fixed).

### Verification

- Mocked scenarios: (a) Bitunix position gone, history shows an SL fill, expect `closed_other`, the fill price, net realized, reason `SL ... filled at ...`; (b) same with a TP fill, expect `closed_tp` with the fill price (not the target); (c) exit-close path reads the fill from the close order; (d) history read failure, expect NEEDS AGENT, setup stays `in_trade`, no close recorded.
- Re-run the four corrected cases against the new code (using their history records as fixtures if possible) and confirm the new code produces the corrected close_price / realized_pnl / close_reason for each.
- Dry-run clean, determinism preserved.

## General

- Do not place any trade. Do not touch live setup files. The IBKR flag is SET (paused until Monday); Bitunix is live, so testing must not place or cancel real orders. Use `--out-dir` for dry-runs (never clobber live `last-run.json` / run logs). Use the existing `--mock-*` flags and throwaway setup dirs.
- Report back with the verification log (scenarios run, pass/fail) and a summary of the skill diff. Do not tell the user anything is done until verified.
