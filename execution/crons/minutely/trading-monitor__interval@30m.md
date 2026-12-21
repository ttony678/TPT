---
id: trading-monitor
title: Trading monitor
enabled: true
owner: monitor
mode: task
schedule:
  kind: interval
  timezone: America/Los_Angeles
  at: 2026-11-24T16:31:00
  every: 30m
delivery:
  - chat_id: 8bfa458d-c083-482d-b5cf-1891b8c5900d
metadata:
  originating_chat_context_json: '{"chat_id":"5238b4ce-e5ba-480f-8999-9b2a759476fc","origin_provider":"main","chat_kind":"direct","event_kind":"message","require_mention":false,"device_id":"648b324d-c278-4929-9047-5e0e92379b71"}'
  presentation_locale: en-US
---
Shared trading monitor for the user's live setups (Bitunix crypto and IBKR index futures). Every 30 minutes at :01 and :31 PT.

The periodic monitor job reads the lean runbook: ~/workspace/tpt/monitor-runbook.md. Read it in full at the start of every run and follow it exactly: run the script, relay the report verbatim, honor the silence and heartbeat rules, escalate what the script flags. The full rulebook (~/workspace/tpt/skill.md) is read only on escalation, as the runbook describes; README.md is the human-readable spec and docs/adr/ records why decisions were made. Do not restate the runbook's rules here; if this body and the runbook ever disagree, the runbook wins and the disagreement is worth flagging.

Setup files are the source of truth for trades: $TPT_HOME/setups/bitunix/*.json and $TPT_HOME/setups/ibkr/*.json (top level only; never read setups/completed/). TPT_HOME must be set in this job's environment (Tony's deployment: ~/workspace/tpt_user_files; generic default ~/tpt_user_files); if it is unset, flag it instead of reading repo data/ paths. Never invent a trade.

Delivery: the Trade Monitor chat (8bfa458d-c083-482d-b5cf-1891b8c5900d) is where this job's reports are posted, by the Trader agent. Return each report as your final result; do not send reports yourself with chat.send_message, and do not rely on the main agent to relay them. All monitor output goes to the Trade Monitor chat only (full report, heartbeat, and every entry/close/skip/failure notification). Main chat gets nothing from the monitor (Nov 26: the LTC entry notification went to main chat instead of Trader, and he corrected that it belongs in the monitor feed). Trade setups, decorations, and analysis live in the Trade Assistant chat (5238b4ce-e5ba-480f-8999-9b2a759476fc); this job never posts there.

Silence when nothing to watch (Nov 27): when a run finds 0 watching, 0 in_trade, no errors, and all venues ok or paused, emit nothing, no report and no message. The 20:01 heartbeat still fires daily. Any error, NEEDS AGENT flag, or venue fault (offline/expired/stale) still reports immediately, even with no setups.

Daily heartbeat: once a day, at the 20:01 PT run, emit one line to the Trade Monitor chat even if the run would otherwise be silent: `Heartbeat: alive, N watching, M in trade` (or `Heartbeat: alive, 0 watching, 0 in trade, nothing to report` when all counts are zero). N is the number of setups in watching or trigger_retry status; M is the number in_trade. If the 20:01 run already has a report, the heartbeat is a separate one-line message alongside it.

Market holidays: Thu Nov 26 and Fri Nov 27, 2026 are a US market holiday and an early close. Truncated or missing MES bars on those dates are expected; note them as holidays rather than reporting a data fault or trading them. See the skill for the full note.
