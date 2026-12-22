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
5. Switch warming (Dec 21 2026): profile showed a cold
   switch pays cacheGet + core + two Bitunix fetches +
   cachePut (three Python spawns, ~190ms before network);
   trends dominate compute (~22ms of ~23ms all-groups at
   181 bars). Indicators are global (one prefs singleton),
   so one warmed payload per symbol+TF+selection serves
   every switch until bar close. Space prefetches on
   TF/ticker intent (pointerdown/hover/focus) and idly
   warms the other TFs nearest-first, sequentially, after
   the painted chart settles; warming stops on switch,
   hide, stale serve, or upstream error, and never forces.
   Last-view saves debounce latest-wins (hide flushes);
   drawings/setups keep 30s staleTime for round trips.
   Core live-candle aggregation fetches only elapsed 30m
   sub-bars (cap 100, weekly unchanged).

## 100ms transition delay (Dec 21 2026)
Ticker/TF switch keeps the previous chart painted
(placeholderData) with no Loading banner/overlay for the
first 100ms; the indicator appears only if still fetching
after that, so cache-hit switches never flash. Core static
render preloads all TFs (synchronous switch, same constant
pinned); Space port gates banner + first-load overlay on
`showTransitionLoading` (perf.ts).

## One loading surface cold start (Dec 21 2026)
Two loading screens on LTC first start: blank pane while
last-view/prefs restored (chart query disabled), then a
fresh 100ms timer at fetch start showed the Loading
overlay as a second screen; an error retry could stack
overlay under the error panel. The delay now runs from
the first pending state (restore counts, symbol/TF
landing mid-wait never restarts it) and
`chartLoadingSurface` (perf.ts) picks exactly one of
cold overlay (nothing painted, generic text), switch
banner (previous chart painted), or error panel
(replaces the overlay). History prepend loads silently
over the painted chart, never a surface.

## Switch fade (Dec 21 2026)
Instant cache-hit ticker/TF switches swapped the whole
chart in one frame and felt jarring (Tony). Picking a
different symbol/TF over a painted chart dims the chart
layers to 0.55 opacity (90ms ease-out in the Space, so a
slow load fades the old chart out under the switch
banner) and eases back to full opacity over 160ms when
the matching payload paints; a failed load restores full
opacity under the error banner. Cache hits stay instant:
dim and new data land in the same paint, so the visible
effect is fade-in only, and the 100ms loading delay above
is untouched, so no banner ever flashes. Cold start,
re-picking the shown view, same-view refresh, history
prepend, and prefers-reduced-motion never dim. Only the
chart layers fade; price-axis label, banner, and the >>
button stay at full strength. Core render() carries the
same dim/fade-in for its synchronous TF switch (no
fade-out phase: every TF is preloaded); Space port is
perf.ts `switchFade*`, unit-tested.

Tuning (Dec 21 2026, later): Tony reported BTC->LTC
cached still felt instant; the 0.55 dim cleared in the
same paint that set it, so no dimmed frame ever showed.
Superseded values: dim 0.40, fade-out 110ms, minimum
dimmed hold 150ms from the pick (~9 frames at 60fps,
`switchFadeClearDelayMs`; core uses transition delay),
fade-in 260ms. New data still paints immediately
(dimmed) on a cache hit; only the opacity clear waits
out the hold, and a slow load past the hold clears at
once. Reduced motion still skips the dim entirely.

## No loading text, fade only (Dec 21 2026)
Tony: remove loading text, fade is sufficient and clean.
Supersedes the 100ms transition delay and one-loading-
surface entries above: switch and cold start show no
Loading text, banner, or overlay; the switch fade is the
only transition signal and cold start paints when data
lands. Error, stale-cache, and upstream notices remain:
error panel on a failed first load (nothing painted,
`chartErrorSurface` in perf.ts), banner over a painted
chart. Core render() pins the rule; Space is the port.
History prepend stays silent.
