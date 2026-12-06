# Build prompt: Skill cleanup — trim the operational read without changing any rule

## Context

The user asked whether the trading skill is getting too big, and the chief's call (Nov 25) was: yes, it is getting big, and the concern is valid. The skill (`~/workspace/custom-skills/local-trading/SKILL.md`) is 658 lines, about 93 KB, and the monitor reads it in full at the start of every run (every 30 minutes). The skill is doing three jobs in one file: it is the operational manual the monitor executes, it is the reference for how each venue works, and it is the history (the verification log and open questions appendices). When one file does all three, it drifts — the skill already had one contradiction (it said "exits walk all missed bars" while the Bitunix price exit did not), which lived in the file until the user flagged it.

The user approved a docs-only cleanup pass. This prompt implements it.

The skill is the single source of truth: `~/workspace/custom-skills/local-trading/SKILL.md`. Read it in full before starting. Do not change any rule, any API call, any report format, any state machine transition, or any threshold. This is a reorganization, not a behavior change.

## What to build

A docs-only cleanup that trims the operational read the monitor must load every run, while keeping every rule exactly where it is and keeping the skill the single source of truth for behavior.

### 1. Move the appendices out (history leaves the operational read)

Move the two appendices to a separate reference file, and leave a pointer in the skill so nothing is lost:
- **Appendix: verification log** (the table of dates, items, and results) → move to `~/workspace/goals/trading-setup-monitoring-and-paper-trading/files/trading-skill-reference.md`.
- **Appendix: open questions** (the deferred/blocked items: 1w triggers, native 4h bars, settlement exception, decoupled interpolation) → move to the same reference file.
- In the skill, replace each appendix with a one-line pointer to the reference file (e.g. "Verification log: see `trading-skill-reference.md`. Open questions: see `trading-skill-reference.md`."). The pointer must name the exact file path so the monitor and the Trader agent can find it.
- The reference file keeps the full content of both appendices, unchanged. Do not drop any row or any open question. The settlement exception (pending the Nov 30 test) and the 1w trigger follow-up must still be recorded in the reference file, since they are pending work.
- Note: the appendices are only ~20 lines, so this is a small win on its own. The bigger win is in step 2.

### 2. Condense the four §9 templates (the biggest single saving)

Section 9 (Setup creation flow) is the largest section (~133 lines), largely because it carries four full JSON templates (market, limit, line trigger, close-based price) that repeat the same base fields. Condense them:
- Replace the four full templates with **a single base template** (the fields every setup carries: id, symbol, venue, instrument_class, chart_symbol, chart_feed, anchor_check, timeframe, direction, target, max_wait, size, stop, exit, created) **plus a compact per-entry-type field note** (a short table or list naming only the fields that differ per entry type: market = no entry field; limit = `limit_price`; line trigger = `line` with anchors/slope; close-based price = `trigger_price`). 
- Keep **one full worked example** (the close-based price entry, the newest entry type) so the creation shape is still visible in full. The other three entry types are covered by the base template + the per-entry-type field note.
- The condensed form must match the §1 schema **field-for-field**. Every field in the §1 schema table must appear in the base template or be named in the per-entry-type note, with the same name, the same required/optional status, and the same meaning. Do not drop a field, rename a field, or change a default (e.g. `max_wait` defaults, stop none, `anchor_check` values) in the condensation.
- The §9 ask table (what to ask, by entry type) and the friction reducers stay exactly as they are. Only the templates are condensed.

### 3. Add a "how to read this" map at the top

Add a short section immediately after "Purpose and scope" (before §1), titled "How to read this skill", that lists each section and when to read it, so the monitor and the Trader agent can navigate without reading everything linearly. Keep it short (a table or a short list, no more than ~15 lines). It must name every numbered section (§1–§9) and the two appendices' new home (the reference file), with one line each saying what that section is for and when it applies (e.g. "§4 Monitor loop — read this on every run; it is the run order, the entry/exit flows, and the report format." "§9 Setup creation flow — read this only when creating a setup."). Do not add new rules in the map; it is a navigation aid only, and it must not contradict any section it points to.

### 4. What does NOT change

- Every rule stays exactly where it is and means exactly what it means today: the setup schema (§1), the entry-type dispatch, the line rules (log scale, anchors as timestamp+price, actual-bar counting, decoupling, 1d line rule), the evaluation rules (§2: closes only, coincident closes, past-target, placement guard), the state machine (§3), the monitor loop (§4: connectivity first, watermark, exit evaluation, IBKR in-trade check, IBKR entry bracket, retry, limit-entry flow, reporting Format 1, heartbeat), the Bitunix (§5) and IBKR (§6) venue details (including every API call, every endpoint, every field name, and every quirk), the safety invariants (§7), the kill switch (§8), and the setup creation flow (§9: the guardrail, the five-step flow, the ask table, the friction reducers).
- The report format (Format 1, §4) is unchanged. The heartbeat is unchanged. The main-chat one-liners are unchanged. The friendly setup-list format (§1) is unchanged.
- The report-shape example (§4) and the setup-list format example (§1) STAY in the skill — they are the spec for those formats, not illustrative extras. The API request/response examples in §5/§6 STAY — they are the spec for those calls. Do not remove any example that defines a format or a call.
- Do not change the checkers, the state machine, the entry/exit evaluation, the monitor loop, the cron body or schedule, or any threshold. Do not change `SETTLEMENT_EXCEPTION_ACTIVE`.
- Do not change the skill's name, description, or purpose/scope, except to add the reading map.

## Verification (all must pass)

Report each check with the exact result. Do not place any live orders. Do not modify any live setup file. Use throwaway setup files and delete them after. The live BTC setup `btc-long-tp61000-20261125.json` (price entry, watching, trigger 60810) is live — do not modify it, do not place an order for it.

1. **Size reduced.** Report the skill's line count and byte count before and after (before: 658 lines, ~93 KB). Confirm the count went down and by how much. The reduction must come from the appendices moving out and the templates condensing, not from deleting rules.
2. **Appendices moved, nothing lost.** Confirm the reference file `~/workspace/goals/trading-setup-monitoring-and-paper-trading/files/trading-skill-reference.md` exists and contains the full verification log (every row) and the full open questions list (every item, including the settlement exception pending the Nov 30 test and the 1w trigger follow-up), unchanged. Confirm the skill has a one-line pointer to it where each appendix was. Show the pointer lines.
3. **Templates match the schema field-for-field.** Confirm the condensed §9 template (base template + per-entry-type note + the one full worked example) covers every field in the §1 schema table, with the same name, required/optional status, and meaning. List any field that is only in the note (not the base template) and confirm it is named there. Create a throwaway setup file from the condensed template for a close-based price entry and one for a market entry, run each through the relevant checker, and confirm both validate without errors. Delete the throwaways after.
4. **Every key rule still present (spot-check).** Confirm each of these is still in the skill, unchanged in meaning, and cite the section/line for each: (a) the entry-type dispatch (at most one of line, limit_price, trigger_price); (b) the past-target rule; (c) the placement guard; (d) the market-close rule and the settlement exception (gated, `SETTLEMENT_EXCEPTION_ACTIVE = False`); (e) the 1d line rule; (f) the Bitunix price exit walks missed bars; (g) the trade-placement guardrail (trades only from the Trader chat, build chat never places a trade); (h) the Format 1 report shape (health line omitted when both venues ok, labeled EXIT:/LIVE:/WAIT: lines); (i) the heartbeat (20:01 PT); (j) the 5-per-venue position cap. Show the citation for each.
5. **Reading map present and accurate.** Confirm the "How to read this skill" map exists after "Purpose and scope", names every numbered section (§1–§9) and the reference file, and that each line accurately describes what that section is for (spot-check §4 and §9). Confirm the map adds no new rule and contradicts no section.
6. **Live setup untouched.** Confirm the live BTC setup `btc-long-tp61000-20261125.json` is unchanged (status `watching`, trigger_price 60810, target 61000, timeframe 30m), the setups dirs hold only the live setup (no throwaways), and no orders were placed.
7. **Skill docs.** List the skill sections changed (the new reading map, the condensed §9 templates, the appendix pointers) and confirm no rule, API call, report format, state machine transition, or threshold was changed. Confirm the reference file was created.

## Constraints

- Do not place any live orders. Do not modify any live setup file. Do not delete any setup file. Use throwaway setup files for all checks and delete them after.
- Do not change the checkers, the state machine, the entry/exit evaluation, the monitor loop, the cron body or schedule, the heartbeat, the report format, or any threshold. This is a docs-only reorganization.
- Do not change `SETTLEMENT_EXCEPTION_ACTIVE`.
- Do not delete a rule, an API call, a report-format example, or a setup-list format example. The appendices move (they are history), the templates condense (they repeat the same base fields), and the reading map is added. Everything else stays.
- The build agent reports back with the checks numbered 1-7, each pass/fail with the exact result (including the before/after line and byte counts, and the citation for each spot-checked rule), and the skill sections changed. The Trader agent independently verifies before telling the user it is done.
