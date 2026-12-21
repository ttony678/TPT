#!/usr/bin/env python3
"""Canonical TPT setup -> chart overlay extraction.

The chart overlay is display-only. Setup files stay truth; this
module projects only the geometry the chart needs (entry, TP, SL,
exit) from an active setup dict. It deliberately carries no size,
margin, leverage, quantity, or P&L field: active-position
emotional control is part of the overlay contract, not a client
filter that a future renderer could forget.

Both mirror formatters (the VM rows script and the Space
privileged reader) call ``overlay_for_setup`` so the Manage list
and the automatic chart overlay can never disagree about which
setup is live, where its entry rests, or which exit line applies.
The core renderer and the Space template consume this shape; they
do not re-derive setup semantics.
"""
import datetime as dt
import math

TERMINAL_STATUSES = {
    "closed_past_target", "closed_exit", "closed_tp",
    "closed_other", "closed_manual", "trigger_failed",
    "expired", "discarded",
}


def _text(value):
    return value if isinstance(value, str) and value else None


def _price(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) and value > 0 else None


def _epoch(value):
    """Anchor instant as epoch seconds, or None.

    Setup anchors store ``time_utc`` as ``YYYY-MM-DD HH:MM`` (the
    create CLI's canonical form); ISO strings with an offset are
    also accepted. A naive value is UTC by field name, never the
    host timezone.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value) if math.isfinite(value) else None
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    try:
        parsed = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        parsed = None
        for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"):
            try:
                parsed = dt.datetime.strptime(text, fmt)
                break
            except ValueError:
                continue
        if parsed is None:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return int(parsed.timestamp())


def _line(value):
    """[{time, price}, {time, price}] for a ray config, or None.

    A malformed anchor drops the line geometry only; the caller
    still gets TP/SL/exit-price geometry. Guessing an anchor would
    paint a line Tony never drew.
    """
    if not isinstance(value, dict):
        return None
    anchors = []
    for key in ("anchor1", "anchor2"):
        anchor = value.get(key)
        if not isinstance(anchor, dict):
            return None
        epoch = _epoch(anchor.get("time_utc"))
        price = _price(anchor.get("price"))
        if epoch is None or price is None:
            return None
        anchors.append({"time": epoch, "price": price})
    if anchors[0]["time"] == anchors[1]["time"]:
        return None
    return anchors


def _buffer_pct(line_cfg):
    if not isinstance(line_cfg, dict):
        return None
    value = line_cfg.get("buffer_pct")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) and value >= 0 else None


def overlay_for_setup(setup):
    """Overlay geometry for one active setup, or None.

    Terminal setups return None (the overlay is watching/live
    only; history belongs to the journal). ``state`` is the
    chart distinction: ``live`` only for ``in_trade``; watching
    and trigger_retry both paint as watching, with ``status``
    preserved so the badge can say RETRY.
    """
    if not isinstance(setup, dict):
        return None
    status = _text(setup.get("status")) or "unknown"
    if status in TERMINAL_STATUSES:
        return None
    direction = (_text(setup.get("direction")) or "").lower()
    if direction not in ("long", "short"):
        direction = "unknown"
    live = status == "in_trade"

    entry_kind = "market"
    entry_price = None
    entry_line = None
    buffer_pct = None
    if live:
        entry_kind = "live"
        entry_price = _price(setup.get("entry_price"))
        # The originating line stays traceable under a live
        # position, muted by the renderer.
        entry_line = _line(setup.get("line")) or _line(
            setup.get("line_limit"))
        buffer_pct = _buffer_pct(setup.get("line_limit"))
    elif isinstance(setup.get("line_limit"), dict):
        entry_kind = "line_limit"
        entry_line = _line(setup.get("line_limit"))
        entry_price = _price(setup.get("line_limit_price"))
        buffer_pct = _buffer_pct(setup.get("line_limit"))
    elif isinstance(setup.get("line"), dict):
        entry_kind = "line"
        entry_line = _line(setup.get("line"))
    elif _price(setup.get("limit_price")) is not None:
        entry_kind = "limit"
        entry_price = _price(setup.get("limit_price"))
    elif _price(setup.get("trigger_price")) is not None:
        entry_kind = "trigger_price"
        entry_price = _price(setup.get("trigger_price"))

    exit_cfg = setup.get("exit") if isinstance(
        setup.get("exit"), dict) else {}
    return {
        "state": "live" if live else "watching",
        "status": status,
        "direction": direction,
        "timeframe": _text(setup.get("timeframe")),
        "entryKind": entry_kind,
        "entryPrice": entry_price,
        "entryLine": entry_line,
        "bufferPct": buffer_pct,
        "tp": _price(setup.get("target")),
        "sl": _price(setup.get("stop")),
        "exitPrice": _price(exit_cfg.get("price")),
        "exitLine": _line(exit_cfg.get("line")),
        "exitTimeframe": _text(exit_cfg.get("timeframe")),
    }


def _norm_symbol(value):
    text = (_text(value) or "").upper()
    return text[:-2] if text.endswith("1!") else text


def setup_matches_symbol(setup, symbol):
    """Chart symbol vs TPT symbol (MES1! chart, MES setup)."""
    if not isinstance(setup, dict):
        return False
    want = _norm_symbol(symbol)
    if not want:
        return False
    return want in {
        _norm_symbol(setup.get("symbol")),
        _norm_symbol(setup.get("chart_symbol")),
    }
