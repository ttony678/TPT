# Build prompt: Bitunix checker perp bar source (XAGUSDT)

## Context

The user trades XAGUSDT on Bitunix (silver perpetual). Bitunix **spot has no XAGUSDT**
— the spot kline and last-price endpoints both return `{"code": "2",
"msg": "result.parameter.error"}` — so the Bitunix checker, which reads spot
only, fails on every XAG setup. The user approved evaluating XAG off the perp
closes instead (Dec 2, his word: "yes you can trigger off perp"). The XAG
short is live now (entered Dec 2 13:19 PT, 22 XAG @ 44.57, TP 44.12, exit 1d
close over 45.00) with the exit manual until this build lands; the monitor
errors on the XAG setup every run until then.

## The change

Teach `~/workspace/custom-connectors/custom.bitunix/bin/check_setup.py` a
per-setup bar source.

- New optional setup field `bar_source`: `"spot"` (default; current behavior,
  unchanged) or `"perp"`. Only a setup that declares `"perp"` uses the perp
  feed. Never infer the source from the symbol or the chart feed, and never
  silently fall back from one source to the other.
- When `bar_source` is `"perp"`, fetch klines from the futures host:
  `https://fapi.bitunix.com/api/v1/futures/market/kline`
  (the spot host `openapi.bitunix.com` has no XAG data and returns 404 for
  these paths; the fapi host is where the futures market data lives).

## Verified fapi facts (checked live Dec 2, do not re-derive from memory)

- `GET https://fapi.bitunix.com/api/v1/futures/market/kline?symbol=XAGUSDT&interval=1d&limit=3`
  returns `{"code": 0, "data": [...], "msg": "Success"}`.
- Each bar: `{"open", "high", "low", "close", "quoteVol", "baseVol", "time"}`,
  all prices as strings, `time` = ms epoch of the bar open.
- Bars come back **newest-first**. Dec 2 bar: O 43.00, H 45.01, L 42.32,
  C 44.31. Dec 1 bar: C 43.00. Nov 30 bar: C 43.03.
- `GET https://fapi.bitunix.com/api/v1/futures/market/tickers` returns all
  symbols (the `symbol` param is ignored); XAGUSDT reads `lastPrice` /
  `markPrice` as strings.
- Interval values for 30m / 1h / 4h / 1w on the fapi kline endpoint are NOT
  yet verified. Verify them live against the endpoint before wiring the
  mapping; do not assume they match the spot checker's mapping
  (30/60/240/D/W).

## Requirements

1. Spot path untouched: a setup without `bar_source` (or with `"spot"`)
   behaves exactly as today.
2. Perp bars normalize to the same bar objects the spot path produces
   (open/high/low/close plus bar-open timestamps), so trigger evaluation,
   exit evaluation, and `--anchor-check` all work unchanged on the perp
   source. The price exit must walk missed bars in order, same as spot.
3. A perp fetch failure errors loudly (same as the spot path), never silently
   falling back to spot, and never evaluating a different symbol's bars.
4. No other feed. Never Yahoo, never the execution venue's futures bars
   relabeled as spot. The perp feed is the chart the user watches
   (TradingView `XAGUSDT.P`, chart_feed `BITUNIX:XAGUSDT.P`).
5. Update the trading skill (`~/workspace/custom-skills/local-trading/SKILL.md`
   §5) and the reference doc
   (`~/workspace/goals/trading-setup-monitoring-and-paper-trading/files/trading-skill-reference.md`)
   to record the perp exception: spot is the rule, perp only for a setup
   that declares `bar_source: "perp"` with the user's approval.

## Tests

- Unit tests for perp response parsing: ms timestamps, newest-first order,
  string prices.
- Interval mapping verified live against the fapi endpoint for every
  timeframe the checker supports (30m/1h/4h/1d/1w).
- After the build, the Trader agent will add `"bar_source": "perp"` and
  `"exit": {"price": 45.00, "timeframe": "1d"}` to
  `setups/xag-short-20261202.json` and run the checker on it; the expected
  result is `exit_hit: false` (Dec 2 perp close 44.31 vs exit 45.00).
  The build itself must NOT edit any setup file and must NOT place any
  order. If the checker run needs the file wired first, say so and the
  Trader agent will wire it.

## Verification (before reporting back)

- Full test suite passes (`python3 -m unittest discover -s tests` from the
  goal dir `~/workspace/goals/trading-setup-monitoring-and-paper-trading/`).
- Checker run against the XAG setup (once wired) returns the expected
  `exit_hit: false` with no error.
- Report the test count, the live fapi interval mapping found, and any
  skill/reference updates made.

## Out of scope

No setup-file edits, no orders, no monitor changes (the checker reads the
setup file itself; if a monitor change turns out to be needed, say so
instead of making it).
