# Product principles

What TPT is for, and the principles a change is judged against
before design or code. Design principles and the subsystem map
live in [DESIGN.md](DESIGN.md); the threat model lives in
[SECURITY.md](SECURITY.md); why a specific architectural choice
was made lives in the [ADRs](adr/README.md). This file is the
short layer an agent checks before proposing anything.

## What this is

A personal trading system for one owner: trade ideas stated in
chat become setup files, deterministic code executes them on
candle closes, and a read-only journal plus publishing layer
reports what happened. The chart is the owner's analysis surface
for forming those ideas. It is built to be bulletproof for its
owner first, and clean enough that it could be sold or mirrored
for a friend later; that possibility disciplines the design, it
does not drive features.

## Principles

1. **Correctness first.** Speed, resilience, and convenience are
   layered on after the behavior is right. A missed entry is
   recoverable; a wrong order, a duplicated order, or a silently
   changed trade term is not.
2. **The setup is first-class.** One setup file is one trade idea
   with its trigger, target, stop, exit, size, and max wait.
   Every trade is unique; no setup is deleted, finished setups
   archive. A setup with no take-profit and no stop is normal,
   not an edge case to be "fixed" with defaults.
3. **The owner has the final call.** The assistant argues against
   a likely mistake, plainly and before acting, then executes
   the owner's decision without relitigating it. Analysis is a
   supporter with a spine, not an autopilot and not a yes-man.
4. **No silent substitution.** Never swap the owner's stated
   order type, level, timeframe, or terms for a nearby
   equivalent. The only sanctioned adjustment is tick rounding
   of a stated price by at most one venue tick, never to a worse
   level, always reported as stated -> placed
   ([ADR-0023](adr/0023-stated-price-tick-rounding.md)).
5. **Deterministic execution, fuzzy conversation.** Turning
   words into a setup is assistant work; evaluating triggers,
   placing orders, and reconciling closes is deterministic code
   with no LLM in the loop
   ([ADR-0001](adr/0001-setup-file-is-the-contract.md),
   [ADR-0002](adr/0002-deterministic-polling-monitor.md)). If
   the assistant vanished, existing setups would still trade
   exactly as written.
6. **Candle closes decide.** Triggers and exits evaluate on
   closed bars, never on live prices, and log scale is always
   the chart and line-math scale
   ([ADR-0004](adr/0004-log-scale-exact-ohlc-anchors.md)).
   Intrabar excitement is not a signal this system trades.
7. **Loud failure over quiet guessing.** Blind feeds, stale
   data, ambiguous venue state, and invalid setups surface as
   errors with names and durations. The system stops, flags
   NEEDS AGENT, or labels data STALE; it never invents a price,
   a default side, or a plausible fill.
8. **Silence is a feature.** Routine output goes to the feed;
   the owner is interrupted only for decisions, errors, and
   results. The monitor report format is frozen and changes
   only on the owner's word, with options presented.
9. **Analysis must earn trust with evidence.** A chart read
   shows its computed work (relative strength, fair-value gaps,
   midpoints, candidate lines) anchored to source candles, so
   the owner can judge it like a trade, not take it on faith.
10. **Small, owned, reversible.** Prefer less code, one owner
    per concern, and changes that can be rolled back. Backlog
    work is planned as features with acceptance criteria before
    building; audits report findings and stop for the owner's
    pick.

## Non-goals

- Not a signal service: published messages report what
  happened, never recommend a trade.
- Not multi-user execution: each deployment belongs to one
  person, with their own machine and credentials. Sharing the
  chart with friends does not share trading.
- Not a scale-in system yet: same-direction adds are refused
  until designed ([ADR-0013](adr/0013-same-direction-adds-locked-out.md)).
- No daily loss limit and no automatic kill switch; risk
  controls the owner has not chosen are not smuggled in
  ([ADR-0003](adr/0003-manual-kill-switch-no-loss-limit.md)).
- No equities or options until their instrument, checker, and
  order flow are built; unbuilt classes refuse loudly.

## How to use this file

A proposal that conflicts with a principle above either changes
to fit, or names the conflict and asks the owner. Principles
change only on the owner's word; when one changes, this file is
updated in the same change, and any architectural decision it
invalidates gets a superseding ADR.
