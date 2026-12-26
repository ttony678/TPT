# Product principles

What TPT is for, and what a change is judged against before
design or code. Experience intent and map:
[DESIGN.md](DESIGN.md). Threat model:
[SECURITY.md](SECURITY.md). Why a specific choice was made:
the [ADRs](adr/README.md).

## The problem

A person who wants to trade but cannot participate during
market hours. They can think clearly about a trade in the
evening, on a weekend, between other obligations. They
cannot watch a chart at the moment a level breaks, and
they should not have to.

TPT is set-and-forget trading with the ability to update as
conditions change. The owner states a trade idea once, with
its trigger and expiry, and a target or stop when it has
one. Deterministic code watches every candle close and
executes exactly that idea, or reports honestly why it
did not. Today entries evaluate
only the newest closed bar and do not catch up on closes
missed while the monitor could not see; catch-up or
missed-trigger reporting is tracked follow-up work toward
that promise. When conditions change,
the owner edits the idea; the system never improvises a new
one.

The chart is where the idea is stated and revised, not just
where it is analyzed: chart-based creation and editing of
setups, with visualization overlays for waiting setups and
active positions drawn in context, so the owner sees the
trade they authorized against the price action that will
judge it. Stating a setup in words and stating it on the
chart are the same act, producing the same setup file.
Today the chart saves a chart-local copy or a spec for the
assistant, and only the assistant CLIs create or edit setup
files; direct chart creation and editing is tracked
follow-up work toward this vision, not a current claim.

Future vision, not current: when the chart is connected to
the trading engine, it also gets a place to view existing
positions and close them, maybe manage them entirely, so
the surface that stated the trade can also end it. Until
that connection is designed and built, positions are
managed through the existing CLIs, and the hosted chart
stays fenced with no trading linkage (exclusions below).

Crypto first, for convenience: markets that never close,
small sizes, fast iteration. US equities are always the end
state. Every design choice is judged against whether it
survives that move, even when the first implementation is
crypto-only.

## Philosophy

1. **Correctness first.** Speed and convenience layer on
   after behavior is right. A missed entry is recoverable; a
   wrong or duplicated order, or a silently changed term,
   is not.
2. **The setup is first-class.** One setup file is one trade
   idea and its pre-authorization
   ([ADR-0001](adr/0001-setup-file-is-the-contract.md)).
   Every trade is unique; no setup is deleted. No
   take-profit and no stop is normal, never "fixed" with
   defaults.
3. **Timeframes are first-class and instrument-specific.**
   A timeframe is not a duration; it is a grid with its own
   day boundary. Crypto days, futures settlement closes
   (CME daily settlement is not midnight), and equity
   regular trading hours are different clocks. The system
   aims for one setup language and as similar an interface
   as possible across instruments, venue-agnostic where it
   can be and explicit where venues genuinely differ. A
   grid is never silently approximated by another
   instrument's grid.
4. **Candle closes decide.** Close-based triggers and exits
   evaluate closed bars only; resting venue orders fill on
   touch by design. The live candle never decides. Log
   scale always
   ([ADR-0004](adr/0004-log-scale-exact-ohlc-anchors.md)).
5. **Deterministic execution, fuzzy conversation.** Words
   to setup is assistant work; triggers, orders, and
   reconciliation are deterministic code, no LLM decides a
   trade
   ([ADR-0002](adr/0002-deterministic-polling-monitor.md)).
   An unattended LLM agent launches the monitor on its
   schedule; that dependence is named in
   [SECURITY.md](SECURITY.md).
6. **The owner has the final call.** Argue against a likely
   mistake plainly, before acting, then execute the owner's
   decision without relitigating it.
7. **No silent substitution.** Never swap a stated order
   type, level, timeframe, or term for a nearby equivalent.
   The one sanctioned adjustment is tick rounding a stated
   plain limit, TP, or SL by at most one venue tick, never
   worse, always reported
   ([ADR-0023](adr/0023-stated-price-tick-rounding.md)).
8. **Loud failure over quiet guessing.** Blind feeds, stale
   data, ambiguous venue state, and invalid setups surface
   as named errors. Never invent a price, side, or fill.
9. **Silence is a feature.** Interrupt the owner only for
   decisions, errors, and results; routine monitor reports
   go to their channel, not the owner. The report format is
   frozen; it changes only on the owner's word, with any
   proposed change presented as at least three options.
10. **Analysis earns trust with evidence.** A chart read
    shows its computed work anchored to source candles, so
    the owner can judge it like a trade.
11. **Small, owned, reversible.** Less code, one owner per
    concern, changes that can be rolled back. Bulletproof
    for its owner first; clean enough to mirror for a
    friend later, which disciplines the design without
    driving features.

## Exclusions and non-goals

Explicitly out of scope or accepted for now, owner-set
Dec 25, 2026; revisit only on the owner's word:

- Journal privacy is not a product promise. The public
  journal exposes size, P&L, stops, targets, images,
  pending setups' triggers and levels, leverage, notes and reviews, and test trades by direct route, and verbatim monitor detail by
  message ID; tightening that
  is deferred, not forgotten ([SECURITY.md](SECURITY.md)).
- No automatic halt and no loss limit. The manual close-all
  kill switch is built (Dec 25, 2026, ADR-0043): dry-run
  listing by default, exact confirmation phrase to execute,
  Bitunix only in v1. The incident procedure is
  [INCIDENT.md](INCIDENT.md).
- Not a signal service: published messages report entries,
  exits, and waiting setups; they never recommend a trade.
- Not multi-user execution: one deployment, one person, own
  machine and credentials. Sharing the chart never shares
  trading.
- No same-direction adds
  ([ADR-0013](adr/0013-same-direction-adds-locked-out.md)),
  and no equities or options until each is designed and
  built
  ([ADR-0007](adr/0007-instrument-broker-entry-abstractions.md));
  unbuilt classes refuse loudly.
  Equities remain the end state, not a current claim.

A proposal that conflicts with a principle changes to fit,
or names the conflict and asks the owner. Principles change
only on the owner's word, in the same change that acts on
them.
