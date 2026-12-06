# Build prompt: monitor.py — four bugs found live Nov 25 evening

Fix four bugs in `~/workspace/goals/trading-setup-monitoring-and-paper-trading/bin/monitor.py`, all found live on Nov 25, 2026. The first three are entry-time bookkeeping bugs; the fourth is a close-out persistence bug. The setups affected are already corrected by hand (see below), so the fixes are for future entries and closes, not for repairing these two setups.

## Context

Two trades entered Nov 25 evening:
- MES short (IBKR paper), `mes-short-tp7212-20261125.json`: entered 17:55 PT at 7230.25, TP 7212, SL 7254. Placed by the Trader agent by hand (not by the script), so the script's IBKR entry path is untested for these bugs.
- BTC long (Bitunix real money), `btc-long-tp61000-20261125.json`: entered 18:01 PT on a 30m close above 60810, order 2125772013502808064, TP 61000, exit 30m close below 60330, 0.0004 BTC 5x Cross. Entered by the scripted monitor. Closed at TP ~18:21 PT (position gone, TP order gone, margin 0; the 18:31 run should confirm it as closed_tp).

## Bug 1: entry_price records the placement-guard price, not the fill (Bitunix)

At 18:01 the script entered the BTC long and wrote `entry_price: 60872.45` into the setup file. That is the placement-guard price (the price read just before placing). The venue's actual fill was `avgOpenPrice: 60728.1`. Gap: 144 points. The P&L computed from entry_price is wrong until the fill is recorded.

Fix: after a Bitunix entry order fills, read the position's `avgOpenPrice` (via `get_pending_positions` for the symbol) and record THAT as `entry_price`. If the position cannot be read, do not silently record the guard price as the entry price; flag it (a NEEDS AGENT error is acceptable) or record the guard price with an explicit `entry_price_unverified: true` marker so a later run can correct it. Also verify the IBKR entry path records the fill (`average_price` from the order status), not the guard price, and fix it the same way if it does not.

## Bug 2: position_id is not recorded at Bitunix entry

At 18:01 the script entered the BTC long but wrote no `position_id` into the setup file (the field was absent). On the next run (18:19), the Bitunix in-trade check (`monitor.py` ~line 1436) matches open positions by `positionId == setup["position_id"]`. With `position_id` null, no position matched, so the script raised `SetupError("no position found for ... and no position_id recorded")` and dropped the BTC long from the report entirely, even though the position was open and in profit (+0.0782 USDT). The Trader agent fixed it by hand (set `position_id: "6489708379561230023"` and `entry_price: 60728.1`), and the following run reported the position correctly.

Fix (two parts):
(a) At Bitunix entry, after the order fills, record the `positionId` in the setup file. Find it by querying `get_pending_positions` for the symbol and matching the position created by this order (by symbol + side + qty; the entry order's `positionId` if the API returns it is the cleanest match).
(b) Make the in-trade check self-healing: if `position_id` is null but there is exactly one open position for the symbol whose side and qty match the setup, adopt it (record its `positionId` in the setup file) instead of erroring. If there are zero or more than one matching positions, keep the current error (ambiguous, do not guess).

## Bug 3: IBKR reply-challenge handler only handles a dict, not a list

`ibkr_gateway_post_with_reply` (~line 278) only handles a dict-form reply challenge. When placing a bracket that includes a stop, the gateway returns the stop-order warning as a LIST containing a dict with `id` + `message` (observed Nov 25 ~17:56 PT: challenge id `8fa76b3c-d5f4-4394-8ed3-83b87fa8c800`, messageIds `["o10331"]`, text "You are about to submit a stop order..."). The script breaks out of the loop and returns the list, so `place_ibkr_bracket` fails to find an entry order id and raises "bracket POST returned no entry order id." The Trader agent worked around it by retrying with a fresh cOID (the first cOID was registered/burned by the unconfirmed challenge), and the bracket then placed cleanly (entry 1863877680 Filled, TP 1863877681 Submitted, stop 1863877682 PreSubmitted).

Fix: handle the list form. If the POST response is a list, scan it for an element that looks like a reply challenge (has `id` and a `message` / `messageIds`), confirm it via `POST /iserver/reply/{replyId}` with `{"confirmed": true}`, then re-read the orders to get the placed order ids. Keep the dict-form handling as is. Do not retry a placement with the same cOID after a failed/confirmed challenge; the retry must use a fresh cOID (the existing `entry_attempts+1` scheme already does this, keep it).

## Bug 4 (added 18:31 Nov 25): Bitunix close-out does not persist the closed status to the setup file

At 18:31 the script closed the BTC long (`btc-long-tp61000-20261125.json`) as `closed_other` (entry 60728.1, close 60965.25, realized +0.09 USDT) and moved the file to `setups/completed/`. The run log records "in_trade -> closed_other" and the move. But the file in `completed/` still had `"status": "in_trade"` and no `close_price`, `realized_pnl`, `closed_at`, or `close_reason` fields. The Trader agent set them by hand (status closed_other, close_price 60965.25, realized_pnl 0.09, closed_at 2026-11-25T18:31:00-08:00, close_reason recorded). The IBKR close path does persist these fields (see `mes-long-tp7225-20261125.json` in completed/, which has status closed_tp, close_price, realized_pnl, closed_at, close_reason). So the Bitunix close path (position-gone detection) is missing the file write before the move, or writes to the wrong path.

Fix: the Bitunix close path must write the closed status, close_price, realized_pnl, closed_at, and close_reason into the setup file before moving it to `completed/`, exactly as the IBKR close path does. Verify by closing a Bitunix setup in a dry-run scenario (or a targeted unit check) and confirming the file in `completed/` carries the closed fields.

## Verification (do all of it, report results)

1. Dry-run the monitor (`--dry-run`) and confirm exit 0 and no regressions in the existing 10 dry-run scenarios (line trigger, price trigger, past-target, exit hit, TP fill, market-close, limit fill, max_wait expiry with cancel-first, cap hit, venue down).
2. Re-run the determinism check (two identical dry-runs, identical output ignoring run_time/log_path/wall_clock).
3. Add a dry-run scenario (or a targeted unit check) for each bug: (a) a Bitunix entry whose fill differs from the guard price records the fill; (b) a Bitunix in-trade setup with no `position_id` and exactly one matching open position adopts it; (c) a bracket POST returning a list-form reply challenge is confirmed and the orders are read back; (d) a Bitunix close (position gone) writes the closed status, close_price, realized_pnl, closed_at, and close_reason into the setup file before moving it to `completed/`. If a scenario cannot be dry-run faithfully, say so explicitly and describe the live verification that is still needed instead of claiming it is covered.
4. Do NOT place any live orders or modify any live setup file during verification. The BTC long setup (`btc-long-tp61000-20261125.json`) is expected to close as `closed_tp` on the next scheduled run; do not touch it. The MES short setup (`mes-short-tp7212-20261125.json`) is live and in_trade; do not touch it.

## Deliverables

- The fixed `monitor.py`.
- A short note (in your reply to the Trader chat) stating which of the three bugs is fixed, which verification you ran for each, and anything that still needs a live check.
- Do not edit the skill (`~/workspace/custom-skills/local-trading/SKILL.md`) or any setup file. If a fix requires a skill wording change, say so in your reply and leave the skill alone.
