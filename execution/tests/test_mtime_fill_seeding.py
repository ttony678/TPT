#!/usr/bin/env python3
"""mtime fill-seeding tests (LTC live verification step 5).

Live evidence Dec 13, 2026: Bitunix order detail carries only
ctime (placement) and mtime (last modification); for a filled
limit mtime was the fill moment. order_fill_time adopts mtime
with guards; seed_exit_watermark_for_fill validates it against
detection time and the last unfilled check, falling back loudly
to the order_checked_at bound on any inconsistency. ctime is
never a fill time. A cancelled order's mtime is the cancel
time and is refused.

All venue contact is faked; no network, no live state.
"""
import datetime as dt
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, ROOT)

from _harness import FakeBroker, ctx_for, load_lib  # noqa: E402
import test_entry_refactor as ter  # noqa: E402

placement = load_lib("placement")
NOW = ter.utc(2026, 12, 11, 22, 0)


def ms(hour, minute=0):
    t = dt.datetime(2026, 12, 11, hour, minute,
                    tzinfo=dt.timezone.utc)
    return str(int(t.timestamp() * 1000))


class OrderFillTimeTest(unittest.TestCase):
    def test_mtime_is_fill_time(self):
        detail = {"status": "FILLED", "ctime": ms(0, 30),
                  "mtime": ms(1, 39)}
        self.assertEqual(placement.order_fill_time(detail),
                         ter.utc(2026, 12, 11, 1, 39))

    def test_ctime_alone_is_not_fill_time(self):
        detail = {"status": "FILLED", "ctime": ms(0, 30)}
        self.assertIsNone(placement.order_fill_time(detail))

    def test_cancelled_mtime_refused(self):
        for status in ("CANCELED", "CANCELLED", "REJECTED"):
            detail = {"status": status, "ctime": ms(0, 30),
                      "mtime": ms(3, 0)}
            self.assertIsNone(placement.order_fill_time(detail),
                              status)

    def test_mtime_before_ctime_refused(self):
        detail = {"status": "FILLED", "ctime": ms(2, 0),
                  "mtime": ms(1, 0)}
        self.assertIsNone(placement.order_fill_time(detail))

    def test_part_filled_mtime_adopted(self):
        detail = {"status": "PART_FILLED", "ctime": ms(0, 30),
                  "mtime": ms(1, 5)}
        self.assertEqual(placement.order_fill_time(detail),
                         ter.utc(2026, 12, 11, 1, 5))


class SeedBoundTest(unittest.TestCase):
    def setup(self, **kw):
        return ter.limit_setup(
            order_id="ord-1",
            exit={"price": 46000, "timeframe": "1h"}, **kw)

    def seed(self, s, detail):
        fb = FakeBroker(positions=[], order_details={})
        ctx = ctx_for(s, fb, NOW)
        stamp = placement.seed_exit_watermark_for_fill(
            ctx, s, None,
            fill_time=placement.order_fill_time(detail))
        return stamp, ctx

    def test_mtime_seeds_tighter_than_checked_bound(self):
        # Last unfilled check 00:10 would seed the 23:00 bar of
        # the prior day; fill mtime 01:39 seeds the 00:00 bar,
        # so no pre-entry bar is walked.
        s = self.setup(
            order_checked_at="2026-12-11T00:10:00+00:00")
        stamp, _ = self.seed(s, {"status": "FILLED",
                                 "ctime": ms(0, 30),
                                 "mtime": ms(1, 39)})
        self.assertEqual(stamp, "2026-12-11T00:00:00Z")
        self.assertEqual(s["watermarks"]["1h"], stamp)

    def test_future_mtime_falls_back(self):
        s = self.setup(
            order_checked_at="2026-12-11T01:10:00+00:00")
        stamp, ctx = self.seed(s, {"status": "FILLED",
                                   "ctime": ms(0, 30),
                                   "mtime": ms(23, 0)})
        self.assertEqual(stamp, "2026-12-11T00:00:00Z")
        self.assertTrue(any("after detection" in line
                            for line in ctx.log_lines))

    def test_mtime_before_last_check_falls_back(self):
        s = self.setup(
            order_checked_at="2026-12-11T02:10:00+00:00")
        stamp, ctx = self.seed(s, {"status": "FILLED",
                                   "ctime": ms(0, 30),
                                   "mtime": ms(1, 39)})
        self.assertEqual(stamp, "2026-12-11T01:00:00Z")
        self.assertTrue(any("before the last" in line
                            for line in ctx.log_lines))

    def test_no_mtime_uses_checked_bound(self):
        s = self.setup(
            order_checked_at="2026-12-11T01:10:00+00:00")
        stamp, _ = self.seed(s, {"status": "FILLED",
                                 "ctime": ms(0, 30)})
        self.assertEqual(stamp, "2026-12-11T00:00:00Z")

    def test_existing_seed_never_moves(self):
        s = self.setup(
            order_checked_at="2026-12-11T00:10:00+00:00",
            watermarks={"1h": "2026-12-10T23:00:00Z"})
        stamp, _ = self.seed(s, {"status": "FILLED",
                                 "ctime": ms(0, 30),
                                 "mtime": ms(1, 39)})
        self.assertEqual(stamp, "2026-12-10T23:00:00Z")


if __name__ == "__main__":
    unittest.main()
