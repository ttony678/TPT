# Prompt: drop "Cross" from the live-block header, leverage only (Nov 26, 2026)

## Background

The user's word Nov 26 20:31: the live-block header should show the leverage with "x" only, no margin mode. The leverage with "x" is plenty.

This is a follow-up to the header-leverage build (prompt `trading-live-header-leverage-prompt-20261126.md`, sent Nov 26 20:29), which renders the header as `**{ticker} {direction} — {venue}, {leverage}x {margin_mode}**` (e.g. `**XRPUSDT long — Bitunix, 50x Cross**`). Send it as a separate task only after that build reports back; do not cross it mid-flight.

## The change

In `render_block`, the live (in-trade) branch header only, in `bin/monitor.py`: the header carries the position's leverage and nothing else:

```
**{ticker} {direction} — {venue}, {leverage}x**
```

e.g. `**XRPUSDT long — Bitunix, 50x**`, `**BTC long — Bitunix, 5x**`. The margin mode is no longer rendered in the header (it is still read from the position payload where needed, just not shown). The leverage still comes from the live position payload the monitor already reads for the in-trade check, so this is the position's actual leverage. When the leverage is not known, the header omits it and renders the plain `**{ticker} {direction} — {venue}**` form, never a guessed value. Waiting, skip, and error blocks are unchanged.

## Skill §4 diff

The live-block template header line now reads `**{ticker} {direction} — {venue}, {leverage}x?**`, with the legend: the leverage comes from the live position payload, omitted when not known. The margin mode is not shown in the header.

## Verification (avoid regressions)

Report the check count with FAILURES: none. Do not tell the user it is done until these pass:

1. **render_block unit tests:** a live block with a 50x position renders the header `**XRPUSDT long — Bitunix, 50x**` with no "Cross" anywhere in the header; a live block with a 5x position renders `**BTC long — Bitunix, 5x**`; a live block with no known leverage renders the plain header with no leverage; the body lines are unchanged.
2. **Live dry-run (current shapes):** the four live blocks read ADA 50x, BTC 5x, ETH 50x, XRP 50x in their headers, with no "Cross" in any header. No errors, no setup files modified. Use `--out-dir` for the dry-run.
3. **No regression:** the 31 unit tests in `~/workspace/goals/trading-setup-monitoring-and-paper-trading/tests/test_checkers_no_target.py` and the 15 tests in `~/workspace/goals/trading-setup-monitoring-and-paper-trading/tests/test_bitunix_defaults.py` still pass.

## Files

- `~/workspace/goals/trading-setup-monitoring-and-paper-trading/bin/monitor.py` (render_block, live branch header only)
- `~/workspace/custom-skills/local-trading/SKILL.md` (§4 live-block template header line + legend)
- `~/workspace/goals/trading-setup-monitoring-and-paper-trading/files/trading-skill-reference.md` (verification-log row)
