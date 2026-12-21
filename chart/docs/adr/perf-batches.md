# Perf batches 1-4 (Dec 20 2026)

Tony picked all four audit batches. History stays 180 closed
bars + live bar (Space LIMIT; core CLI default 90) until he
asks for more; these fixes make a larger limit cheaper later.

1. Price-axis watch: axis drag / vertical pan rescales price
   with no library event, overlays lagged/jumped. While a
   pointer is down (+ settle frames), rAF-probe the price at
   pane top, repaint only when it moved. Idle cost zero.
2. Coalesce paints: drawMids() schedules, paintMids() paints,
   one paint per frame max. ~40 call sites, duplicate
   range/crosshair/tick draws collapse into one.
3. Precompute per dataset: midpoint defended dots via suffix
   min/max of closed closes O(n) once (was O(n^2) per paint;
   live candle excluded, never undefends), bar epochs +
   binary-search nearest, spacing once per paint, id maps,
   dirty-checked localStorage save, remap only on dataset
   change, cached date formatter. Trendlines: 35% test
   before the bar scan, break at break bar, multiplicative
   level walk; identical output verified on BTC/ETH/LTC/XRP
   x 5 TFs, ~300ms -> ~25ms at 181 bars.
4. Dataset cache (Space wrapper): computed lines decide on
   closed candles, so a dataset fetched inside the current
   period stays correct until bar close; live candle rides
   the 1s tick. Server serves the period-current cached
   payload (contiguity-checked, manual refresh forces core),
   client keeps TF/symbol round trips fresh until period end.
