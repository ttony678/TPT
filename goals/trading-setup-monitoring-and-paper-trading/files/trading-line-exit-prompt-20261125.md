# Prompt: Line-based exit for trading setups (Nov 25, 2026)

Give this prompt to one agent (the agent building the trading system, or a fresh agent with access to this workspace). One agent owns the whole pass. Do not split it across agents: the skill and the checkers drifted before precisely because they were edited in separate passes by different agents.

## Context

The user trades per-setup plans. A setup is a JSON file that authorizes one trade. The trading skill is the single source of truth: `~/workspace/custom-skills/local-trading/SKILL.md`. Read it in full at the start and follow it exactly. If this prompt and the skill ever disagree, the skill wins, and say so in your report.

Current state: a setup's `exit` is a price level, e.g. `{"price": 7168, "timeframe": "30m"}`. The checker compares bar closes on the exit timeframe to that fixed price and fires `exit_hit` when a close goes beyond it (below for long, above for short). The exit walks all missed bars in order and only fires on a bar that closed after the entry (the exit watermark is seeded at entry).

The gap: the user also exits on trendline breaks, e.g. "long off support, exit on a 4h close below the uptrend line." That is a line, not a price level. The entry trigger is already a line (anchors + log slope), and the checker already knows how to compute a line value at any bar. A line-based exit applies that same computation to the exit's bars. The design does not need to change: the exit is monitor-evaluated (close-based), not an exchange-side order, which is what keeps it flexible.

## The capability

A setup's `exit` can be a line instead of a price level. The line has the same shape as the entry line:

```json
"exit": {
  "line": {
    "anchor1": {"price": 7100, "time_utc": "2026-11-25 11:00"},
    "anchor2": {"price": 7120, "time_utc": "2026-11-25 15:00"},
    "log_slope_per_bar": 0.0005
  },
  "timeframe": "4h"
}
```

Rules:
- `exit` has EITHER a `price` (existing behavior, unchanged) OR a `line` (new). Never both. If both are present, refuse loudly.
- The exit line's slope is per bar of the EXIT timeframe (not the trigger timeframe). The setup author defines it; the checker uses it as given.
- The exit direction is the same as a price exit: long exits on a close BELOW the line, short exits on a close ABOVE the line.
- The exit walks ALL missed bars in order (existing behavior). It fires if ANY missed bar's close crossed the line.
- The exit only fires on a bar that closed after the entry (existing watermark behavior, unchanged). A pre-entry bar cannot trigger it.
- The pairing check applies to the exit line exactly as it does to the entry line: the exit line's anchors must match an exact OHLC value on their bar, on the exit timeframe, to the cent, and the `chart_feed` must match the bar source. A mismatch refuses to arm.

## Items

### P0-1: IBKR checker — line-based exit

File: `~/workspace/custom-connectors/custom.ibkr/bin/check_setup.py`.

In the exit evaluation (the block that currently handles `exit_tf` of 30m/1h/4h with a fixed `exit_price`), add a dispatch: if `exit_cfg` has a `line`, evaluate the line; if it has a `price`, use the existing price-level logic unchanged. If it has both, error loudly.

For the line exit, for each missed bar on the exit timeframe:
- Compute the line value at that bar's open: `line_value = anchor2_price * exp(slope * bars)`, where `bars = (bar_open_ts - anchor2_time) / bar_seconds` and `bar_seconds` is the exit timeframe's bar length (30m 1800, 1h 3600, 4h 14400). Reuse the trigger's line math; do not invent a second formula.
- The missed bars already carry `open_utc` (string, `%Y-%m-%dT%H:%M:%SZ`) and `close`. Parse `open_utc` to get the bar open timestamp.
- Long: the bar hits if `close < line_value`. Short: the bar hits if `close > line_value`.
- `exit_hit` is true if ANY missed bar hits. An empty missed list means no exit (nothing new to evaluate), exactly as for price exits.

Output: in addition to the existing `exit_close` and `exit_timeframe`, report `exit_line` (the line value at the last closed bar on the exit timeframe) so a report can show both the close and the line. Keep `exit_price` absent when the exit is a line (do not set it to null or 0; omit it).

Acceptance test: create a throwaway setup with a flat line exit (slope 0) on 30m, long, line at a price below the current 30m close. Run the checker. Verify `exit_hit` is false and `exit_line` equals the flat price. Then create a second throwaway with the flat line above the current 30m close (so the last closed bar is below it) and a watermark seeded to an older bar so the last closed bar is in the missed list. Run the checker. Verify `exit_hit` is true. Delete both test files after.

### P0-2: Bitunix checker — line-based exit

File: `~/workspace/custom-connectors/custom.bitunix/bin/check_setup.py`.

Same capability for crypto. The Bitunix checker already evaluates lines for triggers; apply the same treatment to the exit. The exit can be a `price` (existing) or a `line` (new). The line is evaluated on Bitunix spot bars at the exit timeframe (native intervals 30m/1h/4h/1d/1w). Long exits on close below the line, short on close above. Walk missed bars in order; fire if any hits. Report `exit_line` for the last closed bar. If both `price` and `line` are present, refuse loudly.

Acceptance test: same shape as P0-1, on a throwaway Bitunix setup (flat line, 1h exit). Verify `exit_hit` false when the line is below the close, true when a missed bar closes below it. Delete the test file after.

### P1-1: Anchor check — exit line

File: `~/workspace/custom-connectors/custom.ibkr/bin/check_setup.py` (`--anchor-check`) and the Bitunix checker's anchor-check mode (if it has one; if not, say so in your report and do not build a second one).

The `--anchor-check` mode currently verifies only the entry line (`setup["line"]`). Extend it to also verify the exit line (`setup["exit"]["line"]`) when the exit has one. Rules:
- Each exit-line anchor must match an exact OHLC value on its own bar, on the EXIT timeframe, to the cent. Same rule as entry anchors.
- The exit timeframe may differ from the trigger timeframe. Fetch the bars needed for each line's timeframe (do not assume they match).
- The output must distinguish which line each anchor result belongs to (e.g. an `exit_line` field or a `line` label per anchor result). A mismatch on either line refuses to arm, with a reason naming the line.
- If the exit is a price level (no line), there is nothing to verify for the exit; the anchor check passes on that side.

Acceptance test: create a throwaway IBKR setup with a valid exit line (anchors taken from real recent bars on the exit timeframe, verified by reading the gateway history first). Run `--anchor-check`. Verify exit 0 and the output marks the exit-line anchors as matched. Then create a second throwaway with a deliberately wrong exit anchor (price off by a dollar). Run `--anchor-check`. Verify exit 1 and the reason names the exit line. Delete both test files after.

### P1-2: Skill documentation

File: `~/workspace/custom-skills/local-trading/SKILL.md`.

Update the skill so the line-based exit is documented in the same places the price exit is:
- Setup schema (§1 and §5): `exit` can be a price level OR a line. Show both forms. State the never-both rule.
- Exit evaluation (§4): the line is evaluated per missed bar on the exit timeframe; long exits on close below the line, short on close above; the watermark rule is unchanged (only bars after entry can fire it).
- Anchor check (§5): the pairing check covers the exit line as well as the entry line; the exit line's anchors must match exact OHLC values on the exit timeframe.

Acceptance test: read back the updated sections and confirm the line exit is documented in all three places, with the never-both rule stated.

## Regression checks (run these, do not skip)

- Run the IBKR checker on the live MES long setup `~/workspace/custom-connectors/custom.ibkr/setups/mes-long-tp7225-20261125.json` (price exit 7168, 30m). Verify `exit_hit` is still false, `exit_price` is still 7168, and the exit evaluation is unchanged.
- Run the IBKR checker on a throwaway 1h trigger setup (flat line, long) and confirm the trigger still evaluates correctly (no regression from any shared-code change).
- Run the Bitunix checker on a throwaway price-exit setup and confirm the price exit still works.

## Deferred / out of scope

- Indicator-based triggers (moving-average cross, RSI, etc.). The checker would have to compute indicators; not in this pass.
- Price-level entry triggers ("enter when 1h closes above 7200"). A separate item; do not build it here.
- 1d/1w trigger timeframes for IBKR (session/week aggregation, already deferred).
- Any change to the live MES long setup. It keeps its price exit (7168). Do not touch it.
- Any change to the monitor cron body or its schedule. The monitor reads the skill; the skill is the source of truth.

## Report back

Report back to the Trader chat with one line per item (P0-1, P0-2, P1-1, P1-2, plus the regression checks), each with its acceptance-test evidence quoted (the checker output or the skill read-back). Say explicitly if any item could not be verified live and why. Do not claim a fix is done until its test passes.
