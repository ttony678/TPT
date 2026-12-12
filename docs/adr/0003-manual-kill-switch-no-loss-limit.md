# ADR-0003: Manual kill switch, no daily loss limit, accepted blind risk
Date: 2026-11-24 · Status: accepted · Backfilled 2026-12-12.

## Context
A trading system that places real orders needs a stop-everything mechanism and a stance on loss limits. The strategy is still being built out, position sizes are small, and a close-based exit cannot fire while its timeframe's bar feed is blind.

## Decision
No daily loss limit and no automatic kill switch. The kill switch is manual only, triggered by the user's words in chat (close all / close one venue), closing positions at market; there is no loss-based trigger for it. Blind timeframe plus no exchange-side stop means uncapped downside on that position, explicitly accepted (2026-11-25) while the strategy is built out, to be revisited with kill-switch execution. The close-all execution path is not yet built; the documented semantics are the spec the build follows.

## Alternatives discarded
- Automatic loss-based kill switch: a threshold chosen before the strategy's loss distribution is known would either never fire or fire on normal variance.
- Daily loss limit halting new entries: same problem, plus it interacts with setups already authorized in files.
- Refusing no-stop setups: a setup with no TP or no stop is normal trading in this system, not an edge case to ban.

## Tradeoffs accepted
- A blind, stop-less position can lose without bound until the feed returns or the user intervenes.
- The kill switch depends on the user being reachable and on an execution path that does not exist yet.

## Consequences
- Blindness is loud: reported every run it persists, with duration, so the accepted risk is never silent.
- Position cap (10 per venue) is the one hard exposure bound in the entry flow.
- Revisit trigger is explicit: building kill-switch execution reopens the loss-limit question.
