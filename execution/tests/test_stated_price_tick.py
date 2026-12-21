#!/usr/bin/env python3
"""User-stated price tick rounding (Tony Dec 20, 2026).

A stated plain limit / TP / SL price off the venue tick grid
rounds favorable-side at create/edit: buy-side floors, sell-side
ceils, at most one tick, never worse across the stated level, and
the stored setup equals the placed price. Dec 19, 2026 incident:
BTC long TP stated 47442.56, tick 0.1 (quotePrecision 1), places
and stores 47442.6 with the confirmation showing stated -> placed.

Computed line-limit prices (nearest quotePrecision, PR #52) and
close-based trigger/exit levels are unchanged. Precision is
always injected/faked here; no test hits the network.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import EXECUTION_DIR, FakeBroker, load_lib, load_monitor  # noqa: E402
import test_entry_refactor as ter  # noqa: E402

load_monitor()
import create_setup  # noqa: E402
import edit_setup  # noqa: E402
instrument = load_lib("instrument")
store = load_lib("setup")

NOW = ter.utc(2026, 12, 20, 10, 21)
PRECISIONS = {"BTCUSDT": 1, "LTCUSDT": 2, "XRPUSDT": 4}


def fake_precision(symbol):
    if symbol not in PRECISIONS:
        raise RuntimeError(
            "trading_pairs: no quotePrecision for %s" % symbol)
    return PRECISIONS[symbol]


def intent(**overrides):
    setup = {
        "id": "btc-long-limit-20261220", "symbol": "BTCUSDT",
        "venue": "bitunix", "instrument_class": "crypto",
        "chart_symbol": "BTCUSDT", "chart_feed": None,
        "anchor_check": "not_applicable", "timeframe": "4h",
        "direction": "long", "category": "reps",
        "limit_price": 47000.0, "target": 47442.56, "stop": "none",
        "exit": {"price": 46000.0, "timeframe": "1d"},
        "size": 0.02, "size_unit": "BTC", "max_wait": "2 days",
    }
    setup.update(overrides)
    return setup


class TestRoundStatedPrice(unittest.TestCase):
    def test_favorable_side_matrix(self):
        # (field, direction, stated, placed) at tick 0.1.
        cases = [
            ("limit_price", "long", 47000.04, 47000.0),   # buy floor
            ("limit_price", "short", 47000.04, 47000.1),  # sell ceil
            ("target", "long", 47442.56, 47442.6),        # sell ceil
            ("target", "short", 47442.56, 47442.5),       # buy floor
            ("stop", "long", 46500.04, 46500.1),          # sell ceil
            ("stop", "short", 46500.04, 46500.0),         # buy floor
        ]
        for field, direction, stated, placed in cases:
            with self.subTest(field=field, direction=direction):
                setup = {"venue": "bitunix", "symbol": "BTCUSDT",
                         "direction": direction, field: stated}
                adjustments = instrument.normalize_stated_prices(
                    setup, quote_precision_fn=fake_precision)
                self.assertEqual(setup[field], placed)
                self.assertEqual(adjustments, [{
                    "field": field, "stated": stated,
                    "placed": placed, "tick": 0.1}])

    def test_on_tick_and_integral_unchanged(self):
        setup = {"venue": "bitunix", "symbol": "BTCUSDT",
                 "direction": "long", "limit_price": 47000.0,
                 "target": 47442.6, "stop": 46500}
        adjustments = instrument.normalize_stated_prices(
            setup, quote_precision_fn=fake_precision)
        self.assertEqual(adjustments, [])
        self.assertEqual(setup["target"], 47442.6)
        self.assertEqual(setup["stop"], 46500)

    def test_integral_prices_need_no_precision_lookup(self):
        # An integer sits on every decimal tick grid, so creation
        # never fails on a trading_pairs outage for integral
        # stated prices.
        def boom(symbol):
            raise AssertionError("precision lookup ran")
        setup = {"venue": "bitunix", "symbol": "BTCUSDT",
                 "direction": "long", "target": 47442}
        self.assertEqual(
            instrument.normalize_stated_prices(
                setup, quote_precision_fn=boom), [])

    def test_more_than_one_tick_guard_fails_loud(self):
        # Defensive: a favorable grid move is under one tick, so
        # the guard is exercised directly. It names the stated
        # price, the tick, and the would-be placed price.
        with self.assertRaises(instrument.StatedPriceError) as cm:
            instrument.check_tick_move(
                "target", 47442.56, 47442.9, 0.1)
        message = str(cm.exception)
        self.assertIn("47442.56", message)
        self.assertIn("47442.9", message)
        self.assertIn("more than one tick (0.1)", message)
        self.assertIn("ask Tony", message)
        # Exactly one tick is allowed; under one tick is normal.
        instrument.check_tick_move("target", 47442.5, 47442.6, 0.1)
        instrument.check_tick_move("target", 47442.56, 47442.6, 0.1)

    def test_placed_not_positive_refused(self):
        with self.assertRaises(instrument.StatedPriceError) as cm:
            instrument.round_stated_price(
                "limit_price", 0.04, 0.1, "buy")
        self.assertIn("not a positive price", str(cm.exception))

    def test_unreadable_precision_refused_not_guessed(self):
        setup = {"venue": "bitunix", "symbol": "DOGEUSDT",
                 "direction": "long", "target": 0.12345}
        with self.assertRaises(instrument.StatedPriceError) as cm:
            instrument.normalize_stated_prices(
                setup, quote_precision_fn=fake_precision)
        self.assertIn("quotePrecision", str(cm.exception))
        self.assertEqual(setup["target"], 0.12345)  # unmutated

    def test_ibkr_known_tick_and_unknown_symbol(self):
        setup = {"venue": "ibkr", "symbol": "MES",
                 "direction": "long", "limit_price": 7168.13,
                 "target": 7250.13, "stop": 7100.13}
        adjustments = instrument.normalize_stated_prices(setup)
        # MES tick 0.25: buy floor, sell ceil, sell ceil.
        self.assertEqual(
            (setup["limit_price"], setup["target"], setup["stop"]),
            (7168.0, 7250.25, 7100.25))
        self.assertEqual([a["tick"] for a in adjustments],
                         [0.25, 0.25, 0.25])
        unknown = {"venue": "ibkr", "symbol": "ES",
                   "direction": "long", "target": 7250.13}
        with self.assertRaises(instrument.StatedPriceError) as cm:
            instrument.normalize_stated_prices(unknown)
        self.assertIn("no known tick", str(cm.exception))
        self.assertEqual(unknown["target"], 7250.13)


class CreateEditCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="tick-")
        self.root = self.tmp.name
        self.state = os.path.join(self.root, "state")
        self.config = os.path.join(self.root, "config")
        os.makedirs(self.state)
        os.makedirs(self.config)
        with open(os.path.join(self.config, "bitunix-defaults.json"),
                  "w", encoding="utf-8") as f:
            json.dump({"leverage": 5, "margin_mode": "CROSS"}, f)

    def tearDown(self):
        self.tmp.cleanup()

    def create(self, setup, **kw):
        kw.setdefault("now", NOW)
        kw.setdefault("tpt_home", self.root)
        kw.setdefault("lock_timeout", 0.2)
        kw.setdefault("quote_precision_fn", fake_precision)
        return create_setup.create_setup(setup, **kw)


class TestCreateTickRounding(CreateEditCase):
    def test_dec19_btc_long_tp_places_and_stores_placed(self):
        setup = intent()
        fb = FakeBroker(place_result="ord-tick-1")
        checker = {setup["id"]: ter.checker_out("no_trigger", 47100.0),
                   setup["id"] + ":anchor-check":
                       {"status": "anchor_ok"}}
        code, out = self.create(
            setup, checker_mock=checker,
            venue_mock=dict(ter.VENUE_ACCOUNT),
            brokers={"bitunix": fb})
        self.assertEqual((code, out["result"]), (0, "created"), out)
        self.assertEqual(out["placement"]["result"], "placed")
        self.assertEqual(out["price_adjustments"], [{
            "field": "target", "stated": 47442.56,
            "placed": 47442.6, "tick": 0.1}])
        self.assertTrue(any(
            "target stated 47442.56 -> placed 47442.6" in note
            for note in out["notes"]), out["notes"])
        saved = store.load_setup(out["path"])
        self.assertEqual(saved["target"], 47442.6)
        # The caller's intent is never mutated.
        self.assertEqual(setup["target"], 47442.56)

    def test_all_stated_fields_short(self):
        setup = intent(direction="short", limit_price=47000.04,
                       target=46000.04, stop=48000.04,
                       exit={"price": 48500.0, "timeframe": "1d"})
        code, out = self.create(setup, place=False)
        self.assertEqual(code, 0, out)
        saved = store.load_setup(out["path"])
        self.assertEqual(
            (saved["limit_price"], saved["target"], saved["stop"]),
            (47000.1, 46000.0, 48000.0))
        self.assertEqual(
            [a["field"] for a in out["price_adjustments"]],
            ["limit_price", "target", "stop"])

    def test_trigger_and_exit_levels_not_rounded(self):
        setup = intent()
        del setup["limit_price"]
        setup["trigger_price"] = 47100.04
        setup["exit"] = {"price": 46000.04, "timeframe": "1d"}
        code, out = self.create(setup, place=False)
        self.assertEqual(code, 0, out)
        saved = store.load_setup(out["path"])
        self.assertEqual(saved["trigger_price"], 47100.04)
        self.assertEqual(saved["exit"]["price"], 46000.04)
        self.assertEqual(saved["target"], 47442.6)

    def test_placed_stop_crossing_entry_refused(self):
        # Long SL stated just under the limit ceils onto it: the
        # placed price is what validation judges.
        setup = intent(stop=46999.96)
        code, out = self.create(setup, place=False)
        self.assertEqual((code, out["result"]), (1, "refused"), out)
        self.assertIn("stop", [e["field"] for e in out["errors"]])
        self.assertFalse(os.path.exists(os.path.join(
            self.root, "setups", "bitunix",
            setup["id"] + ".json")))

    def test_unreadable_precision_refuses_nothing_written(self):
        def boom(symbol):
            raise RuntimeError("trading_pairs down")
        code, out = self.create(intent(), place=False,
                                quote_precision_fn=boom)
        self.assertEqual((code, out["result"], out["saved"]),
                         (1, "refused", False), out)
        self.assertIn("quotePrecision", out["reason"])

    def test_ibkr_mes_create_and_unknown_symbol_refused(self):
        setup = intent(
            id="mes-long-limit-20261220", symbol="MES",
            venue="ibkr", instrument_class="cme_futures",
            chart_symbol="MES", limit_price=7168.13,
            target=7250.13, stop=7100.13, size=1,
            exit={"price": 7100.0, "timeframe": "30m"})
        del setup["size_unit"]
        code, out = self.create(setup, place=False)
        self.assertEqual(code, 0, out)
        saved = store.load_setup(out["path"])
        self.assertEqual(
            (saved["limit_price"], saved["target"], saved["stop"]),
            (7168.0, 7250.25, 7100.25))
        setup = dict(setup, id="es-long-limit-20261220", symbol="ES",
                     chart_symbol="ES")
        code, out = self.create(setup, place=False)
        self.assertEqual((code, out["result"]), (1, "refused"), out)
        self.assertIn("no known tick", out["reason"])

    def test_dry_run_shows_placed_writes_nothing(self):
        code, out = self.create(intent(), dry_run=True)
        self.assertEqual((code, out["result"]), (0, "would_create"), out)
        self.assertEqual(out["price_adjustments"][0]["placed"],
                         47442.6)
        self.assertFalse(os.path.exists(out["path"]))

    def test_cli_subprocess_mock_precision(self):
        proc = subprocess.run(
            [sys.executable,
             os.path.join(EXECUTION_DIR, "create_setup.py"),
             "--tpt-home", self.root, "--no-place",
             "--mock-quote-precision", "BTCUSDT=1", "-"],
            input=json.dumps(intent()), capture_output=True,
            text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertEqual(out["price_adjustments"], [{
            "field": "target", "stated": 47442.56,
            "placed": 47442.6, "tick": 0.1}])
        self.assertEqual(store.load_setup(out["path"])["target"],
                         47442.6)


class TestEditTickRounding(CreateEditCase):
    def write(self, setup):
        path = os.path.join(self.root, "s.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(setup, f)
        return path

    def edit(self, path, sets, **kw):
        kw.setdefault("now", NOW)
        kw.setdefault("lock_dir", self.state)
        kw.setdefault("lock_timeout", 0.2)
        kw.setdefault("quote_precision_fn", fake_precision)
        return edit_setup.edit_setup(path, list(sets), [], **kw)

    def test_edit_target_stores_and_reports_placed(self):
        path = self.write(ter.limit_setup(target=47400.0))
        code, out = self.edit(path, [("target", 47442.56)])
        self.assertEqual((code, out["result"]), (0, "edited"), out)
        self.assertEqual(out["price_adjustments"], [{
            "field": "target", "stated": 47442.56,
            "placed": 47442.6, "tick": 0.1}])
        changes = {c["field"]: c["new"] for c in out["changes"]}
        self.assertEqual(changes["target"], 47442.6)
        self.assertTrue(any(
            "target stated 47442.56 -> placed 47442.6" in note
            for note in out["notes"]), out["notes"])
        with open(path) as f:
            self.assertEqual(json.load(f)["target"], 47442.6)

    def test_resting_limit_move_pending_op_carries_placed(self):
        path = self.write(ter.limit_setup(order_id="ord-1"))
        code, out = self.edit(path, [("limit_price", 46999.96)])
        self.assertEqual(code, 0, out)
        with open(path) as f:
            saved = json.load(f)
        # Long limit is a buy: floor to 46999.9, and the
        # write-ahead move intent carries the placed price.
        self.assertEqual(saved["limit_price"], 46999.9)
        self.assertEqual(saved["pending_op"]["to"], 46999.9)

    def test_resting_tpsl_replace_intent_carries_placed(self):
        path = self.write(ter.limit_setup(order_id="ord-1"))
        code, out = self.edit(path, [("target", 47442.56),
                                     ("stop", 46500.04)])
        self.assertEqual(code, 0, out)
        with open(path) as f:
            saved = json.load(f)
        self.assertEqual(saved["pending_op"]["kind"], "replace_entry")
        self.assertEqual(saved["pending_op"]["to"],
                         {"target": 47442.6, "stop": 46500.1})

    def test_dry_run_preview_shows_placed_writes_nothing(self):
        path = self.write(ter.limit_setup(target=47400.0))
        with open(path, "rb") as f:
            before = f.read()
        code, out = self.edit(path, [("target", 47442.56)],
                              dry_run=True)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["price_adjustments"][0]["placed"],
                         47442.6)
        with open(path, "rb") as f:
            self.assertEqual(f.read(), before)

    def test_unreadable_precision_refuses_nothing_applied(self):
        path = self.write(ter.limit_setup(target=47400.0))
        with open(path, "rb") as f:
            before = f.read()

        def boom(symbol):
            raise RuntimeError("trading_pairs down")
        code, out = self.edit(path, [("target", 47442.56)],
                              quote_precision_fn=boom)
        self.assertEqual((code, out["result"]), (1, "refused"), out)
        self.assertIn("quotePrecision", out["reason"])
        with open(path, "rb") as f:
            self.assertEqual(f.read(), before)

    def test_ibkr_mes_file_only_edit_and_unknown_refused(self):
        setup = ter.limit_setup(
            venue="ibkr", symbol="MES", limit_price=7168.0,
            target=7250.0)
        path = self.write(setup)
        code, out = self.edit(path, [("target", 7250.13)])
        self.assertEqual(code, 0, out)
        with open(path) as f:
            self.assertEqual(json.load(f)["target"], 7250.25)
        setup = dict(setup, symbol="ES")
        path = self.write(setup)
        code, out = self.edit(path, [("target", 7250.13)])
        self.assertEqual((code, out["result"]), (1, "refused"), out)
        self.assertIn("no known tick", out["reason"])

    def test_in_trade_tpsl_move_places_placed_prices(self):
        # Stateful pending-TP/SL fake, same shape as
        # test_edit_cli's: place_tpsl rests rows, pending_tpsl
        # reads them back for verify-by-re-read.
        class StatefulBroker(FakeBroker):
            def __init__(self):
                super().__init__()
                self.tpsl_rows = [{
                    "id": "tp-1", "positionId": "pos-1",
                    "tpPrice": "47400.0", "tpQty": "0.02",
                    "tpStopType": "LAST_PRICE"}]

            def pending_tpsl(self, symbol):
                self.calls.append(("pending_tpsl", symbol))
                return [dict(r) for r in self.tpsl_rows]

            def cancel_tpsl_order(self, ctx, setup, order_id):
                self.calls.append(("cancel_tpsl_order", order_id))
                self.tpsl_rows = [
                    r for r in self.tpsl_rows
                    if str(r.get("id")) != str(order_id)]
                return True

            def place_tpsl(self, ctx, setup, target, stop, qty):
                self.calls.append(("place_tpsl", target, stop, qty))
                if target is not None:
                    self.tpsl_rows.append({
                        "id": "tp-new", "positionId": "pos-1",
                        "tpPrice": str(target), "tpQty": str(qty),
                        "tpStopType": "LAST_PRICE"})
                if stop is not None:
                    self.tpsl_rows.append({
                        "id": "sl-new", "positionId": "pos-1",
                        "slPrice": str(stop), "slQty": str(qty),
                        "slStopType": "MARK_PRICE"})
                return "tpsl-1"

        broker = StatefulBroker()
        # Live position-row shape: mark derived from
        # unrealizedPNL/avgOpenPrice/qty/side (mark 47100 here).
        broker.positions_list = [{
            "positionId": "pos-1", "symbol": "BTCUSDT",
            "marginCoin": "USDT", "side": "BUY", "qty": "0.02",
            "avgOpenPrice": "47000", "leverage": 5,
            "marginMode": "CROSS", "positionMode": "HEDGE",
            "unrealizedPNL": repr((47100.0 - 47000.0) * 0.02)}]
        path = self.write(ter.limit_setup(
            status="in_trade", position_id="pos-1",
            order_id="ord-1", entry_price=47000.0, target=47400.0))
        code, out = self.edit(
            path, [("target", 47442.56), ("stop", 46500.04)],
            brokers={"bitunix": broker})
        self.assertEqual((code, out["result"]), (0, "edited"), out)
        levels = {(r.get("tpPrice"), r.get("slPrice"))
                  for r in broker.tpsl_rows}
        self.assertIn(("47442.6", None), levels)
        self.assertIn((None, "46500.1"), levels)
        with open(path) as f:
            saved = json.load(f)
        self.assertEqual((saved["target"], saved["stop"]),
                         (47442.6, 46500.1))
        self.assertNotIn("pending_op", saved)

    def test_cli_subprocess_mock_precision(self):
        directory = os.path.join(self.root, "setups",
                                 "bitunix")
        os.makedirs(directory)
        path = os.path.join(directory, "s.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(ter.limit_setup(target=47400.0), f)
        proc = subprocess.run(
            [sys.executable,
             os.path.join(EXECUTION_DIR, "edit_setup.py"), path,
             "--set", "target=47442.56",
             "--tpt-home", self.root, "--lock-dir", self.state,
             "--lock-timeout", "5",
             "--mock-quote-precision", "BTCUSDT=1"],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertEqual(out["price_adjustments"][0]["placed"],
                         47442.6)
        with open(path) as f:
            self.assertEqual(json.load(f)["target"], 47442.6)


if __name__ == "__main__":
    unittest.main()
