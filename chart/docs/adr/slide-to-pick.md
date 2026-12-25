# Slide to pick

> Dec 25 2026 note (Epic 9.2): the hold threshold below (250ms)
> matches QS_HOLD_MS in quickswitch.ts. Sections describing the
> standalone/core render() copy are historical: render() was
> removed Dec 25 2026 (chart/docs/adr/render-removal.md); the
> Space/hosted client is the only implementation now.

Tony Dec 24 2026, after using it on an iPhone in the Chart Space:
"Winner! ... let's lock this down."

Decision: on phones, press the ticker or timeframe control, slide
up a column of choices, release to switch. One thumb, one motion.

```text
 ticker column        timeframe column
 All tickers (search)   30m
 favorite #N            1h
 ...                    4h
 favorite #2            1d
 favorite #1            1w
 [ticker]               [timeframe]   <- thumb
```

- Rows run bottom-to-top, first choice nearest the thumb.
  Timeframes are [1w, 1d, 4h, 1h, 30m]. Favorites invert the same
  way: #1 is lowest and the list reads upward. "All tickers" on top
  opens the existing search.
- The switch happens once, on release, at the release point.
- Sliding sideways or back onto the control cancels. Releasing on
  the current choice changes nothing, so cursor, selection, zoom,
  and undo survive.
- A normal tap is unchanged, including a slow one. Mouse and
  desktop are unchanged.

```text
press   -> pressed          (or blocked, when guarded)
pressed -> open             up 10px, or held 250ms
open    -> highlight = row under the thumb
release -> on another row:   switch once
           on current row:   nothing
           off the rows:     cancel (a hold that never slid = tap)
interrupt -> cancel; the click that follows is swallowed
```

| Threshold | Value |
|---|---|
| Slide up to open | 10px |
| Hold to open | 250ms |
| Rest on a row to preload (Space only) | 150ms |
| Row height | 48px |
| Sideways slack, overshoot past the top row | 28px each |

## Guards

- Drawing in progress: the slide never opens and says "Finish or
  cancel the drawing first." The ray stays put.
- Picking on the chart, or a finger already on the chart: the slide
  never opens, silently.
- A second finger, the app going hidden, or rotation/resize cancels
  a live slide. A lost touch (`pointercancel`) never chooses.

## Hint

Up chevrons stay on the controls. A "Hold and slide up" pill shows
once, until the first slide opens or 8 seconds pass, remembered in
`localStorage` (`chart.qsHintSeen`).

## Standalone `render()`

Core is a port of the Space's `quickswitch.ts` and calls the
switches that already existed:

```text
release on timeframe row -> loadTf(tf)
release on favorite row  -> chooseTicker(symbol)  (search uses it too)
release on All tickers   -> openTickerPane('')
```

Where the standalone UI differs:

- Timeframe control: the Space has one button that opens a menu;
  standalone has a button per timeframe. A slide starts from any of
  them, and the chevron marks the active one. Tapping one still
  loads it directly.
- Timeframe rows: only timeframes embedded in the file are listed,
  in the same order. The CLI default embeds 1d and 4h.
- Ticker control: the read-only ticker input. A static file embeds
  one symbol, so choosing another relabels and says it loads in
  Chart Space, exactly as the search pane does.
- Preload: none. Every listed timeframe is already in the file and
  another ticker cannot be fetched.
- Picking: only the exit-ray pick exists here, not the Space's
  TP/SL price pick.
- Notice: shown in the OHLC strip, the standalone's only notice
  line; the next OHLC update replaces it.
- Tap while drawing: a hold counts as a slide attempt only after the
  full 250ms. The Space counts it on its first 40ms timer tick, so
  an ordinary tap there can show the notice and be swallowed. That
  contradicts "normal tap unchanged", so core does not copy it.

## Later, not built

The ticker column may scroll through a longer list (watchlists).
Today every favorite must fit on screen above the bar.
