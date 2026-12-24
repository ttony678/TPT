# Chunked history prepend; trends off by default

Tony Dec 21 2026: load more history by chunked prepend, and
trends off by default now.

Initial load stays 180 bars (switch speed). Panning within
30 bars of the left edge loads the next older 180-bar chunk,
up to a hard cap of 1980 loaded bars, then stops. Symbol/TF
switch resets loaded history.

```text
range.from < 30, not loading/exhausted/capped
  -> getChartHistory(symbol, tf, before=oldest epoch,
                     indicators=selected, rows=loaded)
  -> core history_payload: Bitunix endTime=before chunk,
     merge/dedupe by epoch (loaded row wins),
     dataset(selected groups over merged rows)
  -> client: range += added, drawings remap by anchor time,
     selectedIdx identity untouched, chunk cached per
     symbol/tf/before/selection/barKey/loaded
```

Bitunix spot history paginates backward with `endTime`
(seconds, open interval: the bar opening at `endTime` is
excluded), so `before` is exactly the oldest loaded epoch.
No older bars returns `exhausted`; at the cap returns
`capped` without fetching. A failed chunk keeps the chart,
notices once, and retries only after 15s or a new pan.

Loaded history survives toggle flips and bar-close base
refetches: the dataset effect re-merges older rows over the
fresh 180-bar base immediately (range shifts, no jump),
then recomputes only the selected groups over the merged
rows in core (`getChartHistory` with `before=null`).

Trends off by default, superseding the lazy-indicators
ADR's default-all: core `DEFAULT_INDICATOR_GROUPS` is
`fvg+opens`, `normalize_indicators(None)` returns it, the
Space `DEFAULT_TOGGLES` trend sub-toggles start off, and a
one-time prefs migration (`trendsDefaultOffV1` marker)
resets pre-change saved trend toggles off once; turning
trends back on after that persists. Explicit trends still
compute lazily as before.

Trend compute is bounded to the latest 540 bars in core
`dataset()` (the pair scan is quadratic; synthetic median
167ms at 540 vs seconds at the 1980 cap), and the client
debounces a left-edge load 250ms while trends are selected
so a pan burst recomputes once. FVG/opens compute over the
full loaded history (15.6ms synthetic at 1980 bars).
Trend anchors therefore come from the latest window;
their lines still paint/extrapolate across older panes.

Static core renders embed their datasets and cannot fetch
on pan; chunked prepend is the Space path over the same
core `history_payload`. A static render with a larger CLI
limit still gets the bounded trend window.

Return-to-current button is TV style (Tony Dec 21 2026):
dark pill, double-chevron icon, bottom-right of the pane
above the time axis and left of the price axis
(right 86px, bottom 34px), shown only when scrolled back
(15+ bars since Dec 23 2026, never in the future:
`future-projection.md`).

Opens identity fix (Tony Dec 21 2026, flaky Opens): defended
opens resolve by start epoch in core render and Space paint,
never by payload idx. A chunk payload already carries merged
indexes; shifting them again by `added` painted ticks 180
bars late, and a toggle/base re-merge shifted range by the
merge count every time. Range/hover now shift only by net
new bars in the pane (chunk 180->360 shifts 180, toggle
360->360 shifts 0). Core returns all defended opens over
loaded rows (suffix min/max, O(n)); the old latest-12 cap
made older opens vanish as chunks landed. A toggle during a
chunk/recompute invalidates the old-selection result and
re-requests/recomputes under the new selection; loaded older
rows survive. Global toggle saves serialize in flip order,
and a flip before prefs restore merges touched keys over the
saved set instead of saving defaults over it.
