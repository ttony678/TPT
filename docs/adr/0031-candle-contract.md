# ADR-0031: Candle contract: checker bars named by role, fresh now_price, monotonic watermarks
Date: 2026-12-22 · Status: accepted

## Context
Checker output conflated candle roles, and Dec 22, 2026 produced two
wrong-candle bugs from it. The health probe read `closed_bar_utc`
(the EVALUATED bar, the creation bar when it triggered first) as the
newest closed bar and blinded a fresh ETH 4h feed (newest read
00:00 UTC, 257 min old, though synthesis had the 04:00 bar). The
candidate walk judged past-target on a prior/creation close
(1508.42) and archived an ETH long whose trigger close was 1453.01
against a 1480.45 target, current 1453.35. The same conflation sat
in three more places: the placement guard fell back to the
evaluated close when `now_price` was unread, exit `exit_bar_utc`
meant the hit bar for a price exit but the newest bar for a line
exit, and watermark setters overwrote unconditionally, so a stale
or misroled output could move a watermark backward and re-walk or
re-fire evaluated bars. Bitunix bar parsing trusted the endpoint's
closed-only newest-first claim: an ascending, duplicated, forming,
or off-grid series would be silently wrong (line math counts bars;
`bars[0]` is the newest identity).

## Decision
Checker output names every bar by role (both checkers, shared
helpers in `lib/checker_common.py`):

```
evaluated_bar       {timeframe, open_utc, close}  # verdict's bar
newest_closed_bar   {timeframe, open_utc, close}  # health/watermark
recent_closed_bars  [bar_ref, ...]  # newest 3, oldest first, closed only
exit_newest_bar     {timeframe, open_utc, close}  # exit watermark
exit_hit_bar        bar_ref | null  # first missed bar that hit
now_price           float | null
now_price_asof      ISO-8601 UTC | null  # null exactly when price null
```

Legacy fields are derived from the roles and keep their historical
shapes (`closed_bar_utc`/`close` = evaluated, `bar` = newest
identity, `bars`, `exit_bar_utc`/`exit_close`); consumers read
roles, never list positions. Health reads `newest_closed_bar` only
and never substitutes the evaluated bar.

The placement guard requires a fresh `now_price`: present, positive
finite, `now_price_asof` within 300s of the guard (either direction).
Missing/stale/future refuses loudly (NEEDS AGENT); the evaluated
close is never a fallback, and a fresh checker re-read with no
usable price refuses instead of falling back to the cached output.
Limit placements still measure the limit price, unchanged.

Watermarks are monotonic in every setter (trigger advance, exit
advance/seed, explicit stamp, edit seeding): stored =
max(existing, stamp). An unparseable existing stamp refuses loudly
instead of being overwritten.

Crypto bars are normalized deterministically at parse and at
`fetch_bars` (`instrument.normalize_crypto_bars`, spot and perp):
forming bars dropped, series sorted newest-first, identical
duplicates deduped, conflicting duplicates and off-grid opens
refused, non-finite/non-positive OHLC refused. This mirrors the CME
pattern (closed-filter forming, refuse duplicate/out-of-order
silently-wrong series) adapted to an endpoint whose order is a
claim, not a contract: order normalizes, identity conflicts refuse.
Gaps still refuse in the checker's contiguity check, where line
math counts consecutive bars.

## Alternatives discarded
- Rename legacy fields in place: breaks every consumer and the
  parity goldens for no gain; additive roles with derived legacy
  fields keep the old output byte-identical.
- Guard fallback to the newest closed close when now_price is
  unread: still a past candle judging a current-price rule; the
  Dec 22 class exactly. Refusing is loud and retries next run.
- Refuse ascending crypto payloads like CME: the CME gateway
  contract is oldest-first, so out-of-order means corruption;
  Bitunix order is undocumented enough that sorting is the safer
  deterministic read, while conflicting duplicates still refuse.

## Tradeoffs accepted
- A market entry whose now_price read fails now refuses placement
  that run (NEEDS AGENT) instead of placing on the evaluated close.
  Close-based trigger/exit evaluation is unaffected; the next run
  retries with a fresh read.
- Checker output grows by the role fields; report goldens are
  untouched (the report never renders checker JSON).

## Consequences
- `execution/tests/test_candle_contract.py` pins the roles, the
  guard refusals, watermark monotonicity, and bar validation; the
  parity golden strips the additive contract keys and still pins
  legacy output byte-identical.
- An incident entry (`candle-role-conflation`) reverts the guard
  fallback so the eval proves the tests catch the bug class.
