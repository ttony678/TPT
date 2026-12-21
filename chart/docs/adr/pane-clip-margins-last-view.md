# Pane clip, tighter margins, last view

Tony Dec 19, 2026, three asks same turn.

Pane clip: midpoint dots crossed into the price axis when
scrolling left, and some drawings showed there too. Cause: the
overlay canvas spans the full chart width including the price
axis (axis labels draw there on purpose) and only the FVG layer
was clipped. Anchors scrolled past the pane's right edge still
get coordinates from logicalToCoordinate, so every unclipped
overlay item (midpoint dots, hand drawings + anchor dots,
computed trends, defended opens, setup overlay, pending preview,
crosshair) painted over the axis; the same applied vertically
over the time-axis footer. Fix, core drawMids first, Space ported:
the overlay ctx is clipped to the pane (width minus measured
price-axis width, height minus measured time-axis height) for
all chart content. Only the intentional axis labels unclip
(restore) to draw in their axis, then re-clip: crosshair price
label, snap price label, TP/SL pick price label (Space), and the
condensed bar label in the footer, which also clamps inside the
pane width so it never crosses into the price axis. FVG clip
gains the bottom (time-axis) inset. Setup badges clamp to pane
height instead of canvas height. Header/footer crossing: chart
content stays inside the pane, never over header, footer, or
either axis.

Tighter default vertical margins: scaleMargins top 0.05 /
bottom 0.05 on the right price scale (library default top 0.2 /
bottom 0.1 wasted 30% of pane height), so candles render taller
by default while wicks stay clear of the header/footer. Core
createChart first, Space createChart same values. Manual axis
scaling and double-click reset return to these margins.

Last ticker/timeframe (Space wrapper concern; core static symbol
comes from the CLI): the Space saves the last symbol + timeframe
server-side (last_view singleton, getLastView/saveLastView) on
every pick and restores it on open instead of resetting to
ETH 1d. Server-side like drawings/setups, so it syncs across
devices. Chart queries wait for the restore so the saved view
loads first with no ETH flash; a pick made before the restore
lands wins; a failed restore falls through on ETH 1d and picks
still save. ETHUSDT 1d remains the first-ever default.
