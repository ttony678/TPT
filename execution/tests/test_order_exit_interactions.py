#!/usr/bin/env python3
"""Where order safety (ADR-0032) meets exit coverage (ADR-0033).

Found by review of the merged batches, Dec 22, 2026:
  1. a move whose old order filled under the cancel leaves its intent
     behind; settling that intent first must not hide the fill;
  2. an adopted fill with no venue fill time must never leave the exit
     walk open to bars that closed before the entry;
  3. a CME daily exit bar from Friday is fresh all Monday;
  4. a fill found by edit repair still respects a stale exit feed.

Run from the repo root:
    python3 execution/tests/test_order_exit_interactions.py
"""
import datetime as dt
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_order_safety as tos  # noqa: E402
from _harness import FakeBroker  # noqa: E402

monitor, placement, ter, tp = tos.monitor, tos.placement, tos.ter, tos.tp
NOW, UTC = tos.NOW, dt.timezone.utc
import health  # noqa: E402


def stamp(s, tf):
    raw = (s.get("watermarks") or {}).get(tf)
    return raw and dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))


class StaleMoveIntentTests(unittest.TestCase):
    """The old order is still recorded, so the cancel never took and
    no replacement was placed: the recorded order is the truth."""

    def moved(self, **over):
        s = ter.ll_setup(order_id="old", line_limit_price=47000.0,
                         placement_intent=tos.intent("move_limit", 47200.0),
                         placement_seq=1)
        s.update(over)
        return s

    def broker(self, status, traded, positions):
        return FakeBroker(positions=positions, order_details={
            "old": {"orderId": "old", "status": status, "qty": "0.02",
                    "tradeQty": traded}})

    def test_old_order_filled_is_in_trade(self):
        for over in ({}, {"created": tos.EXPIRED}):
            for blind in (False, True):
                with self.subTest(over=over, blind=blind):
                    s = self.moved(**over)
                    fb = self.broker("FILLED", "0.02",
                                     [tos.pos(avg=47000.0)])
                    new, _ctx = tos.process(s, fb, blind=blind)
                    self.assertEqual(new, "in_trade")
                    self.assertEqual(s["order_id"], "old")
                    self.assertEqual(s["position_id"], "pos-1")
                    self.assertNotIn("placement_intent", s)
                    self.assertNotIn("place_limit", fb.names())

    def test_old_order_partly_filled_and_resting_is_not_ambiguous(self):
        s = self.moved(filled_qty=0.008, position_id="pos-1",
                       entry_price=47000.0)
        fb = self.broker("PART_FILLED", "0.008",
                         [tos.pos("0.008", avg=47000.0)])
        new, _ctx = tos.process(s, fb, blind=True)
        self.assertEqual(new, "in_trade")
        self.assertEqual(s["order_id"], "old")
        self.assertNotIn("placement_intent", s)

    def test_repair_sees_the_old_fill_too(self):
        s = self.moved(pending_op={
            "kind": "move_limit", "from": 47000.0, "to": 47200.0,
            "recorded_at": "2026-12-09T04:00:00-08:00"})
        fb = self.broker("FILLED", "0.02", [tos.pos(avg=47000.0)])
        self.assertIsNotNone(
            placement.reconcile_placement_intent(
                tp.ctx_with(fb, setup=s), s))
        self.assertEqual(s["position_id"], "pos-1")


class AdoptedFillSeedTests(unittest.TestCase):
    """No venue fill time: the walk starts at the submission."""

    def adopt(self, order, flags=0, **intent_over):
        it = tos.intent("market")
        it.update(intent_over)
        s = ter.line_setup(timeframe="30m", status="trigger_retry",
                           exit={"price": 46000, "timeframe": "4h"},
                           placement_intent=it, placement_seq=1)
        fb = tos.broker_with(order, [tos.pos()])
        new, ctx = tos.process(s, fb)
        self.assertEqual(new, "in_trade")
        self.assertEqual(flags, len([
            e for e in ctx.errors
            if e["what"] == "exit watermark unseeded"]))
        return stamp(s, "4h")

    def test_walk_covers_only_bars_after_the_submission(self):
        sent = NOW - dt.timedelta(hours=9)
        for name, order in (("position only", None),
                            ("filled, no time", tos.row("FILLED", "0.02"))):
            with self.subTest(case=name):
                at = self.adopt(order, submitted_at=sent.isoformat())
                self.assertLessEqual(at + dt.timedelta(hours=4), sent)
                self.assertGreater(at + dt.timedelta(hours=8), sent)

    def test_intent_from_before_the_field_starts_now(self):
        # No bound at all: still flagged NEEDS AGENT, still seeded.
        at = self.adopt(None, flags=1)
        self.assertLessEqual(at + dt.timedelta(hours=4), NOW)
        self.assertGreater(at + dt.timedelta(hours=8), NOW)

    def test_every_submission_is_stamped(self):
        s = ter.line_setup()
        ctx = tp.ctx_with(FakeBroker(), setup=s)
        it = placement.begin_placement_intent(ctx, s, "market")
        self.assertEqual(
            dt.datetime.fromisoformat(it["submitted_at"]),
            ctx.now)


class CmeWeekendTests(unittest.TestCase):
    def test_every_exit_timeframe_steps_back_over_the_weekend(self):
        # Sunday 18:20 ET: Friday's last bar is still the newest.
        now = dt.datetime(2026, 12, 13, 23, 20, tzinfo=UTC)
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "mes.json")
            with open(p, "w") as f:
                json.dump({"id": "mes", "venue": "ibkr",
                           "symbol": "MES"}, f)
            friday = dt.datetime(2026, 12, 11, 22, tzinfo=UTC)
            for tf, hours in (("30m", 0.5), ("1h", 1), ("4h", 4)):
                with self.subTest(timeframe=tf):
                    last = friday - dt.timedelta(minutes=1)
                    inst = health.instrument_api.instrument_for(
                        {"venue": "ibkr", "symbol": "MES"})
                    newest = inst.current_bar_open(last, tf)
                    self.assertTrue(health._newest_in_session(
                        now, tf, p, newest))
                    self.assertFalse(health._newest_in_session(
                        now, tf, p, newest - dt.timedelta(hours=hours)))


class CmeDailyExitTests(unittest.TestCase):
    MONDAY = dt.datetime(2026, 12, 14, 15, 5, tzinfo=UTC)

    def status(self, exit_open):
        s = ter.limit_setup(
            id="mes", venue="ibkr", symbol="MES", timeframe="1h",
            status="in_trade", order_id="e",
            exit={"price": 7000, "timeframe": "1d"})

        def ref(tf, o):
            return {"timeframe": tf, "open_utc": o, "close": 7100.0}
        out = {"status": "no_trigger", "evaluated_bar": None,
               "newest_closed_bar": ref("1h", "2026-12-14T14:00:00Z"),
               "exit_newest_bar": ref("1d", exit_open)}

        class Venue:
            def ibkr_gateway(self, *a, **k):
                return {"accounts": ["DU1"], "isPaper": True}

            def bitunix_signer(self, *a, **k):
                return {}
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "mes.json")
            with open(p, "w") as f:
                json.dump(s, f)
            return health.check_connectivity(
                self.MONDAY, {"ibkr": [p], "bitunix": []},
                checker_cache={}, venue_client=Venue(),
                checker_mock={"mes": out}, state_dir=d)["ibkr"]

    def test_fridays_bar_is_fresh_on_monday(self):
        self.assertEqual(self.status("2026-12-10T23:00:00Z").status, "ok")

    def test_an_older_bar_is_still_stale(self):
        self.assertEqual(
            self.status("2026-12-09T23:00:00Z").stale_timeframes, {"1d"})


class RepairFillExitFeedTests(unittest.TestCase):
    def test_repair_fill_never_exits_on_stale_exit_bars(self):
        for exit_blind, want in ((True, "in_trade"),
                                 (False, "closed_exit")):
            with self.subTest(exit_blind=exit_blind):
                s = ter.limit_setup(
                    order_id="old", filled_qty=0.01, position_id="pos-1",
                    entry_price=47000.0,
                    watermarks={"1d": "2026-12-07T00:00:00Z"},
                    pending_op={"kind": "move_limit", "from": 47000.0,
                                "to": 47000.0,
                                "recorded_at":
                                    "2026-12-09T04:00:00-08:00"})
                fb = FakeBroker(
                    positions=[tos.pos(avg=47000.0)],
                    order_details={"old": tos.row("FILLED", "0.02")},
                    close_fill=(45000.0, -1.0))

                def fail(*a, **k):
                    raise RuntimeError("tpsl read failed")
                fb.pending_tpsl = fail
                out = ter.checker_out("no_trigger", 47100.0)
                out.update(exit_hit=True, exit_close=45000.0)
                ctx = tp.ctx_with(fb, setup=s, checker_mock={s["id"]: out})
                self.assertEqual(monitor.process_setup(
                    ctx, s, ctx.setup_paths[s["id"]],
                    exit_blind=exit_blind), want)
                self.assertEqual("close_market" in fb.names(),
                                 want == "closed_exit")

    def test_unprobed_exit_feed_waits_one_run(self):
        # No partial held: nobody probed the exit feed, so
        # exit_blind=False does not mean fresh.
        for blind in (True, False):
            with self.subTest(blind=blind):
                s = ter.limit_setup(
                    order_id="old",
                    pending_op={"kind": "move_limit", "from": 47000.0,
                                "to": 47000.0,
                                "recorded_at":
                                    "2026-12-09T04:00:00-08:00"})
                fb = FakeBroker(
                    positions=[tos.pos(avg=47000.0)],
                    order_details={"old": tos.row("FILLED", "0.02")})

                def fail(*a, **k):
                    raise RuntimeError("tpsl read failed")
                fb.pending_tpsl = fail
                out = ter.checker_out("no_trigger", 47100.0)
                out.update(exit_hit=True, exit_close=45000.0)
                ctx = tp.ctx_with(fb, setup=s, checker_mock={s["id"]: out})
                self.assertEqual(monitor.process_setup(
                    ctx, s, ctx.setup_paths[s["id"]], blind=blind,
                    exit_blind=False), "in_trade")
                self.assertNotIn("close_market", fb.names())


if __name__ == "__main__":
    unittest.main()
