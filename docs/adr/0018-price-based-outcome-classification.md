# ADR-0018: Outcome classification and percent tag are price-based
Date: 2026-12-13 · Status: accepted.

## Context
Closed trades carry a W/L/S outcome. Originally the letter came
from net realized P&L, with two different scratch bands: the
monitor called only exactly 0.00 scratch, the journal and
published messages used absolute P&L at or below $1.00. On
2026-12-13 the tag gained a percentage move, which exposed the
mismatch: letter and percent answered different questions, so a
trade whose price moved favorably but whose fees ate the gain
rendered `(L +1.4%)`. The user's call: entry vs exit decides the
outcome regardless of fees; fees are separate.

## Decision
Outcome classification and the percent tag are both price-based,
from the direction-adjusted price move entry to exit (a short
exiting lower is positive):

- Percent is the raw price move, two significant digits, sign
  always shown, exact zero unsigned `0.0%`. Never the leveraged
  or margin return.
- Tag format is `(W +1.2%)`, picked by the user on 2026-12-13
  from three placement options.
- W above +0.10%, L below -0.10%, S within the inclusive ±0.10%
  band. The band was picked over exact-zero-only scratch and a
  ±0.50% band.
- Fees, funding, and net realized P&L are separate fields. They
  never decide the letter.
- Missing or invalid entry/close prices render no tag and no
  outcome word. There is no net-based fallback.
- One definition everywhere: monitor `**EXIT:**` line and closed
  block, journal headlines, cards, and Stats, and published
  closes. Stats win rate is price-based; P&L totals and averages
  stay net realized.
- Historical stored message bodies are not reformatted; new
  exits carry the new tag.

## Alternatives discarded
- Net-based classification: produces the fees-flip `(L +1.4%)`,
  price up and letter loss, which reads as a bug and conflates
  trade quality with fee drag.
- Journal $1 scratch band and monitor exact-zero band: two
  definitions of scratch for one outcome, and both net-based.
- Exact-zero-only scratch: any nonzero move a win or loss,
  however tiny; rejected in favor of the ±0.10% band.
- Leveraged or margin return percent: mixes sizing into a price
  signal; the percent says how far price moved, nothing else.

## Tradeoffs accepted
- A small favorable move that nets negative after fees is a W.
  That is the decision working, not an error to fix back.
- Letter and percent can disagree in sign inside the scratch
  band: `(S +0.056%)` and `(S -0.056%)` are expected.
- Win rate no longer tracks money. Net fields can be added
  separately later if wanted; they do not redefine W/L/S.

## Consequences
- `(L +x%)` and `(W -x%)` are impossible outside the scratch
  band; tests pin this on both sides of the layering boundary
  (trading core and journal/outbox carry identical definitions
  and vector tables).
- The ±0.10% boundary is exact (Decimal arithmetic), so a move
  of exactly +0.10% is scratch, never float noise past the band.
- Anyone tempted to "fix" a W with negative net back to net
  classification supersedes this record first.
