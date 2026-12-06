# Prompt: Limit-order entries for trading setups (Nov 25, 2026)

Give this prompt to one agent (the agent building the trading system, or a fresh agent with access to this workspace). One agent owns the whole pass. Do not split it across agents: the skill and the checkers drifted before precisely because they were edited in separate passes by different agents.

## Context

The user trades per-setup plans. A setup is a JSON file that authorizes one trade. The trading skill is the single source of truth: `~/workspace/custom-skills/local-trading/SKILL.md`. Read it in full at the start and follow it exactly. It carries the setup schema, the evaluation rules, the state machine, the entry and exit flows, the report format, and the safety invariants. Do not restate its rules here; if this prompt and the skill ever disagree, the skill wins.

Setup files are the source of truth for trades: `~/workspace/custom-connectors/custom.bitunix/setups/*.json` and `~/workspace/custom-connectors/custom.ibkr/setups/*.json` (top level only; never read `setups/completed/`). Never invent a trade.

Current entry types (two, both working):
- **Line trigger**: a setup has a `line` (two anchors, log slope). The monitor evaluates the line at the last closed bar on the trigger timeframe; on a trigger close it places a market order (bracket on IBKR, market + attached TP on Bitunix). Close-based only, never wicks.
- **Market entry**: a setup has no `line`. The user says "long X now" and the agent places a market order immediately, on his word. The setup is created in_trade.

Current exit: a single condition, price OR line, never both. Monitor-evaluated on bar closes (walks missed bars). When it hits, the monitor cancels the TP and places a market close. The exit is NOT an exchange order and involves no OCA.

Current TP: an exchange-side limit order, attached at entry time (IBKR bracket child via parentId; Bitunix tpPrice/tpStopType/tpOrderType fields on the entry order).

Live positions right now (do NOT touch these): MES long on IBKR paper (`mes-long-tp7225-20261125.json`, in_trade, entry 7188.25, TP 7225, exit 30m close below 7168) and BTC long on Bitunix real money (`btc-long-tp60600-20261125.json`, in_trade, entry 60130.6, TP 60600, exit 30m close below 59635). Test with throwaway setups only.

## Design decisions (agreed with the user, Nov 25)

- A limit entry is a **third entry type**, alongside line trigger and market entry. It is a parallel path, not a change to either existing path. The close-based trigger flow, the market entry flow, and the exit evaluation are untouched.
- The setup's entry type is expressed by which fields are present (the shape of the fields is the strategy; there is no separate "strategy" flag):
  - `line` present → line trigger.
  - `limit_price` present → limit entry.
  - Neither present → market entry.
  - Both `line` and `limit_price` present → error loudly ("setup has both line and limit_price; never both"), same rule shape as the exit's price/line rule.
- A limit order fills on an **intraday touch** (a wick can fill it). The user is aware and happy with this. It is different from the close-based trigger by design: the limit entry is his pullback strategy, the close-based trigger is his trendline-break strategy.
- The limit order is placed **immediately when the setup is created**, on the user's word, same as a market entry. The monitor's job is to watch for the fill, not to place the order. (Exception: the retry path below, where the monitor places it if creation-time placement failed.)
- The TP attaches **at placement time**, not after the fill. IBKR: TP is a limit child order in the bracket. Bitunix: TP is attached via the tpPrice fields on the entry order. The monitor never attaches a TP after the fill.
- The exit is identical for all three entry types. Once the limit order fills, the setup is in_trade and the exit monitoring is exactly the same as for a market entry: watermark seeded to the last closed bar on the exit timeframe at fill time, exit evaluated on bar closes, market close on hit.
- The exit stays a **single condition** (price OR line, never both). No multi-condition exits in this pass. The user clarified the "OR" in his example was two examples of what a single exit could be, not a combined condition.
- One line trigger per setup. A wedge (two converging trendlines) is modeled as two setups, one per line. Not a concern for this pass.
- If the price is already at or below the limit when a limit buy is placed, it fills immediately at the better price. That is correct limit-order behavior. The agent placing the order flags it to the user when it happens; the build does not need to prevent it.

## The work

### P0-1: Setup schema — limit_price field

Add `limit_price` to the setup schema (skill §1). It is the limit price for the entry order. Type: number. Required only for limit-entry setups; absent (null or omitted) for line-trigger and market-entry setups.

Entry-type dispatch, in this order:
1. If `line` is present and `limit_price` is present → error, refuse to evaluate ("setup has both line and limit_price; never both").
2. Else if `limit_price` is present → limit entry.
3. Else if `line` is present → line trigger (existing behavior, unchanged).
4. Else → market entry (existing behavior, unchanged).

The setup file records the placed limit order in the existing `order_id` field (the entry order's ID). No new order-ID field is needed. A limit-entry setup in `watching` with `order_id` set means "limit order placed, waiting for a fill." A limit-entry setup in `watching` with no `order_id` means the order has not been placed yet (creation-time placement failed; see P0-4).

Document the schema and the dispatch in skill §1. State the "never both" rule explicitly.

### P0-2: IBKR limit entry — bracket with limit parent

When a limit-entry setup is created for IBKR (or when the monitor places it on the retry path), place it as a bracket in one POST `{"orders": [...]}`:
- Entry: LMT, side per direction, price = `limit_price`, quantity = size, tif **GTC** (not DAY — a DAY order dies at the close and the setup can wait up to max_wait, 48h by default), cOID (entry).
- TP: LMT, closing side, price = target, tif GTC, parentId = entry cOID. Only if the setup has a target.
- Stop: STP, closing side, price = stop (in the `price` field, NOT auxPrice), tif GTC, parentId = entry cOID. Only if the setup has a stop.

This is the same bracket shape as the market entry, with the entry order type changed from MKT to LMT and the tif changed from DAY to GTC. Do NOT use `ocaGroup`/`ocaType` (ignored; combined with children throws IndexOutOfBoundsException). The children are inactive until the entry fills.

Confirm any reply challenge via `POST /iserver/reply/{replyId}` `{"confirmed": true}`, same as the market entry bracket.

Record the entry order ID in the setup's `order_id` field and the TP order ID in `tp_order_id`, same as a market entry.

### P0-3: Bitunix limit entry — limit order with attached TP

When a limit-entry setup is created for Bitunix (or when the monitor places it on the retry path), place it via the signer (`sudo -u apps /opt/bitunix/bitunix.py`):
- Entry: type LIMIT, price = `limit_price`, side per direction, quantity = size, tradeSide OPEN, leverage/margin from the setup file (never hardcoded; verify-first rule).
- TP: attach via `tpPrice` = target, `tpStopType: MARK_PRICE`, `tpOrderType: MARKET` in the same place-order call, same as a market entry. Only if the setup has a target.
- Stop: attach at entry via `slPrice`/`slStopType`/`slOrderType`, or after entry via the tpsl/place_order endpoint. Only if the setup has a stop.

Margin is reserved when the order is placed, not when it fills. This is the same as a market entry.

Record the entry order ID in the setup's `order_id` field and the TP order ID in `tp_order_id` (from the tpsl pending orders, same as a market entry).

### P0-4: Fill detection and the waiting state

The monitor (the trading-monitor cron, which loops over setup files and follows the skill) must handle limit-entry setups in `watching`:

- If the setup has `limit_price` and `order_id` is set: check the limit order's status.
  - **IBKR**: query the order status through the gateway (the orders endpoint). When the entry order status reads Filled, the position is open.
  - **Bitunix**: query the order status through the signer (the order-detail endpoint). When the order status reads FILLED, the position is open.
  - On fill: set status to `in_trade`, record the actual fill price in `entry_price` (it can be better than the limit price), seed the exit watermark to the open of the last closed bar on the exit timeframe at fill time (same watermark-seeding rule as a market entry), and begin exit monitoring. The TP is already attached (P0-2/P0-3); do NOT attach a TP after the fill.
  - If still open: report as waiting (P0-5). Do NOT place another order. Do NOT treat "still open" as a trigger, a no-trigger, or an error.
  - If the order was cancelled or rejected on the exchange (not by the monitor): report it as an event, mark the setup `trigger_failed` with the reason, and do NOT retry automatically. The user re-arms by resetting to `watching`.
- If the setup has `limit_price` and `order_id` is NOT set (creation-time placement failed): place the limit order now (P0-2 for IBKR, P0-3 for Bitunix), record the order ID, and report the placement. Retry on failure: up to 3 attempts per setup (same genuine-retry cap as line triggers, tracked in `entry_attempts`), then `trigger_failed`. A successful placement resets `entry_attempts` to 0.
- If max_wait expires before the fill: cancel the limit order on the exchange (IBKR: cancel via the gateway; Bitunix: cancel via the signer), set status to `expired`, and move the setup to `setups/completed/`. Report the cancellation and the expiry. Do NOT leave a live limit order on the exchange for an expired setup.

The fill check must be idempotent: checking the order status twice must not place a second order or double-count the fill. Check the order status (and, for IBKR, the ledger) before every action.

Document the fill-detection flow and the waiting state in skill §4 (entry flow) and skill §6 (IBKR in_trade/waiting steps) and skill §5 (Bitunix in_trade/waiting steps).

### P0-5: Report format — the waiting line

A placed limit order that has not filled must be visible in the monitor's report. The user's example: "BTC LONG @59500 waiting."

- The succinct message gains a third line for waiting limit orders, after the exits line and the in-progress line: each waiting limit order as `TICKER DIRECTION @LIMIT waiting` (e.g., `BTC LONG @59500 waiting`). Comma-separated if more than one. Omit the line when no limit order is waiting.
- The detail blocks gain a waiting section, after the exits blocks and the in-progress blocks: one block per waiting limit order, in the same order as the succinct waiting line. Block format:
  ```
  **Ticker direction — Venue (waiting)**
  Limit: 59500
  TP: 60600 (+469.4)
  Exit: 30m close below 59000
  Status: limit order placed, waiting for fill
  ```
  Omit the TP line if the setup has no target. Omit the exit line if the setup has no exit. The limit price is the setup's `limit_price`. The TP distance is signed (positive = above current price, negative = below), same convention as the in-progress blocks. The exit line uses the same wording as the in-progress blocks.
- The setup-list format (skill §1, the friendly format for listing setups in chat) gains a limit-entry rendering: the Trigger line shows the limit price (e.g., `Limit: 59500`), and the status line shows `waiting` when the order is placed and unfilled, or `watching` when the order has not been placed yet.

Update the report format in skill §4 and the setup-list format in skill §1. The two-line notification shape becomes three lines when a limit order is waiting; that is intentional and the user-approved.

### P1-1: Skill documentation

Update the skill in the places the line-based-exit pass touched, plus the new limit-entry sections:
- §1 schema: add `limit_price` (type, when required, the "never both" rule with `line`). Add the entry-type dispatch. Add the setup-list limit-entry rendering.
- §1 anchor_check row: a limit-entry setup has no line, so `anchor_check` is `not_applicable` with the reason "Limit entry, no line, no anchors" (same shape as a market entry). `chart_feed` is null.
- §4 entry flow: add the limit-entry flow (placement at creation, fill detection, waiting state, max_wait expiry with cancellation). State that the close-based trigger flow and the market entry flow are unchanged.
- §4 report format: add the waiting line and the waiting detail block (P0-5).
- §4 max_wait: state that max_wait applies to limit entries the same as to line triggers (the order is cancelled and the setup expires when max_wait elapses without a fill). The timeframe-conditional defaults (1W → 2 months, 1D → 2 weeks, 4H/1H/30m → 2 days) apply; an explicit max_wait always wins.
- §5 Bitunix checker: document the limit-order status check and the fill detection.
- §6 IBKR checker and entry flow: document the limit-order status check, the fill detection, and the bracket with a limit parent (GTC tif).

Do NOT restate the limit-entry rules in the cron body. The cron body stays a pointer to the skill.

### P1-2: Regression checks (must pass before reporting done)

Run these and report the result for each:
1. The live MES long (`mes-long-tp7225-20261125.json`) is untouched and the IBKR checker still reports `exit_hit: false` with `exit_price: 7168` and the same watermark. Do NOT modify the file.
2. The live BTC long (`btc-long-tp60600-20261125.json`) is untouched and the Bitunix checker still reports `exit_hit: false` with the same watermark. Do NOT modify the file.
3. A line-trigger throwaway setup still evaluates correctly (trigger / past_target / no_trigger) on both checkers. The line math is untouched.
4. A market-entry throwaway setup (no line, no limit_price) still reports `no_trigger` with a note and still evaluates its exit. The market-entry path is untouched.
5. A setup with both `line` and `limit_price` errors loudly on both checkers with the "never both" message.
6. A limit-entry throwaway on IBKR paper: place the bracket (entry LMT GTC + TP LMT child), verify the entry order is Submitted with tif GTC and the TP child is attached, then cancel it and clean up. Do NOT leave a live order.
7. A limit-entry throwaway on Bitunix: place a limit order far from the current price (so it will not fill) with a TP attached, verify the order is open and the TP is attached in the pending TP/SL orders, then cancel it and clean up. Do NOT leave a live order.
8. A limit-entry throwaway that fills immediately (limit price at or through the current price): verify the setup moves to `in_trade`, `entry_price` is the actual fill price, the watermark is seeded, and the exit is evaluated. Then close the position and clean up.
9. The monitor's report for a waiting limit order shows the waiting line (`TICKER DIRECTION @LIMIT waiting`) and the waiting detail block, in the correct order (after exits and in-progress).

## Constraints

- One agent owns the whole pass. Do not split the skill edit and the checker edits across agents.
- Do NOT modify the close-based trigger evaluation, the market entry flow, or the exit evaluation. Those paths are working and live. The limit entry is a parallel path.
- Do NOT modify the live setup files (`mes-long-tp7225-20261125.json`, `btc-long-tp60600-20261125.json`). Test with throwaway setups in the same directories, then delete the throwaways.
- Do NOT leave a live limit order, TP order, or position from a test. Cancel every test order and close every test position before reporting done.
- Do NOT restate rules in the cron body. The cron body (`trading-monitor`) stays a pointer to the skill. If the skill and this prompt disagree, the skill wins.
- The skill is the single source of truth. Every behavior built here must be documented in the skill in the same pass, in the sections named above.
- Verify each regression check live and report the result for each. A check that was not run is a check that failed.

## Deferred (do NOT build in this pass)

- Multi-condition exits (price OR line in one setup). The exit stays a single condition.
- Multiple trigger lines per setup. A wedge is two setups.
- Price-level entry triggers (a close-based trigger on a price level, as opposed to a line or a limit order). That is a separate item.
- Kill-switch execution path. Blind + no-stop uncapped downside. Daily loss limit. Notional-based cap. Net-of-commission W/L flags. These are deferred as before.
