#!/usr/bin/env python3
"""The signer and the way to it (ADR-0035 batch 6).

The fake venue checks every request's signature, so each scenario in
the test_e2e files also tests signing. These cover quoting and what
survives an error.

Run from the repo root: python3 execution/tests/test_e2e_transport.py
"""
import os
import subprocess
import sys
import unittest
import unittest.mock as mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _tradeworld import TradeWorld, WorldCase  # noqa: E402
import broker  # noqa: E402  (lib/, on the path once monitor loads)
import venue  # noqa: E402

LIMIT = "OPEN BUY LIMIT 0.02 46500.0"
PLACE = "/api/v1/futures/trade/place_order"


class SigningTests(WorldCase):
    def test_awkward_values_arrive_whole_and_signed(self):
        text = "it's \"$(id)\" ; é"
        with TradeWorld() as w:
            w.write_setup(limit_price=46500.0)
            venue.VenueClient().bitunix_signer("POST", PLACE, data={
                "symbol": "BTCUSDT", "side": "BUY", "tradeSide": "OPEN",
                "orderType": "LIMIT", "price": "46500", "qty": "0.02",
                "clientId": text})
            self.assertEqual(w.venue.orders[0]["clientId"], text)
            got = venue.VenueClient().bitunix_signer(
                "GET", "/api/v1/futures/trade/get_pending_orders",
                params={"symbol": "BTCUSDT", "clientId": "a'b;c"})
            self.assertEqual(got["data"]["orderList"], [])
            self.assertEqual(w.venue.calls[-1][2]["clientId"], "a'b;c")

    def test_params_are_signed_in_key_order(self):
        with TradeWorld() as w:
            venue.VenueClient().bitunix_signer(
                "GET", "/api/v1/futures/trade/get_pending_orders",
                params={"symbol": "BTCUSDT", "clientId": "x"})
            self.assertEqual(list(w.venue.calls[-1][2]),
                             ["clientId", "symbol"])


class ErrorTests(WorldCase):
    def place(self, w, **fault):
        w.write_setup(limit_price=46500.0)
        w.venue.fault("trade/place_order", **fault)
        return w.place_cli()

    def test_coded_error_is_a_clear_rejection_whatever_the_http_status(self):
        for http in (200, 400, 403, 429):
            with self.subTest(http=http), TradeWorld() as w:
                code, _out = self.place(w, reply=20003, http=http)
                self.assertEqual(code, 1)
                s = w.file()
                self.assertEqual(broker.venue_error_code(
                    s["last_entry_error"]), 20003)
                self.assertNotIn("placement_intent", s)
                w.advance(5)
                w.run_monitor()
                self.stands(w, 0, "watching", [LIMIT, LIMIT], "**WAIT:**")

    def test_server_error_proves_nothing(self):
        # A gateway can answer 5xx after the order went through.
        with TradeWorld() as w:
            self.place(w, reply=500, http=500, when="after")
            self.assertIn("placement_intent", w.file())
            self.assertIn("injected", w.file()["last_entry_error"])
            w.advance(5)
            w.run_monitor()
            self.stands(w, 0, "watching", [LIMIT], "**WAIT:** BTC long")

    def test_hung_ssh_proves_nothing(self):
        with TradeWorld() as w:
            w.write_setup(limit_price=46500.0)
            real = subprocess.run

            def hang(cmd, **kw):
                done = real(cmd, **kw)
                if cmd[0] == "ssh" and "place_order" in cmd[-1]:
                    raise subprocess.TimeoutExpired(cmd, 30)
                return done

            with mock.patch("subprocess.run", hang):
                w.place_cli()
            self.assertIn("placement_intent", w.file())
            w.advance(5)
            w.run_monitor()
            self.stands(w, 0, "watching", [LIMIT], "**WAIT:** BTC long")

    def test_not_found_from_anything_but_the_venue_proves_nothing(self):
        # The order is live; only the lookup fails, in words that read
        # like "no such order".
        for out, errs in (('{"code": 404, "msg": "Not Found"}', ""),
                          ("<h1>404 Not Found</h1>", ""),
                          ("", "sudo: bitunix.py: command not found")):
            with self.subTest(out=out, errs=errs), TradeWorld() as w:
                w.venue.order_lag = 20
                self.place(w, reply="lost", when="after")
                real = subprocess.run

                def broken(cmd, **kw):
                    if cmd[0] == "ssh" and "get_order_detail" in cmd[-1]:
                        return subprocess.CompletedProcess(cmd, 1, out, errs)
                    return real(cmd, **kw)

                w.advance(5)
                with mock.patch("subprocess.run", broken):
                    w.run_monitor()
                self.stands(w, 0, "watching", [LIMIT])
                self.assertIn("placement_intent", w.file())
                self.assertIn("NEEDS AGENT", w.errors())

    def test_signer_without_credentials_names_the_reason(self):
        with TradeWorld() as w:
            os.unlink(os.path.join(w.home, "credentials.json"))
            with self.assertRaisesRegex(RuntimeError, "credentials file"):
                venue.VenueClient().bitunix_signer(
                    "GET", "/api/v1/futures/account")


if __name__ == "__main__":
    unittest.main()
