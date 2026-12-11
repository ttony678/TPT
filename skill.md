---
name: trading
description: Watches the user's per-setup trade plans and executes them. Crypto via Bitunix, everything else via IBKR. Never imposes a strategy.
---

# Trading

## Purpose and scope

The user trades per-setup plans, not algorithmically. Targets and terms are his, per setup. This skill watches the plan he defined and executes it. It never invents a trade, never adds a condition he did not write, and never overrides a field in a setup file.

| | |
|---|---|
| In scope | Crypto futures (Bitunix), index futures (IBKR) |
| Out of scope | Stocks (dollar-sized, not built), options (dollar-sized with strikes/expiry, not built) |
| Trade Assistant chat | `5238b4ce-e5ba-480f-8999-9b2a759476fc` — setups, decorations, analysis |
| Trade Monitor chat | `8bfa458d-c083-482d-b5cf-1891b8c5900d` — all monitor reporting goes here |
| Main chat | Routing and one-line status only |

**Trigger:** the user hands off a chart (TradingView screenshot plus the Ray Coordinates dialog works well), asks about a setup, or a watch fires.

---

## How to read this skill

Navigation aid only; no new rules here. Read the section that applies to what you are doing.

| Section | What it is for |
|---|---|
| §1 The setup | The setup schema, entry-type dispatch, line rules, and the friendly setup-list format. Read when creating or reading a setup. |
| §2 Evaluation rules | How triggers and exits are evaluated (closes only, coincident closes, past-target, placement guard). Read when evaluating a setup. |
| §3 State machine | The setup lifecycle (watching, in_trade, closed_*). Read when a setup changes status. |
| §4 Monitor loop | The run order, entry/exit flows, retry, limit-entry flow, and the report format (Format 1) plus heartbeat. Read on every run. |
| §5 Bitunix (crypto futures) | How the Bitunix venue works (signer, orders, TP/stop, exits). Read when acting on a crypto setup. |
| §6 IBKR (index futures) | How the IBKR venue works (gateway, brackets, OCA, ledger). Read when acting on a futures setup. |
| §7 Safety invariants | The rules that never bend (setup file is the authorization, no second order without the user's word, 10-per-venue cap). Read before placing anything. |
| §8 Kill switch | The manual close-all commands. Read only when the user says close all / close ibkr / close bitunix. |
| §9 Setup creation flow | The trade-placement guardrail and the batched setup-creation flow. Read only when creating a setup. |
| Reference file | History (verification log, open questions): `~/workspace/docs/trading-skill-reference.md`. Read when you need what was verified or what is still pending. |

---

## 1. The setup

One JSON file per setup, in `~/workspace/bitunix/setups/` (crypto) or the IBKR equivalent once that path exists. **Setup files are the source of truth.**

| Field | Notes |
|---|---|
| `id` | Filename stem; monitor iterates alphabetically by this |
| `images` | List of chart screenshots attached to the trade. Each entry is `{"file": "<setup-id>-<role>-<short-label>.<ext>", "role": "creation"\|"entry"\|"close"\|"review", "label": the user's words for what the image shows, "added_at": full ISO-8601 timestamp}`. The image file sits next to the setup file; when the monitor archives the setup to `completed/`, it moves the listed images with it. Missing field is fine (old files carry no images). Images never render in the monitor report (Dec 3, 21:51 PT: the periodic monitoring message format never changes without his word). |
| `symbol` | Exec symbol, e.g. `BTCUSDT`, `MES` |
| `venue` | `bitunix` \| `ibkr` |
| `instrument_class` | Picks the bar grid: `crypto` \| `cme_futures` \| `us_equity` \| `us_option`. Required. |
| `chart_symbol` | Where lines, trigger, target and exit live. Same string as `symbol` for futures and stocks; for crypto it is the spot symbol (`BTCUSDT` on Bitunix spot) while `symbol` is the perp. |
| `chart_feed` | **Required.** The exact TradingView feed string, e.g. `BITUNIX:BTCUSDT`, `CME_MINI:MES1!`. The arming check compares it to the bar source and **refuses to arm on a mismatch**. Unknown `chart_feed` means the setup cannot arm; redraw or retire. Never guess a `chart_feed`. |
| `bar_source` | `"spot"` (default) or `"perp"`. The bar source for trigger and exit evaluation. Spot is the rule (Nov 25); perp only for a setup that declares it with the user's approval (XAGUSDT, Dec 2: Bitunix spot has no XAGUSDT, so the setup evaluates on the perp closes from the fapi host, the chart the user watches, TradingView `XAGUSDT.P`, chart feed `BITUNIX:XAGUSDT.P`). Never inferred from the symbol or the chart feed; never silently falls back from one source to the other. |
| `anchor_check` | **Required, and it covers BOTH anchors, not one.** Each anchor price must match an exact OHLC value on its own bar, from the declared `chart_feed`, to the cent. A ray has two ends; verifying one leaves the other unchecked. It covers the entry line (a line trigger's `line`, or a line-limit entry's `line_limit`) and, when the exit is a line, the exit line on the EXIT timeframe (which may differ from the trigger timeframe). See the line rules below. A limit-entry setup has no line, so `anchor_check` is `not_applicable` with the reason "Limit entry, no line, no anchors" (same shape as a market entry), and `chart_feed` is null. |
| `timeframe` | `1W` \| `1D` \| `4H` \| `1H` \| `30m`. **Above-1h triggers are Bitunix-only (Nov 27):** a trigger timeframe above `1H` (`4H`, `1D`, `1W`) is allowed only on Bitunix (crypto, 24/7 UTC grid). For IBKR futures and stocks it is unsolved how the 4h+ bars align to the user's chart (the CME session grid vs the equities grid, and the 23/5 equities hours), so the Trader agent refuses to construct such a setup (see §9). `30m` and `1H` triggers are allowed on every venue. |
| `line_timeframe` | The timeframe the line is drawn on, e.g. `1D`, `4H`. **Decoupled (Nov 25):** the setup carries two timeframes — `line_timeframe` (where the line is drawn) and `timeframe` (the trigger timeframe, whose closes fire the entry). When `line_timeframe` is absent it defaults to `timeframe` (the coupled behavior, unchanged), so every existing setup keeps working. A market-entry or limit-entry setup has no line and no `line_timeframe`; a line-limit setup carries both, like a line trigger. A 1d trigger requires a line on 4h or higher (see the 1d line rule in §6); the 1d rule does not apply to a line-limit entry (it has no close trigger). |
| `direction` | `long` \| `short` |
| `line` | `kind` (`ray` \| `horizontal` \| `trendline`), `scale`, `anchors` |
| `line_limit` | The trend line for a line-limit entry, same shape as `line` (`kind`, `scale`, `anchors`, `log_slope_per_bar`). Present only for line-limit setups; absent for line-trigger, limit-entry, price-entry, and market-entry setups. |
| `limit_price` | Limit price for the entry order. Number. Required only for limit-entry setups; absent (null or omitted) for line-trigger, price-entry, and market-entry setups. At most one of `line`, `line_limit`, `limit_price`, `trigger_price` is present; more than one is an error naming the fields ("setup has multiple entry types; only one of line, line_limit, limit_price, trigger_price"). The `line` + `limit_price` pair keeps its existing message ("setup has both line and limit_price; never both"). |
| `trigger_price` | Close-based price level for the entry. Number. Required only for close-based price-entry setups; absent for line-trigger, limit-entry, and market-entry setups. A price entry fires on a bar close beyond the level (above for long, below for short) on the trigger timeframe. It is the price-level analogue of the line trigger (close-based, not touch-based), distinct from the limit entry (which fills on an intraday touch). A price-entry setup has no line, so `anchor_check` is `not_applicable` with the reason "Price entry, no line, no anchors" (same shape as a market entry and a limit entry), and `chart_feed` is optional (recorded when the user provides it, null otherwise). |
| `trigger` | Candle-close condition, e.g. `"1h close over the line"` |
| `target` | Price (crypto) or points (futures) |
| `max_wait` | How long to watch for the trigger, measured from `created`. Default is conditional on `timeframe`: `1W` → 2 months, `1D` → 2 weeks, `4H` / `1H` / `30m` → 2 days. An explicit `max_wait` in the setup file always wins. |
| `size` | Per instrument — see §5, §6 |
| `stop` | `none` by default; attachable per setup |
| `leverage` | Bitunix only, optional. The leverage for the entry (e.g. `5`). A setup that does not declare `leverage` inherits the global Bitunix default from `hidden_files/bitunix-defaults.json` (Nov 26: 5x Cross). A declared `leverage` always wins over the default. |
| `margin_mode` | Bitunix only, optional. The margin mode for the entry (e.g. `CROSS`). A setup that does not declare `margin_mode` inherits the global Bitunix default from `hidden_files/bitunix-defaults.json` (Nov 26: 5x Cross). A declared `margin_mode` always wins over the default. Inheritance is per field: a setup declaring only one still inherits the default for the other. |
| `exit` | Optional close-based exit. Either a price level, e.g. `{"price": 7168, "timeframe": "30m"}`, or a line, e.g. `{"line": {"anchor1": {...}, "anchor2": {...}, "log_slope_per_bar": ...}, "timeframe": "4h"}`. **Never both.** A price exit fires on a close beyond the level (below for long, above for short); a line exit fires on a close beyond the line value at that bar (same direction rule). The line's slope is per bar of the EXIT timeframe. |
| `category` | `"thesis"` \| `"reps"`, on every setup file. **thesis:** the user believes the direction. The exit must be structural invalidation: the level that proves the thesis wrong (an FVG top, the open of a large-bodied bar, or an area that has wicked off at similar prices each time, e.g. 61,984 / the FVG top for the Dec 3 BTC shorts). The user's structural levels are subjective, his eye, not a formula. Wide by design. **reps:** testing the system / building patience. Tight close-based exit, fast resolution. Asked at creation, never defaulted silently (see §9). |
| `review` | Object on closed setups only: `{"direction": "right"\|"wrong", "exit": "too_tight"\|"right"\|"too_wide", "note": optional string}`. Written by the Trader agent from the user's words in chat after the close, never by the monitor. Missing on a closed file is fine (the nightly reminder asks him to decorate it). |
| `note` | Why the setup exists, optional |
| `created` | Full ISO-8601 timestamp, required (e.g. `2026-11-24T15:01:33-08:00`). `max_wait` is measured from it. Setup files with a date-only `created` must be backfilled from the file's birth time |

**Entry-type dispatch — the setup's entry type is expressed by which fields are present (the shape of the fields is the strategy; there is no separate "strategy" flag), in this order:**
1. If more than one of `line`, `line_limit`, `limit_price`, `trigger_price` is present → error, refuse to evaluate, naming the fields present ("setup has multiple entry types; only one of line, line_limit, limit_price, trigger_price"). The `line` + `limit_price` pair keeps its existing message ("setup has both line and limit_price; never both").
2. Else if `limit_price` is present → **limit entry**: the limit order is placed immediately when the setup is created (on the user's word), and the monitor watches for the fill. A limit fills on an intraday touch (a wick can fill it); that is different from the close-based trigger by design — the limit entry is his pullback strategy, the close-based trigger is his trendline-break strategy.
3. Else if `line_limit` is present → **line-limit entry** (Dec 9): a LIMIT order sitting exactly on the line's value at the current (forming) bar, placed at creation and moved when a new bar opens (see the line-limit flow in §4). The limit fills on any touch, including a wick. Two use cases: the trend-following pullback (a limit on a rising trend line for a long, a falling line for a short), and the retest after a trend break (a broken support line, now resistance, with the limit on the retest level and direction short; or broken resistance, now support, direction long). The mechanism is the same either way; the direction is the user's call. Bitunix only. The 1d line rule does not apply (no close trigger).
4. Else if `line` is present → **line trigger** (existing behavior, plus the creation-bar rule below).
5. Else if `trigger_price` is present → **close-based price entry** (Nov 25): enter long on a bar close above `trigger_price`, short on a close below it, on the trigger timeframe (`timeframe`). It evaluates the newest closed bar (same as the line trigger; it does NOT walk missed bars for an entry), except for the creation-bar rule below. Past-target, the placement guard, genuine retry, max_wait, the market-close rule (IBKR only, with the settlement exception, gated), and the position cap all apply, exactly as for a line trigger. The 1d line rule does NOT apply (there is no line). No anchor check (`anchor_check` is `not_applicable`); `chart_feed` is optional.
6. Else → **market entry** (existing behavior, unchanged).

**Future pipeline (Dec 9, not built).** The "at most one entry type" rule above is a property of the current single-stage schema, not a permanent invariant. The user may eventually want a pipeline of sequential conditions in one setup, e.g. a close over a trend (stage 1) then a line limit on the same line (stage 2). Detection (which entry types are present) and validation (at most one) are separate in the code for that reason, so a future stages rule can replace or extend the validation without rewriting detection. Until then, one entry type per setup. The entry types stay distinct: limits snipe a price (a fixed level, or the line), market entries get in quickly on a close over a condition; shared helpers cover common concerns (guards, failure handling, fill detection), never a merged entry mechanism.

A limit-entry setup in `watching` with `order_id` set means "limit order placed, waiting for a fill." A limit-entry setup in `watching` with no `order_id` means the order has not been placed yet (creation-time placement failed; see §4). The placed limit order's ID is recorded in the existing `order_id` field; no new order-ID field is needed. A line-limit setup in `watching` works the same way, and carries a runtime `line_limit_price` (the current limit price, written by the monitor each run when it places or moves the order). If the price is already at or below the limit when a limit buy is placed, it fills immediately at the better price — that is correct limit-order behavior; the agent placing the order flags it to the user when it happens.

**Setup creation flow and trade-placement guardrail:** see §9. A setup is created only by the Trader agent (in the Trade Assistant chat) on the user's word there. Trades are placed only from the Trade Assistant chat; the Trade Builder chat never places a trade.

**Line rules — both are hard:**
- `scale` is **always `log`**, never linear. Log slope per bar is computed from the anchors.
- Anchors are **timestamp + price**, never bar number + price, so the line maps exactly onto the venue's candles.
- **The slope is per bar index, and the checker counts actual bars, not timestamp hours.** The line value at a bar is `anchor2_price * exp(slope * N)` where N is the number of bars that actually printed between the anchor bar and that bar (anchor excluded, target included). Timestamp-hour counting is wrong for any instrument with non-trading hours: the daily halt, weekends, and holidays have no bars, so they overstate the slope and the line falls too fast (verified live Nov 25 on the MES ray: 154 timestamp hours vs 102 actual bars, a 126-point error). The checker counts the bars the venue returned, which automatically skips non-trading hours; it never encodes the trading calendar analytically. If the anchor is older than the longest fetchable history, the checker errors loudly rather than counting from a truncated history. This applies to the trigger line, the exit line, and the forming-bar line, on every timeframe.
- **the user places anchors with TradingView magnets (Nov 25).** Magnets snap to OHLC values, so each anchor price is an exact OHLC value on its bar by construction. This is the underlying assumption for anchor verification: an anchor price must match an OHLC value on its own bar to the cent, because that is how the user draws them.
- **Line decoupling (Nov 25).** The line lives on `line_timeframe`, the trigger fires on `timeframe` closes. The line's slope is per bar of the LINE timeframe; the anchors are verified on the LINE timeframe. The trigger evaluates the line value at each close of the TRIGGER timeframe. When the two timeframes are the same (or `line_timeframe` is absent), the line value is computed by whole-bar counting on that timeframe (unchanged). When they differ, the line value at a trigger close is interpolated along the ray: the fractional line-bar index at that instant (whole line bars from the anchor to the bar containing the instant, plus the fraction of that bar elapsed), so the ray is a straight line, not a step function. This matches how TradingView draws the ray. The interpolation was verified by hand against the checker's output (Nov 25) and is pending the user's manual check against his chart (see §6).
- **1d line rule (Nov 25, enforced in code).** When the trigger is a 1d close, the line must be on 4h or higher (4h, 1d, or 1w). A 1d close breaking a 1h or 30m line is noise; the line has to be a real trend. Enforced at setup creation: a 1d trigger with a line below 4h is refused by the checker, not evaluated. This applies in the decoupled world too (the line's timeframe, not the trigger's, is what must be 4h or higher). It applies to line triggers only; a line-limit entry has no close trigger, so the rule does not apply to it.

**Runtime fields** the monitor writes back: `status`, `watermarks`, `entry_attempts`, `last_entry_error`, `last_entry_attempt`, `order_id`, `position_id`, `position_leverage`, `position_margin_mode`, `line_limit_price` (line-limit setups only: the current limit price) (the position's actual leverage/margin mode, recorded at entry from the live position payload, for the live-block header; distinct from the setup's declared `leverage`/`margin_mode`).

**Setup files are long-lived records.** The monitor never deletes a setup file. `max_wait` only ends the watch — after it elapses the status becomes `expired` and the monitor stops checking, but the file stays with its full outcome (entry, target, close, realized P&L when there is one). Closed setups are the performance record: an idea that was never entered (e.g. `closed_past_target`) still keeps its terms and what the price did, so the user can review how ideas performed.

**Completed and discarded setups live in `setups/completed/`.** When a setup reaches a terminal status, the monitor reports the outcome, then moves the file to `setups/completed/` (same venue's setups dir). The monitor only reads `setups/*.json` at the top level, never the `completed/` subdirectory, so finished setups cost no compute on later runs. The archive is the performance record.

**Display format (friendly setup list, Nov 24).** When listing setups in chat (e.g. "what setups are we waiting on"), use one block per setup, title first, one fact per line, and a **full empty line between each setup** so they do not run together. Omit a line the setup does not have (e.g. no exit, no stop).

```
**BTC long — Bitunix**
Trigger: 1h close over the downtrend line
Bars: 1h UTC grid — closes hourly
Feed: BITUNIX:BTCUSDT
Target: 60550
Size: 0.0004 BTC, 5x Cross, $5 margin
Exit: 1h close below 58750
Watching, 448 below the line, expires Nov 26, 3:01 PM

**MES short — IBKR**
Trigger: 1h close below the uptrend line
Bars: 1h CME grid — closes hourly, 18:00 ET session anchor
Feed: CME_MINI:MES1!
Target: 7150
Size: 1 MES, paper
Exit: 1h close above 7200
Watching, 12 above the line, expires Nov 27, 10:00 AM
```

Title is `**Ticker direction — Venue**`. Lines, in order: Trigger, Bars, Feed, Target, Size, Exit (if any), Category, then a status line (status, distance to the line, expiry). The examples below predate categories (Nov 24-25) and do not show the Category line. The Bars and Feed lines make a grid or pairing error visible when he reads the list, not after a fill. The PT times on the Bars line are computed at render, never pasted. Use this format for setup lists in chat; the monitor's compact run report (§4) is a separate format and stays as is.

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

**Closes only.** Triggers and exits evaluate on candle closes, never on wicks or intrabar price. A wick below an exit level that closes back above does not exit.

**Coincident closes are one event.** A Friday 2pm PT close can close 1H, 4H, 1D and 1W at once. Evaluate every applicable condition on that one close, report together, higher timeframe first, no double-counting.

**Past-target rule.** If a close satisfies the trigger but is already at or beyond the target, there is no trade. The move already happened; entering at or beyond your own take-profit is pointless. Report once, set `closed_past_target`.

**Placement guard.** Separately from the past-target check, re-read current price (`ticker.lastPrice`) immediately before placing. The watch runs minutes after the close, so price may have reached the target in between. If it has, treat as `past_target`, notify, close the setup. This guard — not the order type — is what prevents buying above the take-profit.

---

## 3. State machine

| Status | Monitor action |
|---|---|
| `watching` | Line setup: run checker. `no_trigger` → silent. `trigger` → entry flow. `past_target` → report, `closed_past_target`. Limit-entry setup: check the limit order's status (see §4). Still open → waiting (reported). Filled → `in_trade`, exit monitoring begins. Order cancelled or rejected on the exchange → report, `trigger_failed`, no auto-retry. No `order_id` yet → place the limit order now (retry path, §4). |
| `trigger_retry` | Same as `watching`. `no_trigger` → trigger event passed: reset `entry_attempts` to 0, back to `watching` |
| `in_trade` | Check live position by `position_id`. Open → evaluate exit, emit progress line. Gone → reconcile from history, report close price and realized P&L |
| `closed_past_target` | terminal — skip |
| `closed_exit` | terminal — skip |
| `closed_tp` | terminal — skip |
| `closed_other` | terminal — skip |
| `trigger_failed` | terminal — skip; the user re-arms by resetting to `watching` |
| `expired` | terminal — skip; `max_wait` elapsed with no trigger |
| `discarded` | terminal — skip; the user abandoned the setup, file moved to `setups/completed/` |

When a setup reaches any terminal status, after reporting the outcome the monitor moves its file to `setups/completed/` (same venue). The monitor only scans `setups/*.json`, never `completed/`.

Removed from the previous status list: `triggered` (redundant with `in_trade`) and `closed_exit_unfilled` (only reachable under limit entry, which was dropped — see §5).

The monitor never removes itself. It stops tracking a setup when that setup's status turns terminal.

---

## 4. Monitor loop

One job, `trading-monitor`, every 30 minutes anchored at **:01 and :31** — one minute past the bar close, so the exchange has finalized the closed bar.

**The monitor is a script (Nov 25).** The mechanical run is now a deterministic script, `~/workspace/monitor/monitor.py` (Python, to match the checkers). It implements this section (§4) in full: connectivity first, the setup loop (checkers as subprocesses), the full state machine and entry/exit flows, Format 1 report rendering, the 20:01 heartbeat, and run logging. The cron agent runs the script, reads the handoff file, posts the report/heartbeat, and handles only what the script flags. **The agent does not re-decide the script's decisions.** This is a change of executor (agent → script for the mechanical run), not a change of behavior: every rule, threshold, API call, and report format below is unchanged.

- **Handoff file.** Each run, the script writes `~/workspace/monitor/hidden_files/last-run.json` with: `run_time` (ISO timestamp, PT), `report` (the Trade Monitor chat report text, or null if silent), `heartbeat` (the heartbeat line string, or null if this is not the 20:01 run), `errors` (list of error objects, each with `setup_id`, `what`, and `detail`; empty list if none), `log_path` (the run log file path), `setups_changed` (list of setup ids whose files the script modified, with the old and new status), `dry_run_actions` (in dry-run mode, the actions the script WOULD take), and `venue_status` (per-venue ok/down/blind plus the "since" time). The agent posts `report` to the Trade Monitor chat (if not null), posts `heartbeat` to the Trade Monitor chat (if not null), and investigates any `errors`.
- **Run log.** The script writes the run log to `~/workspace/monitor/hidden_files/run-<YYYY-MM-DD-HHMM>.log`, in the same format as the agent-written logs (run time, connectivity, setups scanned, per-setup outcome, outcome summary). The log also carries a machine-readable `VenueStatus:` line per venue (`VenueStatus: IBKR expired since 2026-11-25T16:21:00-08:00`), which the next run reads to carry the offline/expired/stale "since" time forward.
- **Dry-run mode.** `monitor.py --dry-run` does everything (connectivity, checkers, state transitions, report rendering, log writing) EXCEPT it does not place, cancel, or modify any order, and it does not modify any setup file. Instead, it logs each action it WOULD take (e.g. "WOULD place bracket: entry MKT 1 MES, TP 7225, ...") in the log and in the handoff file's `dry_run_actions`. Dry-run is how the script is verified without placing live orders, and how the Trader agent can preview a run.
- **Error handling (the most important part).** On ANY checker error (non-zero exit, unparseable output), any unexpected API response (a status code or body the script does not recognize), or any state the script does not know how to handle, the script STOPS that setup: it leaves its file unchanged (does not advance the watermark, does not change status, does not place or cancel any order for it), records the error with a "NEEDS AGENT" marker in the log and the handoff (`errors`, with setup id, what was attempted, and the exact error), and continues with the other setups. A systemic error (e.g. both venues unreachable in a way the connectivity check did not already handle) stops the whole run. The script NEVER guesses, NEVER places or cancels an order on ambiguous state, and NEVER treats an error as a no-trigger, a close, or a trigger. An error is an error, not a signal. The agent investigates what the script flags; that is the judgment part.
- **Determinism.** No LLM calls, no randomness. The only time-dependent inputs are the explicit time-based rules (max_wait from `created`, the 20:01 heartbeat, and the offline/expired/stale "since" times carried forward from the previous run's log). Two runs with the same setup files, the same bar data, and the same API responses produce identical outputs (same report text, same state transitions, same log).
- **Testing flags (testing only, never in a live run).** `--setup-dir` (scan setups from a throwaway dir), `--out-dir` (write the handoff and log elsewhere), `--force-venue-down ibkr|bitunix` (simulate a venue unreachable), `--now ISO` (run as if the time were that timestamp), `--mock-checker FILE` (canned checker output per setup id), `--mock-venue FILE` (canned venue responses per "METHOD path"), `--ignore-ibkr-file PATH` (read the IBKR skip flag from PATH instead of the real flag file). These exist so the script can be verified without live orders or live market data.
- **IBKR skip flag (Nov 25).** When `hidden_files/ignore-ibkr` exists, the monitor skips all IBKR flows: no connectivity check (no accounts call, no bar probe), no setup evaluation, no orders. Bitunix runs normally. The health line reads `IBKR paused`, the heartbeat counts Bitunix only and notes IBKR is paused, and paused IBKR positions are not listed in reports. The user takes over anything active on IBKR while the flag is set (waiting triggers will not fire, live limit orders are his responsibility). The Trader agent creates and deletes the flag file on the user's word in chat ("ignore ibkr" sets it; "IBKR is live now" clears it); the monitor only reads it, never creates or deletes it. When the flag is cleared, the monitor resumes IBKR checks normally on the next run.
- **The cron body stays a pointer to the skill.** The `trading-monitor` cron body does not change; it tells the agent to run the script and follow this section. The skill is the source of truth; the script implements it.

**Run order — connectivity first.** Each run, before checking any exits or in-progress positions, confirm the three dependencies: (1) the Bitunix signer responds; (2) IBKR `GET /iserver/accounts` returns the account; (3) the bar feed for each class is fresh — the newest closed bar is no more than one interval old. If a venue is unreachable, note it in the report and **skip that venue's checks for this run**; do not treat "cannot fetch" as a close, a trigger, or a no-trigger. A venue being unreachable does not stop the other venue's checks and does not fail the run. IBKR 401 means the session expired (re-auth after midnight, daily, desktop-browser login by the user). If the ignore-ibkr flag file exists, IBKR is skipped entirely (no connectivity check, no setup evaluation); the health line reads `IBKR paused` and the user takes over active IBKR positions (see the IBKR skip flag bullet above).

**Blind class.** A class whose bar feed is unreachable or stale (newest closed bar more than one interval old) is blind. A blind class trades nothing: no trigger evaluation, no entry, no close-based exit. **Blindness is loud:** the monitor reports the blind class on every run it stays blind, with how long it has been blind, overriding quiet-by-default. A blind class is never silently skipped. A position already open in a blind class keeps its exchange-side TP and stop, which rest on the venue's servers; the close-based exit cannot fire while blind (see §7 invariant 8).

**Market holidays — Nov 26-27, 2026.** Thu Nov 26 is Thanksgiving (US markets closed) and Fri Nov 27 is an early close for US equities and CME equity index. Truncated or missing MES bars on those dates are expected: the final bucket is short and the 1d close lands early. Note them as holidays rather than reporting a data fault, and do not trade on a truncated bar. Until a holiday calendar exists, treat a truncated bar as expected and look at it rather than trading it. No holiday calendar is built in this pass.

Each run, after the connectivity check, loops over every setup file in both venues' setups dirs (`bitunix/setups/` and `ibkr/setups/`), alphabetical by id, skipping any setup whose venue was unreachable. Each setup is handled independently: **an error on one setup never stops another.** Every setup meeting its criteria gets an attempt in every run; the loop never stops after the first success or failure.

**Coverage is full on both venues.** Bitunix: trigger evaluation, entry, exit, and position tracking. IBKR: trigger evaluation (via the IBKR checker, gateway market data for MES), bracket entry, exit, and position tracking. The IBKR checker is `ibkr/bin/check_setup.py`; it prints trigger / past_target / no_trigger plus exit_price / exit_hit, and it is direction-aware (long triggers on a close above the line, short on a close below it).

**Watermark.** Per setup, per timeframe, the setup file stores `watermarks`: the `open_utc` of the last bar evaluated for that timeframe. Each run, the checker fetches the last 3 bars, drops any forming bar, and compares the newest closed bar's open to the stored watermark. Same → silent for that timeframe (already evaluated, nothing new). Different → evaluate, then write the new open back to `watermarks`. Entry triggers evaluate the newest bar only; exits walk all missed bars in order (a level that broke on bar 1 and recovered by bar 3 is something the user needs to know). This gives missed-run self-healing (the watermark still differs on the next good run) and makes gaps visible instead of invisible. A setup can carry more than one watermark (e.g. a 4H trigger with a 1H exit holds two); each is checked on every run, and most runs only one half evaluates. **Creation-bar rule (Nov 26).** On the first run for a setup (no watermark for the trigger timeframe), the trigger is evaluated on the bar most recent when the setup was created, first, before the newest bar. A setup can be created after its trigger bar closed (the user sees a close above the trigger, then creates the setup); without this the bar is never evaluated and the setup never fires. If the creation bar triggers (or is past-target), the setup fires on it (the placement guard still applies, so a target already past the current price blocks the entry as usual). If it does not trigger, the newest bar is evaluated as normal. The creation bar is the newest bar whose close is at or before the setup's `created` time, from the bars the checker already fetched; if it is not in the fetched window, or it is the newest bar, there is no separate creation-bar evaluation. This is not a missed-bar walk: after the first run, triggers evaluate the newest bar only, as before. (Bitunix: price and line triggers, all timeframes. IBKR: price trigger on 1h only; 30m/4h/1d and line triggers still evaluate only the newest bar — known gap, follow-up.) **Seed the exit watermark at entry:** when a position is entered, set the exit timeframe's watermark to the open of the last closed bar at entry time, so a bar that closed before the position existed can never trigger the exit. The checker only fires the exit on a missed bar (a bar after the watermark), so an unseeded watermark would let a pre-entry bar close the position on the first run after entry. **Advance the exit watermark each run (Nov 27):** after each run where an in_trade setup's exit is evaluated and does NOT fire, the monitor advances the exit watermark to the newest closed bar on the exit timeframe (`advance_exit_watermark`, mirroring the seed). The missed-bars walk then covers only bars that closed after the last evaluation. A changed exit level therefore applies only to bars closing after the change; the old hazard is gone, because the watermark no longer sits at entry. On Nov 27 01:29 the user tightened the BTC/ETH/ADA exits (BTC 60400 → 61650, ETH 1680 → 1725, ADA 0.1480 → 0.1520) and the Trader agent caught that raising a level without re-seeding would have closed all three on the next run, re-seeding each watermark manually to 2026-11-27T09:00:00Z. The manual re-seed step is no longer needed (and harmless if done). Blind-window behavior is preserved: the watermark sits at the last bar the checker evaluated, so bars that closed while blind are still in the walk when it comes back (bounded by the checker's 10-bar fetch). The exit still fires on the FIRST missed bar beyond the level.

**Exit evaluation.** A setup's `exit` is a price level or a line, never both. A price exit fires when a missed bar's close goes beyond the level (below for long, above for short). A line exit fires when a missed bar's close goes beyond the line value at that bar (same direction rule); the line's slope is per bar of the exit timeframe, and the checker reports `exit_line` for the last closed bar. Exits walk all missed bars in order, and only bars that closed after the entry can fire (the exit watermark is seeded at entry, above).

**IBKR in_trade check (per run, via the gateway over SSH to hobby-vm, `curl -k https://localhost:5000/v1/portal/...`):**
1. `GET /iserver/accounts` first (confirms auth and the paper account).
2. `GET /portfolio/{accountId}/ledger`: a non-zero `unrealizedpnl` confirms the position is open. **Breakeven guard:** a position sitting exactly at its fill price also reports `unrealizedpnl` 0.0, so 0.0 alone does not prove flat. Before concluding flat, confirm an exit order filled (TP or stop order status "Filled") or the orders are gone. If neither is confirmed, treat the position as still open and keep reporting it. **Verify closes via the ledger, not the positions snapshot** — the positions snapshot serves a stale snapshot on this build.
3. If open: collect for the compact report (IP line + detail block). Current price comes from the IBKR checker's `now_price` (the forming bar's close from gateway history). Unrealized P&L from the ledger, labeled paper. If the setup has an exit (price or line), run the IBKR checker for `exit_hit`; on a hit, close at market (closing-side MKT order via the gateway) and record `closed_exit`, with the close price read from the close order's `average_price`, never the checker close.
4. If flat: it closed. Check TP order status (`GET /iserver/account/order/status/{tp_order_id}`): "Filled" means closed at TP (`closed_tp`), close price is the order's `average_price`. Check stop order status: "Filled" means closed via the stop (`closed_other`, a loss). If neither filled, the close was manual or another way (`closed_other`). Gross realized P&L = (entry - close) x multiplier x qty for a short, (close - entry) x multiplier x qty for a long (multiplier from the checker output, resolved from secdef/info, never hardcoded); note it is gross before commissions. Record the EXIT line, set the terminal status, move the file to `setups/completed/`.

**Bitunix in_trade check (per run, via the signer over SSH to hobby-vm).** Check the live position by `position_id` (`GET /api/v1/futures/position/get_pending_positions`). Open → evaluate the exit, emit the progress line. Gone → reconcile from history, never from the spot close (Nov 26 fix: the spot close misreported four closes in a row, all SL fires). Read the closed position from `GET /api/v1/futures/position/get_history_positions?symbol=X`, match by `positionId`, and use its `closePrice` as the close price and its `realizedPNL` (net, includes fee and funding) as the realized P&L. Do not compute realized from the spot close. Determine what fired from the exchange, not from the spot close: compare the fill to the TP and SL levels with a 0.5% slippage tolerance (a mark-price fill can run away from spot — a BTC short SL at 60600 filled at 60620, $20 away). The level that fired is the nearer one within tolerance, and the fill must be on that level's side (a TP fill is a win, an SL fill is a loss). A TP fill goes to `closed_tp` with reason `TP {level} filled at {fill}`; an SL fill goes to `closed_other` with reason `SL {level} filled at {fill}`; a fill near neither level goes to `closed_other` with a reason naming what is known. This resolves the Nov 25 BTC tp61000 question: a TP that filled on mark while the spot close never reached it now reads as a TP fill, because the fill is near the TP level. If the history read fails or the position is not in history, do NOT guess from spot. Flag NEEDS AGENT, leave the setup `in_trade`, and let the next run retry. A close with an unknown fill is an error, not a signal. Exit-close path (both venues): after the monitor places a market close, read the fill from the close order — Bitunix: `get_order_detail` (then the history position for the net realized), IBKR: the order's `average_price` — instead of the checker close. The IBKR TP/stop fill path already uses order `average_price` (correct, keep it). `close_setup` accepts the exchange realized when provided (Bitunix net `realizedPNL`); otherwise it computes from fill minus entry as before. `close_reason` names the level that fired and the fill.

**IBKR entry (on `trigger`) uses a bracket.** One POST to `/iserver/account/{accountId}/orders` with `{"orders": [entry, TP, stop]}`. Entry is MKT with a cOID you choose; TP is LMT (closing side, price = target, tif GTC, parentId = entry cOID); stop is STP (closing side, price = stop in the `price` field, tif GTC, parentId = entry cOID), included only if the setup has a stop. If no stop, the bracket is entry + TP only; if no TP, entry + stop only; if neither, entry only. The `{"orders": [...]}` wrapper is required (a bare array is rejected 400). Handle reply challenges by confirming via `POST /iserver/reply/{replyId} {"confirmed":true}`. Do NOT use `ocaGroup`/`ocaType` fields; the bracket's `parentId` linkage creates the OCA group automatically.

Verified live Nov 24: the MES short closed at its TP and the monitor (Bitunix-only at the time) missed it. TP order 1895181931 Filled at 7175.00, stop 1895181932 auto-cancelled via the OCA group, ledger flat with unrealizedpnl 0.0. Entry 7176.25, close 7175.00, +1.25 pts, +$6.25 gross. This is why IBKR positions are now monitored.

**Per setup, in order:**

1. Terminal status → skip.
2. `max_wait` elapsed and status is `watching` or `trigger_retry` → `expired`, report once, move the file to `setups/completed/`. The default `max_wait` is conditional on the setup's `timeframe` (§1 table: 1W → 2 months, 1D → 2 weeks, 4H/1H/30m → 2 days); an explicit `max_wait` in the setup file always wins. **For a limit-entry setup, `max_wait` also cancels the live limit order on the exchange first** (IBKR: cancel via the gateway; Bitunix: cancel via the signer), then sets `expired` and moves the file. Do NOT leave a live limit order on the exchange for an expired setup. `max_wait` applies to limit entries the same as to line triggers: the order is cancelled and the setup expires when `max_wait` elapses without a fill.
3. Dispatch on status per §3. When a setup reaches a terminal status, after reporting the outcome, move its file to `setups/completed/` (same venue).

**Entry flow (on `trigger`):**

Orders are placed only from the Trade Assistant chat; see §9. The Trade Builder chat never places a trade.

1. **Idempotency first.** Check pending orders and pending positions for the symbol. If this setup's order or position already exists, treat entry as placed, set `in_trade`, do not place. This applies to every attempt, including retries.
2. **Pairing check.** The setup's `chart_feed` must match the class's bar source, and `anchor_check` must match each anchor price to an exact OHLC value on its own bar, to the cent. The pairing check covers the exit line as well as the entry line: when the exit is a line, its anchors must match exact OHLC values on the exit timeframe, to the cent. Mismatch → refuse to arm: do not place, report the refusal to the Trade Monitor chat (setup id, which check failed, and the values), and leave the setup in `watching`. A pairing refusal does not consume a retry attempt. This is the check that would have caught the Nov 25 pairing bug (line from one book, bars from another).
3. **Market-close trigger (IBKR only, Nov 25).** If the triggering bar's close coincides with the market close (the session end), do NOT place the entry order. The market is closed at the trigger, so an immediate entry is impossible: MES closes 17:00 ET (the halt; the next session opens 18:00 ET), stocks close 16:00 ET (the next session opens 9:30 AM ET). Because bars nest, a 1d close is also a 4h, 1h, and 30m close, so this applies to a trigger on ANY timeframe whose triggering bar closes at the session end. Instead, report to the Trade Monitor chat that the setup triggered at market close and requires manual entry, and leave the setup in `watching`. The trigger event is consumed (the watermark advances), so this is a one-time notification, not a retry loop, and it does not consume a retry attempt. The checker flags it: when a trigger fires, the output carries `market_close_trigger` (true when the triggering bar's close is the session end). Detect it from that flag; the checker's `report_bar` reading `1d` is the common signal (a 1d close is the session close). Bitunix is 24/7 and has no market close, so this rule never applies there. **Settlement exception (futures only, Nov 25, pending a gateway test Mon Nov 30, GATED in code):** a futures trigger or exit evaluated on the settlement close does NOT hit this rule, because the market is still open when the settlement is known. Futures daily bars close on the settlement, not the session close: MES settles 4:00 PM ET (session to 5:00 PM ET), crude settles 2:30 PM ET (session to 5:00 PM ET). So a 1d futures trigger fires at settlement time, while the market is open, and the monitor may enter or exit at the next run after the settlement time. Stocks have no settlement separate from the close (4:00 PM ET is both), so the rule still applies to stocks. The exception is implemented in the checker but gated by the constant `SETTLEMENT_EXCEPTION_ACTIVE = False` (in `ibkr/bin/check_setup.py`); the monitor must NOT use the exception path until the Nov 30 test confirms the gateway exposes the settlement in the forming daily bar at settlement time. If the test finds it does not, the exception stays inactive and 1d futures triggers stay manual-entry. When the gate is active and the checker evaluates a 1d trigger on the forming bar's settlement close (16:00-17:00 ET), the output carries `evaluated_on_settlement: true` and `market_close_trigger: false`.
4. Placement guard (§2).
4b. **Duplicate setup (Dec 11).** A setup may not place while another setup already claims its (venue, symbol, direction, size) slot: same venue, symbol, direction, and size, in `watching`, `trigger_retry`, or `in_trade`, that already placed (an `order_id` or `position_id` on it) or was created first. Two identical fills cannot be told apart (on Bitunix, same-direction orders on one symbol merge into a single position, and the order detail carries no position id), so the second setup is refused before it places and stays `watching`, rendering SKIP with Reason `Duplicate setup <id>`; it can place once the claimant resolves (closes, expires, or fails), like a cap skip. This does not ban duplicate symbols: two setups on the same symbol with different sizes or directions place normally.
5. **Position cap.** Count open positions on the venue (Bitunix: `get_pending_positions`; IBKR: positions). Cap is **10 per venue** (raised from 5 Nov 26, the user's word). If the venue is at its cap, do not place; report the skip in the Trade Monitor chat report (SKIP section) and leave the setup in `watching`. A cap skip does not consume a retry attempt; the setup is re-evaluated on the next run if the trigger still holds and a slot is free.
6. Account state: read leverage and margin mode, set only the values that differ (§5). The effective leverage is the setup's declared `leverage` when present, otherwise the global Bitunix default from `hidden_files/bitunix-defaults.json` (Nov 26: 5x Cross); the effective margin mode is the setup's declared `margin_mode` when present, otherwise the default. Setup-level always wins, per field. If the defaults file is missing or unparseable, there is no default and only what the setup declares is set, as before. If a set fails because a position is open on the symbol, proceed with the account's current values and note the mismatch in the report rather than failing the entry. If a set fails for another reason and the values are not already correct, that is an entry failure (counts toward the retry cap). This applies at entry time only, for new positions; it never changes a live position's leverage for the default.
7. Place market order with TP attached.
8. Success → record `order_id`, set `in_trade`, report orderId, price, qty, TP.
9. Failure → increment `entry_attempts`, record `last_entry_error` and `last_entry_attempt`, set `trigger_retry`.

**Retry.** A failed entry is not the end of the setup. Cap is **3 attempts per trigger event**. Retry on the next run while the checker still reports `trigger` and the placement guard still passes. After the third consecutive failure: `trigger_failed`.

**Price entry flow (Nov 25).** A close-based price entry uses the same entry flow as a line trigger (idempotency, market-close rule, placement guard, cap, account state, bracket), in the same order. The pairing check is a no-op for a price entry: there is no line, `anchor_check` is `not_applicable`, and the monitor does not refuse on pairing. The market-close rule and the settlement exception apply to a price entry exactly as to a line trigger (IBKR only; the checker emits `market_close_trigger` for a price entry the same way). A price entry in `watching` with `no_trigger` is silent, same as a line trigger. A price-entry trigger that places an order is reported exactly like a line-trigger entry.

**Limit entry flow.** A limit entry is a third entry type, alongside line trigger and market entry. It is a parallel path, not a change to either existing path. The close-based trigger flow, the market entry flow, and the exit evaluation are untouched. The account-state check (step 6: leverage/margin mode, 5x Cross default when the setup declares nothing) applies to a limit entry's placement too, same as a trigger and a line-limit entry (Dec 9 fix), so all three entry paths enforce the default identically. The retry placement (no `order_id` yet) is the plain-limit replacement (Dec 10, polymorphic replacement): its own guard set (TP guard on the fixed `limit_price`, adapted idempotency, duplicate setup, position cap, account state), so it can be refused, closed past target, or skipped at cap instead of placing.

**Line-limit entry flow (Dec 9).** A line-limit entry is a limit entry whose price follows a trend line. The checker reports the line's value at the current (forming) bar (`line_limit_price`, the ray value at the bar's open, exactly on the line, no buffer), and the monitor moves the limit there when a new bar opens (cancel + replace; there is no modify endpoint, so it is a cancel followed by a fresh place). The adjustment happens only on a new bar for the line timeframe: a 4h line moves at most once per 4h bar (every 8 monitor polls), 1h every 2 polls, 30m every poll. The value is stable while a bar is forming, so polls inside a bar never move the limit. The limit fills on any touch, including a wick; if price is already at the line when the setup is created, the limit fills immediately on the next run (that is the desired behavior, not an error). Fill detection, the exit after fill, and the retry path are the same as the plain limit flow above. If the line value is unchanged since the last run, the order is left alone (no cancel, no re-place). If max_wait passes without a fill, the open limit is cancelled and the setup expires, same lifecycle as a limit entry. Target, exit, and stop are inherited unchanged. Bitunix only; no IBKR support. A setup with no TP is normal, not an edge case.

1. **Placement at creation.** The limit order is placed immediately when the setup is created, on the user's word, same as a market entry. The monitor's job is to watch for the fill, not to place the order. Record the entry order ID in `order_id` and the TP order ID in `tp_order_id`. The TP attaches **at placement time**, not after the fill (IBKR: TP is a limit child order in the bracket, §6; Bitunix: TP is attached via the `tpPrice` fields on the entry order, §5). The monitor never attaches a TP after the fill.
2. **Fill detection (each run, for a limit-entry setup in `watching` with `order_id` set).** Check the limit order's status:
   - **IBKR**: query the order status through the gateway (`GET /iserver/account/order/status/{orderId}`). When the entry order status reads `Filled`, the position is open.
   - **Bitunix**: query the order status through the signer (`GET /api/v1/futures/trade/get_order_detail?orderId=<id>`). When the order status reads `FILLED`, the position is open. `NEW` and `PART_FILLED` mean still waiting.
   - **On fill:** set status to `in_trade`, record the actual fill price in `entry_price` (it can be better than the limit price; IBKR: the order's `average_price`; Bitunix: the position's `avgOpenPrice` from `get_pending_positions`, matched by side + qty, never the first position; record the position's actual leverage/margin mode too, so the LIVE header is the same however the trade was entered). If the fill cannot be read, keep the guard price with `entry_price_unverified` set instead of raising (Dec 9 refactor, same as a trigger entry). Seed the exit watermark to the open of the last closed bar on the exit timeframe at fill time (same watermark-seeding rule as a market entry), and begin exit monitoring. The TP is already attached; do NOT attach a TP after the fill.
   - **If still open:** report as waiting (see the waiting line, below). Do NOT place another order. Do NOT treat "still open" as a trigger, a no-trigger, or an error.
   - **If the order was cancelled or rejected on the exchange (not by the monitor):** report it as an event, mark the setup `trigger_failed` with the reason, and do NOT retry automatically. The user re-arms by resetting to `watching`.
3. **Retry path (limit-entry setup in `watching` with no `order_id`).** Creation-time placement failed. Run the entry guards first (idempotency, pairing, placement guard, position cap, account state, same as a trigger entry, Dec 9 refactor), then place the limit order now (IBKR §6, Bitunix §5), record the order ID, and report the placement. Retry on failure: up to 3 attempts per setup (same genuine-retry cap as line triggers, tracked in `entry_attempts`), then `trigger_failed`. A successful placement resets `entry_attempts` to 0.
4. **Idempotency.** The fill check must be idempotent: checking the order status twice must not place a second order or double-count the fill. Check the order status (and, for IBKR, the ledger) before every action.
5. **Exit after fill.** Once the limit order fills, the setup is `in_trade` and the exit monitoring is exactly the same as for a market entry: watermark seeded at fill time, exit evaluated on bar closes, market close on hit. The exit stays a single condition (price OR line, never both).

### Reporting — compact format

The monitor job is the source of reports; the Trade Monitor chat is where they are posted, by the Trader agent. The main agent does not relay monitor reports into the Trade Monitor chat.

**Report shape (Format 1, Nov 25; restructured Nov 26; Events removed Nov 26): health / compact / Bar / positions.** The state lines are what the user sees in a notification, so they must say at a glance what closed, what is live, and what is waiting. The report is: an optional health line (only when a venue is not ok — see below), then the labeled state lines in the order `EXIT:`, `LIVE:`, `WAIT:`, `SKIP:`, `ERROR:`, each omitted when empty, then a Bar section (one line for the whole run, see below), then one friendly block per transaction, exits first, then live, then waiting, then skipped, then in error, in the same order as the state lines, with a full empty line between blocks. No setup IDs and no order IDs anywhere in the report. There is no Events section: expiry and terminal failures render in SKIP, retryable failures and attention items render in ERROR (see below). **Spacing (Nov 26):** a blank line separates each section — after the health line, after the state lines, after the Bar line, after the blocks — and a full empty line separates blocks. A section that is empty is omitted entirely (no blank line left behind). **The periodic monitoring message format never changes without the user's word (Dec 3, 21:51 PT). Any future proposed change to the message must come as at least 3 options for the user to pick from; no unilateral format change, ever.**

```
**EXIT:** BTC long (W)
**LIVE:** MES long
**WAIT:** BTC long @59500

**BTC long closed (W) — Bitunix**
Crypto Bar: 1h, 3:00 PM - 4:00 PM PT, spot→perp basis +22.40
Entry: 59045.2, Close: 59408.1
Realized: +0.1215 USDT

**MES long — IBKR**
Crypto Bar: 1h, 3:00 PM - 4:00 PM PT
Entry: 7191.872
TP: 7225 (+33.1)
Unrealized: +137.61 (paper)

**BTC long — Bitunix (waiting)**
Limit: 59500
TP: 60600
```

A venue-down variant (health line shown, because IBKR is not ok):

```
IBKR expired since 4:21 PM · Bitunix ok
LIVE: MES LONG (unverified)

**MES long — IBKR**
Crypto Bar: 1h, 3:00 PM - 4:00 PM PT
Entry: 7191.872
TP: 7225 (+33.1)
Unrealized: +137.61 (paper)
Unverified this run
```

- **Health line (conditional — the key rule).** If both venues are ok, the health line is omitted entirely. No health line, no placeholder, no "all ok" line. The report starts directly with the state lines. If at least one venue is not ok, the health line appears as the first line of the report (before the state lines), showing the status of BOTH venues, so the user can see which is down and that the other is fine. Format: `IBKR <status> · Bitunix <status>`. Status values (the enum, Nov 26; five values, `down` split Nov 26 09:13): `ok`, `offline since <time>`, `expired since <time>`, `stale <duration>`, or `paused` (the ignore-ibkr flag is set; IBKR is skipped intentionally, not a failure). What counts as ok vs not ok (per the connectivity check, §4 run order — connectivity first): **IBKR ok** = the accounts endpoint returns the account (session alive) AND the bar feed for its classes is fresh (newest closed bar no more than one interval old). Not ok = the session is dead (401), the accounts endpoint is unreachable, or the bar feed is stale/blind. **Bitunix ok** = the signer responds AND the bar feed for its classes is fresh. Not ok = the signer is unreachable or the bar feed is stale/blind. A venue that cannot be reached is `offline since <time>` where the time is when the monitor first observed it unreachable (the first run that found it unreachable), in PT, e.g. `offline since 4:21 PM`. A venue that answers with an HTTP 401 is `expired since <time>`, e.g. `expired since 4:21 PM`: the session expired, the venue is reachable but we are not authenticated (Nov 26: "Can't reach is different from session auth dropping"). Any other HTTP error (e.g. a 500, the server responded but errored) is `offline`: the API is not usable, and only the 401 gets its own word. A venue whose bar feed is stale but whose API is reachable is `stale <duration>` where the duration is how long it has been stale, e.g. `stale 45m` (use the monitor's existing blindness tracking for the duration). If a venue is both unreachable and stale, `offline` wins (unreachable is the stronger signal). Known limitation: the Bitunix signer does not surface the HTTP status, so a Bitunix 401 reads as `offline`; the IBKR session expiry is the case that matters (daily re-auth). Positions on a down venue are marked `(unverified)` in their state line (e.g. `**LIVE:** MES long (unverified)`) and in their detail block (an "Unverified this run" line, or the existing unverified wording). Positions on a healthy venue are unaffected.
- **State lines** (labeled, in the order `**EXIT:**`, `**LIVE:**`, `**WAIT:**`, `**SKIP:**`, labels bold): `**EXIT:**` lists each position that closed this run as `Ticker direction (W)` for a win or `Ticker direction (L)` for a loss, comma-separated, by realized P&L sign; the direction comes first, then the win/loss (Nov 25: he would rather know the direction the position was in, then the win or loss). `**LIVE:**` lists each in-progress position as `Ticker long` or `Ticker short`, comma-separated. `**WAIT:**` lists each waiting setup, comma-separated if more than one: a limit entry with a live limit order as `Ticker direction @LIMIT` (e.g. `BTC long @59500`), a price entry waiting for a trigger close as `Ticker direction @TRIGGER` (e.g. `LTC short @43`), and a line entry waiting for a trigger close as `Ticker direction — {trigger}` (e.g. `BTC short — 4h close below the line`, Nov 28; no @price, there is no single price for a line). `**SKIP:**` lists each setup that met its trigger this run but was not entered because a guard failed, as `Ticker direction`, comma-separated (see the SKIP rule below). Direction is lowercase in the state lines. Omit a state line when it has nothing (no exits means no `**EXIT:**` line, no live positions means no `**LIVE:**` line, no waiting setups means no `**WAIT:**` line, no skipped setups means no `**SKIP:**` line). The order is always EXIT, then LIVE, then WAIT, then SKIP. If none of the state lines has anything (nothing closed, nothing in progress, nothing waiting, nothing skipped, nothing else happened), stay silent — **except** that the health line rule still applies: if a venue is not ok, the monitor speaks (it reports the venue health and the blindness, per the reporting culture "speak by default" and the blind-class rule "blindness is loud"). So a run with no positions but a down venue still produces a report consisting of the health line (and any blind/down event lines), not silence. A run with no positions and both venues ok stays silent, as today.
- **Details** (after the Bar line, separated by a blank line): one friendly block per transaction, exits first, then live, then waiting, then skipped, in the same order as the state lines. A closed block is `**Ticker direction closed (W/L) — Venue**` with Entry, Close (on its own line below Entry), and Realized. An in-progress block is `**Ticker direction — Venue**` with the live-block template below, lines in order (Nov 26). A setup that enters this run renders as a LIVE block in the positions section on the entry run (Entry, Current, TP/SL, Unrealized), not just from the next run. No block carries a Bar line (the Bar is a run-level section, see below). An error block is `**Ticker direction — Venue (error)**` with Trigger, Target (if any), Current (if any), and Reason, in the same shape as a skip block; it renders after the skip blocks. A waiting block is `**Ticker direction — Venue (waiting)**` with a Limit line (limit entries: the setup's `limit_price`) or a Trigger line (price entries: e.g. `Trigger: 30m close below 43`; line entries: the line condition, e.g. `Trigger: 4h close below the line`, Nov 28), a Current line right under the trigger/limit (the live price, plain level, omit when the checker did not return one, Nov 26), a TP line (omit if the setup has no target, plain level, no signed distance; the signed-distance parenthetical appears only in live (in-trade) blocks, Nov 26), an Exit line (omit if the setup has no exit, same wording as the in-progress blocks). The waiting block has no Bar line. A full empty line separates blocks.

**Live-block template (Nov 26).** A `?` marks a nullable line: the line is omitted when the value is absent.

```
**{ticker} {direction} — {venue}, {leverage}x?**
Entry: {entry}
Current: {now_price?}
TP: {tp?} ({distance?})
SL: {sl?} ({distance?})
Exit: {exit?}
Unrealized: {unrealized?} ({unit})
Unverified this run {if unverified}
```

The `, {leverage}x` suffix in the header is the position's ACTUAL leverage on the exchange, from the live position payload (`get_pending_positions`); it is not the setup's declared leverage and not the global default. The margin mode is not shown in the header (Nov 26 20:31: the leverage with "x" is plenty). When the leverage is not known, the suffix is omitted and the header is the plain `**{ticker} {direction} — {venue}**` form, never a guessed value (e.g. a down-venue unverified block with no recorded leverage). `Current` is the live price, right under Entry, omitted when the checker returned no live price. `TP`/`SL` omit a level the position does not have; the signed-distance parenthetical (positive = above current price, negative = below) appears only when there is a current price to measure from, and only in live (in-trade) blocks, waiting blocks show the plain level (Nov 26). `Exit` is omitted when the setup has no exit, same wording as the waiting blocks (Nov 26). `Unrealized` is USDT for Bitunix, paper dollars for IBKR paper, labeled paper. `Unverified this run` appears only for a position on a down venue that could not be verified this run.

- **SKIP (Nov 26; expiry added Nov 26, the user's word).** A SKIP item is a setup that met its trigger this run but was NOT entered because a guard failed, or that reached a terminal non-entry outcome. The SKIP reasons: past-target (the placement guard finds the price already past the target, or the checker itself reports `past_target`, Reason `TP exceeded`), position-cap hit (the venue is at its 10-per-venue cap, Reason `At cap (N/10)`), duplicate setup (another setup already claims the same venue, symbol, direction, and size, Reason `Duplicate setup <id>`), entry failure after retries are exhausted (the setup is terminal `trigger_failed`, Reason `Entry failed: <short reason>`), expiry (Reason `Expired`), and a limit order cancelled or rejected on the exchange (Reason `Limit order <status> on the exchange; no auto-retry`). SKIP is a report-time category only: no guard decision logic and no setup status changes. A past-target setup is still terminal `closed_past_target`; a cap-skipped setup still stays `watching` (so it renders SKIP on each run it is skipped until a slot frees), as does a duplicate-skipped setup (until the claimant resolves); an expired setup is still terminal `expired`. A terminal entry failure renders in SKIP only (no event line, no ERROR item); a retryable entry failure renders in ERROR, never in SKIP. There are no main-chat notes for skips; all monitor output is in the Trade Monitor chat (see the Delivery rule).
- **Crypto Bar (Nov 28, labeled Crypto Bar Nov 28, day abbreviations dropped and 1w numeric-dates special case Nov 28, the user's word; one line for the whole run since Nov 26; computed from the run time Nov 27, the user's word; scoped to venues in the run Nov 27, the user's word).** A single line, `Crypto Bar: {timeframe}, {window} PT`, the candle that just closed at this run. It is computed from the run time and the bar grids, not from any setup's timeframe: the run's close instant is the minute just before the run (:00 for a :01 run, :30 for a :31 run), and the most significant timeframe whose bar closed at that instant wins (hierarchy **1w > 1d > 4h > 1h > 30m**), across the bar grids for the venues that have setups evaluated in this run. A grid is only consulted when its venue has at least one setup in the run; a paused venue's grid never wins. At the 23:01 run the only setup was the crypto LTC long and IBKR was paused, so only the crypto grid counted and the Crypto Bar line read `Crypto Bar: 1h, 10:00 PM - 11:00 PM PT`, not the CME 4h bar (7-11 PM PT) that closed at 02:00 ET. The next LTC 4h close is midnight PT, and the Crypto Bar line reads 4h at the 00:01 run. Crypto 4h bars close at 4:00 PM, 8:00 PM, 12:00 AM, 4:00 AM, 8:00 AM, and 12:00 PM PST; CME 4h bars close at 7:00 PM, 11:00 PM, 3:00 AM, 7:00 AM, 11:00 AM, and 2:00 PM PST. At the 22:01 run the LTC 4h setup's last closed bar was 4-8 PM, but the candle that just closed at 10 PM was the 1h bar, so the Crypto Bar line reads `Crypto Bar: 1h, 9:00 PM - 10:00 PM PT`, not 4h. When several timeframes close together (e.g. 4h/1h/30m all ending 08:00), the most significant wins. If no bar closed at the run's close instant on any consulted grid (should not happen for a :01/:31 run, since a 30m bar always closes), fall back to picking among the checkers' `report_bar`s rather than emitting a wrong Bar line. It sits between the state lines and the position blocks. Omit the Crypto Bar section when no bar resolved and no setup reports one. The window is the displayed timeframe's bar (a 1h close reads `Crypto Bar: 1h, 1:00 PM - 2:00 PM PT`, a 4h close reads `Crypto Bar: 4h, 7:00 AM - 11:00 AM PT`, a 1d close reads `Crypto Bar: 1d, 3:00 PM - 2:00 PM PT`, a 1w close reads `Crypto Bar: 1w, 11/22-29, 4PM PT` (special case, Nov 28: numeric dates, the time once, ':00' dropped; a week spanning months reads `11/29-12/6, 4PM PT`; a crypto week runs Sunday to Sunday); a 30m close with no larger bar reads `Crypto Bar: 30m, 1:30 PM - 2:00 PM PT`). The grids: MES uses the ET session grid (1d closes 17:00 ET, 1w closes Friday 17:00 ET, 4h closes 22:00/02:00/06:00/10:00/14:00/17:00 ET); crypto uses the UTC grid (1d closes 00:00 UTC, 1w closes Monday 00:00 UTC, 4h closes 00:00/04:00/08:00/12:00/16:00/20:00 UTC). The checkers still output `report_bar` (`{timeframe, window}`) for their own bars, but the monitor's Bar line no longer comes from it. The Crypto Bar line alone never makes a report: a bar closing with no trigger is deliberately silent. Crypto's spot-to-perp basis no longer rides on the Bar line; it goes to the run log (the spot rule is settled).
- **Permutations:** one exit + one in progress (two state lines, closed block then in-progress block); multiple exits only (one state line, closed blocks); multiple in progress only (one state line, in-progress blocks); multiple exits + multiple in progress (two state lines, all closed blocks then all in-progress blocks); one exit only; one in progress only; waiting only (one state line, waiting blocks); waiting plus exits and/or in progress (three state lines, closed blocks then in-progress blocks then waiting blocks); skipped only (one state line, skip blocks); skipped plus any of the above (four state lines at most, skip blocks after the waiting blocks); in error plus any of the above (five state lines at most, error blocks after the skip blocks). A report with positions carries the Bar line between the state lines and the blocks; a report with events carries the Events section after the blocks. Neither exits nor in progress nor waiting means no report at all, the monitor stays silent — except when a venue is not ok (see the health line rule above).
- **ERROR (Nov 26, the user's word: expiry goes to SKIP, retryable failures get an ERROR line).** Things that failed this run in a way that needs attention but are not skips render as an ERROR item: a retryable entry failure (`Entry failed (attempt 2 of 3): gateway 403, retrying next run`), a limit placement failure that will retry, a pairing refusal (`Pairing refused (chart_feed/anchor mismatch); not arming`), and a market-close trigger (`Triggered at market close; manual entry required`). An ERROR item is a state line (`**ERROR:** Ticker direction`) plus a block after the skip blocks, in the same shape as a skip block (Trigger / Target-if-any / Current-if-any / Reason). It is a report-time category only: the setup status is unchanged (a retryable failure stays `trigger_retry`; a pairing refusal or market-close stay `watching`). An ERROR item is never also in WAIT: a retryable failure is `trigger_retry` (not `watching`), a retryable limit placement has no order yet (the limit WAIT branch requires one), and a pairing refusal or market-close trigger skips the line WAIT append (the append checks for an ERROR item first, Nov 28). A down or blind venue shows only in the health line (status + "since" time); the detail stays in the run log. Entries and closes have no ERROR item: an entry renders as a LIVE block, a close as a closed block. The reporting-culture rule stands: these still always report. The Trade Monitor chat is the home for the compact report; no monitor output goes to the main chat (see the Delivery rule).
- **Reporting culture — speak by default, silent only when everything is verifiably normal.** Silence is a claim, not an absence: a quiet run asserts every dependency was reachable, every bar was fresh and complete, every setup was evaluated, and nothing changed. If the system cannot make all four claims, it speaks. Always report: any dependency unreachable or stale (every run it stays so); any status change, in any direction; any setup expiring (`max_wait`); any order placed, filled, failed or refused; any `chart_feed` or `anchor_check` refusal; any bar skipped as truncated; any position open (every run); any setup archived to `completed/`. Deliberately silent: `no_trigger` on a complete bar; no new bar since the last run; a bucket still forming.
- While a trade is live (`in_trade`), the monitor posts the compact report on every run. A live trade is never silent.
- When a trade closes (TP, exit, or any other way), the monitor posts the compact report with the state lines first.
- **Delivery (Nov 26).** All monitor output goes to the Trade Monitor chat only: the full Format 1 report, the heartbeat, and every entry/close/skip/failure notification. Main chat gets nothing from the monitor. (This replaces the old main-chat one-liner rule: on Nov 26 the LTC entry notification went to main chat instead of the Trade Monitor chat, and the user corrected that it belongs in the Trade Monitor chat.)
- These are directed deliveries: a compact report while a position is open and a close report must be posted on every applicable run. They are not routine reports to suppress.
- Every failed entry attempt goes to the Trade Monitor chat with setup id, attempt N of 3, the error, and what happens next. The final failure is reported the same way, noting the setup gave up and can be re-armed.

**Daily heartbeat.** Silence cannot be distinguished from a dead monitor: three quiet days look identical whether the job is healthy or crashed. Once a day, at the **20:01 PT** monitor run, the monitor emits a one-line heartbeat to the Trade Monitor chat, even if that run would otherwise be silent. The line is: `Heartbeat: alive, N watching, M in trade` — with N and M replaced by the actual counts. If nothing is watching and nothing is in trade, it reads `Heartbeat: alive, 0 watching, 0 in trade, nothing to report`. When IBKR is paused (the ignore-ibkr flag is set), the counts reflect Bitunix only and the line appends `, IBKR paused` (e.g. `Heartbeat: alive, 1 watching, 0 in trade, IBKR paused`). If the 20:01 run already has a report (a position is open, an event fired), the heartbeat is a separate one-line message alongside it. Hour moved to 20:01 PT Nov 25 (the user, from 08:01 PT). Purpose: the heartbeat makes no-news meaningful — a quiet day with a heartbeat is a healthy monitor, a quiet day without one is a dead one.

---

## 5. Bitunix (crypto futures)

**Sizing.** Margin in USDT plus a qty in base coin. The UI's Cost field is the margin. $5 margin at 5x is ~$25 notional, qty 0.0004 BTC. Check the venue minimum — `BTCUSDT` `minTradeVolume` is 0.0001 BTC; a $5 *notional* order would be below minimum.

**Leverage and margin mode are account-level.** Always set from the setup file, never hardcoded, never assumed from the UI. A setup that does not declare its own `leverage` or `margin_mode` inherits the global Bitunix default from `hidden_files/bitunix-defaults.json` (Nov 26: `{"leverage": 5, "margin_mode": "CROSS"}`); the monitor reads that file once at startup, the same way it reads the ignore-ibkr flag, and never creates, deletes, or writes it. If the file is missing or unparseable, there is no default and only what the setup declares is set. Setup-level always wins, per field. Read first, set only what differs, then verify — `change_margin_mode` fails when a position or order is open on the symbol, and the account is usually already in the required state. If a set fails because a position is open, proceed with the account's current values and note the mismatch in the report rather than failing the entry (§4 step 4). The default never changes a live position's leverage: a symbol with an open position keeps its leverage until it closes, and the default applies to its next entry.

```
POST /api/v1/futures/account/change_margin_mode
     {"marginMode":"CROSS","symbol":"BTCUSDT","marginCoin":"USDT"}
POST /api/v1/futures/account/change_leverage
     {"symbol":"BTCUSDT","leverage":5,"marginCoin":"USDT"}
GET  /api/v1/futures/account/get_leverage_margin_mode?symbol=BTCUSDT&marginCoin=USDT
```

**Entry is market, not limit.** A limit at the triggering close would fill on the way down anyway and could miss the move if price runs away. Market order carries no `price` field and no `effect` field.

**Limit entry (Nov 25): a limit order is a third entry type.** When the setup has `limit_price` and no `line`, place a LIMIT order at creation time (on the user's word), not a market order:

```
POST /api/v1/futures/trade/place_order
     {"symbol":"BTCUSDT","side":"BUY","tradeSide":"OPEN","orderType":"LIMIT",
      "price":"<limit_price>","qty":"<size>","effect":"GTC",
      "tpPrice":"<target>","tpStopType":"MARK_PRICE","tpOrderType":"MARKET"}
```

`price` is required for a LIMIT order; `effect: GTC` is the default (good till cancelled) and is set explicitly so the order survives to `max_wait` (48h by default). The TP attaches via the `tpPrice` fields on the same call, same as a market entry; only include them if the setup has a target. A stop attaches the same way (`slPrice`/`slStopType`/`slOrderType`), or after entry via the TP/SL endpoint. **Margin is reserved when the order is placed, not when it fills** — the limit order holds its margin while it waits, same as a market entry. A limit fills on an intraday touch (a wick can fill it); that is the pullback strategy, different from the close-based trigger by design.

**Line-limit entry (Dec 9).** The entry order is a LIMIT order like a plain limit, except the price is the line's value at the current (forming) bar, supplied by the checker as `line_limit_price` (the ray value at the bar's open, rounded to 4 decimals), not a fixed `limit_price`. The order is placed at that price on creation (pairing check, placement guard, position cap, and account state first, same guards as a market entry). When a new bar opens, while the order is still open, the monitor compares the checker's new `line_limit_price` to the stored `line_limit_price`: if it differs, the order is cancelled and re-placed at the new value (cancel + replace; there is no modify endpoint), under the line-limit replacement guards (Dec 10, polymorphic replacement): the TP guard measures the new limit price, not the current price; the old order's state is verified first (a filled order means in_trade, a gone order means place from scratch); no cap check, since a move opens no new position. If the new price is past the target, the setup closes past-target and the old order is cancelled with it. If the re-place fails after a successful cancel, the order id and stored price are cleared so the next run retries placement from scratch. The order's price on the exchange is always the line's value at the current bar; the setup file's `line_limit_price` is the record of it. Fill detection and max_wait expiry are the same as a plain limit entry (cancel the open order on expiry). Bitunix only.

**Fill detection (limit entry, in `watching`).** The monitor checks the limit order's status each run:

```
GET /api/v1/futures/trade/get_order_detail?orderId=<order_id>
```

`status` is `NEW_` (pending; note the trailing underscore — the docs say `NEW` but the API returns `NEW_`) or `PART_FILLED` (partially filled) → still waiting, report as waiting. `FILLED` → the position is open: read the fill price from the position's `avgOpenPrice` (`GET /api/v1/futures/position/get_pending_positions`), record it in `entry_price`, seed the exit watermark, and set `in_trade`. `CANCELED` → the order was cancelled or rejected on the exchange: report it, mark the setup `trigger_failed`, do NOT retry automatically. **Quirk:** `get_order_detail` does not return the TP fields for a pending limit order (`tpPrice` reads null) even when the TP is attached. Verify the TP attachment via `get_pending_orders` instead, which shows `tpPrice`, `tpStopType`, and `tpOrderType` on the order itself. The pending TP/SL orders (`get_pending_orders` under `/tpsl/`) only show TP/SL orders bound to an open position, so a limit order that has not filled yet will not appear there — that is expected, not a missing TP.

**Cancelling a limit order (max_wait expiry).** When `max_wait` elapses without a fill, cancel the limit order on the exchange, then set `expired`:

```
POST /api/v1/futures/trade/cancel_orders
     {"symbol":"BTCUSDT","orderList":[{"orderId":"<order_id>"}]}
```

A successful cancel response does not guarantee the cancel took (the docs say so explicitly). Verify by re-reading the order detail: the status must read `CANCELED`. Do NOT leave a live limit order on the exchange for an expired setup.

**Take-profit attaches to the entry order:** `tpPrice`, `tpStopType: MARK_PRICE`, `tpOrderType: MARKET`. The attached TP is bound to the position, not a separate pending order — while a short was open with a TP attached, `get_pending_orders` returned empty. Closing the position removes the TP; there is nothing separate to cancel. The exit flow still calls cancel on pending orders first as a safety net, but expect a no-op.

**Stop-loss: attach at entry or after the fact.** A stop can ride on the entry order the same way as the TP (`slPrice`, `slStopType: MARK_PRICE`, `slOrderType: MARKET`). Or attach it after the position is open, which is how you set a stop a fixed distance from the actual fill: place the market entry first, read the fill (`avgOpenPrice`) and `positionId` from `get_pending_positions`, compute the stop price, then call the TP/SL endpoint:

```
POST /api/v1/futures/tpsl/place_order
     {"symbol":"BTCUSDT","positionId":"<from get_pending_positions>",
      "slPrice":"<fill minus distance>","slStopType":"MARK_PRICE",
      "slOrderType":"MARKET","slQty":"<position qty>"}
```

At least one of `tpPrice` or `slPrice` is required, and at least one of `tpQty` or `slQty`. For a stop only, pass just the `sl*` fields. The stop is bound to the position via `positionId` — verify it in `GET /api/v1/futures/tpsl/get_pending_orders?symbol=BTCUSDT`, which shows `slPrice`, `slStopType`, `slOrderType`, `slQty`. When the position closes the stop goes with it; there is nothing separate to cancel. **No OCA groups on Bitunix.** The TP and the stop are both bound to the same position, so when one fires and closes the position the other is removed with it. That is the Bitunix equivalent of OCA, and it works because both exits are tied to the position, not to each other. **Bitunix is the simpler venue for exits.** The TP and stop are properties of the position, not separate orders to link: attach them at entry or after the fact, with no bracket, no OCA group, and no cancel-and-replace to link them. IBKR is the fiddly one — its TP and stop are standalone orders that must be explicitly linked into an OCA group (bracket at entry, or `isSingleGroup` after entry). Do not apply IBKR-style OCA to Bitunix, and do not expect Bitunix-style position-bound exits on IBKR. Verified live Nov 24: long 0.0004 BTC at 59045.2, stop 58945.2 attached after the fact via the TP/SL endpoint, order 3836210359554020760. **Adding or changing an exit after the fact:** modify the existing TP/SL order rather than placing a second one. `POST /api/v1/futures/tpsl/modify_order` with the `orderId` and the full set of fields for both exits (re-assert the side you are keeping, so it is not cleared): `tpPrice`, `tpStopType`, `tpOrderType`, `tpQty`, `slPrice`, `slStopType`, `slOrderType`, `slQty`. A successful response does not guarantee the change took — always verify by re-reading `GET /api/v1/futures/tpsl/get_pending_orders`. Verified live Nov 24: the same order 3836210359554020760 was modified to add TP 59400 alongside the stop 58945.2, and the re-read confirmed both prices, types, and quantities on the one order.

**Exit is close-based and executed by the watch**, not an exchange stop. On a close below the exit level (long) or above it (short): cancel any pending orders for the symbol, then close at market. The exit level is a price, or a line: for a line exit, the level is the line value at that bar, computed from the exit line's anchors and slope per bar of the exit timeframe. **The `side` in a CLOSE order is the position's side** — verified live Nov 25: the BTC long (position side BUY, entry 59263.3) closed with side BUY + `tradeSide: CLOSE` + `positionId`; a short closes with side SELL. An earlier monitor-body wording (close with the side opposite the position) was wrong.

Long (position side BUY):

```
POST /api/v1/futures/trade/place_order
     {"symbol":"BTCUSDT","side":"BUY","tradeSide":"CLOSE","orderType":"MARKET",
      "qty":"<position qty>","positionId":"<from get_pending_positions>"}
```

Short (position side SELL): the same call with `"side":"SELL"`.

`positionId` is required for `tradeSide: CLOSE`. Position mode is **HEDGE**, so every order carries `tradeSide` (`OPEN` / `CLOSE`). Note: Bitunix order history records the *execution* side, so a closed long shows `side: SELL` in history even though the submitted close was `side: BUY` + `tradeSide: CLOSE`. Do not "correct" the submission to SELL based on the history readout; the docs' direction table (position side on CLOSE) is the submission contract.

**Data source for triggers/exits is SPOT, not the venue's futures (standing rule, Nov 25).** Crypto triggers and exits evaluate on spot prices, the price the user charts on TradingView (BTCUSD), because his lines are drawn on spot. The venue (Bitunix futures) is used only for execution (entry/exit orders) and position/P&L, never for the trigger decision. A futures-spot basis (~$52 on Nov 25) flipped a trigger once: the 08:00 UTC Nov 25 bar closed 59400.0 on Bitunix futures (over the line at 59371.0) while spot closed 59347.8 (under the line), so the monitor entered a long the user's chart never confirmed. Spot source is Bitunix spot itself (`https://openapi.bitunix.com`, `/api/spot/v1/market/kline/history`, interval in numeric minutes, `ts` an ISO string, closed bars only). Yahoo Finance was retired Nov 25: it runs ~$85 below Bitunix spot (mean -85.00 over six 4h closes, max -89.21), and the drift varies within one bar (high -78.59, low -42.95), so no offset can reconcile it. There is no fallback feed. The execution venue's own tickers/klines/depth/funding are still used for orders and positions. Polling at candle close is sufficient; no WebSocket unless real-time is wanted later.

**Perp exception (Dec 2).** A setup may declare `"bar_source": "perp"` when the symbol has no Bitunix spot (XAGUSDT: the spot kline and last-price endpoints both return `{"code": "2", "msg": "result.parameter.error"}`). A perp setup evaluates trigger and exit on the Bitunix futures klines from the fapi host (`https://fapi.bitunix.com/api/v1/futures/market/kline`, string intervals `30m`/`1h`/`4h`/`1d`/`1w`, `time` in ms, code the integer `0`), the chart the user watches (TradingView `XAGUSDT.P`, chart feed `BITUNIX:XAGUSDT.P`). The perp bars normalize to the same shape as spot bars, so trigger evaluation, exit evaluation (including the missed-bars walk), and `--anchor-check` all work unchanged. Spot is the rule; perp only for a setup that declares it, with the user's approval. Never infer the source from the symbol or the chart feed, and never silently fall back from one source to the other. No other feed: never Yahoo, never the execution venue's futures bars relabeled as spot.

**Checker.** `~/workspace/bitunix/check_setup.py <setup.json>` prints one JSON object: `trigger` / `past_target` / `no_trigger`, last closed bar, close, line value, gap, target, current price, forming-bar line, plus `exit_price` / `exit_hit` when the setup has an exit, plus `report_bar` (`{timeframe, window}`) for the monitor's Bar line — the most significant timeframe whose bar closed at the bar the block is about (1w > 1d > 4h > 1h > 30m, UTC grid), see §4. A market-entry setup (no line) reports `no_trigger` with a note and still evaluates the exit. A limit-entry setup (`limit_price`, no line) reports `no_trigger` with a note ("limit-price entry; no trigger to evaluate") and still evaluates the exit; the monitor, not the checker, detects the fill by querying the order status (`get_order_detail`). A line-limit setup (`line_limit`) reports `no_trigger` with `line_limit_price` (the ray value at the current bar's open, rounded to 4 decimals) and a note ("line-limit entry; no trigger to evaluate"), and still evaluates the exit; the monitor places the limit at that price and moves it when a new bar opens. A price-entry setup (`trigger_price`, no line) evaluates the newest closed bar on the trigger timeframe: long triggers on a close above `trigger_price`, short on a close below it, with past-target applying the same as a line trigger. `price_source` is `"bitunix_spot"`, or `"bitunix_perp"` for a perp setup. The checker is interval-aware (30m, 1h, 4h, 1d, 1w; native spot intervals) and errors loudly on an unsupported timeframe, never silently evaluating 1h. Public market data only. **Bar counting (Nov 25, verified, not changed):** the Bitunix checker computes the line value from timestamp hours, which is correct here because crypto trades 24/7 with no gaps — spot 1h, 30m, and 4h bars are continuous (verified: 200 bars each, no missing intervals), so hours equal bars. It was verified, not changed, in the Nov 25 bar-counting fix; the IBKR checker is the one that needed the fix. **1d triggers (Nov 25, verified live):** the checker already accepts 1d (native spot interval "D"). Verified on a throwaway short setup: the last closed 1d bar (Nov 24, close 59827.26), the line value (61295.8), and status `trigger` were all correct, and the anchor check passed on real 1d anchors. No code change was needed on Bitunix for 1d. Crypto is 24/7, so the market-close rule never applies and a 1d trigger can auto-enter normally. **Decoupling (Nov 25):** the setup may carry `line_timeframe` (the line's timeframe) separate from `timeframe` (the trigger timeframe). The entry line is verified on the line timeframe, and the line value at a trigger close is computed with the line timeframe's seconds (timestamp math is exact for crypto, so the interpolation is a straight fractional bar index). The 1d line rule is enforced here too: a 1d trigger with a line below 4h is refused (line triggers only; it does not apply to a line-limit entry). **Price exit walks missed bars (Nov 25 fix):** the price exit now walks all missed bars in order, like the line exit and the IBKR price exit. It fires on the first missed bar whose close is beyond the level, and reports that bar as the exit bar. Before this fix it checked only the last closed bar, so a level that broke on an earlier missed bar and recovered by the last bar was missed; the skill's §4 statement "exits walk all missed bars in order" is now true for every exit on both venues.

### Signing

No vault connector — Bitunix signs every private request with a per-request SHA256 signature that Muse cannot reproduce on egress. A signing helper runs on hobby-vm, where the secret lives and never leaves.

```
sudo -u apps /opt/bitunix/bitunix.py METHOD PATH [--params k=v...] [--data '{...}'] [--public]
```

- Signer: `/opt/bitunix/bitunix.py` (local copy `~/workspace/bitunix/bitunix.py`)
- Credentials: `/opt/bitunix/credentials.json` (0600, apps:apps). The user filled it in himself; the secret never passes through chat. Key is Trade-only, withdrawals off. IP list left empty because the Muse VM egress IP rotates; hobby-vm's static IP is `<your-static-ip>` and can optionally be whitelisted.
- `sign = SHA256(SHA256(nonce + timestamp + apiKey + queryParams + body) + secretKey)` — nonce is 32 random alphanumerics, timestamp in ms, queryParams sorted ascending by ASCII key and concatenated key+value, body is compact JSON with all spaces removed. Empty credentials exit 2.
- Docs mirror: `github.com/mydcc/cachy-app/docs/bitunix-api`. Official demo: `github.com/BitunixOfficial/open-api`.
- Revocation: delete the API key on Bitunix, or delete the credentials file.

**No demo/paper mode has been found on Bitunix. Every order there is real money.**

---

## 6. IBKR (index futures)

**Sizing is point-based:** target in points, size in contracts. Defaults confirmed Nov 24: 1 /MES contract, 48h max wait, fill at the next open after the triggering close. The next-open fill is rarely used — they don't usually trade the open — so no mechanism is specified for it yet.

**No stop-loss by default** unless the user asks for one on that trade. The design must allow attaching a stop later.

**Progress dispatcher is mandatory once in a trade:** every 30m, price vs entry, distance to target and exit level, running P&L. Optional per setup: warning criteria (trade not performing immediately but levels holding) and exit criteria (e.g. a 1D close below support).

**Paper first. No live IBKR order until the paper flow is proven.**

### Gateway

Client Portal Gateway on hobby-vm: `/opt/ibkr-gateway`, systemd `ibkr-gateway.service` (user apps, `Restart=always`, 256m heap), listening `0.0.0.0:5000`.

**Operate via hobby-vm `localhost:5000` directly.** The Tailscale Serve URL (`https://<your-tailnet-host>:8443`) returns empty replies from the Muse VM even though the gateway is fine. Unauthenticated endpoints return 401 with an empty body, not JSON.

**SSH config is ephemeral on the Muse VM.** The agent runs as root, so `ssh hobby-vm` reads `/root/.ssh/config`, which VM replacements wipe (three times on Nov 25). The persistent copy is `~/.ssh/config`. Before any SSH to hobby-vm in a monitor run, check `/root/.ssh/config` exists; if it is missing, restore it with `cp ~/.ssh/config /root/.ssh/config` and retry. A guard cron (`ssh-config-guard`, hourly) also restores it if it goes missing. Do not change the SSH proxy or the host config.

The market data snapshot can go stale while the gateway stays authenticated: price fields come back empty and the `_updated` timestamp freezes. The gateway, orders, and ledger still work; only the live price feed drops. A working TP order lives on IBKR's servers, so it still fires even when the snapshot is blank.

### Order flow

1. `GET /iserver/accounts` — **required before any order operation.** Confirms `isPaper: true` and the selected account.
2. Resolve the contract:
   - `GET /iserver/secdef/search?symbol=MES` → underlying, conid `362673777`
   - `GET /iserver/secdef/info?conid=362673777&secType=FUT&month=DEC26&exchange=CME` → front month, conid `815824257` (MES Dec 18 '26, multiplier 5)
3. `POST /iserver/account/{accountId}/orders` with
   `{"orders":[{"conid":815824257,"orderType":"MKT","side":"BUY","tif":"DAY","quantity":1}]}`
   The bare JSON array from current official docs is rejected by this Apr 2023 build (400, "Missing order parameters"). **The `{"orders": [...]}` wrapper is required.**
4. A response with `id` / `message` / `messageId` is a reply challenge: read the message, then `POST /iserver/reply/{replyId} {"confirmed":true}`. Expect possible chained replies.
5. Status: `GET /iserver/account/order/status/{orderId}`.
6. **Verify closes via the ledger** (`GET /portfolio/{accountId}/ledger`), not the positions snapshot — `GET /portfolio/{accountId}/positions/0` serves a stale snapshot on this build and showed a long after it had been closed. A non-zero `unrealizedpnl` in the ledger confirms a position is open; a flat account shows 0.0.

### Bracket (entry time)

**IBKR only.** Bitunix is different: its TP attaches to the entry order and is bound to the position, and its exits are close-based and executed by the watch, not exchange stops (see §5). There are no brackets or OCA groups on Bitunix. Everything below in this subsection and the OCA group subsection applies to IBKR only.

**IBKR entries use a bracket when the exits are known at entry.** Submit the entry plus the TP and the stop as **one payload** (a single POST with all three orders in the `orders` array). Each child order carries `parentId` set to the entry's `cOID` (a client-assigned order ID you choose for the entry). IBKR links the children into an OCA group automatically (they come back with a shared `ocaGroupId`), so when one exit fills the other is cancelled.

A setup with no stop still uses a bracket: entry plus TP only. A setup with no TP still uses a bracket: entry plus stop only. The bracket is the entry mechanism, not an optional add-on.

**Limit entry (Nov 25): the bracket's parent is a limit order.** For a limit-entry setup, the bracket is the same shape as the market-entry bracket, with the entry order type changed from MKT to LMT and the tif changed from DAY to GTC:

```
POST /iserver/account/{accountId}/orders
     {"orders":[{"conid":815824257,"orderType":"LMT","side":"BUY",
                 "price":7100,"tif":"GTC","quantity":1,"cOID":"<entry>"},
                {"conid":815824257,"orderType":"LMT","side":"SELL",
                 "price":7225,"tif":"GTC","quantity":1,"parentId":"<entry>"}]}
```

The entry is LMT at `limit_price`, tif **GTC** (not DAY — a DAY order dies at the close and the setup can wait up to `max_wait`, 48h by default). The TP is a limit child order (closing side, price = target, tif GTC, parentId = entry cOID), included only if the setup has a target. The stop is a STP child (closing side, price = stop in the `price` field, tif GTC, parentId = entry cOID), included only if the setup has a stop. Do NOT use `ocaGroup`/`ocaType` (ignored; combined with children throws IndexOutOfBoundsException). The children are inactive until the entry fills. Confirm any reply challenge via `POST /iserver/reply/{replyId}` `{"confirmed": true}`, same as the market entry bracket. Record the entry order ID in `order_id` and the TP order ID in `tp_order_id`, same as a market entry.

**Fill detection (limit entry, in `watching`).** The monitor checks the entry order's status each run: `GET /iserver/account/order/status/{orderId}`. When the status reads `Filled`, the position is open: record the fill price from the order's `average_price` in `entry_price` (it can be better than the limit price), seed the exit watermark to the open of the last closed bar on the exit timeframe at fill time, and set `in_trade`. The TP is already attached as a bracket child; do NOT attach a TP after the fill. If the order status reads cancelled or rejected, report it, mark the setup `trigger_failed`, and do NOT retry automatically. When `max_wait` elapses without a fill, cancel the entry order via the gateway (`DELETE /iserver/account/{accountId}/order/{orderId}`), verify it is cancelled by re-reading the order status, then set `expired`. Do NOT leave a live limit order on the exchange for an expired setup.

### OCA group (attaching a stop after entry)

**the user's rule: stops attach as needed, sometimes after entry, and the TP and stop always behave as OCA.** When the stop was not known at entry, attach it post-entry AND link it to the TP via OCA using `isSingleGroup`:
- Cancel the existing exit order(s) (the TP, and any existing stop).
- Re-place the TP and the stop **together in one POST**, with **`isSingleGroup: true` on each order**. Do NOT use `ocaGroup`/`ocaType` fields — they are ignored on this build (orders come back with `ocaGroup: None`), and submitting them together with those fields fails with a gateway error (`IndexOutOfBoundsException`).
- The orders come back with a shared **`oca_group_id`** (e.g. `oco-1895181931`), confirming they are linked. When one fills, IBKR cancels the other automatically.

This is the mechanism that makes "attach a stop as needed, always OCA" work. The bracket (§ above) is for when the exits are known at entry; `isSingleGroup` is for when a stop is added after entry. Either way, the TP and stop end up in one OCA group. Verified live Nov 24: TP 1895181931 + stop 1895181932 share `oca_group_id` `oco-1895181931`.

### Take-profit (fallback: trade already entered without a bracket)

If a trade was entered without a bracket (e.g. the Nov 24 /MES test, entered before the bracket rule), the TP is a **separate limit order** (closing side, `GTC`) placed after the entry fills. Place it standalone and verify it is `Submitted` via order status. It is **not tied to the position**: if the position closes another way first, cancel the TP order, or it will open the opposite position when it fills. **Prefer the `isSingleGroup` OCA group (§ above) over a bare standalone TP** whenever a stop is also present, so the two exits cancel each other.

### Stop-loss (fallback: trade already entered without a bracket)

If a trade was entered without a bracket, a stop is a separate order too, placed after the entry fills. Use `orderType: "STP"`, `side` opposite the position, and the stop price in the **`price`** field — `auxPrice` alone is rejected ("Invalid order price fields"). Placing a stop triggers a reply challenge (a risk warning about stop orders); confirm it with `POST /iserver/reply/{replyId} {"confirmed":true}`. The stop shows status `PreSubmitted` (description "Order Submitted") rather than `Submitted` like a limit order — IBKR holds it server-side until the stop price is hit, then it becomes a market order. Verify the `stop_price` field matches. **Prefer the `isSingleGroup` OCA group (§ above) over a bare standalone stop** whenever a TP is also present, so the two exits cancel each other. A bare standalone stop is **not linked to the TP via OCO**: if one fills, cancel the other manually, or it will open the opposite position when it triggers.

### Session

- **Session timeout is ~5-6 min of inactivity (IBKR docs), not midnight.** The ~20-30 min the user saw is detection lag: the session dies at ~5-6 min idle and the next API poll (monitor every 30 min) is the first to notice. The gateway process staying alive does not preserve the session; it is server-side at IBKR.
- **Keep-alive (built Nov 25):** `ibkr-tickle.service` (systemd, on hobby-vm) runs `/opt/ibkr-gateway/tickle.py`, which POSTs `/v1/api/tickle` with `{}` every 60s and logs the embedded authStatus. On soft expiry (connected:true, authenticated:false) it tries one `POST /iserver/auth/ssodh/init {"publish":true,"compete":true}`, then re-checks. On connected:false it logs that manual browser re-login is needed. Tickle prevents expiry only; it does not revive an expired session.
- **Re-auth required after midnight, daily.** Even with tickling, the session ends at the midnight regional reset (~01:00 maintenance). The user re-auths once a day from his desktop. One session per username; logging into TWS/web/mobile with the same username kills the gateway session.
- Login must be done from a **desktop browser**. iOS Safari fails repeatedly (`CP_LOGIN_FAILED`, "Access Denied", no 2FA challenge) even with correct credentials, and the Dispatcher download popup blocks it. Match the login page's Live/Paper toggle to the account in use.
- IBKR maintenance windows can make Client Portal flaky.
- Heavier unattended route, not built: IB Gateway plus ibg-controller (IBC retired Sep 1, 2026).

### Monitoring

IBKR positions are fully monitored by `trading-monitor` (§4): trigger evaluation, bracket entry, exit, and in_trade progress + close detection. The monitor also confirms IBKR connectivity each run (`GET /iserver/accounts`); a 401 means the session expired and is reported as unreachable, not retried. Connectivity is checked first, before any exits or in-progress positions, and an unreachable venue's checks are skipped for that run.

### Checker (market data)

`ibkr/bin/check_setup.py <setup.json>` prints trigger / past_target / no_trigger plus exit_price / exit_hit, direction-aware (long triggers on a close above the line, short on a close below it). Same log-scale line math as the Bitunix checker. A market-entry setup (no line) reports `no_trigger` with a note and still evaluates the exit. A limit-entry setup (`limit_price`, no line) reports `no_trigger` with a note ("limit-price entry; no trigger to evaluate") and still evaluates the exit; the monitor, not the checker, detects the fill by querying the order status. A price-entry setup (`trigger_price`, no line) evaluates the newest closed bar on the trigger timeframe: long triggers on a close above `trigger_price`, short on a close below it, with past-target and the market-close flag applying the same as a line trigger. It also prints `report_bar` (`{timeframe, window}`) for the monitor's Bar line — the most significant timeframe whose bar closed at the bar the block is about (1w > 1d > 4h > 1h > 30m, ET session grid), see §4. **Bar counting (Nov 25 fix):** the IBKR checker counts actual bars from the gateway history, not timestamp hours. The line value at a bar is `anchor2_price * exp(slope * N)` where N is the number of bars with open in (anchor2, target] — the anchor bar excluded, the target bar included. The history fetch must cover the anchor: the checker reuses the already-fetched bars when they cover it and escalates the period (1h: 5d, 10d, 1m, 3m; 30m: 1d, 3d, 5d, 10d, 1m; 4h counts buckets aggregated from the covering 1h bars) only when the anchor is outside the fetched window. If even the longest period does not reach the anchor, it errors loudly rather than counting from a truncated history. The forming-bar line counts the same way plus 1 for the forming bar itself. The exit line uses the same counting on the exit timeframe, for each missed bar.

**Interval-aware (Nov 24).** The checker fetches the native interval each part of a setup needs. The setup declares its trigger timeframe (`timeframe`, default "1h") and its exit timeframe (`exit.timeframe`, default = trigger timeframe). The gateway has no native 4h interval, so 4h bars are aggregated from 1h bars. **Trigger is generic within a whitelist (Nov 25):** `TRIGGER_TIMEFRAMES = ("30m", "1h", "4h", "1d")` in the checker, with `TRIGGER_BAR_SECONDS` per entry. Each branch only fetches its bars and finds the last closed bar; the line math and status are shared. To add a timeframe, add it to both constants and a branch that sets the closed bar, its open, the bar identity, and the recent-bars list. **30m exit (added Nov 25):** the gateway's history endpoint ignores `bar=30m` (and `bar=5m`/`15m`) for intraday periods and returns finer bars instead (1m for period=1d, 2m for 3d, 3m for 5d, verified Nov 25), so the checker fetches the fine bars and aggregates them into clock-aligned 30m buckets (:00/:30). The 17:00-18:00 ET halt leaves two empty buckets, which are simply absent; the newest closed bucket is taken from the data, never computed by clock. Exit timeframes supported: 30m, 1h, 4h. **1d triggers (Nov 25, built):** the checker uses native daily bars (`bar=1d`), session-aligned (bars open 18:00 ET, ~300 rows / ~14 months back). The daily close is the SETTLEMENT (MES 4:00 PM ET, crude 2:30 PM ET), not the 5:00 PM ET session close — verified Nov 25 (daily close 7195.75 vs session close 7187.50). The 1d trigger therefore evaluates on the settlement close. A bar is closed once its session has ended (17:00 ET the day after it opens). The line is counted by actual 1d bars (covering_1d, periods 1y/2y), never timestamp hours. **1d trigger line rule (Nov 25, enforced in code):** when the trigger is a 1d close, the line must be on 4h or higher (4h, 1d, or 1w). A 1d close breaking a 1h or 30m line is noise; the line has to be a real trend. Enforced at setup creation: a 1d trigger with a line below 4h is refused by the checker (error, not evaluated), in both `main()` and `--anchor-check`. **Native 4h bars (Nov 25, tested, NOT switched):** the gateway serves `bar=4h` (1000-row cap, ~5.5 months), but the bars are on a UTC grid (00:00/04:00/08:00/12:00/16:00/20:00 UTC) with a partial session-start bar at 18:00 ET, and do NOT align to the ET session grid (18:00/22:00/02:00/06:00/10:00/14:00 ET). The alignment check (native 4h OHLC vs aggregated 1h buckets) found 0 matches, 4 mismatches, 20 missing, so the 4h source stays as aggregated 1h bars. The 4h line cap stays at ~2 months (from the 1h history). Do not re-propose the switch without re-running the alignment check. **1h last-closed-bar fix (Nov 25):** the 1h trigger and exit branches used to compute the last closed bar by clock (`now - 1h`), which fails during the 18:00 ET hour because the 17:00-18:00 ET halt has no 1h bar (the clock-computed 22:00 UTC bar does not exist; the last closed bar is the 16:00 ET / 21:00 UTC bar). Both branches now take the last closed bar from the fetched data (the last element of the closed-only list), matching how the 30m, 4h, and 1d branches already work. **Decoupling (Nov 25):** the setup may carry `line_timeframe` (the line's timeframe) separate from `timeframe` (the trigger timeframe). The entry line is verified on the line timeframe (anchor check), and the line value at a trigger close is interpolated along the ray when the timeframes differ (see §1 line rules). When `line_timeframe` is absent it defaults to `timeframe` (coupled, unchanged). **Market-close flag (Nov 25):** when a trigger fires, the checker outputs `market_close_trigger` (true when the triggering bar's close is the session end, 17:00 ET for MES). The monitor reads it to notify for manual entry instead of auto-entering (§4 step 3). This applies to a price entry the same as to a line trigger. **Price entry (Nov 25):** a setup with `trigger_price` (no line) evaluates the newest closed bar on the trigger timeframe (30m, 1h, 4h, 1d), long on a close above the level, short on a close below it, with past-target and the market-close flag applying. The 1d line rule does NOT apply (there is no line). A 1d price trigger is allowed with no line restriction. **Settlement exception gate (Nov 25, pending the Mon Nov 30 test):** the checker implements the exception path (evaluating the forming daily bar's settlement close at 16:00-17:00 ET) but gates it on the constant `SETTLEMENT_EXCEPTION_ACTIVE = False`. The monitor must NOT use the exception path until the Nov 30 test confirms the gateway exposes the settlement in the forming daily bar. When the gate is active and a 1d trigger is evaluated on the settlement, the output carries `evaluated_on_settlement: true` and `market_close_trigger: false`.

**4h grid matches TradingView (Nov 24).** TradingView's MES 4h bars close at 3, 7, and 11 on the user's PT clock, i.e. 3pm, 7pm, 11pm, 3am, 7am, 11am PT, which is 6pm, 10pm, 2am, 6am, 10am, 2pm ET. The grid is anchored to the 6pm ET session start, NOT to midnight UTC. The checker aggregates 1h bars into 4h buckets starting at 18:00, 22:00, 02:00, 06:00, 10:00, 14:00 ET, computed in America/New_York via zoneinfo so daylight savings is handled (the ET clock times stay fixed; the UTC times shift by an hour when DST changes). Verified Nov 24 against the user's screenshot: the 22:00-02:00 ET bucket closed at 7154.25, and his chart's new 11pm PT bar opened at 7154.25. (An earlier UTC-grid build was wrong and was reverted the same night after this check.) The session break (5pm-6pm ET) means the 2pm-6pm ET bucket is partial, closing at 5pm ET with the session. The 1d close is 5pm ET; the 1w close is Friday 5pm ET. Crypto is different: it trades 24/7 on a UTC grid, so 30m bars tile cleanly into 1h/4h/1d/1w there, but that does not carry over to MES or stocks, whose sessions define their bars.

**Data source: IBKR Client Portal Gateway market data (verified Nov 25).** `GET /iserver/marketdata/history` with `outsideRth=true`, conid resolved dynamically via secdef (front month, so the checker does not break on roll; Dec26 conid 815824257, multiplier 5 from secdef/info). Market data works on this build: `mdAvailability` is `"S"`, `mktDataDelay` 0. The earlier "Chart data unavailable" was an unestablished session, not a broken build. Yahoo Finance ES=F was retired Nov 25; there is no fallback feed. The gateway history includes the forming bar; the checker filters it out and evaluates only closed bars. Verified Nov 24: the checker returns sensible trigger/no_trigger results with correct line math on both long and short test setups. Verified Nov 24 (4h): the 22:00-02:00 ET bucket closed at 7154.25 with exit_hit false against 7220, and the bucket list (06:00, 10:00, 14:00, 18:00, 22:00 ET) matches the session-anchored grid. Verified Nov 25 (gateway): last closed 1h bar 2026-11-25 18:00 UTC close 7184.5, last closed 4h bucket 10:00 EST close 7184.5, reference bucket 2026-11-24 22:00 ET close 7154.25 exact.

---

## Instrument abstraction (Dec 10)

The market facts both checkers and the monitor need live in one shared module, `monitor/lib/instrument.py` (stdlib only). Each checker (run as a subprocess) and the monitor add that `lib/` dir to `sys.path`, derived from their own file location, and `import instrument`. `instrument_for(setup)` resolves a setup's `venue` / `symbol` / `bar_source` to an Instrument, which owns: the bar grid (`current_bar_open`, `bar_close`, stable within a bar so the line-limit moves only on a new bar), the day close (`day_close`), the session (`is_in_session`), bar fetching and last price, symbol resolution, tick size, the supported close-trigger timeframes, units, venue/grid labels, and the venue's checker path.

- **CryptoInstrument** (`bitunix`): 24/7 UTC grid, 1d closes 00:00 UTC, 1w Monday 00:00 UTC; bars from spot or perp per `bar_source`; symbol direct (`BITUNIX:{symbol}`, `.P` for perp); units USDT; close triggers 30m/1h/4h/1d/1w.
- **CMEInstrument** (`ibkr`, MES): ET session grid anchored to 18:00 ET (4h aggregated from 1h); the 1d close is the settlement (MES 16:00 ET); 1w not built; symbol resolves via `resolve_front_month` to (conid, multiplier); units paper; close triggers 30m/1h only (the above-1h rule in §1 and §9, now encoded as the instrument's supported timeframes).
- Stocks and other IBKR symbols are not built: `instrument_for` raises a clear error for an IBKR symbol that is not a listed CME future.

The shared `Line` class is the one ray-math path for both checkers; the instrument's grid decides how line bars are counted (crypto by timestamp, CME by bars that printed). Execution (signing, orders, positions, TP/SL, account state) is NOT part of the instrument: it belongs to the Broker (below). A future pipeline of sequential entry conditions (e.g. a close over a trend, then a line limit on the same line) builds on this module as sequential stages; the entry types stay distinct.

## Broker abstraction (Dec 10)

Execution lives in `monitor/lib/broker.py` (stdlib only), the counterpart to the Instrument: a setup resolves to an Instrument (bars) AND a Broker (execution). Only the monitor uses it; the checkers never place orders. `broker_for(setup)` returns the venue's Broker, and the monitor's `RunContext` carries one per venue (`ctx.broker_for(setup)`); the entry/exit flows call the Broker, never a venue wrapper. The Broker owns: `place_market`, `place_limit` (price is required, no default), `cancel_order` (verified by re-reading the order), `cancel_tpsl`, `close_market`, `positions` / `find_position_for_entry` (side + qty, never `positions[0]`), `order_detail`, `read_close_fill` (the exchange fill, never the spot close), `ensure_account` (called before every new-position placement: trigger, plain limit, line limit, and a line-limit move), and `account_id`. Dry-run placement and cancel return before any exchange call. `Position` is the unified position (symbol, venue, side, qty, entry price, current price, unrealized, leverage, margin mode, position id) and is also the venue's raw row. The raw transports (the Bitunix signer and the IBKR gateway calls over SSH to hobby-vm) live in `lib/venue.py` as a per-run `VenueClient`; the `RunContext` hands its client's transports to each Broker, and the testing mocks (`--mock-checker` / `--mock-venue`) are per run on the `RunContext`, not module globals (Dec 10).

- **BitunixBroker**: signer over SSH to hobby-vm, HEDGE mode, closes bind to `positionId`, TP/SL via `tpPrice`/`slPrice` on the entry order, account state = leverage/margin mode (setup-level wins per field, else the global 5x Cross default), close fill from history positions (`closePrice` + `realizedPNL`).
- **IBKRBroker**: gateway over SSH to hobby-vm, bracket orders (TP/stop as parentId children), paper account (`ensure_account` is the account-id readiness check, no leverage enforcement), ledger as the close source of truth, close fill from the close order's `average_price` (3 attempts). While IBKR is paused it refuses to place orders and never clears the ignore-ibkr flag.

The entry types stay distinct (limits snipe at their price; market entries get in on a close). The future Entry abstraction will place orders through the Broker as sequential pipeline stages; the Broker does not assume a setup has exactly one entry mechanism.

## Entry abstraction (Dec 10)

Entry logic lives in `monitor/lib/entry.py` (stdlib only), the third abstraction after the Instrument (bars) and the Broker (execution). Only the monitor uses it. `entry_for(setup)` resolves a setup through `entry_type(setup)` (the single-entry validation stays there) to one strategy behind one interface, `watch` / `place` / `adjust` / `detect_fill`, and `process_setup` routes every watching/trigger_retry setup to `entry_for(setup).watch(ctx, setup, checker_out)`. Close triggers still run the checker in `process_setup` first; limits do not (the line limit runs it inside its Entry). The max-wait expiry cancel stays in `process_setup`. The strategies place, cancel and read through the Broker and use the shared helpers (`run_entry_guards`, `record_placement_failure`, `detect_limit_fill`), so the guards, the account-state check before every placement and before a line-limit move, and fill matching by side + qty are unchanged.

- **TriggerEntry** (`line`, `price`): a MARKET order on a close (get in quickly). A limit entry reaching it stops loudly (SetupError).
- **PlainLimitEntry** (`limit`): a limit at the fixed `limit_price`; never moves.
- **LineLimitEntry** (`line_limit`): a limit at the line's value at the current bar, cancel+replace only when the value changes (both sides rounded to 4 decimals), which happens only on a new bar; a failed re-place counts toward the 3 attempts.

`do_entry`, `process_limit_watching` and `process_line_limit_watching` are deleted; Entry places through Placement (below). A future pipeline is a sequence of Entry stages; it is not built (no new fields, single-entry rule unchanged).

## Monitor components (Dec 10)

The monitor is split into components (design: `docs/prompts/design-monitor-split-workflows.md`). The rule: the monitor decides, the components execute. `bin/monitor.py` keeps only the run loop and the per-setup dispatch (`RunContext`, `run`, `main`, `discover_setups`, `process_setup`). Everything else lives in `lib/` (stdlib only):
- `setup.py` (Store): load, save and archive (`completed/` plus images), the schema helpers (`entry_type`, `direction_of`, `stop_of`, `max_wait_expired`), the watermarks, and `SetupError`.
- `checker.py` (Checker runner): the checker subprocess, the per-run cache, and the checker mock.
- `health.py` (Health): the venue status, the run-start connectivity check, and the Bitunix defaults.
- `placement.py` (Placement): the guarded single-order execution, meaning the entry guards, the account state, the Broker call, recording the order, failure counting (3 strikes to `trigger_failed`), and fill detection.
- `exit.py` (Exit): the exit conditions (price or line exit, IBKR TP/SL legs).
- `position.py` (Position): the in-trade lifecycle (calls Exit, then close, close reconciliation, max-wait expiry).
- `report.py` (Reporter): the Format 1 report, the Bar line, and the heartbeat. Its output is byte-identical to before the split, pinned by `tests/test_report_goldens.py`.

Entry (`lib/entry.py`) keeps the strategy (which price, when to place or move) and places through Placement; it never calls the Broker directly. The rules in §1–§9 are unchanged. The only behavior change is that a limit or line-limit order now goes in at creation.

Placement at creation: after writing a plain-limit or line-limit setup, the creation flow runs `python3 monitor/place.py <setup path>`. This is a thin CLI over Placement, mirroring the checker pattern. It runs the same guards and account state as the monitor (so the 5x Cross default applies), places the limit (a plain limit at `limit_price`; a line limit at the checker's `line_limit_price`, from one checker run), and writes `order_id` (and `line_limit_price`) back to the setup. It prints one JSON result: `result` is `placed`, `not_placed`, `refused`, or `error`, with the reason. The exit code is 0 placed, 1 not placed or refused, 2 error. It refuses trigger entries (those place when the trigger fires), setups that already have an order, non-`watching` setups, and IBKR while the ignore flag exists. A guard that ends the setup (past target) leaves the file untouched for the monitor's next run. `--dry-run` places nothing and writes nothing; the monitor's testing flags (`--mock-checker`, `--mock-venue`, `--ignore-ibkr-file`, `--bitunix-defaults-file`, `--now`) are accepted for tests.

## 7. Safety invariants

1. **The setup file is the authorization.** the user defined the trigger, size, price rule, target and exit; the watch executes exactly that, conditional on the trigger. Do not invent trades he did not define, and do not widen a setup's terms.
2. **Never place a second order for a setup without the user's word.** Retries under §4 are not second orders — they are re-attempts after a *failed* placement, gated by the idempotency check. If an order or position already exists, do not place.
3. **On any placement failure, check pending orders before doing anything else.**
4. **Report every placed order** (orderId, price, qty, TP) to the Trade Monitor chat. Report every failure with the error, and **stop rather than guessing.**
5. **IBKR paper until proven.**
6. **Max 10 concurrent positions per venue** (Bitunix 10, IBKR 10; raised from 5 Nov 26, the user's word). Enforced in the entry flow (§4 step 3).
7. **No daily loss limit and no automatic kill switch** (the user's decision Nov 24). The kill switch is manual only — see §8.
8. **Blind class + no stop = uncapped downside (Nov 25, accepted).** If a position is open with no exchange-side stop and its class goes blind (bar feed unreachable or stale), the close-based exit cannot fire and there is no loss limit on that position. The user accepted this risk Nov 25 while the strategy is being built out; revisit with the kill switch (§8). Deferred, same as the kill switch.
9. **Blindness is loud.** A class whose bar feed is unreachable or stale trades nothing and is reported on every run it stays blind, with the duration. Never silently skip a blind class.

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

---

## 9. Setup creation flow

### The trade-placement guardrail

**Trades are placed only from the Trade Assistant chat.** The Trader agent (in the Trade Assistant chat) and the monitor place orders. No other chat places a trade, ever.

**The Trade Builder chat never places a trade.** The Trade Builder chat builds and verifies the trading system (checkers, skill, monitor). It does not create setups, does not place orders, and does not attach TPs or stops. If the user asks for a trade in the Trade Builder chat (or any chat other than the Trade Assistant chat), the agent there does NOT place it. It replies with a one-liner telling him to copy-paste it into the Trade Assistant chat himself (e.g. "Trades go through the Trade Assistant chat — can you copy-paste that there?") and does nothing else. It does not ask for the trade details, does not create a setup file, does not place an order, and does not forward the request to the Trade Assistant chat. He deletes his own mistakes; leave them alone.

**The Trade Monitor chat never places a trade either.** It is a reporting feed only: monitor output goes there, and nothing else happens there. If a trade request arrives in the Trade Monitor chat, that chat's agent gives the same one-liner redirect (copy-paste it into the Trade Assistant chat himself) and takes no other action. Do not auto-forward trade requests between chats.

**The Trade Assistant chat is the only place a setup is created or a trade is placed.** A setup file is created only by the Trader agent (in the Trade Assistant chat) on the user's word there, or by the monitor (which only acts on setup files that already exist). No other agent creates a setup file. The monitor's own execution of an existing setup's pre-authorized entry or close is unchanged and is not a new trade.

**Why:** the user works across many chats and has said he loses track of which chat he is in. On Nov 25, the user gave a trade instruction in the Trade Builder chat instead of the Trade Assistant chat, and the build agent placed the BTC long (Bitunix, real money, 0.0004 BTC at 60130.6). The user later said "i accidentally had trade builder make the trade, sorry." The trade is live and tracked properly, so no harm was done, but the guardrail is a single, memorable rule (trades live in the Trade Assistant chat) that makes this hard to repeat and protects against a real-money order being placed from the wrong context.

### The flow

1. **the user states the idea.** He gives the direction, the symbol, and the entry type in his own words. Examples: "long MES on a 4h downtrend break, exit 4h close below 7168" (line trigger); "long BTC now, TP 60600" (market); "buy BTC at 59500 if it pulls back, TP 60600" (limit); "long MES on a 1h close above 7200" (close-based price).

**Above-1h guardrail (Nov 27): stop him from constructing it.** Before asking for the missing pieces, check the venue and the trigger timeframe. A trigger timeframe above `1H` (`4H`, `1D`, `1W`) is allowed only on Bitunix. If the setup is for IBKR futures or stocks and the trigger timeframe is above `1H`, refuse to construct it: say plainly that above-1h close triggers are Bitunix-only for now because the 4h+ bar alignment for futures and stocks is unsolved (CME session grid vs the equities grid, and the 23/5 equities hours), and offer the `1H` or `30m` version instead. Do not create the setup file, do not ask for the other pieces, and do not place anything. This applies to the trigger timeframe (`timeframe`) only; a `line_timeframe` above `1H` is fine as long as the trigger itself is `1H` or `30m`.

2. **The Trader agent asks for the missing pieces, in ONE message, batched.** The exact questions depend on the entry type (see the table below). The category (thesis or reps) is part of the batch for every entry type. Never default it silently; if the user doesn't state it, ask. Never ask for: `max_wait` (defaults from `timeframe`: 1W → 2 months, 1D → 2 weeks, 4H/1H/30m → 2 days; an explicit `max_wait` only if the user volunteers one), `chart_feed` (read from the screenshot's symbol header), or a stop (default none; confirm only if he wants one — a single "stop or none?" is part of the batch, defaulting to none if he doesn't answer it).
3. **the user answers (and, for a line entry, sends a screenshot).** For a line trigger or a line exit, he sends a TradingView screenshot with the Ray Coordinates dialog open (it gives both anchors exactly and the `chart_feed` from the top-left symbol header). For a price entry, a limit entry, or a market entry, no screenshot is needed (there is no line); the price level comes from his message.
4. **The Trader agent creates the setup file.** It writes the JSON, runs the anchor check (for a line setup) or the equivalent validation (for a price/limit/market setup: the fields are present, the entry type is unambiguous, the target is not already past for a market/limit entry), and confirms back with the friendly setup-list format (§1) so the user can read the whole setup at a glance and correct it. The confirmation states the category.
5. **For a limit or line-limit setup, place the order at creation.** Right after writing the file, run the placement CLI as a subprocess (from `~/workspace`):
   `python3 monitor/place.py <full path to the setup file>`
   It runs the same guards and account state as the monitor (so the 5x Cross default applies), places the limit (a plain limit at `limit_price`; a line limit at the checker's `line_limit_price`, from one checker run), and writes `order_id` (and `line_limit_price`) back to the setup. It prints one JSON result; read `result`, `order_id`, `price`, and `reason` from it and report it in the same confirmation message as step 4, so the user gets one message: the setup list plus the order outcome:
   - `placed` (exit 0): the order is in; report the price and the order id.
   - `not_placed` (exit 1): the setup stays `watching`; report the reason; the monitor picks it up on its next run and retries (3 strikes to `trigger_failed`).
   - `refused` (exit 1): the setup is untouched; report the reason (e.g. IBKR paused); the monitor handles it on its next run.
   - `error` (exit 2): the setup file is untouched; report the reason; the monitor handles it on its next run.
   A guard that ends the setup (past target) leaves the file untouched; the monitor's next run applies the guard. Do not run this CLI for trigger entries (line, price) or market entries: trigger entries place when the trigger fires (the monitor), and a market entry is placed immediately by the Trader agent itself.
6. **The setup is live.** For a line trigger or a price entry, the monitor watches for the trigger close. For a limit entry, the order went in at creation (step 5) and the monitor watches for the fill. For a market entry, the order is placed immediately (on the user's word, in the Trade Assistant chat) and the setup goes `in_trade`.

**Thesis-exit guard (Dec 3, the actual fix for the BTC mistake).** Before writing the file, when the category is thesis, sanity-check the exit against the structural levels the user has named for this trade (an FVG top, the open of a large-bodied bar, a wick-rejection cluster). The guard checks against levels he names; it never invents a level from a formula. A thesis exit is too tight when it fires before price reaches the invalidation level: for a long the exit fires on a close below the level, so an exit above the invalidation is tighter; for a short the exit fires on a close above the level, so an exit below the invalidation is tighter. If the exit sits inside the chop zone well below (short) or above (long) the invalidation level (e.g. a 59,500 exit when the FVG top is 61,984), flag it to the user before writing the file: "this exit is tighter than the thesis invalidation at X, want the wider one?" One question, then proceed on his word. For a reps trade there is no guard: the tight exit is the point.

**Images attached to a trade (Dec 3).** A trade can carry chart screenshots in the setup's `images` list (see §1). The user sends a photo in the Trade Assistant chat; the Trader agent saves it next to the setup file, named `<setup-id>-<role>-<short-label>.<ext>` (role one of `creation` | `entry` | `close` | `review`), and adds the entry with `file` (the filename only), `role`, `label` (the user's words for what the image shows), and `added_at` (the full ISO-8601 timestamp of when it was attached). The label is never invented: if the user sent no words for it, ask him for the label before adding the entry. Capture rule (Dec 3, 22:09 PT): whenever the user posts a picture for a trend line setup, capture it too, save it with the trade even when the picture was already used to read anchors at creation (role `creation`). When the monitor archives the setup to `completed/`, it moves the listed images with it. Images never render in the monitor report (Dec 3, 21:51 PT: the periodic monitoring message format never changes without his word).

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
- **A setup template.** The templates below match the skill §1 schema exactly, so the agent creates the file in one write, and the user can see exactly what fields a setup carries.
- **Confirmation in the friendly format.** After creating the setup, the agent confirms with the §1 friendly setup-list format (one block, title first, one fact per line), so the user can verify it at a glance. If the anchor check fails or a field is ambiguous, the agent says so in the same confirmation message and does not arm the setup.
- **A line exit uses the same screenshot.** When the exit is a line (not a price), the same screenshot (or a second one) supplies the exit line's anchors; the agent asks for it in the same batched message, not as a separate round.

**Setup template.** The base template below carries the fields every setup has; the per-entry-type note names only the fields that differ. Together they match the skill §1 schema exactly, so the agent creates the file in one write, and the user can see exactly what fields a setup carries. `created` is a full ISO-8601 timestamp; `instrument_class`, `chart_symbol`, and the runtime fields the monitor writes are included.

```json
// Base template — every setup carries these fields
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
  "exit": {"price": 7168, "timeframe": "30m"},
  "created": "2026-11-25T16:00:00-08:00"
}
```

**Per-entry-type fields** (added to the base template; at most one entry field per setup):
- **Market:** no entry field. `chart_feed` is null, `anchor_check` is `not_applicable`.
- **Limit:** add `limit_price` (number, the limit price). `chart_feed` is null, `anchor_check` is `not_applicable`.
- **Line trigger:** add `line` (`kind`, `scale` always `log`, `anchor1`/`anchor2` as timestamp+price, `log_slope_per_bar`); add `line_timeframe` only when the line is on a different timeframe than the trigger (otherwise it defaults to `timeframe`). `chart_feed` is the feed from the screenshot (e.g. `CME_MINI:MES1!`), `anchor_check` is `ok`.
- **Close-based price:** add `trigger_price` (number, the close level). `chart_feed` is optional (recorded when the user provides it, null otherwise), `anchor_check` is `not_applicable`.
- **Line limit:** add `line_limit` (same shape as `line`: `kind`, `scale` always `log`, `anchor1`/`anchor2` as timestamp+price, `log_slope_per_bar`); add `line_timeframe` only when the line is on a different timeframe than `timeframe` (otherwise it defaults to `timeframe`). `chart_feed` is the feed from the screenshot, `anchor_check` is `ok`. The monitor writes the runtime `line_limit_price` (the current limit price) as it places and moves the order.

**Optional fields** (in the §1 schema, omitted from the template unless the user provides them): `trigger` (a human-readable candle-close condition, e.g. `"1h close over the line"`), `note` (why the setup exists), and `review` (closed setups only, written by the Trader agent from the user's words after the close — never by the monitor).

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
  "trigger_price": 7200,
  "target": 7250,
  "max_wait": "2 days",
  "size": 1,
  "stop": "none",
  "exit": {"price": 7168, "timeframe": "30m"},
  "created": "2026-11-25T16:00:00-08:00"
}
```

---

## Appendix: verification log

Verification log: see `~/workspace/docs/trading-skill-reference.md`.

## Appendix: open questions

Open questions: see `~/workspace/docs/trading-skill-reference.md`.
