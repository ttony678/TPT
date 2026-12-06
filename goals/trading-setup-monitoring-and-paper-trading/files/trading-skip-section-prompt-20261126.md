# SKIP report section + report spacing (Nov 26)

Context: the scripted monitor (`bin/monitor.py`, goal
`trading-setup-monitoring-and-paper-trading`) renders Format 1 reports
per skill §4. The user asked for two format changes after the 01:01 Nov 26
run, which rendered the health line, state lines, and event lines as
one dense block and reported the LTC past-target as a raw log line
("ltc-long-tp43.60-20261125 past target at placement guard (now 43.61,
target 43.6)").

Note: the position cap was raised from 5 to 10 per venue separately by
the Trader agent (constant + skill already updated). Do not touch the
cap. The SKIP design below must account for cap skips rendering as SKIP
items.

## 1. New SKIP section

Add a fourth state line, ordered after WAIT: EXIT, LIVE, WAIT, SKIP.

A SKIP item is a setup that met its trigger this run but was NOT
entered because a guard failed. The guards that produce a SKIP:
- past-target (placement guard: price already past the target),
- position-cap hit (venue at cap),
- entry failure after retries are exhausted (if the setup is terminal
  trigger_failed for that reason; do not change the retry semantics).

Do NOT change any guard's decision logic or any setup status. A
past-target setup is still terminal `closed_past_target`; a cap-skipped
setup still stays `watching`. SKIP is a report-time category only: the
monitor collects the setups skipped this run and renders them.

State line format (same style as the other state lines, bold label,
lowercase direction):
`**SKIP:** LTCUSDT long`

Detail block (in the same order as the state lines: exits, live,
waiting, then skip blocks). The block for a skipped setup:
```
**LTCUSDT long — Bitunix**
Trigger: 30m close above 43.45
Target: 43.60
Current: 43.67
Reason: TP exceeded
```
Fields:
- Trigger: the setup's trigger wording (same as the waiting block's
  Trigger line for a price entry; for a line trigger, the trigger line
  wording, e.g. `1h close above the line` or the line description the
  waiting block would use).
- Target: the setup's target, formatted as a number (same as the
  waiting block's TP line value, without the signed distance).
- Current: the live price at the time of the skip (the placement-guard
  price the monitor already reads), formatted as a number.
- Reason: a short label. `TP exceeded` for past-target. For a cap skip,
  `At cap (N/10)`. For an entry failure, the failure reason in short
  form (e.g. `Entry failed: <short reason>`). Keep the label short;
  the fuller guard text stays in the run log.

Omit the block's TP signed-distance, Exit, and Status lines (a skip
block is not a waiting block; it has Trigger/Target/Current/Reason
only). Omit Target if the setup has no target (should not happen for a
past-target skip, but be defensive). Omit Current if no live price was
read.

The raw event line for a past-target skip ("<id> past target at
placement guard (now X, target Y)") must NO LONGER appear in the
report. The SKIP section replaces it. Other event lines (entries,
closes, failures, expiry, blind classes, pairing refusals) are
unchanged, except for the spacing in §2.

For a cap skip, the setup stays `watching`, so it will render SKIP on
each run it is skipped until a slot frees. That is intended.

## 2. Report spacing

The health line, state lines, event lines, and detail blocks currently
run together with no blank lines between sections. Add a blank line:
- after the health line (before the state lines),
- after the state lines (before the event lines),
- after the event lines (before the detail blocks; this blank line
  already exists, keep it).

So a report with all sections reads:
```
IBKR DOWN since 1:01 AM · Bitunix ok

**LIVE:** ETHUSDT long
**WAIT:** BTC short @60400
**SKIP:** LTCUSDT long

IBKR down: gateway error: not authenticated

**ETHUSDT long — Bitunix**
...
```

When a section is empty it is omitted entirely (no blank line left
behind). The health line is omitted when both venues are ok, as
before.

## Skill §4 update

Update skill §4 (Format 1) to document the SKIP state line, its
position after WAIT, the skip block fields (Trigger/Target/Current/
Reason), which guards produce a SKIP, and the blank-line spacing
between sections. No rule changes beyond the report format.

## Verification

- Dry-run exit 0; the 10 existing dry-run scenarios still pass;
  determinism check passes.
- Add a mocked scenario: a price-entry setup whose trigger fires but
  the placement guard finds the price past the target → the report
  shows `**SKIP:** <ticker> <direction>` after the WAIT line, a skip
  block with Trigger/Target/Current/Reason (`TP exceeded`), and no raw
  past-target event line. The setup file ends `closed_past_target`.
- Add a mocked scenario: a trigger that fires while the venue is at
  its cap (10) → the report shows a SKIP item with Reason `At cap
  (10/10)` and the setup stays `watching`.
- Verify the spacing: a report with a health line, state lines, an
  event line, and detail blocks has a blank line between each section.
- No live orders, no live setup files modified.
