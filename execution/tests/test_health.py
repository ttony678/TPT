#!/usr/bin/env python3
"""Tests for Health (lib/health.py), audit item 12.

Bar-feed freshness is probed once per distinct timeframe present on a
venue. A stale timeframe marks the venue blind for that timeframe
only: setups on fresh timeframes still process, while stale-timeframe
setups skip bar evaluation (order lifecycle still runs, Batch C
item 10) and stale-timeframe in-trade setups render ERROR
(ADR-0036). All exchange/checker calls are faked.
"""
import datetime as dt
import json
import os
import sys
import tempfile
import unittest
import unittest.mock as mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import (FakeBroker, health_checker_out,  # noqa: E402
                      load_lib, load_monitor)

monitor = load_monitor()
health = load_lib("health")
instrument = load_lib("instrument")

NOW = dt.datetime(2026, 12, 11, 3, 1, tzinfo=dt.timezone.utc)


class FakeVenueClient:
    def bitunix_signer(self, method, path, params=None, data=None,
                       timeout=30):
        return {"code": 0, "data": {"marginCoin": "USDT"}}

    def ibkr_gateway(self, method, path, data=None, timeout=30):
        return {"accounts": ["DUA190049"], "isPaper": True,
                "selectedAccount": "DUA190049"}


# At NOW (03:01 UTC): a 30m bar opened 02:30 closed 03:00 (fresh);
# opened 01:30 closed 02:00 (stale). A 1h bar opened 02:00 closed
# 03:00 (fresh); opened 00:00 closed 01:00 (stale).
FRESH_30M = health_checker_out("30m", "2026-12-11 02:30")
STALE_30M = health_checker_out("30m", "2026-12-11 01:30")
FRESH_1H = health_checker_out("1h", "2026-12-11 02:00")
STALE_1H = health_checker_out("1h", "2026-12-11 00:00")


def write_setup(directory, sid, timeframe, **kw):
    setup = {
        "id": sid, "venue": "bitunix", "symbol": "BTCUSDT",
        "direction": "long", "timeframe": timeframe,
        "status": "watching", "target": 99000.0, "stop": "none",
        "exit": None, "size": 0.01, "size_unit": "BTC",
        "created": "2026-12-10T09:00:00-08:00", "max_wait": "2 days", "category": "reps",
        "trigger_price": 95000.0,
    }
    setup.update(kw)
    path = os.path.join(directory, sid + ".json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(setup, f)
    return path


class CheckConnectivityTimeframeTests(unittest.TestCase):
    def _check(self, setups, outputs, now=NOW, synth_bars=None):
        """setups: [(sid, timeframe)]; outputs: sid -> checker output
        or a list of outputs consumed one per probe (stale-probe
        retries re-probe). Returns (venue_status, checker_cache,
        probed_paths, paths, retry_sleeps)."""
        with tempfile.TemporaryDirectory() as tmp:
            paths = []
            for item in setups:
                sid, tf = item[:2]
                kw = item[2] if len(item) > 2 else {}
                paths.append(write_setup(tmp, sid, tf, **kw))
            cache = {}
            probed = []
            sleeps = []
            queues = {sid: list(out) if isinstance(out, list) else None
                      for sid, out in outputs.items()}

            def fake_run_checker(path, checker_mock=None):
                probed.append(path)
                sid = os.path.basename(path)[:-5]
                if queues[sid] is not None:
                    return queues[sid].pop(0)
                return outputs[sid]

            synth_patch = mock.patch.object(
                health, "_synthesis_probe_bars",
                side_effect=synth_bars) if synth_bars is not None \
                else mock.patch.object(
                    health, "_synthesis_probe_bars",
                    side_effect=RuntimeError("no synthesis in test"))
            with mock.patch.object(health, "DEFAULT_HIDDEN", tmp), \
                    mock.patch.object(health, "_retry_sleep",
                                      side_effect=sleeps.append), \
                    synth_patch, \
                    mock.patch.object(health.checker_runner, "run_checker",
                                      side_effect=fake_run_checker):
                venues = health.check_connectivity(
                    now, {"bitunix": paths, "ibkr": []},
                    checker_cache=cache, ibkr_paused=True,
                    venue_client=FakeVenueClient())
            return venues["bitunix"], cache, probed, paths, sleeps

    def test_stale_30m_fresh_1h_partial_blind(self):
        vs, cache, probed, paths, sleeps = self._check(
            [("a-30m", "30m"), ("b-1h", "1h")],
            {"a-30m": STALE_30M, "b-1h": FRESH_1H})
        self.assertEqual(vs.status, "blind")
        self.assertEqual(vs.stale_timeframes, {"30m"})
        self.assertIn("30m", vs.detail)
        self.assertTrue(vs.blocks_timeframe("30m"))
        self.assertFalse(vs.blocks_timeframe("1h"))
        # Both probes ran (the stale 30m probe retried to its bound
        # first) and both results are cached for the loop.
        self.assertEqual(probed, [paths[0]] * 6 + [paths[1]])
        self.assertEqual(sleeps, [2, 4, 8, 16, 32])
        self.assertEqual(set(cache), set(paths))

    def test_fresh_30m_stale_1h_partial_blind(self):
        vs, _cache, _probed, _paths, _sleeps = self._check(
            [("a-30m", "30m"), ("b-1h", "1h")],
            {"a-30m": FRESH_30M, "b-1h": STALE_1H})
        self.assertEqual(vs.status, "blind")
        self.assertEqual(vs.stale_timeframes, {"1h"})
        self.assertFalse(vs.blocks_timeframe("30m"))
        self.assertTrue(vs.blocks_timeframe("1h"))

    def test_all_timeframes_fresh_ok(self):
        vs, _cache, _probed, _paths, _sleeps = self._check(
            [("a-30m", "30m"), ("b-1h", "1h")],
            {"a-30m": FRESH_30M, "b-1h": FRESH_1H})
        self.assertEqual(vs.status, "ok")
        self.assertEqual(vs.stale_timeframes, set())
        self.assertFalse(vs.blocks_timeframe("30m"))
        self.assertFalse(vs.blocks_timeframe("1h"))

    def test_single_timeframe_unchanged(self):
        vs, _cache, probed, paths, sleeps = self._check(
            [("a-30m", "30m")], {"a-30m": STALE_30M})
        self.assertEqual(vs.status, "blind")
        self.assertEqual(vs.stale_timeframes, {"30m"})
        self.assertEqual(probed, paths * 6)

        vs, _cache, _probed, _paths, _sleeps = self._check(
            [("a-30m", "30m")], {"a-30m": FRESH_30M})
        self.assertEqual(vs.status, "ok")
        self.assertEqual(vs.stale_timeframes, set())

    def test_terminal_setup_does_not_blind_timeframe(self):
        vs, _cache, probed, paths, sleeps = self._check(
            [("a-closed", "30m", {"status": "closed_tp"}),
             ("b-1h", "1h")],
            {"b-1h": FRESH_1H})
        self.assertEqual(vs.status, "ok")
        self.assertEqual(vs.stale_timeframes, set())
        self.assertEqual(probed, [paths[1]])

    def test_one_probe_per_distinct_timeframe(self):
        vs, cache, probed, paths, sleeps = self._check(
            [("a-30m", "30m"), ("b-30m", "30m"), ("c-1h", "1h"),
             ("d-1h", "1h")],
            {"a-30m": FRESH_30M, "c-1h": FRESH_1H})
        self.assertEqual(vs.status, "ok")
        # Only the first setup of each timeframe is probed/cached.
        self.assertEqual(probed, [paths[0], paths[2]])
        self.assertEqual(set(cache), {paths[0], paths[2]})

    def test_stale_probe_recovers_on_retry_dec22_eth_4h(self):
        # Dec 22, 2026 00:01 PT (08:01 UTC): ETH 4h closed 1453.01
        # over the 1448.02 trigger at midnight PT, but the probe's
        # newest closed bar was still the 00:00 UTC open (241 min
        # old), so 4h went blind and the setup skipped the run. The
        # bar published moments later. A stale probe must retry the
        # fetch and recover instead of blinding the timeframe.
        now = dt.datetime(2026, 12, 22, 8, 1, tzinfo=dt.timezone.utc)
        stale = health_checker_out("4h", "2026-12-22 00:00")
        fresh = health_checker_out("4h", "2026-12-22 04:00",
                                   now_price=1453.01)
        vs, cache, probed, paths, sleeps = self._check(
            [("eth-long-4h", "4h", {"symbol": "ETHUSDT",
                                    "trigger_price": 1448.02})],
            {"eth-long-4h": [stale, fresh]}, now=now)
        self.assertEqual(vs.status, "ok")
        self.assertEqual(vs.stale_timeframes, set())
        self.assertFalse(vs.blocks_timeframe("4h"))
        self.assertEqual(sleeps, [2])
        self.assertEqual(probed, paths * 2)
        # The fresh retry replaces the cached probe, so the setup
        # loop evaluates the bar that just published.
        self.assertIs(cache[paths[0]], fresh)
        self.assertIn("recovered after 1 stale-probe retry", vs.detail)

    def test_stale_probe_retry_is_bounded_exponential(self):
        # A feed that stays stale blinds after the bounded backoff:
        # five retries, delays doubling 2/4/8/16/32 (62s total),
        # then blind exactly as before.
        vs, _cache, probed, paths, sleeps = self._check(
            [("a-30m", "30m")], {"a-30m": STALE_30M})
        self.assertEqual(vs.status, "blind")
        self.assertEqual(vs.stale_timeframes, {"30m"})
        self.assertEqual(sleeps, [2, 4, 8, 16, 32])
        self.assertEqual(sum(sleeps), 62)
        self.assertEqual(probed, paths * 6)
        self.assertIn("after 5 retries", vs.detail)

    def test_probe_reads_newest_bar_not_eval_bar_dec22_0017(self):
        # Dec 22, 2026 00:17 PT (08:17 UTC): still blind after the
        # retries, probe newest closed read 00:00 UTC (257 min
        # old). closed_bar_utc is the EVALUATED bar (the creation
        # bar when it triggered first), not the newest fetched
        # bar; the bar identity carries the newest bar, synthesis
        # included. A fresh identity with a stale eval bar is a
        # fresh feed: ok, no retries.
        now = dt.datetime(2026, 12, 22, 8, 17, tzinfo=dt.timezone.utc)
        out = health_checker_out(
            "4h", "2026-12-22 00:00",
            bar={"timeframe": "4h",
                 "open_utc": "2026-12-22T04:00:00Z"},
            bars=[{"open_utc": "2026-12-22T04:00:00Z",
                   "close": 1453.01}])
        vs, cache, probed, paths, sleeps = self._check(
            [("eth-long-4h", "4h", {"symbol": "ETHUSDT",
                                    "trigger_price": 1448.02})],
            {"eth-long-4h": out}, now=now)
        self.assertEqual(vs.status, "ok")
        self.assertEqual(vs.stale_timeframes, set())
        self.assertEqual(sleeps, [])
        self.assertEqual(probed, paths)
        self.assertIs(cache[paths[0]], out)

    def test_probe_synthesis_stale_native_fresh_subbars(self):
        # Exact Dec 22 shape through the real synthesis: native 4h
        # history stale (newest closed one interval behind), every
        # 30m sub-bar of the missing window present and closed.
        # The checker probe stays stale through all retries; the
        # health probe then reads the same synthesis/source
        # directly, sees the fresh synthesized bar, re-runs the
        # checker once, and un-blinds with the fresh probe cached.
        inst = instrument.CryptoInstrument("ETHUSDT", "spot")
        expected = inst.newest_closed_bar_open(
            dt.datetime.now(dt.timezone.utc), "4h")
        now = expected + dt.timedelta(hours=4, minutes=17)
        native = [{"open_utc": expected - dt.timedelta(hours=4),
                   "open": 1400.0, "high": 1440.0, "low": 1390.0,
                   "close": 1448.02}]
        subs = [{"open_utc": expected + dt.timedelta(minutes=30 * i),
                 "open": 1448.02 + i, "high": 1460.0 + i,
                 "low": 1440.0 + i, "close": 1453.01 + i}
                for i in range(8)]

        class Feed:
            @staticmethod
            def spot_bars(sym, tf, limit=10, end_time_s=None):
                return list(reversed(subs)) if tf == "30m" \
                    else list(native)

            spot_last_price = staticmethod(lambda sym: 1453.01)

        def synth_bars(path, timeframe):
            return instrument.CryptoInstrument(
                "ETHUSDT", "spot", feed=Feed).fetch_bars(
                    timeframe, limit=10)

        # The synthesis itself: stale native + fresh sub-bars
        # aggregates the missing newest closed bar exactly.
        bars = synth_bars("unused", "4h")
        self.assertEqual(bars[0]["open_utc"], expected)
        self.assertEqual(bars[0]["close"], 1460.01)
        self.assertEqual(bars[1:], native)

        stale = health_checker_out(
            "4h", (expected - dt.timedelta(hours=4)).strftime(
                "%Y-%m-%d %H:%M"))
        fresh = health_checker_out(
            "4h", expected.strftime("%Y-%m-%d %H:%M"),
            now_price=1453.01)
        vs, cache, probed, paths, sleeps = self._check(
            [("eth-long-4h", "4h", {"symbol": "ETHUSDT",
                                    "trigger_price": 1448.02})],
            {"eth-long-4h": [stale] * 6 + [fresh]},
            now=now, synth_bars=synth_bars)
        self.assertEqual(vs.status, "ok")
        self.assertEqual(vs.stale_timeframes, set())
        self.assertFalse(vs.blocks_timeframe("4h"))
        self.assertEqual(sleeps, [2, 4, 8, 16, 32])
        # Initial probe + 5 retries + 1 synthesis-refresh re-run.
        self.assertEqual(probed, paths * 7)
        self.assertIs(cache[paths[0]], fresh)
        self.assertIn("recovered via synthesized closed bar",
                      vs.detail)

    def test_probe_synthesis_still_stale_stays_blind(self):
        # Synthesis is not a guess: incomplete/stale direct fetch
        # keeps the blind verdict and does not re-run the checker.
        now = dt.datetime(2026, 12, 22, 8, 17, tzinfo=dt.timezone.utc)
        stale = health_checker_out("4h", "2026-12-22 00:00")
        vs, _cache, probed, paths, sleeps = self._check(
            [("eth-long-4h", "4h", {"symbol": "ETHUSDT",
                                    "trigger_price": 1448.02})],
            {"eth-long-4h": stale}, now=now,
            synth_bars=lambda path, tf: [{
                "open_utc": dt.datetime(2026, 12, 22, 0, 0,
                                        tzinfo=dt.timezone.utc),
                "open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5}])
        self.assertEqual(vs.status, "blind")
        self.assertEqual(vs.stale_timeframes, {"4h"})
        self.assertEqual(probed, paths * 6)
        self.assertIn("257 min old after 5 retries", vs.detail)


class PartialBlindMonitorRunTests(unittest.TestCase):
    def test_fresh_timeframe_processes_stale_timeframe_skips(self):
        with tempfile.TemporaryDirectory() as tmp:
            setup_dir = os.path.join(tmp, "setups")
            out_dir = os.path.join(tmp, "out")
            bitunix_dir = os.path.join(setup_dir, "bitunix", "setups")
            ibkr_dir = os.path.join(setup_dir, "ibkr", "setups")
            os.makedirs(bitunix_dir)
            os.makedirs(ibkr_dir)
            write_setup(bitunix_dir, "a-stale-wait", "30m")
            write_setup(bitunix_dir, "b-fresh-wait", "1h",
                        symbol="ETHUSDT", trigger_price=3100.0, size=1.0,
                        target=4000.0)
            write_setup(bitunix_dir, "c-stale-live", "30m",
                        symbol="SOLUSDT", status="in_trade",
                        position_id="pos-c", entry_price=100.0, size=1.0,
                        target=120.0)
            write_setup(bitunix_dir, "d-fresh-live", "1h",
                        symbol="XRPUSDT", status="in_trade",
                        position_id="pos-d", entry_price=0.8, size=64,
                        target=0.9,
                        exit={"price": 0.7, "timeframe": "1h"},
                        watermarks={})
            checker_mock = {
                "a-stale-wait": health_checker_out("30m", "2026-12-11 01:30",
                                            now_price=90000.0),
                "b-fresh-wait": health_checker_out("1h", "2026-12-11 02:00",
                                            now_price=3000.0),
                "c-stale-live": health_checker_out("30m", "2026-12-11 01:30",
                                            now_price=110.0,
                                            exit_hit=False),
                "d-fresh-live": health_checker_out("1h", "2026-12-11 02:00",
                                            now_price=0.82,
                                            exit_hit=False),
            }
            fb = FakeBroker("bitunix", positions=[{
                "positionId": "pos-d", "avgOpenPrice": 0.8, "qty": "64",
                "side": "BUY", "unrealizedPNL": 1.28, "leverage": 5,
                "marginMode": "CROSS"}, {
                # Still open: the blind close check reads it (ADR-0033).
                "positionId": "pos-c", "avgOpenPrice": 100.0, "qty": "1",
                "side": "BUY", "unrealizedPNL": 10.0, "leverage": 5,
                "marginMode": "CROSS"}])
            flag = os.path.join(tmp, "ignore-ibkr")
            with open(flag, "w") as f:
                f.write("")
            hidden = os.path.join(tmp, "hidden")
            os.makedirs(hidden)
            old_brokers = monitor._BROKER_MOCK
            monitor._BROKER_MOCK = {"bitunix": fb}
            try:
                with mock.patch.object(health, "DEFAULT_HIDDEN", hidden), \
                        mock.patch.object(health, "_retry_sleep",
                                          lambda seconds: None):
                    handoff = monitor.run(
                        NOW, dry_run=True, setup_dir=setup_dir,
                        out_dir=out_dir, ignore_ibkr_file=flag,
                        bitunix_defaults_file=os.path.join(tmp, "no-defaults"),
                        checker_mock=checker_mock,
                        venue_mock={
                            "GET /api/v1/futures/account": {
                                "code": 0, "data": {"marginCoin": "USDT"}}})
            finally:
                monitor._BROKER_MOCK = old_brokers

            self.assertEqual(handoff["errors"], [])
            self.assertEqual(handoff["venue_status"]["bitunix"]["status"],
                             "blind")
            report_text = handoff["report"]
            self.assertIn("Bitunix stale", report_text)
            # Fresh 1h waiting setup processes; stale 30m waiting
            # setup is omitted, not evaluated on stale bars.
            self.assertIn("**WAIT:** ETHUSDT long @3100.0", report_text)
            self.assertNotIn("BTCUSDT long @95000", report_text)
            # Fresh 1h live setup is verified; stale 30m live setup
            # is listed in ERROR (ADR-0036).
            self.assertIn("XRPUSDT long", report_text)
            self.assertIn("**ERROR:** SOLUSDT long", report_text)
            blocks = report_text.split("\n\n")
            xrp_block = next(b for b in blocks
                             if b.startswith("**XRPUSDT long"))
            sol_block = next(b for b in blocks
                             if b.startswith("**SOLUSDT long"))
            self.assertNotIn("Unverified this run", xrp_block)
            self.assertIn("Bar feed stale, exit not checked", sol_block)
            with open(handoff["log_path"], encoding="utf-8") as f:
                log = f.read()
            self.assertIn("Connectivity: Bitunix blind (bar feed stale: "
                          "30m newest closed bar", log)
            self.assertIn("a-stale-wait.json: bar evaluation skipped "
                          "(venue bitunix blind; stale timeframe 30m); "
                          "order lifecycle still runs", log)
            self.assertIn("c-stale-live.json: bar evaluation skipped "
                          "(venue bitunix blind; stale timeframe 30m); "
                          "order lifecycle still runs", log)
            self.assertNotIn("b-fresh-wait.json: skipped", log)
            self.assertNotIn("d-fresh-live.json: skipped", log)


if __name__ == "__main__":
    unittest.main(verbosity=2)
