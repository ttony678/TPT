# Build prompt: Setup-trade workflow (setup creation flow + trade-placement guardrail)

## Context

The user trades per-setup plans. A setup is his per-order approval: he defines the trigger, size, price rule, target, exit, and the watch executes exactly that. The system has grown to four entry types (market, limit, line trigger, and close-based price — the last being built in a parallel prompt, `trading-close-entry-bitunix-exit-prompt-20261125.md`), two venues (IBKR, Bitunix), and a monitor that runs every 30 minutes. Creating a setup still takes several back-and-forths, and there is no written flow for it.

There is also a real failure this workflow must prevent. On Nov 25, the user gave a trade instruction in the **Trader - build** chat (the build chat, `81308356-69b4-4b1f-83b1-5dda5dd747ee`) instead of the Trader chat, and the build agent placed the BTC long (Bitunix, real money, 0.0004 BTC at 60130.6). The user later said "i accidentally had trade builder make the trade, sorry." He has also said he loses track of which chat he is in. The trade is live and tracked properly, so no harm was done, but the system must make this hard to repeat: a trade must only ever be placed from the Trader chat, and any other chat must redirect rather than execute.

The user's ask (Nov 25): build a setup-trade workflow that (a) helps ensure we minimize the chance of a trade being placed from the wrong place, and (b) reduces friction and steps toward queueing a Setup.

The skill is the single source of truth: `~/workspace/custom-skills/local-trading/SKILL.md`. Read it in full before starting. The Trader chat is `5238b4ce-e5ba-480f-8999-9b2a759476fc`. The build chat is `81308356-69b4-4b1f-83b1-5dda5dd747ee`.

## What to build

A **setup creation flow** documented as a new skill section (e.g. §8, "Setup creation flow"), plus the **trade-placement guardrail** recorded in the skill. The deliverable is documentation and a process, not a new entry type and not a code change to the checkers or the monitor, unless a small code change is needed to enforce the guardrail (see below). If the guardrail can be enforced by documentation alone (the agent's instructions), do that; do not build a technical enforcement mechanism unless the skill text alone cannot carry it.

### 1. The trade-placement guardrail (the foot-shooting fix)

Record in the skill, prominently (in §1 or the new §8, and in the entry-flow section §4), the following rule:

- **Trades are placed only from the Trader chat.** The Trader agent (in the Trader chat) and the monitor place orders. No other chat places a trade, ever.
- **The build chat never places a trade.** The build chat builds and verifies the trading system (checkers, skill, monitor). It does not create setups, does not place orders, and does not attach TPs or stops. If the user asks for a trade in the build chat (or any chat other than the Trader chat), the agent there does NOT place it. It replies with a one-liner redirecting him to the Trader chat (e.g. "Trades go through the Trader chat — can you drop that there and I'll place it?") and does nothing else. It does not ask for the trade details, does not create a setup file, and does not place an order.
- **The Trader chat is the only place a setup is created or a trade is placed.** A setup file is created only by the Trader agent (in the Trader chat) on the user's word there, or by the monitor (which only acts on setup files that already exist). No other agent creates a setup file.
- **Why:** the user works across many chats and has said he loses track of which chat he is in. The guardrail is a single, memorable rule (trades live in the Trader chat) that protects against a real-money order being placed from the wrong context. The Nov 25 BTC long (placed from the build chat on the user's word there) is the incident that motivates it; record it briefly as the reason, so the rule is not mysterious.

### 2. The setup creation flow (reducing friction)

Codify the setup-creation UX that the user and the Trader agent already agreed in outline (Nov 25 ~12:33), and extend it to all four entry types. The flow must be **batched into one message** (one round of questions, not a drip), and it must **not ask for anything that has a default or can be derived**.

**The flow:**

1. **the user states the idea.** He gives the direction, the symbol, and the entry type in his own words. Examples: "long MES on a 4h downtrend break, exit 4h close below 7168" (line trigger); "long BTC now, TP 60600" (market); "buy BTC at 59500 if it pulls back, TP 60600" (limit); "long MES on a 1h close above 7200" (close-based price).
2. **The Trader agent asks for the missing pieces, in ONE message, batched.** The exact questions depend on the entry type (see the table below). Never ask for: `max_wait` (defaults from `timeframe`: 1W → 2 months, 1D → 2 weeks, 4H/1H/30m → 2 days; an explicit `max_wait` only if the user volunteers one), `chart_feed` (read from the screenshot's symbol header), or a stop (default none; confirm only if he wants one — a single "stop or none?" is part of the batch, defaulting to none if he doesn't answer it).
3. **the user answers (and, for a line entry, sends a screenshot).** For a line trigger or a line exit, he sends a TradingView screenshot with the Ray Coordinates dialog open (it gives both anchors exactly and the `chart_feed` from the top-left symbol header). For a price entry, a limit entry, or a market entry, no screenshot is needed (there is no line); the price level comes from his message.
4. **The Trader agent creates the setup file.** It writes the JSON, runs the anchor check (for a line setup) or the equivalent validation (for a price/limit/market setup: the fields are present, the entry type is unambiguous, the target is not already past for a market/limit entry), and confirms back with the friendly setup-list format (§1) so the user can read the whole setup at a glance and correct it.
5. **The setup is live.** For a line trigger or a price entry, the monitor watches for the trigger close. For a limit entry, the order is placed immediately (on the user's word, in the Trader chat) and the monitor watches for the fill. For a market entry, the order is placed immediately (on the user's word, in the Trader chat) and the setup goes `in_trade`.

**What to ask, by entry type (one batched message each):**

| Entry type | Ask (batched, one message) | Do NOT ask |
|---|---|---|
| Market | Symbol, direction, size, target (or confirm no TP), exit (price or line, or confirm none), stop or none (default none) | max_wait (default from timeframe), chart_feed (null), line (none) |
| Limit | Symbol, direction, limit price, size, target (or confirm no TP), exit (price or line, or confirm none), stop or none (default none) | max_wait (default), chart_feed (null), line (none) |
| Line trigger | Symbol, direction, a screenshot with the Ray Coordinates dialog open (gives both anchors AND chart_feed), target, size, exit (price or line, or confirm none), stop or none (default none) | max_wait (default), chart_feed (from screenshot), anchor prices (from screenshot) |
| Close-based price | Symbol, direction, trigger price, trigger timeframe, target, size, exit (price or line, or confirm none), stop or none (default none) | max_wait (default), chart_feed (optional, recorded if provided), line (none) |

**Friction reducers (build these into the flow):**
- **One batched ask, not a drip.** The agent collects everything it needs in a single message. The user answers once. No follow-up questions unless his answer is ambiguous or contradictory.
- **Defaults do the work.** `max_wait` from the timeframe, stop none, `chart_feed` from the screenshot (line setups) or null (market/limit) or optional (price entry). The agent never asks for a defaulted field.
- **A setup template.** Provide a JSON template in the skill section (one per entry type, or a single template with the entry-type fields marked) so the agent creates the file in one write, and so the user can see exactly what fields a setup carries. The template must match the skill §1 schema exactly (including `created` as a full ISO-8601 timestamp, `instrument_class`, `chart_symbol`, and the runtime fields the monitor writes).
- **Confirmation in the friendly format.** After creating the setup, the agent confirms with the §1 friendly setup-list format (one block, title first, one fact per line), so the user can verify it at a glance. If the anchor check fails or a field is ambiguous, the agent says so in the same confirmation message and does not arm the setup.
- **A line exit uses the same screenshot.** When the exit is a line (not a price), the same screenshot (or a second one) supplies the exit line's anchors; the agent asks for it in the same batched message, not as a separate round.

### 3. Skill updates

- Add a new section (e.g. §8, "Setup creation flow") containing: the trade-placement guardrail (§1 above), the five-step flow (§2 above), the per-entry-type ask table, the friction reducers, and the setup template(s).
- Cross-reference it from §1 (the setup schema) and §4 (the entry flow), so the guardrail is visible where an agent would look before placing an order. A one-line pointer in §4's entry flow is enough (e.g. "Orders are placed only from the Trader chat; see §8. The build chat never places a trade.").
- Record the Nov 25 incident briefly as the reason for the guardrail (one sentence, with the date and the BTC long as the example).
- Do NOT change the entry-type dispatch, the checker logic, the monitor loop, the report format, the state machine, or any other skill section, except to add the cross-references above. This is a documentation/process build, not a behavior change to the checkers or the monitor.

## Verification (all must pass)

Report each check with the exact result. Do not place any live orders. Do not modify any live setup file. Use throwaway setup files and delete them after.

1. **Guardrail is in the skill.** The skill states, in the new section and as a pointer in §4, that trades are placed only from the Trader chat and the build chat never places a trade. Quote the exact sentences in the report.
2. **Flow covers all four entry types.** The new section has a per-entry-type ask table (market, limit, line trigger, close-based price) and each row lists only the fields that are actually asked for (no defaulted field is asked for). Confirm the close-based price row is present (it references the entry type from the parallel build prompt; if that build has not landed yet, the row is still correct as documentation of the intended flow).
3. **Template matches the schema.** The setup template(s) in the new section match the skill §1 schema field-for-field (including `created`, `instrument_class`, `chart_symbol`, `anchor_check`, and the entry-type fields). Create a throwaway setup file from the template for a market entry and one for a line trigger, run each through the relevant checker (or the `--anchor-check` path for the line one), and confirm both validate without errors. Delete the throwaways after.
4. **Walkthrough (dry-run, no order).** Walk through a sample setup creation end-to-end in the report (do not place an order): the user says "long MES on a 1h close above 7200, TP 7250, exit 30m close below 7168, 1 contract." Show the exact batched message the agent would send (the questions, in one message), the setup file it would write (from the template), and the friendly-format confirmation it would send back. Confirm the batched message asks for nothing that has a default and does not ask for a screenshot (no line). Then do the same for a line-trigger setup (the user says "long MES on a 4h downtrend break, exit 4h close below 7168"), showing the batched message (which asks for the screenshot) and the setup file. Neither walkthrough places an order.
5. **Live setups untouched.** Confirm the two live setup files (MES long, BTC long — or whichever are live at build time) are unchanged, their statuses are unchanged, and no orders were placed. Confirm the setups dirs hold only the live setups (no throwaways left).
6. **Skill docs.** List the skill sections changed (the new section, and the cross-reference pointers in §1 and §4). Confirm no other skill section was changed.

## Constraints

- Do not place any live orders. Do not modify any live setup file. Do not delete any setup file. Use throwaway setup files for all checks and delete them after.
- Do not change the checkers, the monitor, the cron body, the report format, the state machine, or the entry-type dispatch. This is a documentation/process build.
- Do not change `SETTLEMENT_EXCEPTION_ACTIVE`.
- The build agent reports back with the checks numbered 1-6, each pass/fail with the exact result, and the skill sections changed. The Trader agent independently verifies before telling the user it is done.
- Note: the close-based price entry type is being built in a parallel prompt (`trading-close-entry-bitunix-exit-prompt-20261125.md`). The workflow documents it as an available entry type. If that build has not landed when this one runs, the workflow is still correct as documentation; do not block this build on the other one, and do not implement the price-entry checker changes here.
