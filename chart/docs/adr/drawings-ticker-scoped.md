# Drawings ticker-scoped
Anchors time+price, persist across timeframes.
Slope per-bar, angle change expected.
Drawing menu trash only (Dec 18, 2026): clicking or right-clicking a
drawing shows just the trash icon; the Remove X drawings text command
shows only on empty-area right-click.
Static chart persistence (Dec 18, 2026): drawings save per symbol in
localStorage (`drawings:<symbol>`), loaded on open, saved on every
drawMids so create/drag/delete/clear all persist; load is guarded so
corrupt or blocked storage never breaks the chart. Anchor idx remaps
by time on load and TF switch because the bar window shifts between
sessions. Chart Space keeps server-side per-symbol persistence
(syncs across devices) instead of localStorage; same anchors.
Make setup (Dec 18, 2026): right-click/tap a drawing offers Make
setup beside trash. Form: direction, trigger (candle close through
line or line limit), trigger timeframe, TP (blank = no TP), size,
category; direction and category never default silently. Copy
produces a setup spec with anchor nomenclature (H-/L+ etc, anchor
kind matched to its candle OHLC+M, sign is slope) for Tony to paste
to Trade Assistant, which confirms before creating. The chart never
creates a trade or setup itself.
Make setup icon (Dec 18, 2026, Tony feedback): the drawing menu's
Make setup is a crosshair/target icon beside the trash icon, not
text; name kept in title/aria-label.
