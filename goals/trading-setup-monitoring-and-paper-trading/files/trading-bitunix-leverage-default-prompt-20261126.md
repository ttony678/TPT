# Prompt: global Bitunix leverage default (5x Cross) with per-setup inheritance (Nov 26, 2026)

## Background

The user's word Nov 26 20:24, from his Bitunix positions screenshot: XRP, ADA, and ETH are all at 50x Cross while BTC is at 5x Cross, and the 50x positions are moving far more wildly (ETH +105.6% ROI, XRP +76.72%, ADA +43.33% vs BTC +6.76% on the same afternoon). The account defaulted new symbols to 50x Cross; only BTC was ever set to 5x. He wants a global default of 5x Cross that each setup inherits when it does not specify its own leverage/margin mode, living with the ignore flag (in `hidden_files/`).

Current behavior (`ensure_bitunix_account` in `bin/monitor.py`): the monitor reads the account's current leverage/margin mode for the symbol and sets only what the setup declares (`setup.get("leverage")`, `setup.get("margin_mode")`). A setup that declares nothing gets no set, so it inherits whatever the account happens to be (50x for every symbol except BTC). There is no global default anywhere.

Already done by the Trader agent (Nov 26, before this build): LTCUSDT was set to 5x Cross directly (no open LTC position, so the set succeeded; verified longLeverage 5, shortLeverage 5, marginMode CROSS). The single `change_leverage` call sets both sides in hedge mode. The LTC short setup (`ltc-short-tp41.08-20261126.json`, watching, no declared leverage) will therefore already enter at 5x even before this build lands.

## The change

1. **New defaults file** `hidden_files/bitunix-defaults.json`, created by this build with the user's default as its initial content:
   ```json
   {"leverage": 5, "margin_mode": "CROSS"}
   ```
   The monitor reads it at startup, the same way it reads the `ignore-ibkr` flag (read-only; the monitor never creates, deletes, or writes it). If the file is missing or unparseable, the monitor behaves exactly as today (no default; only set what the setup declares). The file is run-time config in `hidden_files/` and is NOT tracked in git, same as the ignore flag.
2. **Inheritance in `ensure_bitunix_account`:** the effective leverage is the setup's declared `leverage` when present, otherwise the defaults file's `leverage`; the effective margin mode is the setup's declared `margin_mode` when present, otherwise the defaults file's `margin_mode`. Setup-level always wins, per field (a setup declaring only a margin mode still inherits the default leverage, and vice versa). The monitor then sets the account to the effective values when they differ, using the existing set logic and the existing failure handling (a set that fails because a position or order is open on the symbol logs and proceeds with the account's current values; any other set failure is an entry failure). This applies at entry time only, in the entry flow (step 6), for new positions.
3. **Never touch live positions for the default.** The default does not change leverage or margin mode on a symbol with an open position. XRP, ADA, and ETH are open at 50x and stay at 50x until they close; the default applies to their next entries. Do not attempt a set on those symbols outside the entry flow.
4. **Skill updates:** §1 (the `leverage`/`margin_mode` setup fields: a setup inherits the global Bitunix default when it does not declare its own) and §4/§5 (the entry-flow step 6 / `ensure_bitunix_account` description, plus the defaults file's location and the missing-file fallback).

## Verification (avoid regressions)

Report the check count with FAILURES: none. Do not tell the user it is done until these pass:

1. **Inheritance unit tests:** a setup with no leverage and no margin mode inherits 5x Cross from the defaults file (the set is attempted when the account differs); a setup declaring leverage 10 keeps 10x and still inherits the default margin mode; a setup declaring only a margin mode keeps it and inherits the default leverage; a missing defaults file leaves the current behavior unchanged (no set when the setup declares nothing). The set-fails-on-open-position path still logs and proceeds with current values instead of failing the entry.
2. **Live check on the LTC setup:** the watching LTC short (no declared leverage) resolves to effective 5x Cross. The account LTCUSDT already reads 5x Cross (set Nov 26 by the Trader agent), so no set is needed for it; confirm the resolution, not a redundant set.
3. **No regression:** the 31 unit tests in `~/workspace/goals/trading-setup-monitoring-and-paper-trading/tests/test_checkers_no_target.py` still pass. A live dry-run (`--out-dir`, never plain `--dry-run`) is clean: no errors, the LTC setup watching, no unexpected leverage sets, no setup files modified.
4. **Defaults file:** `hidden_files/bitunix-defaults.json` exists with `{"leverage": 5, "margin_mode": "CROSS"}`.
5. **No live positions touched:** confirm no leverage or margin-mode change was attempted on BTC, ETH, ADA, or XRP (all have open positions).

## Files

- `~/workspace/goals/trading-setup-monitoring-and-paper-trading/bin/monitor.py` (`ensure_bitunix_account` + the defaults-file read at startup)
- `~/workspace/goals/trading-setup-monitoring-and-paper-trading/hidden_files/bitunix-defaults.json` (new, created by this build, NOT tracked in git)
- `~/workspace/custom-skills/local-trading/SKILL.md` (§1 leverage/margin_mode fields, §4/§5 entry-flow step 6)
- `~/workspace/goals/trading-setup-monitoring-and-paper-trading/files/trading-skill-reference.md` (verification-log row)
