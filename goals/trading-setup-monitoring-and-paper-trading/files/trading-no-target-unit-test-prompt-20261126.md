# Prompt: unit tests for no-target triggers + IBKR same-bug fix (Nov 26, 2026)

## Background

A price or line trigger with no target (no TP) crashed the checker. The past-target check compared the close to `target=None`, raising TypeError and stopping the setup with NEEDS AGENT. Found Nov 26 while creating the BTC close-based hard case (`btc-long-entry60500-exit60400-20261126.json`: 30m close above 60500 enters, 30m close below 60400 exits, no TP and no SL).

The Bitunix checker was fixed directly (commit f31be1d): all four past-target comparisons (price long/short, line long/short) are now guarded with `target is not None`. No target means no past-target. Verified live on the BTC hard case (reports trigger, exit not hit) and on a no-target line test setup (reports trigger, no crash).

The IBKR checker has the same bug class and was NOT fixed. This build fixes it there and writes unit tests for both checkers.

## Part 1: fix the IBKR checker

In `~/workspace/custom-connectors/custom.ibkr/bin/check_setup.py`, the past-target comparisons do not guard for a missing target:

- Line trigger, short (~line 1225): `if close < line_value and close <= target:`
- Line trigger, long (~line 1232): `if close > line_value and close >= target:`
- Price entry, short (~lines 1353-1354): `_st = ("past_target" if _c_close < trigger_price and _c_close <= target ...`
- Price entry, long (~lines 1358-1359): `_st = ("past_target" if _c_close > trigger_price and _c_close >= target ...`
- Price entry, short (~line 1377): `if close < trigger_price and close <= target:`
- Price entry, long (~line 1384): `if close > trigger_price and close >= target:`

Guard each with `target is not None`, same as the Bitunix fix. No target means no past-target; the trigger check proceeds. Do not change any other logic. Read the surrounding code before editing; the line numbers above are approximate (the file may have shifted).

## Part 2: unit tests for both checkers

Write unit tests covering the no-target cases for BOTH checkers (Bitunix `custom.bitunix/bin/check_setup.py` and IBKR `custom.ibkr/bin/check_setup.py`). There is no existing test suite; create the test file(s) in a sensible place (alongside the checker, or a `tests/` dir under the connector — pick one and note it in the report). The tests must run without live APIs, without the gateway/signer, and without placing orders: feed the evaluation logic mocked bar data (or call the evaluation functions directly with canned bars), never a live fetch.

Cases to cover (each asserts the reported status, not just "no crash"):

**Price entry, no target:**
1. Long, close above trigger → `trigger`.
2. Short, close below trigger → `trigger`.
3. Long, close below trigger → `no_trigger`.
4. Short, close above trigger → `no_trigger`.
5. Long, close far above trigger (well past where a target would have been) → `trigger`, never `past_target`.

**Line trigger, no target:**
6. Long, close above the line → `trigger`.
7. Short, close below the line → `trigger`.
8. Long, close below the line → `no_trigger`.
9. Short, close above the line → `no_trigger`.
10. Long, close far above the line → `trigger`, never `past_target`.

**Regression (with a target, past-target still works):**
11. Price entry, long, close above trigger AND at/beyond target → `past_target`.
12. Price entry, short, close below trigger AND at/below target → `past_target`.
13. Line trigger, long, close above line AND at/beyond target → `past_target`.
14. Line trigger, short, close below line AND at/below target → `past_target`.

Run the same case list against both checkers where the code paths allow (the IBKR checker has two price-entry code paths; cover both if they are both live paths, or note which one is dead).

## Verification (avoid regressions)

Report the check count with FAILURES: none. Do not tell the user it is done until these pass:

1. **All unit tests pass** (both checkers). Show the test command and the pass count.
2. **The Bitunix fix still holds:** the live BTC hard case setup (`btc-long-entry60500-exit60400-20261126.json`) still evaluates via the checker without error (run the checker directly on the file; it should report `trigger` with `target: null`).
3. **No behavior change for with-target setups:** run the checker on an existing with-target setup (e.g. `ltc-long-tp44-20261126.json` for Bitunix, `mes-short-tp7212-20261125.json` for IBKR if the IBKR checker can run without the gateway, otherwise a mocked run) and confirm the status is unchanged from before this build.
4. **Determinism:** the unit tests produce the same result on a second run.
5. **No live orders, no setup files modified.** Use `--out-dir` for any monitor dry-run.

## Files

- `~/workspace/custom-connectors/custom.ibkr/bin/check_setup.py` (fix)
- `~/workspace/custom-connectors/custom.bitunix/bin/check_setup.py` (already fixed; tests only, do not re-edit unless a test finds a gap)
- New unit test file(s) (location per the build's choice, reported back)
- `~/workspace/goals/trading-setup-monitoring-and-paper-trading/files/trading-test-matrix-20261126.md` (already updated with the edge-case note; no change needed unless the build finds the matrix wording is wrong)
