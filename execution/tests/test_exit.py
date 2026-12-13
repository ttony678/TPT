#!/usr/bin/env python3
"""Tests for Exit (lib/exit.py, Dec 10, 2026 monitor split step 5) and
Position acting on it (lib/position.py).

Exit owns the exit CONDITIONS: the close-based price exit and line exit
(the checker's exit_hit verdict), and the IBKR bracket TP/SL legs (read
from their order status when the ledger is flat). Position asks Exit and
acts: close on a hit, otherwise advance the exit watermark and report
the position LIVE; a gone Bitunix position is reconciled from history
and classified TP vs SL from the fill. All Broker calls go to a fake
Broker; nothing leaves the process.

Run from the trading goal dir:
    python3 tests/test_exit.py
"""
import os
import sys
import unittest
import unittest.mock as mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import FakeBroker, inject_broker, load_monitor, make_ctx  # noqa: E402
import test_entry_refactor as ter  # noqa: E402

monitor = load_monitor()
import exit as exit_rules  # noqa: E402  (lib/exit.py)
import position as position_mgr  # noqa: E402  (lib/position.py)
import report  # noqa: E402  (lib/report.py)

NOW = ter.utc(2026, 12, 9, 13, 0)


class IBKRFake(FakeBroker):
    """The fake IBKR Broker plus the contract lookup close() uses for
    the futures multiplier."""

    def __init__(self, **kw):
        super().__init__("ibkr", **kw)

    def resolve_conid(self, ctx, symbol):
        self.calls.append(("resolve_conid", symbol))
        return "conid-1", 5


def in_trade(**kw):
    s = ter.line_setup(status="in_trade", entry_price=47000.0,
                       position_id="pos-1", order_id="ord-1")
    s.update(kw)
    return s


def ctx_for(setup, fb, out, dry_run=False):
    ctx = make_ctx(now=NOW, dry_run=dry_run)
    inject_broker(ctx, fb)
    path = "/cache/%s/setups/%s.json" % (setup["venue"], setup["id"])
    ctx.setup_paths[setup["id"]] = path
    ctx.checker_cache[path] = out
    return ctx


def out_with(exit_hit, **kw):
    o = ter.checker_out("no_trigger", 47100.0)
    o["exit_hit"] = exit_hit
    o.update(kw)
    return o


class ExitConditionTests(unittest.TestCase):
    def test_exit_kind(self):
        self.assertEqual(exit_rules.exit_kind({"exit": {"price": 1.0}}),
                         "price")
        self.assertEqual(exit_rules.exit_kind({"exit": {"line": {}}}), "line")
        self.assertIsNone(exit_rules.exit_kind({"exit": None}))
        self.assertEqual(exit_rules.exit_kind(
            {"exit": {"price": 1.0, "line": {}}}), "price")

    def test_no_hit(self):
        s = in_trade()
        for out in ({}, {"exit_hit": False}, {"exit_hit": None}):
            res = exit_rules.evaluate_exit(None, s, out)
            self.assertFalse(res.hit)
            self.assertFalse(res)
            self.assertIsNone(res.status)

    def test_price_exit_hit(self):
        s = in_trade(exit={"price": 46000, "timeframe": "1d"})
        res = exit_rules.evaluate_exit(None, s, {"exit_hit": True})
        self.assertTrue(res)
        self.assertEqual((res.leg, res.status, res.kind, res.level),
                         ("exit", "closed_exit", "price", 46000))

    def test_line_exit_hit(self):
        s = in_trade(exit={"line": ter.flat_line(), "timeframe": "30m"})
        res = exit_rules.evaluate_exit(None, s, {"exit_hit": True},
                                       {"positionId": "pos-1"})
        self.assertEqual((res.leg, res.kind, res.level), ("exit", "line", None))


class IBKRLegTests(unittest.TestCase):
    def test_tp_leg_filled(self):
        s = in_trade(venue="ibkr", tp_order_id="tp-1", stop_order_id="sl-1")
        fb = IBKRFake(order_details={
            "tp-1": {"status": "Filled", "average_price": "50000.0"}})
        res = exit_rules.evaluate_legs(None, s, fb)
        self.assertEqual((res.leg, res.status, res.price, res.level),
                         ("tp", "closed_tp", "50000.0", 50000))
        # TP first: the stop is not read when the TP filled.
        self.assertEqual(fb.calls, [("order_detail", "tp-1")])

    def test_sl_leg_filled(self):
        s = in_trade(venue="ibkr", tp_order_id="tp-1", stop_order_id="sl-1",
                     stop=45000)
        fb = IBKRFake(order_details={
            "tp-1": {"status": "Submitted"},
            "sl-1": {"status": "Filled", "average_price": "44990.0"}})
        res = exit_rules.evaluate_legs(None, s, fb)
        self.assertEqual((res.leg, res.status, res.price, res.level),
                         ("sl", "closed_other", "44990.0", 45000))

    def test_no_leg_filled_reads_both(self):
        s = in_trade(venue="ibkr", tp_order_id="tp-1", stop_order_id="sl-1")
        fb = IBKRFake()
        self.assertFalse(exit_rules.evaluate_legs(None, s, fb))
        self.assertEqual(fb.names(), ["order_detail", "order_detail"])

    def test_no_leg_ids_no_calls(self):
        fb = IBKRFake()
        self.assertFalse(exit_rules.evaluate_legs(None, in_trade(venue="ibkr"),
                                                  fb))
        self.assertEqual(fb.calls, [])

    def test_stop_none_has_no_level(self):
        s = in_trade(venue="ibkr", stop_order_id="sl-1", stop="none")
        fb = IBKRFake(order_details={
            "sl-1": {"status": "Filled", "average_price": "44000"}})
        self.assertIsNone(exit_rules.evaluate_legs(None, s, fb).level)


class PositionActsOnExitTests(unittest.TestCase):
    def test_ibkr_flat_ledger_tp_leg_closes(self):
        s = in_trade(venue="ibkr", symbol="MES", entry_price=7200.0,
                     target=7300.0, tp_order_id="tp-1", size=1)
        fb = IBKRFake(ledger={"unrealizedpnl": 0},
                      order_details={"tp-1": {"status": "Filled",
                                              "average_price": "7300.0"}})
        ctx = ctx_for(s, fb, out_with(False))
        self.assertEqual(position_mgr.manage(ctx, s), "closed_tp")
        self.assertEqual(s["close_price"], 7300.0)
        self.assertEqual(s["realized_pnl"], 500.0)
        self.assertEqual(s["close_reason"], "TP 7300 filled at 7300.0")
        self.assertEqual(ctx.exits[0]["wl"], "W")

    def test_ibkr_flat_ledger_nothing_filled_stays_open(self):
        s = in_trade(venue="ibkr", symbol="MES", tp_order_id="tp-1")
        fb = IBKRFake(ledger={"unrealizedpnl": 0})
        ctx = ctx_for(s, fb, out_with(False))
        self.assertEqual(position_mgr.manage(ctx, s), "in_trade")
        self.assertTrue(any("breakeven guard" in ln for ln in ctx.log_lines))
        self.assertEqual(ctx.live[0]["unrealized"], 0.0)

    def test_bitunix_exit_hit_closes_dry_run(self):
        s = in_trade()
        fb = FakeBroker(positions=[{"positionId": "pos-1", "qty": "0.02",
                                    "side": "BUY", "avgOpenPrice": 47000.0}])
        ctx = ctx_for(s, fb, out_with(True, exit_close=46500.0), dry_run=True)
        self.assertEqual(position_mgr.manage(ctx, s), "closed_exit")
        self.assertIn("cancel_tpsl", fb.names())
        self.assertIn(("close_market", "pos-1", "0.02"), fb.calls)
        self.assertEqual(s["close_price"], 46500.0)
        self.assertEqual(ctx.exits[0]["status"], "closed_exit")

    def test_bitunix_no_hit_advances_watermark_no_close(self):
        s = in_trade(watermarks={"1d": "2026-12-08T00:00:00Z"})
        fb = FakeBroker(positions=[{"positionId": "pos-1", "qty": "0.02",
                                    "side": "BUY", "leverage": 7}])
        ctx = ctx_for(s, fb, out_with(False))
        self.assertEqual(position_mgr.manage(ctx, s), "in_trade")
        self.assertEqual(s["watermarks"]["1d"], "2026-12-09T00:00:00Z")
        self.assertNotIn("close_market", fb.names())
        self.assertEqual(ctx.live[0]["leverage"], 7)

    def test_gone_position_classified_from_fill(self):
        s = in_trade(stop=46000, target=50000)
        fb = FakeBroker(positions=[], history=[
            {"positionId": "pos-1", "closePrice": "46010",
             "realizedPNL": "-19.8"}])
        ctx = ctx_for(s, fb, out_with(False))
        self.assertEqual(position_mgr.manage(ctx, s), "closed_other")
        self.assertEqual(s["close_reason"], "SL 46000 filled at 46010")
        self.assertEqual(s["realized_pnl"], -19.8)
        self.assertEqual(position_mgr.classify_bitunix_close(s, 49990.0)[0],
                         "closed_tp")

    def test_ibkr_exit_leg_closes_at_the_close_fill(self):
        s = in_trade(venue="ibkr", symbol="MES", entry_price=7200.0,
                     exit={"price": 7150, "timeframe": "1h"}, size=2,
                     tp_order_id="tp-1")
        fb = IBKRFake(ledger={"unrealizedpnl": -40.0},
                      close_fill=("7149.5", None))
        ctx = ctx_for(s, fb, out_with(True))
        self.assertEqual(position_mgr.manage(ctx, s), "closed_exit")
        names = fb.names()
        self.assertLess(names.index("cancel_tpsl"), names.index("close_market"))
        self.assertIn("read_close_fill", names)
        self.assertEqual(s["close_price"], 7149.5)
        self.assertEqual(s["realized_pnl"], -505.0)
        self.assertEqual(s["close_reason"], "Exit 7150 (1h) hit at 7149.5")

    def test_position_asks_exit(self):
        # Position acts on Exit's verdict, not on the raw checker field:
        # an Exit that says "hit" closes even when the checker did not.
        s = in_trade()
        fb = FakeBroker(positions=[{"positionId": "pos-1", "qty": "0.02",
                                    "side": "BUY"}])
        ctx = ctx_for(s, fb, out_with(False, close=46800.0), dry_run=True)
        forced = exit_rules.ExitResult(True, leg="exit", status="closed_exit")
        with mock.patch.object(exit_rules, "evaluate_exit",
                               return_value=forced) as spy:
            self.assertEqual(position_mgr.manage(ctx, s), "closed_exit")
        self.assertEqual(spy.call_count, 1)

    def test_incomplete_exit_evaluation_flags_and_keeps_watermark(self):
        # Audit item 9(c), in-trade side: an incomplete exit walk
        # raises SetupError (NEEDS AGENT in the handoff), closes
        # nothing, and leaves the exit watermark untouched.
        s = in_trade(watermarks={"1d": "2026-11-01T00:00:00Z"})
        fb = FakeBroker(positions=[{"positionId": "pos-1", "qty": "0.02",
                                    "side": "BUY", "leverage": 7}])
        out = out_with(False, exit_evaluation_incomplete=(
            "exit evaluation incomplete: exit watermark "
            "2026-11-01T00:00:00Z is 501 30m bars behind newest "
            "closed bar 2026-12-09T07:30:00Z; the 500-bar fetch "
            "cannot reach the first unevaluated bar (NEEDS AGENT)"))
        ctx = ctx_for(s, fb, out)
        with self.assertRaises(position_mgr.SetupError) as cm:
            position_mgr.manage(ctx, s)
        self.assertIn("NEEDS AGENT", str(cm.exception))
        self.assertEqual(s["watermarks"]["1d"], "2026-11-01T00:00:00Z")
        self.assertNotIn("close_market", fb.names())
        self.assertNotIn("cancel_tpsl", fb.names())

    def test_side_less_position_is_not_adopted(self):
        # Audit item 14(d): self-healing adoption must not adopt a
        # position row with no side, even at the exact qty.
        s = in_trade()
        s.pop("position_id")
        fb = FakeBroker(positions=[{"positionId": "pos-x", "qty": "0.02",
                                    "avgOpenPrice": 47000.0}])
        ctx = ctx_for(s, fb, out_with(False))
        with self.assertRaises(position_mgr.SetupError) as cm:
            position_mgr.manage(ctx, s)
        self.assertIn("no position found", str(cm.exception))
        self.assertNotIn("position_id", s)


class CloseOutcomeMarkerTests(unittest.TestCase):
    """Audit item 11: the monitor EXIT marker is W/L/S by the sign
    of the recorded (2-decimal) realized P&L; unknown realized P&L
    carries no marker, matching the publisher's empty outcome
    letter, and never renders as a loss."""

    def _close(self, realized, **kw):
        s = in_trade(**kw)
        ctx = make_ctx(now=NOW, dry_run=False)
        status = position_mgr.close(
            ctx, s, "closed_other", kw.get("close_price", 47000.0), {},
            realized=realized)
        self.assertEqual(status, "closed_other")
        return ctx, s

    def test_scratch_win_loss_markers(self):
        for realized, marker in ((0.0, "S"), (0.004, "S"), (-0.004, "S"),
                                 (0.01, "W"), (12.34, "W"),
                                 (-0.01, "L"), (-12.34, "L")):
            with self.subTest(realized=realized):
                ctx, s = self._close(realized)
                self.assertEqual(ctx.exits[0]["wl"], marker)
                self.assertEqual(s["realized_pnl"], round(realized, 2))
                block = report.render_block(ctx.exits[0], "exit")
                # Entry == close (47000) in this fixture, so the tag
                # percent is the unsigned 0.0% whatever the letter.
                self.assertIn("closed (%s 0.0%%) —" % marker, block)
                rendered = report.render_report(ctx)
                self.assertIn("**EXIT:** BTC long (%s 0.0%%)" % marker,
                              rendered)

    def test_unknown_realized_has_no_marker(self):
        # Unknown realized (no entry price to compute from, no
        # venue figure) carries no marker. The fill itself must
        # still be a real price: Batch H refuses recording a
        # close with close_price None outside dry-run.
        ctx, s = self._close(None, entry_price=None,
                             close_price=47000.0)
        self.assertEqual(ctx.exits[0]["wl"], "")
        self.assertIsNone(s["realized_pnl"])
        block = report.render_block(ctx.exits[0], "exit")
        self.assertIn("**BTC long closed — Bitunix**", block)
        self.assertNotIn("(L)", block)
        rendered = report.render_report(ctx)
        self.assertIn("**EXIT:** BTC long\n", rendered)
        self.assertNotIn("BTC long (L)", rendered)


class TpPriceReconciliationTests(unittest.TestCase):
    """Audit item 15: a pending TP order is identified by a tight
    relative tolerance, so representation noise still flags the
    contradictory state while a genuinely different TP price does
    not block reconciliation."""

    def _reconcile(self, tp_price):
        s = in_trade(target=0.767, symbol="XRPUSDT", size=64)
        fb = FakeBroker(
            positions=[],
            pending=[{"tpPrice": tp_price}],
            history=[{"positionId": "pos-1", "closePrice": "0.75",
                      "realizedPNL": "-1.09"}])
        ctx = ctx_for(s, fb, out_with(False))
        return position_mgr.reconcile_bitunix_close(ctx, s, fb, {}), s, ctx

    def test_exact_tp_price_still_pending_flags(self):
        with self.assertRaises(position_mgr.SetupError) as cm:
            self._reconcile("0.767")
        self.assertIn("TP order is still pending", str(cm.exception))

    def test_tp_price_representation_noise_still_flags(self):
        for tp_price in ("0.7670000001", 0.7670000001):
            with self.subTest(tp_price=tp_price):
                with self.assertRaises(position_mgr.SetupError) as cm:
                    self._reconcile(tp_price)
                self.assertIn("TP order is still pending",
                              str(cm.exception))
        self.assertTrue(position_mgr.tp_price_matches("0.7670000001", 0.767))

    def test_different_tp_price_does_not_block_reconciliation(self):
        # One 0.0001 tick away is a genuinely different TP price:
        # far outside the 1e-9 relative identity tolerance.
        status, s, _ctx = self._reconcile("0.7671")
        self.assertEqual(status, "closed_other")
        self.assertEqual(s["close_price"], 0.75)
        self.assertEqual(s["realized_pnl"], -1.09)
        self.assertFalse(position_mgr.tp_price_matches("0.7671", 0.767))

    def test_missing_tp_price_or_target_never_matches(self):
        self.assertFalse(position_mgr.tp_price_matches(None, 0.767))
        self.assertFalse(position_mgr.tp_price_matches("0.767", None))
        status, _s, _ctx = self._reconcile(None)
        self.assertEqual(status, "closed_other")


if __name__ == "__main__":
    unittest.main(verbosity=2)
