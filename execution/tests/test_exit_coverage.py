"""Exit coverage (batch 3, ADR-0033): bars are needed, probed, and
blocked by ROLE, a blind in-trade setup still gets its TP/SL close
check, a late adopted fill keeps its fill-time exit watermark, and an
older bar is never new.

Run from the repo root:
    python3 execution/tests/test_exit_coverage.py
"""
import datetime as dt
import json
import os
import sys
import tempfile
import unittest
import unittest.mock as mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import (FakeBroker, ctx_for, load_checker, load_lib,
                      load_monitor, run_checker)

monitor = load_monitor()
health = load_lib("health")
store = load_lib("setup")
entry = load_lib("entry")
BITUNIX = load_checker("bitunix")
import checker_common  # noqa: E402  (lib/ is on sys.path now)

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 11, 9, 1, tzinfo=UTC)
# At NOW: newest closed 30m opened 08:30, newest closed 4h opened 04:00.
FRESH = {"30m": "2026-12-11T08:30:00Z", "4h": "2026-12-11T04:00:00Z"}
STALE = {"30m": "2026-12-11T06:30:00Z", "4h": "2026-12-10T20:00:00Z"}
WM = "2026-12-11T06:00:00Z"

POS = {"positionId": "pos-1", "side": "BUY", "qty": "0.01",
       "avgOpenPrice": 95000.0, "leverage": 5, "marginMode": "CROSS",
       "unrealizedPNL": "0"}
HISTORY_TP = {"positionId": "pos-1", "closePrice": "99000",
              "realizedPNL": "39.5"}


def ms(hour, minute=0):
    return str(int(dt.datetime(2026, 12, 11, hour, minute,
                               tzinfo=UTC).timestamp() * 1000))


def in_trade(**kw):
    s = {"id": "s", "venue": "bitunix", "symbol": "BTCUSDT",
         "direction": "long", "timeframe": "4h", "trigger_price": 94000.0,
         "status": "in_trade", "target": 99000.0, "stop": "none",
         "exit": {"price": 93000.0, "timeframe": "30m"},
         "size": 0.01, "size_unit": "BTC", "entry_price": 95000.0,
         "position_id": "pos-1", "watermarks": {"30m": WM},
         "created": "2026-12-10T09:00:00-08:00", "max_wait": "2 days",
         "category": "reps"}
    s.update(kw)
    return s


def partial(**kw):
    s = in_trade(status="watching", limit_price=95000.0,
                 order_id="ord-1", filled_qty=0.004, size=0.01)
    s.pop("trigger_price")
    s.update(kw)
    return s


def out(trigger_open, exit_open, trigger_tf="4h", exit_tf="30m", **kw):
    """Checker output in the ADR-0031 shape."""
    o = {"status": "no_trigger", "close": 95500.0, "now_price": 95500.0,
         # The placement guard ages this against the real clock.
         "now_price_asof": dt.datetime.now(UTC).strftime(
             "%Y-%m-%dT%H:%M:%SZ"),
         "timeframe": trigger_tf, "evaluated_bar": None,
         "newest_closed_bar": {"timeframe": trigger_tf,
                               "open_utc": trigger_open, "close": 95500.0},
         "watermark": {"trigger": {"timeframe": trigger_tf,
                                   "newest_open_utc": trigger_open}}}
    if exit_open is not None:
        o.update(exit_hit=False, exit_close=95500.0, exit_timeframe=exit_tf,
                 exit_newest_bar={"timeframe": exit_tf,
                                  "open_utc": exit_open, "close": 95500.0})
        o["watermark"]["exit"] = {"timeframe": exit_tf,
                                  "newest_open_utc": exit_open}
    o.update(kw)
    return o


class FakeVenueClient:
    def bitunix_signer(self, *a, **k):
        return {"code": 0, "data": {}}


class RoleProbeTests(unittest.TestCase):
    """Health probes every timeframe a setup needs, by role."""

    def check(self, setups, outputs, synth=None):
        with tempfile.TemporaryDirectory() as tmp:
            paths = []
            for s in setups:
                p = os.path.join(tmp, s["id"] + ".json")
                with open(p, "w") as f:
                    json.dump(s, f)
                paths.append(p)
            queues = {k: list(v) if isinstance(v, list) else [v]
                      for k, v in outputs.items()}
            self.probed, self.sleeps, self.synth_calls = [], [], []

            def run(path, checker_mock=None):
                sid = os.path.basename(path)[:-5]
                self.probed.append(sid)
                q = queues[sid]
                return q.pop(0) if len(q) > 1 else q[0]

            def synth_bars(path, timeframe):
                self.synth_calls.append(timeframe)
                if synth is None:
                    raise RuntimeError("no synthesis")
                return synth(timeframe)

            with mock.patch.object(health, "_retry_sleep",
                                   side_effect=self.sleeps.append), \
                    mock.patch.object(health, "_synthesis_probe_bars",
                                      side_effect=synth_bars), \
                    mock.patch.object(health.checker_runner, "run_checker",
                                      side_effect=run):
                return health.check_connectivity(
                    NOW, {"bitunix": paths, "ibkr": []},
                    checker_cache={}, ibkr_paused=True, state_dir=tmp,
                    venue_client=FakeVenueClient())["bitunix"]

    def test_in_trade_stale_exit_blinds_exit_timeframe(self):
        vs = self.check([in_trade()], {"s": out(FRESH["4h"], STALE["30m"])})
        self.assertEqual(vs.stale_timeframes, {"30m"})
        self.assertIn("30m newest closed bar 06:30 UTC", vs.detail)

    def test_in_trade_ignores_stale_trigger(self):
        vs = self.check([in_trade()], {"s": out(STALE["4h"], FRESH["30m"])})
        self.assertEqual((vs.status, vs.stale_timeframes), ("ok", set()))
        self.assertEqual(self.sleeps, [])

    def test_in_trade_without_exit_probes_trigger(self):
        vs = self.check([in_trade(exit=None)],
                        {"s": out(STALE["4h"], None)})
        self.assertEqual(vs.stale_timeframes, {"4h"})

    def test_watching_probes_trigger_only(self):
        vs = self.check([in_trade(status="watching")],
                        {"s": out(FRESH["4h"], STALE["30m"])})
        self.assertEqual(vs.status, "ok")

    def test_partial_probes_both_roles(self):
        vs = self.check([partial()], {"s": out(FRESH["4h"], STALE["30m"])})
        self.assertEqual(vs.stale_timeframes, {"30m"})
        vs = self.check([partial()], {"s": out(STALE["4h"], FRESH["30m"])})
        self.assertEqual(vs.stale_timeframes, {"4h"})
        vs = self.check([partial()], {"s": out(FRESH["4h"], FRESH["30m"])})
        self.assertEqual(vs.status, "ok")
        self.assertEqual(self.probed, ["s"], "one checker run, two roles")

    def test_fresh_trigger_role_does_not_mask_stale_exit_role(self):
        watcher = in_trade(id="a", status="watching", timeframe="30m",
                           exit=None)
        vs = self.check(
            [watcher, in_trade()],
            {"a": out(FRESH["30m"], None, trigger_tf="30m"),
             "s": out(FRESH["4h"], STALE["30m"])})
        self.assertEqual(vs.stale_timeframes, {"30m"})

    def test_one_stale_timeframe_backs_off_once(self):
        watcher = in_trade(id="a", status="watching", timeframe="30m",
                           exit=None)
        self.check([watcher, in_trade()],
                   {"a": out(STALE["30m"], None, trigger_tf="30m"),
                    "s": out(FRESH["4h"], STALE["30m"])})
        self.assertEqual(sum(self.sleeps), 62)

    def test_exit_role_recovers_on_retry(self):
        vs = self.check([in_trade()], {"s": [
            out(FRESH["4h"], STALE["30m"]), out(FRESH["4h"], FRESH["30m"])]})
        self.assertEqual(vs.status, "ok")
        self.assertEqual(self.sleeps, [2])

    def test_exit_role_recovers_on_synthesis(self):
        stale = out(FRESH["4h"], STALE["30m"])
        vs = self.check(
            [in_trade()],
            {"s": [stale] * 6 + [out(FRESH["4h"], FRESH["30m"])]},
            synth=lambda tf: [{"open_utc": store.parse_iso(FRESH[tf])}])
        self.assertEqual(self.synth_calls, ["30m"])
        self.assertEqual(vs.status, "ok")

    def test_undeterminable_exit_bar_is_not_called_fresh(self):
        o = out(FRESH["4h"], FRESH["30m"])
        del o["exit_newest_bar"]
        vs = self.check([in_trade()], {"s": o})
        self.assertEqual(vs.stale_timeframes, {"30m"})
        self.assertIn("cannot be determined", vs.detail)


class RunCase(unittest.TestCase):
    def run_monitor(self, setup, output, broker, force_down=None):
        tmp = tempfile.mkdtemp(prefix="tpt-exitcov-")
        sdir = os.path.join(tmp, "setups", "bitunix", "setups")
        os.makedirs(sdir)
        os.makedirs(os.path.join(tmp, "setups", "ibkr", "setups"))
        path = os.path.join(sdir, "s.json")
        with open(path, "w") as f:
            json.dump(setup, f)
        flag = os.path.join(tmp, "ignore-ibkr")
        open(flag, "w").close()
        outdir = os.path.join(tmp, "out")
        with mock.patch.object(monitor, "_BROKER_MOCK",
                               {"bitunix": broker}), \
                mock.patch.object(health, "_synthesis_probe_bars",
                                  side_effect=RuntimeError("none")):
            self.handoff = monitor.run(
                NOW, dry_run=False,
                setup_dir=os.path.join(tmp, "setups"), out_dir=outdir,
                ignore_ibkr_file=flag, force_down=force_down,
                bitunix_defaults_file=os.path.join(tmp, "none"),
                checker_mock={"s": output},
                venue_mock={"GET /api/v1/futures/account": {
                    "code": 0, "data": {"marginCoin": "USDT"}}})
        self.archived = not os.path.exists(path)
        if self.archived:
            path = os.path.join(sdir, "completed", "s.json")
        with open(path) as f:
            return json.load(f)


HIT = dict(exit_hit=True, exit_close=92000.0)


class BlockByRoleTests(RunCase):
    def test_stale_trigger_still_fires_fresh_exit(self):
        broker = FakeBroker("bitunix", positions=[POS],
                            close_fill=(92000.0, -30.0))
        s = self.run_monitor(
            in_trade(), out(STALE["4h"], FRESH["30m"], **HIT), broker)
        self.assertEqual(s["status"], "closed_exit")
        self.assertIn("close_market", broker.names())

    def test_live_with_fresh_exit_is_verified(self):
        # A second reader's stale 4h must not mark this one unverified.
        ctx = ctx_for(in_trade(), FakeBroker("bitunix"), NOW)
        vs = ctx.venues["bitunix"]
        vs.status, vs.stale_timeframes = "blind", {"4h"}
        load_lib("report").collect_live(
            ctx, in_trade(), "bitunix", out(STALE["4h"], FRESH["30m"]), 0)
        self.assertFalse(ctx.live[-1]["unverified"])

    def test_stale_exit_never_fires_exit(self):
        broker = FakeBroker("bitunix", positions=[POS])
        s = self.run_monitor(
            in_trade(), out(FRESH["4h"], STALE["30m"], **HIT), broker)
        self.assertEqual(s["status"], "in_trade")
        self.assertNotIn("close_market", broker.names())
        self.assertEqual(s["watermarks"], {"30m": WM})
        self.assertIn("**ERROR:** BTC long", self.handoff["report"])
        self.assertIn("Bar feed stale, exit not checked",
                      self.handoff["report"])

    def partial_broker(self):
        return FakeBroker(
            "bitunix", positions=[dict(POS, qty="0.004")],
            order_details={"ord-1": {"status": "PART_FILLED",
                                     "qty": "0.01", "tradeQty": "0.004"}},
            close_fill=(92000.0, -12.0))

    def test_partial_stale_trigger_still_manages_exit(self):
        broker = self.partial_broker()
        s = self.run_monitor(
            partial(), out(STALE["4h"], FRESH["30m"], **HIT), broker)
        self.assertEqual(s["status"], "closed_exit")
        self.assertIn(("close_market", "pos-1", "0.004"), broker.calls)

    def test_partial_stale_trigger_never_places_or_moves(self):
        broker = self.partial_broker()
        setup = partial(line_limit={
            "anchor1": {"time_utc": "2026-12-01 00:00", "price": 90000.0},
            "anchor2": {"time_utc": "2026-12-02 00:00", "price": 91000.0},
            "log_slope_per_bar": 0.0018},
            chart_feed="BITUNIX:BTCUSDT", line_limit_price=95000.0)
        setup.pop("limit_price")
        s = self.run_monitor(
            setup, out(STALE["4h"], FRESH["30m"],
                       line_limit_price=96000.0), broker)
        self.assertEqual((s["status"], self.handoff["errors"]),
                         ("watching", []))
        self.assertEqual(s["watermarks"]["30m"], FRESH["30m"],
                         "the exit was evaluated")
        for call in ("place_limit", "place_market", "cancel_order"):
            self.assertNotIn(call, broker.names())

    def test_partial_stale_exit_keeps_entry_side_only(self):
        broker = self.partial_broker()
        s = self.run_monitor(
            partial(), out(FRESH["4h"], STALE["30m"], **HIT), broker)
        self.assertEqual(s["status"], "watching")
        self.assertIn(("order_detail", "ord-1"), broker.calls)
        self.assertNotIn("close_market", broker.names())
        self.assertEqual(s["watermarks"], {"30m": WM})


class BlindCloseCheckTests(RunCase):
    BLIND = out(FRESH["4h"], STALE["30m"], **HIT)

    def test_tp_closed_while_blind_archives(self):
        broker = FakeBroker("bitunix", history=[HISTORY_TP])
        s = self.run_monitor(in_trade(), self.BLIND, broker)
        self.assertEqual(s["status"], "closed_tp")
        self.assertEqual(s["realized_pnl"], 39.5)
        self.assertTrue(self.archived)
        self.assertEqual(self.handoff["errors"], [])
        self.assertNotIn("close_market", broker.names())

    def test_stale_exit_hit_never_attributes_the_close(self):
        broker = FakeBroker("bitunix", history=[
            dict(HISTORY_TP, closePrice="97000")])
        s = self.run_monitor(in_trade(), self.BLIND, broker)
        self.assertEqual(s["status"], "closed_other")

    def test_open_position_stays_listed_without_checker(self):
        broker = FakeBroker("bitunix", positions=[POS])
        ctx = ctx_for(in_trade(), broker, NOW)
        s = in_trade()
        with mock.patch.object(monitor.checker_runner, "run_checker",
                               side_effect=AssertionError("checker ran")):
            self.assertEqual(monitor.process_setup(
                ctx, s, "x.json", blind=True), "in_trade")
        self.assertEqual(broker.names(), ["positions"])
        self.assertEqual(s, in_trade())
        self.assertEqual(ctx.errors, [])

    def test_unreadable_close_flags_and_stays_listed(self):
        broker = FakeBroker("bitunix")  # gone, and not in history
        s = self.run_monitor(in_trade(), self.BLIND, broker)
        self.assertEqual(s, in_trade())
        self.assertIn("NEEDS AGENT", self.handoff["errors"][0]["detail"])
        self.assertIn("**ERROR:** BTC long", self.handoff["report"])
        self.assertIn("Bar feed stale, exit not checked",
                      self.handoff["report"])

    def test_offline_reads_nothing(self):
        broker = FakeBroker("bitunix", history=[HISTORY_TP])
        s = self.run_monitor(in_trade(), self.BLIND, broker,
                             force_down="bitunix")
        self.assertEqual(s["status"], "in_trade")
        self.assertEqual(broker.calls, [])

    def test_ibkr_blind_reads_nothing(self):
        broker = FakeBroker("ibkr")
        s = in_trade(venue="ibkr", symbol="MES", size=1)
        ctx = ctx_for(s, broker, NOW)
        self.assertEqual(monitor.process_setup(
            ctx, s, "x.json", blind=True), "in_trade")
        self.assertEqual(broker.calls, [])


class AdoptedFillTests(unittest.TestCase):
    """The order filled 07:10; the next run saw it at 09:01."""

    def place(self, intent=True, row=None, **kw):
        s = in_trade(status="trigger_retry", watermarks={}, **kw)
        for key in ("position_id", "entry_price"):
            s.pop(key)
        broker = FakeBroker("bitunix", positions=[POS])
        if intent:
            s["placement_intent"] = {"kind": "market", "client_id": "s-1",
                                     "price": None, "qty": 0.01}
            broker.client_orders["s-1"] = dict({
                "orderId": "ord-9", "clientId": "s-1", "status": "FILLED",
                "qty": "0.01", "tradeQty": "0.01",
                "ctime": ms(7, 9), "mtime": ms(7, 10)}, **(row or {}))
        ctx = ctx_for(s, broker, NOW)
        tf = s["timeframe"]
        checker_out = out(FRESH[tf], FRESH["30m"], trigger_tf=tf,
                          status="trigger")
        status = entry.entry_for(s).place(ctx, s, checker_out)
        self.assertEqual(status, "in_trade")
        self.assertEqual("place_market" in broker.names(), not intent)
        return s

    def test_adopted_fill_keeps_fill_time_exit_watermark(self):
        s = self.place()
        # Newest 30m bar closed by 07:10 opened 06:30; 07:00 onward is
        # still to be walked.
        self.assertEqual(s["watermarks"]["30m"], "2026-12-11T06:30:00Z")

    def test_shared_timeframe_is_not_pushed_by_trigger_advance(self):
        s = self.place(timeframe="30m")
        self.assertEqual(s["watermarks"]["30m"], "2026-12-11T06:30:00Z")

    def test_shared_timeframe_trigger_watermark_is_not_a_fill_seed(self):
        # The stored value is the last bar the TRIGGER evaluated, before
        # the fill; the bars between it and the fill are pre-entry.
        s = in_trade(timeframe="30m", watermarks={
            "30m": "2026-12-11T05:00:00Z"})
        ctx = ctx_for(s, FakeBroker("bitunix"), NOW)
        load_lib("placement").seed_exit_watermark_for_fill(
            ctx, s, None,
            fill_time=dt.datetime(2026, 12, 11, 7, 10, tzinfo=UTC))
        self.assertEqual(s["watermarks"]["30m"], "2026-12-11T06:30:00Z")

    def test_fresh_market_entry_still_seeds_newest(self):
        s = self.place(intent=False)
        self.assertEqual(s["watermarks"],
                         {"30m": FRESH["30m"], "4h": FRESH["4h"]})


class OlderBarTests(unittest.TestCase):
    def test_older_bar_is_already_evaluated(self):
        setup = {"watermarks": {"30m": "2026-12-11T08:30:00Z"}}
        for hour, minute, status in ((8, 0, "same"), (8, 30, "same"),
                                     (9, 0, "new")):
            newest = dt.datetime(2026, 12, 11, hour, minute, tzinfo=UTC)
            self.assertEqual(checker_common.watermark_status(
                setup, "30m", newest)["status"], status)
            self.assertIs(checker_common.trigger_already_evaluated(
                setup, "30m", newest), status == "same")

    def bars(self, now, tf_minutes, n=10, close=95500.0):
        step = dt.timedelta(minutes=tf_minutes)
        return [{"open_utc": now - step * i, "open": close, "high": close,
                 "low": close, "close": close} for i in range(n)]

    def check(self, setup, feeds):
        return run_checker(BITUNIX, setup, {
            "spot_bars": lambda symbol, timeframe, limit=10,
            end_time_s=None: feeds[timeframe],
            "spot_last_price": lambda symbol: 95500.0,
            "_utcnow": lambda: NOW})

    def test_lagging_feed_does_not_refire_trigger(self):
        lagging = dt.datetime(2026, 12, 11, 8, 0, tzinfo=UTC)
        setup = in_trade(status="watching", timeframe="30m", exit=None,
                         watermarks={"30m": "2026-12-11T08:30:00Z"})
        self.assertEqual(self.check(
            setup, {"30m": self.bars(lagging, 30)})["status"], "no_trigger")

    def test_stale_trigger_bars_do_not_error_the_checker(self):
        # What the role split relies on: the exit is judged on its own
        # bars even though the trigger series is two bars behind.
        o = self.check(in_trade(), {
            "4h": self.bars(store.parse_iso(STALE["4h"]), 240),
            "30m": self.bars(store.parse_iso(FRESH["30m"]), 30,
                             close=92000.0)})
        self.assertTrue(o["exit_hit"])
        self.assertEqual(o["newest_closed_bar"]["open_utc"], STALE["4h"])
        self.assertEqual(o["exit_newest_bar"]["open_utc"], FRESH["30m"])


if __name__ == "__main__":
    unittest.main()
