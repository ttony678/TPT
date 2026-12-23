# Lazy indicators: only selected groups compute

Tony Dec 20 2026, yes: compute indicators lazily instead of
computing everything and hiding the unselected ones.

Groups: server-computed `fvg`, `trends`, `opens` (core
`dataset()`), plus client-computed `midpoints` from the same
bars. Sub-toggles share their group: FVG invalidated paints a
subset of `fvg`; broken/invalidated trends paint subsets of
`trends`. Any sub-toggle on selects the group once; all
sub-toggles off drops it. Positions and P&L/qty are overlays,
not indicators, and select nothing.

Core contract (`chart/core/analysis_chart.py`):

```python
dataset(tf, rows, indicators, symbol, cache)
  selected = normalize_indicators(indicators)  # None = defaults
  for group in INDICATOR_GROUPS:
      values[group] = compute[group]() if group in selected else []
  return {..., computedIndicators: selected, barKey}
```

`barKey` is the closed-bar identity indicators decide on:
closed count + last closed time + OHLC fingerprint of the
closed bars. The live bar ticking inside the period does not
change it; a new closed bar (or a revised closed bar) does.
Unknown group names fail loud.

Caching, keyed symbol/timeframe/barKey/group everywhere:

- Core `IndicatorCache`: bounded (256) per-process cache;
  toggle-on for a computed group is a hit, only the missing
  group computes.
- Space server: the one dataset-cache row per symbol+tf
  records `computedIndicators` + `barKey`. A period-current
  superset hit serves stripped to the selection with no core
  run. A missing group (toggle-on) computes from the cached
  bars alone, no upstream candle refetch, and the union is
  cached so the next flip is a hit. A new bar refetches
  candles computing only the selection; already-computed
  unselected groups survive in storage only while the barKey
  matches. Stale-while-error serves only groups actually
  computed, labeled stale; a missing group is never invented.
- Space client midpoints: `MidDotsCache` (perf.ts), bounded
  20, keyed symbol/tf/barKey/midpoints; unselected never
  computes, toggle-on computes from loaded bars.
- Core static render: `render(indicators=...)` computes only
  the selected server groups (default fvg+opens, trends off
  by default since Dec 21 2026, ADR history-prepend); unselected server toggles render disabled with
  "Not computed in this render", never a silent empty paint.
  Midpoints compute lazily in JS on selection, cached per
  timeframe+barKey.

Perf (181 synthetic bars, median of 30, this VM, Dec 20
2026): before, `dataset()` always computed all groups,
35.3ms (trends 34.8ms, opens 0.44ms, fvg 0.05ms). After:
all selected 35.8ms (unchanged work), trends off
(fvg+opens) 0.67ms, none selected 0.14ms, full cache hit
0.14ms. The win is exactly the unselected groups' cost,
dominated by trendlines.

Invalidation summary: toggle-on = compute missing group
only; toggle-off = no compute, stripped/hidden; new closed
bar = new barKey everywhere, recompute selected only;
symbol/timeframe switch = separate cache keys.

Opens paint identity is start epoch, not payload idx, across
lazy toggle-on, history prepend, and base refetch row sets
(Dec 21 2026 flaky-Opens fix; see history-prepend ADR).
