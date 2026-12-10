"""Tests for journal/lib.py: the trade helpers.

Run: python3 tests/test_lib.py (from the repo root, or anywhere; the
script finds the repo root from its own path).
"""

import glob
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from journal import lib

PASS = 0
FAIL = 0


def check(name, got, want):
    global PASS, FAIL
    if got == want:
        PASS += 1
        print("ok: %s" % name)
    else:
        FAIL += 1
        print("FAIL: %s: got %r, want %r" % (name, got, want))


def main():
    # base_symbol
    check("base XAGUSDT", lib.base_symbol("XAGUSDT"), "XAG")
    check("base BTCUSDT", lib.base_symbol("BTCUSDT"), "BTC")
    check("base XAGUSDT.P", lib.base_symbol("XAGUSDT.P"), "XAG")

    # format_price
    check("price 45.0", lib.format_price(45.0), "45")
    check("price 0.863", lib.format_price(0.863), "0.863")
    check("price 58156.7", lib.format_price(58156.7), "58156.7")
    check("price None", lib.format_price(None), "")
    check("price str", lib.format_price("0.1480"), "0.148")

    # outcome
    check("outcome win", lib.outcome(67.81), "win")
    check("outcome loss", lib.outcome(-31.11), "loss")
    check("outcome scratch +", lib.outcome(0.06), "scratch")
    check("outcome scratch -", lib.outcome(-0.23), "scratch")
    check("outcome zero", lib.outcome(0.0), "scratch")
    check("outcome None", lib.outcome(None), None)
    check("outcome letter W", lib.outcome_letter(67.81), "W")
    check("outcome letter L", lib.outcome_letter(-31.11), "L")
    check("outcome letter S", lib.outcome_letter(0.06), "S")

    # The real setup files: margin and the test-trade rule.
    setups_dir = os.path.expanduser(
        "~/workspace/custom-connectors/custom.bitunix/setups/completed")
    defaults, defaults_mtime = lib.load_bitunix_defaults(os.path.expanduser(
        "~/workspace/goals/trading-setup-monitoring-and-paper-trading/"
        "hidden_files/bitunix-defaults.json"))
    shown, hidden = [], []
    margins = {}
    for path in sorted(glob.glob(os.path.join(setups_dir, "*.json"))):
        with open(path) as f:
            s = json.load(f)
        m = lib.margin_usd(s, defaults, defaults_mtime)
        margins[s["id"]] = m
        if lib.is_test_trade(s, defaults, defaults_mtime):
            hidden.append(s["id"])
        else:
            shown.append(s["id"])
    check("five shown", sorted(shown), sorted([
        "btc-short-1d-20261130", "btc-short-20261128",
        "ltc-long-entry4557-20261127", "xag-short-20261202",
        "xrp-short-1d-20261130"]))
    check("twenty hidden", len(hidden), 20)
    check("xrp-long is a test", "xrp-long-tp098-20261126" in hidden, True)
    check("xrp-long margin ~5", round(margins["xrp-long-tp098-20261126"], 2), 4.95)
    check("xag margin ~19.6", round(margins["xag-short-20261202"], 2), 19.61)
    check("ltc never-entered margin ~20", round(margins["ltc-long-entry4557-20261127"], 2), 20.0)

    # Entry / exit reasons and bodies for the two reviewed trades.
    with open(os.path.join(setups_dir, "xag-short-20261202.json")) as f:
        xag = json.load(f)
    with open(os.path.join(setups_dir, "xrp-short-1d-20261130.json")) as f:
        xrp = json.load(f)
    check("xag exit reason", lib.exit_reason(xag),
          "Exit condition - 1d close over 45")
    check("xrp exit reason", lib.exit_reason(xrp), "TP hit - TP 0.863 hit")
    check("xrp entry reason", lib.entry_reason(xrp), "1d close below the line")
    check("xag entry reason", lib.entry_reason(xag),
          "Market short on the user's word, 1d close above 45 exits")
    check("xag exit body has no pnl", "31.11" not in "\n".join(lib.build_exit_body(xag)), True)
    check("xag exit body headline", lib.build_exit_body(xag)[0], "XAG short closed (L)")
    check("xrp exit body headline", lib.build_exit_body(xrp)[0], "XRP short closed (W)")
    check("xag entry body headline", lib.build_entry_body(xag)[0], "XAG short opened")
    check("xag entry body no size", "22" not in "\n".join(lib.build_entry_body(xag)), True)
    check("digest body headline", lib.build_digest_body([xag])[0], "Holding at 8:00 PM PT")
    # No venue line in any published body (Tony Dec 7): the venue stays
    # in the journal record and the setup file, never in the message.
    check("entry body no venue", "Bitunix" not in "\n".join(lib.build_entry_body(xag)), True)
    check("exit body no venue", "Bitunix" not in "\n".join(lib.build_exit_body(xag)), True)
    check("digest body no venue", "Bitunix" not in "\n".join(lib.build_digest_body([xag])), True)
    # Current price in the digest (Tony Dec 9): under Entry, matching
    # the monitor's live-block order; omitted when no price is present.
    xag_now = dict(xag)
    xag_now["current_price"] = 45.2
    digest_now = lib.build_digest_body([xag_now])
    check("digest body has current", "Current: 45.2" in "\n".join(digest_now), True)
    check("digest current under entry",
          digest_now.index("Current: 45.2") > digest_now.index("Entry: 44.57"), True)
    check("digest body no current without price",
          "Current:" not in "\n".join(lib.build_digest_body([xag])), True)

    print("\n%d passed, %d failed" % (PASS, FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
