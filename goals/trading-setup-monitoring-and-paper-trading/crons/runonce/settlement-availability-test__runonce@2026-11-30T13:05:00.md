---
id: settlement-availability-test
title: Settlement availability test (MES daily bar)
enabled: true
owner: goal:trading-setup-monitoring-and-paper-trading
mode: task
schedule:
  kind: runonce
  timezone: America/Los_Angeles
  at: 2026-11-30T13:05:00
delivery:
  - chat_id: 5238b4ce-e5ba-480f-8999-9b2a759476fc
metadata:
  tags: [cron:exact-time]
  originating_chat_context_json: '{"chat_id":"5238b4ce-e5ba-480f-8999-9b2a759476fc","origin_provider":"main","chat_kind":"direct","event_kind":"message","require_mention":false,"device_id":"648b324d-c278-4929-9047-5e0e92379b71"}'
  presentation_locale: en-US
---
One-time test: does the IBKR gateway expose the MES daily settlement in the forming daily bar at settlement time?

Context: futures daily bars close on the settlement, not the session close. MES settles 4:00 PM ET (session runs to 5:00 PM ET). The settlement exception (skill §4 step 3) lets a 1d futures trigger enter/exit while the market is open, but only if the gateway exposes the settlement in the forming daily bar at settlement time. This test decides that.

Run at ~4:05 PM ET (1:05 PM PT), just after the MES settlement:
1. Fetch the MES Dec26 daily bars from the gateway over SSH to hobby-vm: `curl -sk 'https://localhost:5000/v1/portal/iserver/marketdata/history?conid=815824257&period=5d&bar=1d&outsideRth=true'`. Resolve the front-month conid via secdef first if 815824257 is stale (the contract may have rolled). Identify the forming daily bar (the last row, opened Sunday 6:00 PM ET). Record its close.
2. Fetch the MES 1h bars (same endpoint, `bar=1h&period=5d`). Record the close of the 1h bar ending at 4:00 PM ET (opening 3:00 PM ET / 20:00 UTC) and the current price (the forming 1h bar's close).
3. Decide: if the forming daily bar's close is at/near the 4:00 PM ET 1h close (within a point or two, the settlement VWAP vs the last trade) AND it differs from the current price (the 4:00-5:00 PM ET bar, still trading), the gateway exposes the settlement in the forming bar and the exception works. If the forming daily bar's close tracks the current price, it does not, and 1d futures triggers stay manual-entry.
4. Report the finding to the Trader chat with the three numbers (forming daily close, 4:00 PM ET 1h close, current price) and the verdict. Also append the result to ~/workspace/goals/trading-setup-monitoring-and-paper-trading/files/trading-1d-decoupling-understanding-20261125.md under the settlement exception section, and to ~/memory/2026-11-30.md.

Read-only test. No orders, no setup file changes. If the gateway session has expired (empty body / 401), report that the test could not run and the user needs to re-auth from his desktop; do not retry auth.
