# RSI lower pane

Tony Dec 24 2026: RSI in its own collapsible pane under the
price chart, about a quarter of the chart height.

- White RSI (Wilder, 14), yellow Avg (14-bar SMA of the RSI).
  No shading. Avg is a dependent checkbox: hidden unless RSI is
  checked, its choice remembered while hidden. RSI is off by
  default and computes only while on.
- Guides: 20 and 80 grey dashed, 50 the same but fainter. No
  30/70. 20 and 80 are always visible: autoscale spans at least
  18-82 and grows past that only when the visible lines do.
- Cursor: x stands on the bar slot like every cursor
  (`future-projection.md`), y is free and reads an RSI value.
  RSI/Avg values show beside the collapse icon only while a
  cursor is up in either pane. Current values are always pills
  on the right axis.
- Drag pans, pinch and wheel zoom, long-press raises the touch
  cursor. A tap in this pane never selects or draws.

```text
closes = older warmup closes + loaded closes (live bar last)
rsi    = wilder(closes, 14); avg = sma(rsi, 14)
paint  = the last len(loaded) values of each
scale  = min(18, visible low - 2) .. max(82, visible high + 2)
```

Warmup: Wilder smoothing depends on its seed for a few hundred
bars, so values are eventually consistent over about 500 older
bars.

## Standalone `render()`

Lightweight Charts 4.2 has no panes, so core paints the pane on
its own canvas from the price chart's time scale. Three Space
behaviors have no literal standalone form:

- Background deep fetch: a self-contained file cannot fetch. The
  CLI fetches the 500 older closes and embeds them
  (`rsi_warm`), so values are converged at first paint. A failed
  warmup fetch warns and seeds from the drawn bars.
- Live updates: the file has no live feed. The forming candle is
  included as of render time, and the computation is keyed on the
  last close, so a changed close recomputes.
- Server-saved prefs: RSI, Avg, and collapsed persist in
  `localStorage`, per browser.
