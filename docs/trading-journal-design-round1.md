# Trading journal - design round 1

Design only. Nothing built. The user picks a direction before round 2.

## Recommendation

**Direction B, "Review desk"**: a Trades list that leads with the outcome and the review tags, a Trade detail page built around the chart images, Stats on its own tab, and the Message log as a plain delivery ledger.

Why:
- The point of the journal is to learn from trades (thesis vs reps, direction right/wrong, exit too tight/right/too wide). B puts those tags and the chart images front and center. A hides them behind rows, C buries the trades list under a dashboard.
- It reads well on an iPhone (card list, single column detail) and still works as a table on desktop.
- It is the only direction that degrades gracefully with today's data (see "What the real data looks like").

## What the real data looks like (grounds every example below)

I read the 25 closed setup files in `bitunix/setups/completed/`. There are no active setups right now (the top-level `setups/` holds only `completed/`).

- Real-size trades are few and big. Examples: `xrp-short-1d-20261130` entry 0.9268, closed at TP 0.8624, realized +67.81, review `direction: right`. `xag-short-20261202` entry 44.57, closed 45.96 on the 1d exit, realized -31.11, review `direction: wrong, exit: right`. `btc-short-1d-20261130` entry 58156.7, close 59463.1, -23.11. `btc-short-20261128` entry 58705.0, close 59971.1, -22.46.
- Most other files are small Nov 24-27 permutation tests (e.g. `btc-long-limit60600-20261126` +0.06, `eth-long-sl1670-20261126` -0.23, `ltc-long-tp44-20261126` +0.14). They are real records but near-zero P&L. One (`xrp-long-tp098-20261126`) is +8.89.
- Several files never entered: `ltc-long-entry4557-20261127` is `expired`, `ltc-short-tp42-20261125` is `discarded`, `ltc-long-tp43.60-20261125` is `closed_past_target`. Some closed files have no `realized_pnl` at all (e.g. `btc-1h-downtrend-20261124`, `btc-long-stop100-20261124`).
- Statuses seen: `closed_tp`, `closed_exit`, `closed_other`, `closed_past_target`, `expired`, `discarded`.
- **No file has a `category` yet.** The field exists in the schema (SKILL.md §1) but none of the 25 files carry it. Only 2 files have a `review` (xrp-short-1d, xag-short-20261202). 6 trades have images: btc-1h-downtrend, btc-short-1d, btc-short-20261128, ltc-short-tp41.08, xag-short-20261202, and xrp-short-1d with two images (7 image files total, each listed in its setup's `images` field). So the thesis vs reps stats are empty until the user decorates old trades or new ones arrive.
- Images are named `<id>-<role>-<label>.<ext>` next to the setup JSON, roles creation/entry/close/review (e.g. `xag-short-20261202-review-4h-fvg.jpg`, label "4h FVG that failed, price went straight over it").
- Venue is bitunix in every file I read; no IBKR setups exist yet.
- I found no outbox data anywhere in the workspace (no file or doc mentions it). The Message log depends on a source that I could not see; see questions.

## Direction A: "Ledger" (table first)

Optimizes for: scanning many trades fast, desktop-first, closest to a spreadsheet.

- Tabs: Trades | Detail (opened from a row) | Messages | Stats, top nav.
- Trades: dense table, one row per setup, sortable columns (date, symbol, side, category, status, entry, close, P&L, review tags). Filter chips above: thesis/reps/uncategorized, venue, open/closed. On a phone the table scrolls sideways.
- Detail: two columns. Left: terms (trigger, line anchors, target, exit, stop, size, leverage, note). Right: images in a strip, review block, event timeline.
- Messages: table, one row per message (time, type, channel status dots).
- Stats: a small table by category: trades, wins, win rate, total P&L.

```
Trades | Messages | Stats                    synced 21:40 PT
[thesis][reps][none] [bitunix][ibkr] [open][closed]
DATE   SYMBOL  SIDE  CAT     STATUS     ENTRY    CLOSE    P&L     REVIEW
Dec 2  XAGUSDT short  -      closed_exit 44.57    45.96   -31.11  dir wrong / exit right
Nov 30 XRPUSDT short  -      closed_tp   0.9268   0.8624  +67.81  dir right
Nov 30 BTCUSDT short  -      closed_exit 58156.7  59463.1 -23.11  -
```

Trade-offs: fast and simple to build. Weak on phone (sideways scroll), and the images and review (the learning part) sit one click away from the list.

## Direction B: "Review desk" (outcome cards, images forward) - recommended

Optimizes for: reviewing and learning from trades on both desktop and iPhone.

- Tabs (bottom bar on phone, top on desktop): Trades | Messages | Stats. Trade detail is a page, not a tab.
- Trades: a card per setup, newest first. Card shows symbol and side, a P&L figure with color plus sign, a status chip, a category chip (thesis/reps/none), the review tags as chips, and a thumbnail of the first image. Open trades pinned at top. A filter sheet holds thesis/reps, venue, open/closed. Desktop shows 2-3 cards per row or a compact list toggle.
- Detail: header with outcome. Then images (swipeable, label under each, role as a tag). Then review (direction, exit, note in the user's words). Then terms. Then an events timeline: created, entry fill, TP/exit/stop, close, with timestamps and prices from the monitor. Closed setups with no entry (expired, discarded) show terms and "never entered" instead of a P&L.
- Messages: a ledger grouped by day. Each row: time, type (entry/exit/digest), channel pills for Discord and Telegram (sent, failed), failed rows expand to show the error and a Retry button. Retry is the one action in the app (see questions).
- Stats: category split cards (thesis, reps, uncategorized) each with trades, win rate, total and average P&L, plus a review breakdown (direction right/wrong, exit too tight/right/too wide) and a simple P&L-by-trade bar list. Shows "n = 2" style counts so tiny samples are not mistaken for signal.

```
 Trades            synced 21:40 PT
 [Thesis][Reps][All]  [Open][Closed]
 +------------------------------+
 | [img] XAGUSDT short   -31.11 |
 |  closed_exit  (no category)  |
 |  dir wrong | exit right      |
 +------------------------------+
 | [img] XRPUSDT short   +67.81 |
 |  closed_tp   (no category)   |
 |  dir right                   |
 +------------------------------+
 Trades | Messages | Stats
```

```
 < XAG short 20261202    -31.11
 [ 4h FVG that failed... (review) ]
 Review: direction wrong, exit right
 "4h FVG I expected to hold failed..."
 Terms: 1d close over 45.00, TP 44.12, 22 XAG, 50x
 Timeline: Dec 2 13:19 entry 44.57 -> Dec 3 16:03 exit 45.96
```

Trade-offs: more design and build work than A (card layout, image handling). Less dense for scanning 25+ trades; the compact-list toggle covers it. Image-heavy pages need thumbnails to stay fast on mobile.

## Direction C: "Scorecard" (stats first)

Optimizes for: answering "do thesis trades beat reps trades" the moment the app opens.

- Tabs: Scorecard (home) | Trades | Messages. Stats is the landing page, not a tab among equals.
- Scorecard: two big panels, Thesis and Reps, each with win rate, total P&L, trade count, average win and loss, plus a cumulative P&L line per category. Tap a panel to open Trades filtered to that category.
- Trades and detail: same as A (table) with the review shown as secondary columns.
- Messages: same ledger as B.

```
 Scorecard                synced 21:40 PT
 THESIS               REPS
 win 0/0   P&L --     win 0/0   P&L --
 [cumulative P&L line, two series]
 Uncategorized: 25 trades, P&L see list
```

Trade-offs: best for the stated purpose once categories fill in. Today every number is empty or "uncategorized" (no file has `category`), so the landing page would look broken for weeks. It also puts a chart-heavy page in front of a tiny sample, which invites over-reading.

## Cross-cutting design rules (all directions)

- Read-only. No edit controls. Category and review are decorated in chat, then the sync job picks them up. Retry on a failed message is the only exception, and only if the user allows it (question 3).
- "Synced at" time in the header on every tab, in PT. If the sync is older than the monitor interval, show it in a warning color.
- Do not touch the monitor report. The Message log shows published messages as stored; it never re-renders or reformats them.
- Missing data is normal: no `category`, `review`, `realized_pnl`, or images on older files render as "none" and are excluded from stats, never counted as zero.
- Stats rules: a trade counts as a win when `realized_pnl` is above zero; trades with no realized P&L (expired, discarded, past target, unrecorded) are listed but excluded from win rate. Show counts next to every percentage.
- Private: behind Authelia, single user, images served only through the authed app.

## Open questions for the user

1. **Direction:** A, B (recommended), or C?
2. **Test trades:** the Nov 24-27 permutation tests have P&L from -0.23 to +0.36 and would swamp counts and win rate. Hide them by default, tag them, or treat them like any other trade?
3. **Message retry:** the Message log has a Retry button for failed sends. That is a write action in a read-only v1. Allow it, or show failures read-only and retry from chat?
4. **Message log source:** I found no outbox store or doc in the workspace. Where does the outbox live (file, DB, log), and does it record per-channel status and errors? The Message log cannot be designed past a sketch without that.
5. **Win definition:** is a win simply realized P&L above zero, or should a breakeven like `ada-long-limit01490-20261126` (0.0) count as neither?
6. **Backfill categories:** should the old trades get `category` and `review` through chat decoration, or stay uncategorized and only new trades count in Stats?
7. **Unentered setups:** show expired/discarded/past-target setups in Trades (as "never entered") or hide them behind a filter?
8. **IBKR:** no IBKR setups exist yet. Reserve the venue filter and futures units (points) now, or add them when the first one appears?

## Outbox schema (implementation only, NOT rendered in the UI)

Decided Dec 6: the Messages tab shows only the message log. The schema below is the implementation reference for the outbox SQLite database. It does not appear anywhere in the journal UI.

**messages** (one row per published message)

| column | type | notes |
|---|---|---|
| id | INTEGER PK | |
| kind | TEXT | entry \| exit \| digest |
| setup_id | TEXT | NULL for a digest |
| ticker | TEXT | NULL for a digest |
| direction | TEXT | long \| short, NULL for a digest |
| venue | TEXT | bitunix, NULL for a digest |
| entry_price | REAL | NULL for a digest |
| close_price | REAL | exit only, else NULL |
| realized_pnl | REAL | exit only, else NULL (USDT) |
| created_at | TEXT | ISO 8601 with offset |
| reason | TEXT | log-card Reason, fixed at insert time (not derivable from the body: the body carries only a short "Reason: ..." phrase for exits and no reason for entries) |
| body | TEXT | exact published text, stored as sent (needed to show it back) |

**deliveries** (one row per message per channel)

| column | type | notes |
|---|---|---|
| id | INTEGER PK | |
| message_id | INTEGER FK | messages.id |
| channel | TEXT | discord \| telegram |
| status | TEXT | sent \| failed \| pending |
| sent_at | TEXT | NULL until sent |
| error | TEXT | NULL unless failed |

UNIQUE (message_id, channel).

A digest covers several positions, so its structured columns stay NULL and the positions live in **body** only. Open point: add a small message_positions table if the journal should query digests by position.
