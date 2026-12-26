# Chart client changelog (moved out of App.tsx, Epic 9.1)

The running design log that used to head `chart/app/space/client/src/App.tsx` (746 lines). New entries go here, newest last, same style: date, what changed, why. The short header left in App.tsx points here.

---

Chart client: the one UI source (App.tsx + client modules),
shared byte-identical by template, Space, and hosted; the
TEMPLATE.json manifest hashes are the sync proof
(chart/docs/adr/render-removal.md). All calculations and theme
come from the core engine ({{TPT_DIR}}/chart/core/), consumed
live via the privileged host handler (server/src/privileged.ts);
never fork calculation logic here. Wrapper concerns:
symbol/timeframe selection, server-persisted drawings, touch
placement.
Dec 18 2026: midpoint dots plain chosen color,
white ring removed in core and ported here; defended-open tick
lineWidth 2 -> 4 in core and ported here; ticker UI borrowed from
TradingView in core and ported here: single ticker in a search bar
top left, click opens a centered pane with hard-coded Favorites
BTCUSDT/ETHUSDT/LTCUSDT/XRPUSDT/MES1!, no ticker row. Wrapper
difference: in the Space a favorite actually loads that symbol
(core static HTML only relabels). All Bitunix tickers (Dec 20
2026): core catalog fetch/merge/cache/search/precision landed
first; the pane searches core via searchSymbols (Favorites
pinned, futures-only badged, honest no-spot-candles error) and
every price label uses core precision via fmtPrice, ported
from render(). Typing search (Dec 24 2026, backlog T1-T4,
Space-first, core parity pending): desktop type-anywhere
opens the pane with the typed character, Enter waits for
results matching the typed text and loads the highlighted
row (Up/Down move it, no hover preload), and core ranking
puts Favorites before exact matches ("b" -> BTCUSDT first).
RSI pane (Dec 24 2026, backlog R1-R5, Space-first, core
parity R6 pending): white Wilder-14 RSI + yellow 14-period
average in a collapsible lower pane (second synced chart,
~1/4 height, dates at the bottom, faint 30/70 guides, no
shading), Avg checkbox hidden unless RSI is checked and
remembered, collapsed state per device, live-candle
updates, cursor reads RSI/Avg at the cursor bar in both
panes, drag/pinch/wheel on the pane, taps there never
draw. Math client-side (rsi.ts, like midpoints); history
warmup eventually consistent (Tony approved): first paint
normal window, background chunks to ~500 bars recompute.
Free RSI cursor (Dec 24 2026, Tony: "more free cursor in
rsi, no need to snap there, horizontal still candle
aligned"): driven from the RSI pane (mouse hover, touch
long-press inspect, sticky glide) the cursor's vertical
position is the pointer/finger's own RSI-scale value,
horizontal line + axis label there, no snap to RSI/Avg or
OHLC and no on-line marker; horizontal still snaps to the
bar-slot center (future slots included) and the legend
still reads the cursor bar's RSI/Avg. A main-pane cursor
keeps the old RSI readout (vertical + axis label at the
bar's RSI, no horizontal line); main pane unchanged.
Guides + scale (same day, Tony): 20/80 grey dashed and
more visible, 30/70 faint as built, 50 transparent grey
dashed; the pane autoscales vertically to the visible
bars' RSI/Avg with padding (fixed 0-100 smushed the line
mid-pane), axis labels and current-value pills still
true RSI values. 30/70 guides then removed (Tony same
day); 20/80 grey dashed and 50 transparent grey dashed
remain. The 20/80 guides are always visible (Tony same
day): the autoscale range always spans at least 20-80
plus a small margin, expanding past a guide only when
the visible RSI/Avg does, so the line spreads as much
as that allows. The RSI/Avg labels by the collapse icon
are gone at rest (Tony same day; they only duplicated
the right-axis current-value pills): they appear only
while the cursor is up, reading the cursor bar.
Space-first, core parity with R6 pending.
Phantom finger fix (Dec 25 2026, census+lifecycle, phone gate
pending): TouchEvent.touches census reconciles pointersRef on
every touchstart/touchend/touchcancel; lifecycle events
(visibilitychange hidden, pagehide, blur) reconcile against
an empty census; return events (visible, pageshow, focus)
backstop. Eviction = cancel semantics (never tap/confirm).
Principle:
minimum logic outside core, pass into core wherever possible.
Favorites, dataset construction, theme, and the no-candles error
all live in core and arrive via getWatchlist (favorites) and the
getChart payload (the rest); the Space re-declares none of
them. What remains here is the render() JS
port (embedded in a Python f-string, cannot be consumed as a
component) plus wrapper concerns: selection state, persisted
drawings, stale cache, touch. Zoom-out sync (Dec 18 2026):
visible width caps at 500 bars instead of the data length, and
the data-extent boundary clamp is gone, so zooming/panning past
the data shows empty space (TradingView-style) instead of bars
pushing against the boundary and moving the ctrl+wheel anchor
bar. Ctrl+wheel also reads tracked Ctrl key state (S.ctrl),
because the panel can drop ctrlKey from the wheel event.
Indicator labels sync (Dec 18 2026): normal case no emoji (FVG,
Trends), failure cases emoji (FVG 🚫, Trends 💥 broken,
Trends 🚫 invalidated), landed in core render() first. Anchor
drag lock sync (Dec 18 2026): Tony found moving a trendline
anchor fought the chart and shifted the whole page. Core
render() landed it first: #chart touch-action:none, anchor
mousedown preventDefault + handleScroll/handleScale false for
the drag, mouseup restores both. Ported here on pointer
events; restore returns to the Space baseline (mouseWheel off,
custom wheel handler) instead of core's plain true, and
pointercancel restores too so the chart never stays locked.
Mobile shell sync (Dec 18 2026, steps 1-2): core render() body.m
moves controls to a bottom bar in thumb reach, OHLC becomes an
11px single line on top, indicators hide behind an Indicators
button opening a sheet above the bar, tools join the bar as a
row, buttons min 40px, ticker 16px/92px so iOS does not zoom,
and the initial range is the last 60 bars (to n+2) instead of
fitContent. Ported here; wrapper differences: mobile is width
only (<=900px, core also requires pointer:coarse) because the
Muse panel is narrow on desktop too, and Refresh/as-of/remove-all
ride in the bar's horizontal scroll area after Indicators.
Mobile fixes sync (Dec 18 2026, Monitor round 1): core landed
OHLC box-sizing, sheet safe-area offset, pane search input 16px,
bar source span hidden, indicator label rows, ticker 72px +
tighter bar buttons, and reload on breakpoint flip. Ported with
two argued wrapper differences: rotate flips reactively instead
of reloading (symbol/TF/toggles/drawings survive; range resets
like initialRange), and the mobile bar uses a TV-style timeframe
pill opening a TF row, because ticker+5 TF+tools+Indicators
cannot fit a 390px bar and Indicators sat off-screen; the source
span hides like core, Refresh becomes an icon, stale shows by
the OHLC line, and the trash-count button is desktop-only
(mobile: tap a line for trash, remove-all in Indicators sheet). Also: sheet/TF
backdrop dismiss, long-press menu, 20px touch hit threshold,
pinch clamped to the wheel 4..500 bar bounds, canvas realloc
only on size/DPR change, OHLC deduped per candle and returning
to the live candle on pointer leave, landscape safe-area sides.)
TV gestures sync (Dec 18 2026): Tony wants TradingView behavior:
one finger scrolls, long-press (450ms still) gives an inspect
cursor following the finger with the chart locked, release
returns OHLC to the live candle; pinch zooms clamped 4..500.
Tap selects a drawing (trash menu), a moved touch is a scroll
never a tap, long-press is never the menu (mobile remove-all
moves into the Indicators sheet). Armed tool: touch-drag
previews the anchor, release places it; anchor grab 22px, line
hit 20px, snap 24px. Core render() landed first with pointer
events, DPR canvas, TF-switch bar-count preserve + active TF;
ported here (TF active already outlined; DPR already scaled).
Sticky cursor sync (Dec 18 2026): long-press places/moves the
inspect cursor, release stays anchored to time+price through
scroll/pinch/zoom/TF; tap elsewhere glides it there (180ms),
tap on it dismisses only, drawing tap still selects, pinch and
scroll never dismiss, Escape dismisses, OHLC stays on the
sticky candle. Core render() landed first; ported below.
Relative-glide-only fix (Dec 18 2026): cursor jumped on release
and on continue. Anchor is exact (fractional logical + unsnapped
price) so release stays put; with cursor up, touch captures
cursor pos + touch start and moves by delta, long-press never
re-places/snaps to finger (places only when no cursor).
Resume-exact fix (Dec 18 2026): still jumping on continue; the
glide origin now resets at the 10px threshold crossing (core
first), so the cursor resumes from exactly where it was left
instead of teleporting by the threshold distance.
Crosshair guard fix (Dec 18 2026): still not working; Claude
root cause: the library's subscribeCrosshairMove fires for
touch and overwrote the touch-owned cursor with the finger's
absolute point during inspect/glide and after release. Core
made the handler mouse-only (return while touchActive or
<800ms since last touch); ported below.
Armed-tool lock sync (Dec 18 2026): core chartBaseline() also
gates vertTouchDrag and pinch on !drawMode, so an armed tool
owns the touch entirely (no vertical pan or pinch fighting
anchor placement). Ported into applyBaseline below. Rotate:
core reloads on breakpoint flip with no persisted state; the
Space keeps its argued live re-layout, state survives.
Static drawings sync (Dec 18 2026): core static HTML now saves
drawings per symbol in localStorage (drawings:<symbol>, guarded
load, save on drawMids, anchor idx remap by time). Reviewed, no
port: the Space already persists drawings server-side per symbol
(listDrawings/createDrawing/updateDrawing/deleteDrawing/
clearDrawings, anchors time+price remapped by time), which syncs
across devices; a second localStorage copy would double-store.
Make setup sync (Dec 18 2026): right-click/tap a drawing offers
Make setup beside trash (core render() first). Form collects
direction, trigger, timeframe, TP, size, category (direction and
category never default silently); Copy produces a setup spec with
anchor nomenclature (H-/L+) for Trade Assistant confirmation.
Nothing is created here or in core.
Setup overlay sync (Dec 18 2026): core landed Save setup first
(chart-local watching/live setup tied to the drawing, watching
glow+badge, live entry ray green/red + fill marker + muted setup
line, TP/SL dotted, Positions toggle, P&L/qty hidden by default,
exit pick existing/draw/price/none, reanchor updates setup, no
auto trade). Ported below; wrapper difference: setups persist
server-side per symbol (listSetups/saveSetup) instead of core
localStorage, same model.
Make setup icon + pane clearance sync (Dec 18 2026, Tony
feedback): core landed first, drawing menu Make setup is now a
crosshair/target icon beside the trash icon (not text, name in
title/aria-label), and the setup pane carries bottom padding so
Save/Copy/Cancel scroll clear of the Muse bottom taskbar.
Ported below; Space clearance is a pb-safe-offset spacer inside
the scrollable pane (core: 82px + safe-area inset padding).
Compact setup pane (Dec 20 2026, Tony): caption text dropped
behind info icons beside labels (tap = small description
pane: line anchors, trigger, expiry, TP/SL, entry, exit);
Direction/Trigger, TP/SL, Instrument/Category paired side by
side, exit radios two columns, tighter buttons/inputs, so
most options fit with minimal scrolling. Dialog is a flex
column inside the safe-area-padded overlay: form scrolls in
the full remaining height, Save/Cancel/Copy pinned at the
true bottom above the taskbar (sticky footer + safe-offset
padding left the bottom third blank). Space-first; core
sync pending. Info-pane dismissal (Dec 20 2026, Tony): tapping
away from an open info pane dismisses it; on desktop the info
icon only shows while hovering its label/field (touch: always).
Live trade v1 (Dec 20 2026, Tony: start adding logic for a
live trade, BTC the example, anchor it on the 30m timeframe
as closely to when it was actually made): entry time is the
exact fill timestamp (pane datetime field, defaults now,
editable for a trade made earlier) instead of the start of
whatever candle was open at save; the fill marker/entry ray
paint at the fractional bar index (perf.fractionalIdx), so
the fill sits inside its bar on every timeframe, closest on
30m. Trigger gains Market (already in position, requires
entry price+time; Close/Limit unchanged for watching).
importLiveTrade places an existing position chart-locally:
entry horizontal ray anchored at the 30m bar containing the
fill, exit ray reused when the identical line is already
drawn, idempotent per fill, never a venue trade. BTC long
placed from TPT btc-long-1d-20261219b (entry 46375.1 at
Dec 19 21:53:40 PT, TP 47442.6, $20 x50, exit 1d close
under Dec 4->9 downtrend). Space-first; core sync pending.
No LIVE LONG/SHORT badge (Dec 20 2026, Tony): the green
(long) / red (short) entry ray itself means live; it
paints only while the setup is live, so closing the
position removes it. Watching/expired badges unchanged;
the P&L/qty toggle still shows its numbers alone.
Entry label (Dec 20 2026, Tony): just the price on the
price axis at the entry level, no "ENTRY" word and no
in-chart label beside the fill point (that first placement
was wrong: "You didn't put the price in the right place");
direction stays on the ray color. It is a library price
line (Tony Dec 20 2026: "match the label design on the
current price... Reuse library objects when possible",
superseding the hand-painted 17px/12px copy, whose shading
filled the whole axis width instead of hugging the text
like the current-price label): blue background (#2962ff)
white text, line itself hidden, the green/red entry ray
still paints on the overlay. No anchor/fill dot at all
(Tony Dec 20 2026, superseding the solid-dot step): the
ray just starts at the exact fill point.
Axis labels stack (Dec 20 2026, Tony, TV screenshot): no
axis price may overlap another. The library labels
(horizontal-ray, entry, and TP/SL price lines) align
among themselves; the labels we paint (cursor/snap,
off-pane fallbacks for entry, live TP/SL, and the TP/SL
pick, plus the two-line current-price box below) collect
during paint() and paint at
stackAxisLabels centers (axislabels.ts): flush stack in
price order, a label only passes another when its price
actually crosses, stacking around every library label as a
fixed obstacle. Their box copies the library label
geometry (text-hugging width, rounded right corners) so
shading matches the current price. Obstacles sit at the
library's aligned centers, not true price y (Dec 20 2026,
Tony: "It's overlapping the entry label" - alignLabels
displaces a colliding stack, and painted labels stacking
around true-price boxes could cover the displaced entry;
planLibraryLabels in axislabels.ts replicates the pass).
The library pass never checks the pair straddling the
pane center, so a label it leaves overlapping another
demotes to the painted stack for that paint (entry
protected over TP/SL/pick over ray), slotting clear
instead of covering the entry.
Space-first; core sync pending.
Horizontal Ray price label (Dec 20 2026, Tony): every
horizontal ray shows its price on the axis in its diagram
color, as a library price line so the design is the
current-price label's own. Diagram color is white:
hand-drawn rays stroke white and the axis label is white
background black text (selection is a state, not the
ray's color). Blue briefly replaced it the same day
and Tony reverted it: "I meant the cursor when placing
the drawings" - blue is the aim cursor below, not the
drawings. Trend rays none. Off-pane rays none. A live
entry at the ray's own price keeps only its blue label,
no duplicate white label.
Space-first; core sync pending.
TP/SL price labels (Dec 20 2026, Tony: "Apply to Tp sl
lines?"): TP/SL lines get the same library price-line axis
label as rays/entry, in the field color (TP green, SL red,
black text both - SL briefly copied the bearish current
price's white text, then Tony switched it back to black
to match TP, keeping the bearish-red background), price
only, no "TP"/"SL" word on the axis, the
color carries it like entry dropped its word. Watching and
live both; the watching in-chart label at the line start is
gone, the axis label replaces it (no duplicate, same rule
as live). The TP/SL pick cursor label is a price line too
while picking; its left label still reads TP/SL + snap
letter. Off-pane: live TP/SL and the pick fall back to the
painted label clamped to the nearest edge (a position /
candidate price stays readable, like entry); watching
TP/SL off-pane shows none, like a horizontal ray.
Space-first; core sync pending.
Center-seeded ray drawing REVERTED (Dec 20 2026, Tony:
cursor/scrolling broke; shared gesture state with the
TP/SL pick coupled an additive feature into fundamental
cursor/zoom/scroll). Ray drawing went back to tap-to-place
that night; superseded by the isolated retry below.
Center-seeded ray drawing, isolated retry (Dec 20 2026,
Tony: "revisit the drawing flow again with the cursor auto
placed in center then tap drag to move", "Tap should
confirm an anchor"): arm Horizontal/Trend Ray, the aim
cursor seeds in the pane center (snapped like a drag),
tap+drag past 10px moves it relative from where it stands
and release leaves it, a still tap confirms the anchor at
the cursor (tap point never applied, hold time irrelevant),
trend reseeds center for anchor 2, X pill / tool toggle /
Escape cancels, pinch zooms with the cursor kept and its
tail never confirms. Desktop cursor-is-anchor (Tony Dec
21 2026, supersedes the mouse half above; mobile
unchanged): arming does not seed center, hover is the
anchor absolute (snapped, null off-pane), click places,
click+hold+move drags absolute, release confirms, anchor
2 repeats, Escape cancels. Exit-ray Draw aims the same
way; the context-bar
check still confirms the drawn candidate. Isolation is
the design: own state machine (drawaim.ts, unit-tested
sequences), own cursor + gesture owner (S.drawAim /
S.drawG), handlers route first and return like the TP/SL
pick, and NOTHING here reads or writes S.sticky, S.pickG,
glide, or inspect state, so normal cursor/scroll/pinch
cannot be coupled to drawing again (the revert's cause).
The old S.mode/S.pending tap-to-place state is gone.
Aim cursor color is blue (#2962ff, the app blue; Tony
Dec 20 2026: "I meant the cursor when placing the
drawings", correcting a brief blue-diagram change):
crosshair, preview ray, and the axis price label paint
blue while placing; exit-ray Draw keeps pick amber. The
anchor itself is just a solid blue dot, no inner color
(Tony Dec 20 2026: "Can the anchor just be a blue dot
with no inner color. Also after placing it turned green
then white. Don't need the green"): the aim cursor,
confirmed trend anchor 1, and a selected drawing's
anchors all paint as that solid dot, and selection no
longer greens the ray - a placed/selected ray stays
white, the blue anchor dot(s) are the selection mark.
Dot radius halved 6 -> 3 (Tony Dec 20 2026: "make the
anchor dot half as big"), all three paints alike.
Synced into core render() Dec 20 2026 (labels, center
drawing, blue cursor/dot; Tony: "1. Then 3"). ADR
setup-visuals.
Drawing edit polish (Tony Dec 20 2026, item 3, core +
Space): drag the selected white ray by its body
(raydrag.ts: horizontal price only, trend translates both
anchors shape-kept, OHLC+M snap, Shift/Ctrl free; mouse
press selects then drags, touch drags the selected ray and
still tap keeps the menu, unselected touch still scrolls),
blue anchor dots mark selection, Delete/Backspace deletes
(already here, now core too), Ctrl/Cmd+Z undo +
Ctrl+Shift+Z/Ctrl+Y redo and undo/redo tool buttons for
create/delete/clear/move (undo.ts; one press = exactly one
op: held-key repeats ignored, server mutation awaited
before the busy guard clears / drawings invalidate, one
drawing instance removed per op; delete restores its
setup + exit refs, recreated rays remap ids across both
stacks, restored setups keep createdAt/expiry).
UI polish (Dec 20 2026, Tony: "Ask Claude to do a UI
improvement pass. It's time for some polish. I dislike the
bottom icons scrolling"): mobile bottom bar never scrolls -
fitted flex shares the bar width across ticker (short symbol,
USDT suffix dropped, chevron marks it tappable), timeframe
pill, H/T/undo/redo, Indicators, Refresh, grouped by hairline
dividers on a flat bar surface; active states are a green
tint + inset ring instead of chunky boxes with outlines,
icons inherit button color. Same language on desktop header
(search-style ticker, segmented timeframe, refresh pill),
tool rail, TF/Indicators sheets, ticker pane (active favorite
green with check), drawing menu, setup dialog border. Core
render() mirrors the flat no-scroll bar (timeframe buttons
shrink, Indicators becomes the grid icon, short ticker) and
the tint active state; synced byte-identical. No behavior
change: same controls, same order.
Ellipsis management pane (Tony Dec 20 2026, read-only v1):
ellipsis replaces Refresh in the bar/header (bar stays fitted
no-scroll), Refresh moves inside the pane as a tool row. Pane:
this ticker's TPT setups, then all active TPT setups grouped
by ticker/status, then tools (Refresh, drawings list/clear,
debug toggle). Setups read from the TPT files via
listTptSetups (truth), never the chart's setup copies; no
edit/delete, venue mutation is a separate decision. Space
wrapper only: core static HTML has no Refresh slot and cannot
read TPT files. Grouping/labels pure in manage.ts.
Deep zoom + exit/live contrast (Tony Dec 20 2026): zoom
floor 10 -> 4 bars on pinch/wheel/Ctrl-Cmd+arrows/range
guard/TF restore (4 candles on screen); exit ray theme
setup_exit #ffc400 2.5px [10,4] over dark halo, badge
matches, live setup line alpha 0.65. Core/theme first.
Exit line + 403 banner (Tony Dec 20 2026, "Still not
loving it. Also this just happened" + screenshot): the
dashed exit ray read muddy over the duplicate computed
trend / hand ray on the same anchors, so the exit line is
now solid amber 2.5px over a thin dark casing and a
coincident computed candidate under a painted exit
line/price is suppressed (manage.ts coincidence). Hand
drawings are never suppressed (Tony Dec 21 2026).
The screenshot's Bitunix 403 dead-ended full-screen over the painted chart
with the raw urllib exception: upstream errors are plain
words server-side (upstream-error.ts), a failed load or
stale-cache serve keeps the chart up under a non-blocking
banner naming what is shown, and the fetch retries itself
with backoff (live.ts chartRetryDelayMs). Candle-close
countdown chip above the time axis (TradingView style,
same period math as rollover). Core first (render()
countdown + solid exit, PR #80), Space port same change,
core copy synced byte-identical; duplicate suppression is
Space-only for now, core suppression pending.
Countdown into the price axis (Tony Dec 20 2026, TV
screenshot: "even if it takes more chart real estate"):
the current-price label is now two lines inside the axis,
price over countdown in the bull/bear box, superseding
the chip. The library last-value label is single-line
only, so the series hides it (lastValueVisible false,
dotted price line stays) and ours paints as a DOM label
stacked with the other axis labels (axislabels.ts, 34px
box, price order, clear of entry/TP/SL/ray library
labels); rightPriceScale minimumWidth 78 widens the axis
on every TF (no width jump switching TF). Box geometry
matches the library labels (axislabels.ts): box on the
axis boundary, text at axis+10, width hugs the longer
line (Tony Dec 21 2026 screenshot: current text left of
TP/entry, empty space
right of the countdown); a weekly "6d 23:59:59" shrinks
a font step to fit the axis instead of widening it. Own
500ms clock updates the
countdown text alone; paint() positions the box and sets
price/color. Space-first; core render() port + template
re-package landed after (this stamp); the live Space
header/stamp lag until its next sync, and packaging from
that stale live tree fails template check loud instead of
regressing. Never install the template over live.
Setup overlay import (ADR-0029, Dec 20 2026): active TPT
setups paint on the chart automatically from the mirror
rows' overlay geometry (entry/TP/SL/exit only, no size/P&L
field exists). Watching = thin white ray like a normal
horizontal ray (single 1.5px stroke, no outline/shading/
glow; horizontal and trend, TPT overlay and local
setups) + line-limit
twin at the stored buffer + short pill
"Wait C-/C+ <tf> · exp ..." (C- close under/short, C+
close over/long; Retry variant on trigger_retry), with
direction-color fill and matching outline (short red,
long green), no long/short word (Tony Dec 22 2026
alternative waiting look; Expired variant keeps gray
pill fill/outline and the plain white ray). The waiting
ray starts at its anchor and extends right only
(price-only TPT entries use the matching local ray's
anchor, not the left edge), a single 1.5px white stroke
like a normal hand ray (Tony Dec 22 2026: the 3px outer
stroke read too thick); live = solid direction entry ray
anchored at its candle (exact fill time when known, else
the entry line's initial anchor candle, else the matching
local ray's anchor; TP/SL and a price exit start at the
same x, never the left edge when an anchor exists; Tony
Dec 22 2026 looking at LTC, manage.ts entryAnchorEpoch)
+ blue axis entry price, no LIVE badge,
TP/SL longer dashes, Positions toggle hides live only; TP
green / SL red axis prices; exit gunmetal line/price + Exit
C-/C+ badge. Anchors paint by epoch, extrapolating outside
the loaded window. The mirror query runs on chart load and
polls every 30s; a stale/unknown mirror paints a red STALE
label on the chart and auto-requests one sync per stale
snapshot. A chart-local copy matching an imported setup in
the same state (direction + entry/trigger price + TP + SL;
a watching copy's trigger is its horizontal drawing's
price) is suppressed, no double-paint (watching added
Dec 22 2026: duplicate XRP WATCHING SHORT pills). The
local setup itself is never deleted. Helpers pure in
manage.ts. WATCHING pill placement (Tony Dec 22 2026):
right edge sticks immediately left of the setup's
initial anchor (local drawing anchor / TPT entry-line
anchor; price-only entries keep the price-axis edge),
clamped in the plot, pressed right toward the price
axis when too few bars sit left of the anchor, never
overflowing it (setupBadgeX, manage.ts). Core parity
edited uncommitted, formal PR after work hours.
External drawing/setup updates (Tony Dec 22 2026): the
per-symbol queries poll 15s while open so agent/other-
device/file writes paint in place; the switch fade
stays pick-only (ticker/TF handlers).
Segmented pickers + instrument sync (Dec 18 2026, Tony voice
feedback): core landed first, Make setup dropdowns are now
side-by-side one-tap buttons (Long green/Short red, trigger,
trigger timeframe 30m-1w, exit wrapping, category; no status
picker at all, system derives Watching/Live from the entry
price: filled = live/in position, blank = watching; exit-line
list stays a picker
because it is dynamic). Instrument Spot/Futures buttons are
polymorphic: Spot quantity only, Futures margin + leverage;
instrument starts unpicked like direction/category, legacy
setups are spot. Ported below (SegGroup); wrapper difference:
setups persist server-side, instrument/margin/leverage columns
added by migration 0004, size nullable.
Expiry + trigger names sync (Dec 18 2026, Tony voice): core
landed first, trigger options are Close trigger vs Limit, and
Make setup gains Expiry quick chips (Default/2 days/1 week/
2 weeks/1 month/2 months) plus a calendar date-time picker.
Backend max_wait is a duration from created, so the calendar
converts a picked date to a whole-day duration and the spec
carries Max wait; Default stores null (timeframe default).
Watching badge shows exp date, past expiry reads EXPIRED grey
and stays for Tony to extend/delete. Ported below; wrapper
difference: max_wait column (migration 0005), created from the
setups table created_at instead of core localStorage createdAt.
Exit trigger radios sync (Dec 18 2026, Tony): core landed
first, the five exit options are a clean vertical radio list
instead of wrapping segmented buttons; values and the
existing-line/price subfields unchanged. Ported below
(RadioGroup).
OHLC readout sync (Dec 18 2026, Tony): core landed first, no
M midpoint value in the top readout (O/H/L/C + change only);
midpoint dots and OHLC/M anchor snap unchanged. Ported in
OhlcReadout below.
Pick exit ray on chart sync (Dec 18 2026, Tony): core landed
first. Existing ray / Draw trend ray / Draw horizontal ray
collapse the setup pane to a small horizontal context bar
(X cancel; check appears next to it once a ray is tapped or
drawn, and confirms either kind). Chart UI limits on purpose:
header/tools/bottom bar hide, indicators + setup overlay hide,
eligible rays glow amber, setup ray mutes, Draw auto-arms its
tool. Pane stays mounted hidden so state + scroll return;
cancel restores the prior exit and discards an unconfirmed
drawn ray (server row deleted too if its save lands after).
Exit dropdown gone, confirmed-ray summary under the radios;
exit drawing happens before Save now.
Sticky cursor tap fix (Dec 19 2026, Tony): a second tap was
gliding the cursor to the tap point; now a still tap (no
move) anywhere clears it, and tap+move moves it relative
from where it was left, never jumping to the finger
between taps. Glide-to-tap removed (supersedes the tap-
elsewhere-glides behavior above). Space-first; core
render() sync pending.
Pane clip + tighter margins + last view (Dec 19 2026, Tony):
dots/drawings crossed into the price axis scrolling left
because the full-width overlay was unclipped (only FVG was);
core drawMids landed first clipping the overlay ctx to the
pane (price axis + time-axis footer excluded), axis labels
unclip/re-clip, bar label clamps inside pane width, badges
clamp to pane height; ported into draw() below. Default
vertical margins scaleMargins 5%/5% (library 20%/10%) for
taller candles, wicks clear of header/footer, core + Space.
Last ticker/timeframe saves server-side (last_view) on every
pick and restores on open, no ETH 1d reset; wrapper concern.
ADR tpt/chart/docs/adr/pane-clip-margins-last-view.md.
TV zoom (Dec 19 2026, Tony: zoom in/out barely moves):
library pinch under-tracks fingers (zoomScale 5*delta of
distance ratio into spacing/10: halving finger distance
zoomed out only ~22%, doubling zoomed in ~65%), so pinch
is ours now, 1:1 like TV: visible width scales by
startDist/dist, anchored at the finger midpoint (midpoint
travel pans 1:1), clamped 4..500 (deep zoom Dec 20 2026:
down to 4 candles on screen, Tony), works with sticky up
and during TP/SL pick (cursor kept), armed tool still
owns the touch. Library pinch off everywhere. Wheel is
delta-proportional like TV (100 wheel px = spacing x1.1,
per-event cap 100px, deltaMode line x32/page x120)
instead of a fixed 10% per event, so trackpad pinch
(ctrl+wheel, small deltas) and high-res wheels track
finger/wheel travel; a mouse notch is unchanged.
Ctrl/Cmd+Up/Down zooms right-anchored (TV keys).
Space-first; core sync pending. ADR wheel-navigation.
TP/SL pick (Dec 19 2026, Tony; centered-cursor paradigm,
supersedes tap-places / still-tap-clears): tapping the pane
TP/SL textbox collapses the pane to a context bar (editable
price, icon-X clear, magnet snap-override, X restores prior
+ scroll, check/Enter confirms; nothing trades). TP always
green (profit), SL always red (loser), no direction gating.
The cursor always exists while picking: it IS the sticky
cursor object (S.sticky, borrowed), seeded centered in the
pane on collapse with the textbox BLANK (price not chosen,
check hidden, typing still possible), or centered-x at the
existing TP/SL price with the textbox carrying it. Rendered
as the cursor itself: vertical + horizontal in the field
color, left label TP/SL + snap letter, right-axis price
label in the field color (library price line, Dec 20
2026). A still tap/hold anywhere is a NO-OP (never
places, never clears, hold time irrelevant); only tap+move
past 10px drags the cursor relative from where it stands
(RAW price + fractional logical, data space, re-projected +
pointer delta each move, so refetch autoscale / resize
cannot jump it; snap OHLC+M follows the cursor x, 24px
touch / 14px mouse, Shift/Ctrl/magnet frees it), and only
that movement writes the textbox (one mirror/frame).
Typing overrides (line follows typed price, blank/invalid
leaves the cursor standing); check confirms the TEXTBOX
value, so an unmoved centered cursor can never confirm.
One gesture owner, S.pickG (idle|pending|drag|pinch, pure
transitions in pick.ts, unit-tested sequences): pickDown/
pickMove/pickUp run FIRST in the generic pointer handlers
and return, so glide/inspect/downRef/stale-heal never run
during a pick; capture-phase touch stops before the library
(touchend preventDefault, passive:false) so its tracking
mode never sees the pick. Release/cancel NEVER applies its
coords; the only point filter is finite/non-zero. Pinch
zooms via shared beginPinch/pinchMove, cursor kept, pinch
runs until the last finger lifts. Mouse same paradigm:
hover no-op, click no-op, click+drag relative.
?pickdebug=1 overlays pickG/owner/pointers/last event.
Space-first; core has no TP/SL pick yet, port after iPhone
pass. ADR setup-visuals + mobile-layout (centered cursor
supersedes TP/SL mechanics entries there).
Normal cursor hardening (Dec 19 2026, Tony: normal cursor
not working well anymore; TP/SL untouched): the sticky
glide origin is data space now (RAW price + fractional
logical, re-projected + finger delta each move, refetch
shifts it with the cursor) instead of pixels captured at
touch-down, which jumped on refetch autoscale/resize;
draw() derives the cursor from its anchor while inspecting
too, so a refetch between moves cannot leave it pixel-
frozen over rescaled candles; the stale-touch heal only
fires with no gesture owner (pinch tail re-grab and a
second finger after a long hold no longer heal into a
broken pinch; the 5s age heal is gone) and restores the
chart baseline; only the owning pointer finalizes
inspect/glide/anchor-drag or kills the long-press timer;
long-press places at the finger's current point, owner-
checked (cursor.ts, unit-tested sequences); glide/inspect
clamp to the pane excluding the time-axis footer too.
Space-first; core sync pending. ADR mobile-layout.
On-screen debug log (Dec 19 2026, Tony: show what's
happening): toggleable panel (Debug pill, top-left of the
chart, stays up during TP/SL pick) logging cursor gesture
events, state, and coords so a phone video / copied log
diagnoses a failure. Buffer always records (capped 400,
moves throttled, transitions never throttled), panel only
renders it; Copy/Clear/Hide in the panel header, toggle
persists in localStorage, ?debug=1 / ?pickdebug=1 start
on. Logging only: no gesture behavior changes. Supersedes
the one-line ?pickdebug overlay. Space-first; core sync
pending. ADR mobile-layout.
Debug log everything (Dec 19 2026, Tony: log everything,
tap duration, dragging, finger locations): touch/drag/
pick/raw-touch/crosshair-ignored/wheel streams log EVERY
event (throttle only mouse hover/range/scroll, with the
suppressed count reported, never silently sampled); every
pointer (chart, context bar, second finger, mouse) is
tracked down->up and releases with a gesture-summary line
(held ms, tap/hold/drag kind, move count, from/to, travel/
path/max excursion); snapshot ptr[] lists every finger's
location; lines carry +delta-ms since the previous line;
pointer detail adds pressure/contact size/primary/modifiers/
capture/coalesced sub-frame points; raw touch lists all
touches + changed with radius/force; compat mouse, click,
iOS gesture events, keys, focus/visibility/pageshow,
baseline lock/unlock, range, and session boot (view/DPR/UA)
all log. Cap 400 -> 3000 (~25s at full rate), panel renders
the last 100, re-render coalesced per animation frame so
logging itself does not jank the gesture it is diagnosing;
Copy takes the whole buffer. Logging only, no gesture
behavior change. Space-first; core sync pending.
ADR mobile-layout.
Debug log behind a config flag (Dec 19 2026, Tony: hide
these logs behind a config flag): DEBUG_LOG_ENABLED in
client/src/config.ts, default false. Off = no Debug pill,
no panel, no recording (debugLog/gesture tracking/detail
early-return; persisted toggle cannot resurrect it). Flip
the flag and rebuild to re-enable, or ?debug=1 /
?pickdebug=1 for one load. Logging only, no gesture
behavior change either way. Space-first; core sync
pending. ADR mobile-layout.
Normal cursor jumps/labels (Dec 19 2026 video: cursor jumps
between bars, snap labels overlap OHLC, date labels
overlap; TP/SL untouched): root cause is the library:
lightweight-charts 4.2 coordinateToLogical returns
Math.ceil(floatIndex) and logicalToCoordinate returns 0
for non-integers, so the "fractional logical" sticky
anchor was always an integer and the derived cursor x
hopped bar-center to bar-center, hover/snap/OHLC/date
biased to the next bar. Normal cursor now interpolates a
true fractional logical from an integer reference bar +
spacing (cursor.ts logicalAtX/xAtLogical, exact inverses;
hover = nearest bar, changes at bar centers). Date pill
floats above the time axis inside the pane instead of
half-covering axis tick labels; snap label is an opaque
pill above the snap line flipping below it near the top
(clear of the OHLC readout), hidden off-pane; axis price
labels clamp inside the pane height. Space-first; core
sync pending. ADR mobile-layout.
Pull-to-refresh disabled completely (Dec 19 2026, Tony; debug
log showed iOS taking a vertical cursor glide over as page
scroll: pointercancel, then touchmove + window-scroll only,
cursor frozen): theme.css locks html/body + both host roots
(overflow hidden, height 100%) and sets overscroll-behavior
none on every descendant, and a document touchmove guard
(pullrefresh.ts, unit-tested) preventDefaults every move no
inner scroller can consume, edges included, multi-touch too.
Setup pane / debug log / bottom bar still scroll internally;
nothing chains out to the page or host refresh. Wrapper
concern (host webview), core HTML has no pull-to-refresh.
ADR mobile-layout.
Perf batches 1-4 (Dec 20 2026, Tony: fix 1-4; history is
180 closed bars + live bar, unchanged). Core landed first:
(1) price-axis watch rAF loop while a pointer is down,
probing pane-top price, repaint only when it moved (axis
drag had no library event, overlays lagged/jumped);
(2) drawMids schedules, paintMids paints, one paint/frame;
(3) precompute per dataset: midpoint dots O(n) suffix scan
(was O(n^2)/paint), epochs + binary-search nearest,
spacing once, id maps, dirty-checked save; trendlines
pruned ~300ms -> ~25ms, identical output verified.
Ported here (draw schedules, paint paints; perf.ts pure
helpers + tests; live midpoint dot per paint since it
ticks). (4) dataset cache is Space wrapper: server serves
period-current contiguous cache unless Refresh forces
core, client staleTime to period end. ADR perf-batches.
Indicator prefs persist (Dec 20 2026, Tony: defaults liked,
but Trends off should stay off on restart): full toggle set
saves server-side on every flip (indicator_prefs singleton,
like last_view, syncs across devices, no push), restores on
open merged over core defaults; chart queries wait for the
restore so a turned-off indicator never flashes on. A flip
made before the restore lands wins; failed restore falls
through on defaults. Dataset cache capped at 50 rows
server-side, oldest-fetch eviction. Space-first; core sync
pending. ADR indicator-prefs.
Horizontal snap + future projection (Dec 23 2026, Tony:
"we can't project into the future... TV seems to snap its
horizontal movements to the center of each candle... do
horizontal snaps too and add projection"; supersedes the
Dec 19 free-horizontal glide above). Every cursor
(inspect/sticky, mouse hover, drawing aim, TP/SL pick)
snaps horizontally to a bar-slot center: logical is always
an integer, date pill reads that bar's start, vertical
stays free + OHLC+M snap on real candles only. 500 future
bar slots (cursor.ts FUTURE_BARS) ride as whitespace on a
separate invisible line series, never the candle series
(the 1s tick series.update(live) throws past a later
point), so axis dates/grid/scroll extend past the live
bar and trend/horizontal rays, active computed trends,
setup lines, and unmitigated FVG boxes (now to the axis)
project into dated space. Cursor/anchors may stand on a
future bar: date pill shows its start, OHLC blanks, no
price snap; future anchor times persist and remap by
extrapolation, never clamp to the live bar. >> never
shows in the future (it got in the way projecting); it
appears only 15+ bars back in history (history.ts).
Space-first; core parity
pending packaging (SYNC.md).
Lazy indicators (Dec 20 2026, Tony yes): only selected
groups compute. Core dataset() takes the selected server
groups (fvg/trends/opens; sub-toggles share a group) and
stamps computedIndicators + barKey (closed-bar identity);
the server cache row merges groups per barKey, toggle-on
computes just the missing group from cached bars, a new
bar refetches computing only the selection. Midpoints
compute client-side only while selected, cached per
symbol/tf/barKey (perf.ts MidDotsCache). Core-first,
template synced same PR. ADR lazy-indicators.

Drawing popup anchor avoidance (Dec 26 2026, Tony):
the selected drawing menu (Make setup / Copy anchors /
Delete, right-click variant included) flips and clamps
within the chart pane so it never covers either anchor
(menuposition.ts, 16px clearance); closest clear spot to
the tap wins.
Live candle stale extremes (Dec 26 2026, Tony LTC 1d
screenshot): dataset cache freshness was period-long, so a
payload fetched early in the day served for hours and the
1s tick + latest-30m reconcile never restored sub-bar
extremes that closed while the page was unwatched (low
41.77 shown, Bitunix had printed 41.52). Freshness now ends
at the next 30m boundary in client staleTime, server
chartcache, and core _cached_fresh; a tick that finds whole
30m closes missed invalidates the dataset.
Cross-timeframe drawing anchors (Dec 26 2026, Tony bug:
30m-drawn trend anchor snapped to the wrong 4h bar):
drawing idx is now the fractional intrabar position of
the exact stored anchor time on every timeframe
(perf.ts anchorLogicalIdx, neighbor interpolation,
extrapolation outside the window, future capped at the
projection horizon), and paint/hit-test/anchor-grab/menu
placement all resolve x through xAtFractionalLogical.
Slope denominator is fractional, so the extrapolated
right-edge price matches linePriceAtEpoch. Body drag
shifts anchor times by whole bars, preserving intrabar
offsets; direct anchor drag still snaps to the current
timeframe's bar (an explicit edit). Cursor/sticky keep
integer bar slots. No storage change: stored time+price
were already exact.
