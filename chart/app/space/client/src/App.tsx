// Chart client: the one UI source (App.tsx + client modules),
// shared byte-identical by template, Space, and hosted; the
// TEMPLATE.json manifest hashes are the sync proof
// (chart/docs/adr/render-removal.md). All calculations and theme
// come from the core engine ({{TPT_DIR}}/chart/core/), consumed
// live via the privileged host handler (server/src/privileged.ts);
// never fork calculation logic here. Wrapper concerns:
// symbol/timeframe selection, server-persisted drawings, touch
// placement.
// Dec 18 2026: midpoint dots plain chosen color,
// white ring removed in core and ported here; defended-open tick
// lineWidth 2 -> 4 in core and ported here; ticker UI borrowed from
// TradingView in core and ported here: single ticker in a search bar
// top left, click opens a centered pane with hard-coded Favorites
// BTCUSDT/ETHUSDT/LTCUSDT/XRPUSDT/MES1!, no ticker row. Wrapper
// difference: in the Space a favorite actually loads that symbol
// (core static HTML only relabels). All Bitunix tickers (Dec 20
// 2026): core catalog fetch/merge/cache/search/precision landed
// first; the pane searches core via searchSymbols (Favorites
// pinned, futures-only badged, honest no-spot-candles error) and
// every price label uses core precision via fmtPrice, ported
// from render(). Typing search (Dec 24 2026, backlog T1-T4,
// Space-first, core parity pending): desktop type-anywhere
// opens the pane with the typed character, Enter waits for
// results matching the typed text and loads the highlighted
// row (Up/Down move it, no hover preload), and core ranking
// puts Favorites before exact matches ("b" -> BTCUSDT first).
// RSI pane (Dec 24 2026, backlog R1-R5, Space-first, core
// parity R6 pending): white Wilder-14 RSI + yellow 14-period
// average in a collapsible lower pane (second synced chart,
// ~1/4 height, dates at the bottom, faint 30/70 guides, no
// shading), Avg checkbox hidden unless RSI is checked and
// remembered, collapsed state per device, live-candle
// updates, cursor reads RSI/Avg at the cursor bar in both
// panes, drag/pinch/wheel on the pane, taps there never
// draw. Math client-side (rsi.ts, like midpoints); history
// warmup eventually consistent (Tony approved): first paint
// normal window, background chunks to ~500 bars recompute.
// Free RSI cursor (Dec 24 2026, Tony: "more free cursor in
// rsi, no need to snap there, horizontal still candle
// aligned"): driven from the RSI pane (mouse hover, touch
// long-press inspect, sticky glide) the cursor's vertical
// position is the pointer/finger's own RSI-scale value,
// horizontal line + axis label there, no snap to RSI/Avg or
// OHLC and no on-line marker; horizontal still snaps to the
// bar-slot center (future slots included) and the legend
// still reads the cursor bar's RSI/Avg. A main-pane cursor
// keeps the old RSI readout (vertical + axis label at the
// bar's RSI, no horizontal line); main pane unchanged.
// Guides + scale (same day, Tony): 20/80 grey dashed and
// more visible, 30/70 faint as built, 50 transparent grey
// dashed; the pane autoscales vertically to the visible
// bars' RSI/Avg with padding (fixed 0-100 smushed the line
// mid-pane), axis labels and current-value pills still
// true RSI values. 30/70 guides then removed (Tony same
// day); 20/80 grey dashed and 50 transparent grey dashed
// remain. The 20/80 guides are always visible (Tony same
// day): the autoscale range always spans at least 20-80
// plus a small margin, expanding past a guide only when
// the visible RSI/Avg does, so the line spreads as much
// as that allows. The RSI/Avg labels by the collapse icon
// are gone at rest (Tony same day; they only duplicated
// the right-axis current-value pills): they appear only
// while the cursor is up, reading the cursor bar.
// Space-first, core parity with R6 pending.
// Principle:
// minimum logic outside core, pass into core wherever possible.
// Favorites, dataset construction, theme, and the no-candles error
// all live in core and arrive via getWatchlist (favorites) and the
// getChart payload (the rest); the Space re-declares none of
// them. What remains here is the render() JS
// port (embedded in a Python f-string, cannot be consumed as a
// component) plus wrapper concerns: selection state, persisted
// drawings, stale cache, touch. Zoom-out sync (Dec 18 2026):
// visible width caps at 500 bars instead of the data length, and
// the data-extent boundary clamp is gone, so zooming/panning past
// the data shows empty space (TradingView-style) instead of bars
// pushing against the boundary and moving the ctrl+wheel anchor
// bar. Ctrl+wheel also reads tracked Ctrl key state (S.ctrl),
// because the panel can drop ctrlKey from the wheel event.
// Indicator labels sync (Dec 18 2026): normal case no emoji (FVG,
// Trends), failure cases emoji (FVG 🚫, Trends 💥 broken,
// Trends 🚫 invalidated), landed in core render() first. Anchor
// drag lock sync (Dec 18 2026): Tony found moving a trendline
// anchor fought the chart and shifted the whole page. Core
// render() landed it first: #chart touch-action:none, anchor
// mousedown preventDefault + handleScroll/handleScale false for
// the drag, mouseup restores both. Ported here on pointer
// events; restore returns to the Space baseline (mouseWheel off,
// custom wheel handler) instead of core's plain true, and
// pointercancel restores too so the chart never stays locked.
// Mobile shell sync (Dec 18 2026, steps 1-2): core render() body.m
// moves controls to a bottom bar in thumb reach, OHLC becomes an
// 11px single line on top, indicators hide behind an Indicators
// button opening a sheet above the bar, tools join the bar as a
// row, buttons min 40px, ticker 16px/92px so iOS does not zoom,
// and the initial range is the last 60 bars (to n+2) instead of
// fitContent. Ported here; wrapper differences: mobile is width
// only (<=900px, core also requires pointer:coarse) because the
// Muse panel is narrow on desktop too, and Refresh/as-of/remove-all
// ride in the bar's horizontal scroll area after Indicators.
// Mobile fixes sync (Dec 18 2026, Monitor round 1): core landed
// OHLC box-sizing, sheet safe-area offset, pane search input 16px,
// bar source span hidden, indicator label rows, ticker 72px +
// tighter bar buttons, and reload on breakpoint flip. Ported with
// two argued wrapper differences: rotate flips reactively instead
// of reloading (symbol/TF/toggles/drawings survive; range resets
// like initialRange), and the mobile bar uses a TV-style timeframe
// pill opening a TF row, because ticker+5 TF+tools+Indicators
// cannot fit a 390px bar and Indicators sat off-screen; the source
// span hides like core, Refresh becomes an icon, stale shows by
// the OHLC line, and the trash-count button is desktop-only
// (mobile: tap a line for trash, remove-all in Indicators sheet). Also: sheet/TF
// backdrop dismiss, long-press menu, 20px touch hit threshold,
// pinch clamped to the wheel 4..500 bar bounds, canvas realloc
// only on size/DPR change, OHLC deduped per candle and returning
// to the live candle on pointer leave, landscape safe-area sides.)
// TV gestures sync (Dec 18 2026): Tony wants TradingView behavior:
// one finger scrolls, long-press (450ms still) gives an inspect
// cursor following the finger with the chart locked, release
// returns OHLC to the live candle; pinch zooms clamped 4..500.
// Tap selects a drawing (trash menu), a moved touch is a scroll
// never a tap, long-press is never the menu (mobile remove-all
// moves into the Indicators sheet). Armed tool: touch-drag
// previews the anchor, release places it; anchor grab 22px, line
// hit 20px, snap 24px. Core render() landed first with pointer
// events, DPR canvas, TF-switch bar-count preserve + active TF;
// ported here (TF active already outlined; DPR already scaled).
// Sticky cursor sync (Dec 18 2026): long-press places/moves the
// inspect cursor, release stays anchored to time+price through
// scroll/pinch/zoom/TF; tap elsewhere glides it there (180ms),
// tap on it dismisses only, drawing tap still selects, pinch and
// scroll never dismiss, Escape dismisses, OHLC stays on the
// sticky candle. Core render() landed first; ported below.
// Relative-glide-only fix (Dec 18 2026): cursor jumped on release
// and on continue. Anchor is exact (fractional logical + unsnapped
// price) so release stays put; with cursor up, touch captures
// cursor pos + touch start and moves by delta, long-press never
// re-places/snaps to finger (places only when no cursor).
// Resume-exact fix (Dec 18 2026): still jumping on continue; the
// glide origin now resets at the 10px threshold crossing (core
// first), so the cursor resumes from exactly where it was left
// instead of teleporting by the threshold distance.
// Crosshair guard fix (Dec 18 2026): still not working; Claude
// root cause: the library's subscribeCrosshairMove fires for
// touch and overwrote the touch-owned cursor with the finger's
// absolute point during inspect/glide and after release. Core
// made the handler mouse-only (return while touchActive or
// <800ms since last touch); ported below.
// Armed-tool lock sync (Dec 18 2026): core chartBaseline() also
// gates vertTouchDrag and pinch on !drawMode, so an armed tool
// owns the touch entirely (no vertical pan or pinch fighting
// anchor placement). Ported into applyBaseline below. Rotate:
// core reloads on breakpoint flip with no persisted state; the
// Space keeps its argued live re-layout, state survives.
// Static drawings sync (Dec 18 2026): core static HTML now saves
// drawings per symbol in localStorage (drawings:<symbol>, guarded
// load, save on drawMids, anchor idx remap by time). Reviewed, no
// port: the Space already persists drawings server-side per symbol
// (listDrawings/createDrawing/updateDrawing/deleteDrawing/
// clearDrawings, anchors time+price remapped by time), which syncs
// across devices; a second localStorage copy would double-store.
// Make setup sync (Dec 18 2026): right-click/tap a drawing offers
// Make setup beside trash (core render() first). Form collects
// direction, trigger, timeframe, TP, size, category (direction and
// category never default silently); Copy produces a setup spec with
// anchor nomenclature (H-/L+) for Trade Assistant confirmation.
// Nothing is created here or in core.
// Setup overlay sync (Dec 18 2026): core landed Save setup first
// (chart-local watching/live setup tied to the drawing, watching
// glow+badge, live entry ray green/red + fill marker + muted setup
// line, TP/SL dotted, Positions toggle, P&L/qty hidden by default,
// exit pick existing/draw/price/none, reanchor updates setup, no
// auto trade). Ported below; wrapper difference: setups persist
// server-side per symbol (listSetups/saveSetup) instead of core
// localStorage, same model.
// Make setup icon + pane clearance sync (Dec 18 2026, Tony
// feedback): core landed first, drawing menu Make setup is now a
// crosshair/target icon beside the trash icon (not text, name in
// title/aria-label), and the setup pane carries bottom padding so
// Save/Copy/Cancel scroll clear of the Muse bottom taskbar.
// Ported below; Space clearance is a pb-safe-offset spacer inside
// the scrollable pane (core: 82px + safe-area inset padding).
// Compact setup pane (Dec 20 2026, Tony): caption text dropped
// behind info icons beside labels (tap = small description
// pane: line anchors, trigger, expiry, TP/SL, entry, exit);
// Direction/Trigger, TP/SL, Instrument/Category paired side by
// side, exit radios two columns, tighter buttons/inputs, so
// most options fit with minimal scrolling. Dialog is a flex
// column inside the safe-area-padded overlay: form scrolls in
// the full remaining height, Save/Cancel/Copy pinned at the
// true bottom above the taskbar (sticky footer + safe-offset
// padding left the bottom third blank). Space-first; core
// sync pending. Info-pane dismissal (Dec 20 2026, Tony): tapping
// away from an open info pane dismisses it; on desktop the info
// icon only shows while hovering its label/field (touch: always).
// Live trade v1 (Dec 20 2026, Tony: start adding logic for a
// live trade, BTC the example, anchor it on the 30m timeframe
// as closely to when it was actually made): entry time is the
// exact fill timestamp (pane datetime field, defaults now,
// editable for a trade made earlier) instead of the start of
// whatever candle was open at save; the fill marker/entry ray
// paint at the fractional bar index (perf.fractionalIdx), so
// the fill sits inside its bar on every timeframe, closest on
// 30m. Trigger gains Market (already in position, requires
// entry price+time; Close/Limit unchanged for watching).
// importLiveTrade places an existing position chart-locally:
// entry horizontal ray anchored at the 30m bar containing the
// fill, exit ray reused when the identical line is already
// drawn, idempotent per fill, never a venue trade. BTC long
// placed from TPT btc-long-1d-20261219b (entry 46375.1 at
// Dec 19 21:53:40 PT, TP 47442.6, $20 x50, exit 1d close
// under Dec 4->9 downtrend). Space-first; core sync pending.
// No LIVE LONG/SHORT badge (Dec 20 2026, Tony): the green
// (long) / red (short) entry ray itself means live; it
// paints only while the setup is live, so closing the
// position removes it. Watching/expired badges unchanged;
// the P&L/qty toggle still shows its numbers alone.
// Entry label (Dec 20 2026, Tony): just the price on the
// price axis at the entry level, no "ENTRY" word and no
// in-chart label beside the fill point (that first placement
// was wrong: "You didn't put the price in the right place");
// direction stays on the ray color. It is a library price
// line (Tony Dec 20 2026: "match the label design on the
// current price... Reuse library objects when possible",
// superseding the hand-painted 17px/12px copy, whose shading
// filled the whole axis width instead of hugging the text
// like the current-price label): blue background (#2962ff)
// white text, line itself hidden, the green/red entry ray
// still paints on the overlay. No anchor/fill dot at all
// (Tony Dec 20 2026, superseding the solid-dot step): the
// ray just starts at the exact fill point.
// Axis labels stack (Dec 20 2026, Tony, TV screenshot): no
// axis price may overlap another. The library labels
// (horizontal-ray, entry, and TP/SL price lines) align
// among themselves; the labels we paint (cursor/snap,
// off-pane fallbacks for entry, live TP/SL, and the TP/SL
// pick, plus the two-line current-price box below) collect
// during paint() and paint at
// stackAxisLabels centers (axislabels.ts): flush stack in
// price order, a label only passes another when its price
// actually crosses, stacking around every library label as a
// fixed obstacle. Their box copies the library label
// geometry (text-hugging width, rounded right corners) so
// shading matches the current price. Obstacles sit at the
// library's aligned centers, not true price y (Dec 20 2026,
// Tony: "It's overlapping the entry label" - alignLabels
// displaces a colliding stack, and painted labels stacking
// around true-price boxes could cover the displaced entry;
// planLibraryLabels in axislabels.ts replicates the pass).
// The library pass never checks the pair straddling the
// pane center, so a label it leaves overlapping another
// demotes to the painted stack for that paint (entry
// protected over TP/SL/pick over ray), slotting clear
// instead of covering the entry.
// Space-first; core sync pending.
// Horizontal Ray price label (Dec 20 2026, Tony): every
// horizontal ray shows its price on the axis in its diagram
// color, as a library price line so the design is the
// current-price label's own. Diagram color is white:
// hand-drawn rays stroke white and the axis label is white
// background black text (selection is a state, not the
// ray's color). Blue briefly replaced it the same day
// and Tony reverted it: "I meant the cursor when placing
// the drawings" - blue is the aim cursor below, not the
// drawings. Trend rays none. Off-pane rays none. A live
// entry at the ray's own price keeps only its blue label,
// no duplicate white label.
// Space-first; core sync pending.
// TP/SL price labels (Dec 20 2026, Tony: "Apply to Tp sl
// lines?"): TP/SL lines get the same library price-line axis
// label as rays/entry, in the field color (TP green, SL red,
// black text both - SL briefly copied the bearish current
// price's white text, then Tony switched it back to black
// to match TP, keeping the bearish-red background), price
// only, no "TP"/"SL" word on the axis, the
// color carries it like entry dropped its word. Watching and
// live both; the watching in-chart label at the line start is
// gone, the axis label replaces it (no duplicate, same rule
// as live). The TP/SL pick cursor label is a price line too
// while picking; its left label still reads TP/SL + snap
// letter. Off-pane: live TP/SL and the pick fall back to the
// painted label clamped to the nearest edge (a position /
// candidate price stays readable, like entry); watching
// TP/SL off-pane shows none, like a horizontal ray.
// Space-first; core sync pending.
// Center-seeded ray drawing REVERTED (Dec 20 2026, Tony:
// cursor/scrolling broke; shared gesture state with the
// TP/SL pick coupled an additive feature into fundamental
// cursor/zoom/scroll). Ray drawing went back to tap-to-place
// that night; superseded by the isolated retry below.
// Center-seeded ray drawing, isolated retry (Dec 20 2026,
// Tony: "revisit the drawing flow again with the cursor auto
// placed in center then tap drag to move", "Tap should
// confirm an anchor"): arm Horizontal/Trend Ray, the aim
// cursor seeds in the pane center (snapped like a drag),
// tap+drag past 10px moves it relative from where it stands
// and release leaves it, a still tap confirms the anchor at
// the cursor (tap point never applied, hold time irrelevant),
// trend reseeds center for anchor 2, X pill / tool toggle /
// Escape cancels, pinch zooms with the cursor kept and its
// tail never confirms. Desktop cursor-is-anchor (Tony Dec
// 21 2026, supersedes the mouse half above; mobile
// unchanged): arming does not seed center, hover is the
// anchor absolute (snapped, null off-pane), click places,
// click+hold+move drags absolute, release confirms, anchor
// 2 repeats, Escape cancels. Exit-ray Draw aims the same
// way; the context-bar
// check still confirms the drawn candidate. Isolation is
// the design: own state machine (drawaim.ts, unit-tested
// sequences), own cursor + gesture owner (S.drawAim /
// S.drawG), handlers route first and return like the TP/SL
// pick, and NOTHING here reads or writes S.sticky, S.pickG,
// glide, or inspect state, so normal cursor/scroll/pinch
// cannot be coupled to drawing again (the revert's cause).
// The old S.mode/S.pending tap-to-place state is gone.
// Aim cursor color is blue (#2962ff, the app blue; Tony
// Dec 20 2026: "I meant the cursor when placing the
// drawings", correcting a brief blue-diagram change):
// crosshair, preview ray, and the axis price label paint
// blue while placing; exit-ray Draw keeps pick amber. The
// anchor itself is just a solid blue dot, no inner color
// (Tony Dec 20 2026: "Can the anchor just be a blue dot
// with no inner color. Also after placing it turned green
// then white. Don't need the green"): the aim cursor,
// confirmed trend anchor 1, and a selected drawing's
// anchors all paint as that solid dot, and selection no
// longer greens the ray - a placed/selected ray stays
// white, the blue anchor dot(s) are the selection mark.
// Dot radius halved 6 -> 3 (Tony Dec 20 2026: "make the
// anchor dot half as big"), all three paints alike.
// Synced into core render() Dec 20 2026 (labels, center
// drawing, blue cursor/dot; Tony: "1. Then 3"). ADR
// setup-visuals.
// Drawing edit polish (Tony Dec 20 2026, item 3, core +
// Space): drag the selected white ray by its body
// (raydrag.ts: horizontal price only, trend translates both
// anchors shape-kept, OHLC+M snap, Shift/Ctrl free; mouse
// press selects then drags, touch drags the selected ray and
// still tap keeps the menu, unselected touch still scrolls),
// blue anchor dots mark selection, Delete/Backspace deletes
// (already here, now core too), Ctrl/Cmd+Z undo +
// Ctrl+Shift+Z/Ctrl+Y redo and undo/redo tool buttons for
// create/delete/clear/move (undo.ts; one press = exactly one
// op: held-key repeats ignored, server mutation awaited
// before the busy guard clears / drawings invalidate, one
// drawing instance removed per op; delete restores its
// setup + exit refs, recreated rays remap ids across both
// stacks, restored setups keep createdAt/expiry).
// UI polish (Dec 20 2026, Tony: "Ask Claude to do a UI
// improvement pass. It's time for some polish. I dislike the
// bottom icons scrolling"): mobile bottom bar never scrolls -
// fitted flex shares the bar width across ticker (short symbol,
// USDT suffix dropped, chevron marks it tappable), timeframe
// pill, H/T/undo/redo, Indicators, Refresh, grouped by hairline
// dividers on a flat bar surface; active states are a green
// tint + inset ring instead of chunky boxes with outlines,
// icons inherit button color. Same language on desktop header
// (search-style ticker, segmented timeframe, refresh pill),
// tool rail, TF/Indicators sheets, ticker pane (active favorite
// green with check), drawing menu, setup dialog border. Core
// render() mirrors the flat no-scroll bar (timeframe buttons
// shrink, Indicators becomes the grid icon, short ticker) and
// the tint active state; synced byte-identical. No behavior
// change: same controls, same order.
// Ellipsis management pane (Tony Dec 20 2026, read-only v1):
// ellipsis replaces Refresh in the bar/header (bar stays fitted
// no-scroll), Refresh moves inside the pane as a tool row. Pane:
// this ticker's TPT setups, then all active TPT setups grouped
// by ticker/status, then tools (Refresh, drawings list/clear,
// debug toggle). Setups read from the TPT files via
// listTptSetups (truth), never the chart's setup copies; no
// edit/delete, venue mutation is a separate decision. Space
// wrapper only: core static HTML has no Refresh slot and cannot
// read TPT files. Grouping/labels pure in manage.ts.
// Deep zoom + exit/live contrast (Tony Dec 20 2026): zoom
// floor 10 -> 4 bars on pinch/wheel/Ctrl-Cmd+arrows/range
// guard/TF restore (4 candles on screen); exit ray theme
// setup_exit #ffc400 2.5px [10,4] over dark halo, badge
// matches, live setup line alpha 0.65. Core/theme first.
// Exit line + 403 banner (Tony Dec 20 2026, "Still not
// loving it. Also this just happened" + screenshot): the
// dashed exit ray read muddy over the duplicate computed
// trend / hand ray on the same anchors, so the exit line is
// now solid amber 2.5px over a thin dark casing and a
// coincident computed candidate under a painted exit
// line/price is suppressed (manage.ts coincidence). Hand
// drawings are never suppressed (Tony Dec 21 2026).
// The screenshot's Bitunix 403 dead-ended full-screen over the painted chart
// with the raw urllib exception: upstream errors are plain
// words server-side (upstream-error.ts), a failed load or
// stale-cache serve keeps the chart up under a non-blocking
// banner naming what is shown, and the fetch retries itself
// with backoff (live.ts chartRetryDelayMs). Candle-close
// countdown chip above the time axis (TradingView style,
// same period math as rollover). Core first (render()
// countdown + solid exit, PR #80), Space port same change,
// core copy synced byte-identical; duplicate suppression is
// Space-only for now, core suppression pending.
// Countdown into the price axis (Tony Dec 20 2026, TV
// screenshot: "even if it takes more chart real estate"):
// the current-price label is now two lines inside the axis,
// price over countdown in the bull/bear box, superseding
// the chip. The library last-value label is single-line
// only, so the series hides it (lastValueVisible false,
// dotted price line stays) and ours paints as a DOM label
// stacked with the other axis labels (axislabels.ts, 34px
// box, price order, clear of entry/TP/SL/ray library
// labels); rightPriceScale minimumWidth 78 widens the axis
// on every TF (no width jump switching TF). Box geometry
// matches the library labels (axislabels.ts): box on the
// axis boundary, text at axis+10, width hugs the longer
// line (Tony Dec 21 2026 screenshot: current text left of
// TP/entry, empty space
// right of the countdown); a weekly "6d 23:59:59" shrinks
// a font step to fit the axis instead of widening it. Own
// 500ms clock updates the
// countdown text alone; paint() positions the box and sets
// price/color. Space-first; core render() port + template
// re-package landed after (this stamp); the live Space
// header/stamp lag until its next sync, and packaging from
// that stale live tree fails template check loud instead of
// regressing. Never install the template over live.
// Setup overlay import (ADR-0029, Dec 20 2026): active TPT
// setups paint on the chart automatically from the mirror
// rows' overlay geometry (entry/TP/SL/exit only, no size/P&L
// field exists). Watching = thin white ray like a normal
// horizontal ray (single 1.5px stroke, no outline/shading/
// glow; horizontal and trend, TPT overlay and local
// setups) + line-limit
// twin at the stored buffer + short pill
// "Wait C-/C+ <tf> · exp ..." (C- close under/short, C+
// close over/long; Retry variant on trigger_retry), with
// direction-color fill and matching outline (short red,
// long green), no long/short word (Tony Dec 22 2026
// alternative waiting look; Expired variant keeps gray
// pill fill/outline and the plain white ray). The waiting
// ray starts at its anchor and extends right only
// (price-only TPT entries use the matching local ray's
// anchor, not the left edge), a single 1.5px white stroke
// like a normal hand ray (Tony Dec 22 2026: the 3px outer
// stroke read too thick); live = solid direction entry ray
// anchored at its candle (exact fill time when known, else
// the entry line's initial anchor candle, else the matching
// local ray's anchor; TP/SL and a price exit start at the
// same x, never the left edge when an anchor exists; Tony
// Dec 22 2026 looking at LTC, manage.ts entryAnchorEpoch)
// + blue axis entry price, no LIVE badge,
// TP/SL longer dashes, Positions toggle hides live only; TP
// green / SL red axis prices; exit gunmetal line/price + Exit
// C-/C+ badge. Anchors paint by epoch, extrapolating outside
// the loaded window. The mirror query runs on chart load and
// polls every 30s; a stale/unknown mirror paints a red STALE
// label on the chart and auto-requests one sync per stale
// snapshot. A chart-local copy matching an imported setup in
// the same state (direction + entry/trigger price + TP + SL;
// a watching copy's trigger is its horizontal drawing's
// price) is suppressed, no double-paint (watching added
// Dec 22 2026: duplicate XRP WATCHING SHORT pills). The
// local setup itself is never deleted. Helpers pure in
// manage.ts. WATCHING pill placement (Tony Dec 22 2026):
// right edge sticks immediately left of the setup's
// initial anchor (local drawing anchor / TPT entry-line
// anchor; price-only entries keep the price-axis edge),
// clamped in the plot, pressed right toward the price
// axis when too few bars sit left of the anchor, never
// overflowing it (setupBadgeX, manage.ts). Core parity
// edited uncommitted, formal PR after work hours.
// External drawing/setup updates (Tony Dec 22 2026): the
// per-symbol queries poll 15s while open so agent/other-
// device/file writes paint in place; the switch fade
// stays pick-only (ticker/TF handlers).
// Segmented pickers + instrument sync (Dec 18 2026, Tony voice
// feedback): core landed first, Make setup dropdowns are now
// side-by-side one-tap buttons (Long green/Short red, trigger,
// trigger timeframe 30m-1w, exit wrapping, category; no status
// picker at all, system derives Watching/Live from the entry
// price: filled = live/in position, blank = watching; exit-line
// list stays a picker
// because it is dynamic). Instrument Spot/Futures buttons are
// polymorphic: Spot quantity only, Futures margin + leverage;
// instrument starts unpicked like direction/category, legacy
// setups are spot. Ported below (SegGroup); wrapper difference:
// setups persist server-side, instrument/margin/leverage columns
// added by migration 0004, size nullable.
// Expiry + trigger names sync (Dec 18 2026, Tony voice): core
// landed first, trigger options are Close trigger vs Limit, and
// Make setup gains Expiry quick chips (Default/2 days/1 week/
// 2 weeks/1 month/2 months) plus a calendar date-time picker.
// Backend max_wait is a duration from created, so the calendar
// converts a picked date to a whole-day duration and the spec
// carries Max wait; Default stores null (timeframe default).
// Watching badge shows exp date, past expiry reads EXPIRED grey
// and stays for Tony to extend/delete. Ported below; wrapper
// difference: max_wait column (migration 0005), created from the
// setups table created_at instead of core localStorage createdAt.
// Exit trigger radios sync (Dec 18 2026, Tony): core landed
// first, the five exit options are a clean vertical radio list
// instead of wrapping segmented buttons; values and the
// existing-line/price subfields unchanged. Ported below
// (RadioGroup).
// OHLC readout sync (Dec 18 2026, Tony): core landed first, no
// M midpoint value in the top readout (O/H/L/C + change only);
// midpoint dots and OHLC/M anchor snap unchanged. Ported in
// OhlcReadout below.
// Pick exit ray on chart sync (Dec 18 2026, Tony): core landed
// first. Existing ray / Draw trend ray / Draw horizontal ray
// collapse the setup pane to a small horizontal context bar
// (X cancel; check appears next to it once a ray is tapped or
// drawn, and confirms either kind). Chart UI limits on purpose:
// header/tools/bottom bar hide, indicators + setup overlay hide,
// eligible rays glow amber, setup ray mutes, Draw auto-arms its
// tool. Pane stays mounted hidden so state + scroll return;
// cancel restores the prior exit and discards an unconfirmed
// drawn ray (server row deleted too if its save lands after).
// Exit dropdown gone, confirmed-ray summary under the radios;
// exit drawing happens before Save now.
// Sticky cursor tap fix (Dec 19 2026, Tony): a second tap was
// gliding the cursor to the tap point; now a still tap (no
// move) anywhere clears it, and tap+move moves it relative
// from where it was left, never jumping to the finger
// between taps. Glide-to-tap removed (supersedes the tap-
// elsewhere-glides behavior above). Space-first; core
// render() sync pending.
// Pane clip + tighter margins + last view (Dec 19 2026, Tony):
// dots/drawings crossed into the price axis scrolling left
// because the full-width overlay was unclipped (only FVG was);
// core drawMids landed first clipping the overlay ctx to the
// pane (price axis + time-axis footer excluded), axis labels
// unclip/re-clip, bar label clamps inside pane width, badges
// clamp to pane height; ported into draw() below. Default
// vertical margins scaleMargins 5%/5% (library 20%/10%) for
// taller candles, wicks clear of header/footer, core + Space.
// Last ticker/timeframe saves server-side (last_view) on every
// pick and restores on open, no ETH 1d reset; wrapper concern.
// ADR tpt/chart/docs/adr/pane-clip-margins-last-view.md.
// TV zoom (Dec 19 2026, Tony: zoom in/out barely moves):
// library pinch under-tracks fingers (zoomScale 5*delta of
// distance ratio into spacing/10: halving finger distance
// zoomed out only ~22%, doubling zoomed in ~65%), so pinch
// is ours now, 1:1 like TV: visible width scales by
// startDist/dist, anchored at the finger midpoint (midpoint
// travel pans 1:1), clamped 4..500 (deep zoom Dec 20 2026:
// down to 4 candles on screen, Tony), works with sticky up
// and during TP/SL pick (cursor kept), armed tool still
// owns the touch. Library pinch off everywhere. Wheel is
// delta-proportional like TV (100 wheel px = spacing x1.1,
// per-event cap 100px, deltaMode line x32/page x120)
// instead of a fixed 10% per event, so trackpad pinch
// (ctrl+wheel, small deltas) and high-res wheels track
// finger/wheel travel; a mouse notch is unchanged.
// Ctrl/Cmd+Up/Down zooms right-anchored (TV keys).
// Space-first; core sync pending. ADR wheel-navigation.
// TP/SL pick (Dec 19 2026, Tony; centered-cursor paradigm,
// supersedes tap-places / still-tap-clears): tapping the pane
// TP/SL textbox collapses the pane to a context bar (editable
// price, icon-X clear, magnet snap-override, X restores prior
// + scroll, check/Enter confirms; nothing trades). TP always
// green (profit), SL always red (loser), no direction gating.
// The cursor always exists while picking: it IS the sticky
// cursor object (S.sticky, borrowed), seeded centered in the
// pane on collapse with the textbox BLANK (price not chosen,
// check hidden, typing still possible), or centered-x at the
// existing TP/SL price with the textbox carrying it. Rendered
// as the cursor itself: vertical + horizontal in the field
// color, left label TP/SL + snap letter, right-axis price
// label in the field color (library price line, Dec 20
// 2026). A still tap/hold anywhere is a NO-OP (never
// places, never clears, hold time irrelevant); only tap+move
// past 10px drags the cursor relative from where it stands
// (RAW price + fractional logical, data space, re-projected +
// pointer delta each move, so refetch autoscale / resize
// cannot jump it; snap OHLC+M follows the cursor x, 24px
// touch / 14px mouse, Shift/Ctrl/magnet frees it), and only
// that movement writes the textbox (one mirror/frame).
// Typing overrides (line follows typed price, blank/invalid
// leaves the cursor standing); check confirms the TEXTBOX
// value, so an unmoved centered cursor can never confirm.
// One gesture owner, S.pickG (idle|pending|drag|pinch, pure
// transitions in pick.ts, unit-tested sequences): pickDown/
// pickMove/pickUp run FIRST in the generic pointer handlers
// and return, so glide/inspect/downRef/stale-heal never run
// during a pick; capture-phase touch stops before the library
// (touchend preventDefault, passive:false) so its tracking
// mode never sees the pick. Release/cancel NEVER applies its
// coords; the only point filter is finite/non-zero. Pinch
// zooms via shared beginPinch/pinchMove, cursor kept, pinch
// runs until the last finger lifts. Mouse same paradigm:
// hover no-op, click no-op, click+drag relative.
// ?pickdebug=1 overlays pickG/owner/pointers/last event.
// Space-first; core has no TP/SL pick yet, port after iPhone
// pass. ADR setup-visuals + mobile-layout (centered cursor
// supersedes TP/SL mechanics entries there).
// Normal cursor hardening (Dec 19 2026, Tony: normal cursor
// not working well anymore; TP/SL untouched): the sticky
// glide origin is data space now (RAW price + fractional
// logical, re-projected + finger delta each move, refetch
// shifts it with the cursor) instead of pixels captured at
// touch-down, which jumped on refetch autoscale/resize;
// draw() derives the cursor from its anchor while inspecting
// too, so a refetch between moves cannot leave it pixel-
// frozen over rescaled candles; the stale-touch heal only
// fires with no gesture owner (pinch tail re-grab and a
// second finger after a long hold no longer heal into a
// broken pinch; the 5s age heal is gone) and restores the
// chart baseline; only the owning pointer finalizes
// inspect/glide/anchor-drag or kills the long-press timer;
// long-press places at the finger's current point, owner-
// checked (cursor.ts, unit-tested sequences); glide/inspect
// clamp to the pane excluding the time-axis footer too.
// Space-first; core sync pending. ADR mobile-layout.
// On-screen debug log (Dec 19 2026, Tony: show what's
// happening): toggleable panel (Debug pill, top-left of the
// chart, stays up during TP/SL pick) logging cursor gesture
// events, state, and coords so a phone video / copied log
// diagnoses a failure. Buffer always records (capped 400,
// moves throttled, transitions never throttled), panel only
// renders it; Copy/Clear/Hide in the panel header, toggle
// persists in localStorage, ?debug=1 / ?pickdebug=1 start
// on. Logging only: no gesture behavior changes. Supersedes
// the one-line ?pickdebug overlay. Space-first; core sync
// pending. ADR mobile-layout.
// Debug log everything (Dec 19 2026, Tony: log everything,
// tap duration, dragging, finger locations): touch/drag/
// pick/raw-touch/crosshair-ignored/wheel streams log EVERY
// event (throttle only mouse hover/range/scroll, with the
// suppressed count reported, never silently sampled); every
// pointer (chart, context bar, second finger, mouse) is
// tracked down->up and releases with a gesture-summary line
// (held ms, tap/hold/drag kind, move count, from/to, travel/
// path/max excursion); snapshot ptr[] lists every finger's
// location; lines carry +delta-ms since the previous line;
// pointer detail adds pressure/contact size/primary/modifiers/
// capture/coalesced sub-frame points; raw touch lists all
// touches + changed with radius/force; compat mouse, click,
// iOS gesture events, keys, focus/visibility/pageshow,
// baseline lock/unlock, range, and session boot (view/DPR/UA)
// all log. Cap 400 -> 3000 (~25s at full rate), panel renders
// the last 100, re-render coalesced per animation frame so
// logging itself does not jank the gesture it is diagnosing;
// Copy takes the whole buffer. Logging only, no gesture
// behavior change. Space-first; core sync pending.
// ADR mobile-layout.
// Debug log behind a config flag (Dec 19 2026, Tony: hide
// these logs behind a config flag): DEBUG_LOG_ENABLED in
// client/src/config.ts, default false. Off = no Debug pill,
// no panel, no recording (debugLog/gesture tracking/detail
// early-return; persisted toggle cannot resurrect it). Flip
// the flag and rebuild to re-enable, or ?debug=1 /
// ?pickdebug=1 for one load. Logging only, no gesture
// behavior change either way. Space-first; core sync
// pending. ADR mobile-layout.
// Normal cursor jumps/labels (Dec 19 2026 video: cursor jumps
// between bars, snap labels overlap OHLC, date labels
// overlap; TP/SL untouched): root cause is the library:
// lightweight-charts 4.2 coordinateToLogical returns
// Math.ceil(floatIndex) and logicalToCoordinate returns 0
// for non-integers, so the "fractional logical" sticky
// anchor was always an integer and the derived cursor x
// hopped bar-center to bar-center, hover/snap/OHLC/date
// biased to the next bar. Normal cursor now interpolates a
// true fractional logical from an integer reference bar +
// spacing (cursor.ts logicalAtX/xAtLogical, exact inverses;
// hover = nearest bar, changes at bar centers). Date pill
// floats above the time axis inside the pane instead of
// half-covering axis tick labels; snap label is an opaque
// pill above the snap line flipping below it near the top
// (clear of the OHLC readout), hidden off-pane; axis price
// labels clamp inside the pane height. Space-first; core
// sync pending. ADR mobile-layout.
// Pull-to-refresh disabled completely (Dec 19 2026, Tony; debug
// log showed iOS taking a vertical cursor glide over as page
// scroll: pointercancel, then touchmove + window-scroll only,
// cursor frozen): theme.css locks html/body + both host roots
// (overflow hidden, height 100%) and sets overscroll-behavior
// none on every descendant, and a document touchmove guard
// (pullrefresh.ts, unit-tested) preventDefaults every move no
// inner scroller can consume, edges included, multi-touch too.
// Setup pane / debug log / bottom bar still scroll internally;
// nothing chains out to the page or host refresh. Wrapper
// concern (host webview), core HTML has no pull-to-refresh.
// ADR mobile-layout.
// Perf batches 1-4 (Dec 20 2026, Tony: fix 1-4; history is
// 180 closed bars + live bar, unchanged). Core landed first:
// (1) price-axis watch rAF loop while a pointer is down,
// probing pane-top price, repaint only when it moved (axis
// drag had no library event, overlays lagged/jumped);
// (2) drawMids schedules, paintMids paints, one paint/frame;
// (3) precompute per dataset: midpoint dots O(n) suffix scan
// (was O(n^2)/paint), epochs + binary-search nearest,
// spacing once, id maps, dirty-checked save; trendlines
// pruned ~300ms -> ~25ms, identical output verified.
// Ported here (draw schedules, paint paints; perf.ts pure
// helpers + tests; live midpoint dot per paint since it
// ticks). (4) dataset cache is Space wrapper: server serves
// period-current contiguous cache unless Refresh forces
// core, client staleTime to period end. ADR perf-batches.
// Indicator prefs persist (Dec 20 2026, Tony: defaults liked,
// but Trends off should stay off on restart): full toggle set
// saves server-side on every flip (indicator_prefs singleton,
// like last_view, syncs across devices, no push), restores on
// open merged over core defaults; chart queries wait for the
// restore so a turned-off indicator never flashes on. A flip
// made before the restore lands wins; failed restore falls
// through on defaults. Dataset cache capped at 50 rows
// server-side, oldest-fetch eviction. Space-first; core sync
// pending. ADR indicator-prefs.
// Horizontal snap + future projection (Dec 23 2026, Tony:
// "we can't project into the future... TV seems to snap its
// horizontal movements to the center of each candle... do
// horizontal snaps too and add projection"; supersedes the
// Dec 19 free-horizontal glide above). Every cursor
// (inspect/sticky, mouse hover, drawing aim, TP/SL pick)
// snaps horizontally to a bar-slot center: logical is always
// an integer, date pill reads that bar's start, vertical
// stays free + OHLC+M snap on real candles only. 500 future
// bar slots (cursor.ts FUTURE_BARS) ride as whitespace on a
// separate invisible line series, never the candle series
// (the 1s tick series.update(live) throws past a later
// point), so axis dates/grid/scroll extend past the live
// bar and trend/horizontal rays, active computed trends,
// setup lines, and unmitigated FVG boxes (now to the axis)
// project into dated space. Cursor/anchors may stand on a
// future bar: date pill shows its start, OHLC blanks, no
// price snap; future anchor times persist and remap by
// extrapolation, never clamp to the live bar. >> never
// shows in the future (it got in the way projecting); it
// appears only 15+ bars back in history (history.ts).
// Space-first; core parity
// pending packaging (SYNC.md).
// Lazy indicators (Dec 20 2026, Tony yes): only selected
// groups compute. Core dataset() takes the selected server
// groups (fvg/trends/opens; sub-toggles share a group) and
// stamps computedIndicators + barKey (closed-bar identity);
// the server cache row merges groups per barKey, toggle-on
// computes just the missing group from cached bars, a new
// bar refetches computing only the selection. Midpoints
// compute client-side only while selected, cached per
// symbol/tf/barKey (perf.ts MidDotsCache). Core-first,
// template synced same PR. ADR lazy-indicators.
import { useEffect, useRef, useState, type PointerEvent as ReactPointerEvent, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { OneScreen } from "@hatch/space-sdk/client";
import {
createChart,
CrosshairMode,
LineStyle,
PriceScaleMode,
TrackingModeExitMode,
type IChartApi,
type IPriceLine,
type ISeriesApi,
type Logical,
type UTCTimestamp,
} from "lightweight-charts";
import { api, type ApiResponse } from "./api";
import { actionFields } from "@hatch/space-sdk/fields" with { type: "macro" };
import type { Actions } from "../../server/src/actions";
import {
clampToPaneCoords,
pickDownTransition,
pickMoveTransition,
pickUpTransition,
snapLevel,
tpSlPickLabel,
type PickG,
} from "./pick";
import {
QS_ROW_H,
qsDown,
qsInterrupt,
qsMove,
qsShortSymbol,
qsTickerRows,
qsTick,
qsUp,
type QsG,
type QsGeom,
type QsGuard,
} from "./quickswitch";
import {
dateLabelTop,
epochAtBarIdx,
futureBarTimes,
futureIdxAtEpoch,
FUTURE_BARS,
logicalAtX,
longPressCanPlace,
relativeGlideChartPoint,
shouldHealStaleTouch,
snapBarIdx,
snapLabelTop,
xAtLogical,
type GlideOrigin,
} from "./cursor";
import {
appendDebugLine,
fmtDebugClock,
fmtDebugGestureSummary,
fmtDebugNum,
fmtDebugPointList,
fmtDebugXY,
moveDebugGesture,
resolveDebugLogEnabled,
shouldLogThrottled,
startDebugGesture,
type DebugGesture,
} from "./debuglog";
import {
axisLabelBoxWidth,
axisBoundaryX,
AXIS_LABEL_BOX_EXTRA,
AXIS_LABEL_LEFT,
AXIS_LABEL_TEXT_LEFT,
planLibraryLabels,
stackAxisLabels,
} from "./axislabels";
import {
anchorsEqual,
snapRayPrice,
translateRay,
type RayAnchors,
} from "./raydrag";
import {
adjustSelectedIdx,
dropDrawingOps,
exactDrawingIndex,
findInstanceIndex,
lastDrawingIndexById,
removeDrawingAt,
reselectDrawingIndex,
resolveDrawingIndex,
nextTempDrawingId,
popOp,
pushOp,
remapStackIds,
removeOneDrawing,
restoreFailedOp,
resolveTempIdentity,
undoRedoAction,
type UndoOp,
} from "./undo";
import {
aimAnchorOf,
aimNextStage,
drawDownTransition,
drawMoveTransition,
drawUpTransition,
type AimCursor,
type DrawG,
type DrawKind,
} from "./drawaim";
import { mergeServerDrawings } from "./drawmerge";
import { DEBUG_LOG_ENABLED } from "./config";
import {
  SETUP_COPIED,
  SETUP_SPEC_FOOTER,
  SETUP_SPEC_READY,
  TPT_LINKED,
  useTptLink,
} from "./tptlink";
import type { TptSetup } from "./tpttypes";
import { touchMoveCanScroll, type ScrollBox } from "./pullrefresh";
import {
applyTick,
candleCountdownText,
chartRetryDelayMs,
COUNTDOWN_TICK_MS,
msUntilNextPeriod,
needsFullRetry,
TF_SECS,
tickDelayMs,
} from "./live";
import {
chartErrorSurface,
exactIdx,
LastViewSaver,
fractionalIdx,
midDotsKey,
MidDotsCache,
nearestIdx,
switchFadeClearDelayMs,
switchFadeDimOnPick,
switchFadeStyle,
tfPrefetchOrder,
type MidDot,
} from "./perf";
import {
  currentBarsRange,
  HISTORY_MAX_BARS,
  HISTORY_TREND_DEBOUNCE_MS,
  historyCacheKey,
  historyEpoch,
  isScrolledBack,
  mergeHistoryRows,
  netHistoryShift,
  resetViewRange,
  resolveOpenIndexes,
  shiftRangeByAdded,
  shouldLoadHistory,
} from "./history";
import {
applyTouchedToggles,
DEFAULT_TOGGLES,
mergeToggles,
selectedIndicatorGroups,
type Toggles,
} from "./prefs";
import {
computedLineCoincidesWithExit,
entryAnchorEpoch,
entryStartX,
epochLogical,
isDuplicateLocalSetup,
linePriceAtEpoch,
logicalEpoch,
overlaySetupsForTicker,
setupBadgeX,
type TptOverlayLine,
} from "./manage";
import {
clampHighlight,
isTextEntryTarget,
moveHighlight,
resolveTickerEnter,
shouldStartTickerSearch,
} from "./tickersearch";
import {
clampRsiCursorValue,
computeRsi,
computeRsiAvg,
formatRsi,
glideRsiCursorValue,
lastRsiValue,
parseRsiCollapsed,
rsiCursorTarget,
rsiVisibleScaleRange,
RSI_COLLAPSED_KEY,
shouldWarmupRsi,
} from "./rsi";

const FIELDS = actionFields<typeof Actions>();
const MANAGE_LABEL = TPT_LINKED ? "Manage setups and tools" : "Chart tools";

// Debug log master gate (config.ts DEBUG_LOG_ENABLED, or
// ?debug=1 / ?pickdebug=1 for one load): resolved once at
// load. False hides the pill/panel and stops all recording.
const DEBUG_LOG_ACTIVE = resolveDebugLogEnabled(
  DEBUG_LOG_ENABLED,
  typeof window === "undefined" ? "" : window.location.search,
);

type ChartPayload = ApiResponse<typeof api, "getChart">;
type HistoryPayload = ApiResponse<typeof api, "getChartHistory">;
type Dataset = ChartPayload["dataset"];
type Candle = Dataset["data"][number];
type Theme = ChartPayload["theme"];
type Timeframe = ChartPayload["tf"];
type ServerDrawing = ApiResponse<typeof api, "listDrawings">["drawings"][number];
type Setup = ApiResponse<typeof api, "listSetups">["setups"][number];

interface Anchor {
  idx: number;
  price: number;
  time: number;
}
interface LocalDrawing {
  id: number; // negative = unsaved temp
  type: "h" | "t";
  a: Anchor;
  b?: Anchor;
}
// Toggles + core defaults + saved-prefs merge live in prefs.ts
// (persisted server-side, restored on open).
const TIMEFRAMES: Timeframe[] = ["30m", "1h", "4h", "1d", "1w"];
// Slide-to-pick rows bottom-to-top (Tony Dec 24 2026):
// higher timeframes away from the thumb, 1w nearest the
// button, 30m up top. Q3 ticker slide inverts favorites
// the same way: list item #1 nearest the thumb, list reads
// upward. See quickswitch.ts.
const TF_SLIDE_ROWS: Timeframe[] = [...TIMEFRAMES].reverse();
// Favorites are core's list (analysis_chart.watchlist), delivered by
// getWatchlist, not the shared getChart payload. No copy lives in
// the Space.

// Pre-fetch fallback = core theme.json values; replaced by the served
// theme (verbatim core copy) in the first getChart payload.
const FALLBACK_THEME: Theme = {
  background: { hex: "#05070a", opacity: 1 },
  text: { hex: "#d1d4dc", opacity: 1 },
  grid: { hex: "#1e222d", opacity: 1 },
  border: { hex: "#2a2e39", opacity: 1 },
  candle_bull: { hex: "#26a69a", opacity: 1 },
  candle_bear: { hex: "#ef5350", opacity: 1 },
  fvg_bull_live: { hex: "#089981", opacity: 0.45 },
  fvg_bear_live: { hex: "#f23645", opacity: 0.45 },
  fvg_bull_mitigated: { hex: "#a5d6a7", opacity: 0.15 },
  fvg_bear_mitigated: { hex: "#f23645", opacity: 0.1 },
  midpoint_bull: { hex: "#00e676", opacity: 1 },
  midpoint_bear: { hex: "#FF8A65", opacity: 1 },
  open_bull: { hex: "#00e676", opacity: 1 },
  open_bear: { hex: "#FF8A65", opacity: 1 },
  line_broken_bull: { hex: "#00e676", opacity: 0.5 },
  line_broken_bear: { hex: "#ff5252", opacity: 0.5 },
  setup_exit: { hex: "#7d8797", opacity: 1 },
  setup_live_line: { hex: "#d1d4dc", opacity: 0.65 },
};

function hex(theme: Theme, name: string): string {
  return theme[name]?.hex ?? FALLBACK_THEME[name]?.hex ?? "#ffffff";
}

// Price precision (core catalog quotePrecision, spot wins;
// Dec 20 2026 all-tickers): every price label goes through
// fmtPrice so tiny prices (PEPE ~0.000004) never read 0.00.
// Mirrors core render() fmtPrice/PRECISION.
function fmtPrice(price: number, precision: number): string {
  return price.toFixed(precision);
}
function rgba(theme: Theme, name: string): string {
  const c = theme[name] ?? FALLBACK_THEME[name];
  if (!c) return "#ffffff";
  const h = c.hex.replace(/^#/, "");
  const r = parseInt(h.slice(0, 2), 16);
  const g = parseInt(h.slice(2, 4), 16);
  const b = parseInt(h.slice(4, 6), 16);
  return `rgba(${r},${g},${b},${c.opacity})`;
}
function candleEpoch(c: Candle): number {
  return typeof c.time === "number" ? c.time : Date.parse(c.time) / 1000;
}
// Date formatters are expensive to construct; barLabel runs
// per paint while the cursor is up (batch 3).
const barFormatters: Record<string, Intl.DateTimeFormat> = {};

// Make setup helpers, ported from core render() (anchorKind /
// anchorLabel / fmtAnchor / buildSetupSpec).
function anchorKind(data: Candle[], an: Anchor): string {
  // Future anchor (Dec 23 2026 projection): no candle owns
  // its levels, never borrow the live bar's.
  const last = data[data.length - 1];
  if (last && an.time > candleEpoch(last)) return "?";
  let best: Candle | null = null;
  let bd = 1e18;
  for (const r of data) {
    const dd = Math.abs(candleEpoch(r) - an.time);
    if (dd < bd) {
      bd = dd;
      best = r;
    }
  }
  if (!best) return "?";
  const levels: [string, number][] = [
    ["H", best.high],
    ["L", best.low],
    ["O", best.open],
    ["C", best.close],
    ["M", (best.open + best.close) / 2],
  ];
  for (const [lab, pr] of levels) if (Math.abs(pr - an.price) < 1e-9) return lab;
  return "?";
}
function anchorLabel(data: Candle[], d: LocalDrawing): string {
  if (d.type === "h" || !d.b) return `${anchorKind(data, d.a)} level`;
  const ka = anchorKind(data, d.a);
  const kb = anchorKind(data, d.b);
  const sign = d.b.price > d.a.price ? "+" : d.b.price < d.a.price ? "-" : "";
  return `${ka === kb ? ka : `${ka}/${kb}`}${sign}`;
}
function fmtAnchor(an: Anchor, lineTf: Timeframe): string {
  const d = new Date(an.time * 1000);
  const pad = (n: number) => String(n).padStart(2, "0");
  const date = `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())}`;
  const time = `${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}`;
  return `${lineTf === "1d" || lineTf === "1w" ? date : `${date} ${time} UTC`} @ ${Number(an.price.toPrecision(8))}`;
}

// Expiry helpers, ported from core render() (maxWaitDays /
// fmtMaxWait / expiryMs / fmtExpiry). Space createdAt is epoch
// seconds from the setups table; core localStorage uses ms.
function maxWaitDays(mw: string | null, tf: Timeframe): number {
  if (mw) {
    const m = /^(\d+)\s*(day|week|month)/.exec(mw);
    if (m) return Number(m[1]) * (m[2] === "day" ? 1 : m[2] === "week" ? 7 : 30);
  }
  return tf === "1w" ? 60 : tf === "1d" ? 14 : 2;
}
function fmtMaxWait(days: number): string {
  if (days % 30 === 0) return `${days / 30}${days === 30 ? " month" : " months"}`;
  if (days % 7 === 0) return `${days / 7}${days === 7 ? " week" : " weeks"}`;
  return `${days}${days === 1 ? " day" : " days"}`;
}
// Hour/minute precision (core fmtMaxWaitMs): a calendar pick
// keeps its exact time, so max_wait can be composite
// ("4 days 17 hours 5 minutes"); chips stay whole units.
function maxWaitMs(mw: string | null, tf: Timeframe): number {
  if (mw) {
    let ms = 0;
    let hit = false;
    for (const m of mw.matchAll(/(\d+)\s*(month|week|day|hour|minute)/g)) {
      hit = true;
      ms +=
        Number(m[1]) *
        ({ month: 2592000000, week: 604800000, day: 86400000, hour: 3600000, minute: 60000 }[
          m[2] as string
        ] ?? 0);
    }
    if (hit) return ms;
  }
  return maxWaitDays(mw, tf) * 86400000;
}
function fmtMaxWaitMs(ms: number): string {
  const mins = Math.max(1, Math.round(ms / 60000));
  if (mins % 1440 === 0) return fmtMaxWait(mins / 1440);
  const d = Math.floor(mins / 1440);
  const h = Math.floor((mins % 1440) / 60);
  const mi = mins % 60;
  const parts: string[] = [];
  if (d) parts.push(`${d}${d === 1 ? " day" : " days"}`);
  if (h) parts.push(`${h}${h === 1 ? " hour" : " hours"}`);
  if (mi) parts.push(`${mi}${mi === 1 ? " minute" : " minutes"}`);
  return parts.join(" ");
}
function expiryMs(createdAtSec: number, mw: string | null, tf: Timeframe): number {
  return createdAtSec * 1000 + maxWaitMs(mw, tf);
}
function fmtExpiry(ms: number): string {
  return (
    new Date(ms).toLocaleString("en-US", {
      timeZone: "America/Los_Angeles",
      month: "short",
      day: "numeric",
      hour: "numeric",
      minute: "2-digit",
    }) + " PT"
  );
}
function fmtExpiryShort(ms: number): string {
  return new Date(ms).toLocaleDateString("en-US", {
    timeZone: "America/Los_Angeles",
    month: "short",
    day: "numeric",
  });
}
function toLocalInput(ms: number): string {
  const d = new Date(ms);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

interface Store {
  chart: IChartApi | null;
  series: ISeriesApi<"Candlestick"> | null;
  // Future projection whitespace (Dec 23 2026): invisible
  // line series carrying only future bar times, so the time
  // scale extends past the live bar. Separate from the
  // candle series, whose 1s tick update(live) would throw
  // if a later point existed on it.
  futureSeries: ISeriesApi<"Line"> | null;
  // RSI lower pane (Dec 24 2026, backlog R2): a second small
  // chart under the candles, time-synced to the main chart
  // (same logical range, same bar slots incl. future
  // whitespace, same right-axis width so panes align).
  // Mounted only while RSI is on, expanded, and not picking;
  // null otherwise. Values align 1:1 with S.data (null =
  // warmup prefix, painted as whitespace).
  rsiChart: IChartApi | null;
  rsiSeries: ISeriesApi<"Line"> | null;
  rsiAvgSeries: ISeriesApi<"Line"> | null;
  // Future whitespace on its own invisible series, like the
  // main chart: the 1s tick update(live) on the RSI series
  // would throw if a later whitespace point existed on it.
  rsiFutureSeries: ISeriesApi<"Line"> | null;
  rsiValues: (number | null)[];
  rsiAvgValues: (number | null)[];
  // Last axis width pushed to the RSI chart (paint syncs it
  // to the main price axis; applyOptions only on change).
  rsiAxisW: number;
  // Library price lines carrying the horizontal-ray (white),
  // live-entry (blue), and TP/SL (green/red) axis labels,
  // keyed ray:<drawingId> / entry:<setupId> / tp:<setupId> /
  // sl:<setupId> / pick:<field>, synced to the desired set
  // each paint (create/remove/applyOptions only on change,
  // so the 1s
  // tick and gestures never spam the library). The applied
  // price/colors ride along for the change check.
  priceLines: Map<
    string,
    { line: IPriceLine; price: number; bg: string; fg: string }
  >;
  data: Candle[];
  dataset: Dataset | null;
  theme: Theme;
  // Core catalog price precision for the loaded symbol.
  precision: number;
  toggles: Toggles;
  drawings: LocalDrawing[];
  // Drawings edited/created locally whose exact anchors no
  // server row has confirmed yet (id -> symbol): the merge
  // effect must never undo them with a stale cached snapshot
  // when a chart refetch lands (drawmerge.ts, Tony Dec 21
  // 2026 ETH video). Cleared on confirmation, save error,
  // delete, or clear.
  dirtyDrawings: Map<number, string>;
  setups: Setup[];
  // Loaded symbol/timeframe, for filtering the imported TPT
  // overlay to this ticker and pricing its lines by epoch.
  symbol: string;
  tf: Timeframe;
  // Imported TPT setup rows (ADR-0029 overlay + Manage list)
  // and whether their mirror is stale, for the on-chart red
  // STALE label. Synced from listTptSetups on load + 30s poll.
  tptSetups: TptSetup[];
  tptStale: boolean;
  // Pick exit ray on chart (core exitPick): kind + candidate ray
  // id (negative while a drawn ray still saves) + setup ray id.
  exitPick: { kind: string; candidateId: number | null; setupId: number } | null;
  // TP/SL pick on chart: field (line color by field: TP green
  // profit, SL red loser) + setup ray id only. No separate
  // candidate object (Tony Dec 19 2026): the cursor IS the
  // sticky cursor object below, borrowed for the pick and
  // always up while picking (centered blank, or seeded at the
  // existing price), so there is no parallel copy to diverge.
  // Cursor price = sticky.snapPrice ?? sticky.price, snap
  // label = sticky.snapLabel, anchor = sticky.logical.
  pricePick: {
    field: "tp" | "sl";
    setupId: number;
    // Entry reference + direction captured at pick start for
    // the left label percent (core tpSlPickLabel): fill when
    // live, else entry line at the latest bar (buffer applied
    // for line-limit). chosen = seeded/moved/typed price; the
    // centered blank cursor shows no percent.
    entryRef: number | null;
    direction: string;
    chosen: boolean;
  } | null;
  // Pick gesture owner (pick.ts): the single state machine
  // pickDown/pickMove/pickUp drive; generic handlers return
  // before touching shared glide/inspect state while picking.
  pickG: PickG;
  shift: boolean;
  // Mobile snap override (magnet toggle): snap off = free
  // price, the touch equivalent of holding Shift.
  snapOverride: boolean;
  lastClient: { x: number; y: number } | null;
  pickHoverId: number | null;
  selectedId: number | null;
  // Index identity of the selection (core parity): duplicate
  // server ids (h + t) make id-only selection paint the
  // newest match, not the clicked ray. selectedId stays for
  // server/setup ops; paint/grab/drag resolve by index.
  selectedIdx: number | null;
  candidateIdx: number | null;
  // Center-seeded drawing aim (drawaim.ts): kind + stage +
  // its OWN cursor (never S.sticky) + trend anchor 1 while
  // aiming anchor 2. Null = not drawing. React mode/pending
  // state mirrors kind/stage for the tool buttons and hint;
  // this object is the only drawing state handlers read.
  drawAim: {
    kind: DrawKind;
    stage: 1 | 2;
    cursor: AimCursor | null;
    first: Anchor | null;
  } | null;
  // Aim gesture owner (drawaim.ts transitions), separate
  // from S.pickG: drawing and TP/SL pick never share an
  // owner flag, so neither can strand the other's gesture.
  drawG: DrawG;
  drag: { id: number; idx: number; key: "a" | "b" } | null;
  // Anchor-drag origin anchors, for the undo move op.
  dragBefore: { id: number; idx: number; pointerId: number; before: RayAnchors } | null;
  // Ray-body drag (raydrag.ts): selected ray grabbed by its
  // body, relative from the drag-start anchors.
  rayDrag: {
    id: number;
    idx: number;
    pointerId: number;
    x0: number;
    y0: number;
    at: number;
    touch: boolean;
    moved: boolean;
    before: RayAnchors;
  } | null;
  hoverIdx: number | null;
  snapPrice: number | null;
  snapLabel: string;
  cursorX: number | null;
  cursorY: number | null;
  // Free RSI-pane cursor value (Tony Dec 24 2026): the
  // pointer's own RSI-scale position while mouse-hovering
  // the RSI pane, null whenever the cursor is driven from
  // the main pane (its RSI readout stays the bar's RSI).
  // Touch inspect/glide store theirs on sticky.rsiValue so
  // release keeps the horizontal line where the finger left
  // it. Pure target math in rsi.ts (rsiCursorTarget).
  rsiCursorValue: number | null;
  ctrl: boolean;
  inspecting: boolean;
  sticky: {
    idx: number;
    logical: number;
    time: number;
    price: number;
    snapLabel: string;
    snapPrice: number | null;
    // Free vertical position in the RSI pane when this
    // cursor was placed/glided from there; null for a
    // main-pane cursor (RSI pane then reads the bar's RSI).
    rsiValue: number | null;
  } | null;
  mouseCursor: boolean;
  glideDrag: boolean;
  // Data-space glide origin (cursor.ts): pointer crossing
  // point + RAW cursor price/logical, re-projected each move.
  glideFrom: GlideOrigin | null;
  touchActive: boolean;
  // State-based crosshair guard: set by any touch, cleared by
  // the next mouse/pen pointer. While set, library crosshair
  // events are touch replays (incl. refetch replays long after
  // release), never a mouse hover. Replaces the 800ms window.
  touchCrosshairGuard: boolean;
  pinching: boolean;
  lastClick: number;
  lastPlaceKey: string;
  axisW: number;
  fitKey: string;
  raf: number;
  // Perf batch 3 precompute, rebuilt per dataset: midpoint
  // defended dots (closed bars), bar epochs for binary-search
  // nearest, FVG/trend anchor indexes parallel to the dataset
  // arrays (-1 = anchor outside the loaded window).
  midDots: MidDot[];
  // Lazy indicators: midpoint dots cache keyed
  // symbol/tf/barKey; barKey is core's closed-bar identity.
  midDotsCache: MidDotsCache;
  barKey: string;
  dataEpochs: number[];
  fvgIdx: { start: number; end: number }[];
  trendIdx: { x1: number; x2: number }[];
  openIdx: number[];
}

export function App() {
  const queryClient = useQueryClient();
  const [symbol, setSymbol] = useState("ETHUSDT");
  const [paneOpen, setPaneOpen] = useState(false);
  const [favorites, setFavorites] = useState<string[]>([]);
  const [favFilter, setFavFilter] = useState("");
  // All Bitunix tickers (Dec 20 2026): the pane searches the
  // core catalog (searchSymbols -> core search_catalog, ranking
  // and precision core-owned); typing debounces 150ms so a
  // keystroke burst is one core call, Favorites pinned on empty.
  const [tickerQuery, setTickerQuery] = useState("");
  useEffect(() => {
    const id = window.setTimeout(() => setTickerQuery(favFilter.trim()), 150);
    return () => window.clearTimeout(id);
  }, [favFilter]);
  const tickerInputRef = useRef<HTMLInputElement | null>(null);
  // Typing search (Tony Dec 24 2026, backlog T1-T3): the
  // highlighted result row (Up/Down move it, Enter loads it,
  // typing resets it to the first row) and a pending Enter:
  // Enter pressed before results for the typed text arrived
  // waits for exactly those results instead of loading the
  // stale first row on screen. Editing the text, Escape, or
  // closing the pane cancels the wait; the chart never
  // switches on a cancelled or unmatched Enter.
  const [tickerHighlight, setTickerHighlight] = useState(0);
  const pendingTickerEnterRef = useRef<string | null>(null);
  const tickerRowRefs = useRef<(HTMLButtonElement | null)[]>([]);
  const [tf, setTf] = useState<Timeframe>("1d");
  // Switch fade (Tony Dec 21 2026): instant cache-hit
  // switches felt jarring, and the first fade cleared in
  // the same paint it dimmed so BTC->LTC cached felt
  // instant. Picking a different symbol/TF over a painted
  // chart dims the chart layers (perf.ts switchFade*);
  // the new data paints immediately dimmed, the dim holds
  // at least SWITCH_FADE_HOLD_MS from the pick, then
  // eases back to full opacity. No data is delayed and
  // the fade is the only switch indicator: no Loading
  // text on a switch (Tony Dec 21 2026).
  const [switchDimmed, setSwitchDimmed] = useState(false);
  const switchDimStartedAtRef = useRef(0);
  const paintedKeyRef = useRef<string | null>(null);
  function beginSwitchFade(nextSymbol: string, nextTf: string) {
    const reducedMotion =
      typeof window !== "undefined" &&
      typeof window.matchMedia === "function" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (
      switchFadeDimOnPick({
        paintedKey: paintedKeyRef.current,
        nextKey: `${nextSymbol}:${nextTf}`,
        reducedMotion,
      })
    ) {
      // Restart the hold on every real pick, even while
      // already dimmed (rapid flipping keeps the dim).
      switchDimStartedAtRef.current = Date.now();
      setSwitchDimmed(true);
    }
  }
  // Last ticker/timeframe (Tony Dec 19 2026): restored from the
  // server on open instead of resetting to ETH 1d; chart queries
  // wait for it so the saved view loads first, no ETH flash.
  // A pick made before the restore lands wins (viewTouched).
  const [viewReady, setViewReady] = useState(false);
  const viewTouchedRef = useRef(false);
  const [toggles, setToggles] = useState<Toggles>(DEFAULT_TOGGLES);
  // Indicator prefs (Tony Dec 20 2026): restored from the
  // server on open like lastView; chart queries wait for it
  // so a turned-off indicator never flashes on. A flip made
  // before the restore lands wins (togglesTouchedRef).
  const [prefsReady, setPrefsReady] = useState(false);
  const togglesTouchedRef = useRef(false);
  const touchedTogglesRef = useRef<Partial<Toggles>>({});
  const prefsSaverRef = useRef<LastViewSaver<Toggles> | null>(null);
  const prefsAppliedRef = useRef(false);
  const [mode, setModeState] = useState<"h" | "t" | null>(null);
  const [pending, setPending] = useState(false);
  // Aim drag/pinch in progress: the tiny status+X chip
  // fades out so it never covers the chart mid-drag
  // (Tony Dec 22 2026). Mirrors S.drawG transitions.
  const [aimDragging, setAimDragging] = useState(false);
  const [ohlc, setOhlc] = useState<Candle | null>(null);
  const [menu, setMenu] = useState<{ x: number; y: number; hitId: number | null; viaContext?: boolean } | null>(null);
  // >> return-to-current (Tony Dec 21 2026; Dec 23: never
  // in the future, only 15+ bars back in history).
  const [scrolledBack, setScrolledBack] = useState(false);
  // Make setup form (core setupPane): snapshot of the drawing plus
  // the line timeframe it was opened on; fields never pre-pick
  // direction or category.
  const [setupFor, setSetupFor] = useState<{ drawing: LocalDrawing; lineTf: Timeframe } | null>(null);
  const [suDirection, setSuDirection] = useState("");
  const [suTrigger, setSuTrigger] = useState("");
  const [suTf, setSuTf] = useState<Timeframe>("1d");
  const [suTp, setSuTp] = useState("");
  const [suSize, setSuSize] = useState("");
  const [suInstrument, setSuInstrument] = useState("");
  const [suMargin, setSuMargin] = useState("");
  const [suLeverage, setSuLeverage] = useState("");
  const [suCategory, setSuCategory] = useState("");
  const [suSl, setSuSl] = useState("");
  const [suEntry, setSuEntry] = useState("");
  // Exact fill time (live trade v1): datetime-local value,
  // defaults to now on open, editable for a trade made
  // earlier; saved as epoch seconds, never a candle start.
  const [suEntryTime, setSuEntryTime] = useState("");
  const [suExit, setSuExit] = useState("none");
  const [suExitLine, setSuExitLine] = useState("");
  const [suExitPrice, setSuExitPrice] = useState("");
  const [suMaxWait, setSuMaxWait] = useState("");
  const [suExpiry, setSuExpiry] = useState("");
  const [setupCreatedBase, setSetupCreatedBase] = useState(0);
  const [suError, setSuError] = useState("");
  // Pick exit ray on chart (core startExitPick): pane collapses
  // to a context bar, prior exit snapshot restores on X cancel.
  const [exitPick, setExitPick] = useState<{
    kind: "existing" | "draw_t" | "draw_h";
    candidateId: number | null;
    priorExit: string;
    priorLine: string;
    setupId: number;
  } | null>(null);
  const exitPickRef = useRef(exitPick);
  exitPickRef.current = exitPick;
  // TP/SL pick on chart: same collapse, cursor price instead
  // of a ray; prior typed value restores on X cancel.
  // Textbox is the chosen value: blank while the centered
  // cursor is unmoved (check hidden), written only by drag
  // movement (scheduleMirror, once per frame) or typing. The
  // cursor lives in S.sticky alone; no label copy here.
  const [pricePick, setPricePick] = useState<{
    field: "tp" | "sl";
    text: string;
    snapOff: boolean;
    prior: string;
    setupId: number;
  } | null>(null);
  // On-screen debug log (Tony Dec 19 2026): toggleable panel
  // over the chart logging cursor gestures / events / state /
  // coords, readable in a screen recording, with Copy/Clear.
  // The buffer records even while hidden (capped 3000, touch/
  // drag streams unthrottled) so turning it on after a glitch
  // still shows what just happened; panel renders the buffer.
  // ?debug=1 (or the old ?pickdebug=1) starts on; the toggle
  // persists in localStorage. Logging only, never behavior.
  // Behind DEBUG_LOG_ENABLED (config.ts): flag off and no
  // ?debug=1 means no pill/panel/recording at all.
  const [debugOn, setDebugOn] = useState(() => {
    if (!DEBUG_LOG_ACTIVE || typeof window === "undefined") return false;
    const q = new URLSearchParams(window.location.search);
    if (q.get("debug") === "1" || q.get("pickdebug") === "1") return true;
    try {
      return window.localStorage.getItem("chart-debug-log") === "1";
    } catch {
      return false;
    }
  });
  const debugOnRef = useRef(debugOn);
  debugOnRef.current = debugOn;
  const [debugLines, setDebugLines] = useState<string[]>([]);
  const [debugCount, setDebugCount] = useState(0);
  const [debugCopyStatus, setDebugCopyStatus] = useState("");
  const debugBufferRef = useRef<string[]>([]);
  const debugSeqRef = useRef(0);
  const debugThrottleRef = useRef<Map<string, number>>(new Map());
  const debugSuppressedRef = useRef<Map<string, number>>(new Map());
  const debugLastLineAtRef = useRef(0);
  const debugRenderRafRef = useRef(0);
  // Every pointer down->up, for the release summary (held ms,
  // kind, travel/path): chart, context bar, second finger,
  // mouse alike, including taps the app itself ignores.
  const debugGesturesRef = useRef<Map<number, DebugGesture>>(new Map());
  const debugPanelRef = useRef<HTMLDivElement | null>(null);
  const mirrorRafRef = useRef(0);
  const pricePickRef = useRef(pricePick);
  pricePickRef.current = pricePick;
  // Drawn candidate cancelled before its save returned: delete
  // the server row when the create lands so it cannot reappear.
  const cancelledTempRef = useRef<Set<number>>(new Set());
  // Last temp drawing id issued; nextTempDrawingId keeps ids
  // unique even for two rays confirmed in the same ms.
  const lastTempIdRef = useRef(0);
  const [suSpec, setSuSpec] = useState("");
  const [suDone, setSuDone] = useState("");
  const [drawingCount, setDrawingCount] = useState(0);
  // Drawing undo/redo (undo.ts): op stacks per symbol, counts
  // mirror for the tool buttons. Busy guards async recreates.
  const undoStackRef = useRef<UndoOp<LocalDrawing, Setup>[]>([]);
  const redoStackRef = useRef<UndoOp<LocalDrawing, Setup>[]>([]);
  const undoBusyRef = useRef(false);
  const [undoCount, setUndoCount] = useState(0);
  const [redoCount, setRedoCount] = useState(0);
  const setupForRef = useRef(setupFor);
  setupForRef.current = setupFor;
  const [notice, setNotice] = useState("");
  // Mobile shell (core body.m): bottom bar, 11px OHLC, indicators
  // sheet, last-60-bars initial range. Width only in the Space;
  // core also requires pointer:coarse (see header note).
  const [isMobile, setIsMobile] = useState(
    () =>
      typeof window !== "undefined" &&
      window.matchMedia("(max-width: 900px)").matches,
  );
  const isMobileRef = useRef(isMobile);
  const [indsOpen, setIndsOpen] = useState(false);
  // RSI pane collapsed to a strip (Tony Dec 24 2026, backlog
  // R5): remembered per device in localStorage, never the
  // server toggle set, so desktop can stay open while the
  // phone stays collapsed. The strip still shows the current
  // RSI (and Avg) value; one tap reopens.
  const [rsiCollapsed, setRsiCollapsed] = useState(() => {
    if (typeof window === "undefined") return false;
    try {
      return parseRsiCollapsed(
        window.localStorage.getItem(RSI_COLLAPSED_KEY),
      );
    } catch {
      return false;
    }
  });
  function toggleRsiCollapsed() {
    setRsiCollapsed((prev) => {
      const next = !prev;
      try {
        window.localStorage.setItem(RSI_COLLAPSED_KEY, next ? "1" : "0");
      } catch {
        /* per-device memory is best-effort */
      }
      debugLog("rsi-collapse", `collapsed=${next ? 1 : 0}`);
      return next;
    });
  }
  const rsiElRef = useRef<HTMLDivElement | null>(null);
  // Legend labels by the collapse icon: hidden at rest,
  // shown by paint only while the cursor is up (Tony
  // Dec 24 2026; at rest they duplicated the axis pills).
  const rsiLegendRef = useRef<HTMLSpanElement | null>(null);
  const rsiLegendValueRef = useRef<HTMLSpanElement | null>(null);
  const rsiLegendAvgRef = useRef<HTMLSpanElement | null>(null);
  const rsiStripValueRef = useRef<HTMLSpanElement | null>(null);
  const rsiStripAvgRef = useRef<HTMLSpanElement | null>(null);
  // Last painted readout, so a collapse/expand re-render
  // shows the current values immediately instead of a dash
  // until the next paint.
  const rsiReadoutRef = useRef<{ rsi: number | null; avg: number | null }>({
    rsi: null,
    avg: null,
  });
  // Range-sync guard: main <-> RSI logical range mirroring
  // must not echo back and forth.
  const rsiSyncingRef = useRef(false);
  const rsiExpandedRef = useRef(false);
  // Last crosshair position pushed to the RSI pane: paint
  // syncs only on change, or setCrosshairPosition's own
  // crosshair event schedules the next paint forever.
  const rsiCrosshairKeyRef = useRef("");
  // Last free/snap crosshair style pushed to the RSI pane
  // (free cursor Dec 24 2026): horizontal line visible +
  // on-line marker hidden only while the cursor is driven
  // from the RSI pane; applyOptions only on origin flips.
  const rsiCrosshairFreeRef = useRef<boolean | null>(null);
  // RSI pane touch gesture owner (backlog R4): separate from
  // the main pane's pointers/down state so a touch there can
  // never place/select a drawing or poison the main gesture.
  const rsiTouchRef = useRef<{
    pointers: Map<number, { x: number; y: number }>;
    mode: "idle" | "pan" | "inspect" | "glide" | "pinch";
    startX: number;
    startY: number;
    startRange: { from: number; to: number } | null;
    startStickyIdx: number;
    // Cursor RSI value at glide start (stored free value, or
    // the bar's RSI for a main-pane cursor, or null on a
    // warmup/future bar where the finger's own value seeds).
    startStickyRsiValue: number | null;
    moved: boolean;
    downAt: number;
    lpTimer: number | null;
    pinch: {
      dist: number;
      midX: number;
      from: number;
      width: number;
      anchor: number;
      frac: number;
    } | null;
  }>({
    pointers: new Map(),
    mode: "idle",
    startX: 0,
    startY: 0,
    startRange: null,
    startStickyIdx: 0,
    startStickyRsiValue: null,
    moved: false,
    downAt: 0,
    lpTimer: null,
    pinch: null,
  });
  const [manageOpen, setManageOpen] = useState(false);
  const manageScrollRef = useRef<HTMLDivElement | null>(null);
  // Manage opens at the top (this ticker, then all setups):
  // without this the pane could open scrolled down to the last
  // setup/Tools, hiding the watching rows (Dec 21 2026, with
  // ETH/XRP watching above LTC live). Re-assert after paint and
  // once more shortly after, as the Tools cards expand when
  // their queries land.
  useEffect(() => {
    if (!manageOpen) return;
    const toTop = () => {
      if (manageScrollRef.current) manageScrollRef.current.scrollTop = 0;
    };
    toTop();
    const raf = requestAnimationFrame(toTop);
    const timer = setTimeout(toTop, 120);
    return () => {
      cancelAnimationFrame(raf);
      clearTimeout(timer);
    };
  }, [manageOpen]);
  const [tfMenuOpen, setTfMenuOpen] = useState(false);
  // Slide-to-pick (quickswitch.ts, Q2 timeframe + Q3
  // ticker): machine in a ref (gesture-rate), view state
  // only while the column is open. Suppress-click swallows
  // the release click after a slide/cancel, on the button
  // the slide started on, so the tap menu/search never
  // opens under it. Rows snapshot at pointerdown,
  // bottom-to-top (index 0 nearest the thumb).
  const qsRef = useRef<QsG>({ k: "idle" });
  const qsKindRef = useRef<"tf" | "ticker">("tf");
  const qsRowsRef = useRef<
    { label: string; current: boolean; all: boolean }[]
  >([]);
  const qsGeomRef = useRef<QsGeom | null>(null);
  const qsPosRef = useRef({ x: 0, y: 0 });
  const qsTimerRef = useRef<number | null>(null);
  const qsSuppressClickRef = useRef<"tf" | "ticker" | null>(null);
  const [qsView, setQsView] = useState<{
    kind: "tf" | "ticker";
    geom: QsGeom;
    highlight: number | null;
    rows: { label: string; current: boolean; all: boolean }[];
  } | null>(null);
  // Q4 hint: up-chevrons on both mobile buttons always;
  // the "Hold and slide up" pill once, until the first
  // slide opens or it has been shown for a few seconds.
  const [qsHint, setQsHint] = useState(() => {
    try {
      return localStorage.getItem("chart.qsHintSeen") !== "1";
    } catch {
      return true;
    }
  });
  const dismissQsHint = () => {
    setQsHint((v) => {
      if (v) {
        try {
          localStorage.setItem("chart.qsHintSeen", "1");
        } catch {
          /* private mode: hint just shows again next open */
        }
      }
      return false;
    });
  };
  useEffect(() => {
    if (!qsHint || !isMobile) return;
    const id = window.setTimeout(dismissQsHint, 8000);
    return () => window.clearTimeout(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [qsHint, isMobile]);
  // 1s live tick pauses while hidden/backgrounded (Tony Dec 20
  // 2026): visibilitychange covers tab switch and app
  // background; pagehide/pageshow cover iOS bfcache-style
  // suspends where visibility may not flip first.
  const [pageVisible, setPageVisible] = useState(
    () =>
      typeof document === "undefined" ||
      document.visibilityState === "visible",
  );
  useEffect(() => {
    const sync = () => setPageVisible(document.visibilityState === "visible");
    const hide = () => setPageVisible(false);
    document.addEventListener("visibilitychange", sync);
    window.addEventListener("pagehide", hide);
    window.addEventListener("pageshow", sync);
    sync();
    return () => {
      document.removeEventListener("visibilitychange", sync);
      window.removeEventListener("pagehide", hide);
      window.removeEventListener("pageshow", sync);
    };
  }, []);
  const ohlcTimeRef = useRef<string | number | null>(null);
  // Current-price axis label (Tony Dec 20 2026, TV screenshot):
  // two-line DOM box inside the price axis, price over the
  // candle-close countdown. paint() positions it in the axis
  // label stack and sets price/color; the clock below updates
  // only the countdown text, never re-rendering the chart, and
  // keeps counting while the live tick backs off or the page
  // shows a stale cache.
  const lastPriceLabelRef = useRef<HTMLDivElement | null>(null);
  const lastPriceTextRef = useRef<HTMLSpanElement | null>(null);
  const countdownTextRef = useRef<HTMLSpanElement | null>(null);
  useEffect(() => {
    const tick = () => {
      if (countdownTextRef.current)
        countdownTextRef.current.textContent = candleCountdownText(
          tf,
          Date.now(),
        );
    };
    tick();
    const id = window.setInterval(tick, COUNTDOWN_TICK_MS);
    return () => window.clearInterval(id);
  }, [tf]);
  const lpTimerRef = useRef<number | null>(null);
  const lpArmedAtRef = useRef(0);
  // Touch pointers with positions: the pinch zoom below reads
  // both fingers (library pinch under-tracks, see header).
  const pointersRef = useRef<Map<number, { x: number; y: number }>>(new Map());
  // Owning pointer of the current generic gesture (declared
  // here so the debug snapshot below can read it).
  const downRef = useRef<{
    x: number;
    y: number;
    // Current owner point: long-press places here, not at the
    // touch-down point the finger may have drifted from.
    cx: number;
    cy: number;
    at: number;
    id: number;
    moved: boolean;
  } | null>(null);
  const pinchRef = useRef<{
    ids: [number, number];
    dist: number;
    midX: number;
    from: number;
    width: number;
    anchor: number;
    frac: number;
  } | null>(null);
  const lastTouchAtRef = useRef(0);
  const prevKeyRef = useRef<{ symbol: string; tf: string } | null>(null);
  // Chunked history prepend (Dec 21 2026): older rows loaded
  // by left-edge pans for the current symbol+TF, preserved
  // across toggle/bar-close base refetches (dataset effect
  // re-merges + recomputes selected groups), reset on
  // symbol/TF switch. Chunk results cache per
  // symbol/tf/before/selection/bar; drawings keep identity
  // (anchor times remap, selectedIdx untouched).
  const historyRef = useRef<{
    key: string;
    olderRows: Candle[];
    exhausted: boolean;
    capped: boolean;
  } | null>(null);
  const historyLoadingRef = useRef(false);
  const historyTimerRef = useRef<number | null>(null);
  const historyRecomputeTimerRef = useRef<number | null>(null);
  const historyCacheRef = useRef(new Map<string, HistoryPayload>());
  const historyTokenRef = useRef(0);
  const historySelectionRef = useRef("");
  const historyRecomputeKeyRef = useRef("");
  const historyFailedRef = useRef<{ key: string; at: number } | null>(null);
  const scheduleHistoryRef = useRef<
    (range: { from: number; to: number } | null) => void
  >(() => {});
  function showOhlc(r: Candle | null) {
    // Dedupe: pointermove/crosshair fire per pixel; re-rendering the
    // readout only when the hovered candle changes keeps redraw lean.
    if (r && ohlcTimeRef.current === r.time) return;
    ohlcTimeRef.current = r ? r.time : null;
    setOhlc(r);
  }

  const chartElRef = useRef<HTMLDivElement | null>(null);
  const fvgCanvasRef = useRef<HTMLCanvasElement | null>(null);
  const overlayRef = useRef<HTMLCanvasElement | null>(null);
  const chartWrapRef = useRef<HTMLDivElement | null>(null);
  const storeRef = useRef<Store>({
    chart: null,
    series: null,
    futureSeries: null,
    rsiChart: null,
    rsiSeries: null,
    rsiAvgSeries: null,
    rsiFutureSeries: null,
    rsiValues: [],
    rsiAvgValues: [],
    rsiAxisW: 0,
    priceLines: new Map(),
    data: [],
    dataset: null,
    theme: FALLBACK_THEME,
    precision: 2,
    toggles: DEFAULT_TOGGLES,
    drawings: [],
    dirtyDrawings: new Map(),
    setups: [],
    symbol: "ETHUSDT",
    tf: "1d",
    tptSetups: [],
    tptStale: false,
    exitPick: null,
    pricePick: null,
    pickG: { k: "idle" },
    shift: false,
    snapOverride: false,
    lastClient: null,
    pickHoverId: null,
    selectedId: null,
    selectedIdx: null,
    candidateIdx: null,
    drawAim: null,
    drawG: { k: "idle" },
    drag: null,
    dragBefore: null,
    rayDrag: null,
    hoverIdx: null,
    snapPrice: null,
    snapLabel: "",
    cursorX: null,
    cursorY: null,
    rsiCursorValue: null,
    ctrl: false,
    inspecting: false,
    sticky: null,
    mouseCursor: false,
    glideDrag: false,
    glideFrom: null,
    touchActive: false,
    touchCrosshairGuard: false,
    pinching: false,
    lastClick: 0,
    lastPlaceKey: "",
    axisW: 84,
    fitKey: "",
    raf: 0,
    midDots: [],
    midDotsCache: new MidDotsCache(),
    barKey: "",
    dataEpochs: [],
    fvgIdx: [],
    trendIdx: [],
    openIdx: [],
  });
  const S = storeRef.current;

  // ---- on-screen debug log (Tony Dec 19 2026) ----
  // One line per event: wall clock + seq, event, detail, then
  // a compact state snapshot (gesture owners, cursor, sticky
  // anchor, visible range) so a video frame or copied log
  // shows exactly which state ate/moved the cursor. Buffer
  // always records (cap in debuglog.ts); the panel re-renders
  // only while visible. Never throws into a gesture handler.
  function debugSnapshot(): string {
    try {
      const g = S.pickG;
      const down = downRef.current;
      const sticky = S.sticky;
      let range = "-";
      try {
        const r = S.chart?.timeScale().getVisibleLogicalRange();
        if (r)
          range = `${fmtDebugNum(r.from, 1)}..${fmtDebugNum(r.to, 1)}`;
      } catch {
        range = "-";
      }
      const ptr = fmtDebugPointList(
        [...pointersRef.current.entries()].map(([id, pt]) => ({
          id,
          x: pt.x,
          y: pt.y,
        })),
      );
      return [
        `st[aim=${S.drawAim ? `${S.drawAim.kind}${S.drawAim.stage}` : "-"} dg=${S.drawG.k}${"id" in S.drawG ? `:${S.drawG.id}` : ""} pick=${S.pricePick ? S.pricePick.field : "-"} g=${g.k}${"id" in g ? `:${g.id}` : ""} insp=${S.inspecting ? 1 : 0} glide=${S.glideDrag ? 1 : 0}${S.glideFrom ? `@${fmtDebugXY(S.glideFrom.x, S.glideFrom.y)}/${fmtDebugNum(S.glideFrom.startPrice)}/${fmtDebugNum(S.glideFrom.startLogical, 2)}` : ""} pinch=${S.pinching ? 1 : 0} drag=${S.drag ? `${S.drag.id}${S.drag.key}` : "-"} sel=${S.selectedId ?? "-"} exit=${S.exitPick ? `${S.exitPick.kind}:${S.exitPick.candidateId ?? "-"}` : "-"} touch=${S.touchActive ? 1 : 0} guard=${S.touchCrosshairGuard ? 1 : 0}${S.pricePick ? ` snapOff=${S.snapOverride ? 1 : 0}` : ""}]`,
        `cur[${fmtDebugXY(S.cursorX, S.cursorY)} snap=${S.snapPrice !== null ? `${S.snapLabel}${fmtDebugNum(S.snapPrice)}` : "-"} hover=${S.hoverIdx ?? "-"} rsi=${fmtDebugNum(S.rsiCursorValue ?? S.sticky?.rsiValue, 2)}]`,
        sticky
          ? `stk[idx=${sticky.idx} log=${fmtDebugNum(sticky.logical, 2)} px=${fmtDebugNum(sticky.price)} snap=${sticky.snapPrice !== null ? `${sticky.snapLabel}${fmtDebugNum(sticky.snapPrice)}` : "-"}]`
          : "stk[-]",
        `ptr[${ptr}]`,
        down
          ? `dn[id=${down.id} moved=${down.moved ? 1 : 0} held=${Date.now() - down.at}ms]`
          : "dn[-]",
        `rng[${range}]`,
      ].join(" ");
    } catch {
      return "st[?]";
    }
  }
  // Panel re-render coalesced per animation frame: at full
  // rate a drag produces 100+ lines/s, and re-rendering 100
  // lines per event would jank the very gesture being
  // diagnosed. The buffer (and Copy) always has every line;
  // the panel shows the last 100, at most one frame behind.
  function flushDebugPanel() {
    if (!debugOnRef.current) return;
    setDebugLines(debugBufferRef.current.slice(-100));
    setDebugCount(debugBufferRef.current.length);
  }
  function scheduleDebugPanel() {
    if (!debugOnRef.current || debugRenderRafRef.current) return;
    debugRenderRafRef.current = requestAnimationFrame(() => {
      debugRenderRafRef.current = 0;
      flushDebugPanel();
    });
  }
  function debugLog(event: string, detail = "") {
    if (!DEBUG_LOG_ACTIVE) return;
    try {
      debugSeqRef.current += 1;
      const now = Date.now();
      const delta =
        debugLastLineAtRef.current > 0
          ? ` +${now - debugLastLineAtRef.current}ms`
          : "";
      debugLastLineAtRef.current = now;
      const line = `${fmtDebugClock(new Date(now))}${delta} #${debugSeqRef.current} ${event}${detail ? ` ${detail}` : ""} ${debugSnapshot()}`;
      debugBufferRef.current = appendDebugLine(debugBufferRef.current, line);
      scheduleDebugPanel();
    } catch {
      /* logging must never break a gesture */
    }
  }
  // Throttled variant for mouse-hover-class streams only
  // (hover moves, normal crosshair, visible range, window
  // scroll): at most one line per interval per key, and the
  // next line reports how many were suppressed, so nothing is
  // silently sampled out. Touch/drag/pick/raw-touch streams
  // never come through here; they log every event.
  function debugLogThrottled(key: string, event: string, detail = "", ms = 120) {
    if (!DEBUG_LOG_ACTIVE) return false;
    const now = Date.now();
    if (!shouldLogThrottled(debugThrottleRef.current.get(key), now, ms)) {
      debugSuppressedRef.current.set(
        key,
        (debugSuppressedRef.current.get(key) ?? 0) + 1,
      );
      return false;
    }
    debugThrottleRef.current.set(key, now);
    const suppressed = debugSuppressedRef.current.get(key) ?? 0;
    debugSuppressedRef.current.set(key, 0);
    debugLog(event, suppressed > 0 ? `${detail} supp=${suppressed}` : detail);
    return true;
  }
  function debugEventDetail(e: PointerEvent): string {
    // Callers build this detail before debugLog runs, so gate
    // here too: flag off must not pay the layout read per event.
    if (!DEBUG_LOG_ACTIVE) return "";
    const rect = chartElRef.current?.getBoundingClientRect();
    const rel = rect
      ? fmtDebugXY(e.clientX - rect.left, e.clientY - rect.top)
      : "-";
    // Held-so-far + delta from touch-down for this finger,
    // from the debug tracker (covers pick/second-finger/
    // context-bar pointers downRef never sees).
    const g = debugGesturesRef.current.get(e.pointerId);
    const held = g
      ? ` held=${Date.now() - g.startAt}ms d=${fmtDebugXY(e.clientX - g.startX, e.clientY - g.startY)} maxd=${fmtDebugNum(Math.max(g.maxDist, Math.hypot(e.clientX - g.startX, e.clientY - g.startY)), 0)}`
      : "";
    const mods = `${e.shiftKey ? "S" : ""}${e.ctrlKey ? "C" : ""}${e.altKey ? "A" : ""}${e.metaKey ? "M" : ""}`;
    let capture = "";
    try {
      capture = chartWrapRef.current?.hasPointerCapture(e.pointerId)
        ? " cap=1"
        : "";
    } catch {
      capture = "";
    }
    // Sub-frame finger locations the browser coalesced into
    // this move (where supported): the full drag path, not
    // just the frame-rate samples.
    let coalesced = "";
    try {
      const pts =
        typeof e.getCoalescedEvents === "function"
          ? e.getCoalescedEvents()
          : [];
      if (pts.length > 1)
        coalesced = ` coal=${pts.length}[${pts.map((c) => fmtDebugXY(c.clientX, c.clientY)).join(" ")}]`;
    } catch {
      coalesced = "";
    }
    return `id=${e.pointerId} ${e.pointerType}${e.isPrimary ? "" : " nonprimary"} xy=${fmtDebugXY(e.clientX, e.clientY)} rel=${rel}${held} btn=${e.button} btns=${e.buttons} prs=${fmtDebugNum(e.pressure, 2)} sz=${fmtDebugNum(e.width, 0)}x${fmtDebugNum(e.height, 0)}${mods ? ` mods=${mods}` : ""}${capture}${coalesced}`;
  }
  // Debug-only per-pointer tracking for the release summary.
  // Started on every pointerdown (chart or outside), updated
  // on every move, summarized + dropped on up/cancel.
  function debugGestureStart(e: PointerEvent) {
    if (!DEBUG_LOG_ACTIVE) return;
    debugGesturesRef.current.set(
      e.pointerId,
      startDebugGesture(
        e.pointerId,
        e.pointerType,
        e.clientX,
        e.clientY,
        Date.now(),
      ),
    );
  }
  function debugGestureMove(e: PointerEvent) {
    if (!DEBUG_LOG_ACTIVE) return;
    const g = debugGesturesRef.current.get(e.pointerId);
    if (g)
      debugGesturesRef.current.set(
        e.pointerId,
        moveDebugGesture(g, e.clientX, e.clientY, Date.now()),
      );
  }
  function debugGestureEnd(e: PointerEvent) {
    if (!DEBUG_LOG_ACTIVE) return;
    const g = debugGesturesRef.current.get(e.pointerId);
    if (!g) {
      debugLog(
        "gesture-summary",
        `id=${e.pointerId} ${e.pointerType} untracked xy=${fmtDebugXY(e.clientX, e.clientY)}`,
      );
      return;
    }
    debugGesturesRef.current.delete(e.pointerId);
    debugLog(
      "gesture-summary",
      `${fmtDebugGestureSummary(g, e.clientX, e.clientY, Date.now())} end=${e.type}`,
    );
  }
  // Signature of the gesture-owner state; a pointermove that
  // changes it (threshold crossed, glide/inspect/pinch/pick
  // transition, cursor placed/cleared) always logs, throttle
  // or not, so the exact transition frame is never sampled out.
  function debugGestureSignature(): string {
    if (!DEBUG_LOG_ACTIVE) return "";
    const g = S.pickG;
    return [
      S.drawAim ? `${S.drawAim.kind}${S.drawAim.stage}` : "-",
      S.drawG.k,
      S.pricePick?.field ?? "-",
      g.k,
      S.inspecting ? 1 : 0,
      S.glideDrag ? 1 : 0,
      S.pinching ? 1 : 0,
      S.drag ? `${S.drag.id}${S.drag.key}` : "-",
      S.sticky ? `s${S.sticky.snapLabel}` : "-",
      downRef.current?.moved ? 1 : 0,
      pointersRef.current.size,
    ].join("|");
  }
  function toggleDebugLog(on: boolean) {
    debugOnRef.current = on;
    setDebugOn(on);
    setDebugCopyStatus("");
    try {
      window.localStorage.setItem("chart-debug-log", on ? "1" : "0");
    } catch {
      /* persistence is best-effort */
    }
    debugLog(on ? "debug-on" : "debug-off", `${symbol} ${tf} view=${window.innerWidth}x${window.innerHeight} dpr=${window.devicePixelRatio} buffered=${debugBufferRef.current.length}`);
    flushDebugPanel();
  }
  function clearDebugLog() {
    debugBufferRef.current = [];
    debugThrottleRef.current.clear();
    debugSuppressedRef.current.clear();
    debugLastLineAtRef.current = 0;
    setDebugCopyStatus("");
    // In-flight gesture records survive the clear, so a finger
    // already down still gets its full duration summary.
    debugLog("debug-clear", `${symbol} ${tf} view=${window.innerWidth}x${window.innerHeight} dpr=${window.devicePixelRatio}`);
    flushDebugPanel();
  }
  async function copyDebugLog() {
    const text = [
      `Chart debug log ${symbol} ${tf} ${new Date().toISOString()} view=${window.innerWidth}x${window.innerHeight} dpr=${window.devicePixelRatio} lines=${debugBufferRef.current.length} ua=${navigator.userAgent}`,
      ...debugBufferRef.current,
    ].join("\n");
    try {
      await navigator.clipboard.writeText(text);
      setDebugCopyStatus(`Copied ${debugBufferRef.current.length} lines`);
      debugLog("debug-copy", `lines=${debugBufferRef.current.length}`);
    } catch {
      // Clipboard can be blocked in the iframe; fall back to a
      // temporary textarea + execCommand, else say so plainly.
      try {
        const ta = document.createElement("textarea");
        ta.value = text;
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.select();
        const ok = document.execCommand("copy");
        ta.remove();
        setDebugCopyStatus(
          ok
            ? `Copied ${debugBufferRef.current.length} lines`
            : "Copy blocked here; screen-record the panel instead",
        );
        debugLog("debug-copy-fallback", `ok=${ok ? 1 : 0} lines=${debugBufferRef.current.length}`);
      } catch {
        setDebugCopyStatus("Copy blocked here; screen-record the panel instead");
        debugLog("debug-copy-failed");
      }
    }
    flushDebugPanel();
  }
  // Keep the newest line in view while recording.
  useEffect(() => {
    const el = debugPanelRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [debugLines, debugOn]);
  useEffect(() => {
    debugLog(
      "session-start",
      `${symbol} ${tf} view=${window.innerWidth}x${window.innerHeight} dpr=${window.devicePixelRatio} debug=${debugOnRef.current ? 1 : 0} ua=${navigator.userAgent}`,
    );
    flushDebugPanel();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Pull-to-refresh kill, JS half (CSS half in theme.css): hosts
  // that ignore overscroll-behavior still get no page scroll,
  // because every touchmove is preventDefaulted unless an inner
  // scroller under the finger can consume it (pullrefresh.ts).
  // Capture + passive:false so the block lands before the
  // library's own touch handlers; preventDefault only, never
  // stopPropagation, so chart pointer/touch handling is
  // untouched. Scroller ancestors are collected once per touch
  // (overflow from computed style), metrics read live per move
  // so hitting a pane edge mid-drag blocks the rest of the pull.
  useEffect(() => {
    interface Tracked {
      x: number;
      y: number;
      scrollers: { el: Element; overflowX: string; overflowY: string }[];
    }
    const tracked = new Map<number, Tracked>();
    const start = (e: TouchEvent) => {
      for (const t of Array.from(e.changedTouches)) {
        const scrollers: Tracked["scrollers"] = [];
        let el: Element | null =
          e.target instanceof Element ? e.target : null;
        while (el && !el.hasAttribute("data-generated-space-root")) {
          const cs = getComputedStyle(el);
          if (
            cs.overflowX === "auto" ||
            cs.overflowX === "scroll" ||
            cs.overflowY === "auto" ||
            cs.overflowY === "scroll"
          ) {
            scrollers.push({
              el,
              overflowX: cs.overflowX,
              overflowY: cs.overflowY,
            });
          }
          el = el.parentElement;
        }
        tracked.set(t.identifier, { x: t.clientX, y: t.clientY, scrollers });
      }
    };
    const move = (e: TouchEvent) => {
      if (e.touches.length !== 1) {
        // Pinch is ours via pointer events; never page zoom/scroll.
        e.preventDefault();
        return;
      }
      const t = e.changedTouches[0] ?? e.touches[0];
      if (!t) return;
      const s = tracked.get(t.identifier);
      if (!s) {
        e.preventDefault();
        return;
      }
      const boxes: ScrollBox[] = s.scrollers.map((sc) => ({
        overflowX: sc.overflowX,
        overflowY: sc.overflowY,
        scrollLeft: sc.el.scrollLeft,
        scrollTop: sc.el.scrollTop,
        scrollWidth: sc.el.scrollWidth,
        scrollHeight: sc.el.scrollHeight,
        clientWidth: sc.el.clientWidth,
        clientHeight: sc.el.clientHeight,
      }));
      const dx = t.clientX - s.x;
      const dy = t.clientY - s.y;
      if (!touchMoveCanScroll(boxes, dx, dy)) {
        e.preventDefault();
        debugLogThrottled(
          "pull-refresh-blocked",
          "pull-refresh-blocked",
          `dx=${fmtDebugNum(dx, 0)} dy=${fmtDebugNum(dy, 0)} scrollers=${boxes.length}`,
          200,
        );
      }
    };
    const end = (e: TouchEvent) => {
      for (const t of Array.from(e.changedTouches)) {
        tracked.delete(t.identifier);
      }
    };
    document.addEventListener("touchstart", start, {
      capture: true,
      passive: true,
    });
    document.addEventListener("touchmove", move, {
      capture: true,
      passive: false,
    });
    document.addEventListener("touchend", end, {
      capture: true,
      passive: true,
    });
    document.addEventListener("touchcancel", end, {
      capture: true,
      passive: true,
    });
    return () => {
      document.removeEventListener("touchstart", start, { capture: true });
      document.removeEventListener("touchmove", move, { capture: true });
      document.removeEventListener("touchend", end, { capture: true });
      document.removeEventListener("touchcancel", end, { capture: true });
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Cold start in one round trip (Tony Dec 22 2026: startup
  // still double-loads sometimes): getStartup returns the
  // restored view + prefs + that view's chart/drawings/setups/
  // TPT overlay together. The old flow gated the chart on
  // getLastView+getIndicatorPrefs, painted candles, then
  // repainted as drawings, setups, and the TPT overlay landed
  // one by one. The effect below seeds the existing query
  // caches from the batch and opens both gates at once, so
  // the first paint already carries every overlay; a null
  // piece (or a failed batch) falls back to its own query.
  const startupQuery = useQuery({
    queryKey: ["startup"],
    queryFn: () => api.getStartup({}),
    staleTime: Infinity,
    retry: false,
  });
  const startupAppliedRef = useRef(false);
  // Last-view save (Dec 21 2026 bug: closed on BTC 1d,
  // reopened on LTC 1d): the old 700ms debounce let a quick
  // close kill the app before the save even started, and the
  // server wrote only the non-durable shadow prefs file.
  // Saves start immediately on pick, serialized latest-wins
  // (LastViewSaver in perf.ts) so rapid flipping cannot land
  // out of order; the server writes through to the durable
  // Space DB first (server/src/lastview.ts). Hide flush is a
  // backstop for a queued pick, not the primary save.
  const lastViewSaverRef = useRef<LastViewSaver<{
    symbol: string;
    tf: Timeframe;
  }> | null>(null);
  if (lastViewSaverRef.current === null) {
    lastViewSaverRef.current = new LastViewSaver(
      (v) =>
        api
          .saveLastView(v)
          .then((saved) => queryClient.setQueryData(["lastView"], saved)),
      () => setNotice("Couldn't save last ticker/timeframe."),
    );
  }
  const flushSaveLastView = () => lastViewSaverRef.current?.flush();
  const queueSaveLastView = (v: { symbol: string; tf: Timeframe }) =>
    lastViewSaverRef.current?.queue(v);
  useEffect(() => {
    const onHide = () => {
      if (document.visibilityState === "hidden") flushSaveLastView();
    };
    document.addEventListener("visibilitychange", onHide);
    window.addEventListener("pagehide", flushSaveLastView);
    return () => {
      document.removeEventListener("visibilitychange", onHide);
      window.removeEventListener("pagehide", flushSaveLastView);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Global toggle saves start immediately, serialized
  // latest-wins (same saver as last view): parallel full-set
  // saves could land out of order and resurrect an older
  // Opens choice on the next open/device; rapid flips queue
  // only the newest set behind the in-flight save.
  if (prefsSaverRef.current === null) {
    prefsSaverRef.current = new LastViewSaver<Toggles>(
      (next) =>
        api
          .saveIndicatorPrefs(next)
          .then((v) => queryClient.setQueryData(["indicatorPrefs"], v)),
      () => setNotice("Couldn't save indicator choices."),
    );
  }
  function queueSaveIndicatorPrefs(next: Toggles) {
    prefsSaverRef.current?.queue(next);
  }
  useEffect(() => {
    if (startupAppliedRef.current) return;
    const data = startupQuery.data;
    if (data) {
      startupAppliedRef.current = true;
      prefsAppliedRef.current = true;
      // Seed the per-piece caches before opening the gates:
      // each query below then reads its piece as fresh data
      // (chart staleTime runs to period end, drawings/setups
      // 30s, TPT 15s) instead of refetching it, and the first
      // paint carries candles + drawings + setups + overlay.
      // Seeded under the restored symbol even if a pick beat
      // the batch: the pick's own queries fetch, the restored
      // view stays warm for a switch back.
      queryClient.setQueryData(["lastView"], {
        symbol: data.symbol,
        tf: data.tf,
      });
      queryClient.setQueryData(["indicatorPrefs"], {
        toggles: data.toggles,
      });
      if (data.chart) {
        const seedKey = selectedIndicatorGroups(
          mergeToggles(data.toggles),
        ).join(",");
        queryClient.setQueryData(
          ["chart", data.symbol, data.tf, seedKey],
          data.chart,
        );
      }
      if (data.drawings)
        queryClient.setQueryData(["drawings", data.symbol], data.drawings);
      if (data.setups)
        queryClient.setQueryData(["setups", data.symbol], data.setups);
      if (data.tptSetups)
        queryClient.setQueryData(["tptSetups"], data.tptSetups);
      // A pick/flip made before the batch lands wins, as with
      // the old separate restores.
      if (!viewTouchedRef.current) {
        setSymbol(data.symbol);
        setTf(data.tf);
      }
      const restored = applyTouchedToggles(
        mergeToggles(data.toggles),
        touchedTogglesRef.current,
      );
      setToggles(restored);
      if (togglesTouchedRef.current) queueSaveIndicatorPrefs(restored);
      setViewReady(true);
      setPrefsReady(true);
    } else if (startupQuery.isError) {
      // Batch failed: fall through on the ETH 1d default +
      // core toggle defaults rather than blocking the chart;
      // the per-piece queries fetch individually as before.
      startupAppliedRef.current = true;
      prefsAppliedRef.current = true;
      if (togglesTouchedRef.current)
        queueSaveIndicatorPrefs(
          applyTouchedToggles(DEFAULT_TOGGLES, touchedTogglesRef.current),
        );
      setViewReady(true);
      setPrefsReady(true);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [startupQuery.data, startupQuery.isError]);
  function flipToggle(key: keyof Toggles, checked: boolean) {
    togglesTouchedRef.current = true;
    touchedTogglesRef.current = {
      ...touchedTogglesRef.current,
      [key]: checked,
    };
    const next = { ...toggles, [key]: checked };
    setToggles(next);
    // Before restore lands, saving this defaults-based set
    // would overwrite the saved global set; the restore
    // effect merges touched keys over it and saves that.
    if (prefsReady) queueSaveIndicatorPrefs(next);
  }

  // 1s candles, minimal data (Tony Dec 20 2026): the full
  // dataset cannot change inside a period (FVG/trends/opens
  // decide on closed candles), so getChart fetches on open /
  // symbol / TF / manual refresh / bar close (boundary timer +
  // tick rollover below), and only retries on a 30s poll while
  // serving the stale cache. The 1s tick is last price only,
  // pauses while hidden/backgrounded, and backs off on errors.
  // Dataset cache (batch 4): computed lines decide on closed
  // candles, so a payload fetched inside the current period
  // stays correct until bar close (live candle rides the 1s
  // tick). staleTime to period end makes symbol/TF round
  // trips instant with no refetch; bar-close/gap-retry
  // invalidations and manual Refresh (force) still fetch,
  // and the server likewise serves its period-current cache
  // unless forced. Stale-cache payloads keep the 30s retry.
  const forceChartRef = useRef(false);
  // Lazy indicators: the query carries only selected server
  // groups; toggling a group on refetches (server computes
  // just the missing group from cached bars), toggling off
  // is a stripped cache hit. Midpoints never hit the server.
  const indicatorGroups = selectedIndicatorGroups(toggles);
  const indicatorKey = indicatorGroups.join(",");
  historySelectionRef.current = indicatorKey;
  // One options factory for the live query and switch
  // prefetches, so a warmed payload lands under the exact key
  // (symbol + TF + global indicator selection) the switch
  // will read. Indicators are global, never per ticker/TF,
  // so warming a TF once serves it until its bar closes.
  const chartOptions = (sym: string, t: Timeframe) => ({
    queryKey: ["chart", sym, t, indicatorKey] as const,
    queryFn: () =>
      api.getChart({ symbol: sym, tf: t, force: false, indicators: indicatorGroups }),
    staleTime: () => msUntilNextPeriod(t, Date.now()),
    gcTime: 30 * 60_000,
    retry: false as const,
  });
  const chartQuery = useQuery({
    ...chartOptions(symbol, tf),
    queryFn: () => {
      const force = forceChartRef.current;
      forceChartRef.current = false;
      return api.getChart({
        symbol,
        tf,
        force,
        indicators: indicatorGroups,
      });
    },
    enabled: viewReady && prefsReady,
    // A refused fetch (Bitunix 403, Dec 20 2026 screenshot)
    // never dead-ends: no TanStack retry burst, the banner
    // below keeps the painted/stale chart up, and the query
    // refetches itself backing off 15s -> 120s cap
    // (chartRetryDelayMs, fetchFailureCount resets on
    // success). A stale-cache serve is a success, so it keeps
    // the flat 30s poll.
    refetchInterval: (query) =>
      query.state.status === "error"
        ? chartRetryDelayMs(query.state.fetchFailureCount)
        : query.state.data?.stale
          ? 30_000
          : false,
    placeholderData: (prev) => prev,
  });
  const refreshChart = () => {
    forceChartRef.current = true;
    void chartQuery.refetch();
  };
  // Left-edge history load: one chunk at a time, cached,
  // range shifts by the added count in the dataset effect
  // so the view never jumps. Trends selected debounces the
  // load until the pan settles (core trend window compute);
  // trends off (default) loads immediately.
  const applyHistoryPayload = (result: HistoryPayload) => {
    const key = `${result.symbol}:${result.tf}`;
    const prev = historyRef.current?.key === key ? historyRef.current : null;
    const older = result.dataset.data.filter(
      (r) => historyEpoch(r) < result.history.before,
    );
    const mergedOlder = mergeHistoryRows(prev?.olderRows ?? [], older);
    historyRef.current = {
      key,
      olderRows: mergedOlder.rows,
      exhausted: result.history.exhausted,
      capped: result.history.capped,
    };
    const { history: _history, ...payload } = result;
    queryClient.setQueryData(
      ["chart", result.symbol, result.tf, indicatorKey],
      payload,
    );
    debugLog(
      "history-prepend",
      `${result.symbol} ${result.tf} added=${result.history.added} loaded=${result.history.loaded} exhausted=${result.history.exhausted ? 1 : 0} capped=${result.history.capped ? 1 : 0}`,
    );
  };
  const loadOlderHistory = async () => {
    const payload = chartQuery.data;
    if (
      historyLoadingRef.current ||
      !payload ||
      payload.symbol !== symbol ||
      payload.tf !== tf ||
      S.symbol !== symbol ||
      S.tf !== tf ||
      S.data.length === 0 ||
      S.data.length >= HISTORY_MAX_BARS
    )
      return;
    const key = `${symbol}:${tf}`;
    const hist = historyRef.current;
    if (hist?.key === key && (hist.exhausted || hist.capped)) return;
    const before = candleEpoch(S.data[0] as Candle);
    const cacheKey = historyCacheKey({
      symbol,
      tf,
      before,
      indicatorKey,
      barKey: S.barKey,
      loaded: S.data.length,
    });
    const cached = historyCacheRef.current.get(cacheKey);
    if (cached) {
      applyHistoryPayload(cached);
      return;
    }
    const failed = historyFailedRef.current;
    if (failed?.key === cacheKey && Date.now() - failed.at < 15_000) return;
    const token = ++historyTokenRef.current;
    const requestedSelection = indicatorKey;
    historyLoadingRef.current = true;
    try {
      const result = await api.getChartHistory({
        symbol,
        tf,
        before,
        indicators: indicatorGroups,
        rows: S.data.map((c) => ({ ...c })),
      });
      if (
        token !== historyTokenRef.current ||
        requestedSelection !== historySelectionRef.current
      )
        return;
      historyCacheRef.current.set(cacheKey, result);
      while (historyCacheRef.current.size > 12) {
        const oldestKey = historyCacheRef.current.keys().next().value;
        if (oldestKey === undefined) break;
        historyCacheRef.current.delete(oldestKey);
      }
      applyHistoryPayload(result);
    } catch (e) {
      if (
        token !== historyTokenRef.current ||
        requestedSelection !== historySelectionRef.current
      )
        return;
      historyFailedRef.current = { key: cacheKey, at: Date.now() };
      setNotice(
        `Couldn't load older history. ${e instanceof Error ? e.message : ""}`.trim(),
      );
    } finally {
      if (token === historyTokenRef.current)
        historyLoadingRef.current = false;
    }
  };
  scheduleHistoryRef.current = (range) => {
    const payload = chartQuery.data;
    if (!payload || payload.symbol !== symbol || payload.tf !== tf) return;
    const hist = historyRef.current;
    if (
      !shouldLoadHistory({
        rangeFrom: range?.from ?? null,
        loaded: S.data.length,
        loading: historyLoadingRef.current,
        exhausted: Boolean(
          hist?.key === `${symbol}:${tf}` &&
            (hist.exhausted || hist.capped),
        ),
      })
    )
      return;
    if (indicatorGroups.includes("trends")) {
      if (historyTimerRef.current !== null)
        window.clearTimeout(historyTimerRef.current);
      historyTimerRef.current = window.setTimeout(() => {
        historyTimerRef.current = null;
        const current = S.chart?.timeScale().getVisibleLogicalRange();
        if (current && current.from < 30) void loadOlderHistory();
      }, HISTORY_TREND_DEBOUNCE_MS);
      return;
    }
    void loadOlderHistory();
  };
  // Base refetch (toggle/bar close) with history loaded:
  // dataset effect re-merges older rows immediately (no
  // jump), then this recomputes only the selected groups
  // over the merged rows in core, debounced for trends.
  const recomputeHistoryRows = (rows: Candle[], base: ChartPayload) => {
    const key = `${base.symbol}:${base.tf}:${indicatorKey}:${base.dataset.barKey ?? ""}:${rows.length}:${rows[0] ? candleEpoch(rows[0]) : 0}`;
    if (historyRecomputeKeyRef.current === key) return;
    historyRecomputeKeyRef.current = key;
    const requestedSelection = indicatorKey;
    const run = async () => {
      if (requestedSelection !== historySelectionRef.current) {
        if (historyRecomputeKeyRef.current === key)
          historyRecomputeKeyRef.current = "";
        return;
      }
      try {
        const result = await api.getChartHistory({
          symbol: base.symbol,
          tf: base.tf,
          before: null,
          indicators: indicatorGroups,
          rows: rows.map((c) => ({ ...c })),
        });
        if (
          S.symbol !== base.symbol ||
          S.tf !== base.tf ||
          requestedSelection !== historySelectionRef.current
        ) {
          if (historyRecomputeKeyRef.current === key)
            historyRecomputeKeyRef.current = "";
          return;
        }
        const { history: _history, ...payload } = result;
        queryClient.setQueryData(
          ["chart", base.symbol, base.tf, indicatorKey],
          payload,
        );
      } catch {
        historyRecomputeKeyRef.current = "";
        setNotice("Couldn't recompute indicators over loaded history.");
      }
    };
    if (indicatorGroups.includes("trends")) {
      if (historyRecomputeTimerRef.current !== null)
        window.clearTimeout(historyRecomputeTimerRef.current);
      historyRecomputeTimerRef.current = window.setTimeout(
        () => void run(),
        HISTORY_TREND_DEBOUNCE_MS,
      );
    } else {
      void run();
    }
  };
  useEffect(() => {
    historyTokenRef.current++;
    historyLoadingRef.current = false;
    historyRef.current = null;
    historyRecomputeKeyRef.current = "";
    if (historyTimerRef.current !== null)
      window.clearTimeout(historyTimerRef.current);
    if (historyRecomputeTimerRef.current !== null)
      window.clearTimeout(historyRecomputeTimerRef.current);
  }, [symbol, tf]);
  // Toggle during a chunk/recompute: the in-flight result was
  // computed for the old selection and must never land under
  // the new key (Opens vanished until the next pan/refetch).
  // Loaded older rows survive; the new base dataset re-merges
  // and recomputes, and a left-edge view re-requests its chunk
  // under the new selection.
  useEffect(() => {
    historyTokenRef.current++;
    historyLoadingRef.current = false;
    historyRecomputeKeyRef.current = "";
    if (historyTimerRef.current !== null)
      window.clearTimeout(historyTimerRef.current);
    if (historyRecomputeTimerRef.current !== null)
      window.clearTimeout(historyRecomputeTimerRef.current);
    const range = S.chart?.timeScale().getVisibleLogicalRange();
    if (range && range.from < 30) scheduleHistoryRef.current(range);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [indicatorKey]);
  // Switch speed (Dec 21 2026): intent prefetch on TF/ticker
  // pointerdown/hover/focus starts the fetch before the click
  // lands; idle warming below prefetches the other TFs for
  // the current symbol so the switch itself is a cache hit.
  // Prefetch never forces: a period-current server cache or
  // a fresh client entry makes it a no-op, and the global
  // indicator selection is part of the key.
  const prefetchChart = (sym: string, t: Timeframe) => {
    if (!viewReady || !prefsReady) return;
    if (sym === symbol && t === tf) return;
    void queryClient.prefetchQuery(chartOptions(sym, t));
  };
  const chartSettledAt = chartQuery.dataUpdatedAt;
  const chartStale = chartQuery.data?.stale ?? false;
  useEffect(() => {
    if (!viewReady || !prefsReady || !pageVisible || chartStale) return;
    const data = chartQuery.data;
    if (!data || data.symbol !== symbol || data.tf !== tf) return;
    let cancelled = false;
    let timer: number | null = null;
    const order = tfPrefetchOrder(tf, TIMEFRAMES);
    const step = async (i: number) => {
      if (cancelled || i >= order.length) return;
      const t = order[i] as Timeframe;
      await queryClient.prefetchQuery(chartOptions(symbol, t));
      // Upstream refusing (403): stop warming instead of
      // queueing more refused fetches behind the banner.
      const state = queryClient.getQueryState([
        "chart",
        symbol,
        t,
        indicatorKey,
      ]);
      if (cancelled || state?.status === "error") return;
      timer = window.setTimeout(() => void step(i + 1), 250);
    };
    // Let the painted chart and the 1s tick settle first;
    // warming is background work, never ahead of the switch
    // Tony is looking at. Sequential, one fetch at a time.
    timer = window.setTimeout(() => void step(0), 1500);
    return () => {
      cancelled = true;
      if (timer !== null) window.clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    viewReady,
    prefsReady,
    pageVisible,
    symbol,
    tf,
    indicatorKey,
    chartSettledAt,
    chartStale,
  ]);
  const reconcileBoundaryRef = useRef<number | null>(null);
  const rolloverRef = useRef<number | null>(null);
  const liveQuery = useQuery({
    queryKey: ["livePrice", symbol],
    queryFn: async () => {
      // Reconcile once per 30m close (first tick included: it
      // also exacts a stale-cache payload's live high/low).
      const boundary = Math.floor(Date.now() / 1_800_000);
      const reconcile = reconcileBoundaryRef.current !== boundary;
      reconcileBoundaryRef.current = boundary;
      const tick = await api.getLivePrice({ symbol, reconcile });
      // A refused tick comes back price null (no server 500);
      // throwing here keeps it a failed query, so the backoff
      // below (fetchFailureCount) still applies.
      if (tick.price === null) {
        throw new Error(tick.error ?? "Live tick failed.");
      }
      return tick;
    },
    // Hidden/backgrounded: disabled outright (no tick requests
    // at all); returning to visible re-enables and refetches
    // immediately since the tick is stale. Interval is 1s
    // healthy, doubling per consecutive failure to a 30s cap
    // (fetchFailureCount resets on success); the observer
    // recomputes it on every query update. In-background
    // interval refetch stays off as a second guard.
    enabled: viewReady && pageVisible && chartQuery.data?.symbol === symbol,
    refetchInterval: (query) => tickDelayMs(query.state.fetchFailureCount),
    refetchIntervalInBackground: false,
    retry: false,
  });
  const watchlistQuery = useQuery({
    queryKey: ["watchlist"],
    queryFn: () => api.getWatchlist({}),
    staleTime: Infinity,
    retry: false,
  });
  useEffect(() => {
    // Chart-payload favorites are only a deploy-skew fallback: a
    // new client on an old server has no getWatchlist yet.
    const symbols = watchlistQuery.data?.symbols;
    const favs = symbols?.length ? symbols : chartQuery.data?.favorites;
    if (favs && favs.length > 0) setFavorites(favs);
  }, [watchlistQuery.data, chartQuery.data]);
  const tickerSearchQuery = useQuery({
    queryKey: ["tickerSearch", tickerQuery],
    queryFn: () => api.searchSymbols({ query: tickerQuery }),
    enabled: paneOpen,
    staleTime: 60_000,
    placeholderData: (prev) => prev,
  });
  // Per-symbol drawings/setups: 30s staleTime so ticker round
  // trips paint from cache without a server spawn each flip;
  // own mutations invalidate immediately. External updates
  // while the chart stays open (agent/other-device writes,
  // $TPT_HOME/chart file edits that bypass the actions and
  // their invalidateQueries) poll every 15s (Tony Dec 22
  // 2026): before this, nothing refetched until a ticker/TF
  // switch, so the new drawing/setup only appeared with the
  // switch fade. A poll that changes nothing keeps the same
  // data identity (structural sharing), so no repaint; a
  // changed snapshot merges and paints in place via the
  // effects below, never dimming (the switch fade starts
  // only in the ticker/TF pick handlers).
  const drawingsQuery = useQuery({
    queryKey: ["drawings", symbol],
    queryFn: () => api.listDrawings({ symbol }),
    enabled: viewReady && prefsReady,
    staleTime: 30_000,
    gcTime: 30 * 60_000,
    refetchInterval: 15_000,
    refetchIntervalInBackground: false,
  });
  const setupsQuery = useQuery({
    queryKey: ["setups", symbol],
    queryFn: () => api.listSetups({ symbol }),
    enabled: TPT_LINKED && viewReady && prefsReady,
    staleTime: 30_000,
    gcTime: 30 * 60_000,
    refetchInterval: 15_000,
    refetchIntervalInBackground: false,
  });
  useEffect(() => {
    if (setupsQuery.data) {
      S.setups = setupsQuery.data.setups;
      draw();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [setupsQuery.data]);

  // TPT setups for the automatic chart overlay (ADR-0029) and
  // the Manage pane: queries, sync tools, and their markup all
  // live in tptlink.tsx, the seam the hosted chart swaps out.
  const tpt = useTptLink({ symbol, viewReady, manageOpen });
  useEffect(() => {
    if (!tpt.setups) return;
    S.tptSetups = tpt.setups;
    S.tptStale = tpt.stale;
    draw();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tpt.setups, tpt.stale]);

  // 1s tick -> forming candle in place (series.update, never
  // setData): view, cursor, pane, and drawings are untouched.
  // Rollover (bar closed) asks for the full dataset once; the
  // boundary timer below is the backup if ticks are failing.
  useEffect(() => {
    const tick = liveQuery.data;
    if (!tick || tick.price === null || tick.symbol !== symbol || !S.series)
      return;
    if (chartQuery.data?.symbol !== symbol || chartQuery.data?.tf !== tf)
      return;
    const last = S.data[S.data.length - 1];
    if (!last) return;
    const epoch = candleEpoch(last);
    const decision = applyTick(
      { epoch, open: last.open, high: last.high, low: last.low, close: last.close },
      tf,
      Date.now() / 1000,
      tick.price,
      tick.sub
        ? {
            epoch:
              typeof tick.sub.time === "number"
                ? tick.sub.time
                : Date.parse(tick.sub.time) / 1000,
            high: tick.sub.high,
            low: tick.sub.low,
          }
        : null,
    );
    if (decision.kind === "rollover") {
      if (rolloverRef.current !== epoch) {
        rolloverRef.current = epoch;
        debugLog("tick-rollover", `${symbol} ${tf} live=${epoch}`);
        queryClient.invalidateQueries({ queryKey: ["chart", symbol, tf] });
      }
      return;
    }
    if (decision.kind !== "merge") return;
    last.high = decision.high;
    last.low = decision.low;
    last.close = decision.close;
    S.series.update({
      time: last.time as unknown as UTCTimestamp,
      open: last.open,
      high: last.high,
      low: last.low,
      close: last.close,
    });
    // Readout follows when it is showing the live candle
    // (showOhlc dedupes by time, so force the refresh).
    if (ohlcTimeRef.current === last.time) {
      ohlcTimeRef.current = null;
      showOhlc({ ...last });
    }
    debugLogThrottled(
      "tick",
      "tick",
      `${symbol} ${tf} price=${fmtDebugNum(tick.price)} sub=${tick.sub ? 1 : 0}`,
      5000,
    );
    // RSI/Avg update on the live candle (Tony Dec 24 2026).
    updateRsiLive();
    draw();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [liveQuery.data]);

  // Bar close: full dataset once (new closed bar moves the
  // computed lines and rolls the live candle). +2.5s so Bitunix
  // has published the closed bar; the gap retry below covers a
  // fetch that still races it.
  useEffect(() => {
    if (!viewReady) return;
    const id = window.setTimeout(
      () => {
        debugLog("bar-close", `${symbol} ${tf}`);
        queryClient.invalidateQueries({ queryKey: ["chart", symbol, tf] });
      },
      msUntilNextPeriod(tf, Date.now()) + 2_500,
    );
    return () => window.clearTimeout(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [viewReady, symbol, tf, chartQuery.data, chartQuery.dataUpdatedAt]);

  // Boundary race: fresh payload missing the just-closed bar
  // (synthesized live candle over a gap) retries the full fetch
  // until contiguous, instead of waiting for the next close.
  useEffect(() => {
    const payload = chartQuery.data;
    if (!payload || payload.stale) return;
    if (payload.symbol !== symbol || payload.tf !== tf) return;
    const epochs = payload.dataset.data.map(candleEpoch);
    if (!needsFullRetry(epochs, tf, Date.now() / 1000)) return;
    const id = window.setTimeout(() => {
      debugLog("full-retry", `${symbol} ${tf} bars=${epochs.length}`);
      queryClient.invalidateQueries({ queryKey: ["chart", symbol, tf] });
    }, 15_000);
    return () => window.clearTimeout(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chartQuery.data]);

  const invalidateDrawings = () =>
    queryClient.invalidateQueries({ queryKey: ["drawings", symbol] });

  const createMut = useMutation({
    mutationFn: (d: LocalDrawing) =>
      api.createDrawing({
        symbol,
        type: d.type,
        a: { time: d.a.time, price: d.a.price },
        b: d.b ? { time: d.b.time, price: d.b.price } : null,
      }),
    onSuccess: ({ drawing }, d) => {
      // Capture the temp id first: d is the same object as the
      // local drawing, so assigning local.id rewrites d.id too
      // and every temp-id comparison after it would miss.
      const tempId = d.id;
      // The create op was recorded at draw time under tempId;
      // save success only resolves its identity to the server
      // id, in place, so undo order stays draw order even
      // when saves land out of order (Dec 21 two-ray bug).
      const resolved = resolveTempIdentity(
        undoStackRef.current,
        redoStackRef.current,
        tempId,
        drawing.id,
      );
      undoStackRef.current = resolved.undoStack;
      redoStackRef.current = resolved.redoStack;
      if (cancelledTempRef.current.delete(tempId)) {
        // Cancelled while saving: remove the server row too.
        S.drawings = removeOneDrawing(S.drawings, tempId);
        deleteMut.mutate(drawing.id);
        syncCount();
        draw();
        return;
      }
      const local = S.drawings.find((x) => x.id === tempId);
      if (local) local.id = drawing.id;
      // Anchor dragged while the save was in flight: the
      // server row carries the drawn anchors, local carries
      // the moved ones (move op already recorded under the
      // temp id, remapped above). Persist the move now or a
      // reload silently un-moves the ray.
      if (
        local &&
        (local.a.time !== drawing.aTime ||
          local.a.price !== drawing.aPrice ||
          (local.b?.time ?? null) !== drawing.bTime ||
          (local.b?.price ?? null) !== drawing.bPrice)
      )
        updateMut.mutate({ ...local });
      // Dirty until a listDrawings row confirms it, so a
      // stale cached snapshot cannot drop the new drawing
      // on the next chart refetch (drawmerge.ts).
      S.dirtyDrawings.set(drawing.id, symbol);
      if (S.selectedId === tempId) S.selectedId = drawing.id;
      // Drawn exit candidate / confirmed exit ray: temp id
      // becomes the server id wherever it was recorded.
      if (S.exitPick?.candidateId === tempId) S.exitPick.candidateId = drawing.id;
      setExitPick((prev) =>
        prev && prev.candidateId === tempId
          ? { ...prev, candidateId: drawing.id }
          : prev,
      );
      setSuExitLine((prev) => (prev === String(tempId) ? String(drawing.id) : prev));
      syncCount();
      invalidateDrawings();
      draw();
    },
    onError: (e, d) => {
      // Save failed: the ray is gone, its draw-time create op
      // (and any in-flight anchor move) leaves the undo stack
      // so undo cannot target a ghost.
      undoStackRef.current = dropDrawingOps(undoStackRef.current, d.id);
      syncUndoCounts();
      S.drawings = removeOneDrawing(S.drawings, d.id);
      if (S.selectedId === d.id) selectDrawingIndex(null);
      const pick = exitPickRef.current;
      if (pick && pick.candidateId === d.id) {
        // Drawn exit ray failed to save: clear candidate and
        // re-arm the tool so it can be redrawn in place.
        if (S.exitPick) S.exitPick.candidateId = null;
        setExitPick({ ...pick, candidateId: null });
        startDrawAim(pick.kind === "draw_t" ? "t" : "h");
      }
      setSuExitLine((prev) => (prev === String(d.id) ? "" : prev));
      syncCount();
      setNotice(`Couldn't save drawing. ${e instanceof Error ? e.message : ""}`);
      draw();
    },
  });
  const updateMut = useMutation({
    mutationFn: (d: LocalDrawing) =>
      api.updateDrawing({
        id: d.id,
        a: { time: d.a.time, price: d.a.price },
        b: d.b ? { time: d.b.time, price: d.b.price } : null,
      }),
    // Dirty from drag end until a server row confirms the
    // new anchors: enabling Trends refetches the chart and
    // re-merges drawings, and a stale cached snapshot must
    // not undo the edit (drawmerge.ts, Tony Dec 21 2026).
    onMutate: (d) => {
      S.dirtyDrawings.set(d.id, symbol);
    },
    // Drag end: refetch so a drawing pushed by Muse/another
    // client mid-drag (merge skipped while S.drag) lands now.
    onSuccess: invalidateDrawings,
    onError: (e, d) => {
      // Save failed: server truth wins again, revert is
      // honest and the notice says why.
      S.dirtyDrawings.delete(d.id);
      setNotice(`Couldn't save moved anchor. ${e instanceof Error ? e.message : ""}`);
      invalidateDrawings();
    },
  });
  const deleteMut = useMutation({
    mutationFn: (id: number) => api.deleteDrawing({ id }),
    // A deleted drawing must not resurrect via the dirty
    // guard when its server row disappears.
    onMutate: (id) => {
      S.dirtyDrawings.delete(id);
    },
    onSuccess: invalidateDrawings,
    onError: (e) => {
      setNotice(`Couldn't delete drawing. ${e instanceof Error ? e.message : ""}`);
      invalidateDrawings();
    },
  });
  const clearMut = useMutation({
    mutationFn: () => api.clearDrawings({ symbol }),
    onMutate: () => {
      for (const [id, sym] of S.dirtyDrawings)
        if (sym === symbol) S.dirtyDrawings.delete(id);
    },
    onSuccess: invalidateDrawings,
    onError: (e) => {
      setNotice(`Couldn't remove drawings. ${e instanceof Error ? e.message : ""}`);
      invalidateDrawings();
    },
  });

  const saveSetupMut = useMutation({
    // Status is derived server-side from entryPrice; not sent.
    mutationFn: ({ status: _derived, createdAt: _created, ...su }: Omit<Setup, "id" | "symbol">) =>
      api.saveSetup({ symbol, ...su }),
    onSuccess: ({ setup }) => {
      const i = S.setups.findIndex((x) => x.drawingId === setup.drawingId);
      if (i >= 0) S.setups[i] = setup;
      else S.setups.push(setup);
      queryClient.invalidateQueries({ queryKey: ["setups", symbol] });
      draw();
    },
    onError: (e) => {
      setSuError(
        `Couldn't save setup. ${e instanceof Error ? e.message : ""}`,
      );
      setNotice(
        `Couldn't save setup. ${e instanceof Error ? e.message : ""}`,
      );
    },
  });

  function syncCount() {
    setDrawingCount(S.drawings.length);
  }

  // Core chartBaseline(): one-finger scroll, wheel custom;
  // pan and vertical touch drag off while drawing aim or a
  // TP/SL pick owns the touch (drag moves the cursor, never
  // scrolls). Library pinch is off always: our pointer pinch
  // (onPointerDown/Move) tracks finger distance 1:1 like TV,
  // the library's barely moves; pinch zooms while aiming.
  function applyBaseline() {
    const scroll = !S.drawAim && !S.pricePick;
    debugLog(
      "baseline",
      `aim=${S.drawAim ? `${S.drawAim.kind}${S.drawAim.stage}` : "-"} pick=${S.pricePick ? S.pricePick.field : "-"} scroll=${scroll ? 1 : 0} axis=${!S.pricePick ? 1 : 0}`,
    );
    S.chart?.applyOptions({
      handleScroll: {
        mouseWheel: false,
        pressedMouseMove: scroll,
        horzTouchDrag: scroll,
        vertTouchDrag: scroll,
      },
      handleScale: {
        mouseWheel: false,
        pinch: false,
        // Axis drag rescales price under a TP/SL drag; off
        // while picking, back on after.
        axisPressedMouseMove: !S.pricePick,
        axisDoubleClickReset: true,
      },
    });
  }

  // ---- drawing aim (drawaim.ts) ----
  // Tool buttons arm/disarm aiming. Mobile arming seeds the
  // aim cursor in the pane center; desktop arming leaves it
  // null until hover (cursor is the anchor, Tony Dec 21).
  // Either touches NO normal-cursor
  // or pick state: a sticky cursor up before arming is
  // preserved untouched and returns when drawing ends, and
  // the TP/SL pick machine never sees an aim gesture.
  function toggleTool(kind: DrawKind) {
    setMenu(null);
    setIndsOpen(false);
    setTfMenuOpen(false);
    setNotice("");
    if (mode === kind) endDrawAim();
    else startDrawAim(kind);
  }

  function startDrawAim(kind: DrawKind) {
    S.drawAim = { kind, stage: 1, cursor: null, first: null };
    S.drawG = { k: "idle" };
    // No finger is on the chart while tapping the tool
    // button; dropping tracked touches keeps a stale id from
    // reading as a pinch partner on the first aim touch
    // (same guard as startPricePick, own state only).
    pointersRef.current.clear();
    pinchRef.current = null;
    S.pinching = false;
    clearLongPress();
    seedAimCursor();
    setPending(false);
    setAimDragging(false);
    setModeState(kind);
    applyBaseline();
    debugLog("draw-aim-start", `kind=${kind}`);
    draw();
  }

  // End aiming (confirmed, X, tool toggle, Escape, symbol/TF
  // change): clears ONLY aim state and restores the scroll
  // baseline. Idempotent; safe to call when not aiming.
  function endDrawAim() {
    if (!S.drawAim && S.drawG.k === "idle") return;
    debugLog(
      "draw-aim-end",
      `kind=${S.drawAim?.kind ?? "-"} stage=${S.drawAim?.stage ?? "-"}`,
    );
    S.drawAim = null;
    S.drawG = { k: "idle" };
    setPending(false);
    setAimDragging(false);
    setModeState(null);
    applyBaseline();
    draw();
  }

  // Mobile: seed (or reseed for trend anchor 2) the aim
  // cursor in the pane center, snapped exactly like a drag
  // move would leave it there, so an immediate tap confirms
  // the same anchor the cursor shows. Desktop: no seed, the
  // cursor stays null until hover places it at the pointer.
  // No data yet (still loading): cursor stays null and the
  // dataset effect seeds it when bars land (mobile); taps /
  // clicks before then confirm nothing.
  function seedAimCursor() {
    const aim = S.drawAim;
    const chartEl = chartElRef.current;
    if (!aim) return;
    if (!isMobileRef.current) {
      aim.cursor = null;
      return;
    }
    if (!chartEl || S.data.length === 0) return;
    const paneW = Math.max(0, chartEl.clientWidth - S.axisW);
    const paneH = Math.max(0, chartEl.clientHeight - paneTimeH());
    aim.cursor = aimSnapAt(paneW / 2, paneH / 2, isMobileRef.current);
  }

  // Aim snap geometry: chart coords clamped to the pane
  // (price axis + time axis excluded), raw price, horizontal
  // snap to the nearest bar-slot center (future slots
  // included, Dec 23 2026), price snap to that candle's
  // OHLC+M within 24px touch / 14px mouse unless Shift/Ctrl
  // frees it; a future slot has no candle, so no price snap
  // and the OHLC readout blanks. Deliberately its own writer
  // (not pick's snapAt): the only state it touches is the
  // aim cursor it returns plus the OHLC readout.
  function aimSnapAt(x: number, y: number, touch: boolean): AimCursor | null {
    const candles = S.series;
    const chartEl = chartElRef.current;
    if (!candles || !chartEl || S.data.length === 0) return null;
    const pt = clampToPaneCoords(
      x,
      y,
      Math.max(0, chartEl.clientWidth - S.axisW),
      Math.max(0, chartEl.clientHeight - paneTimeH()),
    );
    const fractional = fractionalLogicalAt(pt.x);
    if (fractional === null) return null;
    const idx = snapBarIdx(fractional, S.data.length);
    const raw = candles.coordinateToPrice(pt.y) as number | null;
    const r = S.data[idx];
    if (raw === null || !(raw > 0)) return null;
    const levels = (
      r
        ? ([
            ["O", r.open],
            ["H", r.high],
            ["L", r.low],
            ["C", r.close],
            ["M", (r.open + r.close) / 2],
          ] as [string, number][])
        : []
    ).flatMap(([label, price]) => {
      const ly = candles.priceToCoordinate(price);
      return ly === null ? [] : [{ label, price, y: ly }];
    });
    const snap = snapLevel(levels, pt.y, touch ? 24 : 14, S.ctrl || S.shift);
    showOhlc(r ?? null);
    return {
      idx,
      logical: idx,
      time: epochAtBarIdx(S.dataEpochs, idx, TF_SECS[S.tf]),
      price: raw,
      snapLabel: snap.snapLabel,
      snapPrice: snap.snapPrice,
    };
  }

  // Desktop cursor-is-anchor: aim cursor at the pointer,
  // snapped like any aim move; null outside the pane (price /
  // time axis, off-chart) so no anchor paints there.
  function aimCursorAtEvent(e: PointerEvent): AimCursor | null {
    const chartEl = chartElRef.current;
    if (!chartEl) return null;
    const rect = chartEl.getBoundingClientRect();
    const x = e.clientX - rect.left;
    const y = e.clientY - rect.top;
    if (
      x < 0 ||
      y < 0 ||
      x > chartEl.clientWidth - S.axisW ||
      y > chartEl.clientHeight - paneTimeH()
    )
      return null;
    return aimSnapAt(x, y, e.pointerType === "touch");
  }

  // Confirmed an anchor at the aim cursor (mobile still tap,
  // desktop click release). Trend anchor 1 stores and
  // reseeds (mobile center / desktop hover) for anchor 2; the
  // final anchor creates the drawing (temp id, server save
  // via createMut, exit candidate recorded when this aim is
  // an exit-ray Draw) and ends aiming.
  function confirmAimAnchor() {
    const aim = S.drawAim;
    if (!aim || !aim.cursor) return;
    const anchor = aimAnchorOf(aim.cursor);
    setNotice("");
    debugLog(
      "draw-aim-confirm",
      `kind=${aim.kind} stage=${aim.stage} idx=${anchor.idx} px=${fmtDebugNum(anchor.price)}`,
    );
    if (aimNextStage(aim.kind, aim.stage) === "second") {
      aim.first = anchor;
      aim.stage = 2;
      aim.cursor = null;
      seedAimCursor();
      setPending(true);
      draw();
      return;
    }
    const tempId = nextTempDrawingId(Date.now(), lastTempIdRef.current);
    lastTempIdRef.current = tempId;
    const d: LocalDrawing =
      aim.kind === "h"
        ? { id: tempId, type: "h", a: anchor }
        : { id: tempId, type: "t", a: aim.first ?? anchor, b: anchor };
    S.drawings.push(d);
    selectDrawingIndex(S.drawings.length - 1);
    // Record the create NOW, in draw order, under the temp
    // id (exit candidate included; discarding it on X drops
    // the op in cancelExitPick). Recording on save success
    // made undo pop the oldest ray when the newest save was
    // still in flight (Dec 21). Success remaps temp->server.
    recordUndo({ kind: "create", drawing: cloneDrawing(d) });
    syncCount();
    if (S.exitPick) {
      S.candidateIdx = S.drawings.length - 1;
      S.exitPick.candidateId = d.id;
      setExitPick((prev) => (prev ? { ...prev, candidateId: d.id } : prev));
    }
    endDrawAim();
    createMut.mutate(d);
    draw();
  }

  // Aim gesture handlers: routed FIRST from the generic
  // pointer handlers while aiming and return, so glide /
  // inspect / anchor-drag / tap-select never run mid-aim.
  function drawDown(e: PointerEvent) {
    const touch = e.pointerType === "touch";
    S.touchCrosshairGuard = touch;
    S.ctrl = e.ctrlKey;
    S.shift = e.shiftKey;
    S.lastClient = { x: e.clientX, y: e.clientY };
    if (touch) {
      pointersRef.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
      S.touchActive = true;
      lastTouchAtRef.current = Date.now();
    }
    const t = drawDownTransition(S.drawG, {
      id: e.pointerId,
      touch,
      button: e.button,
      x: e.clientX,
      y: e.clientY,
      pointers: pointersRef.current.size,
      desktop: !isMobileRef.current,
    });
    S.drawG = t.g;
    setAimDragging(t.g.k === "drag" || t.g.k === "pinch" || t.g.k === "desktop");
    if (t.effect === "ignore") {
      debugLog("draw-down-ignore", debugEventDetail(e));
      return;
    }
    // The aim owns the chart: capture + full lock +
    // preventDefault/stopPropagation, so neither the library
    // nor compat mouse events compete with the gesture.
    e.preventDefault();
    e.stopPropagation();
    S.chart?.applyOptions({ handleScroll: false, handleScale: false });
    try {
      chartWrapRef.current?.setPointerCapture(e.pointerId);
    } catch {
      /* capture is best-effort */
    }
    if (t.effect === "pinch") {
      S.pinching = true;
      beginPinch();
    }
    if (t.effect === "place" && S.drawAim) {
      // Desktop click places the anchor at the pointer; hold
      // + move drags it, release confirms (drawUp).
      S.drawAim.cursor = aimCursorAtEvent(e);
    }
    // Mobile "pending": down alone never moves the centered
    // cursor and never confirms; release decides tap vs drag.
    debugLog("draw-down", `${debugEventDetail(e)} effect=${t.effect}`);
    draw();
  }
  function drawMove(e: PointerEvent) {
    const touch = e.pointerType === "touch";
    if (!touch) S.touchCrosshairGuard = false;
    S.ctrl = e.ctrlKey;
    S.shift = e.shiftKey;
    S.lastClient = { x: e.clientX, y: e.clientY };
    if (touch && pointersRef.current.has(e.pointerId))
      pointersRef.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
    const aim = S.drawAim;
    const t = drawMoveTransition(S.drawG, {
      id: e.pointerId,
      touch,
      x: e.clientX,
      y: e.clientY,
      startPrice: aim?.cursor?.price ?? 0,
      startLogical: aim?.cursor?.logical ?? 0,
      desktop: !isMobileRef.current,
    });
    S.drawG = t.g;
    setAimDragging(t.g.k === "drag" || t.g.k === "pinch" || t.g.k === "desktop");
    if (t.effect === "ignore") {
      debugLog("draw-move-ignore", debugEventDetail(e));
      return;
    }
    if (t.effect === "pinch") {
      pinchMove(e);
      debugLog("draw-move-pinch", debugEventDetail(e));
      return;
    }
    if (t.effect === "absolute") {
      // Desktop hover / held drag: cursor follows the pointer
      // absolute (null off-pane). No preventDefault on hover.
      if (aim) aim.cursor = aimCursorAtEvent(e);
      if (t.g.k === "desktop") e.preventDefault();
      scheduleDraw();
      return;
    }
    e.preventDefault();
    // Mobile relative drag only: data-space origin re-projected
    // every move + pointer delta, so refetch autoscale /
    // resize cannot jump it and the cursor never jumps to
    // the finger. Raw (unsnapped) start price: no dead zone
    // then hop off the snapped level.
    if (t.g.k === "drag" && aim && S.series) {
      const sx = xAtFractionalLogical(t.g.startLogical);
      const sy = S.series.priceToCoordinate(t.g.startPrice);
      if (sx !== null && sy !== null) {
        const hit = aimSnapAt(
          sx + (e.clientX - t.g.ox),
          sy + (e.clientY - t.g.oy),
          touch,
        );
        if (hit) aim.cursor = hit;
      }
    }
    debugLog("draw-move", `${debugEventDetail(e)} effect=${t.effect}`);
    scheduleDraw();
  }
  function drawUp(e: PointerEvent) {
    const touch = e.pointerType === "touch";
    if (touch) {
      pointersRef.current.delete(e.pointerId);
      lastTouchAtRef.current = Date.now();
      S.touchCrosshairGuard = true;
      if (pointersRef.current.size === 0) {
        S.touchActive = false;
        S.chart?.clearCrosshairPosition();
      }
    }
    const t = drawUpTransition(S.drawG, {
      id: e.pointerId,
      type: e.type === "pointercancel" ? "pointercancel" : "pointerup",
      pointersLeft: pointersRef.current.size,
    });
    S.drawG = t.g;
    setAimDragging(t.g.k === "drag" || t.g.k === "pinch" || t.g.k === "desktop");
    debugLog(`draw-${e.type}`, `${debugEventDetail(e)} effect=${t.effect}`);
    if (t.effect === "pinch-end") {
      pinchRef.current = null;
      S.pinching = false;
      applyBaseline();
    } else if (t.effect === "confirm") {
      // Mobile still tap / desktop click release: anchor at
      // the cursor. Confirming the final anchor ends aiming
      // (baseline restored there); trend anchor 1 reseeds
      // (mobile center / desktop hover) and keeps the lock.
      confirmAimAnchor();
      if (S.drawAim) applyBaseline();
    } else if (t.effect === "keep" || t.effect === "noop") {
      // Drag release leaves the cursor standing; cancel
      // confirms nothing. Baseline keeps scroll off while
      // the aim is still up.
      applyBaseline();
    }
    draw();
  }

  // ---- core overlay port (drawMids) ----
  // Batch 2 coalesce: draw() schedules, paint() paints, one
  // paint per frame max. The ~40 call sites (tick, range,
  // crosshair, pointer, push) collapse into a single paint
  // with the latest state instead of stacking full redraws.
  function draw() {
    if (S.raf) return;
    S.raf = requestAnimationFrame(() => {
      S.raf = 0;
      paint();
    });
  }
  function paint() {
    const chart = S.chart;
    const candles = S.series;
    const chartEl = chartElRef.current;
    const overlay = overlayRef.current;
    const fvgCanvas = fvgCanvasRef.current;
    if (!chart || !candles || !chartEl || !overlay || !fvgCanvas) return;
    const data = S.data;
    const ds = S.dataset;
    const theme = S.theme;
    const t = S.toggles;
    const w = chartEl.clientWidth;
    const h = chartEl.clientHeight;
    if (w === 0 || h === 0) return;
    let axisW = 84;
    try {
      axisW = chart.priceScale("right").width() || 84;
    } catch {
      axisW = 84;
    }
    S.axisW = axisW;
    // RSI pane axis matches the main price axis width so the
    // two panes' bar slots align exactly (backlog R2).
    if (S.rsiChart && S.rsiAxisW !== axisW) {
      S.rsiAxisW = axisW;
      S.rsiChart.applyOptions({
        rightPriceScale: { minimumWidth: axisW },
      });
    }
    const dpr = window.devicePixelRatio || 1;
    for (const cv of [overlay, fvgCanvas]) {
      const cw = Math.round(w * dpr);
      const chh = Math.round(h * dpr);
      if (cv.width !== cw || cv.height !== chh) {
        cv.width = cw;
        cv.height = chh;
      }
    }
    const ctx = overlay.getContext("2d");
    const fctx = fvgCanvas.getContext("2d");
    if (!ctx || !fctx) return;
    // Theme strings once per paint, not per item (batch 3).
    const C = {
      bg: hex(theme, "background"),
      border: hex(theme, "border"),
      fvgBull: rgba(theme, "fvg_bull_live"),
      fvgBullMit: rgba(theme, "fvg_bull_mitigated"),
      fvgBear: rgba(theme, "fvg_bear_live"),
      fvgBearMit: rgba(theme, "fvg_bear_mitigated"),
      brokenBull: rgba(theme, "line_broken_bull"),
      brokenBear: rgba(theme, "line_broken_bear"),
      openBull: rgba(theme, "open_bull"),
      openBear: rgba(theme, "open_bear"),
      midBull: hex(theme, "midpoint_bull"),
      midBear: hex(theme, "midpoint_bear"),
      // The current-price label's own backgrounds (series
      // up/downColor): our two-line price+countdown box and
      // the SL axis label copy them.
      candleBull: hex(theme, "candle_bull"),
      candleBear: hex(theme, "candle_bear"),
      // Exit line (Tony Dec 20 2026: yellow barely visible,
      // then longer dashes still muddy over the duplicate
      // computed/hand line): theme setup_exit gunmetal #7d8797
      // (Tony Dec 21 2026 pick over gold/silver),
      // painted solid 2.5px, no dark casing/halo (Tony Dec 21
      // 2026: "remove the black outline on the line"), with
      // the duplicate suppressed (above); live setup line
      // alpha 0.65.
      setupExit: hex(theme, "setup_exit"),
      setupLiveLine: rgba(theme, "setup_live_line"),
    };
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    fctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    fctx.clearRect(0, 0, w, h);
    fctx.fillStyle = C.bg;
    fctx.fillRect(0, 0, w, h);
    if (!ds || data.length === 0) {
      if (lastPriceLabelRef.current)
        lastPriceLabelRef.current.style.display = "none";
      paintRsiReadout(false);
      return;
    }
    // Pane clip (Tony Dec 19 2026, core drawMids): chart content
    // never paints over the price axis or the time-axis footer.
    // Scrolling left pushes anchors past the pane's right edge,
    // logicalToCoordinate still returns coordinates there, and
    // the full-width overlay used to draw midpoint dots, hand
    // drawings, trends, opens, and setup lines over the axis.
    // Only axis labels restore/unclip to draw in their axis,
    // then re-clip.
    const paneW = Math.max(0, w - axisW);
    let timeH = 0;
    try {
      timeH = chart.timeScale().height() || 0;
    } catch {
      timeH = 0;
    }
    const paneH = Math.max(0, h - timeH);
    const clipPane = () => {
      ctx.save();
      ctx.beginPath();
      ctx.rect(0, 0, paneW, paneH);
      ctx.clip();
    };
    clipPane();
    // Axis labels collect here and paint stacked after the
    // cursor section (axislabels.ts): cursor/snap, the
    // off-pane fallbacks, and the two-line current-price
    // label may never overlap each other or a library label.
    // Horizontal-ray, entry, and TP/SL labels are library
    // price lines (libLabels, synced at the same point): the
    // design is the current-price label's own, and the
    // library aligns them among themselves; our stacked
    // labels slot around their aligned boxes.
    const libLabels: {
      key: string;
      price: number;
      y: number;
      bg: string;
      fg: string;
    }[] = [];
    const axisLabels: {
      price: number;
      y: number;
      height: number;
      bg: string;
      fg: string;
      text: string;
      bold: boolean;
      // Starting font size; paint shrinks to fit the axis.
      // Default bold 11, plain 12 (cursor/snap, fallbacks).
      fontSize?: number;
      // Second line under the price (current-price label's
      // candle-close countdown). dom labels position the DOM
      // box instead of painting on the overlay canvas, so the
      // countdown text updates on its own clock.
      subtext?: string;
      dom?: boolean;
    }[] = [];
    // Sticky cursor derives from its time+price anchor each draw,
    // so scroll/pinch/zoom/TF keep it on its candle (core drawMids).
    // Inspecting derives too: the anchor is rewritten from the
    // finger on every move, so derivation equals the finger
    // point then, and a refetch autoscale/resize between moves
    // keeps the cursor on its price instead of pixel-frozen
    // over rescaled candles. During TP/SL pick this derivation
    // is OFF: the pick branch below renders S.sticky directly,
    // never through the inspecting/mouseCursor gating.
    if (S.sticky && !S.pricePick && !S.drawAim && !S.drag && !S.mouseCursor) {
      // Snapped bar center (Dec 23 2026): sticky.logical is
      // the integer bar slot (future slots included), so x
      // is that slot's center through scroll/pinch/zoom.
      S.cursorX = xAtFractionalLogical(S.sticky.logical);
      S.cursorY = candles.priceToCoordinate(S.sticky.price);
      S.hoverIdx = S.sticky.idx;
      S.snapLabel = S.sticky.snapLabel;
      S.snapPrice = S.sticky.snapPrice;
    }

    const spacing = () => {
      if (data.length < 2) return 10;
      const a = chart.timeScale().logicalToCoordinate((data.length - 1) as Logical);
      const b = chart.timeScale().logicalToCoordinate((data.length - 2) as Logical);
      return a !== null && b !== null ? Math.abs(a - b) : 10;
    };
    const sp = spacing();

    // Pick exit ray / TP/SL price: purposely limited chart
    // (core drawMids) — FVG, computed trends, opens, midpoints,
    // setup overlay hide; only candles + hand rays remain.
    const pick = S.exitPick;
    const pp = S.pricePick;
    const limited = pick !== null || pp !== null;
    // FVG behind candles, clipped at price axis
    if (!limited) {
    fctx.save();
    fctx.beginPath();
    fctx.rect(0, 0, paneW, paneH);
    fctx.clip();
    for (let fi = 0; fi < ds.fvg.length; fi++) {
      const b = ds.fvg[fi];
      const idx = S.fvgIdx[fi];
      if (!b || !idx) continue;
      if (b.mitigated ? !t.fvgInvalidated : !t.fvg) continue;
      if (idx.start < 0 || idx.end < 0) continue;
      const x1 = chart.timeScale().logicalToCoordinate(idx.start as Logical);
      const x2 = chart.timeScale().logicalToCoordinate(idx.end as Logical);
      if (x1 === null || x2 === null) continue;
      const y1 = candles.priceToCoordinate(b.hi);
      const y2 = candles.priceToCoordinate(b.lo);
      if (y1 === null || y2 === null) continue;
      fctx.fillStyle = b.bull
        ? b.mitigated
          ? C.fvgBullMit
          : C.fvgBull
        : b.mitigated
          ? C.fvgBearMit
          : C.fvgBear;
      // Unmitigated FVG projects to the price axis (Dec 23
      // 2026 future projection, like the rays/trends): its
      // box end is the live bar, and scrolling right keeps
      // the zone in view so a trend/price meeting it dates
      // off the axis. Mitigated boxes keep their fixed end.
      const boxRight = b.mitigated ? x2 + sp : paneW;
      fctx.fillRect(x1, y1, Math.max(boxRight - x1, 2), y2 - y1);
    }
    fctx.restore();
    }

    // Painted exit geometry, resolved before computed trends
    // paint (Tony Dec 20 2026): a coincident computed
    // candidate under a painted exit line or price is
    // suppressed below. Hand drawings are never suppressed
    // (Tony Dec 21 2026: enabling Trends must not undo a hand
    // trend that overlaps an exit/computed line).
    const imported = limited
      ? []
      : overlaySetupsForTicker(S.tptSetups, S.symbol);
    const paintedExitLines: TptOverlayLine[] = [];
    const paintedExitPrices: number[] = [];
    if (!limited) {
      for (const row of imported) {
        const ov = row.overlay;
        if (ov.state === "live" && !t.positions) continue;
        if (ov.exitLine) paintedExitLines.push(ov.exitLine);
        else if (ov.exitPrice) paintedExitPrices.push(ov.exitPrice);
      }
      const drawingByIdEarly = new Map(S.drawings.map((x) => [x.id, x]));
      for (const su of S.setups) {
        const suDrawing = drawingByIdEarly.get(su.drawingId);
        if (!suDrawing) continue;
        if (
          isDuplicateLocalSetup(
            {
              ...su,
              drawingPrice:
                suDrawing.type === "h" ? suDrawing.a.price : null,
            },
            imported,
          )
        )
          continue;
        if (su.status === "live" && !t.positions) continue;
        const exitD = su.exitDrawingId
          ? drawingByIdEarly.get(su.exitDrawingId)
          : undefined;
        if (exitD) {
          if (exitD.type === "t" && exitD.b) {
            paintedExitLines.push({
              a: { time: exitD.a.time, price: exitD.a.price },
              b: { time: exitD.b.time, price: exitD.b.price },
            });
          } else {
            paintedExitPrices.push(exitD.a.price);
          }
        } else if (su.exitPrice) {
          paintedExitPrices.push(su.exitPrice);
        }
      }
    }

    // Computed trend candidates
    for (let li = 0; li < (limited ? 0 : ds.lines.length); li++) {
      const L = ds.lines[li];
      const idx = S.trendIdx[li];
      if (!L || !idx) continue;
      if (L.broken ? !t.brokenTrends : L.invalidated ? !t.invalidatedTrends : !t.activeTrends)
        continue;
      if (idx.x1 < 0 || idx.x2 < 0) continue;
      // Same line as a painted exit: the exit line carries it.
      if (
        paintedExitLines.some((exitLine) =>
          computedLineCoincidesWithExit(
            { x1: idx.x1, y1: L.y1, x2: idx.x2, y2: L.y2 },
            exitLine,
            S.dataEpochs,
            S.tf,
          ),
        )
      )
        continue;
      const x1 = chart.timeScale().logicalToCoordinate(idx.x1 as Logical);
      const x2 = chart.timeScale().logicalToCoordinate(idx.x2 as Logical);
      if (x1 === null || x2 === null) continue;
      const y1 = candles.priceToCoordinate(L.y1);
      const y2 = candles.priceToCoordinate(L.y2);
      if (y1 === null || y2 === null) continue;
      ctx.strokeStyle = L.broken
        ? L.kind === "high"
          ? C.brokenBull
          : C.brokenBear
        : L.invalidated
          ? ds.color.replace("0.9", "0.35")
          : ds.color;
      ctx.setLineDash(L.invalidated ? [6, 5] : []);
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.moveTo(x1, y1);
      const rightEdge = L.broken || L.invalidated ? x2 : w - axisW;
      const barsBeyond = sp ? (rightEdge - x2) / sp : 0;
      const yEdge = candles.priceToCoordinate(L.y2 * Math.exp(L.slope * barsBeyond));
      ctx.lineTo(rightEdge, yEdge === null ? y2 : yEdge);
      ctx.stroke();
    }
    ctx.setLineDash([]);

    // Defended opens
    if (t.opens && !limited) {
      for (let oi = 0; oi < ds.opens.length; oi++) {
        const o = ds.opens[oi];
        if (!o) continue;
        const idx = S.openIdx[oi] ?? -1;
        if (idx < 0) continue;
        const x1 = chart.timeScale().logicalToCoordinate(idx as Logical);
        const y = candles.priceToCoordinate(o.price);
        if (x1 === null || y === null) continue;
        ctx.strokeStyle = o.bull ? C.openBull : C.openBear;
        ctx.lineWidth = 4;
        ctx.beginPath();
        ctx.moveTo(x1 - sp * 0.395, y);
        ctx.lineTo(x1 + sp * 0.395, y);
        ctx.stroke();
      }
    }

    // Hand drawings
    const suByDrawing = new Map(S.setups.map((x) => [x.drawingId, x]));
    // Selection/candidate are index identity: id equality
    // alone lights the newest duplicate-id drawing's anchors
    // even when the older one was clicked (Tony Dec 21 2026:
    // click trend, horizontal anchors stayed).
    const selectedIdx = resolveDrawingIndex(
      S.drawings,
      S.selectedId,
      S.selectedIdx,
    );
    const candidateIdx = resolveDrawingIndex(
      S.drawings,
      pick?.candidateId ?? null,
      S.candidateIdx,
    );
    for (let di = 0; di < S.drawings.length; di++) {
      const d = S.drawings[di]!;
      const selected = di === selectedIdx;
      const suForLine = suByDrawing.get(d.id);
      // Hand drawings always paint, even coincident with a
      // painted exit or computed trend. Suppression is only
      // for computed candidates (above).
      // Pick mode (core): eligible rays glow amber, setup ray
      // mutes (not pickable), candidate/hover brighter, other
      // rays dim while drawing a fresh exit ray.
      const isCand = di === candidateIdx;
      const isSetupLine = pick?.setupId === d.id;
      const eligible = pick?.kind === "existing" && !isSetupLine;
      ctx.shadowColor = isCand || eligible ? "rgba(255,183,77,0.8)" : "transparent";
      ctx.shadowBlur = isCand ? 10 : eligible ? (S.pickHoverId === d.id ? 10 : 6) : 0;
      ctx.strokeStyle = pp
        ? d.id === pp.setupId
          ? "rgba(209,212,220,0.55)"
          : "rgba(255,255,255,0.18)"
        : pick
          ? isCand
            ? "#ffb74d"
            : isSetupLine
              ? "rgba(209,212,220,0.35)"
              : eligible
                ? S.pickHoverId === d.id
                  ? "#ffb74d"
                  : "rgba(255,183,77,0.85)"
                : "rgba(255,255,255,0.35)"
          : suForLine && suForLine.status === "live" && t.positions
              ? C.setupLiveLine // muted but readable: line that put us in
              : "#ffffff"; // diagram color: white (blue is the aim cursor)
      ctx.lineWidth = isCand
        ? 3
        : eligible
          ? S.pickHoverId === d.id
            ? 3
            : 2.5
          : selected && !limited
            ? 2
            : 1.5;
      ctx.setLineDash([]);
      ctx.beginPath();
      if (d.type === "h") {
        const y = candles.priceToCoordinate(d.a.price);
        if (y !== null) {
          const x = chart.timeScale().logicalToCoordinate(d.a.idx as Logical);
          ctx.moveTo(x === null ? 0 : x, y);
          ctx.lineTo(w - axisW, y);
        }
      } else if (d.b) {
        const x1 = chart.timeScale().logicalToCoordinate(d.a.idx as Logical);
        const y1 = candles.priceToCoordinate(d.a.price);
        const x2 = chart.timeScale().logicalToCoordinate(d.b.idx as Logical);
        const y2 = candles.priceToCoordinate(d.b.price);
        if (x1 !== null && y1 !== null && x2 !== null && y2 !== null) {
          ctx.moveTo(x1, y1);
          const rx = w - axisW;
          const slope =
            (Math.log(d.b.price) - Math.log(d.a.price)) / (d.b.idx - d.a.idx || 1);
          const bars = (rx - x2) / Math.max(1, sp);
          const yEdge = candles.priceToCoordinate(d.b.price * Math.exp(slope * bars));
          ctx.lineTo(rx, yEdge === null ? y2 : yEdge);
        }
      }
      ctx.stroke();
      ctx.shadowBlur = 0;
      ctx.shadowColor = "transparent";
      // Horizontal Ray price label (Tony Dec 20 2026): every
      // horizontal ray carries its price on the axis, in the
      // ray's own diagram color, white background black text,
      // as a library price line so the label design is the
      // current-price label's own (Tony: "The padding or
      // margin is off and shading extends further. Reuse
      // library objects when possible"; the hand-painted
      // copy filled the whole axis width). Blue briefly
      // replaced white here and on the ray stroke; Tony
      // reverted it same day ("I meant the cursor when
      // placing the drawings") - blue is the aim cursor.
      // Selection (blue anchor dots) and pick amber are states,
      // not the ray's color, so the label stays white while
      // selected. Trend rays get none, their price is not
      // constant. The library aligns it against the
      // last-price label; painted labels stack around it
      // (axislabels.ts). Off-pane rays show no label (the
      // line itself is not visible; TP/SL clamp instead
      // because a position price must stay readable). A live
      // setup whose entry price is this ray's price already
      // shows the blue entry label there, so no duplicate
      // white label stacks under it; with Positions off or
      // in pick mode the entry label is not shown and the
      // ray's own is.
      if (d.type === "h") {
        const y = candles.priceToCoordinate(d.a.price);
        const entryDup =
          !limited &&
          suForLine?.status === "live" &&
          t.positions &&
          suForLine.entryPrice === d.a.price;
        if (y !== null && y >= 0 && y <= paneH && !entryDup) {
          libLabels.push({
            key: `ray:${d.id}`,
            price: d.a.price,
            y,
            bg: "#ffffff",
            fg: "#000000",
          });
        }
      }
      if (isCand || (selected && !limited && !S.drawAim)) {
        for (const a of d.type === "h" || !d.b ? [d.a] : [d.a, d.b]) {
          const ax = chart.timeScale().logicalToCoordinate(a.idx as Logical);
          const ay = candles.priceToCoordinate(a.price);
          if (ax !== null && ay !== null) {
            // Solid dot, no inner color (Tony Dec 20 2026):
            // blue for a selected drawing, amber for the
            // exit-pick candidate. No ring, no dark center.
            // Radius 3, half the original 6 (Tony Dec 20
            // 2026: "make the anchor dot half as big").
            ctx.beginPath();
            ctx.arc(ax, ay, 3, 0, 7);
            ctx.fillStyle = isCand ? "#ffb74d" : "#2962ff";
            ctx.fill();
          }
        }
      }
    }

    // Setup overlay (core drawSetups): geometry derives from the
    // drawing itself, so reanchoring updates watching/live/exit.
    if (!limited) {
      const rx = w - axisW;
      const linePoints = (
        d: LocalDrawing,
        factor = 1,
      ): [number, number, number, number] | null => {
        if (d.type === "h" || !d.b) {
          const y = candles.priceToCoordinate(d.a.price * factor);
          if (y === null) return null;
          const x = chart.timeScale().logicalToCoordinate(d.a.idx as Logical);
          return [x === null ? 0 : x, y, rx, y];
        }
        const x1 = chart.timeScale().logicalToCoordinate(d.a.idx as Logical);
        const y1 = candles.priceToCoordinate(d.a.price * factor);
        const x2 = chart.timeScale().logicalToCoordinate(d.b.idx as Logical);
        const y2 = candles.priceToCoordinate(d.b.price * factor);
        if (x1 === null || y1 === null || x2 === null || y2 === null) return null;
        const slope =
          (Math.log(d.b.price) - Math.log(d.a.price)) / (d.b.idx - d.a.idx || 1);
        const yEdge = candles.priceToCoordinate(
          d.b.price * factor * Math.exp((slope * (rx - x2)) / Math.max(1, sp)),
        );
        return [x1, y1, rx, yEdge === null ? y2 : yEdge];
      };
      const badgeRects: { x: number; y: number; w: number }[] = [];
      // x is the point the pill's right edge sticks to
      // (Tony Dec 22 2026: the setup's initial anchor, not
      // the price axis); setupBadgeX clamps inside the plot,
      // pressing right toward the price axis when too few
      // bars sit left of the anchor, never overflowing it.
      const badge = (
        text: string,
        x: number,
        y: number,
        color: string,
        outline?: string,
      ) => {
        ctx.font = "bold 11px system-ui";
        const bw = ctx.measureText(text).width + 14;
        const bx = setupBadgeX(x, bw, rx);
        drawBadge(text, bx, y, bw, color, outline);
      };
      const drawBadge = (
        text: string,
        bx: number,
        y: number,
        bw: number,
        color: string,
        outline?: string,
      ) => {
        let by = Math.max(2, Math.min(y - 9, paneH - 20));
        // Stack badges that would overlap (WATCHING over EXIT).
        for (let guard = 0; guard < 6; guard++) {
          const hit = badgeRects.find(
            (r) => bx < r.x + r.w && bx + bw > r.x && by < r.y + 18 && by + 18 > r.y,
          );
          if (!hit) break;
          by = Math.max(2, hit.y - 20);
        }
        badgeRects.push({ x: bx, y: by, w: bw });
        ctx.fillStyle = color;
        ctx.beginPath();
        if (typeof ctx.roundRect === "function") ctx.roundRect(bx, by, bw, 18, 9);
        else ctx.rect(bx, by, bw, 18);
        ctx.fill();
        // Waiting pills carry direction in the fill and
        // matching outline (Tony Dec 22 2026 alternative):
        // red short, green long; the ray stays white, and
        // the text drops the long/short word.
        if (outline) {
          ctx.strokeStyle = outline;
          ctx.lineWidth = 2;
          ctx.stroke();
        }
        ctx.fillStyle = "#05070a";
        ctx.fillText(text, bx + 7, by + 13);
      };
      // Exit badge at the exit line's initial anchor (Tony
      // Dec 21 2026), centered on it; when the anchor is out
      // of view the badge clamps to the visible edge and its
      // y follows the line at the clamped center.
      const exitBadge = (
        text: string,
        pts: [number, number, number, number],
        color: string,
      ) => {
        ctx.font = "bold 11px system-ui";
        const bw = ctx.measureText(text).width + 14;
        const bx = Math.max(4, Math.min(pts[0] - bw / 2, rx - bw - 2));
        const cx = bx + bw / 2;
        const dx = pts[2] - pts[0];
        const y = dx ? pts[1] + ((cx - pts[0]) * (pts[3] - pts[1])) / dx : pts[1];
        drawBadge(text, bx, y, bw, color);
      };
      const drawingById = new Map(S.drawings.map((x) => [x.id, x]));
      // Exit line style (Tony Dec 20-21 2026): solid gunmetal,
      // no dashes and no dark casing/halo (Tony Dec 21 2026:
      // "remove the black outline on the line"). Dashes over
      // the duplicate computed/hand line read muddy even
      // lengthened; with computed duplicates suppressed, one
      // solid line is the distinct read: diagonal gunmetal =
      // exit, horizontal green/red = entry, dashed horizontal
      // = TP/SL, thin gray = computed trend, white = hand ray.
      const strokeExitLine = (
        x1: number,
        y1: number,
        x2: number,
        y2: number,
      ) => {
        ctx.strokeStyle = C.setupExit;
        ctx.lineWidth = 2.5;
        ctx.setLineDash([]);
        ctx.beginPath();
        ctx.moveTo(x1, y1);
        ctx.lineTo(x2, y2);
        ctx.stroke();
      };
      // Waiting ray (Tony Dec 22 2026): looks like a normal
      // horizontal ray, one thin white stroke at the hand
      // ray's own 1.5 width, no outline, shading, or glow
      // (the earlier 3px outer stroke read too thick);
      // direction lives in the Wait pill fill. The ray
      // starts at its anchor and extends right only, never
      // back to the left edge. Horizontal and trend alike;
      // local setups and the TPT overlay both paint here.
      const strokeWaitingRay = (
        x1: number,
        y1: number,
        x2: number,
        y2: number,
      ) => {
        ctx.setLineDash([]);
        ctx.strokeStyle = "#ffffff";
        ctx.lineWidth = 1.5;
        ctx.beginPath();
        ctx.moveTo(x1, y1);
        ctx.lineTo(x2, y2);
        ctx.stroke();
      };
      // Imported TPT setups for this ticker (ADR-0029,
      // resolved above for exit-duplicate suppression): the
      // setup file is truth, painted automatically from the
      // mirror geometry. A hand-saved exact copy of the same
      // setup (live or watching) is suppressed in the local
      // loop below.
      for (const su of S.setups) {
        const d = drawingById.get(su.drawingId);
        if (!d) continue;
        const live = su.status === "live";
        if (
          isDuplicateLocalSetup(
            { ...su, drawingPrice: d.type === "h" ? d.a.price : null },
            imported,
          )
        )
          continue;
        if (live && !t.positions) continue;
        const dirColor = su.direction === "long" ? "#00e676" : "#ff5252";
        const pts = linePoints(d);
        if (!pts) continue;
        const expired =
          !live && Date.now() > expiryMs(su.createdAt, su.maxWait, su.tf);
        if (!live) {
          // Thin white ray like a normal hand ray, no
          // outline/shading/glow (strokeWaitingRay). Expired
          // paints nothing here: the plain white hand ray
          // underneath stays, with the gray Expired pill.
          if (!expired) strokeWaitingRay(pts[0], pts[1], pts[2], pts[3]);
          if (su.trigger === "line_limit") {
            const twin = linePoints(d, su.direction === "long" ? 1.003 : 0.997);
            if (twin) {
              ctx.strokeStyle = "rgba(255,255,255,0.55)";
              ctx.lineWidth = 1;
              ctx.setLineDash([2, 4]);
              ctx.beginPath();
              ctx.moveTo(twin[0], twin[1]);
              ctx.lineTo(twin[2], twin[3]);
              ctx.stroke();
              ctx.setLineDash([]);
            }
          }
        }
        let startX = entryStartX(pts[0], rx);
        if (live && su.entryPrice) {
          // Entry ray anchored at its candle (Tony Dec 22
          // 2026, LTC): exact fill time paints inside its bar
          // (fractional index), closest on 30m, never snapped
          // to a bar start; a live copy with no fill time
          // recorded starts at its drawing's initial anchor
          // candle instead of the pane's left edge. TP/SL and
          // a price exit below start at the same startX.
          const anchorEpoch = entryAnchorEpoch({
            entryTime: su.entryTime,
            fallbackEpoch: d.a.time,
          });
          const fx =
            su.entryTime && anchorEpoch === su.entryTime
              ? // logicalToCoordinate returns 0 for fractional
                // logicals; the fractional-x helper interpolates.
                xAtFractionalLogical(
                  fractionalIdx(S.dataEpochs, su.entryTime),
                )
              : pts[0];
          const ey = candles.priceToCoordinate(su.entryPrice);
          if (fx !== null && ey !== null) {
            startX = entryStartX(fx, rx);
            ctx.strokeStyle = dirColor;
            ctx.lineWidth = 2;
            ctx.setLineDash([]);
            ctx.beginPath();
            ctx.moveTo(startX, ey);
            ctx.lineTo(rx, ey);
            ctx.stroke();
            // No anchor/fill dot (Tony Dec 20 2026: "The
            // anchor dot is huge. I don't want any dot"):
            // the ray just starts at the exact fill point,
            // like a plain horizontal ray drawing.
          }
          if (ey !== null) {
            // Entry price on the price axis only (Tony Dec 20
            // 2026): just the price at the entry level on the
            // right axis, no "ENTRY" word and no in-chart label
            // beside the fill point. A library price line, blue
            // background (#2962ff, the app blue) white text, so
            // the label design is the current-price label's own
            // (Tony Dec 20 2026: "match the label design on the
            // current price... Reuse library objects when
            // possible"). Shows even when the fill point is
            // scrolled off-pane horizontally. Vertically
            // off-pane (axis zoomed past the entry) the library
            // label would paint off-canvas, so fall back to the
            // painted label clamped to the nearest edge, same
            // box geometry, stacked like the others
            // (axislabels.ts): a position price stays readable.
            if (ey >= 0 && ey <= paneH) {
              libLabels.push({
                key: `entry:${su.id}`,
                price: su.entryPrice,
                y: ey,
                bg: "#2962ff",
                fg: "#ffffff",
              });
            } else {
              axisLabels.push({
                price: su.entryPrice,
                y: ey,
                height: 17,
                bg: "#2962ff",
                fg: "#fff",
                text: `${Number(su.entryPrice.toPrecision(8))}`,
                bold: false,
                fontSize: 12,
              });
            }
          }
        }
        // TP always green (profit), SL always red (loser),
        // whatever the position direction. Axis label colors
        // ride along: TP green with black text, SL candle_bear
        // red background with black text to match TP (Tony
        // Dec 20 2026: SL briefly copied the bearish current
        // price's white text, then "switch back sl to black
        // text to match tp"; the bearish-red background
        // stays). The SL line itself keeps its #ff5252 field
        // color.
        for (const [price, label, color, labelBg, labelFg] of [
          [su.tp, "TP", "#00e676", "#00e676", "#05070a"],
          [su.sl, "SL", "#ff5252", C.candleBear, "#05070a"],
        ] as [number | null, string, string, string, string][]) {
          if (!price) continue;
          const y = candles.priceToCoordinate(price);
          if (y === null) continue;
          ctx.strokeStyle = color;
          ctx.lineWidth = 1.5;
          // Live line dashes longer (Tony Dec 20 2026): the
          // active TP/SL reads as a dashed line, not dots.
          ctx.setLineDash(live ? [9, 6] : [2, 4]);
          ctx.beginPath();
          ctx.moveTo(startX, y);
          ctx.lineTo(rx, y);
          ctx.stroke();
          ctx.setLineDash([]);
          // TP/SL price on the price axis only (Tony Dec 20
          // 2026: live first, then "Apply to Tp sl lines?"):
          // a library price line, TP green and SL bearish-red,
          // black text both, price only, no
          // "TP"/"SL" word and no
          // duplicate label inside the chart (the watching
          // in-chart label at the line start is gone). The
          // design is the current-price label's own and the
          // library aligns it against last price / entry /
          // rays. Vertically off-pane the library label would
          // paint off-canvas: live falls back to the painted
          // label clamped to the nearest edge, stacked like
          // the others (axislabels.ts), so a position price
          // stays readable; watching shows none off-pane,
          // like a horizontal ray.
          if (y >= 0 && y <= paneH) {
            libLabels.push({
              key: `${label.toLowerCase()}:${su.id}`,
              price,
              y,
              bg: labelBg,
              fg: labelFg,
            });
          } else if (live) {
            axisLabels.push({
              price,
              y,
              height: 17,
              bg: labelBg,
              fg: labelFg,
              text: `${Number(price.toPrecision(8))}`,
              bold: false,
              fontSize: 12,
            });
          }
        }
        const exitD = su.exitDrawingId
          ? drawingById.get(su.exitDrawingId)
          : undefined;
        if (exitD) {
          const ep = linePoints(exitD);
          if (ep) {
            strokeExitLine(ep[0], ep[1], ep[2], ep[3]);
            // Condensed exit badge (Tony Dec 20 2026): C- =
            // close under the line (long exit), C+ = close
            // over it (short exit).
            exitBadge(
              `Exit ${su.direction === "long" ? "C-" : "C+"}`,
              ep,
              C.setupExit,
            );
          }
        } else if (su.exitPrice) {
          const y = candles.priceToCoordinate(su.exitPrice);
          if (y !== null) {
            strokeExitLine(startX, y, rx, y);
            exitBadge(
              `Exit ${su.direction === "long" ? "C-" : "C+"} ${Number(su.exitPrice.toPrecision(8))}`,
              [startX, y, rx, y],
              C.setupExit,
            );
          }
        }
        // No LIVE LONG/SHORT badge (Tony Dec 20 2026): the
        // green (long) / red (short) entry ray itself means
        // live, and it paints only while the setup is live,
        // so closing the position (clearing the entry or
        // deleting the line) takes the ray away with it.
        // Watching/expired keep their badge; the explicit
        // P&L / qty toggle still shows its numbers alone.
        // Short pill (Tony Dec 22 2026): "Wait C- 4h · exp ..."
        // (C- close under = short trigger, C+ close over =
        // long); no long/short word, direction-color fill
        // and matching outline (red short, green long; gray
        // when expired), white-filled/white-outline ray.
        const parts: string[] = [];
        if (!live)
          parts.push(
            `${expired ? "Expired" : "Wait"} ${su.direction === "long" ? "C+" : "C-"} ${su.tf}`,
            `exp ${fmtExpiryShort(expiryMs(su.createdAt, su.maxWait, su.tf))}`,
          );
        // Emotional control: P&L and quantity hidden by default;
        // only the explicit P&L / qty toggle adds them.
        if (t.pnlQty) {
          parts.push(
            su.instrument === "futures"
              ? `${su.margin} USDT x${su.leverage}`
              : `qty ${su.size}`,
          );
          const last = data[data.length - 1];
          if (live && su.entryPrice && last) {
            const pnl =
              (last.close / su.entryPrice - 1) *
              100 *
              (su.direction === "long" ? 1 : -1);
            parts.push(`${pnl >= 0 ? "+" : ""}${pnl.toFixed(2)}%`);
          }
        }
        if (parts.length)
          badge(
            parts.join(" · "),
            pts[0],
            pts[1],
            live ? dirColor : expired ? "#b0bec5" : dirColor,
            live ? undefined : expired ? "#b0bec5" : dirColor,
          );
      }
      // Imported TPT overlay (ADR-0029): same visuals as the
      // chart-local setup overlay above, geometry from the
      // setup file via the mirror. Anchors paint by epoch and
      // extrapolate outside the loaded window; the live entry
      // ray anchors at its candle (Tony Dec 22 2026, LTC):
      // exact fill time when the mirror carries one, else
      // the entry line's initial anchor candle, else the
      // matching local ray's anchor, with TP/SL and a price
      // exit starting at the same x. Setup files store no
      // fill timestamp today, so LTC anchors at its entry
      // line's Dec 5 anchor candle; no fill point is
      // invented from order-check/created times. No size/P&L
      // exists in the geometry, so none can paint.
      const rightLogical = fractionalLogicalAt(rx);
      const rightEpoch =
        rightLogical === null
          ? null
          : logicalEpoch(S.dataEpochs, rightLogical, S.tf);
      const overlayLinePoints = (
        line: TptOverlayLine,
        factor = 1,
      ): [number, number, number, number] | null => {
        const logical = epochLogical(S.dataEpochs, line.a.time, S.tf);
        if (logical === null || rightEpoch === null) return null;
        const x1 = xAtFractionalLogical(logical);
        const y1 = candles.priceToCoordinate(line.a.price * factor);
        const y2 = candles.priceToCoordinate(
          linePriceAtEpoch(line, rightEpoch, factor),
        );
        if (x1 === null || y1 === null || y2 === null) return null;
        return [x1, y1, rx, y2];
      };
      const overlayAxisLabel = (
        key: string,
        price: number,
        bg: string,
        fg: string,
        fallback: boolean,
      ) => {
        const y = candles.priceToCoordinate(price);
        if (y === null) return;
        if (y >= 0 && y <= paneH) {
          libLabels.push({ key, price, y, bg, fg });
        } else if (fallback) {
          axisLabels.push({
            price,
            y,
            height: 17,
            bg,
            fg,
            text: `${Number(price.toPrecision(8))}`,
            bold: false,
            fontSize: 12,
          });
        }
      };
      for (const row of imported) {
        const ov = row.overlay;
        const live = ov.state === "live";
        if (live && !t.positions) continue;
        const dirColor = ov.direction === "long" ? "#00e676" : "#ff5252";
        let startX = 0;
        // Badge sticks to the entry line's initial anchor
        // (Tony Dec 22 2026, same as local setups); a
        // price-only entry has no anchor, so it keeps the
        // price-axis edge (badgeX stays rx).
        let badgeX = rx;
        let badgeY: number | null = null;
        if (live) {
          if (ov.entryPrice) {
            const y = candles.priceToCoordinate(ov.entryPrice);
            // Anchor candle for the entry ray + TP/SL + price
            // exit (entryAnchorEpoch): fill time when known,
            // else entry-line initial anchor, else the
            // matching local horizontal ray's anchor (the
            // price-only case, same ray the waiting paint
            // uses). No anchor data at all keeps the
            // left-edge span rather than inventing a fill.
            const anchorRay = S.drawings.find(
              (d) => d.type === "h" && d.a.price === ov.entryPrice,
            );
            const anchorEpoch = entryAnchorEpoch({
              entryTime: ov.entryTime,
              entryLine: ov.entryLine,
              fallbackEpoch: anchorRay?.a.time,
            });
            const anchorLogical =
              anchorEpoch === null
                ? null
                : epochLogical(S.dataEpochs, anchorEpoch, S.tf);
            startX = entryStartX(
              anchorLogical === null
                ? null
                : xAtFractionalLogical(anchorLogical),
              rx,
            );
            if (y !== null) {
              ctx.strokeStyle = dirColor;
              ctx.lineWidth = 2;
              ctx.setLineDash([]);
              ctx.beginPath();
              ctx.moveTo(startX, y);
              ctx.lineTo(rx, y);
              ctx.stroke();
              badgeY = y;
            }
            overlayAxisLabel(
              `tpt-entry:${row.id}`,
              ov.entryPrice,
              "#2962ff",
              "#ffffff",
              true,
            );
          }
        } else {
          const pts = ov.entryLine ? overlayLinePoints(ov.entryLine) : null;
          if (pts) {
            // Thin white ray like a normal hand ray, no
            // outline/shading/glow (same as local setups).
            strokeWaitingRay(pts[0], pts[1], pts[2], pts[3]);
            startX = Math.max(0, Math.min(pts[0], rx));
            badgeX = pts[0];
            badgeY = pts[1];
            if (
              ov.entryKind === "line_limit" &&
              ov.entryLine &&
              ov.lineLimitBufferPct
            ) {
              const factor =
                ov.direction === "long"
                  ? 1 + ov.lineLimitBufferPct / 100
                  : 1 - ov.lineLimitBufferPct / 100;
              const twin = overlayLinePoints(ov.entryLine, factor);
              if (twin) {
                ctx.strokeStyle = "rgba(255,255,255,0.55)";
                ctx.lineWidth = 1;
                ctx.setLineDash([2, 4]);
                ctx.beginPath();
                ctx.moveTo(twin[0], twin[1]);
                ctx.lineTo(twin[2], twin[3]);
                ctx.stroke();
                ctx.setLineDash([]);
              }
            }
          } else if (ov.entryPrice) {
            const y = candles.priceToCoordinate(ov.entryPrice);
            if (y !== null) {
              // Price-only entry (XRP short: trigger_price,
              // no entryLine in the overlay geometry): the
              // anchor Tony sees is the matching local
              // horizontal ray at the entry price (the
              // duplicate-suppressed copy's drawing). The
              // waiting ray starts at that anchor and
              // extends right only (Tony Dec 22 2026: "is
              // there a reason the line is extended so far
              // back? Keep it a horizontal ray"), and the
              // pill sticks to the same anchor. TP/SL/exit
              // start there too, like the entry-line case.
              // No matching ray = no anchor exists, so the
              // ray spans from the left edge and the pill
              // keeps the price-axis edge.
              const anchorRay = S.drawings.find(
                (d) => d.type === "h" && d.a.price === ov.entryPrice,
              );
              const ax = anchorRay
                ? xAtFractionalLogical(anchorRay.a.idx)
                : null;
              // Thin white ray like a normal hand ray, no
              // outline/shading/glow, same as entry lines.
              strokeWaitingRay(ax ?? 0, y, rx, y);
              badgeY = y;
              if (ax !== null) {
                badgeX = ax;
                startX = Math.max(0, Math.min(ax, rx));
              }
            }
          }
        }
        for (const [price, label, color, labelBg] of [
          [ov.tp, "TP", "#00e676", "#00e676"],
          [ov.sl, "SL", "#ff5252", C.candleBear],
        ] as [number | null, string, string, string][]) {
          if (!price) continue;
          const y = candles.priceToCoordinate(price);
          if (y === null) continue;
          ctx.strokeStyle = color;
          ctx.lineWidth = 1.5;
          ctx.setLineDash(live ? [9, 6] : [2, 4]);
          ctx.beginPath();
          ctx.moveTo(startX, y);
          ctx.lineTo(rx, y);
          ctx.stroke();
          ctx.setLineDash([]);
          overlayAxisLabel(
            `tpt-${label.toLowerCase()}:${row.id}`,
            price,
            labelBg,
            "#05070a",
            live,
          );
        }
        if (ov.exitLine) {
          const ep = overlayLinePoints(ov.exitLine);
          if (ep) {
            strokeExitLine(ep[0], ep[1], ep[2], ep[3]);
            exitBadge(
              `Exit ${ov.direction === "long" ? "C-" : "C+"}`,
              ep,
              C.setupExit,
            );
          }
        } else if (ov.exitPrice) {
          const y = candles.priceToCoordinate(ov.exitPrice);
          if (y !== null) {
            strokeExitLine(startX, y, rx, y);
            exitBadge(
              `Exit ${ov.direction === "long" ? "C-" : "C+"} ${Number(ov.exitPrice.toPrecision(8))}`,
              [startX, y, rx, y],
              C.setupExit,
            );
          }
        }
        if (!live && badgeY !== null) {
          // Same short pill as local setups (Tony Dec 22
          // 2026): "Wait C- 4h · exp ...", direction-color
          // fill and matching outline (red short, green
          // long), no long/short word; ray stays white.
          const parts = [
            `${ov.status === "trigger_retry" ? "Retry" : "Wait"} ${ov.direction === "long" ? "C+" : "C-"}${ov.timeframe ? ` ${ov.timeframe}` : ""}`,
          ];
          const expMs = row.expiresAt ? Date.parse(row.expiresAt) : Number.NaN;
          if (!Number.isNaN(expMs)) parts.push(`exp ${fmtExpiryShort(expMs)}`);
          badge(parts.join(" · "), badgeX, badgeY, dirColor, dirColor);
        }
      }
      // Stale mirror labels itself on the chart (ADR-0029),
      // not only in Manage: the overlay above may be old, and
      // the auto-sync effect has already asked for a refresh.
      if (S.tptStale) badge("STALE", rx, 18, "#ff5252");
    }
    // TP/SL cursor: dotted line in the field color (TP green
    // profit, SL red loser), always up while picking (centered
    // blank until moved/typed). Left label is TP/SL + percent
    // from entry (one decimal max) + snap letter when snapped
    // (Tony Dec 21 2026, core tpSlPickLabel); the price
    // numeral lives on the right axis label (Tony, Dec 19
    // 2026: keep the price axis label).
    if (pp) {
      const rx = w - axisW;
      const color = pp.field === "tp" ? "#00e676" : "#ff5252";
      const priceLine = (
        price: number,
        label: string,
        alpha: number,
        width: number,
      ) => {
        const y = candles.priceToCoordinate(price);
        if (y === null) return;
        ctx.globalAlpha = alpha;
        ctx.strokeStyle = color;
        ctx.lineWidth = width;
        ctx.setLineDash([2, 4]);
        ctx.beginPath();
        ctx.moveTo(0, y);
        ctx.lineTo(rx, y);
        ctx.stroke();
        ctx.setLineDash([]);
        ctx.font = "bold 11px system-ui";
        const lt = tpSlPickLabel(
          pp.field,
          price,
          pp.entryRef,
          pp.direction,
          label,
          pp.chosen,
        );
        ctx.fillStyle = "rgba(5,7,10,0.8)";
        ctx.fillRect(5, y - 18, ctx.measureText(lt).width + 6, 15);
        ctx.fillStyle = color;
        ctx.fillText(lt, 8, y - 6);
        // Price axis label (Tony Dec 20 2026, "Apply to Tp
        // sl lines?"): a library price line, price only like
        // the saved TP/SL labels (TP green, SL bearish-red,
        // black text both); the left label above still
        // reads TP/SL + percent + snap letter.
        // The diff sync below moves it with applyOptions as
        // the drag changes the price. Off-pane (snap level
        // outside the visible range) it falls back to the
        // painted label clamped to the nearest edge, stacked
        // against the other axis labels (axislabels.ts) so
        // dragging across entry/last price stacks instead of
        // covering them.
        if (y >= 0 && y <= paneH) {
          libLabels.push({
            key: `pick:${pp.field}`,
            price,
            y,
            bg: pp.field === "tp" ? color : C.candleBear,
            fg: "#05070a",
          });
        } else {
          axisLabels.push({
            price,
            y,
            height: 17,
            bg: pp.field === "tp" ? color : C.candleBear,
            fg: "#05070a",
            text: `${Number(price.toPrecision(8))}`,
            bold: false,
            fontSize: 12,
          });
        }
        ctx.globalAlpha = 1;
      };
      // The cursor renders as the sticky cursor itself:
      // vertical at its logical + horizontal price line, both
      // field color, always up, no preview/ghost beside it.
      if (S.sticky) {
        // Same fractional-x helper as the normal cursor;
        // pick logicals are integers, so this renders
        // exactly where logicalToCoordinate did.
        const x = xAtFractionalLogical(S.sticky.logical);
        if (x !== null) {
          ctx.strokeStyle =
            pp.field === "tp" ? "rgba(0,230,118,0.55)" : "rgba(255,82,82,0.55)";
          ctx.setLineDash([4, 4]);
          ctx.lineWidth = 1;
          ctx.beginPath();
          ctx.moveTo(x, 0);
          ctx.lineTo(x, paneH);
          ctx.stroke();
          ctx.setLineDash([]);
        }
        priceLine(
          S.sticky.snapPrice ?? S.sticky.price,
          S.sticky.snapLabel,
          1,
          2.5,
        );
      }
    }
    // Drawing aim cursor (drawaim.ts): its own cursor, always
    // up while aiming (center-seeded, drag moves it, tap
    // confirms). Crosshair + solid dot at the cursor, preview ray
    // for the would-be drawing (horizontal: from the cursor
    // to the axis; trend anchor 2: through the cursor to the
    // axis, same endpoint as a confirmed Trend Ray), snap
    // pill + axis price label like the normal cursor. Blue
    // (#2962ff, Tony Dec 20 2026: "I meant the cursor when
    // placing the drawings") normally, amber while drawing
    // an exit ray (pick state). The axis label carries the
    // cursor color too; confirmed drawings stay white.
    const aim = S.drawAim;
    if (aim?.cursor) {
      const cur = aim.cursor;
      const color = pick ? "#ffb74d" : "#2962ff";
      const cx = xAtFractionalLogical(cur.logical);
      const price = cur.snapPrice ?? cur.price;
      const cy = candles.priceToCoordinate(price);
      const rx = w - axisW;
      if (cx !== null) {
        ctx.strokeStyle = pick
          ? "rgba(255,183,77,0.55)"
          : "rgba(41,98,255,0.55)";
        ctx.setLineDash([4, 4]);
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(cx, 0);
        ctx.lineTo(cx, paneH);
        ctx.stroke();
        ctx.setLineDash([]);
        // Date pill from the snapped bar's start epoch:
        // future slots date the same way (Dec 23 2026).
        {
          const label = epochLabel(cur.time);
          ctx.font = "12px system-ui";
          const lw = ctx.measureText(label).width + 16;
          const lx = Math.max(0, Math.min(cx - lw / 2, paneW - lw));
          const ly = dateLabelTop(paneH);
          ctx.fillStyle = C.border;
          ctx.fillRect(lx, ly, lw, 20);
          ctx.fillStyle = "#fff";
          ctx.fillText(label, lx + 8, ly + 14);
        }
      }
      if (cy !== null) {
        ctx.strokeStyle = pick
          ? "rgba(255,183,77,0.55)"
          : "rgba(41,98,255,0.55)";
        ctx.setLineDash([4, 4]);
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(0, cy);
        ctx.lineTo(rx, cy);
        ctx.stroke();
        ctx.setLineDash([]);
        axisLabels.push({
          price,
          y: cy,
          height: 17,
          bg: color,
          fg: pick ? "#05070a" : "#ffffff",
          text: fmtPrice(price, S.precision),
          bold: false,
        });
        if (cur.snapPrice !== null) {
          const snapText = `${cur.snapLabel} ${fmtPrice(cur.snapPrice, S.precision)}`;
          ctx.font = "12px system-ui";
          const snapTop = snapLabelTop(cy, paneH);
          if (snapTop !== null) {
            const sw = ctx.measureText(snapText).width + 12;
            ctx.fillStyle = "rgba(19,23,34,0.92)";
            ctx.fillRect(4, snapTop, sw, 18);
            ctx.fillStyle = "#fff";
            ctx.fillText(snapText, 10, snapTop + 13);
          }
        }
      }
      // Trend anchor 1 already confirmed: solid dot on it, preview
      // the ray through the aim cursor to the axis.
      if (aim.first) {
        const ax = chart.timeScale().logicalToCoordinate(aim.first.idx as Logical);
        const ay = candles.priceToCoordinate(aim.first.price);
        if (ax !== null && ay !== null) {
          ctx.beginPath();
          ctx.arc(ax, ay, 3, 0, 7);
          ctx.fillStyle = color;
          ctx.fill();
          if (cx !== null && cy !== null) {
            const ey =
              cx === ax ? cy : ay + ((cy - ay) * (rx - ax)) / (cx - ax);
            ctx.beginPath();
            ctx.moveTo(ax, ay);
            ctx.lineTo(rx, ey);
            ctx.strokeStyle = pick
              ? "rgba(255,183,77,0.7)"
              : "rgba(41,98,255,0.6)";
            ctx.lineWidth = 2;
            ctx.stroke();
          }
        }
      }
      // Horizontal preview: the ray as it would confirm,
      // from the cursor to the price axis.
      if (aim.kind === "h" && cx !== null && cy !== null) {
        ctx.beginPath();
        ctx.moveTo(cx, cy);
        ctx.lineTo(rx, cy);
        ctx.strokeStyle = pick
          ? "rgba(255,183,77,0.7)"
          : "rgba(41,98,255,0.6)";
        ctx.lineWidth = 2;
        ctx.stroke();
      }
      if (cx !== null && cy !== null) {
        // Just a solid blue dot, no inner color (amber in
        // exit-ray Draw, like the rest of that cursor).
        ctx.beginPath();
        ctx.arc(cx, cy, 3, 0, 7);
        ctx.fillStyle = color;
        ctx.fill();
      }
    }
    // Own crosshair: vertical + condensed bar label (hidden
    // while tapping an existing exit ray; TP/SL pick and
    // drawing aim render their own cursors above, generic
    // skipped so a preserved sticky/hover cursor never
    // paints beside the aim cursor)
    const showCursor = !pp && !aim && (!pick || pick.kind !== "existing");
    if (showCursor && S.cursorX !== null) {
      ctx.strokeStyle = "rgba(255,255,255,0.35)";
      ctx.setLineDash([4, 4]);
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(S.cursorX, 0);
      ctx.lineTo(S.cursorX, paneH);
      ctx.stroke();
      ctx.setLineDash([]);
      // With the RSI pane expanded the dates live on its
      // time axis (crosshair label there); the main-pane
      // date pill would duplicate them above the pane seam.
      if (S.hoverIdx !== null && !rsiExpandedRef.current) {
        // Date pill floats above the time axis inside the
        // pane (cursor.ts dateLabelTop): in the axis row it
        // half-covered the tick labels at its edges. Label
        // is the snapped bar's start, future bars included
        // (Dec 23 2026 projection).
        const label = epochLabel(
          epochAtBarIdx(S.dataEpochs, S.hoverIdx, TF_SECS[S.tf]),
        );
        ctx.font = "12px system-ui";
        const lw = ctx.measureText(label).width + 16;
        const lx = Math.max(0, Math.min(S.cursorX - lw / 2, paneW - lw));
        const ly = dateLabelTop(paneH);
        ctx.fillStyle = C.border;
        ctx.fillRect(lx, ly, lw, 20);
        ctx.fillStyle = "#fff";
        ctx.fillText(label, lx + 8, ly + 14);
      }
    }
    // Horizontal crosshair / snap line + axis price label
    // (collected; painted stacked below).
    if (showCursor && S.snapPrice === null && S.cursorY !== null) {
      ctx.strokeStyle = "rgba(255,255,255,0.35)";
      ctx.setLineDash([4, 4]);
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(0, S.cursorY);
      ctx.lineTo(w - axisW, S.cursorY);
      ctx.stroke();
      ctx.setLineDash([]);
      const cp = candles.coordinateToPrice(S.cursorY);
      if (cp !== null) {
        axisLabels.push({
          price: cp,
          y: S.cursorY,
          height: 17,
          bg: C.border,
          fg: "#fff",
          text: fmtPrice(cp, S.precision),
          bold: false,
        });
      }
    }
    if (showCursor && S.snapPrice !== null) {
      const sy = candles.priceToCoordinate(S.snapPrice);
      if (sy !== null) {
        ctx.strokeStyle = "rgba(255,255,255,0.6)";
        ctx.setLineDash([4, 4]);
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(0, sy);
        ctx.lineTo(w - axisW, sy);
        ctx.stroke();
        ctx.setLineDash([]);
        // Snap label: opaque pill above the line, flipping
        // below it near the top so it never collides with
        // the OHLC readout, hidden when the snap price is
        // off-pane (cursor.ts snapLabelTop). Bare text at
        // sy-4 overlapped OHLC/candles with no background.
        const snapText = `${S.snapLabel} ${fmtPrice(S.snapPrice, S.precision)}`;
        ctx.font = "12px system-ui";
        const snapTop = snapLabelTop(sy, paneH);
        if (snapTop !== null) {
          const sw = ctx.measureText(snapText).width + 12;
          ctx.fillStyle = "rgba(19,23,34,0.92)";
          ctx.fillRect(4, snapTop, sw, 18);
          ctx.fillStyle = "#fff";
          ctx.fillText(snapText, 10, snapTop + 13);
        }
        axisLabels.push({
          price: S.snapPrice,
          y: sy,
          height: 17,
          bg: C.border,
          fg: "#fff",
          text: fmtPrice(S.snapPrice, S.precision),
          bold: false,
        });
      }
    }

    // Library price-line labels sync (Tony Dec 20 2026,
    // "reuse library objects when possible"): horizontal-ray,
    // entry, and TP/SL labels are series price lines with the
    // line hidden, so their design is the current-price
    // label's own (padding, text-hugging shading, rounded
    // corners) and the library aligns them against the last
    // price. Diff against the applied set: create/remove on
    // membership change, applyOptions only when the price or
    // colors actually changed (dragging a ray, TP/SL pick
    // drag), never per tick/frame.
    //
    // Overlap guard (Tony Dec 20 2026: "It's overlapping the
    // entry label"): planLibraryLabels replicates the
    // library align pass over the price lines. Painted
    // labels below stack around the aligned centers (where
    // the boxes really paint), not true price y, and a label
    // the library leaves overlapping another (the
    // pane-center straddle it never checks) demotes to the
    // painted stack for this paint instead of covering the
    // entry. Entry is protected over TP/SL/pick over ray.
    //
    // Current-price label (Tony Dec 20 2026, TV screenshot):
    // two lines inside the price axis, price over the
    // candle-close countdown, in the bull/bear box. It joins
    // the painted stack as a 34px DOM label (the library
    // last-value label is off, single-line only), so it
    // stacks in price order clear of entry/TP/SL/ray and
    // clamps to the nearest pane edge when the price is
    // panned off-scale, countdown always readable. DOM, not
    // canvas, so the countdown text ticks on its own 500ms
    // clock without repainting the overlay.
    const lastBarForLabels = data[data.length - 1];
    const lastYForLabels = lastBarForLabels
      ? candles.priceToCoordinate(lastBarForLabels.close)
      : null;
    if (lastBarForLabels && lastYForLabels !== null) {
      axisLabels.push({
        price: lastBarForLabels.close,
        y: lastYForLabels,
        height: 34,
        bg:
          lastBarForLabels.close >= lastBarForLabels.open
            ? C.candleBull
            : C.candleBear,
        fg: "#fff",
        text: fmtPrice(lastBarForLabels.close, S.precision),
        bold: false,
        fontSize: 12,
        subtext: candleCountdownText(S.tf, Date.now()),
        dom: true,
      });
    } else if (lastPriceLabelRef.current) {
      lastPriceLabelRef.current.style.display = "none";
    }
    const labelPlan = planLibraryLabels(
      libLabels.map((l) => ({
        key: l.key,
        price: l.price,
        y: l.y,
        height: 17,
        demotable: true,
        priority: l.key.startsWith("entry:")
          ? 1
          : l.key.startsWith("ray:")
            ? 3
            : 2,
      })),
      paneH,
    );
    const demotedKeys = new Set(labelPlan.demoted.map((l) => l.key));
    for (const l of libLabels) {
      if (!demotedKeys.has(l.key)) continue;
      axisLabels.push({
        price: l.price,
        y: l.y,
        height: 17,
        bg: l.bg,
        fg: l.fg,
        text: fmtPrice(l.price, S.precision),
        bold: false,
        fontSize: 12,
      });
    }
    const keptLibLabels = libLabels.filter((l) => !demotedKeys.has(l.key));
    {
      const desired = new Map(keptLibLabels.map((l) => [l.key, l]));
      for (const [key, applied] of S.priceLines) {
        if (!desired.has(key)) {
          candles.removePriceLine(applied.line);
          S.priceLines.delete(key);
        }
      }
      for (const l of keptLibLabels) {
        const applied = S.priceLines.get(l.key);
        if (!applied) {
          const line = candles.createPriceLine({
            price: l.price,
            color: l.bg,
            lineVisible: false,
            axisLabelVisible: true,
            axisLabelColor: l.bg,
            axisLabelTextColor: l.fg,
            title: "",
          });
          S.priceLines.set(l.key, { line, price: l.price, bg: l.bg, fg: l.fg });
        } else if (
          applied.price !== l.price ||
          applied.bg !== l.bg ||
          applied.fg !== l.fg
        ) {
          applied.line.applyOptions({
            price: l.price,
            color: l.bg,
            axisLabelColor: l.bg,
            axisLabelTextColor: l.fg,
          });
          applied.price = l.price;
          applied.bg = l.bg;
          applied.fg = l.fg;
        }
      }
    }

    // Painted axis labels stack (Tony Dec 20 2026, TV): no
    // axis price overlaps another, order is price order, and
    // the kept library price-line labels above are immovable,
    // so ours (cursor/snap, fallbacks, and the two-line
    // current-price DOM box) stack around their aligned
    // boxes (labelPlan centers, where alignLabels actually
    // paints them; library label box is 12px axis font +
    // 2.5px padding top/bottom). Unclip for the axis,
    // re-clip after (pane clip above).
    if (axisLabels.length) {
      const centers = stackAxisLabels(
        axisLabels,
        paneH,
        labelPlan.kept.map((l) => ({
          price: l.price,
          y: l.center,
          height: l.height,
        })),
      );
      ctx.restore();
      axisLabels.forEach((l, i) => {
        const cy = centers[i] ?? l.y;
        // Library label geometry (axislabels.ts constants,
        // PriceAxisViewRenderer at the 12px axis font): the
        // shading hugs the text instead of filling the axis
        // (Tony Dec 20 2026: "padding or margin is off and
        // shading extends further"; Dec 21 screenshot, the
        // current-price box too: text left of TP/entry, box
        // to the axis edge). Box starts exactly on the axis
        // boundary like the library labels (Dec 21 follow-up
        // screenshot: the axis+1 inset left it right of
        // TP/entry), width = widest line + 16, right corners
        // rounded r2, text at axis+10, painted labels keep
        // the 5px tick in the text color at the box's left edge
        // center. Font family is the library default so the
        // text matches the axis.
        let fs = l.fontSize ?? (l.bold ? 11 : 12);
        const font = () =>
          `${l.bold ? "bold " : ""}${fs}px -apple-system, BlinkMacSystemFont, 'Trebuchet MS', Roboto, Ubuntu, sans-serif`;
        ctx.font = font();
        // Font shrinks to fit the measured axis width, from
        // the label's starting size (12 for cursor/snap and
        // the off-pane fallbacks); a long price (many
        // decimals) shrinks instead of spilling off the axis.
        // The two-line current-price box fits its longer line
        // (price or countdown).
        const widest = () =>
          Math.max(
            ctx.measureText(l.text).width,
            l.subtext ? ctx.measureText(l.subtext).width : 0,
          );
        while (
          fs > 8 &&
          widest() + AXIS_LABEL_BOX_EXTRA + AXIS_LABEL_LEFT > axisW
        ) {
          fs -= 1;
          ctx.font = font();
        }
        // Axis boundary in container coords: the library
        // floors its chart width to even, so on odd-width
        // screens its axis (and TP/entry label left edges)
        // sit 1px left of w - axisW (axislabels.ts).
        const axisX = axisBoundaryX(w, axisW);
        if (l.dom) {
          // Current-price box: same geometry as the library
          // TP/entry labels (Tony Dec 21 2026 screenshot:
          // left-align with the other price labels, trim the
          // empty right), price over countdown, no hyphen
          // tick. Box hugs the longer line; text inset is
          // the element's padding-left. Position/color/price
          // set here; countdown text also set here and then
          // kept current by its own clock between paints.
          const el = lastPriceLabelRef.current;
          if (el) {
            el.style.display = "block";
            el.style.left = `${axisX + AXIS_LABEL_LEFT}px`;
            el.style.top = `${cy - l.height / 2}px`;
            el.style.width = `${axisLabelBoxWidth(widest(), axisW)}px`;
            el.style.height = `${l.height}px`;
            el.style.backgroundColor = l.bg;
            el.style.color = l.fg;
            el.style.fontSize = `${fs}px`;
          }
          if (lastPriceTextRef.current)
            lastPriceTextRef.current.textContent = l.text;
          if (countdownTextRef.current && l.subtext)
            countdownTextRef.current.textContent = l.subtext;
          return;
        }
        const boxW =
          Math.ceil(ctx.measureText(l.text).width) + AXIS_LABEL_BOX_EXTRA;
        const top = cy - l.height / 2;
        ctx.fillStyle = l.bg;
        ctx.beginPath();
        if (typeof ctx.roundRect === "function")
          ctx.roundRect(
            axisX + AXIS_LABEL_LEFT,
            top,
            boxW,
            l.height,
            [0, 2, 2, 0],
          );
        else ctx.rect(axisX + AXIS_LABEL_LEFT, top, boxW, l.height);
        ctx.fill();
        ctx.fillStyle = l.fg;
        ctx.fillRect(axisX + AXIS_LABEL_LEFT, cy - 0.5, 5, 1);
        ctx.textAlign = "left";
        ctx.textBaseline = "middle";
        ctx.fillText(l.text, axisX + AXIS_LABEL_TEXT_LEFT, cy);
        ctx.textBaseline = "alphabetic";
      });
      clipPane();
    }

    // Midpoint dots: arithmetic (open+close)/2 mapped through log scale,
    // defended only, body >= 6px. (ADR 2, 5) Defended check excludes
    // the live candle: only a closed candle past the midpoint
    // undefends it (core v11).
    paintRsiReadout(showCursor);
    if (!t.midpoints || limited) {
      ctx.restore();
      return;
    }
    // Dots precomputed per dataset (perf.ts computeMidDots,
    // O(n) suffix scan); only the live candle's dot is per
    // paint, it ticks every second and is always defended.
    const liveBar = data[data.length - 1];
    const dots = liveBar
      ? [
          ...S.midDots,
          {
            i: data.length - 1,
            mid: (liveBar.open + liveBar.close) / 2,
            bull: liveBar.close >= liveBar.open,
            hi: Math.max(liveBar.open, liveBar.close),
            lo: Math.min(liveBar.open, liveBar.close),
          },
        ]
      : S.midDots;
    for (const dot of dots) {
      const x = chart.timeScale().logicalToCoordinate(dot.i as Logical);
      if (x === null) continue;
      const yTop = candles.priceToCoordinate(dot.hi);
      const yBot = candles.priceToCoordinate(dot.lo);
      if (yTop === null || yBot === null || yBot - yTop < 6) continue;
      const yMid = candles.priceToCoordinate(dot.mid);
      if (yMid === null) continue;
      // Plain dot in the chosen midpoint color, no ring (core, Dec 18 2026).
      ctx.beginPath();
      ctx.arc(x, yMid, 2.5, 0, 7);
      ctx.fillStyle = dot.bull ? C.midBull : C.midBear;
      ctx.fill();
    }
    ctx.restore();
  }

  // Bar-start label for a snapped bar slot, real or future
  // (Dec 23 2026): intraday TFs read PT with the start time,
  // 1d/1w read the UTC date only, matching core candle times
  // (epoch intraday, ISO date daily/weekly).
  function epochLabel(epoch: number): string {
    const intraday = S.tf !== "1d" && S.tf !== "1w";
    const tz = intraday ? "America/Los_Angeles" : "UTC";
    const parts: Record<string, string> = {};
    (barFormatters[tz] ??= new Intl.DateTimeFormat("en-US", {
      timeZone: tz,
      weekday: "short",
      day: "2-digit",
      month: "short",
      year: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hour12: true,
    }))
      .formatToParts(new Date(epoch * 1000))
      .forEach((x) => {
        parts[x.type] = x.value;
      });
    let base = `${parts.weekday} ${parts.day} ${parts.month} '${parts.year}`;
    if (intraday) {
      base += ` ${parts.hour}${parts.minute === "00" ? "" : `:${parts.minute}`} ${parts.dayPeriod}`;
    }
    return base;
  }

  function scheduleDraw() {
    draw();
  }

  // Return to current / Reset View (Tony Dec 21 2026, core
  // first): >> preserves zoom/bar count and shifts to the
  // current bars (latest + 2 right offset); Reset View also
  // restores the default count (mobile 60, desktop 180).
  function goToCurrentBars() {
    if (!S.chart || S.data.length === 0) return;
    S.chart
      .timeScale()
      .setVisibleLogicalRange(
        currentBarsRange(
          S.chart.timeScale().getVisibleLogicalRange(),
          S.data.length,
          isMobileRef.current,
        ),
      );
    scheduleDraw();
  }
  function resetView() {
    if (!S.chart || S.data.length === 0) return;
    S.chart
      .timeScale()
      .setVisibleLogicalRange(
        resetViewRange(isMobileRef.current, S.data.length),
      );
    setMenu(null);
    scheduleDraw();
  }

  // True fractional logical <-> x (cursor.ts): the library's
  // coordinateToLogical is ceil(floatIndex) and its
  // logicalToCoordinate is 0 for non-integers, so interpolate
  // from an integer reference bar + the current bar spacing.
  function barSpacingPx(): number | null {
    const ts = S.chart?.timeScale();
    if (!ts) return null;
    const x0 = ts.logicalToCoordinate(0 as Logical);
    const x1 = ts.logicalToCoordinate(1 as Logical);
    if (x0 === null || x1 === null || x1 - x0 <= 0) return null;
    return x1 - x0;
  }
  function fractionalLogicalAt(x: number): number | null {
    const ts = S.chart?.timeScale();
    if (!ts) return null;
    const ceil = ts.coordinateToLogical(x);
    if (ceil === null) return null;
    const ceilX = ts.logicalToCoordinate(ceil);
    const spacing = barSpacingPx();
    if (ceilX === null || spacing === null) return ceil;
    return logicalAtX(x, ceil, ceilX, spacing);
  }
  function xAtFractionalLogical(logical: number): number | null {
    const ts = S.chart?.timeScale();
    if (!ts) return null;
    const base = Math.floor(logical);
    const baseX = ts.logicalToCoordinate(base as Logical);
    const spacing = barSpacingPx();
    if (baseX === null || spacing === null) return baseX;
    return xAtLogical(logical, base, baseX, spacing);
  }

  // ---- core anchorAt: horizontal snap to bar center (future
  // slots included, Dec 23 2026), price snap OHLC+M within
  // 14px (touch 24) on real candles only, CTRL free ----
  // x/y stay the raw pointer point for hit-testing; idx /
  // logical / time are the snapped bar slot.
  function anchorAt(clientX: number, clientY: number, ctrl: boolean, touch: boolean) {
    const chart = S.chart;
    const candles = S.series;
    const chartEl = chartElRef.current;
    if (!chart || !candles || !chartEl || S.data.length === 0) return null;
    const rect = chartEl.getBoundingClientRect();
    const x = clientX - rect.left;
    const y = clientY - rect.top;
    // Pointer in the price axis reads the pane-edge bar slot,
    // never a slot past the axis.
    const paneW = Math.max(0, chartEl.clientWidth - S.axisW);
    const fractional = fractionalLogicalAt(Math.min(x, paneW));
    if (fractional === null) return null;
    const idx = snapBarIdx(fractional, S.data.length);
    let price: number | null = candles.coordinateToPrice(y) as number | null;
    if (price === null) return null;
    const r = S.data[idx];
    if (!ctrl && r) {
      const levels = [r.open, r.high, r.low, r.close, (r.open + r.close) / 2];
      let best: number | null = null;
      let bd = 1e9;
      for (const pr of levels) {
        const py = candles.priceToCoordinate(pr);
        if (py !== null && Math.abs(py - y) < bd) {
          bd = Math.abs(py - y);
          best = pr;
        }
      }
      if (best !== null && bd < (touch ? 24 : 14)) price = best;
    }
    return {
      idx,
      price,
      x,
      y,
      time: epochAtBarIdx(S.dataEpochs, idx, TF_SECS[S.tf]),
      logical: idx,
    } satisfies Anchor & {
      x: number;
      y: number;
      logical: number;
    };
  }

  function hitDrawingIndex(x: number, y: number, touch = false): number {
    const chart = S.chart;
    const candles = S.series;
    if (!chart || !candles) return -1;
    for (let di = S.drawings.length - 1; di >= 0; di--) {
      const d = S.drawings[di];
      if (!d) continue;
      let dist = 1e9;
      if (d.type === "h") {
        const ly = candles.priceToCoordinate(d.a.price);
        if (ly !== null) dist = Math.abs(ly - y);
      } else if (d.b) {
        const x1 = chart.timeScale().logicalToCoordinate(d.a.idx as Logical);
        const y1 = candles.priceToCoordinate(d.a.price);
        const x2 = chart.timeScale().logicalToCoordinate(d.b.idx as Logical);
        const y2 = candles.priceToCoordinate(d.b.price);
        if (x1 !== null && y1 !== null && x2 !== null && y2 !== null && x2 !== x1) {
          dist = Math.abs(y1 + ((y2 - y1) * (x - x1)) / (x2 - x1) - y);
        }
      }
      if (dist < (touch ? 20 : 8)) return di;
    }
    return -1;
  }
  // Select one drawing INSTANCE by index (null clears).
  function selectDrawingIndex(di: number | null) {
    S.selectedIdx = di;
    S.selectedId = di === null ? null : (S.drawings[di]?.id ?? null);
    if (S.selectedId === null) S.selectedIdx = null;
  }

  // Bar slot for a persisted/cursor time on the loaded data:
  // future times extrapolate to their future slot (Dec 23
  // 2026, never clamp to the live bar), loaded times keep
  // the nearest-candle match.
  function idxForTime(time: number): number {
    return (
      futureIdxAtEpoch(S.dataEpochs, time, TF_SECS[S.tf]) ??
      nearestIdx(S.dataEpochs, time)
    );
  }

  function remapIdx(d: LocalDrawing) {
    for (const an of d.type === "h" || !d.b ? [d.a] : [d.a, d.b]) {
      an.idx = idxForTime(an.time);
    }
  }

  // ---- RSI pane (Dec 24 2026, backlog R1-R5) ----
  // White Wilder-14 RSI + yellow 14-period average, computed
  // client-side from the loaded closes (rsi.ts). The pane is
  // a second small chart time-synced to the main chart: same
  // logical range, same bar slots (warmup prefix and future
  // projection ride as whitespace), same right-axis width,
  // autoscaled range, 20/50/80 guides, normal background
  // (no shading, Tony Dec 24). Dates move to the RSI pane's
  // time axis while it is expanded; the main time axis hides.
  const RSI_COLOR = "#ffffff";
  const RSI_AVG_COLOR = "#ffeb3b";
  function rsiPoints(values: (number | null)[]) {
    return S.data.map((c, i) => {
      const value = values[i];
      return value === null || value === undefined
        ? { time: c.time as unknown as UTCTimestamp }
        : { time: c.time as unknown as UTCTimestamp, value };
    });
  }
  function rsiFuturePoints() {
    const liveBar = S.data[S.data.length - 1];
    if (!liveBar) return [];
    return futureBarTimes(
      liveBar.time,
      candleEpoch(liveBar),
      TF_SECS[S.tf],
    ).map((time) => ({ time: time as unknown as UTCTimestamp }));
  }
  // Recompute both lines from the loaded closes and push
  // them to the pane chart when it exists. Called on dataset
  // apply, pane mount, and toggle flips; the 1s tick uses
  // updateRsiLive instead (last point only).
  function syncRsiSeries() {
    if (!S.toggles.rsi) return;
    const closes = S.data.map((c) => c.close);
    S.rsiValues = computeRsi(closes);
    S.rsiAvgValues = computeRsiAvg(S.rsiValues);
    if (S.rsiFutureSeries) S.rsiFutureSeries.setData([]);
    if (S.rsiSeries) S.rsiSeries.setData(rsiPoints(S.rsiValues));
    if (S.rsiAvgSeries) {
      S.rsiAvgSeries.setData(rsiPoints(S.rsiAvgValues));
      S.rsiAvgSeries.applyOptions({ visible: S.toggles.rsiAvg });
    }
    if (S.rsiFutureSeries)
      S.rsiFutureSeries.setData(rsiFuturePoints());
  }
  // Live candle: RSI/Avg move with the tick (backlog
  // decision 2, Tony picked live). Recompute is O(bars) on
  // ~500 closes, nothing; only the last point pushes.
  function updateRsiLive() {
    if (!S.toggles.rsi || S.data.length === 0) return;
    const closes = S.data.map((c) => c.close);
    S.rsiValues = computeRsi(closes);
    S.rsiAvgValues = computeRsiAvg(S.rsiValues);
    const liveBar = S.data[S.data.length - 1];
    if (!liveBar) return;
    const time = liveBar.time as unknown as UTCTimestamp;
    const rsi = lastRsiValue(S.rsiValues);
    const avg = lastRsiValue(S.rsiAvgValues);
    try {
      if (S.rsiSeries)
        S.rsiSeries.update(rsi === null ? { time } : { time, value: rsi });
      if (S.rsiAvgSeries)
        S.rsiAvgSeries.update(avg === null ? { time } : { time, value: avg });
    } catch {
      // A dataset swap mid-tick can leave the series a bar
      // behind; the dataset effect re-syncs with setData.
      debugLog("rsi-live-update-skipped", `${S.symbol} ${S.tf}`);
    }
  }
  function syncRsiRange(range: { from: number; to: number } | null) {
    if (!range || !S.rsiChart || rsiSyncingRef.current) return;
    const current = S.rsiChart.timeScale().getVisibleLogicalRange();
    if (
      current &&
      Math.abs(current.from - range.from) < 1e-6 &&
      Math.abs(current.to - range.to) < 1e-6
    )
      return;
    rsiSyncingRef.current = true;
    try {
      S.rsiChart.timeScale().setVisibleLogicalRange(range);
    } catch {
      /* pane mid-mount; create effect re-syncs */
    }
    rsiSyncingRef.current = false;
  }
  // Legend + collapsed-strip readout + RSI crosshair, driven
  // from paint() so cursor, tick, and dataset changes all
  // land in one place. The legend by the collapse icon
  // shows only while the cursor is up, reading the cursor
  // bar (both panes); at rest it is hidden and the
  // right-axis pills carry the live values (Tony Dec 24
  // 2026). The collapsed strip always shows the live
  // value. DOM text/display only, never a re-render per
  // cursor move.
  function paintRsiReadout(showCursor: boolean) {
    if (!S.toggles.rsi) return;
    const current = lastRsiValue(S.rsiValues);
    const currentAvg = lastRsiValue(S.rsiAvgValues);
    rsiReadoutRef.current = { rsi: current, avg: currentAvg };
    // Free RSI cursor (Tony Dec 24 2026): a cursor driven
    // from the RSI pane carries its own vertical value
    // (mouse hover transient, touch sticky stored); a
    // main-pane cursor carries none and the RSI pane keeps
    // reading the cursor bar's RSI. Horizontal is the
    // snapped bar slot either way (rsi.ts rsiCursorTarget).
    const freeValue =
      S.rsiCursorValue ??
      (!S.mouseCursor ? (S.sticky?.rsiValue ?? null) : null);
    const target = rsiCursorTarget({
      showCursor,
      hoverIdx: S.hoverIdx,
      barCount: S.data.length,
      rsiValues: S.rsiValues,
      rsiAvgValues: S.rsiAvgValues,
      freeValue,
      currentRsi: current,
      currentAvg,
    });
    if (rsiLegendRef.current)
      rsiLegendRef.current.style.display =
        target.idx !== null ? "flex" : "none";
    if (rsiLegendValueRef.current)
      rsiLegendValueRef.current.textContent = formatRsi(target.legendRsi);
    if (rsiLegendAvgRef.current)
      rsiLegendAvgRef.current.textContent = formatRsi(target.legendAvg);
    if (rsiStripValueRef.current)
      rsiStripValueRef.current.textContent = formatRsi(current);
    if (rsiStripAvgRef.current)
      rsiStripAvgRef.current.textContent = formatRsi(currentAvg);
    // Vertical cursor line through the RSI pane at the same
    // bar; horizontal line + axis label at the free value
    // when driven from the RSI pane, axis label at the
    // bar's RSI (no horizontal line, on-line marker) when
    // driven from the main pane. Change-only:
    // setCrosshairPosition fires a crosshair event, and
    // pushing it every paint would loop
    // paint -> event -> scheduleDraw -> paint forever.
    if (S.rsiChart && S.rsiSeries) {
      const bar = target.idx !== null ? S.data[target.idx] : undefined;
      const last = S.data[S.data.length - 1];
      // Future slot: date it by extrapolation in the live
      // bar's time format, like the future whitespace, so
      // the free cursor stands there too (legend blanks).
      const time =
        bar?.time ??
        (target.idx !== null && last
          ? futureBarTimes(
              last.time,
              epochAtBarIdx(S.dataEpochs, S.data.length - 1, TF_SECS[S.tf]),
              TF_SECS[S.tf],
              target.idx - (S.data.length - 1),
            ).at(-1)
          : undefined);
      const key =
        time !== undefined && target.crosshairValue !== null
          ? `${target.idx}:${String(time)}:${target.crosshairValue.toFixed(4)}:${target.free ? 1 : 0}`
          : "";
      if (target.free !== rsiCrosshairFreeRef.current) {
        rsiCrosshairFreeRef.current = target.free;
        try {
          S.rsiChart.applyOptions({
            crosshair: {
              vertLine: {
                visible: true,
                labelVisible: true,
                color: "rgba(255,255,255,0.35)",
                style: LineStyle.Dashed,
                width: 1,
              },
              horzLine: {
                visible: target.free,
                labelVisible: true,
                color: "rgba(255,255,255,0.35)",
                style: LineStyle.Dashed,
                width: 1,
              },
            },
          });
          S.rsiSeries.applyOptions({
            crosshairMarkerVisible: !target.free,
          });
        } catch {
          /* pane mid-mount */
        }
      }
      if (key !== rsiCrosshairKeyRef.current) {
        rsiCrosshairKeyRef.current = key;
        rsiSyncingRef.current = true;
        try {
          if (time !== undefined && target.crosshairValue !== null) {
            S.rsiChart.setCrosshairPosition(
              target.crosshairValue,
              time as unknown as UTCTimestamp,
              S.rsiSeries,
            );
          } else {
            S.rsiChart.clearCrosshairPosition();
          }
        } catch {
          /* pane mid-mount */
        }
        rsiSyncingRef.current = false;
      }
    } else {
      rsiCrosshairKeyRef.current = "";
      rsiCrosshairFreeRef.current = null;
    }
  }
  // Wheel zoom/pan shared by the main chart and the RSI pane
  // (backlog R4): right-anchored zoom, shift+wheel pans,
  // ctrl+wheel anchors on the bar under the cursor, TV
  // magnitude, 4..500 bar caps. x is relative to the pane's
  // left edge; both panes share that edge, so the anchor
  // math is identical. Always drives the main chart; the RSI
  // pane follows through range sync.
  function wheelZoom(e: WheelEvent, el: HTMLElement) {
    const chart = S.chart;
    if (!chart) return;
    debugLog("wheel", `xy=${fmtDebugXY(e.clientX, e.clientY)} d=${fmtDebugXY(e.deltaX, e.deltaY)} mode=${e.deltaMode} ctrl=${e.ctrlKey ? 1 : 0} shift=${e.shiftKey ? 1 : 0}`);
    e.preventDefault();
    e.stopPropagation();
    const r = chart.timeScale().getVisibleLogicalRange();
    if (!r || S.data.length === 0) return;
    const wdt = r.to - r.from;
    const unit = e.deltaMode === 1 ? 32 : e.deltaMode === 2 ? 120 : 1;
    const px = Math.max(-100, Math.min(100, (e.deltaY || e.deltaX) * unit));
    if (px === 0) return;
    if (e.shiftKey) {
      const pan = (-wdt * 0.1 * px) / 100;
      chart.timeScale().setVisibleLogicalRange({ from: r.from + pan, to: r.to + pan });
      return;
    }
    const nw = Math.max(4, Math.min(500, wdt * Math.pow(1.1, px / 100)));
    if (e.ctrlKey || S.ctrl) {
      const rect = el.getBoundingClientRect();
      // True fractional anchor, future slots included
      // (Dec 23 2026): zooming while projected keeps the
      // future bar under the cursor.
      const logical = fractionalLogicalAt(e.clientX - rect.left);
      const anchor =
        logical === null
          ? r.to
          : Math.max(
              -0.5,
              Math.min(S.data.length - 1 + FUTURE_BARS + 0.5, logical),
            );
      const frac = (anchor - r.from) / wdt;
      const from = anchor - frac * nw;
      chart.timeScale().setVisibleLogicalRange({ from, to: from + nw });
      return;
    }
    chart.timeScale().setVisibleLogicalRange({ from: r.to - nw, to: r.to });
  }

  // ---- chart init (core createChart options) ----
  useEffect(() => {
    const el = chartElRef.current;
    if (!el) return;
    const theme = S.theme;
    const chart = createChart(el, {
      layout: {
        background: { color: "transparent" },
        textColor: hex(theme, "text"),
      },
      grid: {
        vertLines: { color: hex(theme, "grid") },
        horzLines: { visible: false },
      },
      rightPriceScale: {
        mode: PriceScaleMode.Logarithmic,
        // Wider axis for the two-line current-price label
        // (Tony Dec 20 2026: countdown inside the price axis
        // "even if it takes more chart real estate"): 78px
        // on every timeframe so the pane never jumps width
        // switching TF; the box hugs its longer line at the
        // library label geometry (Dec 21 screenshot), and a
        // weekly countdown shrinks a font step to fit. Long
        // prices still widen the axis past the minimum.
        minimumWidth: 78,
        // Tighter default vertical margins (Tony Dec 19 2026):
        // library default top 20% / bottom 10% wastes pane
        // height; 5%/5% makes candles taller, wicks still clear
        // of the header/footer. Core createChart same values.
        scaleMargins: { top: 0.05, bottom: 0.05 },
      },
      crosshair: {
        horzLine: { visible: false, labelVisible: false },
        vertLine: { visible: false, labelVisible: false },
      },
      // Library long-tap tracking must die with the touch, not
      // survive to the next tap: OnNextTap (the default) kept a
      // stale crosshair point that the 30s refetch replayed as
      // a ghost TP/SL line after a still placing tap.
      trackingMode: { exitMode: TrackingModeExitMode.OnTouchEnd },
      handleScroll: {
        mouseWheel: false,
        pressedMouseMove: true,
        horzTouchDrag: true,
        vertTouchDrag: true,
      },
      handleScale: {
        mouseWheel: false,
        // Ours, 1:1 finger tracking (TV); library pinch
        // zoomed out ~22% for a halved finger distance.
        pinch: false,
        axisPressedMouseMove: true,
        axisDoubleClickReset: true,
      },
    });
    const series = chart.addCandlestickSeries({
      upColor: hex(theme, "candle_bull"),
      downColor: hex(theme, "candle_bear"),
      wickUpColor: hex(theme, "candle_bull"),
      wickDownColor: hex(theme, "candle_bear"),
      borderVisible: false,
      // Library last-value label off (Tony Dec 20 2026): it is
      // single-line only, and the current price now paints as
      // our two-line price-over-countdown box in the axis
      // stack (paint()). The dotted last-price line across
      // the pane stays (priceLineVisible default).
      lastValueVisible: false,
      // Core catalog precision (render() priceFormat): axis and
      // library price-line labels keep tiny-price decimals.
      priceFormat: {
        type: "price",
        precision: S.precision,
        minMove: 10 ** -S.precision,
      },
    });
    // Future projection whitespace series (Dec 23 2026):
    // whitespace-only, overlay price scale, nothing paints
    // and autoscale ignores it, but its points extend the
    // time scale (axis dates, grid, scroll) past the live
    // bar. Dataset effect feeds futureBarTimes per load.
    const futureSeries = chart.addLineSeries({
      priceScaleId: "future",
      lastValueVisible: false,
      priceLineVisible: false,
      crosshairMarkerVisible: false,
    });
    S.chart = chart;
    S.series = series;
    S.futureSeries = futureSeries;
    let clamping = false;
    chart.timeScale().subscribeVisibleLogicalRangeChange((range) => {
      if (range)
        debugLogThrottled(
          "range",
          "range",
          `from=${fmtDebugNum(range.from, 2)} to=${fmtDebugNum(range.to, 2)} width=${fmtDebugNum(range.to - range.from, 2)}`,
          120,
        );
      setScrolledBack(isScrolledBack(range, S.data.length));
      // RSI pane follows the main chart's time position
      // exactly (backlog R2), future projection included.
      syncRsiRange(range);
      scheduleDraw();
      scheduleHistoryRef.current(range);
      // Pinch cap, same bounds as wheel zoom: 4..500 bars wide
      // (deep zoom Dec 20 2026, 4 candles on screen).
      if (!range || clamping) return;
      const wdt = range.to - range.from;
      if (wdt >= 4 && wdt <= 500) return;
      const nw = Math.max(4, Math.min(500, wdt));
      const center = (range.from + range.to) / 2;
      clamping = true;
      chart.timeScale().setVisibleLogicalRange({ from: center - nw / 2, to: center + nw / 2 });
      clamping = false;
    });
    chart.timeScale().subscribeVisibleTimeRangeChange(scheduleDraw);
    chart.subscribeCrosshairMove((p) => {
      // Mouse only: the library fires this for touch too,
      // overwriting the touch-owned cursor with the finger's
      // absolute point during inspect/glide, after release, and
      // again when a refetch replays its stale tracking point
      // (ghost TP line). Pointer handlers own the touch cursor;
      // the guard is state-based (touch sets it, the next
      // mouse/pen pointer clears it), so no time window for a
      // late replay to outlive.
      if (S.touchActive || S.touchCrosshairGuard) {
        debugLog(
          "crosshair-ignored",
          `reason=${S.touchActive ? "touchActive" : "guard"} point=${p && p.point ? fmtDebugXY(p.point.x, p.point.y) : "-"} logical=${p && p.logical != null ? fmtDebugNum(p.logical, 2) : "-"}`,
        );
        return;
      }
      // TP/SL pick: inspect/tracking disabled. The library
      // crosshair (incl. tracking-point replays after a held
      // touch or on refetch) never writes the cursor while
      // picking; pointer handlers own the cursor alone.
      if (S.pricePick || S.drawAim) {
        debugLog(
          "crosshair-ignored",
          `reason=${S.pricePick ? "pricePick" : "drawAim"} point=${p && p.point ? fmtDebugXY(p.point.x, p.point.y) : "-"}`,
        );
        return;
      }
      debugLogThrottled(
        "crosshair",
        "crosshair",
        `point=${p && p.point ? fmtDebugXY(p.point.x, p.point.y) : "-"} logical=${p && p.logical != null ? fmtDebugNum(p.logical, 2) : "-"}`,
        250,
      );
      // Cursor driven from the main pane now: the RSI pane
      // drops any free value and reads the bar's RSI again.
      S.rsiCursorValue = null;
      S.mouseCursor = Boolean(p && p.point);
      if (S.sticky && !S.touchActive && !(p && p.point)) {
        S.hoverIdx = S.sticky.idx;
        const sr = S.data[S.sticky.idx];
        // Future sticky: readout blanks, no borrowed candle.
        ohlcTimeRef.current = null;
        showOhlc(sr ?? null);
        scheduleDraw();
        return;
      }
      // Horizontal snap (Dec 23 2026): hover bar is the
      // nearest bar-slot center from the true fractional
      // logical (p.logical is the library's ceil index,
      // biased a bar early), future slots included; cursor x
      // is that slot's center. In the price axis the cursor
      // stays at the pointer (clipped) and hover reads the
      // pane-edge bar, as before.
      const paneW = Math.max(0, el.clientWidth - S.axisW);
      const frac =
        p && p.point
          ? fractionalLogicalAt(Math.min(p.point.x, paneW))
          : null;
      S.hoverIdx =
        frac !== null && S.data.length > 0
          ? snapBarIdx(frac, S.data.length)
          : p && p.logical != null
            ? Math.round(p.logical)
            : null;
      const r =
        S.hoverIdx !== null ? S.data[S.hoverIdx] : undefined;
      // Future slot: no candle, OHLC blanks, no price snap.
      if (p && p.point) showOhlc(r ?? null);
      S.snapPrice = null;
      S.cursorY = p && p.point ? p.point.y : null;
      S.cursorX =
        p && p.point
          ? p.point.x > paneW || S.hoverIdx === null
            ? p.point.x
            : (xAtFractionalLogical(S.hoverIdx) ?? p.point.x)
          : null;
      if (r && p.point && !S.ctrl) {
        const levels: [string, number][] = [
          ["O", r.open],
          ["H", r.high],
          ["L", r.low],
          ["C", r.close],
          ["M", (r.open + r.close) / 2],
        ];
        let best: [string, number] | null = null;
        let bd = 1e9;
        for (const [lab, pr] of levels) {
          const y = series.priceToCoordinate(pr);
          if (y !== null && Math.abs(y - p.point.y) < bd) {
            bd = Math.abs(y - p.point.y);
            best = [lab, pr];
          }
        }
        if (best && bd < 14) {
          S.snapLabel = best[0];
          S.snapPrice = best[1];
        }
      }
      scheduleDraw();
    });
    // Price-axis watch (batch 1, core startAxisWatch): axis
    // drag / vertical pan rescales price with no library
    // event, so overlays lagged/jumped until the next redraw.
    // While a pointer is down (+ settle frames for double-
    // click reset/autoscale), probe the price at pane top
    // each frame and repaint only when it moved. Idle: no loop.
    const axisPointers = new Set<number>();
    let axisRaf = 0;
    let axisSentinel: number | null = null;
    let axisStable = 0;
    const axisStep = () => {
      axisRaf = 0;
      const top = series.coordinateToPrice(0);
      if (
        top !== null &&
        axisSentinel !== null &&
        Math.abs(top / axisSentinel - 1) > 1e-9
      ) {
        axisStable = 0;
        draw();
      } else {
        axisStable++;
      }
      axisSentinel = top;
      if (axisPointers.size > 0 || axisStable < 3) {
        axisRaf = requestAnimationFrame(axisStep);
      }
    };
    const startAxisWatch = (id?: number) => {
      if (id !== undefined) axisPointers.add(id);
      axisStable = 0;
      if (!axisRaf) axisRaf = requestAnimationFrame(axisStep);
    };
    const axisDown = (e: PointerEvent) => startAxisWatch(e.pointerId);
    const axisUp = (e: PointerEvent) => {
      axisPointers.delete(e.pointerId);
      startAxisWatch();
    };
    const axisDbl = () => startAxisWatch();
    el.addEventListener("pointerdown", axisDown);
    window.addEventListener("pointerup", axisUp);
    window.addEventListener("pointercancel", axisUp);
    el.addEventListener("dblclick", axisDbl);
    const ro = new ResizeObserver(() => {
      chart.resize(el.clientWidth, el.clientHeight);
      debugLog("resize", `chart=${el.clientWidth}x${el.clientHeight} view=${window.innerWidth}x${window.innerHeight} dpr=${window.devicePixelRatio}`);
      scheduleDraw();
    });
    ro.observe(el);
    // Wheel zoom/pan (ADR 8, core wheel-navigation): shared
    // with the RSI pane through wheelZoom above; behavior
    // unchanged from the inline handler it replaces.
    const onWheel = (e: WheelEvent) => wheelZoom(e, el);
    el.addEventListener("wheel", onWheel, { passive: false, capture: true });
    return () => {
      el.removeEventListener("wheel", onWheel, { capture: true });
      el.removeEventListener("pointerdown", axisDown);
      window.removeEventListener("pointerup", axisUp);
      window.removeEventListener("pointercancel", axisUp);
      el.removeEventListener("dblclick", axisDbl);
      if (axisRaf) cancelAnimationFrame(axisRaf);
      ro.disconnect();
      chart.remove();
      S.chart = null;
      S.series = null;
      S.futureSeries = null;
      S.priceLines.clear();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // ---- dataset -> chart (core loadTf: drawings remap by anchor time) ----
  useEffect(() => {
    const payload = chartQuery.data;
    if (!payload || !S.chart || !S.series) return;
    const prevKey = prevKeyRef.current;
    const prevN = S.data.length;
    S.theme = payload.theme;
    S.precision = payload.precision;
    S.symbol = payload.symbol;
    S.tf = payload.tf;
    // History prepend: a chunk payload already contains
    // merged rows; a base refetch (toggle/bar close) gets
    // older rows re-merged so loaded history never collapses
    // back to 180, then recomputes selected groups over the
    // merged set. Range/hover shift only by net new bars in
    // the pane (chunk 180->360 shifts 180; toggle re-merge
    // 360->360 shifts 0). Opens/FVG/trend anchors resolve by
    // epoch below, never by a payload idx from another row
    // set (double-shifted Opens ticks, Tony Dec 21 2026).
    let rows = payload.dataset.data;
    const hist = historyRef.current;
    if (hist?.key === `${payload.symbol}:${payload.tf}` && hist.olderRows.length > 0) {
      const merged = mergeHistoryRows(rows, hist.olderRows);
      if (merged.added > 0) {
        rows = merged.rows;
        recomputeHistoryRows(rows, payload);
      }
    }
    const historyShift = netHistoryShift(
      Boolean(
        prevKey &&
          prevKey.symbol === payload.symbol &&
          prevKey.tf === payload.tf,
      ),
      prevN,
      rows.length,
    );
    S.dataset = payload.dataset;
    // Copy: the 1s tick mutates the live candle in place and
    // must not write into the query cache payload.
    S.data = rows.map((c) => ({ ...c }));
    // Batch 3 precompute, lazy indicators edition: epochs
    // always (cursor/drawings need them); midpoint dots only
    // while selected (cached per symbol/tf/barKey); FVG/trend
    // anchor indexes only for groups core computed.
    S.dataEpochs = S.data.map(candleEpoch);
    S.barKey =
      payload.dataset.barKey ??
      `${S.data.length}:${S.data[S.data.length - 2]?.time ?? ""}`;
    S.midDots = S.midDotsCache.ensure(
      S.toggles.midpoints,
      payload.symbol,
      payload.tf,
      midDotsKey(S.barKey, S.data.length, S.data[0] ? candleEpoch(S.data[0]) : 0),
      S.data,
    );
    const computed = payload.dataset.computedIndicators ?? [
      "fvg",
      "opens",
    ];
    const epochOf = (time: string | number) =>
      typeof time === "number" ? time : Date.parse(time) / 1000;
    S.fvgIdx = computed.includes("fvg")
      ? S.dataset.fvg.map((b) => ({
          start: exactIdx(S.dataEpochs, epochOf(b.start)),
          end: exactIdx(S.dataEpochs, epochOf(b.end)),
        }))
      : [];
    S.trendIdx = computed.includes("trends")
      ? S.dataset.lines.map((L) => ({
          x1: exactIdx(S.dataEpochs, epochOf(L.x1)),
          x2: exactIdx(S.dataEpochs, epochOf(L.x2)),
        }))
      : [];
    S.openIdx = computed.includes("opens")
      ? resolveOpenIndexes(S.dataset.opens, S.dataEpochs)
      : [];
    const theme = payload.theme;
    S.chart.applyOptions({
      layout: { textColor: hex(theme, "text") },
      grid: { vertLines: { color: hex(theme, "grid") } },
    });
    S.series.applyOptions({
      upColor: hex(theme, "candle_bull"),
      downColor: hex(theme, "candle_bear"),
      wickUpColor: hex(theme, "candle_bull"),
      wickDownColor: hex(theme, "candle_bear"),
      priceFormat: {
        type: "price",
        precision: payload.precision,
        minMove: 10 ** -payload.precision,
      },
    });
    const key = `${payload.symbol}:${payload.tf}`;
    const range = S.chart.timeScale().getVisibleLogicalRange();
    // Future whitespace (Dec 23 2026): clear first so a TF
    // switch never mixes ISO-date and epoch times in the
    // time scale, then candles, then the future slots from
    // the new live bar. Range captured above is re-applied
    // below, so the transient base-index change never moves
    // the view.
    S.futureSeries?.setData([]);
    S.series.setData(
      S.data.map((c) => ({
        time: c.time as unknown as UTCTimestamp,
        open: c.open,
        high: c.high,
        low: c.low,
        close: c.close,
      })),
    );
    const liveBar = S.data[S.data.length - 1];
    if (liveBar) {
      S.futureSeries?.setData(
        futureBarTimes(
          liveBar.time,
          candleEpoch(liveBar),
          TF_SECS[payload.tf],
        ).map((time) => ({ time: time as unknown as UTCTimestamp })),
      );
    }
    // RSI recomputes over the full loaded window (history
    // prepends included: the warmup convergence lands here).
    syncRsiSeries();
    for (const d of S.drawings) remapIdx(d);
    if (historyShift > 0) {
      if (S.hoverIdx !== null) S.hoverIdx += historyShift;
      if (!S.sticky && S.glideFrom)
        S.glideFrom.startLogical += historyShift;
    }
    if (prevKey && prevKey.symbol !== payload.symbol) {
      S.sticky = null;
    }
    if (S.sticky) {
      // Remap by bar-start time: a future sticky keeps its
      // future slot (extrapolated, Dec 23 2026), a loaded
      // sticky nearest-matches its candle. Logical is the
      // snapped integer slot, shifted with the idx.
      const best = idxForTime(S.sticky.time);
      const shift = best - S.sticky.idx;
      S.sticky.logical += shift;
      S.sticky.idx = best;
      // A TP/SL drag in flight re-projects from startLogical;
      // shift it with the cursor or the snap x jumps a bar.
      if (S.pickG.k === "drag") S.pickG.startLogical += shift;
      // Same for a normal-cursor glide in flight.
      if (S.glideFrom) S.glideFrom.startLogical += shift;
    }
    // Drawing aim survives a same-symbol refetch: cursor and
    // confirmed trend anchor 1 remap by anchor time like
    // drawings, drag origin shifts with the cursor. Symbol/TF
    // change cancels aiming in chooseSymbol/chooseTf, so an
    // aim reaching here is always the same view.
    if (S.drawAim) {
      const aim = S.drawAim;
      if (aim.first) aim.first.idx = idxForTime(aim.first.time);
      if (aim.cursor) {
        const best = idxForTime(aim.cursor.time);
        const shift = best - aim.cursor.idx;
        aim.cursor.logical += shift;
        aim.cursor.idx = best;
        if (S.drawG.k === "drag") S.drawG.startLogical += shift;
      }
    }
    if (S.fitKey !== key) {
      S.fitKey = key;
      if (
        prevKey &&
        prevKey.symbol === payload.symbol &&
        prevKey.tf !== payload.tf &&
        range &&
        prevN > 0
      ) {
        // TF switch preserves visible bar count + right offset
        // (Tony Dec 18, core loadTf).
        const wdt = Math.max(4, Math.min(500, range.to - range.from));
        const to = S.data.length + (range.to - prevN);
        S.chart.timeScale().setVisibleLogicalRange({ from: to - wdt, to });
      } else if (S.data.length > 0) {
        // Core initialRange() = Reset View range: mobile last
        // 60 bars, desktop last 180, latest + 2 right offset
        // (never fitContent over prepended history).
        S.chart
          .timeScale()
          .setVisibleLogicalRange(
            resetViewRange(isMobileRef.current, S.data.length),
          );
      }
    } else if (range) {
      S.chart
        .timeScale()
        .setVisibleLogicalRange(shiftRangeByAdded(range, historyShift));
    }
    prevKeyRef.current = { symbol: payload.symbol, tf: payload.tf };
    debugLog(
      "data-applied",
      `${payload.symbol} ${payload.tf} bars=${S.data.length} stale=${payload.stale ? 1 : 0} asOf=${payload.asOf} prev=${prevKey ? `${prevKey.symbol}:${prevKey.tf}` : "-"}`,
    );
    const last = S.data[S.data.length - 1];
    // New symbol/TF: OHLC resets to the new live candle even if a
    // hover was active on the old dataset.
    if (range === null && !S.sticky) S.hoverIdx = null;
    const stickyRow = S.sticky ? S.data[S.sticky.idx] : undefined;
    if (stickyRow) {
      ohlcTimeRef.current = null;
      showOhlc(stickyRow);
    } else if (S.sticky) {
      // Future sticky: readout blanks (Dec 23 2026).
      ohlcTimeRef.current = null;
      showOhlc(null);
    } else if (last && S.hoverIdx === null) {
      ohlcTimeRef.current = null;
      showOhlc(last);
    }
    // Armed before bars landed: seed the aim cursor center
    // now that the range is set.
    if (S.drawAim && !S.drawAim.cursor) seedAimCursor();
    draw();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chartQuery.data]);

  // ---- server drawings -> local (preserve unsaved temps,
  // active drag, and dirty local edits a stale snapshot
  // would undo; drawmerge.ts) ----
  useEffect(() => {
    const rows = drawingsQuery.data?.drawings;
    if (!rows || S.drag || S.rayDrag) return;
    const prevDrawings = S.drawings;
    const prevSelectedIdx = S.selectedIdx;
    const prevCandidateIdx = S.candidateIdx;
    const dirty = new Set(
      [...S.dirtyDrawings]
        .filter(([, sym]) => sym === symbol)
        .map(([id]) => id),
    );
    const merged = mergeServerDrawings(
      S.drawings,
      rows,
      dirty,
      (r: ServerDrawing): LocalDrawing => ({
        id: r.id,
        type: r.type,
        a: { idx: 0, price: r.aPrice, time: r.aTime },
        b:
          r.bTime !== null && r.bPrice !== null
            ? { idx: 0, price: r.bPrice, time: r.bTime }
            : undefined,
      }),
    );
    for (const id of merged.confirmed) S.dirtyDrawings.delete(id);
    S.drawings = merged.drawings;
    for (const d of S.drawings) remapIdx(d);
    // Re-find selection/candidate instances across the merge
    // by type+anchors, never id alone (duplicate h/t ids).
    const reSel = reselectDrawingIndex(
      prevDrawings,
      prevSelectedIdx,
      S.drawings,
    );
    if (reSel >= 0) S.selectedIdx = reSel;
    const reCand = reselectDrawingIndex(
      prevDrawings,
      prevCandidateIdx,
      S.drawings,
    );
    if (reCand >= 0) S.candidateIdx = reCand;
    if (
      S.selectedId !== null &&
      !S.drawings.some((d) => d.id === S.selectedId)
    ) {
      selectDrawingIndex(null);
    }
    syncCount();
    draw();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [drawingsQuery.data, chartQuery.data]);

  useEffect(() => {
    S.toggles = toggles;
    // Toggle-on midpoints compute from bars already loaded
    // (cache hit inside the period); server groups refetch
    // through the chart query key above.
    if (S.data.length > 0) {
      S.midDots = S.midDotsCache.ensure(
        toggles.midpoints,
        S.symbol,
        S.tf,
        midDotsKey(S.barKey, S.data.length, S.data[0] ? candleEpoch(S.data[0]) : 0),
        S.data,
      );
    }
    // RSI/Avg flips compute from bars already loaded; no
    // refetch (client-side like midpoints).
    syncRsiSeries();
    draw();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [toggles]);

  // RSI pane expanded = RSI on, not collapsed, not picking
  // (backlog R2: the pane hides during TP/SL and exit-ray
  // picking, then returns). Dates sit at the bottom: the
  // main time axis hides while the RSI pane owns them.
  const rsiExpanded =
    toggles.rsi && !rsiCollapsed && exitPick === null && pricePick === null;
  rsiExpandedRef.current = rsiExpanded;
  useEffect(() => {
    S.chart?.applyOptions({ timeScale: { visible: !rsiExpanded } });
    scheduleDraw();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rsiExpanded]);

  // RSI history warmup, eventually consistent (Tony Dec 24
  // 2026): first paint uses the normal window; once it has
  // settled, background history chunks (the existing
  // left-edge loader, cached, one at a time) deepen the
  // window to ~500 bars and RSI recomputes over all of it,
  // converging to TradingView's value. Only while RSI is on,
  // so startup with RSI off is untouched. Each landed chunk
  // re-runs this effect for the next; exhausted/capped or a
  // failed chunk (loader backoff + notice) stops the chain.
  useEffect(() => {
    if (!pageVisible) return;
    const payload = chartQuery.data;
    if (!payload || payload.symbol !== symbol || payload.tf !== tf) return;
    if (S.symbol !== symbol || S.tf !== tf) return;
    const hist = historyRef.current;
    const exhausted = Boolean(
      hist?.key === `${symbol}:${tf}` && (hist.exhausted || hist.capped),
    );
    if (
      !shouldWarmupRsi({
        enabled: toggles.rsi,
        loaded: S.data.length,
        exhausted,
      })
    )
      return;
    const timer = window.setTimeout(() => {
      debugLog("rsi-warmup", `${symbol} ${tf} loaded=${S.data.length}`);
      void loadOlderHistory();
    }, 700);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [toggles.rsi, chartQuery.data, symbol, tf, pageVisible]);

  // RSI pane chart mount (backlog R2/R4): created only while
  // expanded, destroyed on collapse/pick/off. Library handles
  // the 0-100 scale, axis labels, current-value pills, and
  // mouse-drag pan (range syncs back to the main chart);
  // wheel, touch pan/pinch/inspect are ours below so taps
  // there never draw and pinch tracks 1:1 like the main pane.
  useEffect(() => {
    if (!rsiExpanded) return;
    const el = rsiElRef.current;
    if (!el) return;
    const theme = S.theme;
    const chart = createChart(el, {
      layout: {
        background: { color: "transparent" },
        textColor: hex(theme, "text"),
      },
      grid: {
        vertLines: { color: hex(theme, "grid") },
        horzLines: { visible: false },
      },
      rightPriceScale: {
        mode: PriceScaleMode.Normal,
        // Matched to the main price axis in paint() so bar
        // slots align; 78 is the main axis minimum.
        minimumWidth: Math.max(78, S.axisW),
        scaleMargins: { top: 0.08, bottom: 0.08 },
        // Autoscaled to the visible bars (provider below,
        // Tony Dec 24 2026: fixed 0-100 smushed the line);
        // axis drag must not rescale it by hand.
        autoScale: true,
      },
      crosshair: {
        // Normal, never Magnet (the library default): Magnet
        // snaps the horizontal line/label to the series
        // value at the cursor bar, which is exactly the
        // snap Tony asked to drop in this pane. Normal keeps
        // it at the free pointer/finger value paint pushes.
        mode: CrosshairMode.Normal,
        // Vertical line + date label on the RSI time axis.
        // Horizontal line + axis label at the free cursor
        // value while driven from this pane; paint flips
        // horzLine visible on origin change (free cursor),
        // main-pane cursor keeps label-only at the bar RSI.
        vertLine: {
          visible: true,
          labelVisible: true,
          color: "rgba(255,255,255,0.35)",
          style: LineStyle.Dashed,
          width: 1,
        },
        horzLine: {
          visible: false,
          labelVisible: true,
          color: "rgba(255,255,255,0.35)",
          style: LineStyle.Dashed,
          width: 1,
        },
      },
      trackingMode: { exitMode: TrackingModeExitMode.OnTouchEnd },
      handleScroll: {
        mouseWheel: false,
        pressedMouseMove: true,
        // Touch pan/pinch/inspect are ours (below); the
        // library must not fight them or track a ghost cursor.
        horzTouchDrag: false,
        vertTouchDrag: false,
      },
      handleScale: {
        mouseWheel: false,
        pinch: false,
        axisPressedMouseMove: false,
        axisDoubleClickReset: false,
      },
    });
    // Vertical autoscale (Tony Dec 24 2026): visible bars'
    // RSI/Avg range with padding, always spanning at least
    // the 20-80 guides plus a small margin so both guides
    // stay visible, expanding past a guide only when the
    // data does (rsi.ts). The line spreads as much as that
    // allows instead of smushing mid-pane on a fixed 0-100
    // axis. Axis labels and last-value pills stay true RSI
    // values; the provider re-runs on pan/zoom/tick like
    // any autoscale.
    const autoScale = {
      autoscaleInfoProvider: () => {
        const range =
          chart.timeScale().getVisibleLogicalRange() ??
          S.chart?.timeScale().getVisibleLogicalRange() ??
          null;
        return {
          priceRange: rsiVisibleScaleRange(
            S.rsiValues,
            S.toggles.rsiAvg ? S.rsiAvgValues : null,
            range?.from ?? 0,
            range?.to ?? S.rsiValues.length - 1,
          ),
        };
      },
    };
    const avgSeries = chart.addLineSeries({
      color: RSI_AVG_COLOR,
      lineWidth: 1,
      priceLineVisible: false,
      crosshairMarkerVisible: false,
      priceFormat: { type: "price", precision: 2, minMove: 0.01 },
      ...autoScale,
    });
    const series = chart.addLineSeries({
      color: RSI_COLOR,
      lineWidth: 1,
      priceLineVisible: false,
      crosshairMarkerVisible: true,
      crosshairMarkerRadius: 3,
      priceFormat: { type: "price", precision: 2, minMove: 0.01 },
      ...autoScale,
    });
    // Guides at their true values, no shading, normal
    // background (Tony Dec 24 2026): 20/80 grey dashed and
    // more visible (special), 50 transparent grey dashed.
    // 30/70 removed same day (Tony: "I don't care for the
    // 30/70"). The autoscale range always includes 20 and
    // 80, so both guides are always on-pane.
    for (const [guide, color] of [
      [20, "rgba(120,123,134,0.85)"],
      [50, "rgba(120,123,134,0.22)"],
      [80, "rgba(120,123,134,0.85)"],
    ] as [number, string][]) {
      series.createPriceLine({
        price: guide,
        color,
        lineWidth: 1,
        lineStyle: LineStyle.Dashed,
        axisLabelVisible: false,
        title: "",
      });
    }
    const futureSeries = chart.addLineSeries({
      priceScaleId: "rsi-future",
      lastValueVisible: false,
      priceLineVisible: false,
      crosshairMarkerVisible: false,
    });
    S.rsiChart = chart;
    S.rsiSeries = series;
    S.rsiAvgSeries = avgSeries;
    S.rsiFutureSeries = futureSeries;
    S.rsiAxisW = Math.max(78, S.axisW);
    // Fresh chart has no crosshair: force paint to re-push
    // position + free/snap style instead of trusting the
    // previous mount's change-only keys.
    rsiCrosshairKeyRef.current = "";
    rsiCrosshairFreeRef.current = null;
    syncRsiSeries();
    const mainRange = S.chart?.timeScale().getVisibleLogicalRange();
    if (mainRange) syncRsiRange(mainRange);
    chart.timeScale().subscribeVisibleLogicalRangeChange((range) => {
      // Mouse-drag pan on the RSI pane drives the main chart
      // (backlog R4); echoes of main->RSI sync are guarded
      // and equal ranges never re-push (sync loop guard).
      if (!range || rsiSyncingRef.current || !S.chart) return;
      const mainRange = S.chart.timeScale().getVisibleLogicalRange();
      if (
        mainRange &&
        Math.abs(mainRange.from - range.from) < 1e-6 &&
        Math.abs(mainRange.to - range.to) < 1e-6
      )
        return;
      rsiSyncingRef.current = true;
      S.chart.timeScale().setVisibleLogicalRange(range);
      rsiSyncingRef.current = false;
      scheduleDraw();
    });
    chart.subscribeCrosshairMove((p) => {
      // Mouse hover in the RSI pane moves the shared cursor:
      // vertical line snapped to the bar center + OHLC +
      // legend read that bar in both panes (TV), vertical
      // position free at the pointer's own RSI value, no
      // snap to RSI/Avg (Tony Dec 24 2026). Touch/
      // programmatic sync never writes it: touch inspect is
      // ours below, paint sync is guarded.
      if (rsiSyncingRef.current || S.touchActive || S.touchCrosshairGuard)
        return;
      if (S.pricePick || S.drawAim) return;
      if (!p || !p.point) {
        // Left the pane: back to the sticky cursor (its
        // stored free value included) or the live bar, like
        // leaving the main pane.
        S.rsiCursorValue = null;
        if (S.mouseCursor) {
          S.mouseCursor = false;
          if (S.sticky) {
            S.hoverIdx = S.sticky.idx;
            showOhlc(S.data[S.sticky.idx] ?? null);
          } else {
            clearCursorToLive();
          }
          scheduleDraw();
        }
        return;
      }
      const paneW = Math.max(0, el.clientWidth - S.axisW);
      const frac = fractionalLogicalAt(Math.min(p.point.x, paneW));
      if (frac === null || S.data.length === 0) return;
      const idx = snapBarIdx(frac, S.data.length);
      const value = clampRsiCursorValue(series.coordinateToPrice(p.point.y));
      // Same bar + same free value as the last event (incl.
      // the echo of paint's setCrosshairPosition): nothing
      // to move, no repaint. Vertical-only moves repaint.
      if (
        S.mouseCursor &&
        S.hoverIdx === idx &&
        S.cursorY === null &&
        value !== null &&
        S.rsiCursorValue !== null &&
        Math.abs(S.rsiCursorValue - value) < 0.001
      )
        return;
      S.mouseCursor = true;
      S.rsiCursorValue = value;
      S.hoverIdx = idx;
      S.cursorX =
        p.point.x > paneW
          ? p.point.x
          : (xAtFractionalLogical(S.hoverIdx) ?? p.point.x);
      // Horizontal line belongs to the hovered pane: the
      // main pane shows vertical only while hovering RSI.
      S.cursorY = null;
      S.snapPrice = null;
      S.snapLabel = "";
      const row = S.data[S.hoverIdx];
      showOhlc(row ?? null);
      scheduleDraw();
    });
    // Touch on the RSI pane (backlog R4): one finger drags
    // time (both panes), pinch zooms 1:1, long-press inspect
    // cursor reads RSI/Avg at the finger bar, sticky-up drag
    // glides the cursor relative like the main pane, still
    // tap clears a sticky cursor and otherwise does nothing.
    // Taps there never place or select a drawing. Vertical
    // is free at the finger's RSI value, horizontal snaps
    // to the bar center (Tony Dec 24 2026 free cursor).
    const rt = rsiTouchRef.current;
    const clearRsiLp = () => {
      if (rt.lpTimer !== null) {
        window.clearTimeout(rt.lpTimer);
        rt.lpTimer = null;
      }
    };
    const rsiValueAtClientY = (clientY: number): number | null => {
      const rect = el.getBoundingClientRect();
      const y = Math.max(
        0,
        Math.min(el.clientHeight, clientY - rect.top),
      );
      return clampRsiCursorValue(series.coordinateToPrice(y));
    };
    const setRsiStickyCursor = (idx: number, rsiValue: number) => {
      const live = S.data[S.data.length - 1];
      S.sticky = {
        idx,
        logical: idx,
        time: epochAtBarIdx(S.dataEpochs, idx, TF_SECS[S.tf]),
        price: S.sticky?.price ?? live?.close ?? 0,
        snapLabel: "",
        snapPrice: null,
        rsiValue,
      };
      S.rsiCursorValue = null;
      S.hoverIdx = idx;
      S.cursorX = xAtFractionalLogical(idx);
      S.cursorY = S.series
        ? S.series.priceToCoordinate(S.sticky.price)
        : null;
      S.snapPrice = null;
      S.snapLabel = "";
      showOhlc(S.data[idx] ?? null);
      scheduleDraw();
    };
    const rsiCursorAtPoint = (clientX: number, clientY: number) => {
      const rect = el.getBoundingClientRect();
      const paneW = Math.max(0, el.clientWidth - S.axisW);
      const frac = fractionalLogicalAt(
        Math.min(clientX - rect.left, paneW),
      );
      if (frac === null || S.data.length === 0) return;
      const idx = snapBarIdx(frac, S.data.length);
      const value =
        rsiValueAtClientY(clientY) ?? S.sticky?.rsiValue ?? 50;
      setRsiStickyCursor(idx, value);
    };
    const onRsiPointerDown = (e: PointerEvent) => {
      if (e.pointerType !== "touch") return;
      debugLog("rsi-pointerdown", debugEventDetail(e));
      S.touchActive = true;
      S.touchCrosshairGuard = true;
      S.mouseCursor = false;
      lastTouchAtRef.current = Date.now();
      rt.pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      if (rt.pointers.size === 2) {
        clearRsiLp();
        const pts = [...rt.pointers.values()];
        const p0 = pts[0] as { x: number; y: number };
        const p1 = pts[1] as { x: number; y: number };
        const range = S.chart?.timeScale().getVisibleLogicalRange();
        const rect = el.getBoundingClientRect();
        if (range) {
          const midX = (p0.x + p1.x) / 2;
          const anchor =
            fractionalLogicalAt(midX - rect.left) ??
            (range.from + range.to) / 2;
          rt.pinch = {
            dist: Math.max(24, Math.hypot(p1.x - p0.x, p1.y - p0.y)),
            midX,
            from: range.from,
            width: range.to - range.from,
            anchor,
            frac: (anchor - range.from) / (range.to - range.from),
          };
          rt.mode = "pinch";
        }
        return;
      }
      if (rt.pointers.size > 2) return;
      rt.startX = e.clientX;
      rt.startY = e.clientY;
      rt.moved = false;
      rt.downAt = Date.now();
      rt.startRange =
        S.chart?.timeScale().getVisibleLogicalRange() ?? null;
      rt.mode = S.sticky ? "glide" : "pan";
      rt.startStickyIdx = S.sticky?.idx ?? 0;
      rt.startStickyRsiValue = S.sticky
        ? (S.sticky.rsiValue ?? S.rsiValues[S.sticky.idx] ?? null)
        : null;
      if (!S.sticky) {
        clearRsiLp();
        const { clientX, clientY } = e;
        rt.lpTimer = window.setTimeout(() => {
          rt.lpTimer = null;
          if (rt.mode !== "pan" || rt.moved || rt.pointers.size !== 1)
            return;
          rt.mode = "inspect";
          // Place at the finger's current point, not the
          // touch-down point it may have drifted from.
          const at = [...rt.pointers.values()][0] ?? {
            x: clientX,
            y: clientY,
          };
          debugLog(
            "rsi-longpress",
            `xy=${fmtDebugXY(at.x, at.y)}`,
          );
          rsiCursorAtPoint(at.x, at.y);
        }, 450);
      }
    };
    const onRsiPointerMove = (e: PointerEvent) => {
      if (e.pointerType !== "touch" || !rt.pointers.has(e.pointerId))
        return;
      rt.pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      lastTouchAtRef.current = Date.now();
      if (rt.mode === "pinch" && rt.pinch && S.chart) {
        const pts = [...rt.pointers.values()];
        if (pts.length < 2) return;
        const p0 = pts[0] as { x: number; y: number };
        const p1 = pts[1] as { x: number; y: number };
        const dist = Math.hypot(p1.x - p0.x, p1.y - p0.y);
        if (dist < 24) return;
        const midX = (p0.x + p1.x) / 2;
        const paneW = Math.max(1, el.clientWidth - S.axisW);
        const nw = Math.max(
          4,
          Math.min(500, (rt.pinch.width * rt.pinch.dist) / dist),
        );
        const frac = rt.pinch.frac + (midX - rt.pinch.midX) / paneW;
        const from = rt.pinch.anchor - frac * nw;
        e.preventDefault();
        S.chart.timeScale().setVisibleLogicalRange({ from, to: from + nw });
        scheduleDraw();
        return;
      }
      if (
        !rt.moved &&
        Math.hypot(e.clientX - rt.startX, e.clientY - rt.startY) > 10
      ) {
        rt.moved = true;
        clearRsiLp();
        if (rt.mode === "glide") {
          // Resume exact like the main pane: origin resets
          // at the threshold crossing, so the cursor glides
          // from where it was left instead of teleporting by
          // the threshold distance on either axis.
          rt.startX = e.clientX;
          rt.startY = e.clientY;
          rt.startStickyIdx = S.sticky?.idx ?? rt.startStickyIdx;
        }
      }
      if (rt.mode === "inspect") {
        rsiCursorAtPoint(e.clientX, e.clientY);
        return;
      }
      if (rt.mode === "glide" && rt.moved) {
        const spacing = barSpacingPx() ?? 10;
        const idx = snapBarIdx(
          rt.startStickyIdx + (e.clientX - rt.startX) / spacing,
          S.data.length,
        );
        // Vertical glide relative from the value the cursor
        // showed at touch-down (stored free value, else the
        // bar's RSI, else the finger's own value), through
        // the pane's current pixels-per-RSI-unit so the
        // horizontal line tracks the finger 1:1 at any
        // autoscale.
        const y0 = series.priceToCoordinate(0);
        const y100 = series.priceToCoordinate(100);
        const pxPerUnit =
          y0 !== null && y100 !== null && y0 > y100
            ? (y0 - y100) / 100
            : el.clientHeight / 100;
        const base =
          rt.startStickyRsiValue ??
          rsiValueAtClientY(rt.startY) ??
          50;
        const value = glideRsiCursorValue(
          base,
          e.clientY - rt.startY,
          pxPerUnit,
        );
        setRsiStickyCursor(idx, value);
        return;
      }
      if (rt.mode === "pan" && rt.moved && rt.startRange && S.chart) {
        const spacing = barSpacingPx() ?? 10;
        const shift = -(e.clientX - rt.startX) / spacing;
        S.chart.timeScale().setVisibleLogicalRange({
          from: rt.startRange.from + shift,
          to: rt.startRange.to + shift,
        });
        scheduleDraw();
      }
    };
    const onRsiPointerUp = (e: PointerEvent) => {
      if (e.pointerType !== "touch") return;
      debugLog("rsi-pointerup", debugEventDetail(e));
      rt.pointers.delete(e.pointerId);
      lastTouchAtRef.current = Date.now();
      S.touchCrosshairGuard = true;
      if (rt.pointers.size > 0) return;
      clearRsiLp();
      S.touchActive = false;
      const wasMode = rt.mode;
      rt.mode = "idle";
      rt.pinch = null;
      rt.startRange = null;
      // Still tap: clears a sticky cursor (main-pane rule),
      // otherwise nothing. Never a drawing tap.
      if (
        e.type === "pointerup" &&
        !rt.moved &&
        Date.now() - rt.downAt < 450 &&
        wasMode === "glide" &&
        S.sticky
      ) {
        dismissSticky();
        return;
      }
      scheduleDraw();
    };
    // Raw touch never reaches the library (its tracking mode
    // would replay a ghost crosshair); compat mouse after a
    // touch must not hover-place the cursor either.
    const blockRsiTouch = (e: TouchEvent) => {
      e.stopPropagation();
      if (e.type === "touchend" || e.type === "touchcancel")
        e.preventDefault();
    };
    const touchOpts = { capture: true, passive: false } as const;
    el.addEventListener("pointerdown", onRsiPointerDown, { capture: true });
    window.addEventListener("pointermove", onRsiPointerMove);
    window.addEventListener("pointerup", onRsiPointerUp);
    window.addEventListener("pointercancel", onRsiPointerUp);
    el.addEventListener("touchstart", blockRsiTouch, touchOpts);
    el.addEventListener("touchmove", blockRsiTouch, touchOpts);
    el.addEventListener("touchend", blockRsiTouch, touchOpts);
    el.addEventListener("touchcancel", blockRsiTouch, touchOpts);
    const ro = new ResizeObserver(() => {
      chart.resize(el.clientWidth, el.clientHeight);
      scheduleDraw();
    });
    ro.observe(el);
    const onWheel = (e: WheelEvent) => wheelZoom(e, el);
    el.addEventListener("wheel", onWheel, { passive: false, capture: true });
    scheduleDraw();
    return () => {
      el.removeEventListener("wheel", onWheel, { capture: true });
      el.removeEventListener("pointerdown", onRsiPointerDown, {
        capture: true,
      });
      window.removeEventListener("pointermove", onRsiPointerMove);
      window.removeEventListener("pointerup", onRsiPointerUp);
      window.removeEventListener("pointercancel", onRsiPointerUp);
      el.removeEventListener("touchstart", blockRsiTouch, touchOpts);
      el.removeEventListener("touchmove", blockRsiTouch, touchOpts);
      el.removeEventListener("touchend", blockRsiTouch, touchOpts);
      el.removeEventListener("touchcancel", blockRsiTouch, touchOpts);
      clearRsiLp();
      rt.pointers.clear();
      rt.mode = "idle";
      ro.disconnect();
      chart.remove();
      if (S.rsiChart === chart) {
        S.rsiChart = null;
        S.rsiSeries = null;
        S.rsiAvgSeries = null;
        S.rsiFutureSeries = null;
        S.rsiAxisW = 0;
      }
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rsiExpanded]);

  // Core focuses the pane search box when the ticker pane opens.
  // Caret to the end so a pane opened by typing keeps appending
  // ("b" then "tc" is "btc", never "tcb").
  useEffect(() => {
    if (!paneOpen) return;
    const el = tickerInputRef.current;
    if (!el) return;
    el.focus();
    el.setSelectionRange(el.value.length, el.value.length);
  }, [paneOpen]);

  // Type-anywhere search (T2): on desktop a plain letter/number
  // opens the ticker pane with that character in the box, so
  // typing "b" starts suggesting BTC and the other B tickers.
  // Guarded against phone layout, text fields (a checkbox or
  // timeframe button holding focus does not block it), open
  // dialogs/sheets/menus, and drawing/picking. With the pane
  // already open but focus elsewhere (a result row clicked),
  // typing appends and refocuses instead of dropping letters.
  useEffect(() => {
    const down = (e: KeyboardEvent) => {
      if (
        !shouldStartTickerSearch(e, {
          isMobile,
          dialogOpen:
            setupFor !== null ||
            manageOpen ||
            indsOpen ||
            tfMenuOpen ||
            menu !== null,
          drawing:
            mode !== null ||
            pending ||
            aimDragging ||
            S.drawAim !== null ||
            S.pricePick !== null ||
            S.exitPick !== null ||
            S.drag !== null ||
            S.rayDrag !== null,
          targetIsTextEntry: isTextEntryTarget(e.target),
        })
      ) {
        return;
      }
      e.preventDefault();
      debugLog("type-search", `key=${e.key} pane=${paneOpen ? "open" : "closed"}`);
      pendingTickerEnterRef.current = null;
      setTickerHighlight(0);
      if (paneOpen) {
        setFavFilter((prev) => (prev + e.key).slice(0, 30));
      } else {
        setFavFilter(e.key);
        setPaneOpen(true);
      }
      requestAnimationFrame(() => {
        const el = tickerInputRef.current;
        if (!el) return;
        el.focus();
        el.setSelectionRange(el.value.length, el.value.length);
      });
    };
    window.addEventListener("keydown", down);
    return () => window.removeEventListener("keydown", down);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    isMobile,
    paneOpen,
    setupFor,
    manageOpen,
    indsOpen,
    tfMenuOpen,
    menu,
    mode,
    pending,
    aimDragging,
  ]);

  const firstMobileRef = useRef(true);
  useEffect(() => {
    // Rotate/resize across the breakpoint: core reloads; the Space
    // flips reactively (symbol, TF, toggles, drawings survive) and
    // resets the range like core initialRange() on the new shell.
    if (firstMobileRef.current) { firstMobileRef.current = false; return; }
    setIndsOpen(false);
    setTfMenuOpen(false);
    setMenu(null);
    if (S.chart && S.data.length > 0) {
      S.chart
        .timeScale()
        .setVisibleLogicalRange(resetViewRange(isMobile, S.data.length));
    }
    scheduleDraw();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isMobile]);

  useEffect(() => {
    const mq = window.matchMedia("(max-width: 900px)");
    const apply = () => {
      isMobileRef.current = mq.matches;
      setIsMobile(mq.matches);
    };
    apply();
    mq.addEventListener("change", apply);
    return () => mq.removeEventListener("change", apply);
  }, []);

  useEffect(() => {
    const down = (e: KeyboardEvent) => {
      debugLog("keydown", `key=${e.key} repeat=${e.repeat ? 1 : 0} ctrl=${e.ctrlKey ? 1 : 0} shift=${e.shiftKey ? 1 : 0} meta=${e.metaKey ? 1 : 0}`);
      if (e.key === "Control") S.ctrl = true;
      if (e.key === "Shift") {
        S.shift = true;
        // Shift frees the snap on the next drag movement
        // (buffer off the snapped level); cursor stays put
        // until it actually moves.
        draw();
      }
      if (e.key === "Escape" && S.pricePick) {
        cancelPricePick();
        return;
      }
      if (e.key === "Escape" && S.exitPick) {
        cancelExitPick();
        return;
      }
      if (e.key === "Escape" && S.drawAim) {
        endDrawAim();
        return;
      }
      if (e.key === "Escape") {
        S.inspecting = false;
        if (S.sticky) dismissSticky();
        endDrawAim();
        selectDrawingIndex(null);
        setMenu(null);
        pendingTickerEnterRef.current = null;
        setPaneOpen(false);
        setIndsOpen(false);
        setTfMenuOpen(false);
        draw();
      }
      const inField =
        e.target instanceof HTMLElement &&
        (e.target.tagName === "INPUT" || e.target.tagName === "TEXTAREA");
      if (
        !inField &&
        !setupForRef.current &&
        (e.key === "Delete" || e.key === "Backspace") &&
        S.selectedId !== null
      ) {
        e.preventDefault();
        deleteSelected();
      }
      // Drawing undo/redo (core same keys): Ctrl/Cmd+Z,
      // Ctrl+Shift+Z / Ctrl+Y. Setup pane open keeps its
      // drawing; pick/aim guard inside undoDrawings. One
      // press = one op: held-key auto-repeat (e.repeat) is
      // swallowed, never another undo (Dec 21: repeats walked
      // the stack and removed every drawing).
      const undoAction = undoRedoAction(e);
      const undoKey =
        (e.ctrlKey || e.metaKey) &&
        (e.key.toLowerCase() === "z" || e.key.toLowerCase() === "y");
      if (!inField && !setupForRef.current && undoKey) {
        e.preventDefault();
        if (undoAction === "undo") void undoDrawings();
        else if (undoAction === "redo") void redoDrawings();
      }
      // TV zoom keys: Ctrl/Cmd+Up zooms in, Ctrl/Cmd+Down
      // out, right-anchored like plain wheel, a tenth of
      // bar spacing per press (one wheel notch).
      if (
        !inField &&
        (e.ctrlKey || e.metaKey) &&
        (e.key === "ArrowUp" || e.key === "ArrowDown") &&
        S.chart &&
        S.data.length > 0
      ) {
        const r = S.chart.timeScale().getVisibleLogicalRange();
        if (r) {
          e.preventDefault();
          const wdt = r.to - r.from;
          const nw = Math.max(
            4,
            Math.min(500, wdt * (e.key === "ArrowUp" ? 1 / 1.1 : 1.1)),
          );
          S.chart.timeScale().setVisibleLogicalRange({ from: r.to - nw, to: r.to });
        }
      }
    };
    const up = (e: KeyboardEvent) => {
      debugLog("keyup", `key=${e.key}`);
      if (e.key === "Control") S.ctrl = false;
      if (e.key === "Shift") {
        S.shift = false;
        draw();
      }
    };
    window.addEventListener("keydown", down);
    window.addEventListener("keyup", up);
    return () => {
      window.removeEventListener("keydown", down);
      window.removeEventListener("keyup", up);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [symbol]);

  function deleteSelected() {
    debugLog("delete-selected", `sel=${S.selectedId ?? "-"}`);
    if (S.exitPick || S.pricePick || S.drawAim) return; // X/check/tap own it
    const id = S.selectedId;
    if (id === null) return;
    // Instance-exact (audit Dec 21 2026): snapshot and remove
    // the SELECTED instance; id-only first/newest matching
    // split those across a duplicate-id twin.
    const idx = resolveDrawingIndex(S.drawings, id, S.selectedIdx);
    const op = captureDeleteOp(id, idx);
    if (op) recordUndo(op);
    if (id < 0) cancelledTempRef.current.add(id);
    S.drawings =
      idx >= 0 ? removeDrawingAt(S.drawings, idx) : removeOneDrawing(S.drawings, id);
    S.setups = S.setups
      .filter((x) => x.drawingId !== id)
      .map((x) => (x.exitDrawingId === id ? { ...x, exitDrawingId: null } : x));
    selectDrawingIndex(null);
    setMenu(null);
    syncCount();
    draw();
    if (id > 0) deleteMut.mutate(id);
  }

  function removeAll() {
    debugLog("remove-all", `drawings=${S.drawings.length}`);
    if (S.drawings.length > 0) {
      recordUndo({
        kind: "clear",
        drawings: S.drawings.map(cloneDrawing),
        setups: [...S.setups],
        selectedIdx: S.selectedIdx,
      });
    }
    for (const d of S.drawings)
      if (d.id < 0) cancelledTempRef.current.add(d.id);
    S.drawings = [];
    S.setups = [];
    selectDrawingIndex(null);
    endDrawAim();
    setMenu(null);
    syncCount();
    draw();
    clearMut.mutate();
  }

  // ---- drawing undo/redo (undo.ts) ----
  // Ops record at draw (temp id, resolved to server id on
  // save), delete, clear, and anchor/ray move end, always in
  // the order Tony acted. Undo/redo apply against the
  // same server actions; recreating a ray assigns a new id
  // and both stacks remap. Restored setups keep createdAt
  // so expiry does not extend.
  function cloneDrawing(d: LocalDrawing): LocalDrawing {
    return { id: d.id, type: d.type, a: { ...d.a }, b: d.b ? { ...d.b } : undefined };
  }
  function syncUndoCounts() {
    setUndoCount(undoStackRef.current.length);
    setRedoCount(redoStackRef.current.length);
  }
  function recordUndo(op: UndoOp<LocalDrawing, Setup>) {
    undoStackRef.current = pushOp(undoStackRef.current, op);
    redoStackRef.current = [];
    syncUndoCounts();
  }
  function clearUndoStacks() {
    undoStackRef.current = [];
    redoStackRef.current = [];
    syncUndoCounts();
  }
  // Awaited by undo/redo: the busy guard and the drawings
  // invalidate in undoDrawings' finally must not run before
  // the server delete lands, or a refetch resurrects the ray
  // and a repeat/rapid press pops the next op meanwhile.
  async function deleteDrawingLocal(id: number, snap?: LocalDrawing) {
    // Unsaved ray undone/deleted before its save lands: mark
    // the temp cancelled so createMut deletes the server row
    // on success instead of resurrecting the ray. With a
    // snapshot, remove that instance, not an id twin.
    if (id < 0) cancelledTempRef.current.add(id);
    const idx = snap ? findInstanceIndex(S.drawings, snap) : -1;
    S.drawings =
      idx >= 0 ? removeDrawingAt(S.drawings, idx) : removeOneDrawing(S.drawings, id);
    S.setups = S.setups
      .filter((x) => x.drawingId !== id)
      .map((x) => (x.exitDrawingId === id ? { ...x, exitDrawingId: null } : x));
    // Keep selection on the same instance across the shift;
    // clearing only when the selected ray itself went away.
    if (idx >= 0) {
      const adj = adjustSelectedIdx(S.selectedIdx, idx);
      if (adj === null) selectDrawingIndex(null);
      else S.selectedIdx = adj;
      const adjCand = adjustSelectedIdx(S.candidateIdx, idx);
      S.candidateIdx = adjCand;
    } else if (S.selectedId === id) selectDrawingIndex(null);
    setMenu(null);
    syncCount();
    draw();
    if (id > 0) await deleteMut.mutateAsync(id);
  }
  async function recreateDrawing(
    snap: LocalDrawing,
  ): Promise<LocalDrawing> {
    const { drawing } = await api.createDrawing({
      symbol,
      type: snap.type,
      a: { time: snap.a.time, price: snap.a.price },
      b: snap.b ? { time: snap.b.time, price: snap.b.price } : null,
    });
    const local: LocalDrawing = { ...cloneDrawing(snap), id: drawing.id };
    remapIdx(local);
    S.drawings = [...S.drawings, local];
    S.dirtyDrawings.set(drawing.id, symbol);
    const map = new Map([[snap.id, drawing.id]]);
    undoStackRef.current = remapStackIds(undoStackRef.current, map);
    redoStackRef.current = remapStackIds(redoStackRef.current, map);
    syncCount();
    return local;
  }
  async function restoreSetup(
    su: Setup,
    drawingId: number,
    exitDrawingId: number | null,
  ) {
    const { id: _id, symbol: _sym, status: _st, ...rest } = su;
    const { setup } = await api.saveSetup({
      symbol,
      ...rest,
      drawingId,
      exitDrawingId,
    });
    const i = S.setups.findIndex((x) => x.drawingId === setup.drawingId);
    if (i >= 0) S.setups[i] = setup;
    else S.setups.push(setup);
  }
  async function restoreDeleted(
    op: Extract<UndoOp<LocalDrawing, Setup>, { kind: "delete" }>,
  ) {
    const local = await recreateDrawing(op.drawing);
    if (op.setup) {
      const exitId =
        op.setup.exitDrawingId !== null &&
        S.drawings.some((d) => d.id === op.setup?.exitDrawingId)
          ? op.setup.exitDrawingId
          : null;
      await restoreSetup(op.setup, local.id, exitId);
    }
    for (const ref of op.exitRefs) {
      const cur = S.setups.find((x) => x.drawingId === ref.drawingId);
      if (cur) await restoreSetup(cur, cur.drawingId, local.id);
    }
    selectDrawingIndex(S.drawings.indexOf(local));
  }
  function captureDeleteOp(
    id: number,
    idx?: number,
  ): Extract<UndoOp<LocalDrawing, Setup>, { kind: "delete" }> | null {
    const d = idx !== undefined && S.drawings[idx]?.id === id ? S.drawings[idx] : S.drawings[lastDrawingIndexById(S.drawings, id)];
    if (!d) return null;
    return {
      kind: "delete",
      drawing: cloneDrawing(d),
      setup: S.setups.find((x) => x.drawingId === id) ?? null,
      exitRefs: S.setups.filter(
        (x) => x.exitDrawingId === id && x.drawingId !== id,
      ),
    };
  }
  async function applyUndoOp(
    op: UndoOp<LocalDrawing, Setup>,
    dir: "undo" | "redo",
  ): Promise<UndoOp<LocalDrawing, Setup>> {
    switch (op.kind) {
      case "create":
        if (dir === "undo") {
          await deleteDrawingLocal(op.drawing.id, op.drawing);
          return op;
        }
        {
          const local = await recreateDrawing(op.drawing);
          selectDrawingIndex(S.drawings.indexOf(local));
          return { kind: "create", drawing: cloneDrawing(local) };
        }
      case "delete":
        if (dir === "undo") {
          await restoreDeleted(op);
          // Stacks remapped during recreate; return the op
          // with the live id for the redo stack.
          const live = S.drawings[S.drawings.length - 1];
          return live ? { ...op, drawing: cloneDrawing(live) } : op;
        }
        {
          const fresh =
            captureDeleteOp(
              op.drawing.id,
              findInstanceIndex(S.drawings, op.drawing),
            ) ?? op;
          await deleteDrawingLocal(op.drawing.id, op.drawing);
          return fresh;
        }
      case "clear":
        if (dir === "undo") {
          const map = new Map<number, number>();
          for (const snap of op.drawings) {
            const local = await recreateDrawing(snap);
            map.set(snap.id, local.id);
          }
          for (const su of op.setups) {
            const drawingId = map.get(su.drawingId);
            if (drawingId === undefined) continue;
            const exitId =
              su.exitDrawingId !== null
                ? (map.get(su.exitDrawingId) ??
                  (S.drawings.some((d) => d.id === su.exitDrawingId)
                    ? su.exitDrawingId
                    : null))
                : null;
            await restoreSetup(su, drawingId, exitId);
          }
          if (op.selectedIdx !== null && op.selectedIdx !== undefined && S.drawings.length) selectDrawingIndex(Math.min(op.selectedIdx, S.drawings.length - 1));
          return {
            kind: "clear",
            drawings: op.drawings.map((d) => ({
              ...d,
              id: map.get(d.id) ?? d.id,
            })),
            setups: op.setups,
            selectedIdx: op.selectedIdx ?? null,
          };
        }
        {
          const fresh: UndoOp<LocalDrawing, Setup> = {
            kind: "clear",
            drawings: S.drawings.map(cloneDrawing),
            setups: [...S.setups],
            selectedIdx: S.selectedIdx,
          };
          for (const d of S.drawings)
            if (d.id < 0) cancelledTempRef.current.add(d.id);
          S.drawings = [];
          S.setups = [];
          selectDrawingIndex(null);
          setMenu(null);
          syncCount();
          draw();
          await clearMut.mutateAsync();
          return fresh;
        }
      case "move": {
        // Instance-exact: LIFO means the ray still sits at
        // `after` (undo) / `before` (redo); match those
        // anchors (branch snapshot when recorded, else the
        // op anchors) so a duplicate-id twin never moves.
        const cur = dir === "undo" ? op.after : op.before;
        const idx = op.drawing
          ? exactDrawingIndex(S.drawings, { ...op.drawing, ...cur })
          : findInstanceIndex(S.drawings, {
              id: op.id,
              type: cur.b ? "t" : "h",
              a: cur.a,
              b: cur.b,
            });
        const d = idx >= 0 ? S.drawings[idx] : undefined;
        if (d) {
          const target = dir === "undo" ? op.before : op.after;
          d.a = { ...target.a };
          d.b = target.b ? { ...target.b } : undefined;
          remapIdx(d);
          selectDrawingIndex(S.drawings.indexOf(d));
          if (d.id > 0) await updateMut.mutateAsync({ ...d });
          draw();
        }
        return op;
      }
    }
  }
  async function undoDrawings() {
    if (undoBusyRef.current || S.drawAim || S.exitPick || S.pricePick) return;
    const popped = popOp(undoStackRef.current);
    if (!popped) return;
    const op = popped.op;
    undoBusyRef.current = true;
    undoStackRef.current = popped.rest;
    syncUndoCounts();
    debugLog("undo", `kind=${op.kind}`);
    try {
      const applied = await applyUndoOp(op, "undo");
      redoStackRef.current = pushOp(redoStackRef.current, applied);
    } catch (e) {
      undoStackRef.current = restoreFailedOp(undoStackRef.current, op);
      setNotice(`Couldn't undo. ${e instanceof Error ? e.message : ""}`);
    } finally {
      undoBusyRef.current = false;
      syncUndoCounts();
      invalidateDrawings();
      queryClient.invalidateQueries({ queryKey: ["setups", symbol] });
      syncCount();
      draw();
    }
  }
  async function redoDrawings() {
    if (undoBusyRef.current || S.drawAim || S.exitPick || S.pricePick) return;
    const popped = popOp(redoStackRef.current);
    if (!popped) return;
    const op = popped.op;
    undoBusyRef.current = true;
    redoStackRef.current = popped.rest;
    syncUndoCounts();
    debugLog("redo", `kind=${op.kind}`);
    try {
      const applied = await applyUndoOp(op, "redo");
      undoStackRef.current = pushOp(undoStackRef.current, applied);
    } catch (e) {
      redoStackRef.current = restoreFailedOp(redoStackRef.current, op);
      setNotice(`Couldn't redo. ${e instanceof Error ? e.message : ""}`);
    } finally {
      undoBusyRef.current = false;
      syncUndoCounts();
      invalidateDrawings();
      queryClient.invalidateQueries({ queryKey: ["setups", symbol] });
      syncCount();
      draw();
    }
  }

  function openSetupForm() {
    const d =
      S.drawings[
        resolveDrawingIndex(S.drawings, S.selectedId, S.selectedIdx)
      ];
    if (!d) return;
    setMenu(null);
    // Reopening a saved setup edits it (values are the saved setup,
    // not a silent default); a new setup starts fresh (core).
    const existing = S.setups.find((x) => x.drawingId === d.id);
    setSuDirection(existing ? existing.direction : "");
    setSuTrigger(existing ? existing.trigger : "");
    // New setup defaults to the active chart timeframe (Tony,
    // Dec 18 2026); expiry default below follows the same tf.
    setSuTf(existing ? existing.tf : tf);
    setSuTp(existing?.tp ? String(existing.tp) : "");
    setSuSl(existing?.sl ? String(existing.sl) : "");
    setSuEntry(existing?.entryPrice ? String(existing.entryPrice) : "");
    setSuEntryTime(
      toLocalInput(existing?.entryTime ? existing.entryTime * 1000 : Date.now()),
    );
    setSuExit(
      existing
        ? existing.exitDrawingId
          ? "existing"
          : existing.exitPrice
            ? "price"
            : "none"
        : "none",
    );
    setSuExitLine(existing?.exitDrawingId ? String(existing.exitDrawingId) : "");
    setSuExitPrice(existing?.exitPrice ? String(existing.exitPrice) : "");
    setSuInstrument(existing ? existing.instrument : "");
    setSuSize(existing?.size ? String(existing.size) : "");
    setSuMargin(existing?.margin ? String(existing.margin) : "");
    setSuLeverage(existing?.leverage ? String(existing.leverage) : "");
    setSuCategory(existing ? existing.category : "");
    const createdBase = existing ? existing.createdAt * 1000 : Date.now();
    setSetupCreatedBase(createdBase);
    setSuMaxWait(existing?.maxWait ?? "");
    setSuExpiry(
      toLocalInput(
        expiryMs(createdBase / 1000, existing?.maxWait ?? null, existing ? existing.tf : tf),
      ),
    );
    setSuError("");
    setSuSpec("");
    setSuDone(
      existing
        ? "Saved setup on this line. Saving updates it; reanchoring the line updates it too."
        : "",
    );
    setSetupFor({ drawing: { ...d, a: { ...d.a }, b: d.b ? { ...d.b } : undefined }, lineTf: existing ? existing.lineTf : tf });
  }

  // Pick exit ray on chart (core startExitPick/cancel/confirm):
  // pane collapses to the context bar (setupFor stays mounted,
  // hidden, so form state + scroll return intact), chart UI
  // limits, rays highlight, Draw arms its tool. X restores the
  // prior exit and discards an unconfirmed drawn ray; the check
  // confirms a tapped or freshly drawn ray alike.
  function startExitPick(kind: "existing" | "draw_t" | "draw_h") {
    if (exitPick || !setupFor) return;
    const setupId = setupFor.drawing.id;
    const priorLineNum = Number(suExitLine);
    const candidateId =
      kind === "existing" &&
      suExitLine &&
      priorLineNum !== setupId &&
      S.drawings.some((d) => d.id === priorLineNum)
        ? priorLineNum
        : null;
    setExitPick({
      kind,
      candidateId,
      priorExit: suExit,
      priorLine: suExitLine,
      setupId,
    });
    S.exitPick = { kind, candidateId, setupId };
    S.pickHoverId = null;
    S.sticky = null;
    S.cursorX = null;
    S.cursorY = null;
    S.rsiCursorValue = null;
    S.snapPrice = null;
    setMenu(null);
    setIndsOpen(false);
    setTfMenuOpen(false);
    setSuExit(kind);
    setSuSpec("");
    setSuDone("");
    debugLog("exit-pick-start", `kind=${kind} candidate=${candidateId ?? "-"}`);
    // Draw options arm center-seeded aiming (drag moves, tap
    // confirms each anchor, candidate recorded on confirm);
    // existing-ray pick just arms nothing.
    if (kind === "draw_t" || kind === "draw_h") {
      startDrawAim(kind === "draw_t" ? "t" : "h");
    } else {
      endDrawAim();
      draw();
    }
  }
  function endExitPick() {
    setExitPick(null);
    S.exitPick = null;
    S.pickHoverId = null;
    endDrawAim();
    draw();
  }
  function cancelExitPick() {
    const pickState = exitPickRef.current;
    if (!pickState) return;
    if (pickState.kind !== "existing" && pickState.candidateId !== null) {
      const cid = pickState.candidateId;
      undoStackRef.current = dropDrawingOps(undoStackRef.current, cid);
      syncUndoCounts();
      S.drawings = removeOneDrawing(S.drawings, cid);
      if (cid > 0) deleteMut.mutate(cid);
      else cancelledTempRef.current.add(cid);
      syncCount();
    }
    selectDrawingIndex(
      S.drawings.findIndex((x) => x.id === pickState.setupId),
    );
    setSuExit(pickState.priorExit);
    setSuExitLine(pickState.priorLine);
    endExitPick();
  }
  function confirmExitPick() {
    const pickState = exitPickRef.current;
    if (!pickState || pickState.candidateId === null) return;
    setSuExit(pickState.kind);
    setSuExitLine(String(pickState.candidateId));
    setSuSpec("");
    setSuDone("");
    selectDrawingIndex(
      S.drawings.findIndex((x) => x.id === pickState.setupId),
    );
    endExitPick();
  }

  // Pick TP/SL price on chart: same collapse as exit pick.
  // Centered cursor (Tony Dec 19 2026): the cursor is the
  // sticky cursor object, borrowed for the pick, and it is
  // ALWAYS up. On collapse it seeds centered in the pane:
  // blank field = center price, textbox stays blank (not
  // chosen, check hidden, typing still possible); existing
  // TP/SL = centered x at that price, textbox carries it.
  // X restores prior, check writes the textbox back into the
  // field. Nothing is saved until the setup itself saves.
  function seedPickCursor(price: number | null) {
    const chart = S.chart;
    const candles = S.series;
    const chartEl = chartElRef.current;
    const last = S.data[S.data.length - 1];
    if (!last) {
      S.sticky = null;
      return;
    }
    let logical = S.data.length - 1;
    let seedPrice = price ?? last.close;
    if (chart && candles && chartEl) {
      let timeH = 0;
      try {
        timeH = chart.timeScale().height() || 0;
      } catch {
        timeH = 0;
      }
      const paneW = Math.max(0, chartEl.clientWidth - S.axisW);
      const paneH = Math.max(0, chartEl.clientHeight - timeH);
      const centerLogical = fractionalLogicalAt(paneW / 2);
      if (centerLogical !== null) logical = centerLogical;
      if (price === null) {
        const centerPrice = candles.coordinateToPrice(paneH / 2);
        if (centerPrice !== null && centerPrice > 0)
          seedPrice = centerPrice;
      }
    }
    // Horizontal snap (Dec 23 2026): seed stands on the
    // nearest bar-slot center, future slot if the pane is
    // projected there.
    const idx = snapBarIdx(logical, S.data.length);
    S.sticky = {
      idx,
      logical: idx,
      time: epochAtBarIdx(S.dataEpochs, idx, TF_SECS[S.tf]),
      price: seedPrice,
      snapLabel: "",
      snapPrice: null,
      rsiValue: null,
    };
  }
  function stickyCursorPrice(): number | null {
    return S.sticky ? (S.sticky.snapPrice ?? S.sticky.price) : null;
  }
  // Textbox mirror: one setPricePick per animation frame, from
  // S.sticky only, and ONLY called from drag movement (per-move
  // sync re-rendered the whole app). A still tap, pinch, or
  // unmoved centered cursor never writes the textbox.
  function mirrorPricePick() {
    if (!S.pricePick) return;
    S.pricePick.chosen = true;
    const cursorPrice = stickyCursorPrice();
    const text =
      cursorPrice !== null
        ? String(Number(cursorPrice.toPrecision(8)))
        : "";
    if (pricePickRef.current && pricePickRef.current.text !== text)
      debugLog("pick-mirror", `text=${text || "-"}`);
    setPricePick((prev) =>
      prev && prev.text !== text ? { ...prev, text } : prev,
    );
  }
  function scheduleMirror() {
    if (mirrorRafRef.current) return;
    mirrorRafRef.current = requestAnimationFrame(() => {
      mirrorRafRef.current = 0;
      mirrorPricePick();
    });
  }
  function cancelMirror() {
    if (mirrorRafRef.current) cancelAnimationFrame(mirrorRafRef.current);
    mirrorRafRef.current = 0;
  }
  function startPricePick(field: "tp" | "sl") {
    // No direction needed: TP is always green, SL always red.
    if (exitPick || pricePick || !setupFor) return;
    const prior = field === "tp" ? suTp : suSl;
    const priorNum = Number(prior);
    const seeded = prior.trim() !== "" && priorNum > 0 ? priorNum : null;
    const setupId = setupFor.drawing.id;
    // Blank/invalid prior: textbox blank, centered cursor
    // unchosen. Existing price: textbox carries it, check up.
    setPricePick({
      field,
      text: seeded !== null ? prior : "",
      snapOff: false,
      prior,
      setupId,
    });
    S.snapOverride = false;
    // Entry reference for the left-label percent: the fill
    // when live, else the entry line priced at the latest
    // bar (projected entry now), line-limit buffer applied
    // inside the line like the resting twin. Direction flips
    // the sign for shorts (TP reads +, SL reads -).
    const fill = Number(suEntry);
    let entryRef: number | null =
      suEntry.trim() !== "" && fill > 0 ? fill : null;
    if (entryRef === null) {
      const d =
        S.drawings.find((x) => x.id === setupId) ?? setupFor.drawing;
      const last = S.data[S.data.length - 1];
      if (d && last) {
        const linePrice =
          d.type === "h" || !d.b
            ? d.a.price
            : linePriceAtEpoch(
                { a: d.a, b: d.b },
                candleEpoch(last),
              );
        const buffer =
          suTrigger === "line_limit"
            ? suDirection === "short"
              ? 0.997
              : 1.003
            : 1;
        if (linePrice > 0) entryRef = linePrice * buffer;
      }
    }
    S.pricePick = {
      field,
      setupId,
      entryRef,
      direction: suDirection,
      chosen: seeded !== null,
    };
    S.pickG = { k: "idle" };
    // No finger is on the chart while tapping the pane textbox;
    // dropping tracked touches keeps a stale id from reading as
    // a pinch partner on the first pick touch.
    pointersRef.current.clear();
    pinchRef.current = null;
    S.pinching = false;
    S.mouseCursor = false;
    S.chart?.clearCrosshairPosition();
    clearLongPress();
    seedPickCursor(seeded);
    S.cursorX = null;
    S.cursorY = null;
    S.rsiCursorValue = null;
    S.snapPrice = null;
    setMenu(null);
    setIndsOpen(false);
    setTfMenuOpen(false);
    endDrawAim(); // applyBaseline locks pan/axis while picking
    debugLog("pick-start", `field=${field} prior=${prior || "-"} seeded=${seeded ?? "-"}`);
    draw();
  }
  function endPricePick() {
    debugLog("pick-end", `field=${S.pricePick?.field ?? "-"} text=${pricePickRef.current?.text || "-"}`);
    cancelMirror();
    S.chart?.clearCrosshairPosition();
    setPricePick(null);
    S.pricePick = null;
    S.pickG = { k: "idle" };
    S.snapOverride = false;
    // Borrowed sticky returns empty: no pick cursor left
    // standing on the chart after the pick.
    S.sticky = null;
    S.inspecting = false;
    S.glideDrag = false;
    S.glideFrom = null;
    S.cursorX = null;
    S.cursorY = null;
    S.rsiCursorValue = null;
    S.snapPrice = null;
    endDrawAim();
    draw();
  }
  function cancelPricePick() {
    const pickState = pricePickRef.current;
    debugLog("pick-cancel", `field=${pickState?.field ?? "-"} prior=${pickState?.prior || "-"}`);
    if (!pickState) return;
    if (pickState.field === "tp") setSuTp(pickState.prior);
    else setSuSl(pickState.prior);
    selectDrawingIndex(
      S.drawings.findIndex((x) => x.id === pickState.setupId),
    );
    endPricePick();
  }
  function confirmPricePick() {
    const pickState = pricePickRef.current;
    if (!pickState) return;
    // The textbox is the chosen value (drag movement or
    // typing wrote it); an unmoved centered cursor confirms
    // nothing, blank/invalid text is a no-op.
    const price = Number(pickState.text);
    debugLog("pick-confirm", `field=${pickState.field} text=${pickState.text || "-"}`);
    if (pickState.text.trim() === "" || !(price > 0)) return;
    const value = String(Number(price.toPrecision(8)));
    if (pickState.field === "tp") setSuTp(value);
    else setSuSl(value);
    setSuSpec("");
    setSuDone("");
    selectDrawingIndex(
      S.drawings.findIndex((x) => x.id === pickState.setupId),
    );
    endPricePick();
  }
  // Typing in the context-bar textbox overrides the cursor
  // (line follows the typed price in place, snap label drops);
  // blank/invalid text (incl. the clear icon) leaves the
  // cursor standing where it is. The next drag movement
  // fills the textbox again; a still tap never does.
  function editPricePickText(text: string) {
    debugLog("pick-type", `text=${text || "-"}`);
    cancelMirror(); // a pending mirror must not rewrite typing
    const num = Number(text);
    if (S.pricePick && S.sticky && text.trim() !== "" && num > 0) {
      S.sticky = { ...S.sticky, price: num, snapLabel: "", snapPrice: null };
      S.pricePick.chosen = true;
    } else if (S.pricePick && text.trim() === "") {
      // Cleared textbox: no chosen price, no percent (the
      // cursor itself stands, per the centered paradigm).
      S.pricePick.chosen = false;
    }
    S.cursorX = null;
    S.cursorY = null;
    S.rsiCursorValue = null;
    S.snapPrice = null;
    setPricePick((prev) => (prev ? { ...prev, text } : prev));
    draw();
  }
  // Magnet toggle (mobile, no Shift key): snap override on =
  // next drag movement is a free price for a buffer.
  function toggleSnapOverride() {
    S.snapOverride = !S.snapOverride;
    debugLog("pick-snap-toggle", `snapOff=${S.snapOverride ? 1 : 0}`);
    setPricePick((prev) =>
      prev ? { ...prev, snapOff: S.snapOverride } : prev,
    );
    draw();
  }

  // ---- TP/SL pick gesture: one owner (pick.ts transitions) ----
  // snapAt is the only cursor writer in pick paths: chart
  // coords clamped to the pane (price axis + time axis
  // excluded), raw price, horizontal snap to the nearest
  // bar-slot center (future slots included, Dec 23 2026),
  // price snap to that candle's OHLC+M within 24px touch /
  // 14px mouse unless Shift/Ctrl/magnet frees it; a future
  // slot has no candle, so the price stays free.
  function snapAt(x: number, y: number, touch: boolean) {
    const chart = S.chart;
    const candles = S.series;
    const chartEl = chartElRef.current;
    if (!chart || !candles || !chartEl || S.data.length === 0) return null;
    let timeH = 0;
    try {
      timeH = chart.timeScale().height() || 0;
    } catch {
      timeH = 0;
    }
    const pt = clampToPaneCoords(
      x,
      y,
      Math.max(0, chartEl.clientWidth - S.axisW),
      Math.max(0, chartEl.clientHeight - timeH),
    );
    const fractional = fractionalLogicalAt(pt.x);
    if (fractional === null) return null;
    const idx = snapBarIdx(fractional, S.data.length);
    const raw = candles.coordinateToPrice(pt.y) as number | null;
    const r = S.data[idx];
    if (raw === null || !(raw > 0)) return null;
    const free = S.ctrl || S.shift || S.snapOverride;
    const levels = (
      r
        ? ([
            ["O", r.open],
            ["H", r.high],
            ["L", r.low],
            ["C", r.close],
            ["M", (r.open + r.close) / 2],
          ] as [string, number][])
        : []
    ).flatMap(([label, price]) => {
      const ly = candles.priceToCoordinate(price);
      return ly === null ? [] : [{ label, price, y: ly }];
    });
    const snap = snapLevel(levels, pt.y, touch ? 24 : 14, free);
    showOhlc(r ?? null);
    return {
      x: pt.x,
      y: pt.y,
      sticky: {
        idx,
        logical: idx,
        time: epochAtBarIdx(S.dataEpochs, idx, TF_SECS[S.tf]),
        price: raw,
        snapLabel: snap.snapLabel,
        snapPrice: snap.snapPrice,
        rsiValue: null,
      },
    };
  }
  function pickDown(e: PointerEvent) {
    const touch = e.pointerType === "touch";
    S.touchCrosshairGuard = touch;
    S.ctrl = e.ctrlKey;
    S.shift = e.shiftKey;
    S.lastClient = { x: e.clientX, y: e.clientY };
    if (touch) {
      pointersRef.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
      S.touchActive = true;
      lastTouchAtRef.current = Date.now();
    }
    const t = pickDownTransition(S.pickG, {
      id: e.pointerId,
      touch,
      button: e.button,
      x: e.clientX,
      y: e.clientY,
      pointers: pointersRef.current.size,
    });
    S.pickG = t.g;
    if (t.effect === "ignore") {
      debugLog("pick-down-ignore", debugEventDetail(e));
      return;
    }
    // The pick owns the chart: capture + full lock +
    // preventDefault/stopPropagation, so neither the library
    // nor compat mouse events compete with the gesture.
    e.preventDefault();
    e.stopPropagation();
    S.chart?.applyOptions({ handleScroll: false, handleScale: false });
    try {
      chartWrapRef.current?.setPointerCapture(e.pointerId);
    } catch {
      /* capture is best-effort */
    }
    if (t.effect === "pinch") {
      S.pinching = true;
      beginPinch();
    }
    // "pending": down alone never moves the centered cursor
    // or writes the textbox; only movement past the
    // threshold does. Still tap/hold release is a no-op.
    debugLog("pick-down", `${debugEventDetail(e)} effect=${t.effect}`);
    draw();
  }
  function pickMove(e: PointerEvent) {
    const touch = e.pointerType === "touch";
    if (!touch) S.touchCrosshairGuard = false;
    S.ctrl = e.ctrlKey;
    S.shift = e.shiftKey;
    S.lastClient = { x: e.clientX, y: e.clientY };
    if (touch && pointersRef.current.has(e.pointerId))
      pointersRef.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
    const t = pickMoveTransition(S.pickG, {
      id: e.pointerId,
      touch,
      x: e.clientX,
      y: e.clientY,
      startPrice: S.sticky?.price ?? 0,
      startLogical: S.sticky?.logical ?? 0,
    });
    S.pickG = t.g;
    if (t.effect === "ignore") {
      debugLog("pick-move-ignore", debugEventDetail(e));
      return;
    }
    if (t.effect === "pinch") {
      pinchMove(e);
      debugLog("pick-move-pinch", debugEventDetail(e));
      return;
    }
    e.preventDefault();
    // Relative drag only: data-space origin re-projected
    // every move + pointer delta, so refetch autoscale/
    // resize cannot jump it, the cursor never jumps to the
    // finger, and the raw (unsnapped) start price means no
    // dead zone then hop off the snapped level.
    if (t.g.k === "drag" && S.chart && S.series) {
      const sx = S.chart
        .timeScale()
        .logicalToCoordinate(t.g.startLogical as Logical);
      const sy = S.series.priceToCoordinate(t.g.startPrice);
      if (sx !== null && sy !== null) {
        const hit = snapAt(
          sx + (e.clientX - t.g.ox),
          sy + (e.clientY - t.g.oy),
          touch,
        );
        if (hit) S.sticky = hit.sticky;
      }
    }
    if (S.pricePick) S.pricePick.chosen = true;
    debugLog("pick-move", `${debugEventDetail(e)} effect=${t.effect}`);
    scheduleDraw();
    // Movement is the only chart writer of the textbox.
    scheduleMirror();
  }
  function pickUp(e: PointerEvent) {
    const touch = e.pointerType === "touch";
    if (touch) {
      pointersRef.current.delete(e.pointerId);
      lastTouchAtRef.current = Date.now();
      S.touchCrosshairGuard = true;
      if (pointersRef.current.size === 0) {
        S.touchActive = false;
        S.chart?.clearCrosshairPosition();
      }
    }
    const t = pickUpTransition(S.pickG, {
      id: e.pointerId,
      type: e.type === "pointercancel" ? "pointercancel" : "pointerup",
      pointersLeft: pointersRef.current.size,
    });
    S.pickG = t.g;
    if (t.effect === "pinch-end") {
      pinchRef.current = null;
      S.pinching = false;
      applyBaseline();
    } else if (t.effect === "keep" || t.effect === "noop") {
      // Release never applies its coords. "keep": last drag
      // move stands. "noop": still tap/hold changed nothing,
      // cursor and textbox untouched. Baseline keeps pan/
      // axis off while the pick is still up.
      applyBaseline();
    }
    debugLog(`pick-${e.type}`, `${debugEventDetail(e)} effect=${t.effect}`);
    // Only a drag that actually moved mirrors on release;
    // a no-op tap must not write the centered price.
    if (t.effect === "keep") mirrorPricePick();
    draw();
  }

  function readSetupForm(): Omit<Setup, "id" | "symbol"> | null {
    if (!setupFor) return null;
    const d = S.drawings.find((x) => x.id === setupFor.drawing.id) ?? setupFor.drawing;
    const tp = suTp.trim();
    const sl = suSl.trim();
    const size = suSize.trim();
    const margin = suMargin.trim();
    const leverage = suLeverage.trim();
    const entry = suEntry.trim();
    const exitPrice = suExitPrice.trim();
    if (!suDirection) { setSuError("Pick a direction."); return null; }
    if (!suTrigger) { setSuError("Pick Close, Limit, or Market."); return null; }
    if (suTrigger === "market" && entry === "") { setSuError("Market means already in position: fill the entry price and time."); return null; }
    if (!suCategory) { setSuError("Pick a category (thesis or reps)."); return null; }
    if (!suInstrument) { setSuError("Pick Spot or Futures."); return null; }
    if (suInstrument === "spot" && !(Number(size) > 0)) { setSuError("Quantity must be a number above 0."); return null; }
    if (suInstrument === "futures" && !(Number(margin) > 0)) { setSuError("Margin must be a number above 0."); return null; }
    if (suInstrument === "futures" && !(Number(leverage) > 0)) { setSuError("Leverage must be a number above 0."); return null; }
    if (tp !== "" && !(Number(tp) > 0)) { setSuError("TP must be a number above 0, or blank for no TP."); return null; }
    if (sl !== "" && !(Number(sl) > 0)) { setSuError("SL must be a number above 0, or blank for no SL."); return null; }
    if (entry !== "" && !(Number(entry) > 0)) { setSuError("Entry price must be a number above 0, or blank for watching."); return null; }
    const entryMs = entry !== "" ? new Date(suEntryTime).getTime() : NaN;
    if (entry !== "" && !Number.isFinite(entryMs)) { setSuError("Pick the entry time so the fill anchors on the chart."); return null; }
    if (entry !== "" && entryMs > Date.now() + 3600_000) { setSuError("Entry time is in the future."); return null; }
    if (suExit === "existing" && !suExitLine) { setSuError("Pick an existing exit ray on the chart."); return null; }
    if ((suExit === "draw_t" || suExit === "draw_h") && !suExitLine) { setSuError("Draw the exit ray on the chart, or pick another exit."); return null; }
    if (suExitLine && Number(suExitLine) < 0) { setSuError("Exit ray is still saving; try again in a moment."); return null; }
    if (suExit === "price" && !(Number(exitPrice) > 0)) { setSuError("Exit price must be a number above 0."); return null; }
    if (d.id < 0) { setSuError("Drawing is still saving; try again in a moment."); return null; }
    setSuError("");
    const existing = S.setups.find((x) => x.drawingId === d.id);
    return {
      drawingId: d.id,
      direction: suDirection as Setup["direction"],
      trigger: suTrigger as Setup["trigger"],
      tf: suTf,
      lineTf: setupFor.lineTf,
      tp: tp === "" ? null : Number(tp),
      sl: sl === "" ? null : Number(sl),
      instrument: suInstrument as Setup["instrument"],
      size: suInstrument === "spot" ? Number(size) : null,
      margin: suInstrument === "futures" ? Number(margin) : null,
      leverage: suInstrument === "futures" ? Number(leverage) : null,
      category: suCategory as Setup["category"],
      // No status picker: derived from entry presence (core).
      status: entry !== "" ? "live" : "watching",
      entryPrice: entry !== "" ? Number(entry) : null,
      // Exact fill time from the pane field (live trade v1);
      // the field is minute-precision, so an unedited reopen
      // keeps the saved seconds instead of truncating them.
      // The old candle-start anchor is gone.
      entryTime:
        entry === ""
          ? null
          : existing?.entryTime &&
              Math.floor(existing.entryTime / 60) * 60000 === entryMs
            ? existing.entryTime
            : Math.round(entryMs / 1000),
      exitDrawingId:
        suExit === "existing" || suExit === "draw_t" || suExit === "draw_h"
          ? Number(suExitLine)
          : null,
      exitPrice: suExit === "price" ? Number(exitPrice) : null,
      maxWait: suMaxWait || null,
      createdAt: existing ? existing.createdAt : setupCreatedBase / 1000,
    };
  }

  // Unlinked (hosted chart): Make setup stays visible but does
  // nothing (Tony Dec 23 2026). Say so instead of failing.
  function setupUnavailable() {
    setSuDone("Setups aren't available in this version. Nothing was saved.");
  }

  function saveSetupFromForm() {
    if (!TPT_LINKED) return setupUnavailable();
    const su = readSetupForm();
    if (!su) return;
    saveSetupMut.mutate(su, {
      onSuccess: () => {
        setSetupFor(null);
        setNotice(
          su.status === "live"
            ? "Live setup saved on chart. No trade placed."
            : "Watching setup saved on chart. No trade placed.",
        );
        draw();
      },
    });
  }

  async function copySetupSpec() {
    if (!setupFor) return;
    if (!TPT_LINKED) return setupUnavailable();
    const su = readSetupForm();
    if (!su) return;
    const d = S.drawings.find((x) => x.id === setupFor.drawing.id) ?? setupFor.drawing;
    const slope =
      d.type === "h" || !d.b
        ? "level"
        : d.b.price > d.a.price
          ? "uptrend"
          : d.b.price < d.a.price
            ? "downtrend"
            : "level";
    const trigger =
      su.trigger === "line_limit"
        ? `Limit, resting inside the ${slope} (0.3% buffer)`
        : su.trigger === "market"
          ? "Market, already in position"
          : `Close trigger, ${su.tf} close ${su.direction === "long" ? "over" : "under"} ${slope}`;
    const feed = symbol.endsWith("USDT")
      ? `BITUNIX:${symbol} (Bitunix spot)`
      : "confirm chart feed";
    const exitD = su.exitDrawingId
      ? S.drawings.find((x) => x.id === su.exitDrawingId)
      : undefined;
    const exitText = exitD
      ? `close ${su.direction === "long" ? "under" : "over"} exit line (${anchorLabel(S.data, exitD)}) ${exitD.type === "h" || !exitD.b ? fmtAnchor(exitD.a, setupFor.lineTf) : `${fmtAnchor(exitD.a, setupFor.lineTf)} -> ${fmtAnchor(exitD.b, setupFor.lineTf)}`}`
      : su.exitPrice
        ? `close ${su.direction === "long" ? "under" : "over"} ${su.exitPrice}`
        : suExit === "draw_t" || suExit === "draw_h"
          ? "draw new exit line on chart"
          : "none";
    const spec = [
      "Make setup (confirm before creating):",
      `${symbol} ${su.direction}, ${su.instrument}, ${su.category}, ${su.status}`,
      `Trigger: ${trigger} (${anchorLabel(S.data, d)})`,
      `Max wait: ${su.maxWait ?? `default for ${su.tf} (${fmtMaxWait(maxWaitDays(null, su.tf))})`} from created, expires ${fmtExpiry(expiryMs(su.createdAt, su.maxWait, su.tf))}`,
      `Line: ${d.type === "h" ? "horizontal ray" : "trend ray"}, log scale, line timeframe ${setupFor.lineTf}`,
      `Anchors: ${d.type === "h" || !d.b ? fmtAnchor(d.a, setupFor.lineTf) : `${fmtAnchor(d.a, setupFor.lineTf)} -> ${fmtAnchor(d.b, setupFor.lineTf)}`}`,
      `Chart feed: ${feed}`,
      ...(su.entryPrice && su.entryTime
        ? [
            `Entry: ${su.entryPrice} at ${fmtExpiry(su.entryTime * 1000)} (${new Date(su.entryTime * 1000).toISOString()})`,
          ]
        : []),
      `TP: ${su.tp === null ? "none" : su.tp}`,
      `Exit: ${exitText}`,
      su.instrument === "futures"
        ? `Margin: ${su.margin} USDT, leverage ${su.leverage}x (notional ${(su.margin ?? 0) * (su.leverage ?? 0)} USDT)`
        : `Quantity: ${su.size}`,
      `Stop: ${su.sl === null ? "none" : su.sl}`,
      // TPT_HOME cutover (Dec 20 2026, TPT ADR-0025): name the
      // create CLI invocation + landing path in the copied spec.
      SETUP_SPEC_FOOTER,
    ].join("\n");
    setSuSpec(spec);
    try {
      await navigator.clipboard.writeText(spec);
      setSuDone(SETUP_COPIED);
    } catch {
      setSuDone(SETUP_SPEC_READY);
    }
  }

  // ---- pointer interaction (core mousedown/mousemove, touch included) ----
  // Placement/selection on pointerdown, like core mousedown: the
  // library suppresses click generation on touch, so click never fires.
  function clearLongPress() {
    if (lpTimerRef.current !== null) {
      debugLog(
        "longpress-cleared",
        `armedFor=${lpArmedAtRef.current ? Date.now() - lpArmedAtRef.current : "-"}ms downId=${downRef.current?.id ?? "-"} moved=${downRef.current?.moved ? 1 : 0}`,
      );
      window.clearTimeout(lpTimerRef.current);
      lpTimerRef.current = null;
      lpArmedAtRef.current = 0;
    }
  }
  // Core updateCursor(): cursor + OHLC + OHLC+M snap at a point.
  function updateCursorAt(clientX: number, clientY: number, touch: boolean) {
    // Main-pane point: RSI pane drops any free value.
    S.rsiCursorValue = null;
    const free = S.ctrl;
    const a = anchorAt(clientX, clientY, free, touch);
    if (!a) return null;
    // Horizontal snap (Dec 23 2026): cursor x is the snapped
    // bar-slot center, future slots included; pointer in the
    // price axis keeps the raw x (clipped in paint).
    const paneW = Math.max(
      0,
      (chartElRef.current?.clientWidth ?? 0) - S.axisW,
    );
    S.cursorX =
      a.x > paneW ? a.x : (xAtFractionalLogical(a.idx) ?? a.x);
    S.cursorY = a.y;
    S.hoverIdx = a.idx;
    // Snap levels come from the snapped bar's candle, like
    // the sticky cursor; freezing them at drag capture made
    // tap-move snap to a candle the drag had already left.
    // A future slot has no candle: OHLC blanks, no snap.
    const r = S.data[a.idx];
    showOhlc(r ?? null);
    S.snapPrice = null;
    S.snapLabel = "";
    if (r) {
      if (!free) {
        const levels: [string, number][] = [
          ["O", r.open],
          ["H", r.high],
          ["L", r.low],
          ["C", r.close],
          ["M", (r.open + r.close) / 2],
        ];
        let best: [string, number] | null = null;
        let bd = 1e9;
        for (const [lab, pr] of levels) {
          const y = S.series?.priceToCoordinate(pr);
          if (y != null && Math.abs(y - a.y) < bd) {
            bd = Math.abs(y - a.y);
            best = [lab, pr];
          }
        }
        if (best && bd < (touch ? 24 : 14)) {
          S.snapLabel = best[0];
          S.snapPrice = best[1];
        }
      }
    }
    return a;
  }
  function paneTimeH() {
    try {
      return S.chart?.timeScale().height() || 0;
    } catch {
      return 0;
    }
  }
  // Clamp a client point into the chart pane (price axis and
  // time-axis footer excluded) for the normal cursor, so
  // inspect/glide can never lose it inside an axis.
  function clampToPane(clientX: number, clientY: number) {
    const rect = chartElRef.current?.getBoundingClientRect();
    if (!rect) return { x: clientX, y: clientY };
    const maxX = Math.max(rect.left, rect.left + rect.width - S.axisW);
    const maxY = Math.max(rect.top, rect.top + rect.height - paneTimeH());
    return {
      x: Math.min(maxX, Math.max(rect.left, clientX)),
      y: Math.min(maxY, Math.max(rect.top, clientY)),
    };
  }
  // Relative glide point (client coords): the data-space
  // cursor origin re-projected NOW + finger delta from the
  // threshold crossing, clamped to the pane. Re-projecting
  // every move means a refetch autoscale/resize mid-glide
  // cannot jump the cursor (the old pixel origin could).
  function relativeGlidePoint(clientX: number, clientY: number) {
    const gf = S.glideFrom;
    const rect = chartElRef.current?.getBoundingClientRect();
    if (!gf || !rect || !S.chart || !S.series) return null;
    const sx = xAtFractionalLogical(gf.startLogical);
    const sy = S.series.priceToCoordinate(gf.startPrice);
    if (sx === null || sy === null) return null;
    const pt = relativeGlideChartPoint(
      gf,
      sx,
      sy,
      clientX,
      clientY,
      Math.max(0, rect.width - S.axisW),
      Math.max(0, rect.height - paneTimeH()),
    );
    return { x: rect.left + pt.x, y: rect.top + pt.y };
  }
  function clearCursorToLive() {
    S.cursorX = null;
    S.cursorY = null;
    S.rsiCursorValue = null;
    S.snapPrice = null;
    S.hoverIdx = null;
    const last = S.data[S.data.length - 1];
    if (last) {
      ohlcTimeRef.current = null;
      showOhlc(last);
    }
  }

  // Sticky cursor (core setSticky/dismissSticky): anchored
  // time+price, release stays. Still tap anywhere clears it;
  // tap+move moves it relative (glideDrag below), no jump to
  // the finger between taps (Tony, Dec 19 2026).
  function setStickyFrom(a: {
    idx: number;
    time: number;
    price: number;
    x: number;
    y: number;
    logical?: number;
  }) {
    const wasUp = S.sticky !== null;
    // Snapped anchor (Dec 23 2026): logical is the integer
    // bar slot the cursor stands on (future slots included),
    // price stays unsnapped vertically, so release stays on
    // that bar center at the finger's price.
    S.sticky = {
      idx: a.idx,
      logical: a.logical ?? a.idx,
      time: a.time,
      price: S.series?.coordinateToPrice(a.y) ?? a.price,
      snapLabel: S.snapLabel,
      snapPrice: S.snapPrice,
      // Main-pane cursor: RSI pane reads the bar's RSI.
      rsiValue: null,
    };
    if (!wasUp)
      debugLog("sticky-placed", `xy=${fmtDebugXY(a.x, a.y)} idx=${a.idx} px=${fmtDebugNum(S.sticky.price)}`);
  }
  function dismissSticky() {
    debugLog("sticky-dismissed");
    S.sticky = null;
    clearCursorToLive();
    draw();
  }
  // TV gestures (core pointer handlers): one finger scrolls,
  // long-press (450ms still) inspect cursor follows the finger
  // with the chart locked, pinch zooms. Armed tool: touch-drag
  // previews the anchor, release places it. Tap selects a drawing
  // (trash menu); a moved touch is a scroll, never a tap.
  // TV pinch, ours, shared by generic + TP/SL pick + drawing
  // aim paths: capture both fingers + visible range so moves
  // scale width by startDist/dist (1:1 finger tracking)
  // around the midpoint. Sticky up, TP/SL pick, and drawing
  // aim all pinch fine, cursor kept in data space. Chart
  // locks for the pinch; baseline returns when the last
  // finger lifts.
  function beginPinch() {
    if (pointersRef.current.size !== 2 || !S.chart) return;
    const ids = [...pointersRef.current.keys()] as [number, number];
    const p0 = pointersRef.current.get(ids[0]);
    const p1 = pointersRef.current.get(ids[1]);
    const r = S.chart.timeScale().getVisibleLogicalRange();
    const rect = chartElRef.current?.getBoundingClientRect();
    if (!p0 || !p1 || !r || !rect) return;
    const midX = (p0.x + p1.x) / 2;
    const anchor =
      fractionalLogicalAt(midX - rect.left) ?? (r.from + r.to) / 2;
    pinchRef.current = {
      ids,
      dist: Math.max(24, Math.hypot(p1.x - p0.x, p1.y - p0.y)),
      midX,
      from: r.from,
      width: r.to - r.from,
      anchor,
      frac: (anchor - r.from) / (r.to - r.from),
    };
    S.chart.applyOptions({ handleScroll: false, handleScale: false });
    debugLog("pinch-begin", `ids=${pinchRef.current.ids.join("+")} dist=${fmtDebugNum(pinchRef.current.dist, 0)} width=${fmtDebugNum(pinchRef.current.width, 1)}`);
  }
  function pinchMove(e: PointerEvent) {
    const pinch = pinchRef.current;
    if (!pinch || !S.chart) return;
    const p0 = pointersRef.current.get(pinch.ids[0]);
    const p1 = pointersRef.current.get(pinch.ids[1]);
    const rect = chartElRef.current?.getBoundingClientRect();
    if (!p0 || !p1 || !rect) return;
    const dist = Math.hypot(p1.x - p0.x, p1.y - p0.y);
    if (dist < 24) return;
    const midX = (p0.x + p1.x) / 2;
    const paneW = Math.max(1, rect.width - S.axisW);
    const nw = Math.max(4, Math.min(500, (pinch.width * pinch.dist) / dist));
    const frac = pinch.frac + (midX - pinch.midX) / paneW;
    const from = pinch.anchor - frac * nw;
    e.preventDefault();
    S.chart.timeScale().setVisibleLogicalRange({ from, to: from + nw });
    scheduleDraw();
  }
  // Ray-body drag (raydrag.ts): press the selected white ray
  // itself, drag moves the whole ray relative from its
  // drag-start anchors. Anchor grab wins first; touch scroll
  // starting on an unselected ray still scrolls; mouse press
  // selects on down, then the same press drags. Still tap
  // keeps the tap-select menu.
  function armRayDrag(e: PointerEvent, touch: boolean): boolean {
    if (S.selectedId === null || S.drawAim || S.pricePick) return false;
    if (
      S.exitPick &&
      !(
        S.exitPick.candidateId !== null &&
        S.selectedId === S.exitPick.candidateId
      )
    )
      return false;
    const a = anchorAt(e.clientX, e.clientY, e.ctrlKey, touch);
    if (!a) return false;
    const hitIdx = hitDrawingIndex(a.x, a.y, touch);
    const hit = hitIdx >= 0 ? S.drawings[hitIdx] : undefined;
    if (
      !hit ||
      hitIdx !==
        resolveDrawingIndex(S.drawings, S.selectedId, S.selectedIdx)
    )
      return false;
    S.rayDrag = {
      id: hit.id,
      idx: hitIdx,
      pointerId: e.pointerId,
      x0: e.clientX,
      y0: e.clientY,
      at: Date.now(),
      touch,
      moved: false,
      before: {
        a: { ...hit.a },
        b: hit.b ? { ...hit.b } : undefined,
      },
    };
    debugLog("ray-drag-arm", `${debugEventDetail(e)} drawing=${hit.id}`);
    e.preventDefault();
    e.stopPropagation();
    S.chart?.applyOptions({ handleScroll: false, handleScale: false });
    try {
      chartWrapRef.current?.setPointerCapture(e.pointerId);
    } catch {
      /* capture is best-effort */
    }
    return true;
  }
  function applyRayDrag(e: PointerEvent) {
    const rd = S.rayDrag;
    const candles = S.series;
    const chartEl = chartElRef.current;
    if (!rd || !candles || !chartEl || !S.chart) return;
    const d = S.drawings[rd.idx]?.id === rd.id ? S.drawings[rd.idx] : undefined;
    if (!d) return;
    const rect = chartEl.getBoundingClientRect();
    const y = e.clientY - rect.top;
    const pNow = candles.coordinateToPrice(y) as number | null;
    const pStart = candles.coordinateToPrice(rd.y0 - rect.top) as number | null;
    if (pNow === null || pStart === null || !(pStart > 0)) return;
    const ratio = pNow / pStart;
    const spacing = barSpacingPx() ?? 10;
    const dLogical = (e.clientX - rd.x0) / spacing;
    // Snap the dragged anchor-a price to OHLC+M of the candle
    // under the pointer; Shift/Ctrl frees it.
    let snap: number | null = null;
    if (!e.ctrlKey && !e.shiftKey) {
      const a = anchorAt(e.clientX, e.clientY, true, rd.touch);
      const r = a ? S.data[a.idx] : undefined;
      if (r) {
        const levels = [r.open, r.high, r.low, r.close, (r.open + r.close) / 2];
        snap = snapRayPrice(
          levels.map((pr) => candles.priceToCoordinate(pr)),
          levels,
          candles.priceToCoordinate(rd.before.a.price * ratio),
          rd.touch ? 24 : 14,
        );
      }
    }
    const out = translateRay(
      d.type,
      rd.before,
      dLogical,
      ratio,
      snap,
      // Future slots date by extrapolation (Dec 23 2026).
      (idx) => epochAtBarIdx(S.dataEpochs, idx, TF_SECS[S.tf]),
      S.data.length,
      S.data.length - 1 + FUTURE_BARS,
    );
    d.a = out.a;
    if (out.b) d.b = out.b;
    updateCursorAt(e.clientX, e.clientY, rd.touch);
  }
  function restoreDragBefore() {
    if (S.rayDrag) {
      const d = S.rayDrag ? S.drawings[S.rayDrag.idx] : undefined;
      if (d && S.rayDrag) {
        d.a = { ...S.rayDrag.before.a };
        if (S.rayDrag.before.b) d.b = { ...S.rayDrag.before.b };
      }
      S.rayDrag = null;
    }
    if (S.drag && S.dragBefore) {
      const d = S.dragBefore ? S.drawings[S.dragBefore.idx] : undefined;
      if (d) {
        d.a = { ...S.dragBefore.before.a };
        if (S.dragBefore.before.b) d.b = { ...S.dragBefore.before.b };
      }
      S.drag = null;
      S.dragBefore = null;
    }
  }

  function onPointerDown(e: PointerEvent) {
    // TP/SL pick / drawing aim own the gesture: first, return.
    if (S.pricePick) { pickDown(e); return; }
    if (S.drawAim) { drawDown(e); return; }
    const touch = e.pointerType === "touch";
    // A real mouse/pen pointer ends the touch crosshair guard;
    // a touch (re)arms it until then.
    S.touchCrosshairGuard = touch;
    if (touch) {
      // A touch owns the cursor now; a stuck mouse-hover flag
      // must not gate the sticky derivation in draw().
      S.mouseCursor = false;
      // Stale ids from a release the wrapper never saw would
      // read as a permanent second finger: every later touch
      // consumed as a pinch. Only an ownerless tracked id is
      // a leak (cursor.ts): a pinch tail re-grab and a second
      // finger after a long hold are live gestures at any age
      // and must reach the pinch branch below, not heal.
      const staleTouch = shouldHealStaleTouch({
        pointers: pointersRef.current.size,
        hasDown: downRef.current !== null,
        inspecting: S.inspecting,
        dragging: S.drag !== null,
        pinching: S.pinching,
        glideArmed: S.glideDrag || S.glideFrom !== null,
      });
      if (staleTouch) {
        debugLog("stale-touch-heal", debugEventDetail(e));
        pointersRef.current.clear();
        pinchRef.current = null;
        downRef.current = null;
        S.glideDrag = false;
        S.glideFrom = null;
        S.inspecting = false;
        restoreDragBefore();
        S.drag = null;
        S.pinching = false;
        clearLongPress();
        // The leaked gesture may have left the chart locked.
        applyBaseline();
      }
      pointersRef.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
      S.touchActive = true;
      lastTouchAtRef.current = Date.now();
      if (pointersRef.current.size > 1) {
        debugLog("pointerdown-pinch", debugEventDetail(e));
        S.pinching = true;
        clearLongPress();
        if (S.inspecting || S.drag || S.rayDrag || S.glideDrag) {
          S.inspecting = false;
          restoreDragBefore();
          S.drag = null;
          S.glideDrag = false;
          S.glideFrom = null;
          if (!S.sticky) clearCursorToLive();
          draw();
        }
        beginPinch();
        return;
      }
    }
    if (e.pointerType === "mouse" && e.button !== 0) return;
    downRef.current = {
      x: e.clientX,
      y: e.clientY,
      cx: e.clientX,
      cy: e.clientY,
      at: Date.now(),
      id: e.pointerId,
      moved: false,
    };
    // Selected-anchor grab first (mouse + touch), placement mode
    // wins over it (core order).
    if (
      S.selectedId !== null &&
      !S.drawAim &&
      (!S.exitPick ||
        (S.exitPick.candidateId !== null &&
          S.selectedId === S.exitPick.candidateId))
    ) {
      const a = anchorAt(e.clientX, e.clientY, e.ctrlKey, touch);
      const selIdx = resolveDrawingIndex(
        S.drawings,
        S.selectedId,
        S.selectedIdx,
      );
      const d = S.drawings[selIdx];
      if (a && d && S.chart && S.series) {
        const anchors: ["a" | "b", Anchor][] =
          d.type === "h" || !d.b ? [["a", d.a]] : [["a", d.a], ["b", d.b]];
        for (const [k, an] of anchors) {
          const ax = S.chart.timeScale().logicalToCoordinate(an.idx as Logical);
          const ay = S.series.priceToCoordinate(an.price);
          if (
            ax !== null &&
            ay !== null &&
            Math.hypot(ax - a.x, ay - a.y) < (touch ? 22 : 10)
          ) {
            S.drag = { id: d.id, idx: selIdx, key: k };
            S.dragBefore = {
              id: d.id,
              idx: selIdx,
              pointerId: e.pointerId,
              before: { a: { ...d.a }, b: d.b ? { ...d.b } : undefined },
            };
            debugLog("anchor-drag-start", `${debugEventDetail(e)} drawing=${d.id}${k}`);
            // Core anchor-drag lock: preventDefault + chart
            // scroll/scale off for the drag.
            e.preventDefault();
            e.stopPropagation();
            S.chart.applyOptions({ handleScroll: false, handleScale: false });
            try {
              chartWrapRef.current?.setPointerCapture(e.pointerId);
            } catch {
              /* capture is best-effort */
            }
            return;
          }
        }
      }
    }
    if (touch) {
      if (armRayDrag(e, true)) return;
      S.glideDrag = false;
      S.glideFrom = null;
      if (S.sticky && S.chart && S.series) {
        // While the sticky cursor is up, a touch glide anywhere
        // moves it relative, same direction as the finger, instead
        // of scrolling (core glideDrag/glideFrom). The cursor
        // itself does not move on touch-down: a still tap clears
        // it on release (scroll returns after), a moved touch
        // drags it by delta from where it was left. Pinch zooms.
        S.glideDrag = true;
        debugLog("glide-armed", debugEventDetail(e));
        // Data-space origin (RAW price + snapped logical);
        // x/y reset to the threshold crossing on activation.
        S.glideFrom = {
          x: e.clientX,
          y: e.clientY,
          startPrice: S.sticky.price,
          startLogical: S.sticky.logical,
        };
        // Lock now so the first pixels of glide don't scroll.
        S.chart.applyOptions({ handleScroll: false, handleScale: false });
      }
      if (!S.sticky) clearCursorToLive();
      draw();
      const { clientX, clientY, pointerId } = e;
      clearLongPress();
      // Relative glide only (core): with the sticky cursor up, no
      // long-press timer, so holding before gliding never snaps
      // the cursor to the finger. Long-press places only when
      // there is no cursor yet; continuing moves by delta from
      // the captured cursor pos + touch start (glideFrom above).
      if (!S.sticky && !S.exitPick) {
        debugLog("longpress-armed", debugEventDetail(e));
        lpArmedAtRef.current = Date.now();
        lpTimerRef.current = window.setTimeout(() => {
          lpTimerRef.current = null;
          const lpHeld = lpArmedAtRef.current
            ? Date.now() - lpArmedAtRef.current
            : -1;
          lpArmedAtRef.current = 0;
          // Owner-checked (cursor.ts): only the still, tracked
          // touch that armed the timer places, at its CURRENT
          // point (downRef cx/cy), never the stale down point.
          if (
            !longPressCanPlace({
              ownerId: pointerId,
              downId: downRef.current?.id ?? null,
              moved: downRef.current?.moved ?? true,
              tracked: pointersRef.current.has(pointerId),
              hasSticky: S.sticky !== null,
              pinching: S.pinching,
              dragging: S.drag !== null,
              armed: S.drawAim !== null,
              exitPicking: S.exitPick !== null,
            })
          ) {
            debugLog(
              "longpress-blocked",
              `id=${pointerId} held=${lpHeld}ms downId=${downRef.current?.id ?? "-"} moved=${downRef.current?.moved ? 1 : 0} tracked=${pointersRef.current.has(pointerId) ? 1 : 0} sticky=${S.sticky ? 1 : 0} pinch=${S.pinching ? 1 : 0} drag=${S.drag ? 1 : 0} aim=${S.drawAim ? 1 : 0} exit=${S.exitPick ? 1 : 0}`,
            );
            return;
          }
          S.inspecting = true;
          S.glideDrag = false;
          S.glideFrom = null;
          setMenu(null);
          S.chart?.applyOptions({ handleScroll: false, handleScale: false });
          try {
            chartWrapRef.current?.setPointerCapture(pointerId);
          } catch {
            /* capture is best-effort */
          }
          const at = clampToPane(
            downRef.current?.cx ?? clientX,
            downRef.current?.cy ?? clientY,
          );
          debugLog("longpress-fired", `id=${pointerId} at=${fmtDebugXY(at.x, at.y)} held=${lpHeld}ms`);
          const a = updateCursorAt(at.x, at.y, true);
          if (a) setStickyFrom(a);
          draw();
        }, 450);
      }
      return;
    }
    placeAt(e, false);
    armRayDrag(e, false);
  }

  function placeAt(e: PointerEvent, touch: boolean) {
    // Pick/aim own their taps (pick: still tap no-op; aim:
    // still tap confirms the anchor). placeAt is tap-select
    // and existing-exit-ray pick only now.
    if (S.pricePick || S.drawAim) return;
    const now = Date.now();
    // Duplicate-dispatch guard (ADR 14).
    const key = `${Math.round(e.clientX)},${Math.round(e.clientY)}`;
    if (now - S.lastClick < 350 && key === S.lastPlaceKey) return;
    S.lastClick = now;
    S.lastPlaceKey = key;
    const a = anchorAt(e.clientX, e.clientY, e.ctrlKey, touch);
    if (!a) {
      debugLog("place-no-anchor", debugEventDetail(e));
      return;
    }
    debugLog("place", `${debugEventDetail(e)} anchor=${fmtDebugXY(a.x, a.y)} idx=${a.idx} px=${fmtDebugNum(a.price)}`);
    setNotice("");
    if (S.exitPick?.kind === "existing") {
      const hitIdx = hitDrawingIndex(a.x, a.y, touch);
      const hit = hitIdx >= 0 ? S.drawings[hitIdx] : undefined;
      const candidateId =
        hit && hit.id !== S.exitPick.setupId ? hit.id : null;
      S.candidateIdx = candidateId === null ? null : hitIdx;
      S.exitPick.candidateId = candidateId;
      setExitPick((prev) => (prev ? { ...prev, candidateId } : prev));
      draw();
      return;
    }
    if (S.exitPick && S.exitPick.candidateId !== null) return; // check or X next
    // Possible-edit state: tap/click line selects + Make setup/trash
    // menu, tap/click off dismisses. Remove X text is empty-area
    // right-click only (core), so the menu sits two rows above.
    const hitIdx = hitDrawingIndex(a.x, a.y, touch);
    const hit = hitIdx >= 0 ? S.drawings[hitIdx] : undefined;
    debugLog("tap-select", `hit=${hit ? hit.id : "-"}@${hitIdx}`);
    selectDrawingIndex(hit ? hitIdx : null);
    if (hit) {
      setMenu({ x: e.clientX, y: Math.max(8, e.clientY - 56), hitId: hit.id });
    } else {
      setMenu(null);
    }
    draw();
  }

  function onPointerMove(e: PointerEvent) {
    if (S.pricePick) { pickMove(e); return; }
    if (S.drawAim) { drawMove(e); return; }
    if (e.pointerType !== "touch") S.touchCrosshairGuard = false;
    S.ctrl = e.ctrlKey;
    S.shift = e.shiftKey;
    S.lastClient = { x: e.clientX, y: e.clientY };
    const touch = e.pointerType === "touch";
    if (touch && pointersRef.current.has(e.pointerId)) {
      pointersRef.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
    }
    if (touch && S.pinching) { pinchMove(e); return; }
    if (downRef.current && e.pointerId === downRef.current.id) {
      downRef.current.cx = e.clientX;
      downRef.current.cy = e.clientY;
      if (
        Math.hypot(e.clientX - downRef.current.x, e.clientY - downRef.current.y) > 10
      ) {
        downRef.current.moved = true;
        clearLongPress();
      }
    }
    // Inspect/glide has one owner: a non-owner pointer (second
    // finger before pinch registers, synthetic mouse) never
    // moves the cursor.
    if (S.inspecting && e.pointerId !== downRef.current?.id) return;
    if (
      touch &&
      S.glideDrag &&
      downRef.current?.moved &&
      !S.inspecting
    ) {
      S.inspecting = true;
      S.glideDrag = false;
      debugLog("glide-activated", debugEventDetail(e));
      // Resume exact (core): reset the glide origin at the 10px
      // threshold crossing, so the first delta is zero and the
      // cursor resumes from exactly where it was left instead of
      // teleporting by the threshold distance on activation.
      if (S.glideFrom) {
        S.glideFrom.x = e.clientX;
        S.glideFrom.y = e.clientY;
      }
      clearLongPress();
      S.chart?.applyOptions({ handleScroll: false, handleScale: false });
      try {
        chartWrapRef.current?.setPointerCapture(e.pointerId);
      } catch {
        /* capture is best-effort */
      }
    }
    if (S.rayDrag && e.pointerId === S.rayDrag.pointerId) {
      if (
        Math.hypot(e.clientX - S.rayDrag.x0, e.clientY - S.rayDrag.y0) > 10
      ) {
        S.rayDrag.moved = true;
        setMenu(null);
      }
      if (S.rayDrag.moved) {
        applyRayDrag(e);
        scheduleDraw();
      }
      return;
    }
    if (S.drag) {
      const a = anchorAt(e.clientX, e.clientY, e.ctrlKey, touch);
      if (!a) return;
      const d = S.drag ? S.drawings[S.drag.idx] : undefined;
      if (d) d[S.drag.key] = { idx: a.idx, price: a.price, time: a.time };
      updateCursorAt(e.clientX, e.clientY, touch);
      scheduleDraw();
      return;
    }
    if (touch) {
      // Scroll/pinch: no cursor. Inspect: cursor follows
      // the finger relative from glideFrom.
      if (S.inspecting) {
        // Glide: relative from the data-space origin. Inspect
        // (long-press, no glide origin): absolute under the
        // finger, clamped into the pane either way.
        const pt = S.glideFrom
          ? relativeGlidePoint(e.clientX, e.clientY)
          : clampToPane(e.clientX, e.clientY);
        if (!pt) return;
        const a = updateCursorAt(pt.x, pt.y, true);
        if (a) setStickyFrom(a);
        scheduleDraw();
      }
      return;
    }
    const a = updateCursorAt(e.clientX, e.clientY, false);
    if (a && !S.drawAim && chartElRef.current) {
      const hitIdx = hitDrawingIndex(a.x, a.y, false);
      const hit = hitIdx >= 0 ? S.drawings[hitIdx] : undefined;
      chartElRef.current.style.cursor = hit
        ? hitIdx ===
          resolveDrawingIndex(S.drawings, S.selectedId, S.selectedIdx)
          ? "move"
          : "pointer"
        : "crosshair";
      if (S.exitPick?.kind === "existing") {
        const hid = hit && hit.id !== S.exitPick.setupId ? hit.id : null;
        if (hid !== S.pickHoverId) S.pickHoverId = hid;
      }
    }
    scheduleDraw();
  }

  function onPointerUp(e: PointerEvent) {
    // TP/SL pick / drawing aim first, before any generic
    // glide reset: a non-owner release must never clear
    // their drag, and an aim tap confirms only in drawUp.
    if (S.pricePick) { pickUp(e); return; }
    if (S.drawAim) { drawUp(e); return; }
    const touch = e.pointerType === "touch";
    // One gesture owner: a non-owner release (second finger,
    // synthetic mouse) never clears the glide origin, kills
    // the long-press timer, or finalizes inspect/drag. The
    // last tracked finger up still finalizes, so a missed
    // owner release cannot leave the chart locked.
    const owner = downRef.current?.id === e.pointerId;
    if (owner) {
      S.glideDrag = false;
      S.glideFrom = null;
    }
    if (touch) {
      pointersRef.current.delete(e.pointerId);
      lastTouchAtRef.current = Date.now();
      S.touchCrosshairGuard = true;
      if (pointersRef.current.size === 0) {
        S.touchActive = false;
        // Kill the library crosshair/tracking point with the
        // touch, so a later refetch cannot replay it as a
        // ghost cursor/TP line. Guard above swallows the
        // crosshair event this fires.
        S.chart?.clearCrosshairPosition();
      }
    }
    if (owner || pointersRef.current.size === 0) clearLongPress();
    if (S.inspecting && touch && (owner || pointersRef.current.size === 0)) {
      debugLog("inspect-release", debugEventDetail(e));
      // Release stays: sticky cursor + OHLC remain (core).
      S.inspecting = false;
      S.glideDrag = false;
      S.glideFrom = null;
      applyBaseline();
      downRef.current = null;
      draw();
      return;
    }
    if (S.rayDrag && e.pointerId === S.rayDrag.pointerId) {
      const rd = S.rayDrag;
      S.rayDrag = null;
      const d = S.drawings[rd.idx]?.id === rd.id ? S.drawings[rd.idx] : undefined;
      debugLog("ray-drag-end", `${debugEventDetail(e)} moved=${rd.moved ? 1 : 0}`);
      if (rd.moved && d) {
        const after: RayAnchors = {
          a: { ...d.a },
          b: d.b ? { ...d.b } : undefined,
        };
        if (!anchorsEqual(rd.before, after)) {
          // Record even mid-save (temp id): undo un-moves the
          // anchor instead of removing the ray; save success
          // remaps the op and persists the moved anchors.
          recordUndo({ kind: "move", id: d.id, before: rd.before, after, drawing: cloneDrawing(d) });
          if (d.id > 0) updateMut.mutate({ ...d });
        }
      } else if (
        !rd.moved &&
        touch &&
        e.type === "pointerup" &&
        Date.now() - rd.at < 450
      ) {
        placeAt(e, true);
      }
      applyBaseline();
      downRef.current = null;
      draw();
      return;
    }
    if (S.drag && (owner || pointersRef.current.size === 0)) {
      debugLog("anchor-drag-end", debugEventDetail(e));
      const d = S.drag ? S.drawings[S.drag.idx] : undefined;
      const before = S.dragBefore?.before;
      S.drag = null;
      S.dragBefore = null;
      applyBaseline();
      downRef.current = null;
      if (d && before) {
        const after: RayAnchors = {
          a: { ...d.a },
          b: d.b ? { ...d.b } : undefined,
        };
        if (!anchorsEqual(before, after)) {
          recordUndo({ kind: "move", id: d.id, before, after, drawing: cloneDrawing(d) });
          if (d.id > 0) updateMut.mutate({ ...d });
        }
      }
      draw();
      return;
    }
    if (S.pinching) {
      // One finger left: pinch ends but the chart stays
      // locked until it lifts too, so the remaining finger
      // cannot jump-scroll from the library's stale start.
      if (pointersRef.current.size < 2) pinchRef.current = null;
      if (pointersRef.current.size === 0) {
        S.pinching = false;
        applyBaseline();
        debugLog("pinch-end", debugEventDetail(e));
      } else {
        debugLog("pinch-tail", debugEventDetail(e));
      }
      downRef.current = null;
      return;
    }
    if (touch && downRef.current && e.pointerId === downRef.current.id) {
      applyBaseline();
    }
    if (
      touch &&
      downRef.current &&
      e.pointerId === downRef.current.id &&
      e.type === "pointerup"
    ) {
      if (!downRef.current.moved) {
        // Still tap, no move: with the sticky cursor up it clears
        // wherever tapped (Tony, Dec 19 2026: second tap clears,
        // second tap + move moves it relative above). No glide
        // to the tap point, so the cursor never jumps between
        // taps. Held still counts too; exit-pick taps still
        // select their ray instead.
        if (S.sticky && !S.exitPick) {
          debugLog("tap-clear", debugEventDetail(e));
          dismissSticky();
        } else if (Date.now() - downRef.current.at < 450) {
          placeAt(e, true);
        }
      }
    }
    // Only the tracked pointer clears its own down state; a
    // second finger lifting must not orphan the first touch.
    if (!downRef.current || e.pointerId === downRef.current.id)
      downRef.current = null;
  }

  function onContextMenu(e: MouseEvent) {
    debugLog("contextmenu", `xy=${fmtDebugXY(e.clientX, e.clientY)} sinceTouch=${Date.now() - lastTouchAtRef.current}ms`);
    e.preventDefault();
    if (S.exitPick || S.pricePick || S.drawAim) return;
    // Long-press is inspect, never the menu (core).
    if (Date.now() - lastTouchAtRef.current < 1000) return;
    const a = anchorAt(e.clientX, e.clientY, e.ctrlKey, false);
    if (!a) return;
    const hitIdx = hitDrawingIndex(a.x, a.y);
    const hit = hitIdx >= 0 ? S.drawings[hitIdx] : undefined;
    if (hit) selectDrawingIndex(hitIdx);
    setMenu({ x: e.clientX, y: e.clientY, hitId: hit ? hit.id : null, viaContext: true });
    draw();
  }

  // Native capture listeners on the chart wrapper, like core's
  // mousedown capture: the library can stopPropagation before React's
  // delegated handlers see the event. Latest handlers via ref.
  // Move/up/cancel listen on window, not just the wrapper: a
  // drag whose finger lifts over the context bar (or whose
  // pointer capture the device drops) must still finalize,
  // or the stale touch poisons every later TP/SL drag.
  const handlersRef = useRef({ onPointerDown, onPointerMove, onPointerUp, onContextMenu });
  handlersRef.current = { onPointerDown, onPointerMove, onPointerUp, onContextMenu };
  useEffect(() => {
    const el = chartWrapRef.current;
    if (!el) return;
    // Debug log wraps the gesture handlers (Tony Dec 19 2026,
    // log everything): down/up/cancel log before (pre-state)
    // and after (post-state, branch lines between) plus a
    // gesture-summary with the tap/hold/drag duration; EVERY
    // touch/drag move logs (no throttle), only mouse hover
    // throttles with its suppressed count reported. Log-only
    // listeners below (outside taps, compat mouse, click, iOS
    // gesture events, focus/scroll) never touch behavior.
    const targetLabel = (t: EventTarget | null): string => {
      if (!(t instanceof Element)) return "-";
      const label =
        t.getAttribute("aria-label") ||
        (t.textContent ?? "").trim().slice(0, 40) ||
        t.tagName.toLowerCase();
      return label.replace(/\s+/g, " ");
    };
    const down = (e: PointerEvent) => {
      debugGestureStart(e);
      debugLog("pointerdown", debugEventDetail(e));
      // Chart UI buttons (>>) own their tap; never a chart gesture.
      if (
        e.target instanceof Element &&
        e.target.closest("[data-chart-ui]")
      ) {
        debugLog("pointerdown-chart-ui", debugEventDetail(e));
        return;
      }
      handlersRef.current.onPointerDown(e);
      debugLog("pointerdown-done", debugEventDetail(e));
    };
    // Taps outside the chart (context bar check/X/magnet,
    // textbox, debug buttons): duration-tracked and logged
    // too, so the video/log shows exactly what was tapped
    // between chart gestures. Inside taps log via `down`.
    const downOutside = (e: PointerEvent) => {
      if (e.target instanceof Node && el.contains(e.target)) return;
      debugGestureStart(e);
      debugLog(
        "pointerdown-outside",
        `${debugEventDetail(e)} tgt=${targetLabel(e.target)}`,
      );
    };
    const move = (e: PointerEvent) => {
      debugGestureMove(e);
      // Outside the chart, only an active drag/inspect/pick
      // follows the pointer; plain hover stays chart-local.
      const inside =
        e.target instanceof Node && el.contains(e.target);
      if (
        !inside &&
        !downRef.current &&
        !S.glideFrom &&
        !S.inspecting &&
        !S.drag &&
        S.pickG.k === "idle" &&
        S.drawG.k === "idle" &&
        !S.pinching
      ) {
        // A tracked finger dragging outside still logs every
        // move; untracked hover outside throttles.
        if (debugGesturesRef.current.has(e.pointerId) || e.buttons > 0)
          debugLog("pointermove-outside-ignored", debugEventDetail(e));
        else
          debugLogThrottled(
            `move-outside-${e.pointerId}`,
            "pointermove-outside-ignored",
            debugEventDetail(e),
            400,
          );
        return;
      }
      const sigBefore = debugGestureSignature();
      handlersRef.current.onPointerMove(e);
      const transition = debugGestureSignature() !== sigBefore;
      const touch = e.pointerType === "touch";
      if (transition) {
        debugLog("pointermove-transition", debugEventDetail(e));
      } else if (touch || e.buttons > 0 || S.pricePick || S.drawAim) {
        // Dragging: every move, finger location included.
        debugLog("pointermove", debugEventDetail(e));
      } else {
        // Mouse hover: throttled, suppressed count reported.
        debugLogThrottled(
          `move-${e.pointerId}`,
          "pointermove",
          debugEventDetail(e),
          250,
        );
      }
    };
    const up = (e: PointerEvent) => {
      debugLog(e.type, debugEventDetail(e));
      handlersRef.current.onPointerUp(e);
      debugLog(`${e.type}-done`, debugEventDetail(e));
      // Tap/hold/drag duration + travel for every pointer,
      // owner or not, chart or context bar.
      debugGestureEnd(e);
    };
    const leave = (e: PointerEvent) => {
      debugLog("pointerleave", debugEventDetail(e));
      if (e.pointerType === "touch") return;
      // Aiming: the aim cursor stands; generic hover state
      // resumes after drawing ends.
      if (S.drawAim) return;
      clearLongPress();
      S.mouseCursor = false;
      if (S.sticky) {
        S.hoverIdx = S.sticky.idx;
        const sr = S.data[S.sticky.idx];
        // Future sticky: readout blanks, no borrowed candle.
        ohlcTimeRef.current = null;
        showOhlc(sr ?? null);
        scheduleDraw();
        return;
      }
      const last = S.data[S.data.length - 1];
      if (last) { ohlcTimeRef.current = null; showOhlc(last); }
      S.cursorX = null;
      S.cursorY = null;
      S.rsiCursorValue = null;
      S.snapPrice = null;
      S.hoverIdx = null;
      scheduleDraw();
    };
    const ctxMenu = (e: MouseEvent) => handlersRef.current.onContextMenu(e);
    // The library listens to raw touch events, not pointer
    // events, so pointer preventDefault never stopped it: a
    // held TP/SL touch entered its tracking mode and an
    // axis-start touch could rescale price under the drag.
    // While picking or drawing aim, capture-phase touch
    // stops here, before the library's inner listeners;
    // touchend/cancel also preventDefault (passive:false)
    // so iOS sends no compat mouse events or click after
    // the touch (a compat click must never confirm).
    const touchList = (list: TouchList): string =>
      list.length === 0
        ? "-"
        : Array.from(list)
            .map(
              (t) =>
                `${t.identifier}@${fmtDebugXY(t.clientX, t.clientY)} r=${fmtDebugNum(t.radiusX, 0)}x${fmtDebugNum(t.radiusY, 0)} f=${fmtDebugNum(t.force, 2)}`,
            )
            .join("+");
    const blockLibraryTouch = (e: TouchEvent) => {
      // Every raw touch event, every finger: this is the
      // stream the library sees, side by side with pointer*.
      debugLog(
        e.type,
        `touches[${touchList(e.touches)}] changed[${touchList(e.changedTouches)}] pick=${S.pricePick ? 1 : 0} aim=${S.drawAim ? 1 : 0}`,
      );
      if (!S.pricePick && !S.drawAim) return;
      e.stopPropagation();
      if (e.type === "touchend" || e.type === "touchcancel")
        e.preventDefault();
    };
    const touchOpts = { capture: true, passive: false } as const;
    el.addEventListener("touchstart", blockLibraryTouch, touchOpts);
    el.addEventListener("touchmove", blockLibraryTouch, touchOpts);
    el.addEventListener("touchend", blockLibraryTouch, touchOpts);
    el.addEventListener("touchcancel", blockLibraryTouch, touchOpts);
    const captureLog = (e: PointerEvent) =>
      debugLog(e.type, debugEventDetail(e));
    const visibilityLog = () =>
      debugLog("visibility", `state=${document.visibilityState}`);
    const blurLog = () => debugLog("window-blur");
    const focusLog = () => debugLog("window-focus");
    const pageShowLog = (e: PageTransitionEvent) =>
      debugLog("pageshow", `persisted=${e.persisted ? 1 : 0}`);
    const pageHideLog = (e: PageTransitionEvent) =>
      debugLog("pagehide", `persisted=${e.persisted ? 1 : 0}`);
    const orientationLog = () =>
      debugLog(
        "orientationchange",
        `view=${window.innerWidth}x${window.innerHeight}`,
      );
    const scrollLog = () =>
      debugLogThrottled(
        "window-scroll",
        "window-scroll",
        `xy=${fmtDebugXY(window.scrollX, window.scrollY)}`,
        200,
      );
    // Compat mouse + click after a touch (the ghost-event
    // suspect): log-only, capture, never prevented.
    const mouseLog = (e: MouseEvent) =>
      debugLog(
        e.type,
        `xy=${fmtDebugXY(e.clientX, e.clientY)} btn=${e.button} btns=${e.buttons} tgt=${targetLabel(e.target)} sinceTouch=${lastTouchAtRef.current ? Date.now() - lastTouchAtRef.current : "-"}ms`,
      );
    const clickLog = (e: MouseEvent) =>
      debugLog(
        e.type,
        `xy=${fmtDebugXY(e.clientX, e.clientY)} detail=${e.detail} tgt=${targetLabel(e.target)} sinceTouch=${lastTouchAtRef.current ? Date.now() - lastTouchAtRef.current : "-"}ms`,
      );
    // iOS Safari proprietary pinch gestures: if these fire,
    // Safari is trying to zoom the page under the chart.
    type GestureLike = Event & {
      scale?: number;
      rotation?: number;
      clientX?: number;
      clientY?: number;
    };
    const gestureLog = (e: Event) => {
      const g = e as GestureLike;
      debugLog(
        e.type,
        `scale=${fmtDebugNum(g.scale, 3)} rot=${fmtDebugNum(g.rotation, 1)} xy=${fmtDebugXY(g.clientX, g.clientY)}`,
      );
    };
    el.addEventListener("gotpointercapture", captureLog);
    el.addEventListener("lostpointercapture", captureLog);
    el.addEventListener("pointerover", captureLog);
    el.addEventListener("pointerout", captureLog);
    document.addEventListener("visibilitychange", visibilityLog);
    window.addEventListener("blur", blurLog);
    window.addEventListener("focus", focusLog);
    window.addEventListener("pageshow", pageShowLog);
    window.addEventListener("pagehide", pageHideLog);
    window.addEventListener("orientationchange", orientationLog);
    window.addEventListener("scroll", scrollLog, { passive: true });
    el.addEventListener("mousedown", mouseLog, { capture: true });
    el.addEventListener("mouseup", mouseLog, { capture: true });
    document.addEventListener("click", clickLog, { capture: true });
    document.addEventListener("dblclick", clickLog, { capture: true });
    el.addEventListener("gesturestart", gestureLog);
    el.addEventListener("gesturechange", gestureLog);
    el.addEventListener("gestureend", gestureLog);
    window.addEventListener("pointerdown", downOutside, { capture: true });
    el.addEventListener("pointerdown", down, { capture: true });
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    window.addEventListener("pointercancel", up);
    el.addEventListener("pointerleave", leave);
    el.addEventListener("contextmenu", ctxMenu);
    return () => {
      el.removeEventListener("touchstart", blockLibraryTouch, touchOpts);
      el.removeEventListener("touchmove", blockLibraryTouch, touchOpts);
      el.removeEventListener("touchend", blockLibraryTouch, touchOpts);
      el.removeEventListener("touchcancel", blockLibraryTouch, touchOpts);
      el.removeEventListener("gotpointercapture", captureLog);
      el.removeEventListener("lostpointercapture", captureLog);
      el.removeEventListener("pointerover", captureLog);
      el.removeEventListener("pointerout", captureLog);
      document.removeEventListener("visibilitychange", visibilityLog);
      window.removeEventListener("blur", blurLog);
      window.removeEventListener("focus", focusLog);
      window.removeEventListener("pageshow", pageShowLog);
      window.removeEventListener("pagehide", pageHideLog);
      window.removeEventListener("orientationchange", orientationLog);
      window.removeEventListener("scroll", scrollLog);
      el.removeEventListener("mousedown", mouseLog, { capture: true });
      el.removeEventListener("mouseup", mouseLog, { capture: true });
      document.removeEventListener("click", clickLog, { capture: true });
      document.removeEventListener("dblclick", clickLog, { capture: true });
      el.removeEventListener("gesturestart", gestureLog);
      el.removeEventListener("gesturechange", gestureLog);
      el.removeEventListener("gestureend", gestureLog);
      window.removeEventListener("pointerdown", downOutside, { capture: true });
      el.removeEventListener("pointerdown", down, { capture: true });
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      window.removeEventListener("pointercancel", up);
      el.removeEventListener("pointerleave", leave);
      el.removeEventListener("contextmenu", ctxMenu);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);


  // Slide-to-pick handlers (quickswitch.ts Q2 timeframe,
  // Q3 ticker). Touch on the mobile ticker/timeframe
  // buttons only; desktop and mouse never enter the
  // machine, normal tap falls through to onClick. Switch
  // happens once, on release, via chooseTf/chooseSymbol
  // (All tickers opens search); keep/cancel never call
  // them, so cursor, selection, zoom, and undo survive
  // untouched. Resting 150ms on a row preloads it.
  function qsStopTimer() {
    if (qsTimerRef.current !== null) {
      window.clearInterval(qsTimerRef.current);
      qsTimerRef.current = null;
    }
  }
  function qsSyncView() {
    const g = qsRef.current;
    const geom = qsGeomRef.current;
    if (g.k === "open" && geom)
      setQsView({
        kind: qsKindRef.current,
        geom,
        highlight: g.highlight,
        rows: qsRowsRef.current,
      });
    else setQsView(null);
  }
  function qsOpened(how: string) {
    setTfMenuOpen(false);
    setIndsOpen(false);
    dismissQsHint();
    debugLog("qs-open", `${qsKindRef.current}:${how}`);
    qsSyncView();
  }
  function qsApplyTick() {
    const geom = qsGeomRef.current;
    if (!geom) return;
    const r = qsTick(qsRef.current, {
      now: performance.now(),
      x: qsPosRef.current.x,
      y: qsPosRef.current.y,
      geom,
    });
    qsRef.current = r.g;
    if (r.effect === "open") {
      qsOpened("hold");
    } else if (r.effect === "rest" && r.g.k === "open" && r.g.highlight !== null) {
      if (qsKindRef.current === "tf") {
        const row = TF_SLIDE_ROWS[r.g.highlight];
        if (row) prefetchChart(symbol, row);
      } else {
        const row = qsTickerRows(favorites)[r.g.highlight];
        if (row?.symbol) prefetchChart(row.symbol, tf);
      }
    } else if (r.effect === "notice-drawing") {
      setNotice("Finish or cancel the drawing first.");
    }
  }
  function qsInterruptNow(reason: string) {
    const r = qsInterrupt(qsRef.current);
    if (r.effect !== "cancel") return;
    qsRef.current = r.g;
    if (r.suppressClick) qsSuppressClickRef.current = qsKindRef.current;
    qsStopTimer();
    setQsView(null);
    debugLog("qs-cancel", reason);
  }
  // Second finger anywhere, app hidden, rotation: cancel.
  // Registered once; refs only, so no stale closures.
  useEffect(() => {
    const onDown = (e: PointerEvent) => {
      const g = qsRef.current;
      if (g.k !== "idle" && "id" in g && e.pointerId !== g.id)
        qsInterruptNow("second-finger");
    };
    const onHidden = () => {
      if (document.visibilityState === "hidden") qsInterruptNow("hidden");
    };
    const onResize = () => qsInterruptNow("resize");
    window.addEventListener("pointerdown", onDown, { capture: true });
    document.addEventListener("visibilitychange", onHidden);
    window.addEventListener("pagehide", onResize);
    window.addEventListener("resize", onResize);
    window.addEventListener("orientationchange", onResize);
    return () => {
      window.removeEventListener("pointerdown", onDown, { capture: true });
      document.removeEventListener("visibilitychange", onHidden);
      window.removeEventListener("pagehide", onResize);
      window.removeEventListener("resize", onResize);
      window.removeEventListener("orientationchange", onResize);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  function onQsDown(
    e: ReactPointerEvent<HTMLButtonElement>,
    kind: "tf" | "ticker",
  ) {
    if (e.pointerType !== "touch") return;
    if (qsSuppressClickRef.current === kind)
      qsSuppressClickRef.current = null;
    const guard: QsGuard =
      exitPickRef.current !== null || pricePickRef.current !== null
        ? "picking"
        : S.drawAim
          ? "drawing"
          : pointersRef.current.size > 0 || S.touchActive
            ? "chart-busy"
            : "none";
    qsKindRef.current = kind;
    qsRowsRef.current =
      kind === "tf"
        ? TF_SLIDE_ROWS.map((t) => ({ label: t, current: t === tf, all: false }))
        : qsTickerRows(favorites).map((r) => ({
            label: r.label,
            current: r.symbol === symbol,
            all: r.symbol === null,
          }));
    const rect = e.currentTarget.getBoundingClientRect();
    const left = Math.max(4, rect.left - 8);
    qsGeomRef.current = {
      left,
      right:
        left +
        (kind === "tf"
          ? Math.max(84, rect.width + 16)
          : Math.max(132, rect.width + 16)),
      bottom: rect.top - 8,
      rowH: QS_ROW_H,
      count: qsRowsRef.current.length,
    };
    qsPosRef.current = { x: e.clientX, y: e.clientY };
    const r = qsDown(qsRef.current, {
      id: e.pointerId,
      touch: true,
      x: e.clientX,
      y: e.clientY,
      now: performance.now(),
      guard,
    });
    qsRef.current = r.g;
    if (r.effect === "ignore") return;
    try {
      e.currentTarget.setPointerCapture(e.pointerId);
    } catch {
      /* capture is best-effort; window up still lands */
    }
    qsStopTimer();
    qsTimerRef.current = window.setInterval(qsApplyTick, 40);
    debugLog("qs-down", `${kind} guard=${guard}`);
  }
  function onQsMove(e: ReactPointerEvent<HTMLButtonElement>) {
    const geom = qsGeomRef.current;
    if (!geom || qsRef.current.k === "idle") return;
    qsPosRef.current = { x: e.clientX, y: e.clientY };
    const r = qsMove(qsRef.current, {
      id: e.pointerId,
      x: e.clientX,
      y: e.clientY,
      now: performance.now(),
      geom,
    });
    qsRef.current = r.g;
    if (r.effect === "open") {
      qsOpened("slide");
    } else if (r.effect === "highlight") {
      qsSyncView();
    } else if (r.effect === "notice-drawing") {
      setNotice("Finish or cancel the drawing first.");
    }
  }
  function onQsUp(
    e: ReactPointerEvent<HTMLButtonElement>,
    lost: boolean,
  ) {
    const geom = qsGeomRef.current;
    if (!geom || qsRef.current.k === "idle") return;
    const kind = qsKindRef.current;
    const r = qsUp(qsRef.current, {
      id: e.pointerId,
      x: e.clientX,
      y: e.clientY,
      geom,
      current:
        kind === "tf"
          ? TF_SLIDE_ROWS.indexOf(tf)
          : favorites.indexOf(symbol),
      lost,
    });
    if (r.effect === "ignore") return;
    qsRef.current = r.g;
    if (r.suppressClick) qsSuppressClickRef.current = kind;
    qsStopTimer();
    setQsView(null);
    debugLog(
      "qs-up",
      `${kind}:${r.effect}${r.index !== null ? `:${qsRowsRef.current[r.index]?.label ?? r.index}` : ""}`,
    );
    if (r.effect === "choose" && r.index !== null) {
      if (kind === "tf") {
        const next = TF_SLIDE_ROWS[r.index];
        if (next) {
          setTfMenuOpen(false);
          chooseTf(next);
        }
      } else {
        const row = qsTickerRows(favorites)[r.index];
        if (row?.symbol) {
          chooseSymbol(row.symbol);
        } else if (row) {
          // All tickers: the existing search, as a tap opens.
          setTickerHighlight(0);
          setPaneOpen(true);
        }
      }
    }
  }

  // Picking a favorite actually loads that symbol in the Space
  // (core static HTML only relabels the search bar).
  function chooseSymbol(next: string) {
    debugLog("choose-symbol", `from=${symbol} to=${next}`);
    // Aim anchors belong to the old symbol's bars; undo ops
    // reference the old symbol's drawing ids.
    if (next !== symbol) {
      endDrawAim();
      clearUndoStacks();
    }
    viewTouchedRef.current = true;
    if (next !== symbol) showOhlc(null);
    beginSwitchFade(next, tf);
    setSymbol(next);
    queueSaveLastView({ symbol: next, tf });
    pendingTickerEnterRef.current = null;
    setPaneOpen(false);
    setFavFilter("");
    setTickerHighlight(0);
    setMenu(null);
    setNotice("");
    selectDrawingIndex(null);
    S.sticky = null;
  }
  function chooseTf(next: Timeframe) {
    debugLog("choose-tf", `from=${tf} to=${next}`);
    if (next !== tf) endDrawAim();
    viewTouchedRef.current = true;
    beginSwitchFade(symbol, next);
    setTf(next);
    queueSaveLastView({ symbol, tf: next });
  }

  // Placeholder data keeps the previous symbol's payload while the
  // next loads; only treat it as current when it matches, so a
  // failed load (e.g. MES1! on Bitunix spot) never shows the old
  // chart under the new ticker.
  const payload =
    chartQuery.data &&
    chartQuery.data.symbol === symbol &&
    chartQuery.data.tf === tf
      ? chartQuery.data
      : undefined;
  const theme = payload?.theme ?? FALLBACK_THEME;
  const precision = payload?.precision ?? S.precision;
  // Catalog search results (core-ranked). Before the first
  // answer, or when the catalog is unreachable, the pane keeps
  // Favorites and says so; a typed query with no matches is an
  // honest empty, never favorites dressed as results.
  const searchData = tickerSearchQuery.data;
  const catalogError = searchData?.error ?? null;
  // Stale/partial catalog results stay selectable (labeled
  // stale below); Favorites fallback only before the first
  // answer or when the catalog returned nothing at all.
  const catalogFallback =
    !searchData || (catalogError !== null && searchData.results.length === 0);
  const tickerResults =
    catalogFallback
      ? favorites.map((f) => ({
          symbol: f,
          base: f,
          quote: "",
          name: null as string | null,
          precision: 2,
          spot: false,
          futures: false,
          favorite: true,
        }))
      : searchData.results;
  // Pending Enter (T1): resolve only against results fetched
  // for the exact typed text. A failed search request clears
  // the wait and leaves the chart where it is, like a
  // no-match result.
  useEffect(() => {
    const typed = pendingTickerEnterRef.current;
    if (typed === null || !paneOpen) return;
    if (tickerSearchQuery.isError && tickerQuery === typed) {
      pendingTickerEnterRef.current = null;
      return;
    }
    const resolution = resolveTickerEnter({
      typed,
      resultsFor: tickerQuery,
      placeholder: tickerSearchQuery.isPlaceholderData,
      catalogFallback,
      results: tickerResults,
      highlight: tickerHighlight,
    });
    if (resolution.action === "wait") return;
    pendingTickerEnterRef.current = null;
    if (resolution.action === "choose") chooseSymbol(resolution.symbol);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    paneOpen,
    tickerQuery,
    tickerSearchQuery.data,
    tickerSearchQuery.isPlaceholderData,
    tickerSearchQuery.isError,
    catalogFallback,
    tickerHighlight,
  ]);
  // Highlight follows into view (T3): arrowing past the visible
  // rows scrolls the list, never the page (locked shell).
  useEffect(() => {
    if (!paneOpen) return;
    tickerRowRefs.current[
      clampHighlight(tickerHighlight, tickerResults.length)
    ]?.scrollIntoView({ block: "nearest" });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [paneOpen, tickerHighlight, tickerResults.length]);
  // As-of tracks the 1s tick when it is live for this symbol;
  // the full payload time is the fallback (and stale still
  // labels the computed lines, not the ticking close).
  const tickAsOf =
    liveQuery.data?.symbol === symbol ? liveQuery.data.asOf : null;
  const asOfLabel = payload
    ? new Date(tickAsOf ?? payload.asOf).toLocaleTimeString([], {
        hour: "numeric",
        minute: "2-digit",
      })
    : null;
  // Non-blocking chart banner (Tony Dec 20 2026 screenshot):
  // a refused load or stale-cache serve keeps the painted
  // chart up and interactive under a small banner naming
  // what is shown and that retrying is automatic (backoff
  // in the query above); only a first load with nothing
  // painted gets the centered panel. Placeholder data is
  // the previous symbol/TF while a switch loads or fails,
  // so the banner says so instead of dressing the old chart
  // as the new ticker.
  const shownPayload = chartQuery.data;
  // No loading text (Tony Dec 21 2026): fade only.
  // Switch/cold start show no Loading banner/overlay;
  // only a failed first load (nothing painted) gets the
  // error panel. Error/stale/upstream banners below stay.
  const shownState = !shownPayload
    ? "none"
    : shownPayload.symbol === symbol && shownPayload.tf === tf
      ? "matching"
      : "mismatched";
  const errorSurface = chartErrorSurface({
    shown: shownState,
    error: chartQuery.isError,
  });
  // Switch fade bookkeeping: remember what is actually
  // painted (placeholder payload counts: it is the old
  // chart on screen), and clear the dim when the switch
  // resolves, matching payload or error, but never before
  // the minimum hold from the pick: a cache hit paints
  // the new chart dimmed immediately and holds it there
  // for the remaining hold so the transition is actually
  // seen, then fades in; a slow load already past the
  // hold clears at once. Data paint is never delayed.
  paintedKeyRef.current = shownPayload
    ? `${shownPayload.symbol}:${shownPayload.tf}`
    : null;
  useEffect(() => {
    if (!switchDimmed) return;
    const delay = switchFadeClearDelayMs({
      dimStartedAt: switchDimStartedAtRef.current,
      now: Date.now(),
      shown: shownState,
      error: chartQuery.isError,
    });
    if (delay === null) return;
    if (delay === 0) {
      setSwitchDimmed(false);
      return;
    }
    const timer = window.setTimeout(() => setSwitchDimmed(false), delay);
    return () => window.clearTimeout(timer);
  }, [switchDimmed, shownState, chartQuery.isError]);
  const chartLayerFadeStyle = switchFadeStyle(switchDimmed);
  const chartError = chartQuery.isError
    ? chartQuery.error instanceof Error
      ? chartQuery.error.message
      : `Couldn't load ${symbol} ${tf}.`
    : null;
  const shownTime = shownPayload
    ? new Date(shownPayload.asOf).toLocaleTimeString([], {
        hour: "numeric",
        minute: "2-digit",
      })
    : null;
  const chartBanner: { text: string; retry: boolean } | null =
    chartError && shownPayload
      ? {
          text:
            shownPayload.symbol === symbol && shownPayload.tf === tf
              ? `${chartError} Showing ${symbol} ${tf} from ${shownTime}. Retrying automatically.`
              : `Couldn't load ${symbol} ${tf}. ${chartError} Showing ${shownPayload.symbol} ${shownPayload.tf}. Retrying automatically.`,
          retry: true,
        }
      : payload?.stale
        ? {
            text: `${payload.error ?? "Bitunix unreachable."} Showing cached ${symbol} ${tf} from ${shownTime}. Retrying automatically.`,
            retry: true,
          }
        : null;

  const toggleDefs: [keyof Toggles, string][] = [
    ["midpoints", "Midpoints"],
    ["opens", "Opens"],
    ["fvg", "FVG"],
    ["fvgInvalidated", "FVG 🚫"],
    ["activeTrends", "Trends"],
    ["brokenTrends", "Trends 💥"],
    ["invalidatedTrends", "Trends 🚫"],
    ["rsi", "RSI"],
    // RSI Avg is hidden unless RSI is checked (Tony Dec 24
    // 2026); its state remembers across RSI off/on.
    ...(toggles.rsi ? ([["rsiAvg", "RSI Avg"]] as [keyof Toggles, string][]) : []),
    // These two draw the TPT overlay, so they need the link.
    ...(TPT_LINKED
      ? ([
          ["positions", "Positions"],
          ["pnlQty", "P&L / qty"],
        ] as [keyof Toggles, string][])
      : []),
  ];

  // Desktop header hint only. Mobile gets no drawing hint
  // text over the chart (Tony Dec 22 2026: the text and the
  // bottom pill get in the way of drawing); mobile notices
  // (save errors etc.) still overlay below.
  const hint =
    notice ||
    (mode === "h"
      ? "Click to place the Horizontal Ray; hold and move to adjust, release to confirm (snaps to OHLC+M, Shift for free). Escape cancels."
      : mode === "t"
        ? pending
          ? "Click to place the second Trend Ray anchor; hold and move to adjust. Escape cancels."
          : "Click to place the first Trend Ray anchor; hold and move to adjust (snaps to OHLC+M, Shift for free). Escape cancels."
        : "");

  // Shared controls: desktop header/left tools, mobile bottom bar
  // (core body.m moves the same nodes; React re-renders them).
  // UI polish (Dec 20 2026, Tony: "I dislike the bottom icons
  // scrolling"): the mobile bar never scrolls. Every control
  // flexes to the bar width (ticker widest, short symbol without
  // the USDT suffix, full symbol in aria-label/title), buttons
  // are flat on the bar surface with a green tint for the active
  // state instead of chunky boxes with outlines, and hairline
  // dividers group ticker/timeframe, drawing, indicators/ellipsis.
  // Desktop header/rail, sheets, and ticker pane take the same
  // language. Core render() mirrors the flat no-scroll bar.
  const shortSymbol = qsShortSymbol(symbol);
  const barButtonClass = (active: boolean) =>
    `flex h-11 min-h-0 min-w-0 items-center justify-center gap-1 rounded-lg leading-none transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#2962ff] ${
      active
        ? "bg-[#00e676]/15 text-[#00e676] ring-1 ring-inset ring-[#00e676]/50"
        : "text-[#d1d4dc] active:bg-[#2a2e39]"
    }`;
  const tickerInput = (
    <button
      type="button"
      aria-label={`Search ticker, ${symbol}`}
      title={symbol}
      onPointerDown={isMobile ? (e) => onQsDown(e, "ticker") : undefined}
      onPointerMove={isMobile ? onQsMove : undefined}
      onPointerUp={isMobile ? (e) => onQsUp(e, false) : undefined}
      onPointerCancel={isMobile ? (e) => onQsUp(e, true) : undefined}
      onContextMenu={isMobile ? (e) => e.preventDefault() : undefined}
      onClick={() => {
        if (qsSuppressClickRef.current === "ticker") {
          qsSuppressClickRef.current = null;
          return;
        }
        setTickerHighlight(0);
        setPaneOpen(true);
      }}
      style={
        isMobile
          ? { touchAction: "none", WebkitTouchCallout: "none" }
          : undefined
      }
      className={
        isMobile
          ? `${barButtonClass(qsView?.kind === "ticker")} flex-[1.5] select-none px-1 text-[15px] font-bold ${qsView?.kind === "ticker" ? "" : "text-white"}`
          : "flex h-8 min-h-0 w-[136px] shrink-0 items-center gap-1.5 rounded-lg border border-[#2a2e39] bg-[#1e222d] px-2.5 text-sm font-bold leading-none text-white transition-colors hover:border-[#434651] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#2962ff]"
      }
    >
      {!isMobile && (
        <svg width="14" height="14" viewBox="0 0 24 24" aria-hidden="true" className="shrink-0 text-[#787b86]">
          <circle cx="11" cy="11" r="7" fill="none" stroke="currentColor" strokeWidth="2.4" />
          <path d="M16.5 16.5L21 21" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" />
        </svg>
      )}
      <span className="min-w-0 truncate">{isMobile ? shortSymbol : symbol}</span>
      {/* Mobile chevron points up: the slide-to-pick hint
          arrow (Q4). Desktop keeps the dropdown chevron. */}
      <svg width="10" height="10" viewBox="0 0 24 24" aria-hidden="true" className="shrink-0 text-[#787b86]">
        <path
          d={isMobile ? "M5 15l7-7 7 7" : "M5 9l7 7 7-7"}
          fill="none"
          stroke="currentColor"
          strokeWidth="3"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
    </button>
  );
  const timeframeGroup = (
    <div
      className="flex shrink-0 items-center gap-0.5 rounded-lg border border-[#2a2e39] bg-[#131722] p-0.5"
      role="group"
      aria-label="Timeframe"
    >
      {TIMEFRAMES.map((t) => (
        <button
          key={t}
          type="button"
          aria-label={`Timeframe ${t}`}
          aria-pressed={tf === t}
          onPointerDown={() => prefetchChart(symbol, t)}
          onMouseEnter={() => prefetchChart(symbol, t)}
          onFocus={() => prefetchChart(symbol, t)}
          onClick={() => chooseTf(t)}
          className={`h-7 min-h-0 rounded-md px-2.5 text-[13px] leading-none transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#2962ff] ${
            tf === t
              ? "bg-[#00e676]/15 font-bold text-[#00e676]"
              : "text-[#b2b5be] hover:bg-[#1e222d] hover:text-white"
          }`}
        >
          {t}
        </button>
      ))}
    </div>
  );
  const manageButton = (
    <button
      type="button"
      aria-label={MANAGE_LABEL}
      aria-expanded={manageOpen}
      title={MANAGE_LABEL}
      onClick={() => {
        setManageOpen((v) => !v);
        setTfMenuOpen(false);
        setIndsOpen(false);
      }}
      className={
        isMobile
          ? `${barButtonClass(manageOpen)} flex-[0.9]`
          : `flex h-8 min-h-0 shrink-0 items-center gap-1.5 rounded-lg border px-2.5 text-[13px] leading-none transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#2962ff] ${
              manageOpen
                ? "border-[#00e676]/50 bg-[#00e676]/15 text-[#00e676]"
                : "border-[#2a2e39] bg-[#131722] text-[#b2b5be] hover:bg-[#1e222d] hover:text-white"
            }`
      }
    >
      <svg width={isMobile ? 20 : 16} height={isMobile ? 20 : 16} viewBox="0 0 24 24" aria-hidden="true">
        <circle cx="5" cy="12" r="1.9" fill="currentColor" />
        <circle cx="12" cy="12" r="1.9" fill="currentColor" />
        <circle cx="19" cy="12" r="1.9" fill="currentColor" />
      </svg>
      {!isMobile && "Manage"}
    </button>
  );
  const sourceLabel = (
    <span className="shrink-0 whitespace-nowrap text-[12px] text-[#787b86]">
      Bitunix spot, log
      {asOfLabel ? ` · as of ${asOfLabel}` : ""}
      {payload?.stale ? " · stale (core fetch failed)" : ""}
    </span>
  );
  const toggleList = (sheet: boolean) => (
    <div
      className={
        sheet
          ? "grid grid-cols-2 gap-x-1.5 text-sm"
          : "mt-1 flex flex-wrap items-center gap-x-3 text-[13px] leading-tight text-[#b2b5be]"
      }
    >
      {toggleDefs.map(([key, label]) => (
        <label
          key={key}
          className={
            sheet
              ? "flex min-h-11 cursor-pointer items-center gap-2.5 rounded-lg px-2 py-1 active:bg-[#1e222d]"
              : "flex min-h-5 cursor-pointer items-center gap-1.5 hover:text-white"
          }
        >
          <input
            type="checkbox"
            className={`${
              sheet ? "h-[18px] w-[18px]" : "h-[13px] w-[13px]"
            } min-h-0 min-w-0 shrink-0 accent-[#00e676]`}
            checked={toggles[key]}
            onChange={(e) => flipToggle(key, e.target.checked)}
          />
          {label}
        </label>
      ))}
    </div>
  );
  const toolButtonClass = (active: boolean) =>
    isMobile
      ? `${barButtonClass(active)} flex-1`
      : `flex h-11 w-10 items-center justify-center rounded-lg leading-none transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#2962ff] ${
          active
            ? "bg-[#00e676]/15 text-[#00e676] ring-1 ring-inset ring-[#00e676]/50"
            : "text-[#d1d4dc] hover:bg-[#1e222d] active:bg-[#2a2e39]"
        }`;
  const toolButtons = (
    <>
      <button
        type="button"
        aria-label="Horizontal Ray"
        aria-pressed={mode === "h"}
        title="Horizontal Ray"
        onClick={() => toggleTool("h")}
        className={toolButtonClass(mode === "h")}
      >
        <svg width="26" height="18" viewBox="0 0 26 18" aria-hidden="true">
          <circle cx="5" cy="9" r="3" fill="currentColor" />
          <line x1="8" y1="9" x2="24" y2="9" stroke="currentColor" strokeWidth="2" />
        </svg>
      </button>
      <button
        type="button"
        aria-label="Trend Ray"
        aria-pressed={mode === "t"}
        title="Trend Ray"
        onClick={() => toggleTool("t")}
        className={toolButtonClass(mode === "t")}
      >
        <svg width="26" height="18" viewBox="0 0 26 18" aria-hidden="true">
          <circle cx="4" cy="14" r="3" fill="currentColor" />
          <circle cx="15" cy="7" r="3" fill="currentColor" />
          <line x1="4" y1="14" x2="24" y2="2" stroke="currentColor" strokeWidth="2" />
        </svg>
      </button>
      <button
        type="button"
        aria-label="Undo drawing"
        title="Undo drawing"
        disabled={undoCount === 0}
        onClick={() => void undoDrawings()}
        className={`${toolButtonClass(false)} disabled:opacity-30`}
      >
        <svg width="20" height="18" viewBox="0 0 24 24" aria-hidden="true">
          <path d="M9 14L4 9l5-5M4 9h9a7 7 0 0 1 0 14h-3" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </button>
      <button
        type="button"
        aria-label="Redo drawing"
        title="Redo drawing"
        disabled={redoCount === 0}
        onClick={() => void redoDrawings()}
        className={`${toolButtonClass(false)} disabled:opacity-30`}
      >
        <svg width="20" height="18" viewBox="0 0 24 24" aria-hidden="true">
          <path d="M15 14l5-5-5-5M20 9h-9a7 7 0 0 0 0 14h3" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </button>
      {drawingCount > 0 && !isMobile && (
        <button
          type="button"
          aria-label={`Remove ${drawingCount} drawing${drawingCount === 1 ? "" : "s"}`}
          title={`Remove ${drawingCount} drawing${drawingCount === 1 ? "" : "s"}`}
          onClick={removeAll}
          className="flex h-11 w-10 flex-col items-center justify-center gap-0.5 rounded-lg text-[11px] leading-none text-[#b2b5be] transition-colors hover:bg-[#1e222d] hover:text-[#ff8a80] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#2962ff]"
        >
          <TrashIcon />
          <span>{drawingCount}</span>
        </button>
      )}
    </>
  );

  const picking = exitPick !== null || pricePick !== null;
  const pickLabel = !exitPick
    ? ""
    : exitPick.candidateId !== null
      ? "Confirm exit ray"
      : exitPick.kind === "existing"
        ? S.drawings.some((d) => d.id !== exitPick.setupId)
          ? "Tap exit ray"
          : "No other rays to pick"
        : exitPick.kind === "draw_h"
          ? isMobile
            ? "Drag, tap confirms exit ray"
            : "Click places exit ray, hold+move adjusts"
          : pending
            ? isMobile
              ? "Drag, tap confirms anchor 2"
              : "Click places anchor 2, hold+move adjusts"
            : isMobile
              ? "Drag, tap confirms anchor 1"
              : "Click places anchor 1, hold+move adjusts";
  const exitRayDrawing = suExitLine
    ? S.drawings.find((d) => d.id === Number(suExitLine))
    : undefined;
  // TP always green (profit), SL always red (loser); no
  // direction gating.
  const tpColor = "#00e676";
  const slColor = "#ff5252";
  // Magnet (snap override) for TP/SL pick.
  const snapOff = pricePick?.snapOff ?? false;
  const magnetButton = isMobile ? (
    <button
      type="button"
      aria-label="Snap override"
      aria-pressed={snapOff}
      title={snapOff ? "Snap off: free price" : "Snap on: OHLC+M"}
      onClick={toggleSnapOverride}
      className={`flex h-11 w-11 min-h-0 shrink-0 items-center justify-center rounded-full ${
        snapOff ? "bg-[#ffb74d]" : "bg-[#2a2e39]"
      }`}
    >
      <svg width="20" height="20" viewBox="0 0 24 24" aria-hidden="true">
        <path
          d="M6 3v9a6 6 0 0 0 12 0V3h-4.5v9a1.5 1.5 0 0 1-3 0V3H6z"
          fill={snapOff ? "#05070a" : "#ffffff"}
        />
        <path
          d="M6 7h4.5M13.5 7H18"
          stroke={snapOff ? "#ffb74d" : "#2a2e39"}
          strokeWidth="1.6"
        />
        {snapOff && (
          <path
            d="M4 20L20 4"
            stroke="#ff5252"
            strokeWidth="2.4"
            strokeLinecap="round"
          />
        )}
      </svg>
    </button>
  ) : (
    <span className="text-[12px] opacity-60">Shift = free</span>
  );

  return (
    <OneScreen maxWidth="100%" className="bg-[#05070a] text-[#d1d4dc]">
      {picking ? null : isMobile ? (
        // Mobile: 11px OHLC single line on top, everything else in
        // the bottom bar (core body.m).
        <header
          className="border-b border-[#1e222d] bg-[#0b0e14] pt-safe"
          style={{
            paddingLeft: "max(8px, env(safe-area-inset-left))",
            paddingRight: "max(8px, env(safe-area-inset-right))",
          }}
        >
          <div className="flex items-center gap-2 py-1">
            <div className="min-w-0 flex-1">
              <OhlcReadout candle={ohlc} theme={theme} precision={precision} compact />
            </div>
            {payload?.stale && (
              <span className="shrink-0 text-[11px] leading-none text-[#ffb74d]">stale</span>
            )}
          </div>
        </header>
      ) : (
        <header className="border-b border-[#1e222d] bg-[#0b0e14] px-3.5 pb-1.5 text-sm pt-safe">
          <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 pt-2">
            {/* Single ticker in a search bar, top left (core render()).
                Clicking opens the centered Favorites pane. */}
            {tickerInput}
            {timeframeGroup}
            {manageButton}
            {sourceLabel}
          </div>
          <OhlcReadout candle={ohlc} theme={theme} precision={precision} />
          {toggleList(false)}
          {hint && (
            <p role="status" className="pb-0.5 text-[12px] leading-tight text-[#00e676]">
              {hint}
            </p>
          )}
        </header>
      )}

      <OneScreen.Fill className="relative min-h-0">
        <div className="flex h-full">
          {!isMobile && !picking && (
            <div
              className="flex w-12 shrink-0 flex-col items-center gap-1 border-r border-[#1e222d] bg-[#0b0e14] px-1 pt-2"
              aria-label="Drawing tools"
            >
              {toolButtons}
            </div>
          )}

          {/* Chart column: candles over the RSI pane/strip, so
              both panes share the same left edge and width and
              their bar slots align (backlog R2). */}
          <div className="flex min-w-0 flex-1 flex-col">
          {/* touch-action:none (core #chart): touch drags move
              anchors / pan the chart, never scroll-shift the page. */}
          <div
            ref={chartWrapRef}
            className="relative min-h-0 min-w-0 flex-1 touch-none select-none [-webkit-touch-callout:none]"
          >
            {/* Switch fade dims only the chart layers; the
                price-axis label, banner, and >> button stay
                at full strength (perf.ts switchFade*). */}
            <canvas
              ref={fvgCanvasRef}
              className="pointer-events-none absolute inset-0 z-[1] h-full w-full"
              style={chartLayerFadeStyle}
              aria-hidden="true"
            />
            <div
              ref={chartElRef}
              className="absolute inset-0 z-[2] cursor-crosshair"
              style={chartLayerFadeStyle}
              role="img"
              aria-label={`${symbol} ${tf} candlestick chart, log scale, with FVGs, midpoint dots, defended opens, and computed trend candidates`}
            />
            <canvas
              ref={overlayRef}
              className="pointer-events-none absolute inset-0 z-[5] h-full w-full"
              style={chartLayerFadeStyle}
              aria-hidden="true"
            />
            {isMobile && !picking && notice && (
              <p
                role="status"
                className={`pointer-events-none absolute left-2 z-[7] max-w-[85%] rounded bg-[#131722]/90 px-2 py-1 text-[12px] leading-tight text-[#00e676] ${
                  DEBUG_LOG_ACTIVE ? "top-[52px]" : "top-2"
                }`}
              >
                {notice}
              </p>
            )}
            {/* Failed first load only: error panel replaces
                the (removed) cold overlay; no loading text
                on switch/cold start, fade only. */}
            {errorSurface === "error-panel" && (
              <div className="absolute inset-0 z-[6] flex flex-col items-center justify-center gap-3 bg-[#05070a]/85 px-6 text-center">
                <p className="text-sm">{chartError}</p>
                <p className="text-[12px] text-[#787b86]">
                  Retrying automatically.
                </p>
                <button
                  type="button"
                  onClick={refreshChart}
                  className="rounded bg-[#2a2e39] px-3 text-sm"
                >
                  Retry
                </button>
              </div>
            )}
            {chartBanner && !picking && (
              <div className="pointer-events-none absolute inset-x-2 bottom-[76px] z-[8] flex justify-center">
                <div
                  role="status"
                  className="pointer-events-auto flex max-w-full items-center gap-2 rounded-full border border-[#ffb74d]/40 bg-[#131722]/95 py-1 pl-3 pr-1 text-[12px] leading-tight text-[#ffb74d] shadow-lg"
                >
                  <span className="min-w-0">{chartBanner.text}</span>
                  {chartBanner.retry && (
                    <button
                      type="button"
                      onClick={refreshChart}
                      disabled={chartQuery.isFetching}
                      className="min-h-8 shrink-0 rounded-full bg-[#2a2e39] px-2.5 text-[12px] font-semibold text-white disabled:opacity-50"
                    >
                      {chartQuery.isFetching ? "Retrying…" : "Retry"}
                    </button>
                  )}
                </div>
              </div>
            )}
            {/* >> return to current bars (Tony Dec 21 2026):
                bottom-right of the pane, only 15+ bars back
                in history, never while projecting into the
                future; preserves zoom, shifts to latest + 2. */}
            {scrolledBack && !picking && !mode && (
              <button
                type="button"
                data-chart-ui="to-current"
                aria-label="Go to current bars"
                title="Go to current bars"
                onClick={goToCurrentBars}
                className="absolute bottom-[34px] right-[86px] z-[8] flex h-10 w-11 items-center justify-center rounded-full border border-[#363a45] bg-[#1e222d]/95 text-[#d1d4dc] shadow-[0_4px_14px_rgba(0,0,0,.5)] transition-colors hover:bg-[#2a2e39] active:bg-[#363a45] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#2962ff] sm:h-8"
              >
                <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 5l7 7-7 7M13 5l7 7-7 7" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" /></svg>
              </button>
            )}
            {/* Current-price label inside the price axis (Tony
                Dec 20 2026, TV screenshot): price over the
                candle-close countdown in the bull/bear box.
                paint() positions/colors it in the axis label
                stack; hidden until the first paint with data.
                Always up while data shows, picking included:
                it is the current price, not a chip. */}
            <div
              ref={lastPriceLabelRef}
              role="timer"
              aria-label={`Current price and time until the ${tf} candle closes`}
              className="pointer-events-none absolute z-[6] box-border overflow-hidden rounded-r-[2px] tabular-nums"
              style={{
                display: "none",
                // Text at axis+10 like the library TP/entry
                // labels (box left on the axis boundary,
                // set in paint()).
                paddingLeft: AXIS_LABEL_TEXT_LEFT - AXIS_LABEL_LEFT,
                fontFamily:
                  "-apple-system, BlinkMacSystemFont, 'Trebuchet MS', Roboto, Ubuntu, sans-serif",
                fontSize: 12,
                lineHeight: "17px",
              }}
            >
              <span ref={lastPriceTextRef} className="block" />
              <span ref={countdownTextRef} className="block" />
            </div>
          </div>

          {/* RSI lower pane (Tony Dec 24 2026, backlog R2/R5):
              about 1/4 of the chart height, dates on its time
              axis at the bottom, white RSI + yellow Avg, axis
              scale + current-value pills from the library.
              Collapses to the strip below; hides while picking. */}
          {rsiExpanded ? (
            <div
              className="relative shrink-0 border-t border-[#1e222d] bg-[#05070a]"
              style={{ flexBasis: "25%", minHeight: 84 }}
            >
              <div
                ref={rsiElRef}
                className="absolute inset-0 cursor-crosshair touch-none select-none [-webkit-touch-callout:none]"
                style={chartLayerFadeStyle}
                role="img"
                aria-label={`${symbol} ${tf} RSI 14 pane${toggles.rsiAvg ? " with 14-period average" : ""}`}
              />
              <div className="pointer-events-none absolute left-1 top-1 z-[6] flex items-center gap-1.5 text-[12px] leading-none">
                <button
                  type="button"
                  aria-label="Collapse RSI pane"
                  title="Collapse RSI pane"
                  onClick={toggleRsiCollapsed}
                  className="pointer-events-auto flex h-6 w-6 min-h-0 items-center justify-center rounded text-[#787b86] transition-colors hover:bg-[#1e222d] hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#2962ff]"
                >
                  <svg width="12" height="12" viewBox="0 0 24 24" aria-hidden="true">
                    <path d="M5 9l7 7 7-7" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" />
                  </svg>
                </button>
                {/* Cursor legend only: hidden at rest, paint
                    shows it while the cursor is up. */}
                <span
                  ref={rsiLegendRef}
                  className="hidden items-center gap-1.5"
                >
                  <span className="font-semibold text-white">RSI 14</span>
                  <span
                    ref={rsiLegendValueRef}
                    className="tabular-nums text-white"
                  >
                    {formatRsi(rsiReadoutRef.current.rsi)}
                  </span>
                  {toggles.rsiAvg && (
                    <>
                      <span style={{ color: RSI_AVG_COLOR }}>Avg</span>
                      <span
                        ref={rsiLegendAvgRef}
                        className="tabular-nums"
                        style={{ color: RSI_AVG_COLOR }}
                      >
                        {formatRsi(rsiReadoutRef.current.avg)}
                      </span>
                    </>
                  )}
                </span>
              </div>
            </div>
          ) : toggles.rsi && rsiCollapsed && !picking ? (
            <button
              type="button"
              aria-label="Expand RSI pane"
              title="Expand RSI pane"
              onClick={toggleRsiCollapsed}
              className="flex h-[30px] min-h-0 shrink-0 items-center gap-2 border-t border-[#1e222d] bg-[#0b0e14] px-2 text-left text-[12px] leading-none transition-colors hover:bg-[#131722] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#2962ff]"
            >
              <svg width="12" height="12" viewBox="0 0 24 24" aria-hidden="true" className="shrink-0 text-[#787b86]">
                <path d="M5 15l7-7 7 7" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
              <span className="font-semibold text-white">RSI 14</span>
              <span ref={rsiStripValueRef} className="tabular-nums text-white">
                {formatRsi(rsiReadoutRef.current.rsi)}
              </span>
              {toggles.rsiAvg && (
                <>
                  <span style={{ color: RSI_AVG_COLOR }}>Avg</span>
                  <span
                    ref={rsiStripAvgRef}
                    className="tabular-nums"
                    style={{ color: RSI_AVG_COLOR }}
                  >
                    {formatRsi(rsiReadoutRef.current.avg)}
                  </span>
                </>
              )}
            </button>
          ) : null}
          </div>
        </div>
        {!DEBUG_LOG_ACTIVE ? null : debugOn ? (
          <div
            className="pointer-events-none absolute top-2 z-[90] w-[min(94vw,460px)] rounded-lg border border-[#2a2e39] bg-black/85 shadow-2xl"
            style={{ left: isMobile ? 8 : 56 }}
          >
            <div className="flex flex-nowrap items-center gap-1.5 px-2 pt-1.5">
              <span className="mr-auto min-w-0 truncate whitespace-nowrap font-mono text-[12px] font-bold leading-none text-[#00e676]">
                DEBUG {symbol} {tf} ·{debugCount}
              </span>
              <button
                type="button"
                aria-label="Copy debug log"
                onClick={copyDebugLog}
                className="pointer-events-auto min-h-9 shrink-0 whitespace-nowrap rounded bg-[#2a2e39] px-2.5 text-[12px] font-bold leading-none text-white"
              >
                Copy
              </button>
              <button
                type="button"
                aria-label="Clear debug log"
                onClick={clearDebugLog}
                className="pointer-events-auto min-h-9 shrink-0 whitespace-nowrap rounded bg-[#2a2e39] px-2.5 text-[12px] font-bold leading-none text-white"
              >
                Clear
              </button>
              <button
                type="button"
                aria-label="Hide debug log"
                aria-pressed={true}
                onClick={() => toggleDebugLog(false)}
                className="pointer-events-auto min-h-9 shrink-0 whitespace-nowrap rounded bg-[#00e676] px-2.5 text-[12px] font-bold leading-none text-[#05070a]"
              >
                Hide
              </button>
            </div>
            {debugCopyStatus && (
              <div role="status" className="px-2 pt-1 text-[11px] leading-none text-[#ffb74d]">
                {debugCopyStatus}
              </div>
            )}
            <div
              ref={debugPanelRef}
              role="log"
              aria-label="Debug log"
              className="max-h-[42dvh] overflow-y-auto px-2 pb-2 pt-1 font-mono text-[12.5px] leading-[1.45] text-[#e8eaed]"
            >
              {debugLines.length === 0 ? (
                <div className="opacity-70">
                  No events yet. Clear, then one gesture: tap, hold, drag, pinch. Copy right after.
                </div>
              ) : (
                debugLines.map((line, i) => (
                  <div key={`${i}-${line.slice(0, 24)}`} className="[overflow-wrap:anywhere]">
                    {line}
                  </div>
                ))
              )}
            </div>
          </div>
        ) : (
          <button
            type="button"
            aria-label="Show debug log"
            aria-pressed={false}
            title="Show debug log"
            onClick={() => toggleDebugLog(true)}
            className="absolute top-2 z-[90] min-h-9 rounded-full border border-[#2a2e39] bg-black/60 px-2.5 font-mono text-[11px] font-bold leading-none text-[#787b86]"
            style={{ left: isMobile ? 8 : 56 }}
          >
            Debug
          </button>
        )}
      </OneScreen.Fill>

      {/* Mobile bottom bar (core body.m #bar): ticker, timeframe,
          drawing tools, Indicators, ellipsis in thumb reach. Fitted
          flex, never scrolls (Dec 20 2026 polish): every control
          shares the bar width, hairlines group them. */}
      {isMobile && !picking && (
        <div className="border-t border-[#1e222d] bg-[#0b0e14] pb-safe">
          <div
            className="flex items-center gap-0.5 px-1.5 py-1.5"
            style={{
              paddingLeft: "max(6px, env(safe-area-inset-left))",
              paddingRight: "max(6px, env(safe-area-inset-right))",
            }}
            aria-label="Chart controls"
          >
            {tickerInput}
            <button
              type="button"
              aria-label={`Timeframe ${tf}, change timeframe`}
              aria-expanded={tfMenuOpen}
              onPointerDown={(e) => onQsDown(e, "tf")}
              onPointerMove={onQsMove}
              onPointerUp={(e) => onQsUp(e, false)}
              onPointerCancel={(e) => onQsUp(e, true)}
              onContextMenu={(e) => e.preventDefault()}
              onClick={() => {
                if (qsSuppressClickRef.current === "tf") {
                  qsSuppressClickRef.current = null;
                  return;
                }
                setTfMenuOpen((v) => !v);
                setIndsOpen(false);
              }}
              style={{ touchAction: "none", WebkitTouchCallout: "none" }}
              className={`${barButtonClass(tfMenuOpen || qsView?.kind === "tf")} flex-[0.95] select-none px-0.5 text-[13px] font-bold ${
                tfMenuOpen || qsView?.kind === "tf" ? "" : "text-white"
              }`}
            >
              {tf}
              {/* Up chevron: slide-to-pick hint arrow (Q4). */}
              <svg width="9" height="9" viewBox="0 0 24 24" aria-hidden="true" className="shrink-0 text-[#787b86]">
                <path d="M5 15l7-7 7 7" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            </button>
            <span aria-hidden="true" className="mx-0.5 h-6 w-px shrink-0 bg-[#2a2e39]" />
            {toolButtons}
            <span aria-hidden="true" className="mx-0.5 h-6 w-px shrink-0 bg-[#2a2e39]" />
            <button
              type="button"
              aria-label="Indicators"
              aria-expanded={indsOpen}
              onClick={() => { setIndsOpen((v) => !v); setTfMenuOpen(false); }}
              className={`${barButtonClass(indsOpen)} flex-1`}
            >
              <IndicatorsIcon />
            </button>
            {manageButton}
          </div>
        </div>
      )}
      {isMobile && !picking && tfMenuOpen && (
        <>
          <div className="fixed inset-0 z-[29]" onClick={() => setTfMenuOpen(false)} aria-hidden="true" />
          <div
            role="dialog"
            aria-label="Timeframe"
            className="fixed left-2 bottom-safe-offset-16 z-[30] flex gap-1 rounded-2xl border border-[#2a2e39] bg-[#131722] p-1.5 shadow-2xl"
          >
            {TIMEFRAMES.map((t) => (
              <button
                key={t}
                type="button"
                aria-label={`Timeframe ${t}`}
                aria-pressed={tf === t}
                onPointerDown={() => prefetchChart(symbol, t)}
                onMouseEnter={() => prefetchChart(symbol, t)}
                onFocus={() => prefetchChart(symbol, t)}
                onClick={() => { chooseTf(t); setTfMenuOpen(false); }}
                className={`h-11 min-h-0 min-w-12 rounded-lg px-2 text-sm leading-none transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#2962ff] ${
                  tf === t
                    ? "bg-[#00e676]/15 font-bold text-[#00e676] ring-1 ring-inset ring-[#00e676]/50"
                    : "text-[#d1d4dc] active:bg-[#2a2e39]"
                }`}
              >
                {t}
              </button>
            ))}
          </div>
        </>
      )}
      {/* Slide-to-pick column (Q2/Q3): rows bottom-to-top
          in qsView.rows, rendered top-first. Highlighted
          row named large beside the column so the thumb
          never hides it. */}
      {isMobile && qsView && (
        <div
          aria-hidden="true"
          className="pointer-events-none fixed z-[40] select-none"
          style={{
            left: qsView.geom.left,
            bottom: `calc(100dvh - ${qsView.geom.bottom}px)`,
            width: qsView.geom.right - qsView.geom.left,
          }}
        >
          <div className="overflow-hidden rounded-2xl border border-[#2a2e39] bg-[#131722]/95 shadow-2xl">
            {[...qsView.rows].reverse().map((row, i) => {
              const idx = qsView.rows.length - 1 - i;
              const hot = qsView.highlight === idx;
              return (
                <div
                  key={`${idx}-${row.label}`}
                  className={`flex items-center justify-between px-3 text-[15px] leading-none ${
                    hot
                      ? "bg-[#00e676]/20 font-bold text-white"
                      : row.current
                        ? "font-bold text-[#00e676]"
                        : row.all
                          ? "text-[#9aa0aa]"
                          : "text-[#d1d4dc]"
                  }`}
                  style={{ height: QS_ROW_H }}
                >
                  <span className="flex items-center gap-1.5">
                    {row.all && (
                      <svg width="13" height="13" viewBox="0 0 24 24" aria-hidden="true" className="shrink-0">
                        <circle cx="11" cy="11" r="7" fill="none" stroke="currentColor" strokeWidth="2.4" />
                        <path d="M16.5 16.5L21 21" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" />
                      </svg>
                    )}
                    {row.label}
                  </span>
                  {row.current && <span aria-hidden="true">✓</span>}
                </div>
              );
            })}
          </div>
          {qsView.highlight !== null && qsView.rows[qsView.highlight] && (
            <div
              className={`absolute left-full ml-3 whitespace-nowrap font-bold leading-none text-white ${
                (qsView.rows[qsView.highlight]?.label.length ?? 0) > 4
                  ? "text-3xl"
                  : "text-4xl"
              }`}
              style={{
                bottom:
                  qsView.highlight * QS_ROW_H + QS_ROW_H / 2 - 18,
                textShadow: "0 2px 12px rgba(0,0,0,0.9)",
              }}
            >
              {qsView.rows[qsView.highlight]?.label}
            </div>
          )}
        </div>
      )}
      {/* Q4 one-time hint pill: above the bar, never
          intercepts touches, gone after the first slide
          opens (or a few seconds shown). */}
      {isMobile && !picking && qsHint && !qsView && !paneOpen && !manageOpen && (
        <div
          aria-hidden="true"
          className="pointer-events-none fixed left-2 bottom-safe-offset-16 z-[30] flex select-none items-center gap-1.5 rounded-full border border-[#2a2e39] bg-[#131722]/95 px-3 py-1.5 text-[13px] font-semibold text-[#d1d4dc] shadow-2xl"
        >
          <svg width="10" height="10" viewBox="0 0 24 24" aria-hidden="true" className="shrink-0 text-[#00e676]">
            <path d="M5 15l7-7 7 7" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
          Hold and slide up
        </div>
      )}
      {isMobile && !picking && indsOpen && (
        <>
        <div className="fixed inset-0 z-[29]" onClick={() => setIndsOpen(false)} aria-hidden="true" />
        <div
          role="dialog"
          aria-label="Indicators"
          className="fixed inset-x-2 bottom-safe-offset-16 z-[30] rounded-2xl border border-[#2a2e39] bg-[#131722] p-2 shadow-2xl"
        >
          {toggleList(true)}
          {drawingCount > 0 && (
            <button
              type="button"
              onClick={() => { removeAll(); setIndsOpen(false); }}
              className="mt-1.5 flex min-h-11 w-full items-center gap-2.5 rounded-lg bg-[#1e222d] px-3 text-left text-sm text-[#ff8a80] active:bg-[#2a2e39]"
            >
              <TrashIcon />
              Remove {drawingCount} drawing{drawingCount === 1 ? "" : "s"}
            </button>
          )}
        </div>
        </>
      )}

      {/* Ellipsis management pane (Tony Dec 20 2026, read-only
          v1): this ticker's TPT setups, all active TPT setups
          grouped by ticker/status, then tools. Refresh lives
          here now; setups are display-only, no edit/delete. */}
      {manageOpen && !picking && (
        <div
          className="fixed inset-0 z-[100] flex items-end justify-center bg-black/60 px-2 pb-safe-offset-16 pt-2 sm:items-center sm:pb-6 sm:pt-6"
          onClick={() => setManageOpen(false)}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-label={MANAGE_LABEL}
            className="flex max-h-[78dvh] w-[min(560px,100%)] flex-col rounded-2xl border border-[#2a2e39] bg-[#131722] shadow-2xl sm:max-h-[86dvh]"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center gap-2 border-b border-[#1e222d] px-3.5 py-2.5">
              <div className="min-w-0 flex-1">
                <div className="text-[15px] font-bold leading-tight text-white">
                  Manage
                </div>
                {tpt.subtitle}
              </div>
              <button
                type="button"
                aria-label="Close manage pane"
                onClick={() => setManageOpen(false)}
                className="flex h-9 w-9 min-h-0 shrink-0 items-center justify-center rounded-lg text-[#b2b5be] transition-colors hover:bg-[#1e222d] hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#2962ff]"
              >
                <svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true">
                  <path d="M5 5l14 14M19 5L5 19" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" />
                </svg>
              </button>
            </div>
            {/* overflow-anchor none: the Tools/chart-data cards
                expand as their queries land, and scroll anchoring
                otherwise drags the pane down past the setups, so
                Manage opened showing LTC/Tools instead of the
                watching rows at the top (Dec 21 2026). */}
            <div
              ref={manageScrollRef}
              className="min-h-0 flex-1 overflow-y-auto px-3.5 py-3 [overflow-anchor:none]"
            >
              {tpt.setupsSection}

              <h2 className="mt-5 text-[13px] font-semibold text-[#787b86]">
                Tools
              </h2>
              <div className="mt-1.5 flex flex-col gap-1.5">
                <button
                  type="button"
                  aria-label="Refresh chart"
                  onClick={() => {
                    refreshChart();
                    tpt.refetch();
                  }}
                  className="flex min-h-11 w-full items-center gap-2.5 rounded-xl bg-[#1e222d] px-3 text-left text-sm text-[#d1d4dc] transition-colors hover:bg-[#2a2e39] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#2962ff]"
                >
                  <svg
                    width="16"
                    height="16"
                    viewBox="0 0 24 24"
                    aria-hidden="true"
                    className={
                      chartQuery.isFetching || tpt.fetching
                        ? "animate-spin text-[#00e676]"
                        : undefined
                    }
                  >
                    <path d="M20 12a8 8 0 1 1-2.34-5.66M20 4v4h-4" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
                  </svg>
                  <span className="flex-1">Refresh chart</span>
                  <span className="text-[12px] text-[#787b86]">
                    {payload?.stale
                      ? "stale"
                      : asOfLabel
                        ? `as of ${asOfLabel}`
                        : ""}
                  </span>
                </button>

                <div className="rounded-xl bg-[#1e222d] px-3 py-2.5">
                  <div className="flex items-center gap-2">
                    <span className="flex-1 text-sm text-[#d1d4dc]">
                      Drawings · {symbol}
                    </span>
                    <span className="text-[12px] text-[#787b86]">
                      {drawingCount}
                    </span>
                  </div>
                  {(drawingsQuery.data?.drawings.length ?? 0) === 0 ? (
                    <p className="mt-1 text-[13px] text-[#787b86]">
                      No drawings on this ticker.
                    </p>
                  ) : (
                    <ul className="mt-1 flex flex-col gap-0.5">
                      {(drawingsQuery.data?.drawings ?? []).map((d) => (
                        <li
                          key={d.id}
                          className="flex items-baseline gap-2 text-[13px] leading-snug text-[#b2b5be]"
                        >
                          <span className="shrink-0 font-semibold text-[#d1d4dc]">
                            {d.type === "h" ? "Horizontal ray" : "Trend ray"}
                          </span>
                          <span className="min-w-0 truncate">
                            {fmtPrice(d.aPrice, precision)}
                            {d.bPrice !== null
                              ? ` → ${fmtPrice(d.bPrice, precision)}`
                              : ""}
                          </span>
                        </li>
                      ))}
                    </ul>
                  )}
                  {drawingCount > 0 && (
                    <button
                      type="button"
                      aria-label={`Remove ${drawingCount} drawing${drawingCount === 1 ? "" : "s"}`}
                      onClick={removeAll}
                      className="mt-2 flex min-h-11 w-full items-center gap-2.5 rounded-lg bg-[#131722] px-3 text-left text-sm text-[#ff8a80] transition-colors hover:bg-[#2a2e39] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#2962ff]"
                    >
                      <TrashIcon />
                      Remove {drawingCount} drawing
                      {drawingCount === 1 ? "" : "s"}
                    </button>
                  )}
                </div>

                {tpt.chartDataCard}

                {DEBUG_LOG_ACTIVE && (
                  <label className="flex min-h-11 cursor-pointer items-center gap-2.5 rounded-xl bg-[#1e222d] px-3 text-sm text-[#d1d4dc]">
                    <input
                      type="checkbox"
                      aria-label="Debug log"
                      className="h-[18px] w-[18px] min-h-0 min-w-0 shrink-0 accent-[#00e676]"
                      checked={debugOn}
                      onChange={(e) => toggleDebugLog(e.target.checked)}
                    />
                    <span className="flex-1">Debug log</span>
                    <span className="text-[12px] text-[#787b86]">
                      {debugOn ? "On" : "Off"}
                    </span>
                  </label>
                )}
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Centered ticker pane (core render()): search box on top,
          Favorites pinned on empty query, core catalog results
          while typing (all Bitunix tickers, futures-only badged).
          Typing anywhere on desktop opens it (T2); Up/Down move
          the highlight (T3); Enter loads the highlighted row of
          the results for the typed text, waiting for them if
          they are still in flight (T1); Escape closes and
          cancels a waiting Enter. */}
      {paneOpen && (
        <div
          className="fixed inset-0 z-[100] bg-black/70"
          onClick={() => {
            pendingTickerEnterRef.current = null;
            setPaneOpen(false);
          }}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-label="Search ticker"
            className="mx-auto mt-[12vh] w-[min(520px,90vw)] rounded-2xl border border-[#2a2e39] bg-[#131722] p-3 shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <input
              {...FIELDS.searchSymbols.query}
              ref={tickerInputRef}
              aria-label="Search tickers"
              placeholder="Search all Bitunix tickers"
              value={favFilter}
              onChange={(e) => {
                // Editing supersedes a waiting Enter and puts
                // the highlight back on the first result.
                pendingTickerEnterRef.current = null;
                setTickerHighlight(0);
                setFavFilter(e.target.value);
              }}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  const typed = favFilter.trim();
                  const resolution = resolveTickerEnter({
                    typed,
                    resultsFor: tickerQuery,
                    placeholder: tickerSearchQuery.isPlaceholderData,
                    catalogFallback,
                    results: tickerResults,
                    highlight: tickerHighlight,
                  });
                  if (resolution.action === "choose") {
                    pendingTickerEnterRef.current = null;
                    chooseSymbol(resolution.symbol);
                  } else if (resolution.action === "wait") {
                    // Flush the debounce: fetch the typed text
                    // now, pick from its results when they land.
                    pendingTickerEnterRef.current = typed;
                    setTickerQuery(typed);
                  } else {
                    pendingTickerEnterRef.current = null;
                  }
                } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
                  e.preventDefault();
                  setTickerHighlight((h) =>
                    moveHighlight(
                      h,
                      e.key === "ArrowDown" ? 1 : -1,
                      tickerResults.length,
                    ),
                  );
                } else if (e.key === "Escape") {
                  pendingTickerEnterRef.current = null;
                  setPaneOpen(false);
                }
              }}
              autoCapitalize="characters"
              autoCorrect="off"
              className={`w-full rounded-lg border border-[#2a2e39] bg-[#1e222d] px-3 py-2.5 text-white outline-none placeholder:text-[#787b86] focus:border-[#2962ff] ${isMobile ? "text-base" : "text-sm"}`}
            />
            <div className="mb-1 mt-3 px-1 text-[13px] font-semibold text-[#787b86]">
              {favFilter.trim() ? "Results" : "Favorites"}
            </div>
            <div className="max-h-[55vh] overflow-y-auto">
              {tickerResults.map((r, i) => (
                <button
                  key={r.symbol}
                  ref={(el) => {
                    tickerRowRefs.current[i] = el;
                  }}
                  type="button"
                  aria-label={`Show ${r.symbol}`}
                  aria-pressed={symbol === r.symbol}
                  data-highlighted={
                    i ===
                    clampHighlight(tickerHighlight, tickerResults.length)
                      ? "true"
                      : undefined
                  }
                  // Pointerdown is click intent; hover/focus no
                  // longer preload, so sweeping the mouse or
                  // arrowing the highlight (T3) never bursts
                  // chart fetches down the list.
                  onPointerDown={() => prefetchChart(r.symbol, tf)}
                  onClick={() => chooseSymbol(r.symbol)}
                  className={`flex min-h-11 w-full items-center gap-2 rounded-lg px-3 text-left text-sm transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#2962ff] ${
                    i ===
                    clampHighlight(tickerHighlight, tickerResults.length)
                      ? symbol === r.symbol
                        ? "bg-[#00e676]/25 font-bold text-[#00e676] ring-1 ring-inset ring-[#00e676]/60"
                        : "bg-[#2a2e39] text-white ring-1 ring-inset ring-[#434651]"
                      : symbol === r.symbol
                        ? "bg-[#00e676]/15 font-bold text-[#00e676]"
                        : "text-[#d1d4dc] hover:bg-[#1e222d] active:bg-[#2a2e39]"
                  }`}
                >
                  <span className="shrink-0">{r.symbol}</span>
                  {r.name && (
                    <span className="min-w-0 truncate text-xs opacity-60">
                      {r.name}
                    </span>
                  )}
                  <span className="ml-auto flex shrink-0 items-center gap-2">
                    {r.favorite && favFilter.trim() && (
                      <svg
                        width="13"
                        height="13"
                        viewBox="0 0 24 24"
                        aria-label="Favorite"
                        className="text-[#f5c518]"
                      >
                        <path
                          d="M12 2.5l2.9 6 6.6.9-4.8 4.6 1.2 6.5L12 17.4l-5.9 3.1 1.2-6.5L2.5 9.4l6.6-.9z"
                          fill="currentColor"
                        />
                      </svg>
                    )}
                    {r.futures && !r.spot && (
                      <span className="rounded-full border border-[#2a2e39] px-2 py-0.5 text-[11px] opacity-70">
                        futures only
                      </span>
                    )}
                    {symbol === r.symbol && (
                      <svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true">
                        <path d="M4 12.5l5 5L20 6.5" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" />
                      </svg>
                    )}
                  </span>
                </button>
              ))}
              {tickerResults.length === 0 && (
                <p className="py-2 text-sm opacity-70">
                  {tickerSearchQuery.isFetching
                    ? "Searching Bitunix tickers…"
                    : "No Bitunix ticker matches."}
                </p>
              )}
            </div>
            <div className="mt-2 px-1 text-xs opacity-60">
              {catalogFallback && catalogError
                ? "Catalog unavailable, Favorites only."
                : searchData
                  ? `${searchData.count} Bitunix tickers${
                      favFilter.trim() && searchData.total > tickerResults.length
                        ? ` · first ${tickerResults.length} of ${searchData.total}`
                        : ""
                    }${searchData.stale ? " · catalog may be stale" : ""}`
                  : ""}
            </div>
          </div>
        </div>
      )}

      {/* Make setup pane (core setupPane): form -> copyable spec for
          Trade Assistant confirmation; never creates a trade.
          Compact pane (Dec 20 2026, Tony): captions dropped behind
          info icons (tap = small description pane), options paired
          side by side so most fit with minimal scrolling. Dialog is
          a flex column capped by the safe-area-padded overlay:
          form scrolls in the full remaining height, Save/Cancel/
          Copy footer pinned at the true bottom above the taskbar
          (was: sticky footer inside the scroller with a large
          safe-offset padding, leaving the bottom third blank). */}
      {setupFor && (
        <div
          className={`fixed inset-0 z-[100] bg-black/60 px-2 pt-2 pb-safe-offset-2 sm:pt-6 ${
            picking ? "hidden" : "flex justify-center"
          }`}
          onClick={() => setSetupFor(null)}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-label="Make setup"
            className="flex max-h-full w-[min(520px,100%)] flex-col rounded-2xl border border-[#2a2e39] bg-[#131722] shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="min-h-0 flex-1 overflow-y-auto px-3.5 pb-2 pt-3">
              <LabelWithInfo
                infoLabel="the setup line"
                info={`Line timeframe ${setupFor.lineTf}, log scale. ${
                  setupFor.drawing.type === "h" || !setupFor.drawing.b
                    ? fmtAnchor(setupFor.drawing.a, setupFor.lineTf)
                    : `${fmtAnchor(setupFor.drawing.a, setupFor.lineTf)} -> ${fmtAnchor(setupFor.drawing.b, setupFor.lineTf)}`
                }`}
                label={
                  <span className="text-[15px] font-bold">
                    Make setup: {symbol}{" "}
                    {setupFor.drawing.type === "h" ? "horizontal ray" : "trend ray"} (
                    {anchorLabel(S.data, setupFor.drawing)})
                  </span>
                }
              />
              <div className="grid grid-cols-[2fr_3fr] gap-3">
                <SegGroup
                  label="Direction"
                  value={suDirection}
                  onChange={(v) => { setSuDirection(v); setSuSpec(""); setSuDone(""); }}
                  options={[
                    { value: "long", label: "Long", on: "#00e676", onColor: "#05070a" },
                    { value: "short", label: "Short", on: "#ff5252" },
                  ]}
                />
                <SegGroup
                  label="Trigger"
                  value={suTrigger}
                  onChange={(v) => { setSuTrigger(v); setSuSpec(""); setSuDone(""); }}
                  info="Close trigger waits for a candle close through the line (long close over, short close under). Limit rests inside the line and fills on touch. Market is already in position, entry price and time filled."
                  options={[
                    { value: "close", label: "Close" },
                    { value: "line_limit", label: "Limit" },
                    { value: "market", label: "Market" },
                  ]}
                />
              </div>
              <SegGroup
                label="Trigger timeframe"
                value={suTf}
                onChange={(v) => { setSuTf(v as Timeframe); setSuExpiry(toLocalInput(expiryMs(setupCreatedBase / 1000, suMaxWait || null, v as Timeframe))); setSuSpec(""); setSuDone(""); }}
                options={TIMEFRAMES.map((t) => ({ value: t, label: t }))}
              />
              <SegGroup
                label="Expiry"
                value={suMaxWait}
                wrap
                onChange={(v) => { setSuMaxWait(v); setSuExpiry(toLocalInput(expiryMs(setupCreatedBase / 1000, v || null, suTf))); setSuSpec(""); setSuDone(""); }}
                info={`Max wait from created: ${
                  suMaxWait
                    ? suMaxWait
                    : `default for ${suTf}, ${fmtMaxWait(maxWaitDays(null, suTf))}`
                }, expires ${fmtExpiry(expiryMs(setupCreatedBase / 1000, suMaxWait || null, suTf))}. Watching only; live setups do not expire.`}
                options={[
                  { value: "", label: "Default" },
                  { value: "2 days", label: "2 Days" },
                  { value: "1 week", label: "1 Week" },
                  { value: "2 weeks", label: "2 Weeks" },
                  { value: "1 month", label: "1 Month" },
                  { value: "2 months", label: "2 Months" },
                ]}
              />
              <label className="mt-1.5 flex items-center gap-2">
                <span className="shrink-0 text-sm opacity-75">Or date</span>
                <input
                  aria-label="Expiry date"
                  type="datetime-local"
                  value={suExpiry}
                  onChange={(e) => {
                    const picked = new Date(e.target.value).getTime();
                    if (!picked) { setSuExpiry(e.target.value); return; }
                    const waitMs = Math.max(60000, Math.round((picked - setupCreatedBase) / 60000) * 60000);
                    const mw = fmtMaxWaitMs(waitMs);
                    setSuMaxWait(mw);
                    setSuExpiry(toLocalInput(expiryMs(setupCreatedBase / 1000, mw, suTf)));
                    setSuSpec(""); setSuDone("");
                  }}
                  className="min-w-0 flex-1 rounded-lg border border-[#2a2e39] bg-[#1e222d] px-2.5 py-2 text-base text-white [color-scheme:dark]"
                />
              </label>
              <div className="mt-2.5 grid grid-cols-2 gap-3">
                <div className="group">
                  <LabelWithInfo
                    infoLabel="TP and SL"
                    info="Optional, blank = none. Tap TP or SL to pick on chart, snaps to OHLC+M. Hold Shift for a free price, e.g. a buffer off the level."
                    label={
                      <label htmlFor="su-tp" style={{ color: tpColor }}>
                        TP
                      </label>
                    }
                  />
                  <div className="relative mt-1">
                    <input
                      id="su-tp"
                      aria-label="TP, tap to pick on chart"
                      placeholder="Tap to pick"
                      readOnly
                      value={suTp}
                      onClick={(e) => { e.currentTarget.blur(); startPricePick("tp"); }}
                      onKeyDown={(e) => {
                        if (e.key === "Enter" || e.key === " ") {
                          e.preventDefault();
                          startPricePick("tp");
                        }
                      }}
                      className="w-full cursor-pointer rounded-lg border border-[#2a2e39] bg-[#1e222d] py-2 pl-2.5 pr-10 text-base text-white placeholder:text-[#787b86]"
                    />
                    {suTp !== "" && (
                      <button
                        type="button"
                        aria-label="Clear TP"
                        title="Clear TP"
                        onClick={() => { setSuTp(""); setSuSpec(""); setSuDone(""); }}
                        className="absolute right-1 top-1/2 flex h-9 w-9 min-h-0 -translate-y-1/2 items-center justify-center rounded-full"
                      >
                        <svg width="14" height="14" viewBox="0 0 24 24" aria-hidden="true">
                          <path d="M5 5l14 14M19 5L5 19" fill="none" stroke="#787b86" strokeWidth="2.6" strokeLinecap="round" />
                        </svg>
                      </button>
                    )}
                  </div>
                </div>
                <div>
                  <div className="flex min-h-7 items-center text-sm">
                    <label htmlFor="su-sl" style={{ color: slColor }}>
                      SL
                    </label>
                  </div>
                  <div className="relative mt-1">
                    <input
                      id="su-sl"
                      aria-label="SL, tap to pick on chart"
                      placeholder="Tap to pick"
                      readOnly
                      value={suSl}
                      onClick={(e) => { e.currentTarget.blur(); startPricePick("sl"); }}
                      onKeyDown={(e) => {
                        if (e.key === "Enter" || e.key === " ") {
                          e.preventDefault();
                          startPricePick("sl");
                        }
                      }}
                      className="w-full cursor-pointer rounded-lg border border-[#2a2e39] bg-[#1e222d] py-2 pl-2.5 pr-10 text-base text-white placeholder:text-[#787b86]"
                    />
                    {suSl !== "" && (
                      <button
                        type="button"
                        aria-label="Clear SL"
                        title="Clear SL"
                        onClick={() => { setSuSl(""); setSuSpec(""); setSuDone(""); }}
                        className="absolute right-1 top-1/2 flex h-9 w-9 min-h-0 -translate-y-1/2 items-center justify-center rounded-full"
                      >
                        <svg width="14" height="14" viewBox="0 0 24 24" aria-hidden="true">
                          <path d="M5 5l14 14M19 5L5 19" fill="none" stroke="#787b86" strokeWidth="2.6" strokeLinecap="round" />
                        </svg>
                      </button>
                    )}
                  </div>
                </div>
              </div>
              <div className="group mt-2.5">
                <LabelWithInfo
                  infoLabel="entry price"
                  info="Filled = live, in position. Blank = watching, not in position yet. Entry time is when the fill actually happened; the marker anchors inside that bar on every timeframe, closest on 30m."
                  label="Entry price"
                />
                <input aria-label="Entry price" inputMode="decimal" placeholder="Blank = not in position" value={suEntry}
                  onChange={(e) => { setSuEntry(e.target.value); setSuSpec(""); setSuDone(""); }}
                  className="mt-1 block w-full rounded-lg border border-[#2a2e39] bg-[#1e222d] px-2.5 py-2 text-base text-white placeholder:text-[#787b86]" />
                {suEntry.trim() !== "" && (
                  <label className="mt-2 flex items-center gap-2">
                    <span className="shrink-0 text-sm opacity-75">Entry time</span>
                    <input
                      aria-label="Entry time"
                      type="datetime-local"
                      value={suEntryTime}
                      onChange={(e) => { setSuEntryTime(e.target.value); setSuSpec(""); setSuDone(""); }}
                      className="min-w-0 flex-1 rounded-lg border border-[#2a2e39] bg-[#1e222d] px-2.5 py-2 text-base text-white [color-scheme:dark]"
                    />
                  </label>
                )}
              </div>
              <RadioGroup
                label="Exit trigger"
                name="suExit"
                value={suExit}
                info="Exit defaults: long closes under the exit line, short closes over it. P&L and quantity stay hidden unless you turn them on in Indicators."
                onChange={(v) => {
                  if (v === "existing" || v === "draw_t" || v === "draw_h") {
                    startExitPick(v);
                    return;
                  }
                  setSuExit(v);
                  setSuSpec("");
                  setSuDone("");
                }}
                onReselect={(v) => {
                  if (v === "existing" || v === "draw_t" || v === "draw_h")
                    startExitPick(v);
                }}
                options={[
                  { value: "none", label: "No exit" },
                  { value: "existing", label: "Existing ray" },
                  { value: "draw_t", label: "Draw trend ray" },
                  { value: "draw_h", label: "Draw horizontal ray" },
                  { value: "price", label: "Type a price" },
                ]}
              />
              {(suExit === "existing" || suExit === "draw_t" || suExit === "draw_h") &&
                exitRayDrawing && (
                  <div className="my-2 text-sm opacity-85">
                    Exit ray: {exitRayDrawing.type === "h" ? "Horizontal ray" : "Trend ray"} (
                    {anchorLabel(S.data, exitRayDrawing)}){" "}
                    {exitRayDrawing.type === "h" || !exitRayDrawing.b
                      ? fmtAnchor(exitRayDrawing.a, setupFor.lineTf)
                      : `${fmtAnchor(exitRayDrawing.a, setupFor.lineTf)} -> ${fmtAnchor(exitRayDrawing.b, setupFor.lineTf)}`}
                  </div>
                )}
              {suExit === "price" && (
                <label className="my-2 block text-sm">
                  Exit price
                  <input aria-label="Exit price" inputMode="decimal" placeholder="Exit price" value={suExitPrice}
                    onChange={(e) => { setSuExitPrice(e.target.value); setSuSpec(""); setSuDone(""); }}
                    className="mt-1 block w-full rounded-lg border border-[#2a2e39] bg-[#1e222d] px-2.5 py-2 text-base text-white placeholder:text-[#787b86]" />
                </label>
              )}
              <div className="grid grid-cols-2 gap-3">
                <SegGroup
                  label="Instrument"
                  value={suInstrument}
                  onChange={(v) => { setSuInstrument(v); setSuSpec(""); setSuDone(""); }}
                  options={[
                    { value: "spot", label: "Spot" },
                    { value: "futures", label: "Futures" },
                  ]}
                />
                <SegGroup
                  label="Category"
                  value={suCategory}
                  onChange={(v) => { setSuCategory(v); setSuSpec(""); setSuDone(""); }}
                  options={[
                    { value: "thesis", label: "Thesis" },
                    { value: "reps", label: "Reps" },
                  ]}
                />
              </div>
              {suInstrument === "spot" && (
                <label className="my-2 block text-sm">
                  Quantity
                  <input
                    aria-label="Quantity"
                    inputMode="decimal"
                    placeholder="e.g. 0.5"
                    value={suSize}
                    onChange={(e) => { setSuSize(e.target.value); setSuSpec(""); setSuDone(""); }}
                    className="mt-1 block w-full rounded-lg border border-[#2a2e39] bg-[#1e222d] px-2.5 py-2 text-base text-white placeholder:text-[#787b86]"
                  />
                </label>
              )}
              {suInstrument === "futures" && (
                <div className="my-2 grid grid-cols-2 gap-3">
                  <label className="block text-sm">
                    Margin (USDT)
                    <input
                      aria-label="Margin"
                      inputMode="decimal"
                      placeholder="e.g. 5"
                      value={suMargin}
                      onChange={(e) => { setSuMargin(e.target.value); setSuSpec(""); setSuDone(""); }}
                      className="mt-1 block w-full rounded-lg border border-[#2a2e39] bg-[#1e222d] px-2.5 py-2 text-base text-white placeholder:text-[#787b86]"
                    />
                  </label>
                  <label className="block text-sm">
                    Leverage (x)
                    <input
                      aria-label="Leverage"
                      inputMode="decimal"
                      placeholder="e.g. 5"
                      value={suLeverage}
                      onChange={(e) => { setSuLeverage(e.target.value); setSuSpec(""); setSuDone(""); }}
                      className="mt-1 block w-full rounded-lg border border-[#2a2e39] bg-[#1e222d] px-2.5 py-2 text-base text-white placeholder:text-[#787b86]"
                    />
                  </label>
                </div>
              )}
              {suError && (
                <div className="my-1.5 text-[13px] text-[#ef5350]" role="alert">
                  {suError}
                </div>
              )}
              {suSpec && (
                <textarea
                  aria-label="Setup spec"
                  readOnly
                  rows={9}
                  value={suSpec}
                  onFocus={(e) => e.target.select()}
                  className="w-full rounded-lg border border-[#2a2e39] bg-[#1e222d] p-2.5 text-[13px] text-white"
                />
              )}
            </div>
            {/* Footer pinned at the dialog's true bottom (overlay
                padding clears the taskbar); form scrolls above it. */}
            <div className="shrink-0 border-t border-[#2a2e39] px-3.5 py-2.5">
              <div className="flex flex-nowrap gap-2 whitespace-nowrap">
                <button
                  type="button"
                  onClick={saveSetupFromForm}
                  className="flex-1 rounded bg-[#2a2e39] px-3 py-2.5 text-sm font-bold hover:bg-[#363a45]"
                >
                  Save
                </button>
                <button
                  type="button"
                  onClick={() => setSetupFor(null)}
                  className="flex-1 rounded bg-[#2a2e39] px-3 py-2.5 text-sm hover:bg-[#363a45]"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  onClick={copySetupSpec}
                  className="flex-1 rounded bg-[#2a2e39] px-3 py-2.5 text-sm hover:bg-[#363a45]"
                >
                  Copy
                </button>
              </div>
              {suDone && <div className="mt-2 text-[13px] opacity-75">{suDone}</div>}
            </div>
          </div>
        </div>
      )}

      {/* Drawing aim chip: tiny status + X in the
          bottom-left corner just above the toolbar, no
          instruction text or wide pill over the chart
          (Tony Dec 22 2026: the text and pill on the
          bottom get in the way of drawing). Only the X
          takes touches; the status is pointer-transparent,
          and the whole chip fades out while dragging or
          pinching so it never covers the chart mid-aim.
          Tap/click confirms the anchor; X, tool toggle,
          and Escape cancel. Hidden during exit-pick
          drawing, whose context bar X already cancels
          the whole pick. */}
      {mode && !picking && (
        <div
          className={`pointer-events-none fixed z-[100] flex items-center rounded-full border border-[#2a2e39] bg-[#131722]/95 shadow-2xl transition-opacity duration-150 motion-reduce:transition-none ${
            aimDragging ? "opacity-0" : "opacity-100"
          } ${
            isMobile
              ? "left-[max(12px,env(safe-area-inset-left))] bottom-safe-offset-20"
              : "left-[60px] bottom-safe-offset-4"
          }`}
        >
          <span className="pl-3 text-[12px] font-semibold leading-none text-[#b2b5be]">
            {mode === "h" ? "Horizontal" : pending ? "Trend 2/2" : "Trend 1/2"}
          </span>
          <button
            type="button"
            aria-label="Cancel drawing"
            title="Cancel drawing"
            onClick={endDrawAim}
            className={`flex h-11 w-11 min-h-0 items-center justify-center rounded-full text-white transition-colors active:bg-[#363a45] ${
              aimDragging ? "pointer-events-none" : "pointer-events-auto"
            }`}
          >
            <svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true">
              <path d="M5 5l14 14M19 5L5 19" fill="none" stroke="#ffffff" strokeWidth="2.4" strokeLinecap="round" />
            </svg>
          </button>
        </div>
      )}

      {/* Pick context bar (core exitPickBar): small horizontal
          bar, X cancels, check appears next to it once a ray is
          tapped/drawn or a TP/SL price is picked, and confirms. */}
      {picking && (
        <div
          role="dialog"
          aria-label={
            pricePick
              ? `Pick ${pricePick.field.toUpperCase()} price`
              : "Pick exit ray"
          }
          className="fixed left-1/2 z-[100] flex -translate-x-1/2 items-center gap-2 whitespace-nowrap rounded-full border border-[#2a2e39] bg-[#131722] py-2 pl-4 pr-2.5 shadow-2xl bottom-safe-offset-4"
        >
          {pricePick ? (
            <>
              <span
                className="text-sm font-bold"
                style={{
                  color: pricePick.field === "tp" ? tpColor : slColor,
                }}
              >
                {pricePick.field.toUpperCase()}
              </span>
              <span className="relative shrink-0">
                <input
                  aria-label={`${pricePick.field.toUpperCase()} price`}
                  inputMode="decimal"
                  placeholder="Drag / type"
                  value={pricePick.text}
                  onChange={(e) => editPricePickText(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") confirmPricePick();
                  }}
                  className="h-11 min-h-0 w-[124px] rounded-full border border-[#2a2e39] bg-[#1e222d] pl-3 pr-9 text-right text-base tabular-nums text-white placeholder:text-[#787b86]"
                />
                {pricePick.text !== "" && (
                  <button
                    type="button"
                    aria-label={`Clear ${pricePick.field.toUpperCase()} price`}
                    title="Clear price"
                    onClick={() => editPricePickText("")}
                    className="absolute right-1 top-1/2 flex h-9 w-9 min-h-0 -translate-y-1/2 items-center justify-center rounded-full"
                  >
                    <svg width="14" height="14" viewBox="0 0 24 24" aria-hidden="true">
                      <path d="M5 5l14 14M19 5L5 19" fill="none" stroke="#787b86" strokeWidth="2.6" strokeLinecap="round" />
                    </svg>
                  </button>
                )}
              </span>
              {magnetButton}
            </>
          ) : (
            <>
              <span className="text-sm">{pickLabel}</span>
            </>
          )}
          <button
            type="button"
            aria-label={
              pricePick
                ? `Cancel ${pricePick.field.toUpperCase()} pick`
                : "Cancel exit pick"
            }
            title="Cancel"
            onClick={pricePick ? cancelPricePick : cancelExitPick}
            className="flex h-11 w-11 min-h-0 items-center justify-center rounded-full bg-[#2a2e39] text-white transition-colors active:bg-[#363a45]"
          >
            <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true">
              <path d="M5 5l14 14M19 5L5 19" fill="none" stroke="#ffffff" strokeWidth="2.4" strokeLinecap="round" />
            </svg>
          </button>
          {(pricePick
            ? pricePick.text.trim() !== "" && Number(pricePick.text) > 0
            : exitPick !== null && exitPick.candidateId !== null) && (
            <button
              type="button"
              aria-label={
                pricePick
                  ? `Confirm ${pricePick.field.toUpperCase()} price`
                  : "Confirm exit ray"
              }
              title="Confirm"
              onClick={pricePick ? confirmPricePick : confirmExitPick}
              className={`flex h-11 w-11 min-h-0 items-center justify-center rounded-full ${
                pricePick?.field === "sl"
                  ? "bg-[#ff5252]"
                  : "bg-[#00e676]"
              }`}
            >
              <svg width="20" height="20" viewBox="0 0 24 24" aria-hidden="true">
                <path
                  d="M4 12.5l5 5L20 6.5"
                  fill="none"
                  stroke={
                    pricePick?.field === "sl" ? "#ffffff" : "#05070a"
                  }
                  strokeWidth="2.8"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
            </button>
          )}
        </div>
      )}

      {menu && !picking && (
        <div
          className="fixed z-[99] rounded-xl border border-[#2a2e39] bg-[#131722] p-1 shadow-2xl"
          style={{
            left: Math.min(
              menu.x,
              window.innerWidth -
                (menu.viaContext || menu.hitId === null ? 220 : 92),
            ),
            top: Math.min(
              menu.y,
              window.innerHeight - (menu.viaContext ? 160 : 104),
            ),
          }}
          role="menu"
          aria-label="Drawing menu"
        >
          {/* Core: drawing menu Make setup icon + trash icon side by
              side; Remove X drawings text only on empty-area
              right-click (hitId null). Reset View (Tony Dec 21
              2026) rides every right-click pane menu, never the
              tap-select menu. */}
          {menu.viaContext && (
            <button
              type="button"
              role="menuitem"
              onClick={resetView}
              className="block min-h-11 w-full whitespace-nowrap rounded-lg px-3 text-left text-sm text-[#d1d4dc] transition-colors hover:bg-[#1e222d] active:bg-[#2a2e39]"
            >
              Reset View
            </button>
          )}
          {menu.hitId !== null ? (
            <div className="flex">
              <button
                type="button"
                role="menuitem"
                aria-label="Make setup"
                title="Make setup"
                onClick={openSetupForm}
                className="flex h-11 w-11 min-h-0 items-center justify-center rounded-lg text-[#d1d4dc] transition-colors hover:bg-[#1e222d] active:bg-[#2a2e39]"
              >
                <MakeSetupIcon />
              </button>
              <button
                type="button"
                role="menuitem"
                aria-label="Delete drawing"
                title="Delete"
                onClick={deleteSelected}
                className="flex h-11 w-11 min-h-0 items-center justify-center rounded-lg text-[#d1d4dc] transition-colors hover:bg-[#1e222d] active:bg-[#2a2e39]"
              >
                <TrashIcon />
              </button>
            </div>
          ) : drawingCount > 0 ? (
            <button
              type="button"
              role="menuitem"
              onClick={removeAll}
              className="block min-h-11 w-full rounded-lg px-3 text-left text-sm text-[#ff8a80] transition-colors hover:bg-[#1e222d] active:bg-[#2a2e39]"
            >
              Remove {drawingCount} drawing{drawingCount === 1 ? "" : "s"}
            </button>
          ) : null}
        </div>
      )}
    </OneScreen>
  );
}

// Pane label + info icon (Dec 20 2026, Tony): caption text
// dropped from the setup pane; a small info icon beside the
// label toggles a small description pane under it. Tapping
// away from an open pane dismisses it (capture-phase click
// outside this label+pane, so the tap still lands on whatever
// was tapped and opening another info pane closes this one);
// Escape dismisses too. On desktop (hover-capable fine
// pointer) the icon only shows while hovering the label/field
// (group-hover; SegGroup/RadioGroup/TP/Entry containers carry
// the group) or when open/keyboard-focused; touch keeps it
// always visible. Icon keeps its slot while hidden (opacity,
// not display) so labels never shift.
function LabelWithInfo({
  label,
  info,
  infoLabel,
}: {
  label: ReactNode;
  info?: string;
  infoLabel?: string;
}) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    if (!open) return;
    const onClickAway = (e: MouseEvent) => {
      if (!rootRef.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("click", onClickAway, true);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("click", onClickAway, true);
      document.removeEventListener("keydown", onKey);
    };
  }, [open ]);
  return (
    <div ref={rootRef}>
      <div className="group flex min-h-7 w-fit max-w-full items-center gap-1">
        <div className="text-sm">{label}</div>
        {info && (
          <button
            type="button"
            aria-label={`About ${infoLabel ?? "this option"}`}
            aria-expanded={open}
            onClick={() => setOpen(!open)}
            className={`flex h-7 w-7 min-h-0 shrink-0 items-center justify-center rounded-full transition-opacity duration-150 motion-reduce:transition-none group-hover:opacity-100 focus-visible:opacity-100 ${
              open
                ? "text-white"
                : "text-[#787b86] [@media(hover:hover)_and_(pointer:fine)]:opacity-0"
            }`}
          >
            <svg width="15" height="15" viewBox="0 0 24 24" aria-hidden="true">
              <circle cx="12" cy="12" r="9" fill="none" stroke="currentColor" strokeWidth="2" />
              <path d="M12 11v5" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" />
              <circle cx="12" cy="7.6" r="1.5" fill="currentColor" />
            </svg>
          </button>
        )}
      </div>
      {info && open && (
        <div className="mt-1 rounded-lg border border-[#2a2e39] bg-[#1e222d] px-2.5 py-2 text-[12px] leading-snug text-[#d1d4dc]">
          {info}
        </div>
      )}
    </div>
  );
}

// Core segmented one-tap picker (paintSegs): side-by-side
// buttons, picked one paints its on-color (Long green, Short
// red, default blue), aria-pressed carries the state.
function SegGroup({
  label,
  value,
  onChange,
  options,
  info,
  wrap = false,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  options: { value: string; label: string; on?: string; onColor?: string }[];
  info?: string;
  wrap?: boolean;
}) {
  return (
    <div className="group my-2">
      <LabelWithInfo label={label} info={info} infoLabel={label.toLowerCase()} />
      <div
        role="group"
        aria-label={label}
        className={`mt-1 flex gap-1.5 ${wrap ? "flex-wrap" : ""}`}
      >
        {options.map((o) => {
          const active = value === o.value;
          return (
            <button
              key={o.value}
              type="button"
              aria-pressed={active}
              onClick={() => onChange(o.value)}
              className={`min-h-[40px] rounded-lg border px-2 py-2 text-[15px] ${
                wrap ? "flex-[1_1_30%]" : "flex-1"
              } ${active ? "font-bold" : ""}`}
              style={{
                background: active ? (o.on ?? "#2962ff") : "#1e222d",
                color: active ? (o.onColor ?? "#ffffff") : "#d1d4dc",
                borderColor: active ? (o.on ?? "#2962ff") : "#2a2e39",
              }}
            >
              {o.label}
            </button>
          );
        })}
      </div>
    </div>
  );
}

// Exit trigger radios (Tony Dec 18 2026): clean radio list
// instead of wrapping segmented buttons (core first, same five
// values); existing-line/price subfields render below it.
// Compact pane Dec 20 2026: two columns so the list takes
// three short rows instead of five.
function RadioGroup({
  label,
  name,
  value,
  onChange,
  onReselect,
  options,
  info,
}: {
  label: string;
  name: string;
  value: string;
  onChange: (v: string) => void;
  // Tapping the already-picked option (no change event fires):
  // exit options re-enter pick-on-chart to change the ray.
  onReselect?: (v: string) => void;
  options: { value: string; label: string }[];
  info?: string;
}) {
  return (
    <div className="group my-2">
      <LabelWithInfo label={label} info={info} infoLabel={label.toLowerCase()} />
      <div
        role="radiogroup"
        aria-label={label}
        className="mt-0.5 grid grid-cols-2 gap-x-3"
      >
        {options.map((o) => (
          <label
            key={o.value}
            className="flex min-h-[36px] cursor-pointer items-center gap-2 py-0.5 text-[15px] leading-tight"
          >
            <input
              type="radio"
              name={name}
              value={o.value}
              checked={value === o.value}
              onClick={() => {
                if (value === o.value) onReselect?.(o.value);
              }}
              onChange={() => onChange(o.value)}
              className="h-5 w-5 min-h-0 flex-none accent-[#2962ff]"
            />
            {o.label}
          </label>
        ))}
      </div>
    </div>
  );
}

// Core ctxMakeSetup glyph: crosshair/target, white like trash.
function MakeSetupIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true">
      <circle cx="12" cy="12" r="7" fill="none" stroke="#ffffff" strokeWidth="2" />
      <path d="M12 2v4M12 18v4M2 12h4M18 12h4" stroke="#ffffff" strokeWidth="2" />
      <circle cx="12" cy="12" r="1.8" fill="#ffffff" />
    </svg>
  );
}

// White 4-square grid (Tony Dec 20 2026 screenshot, TV
// "Indicator templates" glyph) denoting Indicators; icon-only
// button (text removed Dec 20 2026), aria-label retained.
function IndicatorsIcon() {
  return (
    <svg width="19" height="19" viewBox="0 0 24 24" aria-hidden="true">
      <rect x="4" y="4" width="7" height="7" rx="2" fill="none" stroke="currentColor" strokeWidth="2" />
      <rect x="13" y="4" width="7" height="7" rx="2" fill="none" stroke="currentColor" strokeWidth="2" />
      <rect x="4" y="13" width="7" height="7" rx="2" fill="none" stroke="currentColor" strokeWidth="2" />
      <rect x="13" y="13" width="7" height="7" rx="2" fill="none" stroke="currentColor" strokeWidth="2" />
    </svg>
  );
}

function TrashIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true">
      <path
        d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v6M14 11v6"
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

function OhlcReadout({
  candle,
  theme,
  precision,
  compact = false,
}: {
  candle: Candle | null;
  theme: Theme;
  precision: number;
  compact?: boolean;
}) {
  // Mobile compact = core body.m #ohlc: 11px, one line, ellipsis.
  const cls = compact
    ? "flex h-[22px] items-center overflow-hidden whitespace-nowrap text-[11px] leading-none tabular-nums"
    : "mt-0.5 min-h-[18px] text-[13px] leading-tight tabular-nums";
  if (!candle) {
    return <div className={`${cls} opacity-60`}>O H L C</div>;
  }
  const ch = candle.close - candle.open;
  const pct = ((ch / candle.open) * 100).toFixed(2);
  const sign = ch >= 0 ? "+" : "";
  const col =
    candle.close >= candle.open ? hex(theme, "candle_bull") : hex(theme, "candle_bear");
  const v = (x: string | number) => <span style={{ color: col }}>{x}</span>;
  return (
    <div className={cls}>
      <span className={compact ? "min-w-0 overflow-hidden text-ellipsis" : undefined}>
        O{v(fmtPrice(candle.open, precision))} H
        {v(fmtPrice(candle.high, precision))} L
        {v(fmtPrice(candle.low, precision))} C
        {v(fmtPrice(candle.close, precision))}{" "}
        {v(`${sign}${fmtPrice(ch, precision)} (${sign}${pct}%)`)}
      </span>
    </div>
  );
}
