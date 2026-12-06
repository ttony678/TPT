# Prompt: show the exit condition on live blocks (Nov 26, 2026)

## Background

The user's word Nov 26 14:38: "Should the positions show the exit condition if it's trigger based and live? Currently it's unclear if anything will close the position."

Live (in-trade) blocks currently show Entry, Current, TP/SL (when present), and Unrealized, but never the close-based exit. For the three live exit-test positions (BTC, ETH, ADA), which have no TP and no SL, the block shows nothing about what closes the position. Waiting blocks already show the Exit line; live blocks should too.

## The change

In `render_block`, the live (in-trade) branch only, in `bin/monitor.py`: when the setup has an exit, render an Exit line. It goes after the TP/SL lines and before Unrealized, so all the exit conditions group together. Use the same wording as the waiting blocks' Exit line (reuse the existing exit-line rendering, do not invent a new format): a price exit reads e.g. `Exit: 30m close below 60400` (long) or `Exit: 30m close above 60400` (short); a line exit uses the waiting block's line-exit wording. The line is omitted when the setup has no exit. No signed-distance parenthetical on the Exit line (it is a trigger condition, not a live level with a distance).

## Skill §4 diff

The live-block description now reads: Entry, Current (the live price, right under Entry), TP and SL (omit a level the position does not have, with the signed distance to each in parentheses), Exit (omit if the setup has no exit, same wording as the waiting blocks), and Unrealized P&L. The waiting-block description and the `(waiting)` header are untouched.

## Verification (avoid regressions)

Report the check count with FAILURES: none. Do not tell the user it is done until these pass:

1. **render_block unit tests:** a live block with a price exit renders the Exit line after TP/SL and before Unrealized; a live block with no exit renders no Exit line; a live block with TP + exit renders both, TP with its distance and Exit plain; a live block with a line exit renders the line-exit wording; waiting, skip, and error blocks are unchanged.
2. **CLI mocked runs:** a live BTC-style block (no TP, no SL, exit 30m close below 60400) reads `Entry`, `Current`, `Exit: 30m close below 60400`, `Unrealized`, in that order. Determinism: two identical runs give identical reports.
3. **Live dry-run (current shapes):** the three live exit-test blocks (BTC, ETH, ADA) each carry their Exit line; the XRP waiting block is unchanged (it already had its Exit line); no errors, no setup files modified. Use `--out-dir` for the dry-run.

## Files

- `~/workspace/goals/trading-setup-monitoring-and-paper-trading/bin/monitor.py` (render_block, live branch only)
- `~/workspace/custom-skills/local-trading/SKILL.md` (§4 live-block description)
- `~/workspace/goals/trading-setup-monitoring-and-paper-trading/files/trading-skill-reference.md` (verification-log row)
