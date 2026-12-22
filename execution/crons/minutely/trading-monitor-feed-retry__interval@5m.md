# trading-monitor-feed-retry — every 5 min

Feed-down retry (ADR-0036). Anchored at :01 PT, so invocations land
:01/:06/:11/:16/:21/:26/:31; the :01 and :31 invocations no-op
because the regular trading-monitor poll owns those minutes.

Follow monitor-runbook.md (repo root): run
`python3 execution/monitor.py --feed-retry-only` with `TPT_HOME` set.
When it exits skipped with no errors (no retry window pending), stay
silent and do not run the feed. When it ran the full monitor,
publish via `outbox/feed.py` and escalate exactly like a regular
trading-monitor run; errors and venue faults always speak. A
still-down feed repeats its ERROR block each retry; that is
intended, not a duplicate to suppress.
