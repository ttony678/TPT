# Product principles

What TPT is for, and what a change is judged against before
design or code. Map and invariants: [DESIGN.md](DESIGN.md).
Threat model: [SECURITY.md](SECURITY.md). Why a specific
choice was made: the [ADRs](adr/README.md).

A personal trading system for one owner: trade ideas stated in
chat become setup files, deterministic code executes them, and
a read-only journal reports what happened. The chart is the
owner's analysis surface. Bulletproof for its owner first;
clean enough to mirror for a friend later, which disciplines
the design without driving features.

## Principles

1. **Correctness first.** Speed and convenience layer on after
   behavior is right. A missed entry is recoverable; a wrong
   or duplicated order, or a silently changed term, is not.
2. **The setup is first-class.** One setup file is one trade
   idea and its pre-authorization. Every trade is unique; no
   setup is deleted. No take-profit and no stop is normal,
   never "fixed" with defaults.
3. **The owner has the final call.** Argue against a likely
   mistake plainly, before acting, then execute the owner's
   decision without relitigating it.
4. **No silent substitution.** Never swap a stated order
   type, level, timeframe, or term for a nearby equivalent.
   The one sanctioned adjustment is tick rounding a stated
   plain limit, TP, or SL by at most one venue tick, never
   worse, always reported
   ([ADR-0023](adr/0023-stated-price-tick-rounding.md)).
5. **Deterministic execution, fuzzy conversation.** Words to
   setup is assistant work; triggers, orders, and
   reconciliation are deterministic code, no LLM in the loop
   ([ADR-0001](adr/0001-setup-file-is-the-contract.md),
   [ADR-0002](adr/0002-deterministic-polling-monitor.md)).
6. **Candle closes decide.** Close-based triggers and exits
   evaluate closed bars only; resting venue orders fill on
   touch by design. Log scale always
   ([ADR-0004](adr/0004-log-scale-exact-ohlc-anchors.md)).
7. **Loud failure over quiet guessing.** Blind feeds, stale
   data, ambiguous venue state, and invalid setups surface
   as named errors. Never invent a price, side, or fill.
8. **Silence is a feature.** Interrupt the owner only for
   decisions, errors, and results; routine monitor reports
   go to their channel, not the owner. The report format is
   frozen; it changes only on the owner's word.
9. **Analysis earns trust with evidence.** A chart read shows
   its computed work anchored to source candles, so the
   owner can judge it like a trade.
10. **Small, owned, reversible.** Less code, one owner per
    concern, changes that can be rolled back.

## Exclusions and non-goals

Explicitly out of scope or accepted for now, owner-set
Dec 25, 2026; revisit only on the owner's word:

- Journal privacy is not a product promise. The public
  journal may expose size, P&L, stops, targets, images, and
  message-level detail; tightening that is deferred, not
  forgotten ([SECURITY.md](SECURITY.md)).
- No kill switch yet: no automatic halt and no manual
  close-all; single-setup close only. No incident-response
  procedure is written yet either.

- Not a signal service: published messages report entries,
  exits, and waiting setups; they never recommend a trade.
- Not multi-user execution: one deployment, one person, own
  machine and credentials. Sharing the chart never shares
  trading.
- No same-direction adds, equities, or options until each is
  designed and built; unbuilt classes refuse loudly
  ([ADR-0013](adr/0013-same-direction-adds-locked-out.md)).

A proposal that conflicts with a principle changes to fit, or
names the conflict and asks the owner. Principles change only
on the owner's word, in the same change that acts on them.
