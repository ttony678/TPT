# Understanding so far: 1D triggers and line decoupling (Nov 25, 2026)

## 1D close triggers

### What it is
A setup whose trigger fires on a 1d close (e.g., a 1d close breaking a trend line). The entry is tied to the daily close.

### Current state
- IBKR checker trigger whitelist is (30m, 1h, 4h). 1d/1w are not built. The skill notes "1d/1w triggers are the next extension (session/week aggregation, not built)."
- Bitunix checker already accepts 1d (and 1w) as a trigger timeframe (native intervals "D"/"W"). Untested on 1d, likely works. 24/7, no market close.
- Max_wait default for 1d is already defined (2 weeks). Exit is independent of trigger timeframe.

### IBKR: what building 1d needs
- Session-day aggregation: aggregate 1h bars into session-day buckets (18:00 ET to 17:00 ET next day). Same pattern as the 4h aggregation (which builds from 1h bars), but with session-day boundaries. Handle holidays/early closes (truncated days).
- Add "1d" to TRIGGER_TIMEFRAMES and a branch that finds the last closed 1d bar.
- Anchor check support for 1d (verify anchors against aggregated 1d bars).
- Line counting for 1d (count session-day bars between anchor and target, per the bar-counting fix).
- Skill updates (section 1, section 6).

### History cap (RESOLVED Nov 25, tested live against the gateway)
- **The gateway DOES serve daily bars directly** (`/iserver/marketdata/history?bar=1d&outsideRth=true`). Session-aligned: bars open 18:00 ET, median gap 24.0h. Lookback is **300 rows (~14 months of trading days)**: period=1y returns 252 rows, period=2y and period=5y both return 300 rows back to 2025-09-21. This is ~7x the 1h cap (1000 bars, ~2 months, confirmed: period=3m 1h returns exactly 1000 rows, 2026-09-25 to 2026-11-25).
- **Use native daily bars for 1d triggers on IBKR.** This solves the history cap: a 1d line with anchors up to ~14 months back can be evaluated. Do NOT build 1d buckets from 1h bars.
- **Caveat: the daily bar's close is NOT the 17:00 ET session close.** Verified across 9 sessions: O, H, and L match the session's 1h bars exactly, but the close differs every time (e.g. Nov 24 session: daily close 7195.75 vs 1h session close 7187.50; differences ranged -31.5 to +23 points). The daily close matches no 1h bar's close; it looks like a settlement/VWAP price (near the 16:00 ET price but not equal to any bar close). Before building 1d triggers on native daily bars, reconcile the daily close against TradingView's daily close for MES, because a trigger on the wrong close could fire differently than the user's chart. If TradingView's daily close is also the settlement, the native daily bars match and this is a non-issue.
- **Weekly bars also exist** (`bar=1w`, 52 rows for period=1y, median gap 168h), but they open Monday 00:00 UTC (calendar week), not the CME session week (Monday 18:00 ET to Friday 17:00 ET). A separate alignment question for 1w; not the focus now.

### Market-close rule (decided Nov 25, in skill section 4 entry flow step 3)
- A 1d trigger always fires at the session close, so on IBKR it ALWAYS hits the manual-entry rule: do NOT auto-enter; notify in the Trader chat (plus one-line main-chat note) that the setup triggered at market close and requires manual entry; leave the setup in `watching`. The trigger event is consumed (watermark advances), one-time notification, no retry attempt.
- MES closes 17:00 ET (halt; next session 18:00 ET). Stocks close 16:00 ET (next session 9:30 AM ET).
- Because bars nest, this applies to ANY trigger timeframe (4h, 1h, 30m) whose triggering bar closes at the session end, not just 1d.
- Bitunix is 24/7, so the rule never applies there. IBKR 1d triggers are notify-only by design.

### Settlement exception for futures (decided Nov 25, pending a gateway test Mon Nov 30)
- **Futures daily bars close on the settlement, not the session close.** The MES daily close is the 4:00 PM ET settlement (VWAP of the last 30 seconds before 4:00 PM ET); the session runs to 5:00 PM ET. Crude (MCL) settles at 2:30 PM ET with the session to 5:00 PM ET. Verified Nov 25: the gateway's daily close matches the settlement, not the 5:00 PM ET last trade, on both MES and MCL.
- **Exception:** a futures trigger or exit evaluated on the settlement close does NOT hit the market-close manual-entry rule, because the market is still open when the settlement is known (MES: 4:00 PM ET settlement, session to 5:00 PM ET; MCL: 2:30 PM ET settlement, session to 5:00 PM ET). The monitor may enter or exit at the next run after the settlement time, while the market is open. This applies to entries and exits alike.
- **Scope:** futures only (IBKR). Stocks have no settlement separate from the close (4:00 PM ET is both), so the market-close rule still applies to stocks. Bitunix is 24/7 and never hits the rule.
- **Open implementation question (test queued Mon Nov 30, ~1:05 PM PT / 4:05 PM ET):** does the gateway expose the settlement in the forming daily bar at settlement time, or only once the bar closes at 5:00 PM ET? The daily bar's high/low keep updating until the session ends, but the close is fixed at settlement. If the gateway updates the forming bar's close to the settlement at 4:00 PM ET, the checker can read it at the 4:01 or 4:31 run and enter while the market is open. If it only shows the settlement once the bar closes at 5:00 PM ET, the exception does not work in practice and 1d futures triggers stay manual-entry. The test fetches the forming MES daily bar at ~4:05 PM ET and checks whether its close is the settlement (vs the last trade).
- **Test result (Mon Nov 30, ~4:06 PM ET, MES Dec26 conid 815824257, gateway session live): NO, the gateway does not expose the settlement in the forming daily bar.** Forming daily bar close (opened Sun Nov 29 6:00 PM ET): 7350.75. 4:00 PM ET 1h close (3:00 PM ET bar): 7346.25. Current price (forming 4:00-5:00 PM ET 1h bar): 7351.5. The forming daily close sits 4.50 points above the 4:00 PM close and within 0.75 of the live price. A re-fetch at ~4:10 PM ET showed the forming daily close had moved to 7351.0, exactly matching the forming 1h bar, so it tracks the live last trade. The settlement only appears once the bar closes at 5:00 PM ET. **Consequence: the exception does not work in practice. `SETTLEMENT_EXCEPTION_ACTIVE` stays `False` and 1d futures triggers stay manual-entry.** (Note: this does not contradict the Nov 25 finding that a completed daily bar's close is the settlement; the settlement is baked in only at the 5:00 PM ET bar close, not at 4:00 PM ET while the bar is still forming.)

### 1d line rule (decided Nov 25, in skill section 6)
- When the trigger is a 1d close, the line must be on 4h or higher (4h, 1d, or 1w). A 1d close breaking a 1h or 30m line is noise; the line has to be a real trend. Enforce at setup creation: a 1d trigger with a line below 4h is refused, not evaluated.

### 1w
- Same pattern as 1d, with week buckets (Monday 18:00 ET to Friday 17:00 ET). Not the focus now, but the same shape.

## Line decoupling (line timeframe vs trigger timeframe)

### The problem
- Currently, a setup has ONE `timeframe` doing two jobs: it is the timeframe the line is drawn on, AND the timeframe whose closes trigger the entry.
- The user draws lines on 1d/4h but adjusts on 1h for an early entry. A 1h line needs 1h bars back to the anchor, and the gateway only keeps ~1000 1h bars (~2 months). His 4h/1d lines routinely have anchors older than that, so a 1h line can't capture them.
- The slope is per bar of the line's timeframe. If the line is on 1d, its slope is per 1d bar. The trigger should be able to fire on a lower timeframe's closes (e.g., 1h) while the line stays on 1d.

### The decoupling
- The setup carries TWO timeframes: a line timeframe (where the line is drawn, e.g., 1d/4h) and a trigger timeframe (whose closes fire the entry, e.g., 1h).
- The line keeps its own timeframe: anchors are on the line timeframe, slope is per line-timeframe bar, anchor check verifies on the line timeframe.
- The trigger evaluates the line value at each close of the TRIGGER timeframe. The core math: compute the line's value at a trigger-timeframe close (using the line's slope per line-timeframe bar, counting line-timeframe bars to that instant).
- The exit is already independent (its own timeframe), unchanged.

### Relationship to 1d triggers
- 1d triggers and decoupling are related but distinct. A 1d trigger is about the trigger firing on 1d closes. Decoupling is about separating the line timeframe from the trigger timeframe.
- They combine: a 1d line with a 1h trigger (early entry on a daily line), or a 4h line with a 1d trigger (a daily close breaking a 4h trend). The 1d line rule (line >= 4h for a 1d trigger) still applies in the decoupled world.

### Scope / not approved yet
- The decoupling is a larger piece and was explicitly NOT part of the Bar line change. It needs its own design and build.
- The Bar line change (most significant timeframe wins) is done and separate.
