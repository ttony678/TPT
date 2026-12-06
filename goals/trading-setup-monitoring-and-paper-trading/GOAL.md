# Trading setup monitoring and paper trading

Goal ID: goal_b5e12d357830
Goal slug: trading-setup-monitoring-and-paper-trading

## Description
The user's per-setup trading flow for /MES and other symbols treats each setup as first-class, with its own lines, trigger, target, max wait, size, and optional stop and exit criteria. It checks 4H closes against trendlines, places paper trades with a closing order at target, and runs a mandatory 30-minute progress dispatcher once in a trade.
