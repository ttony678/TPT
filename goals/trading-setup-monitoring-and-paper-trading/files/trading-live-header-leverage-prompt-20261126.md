# Prompt: show leverage in the live-block header (Nov 26, 2026)

## Background

The user's word Nov 26 20:27: the leverage belongs in the position-list header, not omitted. His Bitunix screenshot showed XRP, ADA, and ETH at 50x Cross while BTC was at 5x Cross, and the report blocks did not show that difference anywhere. The live position payload already carries both values (`leverage` and `marginMode`), so no extra API call is needed.

This is a follow-up to the leverage-default build (prompt `trading-bitunix-leverage-default-prompt-20261126.md`, sent Nov 26 20:26). Send it as a separate task only after that build reports back; do not cross it mid-flight.

## The change

In `render_block`, the live (in-trade) branch only, in `bin/monitor.py`: the header carries the position's leverage and margin mode:

```
**{ticker} {direction} — {venue}, {leverage}x {margin_mode}**
```

e.g. `**XRPUSDT long — Bitunix, 50x Cross**`, `**BTC long — Bitunix, 5x Cross**`. The margin mode renders title-cased (`Cross`, not `CROSS`). The leverage and margin mode come from the live position payload the monitor already reads for the in-trade check (`get_pending_positions`), so this is the position's ACTUAL leverage on the exchange, not the setup's declared value and not the global default. That distinction matters: the open ETH/ADA/XRP positions are 50x while the new default is 5x, and the header must show what is actually true. The header carries it on every live block the monitor renders: the still-open block, the entry-run block, and the unverified down-venue block. When the leverage is not known (a down-venue unverified block with no recorded leverage), the header omits it and renders the plain `**{ticker} {direction} — {venue}**` form, never a guessed value. Waiting, skip, and error blocks are unchanged (no position, no leverage to show).

## Skill §4 diff

The live-block template header line now reads `**{ticker} {direction} — {venue}, {leverage}x {margin_mode?}**`, with the legend: the leverage and margin mode come from the live position payload, title-cased margin mode, omitted when not known. The rest of the template (Entry, Current, TP, SL, Exit, Unrealized) is untouched.

## Verification (avoid regressions)

Report the check count with FAILURES: none. Do not tell the user it is done until these pass:

1. **render_block unit tests:** a live block with a 50x Cross position renders the header `**XRPUSDT long — Bitunix, 50x Cross**`; a live block with a 5x Cross position renders `**BTC long — Bitunix, 5x Cross**`; a live block with no known leverage renders the plain header with no leverage; a live block with an exit and TP still renders the body lines unchanged (the header is the only change); waiting, skip, and error blocks are unchanged.
2. **Live dry-run (current shapes):** the four live blocks read ADA 50x Cross, BTC 5x Cross, ETH 50x Cross, XRP 50x Cross in their headers. No errors, no setup files modified. Use `--out-dir` for the dry-run.
3. **No regression:** the 31 unit tests in `~/workspace/goals/trading-setup-monitoring-and-paper-trading/tests/test_checkers_no_target.py` still pass.

## Files

- `~/workspace/goals/trading-setup-monitoring-and-paper-trading/bin/monitor.py` (render_block, live branch header only)
- `~/workspace/custom-skills/local-trading/SKILL.md` (§4 live-block template header line + legend)
- `~/workspace/goals/trading-setup-monitoring-and-paper-trading/files/trading-skill-reference.md` (verification-log row)
