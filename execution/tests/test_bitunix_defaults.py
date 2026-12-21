"""Inheritance unit tests for the Bitunix leverage default (Nov 26).

The global default lives in $TPT_HOME/config/bitunix-defaults.json
({"leverage": 5, "margin_mode": "CROSS"}). BitunixBroker.ensure_account resolves
the effective leverage/margin mode per field: the setup's declared value
wins when present, otherwise the default. A missing/unparseable defaults
file means no default (current behavior: only set what the setup declares).

Run from the trading goal dir:
    python3 tests/test_bitunix_defaults.py
These tests run the real BitunixBroker.ensure_account on a fake signer
injected into the RunContext (no live signer, no orders).
"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import bitunix_broker, inject_broker, load_monitor, make_ctx

monitor = load_monitor()
import placement  # noqa: E402  (lib/placement.py)
import health  # noqa: E402  (lib/health.py)
import setup as store  # noqa: E402  (lib/setup.py, the Store + Setup)


class FakeSigner:
    """Canned bitunix_signer. Records every call; can fail a set."""

    def __init__(self, get_data, fail_on=None):
        self.get_data = dict(get_data)
        self.fail_on = fail_on or {}
        self.calls = []  # (method, path, params, data)

    def __call__(self, method, path, params=None, data=None, timeout=30):
        self.calls.append((method, path, params, data))
        if "get_leverage_margin_mode" in path:
            return {"code": 0, "data": dict(self.get_data)}
        if "get_pending_positions" in path:
            return {"code": 0, "data": list(getattr(self, "positions", []))}
        if "change_margin_mode" in path:
            if "change_margin_mode" in self.fail_on:
                raise RuntimeError(self.fail_on["change_margin_mode"])
            self.get_data["marginMode"] = (data or {}).get("marginMode")
        if "change_leverage" in path:
            if "change_leverage" in self.fail_on:
                raise RuntimeError(self.fail_on["change_leverage"])
            self.get_data["leverage"] = (data or {}).get("leverage")
        return {"code": 0, "data": {}}

    def posts(self, endpoint):
        return [c for c in self.calls if c[0] == "POST" and endpoint in c[1]]


DEFAULTS = {"leverage": 5, "margin_mode": "CROSS"}


def run_ensure(setup, get_data, defaults, fail_on=None):
    """Run BitunixBroker.ensure_account with a real ctx + fake signer; return
    (ctx, signer). Non-dry-run: the enforcement POSTs happen here (in
    dry-run they are recorded as WOULD actions instead, Item 5)."""
    ctx = make_ctx(dry_run=False, bitunix_defaults=defaults)
    signer = FakeSigner(get_data, fail_on=fail_on)
    inject_broker(ctx, bitunix_broker(signer))
    placement.broker_for_setup(ctx, {"venue": "bitunix"}).ensure_account(
        ctx, setup)
    return ctx, signer


class TestInheritance(unittest.TestCase):
    def test_no_declared_inherits_defaults_set_when_differs(self):
        # Setup declares nothing; account is 50x Cross. The default 5x
        # Cross is inherited, so leverage is set to 5; margin mode already
        # matches, so no margin-mode set.
        _, signer = run_ensure(
            {"id": "t1", "symbol": "LTCUSDT"},
            {"marginMode": "CROSS", "leverage": 50}, DEFAULTS)
        lev = signer.posts("change_leverage")
        self.assertEqual(len(lev), 1)
        self.assertEqual(lev[0][3]["leverage"], 5)
        self.assertEqual(lev[0][3]["symbol"], "LTCUSDT")
        self.assertEqual(signer.posts("change_margin_mode"), [])

    def test_declared_leverage_wins_inherits_margin_mode(self):
        # Setup declares leverage 10 only. It keeps 10x; the margin mode
        # comes from the default (account is ISOLATED, so it is set to CROSS).
        _, signer = run_ensure(
            {"id": "t2", "symbol": "ETHUSDT", "leverage": 10},
            {"marginMode": "ISOLATED", "leverage": 50}, DEFAULTS)
        lev = signer.posts("change_leverage")
        self.assertEqual(len(lev), 1)
        self.assertEqual(lev[0][3]["leverage"], 10)
        mode = signer.posts("change_margin_mode")
        self.assertEqual(len(mode), 1)
        self.assertEqual(mode[0][3]["marginMode"], "CROSS")

    def test_declared_margin_mode_only_inherits_leverage(self):
        # Setup declares margin mode ISOLATED only. It keeps ISOLATED;
        # the leverage comes from the default (account is 50x, so 5x is set).
        _, signer = run_ensure(
            {"id": "t3", "symbol": "ADAUSDT", "margin_mode": "ISOLATED"},
            {"marginMode": "CROSS", "leverage": 50}, DEFAULTS)
        mode = signer.posts("change_margin_mode")
        self.assertEqual(len(mode), 1)
        self.assertEqual(mode[0][3]["marginMode"], "ISOLATED")
        lev = signer.posts("change_leverage")
        self.assertEqual(len(lev), 1)
        self.assertEqual(lev[0][3]["leverage"], 5)

    def test_missing_defaults_no_set_when_nothing_declared(self):
        # No defaults file ({}): current behavior. A setup that declares
        # nothing gets no set at all, even though the account is 50x.
        _, signer = run_ensure(
            {"id": "t4", "symbol": "XRPUSDT"},
            {"marginMode": "CROSS", "leverage": 50}, {})
        self.assertEqual(signer.posts("change_leverage"), [])
        self.assertEqual(signer.posts("change_margin_mode"), [])
        # Only the guard read happened; nothing was set.
        self.assertEqual(len(signer.calls), 1)
        self.assertIn("get_leverage_margin_mode", signer.calls[0][1])

    def test_declared_both_win_over_defaults(self):
        # Setup declares both: the defaults are not used at all.
        _, signer = run_ensure(
            {"id": "t5", "symbol": "BTCUSDT", "leverage": 10,
             "margin_mode": "ISOLATED"},
            {"marginMode": "CROSS", "leverage": 50}, DEFAULTS)
        lev = signer.posts("change_leverage")
        self.assertEqual(len(lev), 1)
        self.assertEqual(lev[0][3]["leverage"], 10)
        mode = signer.posts("change_margin_mode")
        self.assertEqual(len(mode), 1)
        self.assertEqual(mode[0][3]["marginMode"], "ISOLATED")

    def test_no_set_when_account_matches_effective(self):
        # The LTC case: account already 5x Cross, effective 5x Cross from
        # the default. No set is attempted.
        _, signer = run_ensure(
            {"id": "t6", "symbol": "LTCUSDT"},
            {"marginMode": "CROSS", "leverage": 5}, DEFAULTS)
        self.assertEqual(signer.posts("change_leverage"), [])
        self.assertEqual(signer.posts("change_margin_mode"), [])

    def test_missing_defaults_declared_value_still_set(self):
        # No defaults file, but the setup declares leverage: it is set.
        _, signer = run_ensure(
            {"id": "t7", "symbol": "BTCUSDT", "leverage": 10},
            {"marginMode": "CROSS", "leverage": 5}, {})
        lev = signer.posts("change_leverage")
        self.assertEqual(len(lev), 1)
        self.assertEqual(lev[0][3]["leverage"], 10)

    def test_set_fails_open_position_logs_and_proceeds(self):
        # Batch F item 20: a set that fails because a position/order
        # is open no longer proceeds at the account's current
        # values; it fails closed (SetupError, no entry placed).
        with self.assertRaises(store.SetupError):
            run_ensure(
                {"id": "t8", "symbol": "ETHUSDT"},
                {"marginMode": "CROSS", "leverage": 50}, DEFAULTS,
                fail_on={"change_leverage":
                         "cannot change leverage: position open"})

    def test_set_fails_other_reason_raises(self):
        # Any other set failure is an entry failure (SetupError).
        with self.assertRaises(store.SetupError):
            run_ensure(
                {"id": "t9", "symbol": "ETHUSDT"},
                {"marginMode": "CROSS", "leverage": 50}, DEFAULTS,
                fail_on={"change_leverage": "signer exploded"})


class TestReadDefaults(unittest.TestCase):
    def _write(self, content):
        f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        f.write(content)
        f.close()
        self.addCleanup(os.unlink, f.name)
        return f.name

    def test_missing_file(self):
        self.assertEqual(
            health.read_bitunix_defaults("/nonexistent/bitunix-defaults.json"), {})

    def test_unparseable_file(self):
        self.assertEqual(
            health.read_bitunix_defaults(self._write("{not json")), {})

    def test_non_dict_json(self):
        self.assertEqual(
            health.read_bitunix_defaults(self._write("[1, 2, 3]")), {})

    def test_valid_file(self):
        self.assertEqual(
            health.read_bitunix_defaults(
                self._write('{"leverage": 5, "margin_mode": "CROSS"}')),
            {"leverage": 5, "margin_mode": "CROSS"})

    def test_partial_file(self):
        self.assertEqual(
            health.read_bitunix_defaults(self._write('{"leverage": 10}')),
            {"leverage": 10})

    def test_extra_keys_ignored(self):
        self.assertEqual(
            health.read_bitunix_defaults(
                self._write('{"leverage": 5, "margin_mode": "CROSS", "foo": 1}')),
            {"leverage": 5, "margin_mode": "CROSS"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
