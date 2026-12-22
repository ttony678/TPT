---
name: trading
description: Watches the user's per-setup trade plans and executes them. Crypto via Bitunix, everything else via IBKR. Never imposes a strategy.
---

# Trading

**Repo root:** `~/workspace/tpt` (Tony's checkout; code only). **User files:** `$TPT_HOME` (ADR-0025; Tony's deployment sets `TPT_HOME=~/workspace/tpt_user_files` in the environment, generic default `~/tpt_user_files`): `setups/`, `chart/`, `journal/`, `state/`, `config/`. All code paths in this skill are relative to the repo root unless stated otherwise; setup/state/config paths are under `$TPT_HOME`. Before any live CLI run, confirm `TPT_HOME` is set in the shell (`python3 execution/tpt_home.py doctor` reports the resolved home); never fall back to repo `data/` paths. Chart core is `chart/core/` in the repo (ADR-0026, `chart/README.md`); chart user files are `$TPT_HOME/chart/`, never `chart/data/` in the clone. A fresh copy bootstraps through `execution/bootstrap.py init|doctor|ai-brief` and `BOOTSTRAP.md` (ADR-0027); bootstrap never creates credentials or schedules or enables the monitor.

## Purpose and scope

The user trades per-setup plans, not algorithmically. Targets and terms are his, per setup. This skill watches the plan he defined and executes it. It never invents a trade, never adds a condition he did not write, and never overrides a field in a setup file.

**The agent boundary (Dec 11, standing rule).** Do not mutate files unless absolutely necessary. Agents read freely and write their own artifacts (docs, drafts, analysis), but any mutation of shared runtime state or venue state goes through a CLI that locks, validates, executes, and reports; the assistant supplies intent, deterministic code enforces invariants. There is no direct-write exception for setup files or images: creation goes through `execution/create_setup.py` (step 4 below), every edit to a live setup and all completed-setup decoration (review, images) through `execution/edit_setup.py`, never a direct file write (see Editing a live setup in §9). If no CLI covers a mutation you believe is needed, stop and ask the user rather than writing the file yourself.

| | |
|---|---|
| In scope | Crypto futures (Bitunix), index futures (IBKR) |
| Out of scope | Stocks (dollar-sized, not built), options (dollar-sized with strikes/expiry, not built) |
| Trade Assistant chat | `5238b4ce-e5ba-480f-8999-9b2a759476fc` — setups, decorations, analysis |
| Trade Monitor chat | `8bfa458d-c083-482d-b5cf-1891b8c5900d` — monitor escalations only; routine reports go to Telegram |
| Main chat | Routing and one-line status only |

**Trigger:** the user hands off a chart (TradingView screenshot plus the Ray Coordinates dialog works well), asks about a setup, or a watch fires.

---

## How to read this skill

Navigation aid only; no new rules here. Read the section that applies to what you are doing.

| Section | What it is for |
|---|---|
| §1 The setup | The setup schema, entry-type dispatch, line rules, and the friendly setup-list format. Read when creating or reading a setup. |
| §2 Evaluation rules | Summary: closes only, coincident closes, past-target, placement guard. Full spec in README, How the monitor works. |
| §3 State machine | Summary: the setup lifecycle statuses. Full spec in README, How the monitor works. |
| §4 Monitor loop | Summary: run order, entry/exit flows, report format, heartbeat. Full spec in README, How the monitor works and The report. Implementation in `execution/` and `lib/`. |
| §5 Bitunix (crypto futures) | Summary: signer, orders, TP/stop, exits, spot bar source. Full venue detail in README, Venues in depth. Implementation in `lib/broker.py`, `lib/venue.py`, `bitunix/check_setup.py`. |
| §6 IBKR (index futures) | Summary: gateway, brackets, OCA, ledger, session. Full venue detail in README, Venues in depth. Implementation in `lib/broker.py`, `lib/venue.py`, `ibkr/check_setup.py`. |
| §7 Safety invariants | The rules that never bend (setup file is the authorization, no second order without the user's word, 10-per-venue cap). Read before placing anything. |
| §8 Kill switch | The manual close-all commands. Read only when the user says close all / close ibkr / close bitunix. |
| §9 Setup creation flow | The trade-placement guardrail and the batched setup-creation flow. Read only when creating a setup. |
| Reference file | History (verification log, open questions): `docs/trading-skill-reference.md`. Read when you need what was verified or what is still pending. |

---

## 1. The setup

One JSON file per setup, in `$TPT_HOME/setups/bitunix/` (crypto) or `$TPT_HOME/setups/ibkr/` (IBKR). **Setup files are the source of truth.**

| Field | Notes |
|---|---|
| `id` | Filename stem; monitor iterates alphabetically by this |
| `images` | List of chart screenshots attached to the trade. Each entry is `{"file": "<setup-id>-<role>-<short-label>.<ext>", "role": "creation"\|"entry"\|"close"\|"review", "label": the user's words for what the image shows, "added_at": full ISO-8601 timestamp}`. The image file sits next to the setup file; when the monitor archives the setup to `completed/`, it moves the listed images with it. Missing field is fine (old files carry no images). Images never render in the monitor report (Dec 3, 21:51 PT: the periodic monitoring message format never changes without his word). |
| `symbol` | Exec symbol, e.g. `BTCUSDT`, `MES` |
| `venue` | `bitunix` \| `ibkr` |
| `instrument_class` | Picks the bar grid: `crypto` \| `cme_futures` built; `us_equity` \| `us_option` named in the schema but refused at creation and dispatch until built (never falls through to the CME grid). Required. Dispatch is by class; a venue+class mismatch refuses. |
| `chart_symbol` | Where lines, trigger, target and exit live. Same string as `symbol` for futures and stocks; for crypto it is the spot symbol (`BTCUSDT` on Bitunix spot) while `symbol` is the perp. |
| `chart_feed` | **Required.** The exact TradingView feed string, e.g. `BITUNIX:BTCUSDT`, `CME_MINI:MES1!`. The arming check compares it to the bar source and **refuses to arm on a mismatch**. Unknown `chart_feed` means the setup cannot arm; redraw or retire. Never guess a `chart_feed`. |
| `bar_source` | `"spot"` (default) or `"perp"`. The bar source for trigger and exit evaluation. Spot is the rule (Nov 25); perp only for a setup that declares it with the user's approval (XAGUSDT, Dec 2: Bitunix spot has no XAGUSDT, so the setup evaluates on the perp closes from the fapi host, the chart the user watches, TradingView `XAGUSDT.P`, chart feed `BITUNIX:XAGUSDT.P`). Never inferred from the symbol or the chart feed; never silently falls back from one source to the other. |
| `anchor_check` | **Required, and it covers BOTH anchors, not one.** Each anchor price must match an exact OHLC value on its own bar, from the declared `chart_feed`, to the cent at or above $0.01 and to matching magnitude-aware precision below it. A ray has two ends; verifying one leaves the other unchecked. It covers the entry line (a line trigger's `line`, or a line-limit entry's `line_limit`) and, when the exit is a line, the exit line on the EXIT timeframe (which may differ from the trigger timeframe). See the line rules below. A limit-entry setup has no line, so `anchor_check` is `not_applicable` with the reason "Limit entry, no line, no anchors" (same shape as a market entry), and `chart_feed` is null. |
| `timeframe` | `1W` \| `1D` \| `4H` \| `1H` \| `30m`. **Above-1h triggers are Bitunix-only (Nov 27):** a trigger timeframe above `1H` (`4H`, `1D`, `1W`) is allowed only on Bitunix (crypto, 24/7 UTC grid). For IBKR futures and stocks it is unsolved how the 4h+ bars align to the user's chart (the CME session grid vs the equities grid, and the 23/5 equities hours), so the Trader agent refuses to construct such a setup (see §9). `30m` and `1H` triggers are allowed on every venue. |
| `line_timeframe` | The timeframe the line is drawn on, e.g. `1D`, `4H`. **Decoupled (Nov 25):** the setup carries two timeframes — `line_timeframe` (where the line is drawn) and `timeframe` (the trigger timeframe, whose closes fire the entry). When `line_timeframe` is absent it defaults to `timeframe` (the coupled behavior, unchanged), so every existing setup keeps working. A market-entry or limit-entry setup has no line and no `line_timeframe`; a line-limit setup carries both, like a line trigger. A 1d trigger requires a line on 4h or higher (see README, Venues in depth); the 1d rule does not apply to a line-limit entry (it has no close trigger). |
| `direction` | `long` \| `short` |
| `line` | `kind` (`ray` \| `horizontal` \| `trendline`), `scale`, `anchor1`/`anchor2` (`price` + `time_utc`; legacy `time_pt` tolerated, never written), `log_slope_per_bar`, `anchor_kind` (`high` \| `low`: which extreme the anchors sit on, required at creation; absent on a legacy file displays sign only) |
| `line_limit` | The trend line for a line-limit entry, same shape as `line` (`kind`, `scale`, anchors, `log_slope_per_bar`, `anchor_kind`) plus `buffer_pct`: percent offset inside the line the limit rests at (short below, long above; Tony Dec 17, 2026). Create CLI stamps default 0.3 when omitted; explicit value including 0 wins; absent in a legacy file means 0 exact-line. Present only for line-limit setups. |
| `limit_price` | Limit price for the entry order. Number. Required only for limit-entry setups; absent (null or omitted) for line-trigger, price-entry, and market-entry setups. At most one of `line`, `line_limit`, `limit_price`, `trigger_price` is present; more than one is an error naming the fields ("setup has multiple entry types; only one of line, line_limit, limit_price, trigger_price"). The `line` + `limit_price` pair keeps its existing message ("setup has both line and limit_price; never both"). A stated plain limit off the venue tick rounds favorable-side at create/edit (long floor, short ceil, §9); the file carries the placed price. |
| `trigger_price` | Close-based price level for the entry. Number. Required only for close-based price-entry setups; absent for line-trigger, limit-entry, and market-entry setups. A price entry fires on a bar close beyond the level (above for long, below for short) on the trigger timeframe. It is the price-level analogue of the line trigger (close-based, not touch-based), distinct from the limit entry (which fills on an intraday touch). A price-entry setup has no line, so `anchor_check` is `not_applicable` with the reason "Price entry, no line, no anchors" (same shape as a market entry and a limit entry), and `chart_feed` is optional (recorded when the user provides it, null otherwise). |
| `trigger` | Candle-close condition, e.g. `"1d close under uptrend"`. Human description kept in the file (journal terms); the monitor WAIT line and digest waiting line render the computed succinct wording from direction + line slope, never this text (Dec 18, 2026) |
| `target` | Price (crypto) or points (futures). A stated TP off the venue tick rounds favorable-side at create/edit (long ceil, short floor, §9); the file carries the placed price |
| `max_wait` | How long to watch for the trigger, measured from `created`. Default is conditional on `timeframe`: `1W` → 2 months, `1D` → 2 weeks, `4H` / `1H` / `30m` → 2 days. An explicit `max_wait` in the setup file always wins. |
| `size` | Per instrument — see README, Venues in depth |
| `stop` | `none` by default; attachable per setup. A stated SL off the venue tick rounds favorable-side at create/edit (long ceil, short floor, §9); the file carries the placed price |
| `leverage` | Bitunix only, optional. The leverage for the entry (e.g. `5`). A setup that does not declare `leverage` inherits the global Bitunix default from `$TPT_HOME/config/bitunix-defaults.json` (Nov 26: 5x Cross). A declared `leverage` always wins over the default. |
| `margin_mode` | Bitunix only, optional. The margin mode for the entry (e.g. `CROSS`). A setup that does not declare `margin_mode` inherits the global Bitunix default from `$TPT_HOME/config/bitunix-defaults.json` (Nov 26: 5x Cross). A declared `margin_mode` always wins over the default. Inheritance is per field: a setup declaring only one still inherits the default for the other. |
| `exit` | Optional close-based exit. Either a price level, e.g. `{"price": 7168, "timeframe": "30m"}`, or a line, e.g. `{"line": {"anchor1": {...}, "anchor2": {...}, "log_slope_per_bar": ...}, "timeframe": "4h"}`. **Never both.** A price exit fires on a close beyond the level (below for long, above for short); a line exit fires on a close beyond the line value at that bar (same direction rule). The line's slope is per bar of the EXIT timeframe. |
| `category` | `"thesis"` \| `"reps"`, on every setup file. **thesis:** the user believes the direction. The exit must be structural invalidation: the level that proves the thesis wrong (an FVG top, the open of a large-bodied bar, or an area that has wicked off at similar prices each time, e.g. 61,984 / the FVG top for the Dec 3 BTC shorts). The user's structural levels are subjective, his eye, not a formula. Wide by design. **reps:** testing the system / building patience. Tight close-based exit, fast resolution. Asked at creation, never defaulted silently (see §9). |
| `origin` | `"user"` \| `"ai"` (Dec 18, 2026). Who proposed the setup: absent means user (the default, legacy files unaffected); `"ai"` marks a suggested trade being tried. Create intent accepts it; the edit CLI sets/unsets it (closed setups included, attribution decoration). Display shows `From: AI` only when ai: monitor report block line under the header, journal chip + terms row, published entry/exit body line under the headline (Discord and Telegram). Any other value fails validation loudly |
| `review` | Object on closed setups only: `{"direction": "right"\|"wrong", "exit": "too_tight"\|"right"\|"too_wide", "note": optional string}`. Written by the Trader agent from the user's words in chat after the close, never by the monitor. Missing on a closed file is fine (the nightly reminder asks him to decorate it). |
| `note` | Why the setup exists, optional |

**Test trades carry no review tags (approved Dec 17, 2026).** A setup created as a live-verification or test trade is marked as such at creation (category `reps`, note naming it a test) and is automatically exempt from direction/exit review tags and the nightly decoration reminder. Never ask Tony to tag a test trade at close; the exemption is decided at creation, not re-litigated after. Tony, Dec 13, 2026: "No tags. That was a test trade through and through."

**"Keep track" means log only (approved Dec 17, 2026).** When Tony says to keep track of a bug, or accepts a discrepancy as fine, log it on the tracked list with no fix ordered and do not raise it again in monitor reports or chat unless it worsens or he asks. No unsolicited fix proposals for tracked-only bugs.
| `created` | Full ISO-8601 timestamp, required (e.g. `2026-11-24T15:01:33-08:00`). `max_wait` is measured from it. Setup files with a date-only `created` must be backfilled from the file's birth time |

**Entry-type dispatch — the setup's entry type is expressed by which fields are present (the shape of the fields is the strategy; there is no separate "strategy" flag), in this order:**
1. If more than one of `line`, `line_limit`, `limit_price`, `trigger_price` is present → error, refuse to evaluate, naming the fields present ("setup has multiple entry types; only one of line, line_limit, limit_price, trigger_price"). The `line` + `limit_price` pair keeps its existing message ("setup has both line and limit_price; never both").
2. Else if `limit_price` is present → **limit entry**: the limit order is placed immediately when the setup is created (on the user's word), and the monitor watches for the fill. A limit fills on an intraday touch (a wick can fill it); that is different from the close-based trigger by design — the limit entry is his pullback strategy, the close-based trigger is his trendline-break strategy.
3. Else if `line_limit` is present → **line-limit entry** (Dec 9; buffer Dec 17): a LIMIT order sitting inside the line's value at the current (forming) bar by `buffer_pct` (default 0.3%, short below the line, long above; 0 = exact line), placed at creation and moved when a new bar opens (see README, How the monitor works). The limit fills on any touch, including a wick. Two use cases: the trend-following pullback (a limit on a rising trend line for a long, a falling line for a short), and the retest after a trend break (a broken support line, now resistance, with the limit on the retest level and direction short; or broken resistance, now support, direction long). The mechanism is the same either way; the direction is the user's call. Bitunix only. The 1d line rule does not apply (no close trigger).
4. Else if `line` is present → **line trigger** (existing behavior, plus the creation-bar rule below).
5. Else if `trigger_price` is present → **close-based price entry** (Nov 25): enter long on a bar close above `trigger_price`, short on a close below it, on the trigger timeframe (`timeframe`). It evaluates the newest closed bar (same as the line trigger; it does NOT walk missed bars for an entry), except for the creation-bar rule below. Past-target, the placement guard, genuine retry, max_wait, the market-close rule (IBKR only, with the settlement exception, gated), and the position cap all apply, exactly as for a line trigger. The 1d line rule does NOT apply (there is no line). No anchor check for the entry (`anchor_check` is `not_applicable`); `chart_feed` is optional unless the exit is a line, which pairs like any line.
6. Else → **market entry**: no trigger condition. The monitor places it deterministically on the first run that can evaluate it, through the same entry guards as a fired trigger; creation while the monitor is blind/down defers to the next evaluating run (max-wait expiry first, guard refusal stays `watching` and retries, past-target closes without placing). The creation CLI does not place market entries.

**Future pipeline (Dec 9, not built).** The "at most one entry type" rule above is a property of the current single-stage schema, not a permanent invariant. The user may eventually want a pipeline of sequential conditions in one setup, e.g. a close over a trend (stage 1) then a line limit on the same line (stage 2). Detection (which entry types are present) and validation (at most one) are separate in the code for that reason, so a future stages rule can replace or extend the validation without rewriting detection. Until then, one entry type per setup. The entry types stay distinct: limits snipe a price (a fixed level, or the line), market entries get in quickly on a close over a condition; shared helpers cover common concerns (guards, failure handling, fill detection), never a merged entry mechanism.

A setup may carry a runtime `pending_op` record: write-ahead intent for a multi-step venue operation an edit started (TP/SL move, limit move, resting-entry re-place). It is monitor-owned; the agent never writes or clears it. The monitor converges it before normal processing on its next run and clears it once the venue matches; a malformed record (bad kind, payload, levels, or combined-edit fields) flags NEEDS AGENT naming the bad field and is left in place, never applied or dropped; if it cannot align, it flags NEEDS AGENT and leaves the record in place, but exit evaluation, close reconciliation, and fill detection still run that run (only new entry action waits).

A setup may also carry a runtime `placement_intent` record (plus `placement_seq`): write-ahead intent for a Bitunix entry or replacement placement, holding the deterministic `clientId` the order was placed with (ADR-0016). Monitor-owned; the agent never writes or clears it. It exists only around a placement: success clears it, a lost response leaves it for the next run to reconcile by `clientId` before any re-place (adopting the existing order or an exactly attributable position instead of placing a second one; the venue does not deduplicate `clientId`, so this query is the only guard, and an ambiguous reconcile wedges NEEDS AGENT rather than risking a double order), and a setup carrying one is never archived until it resolves. A leftover intent settles before anything else looks at a waiting setup, stale bars included (ADR-0032): filled goes `in_trade`, a resting limit is recorded, a definitively absent order clears the intent, and an unclear answer (or a market order that is neither filled nor gone) flags NEEDS AGENT and stops, so a no-trigger bar, a past-target verdict, or expiry never acts over a possibly live order. Seeing one in a file means a placement outcome is unconfirmed, not that anything is wrong with the setup's terms.

A setup may also carry a runtime `close_intent` record: write-ahead intent for a Bitunix close (kind `exit` for the monitor's exit close, kind `manual` for the close CLI on the user's word; position, quantity, reason for manual, and the venue order id once submitted), persisted before the TP/SL cancel and market close (ADR-0022, ADR-0024). Monitor/CLI-owned; the agent never writes or clears it. It exists only around a close: recording the close clears it, a cancel failure or definitive venue rejection clears it, a later run finding the position still open clears it, and an ambiguous submission or a history miss keeps it so reconcile records `closed_exit` / `closed_manual` instead of `closed_other`. Seeing one in a file means a close was submitted and its fill is not yet recorded; never submit another close over it, re-run the close CLI or let the monitor reconcile.

**Validation at load (Dec 12).** Every setup file is validated against this schema when loaded (`validate_setup` in `lib/setup.py`): required fields (`id`, `symbol`, `venue`, `direction`, `timeframe`, `size`, `category`, `created` as a full ISO-8601 timestamp), enums (including `origin` when present: `user`/`ai` only, absent is user), exactly one entry type, finite positive size/prices/anchor prices, exit exactly one of price or line; NaN/Infinity literals are rejected at parse. An invalid setup is flagged NEEDS AGENT naming every bad field and is never traded; no field is silently defaulted (unknown direction is an error everywhere, never a default side). A missing `target` is normal no-TP. Creation enforces presence of `instrument_class`, `chart_symbol`, `chart_feed`, and `anchor_check` (null / `not_applicable` where the templates say so) through the create CLI; load validation checks those fields when present and requires a chart feed for any line, without retroactively bricking a legacy active file that predates a field. The edit CLI can repair an invalid file and refuses edits that would leave it invalid. Validation also enforces ADR-0005 at load: a non-Bitunix line/price close trigger above 1h (4h/1d/1w) is invalid and never trades, however the file got there; a line timeframe above 1h with a 30m/1h trigger is fine, and exit timeframes are not restricted (IBKR 1d exit evaluates, 1w exit is not built). Duplicate setup ids (same or different venue dirs, or an id already archived in `completed/`) flag NEEDS AGENT and neither file places or processes; an unreadable sibling conservatively blocks the same-direction lockout and occupies a cap slot.

A limit-entry setup in `watching` with `order_id` set means "limit order placed, waiting for a fill." A limit-entry setup in `watching` with no `order_id` means the order has not been placed yet (creation-time placement failed; see README, How the monitor works). The placed limit order's ID is recorded in the existing `order_id` field; no new order-ID field is needed. A line-limit setup in `watching` works the same way, and carries a runtime `line_limit_price` (the current limit price, written by the monitor each run when it places or moves the order). If the price is already at or below the limit when a limit buy is placed, it fills immediately at the better price — that is correct limit-order behavior; the agent placing the order flags it to the user when it happens.

**Setup creation flow and trade-placement guardrail:** see §9. A setup is created only by the Trader agent (in the Trade Assistant chat) on the user's word there. Trades are placed only from the Trade Assistant chat; the Trade Builder chat never places a trade.

**Line rules — both are hard:**
- `scale` is **always `log`**, never linear. Log slope per bar is computed from the anchors.
- Anchors are **timestamp + price**, never bar number + price, so the line maps exactly onto the venue's candles.
- **The slope is per bar index, and the checker counts actual bars, not timestamp hours.** The line value at a bar is `anchor2_price * exp(slope * N)` where N is the number of bars that actually printed between the anchor bar and that bar (anchor excluded, target included). Timestamp-hour counting is wrong for any instrument with non-trading hours: the daily halt, weekends, and holidays have no bars, so they overstate the slope and the line falls too fast (verified live Nov 25 on the MES ray: 154 timestamp hours vs 102 actual bars, a 126-point error). The checker counts the bars the venue returned, which automatically skips non-trading hours; it never encodes the trading calendar analytically. If the anchor is older than the longest fetchable history, the checker errors loudly rather than counting from a truncated history. This applies to the trigger line, the exit line, and the forming-bar line, on every timeframe.
- **the user places anchors with TradingView magnets (Nov 25).** Magnets snap to OHLC values, so each anchor price is an exact OHLC value on its bar by construction. This is the underlying assumption for anchor verification: an anchor price must match an OHLC value on its own bar to the cent (magnitude-aware precision below $0.01), because that is how the user draws them.
- **Line decoupling (Nov 25).** The line lives on `line_timeframe`, the trigger fires on `timeframe` closes. The line's slope is per bar of the LINE timeframe; the anchors are verified on the LINE timeframe. The trigger evaluates the line value at each close of the TRIGGER timeframe. When the two timeframes are the same (or `line_timeframe` is absent), the line value is computed by whole-bar counting on that timeframe (unchanged). When they differ, the line value at a trigger close is interpolated along the ray: the fractional line-bar index at that instant (whole line bars from the anchor to the bar containing the instant, plus the fraction of that bar elapsed), so the ray is a straight line, not a step function. This matches how TradingView draws the ray. The interpolation was verified by hand against the checker's output (Nov 25) and is pending the user's manual check against his chart (see README, Venues in depth).
- **1d line rule (Nov 25, enforced in code).** When the trigger is a 1d close, the line must be on 4h or higher (4h, 1d, or 1w). A 1d close breaking a 1h or 30m line is noise; the line has to be a real trend. Enforced at setup creation: a 1d trigger with a line below 4h is refused by the checker, not evaluated. This applies in the decoupled world too (the line's timeframe, not the trigger's, is what must be 4h or higher). It applies to line triggers only; a line-limit entry has no close trigger, so the rule does not apply to it.

**Runtime fields** the monitor writes back: `status`, `watermarks`, `entry_attempts`, `last_entry_error`, `last_entry_attempt`, `order_id`, `position_id`, `position_leverage`, `position_margin_mode`, `line_limit_price` (line-limit setups only: the current limit price), `filled_qty`/`filled_qty_base`, `order_checked_at` (last unfilled-order check, the fill bound for exit-watermark seeding), `tp_order_id`/`stop_order_id` (IBKR bracket legs), `bracket_legs_missing` (declared IBKR legs with no adoptable order id; flags NEEDS AGENT and blocks a market close under the possible orphan) (the position's actual leverage/margin mode, recorded at entry from the live position payload, for the live-block header; distinct from the setup's declared `leverage`/`margin_mode`).

**Setup files are long-lived records.** The monitor never deletes a setup file. `max_wait` only ends the watch — after it elapses the status becomes `expired` and the monitor stops checking, but the file stays with its full outcome (entry, target, close, realized P&L when there is one). Closed setups are the performance record: an idea that was never entered (e.g. `closed_past_target`) still keeps its terms and what the price did, so the user can review how ideas performed.

**Completed and discarded setups live in `setups/completed/`.** When a setup reaches a terminal status, the monitor reports the outcome, then moves the file to `setups/completed/` (same venue's setups dir). Archiving never overwrites an existing completed file or image: a terminal file still at the top level self-heals into `completed/` next run, and a setup in both places flags NEEDS AGENT with both files untouched. The monitor trades only top-level `setups/*.json` (its pre-scan also reads `completed/` ids so an archived id cannot go active again). The archive is the performance record.

**Display format (friendly setup list, Nov 24).** When listing setups in chat (e.g. "what setups are we waiting on"), use one block per setup, title first, one fact per line, and a **full empty line between each setup** so they do not run together. Omit a line the setup does not have (e.g. no exit, no stop).

```
**BTC long — Bitunix**
Trigger: 1h close over downtrend
Bars: 1h UTC grid — closes hourly
Feed: BITUNIX:BTCUSDT
Target: 60550
Size: 0.0004 BTC, 5x Cross, $5 margin
Exit: 1h close below 58750
Watching, 448 below the line, expires Nov 26, 3:01 PM

**MES short — IBKR**
Trigger: 1h close under uptrend
Bars: 1h CME grid — closes hourly, 18:00 ET session anchor
Feed: CME_MINI:MES1!
Target: 7150
Size: 1 MES, paper
Exit: 1h close above 7200
Watching, 12 above the line, expires Nov 27, 10:00 AM
```

Title is `**Ticker direction — Venue**`. Lines, in order: Trigger, Bars, Feed, Target, Size, Exit (if any), Category, then a status line (status, distance to the line, expiry). The examples below predate categories (Nov 24-25) and do not show the Category line. The Bars and Feed lines make a grid or pairing error visible when he reads the list, not after a fill. The PT times on the Bars line are computed at render, never pasted. Use this format for setup lists in chat; the monitor's compact run report (see README, The report) is a separate format and stays as is.

**Limit-entry rendering.** For a limit-entry setup, the Trigger line shows the limit price instead of a trigger condition, and the status line shows `waiting` when the order is placed and unfilled, or `watching` when the order has not been placed yet:

```
**BTC long — Bitunix**
Limit: 59500
Target: 60600
Size: 0.0004 BTC, 5x Cross, $5 margin
Exit: 30m close below 59000
Waiting, expires Nov 27, 1:00 PM
```

The Bars and Feed lines are omitted for a limit entry (no line, no bar grid to show). The status line is `Waiting` (order placed, unfilled) or `Watching` (order not placed yet), then the expiry.

**Price-entry rendering (Nov 25).** For a close-based price-entry setup, the Trigger line shows the close condition, e.g. `Trigger: 1h close above 7200` (long) or `Trigger: 1h close below 7200` (short). The Bars line IS shown for a price entry (the trigger is bar-based, so the grid matters): e.g. `Bars: 1h CME grid — closes hourly, 18:00 ET session anchor` for MES, `Bars: 1h UTC grid — closes hourly` for crypto. The Feed line is shown only if `chart_feed` is present. Target, Size, Exit (if any), and the status line follow the existing format. The status line is `Watching, <distance> from the trigger, expires <time>` where the distance is the signed gap between the current price and the trigger price (same convention as the line distance: positive = above, negative = below, in the setup's units).

```
**MES long — IBKR**
Trigger: 1h close above 7200
Bars: 1h CME grid — closes hourly, 18:00 ET session anchor
Feed: CME_MINI:MES1!
Target: 7250
Size: 1 MES, paper
Exit: 30m close below 7168
Watching, 16 below the trigger, expires Nov 27, 10:00 AM
```

---

## 2. Evaluation rules

Summary. The full spec lives in the README (How the monitor works); the implementation is in `execution/monitor.py` and `lib/`.

- **Closes only.** Triggers and exits evaluate on candle closes, never on wicks or intrabar price. A wick below an exit level that closes back above does not exit.
- **Levels come from a level source.** A trigger, exit, or line-limit level is read from `lib/level.py`: a fixed price or a trend line today, with indicator levels as a future source. The comparison is the same either way, the bar's close against the level for that bar.
- **Coincident closes are one event.** A close that ends several timeframes at once (e.g. Friday 2pm PT closing 1H, 4H, 1D and 1W) evaluates every applicable condition on that one close, higher timeframe first, no double-counting.
- **Past-target rule.** If the trigger (newest) close satisfies the trigger but is already at or beyond the target, there is no trade. Report once, set `closed_past_target`. A creation/prior bar beyond the target never closes the setup by itself (Dec 22, 2026 ETH); it falls through to the newest close, and the placement guard judges the current price.
- **Placement guard.** Re-read the current price immediately before placing. If it has reached the target, treat as `past_target`, notify, close the setup. This guard, not the order type, is what prevents buying above the take-profit. The price must be a fresh `now_price` with `now_price_asof` within 300s (ADR-0031); missing/stale refuses loudly, and the evaluated bar's close is never a fallback.
- **Candle contract (ADR-0031).** Checker output names bars by role: `evaluated_bar`, `newest_closed_bar`, `recent_closed_bars` (oldest first, closed only), `exit_newest_bar`, `exit_hit_bar`, `now_price` + `now_price_asof`. Legacy fields are derived; read roles, never list positions. Watermarks are monotonic (max(existing, stamp)) in every setter. Bitunix bars normalize at parse: forming dropped, sorted newest-first, identical duplicates deduped, conflicting duplicates/off-grid opens refused.

---


## 3. State machine

Summary. The full lifecycle lives in the README (How the monitor works); the implementation is in `lib/setup.py` and `lib/position.py`.

| Status | Meaning |
|---|---|
| `watching` | Waiting for the trigger (line/price trigger) or the fill (limit/line-limit entry) |
| `trigger_retry` | A failed entry being retried (up to 3 attempts per trigger event) |
| `in_trade` | Position open; exit monitoring runs |
| `closed_past_target` | Terminal: the trigger fired at or beyond the target, no trade |
| `closed_exit` | Terminal: closed on the exit |
| `closed_tp` | Terminal: closed at the take-profit |
| `closed_other` | Terminal: closed another way (stop, kill switch, unknown) |
| `closed_manual` | Terminal: closed at market on the user's word through the close CLI |
| `trigger_failed` | Terminal: entry failed after retries; the user re-arms by resetting to `watching` |
| `expired` | Terminal: `max_wait` elapsed with no trigger or fill |
| `discarded` | Terminal: the user abandoned the setup |

When a setup reaches any terminal status, after reporting the outcome the monitor moves its file to `setups/completed/` (same venue), never overwriting an existing completed file; a half-archived terminal file self-heals next run and a both-places conflict flags NEEDS AGENT. The monitor never deletes a setup file.

---


## 4. Monitor loop

Summary. The full spec lives in the README (How the monitor works, The report); the implementation is in `execution/monitor.py` and `lib/` (`setup.py`, `checker.py`, `health.py`, `placement.py`, `exit.py`, `position.py`, `report.py`).

**The run.** One job, `trading-monitor`, every 30 minutes at :01 and :31 PT. The mechanical run is a deterministic script, `execution/monitor.py`. The cron agent runs the script, then runs `outbox/feed.py` (credentials sourced from the file outside the repo) to publish the report/heartbeat to Telegram, and handles only what the scripts flag. **The agent does not re-decide the script's decisions.** A run lock (`$TPT_HOME/state/monitor.lock`) guarantees one run at a time; a second run exits as skipped. `monitor.py --dry-run` does everything except place, cancel, or modify any order and modify any setup file; it logs each action it WOULD take, writes its own handoff (`$TPT_HOME/state/last-run-dry.json`) and log under its own lock (`monitor-dry.lock`), and never touches the real handoff, so a dry run can neither publish simulated transitions nor make a live run skip. Testing flags (`--setup-dir`, `--out-dir`, `--force-venue-down`, `--now`, `--mock-checker`, `--mock-venue`, `--ignore-ibkr-file`, `--bitunix-defaults-file`) exist for verification only, never in a live run.

**Setup mirror refresh (ADR-0028).** The Chart Space is a separate host and cannot see `$TPT_HOME/setups`; its Manage pane reads setup rows mirrored into the Space DB. That mirror auto-refreshes, never silently stale: the monitor handoff and every create/edit/close CLI result carry `setup_mirror {source_hash, generated_at, trigger, refresh_needed, ...}` (canonical hash of the active setup files, `lib/setup_mirror.py`). After a monitor handoff with `setup_mirror.refresh_needed` true, and after every successful create/edit/close (saved/closed, not dry-run or refused), refresh the mirror the same turn: run the Space's `scripts/tpt_setups_rows.py --trigger <monitor|create|edit|close>` on the VM, pass its JSON output verbatim to the chart Space action `importTptSetups` (the `generated_at`/`source_hash`/`trigger` metadata included), then invoke `listTptSetups` and verify its `sourceHash` matches the announced `source_hash` exactly before calling the mirror fresh. A hash mismatch or failed import is reported loudly, never papered over, and setup files are never edited to make hashes match. The pane and chart label a mirror older than 35 minutes (or with unknown hash/age) STALE and auto-request one sync per stale snapshot as backstop; that backstop does not replace the same-turn refresh. The same rows paint the automatic chart overlay (entry/TP/SL/exit, ADR-0029), so a refreshed mirror is also a refreshed overlay; never hand-import a live trade into the chart when the setup file already paints it.

**Run order: connectivity first.** Before checking any setup, confirm the venues are reachable (Bitunix signer responds, IBKR accounts endpoint returns the account, bar feeds fresh, probed once per distinct timeframe present). An unreachable venue is skipped for that run, never treated as a signal. An IBKR 401 means the session expired. When `$TPT_HOME/config/ignore-ibkr` exists, IBKR is paused entirely and the user takes over active IBKR positions. The checker aggregates a missing newest closed bar from complete same-source 30m sub-bars when native history lags publish (Dec 22, 2026 lag ~14 min, aggregation verified exact against the later-published bar; never on incomplete coverage or a deeper gap). A stale Bitunix probe still retries the checker fetch with exponential backoff (2/4/8/16/32s, bounded) before blinding, since close-boundary bar-publish lag otherwise skips a whole timeframe for a run (Dec 22, 2026 ETH 4h); a fresh retry replaces the cached probe. The probe reads the newest fetched bar's identity, never the evaluated (creation) bar, and before blinding reads the same synthesis/source directly through the setup's Instrument, re-running the checker once so the cached probe carries the fresh bar (Dec 22, 2026 00:17 PT). A blind timeframe evaluates no bars (no trigger, entry, move, or close-based exit) and is reported loudly on every run it stays blind; order lifecycle still runs on the reachable order API (expiry, pending_op repair, fill detection), and fresh timeframes on the same venue still process.

**Watermarks.** Per setup, per timeframe, the setup file stores the last bar evaluated. Entry triggers evaluate the newest bar only (with the creation-bar rule on the first run: evaluate the bar most recent at the setup's `created` time first). Exits walk all missed bars in order; the trigger watermark advances on every evaluated bar (no-trigger and guard refusals included, refusals consuming no attempt; only a genuine placement failure keeps the trigger event for its bounded retry), so a blocked trigger re-evaluates the newest bar instead of a stale creation bar. The exit watermark is seeded at entry/fill from the fill bound (venue fill time, else `order_checked_at`, the last unfilled check) and advances each run it is evaluated and does not fire, so a changed exit level applies only to bars closing after the change. The edit CLI seeds the same way at edit time (exit edits in trade, line/trigger_price edits while watching), so an edited level never fires on a bar that closed before the edit. When the exit watermark is farther behind than the normal fetch, the checker widens the exit fetch to cover the gap (Bitunix capped at 500 bars; IBKR via its covering fetch); if coverage still cannot be proven (truncated fetch, incomplete 4h bucket, watermark ahead of the newest bar), the output flags `exit_evaluation_incomplete`, the in-trade path flags NEEDS AGENT, and the watermark does not advance or close on a partial window. Forming bars are never evaluated as closed, Bitunix bars must be contiguous and on-grid (parsing normalizes order/duplicates deterministically, ADR-0031), watermarks never move backward, and a Bitunix `now_price` failure does not block close-based exit evaluation (it does refuse a market placement at the guard). Watermark timeframe keys default to 1h in checker and monitor alike, and a checker-reported key wins. Creation-bar scope: Bitunix all entry types; IBKR only a 1h price entry (known limitation, README).

**Entry flow (on `trigger`), guards in order.** Idempotency (an existing order or position means already placed, no second order); pairing (chart feed and anchor check must match wherever a line is involved, entry or exit, on every placement path including re-place and move; exactly two anchors per line; a refusal does not consume a retry); market-close trigger (IBKR only: a trigger on the session-end bar means manual entry, notified once); placement guard (market entries re-read current price immediately before placing, never the probe-cached checker output, fresh `now_price`/`now_price_asof` required, evaluated close never a fallback; limit and line-limit placements measure the limit price, first placement and replacement alike); same-direction lockout (another live setup already claims the same venue, symbol, and direction, regardless of size; same-direction adds, averaging down / adding on, are not supported yet and are refused until designed; renders SKIP `Same-direction setup <id> live; adds not supported yet`; the opposite direction on the same symbol is a separate hedge-mode position and places normally; a setup never claims against its own file or same-run claim, so re-placing its own plain limit and moving its own line limit are unaffected, but a second file with the same id is duplicate identity and blocks both, and an unreadable or partially identified sibling claims conservatively); position cap (10 per venue, resting entry orders hold slots from placement; a cap skip does not consume a retry); account state (leverage/margin mode, setup-declared wins per field, otherwise the 5x Cross default). Then place the entry with TP attached. Failure increments `entry_attempts` and sets `trigger_retry`; after 3 attempts the setup is `trigger_failed`.

**Limit entries.** Placed at creation by `execution/create_setup.py` through `execution/place.py` (see §9). The monitor watches for the fill by querying the order status each run: filled means `in_trade` (fill price recorded, exit watermark seeded); still open means waiting; cancelled or rejected on the exchange means `trigger_failed`, no auto-retry, unless part of it filled: a cancelled partially-filled limit transitions the filled part to `in_trade` with attribution (or flags NEEDS AGENT and stays watching when it cannot be attributed), never a silent archive. Every order status is read by one classifier, `order_state` in `lib/broker.py` (resting, partial, filled, gone, unknown): rejected is gone, and an unrecognized status flags NEEDS AGENT instead of being guessed (ADR-0032). A limit setup with no `order_id` yet is retried by the monitor under the plain-limit replacement guards (pairing included, and the same-direction lockout, never against itself), up to 3 attempts. A partial fill is recorded as a live partial position and exit-managed while the remainder rests (exit hit cancels the remainder, then re-reads the position, then cancels the TP/SL, then closes the quantity just read; IBKR partials flag NEEDS AGENT). Creation-time placement refuses a second same-direction limit the same way, with the same reason. On max-wait expiry the order's fill state is checked first (a filled order transitions to `in_trade`, a resting partial flags NEEDS AGENT with the remainder cancelled, and a partial with no resting order flags NEEDS AGENT every run with its exit still evaluated), and only an unfilled live limit order is cancelled on the exchange and expired.

**Line-limit entries.** The checker reports the buffered limit price at the current (forming) bar (`line_limit_price`, offset then rounded nearest quotePrecision) plus raw line value and signed near-miss percent for buffer grading; monitor records smallest near-miss while resting and fill distance from the line. The monitor moves the limit there when a new bar opens, by cancel plus re-place, only when the value changes. A checker error skips the move (or the first placement) but never fill detection: a resting order's status is still read from the exchange. Consecutive checker errors count in `checker_error_streak` (reset by a good checker run), report ERROR, and escalate to NEEDS AGENT at 3. The move runs the line-limit replacement guards: pairing re-verifies the line first, and the TP guard measures the new limit price, not the current price; the old order's state is verified first; no cap check. If the new price is past the target, the setup closes past-target and the old order is cancelled with it. A partially filled order moves at the unfilled remainder only, with the filled quantity accumulated across replaced orders, and a cancel that keeps failing never archives the setup while the old order still rests (NEEDS AGENT, stays watching). A partial left with no resting order (the cancel worked, the re-place was rejected) is not a finished entry: the next run places size minus filled once the venue position matches the recorded fill exactly, and a missing or different position flags NEEDS AGENT with nothing placed. No outcome archives a setup holding a partial (ADR-0032). Bitunix only.

**Exit and close.** A setup's exit is a price level or a line, never both; it fires when a missed bar's close goes beyond the level or the line value at that bar. On a hit the monitor cancels the pending TP/SL orders bound to that position (scoped by `positionId`, never symbol-wide, so the opposite hedge leg keeps its TP/stop), closes at market, and reads the fill from the close order, never from a live price. IBKR attribution is scoped: the setup's own bracket leg ids are read first (a filled leg closes it even when another position keeps the ledger non-zero), the position row is the account's scoped portfolio row for the symbol/contract checked against direction and quantity, and the venue-wide ledger is attributed only by elimination for a sole IBKR setup in trade (breakeven guard); ambiguous attribution blocks the exit close NEEDS AGENT, and a declared bracket leg that cannot be adopted flags `bracket_legs_missing` and blocks closing under the possible orphan; Bitunix closes reconcile from history positions by `positionId` with a 0.5% TP/SL tolerance; a fill at neither level is `closed_exit` when the persisted exit `close_intent` is on file or the checker still reports a complete `exit_hit`, else `closed_other` (TP/SL proximity wins over both); a manual `close_intent` attributes `closed_manual` ahead of TP/SL proximity, proof the close CLI submitted it on the user's word. The run log records each action: trigger/exit evaluation verdicts, entry/close submissions with venue order ids, and history reconcile row counts with reported totals. If the close cannot be determined, the monitor flags NEEDS AGENT, leaves the setup `in_trade`, and retries next run. It never guesses.

**The report (Format 1).** Shape: health line (only when a venue is not ok) / state lines `EXIT:`, `LIVE:`, `WAIT:`, `SKIP:`, `ERROR:` / one Crypto Bar line for the whole run / one block per setup, exits first. EXIT markers are `(W +1.2%)` / `(L -1.0%)` / `(S +0.056%)`: price-based, letter and percentage both from the direction-adjusted price move entry to close (above +0.10% W, below -0.10% L, within the inclusive ±0.10% band S; raw move, never leveraged return; two significant digits; fees/net never decide the letter; no marker when recorded prices are missing or invalid, never a net fallback). The published exit headline carries the same tag. No setup IDs or order IDs in the report. A line trigger renders succinctly (Dec 18, 2026, the user's requested wording): `1d close under uptrend` / `1d close over downtrend`, trend word from the line slope (rising uptrend, falling downtrend, flat `close over/under the line`), computed, never the authored `trigger` text; Anchor pairs render on their own line indented under the Trigger/Exit condition, aligned under the condition text (Dec 18, 2026, the user's scoped format change), and in journal Terms. A waiting line-limit block carries `Entry: {line timeframe} line-limit {uptrend/downtrend}` by line slope (flat/unreadable `line-limit on the line`) above its Limit line, anchors indented under Entry (Dec 19, 2026, 11:21 PM PT); plain-limit and Trigger blocks unchanged, journal Terms same wording with pair, digest Entry and pair above `Line limit:`. Letter + sign: `H-` downtrend on highs, `L+` uptrend on lows, `H+` uptrend on highs, `L-` downtrend on lows; the letter is the stored `anchor_kind` (`high`|`low`, required at creation, editable as display metadata in any status), the sign is the slope, and a legacy line without `anchor_kind` shows the sign only, never a guessed letter. Daily/weekly lines show UTC bar dates with no zone suffix (`2026-12-05 -> 2026-12-17 L+`); intraday lines convert stored UTC through the display-timezone config (`$TPT_HOME/config/display-timezone.json`, `{"timezone": "America/Los_Angeles"}`, beside the leverage defaults; missing is America/Los_Angeles, invalid falls back with a log line) and show dateTHH (dateTHH:MM only when minutes are nonzero) with the derived zone suffix (`2026-12-05T04 -> 2026-12-05T20 H- PST`, PDT in daylight time). Stored `time_utc` is the source of truth; legacy `time_pt` is read-tolerated and never written. Published entry, exit, and digest bodies carry the pair indented under Trigger/Entry/Exit (Dec 20, 2026, 10:35 PM PT), still with no venue, size, or P&L; Discord renders any leading indent as a constant tab of 2 em spaces at send time so the pair indent survives markdown collapsing, matching Telegram; published entry/exit bodies do carry `From: AI` under the headline when `origin` is `ai`. Telegram renders any leading indent in the report as a constant tab of 2 em spaces, regardless of source depth (9-space Trigger indent and 6-space Exit indent both 2 em; owner Dec 18, 2026, 11:17 PM PT, superseding the 3 em constant tab and proportional scaling) so the anchor indent survives HTML collapsing (Dec 18, 2026), and an indented anchor-pair line over 40 characters, indent included, breaks before the arrow with a hanging indent at send time, its continuation also rendering the constant 2 em (intraday pairs hang, daily pairs stay one line, no other long line breaks; owner Dec 18, 2026, 10:26 PM PT); wording is unchanged. the exit line uses the same trend word with its own direction word (Dec 18, 2026, 11:21 PM PT): `close above downtrend` / `close below uptrend` by exit-line slope, flat or unreadable keeping `close above/below the line`, identical in journal Terms, the digest, and the published entry body. A suggested setup (`origin: "ai"`) carries `From: AI` under its block header; user setups show nothing. **The format never changes without the user's word; any proposed change comes as at least three options.** Silence when nothing is watching, nothing is in trade, and nothing is wrong; a down or blind venue still speaks. The daily heartbeat fires at the 20:01 PT run: `Heartbeat: alive, N watching, M in trade`. Routine monitor output (report and heartbeat) goes to Telegram only, verbatim; escalations surface in the Trade Monitor chat in addition.

**Error handling.** On any checker error, unexpected API response, or unknown state, the script stops that setup, leaves its file unchanged, records the error with a NEEDS AGENT marker, and continues with the other setups (the line-limit checker-error path above is the one exception: fill detection still runs and the streak is recorded). A systemic error stops the whole run. The script never guesses and never treats an error as a signal.

---


## 5. Bitunix (crypto futures)

Summary. The full venue detail lives in the README (Venues in depth); the implementation is in `lib/broker.py`, `lib/venue.py`, and `bitunix/check_setup.py`. **Every order on Bitunix is real money; there is no paper mode.**

- **Sizing:** margin in USDT plus a quantity in base coin. $5 margin at 5x is about $25 notional, quantity 0.0004 BTC. Venue minimum for `BTCUSDT` is 0.0001 BTC.
- **Leverage and margin mode are account-level**, set from the setup file, never hardcoded. A setup that declares nothing inherits the global default from `$TPT_HOME/config/bitunix-defaults.json` (5x Cross), per field. Read first, set only what differs, verify by re-read. A set failure or verify mismatch fails the entry closed (nothing placed at unintended leverage); a change is refused while a position is live on the symbol. The default never changes a live position's leverage.
- **Entry is market** for a trigger (no `price` field). **Limit entries** are LIMIT orders at `limit_price`, placed at creation, tif GTC, TP attached via the `tpPrice` fields on the same call (`tpStopType: LAST_PRICE`, stop `slStopType: MARK_PRICE`, Tony's Dec 15, 2026 default: TP fills when the chart touches, stop keeps mark-price wick protection; reconcile treats stale trigger types as drift); margin is reserved at placement. **Line-limit entries** sit at the checker's `line_limit_price` (computed line price rounded nearest to the symbol's venue `quotePrecision`, cached, fail-loud when unreadable; user-stated plain limit/TP/SL prices tick-round favorable-side in the create/edit CLIs, see §9) and move only on a new bar (cancel plus re-place).
- **Fill detection** queries the order status (`get_order_detail`): `NEW_` / `PART_FILLED` means still waiting, `FILLED` means the position is open (fill price from the position's `avgOpenPrice`, matched by symbol plus side plus quantity plus positionId; a row missing any of those never matches), `CANCELED` means `trigger_failed`, no auto-retry. The TP on a pending limit order is verified via `get_pending_orders`, not `get_order_detail`.
- **TP and stop are bound to the position**, not separate orders: attach at entry or after the fact via the TP/SL endpoint (`positionId`), modify with `modify_order` (re-assert both sides, verify by re-reading). There are no OCA groups on Bitunix; the position binding is the OCA equivalent.
- **Exit close:** side is the position's side (a long closes with side BUY plus `tradeSide: CLOSE`), `positionId` required, HEDGE mode.
- **Bar source is spot**, the price charted on TradingView. Perp only when the setup declares `"bar_source": "perp"` (XAGUSDT, which has no spot). Never Yahoo, never a silent fallback.
- **Signing:** a helper runs on hobby-vm, where the secret lives and never leaves (`/opt/bitunix/bitunix.py`, credentials `/opt/bitunix/credentials.json`). Hobby-vm's static IP is `<your-static-ip>` and can optionally be whitelisted.

---


## 6. IBKR (index futures)

Summary. The full venue detail lives in the README (Venues in depth); the implementation is in `lib/broker.py`, `lib/venue.py`, and `ibkr/check_setup.py`. **Paper first. No live IBKR order until the paper flow is proven.** Currently paused (the ignore-ibkr flag is set); the Bitunix side runs normally while it is set.

- **Sizing is point-based:** target in points, size in contracts. Defaults: 1 /MES contract, 48h max wait. No stop-loss by default unless the user asks for one on that trade.
- **Gateway:** Client Portal Gateway on hobby-vm, operated via `localhost:5000` directly. The Tailscale Serve URL (`https://<your-tailnet-host>:8443`) returns empty replies from the Muse VM even though the gateway is fine. Orders go through the `{"orders": [...]}` wrapper; reply challenges are confirmed via `/iserver/reply/{replyId}`.
- **SSH config is ephemeral on the Muse VM:** `ssh hobby-vm` reads `/root/.ssh/config`, which VM replacements wipe. The persistent copy is `~/.ssh/config`; restore it with `cp ~/.ssh/config /root/.ssh/config` and retry. A guard cron (`ssh-config-guard`, hourly) also restores it.
- **Bracket entry (unproven live, paused/paper):** entry plus TP and stop as one POST, children linked by `parentId` to the entry's `cOID`; IBKR links them into an OCA group automatically. A limit entry uses the same bracket with the entry as LMT, tif GTC. Record the entry order ID in `order_id`, the TP order ID in `tp_order_id`, and the stop order ID in `stop_order_id` (each leg id only when that leg was placed).
- **OCA after entry (unproven live):** cancel the existing exit order(s), re-place TP and stop together in one POST with `isSingleGroup: true` on each. Never use `ocaGroup`/`ocaType` fields; they are ignored on this build. Standalone TP/SL fallbacks exist for trades entered without a bracket; prefer the OCA group whenever both exits are present.
- **Session:** about 5-6 minutes of inactivity; the tickle keep-alive POSTs `/v1/api/tickle` every 60s and prevents expiry but does not revive an expired session. Re-auth is required after midnight, daily, from a desktop browser. One session per username.
- **Monitoring:** attribution is scoped by bracket leg order ids and the account's portfolio position row for the symbol/contract; the ledger is an account total, attributed only by elimination when this is the sole IBKR setup in trade, with the breakeven guard (a position exactly at its fill also reads 0.0, so flat is only concluded when an exit order filled or the orders are gone). Multiple IBKR setups in trade with no scoped row: ledger P&L is unattributable and an exit close blocks NEEDS AGENT.
- **Checker:** `ibkr/check_setup.py` prints trigger / past_target / no_trigger plus exit_price / exit_hit, direction-aware. It counts actual bars from gateway history, not timestamp hours; 4h bars are aggregated from 1h bars on the ET session grid; the 1d close is the settlement (MES 4:00 PM ET), not the 5:00 PM ET session close. The 1d line rule is enforced in code (a 1d trigger needs a line on 4h or higher). The checker emits a `market_close_trigger` flag when a trigger fires on the session-end bar. The settlement exception is gated off (`SETTLEMENT_EXCEPTION_ACTIVE = False`): the Nov 30, 2026 test proved the forming daily bar tracks live last, not the settlement, so 1d futures triggers stay manual-entry.

---


## Instrument abstraction (Dec 10)

The market facts both checkers and the monitor need live in one shared module, `lib/instrument.py` (stdlib only). Each checker (run as a subprocess) and the monitor add that `lib/` dir to `sys.path`, derived from their own file location, and `import instrument`. It is always the repo's own `lib/`; no copy outside the repo is ever looked up. `instrument_for(setup)` dispatches on `instrument_class` (inferred from `venue` only for legacy files without one; a venue+class mismatch refuses, and `us_equity`/`us_option` refuse explicitly whatever the symbol, never falling through to the CME grid) plus `symbol` / `bar_source`, to an Instrument, which owns: the bar grid (`current_bar_open`, `bar_close`, stable within a bar so the line-limit moves only on a new bar), the day close (`day_close`), the session (`is_in_session`), bar fetching and last price, symbol resolution, tick size, the supported close-trigger timeframes (the ADR-0005 enforcement point in load validation and placement guards), capability flags (`hedge_mode`, `bracket_legs`, `trigger_timeframes`), units, venue/grid labels, and the instrument's checker path (checker dispatch follows the instrument, not the venue string).

- **CryptoInstrument** (`bitunix`): 24/7 UTC grid, 1d closes 00:00 UTC, 1w Monday 00:00 UTC; bars from spot or perp per `bar_source`; symbol direct (`BITUNIX:{symbol}`, `.P` for perp); units USDT; close triggers 30m/1h/4h/1d/1w.
- **CMEInstrument** (`ibkr`, MES): ET session grid anchored to 18:00 ET (4h aggregated from 1h); the 1d close is the settlement (MES 16:00 ET); 1w not built; symbol resolves via the one `resolve_front_month` (first maturity today or later; multiplier from contract data or refuse, never a silent default; the Broker delegates to it) to (conid, multiplier); units paper; close triggers 30m/1h only (ADR-0005, enforced at load and in the placement guards; exit timeframes unrestricted, 1d exit evaluates).
- Stocks and other IBKR symbols are not built: `instrument_for` refuses `us_equity`/`us_option` explicitly (any symbol, including MES declared as equity) and raises a clear error for an IBKR symbol that is not a listed CME future. Bracket-leg hazard guards in placement refuse move/expire/partial-close on bracket setups before cancelling anything.

The shared `Line` class is the one ray-math path for both checkers; the instrument's grid decides how line bars are counted (crypto by timestamp, CME by bars that printed). Execution (signing, orders, positions, TP/SL, account state) is NOT part of the instrument: it belongs to the Broker (below). A future pipeline of sequential entry conditions (e.g. a close over a trend, then a line limit on the same line) builds on this module as sequential stages; the entry types stay distinct.

## Broker abstraction (Dec 10)

Execution lives in `lib/broker.py` (stdlib only), the counterpart to the Instrument: a setup resolves to an Instrument (bars) AND a Broker (execution). Only the monitor uses it; the checkers never place orders. `broker_for(setup)` returns the venue's Broker, and the monitor's `RunContext` carries one per venue (`ctx.broker_for(setup)`); the entry/exit flows call the Broker, never a venue wrapper. The Broker owns: `place_market`, `place_limit` (price is required, no default), `cancel_order` (verified by re-reading the order), `cancel_tpsl`, `close_market`, `positions` / `find_position_for_entry` (side + qty, never `positions[0]`), `order_detail`, `read_close_fill` (the exchange fill, never the spot close), `ensure_account` (called before every new-position placement: trigger, plain limit, line limit, and a line-limit move), and `account_id`. Dry-run placement and cancel return before any exchange call. `Position` is the unified position (symbol, venue, side, qty, entry price, current price, unrealized, leverage, margin mode, position id) and is also the venue's raw row. The raw transports (the Bitunix signer and the IBKR gateway calls over SSH to hobby-vm) live in `lib/venue.py` as a per-run `VenueClient`; the `RunContext` hands its client's transports to each Broker, and the testing mocks (`--mock-checker` / `--mock-venue`) are per run on the `RunContext`, not module globals (Dec 10).

- **BitunixBroker**: signer over SSH to hobby-vm, HEDGE mode, closes bind to `positionId`, TP/SL via `tpPrice`/`slPrice` on the entry order, account state = leverage/margin mode (setup-level wins per field, else the global 5x Cross default), close fill from history positions (`closePrice` + `realizedPNL`).
- **IBKRBroker**: gateway over SSH to hobby-vm, bracket orders (TP/stop as parentId children), paper account (`ensure_account` enforces paper fail-closed: a non-paper resolved account refuses NEEDS AGENT, and health blocks the venue loudly; no leverage enforcement), scoped position/leg attribution (never the venue-wide ledger as a position), bracket leg adoption by unique parent/type/side/price/quantity/conid match or `bracket_legs_missing` flag, close fill from the close order's `average_price` (3 attempts). While IBKR is paused it refuses to place orders and never clears the ignore-ibkr flag.

The entry types stay distinct (limits snipe at their price; market entries get in on a close). The future Entry abstraction will place orders through the Broker as sequential pipeline stages; the Broker does not assume a setup has exactly one entry mechanism.

## Entry abstraction (Dec 10)

Entry logic lives in `lib/entry.py` (stdlib only), the third abstraction after the Instrument (bars) and the Broker (execution). Only the monitor uses it. `entry_for(setup)` resolves a setup through `entry_type(setup)` (the single-entry validation stays there) to one strategy behind one interface, `watch` / `place` / `adjust` / `detect_fill`, and `process_setup` routes every watching/trigger_retry setup to `entry_for(setup).watch(ctx, setup, checker_out)`. Close triggers still run the checker in `process_setup` first; limits do not (the line limit runs it inside its Entry). The max-wait expiry cancel stays in `process_setup`. The strategies place, cancel and read through the Broker and use the shared helpers (`run_entry_guards`, `record_placement_failure`, `detect_limit_fill`), so the guards, the account-state check before every placement and before a line-limit move, and fill matching by side + qty are unchanged.

- **TriggerEntry** (`line`, `price`): a MARKET order on a close (get in quickly). A limit entry reaching it stops loudly (SetupError).
- **PlainLimitEntry** (`limit`): a limit at the fixed `limit_price`; never moves.
- **LineLimitEntry** (`line_limit`): a limit at the line's value at the current bar, cancel+replace only when the value changes (compared magnitude-aware: 4 decimals at or above $0.01, more below it), which happens only on a new bar; a failed re-place counts toward the 3 attempts.

`do_entry`, `process_limit_watching` and `process_line_limit_watching` are deleted; Entry places through Placement (below). A future pipeline is a sequence of Entry stages; it is not built (no new fields, single-entry rule unchanged).

## Monitor components (Dec 10)

The monitor is split into components (design: `docs/prompts/design-monitor-split-workflows.md`). The rule: the monitor decides, the components execute. `execution/monitor.py` keeps only the run loop and the per-setup dispatch (`RunContext`, `run`, `main`, `discover_setups`, `process_setup`). Everything else lives in `lib/` (stdlib only):
- `setup.py` (Store): load, save and archive (`completed/` plus images), the schema helpers (`entry_type`, `direction_of`, `stop_of`, `max_wait_expired`), the watermarks, and `SetupError`.
- `checker.py` (Checker runner): the checker subprocess, the per-run cache, and the checker mock.
- `health.py` (Health): the venue status, the run-start connectivity check, and the Bitunix defaults.
- `placement.py` (Placement): the guarded single-order execution, meaning the entry guards, the account state, the Broker call, recording the order, failure counting (3 strikes to `trigger_failed`), and fill detection.
- `exit.py` (Exit): the exit conditions (price or line exit, IBKR TP/SL legs).
- `position.py` (Position): the in-trade lifecycle (calls Exit, then close, close reconciliation, max-wait expiry).
- `report.py` (Reporter): the Format 1 report, the Bar line, and the heartbeat. Its output is byte-identical to before the split, pinned by `tests/test_report_goldens.py`.

Entry (`lib/entry.py`) keeps the strategy (which price, when to place or move) and places through Placement; it never calls the Broker directly. The behavior rules are unchanged; the full spec lives in this README. The only behavior change is that a limit or line-limit order now goes in at creation.

Creation: the creation flow runs `python3 execution/create_setup.py -` with the setup intent as JSON on stdin (or an intent file path). It validates all-or-nothing (runtime and unknown fields refused, every bad field named, nothing written on refusal), duplicate-checks both venue dirs and `completed/`, stamps `created`/`status`, writes the file atomically, and for a plain-limit or line-limit setup places the order through `execution/place.py` under the same run lock (same guards and account state as the monitor, so the 5x Cross default applies; a plain limit at `limit_price`, a line limit at the checker's `line_limit_price`). It prints one JSON result: `result` is `created`, `would_create` (dry-run), `refused`, or `error`, with `errors`, `path`, `price_adjustments` (stated -> placed tick rounding, §9), the nested `placement` result, and `setup_mirror` (refresh the Chart mirror same turn after a saved creation, §4). Exit 0 created/placed or dry-run valid, 1 refused before writing or created-but-not-placed, 2 error. Trigger and market entries are created watching and place in the monitor. `--dry-run` writes and places nothing and does not simulate placement guards. `--no-place` creates a limit setup watching for the monitor to place.

## 7. Safety invariants

1. **The setup file is the authorization.** the user defined the trigger, size, price rule, target and exit; the watch executes exactly that, conditional on the trigger. Do not invent trades he did not define, and do not widen a setup's terms.
2. **Never place a second order for a setup without the user's word.** Retries under §4 are not second orders — they are re-attempts after a *failed* placement, gated by the idempotency check. If an order or position already exists, do not place.
3. **On any placement failure, check pending orders before doing anything else.**
4. **Report every placed order** (orderId, price, qty, TP) in the monitor report to Telegram. Report every failure with the error, escalate it in the Trade Monitor chat, and **stop rather than guessing.**
5. **IBKR paper until proven**, enforced fail-closed in the broker account check and health.
6. **Max 10 concurrent positions per venue** (Bitunix 10, IBKR 10; raised from 5 Nov 26, the user's word), resting entry orders included. Enforced in the entry flow (see README, How the monitor works).
7. **No daily loss limit and no automatic kill switch** (the user's decision Nov 24). The kill switch is manual only — see §8.
8. **Blind timeframe + no stop = uncapped downside (Nov 25, accepted).** If a position is open with no exchange-side stop and its timeframe goes blind (bar feed unreachable or stale), the close-based exit cannot fire and there is no loss limit on that position. The user accepted this risk Nov 25 while the strategy is being built out; revisit with the kill switch (§8). Deferred, same as the kill switch.
9. **Blindness is loud.** A timeframe whose bar feed is unreachable or stale evaluates no bars (order lifecycle still runs) and is reported on every run it stays blind, with the duration. Never silently skip a blind timeframe; fresh timeframes on the same venue still process.

---

## 8. Kill switch

Manual only, triggered by the user's words in chat. It closes positions at market, as fast as the venue allows.

| the user says | Meaning |
|---|---|
| `close all` | Close every open position on **both** venues |
| `close ibkr` | Close every open position on **IBKR** only |
| `close bitunix` | Close every open position on **Bitunix** only |

- The kill switch fires only on his word. There is no loss-based trigger for it (§7 invariant 7).
- After a kill-switch close, the monitor reconciles each closed setup from history on its next run: the position is gone, so it reports the close price and realized P&L and sets `closed_other`.
- Implementation status (Nov 24): the close-all execution path is not yet built. The semantics above are the spec the build follows.
- Closing ONE named setup on his word ("close out BTC") is built (Dec 20, 2026): run `python3 execution/close.py $TPT_HOME/setups/bitunix/<setup>.json --reason "<his words>"` from the Trade Assistant chat. It locks, validates the exact position and scoped TP/SL, cancels scoped legs, closes the exact quantity, verifies, records `closed_manual`, archives, and queues the published exit. Never hand-drive broker calls for a manual close, never edit the exit to force one. A `pending_reconciliation` result means the intent is on file: re-run the CLI later or let the monitor reconcile; never re-close blind. Bitunix only in v1; IBKR and watching partials refuse loudly. After a successful close, refresh the Chart mirror same turn and verify the hash (§4 setup mirror refresh).

---

## 9. Setup creation flow

### The trade-placement guardrail

**Trades are placed only from the Trade Assistant chat.** The Trader agent (in the Trade Assistant chat) and the monitor place orders. No other chat places a trade, ever.

**The Trade Builder chat never places a trade.** The Trade Builder chat builds and verifies the trading system (checkers, skill, monitor). It does not create setups, does not place orders, and does not attach TPs or stops. If the user asks for a trade in the Trade Builder chat (or any chat other than the Trade Assistant chat), the agent there does NOT place it. It replies with a one-liner telling him to copy-paste it into the Trade Assistant chat himself (e.g. "Trades go through the Trade Assistant chat — can you copy-paste that there?") and does nothing else. It does not ask for the trade details, does not create a setup file, does not place an order, and does not forward the request to the Trade Assistant chat. He deletes his own mistakes; leave them alone.

**The Trade Monitor chat never places a trade either.** It surfaces monitor escalations only (routine output goes to Telegram), and nothing else happens there. If a trade request arrives in the Trade Monitor chat, that chat's agent gives the same one-liner redirect (copy-paste it into the Trade Assistant chat himself) and takes no other action. Do not auto-forward trade requests between chats.

**The Trade Assistant chat is the only place a setup is created or a trade is placed.** A setup file is created only by the Trader agent (in the Trade Assistant chat) on the user's word there, or by the monitor (which only acts on setup files that already exist). No other agent creates a setup file. The monitor's own execution of an existing setup's pre-authorized entry or close is unchanged and is not a new trade.

**Why:** the user works across many chats and has said he loses track of which chat he is in. On Nov 25, the user gave a trade instruction in the Trade Builder chat instead of the Trade Assistant chat, and the build agent placed the BTC long (Bitunix, real money, 0.0004 BTC at 60130.6). The user later said "i accidentally had trade builder make the trade, sorry." The trade is live and tracked properly, so no harm was done, but the guardrail is a single, memorable rule (trades live in the Trade Assistant chat) that makes this hard to repeat and protects against a real-money order being placed from the wrong context.

### The flow

1. **the user states the idea.** He gives the direction, the symbol, and the entry type in his own words. Examples: "long MES on a 4h downtrend break, exit 4h close below 7168" (line trigger); "long BTC now, TP 60600" (market); "buy BTC at 59500 if it pulls back, TP 60600" (limit); "long MES on a 1h close above 7200" (close-based price).

**Above-1h guardrail (Nov 27): stop him from constructing it.** Before asking for the missing pieces, check the venue and the trigger timeframe. A trigger timeframe above `1H` (`4H`, `1D`, `1W`) is allowed only on Bitunix. If the setup is for IBKR futures or stocks and the trigger timeframe is above `1H`, refuse to construct it: say plainly that above-1h close triggers are Bitunix-only for now because the 4h+ bar alignment for futures and stocks is unsolved (CME session grid vs the equities grid, and the 23/5 equities hours), and offer the `1H` or `30m` version instead. Do not create the setup file, do not ask for the other pieces, and do not place anything. This applies to the trigger timeframe (`timeframe`) only; a `line_timeframe` above `1H` is fine as long as the trigger itself is `1H` or `30m`.

2. **The Trader agent asks for the missing pieces, in ONE message, batched.** The exact questions depend on the entry type (see the table below). The category (thesis or reps) is part of the batch for every entry type. Never default it silently; if the user doesn't state it, ask. Never ask for: `max_wait` (defaults from `timeframe`: 1W → 2 months, 1D → 2 weeks, 4H/1H/30m → 2 days; an explicit `max_wait` only if the user volunteers one), `chart_feed` (read from the screenshot's symbol header), or a stop (default none; confirm only if he wants one — a single "stop or none?" is part of the batch, defaulting to none if he doesn't answer it).
3. **the user answers (and, for a line entry, sends a screenshot).** For a line trigger or a line exit, he sends a TradingView screenshot with the Ray Coordinates dialog open (it gives both anchors exactly and the `chart_feed` from the top-left symbol header). For a price entry, a limit entry, or a market entry, no screenshot is needed (there is no line); the price level comes from his message.
4. **The Trader agent creates the setup through the create CLI.** Never write the setup file directly. Build the intent JSON from the templates below (terms only: no `status`, `created`, order ids, watermarks, or any runtime field; the CLI stamps `created`/`status` and refuses runtime or unknown fields), then run from the repo root:
   `python3 execution/create_setup.py - <<'JSON' ... JSON`
   (or pass an intent file path instead of `-`). For a line setup, `anchor_check` records `ok` only after both anchors are verified against the chart feed; the pairing guard re-verifies at placement/entry regardless. The CLI validates all-or-nothing, duplicate-checks, writes atomically, and places a limit/line-limit order at creation through `place.py`, all under the run lock. Read the one JSON result and confirm back in the friendly setup-list format (§1), stating the category and the outcome, with placed prices (any `price_adjustments` stated -> placed move named explicitly):
   - `created` with placement `placed` (exit 0): the order is in; report the price and order id from `placement`.
   - `created` with placement `not_placed`/`refused` (exit 1): the setup exists and stays `watching`; report the placement reason; the monitor retries on its next run.
   - `created`, placement `not_applicable` (exit 0): trigger/market entry watching; the monitor places it when it fires / on its first evaluating run.
   - `refused` (exit 1): nothing was written; report every field in `errors`, fix the intent with the user, and rerun. Never work around a refusal by writing the file.
   - `error` (exit 2): report the reason; if `saved` is true the setup exists and the monitor handles placement, otherwise nothing was written.
   `--dry-run` validates and duplicate-checks without writing or placing (placement guards are not simulated); use it to check an intent before the user's final word, never as a substitute for creating. `--no-place` creates a limit setup watching for the monitor to place; use it only when the user asks to defer placement.
5. **The setup is live.** For a line trigger or a price entry, the monitor watches for the trigger close. For a limit entry, the order went in at creation (step 4) and the monitor watches for the fill. For a market entry, the monitor places it on its first evaluating run (same guards as a trigger) and the setup goes `in_trade`; if the monitor is blind or down at creation, it places on the next evaluating run unless max_wait expires first.

**Stated-price tick rounding (Dec 20, 2026, Tony's decision, superseding "user-stated prices are exact levels and are not rounded").** A user-stated plain limit, TP, or SL price that sits off the venue tick grid rounds to the grid on the favorable side, at most one tick, never worse across the stated level: buy-side prices floor, sell-side prices ceil (plain limit long floor / short ceil; TP long ceil / short floor; SL long ceil / short floor). Example: the Dec 19, 2026 BTC long TP stated 47442.56 at tick 0.1 (quotePrecision 1) places and stores 47442.6. Normalization runs inside the create and edit CLIs, so the stored setup always equals the placed price and reconcile never drifts; both CLIs report every move in `price_adjustments` plus a stated -> placed note, and the confirmation to Tony shows the placed price (name the stated price too when it moved). A move over one tick, an unreadable Bitunix quotePrecision, or an IBKR symbol with no known tick (MES 0.25 is known) refuses loudly and asks Tony; never guess a tick and never round by hand in chat instead of letting the CLI do it. Computed line-limit prices are unchanged (nearest quotePrecision in the checker, PR #52), and close-based levels (`trigger_price`, `exit.price`, line anchors) are not order prices and are never tick-rounded. A legacy off-tick file is not rounded at placement (that would drift file against venue); editing the level through the edit CLI normalizes it and moves the resting order.

**Editing a live setup (Dec 11).** Never edit a live setup file directly. Run the edit CLI from the repo root:
`python3 execution/edit_setup.py <full path to the setup file> --set target=43250`
`--set <dotted.path>=<json-value>` is repeatable (`--set exit.price=50900` and `--set exit={"price":50900,"timeframe":"1d"}` both work); `--unset <field>` removes a field (e.g. `--unset stop`). It takes the monitor run lock, validates, executes, and prints one JSON result with the changes old to new; report that result to the user. Exit 0 edited, 1 refused (nothing applied, reason says why), 2 error (a `pending_op` may be recorded for the monitor to converge; say so). What the CLI enforces, so do not work around a refusal: monitor-owned fields (status, order ids, watermarks, entry/close records, `pending_op`, `placement_intent`, `placement_seq`, `close_intent`) and identity fields (id, symbol, venue, direction, timeframe, entry type) are never editable; changing the entry type is a new setup. Target/stop edits move the resting orders, not just the file: in trade on Bitunix the TP/SL is moved on the venue and verified before success is reported (live-verified Dec 13, 2026; a TP-only edit re-places the pair, so the stop returns at the same price under a new order id, which is expected, not a second stop); while an entry order rests, the monitor re-places it with the new TP/SL next run; a `limit_price` edit on a resting plain limit means "move my limit" and the monitor moves the order next run. IBKR target/stop and `limit_price` edits with a resting order or open position are refused (paused, paper, unproven). Wrong-side target/stop is refused; in trade a stop edit validates against the current mark price, not entry, so a profit-locking stop between price and entry is accepted, and an underivable mark price (Bitunix rows carry no mark-price field; mark is derived from unrealizedPNL, avgOpenPrice, qty, and side) refuses rather than falling back to entry; size/leverage/margin lock once any part has filled; the CLI only edits files under `$TPT_HOME/setups/<venue>/` (`completed/` for decoration), never a backup copy. Exit and trigger edits apply only to bars closing after the change (the CLI seeds the watermark at edit time). Line/anchor edits keep the slope honest: on Bitunix `log_slope_per_bar` is recomputed from the anchors (a supplied slope that disagrees is refused); on IBKR an anchor edit must carry the recomputed slope in the same invocation. The pairing guard re-verifies anchors at every placement, re-place, and move. `--dry-run` previews exactly the branch apply would take, and refuses to preview when an existing `pending_op` would be repaired first (the repair may change the setup). Creation goes through the create CLI (step 4); completed-setup decoration goes through this CLI too (review by `--set`, images by the `--image` flags below), never a direct write.

After a saved edit, refresh the Chart mirror same turn and verify the hash (§4 setup mirror refresh); a dry-run or refused edit refreshes nothing.

**Thesis-exit guard (Dec 3, the actual fix for the BTC mistake).** Before running the create CLI, when the category is thesis, sanity-check the exit against the structural levels the user has named for this trade (an FVG top, the open of a large-bodied bar, a wick-rejection cluster). The guard checks against levels he names; it never invents a level from a formula. A thesis exit is too tight when it fires before price reaches the invalidation level: for a long the exit fires on a close below the level, so an exit above the invalidation is tighter; for a short the exit fires on a close above the level, so an exit below the invalidation is tighter. If the exit sits inside the chop zone well below (short) or above (long) the invalidation level (e.g. a 59,500 exit when the FVG top is 61,984), flag it to the user before creating the setup: "this exit is tighter than the thesis invalidation at X, want the wider one?" One question, then proceed on his word. For a reps trade there is no guard: the tight exit is the point.

**Images attached to a trade (Dec 3).** A trade can carry chart screenshots in the setup's `images` list (see §1), each entry `file` (filename only), `role` (`creation` | `entry` | `close` | `review`), `label` (the user's words, never invented; ask if he sent none), and `added_at`. When the user posts a picture for a setup, capture it at creation through the create CLI flags, never by direct-writing it next to the setup: repeat `--image <source-path>` with a matching `--image-label "<the user's words>"` per image (order pairs them; role is `creation`). The CLI copies the bytes itself as `<setup-id>-creation-<short-label>.<ext>`, validates source/extension/size/label before any write, refuses overwrites, and fails all-or-nothing with creation. An `images` field in intent JSON still refuses: the file never records a screenshot the CLI did not copy. Entry/close/review images (and a late creation image) attach to an existing setup through the edit CLI: repeat `--image <source-path>` with a matching `--image-label "<the user's words>"` and `--image-role creation|entry|close|review` per image (order pairs them; all three counts must match; multiple images in one invocation). Attach is allowed in any status, waiting, in_trade, or terminal, because it is documentation, never trading terms; a completed setup's image lands in `completed/` beside its file. The same shared ingest validates and copies as `<setup-id>-<role>-<short-label>.<ext>`, refuses overwrites and duplicates by name, recorded entry, and content hash (identical bytes under a new label refuse; never double-records), and is all-or-nothing with any field edits in the same invocation: a bad image blocks the edit and any venue action, and a venue or save failure removes the copies and appends no entries. `--set`/`--unset images` refuses; image removal is not built, so do not work around it by writing the file. `--dry-run` validates and previews the copies, copying nothing. When the monitor archives a setup to `completed/`, it moves the listed images with it. Images never render in the monitor report (Dec 3, 21:51 PT: the periodic monitoring message format never changes without his word).

**What to ask, by entry type (one batched message each):**

| Entry type | Ask (batched, one message) | Do NOT ask |
|---|---|---|
| Market | Symbol, direction, size, target (or confirm no TP), exit (price or line, or confirm none), stop or none (default none), category (thesis or reps) | max_wait (default from timeframe), chart_feed (null), line (none) |
| Limit | Symbol, direction, limit price, size, target (or confirm no TP), exit (price or line, or confirm none), stop or none (default none), category (thesis or reps) | max_wait (default), chart_feed (null), line (none) |
| Line trigger | Symbol, direction, a screenshot with the Ray Coordinates dialog open (gives both anchors AND chart_feed), target, size, exit (price or line, or confirm none), stop or none (default none), category (thesis or reps) | max_wait (default), chart_feed (from screenshot), anchor prices (from screenshot) |
| Close-based price | Symbol, direction, trigger price, trigger timeframe, target, size, exit (price or line, or confirm none), stop or none (default none), category (thesis or reps) | max_wait (default), chart_feed (optional, recorded if provided), line (none) |
| Line limit | Symbol, direction, a screenshot with the Ray Coordinates dialog open (gives both anchors AND chart_feed), target, size, exit (price or line, or confirm none), stop or none (default none), category (thesis or reps) | max_wait (default), chart_feed (from screenshot), anchor prices (from screenshot) |

**Friction reducers:**
- **One batched ask, not a drip.** The agent collects everything it needs in a single message. The user answers once. No follow-up questions unless his answer is ambiguous or contradictory.
- **Defaults do the work.** `max_wait` from the timeframe, stop none, `chart_feed` from the screenshot (line setups) or null (market/limit) or optional (price entry). The agent never asks for a defaulted field.
- **A setup template.** The templates below match the skill §1 schema exactly, so the agent builds the create-CLI intent in one pass, and the user can see exactly what fields a setup carries.
- **Confirmation in the friendly format.** After creating the setup, the agent confirms with the §1 friendly setup-list format (one block, title first, one fact per line), so the user can verify it at a glance. If the anchor check fails or a field is ambiguous, the agent says so in the same confirmation message and does not arm the setup.
- **A line exit uses the same screenshot.** When the exit is a line (not a price), the same screenshot (or a second one) supplies the exit line's anchors; the agent asks for it in the same batched message, not as a separate round.

**Setup template.** The base template below carries the intent fields every setup has; the per-entry-type note names only the fields that differ. Together they match the skill §1 schema exactly. This is create-CLI intent, not the file: `created`, `status`, and every runtime field are stamped/written by the system and must not be included (the CLI refuses them).

```json
// Base intent template — every setup carries these fields
{
  "id": "<symbol>-<direction>-<yyyymmdd>",
  "symbol": "MES",
  "venue": "ibkr",
  "instrument_class": "cme_futures",
  "chart_symbol": "MES",
  "chart_feed": null,
  "anchor_check": "not_applicable",
  "timeframe": "1h",
  "direction": "long",
  "category": "thesis",
  "target": 7300,
  "max_wait": "2 days",
  "size": 1,
  "stop": "none",
  "exit": {"price": 7168, "timeframe": "30m"}
}
```

**Per-entry-type fields** (added to the base template; at most one entry field per setup):
- **Market:** no entry field. `chart_feed` is null, `anchor_check` is `not_applicable`.
- **Limit:** add `limit_price` (number, the limit price). `chart_feed` is null, `anchor_check` is `not_applicable`.
- **Line trigger:** add `line` (`kind`, `scale` always `log`, `anchor1`/`anchor2` as `time_utc`+price, `log_slope_per_bar`, `anchor_kind` `high`/`low` for the extreme the anchors sit on); add `line_timeframe` only when the line is on a different timeframe than the trigger (otherwise it defaults to `timeframe`). `chart_feed` is the feed from the screenshot (e.g. `CME_MINI:MES1!`), `anchor_check` is `ok`.
- **Close-based price:** add `trigger_price` (number, the close level). `chart_feed` is optional (recorded when the user provides it, null otherwise), `anchor_check` is `not_applicable`.
- **Line limit:** add `line_limit` (same shape as `line`: `kind`, `scale` always `log`, `anchor1`/`anchor2` as `time_utc`+price, `log_slope_per_bar`, `anchor_kind`); add `line_timeframe` only when the line is on a different timeframe than `timeframe` (otherwise it defaults to `timeframe`). `chart_feed` is the feed from the screenshot, `anchor_check` is `ok`. The monitor writes the runtime `line_limit_price` (the current limit price) as it places and moves the order.

When the exit is a line, `chart_feed` is the feed from the screenshot and `anchor_check` is `ok` whatever the entry type; the null/`not_applicable` values above are for setups with no line anywhere.

**Optional fields** (in the §1 schema, omitted from the template unless the user provides them): `trigger` (a human-readable candle-close condition, e.g. `"1d close under uptrend"`), `note` (why the setup exists), and `origin` (`"ai"` only for a suggested trade being tried; omitted means user, never stamp it on the user's own setups). `review` is closed setups only and is never creation intent.

**One full worked example** (close-based price entry, the newest entry type):

```json
{
  "id": "mes-long-20261125",
  "symbol": "MES",
  "venue": "ibkr",
  "instrument_class": "cme_futures",
  "chart_symbol": "MES",
  "chart_feed": "CME_MINI:MES1!",
  "anchor_check": "not_applicable",
  "timeframe": "1h",
  "direction": "long",
  "category": "thesis",
  "trigger_price": 7200,
  "target": 7250,
  "max_wait": "2 days",
  "size": 1,
  "stop": "none",
  "exit": {"price": 7168, "timeframe": "30m"}
}
```

---

## Appendix: verification log

Verification log: see `docs/trading-skill-reference.md`.

## Appendix: open questions

Open questions: see `docs/trading-skill-reference.md`.
