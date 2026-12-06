# Build prompt: Bar line must show the candle that just closed

## Context
Trader chat, the user's trading monitor. Skill: `~/workspace/custom-skills/local-trading/SKILL.md` (§4, Bar line). Monitor: `~/workspace/goals/trading-setup-monitoring-and-paper-trading/bin/monitor.py`, function `run_bar_line` (~line 2368).

## The problem (Nov 27 22:08 PT)
At the 22:01 PT run, the monitor reported the LTC 4h setup as WAIT with:
`Bar: 4h, Fri 4:00 PM - 8:00 PM PT`

No 4h bar closed at 10 PM. The last 4h bar closed at 8 PM; the next one (8 PM-midnight) is still forming. The user expected the Bar line to say `1h`, because the candle that just closed at 10:00 PM is the 1h bar (9:00-10:00 PM PT). His words: "My understanding was that the Bar section was supposed to be accurate about the type of candle that just closed."

Root cause: `run_bar_line` picks among the checkers' `report_bar` values by latest window end, then most significant timeframe. When only one setup runs (LTC 4h) and its bar is stale (closed at 8 PM), the stale bar wins by default because there is no competing fresh bar. The docstring already says "the bar that just closed at this run's close instant," but the code does not enforce that the bar actually closed at this run.

## Decision (Nov 27 22:08 PT)
Keep the every-30-minute WAIT reporting as is. Only the Bar line changes. Do not change the silence rule, the report cadence, or which setups are reported.

## Desired behavior
The Bar line shows the most significant timeframe whose bar actually closed at this run's close instant (the minute just before the run: :00 for a :01 run, :30 for a :31 run). It is computed from the run time and the bar grids, not from any setup's timeframe.

Examples (PT):
- 22:01 run (close instant 22:00): `Bar: 1h, Fri 9:00 PM - 10:00 PM PT`. The 1h bar just closed; the 4h bar did not (last 4h close was 8 PM).
- 22:31 run (close instant 22:30): `Bar: 30m, Fri 10:00 PM - 10:30 PM PT`. Only the 30m bar closed at :30.
- 00:01 run (close instant 00:00): `Bar: 4h, Fri 8:00 PM - 12:00 AM PT`. The 4h bar closed at midnight (08:00 UTC), which outranks the 1h bar that also closed then.
- 16:01 run (close instant 16:00): the 1d bar closed at 4 PM PT (00:00 UTC), so the Bar line is the 1d bar, outranking 4h/1h/30m.

## Bar grids
Crypto uses the UTC grid: 30m closes every :00/:30, 1h every :00, 4h at 00/04/08/12/16/20 UTC, 1d at 00:00 UTC, 1w Monday 00:00 UTC. CME futures use the session grid as already encoded in the IBKR checker (`~/workspace/custom-connectors/custom.ibkr/bin/check_setup.py`): 1h bars on the ET session grid, 4h aggregated from 1h, 1d closes at settlement. When the grids disagree about what just closed, the most significant timeframe wins (hierarchy 1w > 1d > 4h > 1h > 30m), same as the current tie-break. If no bar closed at the run's close instant on any grid (should not happen for a :01/:31 run, since a 30m bar always closes), fall back to the current behavior rather than emitting a wrong Bar line.

## Scope
- Change `run_bar_line` (and any helper it needs) so the Bar line is the candle that just closed at the run's close instant.
- Keep the Bar line format exactly: `Bar: {timeframe}, {window} PT` (e.g. `Bar: 1h, Fri 9:00 PM - 10:00 PM PT`).
- Do not change which setups are reported, the WAIT/LIVE/EXIT state lines, the silence rule, or the report cadence.
- Update the skill §4 Bar-line paragraph to state the rule in the user's terms: the Bar line is the candle that just closed at this run, most significant timeframe wins when several close together.

## Verification (do this yourself before reporting back)
- Unit tests for the Bar line at several run times, including: 22:01 PT -> 1h (9-10 PM), 22:31 PT -> 30m (10:00-10:30 PM), 00:01 PT -> 4h (8 PM-midnight), 16:01 PT -> 1d. Cover a :31 run and a run where a 4h and a 1h close together.
- Re-run the full existing test suite; all tests must pass.
- Dry-run the monitor (`--dry-run --out-dir <tmp>`) at a time that reproduces the 22:01 case and confirm the Bar line reads 1h, not 4h.
- Read back the changed `run_bar_line` and the skill §4 edit before reporting.

## Do not
- Do not change the monitor's schedule, the silence rule, or which setups get reported.
- Do not place any trade or create any setup. This is a reporting-only change.
- Do not touch run-time state (`hidden_files/`, `setups/`).
