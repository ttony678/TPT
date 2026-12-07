# Build prompt: line-trigger setups get a WAIT branch (Nov 28)

## The change
Line-trigger setups in `watching` status currently have no WAIT branch in the monitor report: they are evaluated every run but invisible while waiting. The user asked (Nov 28 10:52 PT): "Couldn't it be mostly the same except trigger is 'close under trend'?" So give line setups a WAIT state line and waiting block, mostly the same as price/limit entries, except the trigger is the line condition instead of a price.

## Format
- State line, in the WAIT section (order EXIT / LIVE / WAIT / SKIP / ERROR, unchanged): `**WAIT:** {Ticker} {direction} — {trigger}` where `{trigger}` is the setup's `trigger` field text (e.g. `4h close below the line`). Do NOT use `@price` for a line setup; there is no single price.
- Waiting block, same shape as a price-entry waiting block: header `**{Ticker} {direction} — {venue} (waiting)**`, then `Trigger: {trigger text}`, then `Current: {live price}` (plain level, same as price entries), then `TP: ...` only when a target exists, then `Exit: ...` only when an exit exists. No Status line. No line-value line: keep it mostly the same as a price entry.
- Multiple WAIT setups (price, limit, and line) all list in the WAIT section; keep the monitor's existing setup ordering.
- Nothing else changes: the silence rule, the Crypto Bar line, the LIVE/EXIT/SKIP/ERROR branches, and the entry/close flows are untouched. A line setup that triggers still enters and renders as a LIVE block exactly as before.

## Skill update
Update skill §4 to document that line-trigger setups now have a WAIT branch (state line + waiting block, trigger is the line condition). Remove or correct the note that says line setups have no WAIT branch. Update the WAIT format description and any example that lists which entry types get a WAIT line.

## Verification
- Add unit tests for the new WAIT rendering: a line setup in watching produces the WAIT state line and waiting block with the trigger text (no `@price`, no TP/Exit lines when absent); a price entry still renders exactly as before; a line setup with a TP and exit renders those lines.
- Dry-run with the live setups (LTC long price entry + BTC short line setup, both watching) and confirm the report shows BOTH in the WAIT section: the LTC line as before and a BTC short WAIT line/block with the line trigger. Confirm no errors and no setup files modified.
- Re-run the full test suite (`python3 -m unittest discover -s tests` from the goal dir). All tests must pass.
- Report back here when done, with the dry-run report text and the test count.
