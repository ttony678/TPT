# Build prompt: WAIT includes price entries + IBKR skip flag

Two features for `~/workspace/goals/trading-setup-monitoring-and-paper-trading/bin/monitor.py`, settled with the user, Nov 25, 2026. Do not place any live orders and do not modify any live setup file during verification. Do not edit the skill (`~/workspace/custom-skills/local-trading/SKILL.md`) unless a wording change is required by the feature; if so, say so in your reply and make the minimal skill edit that matches the implemented behavior.

## Feature 1: Price entries waiting on a candle close go in WAIT

Currently the WAIT state line only lists limit entries with a live limit order placed. Price-entry setups (`trigger_price`, waiting for a bar close to trigger) wait silently and do not appear in the report until they trigger. The user wants them in WAIT too.

- The WAIT state line includes both kinds of waiting setup:
  - Limit entries with a live limit order placed (current behavior, unchanged).
  - Price entries waiting for a trigger close (new). The `@PRICE` is the `trigger_price`.
- Format is unchanged: `**WAIT:** Ticker direction @PRICE`, bold label, lowercase direction, comma-separated if more than one. The state line does not distinguish a limit price from a trigger price; the detail block clarifies which kind it is.
- The detail block for a waiting price entry shows the trigger condition (e.g. `Trigger: 30m close below 43.00`), the TP (with signed distance, omit if none), the exit (omit if none), and a Status line (e.g. "waiting for 30m close below 43.00"). Mirror the waiting limit block's shape; do not invent a new block format.
- This adds noise: every run with a waiting setup now produces a report (no silent runs while anything is waiting). The user accepts this. He notes he may later want waiting setups reported at some modulo (e.g. every Nth run) instead of every 30 minutes; that is a future change, NOT part of this build. Do not build the modulo.
- The LTC short (`ltc-short-tp42-20261125.json`, trigger 30m close below 43.00, TP 42.00) is the live example: once this ships, it should appear in WAIT as `**WAIT:** LTC short @43.00` with a waiting block, until it triggers.

## Feature 2: IBKR skip flag (Ignore=true)

The user anticipates being away from his PC for a whole weekend. The IBKR session needs daily re-auth from his desktop (phone re-auth is unsolved), so the session will expire and the monitor would report IBKR as DOWN every run. He wants a flag to skip all IBKR flows while he is away.

- Mechanism: a flag file the monitor checks at startup. Suggested path: `~/workspace/goals/trading-setup-monitoring-and-paper-trading/hidden_files/ignore-ibkr`. When the file exists, IBKR is skipped. When it is absent, IBKR runs normally. The Trader agent (not the monitor) creates and deletes this file on the user's word in chat ("ignore ibkr" sets it; "IBKR is live now" clears it). The monitor only reads it; it never creates or deletes it.
- When the flag is set, the monitor skips ALL IBKR flows:
  - No IBKR connectivity check (do not call the accounts endpoint, do not check the IBKR bar feed).
  - No IBKR setup evaluation (do not run the IBKR checker, do not evaluate IBKR triggers or exits, do not place IBKR orders, do not cancel IBKR orders).
  - IBKR setups are not included in any state line or detail block in the report.
- Bitunix runs normally throughout (connectivity, setups, orders, reporting).
- Health line: when IBKR is skipped, show it as paused, not DOWN and not ok. Format: `IBKR paused · Bitunix ok` (or `IBKR paused · Bitunix <status>` if Bitunix is not ok). The word "paused" makes clear it is intentional, not a failure.
- Heartbeat (20:01 PT): when IBKR is skipped, the counts reflect Bitunix only, and the heartbeat notes IBKR is paused (e.g. `Heartbeat: alive, N watching, M in trade, IBKR paused`). Do not count IBKR setups in N or M while the flag is set.
- Responsibility (the user's words, Nov 25): once skipped, the user takes over anything active on IBKR. Waiting triggers will not fire. Live limit orders are his responsibility. The monitor must not attempt to manage them while the flag is set.
- When the flag is set, the Trader agent tells the user the current IBKR status (a one-time snapshot: live positions with entry/TP/SL, waiting setups with their triggers/limits, live limit orders) so he knows what he is taking over. That snapshot is the Trader agent's job in chat, NOT the monitor's job; the monitor does not emit it. Do not build the snapshot into the monitor.
- When the flag is cleared, the monitor resumes IBKR checks normally on the next run (connectivity first, then setups). No special recovery logic is needed beyond the normal connectivity-first behavior; if the session is dead after the weekend, the monitor reports IBKR as DOWN (the existing behavior) and the user re-auths from his desktop.

## Verification (do all of it, report results)

1. Dry-run against the live setup dirs: exit 0. No setup files modified. The LTC short (price entry, watching) should now appear in WAIT in the dry-run report.
2. All 10 dry-run scenarios re-run after both features and pass.
3. Determinism: two identical dry-runs produced identical output (ignoring run_time/log_path/wall_clock).
4. Feature 1 scenario (mocked or dry-run with a throwaway price-entry setup): a price-entry setup waiting for a trigger close appears in WAIT as `**WAIT:** TICKER direction @TRIGGER` with a waiting block showing the trigger condition. A limit-entry setup still appears as before. Both kinds together appear comma-separated in one WAIT line.
5. Feature 2 scenario (mocked venue + throwaway dirs, with the flag file present): the run skips IBKR entirely (no IBKR connectivity call, no IBKR checker run, no IBKR setups in the report), Bitunix runs normally, the health line reads `IBKR paused · Bitunix ok`, and the heartbeat (if exercised) counts Bitunix only and notes IBKR is paused. With the flag file absent, IBKR runs normally (existing behavior). If a scenario cannot be verified faithfully, say so explicitly and describe the live verification that is still needed instead of claiming it is covered.
6. Do NOT place any live orders, do not modify any live setup file, do not create or delete the real flag file during verification (use a throwaway path for the flag in tests). The MES short is live and in_trade; the ETH long is live and in_trade; the LTC short is watching. Leave all three alone.

## Deliverables

- The updated `monitor.py`.
- A short note (in your reply to the Trader chat) stating what changed for each feature, which verification you ran, and anything that still needs a live check.
- Do not edit any setup file. If a feature requires a skill wording change, make the minimal edit and say so in your reply.
