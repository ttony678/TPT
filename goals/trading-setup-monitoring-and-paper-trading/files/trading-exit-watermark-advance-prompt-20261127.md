# Prompt: advance the exit watermark each run (Nov 27, 2026)

## Background

The user's word Nov 27 01:37: codify the exit-watermark re-seed so it cannot be forgotten. When he tightened the BTC/ETH/ADA exits on Nov 27 01:29 (BTC 60400 → 61650, ETH 1680 → 1725, ADA 0.1480 → 0.1520), the Trader agent caught that raising an exit level without re-seeding the watermark would have closed all three positions on the next run, and re-seeded each watermark manually to the newest closed bar (2026-11-27T09:00:00Z).

The hazard: the exit watermark is seeded at entry (`seed_exit_watermark` in `bin/monitor.py`) and never advances afterward, so the checker re-walks every bar since entry on each run (`missed_bars` = bars after the stored watermark, from the checker's 10-bar fetch). A raised exit level is then evaluated against old post-entry bars that closed below the new level, and the exit fires on the first such bar. A skill rule alone does not fix this, because it relies on someone remembering the re-seed step. The durable fix is to make the watermark advance, so a level change is safe by construction.

## The change

1. **Code, `bin/monitor.py` (venue-agnostic, reads the checker's exit watermark block):** after each run where an in_trade setup's exit is evaluated and does NOT fire, advance the exit watermark to the newest closed bar on the exit timeframe: set `setup["watermarks"][exit_tf]` to the checker's `watermark.exit.newest_open_utc` (exit timeframe from the setup's `exit.timeframe`, defaulting to the setup's trigger timeframe). Mirror `seed_exit_watermark`, which already does this seeding at entry; add an `advance_exit_watermark` (or extend the existing flow) and call it in the in_trade exit-evaluation path. The monitor already persists watermark changes (the `save_setup` branch that triggers when `setup.get("watermarks") is not None`). Only advance when the checker actually returned an exit watermark; when the exit fires the setup closes (terminal) and the watermark is irrelevant. When the trigger timeframe and the exit timeframe are the same key (e.g. both "30m"), advancing it also advances the trigger watermark, which is harmless for an in_trade setup because the trigger is done. Do not touch the trigger watermark logic for watching setups.
2. **Blind-window behavior is preserved:** the watermark sits at the last bar the checker evaluated, so bars that closed while the monitor was blind are still in the missed-bars walk when it comes back (bounded by the checker's 10-bar fetch, as today). The exit still fires on the FIRST missed bar beyond the level.
3. **Skill §4 (Watermark):** document the invariant: the exit watermark advances each run to the newest closed bar on the exit timeframe; a changed exit level applies only to bars closing after the change; the old hazard (a raised level firing on a historical bar) is gone because the watermark no longer sits at entry. Note that the manual re-seed step is no longer needed (and harmless if done).
4. **Current positions:** the three live positions (BTC, ETH, ADA) already have their watermarks re-seeded manually to 2026-11-27T09:00:00Z. The new advancing behavior picks up from there on the next monitor run. The build modifies no setup files.

## Verification (avoid regressions)

Report the check count with FAILURES: none. Do not tell the user it is done until these pass:

1. **Advancement unit tests:** an in_trade setup whose exit is evaluated and does not fire advances its exit watermark to the newest closed bar on the exit timeframe; the next evaluation then walks only bars after that watermark (missed_bars empty until a new bar closes). A blind-window case (watermark several bars behind) still walks the missed bars and fires on the first bar beyond the level. The regression test for the Nov 27 incident: a setup with an entry bar that closed below the new exit level, whose watermark has advanced past that bar, does NOT fire when the exit price is raised above that bar's close; the same setup with the watermark still at entry DOES fire (proving the test would have caught the incident).
2. **No regression:** the 64 existing tests still pass (31 checker no-target + 15 leverage-default + 12 header + 6 feed-derivation). A live dry-run (`--out-dir`) is clean: no errors, the three live setups still in_trade, no exits fired, the LTC setup still watching.
3. **IBKR:** verify the same advancing behavior works for the IBKR checker path (IBKR is paused, so verification is via unit tests; the monitor code is venue-agnostic but confirm the IBKR checker returns the exit watermark block the advance reads).

## Files

- `~/workspace/goals/trading-setup-monitoring-and-paper-trading/bin/monitor.py` (exit-watermark advance in the in_trade exit-evaluation path)
- `~/workspace/custom-skills/local-trading/SKILL.md` (§4 Watermark: the advancing invariant + the changed-exit rule)
- `~/workspace/goals/trading-setup-monitoring-and-paper-trading/tests/` (new advancement tests, or extend the existing test files)
- `~/workspace/goals/trading-setup-monitoring-and-paper-trading/files/trading-skill-reference.md` (verification-log row)
