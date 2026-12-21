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
from lib import paths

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

    # outcome: price-based (Tony, Dec 13, 2026). IDENTICAL vectors
    # pin the monitor copy in execution/tests/test_outcome_tag.py.
    for (direction, entry, close), word, tag in (
    # Price-based classification (Tony, Dec 13, 2026): entry vs
    # exit decides, scratch within +/-0.10% inclusive, fees/net
    # never classify. IDENTICAL vectors pin the other copy.
    (("long", 100, 101.2), "win", "W +1.2%"),
    (("long", 100, 99), "loss", "L -1.0%"),
    (("short", 100, 98.8), "win", "W +1.2%"),
    (("short", 100, 101), "loss", "L -1.0%"),
    (("long", 100, 100.1), "scratch", "S +0.10%"),   # boundary incl.
    (("long", 100, 99.9), "scratch", "S -0.10%"),    # boundary incl.
    (("short", 100, 99.9), "scratch", "S +0.10%"),
    (("short", 100, 100.1), "scratch", "S -0.10%"),
    (("long", 100, 100.09), "scratch", "S +0.090%"),  # just inside
    (("long", 100, 99.91), "scratch", "S -0.090%"),
    (("long", 100, 100.11), "win", "W +0.11%"),       # just outside
    (("long", 100, 99.89), "loss", "L -0.11%"),
    (("long", 1000, 1000.56), "scratch", "S +0.056%"),
    (("long", 1000, 999.44), "scratch", "S -0.056%"),
    (("long", 100, 100), "scratch", "S 0.0%"),
    (("long", None, 101), None, ""),     # no net fallback
    (("long", 100, None), None, ""),
    (("long", 0, 101), None, ""),
    (("up", 100, 101), None, ""),
            ):
        check("outcome %s %s->%s" % (direction, entry, close),
              lib.outcome(direction, entry, close), word)
        check("tag %s %s->%s" % (direction, entry, close),
              lib.outcome_tag(direction, entry, close), tag)
    check("outcome letter W", lib.outcome_letter("long", 100, 101), "W")
    check("outcome letter L", lib.outcome_letter("long", 100, 99), "L")
    check("outcome letter S", lib.outcome_letter("long", 100, 100.05), "S")
    check("outcome letter none", lib.outcome_letter("long", None, 99), "")

    # pct_move / outcome_tag (Dec 13): direction-adjusted price move,
    # two significant digits, sign always shown except exact zero.
    # IDENTICAL vectors pin the monitor copy in
    # execution/tests/test_outcome_tag.py; change both or neither.
    for direction, entry, close, want in (
            ("long", 100, 101.2, "+1.2%"),      # long win
            ("long", 100, 99, "-1.0%"),         # long loss
            ("short", 100, 98.8, "+1.2%"),      # short win (exits lower)
            ("short", 100, 101, "-1.0%"),       # short loss
            ("long", 100, 100, "0.0%"),         # scratch, unsigned zero
            ("short", 100, 100, "0.0%"),
            ("long", 1000, 1000.56, "+0.056%"),  # sub-0.1% sig figs
            ("long", 100, 99.66, "-0.34%"),
            ("long", 100, 100.1, "+0.10%"),     # trailing zero kept
            ("long", 100, 112, "+12%"),         # >= 10%, no decimals
            ("long", 100, 220, "+120%"),        # >= 100%, no decimals
            ("long", 100, 109.96, "+10%"),      # rounds up a magnitude
            ("long", 100, 100.996, "+1.0%"),
            ("long", 100, 101.25, "+1.3%"),     # half-up rounding
            ("LONG", 90000, 91234.5, "+1.4%"),  # monitor passes upper
            ("long", None, 101, None),          # missing entry
            ("long", 100, None, None),          # missing close
            ("long", 0, 101, None),             # zero entry
            ("long", -5, 101, None),            # invalid entry
            ("long", 100, 0, None),             # invalid close
            ("long", float("nan"), 101, None),
            ("long", 100, float("inf"), None),
            ("up", 100, 101, None),             # unknown direction
            (None, 100, 101, None)):
        check("pct_move %s %s->%s" % (direction, entry, close),
              lib.pct_move(direction, entry, close), want)
    # Published headline carries the tag (synthetic setups).
    for setup, want in (
            ({"symbol": "BTCUSDT", "direction": "short",
              "realized_pnl": 50, "entry_price": 100, "close_price": 98.8,
              "status": "closed_tp"}, "BTC short closed (W +1.2%)"),
            ({"symbol": "LTCUSDT", "direction": "long",
              "realized_pnl": -50, "entry_price": 100, "close_price": 99,
              "status": "closed_other"}, "LTC long closed (L -1.0%)"),
            ({"symbol": "ETHUSDT", "direction": "long",
              "realized_pnl": 0.5, "entry_price": 100, "close_price": 100,
              "status": "closed_other"}, "ETH long closed (S 0.0%)"),
            # No prices: no tag, even with positive net (no fallback).
            ({"symbol": "ETHUSDT", "direction": "long",
              "realized_pnl": 50, "entry_price": None, "close_price": 101,
              "status": "closed_tp"}, "ETH long closed"),
            # No net: price still classifies.
            ({"symbol": "ETHUSDT", "direction": "long",
              "realized_pnl": None, "entry_price": 100, "close_price": 101,
              "status": "closed_tp"}, "ETH long closed (W +1.0%)"),
            # Fees flip net negative, price up: still W.
            ({"symbol": "ETHUSDT", "direction": "long",
              "realized_pnl": -3.2, "entry_price": 100, "close_price": 101.2,
              "status": "closed_tp"}, "ETH long closed (W +1.2%)")):
        check("exit headline %s" % want, lib.build_exit_body(setup)[0], want)

    # The real setup files: margin and the test-trade rule.
    # $TPT_HOME once migrated (ADR-0025), legacy live layout until
    # the cutover lands.
    setups_dir = os.path.join(paths.setups_dir("bitunix"), "completed")
    if not os.path.isdir(setups_dir):
        setups_dir = os.path.expanduser(
            "~/workspace/custom-connectors/custom.bitunix/setups/completed")
    defaults_path = paths.bitunix_defaults_file()
    if not os.path.exists(defaults_path):
        defaults_path = os.path.expanduser(
            "~/workspace/goals/trading-setup-monitoring-and-paper-trading/"
            "hidden_files/bitunix-defaults.json")
    defaults, defaults_mtime = lib.load_bitunix_defaults(defaults_path)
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
    check("six shown", sorted(shown), sorted([
        "btc-short-1d-20261130", "btc-short-20261128",
        "ltc-long-entry4557-20261127", "xag-short-20261202",
        "xrp-short-1d-20261130", "xrp-short-30m-20261210"]))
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
    check("xag exit body headline", lib.build_exit_body(xag)[0], "XAG short closed (L -3.1%)")
    check("xrp exit body headline", lib.build_exit_body(xrp)[0], "XRP short closed (W +6.9%)")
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

    # Waiting section in the digest (Dec 11): a full block per waiting
    # setup, mirroring the holdings format.
    check("is_waiting watching", lib.is_waiting_setup({"status": "watching"}), True)
    check("is_waiting trigger_retry",
          lib.is_waiting_setup({"status": "trigger_retry"}), True)
    check("is_waiting in_trade", lib.is_waiting_setup({"status": "in_trade"}), False)
    check("is_waiting closed", lib.is_waiting_setup({"status": "closed_tp"}), False)
    w_limit = {"id": "w-limit", "symbol": "BTCUSDT", "direction": "long",
               "timeframe": "4h", "status": "watching",
               "limit_price": 40000, "target": 45000,
               "exit": {"price": 38000, "timeframe": "1d"}}
    w_line_limit = {"id": "w-line-limit", "symbol": "XRPUSDT",
                    "direction": "short", "timeframe": "30m",
                    "status": "watching",
                    "line_limit": {"anchor1": {"price": 0.8},
                                   "anchor2": {"price": 0.795}},
                    "line_limit_price": 0.7832, "target": 0.767}
    w_price = {"id": "w-price", "symbol": "ETHUSDT", "direction": "long",
               "timeframe": "4h", "status": "watching",
               "trigger_price": 3850, "target": 4100,
               "exit": {"price": 3600, "timeframe": "1d"}}
    w_price_short = {"id": "w-price-short", "symbol": "SOLUSDT",
                     "direction": "short", "timeframe": "1h",
                     "status": "trigger_retry", "trigger_price": 142.3,
                     "target": 130}
    w_line = {"id": "w-line", "symbol": "BTCUSDT", "direction": "long",
              "timeframe": "4h", "status": "watching",
              "line": {"anchor1": {"price": 40000},
                       "anchor2": {"price": 42000}},
              "trigger": "4h close above the line", "target": 45000,
              "exit": {"price": 38000, "timeframe": "1d"}}
    w_market = {"id": "w-market", "symbol": "BTCUSDT", "direction": "long",
                "timeframe": "4h", "status": "watching",
                "target": 45000, "exit": {"price": 42000, "timeframe": "1d"}}
    w_line_limit_unplaced = dict(w_line_limit)
    w_line_limit_unplaced["line_limit_price"] = None
    check("waiting line limit line",
          lib.waiting_entry_line(w_line_limit),
          "Entry: 30m line-limit downtrend\nLine limit: 0.7832")
    check("waiting limit line",
          lib.waiting_entry_line(w_limit), "Limit: 40000")
    check("waiting price trigger long",
          lib.waiting_entry_line(w_price), "Trigger: close above 3850")
    check("waiting price trigger short",
          lib.waiting_entry_line(w_price_short), "Trigger: close below 142.3")
    check("waiting line trigger line",
          lib.waiting_entry_line(w_line), "Trigger: 4h close over uptrend")
    check("waiting market no line", lib.waiting_entry_line(w_market), None)
    check("waiting unplaced line limit no line",
          lib.waiting_entry_line(w_line_limit_unplaced), None)
    waiting = [w_limit, w_line_limit, w_price, w_line, w_market]
    check("waiting-only body exact", lib.build_digest_body([], waiting), [
        "Waiting", "",
        "BTC long", "Limit: 40000", "Target: 45000",
        "Exit: 1d close below 38000", "",
        "XRP short",
        "Entry: 30m line-limit downtrend\nLine limit: 0.7832",
        "Target: 0.767", "",
        "ETH long", "Trigger: close above 3850", "Target: 4100",
        "Exit: 1d close below 3600", "",
        "BTC long", "Trigger: 4h close over uptrend", "Target: 45000",
        "Exit: 1d close below 38000", "",
        "BTC long", "Target: 45000", "Exit: 1d close below 42000"])
    check("waiting-only body no holdings header",
          "Holding at 8:00 PM PT" not in
          "\n".join(lib.build_digest_body([], waiting)), True)
    check("holdings-only body no waiting section",
          "Waiting" not in "\n".join(lib.build_digest_body([xag])), True)
    check("waiting body no venue",
          "Bitunix" not in "\n".join(lib.build_digest_body([], waiting)), True)
    both = lib.build_digest_body([xag], [w_line_limit])
    check("both body holdings header first", both[0], "Holding at 8:00 PM PT")
    check("both body waiting after holdings",
          both.index("Waiting") > both.index("XAG short"), True)
    check("both body blank line before waiting",
          both[both.index("Waiting") - 1], "")
    check("both body has line limit",
          "Entry: 30m line-limit downtrend\nLine limit: 0.7832" in both, True)
    w_price_now = dict(w_price)
    w_price_now["current_price"] = 3821.5
    both_now = lib.build_digest_body([xag], [w_price_now])
    check("waiting body has current",
          "Current: 3821.5" in "\n".join(both_now), True)
    check("waiting current under trigger",
          both_now.index("Current: 3821.5")
          > both_now.index("Trigger: close above 3850"), True)
    check("waiting body no current without price",
          "Current:" not in "\n".join(lib.build_digest_body([], waiting)), True)
    check("empty digest body", lib.build_digest_body([], []), [])

    # Origin + succinct trigger wording (Dec 18, 2026). The
    # trend-word vectors are IDENTICAL to the monitor copy in
    # execution/tests/test_origin_trigger_wording.py.
    rising = {"anchor1": {"price": 31.16},
              "anchor2": {"price": 39.69},
              "log_slope_per_bar": 0.02}
    falling = {"anchor1": {"price": 72.28},
               "anchor2": {"price": 42.93},
               "log_slope_per_bar": -0.01}
    flat = {"anchor1": {"price": 40.0}, "anchor2": {"price": 40.0},
            "log_slope_per_bar": 0.0}
    for direction, line, want in (
            ("short", rising, "Trigger: 1d close under uptrend"),
            ("long", falling, "Trigger: 1d close over downtrend"),
            ("long", rising, "Trigger: 1d close over uptrend"),
            ("short", falling, "Trigger: 1d close under downtrend"),
            ("short", flat, "Trigger: 1d close under the line"),
            ("long", flat, "Trigger: 1d close over the line")):
        check("waiting line wording %s" % want,
              lib.waiting_entry_line(
                  {"direction": direction, "timeframe": "1d",
                   "line": line,
                   # Authored text no longer overrides the
                   # waiting line.
                   "trigger": "1d close under the trend line"}),
              want)
    check("trend word anchor fallback",
          lib.line_trend_word({"anchor1": {"price": 10.0},
                               "anchor2": {"price": 12.0}}),
          "uptrend")
    check("trend word unreadable",
          lib.line_trend_word(None), "the line")
    # Exit trend wording (Dec 18, 2026, 11:21 PM PT): IDENTICAL
    # vectors to execution/tests/test_exit_text.py. Direction
    # picks above/below, exit-line slope picks the trend noun,
    # flat keeps "the line". This one helper feeds journal
    # Terms, the digest, and the published entry body.
    for direction, line, want in (
            ("short", falling, "1d close above downtrend"),
            ("long", rising, "1d close below uptrend"),
            ("short", rising, "1d close above uptrend"),
            ("long", falling, "1d close below downtrend"),
            ("short", flat, "1d close above the line"),
            ("long", flat, "1d close below the line")):
        check("exit wording %s" % want,
              lib.exit_description(
                  {"direction": direction, "timeframe": "1d",
                   "exit": {"line": line, "timeframe": "1d"}}),
              want)
    _exit_setup = {"id": "ltc-short", "symbol": "LTCUSDT",
                   "direction": "short", "timeframe": "1d",
                   "status": "in_trade", "entry_price": 41.42,
                   "target": 38.5,
                   "exit": {"line": falling, "timeframe": "1d"}}
    check("digest exit trend wording",
          "Exit: 1d close above downtrend"
          in lib.build_digest_body([_exit_setup]), True)
    check("published entry exit trend wording",
          "Exit: 1d close above downtrend"
          in lib.build_entry_body(_exit_setup), True)
    # Journal display: From: AI chip + terms row only when ai.
    from journal import render
    ai_trade = {"id": "eth-long", "status": "in_trade",
                "category": "reps", "origin": "ai",
                "direction": "long", "timeframe": "1d",
                "trigger_price": 1430, "target": 1490,
                "size": 0.017, "size_unit": "ETH"}
    check("origin chip shown for ai",
          "From: AI" in render.chips_for(ai_trade), True)
    check("origin terms row for ai",
          render.terms_for(ai_trade)[0], ("From", "AI"))
    for origin in (None, "user"):
        t = dict(ai_trade, origin=origin)
        check("origin chip hidden %r" % origin,
              "From:" in render.chips_for(t), False)
        check("origin terms hidden %r" % origin,
              ("From", "AI") in render.terms_for(t), False)
    t = dict(ai_trade)
    del t["origin"]
    check("origin chip hidden absent",
          "From:" in render.chips_for(t), False)
    # Published entry/exit bodies (Dec 18, 2026): From: AI under
    # the headline only when ai, so Discord/Telegram attribution
    # matches the monitor and journal.
    ai_entry = dict(ai_trade, symbol="ETHUSDT", entry_price=1490,
                    exit={"line": {"anchor1": {"price": 1845.23},
                                   "anchor2": {"price": 1508.06}},
                          "timeframe": "1d"})
    check("published entry From: AI",
          lib.build_entry_body(ai_entry)[:3],
          ["ETH long opened", "From: AI", ""])
    ai_exit = dict(ai_entry, direction="short", status="closed_exit",
                   close_price=1517.23)
    check("published exit From: AI",
          lib.build_exit_body(ai_exit)[:3],
          ["ETH short closed (L -1.8%)", "From: AI", ""])
    for origin in (None, "user"):
        e = dict(ai_entry, origin=origin)
        check("published entry no origin %r" % origin,
              "From: AI" in lib.build_entry_body(e), False)
        x = dict(ai_exit, origin=origin)
        check("published exit no origin %r" % origin,
              "From: AI" in lib.build_exit_body(x), False)
    e = dict(ai_entry)
    del e["origin"]
    check("published entry no origin absent",
          "From: AI" in lib.build_entry_body(e), False)

    # Anchor-pair nomenclature (Dec 18, 2026): IDENTICAL vectors
    # to execution/tests/test_anchor_nomenclature.py.
    def _aline(p1, t1, p2, t2, slope, kind=None):
        cfg = {"kind": "ray", "scale": "log",
               "anchor1": {"price": p1, "time_utc": t1},
               "anchor2": {"price": p2, "time_utc": t2},
               "log_slope_per_bar": slope}
        if kind is not None:
            cfg["anchor_kind"] = kind
        return cfg
    for cfg, tf, want in (
        (_aline(31.16, "2026-12-05 00:00", 39.69, "2026-12-17 00:00", 0.02, "low"),
         "1d", "2026-12-05 -> 2026-12-17 L+"),
        (_aline(72.28, "2026-10-04 00:00", 42.93, "2026-12-16 00:00", -0.01, "high"),
         "1d", "2026-10-04 -> 2026-12-16 H-"),
        (_aline(90.0, "2026-12-05 00:00", 100.0, "2026-12-17 00:00", 0.01, "high"),
         "1d", "2026-12-05 -> 2026-12-17 H+"),
        (_aline(100.0, "2026-12-05 00:00", 90.0, "2026-12-17 00:00", -0.01, "low"),
         "1d", "2026-12-05 -> 2026-12-17 L-"),
        (_aline(31.16, "2026-12-05 00:00", 39.69, "2026-12-17 00:00", 0.02, "low"),
         "1w", "2026-12-05 -> 2026-12-17 L+"),
        (_aline(31.16, "2026-12-05 00:00", 39.69, "2026-12-17 00:00", 0.02),
         "1d", "2026-12-05 -> 2026-12-17 +"),
        (_aline(72.28, "2026-10-04 00:00", 42.93, "2026-12-16 00:00", -0.01),
         "1d", "2026-10-04 -> 2026-12-16 -"),
        (_aline(40.0, "2026-12-05 00:00", 40.0, "2026-12-17 00:00", 0.0, "low"),
         "1d", "2026-12-05 -> 2026-12-17 L"),
        (_aline(40.0, "2026-12-05 00:00", 40.0, "2026-12-17 00:00", 0.0),
         "1d", "2026-12-05 -> 2026-12-17"),
        (_aline(100.0, "2026-12-05 12:00", 90.0, "2026-12-06 04:00", -0.01, "high"),
         "4h", "2026-12-05T04 -> 2026-12-05T20 H- PST"),
        (_aline(90.0, "2026-07-05 12:00", 100.0, "2026-07-06 04:00", 0.01, "low"),
         "1h", "2026-07-05T05 -> 2026-07-05T21 L+ PDT"),
        (_aline(100.0, "2026-03-08 08:00", 90.0, "2026-03-08 12:00", -0.01, "high"),
         "1h", "2026-03-08T00 -> 2026-03-08T05 H- PST/PDT"),
        (_aline(90.0, "2026-11-01 07:00", 100.0, "2026-11-01 11:00", 0.01, "low"),
         "30m", "2026-11-01T00 -> 2026-11-01T03 L+ PDT/PST"),
        (_aline(90.0, "2026-12-18 21:30", 100.0, "2026-12-18 22:30", 0.01, "low"),
         "30m", "2026-12-18T13:30 -> 2026-12-18T14:30 L+ PST"),
        (_aline(90.0, "2026-12-18 21:00", 100.0, "2026-12-18 22:30", 0.01, "low"),
         "30m", "2026-12-18T13 -> 2026-12-18T14:30 L+ PST"),
        (_aline(100.0, "2026-12-05 12:00", 90.0, "2026-12-06 04:00", -0.01),
         "4h", "2026-12-05T04 -> 2026-12-05T20 - PST"),
        ({"anchor1": {"price": 1.0},
          "anchor2": {"price": 2.0, "time_utc": "2026-12-17 00:00"},
          "log_slope_per_bar": 0.01}, "1d", None),
        (_aline(1.0, "bogus", 2.0, "2026-12-17 00:00", 0.01), "1d", None),
        (None, "1d", None),
    ):
        check("anchor pair %s %s" % (tf, want),
              lib.anchor_pair_text(cfg, tf), want)
    # Display-zone config redisplays intraday anchors.
    from zoneinfo import ZoneInfo as _ZI
    check("anchor pair zone redisplay",
          lib.anchor_pair_text(
              _aline(100.0, "2026-12-05 12:00", 90.0,
                     "2026-12-06 04:00", -0.01, "high"),
              "4h", _ZI("America/New_York")),
          "2026-12-05T07 -> 2026-12-05T23 H- EST")
    # Journal Terms show the pair in parentheses; published
    # bodies show it indented under the condition (Dec 20,
    # 2026, 10:35 PM PT).
    from journal import render as _render
    _line_setup = {"id": "ltc-short", "status": "watching",
                   "category": "thesis", "direction": "short",
                   "timeframe": "1d", "line_timeframe": "1d",
                   "line": _aline(31.16, "2026-12-05 00:00",
                                  39.69, "2026-12-17 00:00", 0.02,
                                  "low"),
                   "exit": {"line": _aline(72.28, "2026-10-04 00:00",
                                           42.93, "2026-12-16 00:00",
                                           -0.01, "high"),
                            "timeframe": "1d"},
                   "target": 38.5, "size": 24.14, "size_unit": "LTC"}
    check("journal trigger term anchors",
          "2026-12-05 -> 2026-12-17 L+" in _render.trigger_term(_line_setup),
          True)
    check("journal exit term anchors",
          dict(_render.terms_for(_line_setup))["Exit"],
          "1d close above downtrend (2026-10-04 -> 2026-12-16 H-)")
    check("journal authored trigger keeps pair",
          _render.trigger_term(
              dict(_line_setup, trigger="1d close under uptrend")),
          "1d close under uptrend (2026-12-05 -> 2026-12-17 L+)")
    check("published exit description no anchors",
          lib.exit_description(_line_setup), "1d close above downtrend")
    check("digest waiting trigger anchors indented",
          lib.waiting_entry_line(_line_setup),
          "Trigger: 1d close under uptrend\n"
          "         2026-12-05 -> 2026-12-17 L+")
    # Line-limit Entry wording (Dec 19, 2026): IDENTICAL
    # vectors to execution/tests/test_anchor_nomenclature.py.
    _ll_setup = {"id": "ltc-long", "status": "watching",
                 "category": "thesis", "direction": "long",
                 "timeframe": "1d", "line_timeframe": "1d",
                 "line_limit": _aline(31.16, "2026-12-05 00:00",
                                      40.12, "2026-12-18 00:00",
                                      0.02, "low"),
                 "line_limit_price": 41.84,
                 "target": 44.28, "size": 26.45, "size_unit": "LTC"}
    check("line-limit entry text",
          lib.line_limit_entry_text(_ll_setup),
          "1d line-limit uptrend")
    check("digest line-limit entry anchors above limit",
          lib.waiting_entry_line(_ll_setup),
          "Entry: 1d line-limit uptrend\n"
          "       2026-12-05 -> 2026-12-18 L+\n"
          "Line limit: 41.84")
    check("journal line-limit term entry wording + anchors",
          _render.trigger_term(_ll_setup),
          "1d line-limit uptrend (2026-12-05 -> 2026-12-18 L+)")

    # Published anchors (Tony, Dec 20, 2026, 10:35 PM PT):
    # entry, exit, and digest bodies carry the pair indented
    # under Trigger/Entry/Exit, daily UTC dates and intraday
    # PT, with no venue, size, or P&L. Exact bodies are the
    # goldens for this format change.
    _pub = dict(_ll_setup, symbol="LTCUSDT", venue="bitunix",
                status="in_trade",
                entry_price=41.84, leverage=50, realized_pnl=12.34,
                exit={"line": _aline(31.16, "2026-12-05 00:00",
                                     40.12, "2026-12-18 00:00",
                                     0.02, "low"),
                      "timeframe": "1d"})
    check("published entry body line-limit + exit anchors",
          lib.build_entry_body(_pub),
          ["LTC long opened", "",
           "Entry: 1d line-limit uptrend",
           "       2026-12-05 -> 2026-12-18 L+",
           "Entry: 41.84", "Target: 44.28",
           "Exit: 1d close below uptrend",
           "      2026-12-05 -> 2026-12-18 L+",
           "Leverage: 50x"])
    _pub_exit = dict(_pub, status="closed_exit", close_price=42.5)
    check("published exit body line-limit + exit anchors",
          lib.build_exit_body(_pub_exit),
          ["LTC long closed (W +1.6%)", "",
           "Entry: 1d line-limit uptrend",
           "       2026-12-05 -> 2026-12-18 L+",
           "Entry: 41.84", "Close: 42.5",
           "Reason: exit condition hit",
           "Exit: 1d close below uptrend",
           "      2026-12-05 -> 2026-12-18 L+"])
    for _body in (lib.build_entry_body(_pub),
                  lib.build_exit_body(_pub_exit)):
        _text = "\n".join(_body)
        check("published anchors body no venue/size/pnl",
              ("bitunix" in _text.lower(), "26.45" in _text,
               "12.34" in _text),
              (False, False, False))
    _intra = {"symbol": "LTCUSDT", "venue": "bitunix",
              "direction": "long", "timeframe": "30m",
              "line_timeframe": "30m", "status": "closed_exit",
              "entry_price": 41.84, "close_price": 42.5,
              "size": 26.45, "realized_pnl": 12.34,
              "line": _aline(90.0, "2026-12-18 21:00",
                             100.0, "2026-12-18 22:30",
                             0.01, "low"),
              "exit": {"line": _aline(100.0, "2026-12-18 21:00",
                                      90.0, "2026-12-18 22:30",
                                      -0.01, "high"),
                       "timeframe": "30m"}}
    check("published exit body trigger + exit anchors intraday PT",
          lib.build_exit_body(_intra),
          ["LTC long closed (W +1.6%)", "",
           "Trigger: 30m close over uptrend",
           "         2026-12-18T13 -> 2026-12-18T14:30 L+ PST",
           "Entry: 41.84", "Close: 42.5",
           "Reason: exit condition hit",
           "Exit: 30m close below downtrend",
           "      2026-12-18T13 -> 2026-12-18T14:30 H- PST"])
    check("digest holding + waiting anchors",
          lib.build_digest_body([_pub], [dict(_ll_setup, symbol="LTCUSDT", exit=_pub["exit"])]),
          ["Holding at 8:00 PM PT", "", "LTC long",
           "Entry: 1d line-limit uptrend",
           "       2026-12-05 -> 2026-12-18 L+",
           "Entry: 41.84", "Target: 44.28",
           "Exit: 1d close below uptrend",
           "      2026-12-05 -> 2026-12-18 L+",
           "", "Waiting", "", "LTC long",
           "Entry: 1d line-limit uptrend\n"
           "       2026-12-05 -> 2026-12-18 L+\n"
           "Line limit: 41.84", "Target: 44.28",
           "Exit: 1d close below uptrend",
           "      2026-12-05 -> 2026-12-18 L+"])
    check("published plain limit no condition anchors",
          lib.published_entry_condition_lines(
              {"direction": "long", "timeframe": "1d",
               "limit_price": 40.0}),
          [])
    check("published unreadable anchors omitted, condition kept",
          lib.published_entry_condition_lines(
              {"direction": "short", "timeframe": "1d",
               "line": {"anchor1": {"price": 1.0},
                        "anchor2": {"price": 2.0},
                        "log_slope_per_bar": 0.01}}),
          ["Trigger: 1d close under uptrend"])

    print("\n%d passed, %d failed" % (PASS, FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
