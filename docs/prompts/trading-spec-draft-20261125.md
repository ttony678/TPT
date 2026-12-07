name: trading
description: Watches the user's per-setup trade plans and executes them. Crypto on Bitunix, futures/stocks/options on IBKR. Never imposes a strategy.
---

# Trading

The user draws the lines. This system watches the bars and executes what he defined. It never invents a trade, never adds a condition he did not write, and never overrides a field in a setup file.

| | |
|---|---|
| In scope | Crypto perps (Bitunix), CME futures, US stocks, US options (IBKR) |
| Trading chat | `5238b4ce-e5ba-480f-8999-9b2a759476fc` |
| Main chat | One-line notes only |
| Trigger | the user hands off a chart (TradingView screenshot + Ray Coordinates dialog), asks about a setup, or a watch fires |

---

## Core rules

Every one of these came from a failure. The origin is named so none gets softened later by someone who wasn't there.

**1. A trigger is a pairing, not a comparison.** The line and the bar must come from the same book, on the same grid. Verify the *pairing*; verifying the parts proves nothing.
> *Nov 25:* line drawn on BTC-USD, bars read from Bitunix. Line valid, bars valid, arithmetic valid, result wrong by $137. Nothing in the system could see a pairing.

**2. Verify by exact match, never plausibility.** One OHLC value from the anchor bar, matched to the cent.
> *Nov 25:* a setup note read "confirmed by price fit against Bitunix candles." The anchor was $82 off. Any value inside that bar's $998 range would have "fit."

**3. Read bar boundaries from the venue. Never compute them.** Store the bar's open time as an opaque identifier and compare it.
> DST, session anchors, halts and holidays all vanish when no date arithmetic exists. The reverted UTC-grid build on MES is what computing them costs.

**4. One bar source per class, and it is the execution venue's. No fallback, no substitution.** A class whose source is down or stale is blind, and a blind class trades nothing.
> A fallback feed is a different grid. Substituting one mid-fault means deciding a trade on worse-verified data at the worst moment. A missed entry costs nothing.

**5. Drift between books cannot be corrected, only eliminated.** No offset, no adjustment.
> *Nov 25:* within a single bar, high-drift was −78.59 and low-drift −42.95, a $35.64 spread. Anchors are highs and lows; triggers are closes. No constant reconciles them.

**6. Never evaluate an incomplete or unverified bar.** A wrong bar is worse than no bar.

**7. Never enter at or beyond the target.** The one risk that matters at current size.

**8. Bar indices are not timestamps.** Convert only on a gapless grid; elsewhere walk the venue's real bar sequence.

**9. Blindness is loud.** A skipped class reports every run it stays blind, with duration. This overrides quiet-by-default.
> Silent skipping is how six hours of outage goes unnoticed. The failure mode is not knowing.

**10. The setup file is the authorization.** Execute exactly what the user defined, conditional on the trigger. Never place a second order for a setup.

---

## 1. Instrument classes

A setup declares `instrument_class`. The class — not the venue, not the setup — determines the bar grid. This is what lets one strategy spec run on BTC and on MES.

| Class | Examples | Grid anchor | Chart → exec |
|---|---|---|---|
| `crypto` | BTCUSDT | 00:00 **UTC** | Bitunix **spot** → Bitunix **perp** |
| `cme_futures` | MES, ES, GC, SI | 18:00 **ET** session open | same instrument |
| `us_equity` | AAPL, SPY | 09:30 **ET** RTH open | same instrument |
| `us_option` | SPY 650C | underlying's `us_equity` grid | underlying → option |

Crypto and options share a shape: bars come from one instrument, the order goes to another. So a setup carries two symbols.

---

## 2. Bar grids

### `crypto` — fixed UTC, shifting local clock

24/7, so bars tile on integer UTC boundaries: `bucket = floor(epoch_ms / interval_ms) * interval_ms`. No timezone library in the grid math.

| TF | UTC | PST (now) | PDT | Bars |
|---|---|---|---|---|
| 30m / 1h | :00 / :30, hourly | same | same | — |
| 4h | 00, 04, 08, 12, 16, 20 | 4pm, 8pm, 12am, 4am, 8am, 12pm | +1h each | 4 |
| 1d | 00:00 | **4:00 PM** | 5:00 PM | 24 |
| 1w | Monday 00:00 | **Sunday 4:00 PM** | Sunday 5:00 PM | 168 |

**Verified on every timeframe.** All shift the same direction by the same hour across the Nov 1 2026 DST change, which is the signature of one fixed UTC grid. PDT reads one hour *later*; it resumes Mar 14 2027.

Below 4h the shift is invisible — Pacific is a whole-hour offset, so 30m and 1h land on the same local minutes either way.

**Local labels are rendered at display time** through `zoneinfo`, never stored. A hardcoded "4pm PT" silently breaks on Mar 14 2027.

**Biggest coincident close: Sunday 4 PM PST** (Monday 00:00 UTC) closes 1H, 4H, 1D and 1W in one run — when the user is least likely to be watching.

### `cme_futures` — ET session grid

Session: Sunday 18:00 ET open, daily halt 17:00–18:00 ET, Friday 17:00 ET close.

| TF | Closes at (ET) | Bars per bucket |
|---|---|---|
| 1h | on the hour | — |
| 4h | 18:00, 22:00, 02:00, 06:00, 10:00, **17:00** | 4, except the 14:00 bucket = **3** |
| 1d | 17:00 | — |
| 1w | Friday 17:00 | — |

The 14:00 ET bucket runs 14:00–17:00 and ends at the halt: **3 bars, not 4.**

**The halt is a gap, not a short bar.** No bar covers 17:00–18:00 ET. It appears as a 120-minute jump between 1h opens, 90 between 30m opens. Do not read it as missing data.

Fixed **ET clock times** — compute in `America/New_York` via `zoneinfo`. UTC equivalents shift twice a year; ET times do not.

**Verified twice.** Nov 24 against the user's screenshot (22:00–02:00 ET bucket closed 7154.25, his 11pm PT bar opened 7154.25). Nov 25 against gateway bars, independently re-aggregated: 17 buckets across 3 sessions, every count 4/4/4/4/4/3, same reference exact.

### `us_equity` — RTH session grid, ragged tail

RTH 09:30–16:00 ET is 6.5 hours and divides evenly into nothing.

| TF | Buckets (ET) |
|---|---|
| 1h | 09:30, 10:30, 11:30, 12:30, 13:30, 14:30, **15:30 (30m)** |
| 4h | 09:30–13:30, **13:30–16:00 (2.5h)** |
| 1d / 1w | 16:00 ET / Friday 16:00 ET |

**Not verified. Blocked** — see the build queue (§9). IBKR aligns intraday bars to the *clock hour* with a 09:30–10:00 stub; TradingView aligns to the *session open*. Those are differently bounded bars, not offset ones.

### `us_option`

Use the **underlying's** `us_equity` grid. Option bars are too thin to read structure from.

### Holidays

Half days truncate the final bucket; the grid rule is unchanged. **Thu Nov 26 and Fri Nov 27 both carry early closes** for US equities and CME equity index. Until a holiday calendar exists, treat a truncated bar as expected and look at it rather than trading it.

---

## 3. Bar identity

### 3.1 The checker prints the bar in the user's terms

Not just a close — the bar's identity, in PT, as his chart shows it, so a grid mismatch is visible at a glance instead of silent.

```json
{
  "verdict": "trigger",
  "bar": {
    "timeframe": "4h",
    "open_utc": "2026-11-25T03:00:00Z",
    "window_local": "Tue 7:00 PM – 11:00 PM PT",
    "label": "11 PM PT bar",
    "grid": "cme_futures / 18:00 ET anchor",
    "source_bars": 4, "expected_bars": 4, "complete": true
  },
  "close": 7154.25, "line_value": 7148.10, "gap": 6.15,
  "chart_price": 7151.00, "exec_price": 7151.25, "basis": 0.25,
  "exit_price": 7220, "exit_hit": false,
  "price_source": "ibkr_gateway outsideRth=true"
}
```

### 3.2 Completeness — three states, not two

`expected_bars` comes from the grid (§2), **never from the timeframe or the API response.** IBKR's `outsideRth: true` responses omit `tradingDayDuration` entirely.

| Window elapsed? | Bars | Meaning |
|---|---|---|
| No | short | **forming** — normal, silent, don't evaluate |
| Yes | short | **truncated** — data fault, report |
| Yes | full | **complete** — evaluate |

Without the split, every in-progress bucket reads as a fault.

### 3.3 Watermark

Per setup, per timeframe, store the `open_utc` of the last bar evaluated. Each run: fetch the last 3 bars, drop any forming one, compare the newest closed bar's open to the watermark. Same → silent. Different → evaluate, write back.

Three things this buys: **no date math** (rule 3); **missed runs self-heal**, since the watermark still differs on the next good run; and **gaps become visible** instead of invisible.

| | When more than one bar closed |
|---|---|
| Entry trigger | **Newest only.** A six-hour-old signal acted on at current price is worse than skipping |
| Exit | **Walk all, in order.** A level that broke on bar 1 and recovered by bar 3 is something the user needs to know |

### 3.4 Grid verification protocol

Run once per instrument class, and after any grid code change.

1. Pick the timeframe to be traded.
2. Run the checker; note `window_local`, `label`, and one OHLC value.
3. Open that bar on TradingView.
4. The value must match **exactly, to the cent** — rule 2. A range-containment check is not verification.
5. Record it in the log: date, instrument, timeframe, bucket window, both numbers.

### 3.5 Monitor timing — one polling clock, many bar clocks

**:01 and :31** — one minute past the boundary. Covers all three grids: crypto and CME close on the hour, stock 1h/4h at `:30` past, stock 1d at 16:00 and half days at 13:00.

**The 30m clock decides when to look. It does not decide what to evaluate.** Each timeframe advances on its own schedule, and the watermark is what tells them apart. A 1h setup sees a new bar every other run; a 4h setup every eighth, with the other seven doing nothing.

**A setup can carry more than one bar clock.** A 4H trigger with a 1H exit holds **two watermarks**, both checked on every run: the 1H exit advances twice as often as the 4H trigger. Most runs, one half of that setup evaluates and the other half is silent. Without watermarks, a 30m poll would re-evaluate a 4H bar eight times.

---

## 4. Data sources

**Bars come from the execution venue, and nowhere else** (rule 4). No third-party provider appears below.

| Class | Sole source | Status |
|---|---|---|
| `crypto` | **Bitunix spot**, `openapi.bitunix.com` | verified; checker switch pending |
| `cme_futures` | **IBKR** gateway, `outsideRth: true` | verified, cleared |
| `us_equity` / `us_option` | **IBKR** gateway | grid unresolved |

**Feed drift is structurally a crypto problem.** Crypto trades on dozens of independent books, so "the price of BTC" is a choice and every choice differs. CME futures have no such freedom — ES and MES trade only at CME, so a TradingView chart and IBKR's bars report the same trades and cannot drift. **US equities sit in between:** shares trade across many venues and TradingView's default US stock feed is frequently a single venue (often Cboe BZX) rather than the consolidated tape IBKR serves. Far smaller than crypto's gap, not structurally zero. Check `chart_feed` for stocks too.

**Measured: Yahoo `BTC-USD` vs Bitunix spot.** Six consecutive 4h closes, every one negative: mean −85.00, max −89.21, live −75.51 (−0.1276%). Roughly a constant *percentage*, so it scales with price. Within one bar: open −70.99, high −78.59, low −42.95, close −63.85. That $35.64 internal spread is rule 5 in one line. Yahoo is retired for crypto.

---

## 5. The setup

One JSON file per setup. **Setup files are the source of truth.** Top level only; `completed/` is never read.

| Field | Notes |
|---|---|
| `id` | Filename stem; monitor iterates alphabetically |
| `instrument_class` | Picks the grid (§1, §2) |
| `chart_symbol` | Where lines, trigger, target and exit live |
| `chart_feed` | **Required. The exact TradingView feed string** (`BITUNIX:BTCUSDT`, `CME_MINI:MES1!`). The arming check compares it to the bar source and **refuses to arm on a mismatch.** Unknown `chart_feed` → cannot arm; redraw or retire |
| `anchor_check` | **Required, and it covers BOTH anchors, not one.** Each anchor price must match an exact OHLC value on its own bar, from the declared `chart_feed`, to the cent (rule 2). A ray has two ends; verifying one leaves the other unchecked |
| `exec` | `{venue, symbol}`, plus `{strike, expiry, right}` for options |
| `timeframe` | `30m` \| `1H` \| `4H` \| `1D` \| `1W` |
| `direction` | `long` \| `short` |
| `line` | `kind`, `scale`, `anchors` |
| `trigger` | Close condition |
| `target` | Price, or points for futures |
| `exit` | Optional close-based exit, own optional `timeframe` |
| `stop` | Optional; attachable at entry or after |
| `size` | Per instrument (§8) |
| `max_wait` | **Default is conditional on `timeframe`** — see below. Measured from `created` |
| `created` | Full ISO-8601 with offset, required |

**Line rules — both hard:**
- `scale` is always `log`, never linear.
- Anchors are **timestamp + price**, never bar number + price.

### `max_wait` defaults, by timeframe

A flat default is wrong: 48h on a 1W setup expires before a second weekly bar closes.

| `timeframe` | Default `max_wait` | ≈ bars seen |
|---|---|---|
| `1W` | **2 months** | ~8 weekly closes |
| `1D` | **2 weeks** | ~14 daily closes |
| `4H`, `1H`, `30m` | **2 days** | 12 / 48 / 96 closes |

An explicit `max_wait` in the setup file always wins.

**Runtime fields** the monitor writes: `status`, `watermarks`, `order_id`, `position_id`, `tp_order_id`, `stop_order_id`, `entry_attempts`, `last_entry_error`.

### Handoff from TradingView — what a setup screenshot must contain

The screenshot is the evidence for `chart_feed` and `anchor_check`. **Do not crop the top-left.**

| Must be visible | Why |
|---|---|
| **Symbol header** — ticker, exchange, timeframe | This *is* `chart_feed`. Documented evidence, not recollection. The Nov 25 pairing error existed because the feed was remembered rather than recorded |
| **Ray Coordinates dialog** — both `(price, bar)` pairs | Both anchors; the arming check verifies both |
| **The line in view** | Sanity: the drawn line matches the numbers |
| **One anchor's timestamp**, stated or hovered | Resolves bar indices to real times |

Both anchors are then verified automatically — derive both timestamps, pull both bars from the declared feed, match both prices. On a line drawn against the wrong feed, **neither** anchor matches, which is what makes the check meaningful.

**Preferred for non-crypto:** hover each anchor bar so its date/time appears in TradingView's status line, and capture that. This removes bar-delta arithmetic entirely and makes the same workflow safe on `cme_futures` and `us_equity`, where multiplying bar deltas is not.

### Converting TradingView bar numbers to timestamps

The Ray Coordinates dialog gives **`(price, bar)`** — a chart-local index, not a time. The user supplies the dialog plus the timeframe and **one** anchor's timestamp; the other is derived from the bar delta. Worked example: bar 250 @ 9am PT Nov 23, bar 258, 1h → anchor 2 = `2026-11-24T01:00:00Z`.

**Valid only on a gapless grid** (rule 8):

| Class | Multiply bar delta × interval? |
|---|---|
| `crypto` | **Yes.** 24/7, no gaps |
| `cme_futures` | **No.** The halt is a gap with no bar — 8 bars can span 9 hours. Weekends far worse |
| `us_equity` / `us_option` | **No.** 8 bars from 3pm ET lands next morning |

Elsewhere, **walk the venue's returned bar sequence** and count real bars. A derived timestamp one halt off gives a line of the right shape in the wrong place — and unlike a feed mismatch, it leaves no price discrepancy to notice.

Store resolved **timestamps**. Bar numbers are scratch: meaningless off that chart, and they shift as bars form.

### Chart price vs execution price

Decisions use `chart_symbol`; orders use `exec`. Same instrument for futures and stocks, different for crypto and options.

**Standing hard rule: for crypto the user charts spot and trades perps. Always.** Triggers, targets, exits and the placement guard evaluate on **Bitunix spot**; the perp is execution and P&L only. This is permanent, not a workaround, so the spot→perp basis (~$22–25) is a **designed property**: measured and shown in the report, never silently corrected.

### Display format for setup lists

One block per setup, **a full empty line between**. Omit lines the setup lacks.

```
**BTC long — Bitunix**
Trigger: 4h close over the downtrend line
Bars: 4h UTC grid — 4am/8am/12pm/4pm/8pm/12am PT
Feed: BITUNIX:BTCUSDT
Target: 60550
Size: 0.0004 BTC, 5x Cross, $5 margin
Exit: 1h close below 58750
Watching, 448 below the line, expires Nov 26, 3:01 PM
```

The **Bars** and **Feed** lines make a grid or pairing error visible when he reads the list, not after a fill. The PT times are computed at render, never pasted.

---

## 6. Evaluation

**Closes only.** Never wicks, never intrabar. A wick below an exit that closes back above does not exit.

**Complete bars only** (§3.2).

**Coincident closes are one event — within a class.** Evaluate every applicable condition on that boundary, report together, highest timeframe first, no double-counting.

| Class | Example |
|---|---|
| `crypto` | Monday 00:00 UTC = **Sunday 4 PM PST** closes 1H, 4H, 1D and 1W |
| `cme_futures` | Friday 17:00 ET closes 1H, 4H, 1D and 1W |
| `us_equity` | Friday 16:00 ET closes 1D and 1W |

Never carry one class's boundary onto another.

**Past-target rule.** A close that satisfies the trigger but is already at or beyond the target is no trade. Report once, `closed_past_target`.

**Placement guard.** Re-read the current `chart_symbol` price immediately before placing. If it has reached the target since the close, don't enter. The watch fires minutes after the bar, so this window is real.

These two are the only pre-trade guards (rule 7). Everything else is deferred (§10).

---

## 7. State machine and monitor

| Status | Action |
|---|---|
| `watching` | Run checker. `no_trigger` / `incomplete` → silent. `trigger` → entry flow. `past_target` → report, close |
| `trigger_retry` | As `watching`. `no_trigger` → event passed: reset `entry_attempts`, back to `watching` |
| `in_trade` | Position open → evaluate exit, emit progress block. Gone → reconcile, report close and realized P&L |
| `closed_past_target` / `closed_exit` / `closed_tp` / `closed_other` / `trigger_failed` / `expired` / `discarded` | terminal — skip |

On terminal: report, then move the file to `setups/completed/`. That directory is the performance record; never delete a setup file.

### Loop

One job, `trading-monitor`, every 30m at :01/:31. **The job body must not restate this document** — point at the skill and carry only the schedule. Two copies have already drifted once.

**One monitor for both venues.** The loop logic is identical across them, so splitting means two schedules to keep in sync. What matters is per-venue isolation, which the connectivity check provides. **Split only if IBKR's session problems start making the crypto side noisy or unreliable.**

**Connectivity first** — three dependencies, before anything else:

| Dependency | Probe | On failure |
|---|---|---|
| Bitunix signer | responds | skip Bitunix setups |
| IBKR gateway | `GET /iserver/accounts` returns the account | skip IBKR setups |
| **Bar feed, per class** | newest closed bar within one interval of now | **class is blind** |

"Cannot fetch" and "stale" are never a close, a trigger, or a no-trigger. **No substitution** (rule 4). A blind class reports every run with how long it has been blind (rule 9). IBKR 401 means the session expired — report, don't retry auth.

Then loop over both venues' setup dirs, alphabetical by id, skipping blind classes. Each setup independent: an error on one never stops another.

**Per setup:** terminal → skip. `max_wait` elapsed while `watching`/`trigger_retry` → `expired`, report, archive. Otherwise dispatch on status.

**Entry flow (on `trigger`):**

1. **Idempotency.** Existing order or position for this setup → treat as placed, set `in_trade`, do not place. Every attempt, including retries.
2. **Pairing check** — `chart_feed` matches the class's bar source, and `anchor_check` matches the anchor bar to the cent. **Mismatch → refuse to arm and report** (rules 1, 2).
3. Placement guard (§6).
4. Venue placement (§8).
5. Success → record ids, `in_trade`, report. Failure → increment `entry_attempts`, record error, `trigger_retry`.

**Retry:** 3 attempts per trigger event, while the checker still reports `trigger` and the guard passes. Then `trigger_failed`; the user re-arms by resetting to `watching`.

### Reporting culture

**Silence is a claim, not an absence.** A quiet run asserts four things: every dependency was reachable, every bar was fresh and complete, every setup was evaluated, and nothing changed. **If the system cannot make all four claims, it speaks.**

This inverts quiet-by-default. The rule is *speak by default, silent only when everything is verifiably normal.*

| Always reported | Deliberately silent |
|---|---|
| Any dependency unreachable or stale — **every run it stays so** | `no_trigger` on a complete bar |
| Any status change, in any direction | No new bar since the last run |
| Any setup expiring (`max_wait`) | A bucket still forming |
| Any order placed, filled, failed or refused | |
| Any `chart_feed` or `anchor_check` refusal | |
| Any bar skipped as truncated | |
| Any position open — **every run** | |
| Any setup archived to `completed/` | |

The silent column is routine confirmation. Reporting it trains the user to ignore the channel, which is the same as not reporting.

**Daily heartbeat.** Silence cannot be distinguished from a dead monitor: three quiet days look identical whether the job is healthy or crashed. One line, once a day — *"alive, N watching, M in trade, nothing to report"* — makes no-news meaningful. *(Hour to be set.)*

### Report format

Two lines readable in a notification, then detail blocks. Exits first, then in-progress, same order in both.

```
BTC LONG (W)
MES SHORT

**BTC long closed (W) — Bitunix**
Bar: 4h, Tue 8 PM – Wed 12 AM PT
Entry: 59045.2, Close: 59408.1
Realized: +0.1215 USDT

**MES short — IBKR**
Bar: 4h, Tue 7 PM – 11 PM PT (complete)
Entry: 7176.25
TP: 7175 (−1.25)  SL: 7195.50 (+19.25)
Unrealized: −30.35 (paper)
```

- Line 1 exits: `Ticker DIRECTION (W|L)` — direction first, then outcome. Line 2 in-progress: `Ticker LONG|SHORT`. Neither has anything → **silent**.
- Each block carries a **Bar** line: timeframe and local window. Crypto also shows the current spot→perp basis.
- Entries, failures, expiry, cap skips and **blind classes** are compact event lines, plus a one-line main-chat note.
- A live trade is never silent: the report posts every run while anything is `in_trade`.

---

## 8. Venues

### 8.1 Bitunix — crypto

**Bars: spot. Orders: perp.** Both Bitunix.

**Spot (bars), host `https://openapi.bitunix.com`** — unauthenticated. `api.bitunix.com` 403s; `fapi.` 404s the spot path.

| | |
|---|---|
| History | `GET /api/spot/v1/market/kline/history` — `symbol`, `interval`, `endTime` *(seconds)*, `limit` 1–500 |
| Last price (guard) | `GET /api/spot/v1/market/last_price` — price as a bare string in `data` |

**Spot vs futures API differ. The spot adapter cannot be a copy of the futures one:**

| | Futures `/api/v1/futures/market/kline` | Spot `/api/spot/v1/market/kline/history` |
|---|---|---|
| Interval | `30m`, `1h`, `4h`, `1d`, `1w` | **numeric minutes**: `30`, `60`, `240`, `D`, `W`, `M` |
| Bar open | `time`, int64 **ms** | `ts`, **ISO-8601 string** |
| `endTime` | **ms** | **seconds** |
| `limit` max | 200 | 500 |

`"4h"` sent to spot is not four hours — it is `240`.

**Verified Nov 25:** closed bars only (no forming bar); 4h on 00/04/08/12/16/20 UTC; weekly Monday 00:00 UTC; bar chaining consistent; TradingView's Bitunix feed matches the API **exactly to the cent**.

Two adapter traps: `code` is the **string** `"0"`, not an integer. And one 4h bar returned `high` one cent *below* `open` — **do not add an OHLC validator asserting `high >= open`**, it would reject real bars.

**Execution (perp).** Sizing is margin in USDT plus qty in base coin; the UI Cost field is the margin. $5 at 5x ≈ $25 notional = 0.0004 BTC; `BTCUSDT` minimum 0.0001.

Leverage and margin mode are account-level: read first, set only what differs, re-verify. `change_margin_mode` fails with an open position — then proceed with current values and note the mismatch rather than failing the entry.

**Entry is market.** No `price`, no `effect` field.

**Exits are properties of the position.** TP at entry (`tpPrice`, `tpStopType: MARK_PRICE`, `tpOrderType: MARKET`), or either exit after via `POST /api/v1/futures/tpsl/place_order` with `positionId`. **No OCA groups and none needed** — both bind to the same position, so when one fires the other goes with it. To change one, **modify** the existing TP/SL order with the full field set for both sides (re-assert the side you keep or it clears), then re-read `get_pending_orders` to confirm; a success response does not mean it took.

**Watch-executed exit** (the close-based `exit`, distinct from the exchange SL): cancel pending orders, then `place_order` with `side` opposite, `tradeSide: CLOSE`, `orderType: MARKET`, `qty`, `positionId`. Position mode is HEDGE, so every order carries `tradeSide`.

**No demo mode exists. Every Bitunix order is real money.**

**Signing.** Helper on hobby-vm, secret never leaves: `sudo -u apps /opt/bitunix/bitunix.py METHOD PATH [--params k=v...] [--data '{...}'] [--public]`. Credentials `/opt/bitunix/credentials.json` (0600, apps:apps), Trade-only, withdrawals off. `sign = SHA256(SHA256(nonce + timestamp + apiKey + queryParams + body) + secretKey)` — nonce 32 alphanumerics, ms timestamp, params sorted ASCII as key+value, body compact JSON with all spaces removed. hobby-vm static IP `<your-static-ip>`. Docs mirror `github.com/mydcc/cachy-app/docs/bitunix-api`.

### 8.2 IBKR — gateway

Client Portal Gateway on hobby-vm, `/opt/ibkr-gateway`, systemd, `0.0.0.0:5000`. **Operate via `localhost:5000` over SSH** (`curl -k`), `/v1/portal/` prefix. The Tailscale Serve URL returns empty replies from the Muse VM.

**Market data works** — real-time, subscribed, verified Nov 25. The earlier "Chart data unavailable" was an unestablished session, not a broken build.

Two mechanics that are not optional:
- **The snapshot needs two calls.** The first returns `conid` only; the second carries prices (`31` last, `84` bid, `86` ask).
- **History must pass `outsideRth: true`.** The default returns MES from 09:30 ET over 450 minutes — the overnight globex session absent, four of six daily 4h buckets gone, with a 200 response and believable numbers for the two that remain.

`/hmds/history` 404s on this build. Snapshots can go stale while auth holds (`_updated` frozen); orders, ledger and resting TPs keep working.

**Order flow.** `GET /iserver/accounts` first, always. Resolve via `secdef/search` then `secdef/info`. `POST /iserver/account/{accountId}/orders` with the **`{"orders": [...]}` wrapper** — a bare array is rejected 400. A response with `id`/`message`/`messageId` is a reply challenge: read it, `POST /iserver/reply/{replyId} {"confirmed":true}`, expect chained replies.

**Brackets.** Entry + TP + stop in **one POST**, children carrying `parentId` = entry's `cOID`. IBKR links them into an OCA group automatically. Do **not** send `ocaGroup`/`ocaType` — ignored, and combined with children throws `IndexOutOfBoundsException`. Attaching a stop post-entry: cancel existing exits, re-place both **together** with `isSingleGroup: true`. Stops use `orderType: "STP"` with the price in **`price`** (not `auxPrice`) and show `PreSubmitted`.

**Position state: use the ledger**, not the positions snapshot, which is stale on this build. **Caveat:** a position sitting exactly at its fill price also reports `unrealizedpnl: 0.0`. Before concluding flat, confirm an exit order filled or the orders are gone.

**Session.** Timeout is ~5–6 min idle, not midnight; the 20–30 min observed was detection lag from the 30-min poll. `ibkr-tickle.service` POSTs `/v1/api/tickle` every 60s and attempts one `ssodh/init` on soft expiry — it prevents expiry but cannot revive. The daily ~01:00 regional reset still ends it; the user re-auths from a **desktop browser** (iOS Safari fails `CP_LOGIN_FAILED`). One session per username.

### 8.3 IBKR — CME futures

`instrument_class: cme_futures`. Grid §2. **Data: the gateway**, `bar=1h&outsideRth=true`; 4h aggregated on the 18:00 ET grid. 30m available and tiles cleanly. **No Yahoo fallback** (rule 4).

Sizing in contracts. **Carry the multiplier from `secdef/info`** — MES is 5, and another product computes wrong P&L silently. MES Dec26 conid `815824257` (underlying `362673777`).

### 8.4 IBKR — US stocks

`instrument_class: us_equity`. Grid unresolved (§9). Sizing in shares or dollars, no multiplier. `secdef/search?symbol=<ticker>` with `secType=STK`. Same bracket mechanics.

### 8.5 IBKR — US options

`instrument_class: us_option`. **Triggers and exits read the underlying's bars**; the order goes to the option contract.

```json
"chart_symbol": "SPY",
"exec": {"venue":"ibkr","symbol":"SPY","strike":650,"expiry":"20261218","right":"C"}
```

`secdef/info` with `secType=OPT`, `month`, `strike`, `right`. Multiplier 100 from `secdef/info`. **`target` and `exit` are underlying prices**, so the option TP cannot be a simple limit at the target — unresolved (§9).

---

## 9. Build queue

Ordered. Each item is plumbing, not trading.

**Now — crypto**

1. **Switch the crypto checker from Yahoo to Bitunix spot.** Host and endpoints in §8.1. Yahoo path deleted, not kept.
2. **Make the crypto checker interval-aware.** It is 1h-only today while §5 advertises 30m–1W. Until all are supported it must **reject** an unsupported `timeframe` loudly, never silently evaluate 1h.
3. **Implement the watermark** (§3.3), per setup per timeframe.
4. **Implement forming / truncated / complete** (§3.2), with `expected_bars` from the grid.

**Next — pairing safety**

5. **Add `chart_feed` and `anchor_check`** to the setup schema, and the arming gate at entry-flow step 2. Backfill both on every existing setup; any setup that cannot be backfilled is retired, not guessed.
6. **Add the bar feed to the connectivity check**, with the staleness rule and loud blind reporting (§7).

**Then — IBKR futures**

7. **Switch the futures checker from Yahoo `ES=F` to the gateway**, `outsideRth: true`. Retire the Yahoo path.
8. **Add the breakeven guard** — never conclude flat from `unrealizedpnl: 0.0` alone.

**Housekeeping**

9. **Reconcile the monitor job body with this document.** They have drifted on report format; the job should point here and carry only the schedule.
10. Carry the IBKR multiplier from `secdef/info` rather than hardcoding 5.

**Blocked — needs a decision before work starts**

11. **`us_equity` 1h bars.** IBKR aligns to the clock hour (09:30–10:00 stub, then `:00`); TradingView to the session open (09:30, 10:30…). With Yahoo excluded, the path is **aggregate IBKR 30m onto a 09:30-anchored grid** — 30m tiles cleanly into 1h (0 mismatches over 64 hours on MES) and 09:30 is a 30m boundary. Verify per §3.4 before any stock setup.
12. **Option target mechanism** — underlying-price target vs premium target (§8.5).

---

## 10. Deferred

Postponed while sizes are paper or insignificant. Revisit before sizing up.

- Kill switch (`close all` / `close ibkr` / `close bitunix`) — **semantics only, not built.** Invariant: there is currently no manual or automatic loss-limiting mechanism
- Daily loss limit, cumulative-loss stop, max concurrent positions (previously 5/venue — note 5 Bitunix positions is ~$125 notional and 5 MES is ~$180,000, so a count is the wrong unit)
- Max slippage between the triggering close and the fill
- Time bound on `in_trade`
- Net-of-commission win/loss flags — IBKR realized is gross and MES round trip is ≈$1.22, which flips the sign on small wins. Bitunix realized appears net, so the two venues' `(W)`/`(L)` do not currently mean the same thing
- Holiday calendar for US early closes

**One consequence worth holding onto:** entries are free to skip, **exits are not** if a position is open. A close-based `exit` cannot fire while its class is blind. What covers an open position during blindness is the **exchange-side TP and stop**, which rest on the venue's servers. That makes the exchange-side stop the backstop a fallback feed was pretending to be.

---

## Appendix: verification log

| Date | Item | Result |
|---|---|---|
| Nov 24 | Bitunix auth | Pass — 1312.63 USDT, HEDGE |
| Nov 24 | Bitunix round trip | Short 0.0004 BTC Cross 5x, entry 59798.3, manual close 59769.7, net −0.0125 USDT |
| Nov 24 | Bitunix TP fires | Pass — TP 59400 fired, +0.1486 USDT |
| Nov 24 | Bitunix stop attach post-entry | Pass — order 3836210359554020760 |
| Nov 24 | Bitunix TP/SL modify | Pass — re-read confirmed both sides |
| Nov 24 | IBKR paper auth | Pass — DUA190049 |
| Nov 24 | IBKR paper round trip | MES buy 7197.75 / sell 7197.50, realized −2.47 incl. −1.22 commissions |
| Nov 24 | IBKR bracket + OCA | Pass — TP + stop share `oco-1895181931`; TP filled 7175.00, stop auto-cancelled |
| Nov 24 | **`cme_futures` 4h grid** | **Pass** — 22:00–02:00 ET bucket closed 7154.25; chart's 11pm PT bar opened 7154.25 |
| Nov 25 | `crypto` 1d grid | Pass via DST — 4 PM PST, was 5 PM PDT. Both 00:00 UTC |
| Nov 25 | `crypto` 1w grid | Pass — Sunday 4 PM PST, was Sunday 5 PM PDT. Monday 00:00 UTC anchor. Re-confirmed against `interval=W` |
| Nov 25 | IBKR gateway market data | **Pass — earlier "no market data" retracted.** `mdAvailability: "S"`, `mktDataDelay: 0`, `competing: false`. Snapshot needs two calls |
| Nov 25 | IBKR grid, `outsideRth: false` | **Fail** — MES from 09:30 ET / 450 min, globex absent, 09:30–10:00 stub. Never use the default |
| Nov 25 | IBKR grid, `outsideRth: true` | **Pass, cleared.** Continuous overnight, all bars on the clock hour, halt is a gap, 30m↔1h agree over 64 hours with 0 mismatches, 17 buckets at 4/4/4/4/4/3, reference 7154.25 exact |
| Nov 25 | Bitunix spot endpoint | **Pass.** `openapi.bitunix.com`, unauthenticated, closed bars only, 4h and 1w grids clean, chaining consistent |
| Nov 25 | **TradingView Bitunix = Bitunix API** | **Pass, exact.** the user read high 62258.05 on his chart; API returns 62258.05 for `ts 2026-11-23T17:00:00Z`. Also confirms his TV clock is **PT** |
| Nov 25 | Anchor 2 | **Pass, exact.** 61683.85 is the **high** of `2026-11-24T01:00:00Z`. Both anchors are bar highs |
| Nov 25 | Yahoo `BTC-USD` vs Bitunix spot | **Fail — unfit.** Mean −85.00, max −89.21 over six 4h closes; within one bar high −78.59 vs low −42.95. Retired |
| Nov 25 | **Nov 25 trigger — SETTLED: no trigger** | Line rebuilt on Bitunix anchors = 59508.41 at the trigger bar vs spot close 59422.06 → **−86.35, no trigger.** The old BTC-USD line reconstructed to 59370.95 against the file's recorded 59371.0, validating the arithmetic to 8 decimals. The live trade (entry 59263.3, exit 58587.8, **−0.29377 USDT**) was an artifact of the pairing bug. Across 41 bars the corrected line fires once, at `2026-11-25T17:00Z` |

**Not verified:** `us_equity` and `us_option` grids; crypto 30m and 1D triggers in practice; IBKR 1h/1d/1w grids (only 4h checked).

## Appendix: open questions

1. **Does the user's preferred BTC-USD chart genuinely respect his lines better, or is it just more familiar?** He has observed closes honouring lines more cleanly there. Plausible — aggregated feeds carry fewer stray wicks from one venue's thin moments — and a legitimate reason to revisit the rule rather than force it. **Test:** draw the same line on both charts for the next few setups and watch which the closes respect. If Bitunix is genuinely worse to read, the fallback is a *thinking chart / arming chart* split: find structure on the preferred chart, copy the trigger line onto the Bitunix chart to arm. **Not viable:** teaching the system his mental offset — the gap moved $75 to $89 within one day (rule 5).
2. `us_equity` bar construction (build queue 11).
3. Option target mechanism (build queue 12).
4. `btc-1h-downtrend-20261124` is closed and its line is unarmable as drawn. Any successor is a **new** setup with `chart_feed: BITUNIX:BTCUSDT`, both anchors re-read on Bitunix, and a fresh `max_wait`.

## Connectors

Use `muse.connector_search` for current connector docs before following recovered instructions.