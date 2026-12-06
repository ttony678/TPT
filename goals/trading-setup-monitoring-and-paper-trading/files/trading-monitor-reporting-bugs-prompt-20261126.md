# Monitor reporting bugs — three fixes + one investigation

Context: the scripted monitor (`bin/monitor.py`, ~2,325 lines, goal
`trading-setup-monitoring-and-paper-trading`) has three reporting bugs
observed live Nov 25-26, plus a trigger-evaluation gap found Nov 26.
All are in the monitor script. No skill changes needed unless a fix
changes a rule; if it does, update `~/workspace/custom-skills/local-trading/SKILL.md`
§4 to match.

## Bug 1 — IBKR close not reconciled (HIGH PRIORITY)

MES short `mes-short-tp7212-20261125.json` (IBKR paper): TP order
1863877681 filled at 7212, verified directly via
`GET /iserver/account/order/status/1863877681` (order_status "Filled",
cum_fill 1.0; positions show 0.0; SL order 1863877682 Cancelled).
But the 00:31 Nov 26 run still reported it as LIVE (in_trade), with
the note "ledger unrealizedpnl 0.0 with no exit filled, treated as
still open per breakeven guard."

The monitor's in-trade check is not detecting the filled TP. Per the
skill, the IBKR in-trade check should confirm an exit order filled via
`GET /iserver/account/order/status/{tp_order_id}` ("Filled" means
closed at TP). Investigate why the check concluded "no exit filled"
despite the TP order status being Filled. Fix the detection so a filled
TP reconciles to closed_tp with the close fields written (close_price,
realized_pnl, closed_at, close_reason — the Bug 4 fix from Nov 25).

Verify with a mocked test that replays this exact state (ledger 0.0,
TP order Filled, SL Cancelled, position 0.0) and expects closed_tp.
Do NOT modify the live setup file as part of the fix; the Trader agent
will reconcile it by hand after the fix is verified.

## Bug 2 — IBKR in-progress block has no Bar line

The Bitunix in-progress blocks render a Bar line (e.g. "Bar: 30m, Thu
12:00 AM - 12:30 AM PT") but the IBKR in-progress block (MES short)
renders no Bar line at all. Observed on the 19:01, 19:31, 20:01,
20:31, 21:01, 22:01 Nov 25 runs and the 00:31 Nov 26 run. The IBKR
checker outputs report_bar; the monitor renders it for Bitunix but
apparently not for IBKR. Fix so the IBKR in-progress block shows the
Bar line the same way.

## Bug 3 — down-venue in-trade setup omitted instead of marked unverified

On the 21:31 Nov 25 run, IBKR was DOWN (gateway 401, session expired).
Per skill Format 1, the MES short should have appeared as "MES short
(unverified)" on the LIVE line with an "Unverified this run" block.
Instead the monitor omitted it entirely from the report. Fix so a down
venue's in-trade setups render as LIVE (unverified) with the
"Unverified this run" line, not omitted.

## Investigation — trigger missed when setup created after the trigger bar closed

LTC long `ltc-long-tp43.60-20261125.json` (trigger: 30m close above
43.45). The 11:30 PM - 12:00 AM PT 30m bar closed at 43.47 (above
trigger), but the setup file was created at 00:13 PT, after that bar
closed. The 00:31 live run evaluated only the newest closed bar
(12:00-12:30 AM, close 43.37, below trigger) and reported no_trigger.
A dry-run at 00:27 (when the 11:30 PM bar was still newest) fired in
simulation. Root cause: the monitor evaluates triggers on the newest
closed bar only, so a trigger on a bar that closed before the setup was
created is never evaluated.

Investigate and propose the fix. Options include (a) evaluating the
most recent closed bar at setup creation time, (b) walking back missed
bars for triggers the way exits already walk missed bars, or (c)
accepting this as intended behavior. Recommend one, and if (a) or (b),
implement it. Do not change the exit walk behavior.

## Verification

- Dry-run exit 0; the 10 existing dry-run scenarios still pass;
  determinism check passes.
- Add a mocked scenario for Bug 1 (ledger 0.0 + TP Filled + SL
  Cancelled → closed_tp with close fields written).
- No live orders, no live setup files modified.
