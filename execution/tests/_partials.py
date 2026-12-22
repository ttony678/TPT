#!/usr/bin/env python3
"""Partly filled entries for the end-to-end tests (ADR-0037, ADR-0038).

A partial is taken as the whole trade by the run that first sees it,
so no run leaves one `watching` any more. Files written before that
still exist: old_partial() and old_moved_partial() write one exactly
as the code at c7f1482 did (its output was dumped and compared), and
seen_by_old_code() is what its first look at a partial recorded.
"""
from _tradeworld import flat_line

EXIT = {"price": 46900.0, "timeframe": "30m"}
PLAIN = "OPEN BUY LIMIT 0.02 46950.0"
LINE = "OPEN BUY LIMIT 0.02 46906.1"     # the line at its first bar
CANCEL = "trade/cancel_orders"
CANCEL_TPSL = "tpsl/cancel_order"
PLACE_TPSL = "tpsl/place_order"
MARKET = "OPEN BUY MARKET 0.02"


def plain(w, **fields):
    w.write_setup(limit_price=46950.0, **fields)


def line(w, **fields):
    w.write_setup(line_limit=flat_line(slope=-0.001, buffer_pct=0.0),
                  chart_feed="BITUNIX:BTCUSDT", anchor_check="ok",
                  **fields)


def part_fills(w, build, qty=0.008, **fields):
    """The limit rests and `qty` of its 0.02 fills. No run has looked."""
    build(w, **fields)
    w.place_cli()
    w.venue.fill(w.venue.orders[0], qty)
    w.advance(5)


def seen_by_old_code(w):
    pos = w.venue.positions[0]
    w.patch_file(
        filled_qty=float(pos["qty"]), position_id=pos["positionId"],
        entry_price=float(pos["avgOpenPrice"]),
        position_leverage=5, position_margin_mode="CROSS",
        order_checked_at=w.now.isoformat(),
        watermarks={"30m": "2026-12-15T11:30:00Z"}
        if w.file().get("exit") else None)


def old_partial(w, build, **fields):
    """0.008 filled and recorded, still `watching`, 0.012 resting."""
    part_fills(w, build, **fields)
    seen_by_old_code(w)


def old_moved_partial(w, **fields):
    """The same on a line limit whose 0.012 has since been re-placed as
    an order of its own, one bar on."""
    old_partial(w, line, **fields)
    w.close_bar(47000.0)
    first = w.venue.orders[0]
    first["status"] = "CANCELED"
    order = w.venue._record_order({
        "symbol": "BTCUSDT", "side": "BUY", "clientId": "btc-x-2",
        "orderType": "LIMIT", "qty": "0.012", "price": "46859.2",
        "tpPrice": first["_tp"], "slPrice": first["_sl"],
        "tpStopType": first["_types"][0],
        "slStopType": first["_types"][1]})
    w.patch_file(filled_qty_base=0.008, order_id=order["orderId"],
                 line_limit_price=46859.2, placement_seq=2)


def old_partial_without_order(w, build, **fields):
    """The move's cancel worked and its re-place was rejected."""
    old_partial(w, build, **fields)
    w.venue.orders[0]["status"] = "CANCELED"
    w.patch_file(filled_qty_base=0.008, order_id=None,
                 line_limit_price=None)
