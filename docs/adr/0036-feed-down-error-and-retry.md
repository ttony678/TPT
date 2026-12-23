# ADR-0036: Feed-down positions render in ERROR; retries every five minutes until the next poll
Date: 2026-12-22 · Status: accepted

Extends ADR-0002 (polling, blind windows) and ADR-0033 (exit coverage
by role). The report-format change is the owner's pick (Dec 22, 2026)
from the three options the test audit raised: LIVE (unverified), an
ERROR block, or leaving the position unlisted.

## Context
Two feed faults hid an open position two different ways. A stale exit
feed rendered it LIVE (unverified), easy to skim past. A checker feed
error (bars unreachable, signer fine) raised before any report entry
was collected, so the position vanished from the report entirely; only
the handoff error spoke. Either way the next look was the next
30-minute poll, though the Dec 22 bar-publish lag ran about 14
minutes: a feed that recovers at :10 waited until :31 to evaluate an
exit that had already closed.

## Decision
```
exposure (in_trade or partial held), exit feed stale
  -> ERROR block: terms + "Bar feed stale, exit not checked;
     retrying every 5m until the next poll"
exposure, checker feed error
  -> ERROR block: terms + "Feed down, exit not checked; ..."
waiting, needed feed stale
  -> omitted as before, health line loud, retry still scheduled
offline / expired venue
  -> LIVE (unverified) as before, no retry window
```

A run that finds a needed feed stale, or an open position's checker
feed down, writes `$TPT_HOME/state/feed-retry.json` under the run
lock: next retry in five minutes, deadline the next regular poll
(:01/:31 PT). A separate retry job invokes
`monitor.py --feed-retry-only` every five minutes; it runs the full
monitor only while a window is pending and due, and otherwise exits
skipped writing nothing. A retry never runs in a poll minute and
never extends past its deadline; a recovered feed clears the state.
Retry runs publish like regular runs, so a still-down feed repeats
its ERROR block every five minutes. That repetition is accepted:
loud and self-healing beats silent.

## Alternatives discarded
- LIVE (unverified) for blindness (the prior rendering): present but
  skimmable, and it said nothing about when the exit would be checked.
- The monitor process sleeping and re-running internally: the report
  would wait for the loop, and the run lock would be held throughout.
- Running the full monitor every five minutes unconditionally:
  off-cycle runs would evaluate and report constantly; the gate keeps
  the 30-minute cadence the close-based rules assume.

## Tradeoffs accepted
- The retry job's agent is invoked every five minutes even when idle;
  the script no-ops, but the invocation itself is not free.
- A checker error on a waiting setup schedules no retry: it may be a
  file or anchor fault, not a feed fault, and the next poll owns it.
  Blindness always schedules one, waiting setups included, because a
  stale feed is unambiguous.
- State lost or unreadable degrades to the old cadence: no retry
  until a later run re-detects the outage. Never a guessed run.
