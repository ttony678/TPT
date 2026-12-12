# ADR-0013: Same-direction adds locked out until a tranche design exists
Date: 2026-12-11 · Status: accepted · Backfilled 2026-12-12.

## Context
A second same-direction setup on a symbol the user already holds (averaging down or adding on) was partially guarded: an identical size was refused as a duplicate, but a different size passed, merged into the single hedge-mode position on the venue, and left two setup files claiming one exchange position with conflicting TP/exit ownership and wrong P&L attribution. Order detail carries no position id to attribute fills by.

## Decision
Same-direction adds are explicitly not supported yet and are refused until designed: one live setup per venue, symbol, and direction, regardless of size, enforced in the entry guards, in limit replacement, and at creation-time placement. The refusal renders as a SKIP with its reason and the setup can place once the claimant resolves. The opposite direction on the same symbol is a separate hedge-mode position and places normally. A setup never claims against itself, so re-placing its own limit and moving its own line limit are unaffected.

## Alternatives discarded
- Letting different-size adds through: silent position merging with conflicting exits and unattributable P&L.
- Multiple setups sharing one position with per-setup TP/exit and partial closes by quantity share: much more machinery in exactly the attribution areas that are already fragile.
- Close and re-enter bigger as the sanctioned path: pays fees and spread twice, loses the original entry, and does not support averaging down.

## Tradeoffs accepted
- A legitimate trading action (scaling in) is unavailable until designed; the user must close and re-enter or wait.
- The lockout is a refusal, not a queue: the second setup waits as SKIP until the first resolves.

## Consequences
- The likely design is one setup with entry tranches: one TP/exit owner, blended entry, one journal trade with entry lines. Open product questions (same thesis scaled up versus separate trade, manual versus pre-armed adds, scale-out) are recorded in Known limitations as no scale-in yet.
- Duplicate protection no longer depends on size matching.
