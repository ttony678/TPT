"""Report golden tests (Dec 10, 2026, monitor split step 2).

The monitor report format is frozen. Before the report rendering moved
out of bin/monitor.py into lib/report.py, these tests pinned the exact
output of the ORIGINAL monitor (fixtures/report_goldens.json, generated
from the pre-split code). After the move they must still match byte for
byte, so the extraction is provably byte-identical.

Two kinds of goldens:
- Unit cases: render_block (every block kind), render_report (silent,
  health line, mixed sections), heartbeat_line, run_bar_line, called
  directly on hand-built entries.
- End-to-end runs: four whole monitor runs (monitor.run with per-run
  checker/venue mocks and a fake Broker; three dry-runs and one real
  run in a temp dir) covering every report section, the health line,
  the Bar line, the heartbeat, fills, exits, expiry, past-target,
  pairing refusal, placement failures, a line-limit move, and the
  archive. Each run pins the report, the main-chat notes, the
  heartbeat, the errors, the status changes, the dry-run actions, the
  venue status, the run log (temp paths normalized, wall clock
  dropped), and for the real run the setup files left on disk.

Regenerate (ONLY against code whose output is known-good):
    REGEN_GOLDENS=1 python3 tests/test_report_goldens.py
ADR-0044: expired trigger setups run the checker before
expiring, so the e2e scenarios mock them; report text unchanged.

Run from the trading goal dir: python3 tests/test_report_goldens.py
"""
import datetime as dt
import json
import os
import sys
import tempfile
import unittest
import unittest.mock as mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import load_monitor, make_ctx, FakeBroker  # noqa: E402

monitor = load_monitor()
HERE = os.path.dirname(os.path.abspath(__file__))
GOLDEN_PATH = os.path.join(HERE, "fixtures", "report_goldens.json")
REGEN = os.environ.get("REGEN_GOLDENS") == "1"
try:
    import report  # noqa: E402  (lib/report.py; lib/ on sys.path via monitor)
    import health  # noqa: E402  (lib/health.py)
except ImportError:
    if not REGEN:
        raise
    # Regenerating against the pre-split monitor (the goldens were
    # pinned from it): the rendering still lives in bin/monitor.py.
    report = health = monitor


def utc(y, m, d, hh, mm):
    return dt.datetime(y, m, d, hh, mm, tzinfo=dt.timezone.utc)


def _load_goldens():
    if REGEN or not os.path.exists(GOLDEN_PATH):
        return {}
    with open(GOLDEN_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


GOLDENS = _load_goldens()
_NEW = {}


def check(testcase, key, value):
    """Compare `value` with the pinned golden `key` (or record it when
    regenerating)."""
    if REGEN:
        _NEW[key] = value
        return
    testcase.assertIn(key, GOLDENS, "no golden for %s" % key)
    testcase.assertEqual(value, GOLDENS[key], "golden mismatch: %s" % key)


# ------------------------------------------------------------- unit cases

def _exit(**kw):
    e = {"ticker": "BTC", "direction": "LONG", "venue": "Bitunix",
         "setup_id": "btc-long", "entry": 90000.0, "close": 91234.5,
         "realized": 12.345, "realized_unit": "USDT",
         "report_bar": None, "basis": None, "status": "closed_tp",
         "review": None}
    e.update(kw)
    return e


def _live(**kw):
    e = {"ticker": "XRPUSDT", "direction": "SHORT", "venue": "Bitunix",
         "setup_id": "xrp-short", "entry": 2.1534, "tp": 1.95, "sl": 2.3,
         "exit": "30m close above downtrend", "unrealized": -1.5,
         "unrealized_unit": "USDT", "now_price": 2.1701,
         "report_bar": None, "basis": None, "unverified": False,
         "leverage": 50, "margin_mode": "CROSS", "category": None}
    e.update(kw)
    return e


def _wait(**kw):
    e = {"ticker": "ETHUSDT", "direction": "LONG", "venue": "Bitunix",
         "setup_id": "eth-long", "limit": 3100.5, "tp": 3400.0,
         "exit": "1h close below 3000", "now_price": 3150.25,
         "category": None}
    e.update(kw)
    return e


def _skip(**kw):
    e = {"ticker": "LTCUSDT", "direction": "LONG", "venue": "Bitunix",
         "setup_id": "ltc-long", "trigger": "4h close above 45.57",
         "target": 46.9, "current": 47.1, "reason": "TP exceeded"}
    e.update(kw)
    return e


BLOCK_CASES = {
    "block_exit_win": (_exit(), "exit"),
    # Price-based outcome (Dec 13): missing close price carries no
    # marker (no net fallback), and an entry==close trade renders
    # as scratch "(S 0.0%)".
    "block_exit_no_realized": (
        _exit(realized=None, close=None), "exit"),
    "block_exit_scratch": (
        _exit(realized=0.0, close=90000.0), "exit"),
    "block_live_leverage": (_live(), "live"),
    "block_live_plain_unverified": (
        _live(leverage=None, now_price=None, unrealized=None, exit=None,
              unverified=True, sl=None), "live"),
    "block_live_ibkr": (
        _live(ticker="MES", direction="LONG", venue="IBKR", entry=7212.0,
              tp=7300.0, sl=None, exit="30m close below 7150",
              unrealized=62.5, unrealized_unit="paper", now_price=7224.25,
              leverage=None), "live"),
    "block_wait_limit": (_wait(), "wait"),
    "block_wait_price": (
        _wait(wait_kind="price", trigger="4h close above 45.57", limit=45.57,
              exit=None), "wait"),
    "block_wait_line": (
        _wait(wait_kind="line", trigger="4h close over downtrend",
              tp=None, now_price=None), "wait"),
    # Waiting line limit (Dec 19, 2026): Entry above Limit,
    # anchors indented under Entry.
    "block_wait_line_limit": (
        _wait(wait_kind="line_limit",
              entry_text="1d line-limit uptrend",
              entry_anchors="2026-12-05 -> 2026-12-18 L+",
              limit=41.84, now_price=42.0, tp=44.28,
              exit="1d close below uptrend",
              exit_anchors="2026-12-05 -> 2026-12-18 L+"), "wait"),
    "block_skip_full": (_skip(), "skip"),
    "block_skip_minimal": (
        _skip(target=None, current=None, reason="Expired",
              trigger="Market entry"), "skip"),
    "block_error": (
        _skip(reason="Entry failed (attempt 1 of 3): boom, retrying next run"),
        "error"),
    # Feed-down ERROR (ADR-0036): position terms, no Current.
    "block_error_feed_down": (
        _live(feed_down=True, now_price=None, unrealized=None,
              reason="Feed down, exit not checked; retrying every "
                     "5m until the next poll"), "error"),
}


def _venues(ibkr="ok", bitunix="ok", since=None):
    out = {}
    for name, st in (("ibkr", ibkr), ("bitunix", bitunix)):
        vs = health.VenueStatus(report.venue_label(name))
        vs.status = st
        if st != "ok":
            vs.since = since
        out[name] = vs
    return out


def report_cases():
    since = utc(2026, 12, 10, 23, 1)
    return {
        "report_silent": dict(venues=_venues()),
        "report_paused_only": dict(venues=_venues(ibkr="paused")),
        "report_offline_expired": dict(
            venues=_venues(ibkr="expired", bitunix="offline", since=since),
            live=[_live(unverified=True, now_price=None, unrealized=None)]),
        "report_mixed": dict(
            venues=_venues(ibkr="paused"),
            exits=[_exit(), _exit(ticker="SOLUSDT", realized=-3.2)],
            live=[_live(), _live(ticker="BTC", unverified=True)],
            waiting=[_wait(),
                     _wait(ticker="BTC", direction="SHORT", wait_kind="line",
                           trigger="4h close under uptrend"),
                     _wait(ticker="LTCUSDT", wait_kind="price", limit=45.57,
                           trigger="4h close above 45.57")],
            skipped=[_skip()],
            error_items=[_skip(ticker="ADAUSDT", reason="Pairing refused")],
            checker_cache={"/x/bitunix/setups/a.json": {}}),
    }


class TestUnitGoldens(unittest.TestCase):
    def test_render_block_goldens(self):
        for key, (entry_, kind) in sorted(BLOCK_CASES.items()):
            check(self, key, report.render_block(entry_, kind))

    def test_render_report_goldens(self):
        now = utc(2026, 12, 11, 2, 1)  # 18:01 PT
        for key, kw in sorted(report_cases().items()):
            ctx = make_ctx(now, **kw)
            check(self, key, report.render_report(ctx))

    def test_heartbeat_goldens(self):
        cases = {
            "hb_not_2001": dict(now=utc(2026, 12, 11, 2, 1)),
            "hb_2001_empty": dict(now=utc(2026, 12, 11, 4, 1)),
            "hb_2001_counts_paused": dict(
                now=utc(2026, 12, 11, 4, 1), watching_count=3,
                in_trade_total=2, ibkr_paused=True),
        }
        for key, kw in sorted(cases.items()):
            kw = dict(kw)
            now = kw.pop("now")
            check(self, key, report.heartbeat_line(make_ctx(now, **kw)))

    def test_bar_line_goldens(self):
        btc = "/s/bitunix/setups/a.json"
        mes = "/s/ibkr/setups/b.json"
        cases = {
            # Monday 00:01 UTC: the crypto 1w bar just closed.
            "bar_btc_1w": (utc(2026, 12, 7, 0, 1), {btc: {}}),
            # 21:31 UTC = 16:30 ET (30m on the CME grid), 4h on crypto? no:
            # 21:30 UTC is a crypto 30m close; MES grid 16:30 ET is 30m.
            "bar_btc_30m": (utc(2026, 12, 9, 21, 31), {btc: {}}),
            # 19:01 UTC = 14:00 ET: the CME 4h bucket close wins over
            # the crypto 1h close.
            "bar_mes_4h": (utc(2026, 12, 9, 19, 1), {btc: {}, mes: {}}),
            # No venue grid (paths without a venue): the report_bar
            # fallback picks the latest window.
            "bar_fallback": (utc(2026, 12, 9, 19, 1), {
                "/s/x/a.json": {"report_bar": {
                    "timeframe": "1h", "window": "9:00 AM - 10:00 AM"}},
                "/s/x/b.json": {"report_bar": {
                    "timeframe": "4h", "window": "7:00 AM - 11:00 AM"}}}),
            "bar_none": (utc(2026, 12, 9, 19, 1), {"/s/x/a.json": {}}),
        }
        for key, (now, cache) in sorted(cases.items()):
            check(self, key, report.run_bar_line(
                make_ctx(now, checker_cache=cache)))


# ---------------------------------------------------------- end-to-end runs

VENUE_MOCK = {
    "GET /api/v1/futures/account": {"code": 0, "data": {"marginCoin": "USDT"}},
    "GET /iserver/accounts": {"accounts": ["DUA190049"], "isPaper": True,
                              "selectedAccount": "DUA190049"},
}

LINE = {"kind": "ray", "scale": "log",
        "anchor1": {"price": 55158.58, "time_utc": "2026-11-21 04:00"},
        "anchor2": {"price": 57300.05, "time_utc": "2026-11-25 12:00"},
        "log_slope_per_bar": 0.0014649687315064432}


def bx(sid, **kw):
    s = {"id": sid, "venue": "bitunix", "symbol": "BTCUSDT",
         "direction": "long", "timeframe": "30m", "status": "watching",
         "target": 99000.0, "stop": "none", "exit": None, "size": 0.01,
         "size_unit": "BTC", "created": "2026-12-10T09:00:00-08:00",
         "max_wait": "2 days", "chart_feed": "BITUNIX:BTCUSDT",
         "category": "reps"}
    s.update(kw)
    return s


def ib(sid, **kw):
    s = {"id": sid, "venue": "ibkr", "symbol": "MES", "direction": "long",
         "timeframe": "30m", "status": "watching", "target": 7400.0,
         "stop": "none", "exit": None, "size": 1,
         "created": "2026-12-10T09:00:00-08:00", "max_wait": "2 days",
         "category": "reps"}
    s.update(kw)
    return s


def co(status, now_price, **kw):
    o = {"status": status, "now_price": now_price,
         "now_price_asof": dt.datetime.now(dt.timezone.utc).strftime(
                        "%Y-%m-%dT%H:%M:%SZ"), "close": now_price,
         "timeframe": "30m",
         "watermark": {"trigger": {"newest_open_utc": "2026-12-11T01:30:00Z"},
                       "exit": {"newest_open_utc": "2026-12-11T01:30:00Z"}},
         "report_bar": {"timeframe": "30m", "window": "5:30 PM - 6:00 PM"}}
    o.update(kw)
    return o


def run_scenario(testcase, key, setups, checker_mock, brokers, now,
                 dry_run=True, ibkr_paused=False, force_down=None,
                 images=None):
    tmp = tempfile.mkdtemp(prefix="golden-")
    try:
        setup_dir = os.path.join(tmp, "setups")
        out_dir = os.path.join(tmp, "out")
        dirs = {}
        for venue in ("bitunix", "ibkr"):
            dirs[venue] = os.path.join(setup_dir, venue, "setups")
            os.makedirs(dirs[venue])
        for s in setups:
            with open(os.path.join(dirs[s["venue"]], s["id"] + ".json"),
                      "w", encoding="utf-8") as f:
                json.dump(s, f, indent=2)
        for venue, name in images or []:
            with open(os.path.join(dirs[venue], name), "w") as f:
                f.write("png")
        flag = os.path.join(tmp, "ignore-ibkr")
        if ibkr_paused:
            with open(flag, "w") as f:
                f.write("")
        old = monitor._BROKER_MOCK
        monitor._BROKER_MOCK = brokers
        # Hermetic previous-venue-status: check_connectivity reads the
        # previous run's "paused since" from the state dir, which live
        # holds real run history (IBKR paused since Nov 26). Point it
        # at an empty dir so the golden's since == run now.
        hidden = os.path.join(tmp, "hidden")
        os.makedirs(hidden)
        try:
            with mock.patch.object(health, "DEFAULT_HIDDEN", hidden):
                handoff = monitor.run(
                    now, dry_run=dry_run, setup_dir=setup_dir, out_dir=out_dir,
                    force_down=force_down, ignore_ibkr_file=flag,
                    bitunix_defaults_file=os.path.join(tmp, "no-defaults"),
                    checker_mock=checker_mock, venue_mock=dict(VENUE_MOCK))
        finally:
            monitor._BROKER_MOCK = old
        with open(handoff["log_path"], "r", encoding="utf-8") as f:
            log = [ln.replace(tmp, "<TMP>") for ln in f.read().splitlines()
                   if not ln.startswith("Wall clock")]
        pinned = {k: handoff[k] for k in (
            "run_time", "report", "main_notes", "heartbeat", "errors",
            "setups_changed", "dry_run_actions", "venue_status")}
        pinned["log"] = log
        if not dry_run:
            files = {}
            for root, _dirs, names in os.walk(setup_dir):
                for name in sorted(names):
                    p = os.path.join(root, name)
                    rel = os.path.relpath(p, setup_dir)
                    with open(p, "r", encoding="utf-8") as f:
                        txt = f.read()
                    files[rel] = json.loads(txt) if name.endswith(".json") \
                        else txt
            pinned["files"] = files
        check(testcase, key, json.loads(json.dumps(pinned)))
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


class TestEndToEndGoldens(unittest.TestCase):
    def test_run_mixed_bitunix_dry(self):
        # IBKR paused; Bitunix: limit waiting, line trigger entering,
        # price waiting, in-trade live, in-trade exit, expired,
        # past-target, line-limit first placement, checker error,
        # pairing refusal.
        setups = [
            bx("a-limit-wait", limit_price=88000.0, order_id="ord-a",
               exit={"price": 87000.0, "timeframe": "1h"}),
            # BCHUSDT, not BTCUSDT: a-limit-wait and d-in-trade are
            # live BTCUSDT longs, so a second BTCUSDT long at any
            # size would be refused by the same-direction lockout
            # (adds not supported yet).
            bx("b-line-trigger", line=LINE, trigger="30m close above the line",
               symbol="BCHUSDT", chart_feed="BITUNIX:BCHUSDT",
               size=0.02),
            bx("c-price-wait", trigger_price=95000.0, symbol="ETHUSDT"),
            bx("d-in-trade", status="in_trade", position_id="pos-d",
               entry_price=90000.0, exit={"line": LINE, "timeframe": "30m"},
               watermarks={"30m": "2026-12-11T01:00:00Z"}),
            bx("e-in-trade-exit", status="in_trade", position_id="pos-e",
               entry_price=91000.0, direction="short", symbol="SOLUSDT",
               exit={"price": 92000.0, "timeframe": "30m"}),
            bx("f-expired", trigger_price=80000.0,
               created="2026-12-01T09:00:00-08:00"),
            bx("g-past-target", trigger_price=97000.0, symbol="LTCUSDT"),
            bx("h-line-limit", line_limit=LINE, direction="short",
               target=50000.0),
            bx("i-checker-error", trigger_price=96000.0),
            bx("j-bad-pairing", line=LINE, direction="short", target=50000.0,
               symbol="ADAUSDT"),
            ib("z-ibkr-paused", trigger_price=7300.0),
        ]
        cm = {
            "a-limit-wait": co("no_trigger", 89100.0),
            "b-line-trigger": co("trigger", 90500.0),
            "b-line-trigger:anchor-check": {"status": "anchor_ok"},
            "c-price-wait": co("no_trigger", 3100.0),
            "d-in-trade": co("no_trigger", 90400.0, exit_hit=False),
            "e-in-trade-exit": co("no_trigger", 92100.0, exit_hit=True,
                                  exit_close=92150.0),
            "f-expired": co("no_trigger", 90000.0),
            "g-past-target": co("past_target", 99500.0),
            "h-line-limit": co("no_trigger", 60000.0, line_limit_price=61000.5),
            "h-line-limit:anchor-check": {"status": "anchor_ok"},
            "i-checker-error": {"status": "error", "reason": "bars stale"},
            "j-bad-pairing": co("trigger", 60000.0),
            "j-bad-pairing:anchor-check": {"status": "anchor_refused"},
        }
        fb = FakeBroker("bitunix", positions=[
            {"positionId": "pos-d", "avgOpenPrice": 90000.0, "qty": "0.01",
             "side": "BUY", "unrealizedPNL": 4.0, "leverage": 5,
             "marginMode": "CROSS"},
            {"positionId": "pos-e", "avgOpenPrice": 91000.0, "qty": "0.01",
             "side": "SELL", "unrealizedPNL": -11.0, "leverage": 10,
             "marginMode": "ISOLATION"}])
        run_scenario(self, "e2e_mixed_bitunix_dry", setups, cm,
                     {"bitunix": fb}, utc(2026, 12, 11, 2, 1),
                     ibkr_paused=True)

        # IBKR active at the 20:01 PT run (heartbeat), Bitunix forced
        # offline with an in-trade setup (unverified LIVE); IBKR:
        # in-trade live, limit fill, market-close trigger, price waiting.
        setups = [
            bx("k-bx-in-trade", status="in_trade", position_id="pos-k",
               entry_price=90000.0, position_leverage=20,
               position_margin_mode="CROSS"),
            bx("k2-bx-watching", trigger_price=95000.0),
            ib("m-ib-in-trade", status="in_trade", entry_price=7200.0,
               order_id="ib-ord-m", tp_order_id="ib-tp-m",
               exit={"price": 7150.0, "timeframe": "1h"}),
            ib("n-ib-limit", limit_price=7180.0, order_id="ib-ord-n"),
            ib("o-ib-close", trigger_price=7250.0),
            ib("p-ib-price-wait", trigger_price=7350.0, direction="long"),
        ]
        cm = {
            "m-ib-in-trade": co("no_trigger", 7225.0, exit_hit=False),
            "n-ib-limit": co("no_trigger", 7179.0),
            "o-ib-close": co("trigger", 7260.0, market_close_trigger=True),
            "p-ib-price-wait": co("no_trigger", 7230.0),
        }
        fb = FakeBroker("ibkr", ledger={"unrealizedpnl": 31.25},
                        order_details={
                            "ib-ord-n": {"status": "Filled",
                                         "average_price": "7179.75"}})
        run_scenario(self, "e2e_ibkr_heartbeat_dry", setups, cm,
                     {"ibkr": fb}, utc(2026, 12, 11, 4, 1),
                     force_down="bitunix")

    def test_run_failures_and_archive(self):
        # Dry-run: placement failures (retryable and third strike), a
        # line-limit move, a line-limit unchanged, an expired limit with
        # an order to cancel.
        setups = [
            bx("q-fail-first", trigger_price=95000.0),
            # BCHUSDT, not BTCUSDT: q-fail-first is a live BTCUSDT
            # long trigger, so a second BTCUSDT long at any size
            # would be refused by the same-direction lockout before
            # its third-strike failure could be exercised.
            bx("r-fail-third", trigger_price=95000.0, entry_attempts=2,
               status="trigger_retry", symbol="BCHUSDT", size=0.02),
            bx("s-ll-move", line_limit=LINE, order_id="ord-s",
               line_limit_price=60000.0, direction="short", target=50000.0),
            bx("t-ll-same", line_limit=LINE, order_id="ord-t",
               line_limit_price=61000.5, direction="short", target=50000.0),
            # LTCUSDT, not BTCUSDT: this setup holds a resting limit
            # order, so as a BTCUSDT long it would claim the slot and
            # the same-direction lockout would refuse q-fail-first
            # before its placement failure could be exercised.
            bx("u-limit-expired", limit_price=80000.0, order_id="ord-u",
               symbol="LTCUSDT", chart_feed="BITUNIX:LTCUSDT",
               created="2026-12-01T09:00:00-08:00", size=0.03),
        ]
        cm = {
            "q-fail-first": co("trigger", 96000.0),
            "r-fail-third": co("trigger", 96000.0),
            "s-ll-move": co("no_trigger", 60500.0, line_limit_price=61000.5),
            # Batch E item 14: the move re-pairs before replacing.
            "s-ll-move:anchor-check": {"status": "anchor_ok"},
            "t-ll-same": co("no_trigger", 60500.0, line_limit_price=61000.5),
        }
        fb = FakeBroker("bitunix", place_error="exchange said no")
        run_scenario(self, "e2e_failures_dry", setups, cm, {"bitunix": fb},
                     utc(2026, 12, 11, 2, 31))

        # Real run (temp dir): a plain limit fills (position matched by
        # side + qty), an in-trade position closes on its TP (gone, read
        # from history) and archives with its image, an expired trigger
        # archives, a waiting price entry advances nothing but persists.
        setups = [
            bx("v-limit-fill", limit_price=88000.0, order_id="ord-v",
               exit={"price": 87000.0, "timeframe": "1h"}),
            bx("w-tp-closed", status="in_trade", position_id="pos-w",
               entry_price=90000.0, target=92000.0, stop=88000.0,
               images=[{"file": "w-chart.png"}, {"file": "w-missing.png"}]),
            bx("x-expired", trigger_price=80000.0,
               created="2026-12-01T09:00:00-08:00"),
            bx("y-price-wait", trigger_price=95000.0),
        ]
        cm = {
            "v-limit-fill": co("no_trigger", 87990.0),
            "w-tp-closed": co("no_trigger", 92050.0, exit_hit=False),
            "x-expired": co("no_trigger", 90000.0),
            "y-price-wait": co("no_trigger", 93000.0),
        }
        fb = FakeBroker(
            "bitunix",
            positions=[{"positionId": "pos-v", "avgOpenPrice": 87995.5,
                        "qty": "0.01", "side": "BUY", "leverage": 5,
                        "marginMode": "CROSS"}],
            order_details={"ord-v": {"status": "FILLED"}},
            history=[{"positionId": "pos-w", "closePrice": "92010.0",
                      "realizedPNL": "19.87"}])
        run_scenario(self, "e2e_real_archive", setups, cm, {"bitunix": fb},
                     utc(2026, 12, 11, 3, 1), dry_run=False,
                     images=[("bitunix", "w-chart.png")])


def tearDownModule():
    if REGEN:
        os.makedirs(os.path.dirname(GOLDEN_PATH), exist_ok=True)
        with open(GOLDEN_PATH, "w", encoding="utf-8") as f:
            json.dump(_NEW, f, indent=1, sort_keys=True, ensure_ascii=False)
            f.write("\n")
        print("wrote %d goldens to %s" % (len(_NEW), GOLDEN_PATH))


if __name__ == "__main__":
    unittest.main(verbosity=2)
