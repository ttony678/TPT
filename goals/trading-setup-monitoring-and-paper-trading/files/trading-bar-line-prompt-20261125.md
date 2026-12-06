# Prompt: Bar line shows the most significant timeframe that closed

## Context

The monitor's compact report has a Bar line in each closed and in-progress block. It currently always shows the exit timeframe (30m), e.g. `Bar: 30m, Wed 1:30 PM - 2:00 PM PT`. The user already knows the 30m schedule (the monitor runs at :01 and :31), so the 30m label adds nothing. What he wants to know at a glance is whether something more significant just closed: a 1h bar, a 4h bar, a 1d bar, a 1w bar.

Bars nest. A 30m bar closing at 2:00 PM is also a 1h bar closing. At 11:00 AM PT it is also a 4h bar closing. At 2:00 PM PT it is also a 1d bar closing (MES). On Friday at 2:00 PM PT it is also a 1w bar closing. The report should show the most significant timeframe that closed, not the smallest.

## The change

At each bar close, resolve the most significant timeframe whose bar closed at that moment, and show only that one on the Bar line. No "+" notation, no listing multiple timeframes. The most significant bar wins.

Hierarchy, most to least significant: **1w > 1d > 4h > 1h > 30m**.

The Bar line shows that timeframe and that bar's local open-to-close window, in the existing format (`Bar: {timeframe}, {window} PT`). The window is the displayed timeframe's bar, not the 30m bar. Examples:

- Half-hour close, no larger bar: `Bar: 30m, Wed 1:30 PM - 2:00 PM PT`
- Hour close: `Bar: 1h, Wed 1:00 PM - 2:00 PM PT`
- 4h close (MES): `Bar: 4h, Wed 11:00 AM - 2:00 PM PT`
- 1d close (MES): `Bar: 1d, Tue 3:00 PM - Wed 2:00 PM PT`
- 1w close (MES, Friday): `Bar: 1w, Mon Nov 23 3:00 PM - Fri Nov 27 2:00 PM PT`

For bars spanning days (1d, 1w), include both days in the window. Include dates when the day name alone is ambiguous (a crypto 1w bar runs Sunday 4:00 PM to the next Sunday 4:00 PM PT, so the dates are required to tell them apart).

## The grids (resolve in the venue's grid timezone, render in PT)

**MES (IBKR, CME futures, ET session grid):**
- 1h closes on the hour.
- 4h closes at 22:00, 02:00, 06:00, 10:00, 14:00, and 17:00 ET. The 14:00 ET bucket has only 3 bars (14:00, 15:00, 16:00) and closes at the 17:00 ET halt. In PT the 4h closes are 19:00, 23:00, 03:00, 07:00, 11:00, and 14:00 PT.
- 1d closes 17:00 ET (14:00 PT). This coincides with a 4h close (the 14:00 ET bucket); 1d wins.
- 1w closes Friday 17:00 ET (Friday 14:00 PT). This coincides with a 1d close and a 4h close; 1w wins.

**BTC (Bitunix, crypto, UTC grid, no halts):**
- 1h closes on the hour UTC.
- 4h closes at 00:00, 04:00, 08:00, 12:00, 16:00, 20:00 UTC. In PT: 16:00, 20:00, 00:00, 04:00, 08:00, 12:00 PT.
- 1d closes 00:00 UTC (16:00 PT). This coincides with a 4h close; 1d wins.
- 1w closes Monday 00:00 UTC (Sunday 16:00 PT). This coincides with a 1d close and a 4h close; 1w wins.

Resolve the most significant timeframe from the bar's close timestamp in the venue's grid timezone (ET for MES, UTC for crypto), then render the window in PT.

## Scope

- The Bar line in the monitor report's **closed** and **in-progress** blocks. The waiting block has no Bar line. The setup-list format (§1) is unchanged.
- The crypto spot→perp basis still shows on the Bar line when present (e.g. `Bar: 1h, Wed 1:00 PM - 2:00 PM PT, spot→perp basis +22.40`).
- **The exit evaluation is unchanged.** The exit is still evaluated on the exit timeframe (30m). Only the Bar line label changes. The watermark, the exit logic, and the report's succinct lines are untouched.
- The resolution must be per-venue (the grids differ). Decide whether it lives in the checker (an output field) or the monitor (a helper); either is fine as long as it is correct per venue and the Bar line renders the resolved timeframe.
- Update the skill (§4, the Bar line description) to document the rule: the Bar line shows the most significant timeframe that closed at that bar, hierarchy 1w > 1d > 4h > 1h > 30m, with that bar's local open-to-close window.

## What NOT to change

- Do not change the exit evaluation, the watermark, the succinct lines, or the block order.
- Do not change the setup-list format (§1) or the waiting block.
- Do not touch the line timeframe / trigger timeframe decoupling. That is a separate, larger piece and is NOT approved. This prompt is only the Bar line label.
- Do not place, cancel, or modify any order. Do not modify any live setup file.

## Verification (all read-only evaluations, no orders)

1. **1h close:** at an hour close with no 4h/1d/1w, the Bar line reads `1h` with the hour window.
2. **4h close:** at a 4h boundary (e.g. MES 11:00 AM PT, crypto 04:00 AM PT), the Bar line reads `4h` with the 4h bucket window.
3. **1d close:** at the session close (MES 2:00 PM PT, crypto 4:00 PM PT), the Bar line reads `1d` with the session-day window spanning two days.
4. **1w close:** at Friday 2:00 PM PT (MES) and Sunday 4:00 PM PT (crypto, Monday 00:00 UTC), the Bar line reads `1w` with the week window including dates.
5. **30m close:** at a half-hour close with no larger bar (e.g. 2:30 PM PT), the Bar line reads `30m` as before.
6. **Live setups unchanged:** run the checker on the two live setups (`mes-long-tp7225-20261125.json`, `btc-long-tp60600-20261125.json`) and confirm `exit_hit` is still false with the same exit prices and watermarks. The Bar line label is the only change in their report output.
7. **No throwaway setup files remain.** No orders placed, no setup files modified.

## Files

- Skill: `~/workspace/custom-skills/local-trading/SKILL.md` (read §4 Reporting for the current Bar line spec before changing it)
- IBKR checker: `~/workspace/custom-connectors/custom.ibkr/bin/check_setup.py`
- Bitunix checker: `~/workspace/custom-connectors/custom.bitunix/bin/check_setup.py`
- Monitor cron body is a pointer to the skill; do not restate the rule there.
- Live setups: `~/workspace/custom-connectors/custom.ibkr/setups/mes-long-tp7225-20261125.json`, `~/workspace/custom-connectors/custom.bitunix/setups/btc-long-tp60600-20261125.json` (read-only for verification; do not modify)
