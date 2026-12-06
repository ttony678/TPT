# Build prompt: Bar line must only use grids for venues with setups in the run

## Context
Trader chat, the user's trading monitor. Skill: `~/workspace/custom-skills/local-trading/SKILL.md` (§4, Bar line). Monitor: `~/workspace/goals/trading-setup-monitoring-and-paper-trading/bin/monitor.py`, function `run_bar_line` (~line 2450) with helpers `_resolve_bar_btc` (crypto UTC grid) and `_resolve_bar_mes` (CME ET session grid).

## The problem (Nov 27 23:20 PT)
At the 23:01 PT run, the monitor reported the LTC 4h setup as WAIT with:
`Bar: 4h, Fri 7:00 PM - 11:00 PM PT`

That is a CME 4h bar (22:00-02:00 ET). But the only active setup is the crypto LTC long (Bitunix spot, UTC grid). Crypto 4h bars close at 4 PM, 8 PM, midnight, 4 AM, 8 AM, and noon PST — there is no crypto 4h close at 11 PM. The LTC 4h trigger cannot fire until the midnight close. The user: "We're misaligned. When should the 4hs fully form in PST?"

Root cause: the Nov 27 Bar-line fix computes the Bar line from the run time across BOTH grids unconditionally, picking the most significant timeframe that closed at the close instant. At 23:00 PT the CME 4h closed (02:00 ET), which outranked the crypto 1h bar (10-11 PM PT). But IBKR is paused (ignore-ibkr flag set Nov 26) and there are no IBKR setups in the run, so the CME grid is irrelevant to this run. A paused venue's grid must not win the Bar line.

## The correct 4h close times (PST)
- Crypto (UTC grid, the one the LTC setup uses): 4:00 PM, 8:00 PM, 12:00 AM (midnight), 4:00 AM, 8:00 AM, 12:00 PM PST. (UTC 00/04/08/12/16/20.)
- CME MES (ET session grid): 7:00 PM, 11:00 PM, 3:00 AM, 7:00 AM, 11:00 AM, 2:00 PM PST. (ET 22:00/02:00/06:00/10:00/14:00/17:00.)

## Desired behavior
Scope the Bar line's grid resolution to the venues that actually have setups evaluated in this run. Only consider the CME grid if at least one IBKR setup is in the run (present in the checker's cache / evaluated this run); only consider the crypto grid if at least one Bitunix setup is in the run. When IBKR is paused via the ignore-ibkr flag, no IBKR setups are evaluated, so the CME grid must not contribute at all. When both venues have setups in the run, both grids count and the most significant timeframe wins, as now. The fallback (no grid resolves a bar at the close instant) stays as is: fall back to picking among the checkers' `report_bar`s rather than emitting a wrong Bar line.

Concretely, at the 23:01 PT run with only the LTC crypto setup watching, the Bar line must read `Bar: 1h, Fri 10:00 PM - 11:00 PM PT` (the crypto 1h bar that just closed), not the CME 4h bar. The next LTC 4h close is midnight PT, and the Bar line will read 4h at the 00:01 run.

## Scope
- Change `run_bar_line` (and helpers as needed) so each grid resolver is only consulted when its venue has at least one setup evaluated in this run.
- Do not change the Bar line format (`Bar: {timeframe}, {window} PT`), the hierarchy (1w > 1d > 4h > 1h > 30m), the silence rule, the report cadence, or which setups are reported.
- Update the skill §4 Bar paragraph to state the scoping rule: the Bar line considers only the bar grids for venues with setups in the run; a paused venue's grid never wins.

## Verification (do this yourself before reporting back)
- Unit tests: 23:01 PT with only a crypto setup in the run -> Bar line is 1h (10-11 PM PT), not the CME 4h. A run with an IBKR setup present -> the CME grid counts (e.g. a CME 4h close wins when it is the most significant). A run with both venues -> most significant across both wins. A run with IBKR paused (no IBKR setups) -> CME grid never contributes. Keep the existing 11 Bar-line tests passing.
- Re-run the full existing test suite; all tests must pass.
- Dry-run the monitor (`--dry-run --out-dir <tmp> --now 2026-11-28T07:01:00Z`, reproducing the 23:01 PT run) and confirm the Bar line reads `Bar: 1h, Fri 10:00 PM - 11:00 PM PT`, no errors, no setup files modified.
- Read back the changed `run_bar_line` and the skill §4 edit before reporting.

## Do not
- Do not change the monitor's schedule, the silence rule, or which setups get reported.
- Do not place any trade or create any setup. This is a reporting-only change.
- Do not touch run-time state (`hidden_files/`, `setups/`).
