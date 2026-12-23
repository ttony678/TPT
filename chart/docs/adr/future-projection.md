# Future projection and horizontal slot snap

Tony Dec 23 2026: "we can't project into the future. In TV I
like scrolling to the right and getting a sense when a trend
may come into play"; "TV seems to snap its horizontal
movements to the center of each candle"; and the >> button
"gets in the way when future projecting".

Decision: the chart is a row of integer bar slots. Loaded
candles come first, then 500 dated future slots with no candle
(500 = the max visible width). Everything horizontal stands on
a slot center.

```text
slot(x)     = clamp(round(fractionalLogicalAt(x)), 0, live+500)
epoch(slot) = candle epoch, or live epoch + k * timeframe
slot(epoch) = past the live bar: live + round(delta / timeframe)
              otherwise: nearest candle
```

- Projection: future slots are whitespace points on a separate
  invisible line series with its own overlay price scale. Axis
  dates and grid continue past the live bar; nothing paints and
  autoscale ignores it. They never go on the candle series: a
  live `series.update()` throws once a later point exists there.
  A timeframe switch clears them before the candles swap, so ISO
  dates and epoch seconds never share one time scale.
- Rays, active computed trends, and setup lines already ran to
  the price axis. Unmitigated FVG boxes now do too; mitigated
  boxes keep their fixed end.
- Snap: hover, sticky, glide, and drawing aim (and the Space's
  TP/SL pick) all use slot centers, flipping at bar midpoints.
  This supersedes the Dec 18-19 free fractional-logical cursor in
  mobile-layout.md. Vertical stays free, with the OHLC+M snap on
  real candles only.
- On a future slot the date pill shows that bar's start, the
  OHLC readout blanks, and no price snaps: there is no candle to
  borrow from. Make setup labels such an anchor `?`.
- Anchors may be placed on or dragged to a future slot. Their
  time persists and remaps by extrapolation, never clamping back
  to the live bar. Ctrl+wheel and aim pinch anchor there too.
- The >> button is history-only: it appears once the view is 15
  or more bars behind current (a quarter of the 60-bar phone
  screen) and never while projecting. This supersedes the half-bar
  threshold in setup-visuals.md.

Limit: Lightweight Charts 4.2 keeps the last two candles in
view and does not count whitespace toward that, so a view
projects at most its own width minus two bars (about 58 future
bars at 60 visible, 498 at the 500-bar cap). Zoom out to see
further. Measured in Chromium against core `render()`.

Space-first (live Dec 23 2026), then ported into core
`render()`. The startup batch and durable candle cache that
shipped alongside are wrapper-only and have no core part.
