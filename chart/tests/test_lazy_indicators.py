#!/usr/bin/env python3
"""Lazy indicators (Tony Dec 20 2026): only selected groups
compute, cache per symbol/tf/bar, invalidation on new bar /
toggle. Offline, deterministic bars."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "core"))
import analysis_chart as ac


def rows(n=181, start=1700000000, step=86400):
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


def test_only_selected_groups_compute():
    calls = []
    orig = {name: getattr(ac, name)
            for name in ("fvgs", "trendlines", "open_levels")}
    try:
        for name, fn in orig.items():
            def spy(*args, _name=name, _fn=fn, **kw):
                calls.append(_name)
                return _fn(*args, **kw)
            setattr(ac, name, spy)
        ds = ac.dataset("1d", rows(), ["fvg"], "ETHUSDT")
        assert calls == ["fvgs"], calls
        assert ds["computedIndicators"] == ["fvg"]
        assert ds["lines"] == [] and ds["opens"] == []
        calls.clear()
        ds = ac.dataset("1d", rows(), [], "ETHUSDT")
        assert calls == [], calls
        assert ds["computedIndicators"] == []
        assert ds["fvg"] == ds["lines"] == ds["opens"] == []
    finally:
        for name, fn in orig.items():
            setattr(ac, name, fn)


def test_toggle_dict_maps_subtoggles_to_groups():
    assert ac.normalize_indicators(None) == ac.DEFAULT_INDICATOR_GROUPS == ("fvg", "opens")
    assert ac.normalize_indicators(
        {"fvg": False, "fvgInvalidated": True}) == ("fvg",)
    assert ac.normalize_indicators(
        {"activeTrends": False, "brokenTrends": True,
         "invalidatedTrends": False, "opens": True}) == (
            "trends", "opens")
    assert ac.normalize_indicators(
        {"midpoints": True, "positions": True}) == ()
    try:
        ac.normalize_indicators(["rsi"])
    except ValueError:
        pass
    else:
        raise AssertionError("unknown group must fail loud")


def test_cache_per_symbol_tf_bar_and_toggle():
    cache = ac.IndicatorCache()
    data = rows()
    first = ac.dataset("1d", data, ["fvg"], "ETHUSDT", cache)
    assert cache.computations == 1
    # Toggle another group on: only the missing group computes.
    second = ac.dataset("1d", data, ["fvg", "opens"],
                        "ETHUSDT", cache)
    assert cache.computations == 2
    assert cache.hits == 1
    assert second["fvg"] is first["fvg"]
    # Toggle off/on inside the period: hit, no recompute.
    ac.dataset("1d", data, [], "ETHUSDT", cache)
    ac.dataset("1d", data, ["fvg", "opens"], "ETHUSDT", cache)
    assert cache.computations == 2
    # Symbol / timeframe are separate keys.
    ac.dataset("1d", data, ["fvg"], "BTCUSDT", cache)
    ac.dataset("4h", data, ["fvg"], "ETHUSDT", cache)
    assert cache.computations == 4


def test_new_bar_invalidates():
    cache = ac.IndicatorCache()
    data = rows()
    before = ac.dataset("1d", data, ["fvg"], "ETHUSDT", cache)
    # Append a bar far in the future: the previously live bar
    # is now closed, so the closed-bar key changes.
    later = data + [{
        "time": data[-1]["time"] + 86400 * 30,
        "open": data[-1]["close"],
        "high": data[-1]["close"] * 1.01,
        "low": data[-1]["close"] * 0.99,
        "close": data[-1]["close"],
    }]
    after = ac.dataset("1d", later, ["fvg"], "ETHUSDT", cache)
    assert after["barKey"] != before["barKey"]
    assert cache.computations == 2
    # A revised closed bar also invalidates (fingerprint).
    revised = [dict(r) for r in data]
    revised[10]["close"] *= 1.05
    changed = ac.dataset("1d", revised, ["fvg"], "ETHUSDT", cache)
    assert changed["barKey"] != before["barKey"]
    assert cache.computations == 3


def test_cache_bounded():
    cache = ac.IndicatorCache(max_entries=2)
    data = rows(60)
    for symbol in ("A", "B", "C"):
        ac.dataset("1d", data, ["fvg"], symbol, cache)
    assert len(cache) == 2


def test_render_selected_only_and_disabled_toggles():
    html = ac.render("ETHUSDT", "1d", rows(), indicators=["fvg"])
    assert 'id="fvgToggle" checked' in html
    assert 'id="lineToggle" disabled' in html
    assert 'id="openToggle" disabled' in html
    assert "Not computed in this render" in html
    assert '"computedIndicators": ["fvg"]' in html
    assert "ensureMidDots" in html
    # Default render: trends off by default (Dec 21 2026).
    html = ac.render("ETHUSDT", "1d", rows())
    assert 'id="lineToggle" disabled' in html
    assert '"computedIndicators": ["fvg", "opens"]' in html


if __name__ == "__main__":
    test_only_selected_groups_compute()
    test_toggle_dict_maps_subtoggles_to_groups()
    test_cache_per_symbol_tf_bar_and_toggle()
    test_new_bar_invalidates()
    test_cache_bounded()
    test_render_selected_only_and_disabled_toggles()
    print("lazy indicator tests pass")
