---
id: trading-decorate-reminder
title: Trade decoration reminder
enabled: true
owner: goal:trading-setup-monitoring-and-paper-trading
mode: task
schedule:
  kind: daily
  timezone: America/Los_Angeles
  time: 21:14:46
delivery:
  - chat_id: 5238b4ce-e5ba-480f-8999-9b2a759476fc
metadata:
  tags: [cron:timing-window:3600s]
  originating_chat_context_json: '{"chat_id":"5238b4ce-e5ba-480f-8999-9b2a759476fc","origin_provider":"main","chat_kind":"direct","event_kind":"message","require_mention":false,"device_id":"648b324d-c278-4929-9047-5e0e92379b71"}'
  presentation_locale: en-US
---
Nightly trade-decoration reminder for the user's trading system. Delivers to the Trade Assistant chat ONLY (chat_id 5238b4ce-e5ba-480f-8999-9b2a759476fc). Never message the main chat, never message the Trade Monitor chat.

Each night, check two things:
1. Active setups: read ~/workspace/custom-connectors/custom.bitunix/setups/*.json and ~/workspace/custom-connectors/custom.ibkr/setups/*.json (top level only, never setups/completed/). Any setup in watching, trigger_retry, or in_trade status with no `category` field (or an empty one) needs its intent picked: thesis (the user believes the direction; exit is structural invalidation) or reps (testing the system; tight close-based exit).
2. Recently closed trades: read setups/completed/*.json in both venue dirs. Any setup whose closed_at is within the last 24 hours and that has no `review` object needs review tags: direction right or wrong, and exit too tight, right, or too wide.

If there is nothing in either list, stay silent: emit nothing, no message.
If there is anything to decorate, return the reminder as your final result so it is delivered to the Trade Assistant chat. Do NOT send it yourself with chat.send_message to any chat. List each trade (ticker, direction, entry, close, realized) and what it needs: for active setups, thesis or reps; for closed trades, direction right/wrong and exit too tight/right/too wide. Keep it short. Do not write the tags into the files yourself; the user answers in chat and the Trader agent records them.

Log the check to ~/memory/YYYY-MM-DD.md (one line: date, what was found, whether a reminder was sent).
