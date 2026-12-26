# TPT

Personal trading system: setups, deterministic execution, a read-only journal, and publishing to Discord and Telegram.

This README is the map. It is written so that any LLM assistant (Muse, Grok, Claude, or another) can understand the system and rebuild or mirror it on a different machine. It describes the system as deployed for the user, and the Mirroring section at the end maps each piece to what a friend needs to run their own copy. Read [Known limitations](#known-limitations) before mirroring or building on it.

## Contents

- [The short version](#the-short-version)
- [Principles](#principles)
- [Features](#features)
- [Components](#components)
  - [Setup files](#setup-files-source-of-truth-for-trades)
  - [Checkers](#checkers-deterministic-evaluation)
  - [Execution](#execution-deterministic)
  - [Skill](#skill-the-rulebook)
  - [Venue access](#venue-access-the-pipes-to-the-exchanges)
  - [Outbox](#outbox-the-publishing-queue)
  - [Watcher, digest, publishers, sync](#watcher-digest-publishers-sync-the-journal-side-jobs)
  - [Journal app](#journal-app-the-read-only-mirror)
- [How the monitor works](#how-the-monitor-works)
- [The report](#the-report)
- [Venues in depth](#venues-in-depth)
  - [Bitunix](#bitunix-crypto-futures-real-money)
  - [IBKR](#ibkr-index-futures-paper)
- [Safety invariants and kill switch](#safety-invariants-and-kill-switch)
- [What is deterministic, what is the assistant](#what-is-deterministic-what-is-the-assistant)
- [Repo layout](#repo-layout)
- [TPT_REPO + TPT_HOME: where code and user files live](#tpt_home-where-user-files-live)
- [Bootstrap: a fresh copy](#bootstrap-a-fresh-copy)
- [Mirroring this system](#mirroring-this-system-for-a-friends-assistant)
- [Secrets inventory](#secrets-inventory)
- [What this system is not](#what-this-system-is-not)
- [Known limitations](#known-limitations)

## The short version

There are three layers, and the boundary between them is the setup file.

1. **The assistant (LLM) turns words into a setup file.** A trade idea stated in chat becomes one JSON file. That is the fuzzy work: asking for missing pieces, applying defaults, guarding against mistakes.
2. **Deterministic code executes the setup file.** A monitor script runs every 30 minutes, evaluates triggers and exits on candle closes, places orders, and writes a report. No LLM is in this loop.
3. **The journal only reads copies of what already happened.** It never writes, never touches a setup file, never calls an exchange.

If the assistant vanished, the monitor would keep trading the existing setups exactly as written. What would stop is new setups, decorations, and error triage.

The publishing and journal layer is a separate add-on on top of the trading core, not part of it. The outbox (watcher, worker, digest, feed, sync) is schedule-based: it turns monitor output into published messages and mirrors data to the journal host. If the outbox vanished, the monitor would keep trading exactly as written. What would stop is the Discord and Telegram messages, the 8pm digest, and the journal updates.

## Principles

Product principles live in [`docs/PRODUCT.md`](docs/PRODUCT.md), the experience intent, design map, and invariants in [`docs/DESIGN.md`](docs/DESIGN.md), and the threat model in [`docs/SECURITY.md`](docs/SECURITY.md) (ADR-0042); an agent checks them before proposing anything. This README stays the behavior spec: when code and README disagree, the code is fixed to match the README. Decisions are recorded in [`docs/adr/`](docs/adr/README.md); coding agents also read [`AGENTS.md`](AGENTS.md).

## Features

**Trading core (required, works on its own):**

| Area | What it does |
|---|---|
| Entry types | Five, one per setup: limit, line limit, line trigger, price trigger, market. |
| Monitor | Deterministic, every 30 minutes, close-based trigger/exit evaluation. See [How the monitor works](#how-the-monitor-works). |
| Entry guards | Idempotency, pairing, market-close trigger, placement guard, same-direction lockout, position cap, account state, in that order. |
| Exits | Take-profit, stop-loss, close-based exit, max wait; closes reconcile from exchange history. |
| Report | Frozen format, 20:01 heartbeat, silence when nothing is watching, in trade, or wrong. See [The report](#the-report). |
| Safety | Run lock, blind-window watermarks, fail-closed NEEDS AGENT errors. |
| Venues | Bitunix (live crypto, HEDGE mode) and IBKR (paper, currently paused). See [Venues in depth](#venues-in-depth). |

**Publishing and journal (optional add-on, schedule-based):**

- Outbox jobs: watcher, worker, digest, feed, sync. See [Watcher, digest, publishers, sync](#watcher-digest-publishers-sync-the-journal-side-jobs).
- Discord and Telegram publishing (on). Entry, exit, and digest messages go to both; the 30-minute monitor report and the heartbeat go to Telegram only. Published entry/exit/digest messages carry no venue, no size, and no P&L; the monitor report is the frozen report verbatim, unrealized P&L included, exactly as it rendered for chat.
- Read-only journal: Trades, Trade detail, Message log, Stats. See [Journal app](#journal-app-the-read-only-mirror).

## Components

### Setup files (source of truth for trades)

One JSON file per trade. Active setups live in `$TPT_HOME/setups/<venue>/`; finished ones move to `$TPT_HOME/setups/<venue>/completed/` and are never deleted. State files (setup files, the handoff, run logs, sync metadata) are written atomically via `lib/atomic.py` (temp file, fsync, rename), so a crash mid-write leaves the previous file intact and readers never see torn JSON.

#### Schema

| Field | Meaning |
|---|---|
| `id`, `symbol`, `venue` | Setup identity, instrument symbol, venue. |
| `instrument_class` | Dispatch key: `crypto` or `cme_futures` built; `us_equity`/`us_option` named in the schema but refused at creation and dispatch until built, any symbol; venue+class mismatch refuses. Legacy files without it infer from venue. |
| `chart_symbol`, `chart_feed` | Chart identity; `chart_feed` is the exact TradingView feed for a line setup, null for a market/limit entry with no line, optional for a price entry. |
| `anchor_check` | `ok`/`verified` for a line, `not_applicable` otherwise; a recorded object with status/reason/checked_at is the same field. |
| `direction`, `timeframe` | long/short; bar timeframe. |
| entry | One of `line`, `line_limit`, `limit_price`, `trigger_price`, or none for a market entry. |
| `target`, `stop`, `exit` | TP (optional: no TP is normal), SL (optional), close-based exit (optional). |
| `max_wait` | From the timeframe: 1W 2 months, 1D 2 weeks, 4H/1H/30m 2 days. |
| `category` | `thesis` or `reps`, asked at creation, never defaulted. |
| `origin` | `user` (default; absent means user, legacy files unaffected) or `ai` for a suggested trade being tried (Dec 18, 2026). Display shows `From: AI` only when `ai`: monitor block, journal chip and terms row, and the published entry/exit bodies under the headline. |
| `created` | Full ISO-8601 timestamp, stamped by the create CLI. |
| `review` | On closed setups only: direction right/wrong, exit too_tight/right/too_wide, optional note. |
| `images` | Chart screenshots, filename only, sitting next to the setup file. |

Entry types, exactly one per setup:

| Entry type | Field | How it enters |
|---|---|---|
| Line trigger | `line` | Candle close beyond the trend line. |
| Line limit | `line_limit` | Limit order offset inside the line's current value by `buffer_pct` (default 0.3%, stamped at creation; absent = 0 legacy), moved per bar. Bitunix only. |
| Limit | `limit_price` | Limit order placed at creation. |
| Price trigger | `trigger_price` | Candle close beyond the price. |
| Market | none | Placed by the monitor on the first evaluating run. |

#### Validation

Every setup file is validated against the schema at load (`lib/setup.py` `validate_setup`, one pure validator the create/validate CLI reuses): required fields present, `direction`/`venue`/`timeframe`/`category` enums, `origin` checked when present (`user`/`ai` only, absent is the user default), `instrument_class`/`chart_feed`/`anchor_check`/`bar_source`/`max_wait` checked when present (a line setup must carry a chart feed), exactly one entry type, finite positive size and prices, line anchors priced, exit exactly one of price or line. Presence of `instrument_class`/`chart_feed`/`anchor_check` is enforced at creation, not retroactively at load, so a legacy active file that predates a field is not bricked mid-trade; a wrong value fails closed everywhere.

NaN/Infinity literals are rejected at JSON parse. An invalid setup fails closed: the monitor flags it NEEDS AGENT naming every bad field, leaves the file unchanged, and never trades it; no field is ever silently defaulted into a trade (an unknown direction is an error in the store, the broker, and both checkers, never a default side). State-reading scans (cap baseline, same-direction sibling check, health probe selection) read raw state so an invalid in-trade setup still counts and claims; the edit CLI is the repair path: it may fix an invalid file, and refuses any edit whose result would still be invalid.

#### Edit CLI

Edits to a live setup go through `execution/edit_setup.py`, never direct file writes: it takes the monitor run lock, validates against the field classification (user-owned fields editable; monitor-owned execution state and setup identity refused, nothing applied on a refusal), tick-rounds any edited stated plain limit/TP/SL price favorable-side and re-validates with the placed price (the edit validates as stated first, so a classification/state refusal keeps its own reason and no tick lookup runs for a refused edit), executes any venue side, and reports old to new with `price_adjustments` naming every stated -> placed move. Dry-run normalizes too (a public precision read, no order call), so the preview shows the placed price.

Target/stop edits move the resting orders, not just the file: in trade on Bitunix the resting TP/SL is cancelled, re-placed, and verified by re-read (live-verified Dec 13, 2026: a TP-only edit re-places the pair, so the untouched stop returns at the same price under a new order id); while an entry order rests, the monitor re-places it with the new TP/SL attached; a `limit_price` edit on a resting plain limit means "move my limit" and the monitor moves the order under the replacement guards. IBKR target/stop and `limit_price` edits with a resting order or open position are refused (paused, paper, bracket moves unproven live).

Wrong-side target/stop edits are refused; in trade a stop edit validates against the current mark price, not entry, so a profit-locking stop between price and entry is accepted (Bitunix position rows carry no mark-price field, so mark is derived from unrealizedPNL, avgOpenPrice, qty, and side; refused loudly when it cannot be derived, never falling back to entry), while watching and creation validation compare against the entry reference as before; size/leverage/margin lock once any part of the entry has filled, and a target/stop edit on a partially filled setup that is still `watching` moves the filled part's TP/SL when the next run takes it as the trade (ADR-0038). The CLI only edits files under `$TPT_HOME/setups/<venue>/` (`completed/` for decoration), never a backup copy. Unattributed TP/SL rows (no `positionId`) fail closed even when levels already match or all levels are being removed, and verify-by-re-read checks `tpQty`/`slQty` as well as prices.

**Pending operations.** Combined edits ride the `pending_op` record, so a failed venue step never silently loses the non-TP/SL fields. A line-limit re-place re-prices from the line's current value, never the stale stored price. Multi-step venue operations record write-ahead intent as `pending_op` in the setup file itself (the trading core never depends on the publishing outbox): a crash leaves the record, and the monitor's next run converges it before normal processing, flagging NEEDS AGENT if it cannot align. Unalignable intent never blocks the protection paths: exit evaluation, close reconciliation, and fill detection still run that run (only new entry action waits), and a filled-first repair persists the fill record before flagging. Alignment is reconciliation for trading (the venue is queryable), the outbox for publishing, write-ahead intent for multi-step venue operations.

**Line anchor edits.** Line anchor edits keep the slope honest: on Bitunix (gapless bars) `log_slope_per_bar` is recomputed from the anchors and a supplied slope that disagrees is refused; on IBKR (CME bars skip halts/weekends) an anchor edit must carry the recomputed slope in the same invocation.

#### Manual close CLI

Closing one live setup at market on the user's word goes through `execution/close.py <setup file> [--reason "..."]`, never hand-driven broker calls (Dec 20, 2026; ADR-0024): it takes the monitor run lock before reading the setup, validates the exact venue position (positionId, symbol, side, filled quantity) and the pending TP/SL rows scoped to that position (unattributed rows, level or quantity drift, and a declared leg with no resting row all refuse; the opposite hedge leg is never touched), persists a `close_intent` of kind `manual` (refusing if it cannot persist), cancels the scoped TP/SL, market-closes the exact quantity bound to the positionId, verifies the position is gone, reads fill and venue realized from history, records `closed_manual` with the reason, archives to `completed/`, and queues the outbox transition so the exit publishes like a monitor close. A failure after submission (history lag, ambiguous response) keeps the intent and reports `pending_reconciliation`: re-running the CLI or the next monitor run reconciles from history as `closed_manual`, and no second close is submitted blind. Dry-run reads venue state and reports the exact actions, sending and writing nothing. Bitunix only in v1 (IBKR paused/paper, bracket close unproven live, refused loudly); a trade smaller than the setup size closes at what filled, provided its entry order is off the exchange and filled exactly what the setup records, else it refuses (ADR-0038); a setup still `watching` with a partial refuses until the next monitor run takes it as the trade; the multi-position kill switch is `execution/kill_switch.py` (see Safety invariants and kill switch).

#### Creation CLI

Creation goes through `execution/create_setup.py`, never a direct file write: the assistant passes setup intent as JSON (stdin or a file), the CLI refuses runtime and unknown fields, validates all-or-nothing with every bad field named, tick-rounds stated plain limit/TP/SL prices favorable-side before the wrong-side checks (so a placed SL rounding across the entry reference refuses at creation), duplicate-checks both venue dirs and `completed/`, stamps `created`/`status`, writes atomically, and places a limit/line-limit entry through `execution/place.py`, all under the run lock (ADR-0017). The result's `price_adjustments` and notes show every stated -> placed move. `--dry-run` validates (tick rounding included, so the preview shows the placed price) and reports WOULD without writing or placing (placement guards are not simulated).

#### Images

Screenshots ingest through one shared path (`lib/image_ingest.py`) behind both CLIs. At creation, repeatable `--image <path>` / `--image-label "<words>"` flag pairs (role `creation`); on an existing setup, the edit CLI takes repeatable `--image` / `--image-label` / `--image-role creation|entry|close|review` triples, in any status (documentation, never trading terms; a `completed/` setup's image lands in `completed/` beside its file), multiple images per invocation.

Both validate source, extension, size, label, and role before any write or venue action, copy the bytes next to the setup file as `<setup-id>-<role>-<short-label>.<ext>` with exclusive create (never overwrites; dedup is by destination name, recorded entry, and content hash, so identical bytes under a new label refuse and nothing is double-recorded; a recorded file missing on disk skips the hash check, name/record dedup still applies), record the `images` entries, and fail all-or-nothing with the creation or edit: a venue or save failure removes the copies and appends no entries, and images never ride a `pending_op`.

An `images` intent field and `--set`/`--unset images` refuse, so the file never records a screenshot a CLI did not copy; image removal is not built. Decorating a completed setup goes through the edit CLI (review by `--set`, images by flag); no direct-write exception remains for setup files or images. Residual: a crash between copy and save can orphan an image file that references nothing.

#### Key rules

- At most one entry type per setup.
- **Stated-price tick rounding (Dec 20, 2026, superseding "user-stated prices are exact levels and are not rounded").** A user-stated plain limit, TP, or SL price off the venue tick grid rounds favorable-side at create/edit, at most one tick, never worse across the stated level: buy-side floors, sell-side ceils (plain limit long floor / short ceil; TP long ceil / short floor; SL long ceil / short floor). The Dec 19, 2026 BTC long TP stated 47442.56 at tick 0.1 (quotePrecision 1) places and stores 47442.6. Bitunix tick is 10^-quotePrecision from trading_pairs, cached, fail-loud when unreadable (an all-integral stated set sits on every decimal grid and needs no lookup); IBKR uses the known CME instrument tick (MES 0.25) and an unknown symbol refuses rather than guessing. A move over one tick refuses loudly and asks. Both CLIs report every move (`price_adjustments` plus a stated -> placed note) and the stored setup equals the placed price, so reconcile, pending_op fragments, and close classification never drift. Computed line-limit prices keep nearest-quotePrecision rounding in the checker (PR #52); close-based trigger/exit/anchor levels are not order prices and are never tick-rounded.
- A setup with no TP is normal trading, not an edge case.
- Crypto triggers and exits evaluate on Bitunix spot closes, unless the setup declares `bar_source: "perp"` (used for XAGUSDT, which has no spot market).
- Above-1h close triggers are Bitunix-only (ADR-0005, enforced at load and in the placement guards, not only at creation.
- Exit timeframes are not restricted, so an IBKR 1d exit is allowed).
- Duplicate setup ids (same or different venue dirs, or an id already in `completed/`) flag NEEDS AGENT and neither file places.
- An unreadable sibling file conservatively blocks the same-direction lockout and occupies a cap slot.
- Position cap is 10 per venue.
- No daily loss limit and no automatic kill switch (manual only).

### Checkers (deterministic evaluation)

`check_setup.py` per venue (Bitunix, IBKR). Given a setup file, a checker fetches bars from the exchange and answers: did the trigger fire, did the exit fire? It prints one JSON object. It makes no decisions and holds no state beyond the setup's watermarks. Bars are validated before evaluation: a forming bar is never evaluated as closed, Bitunix bars must be contiguous and on the UTC grid (line math counts bars, so a gap or a shifted grid is a checker error, never consecutive bars), IBKR series must be strictly increasing, and an elapsed IBKR 4h bucket missing expected 1h bars is truncated data, never a closed bar. Bitunix spot/perp parsing normalizes deterministically before evaluation (ADR-0031): forming bars dropped, series sorted newest-first, identical duplicates deduped, conflicting duplicates and off-grid opens refused loudly.

Every bar in the output is named by role (the candle contract, ADR-0031): `evaluated_bar` (the bar the trigger verdict is about; the first triggering bar, creation or missed), `trigger_hit_bar` with `trigger_hit_close_utc`, `trigger_level`, and `catch_up` when that hit closed before the newest bar while the monitor could not see it (ADR-0044), `newest_closed_bar` (the newest closed bar fetched, the health/watermark identity), `recent_closed_bars` (newest 3 closed, oldest first), `exit_newest_bar`, `exit_hit_bar` (first missed exit bar that hit, else null), and `now_price` with `now_price_asof` (when it was read; null exactly when the price is null). Legacy `closed_bar_utc`/`close` (evaluated), `bar`/`bars`, and `exit_bar_utc`/`exit_close` are derived from the roles and keep their historical shapes; consumers read roles, never list positions. Conflating the roles caused the Dec 22, 2026 ETH wrong-candle bugs (health read the evaluated bar as newest; past-target judged a prior close).

A Bitunix `now_price` fetch failure reports `now_price: null` (and `now_price_asof: null`) and does not block close-based trigger or exit evaluation; the current price is display and placement-guard input, re-read at placement, not a gate on evaluation. The placement guard itself requires that fresh price (below). Trigger, exit, and line-limit levels come from a level source (`lib/level.py`): a fixed price or a trend line today, with indicator levels as a future source. The checker compares each evaluated bar's close against the level for that bar, whichever source supplied it.

### Execution (deterministic)

`execution/monitor.py`, run by a cron every 30 minutes at :01 and :31. It checks venue connectivity first, runs the checkers as subprocesses, walks the state machine (watching, in trade, closed, expired), places entries and closes through the venue pipes, reconciles closes from the exchange's own history (close price and realized P&L come from the fill, never from a live price), archives finished setups, and writes two artifacts: a human report and a machine handoff (`$TPT_HOME/state/last-run.json`) plus a run log.

The CLIs, and who calls them (no CLI shells out to another CLI; each is a door into shared `lib/` code, which a CLI may also call in-process):

| CLI | Caller | Job |
|---|---|---|
| `execution/create_setup.py` | Trade Assistant | Create a setup from intent, place limit/line-limit, ingest creation images. |
| `execution/edit_setup.py` | Trade Assistant | Edit a live setup state-awarely, move TP/SL, attach images. |
| `execution/place.py` | Create CLI / recovery | Creation-time limit placement of an existing setup file. |
| `execution/monitor.py` | Cron | Deterministic execution, report, handoff, heartbeat. |
| `execution/deploy_pull.py` | Builder, after merge | Pull main into the live clone under the run lock. |

The monitor also emits a heartbeat at the 20:01 run ("alive, N watching, M in trade"). When nothing is watching, nothing is in trade, and nothing is wrong, it stays silent.

### Skill (the rulebook)

`skill.md` is the instructions for the LLM assistant that creates setups: the setup schema, the creation flow, and the safety rules. It is written for the assistant, not for a human reader. The human-readable spec of how the whole system behaves lives in this README (How the monitor works, The report, Venues in depth, Safety invariants and kill switch). The code implements that spec; when the two disagree, the code is fixed to match this README.

### Venue access (the pipes to the exchanges)

Signed and order traffic never goes to an exchange directly from the agent VM; it goes through thin pipes to a second machine (the signer host). Public market data is fetched directly from the agent VM:

- **Bitunix (real money, no paper mode).** A signer script on the signer host signs requests with the exchange API keys. Position mode is HEDGE. TP/SL attach to the position by position ID. Close orders use the position side plus `tradeSide: CLOSE`.
- **IBKR (paper account).** A gateway on the signer host, reached over SSH. It needs a daily re-login from a desktop. Currently paused (an ignore flag the monitor reads at startup); the Bitunix side runs normally while it is set.

The agent VM reaches the signer host over SSH. An hourly guard restores the SSH config when a VM replacement wipes it, because the monitor depends on that path.

### Outbox (the publishing queue)

A SQLite database on the agent VM, two tables: `messages` (one row per publishable event: entry, exit, 8pm digest, and the telegram-only monitor report and heartbeat, with the structured fields, the log-card reason, and the exact published text) and `deliveries` (one row per message per channel: status, sent time, error). The journal reads a mirror of this database; it never writes to it. Its Message log shows entry, exit, and digest rows only; monitor report and heartbeat rows are feed deliveries, and at 48 a day they would flood the log.

### Watcher, digest, publishers, sync (the journal-side jobs)

- **Watcher.** After each monitor run, drains the per-run handoff queue (`$TPT_HOME/state/handoffs/run-*.json`, one file per live run beside `last-run.json`) in order, unlinking each only after processing it, and inserts a row for each new entry or exit; a watcher that misses runs loses no transition. With an empty queue it reads `last-run.json` as before. A dry-run handoff is refused even if pointed at directly. Dedup by a UNIQUE constraint on (setup_id, kind) with INSERT OR IGNORE, so nothing is published twice and a re-run is safe. A --backfill mode inserts any missing rows from the setup files.
- **Worker.** Sends pending deliveries every 5 minutes, claiming each one (pending to sending) in a single update before calling its publisher, so overlapping workers can never post the same delivery twice; settling is guarded by claim ownership. A claim older than 10 minutes (a crashed worker) is recovered and resent: delivery is at-least-once, because a crash after the POST lands but before mark-sent cannot be told from a crash before it and the channels offer no idempotency key; a duplicate after such a crash is preferred over a lost message. Any send failure, publisher or not, settles failed and never resends. A failed delivery stays failed; retry is from chat.
- **Digest.** At 20:00, inserts a holdings-and-waiting row when positions are open or setups are waiting. This is not the 20:01 heartbeat.
- **Feed.** Right after each monitor run, reads the handoff and publishes the run to Telegram: the report body verbatim as a telegram-only row, delivered immediately through the worker, with the runbook's silence rule (nothing watching, nothing in trade, no errors, venues ok or paused publishes nothing; a paused health-line-only report is silence) and the 20:01 heartbeat as its own message. Errors and venue faults always speak. Dedup by run time, so re-running on the same handoff publishes nothing twice; a missing, stale, malformed, or dry-run handoff, or missing Telegram credentials, fails loudly and queues nothing. Discord never receives monitor reports.
- **Publishers.** Discord (per-channel webhook, one POST) and Telegram (a BotFather bot added to a channel or group as admin, one POST), behind one interface so a channel can be added or removed as a config change. Each reads the outbox, posts, and records delivery state. There is no Retry button anywhere; a failed delivery is retried from chat.
- **Sync.** Copies the setup files, images, and an outbox mirror from the agent VM to the journal host. The journal shows a "synced at" time.

### Journal app (the read-only mirror)

A web app on the journal host, public URL, no login. The public URL is a deployment setting (nginx + DNS on the journal host), not something in this repo, so a mirror serves its journal under its own domain. Four tabs: Trades (active and closed, with "Never entered" for setups that never filled), Trade detail (terms, images, review, entry and exit events), Message log (the outbox: log cards with reason and realized P&L, published text, per-channel delivery state; no schema is shown), Stats (win rate and P&L by thesis vs reps). A suggested setup (`origin: "ai"`) shows a `From: AI` chip on its card and a `From: AI` terms row; user setups show neither. The 8pm digest waiting line uses the same succinct line-trigger wording as the report. Read-only in every sense: no edit controls, no retry buttons, no write endpoints.

Decisions baked into the design: test trades (anything under $20 margin) are hidden, not counted; only the $20-margin trades are backfilled with categories and reviews; the outcome is price-based (entry vs exit, scratch within ±0.10% direction-adjusted price move; fees and net realized P&L never decide W/L/S and stay separate fields; [ADR-0018](docs/adr/0018-price-based-outcome-classification.md)); entry and exit prices are shown; size and P&L do not go out in published messages, but they stay visible in the journal itself; the published exit headline carries the outcome tag with the direction-adjusted percentage move, e.g. `BTC short closed (W +1.2%)` (no tag when the recorded prices cannot support it, never a net-based fallback).

## How the monitor works

One job, `trading-monitor`, runs every 30 minutes at :01 and :31 PT, one minute past the bar close so the exchange has finalized the closed bar. The work is a deterministic script, `execution/monitor.py`. A cron agent runs it, then runs `outbox/feed.py` to publish the report or heartbeat to Telegram, and handles only what the scripts flag. The agent never re-decides the scripts' decisions. A second job, `trading-monitor-feed-retry`, invokes the same script with `--feed-retry-only` every five minutes (ADR-0036): it runs the full monitor only while a feed-down retry window is pending (below) and otherwise exits skipped writing nothing.

A run lock (`$TPT_HOME/state/monitor.lock`, held with `flock` for the whole run) guarantees one run at a time. A run colliding with another holder (a slow run, creation placement, an edit, a deploy pull) waits up to 120 seconds for the lock, then exits as skipped with an error in its handoff, loud and never silent; it writes no handoff file, so it cannot clobber the holder's output. Creation (`execution/create_setup.py`, including its placement through `execution/place.py`) and setup edits (`execution/edit_setup.py`) take the same lock across their read-execute-writeback sequences, waiting up to a bounded timeout for a run in progress; past the bound placement places nothing and defers to the monitor's next run (which retries a limit setup with no `order_id`), and an edit is refused with nothing applied. No path ever mutates unlocked.

#### Run order: connectivity first

Before checking any setup, the monitor confirms the venues are reachable: the Bitunix signer responds, IBKR `GET /iserver/accounts` returns the account, and each bar feed is fresh (the newest closed bar no more than one interval old), probed once per distinct role and timeframe the venue's setups need (ADR-0033). Which bars a setup needs follows its status: the trigger timeframe while watching, the exit timeframe in trade (the trigger timeframe when it has no close-based exit), and both while `watching` with a fill already on file; the exit is judged on the exit series' own newest closed bar. A venue that cannot be reached is skipped for that run; "cannot fetch" is never treated as a close, a trigger, or a no-trigger. An IBKR 401 means the session expired and the user re-auths from a desktop. When `$TPT_HOME/config/ignore-ibkr` exists, IBKR is paused entirely: no connectivity check, no setup evaluation, no orders. Bitunix runs normally, and the user takes over anything active on IBKR while the flag is set.

#### A blind timeframe evaluates no bars, and blindness is loud

A bar feed that is unreachable or stale (newest closed bar more than one interval old) makes its timeframe blind. One exception first: a stale Bitunix probe at a close boundary is usually bar-publish lag (Dec 22, 2026, the 00:01 PT run probed ETH 4h before the just-closed bar published and skipped every 4h setup), so the checker first aggregates the missing newest closed bar from its complete same-source 30m sub-bars when native history lags (the Dec 22 lag ran ~14 minutes, past the retry bound, while the 30m bars were complete and their aggregation matched the later-published 4h bar exactly; incomplete coverage or a deeper gap never synthesizes), and the monitor still re-runs a stale probe fetch with exponential backoff (2/4/8/16/32s, 62s bound per stale timeframe) before marking blind; a fresh retry replaces the cached probe and the run evaluates the published bar; the probe reads the newest fetched bar's identity, never the evaluated (creation) bar, and before blinding it reads the same synthesis/source directly through the setup's Instrument, re-running the checker once so the cached probe carries the fresh bar (Dec 22, 2026 00:17 PT still blinded at 257 min after retries though synthesis had the bar). Only a feed still stale after that goes blind. No trigger evaluation, no entry placement or move priced off bars, and no close-based exit for setups on that timeframe while blind; order lifecycle still runs on the reachable order API (max-wait expiry, pending_op repair, fill detection), so a filled or expired limit is never stranded by stale bars; setups on fresh timeframes on the same venue still process. Only the bars a setup needs can block it (ADR-0033): an open position with a stale 4h trigger and a fresh 30m exit still evaluates its exit, and a fill on file with one stale feed keeps the side whose feed is fresh (taken as the trade either way, its exit checked only on fresh exit bars). The monitor reports the venue stale on every run any timeframe stays blind, with how long it has been blind, and the run log names the stale timeframe. A position already open on a blind timeframe keeps its exchange-side TP and stop, which rest on the venue's servers; the close-based exit cannot fire while blind, and the position renders in ERROR with its terms and the reason `Bar feed stale, exit not checked; retrying every 5m until the next poll` (ADR-0036, the owner's pick over LIVE (unverified)). A checker feed error on an open position (bars unreachable, signer fine) renders the same ERROR block with `Feed down, exit not checked; ...` instead of dropping the position from the report. On Bitunix the monitor still asks the order API whether that TP or stop closed it: a position that is gone reconciles from history and archives that run, and a check that fails or cannot be reconciled flags NEEDS AGENT with the position still listed in ERROR. IBKR gets no such check while blind. Either fault also schedules retries: the run records `$TPT_HOME/state/feed-retry.json` (next retry in five minutes, deadline the next regular poll), the retry job re-runs the full monitor every five minutes until the feed recovers or the poll arrives, and a recovered feed clears the state. A still-down feed repeats its ERROR block on each retry run. Offline/expired venues keep LIVE (unverified) and schedule no retry window.

#### The loop

Each run scans every setup file in `$TPT_HOME/setups/bitunix/` and `$TPT_HOME/setups/ibkr/`, alphabetical by id, skipping any setup whose venue was unreachable. Each setup is handled independently: an error on one setup never stops another.

#### Watermarks

Per setup, per timeframe, the setup file stores the `open_utc` of the last bar evaluated. Each run, the checker fetches recent bars, drops any forming bar, and compares the newest closed bar's open to the stored watermark. The same open, or an older one from a lagging feed, means already evaluated, silent for that timeframe. A newer one means evaluate, then write the new open back. Entry triggers and exits both walk all missed bars in order (ADR-0044), so a level that broke on an earlier missed bar and recovered by the last bar still fires. Watermarks are monotonic in every setter (ADR-0031): the stored value is max(existing, stamp), so a stale or misroled checker output can never move one backward and re-walk evaluated bars; an unparseable stored stamp refuses loudly instead of being overwritten.

On the first run for a setup, the walk starts at the bar most recent when the setup was created, so a setup created after its trigger bar closed still fires (the placement guard still applies). A hit that closed before the newest bar and at/after creation is a missed trigger (`catch_up`): the report names its timeframe, close time in PT, close, and level (a `Catch-up:` line on the LIVE block when it enters late; the SKIP/ERROR reason otherwise), the handoff carries a `catch_up` outcome list, and it enters late only while the setup is still valid: newest close and fresh current price not past target, no stop close crossed and no exit hit at/after the trigger bar, current price not at/beyond the stop, and every placement guard passes. Validity applies to every stale hit, creation bar included. An invalidated missed trigger is reported and consumed, and the setup keeps watching for a future trigger; a stop-invalidated hit does not consume a later fresh trigger, and past-target never overrides an invalidation. Max wait is judged by trigger time: a hit that closed at/before `created + max_wait` enters on the first evaluating run after the deadline (past-target then is still the mental winner); a hit after the deadline, or an invalidated in-window hit, expires with the missed trigger named. While blind past max_wait, a line/price trigger setup defers expiry until the feed returns (no resting order exists to strand); limit, line-limit, and market entries keep expiry-first. An IBKR hit that closed at the session end still requires manual entry, whenever it is discovered. Past-target is judged only on the newest (trigger) close and the placement guard's current price, never the creation/prior bar: a prior bar already beyond the target falls through to the newest bar when price has come back inside it (Dec 22, 2026 ETH long, trigger 1448.02, target 1480.45: prior 4h close 1508.42 archived the setup though the trigger close was 1453.01 and current 1453.35); a newest close at or beyond the target is still a mental winner (`closed_past_target`), and a genuinely past-target current price still closes at the placement guard. The trigger watermark advances on every evaluated bar, including a `no_trigger` evaluation and a guard refusal (pairing, cap, lockout, market-close; refusals still consume no entry attempt), so a blocked trigger re-evaluates the newest bar next run instead of re-firing a stale creation or missed bar (the refusal report names the consumed missed trigger); only a genuine placement failure keeps the trigger event for its bounded retry.

The exit watermark is seeded at entry/fill from the fill bound (the venue fill time when reported, else `order_checked_at`, the last run the order was seen unfilled, or an adopted order's submission time, whichever is later), so exit bars closing after the fill are walked even when detection lagged or the checker errored, and a bar that closed before the position existed can never trigger the exit (a market fill found on a later run after a lost response keeps that fill-time seed, never the newest bar); after each run where the exit is evaluated and does not fire, the watermark advances to the newest closed bar on the exit timeframe, so a changed exit level applies only to bars closing after the change. The edit CLI enforces the same rule at edit time: an exit edit on an in-trade setup (including a timeframe change) seeds the exit watermark to the newest bar already closed, and a line/trigger_price edit on a watching setup seeds the trigger watermark the same way, so neither level can fire on a bar that closed before the edit.

Bars that closed while blind are still in the walk when the feed comes back: the normal fetch is 10 bars, and when a trigger or exit watermark (or the creation bar) is farther behind the checker widens the fetch to cover the gap, Bitunix capped at the API's 500-bar limit and IBKR via its covering fetch. If coverage cannot reach the first unevaluated bar, the output flags `trigger_evaluation_incomplete` or `exit_evaluation_incomplete`, the monitor flags NEEDS AGENT, and the watermark stays where it is instead of advancing past bars it never evaluated; past max_wait, impossible trigger coverage expires loudly with the missed trigger unprovable.

#### State machine

A setup is `watching` (waiting for its trigger or fill), `trigger_retry` (a failed entry being retried), or `in_trade` (position open). Terminal statuses are `closed_past_target`, `closed_exit`, `closed_tp`, `closed_other`, `trigger_failed`, `expired`, and `discarded`. When a setup reaches any terminal status, after reporting the outcome the monitor moves its file to `setups/completed/` under the same venue. Archiving never overwrites an existing completed file or image: a terminal file still at the top level is half-archived and self-heals into `completed/` on the next run, and a setup present in both places flags NEEDS AGENT with both files left untouched.

The monitor only scans the top level of the setups dirs for trading (the pre-scan also reads `completed/` ids so an archived id cannot silently go active again), and it never deletes a setup file. Persistence is snapshot-based: any mutation a run makes to a setup (same-status changes such as a placed `order_id` or an attempt count included, with or without a `watermarks` key) is written back.

#### Entry flow

When the checker reports a trigger, the monitor runs the guards in order before placing anything:

1. **Idempotency.** If this setup's order or position already exists, treat the entry as placed and set `in_trade`, recording the fill, position, and exit watermark exactly like a detected fill. No second order.
2. **Pairing.** The setup's `chart_feed` must match the class's bar source, and each anchor price must match an exact OHLC value on its own bar, to the cent at or above $0.01 and to matching magnitude-aware precision below it, including the exit line when the exit is a line; a line is exactly two anchors, and pairing runs wherever a line is involved (entry or exit) on every placement path, first placement, plain-limit re-place, and line-limit move alike, so a creation refusal is never placed by a later retry and a line edit re-pairs before the next move. A mismatch refuses to arm: no placement, a report of the refusal, and the setup stays `watching`. A pairing refusal does not consume a retry attempt. Anchor bars that cannot be read (feed or gateway down) are a checker error, not a refusal: the trigger is kept and retried (ADR-0035).
3. **Market-close trigger (IBKR only).** If the triggering bar's close coincides with the market close (MES 17:00 ET, stocks 16:00 ET), do not place. The market is closed at the trigger, so the monitor reports that manual entry is required and leaves the setup in `watching`. The trigger event is consumed, so this notifies once. Bitunix is 24/7 and has no market close. A futures 1d trigger evaluated on the settlement close is the exception, but it is gated off in the checker (`SETTLEMENT_EXCEPTION_ACTIVE = False`): the Nov 30, 2026 gateway test showed the forming daily bar tracks live last trade, not the settlement, so the exception does not work in practice and 1d futures triggers stay manual-entry.
4. **Placement guard.** A market entry re-reads the current price immediately before placing (never the connectivity probe's cached checker output); if it has already reached the target, treat the setup as past-target, notify, and close it. A catch-up entry also refuses when that fresh price is at/beyond the stop (ADR-0044). The price must be a fresh `now_price` (ADR-0031): present, positive, and read within 300 seconds (`now_price_asof`); a missing, stale, or future-dated price refuses placement loudly (NEEDS AGENT) and the evaluated bar's close is never a fallback, because a past candle cannot judge a current-price rule. A limit or line-limit placement instead measures its limit price, first placement and replacement alike: a limit beyond the target refuses even when current has not reached it, and a pullback limit inside the target places even when current is already past it, because the fill happens at the limit price.
5. **Same-direction lockout.** Same-direction adds (averaging down / adding on) are not supported yet and are refused until designed. A setup may not place while another setup already claims its (venue, symbol, direction) slot, regardless of size: same venue, symbol, and direction, in `watching`, `trigger_retry`, or `in_trade`, that already placed or was created first. On Bitunix, same-direction orders on one symbol merge into a single position (hedge mode) and the order detail carries no position id, so two setup files would claim one exchange position with conflicting TP/exit ownership and wrong P&L attribution.

The second setup is refused and stays `watching`, rendering SKIP with reason `Same-direction setup <id> live; adds not supported yet`. It can place once the claimant resolves (closes and archives, expires, or fails). The opposite direction on the same symbol is a separate hedge-mode position and places normally. A setup never claims against itself, so re-placing its own plain limit and moving its own line limit are unaffected.
6. **Position cap.** Ten open positions per venue, and resting entry orders hold cap slots from placement (they fill into positions with no further guard). At the cap, do not place; report the skip and leave the setup `watching`. A cap skip does not consume a retry attempt. The run count starts from setups already `in_trade` or holding a placed resting order (partial exposure included) and increments exactly once when a setup claims a slot during the run (market entry, limit placement, fill detection, idempotency hit, line-limit order found filled on the move backstop); a terminal transition (close, expiry, cancel) frees the slot for a later setup in the same run.
7. **Account state.** Read leverage and margin mode and set only what differs (see Venues in depth). The effective values are the setup's declared ones when present, otherwise the global Bitunix default of 5x Cross. A set that fails for any reason, or a verify-by-re-read that does not show the wanted values, fails the entry closed: nothing is placed at whatever leverage the account happens to be in. A change is also refused while a position is live on the symbol, so a new setup never mutates a live position's leverage.

Then the monitor places the entry (market order with TP attached) and records the order id. On failure it increments `entry_attempts` and sets `trigger_retry`. **Retry is capped at 3 attempts per trigger event**; after the third consecutive failure the setup becomes `trigger_failed`.

Bitunix placement is idempotent across lost responses (ADR-0016): a write-ahead `placement_intent` with a deterministic `clientId` persists before the venue call, an ambiguous failure (timeout, lost response) keeps the intent and the next attempt reconciles by `clientId` before placing (adopting the existing order or an exactly attributable position, or placing with the same `clientId` only when both the pending query and order detail definitively report it absent; the venue does not deduplicate `clientId`, live-verified Dec 13, 2026, so this query is the only guard against a double order), and only a definitive venue rejection can exhaust to `trigger_failed`; an unresolved intent flags NEEDS AGENT and never archives. Every entry order, first placement, move, or re-place, goes through one path (`ensure_order`, ADR-0040): settle a lost earlier order, run the guards for that kind of order, take a move's old order off and read its fill again, send once (`submit_order`, ADR-0034). A move skips the same-direction and cap guards, because its order already holds both. One function settles a leftover intent, and everything that could send or archive over it calls that first: the monitor at the start of each setup, `place.py`, a move or re-place, an edit's repair, a fill check, and expiry (ADR-0039). In the monitor that is before anything else looks at a waiting setup, stale bars included (ADR-0032): filled goes `in_trade`, a resting limit is recorded, a definitively absent order clears the intent, and an unclear answer (or a market order that is neither filled nor gone) flags NEEDS AGENT and stops, so a no-trigger bar, a past-target verdict, or expiry never acts over a possibly live order. Venue code 20007 ("Order not found, please try it later") is an unclear answer, not an absent order (ADR-0035): the intent stays and nothing is placed until a later read finds the order or a human settles it, unless the recorded order still rests, which proves the replacement was never sent. A venue code in the body of an HTTP error is a definitive rejection like any other; a bare HTTP status (400-599) is an ambiguous failure, and "not found" from SSH or a gateway never reads as an absent order.

#### Market entries

A market setup has no trigger condition, so the monitor places it deterministically on the first run that can evaluate it, through the same entry guards as a fired trigger (idempotency, pairing for a line exit, placement guard, lockout, cap, account state). A setup created while the monitor was blind or down, or whose creation placement was skipped, places on the next evaluating run instead of waiting forever; blindness defers placement, max-wait expiry still runs first, a guard refusal stays `watching` and retries next run, and a past-target current price closes it `closed_past_target` without placing. The creation CLI does not place market entries.

#### Limit entries

A limit order is placed at creation by `execution/create_setup.py` through `execution/place.py`, not by the monitor run, under the same run lock the monitor holds (see above), so creation placement and a monitor run can never interleave.

The monitor watches for the fill by querying the order status each run: filled means the position is open, so it records the fill price, seeds the exit watermark, and sets `in_trade`; still open means waiting; cancelled or rejected on the exchange means `trigger_failed` with no auto-retry, unless part of it filled: what filled is then the trade (below), never a silent archive. Every order status is read by one classifier, `order_state` in `lib/broker.py` (resting, partial, filled, gone, unknown): rejected is gone, and an unrecognized status flags NEEDS AGENT instead of being guessed (ADR-0032).

A limit setup with no `order_id` yet (creation-time placement failed) is retried by the monitor under the plain-limit replacement guards (pairing, TP guard on the fixed limit price, adapted idempotency, same-direction lockout, cap, account state), up to 3 attempts. **The first partial fill is the whole trade** (ADR-0038), however small: the run that sees any of a limit, line limit, or still-working market order filled saves the fill, cancels the rest, reads the order again (a fill during the cancel counts), finds the position, and goes `in_trade` with `filled_qty` set to what actually filled. Nothing is placed for the remainder, and the normal in-trade exit owns it from there. TP/SL resting at another quantity, such as the ordered one, are re-placed at what filled; a missing leg flags NEEDS AGENT and the trade carries on. If the cancel does not take, or the order, its filled quantity, or its position cannot be read or matched, it flags NEEDS AGENT, stays `watching`, archives nothing and enters nothing, and the next run tries again; the exit of a recorded position that is open is still checked meanwhile. A recorded position whose quantity differs from what filled is flagged and still goes `in_trade`, exit included. A setup left `watching` with a partial by an older version is taken the same way on its next run, before expiry, edits, or any placement. IBKR partials are only recorded, and flag NEEDS AGENT when an exit is set: their bracket legs are full size, so the rest cannot be cancelled safely. When the partial's position is already gone (its TP or stop fired, or it was closed by hand), the same run settles it: the rest of the entry is cancelled and the order read again, and the close is reconciled and archived only when nothing of ours still rests and what our orders filled equals what closed (the recorded fill, or the history row's largest quantity when more filled into the same position first). Anything else, including an order or history that cannot be read yet, flags NEEDS AGENT, keeps the setup, and places nothing more for it (ADR-0037). An order that fills in one go records no `filled_qty`.

#### Line-limit entries

The checker reports the buffered limit price at the current (forming) bar (`line_limit_price`: ray value at the bar's open offset inside the line by `line_limit.buffer_pct`, short below and long above, then rounded nearest quotePrecision; absent buffer = 0, legacy exact-line). It also reports the raw line value and signed near-miss distance percent (newest closed bar extreme vs line) for buffer grading; the monitor records the smallest near-miss while resting and the fill distance from the line. The monitor moves the limit there when a new bar opens, by cancel plus re-place (there is no modify endpoint), and only when the value changes, so polls inside a bar never move it. The move runs the line-limit replacement guards: pairing re-verifies the line, and the TP guard measures the new limit price, not the current price; the old order's state is verified first (a filled order means `in_trade`, a gone order means place from scratch); there is no cap check, since a move opens no new position.

If the new price is past the target, the setup closes past-target and the old order is cancelled with it. An order with any fill never moves: that fill is the whole trade (ADR-0038). The fill is read again once the cancel is verified, so quantity that filled in between becomes the trade too and no replacement is sent; if that fill cannot be read or matched to a position, nothing is placed and it flags NEEDS AGENT. If the re-place fails after a successful cancel, the order id and stored price are cleared so the next run retries from scratch. No outcome archives a setup holding a fill as unfilled (ADR-0032). A cancel that keeps failing never archives the setup while the old order still rests: exhaustion flags NEEDS AGENT and keeps it watching. Bitunix only.

#### Exit evaluation and close reconciliation

A setup's exit is a price level or a line, never both. It fires when a missed bar's close goes beyond the level (below for long, above for short) or beyond the line value at that bar. On a hit the monitor cancels the pending TP/SL orders bound to that position (scoped by `positionId`, never symbol-wide, so the opposite hedge leg keeps its TP/stop), then closes at market and reads the fill from the close order, never from a live price.

For IBKR, attribution is scoped, never venue-wide: the setup's own bracket leg order ids are read first (a filled TP/stop closes the setup even when another position keeps the ledger non-zero), and the position row is the account's scoped portfolio row for that symbol and contract, checked against direction and quantity.

The ledger is an account total: it is attributed to a setup only by elimination when it is the sole IBKR setup in trade and no scoped row exists (with the breakeven guard: a position exactly at its fill also reads 0.0, so flat is only concluded when an exit order filled or the orders are gone); with multiple IBKR setups in trade and no scoped row, the ledger P&L is unattributable, is not displayed, and an exit close is blocked NEEDS AGENT rather than closing a possibly wrong position.

Declared bracket legs with no recorded id are adopted from account orders only as a unique child matching parent, type, side, price, quantity, and conid; a leg that cannot be adopted flags NEEDS AGENT (`bracket_legs_missing`) and blocks a market close under the possible orphan. An exit walk that cannot cover every bar after the stored watermark (truncated fetch, incomplete bucket, watermark ahead of the newest bar) flags `exit_evaluation_incomplete`, never advances the watermark, and never closes on a partial window; IBKR exits evaluate on 30m/1h/4h/1d (1w exit is not built and errors loudly).

Position existence and close reconciliation run independent of checker success: a TP that filled while the feed errors reconciles the same run, and only exit evaluation waits for the checker.

For Bitunix, the check reads the live position by `position_id`. A setup in trade with none recorded (the entry filled short, or the position was not visible yet) is matched by what its own entry order filled (ADR-0035): an open position of that side and quantity is adopted, with `filled_qty` recorded when it is short of the size; otherwise the one closed position of that side and quantity opened within 10 seconds of the fill is reconciled as its close. No match, several, or an order that filled nothing flags NEEDS AGENT and retries next run. When the position is gone, the close is reconciled from the exchange's history positions by `positionId`, using the history `closePrice` and venue-reported `realizedPNL`, which is net of fees and funding (live-verified Dec 13, 2026: gross - fee + funding matched `realizedPNL` exactly on a closed trade, funding positive meaning received), and the fill is classified TP vs SL against the levels with a 0.5% tolerance. A fill at neither level is the exit close when the monitor's persisted `close_intent` is on file (proof it submitted the exit close), else when the checker still reports a complete `exit_hit`; TP/SL proximity wins over both, and anything else is `closed_other` (Dec 18, 2026: an exit close whose history read missed reconciled next run as `closed_other` because nothing on file said the monitor had fired it).

A TP order still pending at the setup's target and bound to this position (or unattributed; another leg's TP at the same price is ignored), identified with a tight 1e-9 relative tolerance, is contradictory state and flags NEEDS AGENT instead of reconciling. Before that reconcile, a setup recorded as a partial has the rest of its entry cancelled and read again, and it archives only when nothing of ours rests and filled equals closed, else NEEDS AGENT (ADR-0037). If the history read fails, the position is not in history, or the history fill/realized is zero, negative, or non-finite, the monitor flags NEEDS AGENT, leaves the setup `in_trade`, and retries next run; a bad fill is never recorded or archived as truth, and there is no silent fallback to a computed gross realized.

History pagination parameters are unverified and never guessed: a response reporting more rows than it returns is treated as truncated and flags instead of reconciling from a partial page. It never guesses a close from the spot price. The exit-close sequence cancels TP/SL before closing at market (closing first could let a leg fill and open the opposite position); if the close then fails, the position may be unprotected until the next evaluating run retries or a human re-arms/closes it, and the error says so explicitly with the stripped levels. There is no auto-re-arm: an errored close may still have filled. After the market close the position is read again before the close is recorded: one still open (a close that filled short) is never archived, it flags NEEDS AGENT, and the next evaluating run retries the exit on what is left, which has no TP/SL until then (ADR-0037).

Close orders carry no `placement_intent`: a close is bound to `positionId` with `tradeSide: CLOSE`, position existence is checked before exit evaluation each run, and a lost-response close reconciles from history next run before any second close could be placed, so the fail-stop is explicit rather than a duplicate-close risk (ADR-0016). Bitunix exit closes do persist a `close_intent` (kind, position, quantity, then the venue order id on submission) before the cancel/close sequence, for attribution rather than duplicate protection (ADR-0022): it is cleared when the close is recorded, when the cancel fails or the venue definitively rejects the close, and when a later run finds the position still open; an ambiguous submission failure keeps it for the history reconcile. IBKR has no close intent (paused, paper).

#### Max wait

Measured from `created`; defaults are 1W two months, 1D two weeks, 4H/1H/30m two days, and an explicit `max_wait` in the setup file always wins. When it elapses without a trigger or fill, the setup expires; for a limit entry the live limit order is cancelled on the exchange first, so no live order is left behind. Expiry checks fill state first: an order that filled just before `max_wait` transitions to `in_trade` (fill recorded, exit watermark seeded) instead of expiring, and so does a partial fill, with the remainder cancelled (ADR-0038). The order is re-read after the expiry cancel, so a fill that landed in between goes `in_trade` instead of expiring (ADR-0032).

#### Error handling

On any checker error, unexpected API response, or state the script does not know how to handle, the script stops that setup: it leaves the file unchanged, records the error with a NEEDS AGENT marker in the log and the handoff, and continues with the other setups. One exception: a checker error on a line-limit run does not blind fill detection. With an order resting, the monitor still reads its status from the exchange (only the move is skipped, since it needs the line value); consecutive checker errors count on the setup (`checker_error_streak`, reset by a good checker run), report an ERROR item, and escalate to NEEDS AGENT at 3. A systemic error stops the whole run. The script never guesses, never places or cancels an order on ambiguous state, and never treats an error as a signal. The agent investigates what the script flags; that is the judgment part.

#### Handoff, log, dry-run

Each run writes `$TPT_HOME/state/last-run.json` (run time, report, heartbeat, errors, log path, setups changed, `setup_mirror` freshness verdict, dry-run actions, venue status), a per-run copy queued at `$TPT_HOME/state/handoffs/run-<...>.json` for the watcher to drain losslessly, and a run log at `$TPT_HOME/state/run-<YYYY-MM-DD-HHMM>.log`, all atomically (temp file plus rename), so readers see the old run or the new one, never torn JSON. The run log records actions, not only outcomes (Dec 18, 2026): every trigger and exit evaluation with its verdict and the close/level judged, every entry and close submission with the venue response and order id (or the failure), position checks, and every history reconcile attempt with its row count, reported total, and found/missing result, so a close is accountable from the log alone. `monitor.py --dry-run` does everything except place, cancel, or modify any order and modify any setup file; instead it logs each action it WOULD take.

A dry run writes its own handoff (`$TPT_HOME/state/last-run-dry.json`, marked `dry_run`) and log (`run-<...>-dry.log`) under its own lock (`monitor-dry.lock`), never the real handoff, so simulated transitions can never be published by the watcher or dedup-suppress the real entry message, and a dry run can never make a live run skip. Dry-run is how the system is verified without live orders. Two runs with the same setup files, bar data, and API responses produce identical outputs.

The Chart Space Manage mirror auto-refreshes (ADR-0028). The Space host cannot see `$TPT_HOME/setups` (separate filesystem), so its Manage pane reads setup rows the agent mirrors into the Space DB. `lib/setup_mirror.py` hashes the active setup files canonically (raw bytes, terminal files excluded); the monitor handoff and every create/edit/close CLI result carry `setup_mirror {source_hash, generated_at, trigger, refresh_needed, previous_source_hash, marker_updated}`, with `$TPT_HOME/state/setup-mirror.json` recording the last announced hash (live runs and successful mutations mark it; dry-runs and refusals never do). After a handoff with `refresh_needed`, and after every successful create/edit/close, the agent runs the Space's `scripts/tpt_setups_rows.py --trigger <monitor|create|edit|close>` on the VM, passes its JSON verbatim (freshness metadata included) to the Space action `importTptSetups`, and verifies `listTptSetups` reports the same `sourceHash` before calling the mirror fresh. The pane shows mirrored time + short hash, labels a mirror older than 35 minutes (or unknown hash/age) STALE, and auto-requests one sync per stale snapshot as backstop. Rows also carry automatic chart-overlay geometry (`lib/setup_overlay.py`: entry/TP/SL/exit, live vs watching, no size/P&L), so active setups paint on the chart without a hand-saved copy and a stale mirror labels STALE on the chart itself (ADR-0029). Setup files stay truth; the mirror is display-only and no refresh path writes a setup file or an order. The report and run log carry none of this: goldens stay byte-identical.

#### Heartbeat and silence

Once a day, at the 20:01 PT run, the monitor emits a one-line heartbeat to Telegram even if that run would otherwise be silent: `Heartbeat: alive, N watching, M in trade`. Silence is a claim, not an absence: a quiet run asserts every dependency was reachable, every bar was fresh and complete, every setup was evaluated, and nothing changed. When nothing is watching, nothing is in trade, and nothing is wrong, the monitor stays silent. Any dependency unreachable or stale, any status change, any expiry, any order placed, filled, failed, or refused, any pairing refusal, and any open position always report. A truncated bar on a market holiday is expected (note it, do not trade it).

## The report

The report format is frozen. It never changes without the user's word, and any proposed change comes as at least three options to pick from. No unilateral format change, ever. Implementation lives in `lib/report.py`; the output is pinned byte-identical by `execution/tests/test_report_goldens.py`.

#### Sample

Verbatim from the golden fixture `report_mixed` in `execution/tests/fixtures/report_goldens.json`:

```
IBKR paused · Bitunix ok

**EXIT:** BTC long (W +1.4%), SOLUSDT long (W +1.4%)
**LIVE:** XRPUSDT short, BTC short (unverified)
**WAIT:** ETHUSDT long @3100.5, BTC short — 4h close under uptrend, LTCUSDT long @45.57
**SKIP:** LTCUSDT long
**ERROR:** ADAUSDT long

Crypto Bar: 1h, 5:00 PM - 6:00 PM PT

**BTC long closed (W +1.4%) — Bitunix**
Entry: 90000
Close: 91234.5
Realized: +12.35 USDT

**SOLUSDT long closed (W +1.4%) — Bitunix**
Entry: 90000
Close: 91234.5
Realized: -3.20 USDT

**XRPUSDT short — Bitunix, 50x**
Entry: 2.1534
Current: 2.1701
TP: 1.95 (-0.2)
SL: 2.3 (+0.1)
Exit: 30m close above downtrend
Unrealized: -1.50 (USDT)

**BTC short — Bitunix, 50x**
Entry: 2.1534
Current: 2.1701
TP: 1.95 (-0.2)
SL: 2.3 (+0.1)
Exit: 30m close above downtrend
Unrealized: -1.50 (USDT)
Unverified this run

**ETHUSDT long — Bitunix (waiting)**
Limit: 3100.5
Current: 3150.25
TP: 3400
Exit: 1h close below 3000

**BTC short — Bitunix (waiting)**
Trigger: 4h close under uptrend
Current: 3150.25
TP: 3400
Exit: 1h close below 3000

**LTCUSDT long — Bitunix (waiting)**
Trigger: 4h close above 45.57
Current: 3150.25
TP: 3400
Exit: 1h close below 3000

**LTCUSDT long — Bitunix**
Trigger: 4h close above 45.57
Target: 46.9
Current: 47.1
Reason: TP exceeded

**ADAUSDT long — Bitunix (error)**
Trigger: 4h close above 45.57
Target: 46.9
Current: 47.1
Reason: Pairing refused
```

#### Shape

Health line (only when a venue is not ok), then the labeled state lines in the order `EXIT:`, `LIVE:`, `WAIT:`, `SKIP:`, `ERROR:`, each omitted when empty, then one Crypto Bar line for the whole run, then one block per setup, exits first, then live, then waiting, then skipped, then in error, in the same order as the state lines. A blank line separates each section, a full empty line separates blocks, and an empty section is omitted entirely with no blank line left behind. No setup IDs and no order IDs anywhere in the report. There is no Events section: expiry and terminal failures render in SKIP, retryable failures render in ERROR.

#### Health line

If both venues are ok, the health line is omitted entirely, no placeholder, no "all ok" line. If at least one venue is not ok, it appears first, showing the status of both venues: `IBKR <status> · Bitunix <status>`. Statuses are `ok`, `offline since <time>` (cannot be reached; the time is when the monitor first observed it unreachable), `expired since <time>` (reachable but the session dropped, HTTP 401), `stale <duration>` (API reachable but the bar feed is stale), or `paused` (the ignore-ibkr flag is set; IBKR is skipped intentionally, not a failure). Any other HTTP error, such as a 500, reads as `offline`; only the 401 gets its own word.

A venue that is both unreachable and stale reads as `offline`. Known limitation: the Bitunix signer does not surface the HTTP status, so a Bitunix 401 reads as `offline`; the IBKR session expiry is the case that matters. Positions on a down (offline/expired) venue are marked `(unverified)` in their state line and carry an `Unverified this run` line in their block. A position whose exit feed is stale or down renders in ERROR instead (ADR-0036): header with `(error)`, Entry/TP/SL/Exit terms, no Current or Unrealized, and a Reason naming the fault and the five-minute retries. Positions on fresh timeframes verify normally even when another timeframe is stale.

#### State lines

`**EXIT:**` lists each position that closed this run as `Ticker direction (W +1.2%)`: the letter and the percentage both from the direction-adjusted price move entry to close (above +0.10% W, below -0.10% L, within the inclusive ±0.10% band S; a short exiting lower is positive; raw price move, never the leveraged return; two significant digits, exact zero as unsigned `0.0%`). Fees and net realized P&L never decide the letter ([ADR-0018](docs/adr/0018-price-based-outcome-classification.md)), and a close whose recorded entry/close prices are missing or invalid carries no marker, never a net-based fallback. The same tag renders in the closed block header and in the published exit headline (`BTC short closed (W +1.2%)`).

`**LIVE:**` lists each in-progress position as `Ticker long` or `Ticker short`. `**WAIT:**` lists each waiting setup: a limit entry with a live limit order as `Ticker direction @LIMIT`, a price entry waiting for a trigger close as `Ticker direction @TRIGGER`, and a line entry waiting for a trigger close as `Ticker direction — {trigger}` (no @price, there is no single price for a line). A line trigger renders succinctly (Dec 18, 2026, the user's requested wording): `{timeframe} close under uptrend` / `{timeframe} close over downtrend`, the trend word from the line slope (rising is uptrend, falling is downtrend; a flat line reads `close over/under the line`), computed from the setup, never the authored `trigger` text. Anchor pairs render on their own line indented under the Trigger/Exit condition, aligned under the condition text (Dec 18, 2026, the user's scoped format change), and in journal Terms. A waiting line-limit block carries an Entry line above its Limit line (Dec 19, 2026, 11:21 PM PT): `Entry: {line timeframe} line-limit {uptrend/downtrend}` by line slope (flat/unreadable `line-limit on the line`), anchor pair indented under Entry; plain-limit and Trigger blocks are unchanged, journal Terms use the same Entry wording with the pair, and the digest waiting block shows the Entry line and its pair above `Line limit:`. Letter + sign: `H-` downtrend on highs, `L+` uptrend on lows, `H+` uptrend on highs, `L-` downtrend on lows; the letter is the stored `anchor_kind` (`high`|`low`, required at creation, editable as display metadata in any status), the sign is the slope, and a legacy line without `anchor_kind` shows the sign only, never a guessed letter. Daily/weekly lines show UTC bar dates with no zone suffix (`2026-12-05 -> 2026-12-17 L+`); intraday lines convert stored UTC through the display-timezone config (`$TPT_HOME/config/display-timezone.json`, `{"timezone": "America/Los_Angeles"}`, beside the leverage defaults; missing is America/Los_Angeles, invalid falls back with a log line) and show dateTHH (dateTHH:MM only when minutes are nonzero) with the derived zone suffix (`2026-12-05T04 -> 2026-12-05T20 H- PST`, PDT in daylight time). Stored `time_utc` is the source of truth; legacy `time_pt` is read-tolerated and never written. Published entry, exit, and digest bodies carry the pair indented under Trigger/Entry/Exit (Dec 20, 2026, 10:35 PM PT), still with no venue, size, or P&L; Discord renders any leading indent as a constant tab of 2 em spaces at send time so the pair indent survives markdown collapsing, matching Telegram. The exit line uses the same trend word with its own direction word (Dec 18, 2026, 11:21 PM PT): `close above downtrend` / `close below uptrend` by exit-line slope, flat or unreadable keeping `close above/below the line`; journal Terms, the digest, and the published entry body use the identical wording. `**SKIP:**` lists each setup that met its trigger this run but was not entered because a guard failed. `**ERROR:**` lists each setup with a retryable failure or attention item. Direction is lowercase in the state lines.

If none of the state lines has anything, the monitor stays silent, except that the health-line rule still applies: a run with no positions but a down venue still produces a report.

#### Blocks

A closed block is `**Ticker direction closed (W +1.2%) — Venue**` (tag omitted when the price move cannot be known from the recorded entry/close prices) with Entry, Close on its own line below Entry, and Realized. A live block is `**Ticker direction — Venue, {leverage}x**` with Entry, Current (right under Entry, omitted when no live price), TP and SL (plain level in waiting blocks; with a signed-distance parenthetical only in live blocks, and only when there is a current price to measure from), Exit (omitted when the setup has no exit), and Unrealized (USDT for Bitunix, paper dollars for IBKR). The header leverage is the position's actual leverage on the exchange, from the live position payload, never the setup's declared leverage and never a guessed value; when it is not known the header is the plain form.

A waiting block is `**Ticker direction — Venue (waiting)**` with a Limit line (plain-limit entries), an Entry line plus indented anchors above the Limit line (line-limit entries), or a Trigger line (price and line entries), a Current line right under it, a TP line (plain level, no signed distance), and an Exit line. A suggested setup (`origin: "ai"`, Dec 18, 2026) carries a `From: AI` line right under its block header, every block kind; a user setup shows nothing. A skip block is `**Ticker direction — Venue**` with Trigger, Target if any, Current if any, and Reason. An error block is `**Ticker direction — Venue (error)**` in the same shape as a skip block, rendered after the skip blocks. No block carries a Bar line; the Bar is a run-level section. A setup that enters this run renders as a LIVE block on the entry run, not just from the next run.

#### SKIP reasons

Past-target (the placement guard finds the price already past the target, or the checker reports `past_target`; reason `TP exceeded`); position-cap hit (reason `At cap (N/10)`); same-direction lockout (reason `Same-direction setup <id> live; adds not supported yet`); entry failure after retries are exhausted (reason `Entry failed: <short reason>`); expiry (reason `Expired`); a limit order cancelled or rejected on the exchange (reason `Limit order <status> on the exchange; no auto-retry`). SKIP is a report-time category only: a past-target setup is still terminal `closed_past_target`; a cap-skipped or lockout-skipped setup stays `watching` and renders SKIP on each run it is skipped until a slot frees. There are no main-chat notes for skips.

#### ERROR items

A retryable entry failure (`Entry failed (attempt 2 of 3): gateway 403, retrying next run`), a limit placement failure that will retry, a pairing refusal, a market-close trigger, and an open position whose exit feed is stale or down (ADR-0036; its block carries the position terms instead of Trigger/Target/Current). An ERROR item is a state line plus a block after the skip blocks, in the same shape as a skip block. It is a report-time category only: the setup status is unchanged (a retryable failure stays `trigger_retry`; a pairing refusal or market-close stays `watching`; a feed-down position stays `in_trade`). An ERROR item is never also in WAIT or LIVE. A blind venue also shows in the health line; the run log names the stale timeframe.

#### Crypto Bar

One line for the whole run, `Crypto Bar: {timeframe}, {window} PT`, the candle that just closed at this run. It is computed from the run time and the bar grids, not from any setup's timeframe: the run's close instant is the minute just before the run (:00 for a :01 run, :30 for a :31 run), and the most significant timeframe whose bar closed at that instant wins (hierarchy 1w > 1d > 4h > 1h > 30m), across the bar grids for the venues that have setups evaluated in this run. A paused venue's grid never wins.

Crypto uses the UTC grid (1d closes 00:00 UTC, 1w closes Monday 00:00 UTC, 4h closes 00:00/04:00/08:00/12:00/16:00/20:00 UTC); MES uses the ET session grid anchored to the 18:00 ET session start (1d closes 17:00 ET, 1w closes Friday 17:00 ET, 4h closes 18:00/22:00/02:00/06:00/10:00/14:00 ET). A 1h close reads `Crypto Bar: 1h, 1:00 PM - 2:00 PM PT`; a 1w close is the special case `Crypto Bar: 1w, 11/22-29, 4PM PT` (numeric dates, the time once, `:00` dropped; a week spanning months reads `11/29-12/6, 4PM PT`). If no bar closed at the close instant on any consulted grid, the monitor falls back to picking among the checkers' `report_bar`s rather than emitting a wrong Bar line.

The label says Crypto Bar even when a CME bar wins. The Crypto Bar line alone never makes a report: a bar closing with no trigger is deliberately silent.

#### Delivery

Routine monitor output goes to Telegram only: the full report and the heartbeat, published by `outbox/feed.py` right after each run (the stored body is verbatim; Telegram renders its bold markers as HTML bold at send time and any leading indent as a constant tab of 2 em spaces, wording unchanged; the format is frozen). Entry, close, and digest messages go to Discord and Telegram through the outbox. The main chat gets nothing from the monitor. Escalations (NEEDS AGENT, a crash, a missing or stale handoff, a feed failure) still surface in the Trade Monitor chat exactly as reported, in addition to Telegram. The daily heartbeat at the 20:01 PT run is a separate one-line message alongside the report when the run already has one.

## Venues in depth

| | Bitunix | IBKR |
|---|---|---|
| Instruments | Crypto futures | Index futures (MES) |
| Money | Real money, no paper mode | Paper account, currently paused |
| Position mode | HEDGE, TP/SL bound by positionId | Bracket / OCA group (unproven live) |
| Bar source | Spot closes (perp only when declared) | Gateway history, ET session grid |
| Access | Signer script on the signer host | Client Portal Gateway on the signer host |


### Bitunix (crypto futures, real money)

#### Sizing

Margin in USDT plus a quantity in base coin. The UI's Cost field is the margin. $5 margin at 5x is about $25 notional, quantity 0.0004 BTC. The venue minimum for `BTCUSDT` is 0.0001 BTC; a $5 *notional* order would be below minimum.

#### Leverage and margin mode are account-level

Always set from the setup file, never hardcoded, never assumed from the UI. A setup that does not declare its own `leverage` or `margin_mode` inherits the global Bitunix default from `$TPT_HOME/config/bitunix-defaults.json` (5x Cross). The monitor reads that file once at startup and never creates, deletes, or writes it. If the file is missing or unparseable, there is no default and only what the setup declares is set. Setup-level always wins, per field. Read first, set only what differs, then verify. `change_margin_mode` fails when a position or order is open on the symbol, and the account is usually already in the required state.

Any set failure, or a verify-by-re-read mismatch, fails the entry closed with nothing placed; a change is refused outright while a position is live on the symbol. The default never changes a live position's leverage: a symbol with an open position keeps its leverage until it closes, and an entry that needs different values waits, flagged, instead of entering at unintended leverage.

```
POST /api/v1/futures/account/change_margin_mode
     {"marginMode":"CROSS","symbol":"BTCUSDT","marginCoin":"USDT"}
POST /api/v1/futures/account/change_leverage
     {"symbol":"BTCUSDT","leverage":5,"marginCoin":"USDT"}
GET  /api/v1/futures/account/get_leverage_margin_mode?symbol=BTCUSDT&marginCoin=USDT
```

#### Entry is market, not limit

A limit at the triggering close would fill on the way down anyway and could miss the move if price runs away. A market order carries no `price` field and no `effect` field.

#### Limit entry

A LIMIT order at the setup's `limit_price`, placed at creation, tif GTC so it survives to `max_wait` (48h by default). The TP attaches via the `tpPrice` fields on the same call, only when the setup has a target; a stop attaches the same way (`slPrice`/`slStopType`/`slOrderType`). Margin is reserved when the order is placed, not when it fills. A limit fills on an intraday touch, including a wick; that is the pullback strategy, different from the close-based trigger by design.

#### Line-limit entry

The entry order is a LIMIT order like a plain limit, except the price is the line's value at the current (forming) bar, supplied by the checker as `line_limit_price` (the ray value at the bar's open, rounded nearest to the symbol's venue `quotePrecision` from trading_pairs, cached, failing loudly when unreadable rather than guessing: BTC 1 decimal, LTC 2, XRP 4, Dec 15, 2026 after a 4-decimal LTC price was rejected code 10002; user-stated plain limit/TP/SL prices tick-round favorable-side in the create/edit CLIs, Dec 20, 2026, see Key rules; a non-positive limit price is refused, never placed), not a fixed `limit_price`. It is placed at that price on creation and moved when a new bar opens (cancel plus re-place; there is no modify endpoint), under the line-limit replacement guards. Fill detection and max-wait expiry are the same as a plain limit entry. Bitunix only.

#### Fill detection

The monitor checks the limit order's status each run with `GET /api/v1/futures/trade/get_order_detail?orderId=<id>`. `NEW_` (pending; note the trailing underscore, the docs say `NEW` but the API returns `NEW_`) or `PART_FILLED` means still waiting. `FILLED` means the position is open: the fill price comes from the position's `avgOpenPrice` in `get_pending_positions`, matched by side plus quantity, never the first position; a position row with no side never matches.

`CANCELED` (or `REJECTED`) means the order was cancelled or rejected on the exchange: report it, mark the setup `trigger_failed`, do not retry automatically, unless `tradeQty` shows a partial fill, in which case what filled is the trade and goes `in_trade` (or flags NEEDS AGENT when its position cannot be matched). Quirk: `get_order_detail` does not return the TP fields for a pending limit order (`tpPrice` reads null) even when the TP is attached. Verify the TP attachment via `get_pending_orders` instead.

#### Cancelling a limit order

On max-wait expiry, cancel with `POST /api/v1/futures/trade/cancel_orders` and verify by re-reading the order detail: the status must read `CANCELED`. A successful cancel response does not guarantee the cancel took (the docs say so explicitly). Never leave a live limit order on the exchange for an expired setup.

#### Take-profit and stop-loss

The TP attaches to the entry order (`tpPrice`, `tpStopType: LAST_PRICE`, `tpOrderType: MARKET`; the stop rides as `slStopType: MARK_PRICE`. TP triggers on last price so it fills when the chart touches the level, the stop stays on mark price for wick protection, Tony's Dec 15, 2026 default after the Dec 12 XRP TP wick missed on mark; system default, no per-setup field. Reconcile treats a stale trigger type as drift, so a same-value edit re-places a resting pair whose types predate the default) and is bound to the position, not a separate pending order. Closing the position removes the TP; there is nothing separate to cancel. A stop can ride on the entry order the same way, or attach after the position is open via `POST /api/v1/futures/tpsl/place_order` with the `positionId`, which is how a stop is set a fixed distance from the actual fill.

Adding or changing an exit after the fact goes through the edit CLI: it records `pending_op` write-ahead intent in the setup file, cancels the position's resting TP/SL rows (`POST /api/v1/futures/tpsl/cancel_order` per row id, scoped by `positionId` so the opposite hedge leg is never touched), places the new TP/SL (`POST /api/v1/futures/tpsl/place_order` with the `positionId` and the `tp*`/`sl*` field set), and verifies by re-reading `GET /api/v1/futures/tpsl/get_pending_orders` before reporting success or clearing the record.

`POST /api/v1/futures/tpsl/modify_order` also exists; the cancel-place-verify path is what the system uses, because the pending_op record covers the window between the two steps and the monitor can converge it after a crash. There are no OCA groups on Bitunix: the TP and the stop are both bound to the same position, so when one fires and closes the position the other is removed with it. That is the Bitunix equivalent of OCA. Do not apply IBKR-style OCA to Bitunix, and do not expect Bitunix-style position-bound exits on IBKR.

#### Exit close

The exit is close-based and executed by the watch, not an exchange stop. On a close beyond the exit level, cancel the pending TP/SL orders bound to that position (scoped by `positionId`; a symbol-wide cancel would strip the opposite hedge leg), then close at market. The `side` in a CLOSE order is the position's side (a long closes with side BUY plus `tradeSide: CLOSE`; a short closes with side SELL). `positionId` is required. Position mode is HEDGE, so every order carries `tradeSide` (`OPEN` / `CLOSE`). Note: Bitunix order history records the execution side, so a closed long shows `side: SELL` in history even though the submitted close was `side: BUY` plus `tradeSide: CLOSE`. Do not "correct" the submission based on the history readout.

#### Bar source is spot, not futures

Crypto triggers and exits evaluate on spot prices, the price charted on TradingView, because the lines are drawn on spot. The venue (Bitunix futures) is used only for execution and position/P&L, never for the trigger decision. A futures-spot basis once flipped a trigger: the 08:00 UTC Nov 25 bar closed above the line on futures while spot closed below it, so the monitor entered a long the chart never confirmed. Spot source is Bitunix spot itself; Yahoo Finance was retired Nov 25 (it runs about $85 below Bitunix spot with varying drift, so no offset can reconcile it).

There is no fallback feed. **Perp exception:** a setup may declare `"bar_source": "perp"` when the symbol has no Bitunix spot (XAGUSDT). A perp setup evaluates trigger and exit on the Bitunix futures klines from the fapi host, the chart the user watches (TradingView `XAGUSDT.P`). Spot is the rule; perp only for a setup that declares it, with the user's approval. Never infer the source from the symbol or the chart feed, and never silently fall back from one source to the other.

#### Checker

`bitunix/check_setup.py <setup.json>` prints one JSON object: `trigger` / `past_target` / `no_trigger`, last closed bar, close, line value, gap, target, current price, forming-bar line, plus `exit_price` / `exit_hit` when the setup has an exit, plus `report_bar` for the monitor's Bar line, plus `line_limit_price` for a line-limit setup. A market-entry or limit-entry setup reports `no_trigger` with a note and still evaluates the exit. The checker is interval-aware (30m, 1h, 4h, 1d, 1w) and errors loudly on an unsupported timeframe. The Bitunix checker computes the line value from timestamp hours, which is correct here because crypto trades 24/7 with no gaps. The price exit walks all missed bars in order, like the line exit.

#### Signing

Bitunix signs every private request with a per-request SHA256 signature that Muse cannot reproduce on egress. A signing helper runs on hobby-vm, where the secret lives in normal operation (root access to that host can still copy it; see `docs/SECURITY.md`): `/opt/bitunix/bitunix.py METHOD PATH [--params k=v...] [--data '{...}'] [--public]`. Credentials live at `/opt/bitunix/credentials.json` (0600, root:root); the SSH session lands as root and runs the signer directly, no sudo hop; the key is trade-only, withdrawals off. The IP allowlist is enabled for the signer host's static IP (owner enabled it Dec 25, 2026; see `docs/SECURITY.md`); if that IP changes, signed requests fail until the allowlist is updated. Revocation is deleting the API key on Bitunix; deleting the credentials file only kills the signer's access and does not un-copy a copied key. **No demo/paper mode has been found on Bitunix. Every order there is real money.**

### IBKR (index futures, paper)

#### Sizing

Sizing is point-based: target in points, size in contracts. Defaults: 1 /MES contract, 48h max wait. **Paper first. No live IBKR order until the paper flow is proven.** No stop-loss by default unless the user asks for one on that trade.

#### Gateway

Client Portal Gateway on hobby-vm: `/opt/ibkr-gateway`, systemd `ibkr-gateway.service` (user apps, `Restart=always`, 256m heap), listening `0.0.0.0:5000`. Operate via hobby-vm `localhost:5000` directly. The Tailscale Serve URL (`https://<your-tailnet-host>:8443`) returns empty replies from the Muse VM even though the gateway is fine. Unauthenticated endpoints return 401 with an empty body, not JSON. **SSH config is ephemeral on the Muse VM.** The agent runs as root, so `ssh hobby-vm` reads `/root/.ssh/config`, which VM replacements wipe. The persistent copy is `~/.ssh/config`.

Before any SSH to hobby-vm in a monitor run, check `/root/.ssh/config` exists; if it is missing, restore it with `cp ~/.ssh/config /root/.ssh/config` and retry. A guard cron (`ssh-config-guard`, hourly) also restores it if it goes missing. Do not change the SSH proxy or the host config. The market data snapshot can go stale while the gateway stays authenticated: price fields come back empty and the `_updated` timestamp freezes. The gateway, orders, and ledger still work; only the live price feed drops. A working TP order lives on IBKR's servers, so it still fires even when the snapshot is blank.

#### Order flow

`GET /iserver/accounts` first, required before any order operation. Paper is enforced, not just observed: the broker's account check refuses fail-closed (NEEDS AGENT) when the resolved account is not paper (`isPaper` false or missing), and health blocks the venue loudly on a non-paper account. Resolve the contract through the one instrument resolver (secdef search and info; first month with maturity today or later, so the checker does not break on roll; the broker delegates to the same resolver, and the multiplier comes from contract data or the resolution refuses, never a silent default).

Orders go to `POST /iserver/account/{accountId}/orders` with the `{"orders": [...]}` wrapper, which is required (a bare array is rejected 400). A response with `id` / `message` / `messageId` is a reply challenge: read the message, then `POST /iserver/reply/{replyId} {"confirmed":true}`. Check status with `GET /iserver/account/order/status/{orderId}`. **Attribution is scoped** (see Exit evaluation): bracket leg order ids and the scoped portfolio position row (`GET /portfolio/{accountId}/positions/0`, filtered to the account and symbol) attribute a position to a setup.

The ledger (`GET /portfolio/{accountId}/ledger`) is an account total, used only by elimination for a sole IBKR setup in trade; a flat account shows 0.0, with the breakeven guard.

#### Bracket (entry time)

Unproven live: bracket-with-stop placement and sibling cancellation have not run against the gateway (paused, paper); this section is the documented spec, not verified behavior. IBKR entries use a bracket when the exits are known at entry: the entry plus the TP and the stop as one payload, a single POST with all three orders in the `orders` array. Each child order carries `parentId` set to the entry's `cOID` (a client-assigned order ID chosen for the entry). IBKR links the children into an OCA group automatically (they come back with a shared `ocaGroupId`), so when one exit fills the other is cancelled.

A setup with no stop still uses a bracket (entry plus TP only); a setup with no TP still uses a bracket (entry plus stop only). **Limit entry:** the bracket is the same shape with the entry order type changed from MKT to LMT and the tif changed from DAY to GTC (a DAY order dies at the close and the setup can wait up to `max_wait`). Record the entry order ID in `order_id`, the TP order ID in `tp_order_id`, and the stop order ID in `stop_order_id` (each leg id only when that leg was placed), so a filled leg can be identified at exit.

#### OCA group (attaching a stop after entry)

Unproven live: attach-after-entry via `isSingleGroup` has not run against the gateway. When the stop was not known at entry, attach it post-entry and link it to the TP via OCA using `isSingleGroup`: cancel the existing exit order(s), then re-place the TP and the stop together in one POST, with `isSingleGroup: true` on each order. Do not use `ocaGroup`/`ocaType` fields; they are ignored on this build, and submitting them together with those fields fails with a gateway error. The orders come back with a shared `oca_group_id`, confirming they are linked. This is the mechanism that makes "attach a stop as needed, always OCA" work. The bracket is for when the exits are known at entry; `isSingleGroup` is for when a stop is added after entry.

#### Take-profit and stop-loss

**Fallbacks (unproven live).** If a trade was entered without a bracket, the TP is a separate limit order (closing side, GTC) placed after the entry fills, verified `Submitted` via order status. It is not tied to the position: if the position closes another way first, cancel the TP order, or it will open the opposite position when it fills. A stop is a separate STP order (side opposite the position, stop price in the `price` field; `auxPrice` alone is rejected), confirmed through the reply challenge, showing status `PreSubmitted` rather than `Submitted`. Prefer the `isSingleGroup` OCA group over a bare standalone TP or stop whenever both exits are present. A bare standalone stop is not linked to the TP via OCO: if one fills, cancel the other manually.

#### Session

The session timeout is about 5-6 minutes of inactivity, not midnight; the 20-30 minutes seen is detection lag. The gateway process staying alive does not preserve the session; it is server-side at IBKR. A keep-alive (`ibkr-tickle.service` on hobby-vm) runs `/opt/ibkr-gateway/tickle.py`, which POSTs `/v1/api/tickle` every 60s; on soft expiry it tries one re-auth, then re-checks; on a dead connection it logs that manual browser re-login is needed. Tickle prevents expiry only; it does not revive an expired session. Re-auth is required after midnight, daily, from a desktop browser (iOS Safari fails repeatedly). One session per username; logging into TWS, web, or mobile with the same username kills the gateway session. IBKR maintenance windows can make Client Portal flaky.

#### Checker

(market data) `ibkr/check_setup.py <setup.json>` prints trigger / past_target / no_trigger plus exit_price / exit_hit, direction-aware. Same log-scale line math as the Bitunix checker. The IBKR checker counts actual bars from the gateway history, not timestamp hours: the line value at a bar uses the number of bars with open in (anchor2, target], the anchor bar excluded, the target bar included. The history fetch must cover the anchor and escalates its period only when the anchor is outside the fetched window; if even the longest period does not reach the anchor, it errors loudly rather than counting from a truncated history.

The gateway has no native 4h interval, so 4h bars are aggregated from 1h bars on the ET session grid (buckets starting 18:00, 22:00, 02:00, 06:00, 10:00, 14:00 ET, computed in America/New_York so daylight savings is handled). The 1d close is the settlement (MES 4:00 PM ET), not the 5:00 PM ET session close. The 1d line rule is enforced in code: a 1d trigger with a line below 4h is refused. The checker emits a `market_close_trigger` flag when a trigger fires on the session-end bar. Data source is the Client Portal Gateway market data (`GET /iserver/marketdata/history` with `outsideRth=true`, conid resolved dynamically via secdef). Yahoo Finance was retired; there is no fallback feed.

The gateway history includes the forming bar; the checker filters it out and evaluates only closed bars.

## Safety invariants and kill switch

1. **The setup file is the authorization.** The user defined the trigger, size, price rule, target and exit; the watch executes exactly that, conditional on the trigger. Do not invent trades he did not define, and do not widen a setup's terms.
2. **Never place a second order for a setup without the user's word.** Retries are not second orders, they are re-attempts after a *failed* placement, gated by the idempotency check. If an order or position already exists, do not place.
3. **On any placement failure, check pending orders before doing anything else.**
4. **Report every placed order** (orderId, price, qty, TP) in the monitor report to Telegram. Report every failure with the error, escalate it in the Trade Monitor chat, and **stop rather than guessing.**
5. **IBKR paper until proven**, enforced fail-closed: a non-paper resolved account refuses every order path and blocks the venue in health.
6. **Max 10 concurrent positions per venue** (Bitunix 10, IBKR 10), resting entry orders included. Enforced in the entry flow (see How the monitor works).
7. **No daily loss limit and no automatic kill switch.** The kill switch is manual only, see below.
8. **Blind class + no stop = uncapped downside (accepted Nov 25).** If a position is open with no exchange-side stop and its class goes blind, the close-based exit cannot fire and there is no loss limit on that position. The user accepted this risk while the strategy is being built out; revisit with the kill switch.
9. **Blindness is loud.** A class whose bar feed is unreachable or stale evaluates no bars (order lifecycle still runs) and is reported on every run it stays blind, with the duration; an open position on it renders in ERROR, and the monitor retries every five minutes until the next poll (ADR-0036). Never silently skip a blind class.

**Kill switch.** Manual only, triggered by the user's words in chat. It closes positions at market, as fast as the venue allows. There is no loss-based trigger for it.

| the user says | Meaning |
|---|---|
| `close all` | Cancel every resting entry and close every open position (`execution/kill_switch.py`) |
| `close bitunix` | Same switch; Bitunix is the only live venue in v1 |
| `close ibkr` | No execution path in v1: IBKR is paused/paper and any active IBKR setup refuses the switch loudly |

Built Dec 25, 2026 (ADR-0043): `python3 execution/kill_switch.py` is a dry-run listing of every active setup, position, resting entry, and TP/SL leg; execution requires `--confirm "CLOSE ALL"`. It holds the monitor run lock, validates everything before any write (an unattributed venue row, a pending_op/placement intent, a watching partial, or an invalid setup file refuses the whole run with nothing sent; bracket drift or a missing declared leg on an attributed position is noted in the report and still closes, unlike the single-setup CLI, so a stripped naked position can always be flattened by re-running), cancels resting entries first (archiving those setups `discarded`, kill-switch cancelled), then closes each in-trade setup exactly like the manual close CLI (`closed_manual`, archived, outbox handoff queued). A partway failure is named per setup in the JSON report, the rest still execute, and nothing retries blind: a re-run re-validates from venue state and reconciles a kept manual intent from history. A final venue re-read names anything still open or resting. Closing ONE named setup stays `execution/close.py` (see Manual close CLI); it never closes more than the named setup.

## What is deterministic, what is the assistant

Deterministic, no LLM in the loop: trigger and exit evaluation, missed-bar walks, watermark advancement, order placement and TP/SL attachment, close reconciliation from exchange history, state transitions, archiving, report rendering, the schedule, the heartbeat.

The assistant filling in gaps: turning words into setup files, asking for missing pieces, applying defaults, the thesis-exit guard, decorations (category and review tags, chart images with labels taken from the user's words, never invented), triaging when the monitor flags an error, designing the journal, drafting messages, and explaining the system.

The roles the assistant plays, kept separate: the Trade Assistant chat writes setups; the Trade Monitor chat only surfaces monitor escalations (routine output goes to Telegram); the Trade Builder chat only does builds and system changes. A trade request arriving in the builder or monitor chat is never acted on there; the user is told to copy it into the Trade Assistant chat himself.

## Repo layout

- `README.md` — this map.
- `skill.md` — instructions for the LLM assistant that creates setups (setup schema, creation flow, safety rules). The human-readable spec lives in this README.
- `monitor-runbook.md` — lean instructions for the periodic monitor job: run the script, publish the feed to Telegram, escalate flags. The job reads this every run and the full `skill.md` only on escalation (ADR-0014).
- `execution/` — the deterministic execution engine and its tests.
  - `execution/monitor.py` — the monitor loop.
  - `execution/create_setup.py` — the one path for creating a setup: intent in, validate, duplicate-check, atomic write, limit placement, JSON result out, under the run lock.
  - `execution/place.py` — creation-time limit placement, under the run lock (reused by the create CLI).
  - `execution/edit_setup.py` — the one path for editing a live setup: lock, validate, execute (TP/SL and limit moves), attach images, report.
- `lib/image_ingest.py` — the shared chart-image ingest both CLIs call: validate, exclusive copy, cleanup on failure.
  - `execution/deploy_pull.py` — deploy pull under the run lock.
  - `execution/tests/` — the unit tests, plus whole-trade tests (`test_e2e_*.py`) that run the real code against a fake Bitunix (`_tradeworld.py`, ADR-0035).
  - `execution/crons/` — the schedule definitions (monitor every 30 min, decorate reminder, ssh-config guard).
  - `data/setups/<venue>/examples/` — the only committed runtime-shaped files: example setups showing one setup per entry type. Everything else user-shaped lives under TPT_HOME (below), never in the repo.
  - `lib/paths.py` — the one resolver every code/user-file path goes through: `TPT_REPO` (clone, ADR-0041) and `TPT_HOME` (user files, ADR-0025).
  - `lib/setup_mirror.py` — Chart Manage mirror freshness: canonical active-setup hash, refresh marker, handoff/CLI verdicts (ADR-0028).
  - `lib/setup_overlay.py` — active setup -> chart overlay geometry (entry/TP/SL/exit, no size/P&L), the one extractor both mirror formatters call (ADR-0029).
  - `execution/tpt_home.py` — `doctor` (read-only: resolved home, missing pieces, unmigrated legacy data) and `migrate` (copy + verify from the legacy repo `data/` layout; never deletes the source).
  - `execution/bootstrap.py` — whole-system fresh-clone entry point (ADR-0027): `init` (full `$TPT_HOME` layout, dirs only), `doctor` (read-only aggregate of the tpt_home and chart doctors), `ai-brief` (generated markdown setup brief for another AI, env var names only). Map: `BOOTSTRAP.md` at the repo root.
- `bitunix/` — the Bitunix venue: checker and signer.
  - `bitunix/check_setup.py`, `bitunix/bitunix.py`
- `ibkr/` — the IBKR venue: checker and gateway tickle.
  - `ibkr/check_setup.py`, `ibkr/tickle.py`
- `docs/` — reference, journal design, and build history.
  - `docs/adr/` — architecture decision records: why each load-bearing choice was made (index at `docs/adr/README.md`).
  - `docs/trading-skill-reference.md`
  - `docs/trading-journal-design-round1.md`, `docs/journal-mockup-b.html`
  - `docs/prompts/` — the build prompts, one per change.
- `chart/` — the analysis chart (ADR-0026): `chart/core/` engine (the one calculation source), user-data store, host/VM sync bridge, theme, vendored Lightweight Charts; App.tsx + client modules are the one UI source, shared byte-identical by template, Space, and hosted (`chart/docs/adr/render-removal.md`); `chart/bootstrap.py init|doctor` for a fresh clone; `chart/tests/`, `chart/docs/adr/`. A Chart Space is a lightweight wrapper over this core (verbatim sync), never a fork; chart user files live under `$TPT_HOME/chart/`, never `chart/data/` in the repo. See `chart/README.md`.
- `journal/` — the read-only journal web app.
  - `journal/app.py` — the stdlib-only HTTP server (Trades, Trade detail, Messages, Stats, images).
  - `journal/render.py` — server-side views matching the Direction B mockup.
  - `journal/lib.py` — the shared trade helpers (leverage, margin, test-trade rule, outcome, message bodies).
  - `journal/store.py`, `journal/config.py` — data loading and settings.
  - `journal/tests/` — tests through the real HTTP server.
- `evals/` — incident/revert eval (ADR-0021): `incidents.py` registers real production bugs with minimal reverts, `run_incident_eval.py` reintroduces each bug in a temp copy and checks the expected tests catch it. Every production bug fix adds an incident entry in the same PR.
- `outbox/` — watcher, digest, feed, publishers, sync.
  - `outbox/db.py` — the outbox SQLite schema (messages + deliveries).
  - `outbox/watcher.py` — reads the monitor handoff, inserts entry/exit rows (plus --backfill).
  - `outbox/digest.py` — the 20:00 holdings and waiting digest, when positions are open or setups are waiting (holdings section, then a Waiting section with a full block per waiting setup).
  - `outbox/feed.py` — publishes each monitor run's report and heartbeat to Telegram only, right after the run, verbatim, with the silence rule and run-time dedup.
  - `outbox/worker.py` — sends pending deliveries via the publishers.
  - `outbox/publishers.py` — Discord and Telegram behind one interface, off without credentials.
  - `outbox/sync.py` — copies setups, images, the Bitunix defaults, and the outbox mirror to the journal host.
  - `outbox/config.py` — paths and settings (env-overridable).
  - `outbox/crons/` — the schedule definitions for the agent VM.
  - `outbox/tests/` — tests for the outbox jobs.

Current state (Dec 20, 2026): this repo is the source of truth for code and the live system runs from a clone of it; user files live under `TPT_HOME` outside the clone (ADR-0025). The monitor and outbox jobs run the clone's code against `$TPT_HOME` data, and the trading skill is symlinked from the workspace to `skill.md`. The journal is live at trades.nomsops.com (the author's instance; a mirror uses its own domain, configured on its own journal host) (Direction B, "Review desk"; `journal/` is a read-only stdlib-only web app, `outbox/` holds the watcher, digest, worker, publishers, and sync). Discord and Telegram publishing are on; the monitor report feed goes to Telegram only. The full test suite passes with zero tests deleted (see `AGENTS.md`).

## TPT_HOME: where user files live

Code and user files resolve through one resolver, `lib/paths.py`: `TPT_REPO` names the clone (ADR-0041) and `TPT_HOME` names user files (ADR-0025); credentials live outside both. `TPT_REPO` set must validate as a TPT clone root (marker files present) or resolution fails loud naming what is missing, never guessing a nearby path; unset, it derives from the running code's location, so in-clone crons and CLIs need no new env. A hosted/external process (the chart webapp invoking the CLIs) must set `TPT_REPO` explicitly and resolve with `paths.tpt_repo(require=True)`: missing fails loud at startup. Bootstrap/chart doctors report both resolved paths and their sources, and an explicit `TPT_REPO` naming a different clone than the one running doctor is a problem.

All user files resolve through one home, `lib/paths.py` (ADR-0025): the `TPT_HOME` environment variable when set, else the generic default `~/tpt_user_files`. A deployment that wants a different location sets `TPT_HOME` in the environment of every cron and interactive shell; the path is never hardcoded. Layout:

```text
$TPT_HOME/
  setups/<venue>/   setup files (+ completed/, chart images beside them)
  chart/            chart user files (drawings, setup copies, prefs, caches)
  journal/          local journal mirror / sync staging payload
  state/            last-run.json, handoffs/, run logs, locks, outbox.db,
                    setup-mirror.json (last announced mirror hash)
  config/           bitunix-defaults.json, display-timezone.json, ignore-ibkr
```

Non-secret config only: exchange keys, webhook URLs, and bot tokens stay in secure storage outside the repo and outside TPT_HOME, and the migration never copies secret-looking files. Because user files are outside the clone, `git clean -fdx` in the repo cannot remove them.

`python3 execution/tpt_home.py doctor` is read-only: it reports the resolved home, missing layout dirs, absent optional config (valid), and legacy repo `data/` files not yet in TPT_HOME, exiting nonzero when anything is missing or mismatched. `python3 execution/tpt_home.py migrate --dry-run` prints the copy plan and writes nothing; `migrate` creates the layout, copies and verifies each legacy file (sha256; SQLite backup API + integrity + row counts for `.db`), preserves mtimes, holds the monitor lock on both sides, never deletes the source, and never overwrites differing content (a conflict aborts before anything copies). Lock files, SQLite sidecars, and committed `examples/` never copy. Cutover order: pause the monitor/outbox crons, run migrate, run doctor, verify the active setup file hash and its venue order, set `TPT_HOME` for every cron and shell, update any external reader (chart Manage pane) to `$TPT_HOME/setups`, then unpause. Rollback before unpausing is unsetting `TPT_HOME` and running the previous code against the untouched legacy `data/`; the source is never deleted by the migration.

## Bootstrap: a fresh copy

Another Muse setting up its own copy starts at [`BOOTSTRAP.md`](BOOTSTRAP.md) and the whole-system CLI (ADR-0027):

```bash
export TPT_REPO=$PWD               # this clone (code, ADR-0041)
export TPT_HOME=~/tpt_user_files   # or the deployment's home
python3 execution/bootstrap.py init      # full layout, directories only
python3 execution/bootstrap.py doctor    # read-only aggregate health
python3 execution/bootstrap.py ai-brief  # markdown setup brief for an AI
```

`init` creates the `$TPT_HOME` layout and nothing else: no setup, config, or chart user JSON (absent config is valid; an empty chart file would block a Space seed), idempotent, and it refuses a `TPT_HOME` inside the clone. `doctor` aggregates `execution/tpt_home.py doctor` and `chart/bootstrap.py doctor` plus the Python floor (>= 3.10, stdlib only, nothing to install), separating problems from warnings for unconfigured optional pieces (unset `TPT_REPO`/`TPT_HOME` env, absent publisher credential names, missing SSH signer-host alias). `ai-brief` generates the end-to-end setup instructions another AI follows (clone/read order, TPT_HOME rules, credential boundaries by env var name only, core-first chart and Space creation with the separate-host/filesystem platform fact (same paths are shadow copies; symlinks never reach VM files; explicit hash/conflict-checked export/import bridge) and mirror-bridge caveats, cron/monitor caveats, first-trade safety) with a doctor snapshot embedded and no secret values, chat/account IDs, or hostnames. Bootstrap creates no accounts, keys, aliases, or schedules and never enables the monitor; those stay explicit owner steps.

## Mirroring this system (for a friend's assistant)

A friend who wants their own copy needs these, and nothing else. Their assistant follows [`BOOTSTRAP.md`](BOOTSTRAP.md) and the generated `ai-brief` for the order and caveats:

1. **Their own VM, outside their LLM assistant. This is required, not optional.** A persistent machine that runs crons, holds the state (setup files, run logs, outbox), and signs the trades: the Bitunix signer lives on this VM, holds the API keys, and signs every private request, so without it no Bitunix trade can be placed. It survives while the assistant is not in a conversation. The assistant does not run the monitor; the VM does.
2. **A Bitunix account and API credentials.** Real money, no paper mode, HEDGE position mode. The credentials live on the VM's signer, never in the repo, never in chat. IBKR is out of scope for a mirror; ignore it.
3. **This repo.** It holds the journal, the outbox jobs, and (once published) the trading core and the skill. The skill is the rulebook the friend's assistant follows; the monitor and checkers are the deterministic code it runs.
4. **Their LLM assistant of choice.** Grok, Muse, Claude, or another. It plays the same roles described above: setup writer, glue, triage. It does not need to be the same assistant as anyone else's; the setup file is the shared contract, and any assistant that can write the JSON and run the scripts can operate the system.
5. **A scheduler.** Cron or the equivalent, running the monitor every 30 minutes and the digest at 20:00. The monitor is a script; the scheduler is what makes it a system.
6. **Publishing channels, if they want them.** A Discord webhook URL and/or a Telegram bot token plus chat ID, stored as secrets on their VM. Optional; the journal and the monitor work without them.
7. **A deploy habit.** Updates are pulled with `execution/deploy_pull.py`, which takes the monitor run lock before `git pull --ff-only`, so a deploy can never land mid-run and create a mixed-version run; no lock, no pull. Git calls are time-bounded with terminal prompts disabled, and the clone must be on `main` with a clean tree before the pull and verified again after.
8. **The chart, if they want it.** The core ships in the repo (`chart/core/`); set `TPT_HOME`, run `python3 chart/bootstrap.py init` and `doctor`, then build a Space wrapper over the core per `chart/README.md` (verbatim sync; core is the one calculation source, App.tsx + client modules the one UI source; no standalone HTML). Drawings and prefs accumulate under their own `$TPT_HOME/chart/`. A Space is a separate host/container with its own filesystem and DB: identical paths there are shadow copies, symlinks never reach VM user files, and chart files cross only via the explicit hash/conflict-checked export/import bridge until a shared mount or hosted server exists.
9. **The journal, if they want it.** Deploy the journal app on the VM, or another host, and configure their own domain (nginx + DNS on the journal host). Optional; the trading system works without it.

What a mirror does not need: access to the user's VM, the user's exchange accounts, the user's setup files, or the user's journal host. Each copy is fully separate. No one's assistant can touch another person's money or setups, because the credentials and the state live on that person's own VM.

## Secrets inventory

| Secret | Lives on | Used by |
|---|---|---|
| Bitunix API keys | signer host | the signer script |
| Discord webhook URL | agent VM | the Discord publisher |
| Telegram bot token and chat ID | agent VM | the Telegram publisher |
| GitHub token (assistant's) | secure credential store | pushing code and opening PRs |

None of these appear in this repo, in chat, or in logs. The journal app holds no secrets at all.

## What this system is not

- Not multi-user. Each deployment belongs to one person. Sharing execution with close friends (one assistant per friend, each with their own VM and credentials) is a future direction, not v1.
- Not a signal service. Published messages report what happened; they never recommend a trade.
- Not IBKR. The IBKR side exists in the core and is paused; a mirror ignores it.
- Not a place to edit trades. The journal is read-only; trades are managed in chat.
- Not a scale-in system yet. Same-direction adds (averaging down / adding on) are refused until designed: one live setup per venue, symbol, and direction, regardless of size. The opposite direction on the same symbol is a separate hedge-mode position and is supported.

## Known limitations

Collected in one place so they are findable without reading the whole spec. Each entry states the consequence; the mechanics live in the sections referenced.

#### Trading scope

- **No scale-in.** Same-direction adds (averaging down / adding on) are refused until designed (see What this system is not). One live setup per venue, symbol, and direction; the opposite direction is a separate hedge-mode position and works.
- **One entry type per setup.** A setup carries exactly one of line trigger, price trigger, limit, or line limit. A sequential pipeline (for example, close over a trend line, then a line limit on the same line) is not built; the entry abstraction is composable so it can be added without redesign.
- **No indicator levels yet.** Trigger and exit levels come from a fixed price or a trend line. An indicator level (for example, close crossing a 50-period SMA) is a future level source behind the same interface (see Checkers); building it also needs fetch sizing for the indicator period and a fail-closed rule for insufficient history.
- **No equities or options.** Dispatch is by `instrument_class` and can host them, but no equities or options instrument, checker path, or order flow is built; `us_equity`/`us_option` refuse explicitly at dispatch, never falling through to the CME grid. Bracket-leg hazard guards refuse IBKR move/expire/partial-close before cancelling anything.
- **Above-1h close triggers are Bitunix-only.** How 4h and larger bars align to the chart is unsolved for IBKR futures and stocks, so 4H/1D/1W close triggers are refused there at load and in the placement guards, however the file got there; 30m and 1H triggers work on every venue, and exit timeframes are unrestricted (IBKR 1d exit evaluates; 1w exit is not built). The IBKR checker itself still evaluates an above-1h trigger if invoked directly (its parity scenarios pin that output); trading paths never reach it because validation refuses the file first.
- **IBKR above-1h entry triggers stay refused at placement** (ADR-0005), though the checker walks 30m/1h/4h/1d series for evaluation and exits.
- **1d futures triggers are manual-entry.** The settlement-close exception is gated off in the checker: the Nov 30, 2026 test proved the forming daily bar does not expose the settlement, so a 1d IBKR trigger notifies for manual entry instead of placing. 1w futures triggers are out of scope.

#### Risk controls

- **No daily loss limit and no automatic kill switch.** The kill switch is manual only, on the user's word: `execution/kill_switch.py`, dry-run by default, exact confirmation phrase to execute, Bitunix only in v1 (see Safety invariants and kill switch).
- **Blind plus no stop means uncapped downside.** A position with no exchange-side stop whose timeframe goes blind cannot fire its close-based exit and has no loss limit. Accepted while the strategy is built out; revisit with the kill switch.

#### Execution and monitoring

- **The position cap counts setup files and their resting orders, not manual exchange positions.** Ten open positions per venue is enforced from setup-file state in the entry flow, resting entry orders included. A position opened manually outside the system is invisible to the cap, and the count is not verified against exchange positions.
- **Legacy off-tick stated prices are not rounded at placement.** Tick rounding happens in the create/edit CLIs so the file equals the placed price; a broker/monitor backstop rounding a pre-Dec-20 off-tick limit/TP/SL without rewriting the file would drift every reconcile, pending_op fragment, placement guard, and close classification that reads the file level, so there is none. Such a level places as stored (and may be rejected by the venue) until it is edited through the edit CLI, which normalizes it and moves the resting order.
- **IBKR is paused, paper, and partly unproven.** The IBKR side is dormant behind its pause flag. Attach-after-entry (`isSingleGroup`), bracket-with-stop placement, and close reconciliation are documented as spec but have not run live against the gateway. IBKR placement has no client-order-id idempotency assumed: an ambiguous placement outcome there stays fail-stop NEEDS AGENT, never a blind retry (Bitunix placements reconcile by `clientId`, ADR-0016; `clientId` acceptance and query-by-`clientId` are live-verified Dec 13, 2026, rows under `data.orderList` with `data.total` a string, duplicate rejection was disproven post-fill on Dec 13, 2026 (re-placing the same `clientId` created a second order; resting case untested, 30042 handling is defense in depth only), while detail-by-`clientId` not-found shape and the 64-char cap remain unverified and divergence fails stop; order detail itself is live-verified Dec 13, 2026: status FILLED, `clientId` echoed, only `ctime`/`mtime` timestamps, `mtime` the fill moment for a filled limit and now the guarded fill-seeding bound).

#### Reporting and publishing

- **The monitor report goes to Telegram with its wording verbatim**; only the bold markers render as HTML bold and any leading indent renders as a constant tab of 2 em spaces at send time, regardless of source depth, so the 9-space Trigger indent and the 6-space Exit indent both show 2 em (ADR-0020; indent Dec 18, 2026, after Telegram HTML collapsed the anchor-pair indent; em spaces same day, proportional scaling superseded by a constant 3 em tab that evening, then 2 em, owner Dec 18, 2026, 11:17 PM PT); an indented anchor-pair line over 40 characters, indent included, breaks before the arrow with a hanging indent at send time, its continuation also rendering the constant 2 em, so the intraday pair never wraps mid-line in the bubble, daily pairs stay on one line, and no other long line breaks (owner, Dec 18, 2026, 10:26 PM PT). Any deeper reformatting would change the frozen report format, which changes only on the owner's word with options presented. A skipped (lock-held) run writes no handoff file, so the feed cannot publish it; its error surfaces only through the Trade Monitor chat escalation.
- **Create CLI dry-run does not simulate placement.** It validates intent and image sources and duplicate-checks, but placement guards and venue state are not simulated. Images ingest via `--image` flags on both CLIs (png/jpg/jpeg/webp/gif, 20 MiB cap; role `creation` at creation, any role on edit); a crash between image copy and setup save can orphan an image file that references nothing, and image removal is not built.
- **A market-close manual-entry setup renders in both WAIT and ERROR.** Extending the ERROR-never-also-in-WAIT invariant to price/limit entries changes the golden-pinned report format, which changes only on the owner's word with options presented; stopped in Batch H, flagged here.
- **Bitunix history pagination cap is unproven; realized is net.** Live-verified Dec 13, 2026: history rows live under `data.positionList`, `data.total` is a string equal to the rows returned (7 and 46 rows in two samples, the larger spanning over a year unpaginated), and `realizedPNL` is net of fees and funding exactly. One history request is sent with no page parameters (names undocumented in the repo, never guessed); a response whose reported total does not match the returned rows wedges loudly NEEDS AGENT instead of recording wrong numbers. Residual: page-rows versus all-history total semantics stay formally indistinguishable until a symbol exceeds the venue page cap, which is above 46 rows; if that cap is ever hit, the total check wedges loudly rather than reconciling from a partial page. Dec 18, 2026: a just-closed position missed history at 9 rows and reconciled the next run; with the total check wedging on any total above the rows returned, that shape is API lag (the close not yet in history), not truncation, and every history attempt now logs rows returned plus reported total (absent total logs as pagination unverified) so the distinction is provable from the run log. IBKR has no persisted close intent: a filled close with an unreadable fill flags do-not-re-close, because re-firing the exit could place an opposite close (paused/paper bounds this).
