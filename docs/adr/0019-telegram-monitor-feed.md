# ADR-0019: Monitor report feed goes to Telegram through the outbox
Date: 2026-12-13 · Status: accepted

## Context
The 30-minute monitor report and the 20:01 heartbeat were relayed by the cron agent into a dedicated chat. The owner uses the assistant for everything else and does not want routine trade output mixed into it; Telegram, already live for entry/exit/digest publishing, is the place he watches trade updates. The report format is frozen, and the trading core must not depend on publishing (ADR-0006, ADR-0010).

## Decision
`outbox/feed.py` runs right after each monitor run, reads the handoff, and publishes the report body verbatim as a telegram-only outbox message (`monitor_report`, plus `heartbeat` as its own message), delivered immediately through the worker's claim-before-send path. The silence and heartbeat rules are the runbook's, enforced in the feed: a silent run publishes nothing, a paused health-line-only report is silence, errors and venue faults always speak. Dedup is by run time under the existing UNIQUE constraint; a missing, stale, malformed, or dry-run handoff, or missing Telegram credentials, fails loudly and queues nothing. Discord never receives monitor reports. Escalations still surface in chat in addition to Telegram. The journal Message log excludes feed rows. `monitor.py` is unchanged.

## Alternatives discarded
- Agent relays the report to Telegram from chat: dedup and delivery state would live in conversation memory, and every routine run stays an LLM task.
- Publish inline in the monitor: couples order execution to message delivery (ADR-0006).
- Enqueue only and wait for the 5-minute worker: workable, but immediate delivery keeps the report in step with the run and surfaces send failures while the run is current; claim-before-send already makes it race-safe.
- Reformat the report for Telegram (strip markdown bold): a frozen-format change, which needs the owner's word with options presented. The body goes verbatim; bold markers show literally in plain text.

## Tradeoffs accepted
- A skipped (lock-held) run writes no handoff file, so the feed cannot publish it; its error surfaces only through the chat escalation.
- Delivery is at-least-once, as everywhere in the outbox: a crash after the POST lands can duplicate one report.
- The outbox database grows by up to 48 small rows a day; the journal log filters them out.

## Consequences
- Routine monitor output no longer appears in any chat; the monitor chat is escalation-only.
- The monitor job body gains one deterministic step (source credentials, run the feed) and keeps the runbook as its instruction set (ADR-0014).
