# Prompt: Assess the trading system for 1D triggers + line decoupling

## Context

Two related pieces of trading work are queued, both described in the understanding file at `~/workspace/goals/trading-setup-monitoring-and-paper-trading/files/trading-1d-decoupling-understanding-20261125.md`. Read it in full before doing anything. The skill at `~/workspace/custom-skills/local-trading/SKILL.md` is the source of truth; if the understanding file and the skill disagree, the skill wins.

**Piece 1: 1D close triggers.** A setup whose trigger fires on a 1d close (e.g. a 1d close breaking a trend line). IBKR checker trigger whitelist is (30m, 1h, 4h); 1d needs session-day aggregation (18:00 ET to 17:00 ET), a whitelist addition, a branch for the last closed 1d bar, anchor check support for 1d, and line counting for 1d. Bitunix already accepts 1d (native "D"), untested. Two rules are already in the skill: (a) a 1d trigger always fires at the session close, so on IBKR it always hits the manual-entry rule (notify, never auto-enter, setup stays in `watching`); (b) when the trigger is 1d, the line must be 4h or higher, else the setup is refused at creation. Max_wait for 1d is already defined (2 weeks). The exit is independent.

**Piece 2: line decoupling.** Currently one `timeframe` does two jobs: the timeframe the line is drawn on, and the timeframe whose closes trigger the entry. The user draws lines on 1d/4h but wants to trigger on 1h for early entry. Decoupled, the setup carries two timeframes: a line timeframe (anchors, slope per line-timeframe bar, anchor check on the line timeframe) and a trigger timeframe (whose closes fire the entry, evaluating the line value at each trigger-timeframe close). The exit is already independent. They combine: a 1d line with a 1h trigger, or a 4h line with a 1d trigger. The 1d line rule still applies in the decoupled world.

## Your task: ASSESS, do not build

Assess the current trading system against the 1d + decoupling requirements. Determine what already exists, identify every gap, conflict, and open question, and produce a findings report with a recommended build order. This is a **read-only assessment**: no code changes, no setup file changes, no orders.

## Files to read (in full, before assessing)

- Skill: `~/workspace/custom-skills/local-trading/SKILL.md` (the source of truth; note §1 setup schema, §4 monitor loop and entry flow, §5 Bitunix checker, §6 IBKR checker)
- Understanding file: `~/workspace/goals/trading-setup-monitoring-and-paper-trading/files/trading-1d-decoupling-understanding-20261125.md`
- IBKR checker: `~/workspace/custom-connectors/custom.ibkr/bin/check_setup.py`
- Bitunix checker: `~/workspace/custom-connectors/custom.bitunix/bin/check_setup.py`
- Live setups (as schema examples, read-only): `~/workspace/custom-connectors/custom.ibkr/setups/mes-long-tp7225-20261125.json`, `~/workspace/custom-connectors/custom.bitunix/setups/btc-long-tp60600-20261125.json`
- Earlier round prompts for shape (optional): `~/workspace/goals/trading-setup-monitoring-and-paper-trading/files/trading-line-exit-prompt-20261125.md`, `.../trading-limit-entry-prompt-20261125.md`, `.../trading-line-bar-count-prompt-20261125.md`, `.../trading-bar-line-prompt-20261125.md`

## What to verify live (read-only evaluations only, no orders, no setup changes)

1. **Bitunix 1d trigger.** Run the Bitunix checker on a throwaway 1d setup (a flat line, no entry) and confirm it evaluates a 1d trigger correctly: the last closed 1d bar, the line value, the trigger/no_trigger status. Delete the throwaway when done. Does 1d actually work on Bitunix, or only in the whitelist?
2. **Gateway daily bars.** Test whether the IBKR gateway serves daily bars directly (`/iserver/marketdata/history` with a daily bar parameter, or the equivalent). If it does, what is the lookback (how far back do daily bars reach)? If it does not, confirm the 1h history cap (~1000 bars, ~2 months) is the binding limit for 1d buckets built from 1h bars. This decides whether 1d lines on IBKR are viable for anchors older than ~2 months.
3. **Current trigger whitelist and dispatch.** Confirm the exact whitelist in each checker, how the dispatch branches on timeframe, and what happens today if a setup declares `timeframe: 1d` (error? silent wrong answer?).
4. **Anchor check coverage.** Confirm which timeframes the anchor check supports today, and whether it would work on 1d bars (aggregated or native) without changes.
5. **Line counting.** Confirm how the line value is computed today (actual-bar counting per the Nov 25 fix) and what would need to change for 1d bars (session-day buckets) and for decoupled evaluation (line value at a trigger-timeframe close).
6. **Setup schema.** Confirm the current `timeframe` field's role in each checker and the monitor, and identify every place that assumes one timeframe does both jobs (line + trigger). List the exact fields and code paths a decoupled schema would touch.
7. **Market-close rule and 1d line rule.** Confirm both rules are present in the skill (§4 entry flow step 3, §6) and whether any code enforces them today, or whether they are skill-only (to be enforced in the build).

## Report format

Write the findings to `~/workspace/goals/trading-setup-monitoring-and-paper-trading/files/trading-1d-decoupling-assessment-20261125.md`, and report back to the Trader chat (`5238b4ce-e5ba-480f-8999-9b2a759476fc`) with a summary. The report must contain:

1. **What already exists.** For each requirement (1d trigger on each venue, decoupling), what is already built and verified, with the evidence (file, line, or live test result).
2. **Gaps.** Every missing piece, per venue and per component (checker, anchor check, line counting, monitor, skill, setup schema), with the file and function it lives in.
3. **Conflicts and open questions.** Anything in the current system that contradicts the design, anything the understanding file leaves ambiguous, and the history-cap question with its answer from verification step 2 (gateway daily bars: yes/no, and the lookback if yes).
4. **Recommended build order.** The sequence the build should follow, with dependencies named (e.g. resolve the history-cap question before building IBKR 1d aggregation; build 1d triggers before decoupling, or the reverse, with the reason). Flag anything that should be built as a separate prompt.
5. **Risks.** The sharpest risks (e.g. a 1d line with an anchor older than the history cap, a decoupled line evaluated at a trigger close mid-bucket, the market-close rule interacting with the trigger watermark).

## Constraints

- Read-only. No code changes, no setup file changes, no orders, no cron changes.
- No throwaway setup files left behind. Delete any throwaway used for verification.
- Do not restate rules in the cron body; the cron body stays a pointer to the skill. (You are not touching the cron body anyway.)
- If the understanding file and the skill disagree, the skill wins; note the disagreement in the report.
- The assessment does not approve or start the build. It only reports.
