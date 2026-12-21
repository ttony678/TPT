# Live candle never decides
Never anchor, break, FVG form/mitigate, undefend.
Closed candles decide.
First 30m of a period the forming 30m bar is absent from Bitunix
history; synthesize the live candle flat at last closed close so the
new period renders immediately, real sub-bars replace it as they land.

5s live tick (Tony Dec 20 2026): efficient, minimal data only.
Full dataset (180 bars + 100 30m sub-bars + FVG/trends/opens)
fetches on open, symbol/TF change, manual refresh, and bar
close only; computed lines cannot change inside a period.
Every 5s the Space requests core live_tick(): Bitunix
last_price only (61B upstream), merges close/high/low into the
forming candle in place (no view/cursor/pane reset). Once per
30m close the tick reconciles with the single latest closed
30m bar so live high/low stay exact, not just tick-sampled.
Stale full payload retries every 30s; a boundary fetch that
races Bitunix publishing (missing bar) retries until contiguous.
Drawings/setups push: mutations invalidate only their own
query key (drawings:<symbol> / setups:<symbol>) on every open
client, never the chart query; a push landing mid-drag is
picked up by the drag-end refetch.
