# Build prompt: revert the monitor report-format changes from the categories build, keep the schema

## Context
The user, Dec 3, 2026, 21:51 PT. New standing rule: **never update the periodic monitoring message.** The categories build changed the monitor report format (category suffix on live/waiting headers, Review line in closed blocks). The user wants those report-format changes reverted. The schema changes from that build stay.

## What to revert (report format only)
Work on the current working tree. The categories changes are uncommitted on top of v5, so `git diff HEAD` shows exactly what that build changed; revert only the render pieces below, nothing else.

1. `bin/monitor.py`, closed blocks (~line 2677): remove the Review line (`lines.append("Review: %s" % review_text(entry["review"]))`). A closed block goes back to Entry / Close / Realized only.
2. `bin/monitor.py`, live headers (~line 2689) and waiting headers (~line 2745): remove the `category_suffix(entry)` usage. Headers go back to `**{ticker} {direction} — {venue}, {leverage}x**` (live) and `**{ticker} {direction} — {venue} (waiting)**` (waiting), with no category suffix.
3. Remove the now-unused helpers `review_text` (~line 3252) and `category_suffix` (~line 3266) if nothing else uses them.
4. Skill `~/workspace/custom-skills/local-trading/SKILL.md` §4 (~lines 309, 324): remove the Review-line sentence from the closed-block description and the ` ({category})` suffix sentences from the waiting-block and live-header descriptions. Restore the pre-categories wording.
5. Reference doc `files/trading-skill-reference.md`, "Trade categories" section: state that category and review live in the setup files only and do NOT render in the monitor report.

## What to KEEP (do not touch)
- `category` field (thesis|reps) on setups, and the §9 creation flow: ask for it in the batched message, never default silently, state it in the confirmation.
- `review` object on closed setups, written by the Trader agent from the user's words, never by the monitor.
- The `thesis_exit_too_tight` guard in `bin/monitor.py`.
- `validate_category_review` in both checkers (Bitunix and IBKR).
- The nightly decoration reminder cron (`trading-decorate-reminder`); it is NOT part of this build.
- The no-trades guardrail and the chat split (Trade Assistant / Trade Builder / Trade Monitor).

## New standing rule (record in the skill, §4 report-format section)
"The periodic monitoring message format never changes without the user's word. Any future proposed change to the message must come as at least 3 options for the user to pick from; no unilateral format change, ever." (Dec 3, 21:51 PT.)

## Tests
Update the render tests (the category-suffix and Review-line render tests) to assert the old format: no suffix on live/waiting headers, no Review line in closed blocks. Keep the guard and validation tests. Run the full suite; all tests must pass. Report the new total (was 160 with the render tests).

## Verification
Dry-run the monitor with `--out-dir` on a fixture setup carrying category thesis and one carrying a review, and confirm the report renders WITHOUT the suffix and WITHOUT the Review line. Do not touch live setup files or the ignore-ibkr flag. No trades, no orders.

Source file: ~/workspace/goals/trading-setup-monitoring-and-paper-trading/files/trading-monitor-message-revert-prompt-20261203.md
