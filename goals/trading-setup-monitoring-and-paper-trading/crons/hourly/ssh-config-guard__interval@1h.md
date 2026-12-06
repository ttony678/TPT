---
id: ssh-config-guard
title: SSH config guard
enabled: true
owner: goal:trading-setup-monitoring-and-paper-trading
mode: task
schedule:
  kind: interval
  timezone: America/Los_Angeles
  at: 2026-11-25T12:19:52
  every: 1h
delivery:
  - chat_id: 81308356-69b4-4b1f-83b1-5dda5dd747ee
metadata:
  tags: [cron:automatic-interval-anchor]
  originating_chat_context_json: '{"chat_id":"81308356-69b4-4b1f-83b1-5dda5dd747ee","origin_provider":"main","chat_kind":"direct","event_kind":"message","require_mention":false,"device_id":"74e39907-ec02-42b8-bff7-512ef15a6bf2"}'
  presentation_locale: en-US
---
SSH config guard for the trading monitor. The Muse VM runs as root, so `ssh hobby-vm` reads /root/.ssh/config, which VM replacements wipe (three times on Nov 25, 2026). The persistent copy is ~/.ssh/config. Every hour, check that /root/.ssh/config exists and matches ~/.ssh/config; if it is missing or different, restore it with `cp ~/.ssh/config /root/.ssh/config`. Stay silent when nothing needed restoring. If the restore fails, report the error. Do not change the SSH proxy or the host config. This guard exists because the IBKR side of the trading monitor depends on SSH to hobby-vm working.
