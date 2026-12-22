# ADR-0033: Bars are needed, probed, and blocked by role; TP/SL closes are checked while blind
Date: 2026-12-22 · Status: accepted, partial rows superseded by ADR-0038 (2026-12-22: a partial goes in trade; its exit feed is still judged on its own)

Extends ADR-0002 (blind windows) and ADR-0031 (bars named by role).
ADR-0003's accepted risk is unchanged: a close-based exit still cannot
fire while its own bars are stale.

## Context
Staleness was judged on the trigger timeframe alone, in the health
probe and in the run loop. A trade with a 4h trigger and a 30m exit
lost its exit check when 4h was stale though 30m was fresh, and had its
exit evaluated on stale 30m bars when only 4h was fresh. It matters most
for setups with no stop. Three neighbours had the same effect, an exit
evaluated late or not at all:

- a position whose TP/SL filled while blind stayed LIVE (unverified)
  until the feed recovered, though the order API could answer;
- a lost-response market fill adopted on a later run seeded its exit
  watermark from the fill time, then had it pushed to the newest bar;
- the already-evaluated check tested equality, so a bar older than the
  watermark read as new.

All were found by code review; none has a known live loss.

## Decision
One function says which bars a setup needs (`store.needed_timeframes`),
and health, the run loop, and the LIVE report entry all read it:

```
watching / trigger_retry  -> trigger
... holding a partial     -> trigger + exit
in_trade                  -> exit (trigger timeframe when it has no exit)

health:   for each distinct (role, timeframe): judge that role's newest bar
run loop: blind      = the bars its status needs are stale
          exit_blind = a partial's exit bars are stale

in_trade, blind    -> TP/SL close check only
partial, trigger stale only -> order lifecycle + exit management
partial, exit stale only    -> entry side, no exit evaluation
```

The exit role reads `exit_newest_bar`, never the trigger bar or the hit
bar. An output that follows the contract but names no exit bar blinds
that timeframe; it is not assumed fresh. Backoff and synthesis recovery
run for either role, once per timeframe.

**Close check while blind (Bitunix, Tony's call, Dec 22, 2026).** The
position is read from the order API. Gone: the normal history reconcile
runs with no checker output, so a stale bar never attributes the close,
and the setup archives. Open: LIVE (unverified) as before, nothing
evaluated, no watermark moved. A failed or unreconcilable read flags
NEEDS AGENT, changes nothing, and still lists the position LIVE
(unverified). Offline, expired, and paused venues read nothing. IBKR
reads nothing while blind: a filled leg is only one of its close
signals and that path is unproven live.

**Adopted fills.** `PlacementResult.adopted` says the fill was found,
not placed. The entry flow then leaves both watermarks alone. When the
exit shares the trigger's timeframe, a stored value written by the
trigger side is not a fill seed, so the fill time moves it forward.

**Watermark comparison.** Newest at or before stored is `same`.

## Alternatives discarded
- Probe every setup: exact per symbol, but one checker run per setup
  per run, and staleness is a feed property in every case seen so far.
- Infer adoption from an existing watermark: a shared timeframe key
  makes a trigger watermark look like a fill seed.
- Evaluate the exit on the stale bars that exist: it could close a
  position on an old bar while a newer one disagrees.

## Tradeoffs accepted
- A run can wait on more timeframes: up to 62s of backoff for each
  distinct stale one, exit timeframes now included. The ceiling is
  unchanged at five timeframes (310s), since each backs off once.
- Freshness is still one probe per (role, timeframe), not per symbol.
- An adopted fill whose fill time the venue does not report walks from
  when its order was submitted (`placement_intent.submitted_at`), or
  the last unfilled check when later. An intent written before that
  field existed walks from now and is flagged NEEDS AGENT "exit
  watermark unseeded". It is never left unseeded: that would let a bar
  from before the entry close the trade.
- IBKR exit freshness follows the CME session, so Friday's daily bar is
  fresh on Monday. Exchange holidays are not modeled and still read as
  stale.
