#!/usr/bin/env python3
"""Chunked history prepend + trends off by default
(Tony Dec 21 2026). Offline: candles() is stubbed."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "core"))
import analysis_chart as ac


def rows(n, start=1700000000, step=86400):
    out, price = [], 100.0
    for i in range(n):
        open_ = price
        price *= 1.01 if i % 3 else 0.995
        out.append({
            "time": start + i * step,
            "open": open_,
            "high": max(open_, price) * 1.01,
            "low": min(open_, price) * 0.99,
            "close": price,
        })
    return out


def test_trends_off_by_default():
    assert ac.DEFAULT_INDICATOR_GROUPS == ("fvg", "opens")
    assert ac.normalize_indicators(None) == ("fvg", "opens")
    ds = ac.dataset("1d", rows(181), None, "ETHUSDT")
    assert ds["computedIndicators"] == ["fvg", "opens"]
    assert ds["lines"] == []
    html = ac.render("ETHUSDT", "1d", rows(181))
    assert 'id="lineToggle" disabled' in html
    assert '"computedIndicators": ["fvg", "opens"]' in html
    # Explicit trends still computes, toggles start unchecked.
    html = ac.render("ETHUSDT", "1d", rows(181),
                     indicators=["fvg", "trends", "opens"])
    assert 'id="lineToggle">' in html
    assert '"computedIndicators": ["fvg", "trends", "opens"]' in html


def test_merge_dedupe_existing_wins_and_cap():
    existing = rows(3, start=300, step=100)
    existing[0]["close"] = 3.0
    older = rows(3, start=100, step=100)
    older[2]["close"] = 99.0
    merged, added = ac.merge_history_rows(existing, older)
    assert [r["time"] for r in merged] == [100, 200, 300, 400, 500]
    assert merged[2]["close"] == 3.0
    assert added == 2
    capped, added = ac.merge_history_rows(existing, older, max_rows=4)
    assert [r["time"] for r in capped] == [200, 300, 400, 500]
    assert added == 1


def test_history_payload_fetches_before_and_computes_selected_only():
    existing = rows(180)
    before = existing[0]["time"]
    older = rows(180, start=before - 180 * 86400)
    calls = []
    orig_candles, orig_trends = ac.candles, ac.trendlines
    try:
        def fake_candles(symbol, tf, limit, end_time=None,
                         allow_empty=False):
            calls.append((symbol, tf, limit, end_time, allow_empty))
            return older[-limit:]
        ac.candles = fake_candles

        def forbidden_trends(*args, **kw):
            raise AssertionError("trends off must not compute")
        ac.trendlines = forbidden_trends
        payload = ac.history_payload(
            "ETHUSDT", "1d", before, existing, ["fvg", "opens"])
    finally:
        ac.candles, ac.trendlines = orig_candles, orig_trends
    assert calls == [("ETHUSDT", "1d", 180, before, True)]
    assert payload["history"] == {
        "added": 180,
        "before": before,
        "oldestEpoch": older[0]["time"],
        "loaded": 360,
        "exhausted": False,
        "capped": False,
    }
    assert len(payload["dataset"]["data"]) == 360
    assert payload["dataset"]["computedIndicators"] == ["fvg", "opens"]
    assert payload["dataset"]["lines"] == []


def test_history_exhausted_and_capped_do_not_fetch():
    existing = rows(180)
    orig = ac.candles
    try:
        ac.candles = lambda *a, **kw: []
        payload = ac.history_payload(
            "ETHUSDT", "1d", existing[0]["time"], existing,
            ["fvg", "opens"])
        assert payload["history"]["added"] == 0
        assert payload["history"]["exhausted"] is True

        def forbidden(*a, **kw):
            raise AssertionError("capped history must not fetch")
        ac.candles = forbidden
        full = rows(ac.HISTORY_MAX_BARS)
        payload = ac.history_payload(
            "ETHUSDT", "1d", full[0]["time"], full, ["fvg", "opens"])
        assert payload["history"]["capped"] is True
        assert payload["history"]["loaded"] == ac.HISTORY_MAX_BARS
    finally:
        ac.candles = orig


def test_opens_all_defended_over_loaded_history_no_latest_cap():
    # 20 large bull candles, each open defended by every later
    # closed close; live last bar closes through all opens and
    # must not un-defend. Latest-12 cap made older opens flap
    # away as history chunks landed (Tony Dec 21 2026).
    data = []
    price = 100.0
    for i in range(20):
        close = price * 1.03
        data.append({"time": 1700000000 + i * 86400, "open": price,
                     "high": close, "low": price, "close": close})
        price = close
    data.append({"time": 1700000000 + 20 * 86400, "open": price,
                 "high": price, "low": 1.0, "close": 1.0})
    opens = ac.open_levels(data)
    assert len(opens) == 20
    assert [o["idx"] for o in opens] == list(range(20))
    assert opens[0]["start"] == data[0]["time"]
    # Prepend identity: same start epochs, idx shifts by chunk.
    merged = rows(180, start=data[0]["time"] - 180 * 86400) + data
    merged_opens = ac.open_levels(merged)
    assert [o["start"] for o in merged_opens[-20:]] == \
        [o["start"] for o in opens]
    assert [o["idx"] for o in merged_opens[-20:]] == \
        [o["idx"] + 180 for o in opens]


def test_trend_window_bounds_compute():
    seen = {}
    orig = ac.trendlines
    try:
        def spy(trend_rows, closed=None):
            seen["n"] = len(trend_rows)
            seen["closed"] = closed
            return []
        ac.trendlines = spy
        ac.dataset("1d", rows(1980), ["trends"], "ETHUSDT")
    finally:
        ac.trendlines = orig
    assert seen["n"] == ac.TREND_COMPUTE_WINDOW == 540
    assert seen["closed"] <= 540


if __name__ == "__main__":
    test_trends_off_by_default()
    test_merge_dedupe_existing_wins_and_cap()
    test_history_payload_fetches_before_and_computes_selected_only()
    test_history_exhausted_and_capped_do_not_fetch()
    test_opens_all_defended_over_loaded_history_no_latest_cap()
    test_trend_window_bounds_compute()
    print("history prepend tests pass")
