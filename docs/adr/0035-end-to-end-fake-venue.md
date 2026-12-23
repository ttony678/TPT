# ADR-0035: Whole-trade tests on a fake venue, and the four faults they found
Date: 2026-12-22 · Status: accepted

## Context
Most tests replaced a layer in the middle: a fake Broker, a canned
checker answer, a venue mock that skips the signer. Each layer was
right about itself and wrong about its neighbor. An audit that ran whole
trades found four faults, none of them seen live:

- **F1.** An entry's reply is lost and the venue's reads lag. The next
  run is told code 20007, "Order not found, please try it later", read
  it as "no such order", and sent a second one.
- **F2.** A market entry fills only in part. The setup went `in_trade`
  with no `position_id`, and its exit never closed anything.
- **F3.** A position is not visible right after entry and closes before
  the next run. The setup stayed `in_trade` for good.
- **F4.** The checker exits 1 on an anchor refusal, so the refusal read
  as a crash and "Pairing refused" could never appear. The tests mocked
  the answer without the exit code.

Building the tests turned up two more:

- The signer prints the venue's error body and exits 1 on an HTTP error.
  The transport kept only stderr, so a clear rejection looked like an
  unknown outcome. Bitunix documents HTTP 200 for every error code,
  so this needs a gateway in the way.
- The anchor check called an unreachable feed a refusal. That was
  harmless while F4 hid it. With F4 fixed, an outage would use the
  trigger up.

## Decision
```
tests: fake only the edges
  subprocess.run, HTTP, clock, sleep  -> _tradeworld.py
  signer, transport, Broker, checker, Placement, Position,
  report, CLIs, files                 -> the real ones
  every order: could it hold more than the setup size? -> test fails

order_by_client_id(id):
  code 20007           -> OrderUnknownError: keep intent, place nothing,
                          NEEDS AGENT
    recorded order still rests -> the replacement was never sent; go on
  404 / other explicit not-found -> absent (unchanged)

in trade, no position_id, no position of the full size:
  filled = what our own entry order filled
  open position with side + filled       -> ours; record filled_qty
  one closed position with side + filled, opened within 10s of the fill
                                         -> ours; normal close reconcile
  filled nothing / no match / several    -> NEEDS AGENT, try next run

anchor check:
  exit 1 + "anchor_refused" -> refusal: report it, trigger used
  feed unreachable          -> error: trigger kept, retried

signer exits 1:
  body has a venue code     -> definitive rejection, code kept
  code 400-599 or no code   -> unknown outcome, intent kept
  "not found" in the words of ssh or a gateway
                            -> never read as an absent order
```

## Alternatives considered
- Treat 20007 as absent after some minutes: no lag bound is documented,
  and a wrong guess doubles a real position.
- Match a missed position by side and size alone: it could claim a trade
  the user made by hand.
- Change the signer to exit 0 on a venue error: the deployed copy is
  separate from this repo, so the fix sits on the reading side.
- Record and replay real venue traffic: needs live orders for each
  failure, and cannot produce a lost reply on demand.

## Tradeoffs accepted
- **An order that truly never arrived now waits for a human.** If the
  venue answers 20007 for it, the setup is flagged on every run, and is
  neither placed nor expired. A dropped SSH connection during a
  placement can cause this. No CLI clears the intent yet.
- A limit that filled slowly in pieces and closed unseen may not match
  within 10 seconds of its last fill. It stays NEEDS AGENT.
- One more order read on an entry whose full-size position is not found.
- The fake is only as true as what we know. `_tradeworld.py` marks each
  behavior live-verified, documented, or assumed. Read lag and a partly
  filled market order are assumed.

## Consequences
- `execution/tests/test_e2e_*.py` hold the scenarios. A new order, exit,
  or checker path adds one there. When the live venue contradicts the
  fake, the fake changes first.
- Not changed: when the feed fails while a position is open, the report
  leaves the position out and only the handoff carries the error. The
  report format is frozen, so that is the owner's decision.
- The manual close CLI still refuses a short-filled position
  (`filled_qty` differs from `size`).
