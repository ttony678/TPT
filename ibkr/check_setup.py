#!/usr/bin/env python3
"""Check an IBKR line setup against the latest closed bar.

Usage: check_setup.py <setup.json>
       check_setup.py --anchor-check <setup.json>
Prints one JSON object: trigger / past_target / no_trigger, with the
last closed bar, its close, the line value at that bar, and the gap.

Interval-aware (Nov 24): the setup declares its trigger timeframe
(`timeframe`, default "1h") and its exit timeframe (`exit.timeframe`,
default = trigger timeframe). The checker fetches the native interval
each part needs. 4h bars are aggregated from 1h bars (native bar=4h
was tested Nov 25 and does NOT align to the ET session grid: it is on
a UTC grid with a partial session-start bar, so the aggregated source
is kept). Trigger evaluation is generic within TRIGGER_TIMEFRAMES
(30m, 1h, 4h, 1d); other trigger timeframes error loudly. 1d uses
native daily bars (bar=1d, session-aligned, close is the settlement).
1w is not built (weekly bars are calendar-aligned, not session-aligned).

4h grid matches TradingView (Nov 24): TradingView's MES 4h bars
close at 3, 7, and 11 (the user's PT clock), i.e. 3pm, 7pm, 11pm, 3am, 7am,
11am PT, which is 6pm, 10pm, 2am, 6am, 10am, 2pm ET. The grid is
anchored to the 6pm ET session start, NOT to midnight UTC. The checker
aggregates 1h bars into 4h buckets starting at 18:00, 22:00, 02:00,
06:00, 10:00, 14:00 ET, computed in America/New_York via zoneinfo so
daylight savings is handled (the ET clock times stay fixed; the UTC
times shift by an hour when DST changes). Verified Nov 24 against
The user's screenshot: the 22:00-02:00 ET bucket closed at 7154.25, and
his chart's new 11pm PT bar opened at 7154.25. The session break
(5pm-6pm ET) means the 2pm-6pm ET bucket is partial, closing at 5pm
ET with the session. The 1d close is 5pm ET; the 1w close is Friday
5pm ET. Crypto is different: it trades 24/7 on a UTC grid, so 30m
bars tile cleanly into 1h/4h/1d/1w there, but that does not carry over
to MES or stocks, whose sessions define their bars.

Data source: IBKR Client Portal Gateway on hobby-vm (localhost:5000
over SSH), `GET /iserver/marketdata/history` with `outsideRth=true`.
Market data works (verified Nov 25: mdAvailability "S", mktDataDelay
0). The earlier "Chart data unavailable" was an unestablished session,
not a broken build. Yahoo Finance ES=F was retired Nov 25: there is no
fallback feed. If the gateway is unreachable, the session is expired,
or the history returns no bars, the checker errors and the setup is
not evaluated.

The front-month contract is resolved dynamically via secdef, so the
checker does not break when MES rolls (Dec26 -> Mar27 on Dec 18,
2026). The multiplier comes from secdef/info, never hardcoded.

The gateway history includes the forming bar; the checker filters it
out and evaluates only closed bars.

Bar identity: the output carries a `bar` object (timeframe, open_utc,
window_local in PT, label, grid, source_bars, expected_bars, complete)
so a grid mismatch is visible at a glance.

Watermark: the setup file may carry `watermarks` (per timeframe, the
open_utc of the last bar evaluated). The checker compares the newest
closed bar's open to the stored watermark and reports `new` or `same`
per timeframe, plus `missed_bars` for the exit timeframe (bars after
the stored watermark, oldest first, so an exit can walk them in
order). The monitor writes the new open back after evaluating.

Exit: a price level or a line (Nov 25). A line exit evaluates the
entry line's math on the exit timeframe: for each missed bar, the line
value at that bar's open, long hits on a close below the line, short
on a close above it. It reports `exit_line` for the last closed bar.
`exit` has either `price` or `line`, never both.

Limit entry (Nov 25): a setup with `limit_price` and no `line` is a
limit entry. There is no trigger to evaluate (a limit fills on an
intraday touch, a wick can fill it), so the checker reports
`no_trigger` and still evaluates the exit. `line` and `limit_price`
are never both present; both present is an error.

Anchor check: `--anchor-check` verifies the pairing: the setup's
`chart_feed` must be the bar source for this class (CME_MINI:MES1!
for MES), and each anchor price must match an exact OHLC value on its
own bar, to the cent. A mismatch refuses to arm. Exit 0 on ok, 1 on
refusal. The user places anchors with TradingView magnets, so each anchor
price is an exact OHLC value on its bar by construction.

SSH: the ssh call passes `-F /home/hatch/.ssh/config` so it reads the
persistent config. The agent runs as root and `ssh hobby-vm` would
otherwise read /root/.ssh/config, which VM replacements wipe.
"""
import datetime as dt
import json
import math
import os
import subprocess
import sys
import urllib.parse
from zoneinfo import ZoneInfo


def _instrument_lib_dir():
    """The shared lib/ dir holding instrument.py, derived from this
    file's own location (never a hard-coded absolute path). Live
    layout (clone): <root>/ibkr -> <root>/lib."""
    here = os.path.dirname(os.path.abspath(__file__))
    workspace = os.path.dirname(os.path.dirname(os.path.dirname(here)))
    for cand in (os.path.join(workspace, "goals",
                              "monitor",
                              "lib"),
                 os.path.join(os.path.dirname(here), "lib")):
        if os.path.exists(os.path.join(cand, "instrument.py")):
            return cand
    raise ImportError("instrument.py not found relative to %s" % here)


sys.path.insert(0, _instrument_lib_dir())
import instrument  # noqa: E402  (shared Instrument abstraction, Dec 10)
import level as level_lib  # noqa: E402  (shared Level abstraction)

ET = ZoneInfo("America/New_York")
PT = ZoneInfo("America/Los_Angeles")

GATEWAY = "https://localhost:5000/v1/portal"

# chart_feed expected for each exec symbol (the bar source for the class).
CHART_FEED_FOR_SYMBOL = {
    "MES": "CME_MINI:MES1!",
}

# Trigger timeframes the checker can evaluate. Generic within this
# whitelist: each entry needs a bar source and a bar length in seconds.
# 30m bars are aggregated from fine bars (the gateway ignores bar=30m);
# 4h buckets are aggregated from 1h bars on the ET session grid
# (native bar=4h does NOT align to that grid, verified Nov 25, so the
# aggregated source is kept). 1d uses native daily bars (bar=1d),
# session-aligned, close is the settlement. 1w is not built.
TRIGGER_TIMEFRAMES = ("30m", "1h", "4h", "1d")
TRIGGER_BAR_SECONDS = {"30m": 1800, "1h": 3600, "4h": 14400, "1d": 86400}

# Settlement exception gate (Nov 25; pending the Mon Nov 30
# gateway test). A futures trigger/exit evaluated on the settlement
# close does NOT hit the market-close manual-entry rule, because the
# market is still open when the settlement is known (MES 4:00 PM ET
# settlement, session to 5:00 PM ET; crude 2:30 PM ET settlement,
# session to 5:00 PM ET). The gate stays False until the Nov 30 test
# confirms the gateway exposes the settlement in the forming daily
# bar at settlement time. The monitor must NOT use the exception path
# while this is False. Flip to True only after that test confirms.
SETTLEMENT_EXCEPTION_ACTIVE = False


def gateway_get(path):
    """GET a gateway path over SSH to hobby-vm. Returns parsed JSON.

    Raises RuntimeError on SSH failure, non-JSON output, or a gateway
    error body. A 401 (session expired) returns an empty body, which
    fails JSON parsing and is reported as such. Owned by the instrument
    module (Dec 10).
    """
    return instrument.gateway_get(path)


def _gw(path):
    """Late-bound gateway_get (resolved at call time, so a patched
    gateway_get on this module is honored by the instrument)."""
    return gateway_get(path)


def _now_utc():
    """This module's clock (dt is patchable by tests)."""
    return dt.datetime.now(dt.timezone.utc)


def resolve_front_month(symbol):
    """Resolve `symbol` (e.g. MES) to (conid, multiplier) for the
    front-month future, via secdef. Picks the first listed month whose
    maturityDate is today or later. Owned by the instrument (Dec 10).
    """
    return instrument.resolve_front_month(
        symbol, get=_gw, today=_now_utc().strftime("%Y%m%d"))


def fetch_1h_bars(conid, period="5d"):
    """1h bars from the gateway, outsideRth=true.

    Returns (bars, now_price) where bars is a list of dicts with
    open_ts (epoch seconds), open, high, low, close, for CLOSED bars
    only, oldest first; now_price is the forming bar's close (or the
    last closed close if there is no forming bar). Owned by the
    instrument (Dec 10).
    """
    return instrument.fetch_1h_bars(conid, period=period, get=_gw,
                                    now=_now_utc())


def fetch_30m_bars(conid, period="1d"):
    """30m bars from the gateway, aggregated from finer bars.

    The gateway's history endpoint ignores bar=30m (and bar=5m/15m)
    for intraday periods and returns finer bars instead (verified
    Nov 25: bar=5m/15m/30m with period=1d all return 1275 1m bars;
    period=3d returns 2m bars). So fetch the fine bars and aggregate
    them into clock-aligned 30m buckets (:00/:30). Returns (bars,
    now_price) where bars are closed 30m buckets only, oldest first;
    now_price is the last fine bar's close. The 17:00-18:00 ET halt
    leaves two empty buckets, which are simply absent; callers take
    the newest bucket in the list, which skips the halt correctly.
    Owned by the instrument (Dec 10).
    """
    return instrument.fetch_30m_bars(conid, period=period, get=_gw,
                                     now=_now_utc())


def fetch_1d_bars(conid, period="1y"):
    """Daily bars from the gateway, native bar=1d, outsideRth=true.

    Bars open 18:00 ET (session start); the close is the SETTLEMENT
    (MES 4:00 PM ET, crude 2:30 PM ET), not the 5:00 PM ET session
    close (verified Nov 25: daily close 7195.75 vs 1h session close
    7187.50 on Nov 24). Returns (bars, now_price, forming_bar) where
    bars are CLOSED daily bars only, oldest first; now_price is the
    forming bar's close (current price) or the last closed close;
    forming_bar is the forming daily bar dict (open_ts, open, high,
    low, close) or None if there is no forming bar. A bar is closed
    once its session has ended (17:00 ET the day after the bar
    opens). The gateway caps 1d history at ~300 rows (~14 months).
    Owned by the instrument (Dec 10).
    """
    return instrument.fetch_1d_bars(conid, period=period, get=_gw,
                                    now=_now_utc())


class _CheckerFeed:
    """The instrument's data feed: this module's own functions, looked
    up at call time (so tests patching resolve_front_month /
    fetch_*_bars on this module still apply)."""
    @staticmethod
    def resolve_front_month(symbol):
        return resolve_front_month(symbol)

    @staticmethod
    def fetch_1h_bars(*a, **k):
        return fetch_1h_bars(*a, **k)

    @staticmethod
    def fetch_30m_bars(*a, **k):
        return fetch_30m_bars(*a, **k)

    @staticmethod
    def fetch_1d_bars(*a, **k):
        return fetch_1d_bars(*a, **k)


_FEED = _CheckerFeed

# The ET session grid (4h buckets, report-bar hierarchy, grid labels,
# session close) is symbol-independent across CME futures; this checker
# is MES-only (CHART_FEED_FOR_SYMBOL), so MES answers the grid.
_GRID = instrument.CMEInstrument("MES", feed=_FEED)


def _settlement_instrument(symbol):
    """The CME instrument for a setup's symbol, for its settlement time
    (per-symbol). Used only on the gated settlement path."""
    return instrument.CMEInstrument(symbol, feed=_FEED)


# Bar-index line math (Nov 25, 2026). A line's slope is per BAR INDEX
# (TradingView bar numbers), not per timestamp hour. The venue's
# history only returns bars for times the market was open, so counting
# the returned bars automatically skips the daily halt, weekends and
# holidays. Timestamp-hour counting overstates the slope by the number
# of non-trading hours (verified live: 154 hours vs 102 bars for the
# MES ray, a 126-point error). Never count timestamp hours here.
# The counting itself lives on the instrument module (Dec 10), next to
# the shared Line class; same functions, same results.
count_bars_between = instrument.count_bars_between
count_4h_between = instrument.count_4h_between


def covering_1h(conid, anchor_ts, bars=None):
    """1h bars whose earliest open is at or before `anchor_ts`.

    Reuses `bars` when they already cover the anchor (no extra
    request); otherwise escalates the period (10d, 1m, 3m) until the
    anchor is covered. Errors loudly if even the longest period does
    not reach the anchor, rather than silently counting from a
    truncated history. The gateway caps 1h history at ~1000 bars
    (period 3m covers ~2 months), so an older anchor is uncountable.
    """
    if bars and bars[0]["open_ts"] <= anchor_ts:
        return bars
    periods = ("10d", "1m", "3m") if bars else ("5d", "10d", "1m", "3m")
    for period in periods:
        b, _ = fetch_1h_bars(conid, period=period)
        if b and b[0]["open_ts"] <= anchor_ts:
            return b
    raise RuntimeError(
        "line anchor %s is older than the longest fetchable 1h history "
        "(3m); cannot count bars, refusing to evaluate"
        % dt.datetime.fromtimestamp(
            anchor_ts, tz=dt.timezone.utc).strftime("%Y-%m-%d %H:%M"))


def covering_30m(conid, anchor_ts, bars=None):
    """30m buckets whose earliest open is at or before `anchor_ts`.

    Same contract as covering_1h. The 3m period returns sparse 30m
    buckets (the fine bars are too coarse), so 1m is the longest
    reliable period (~1 month of buckets).
    """
    if bars and bars[0]["open_ts"] <= anchor_ts:
        return bars
    periods = ("3d", "5d", "10d", "1m") if bars else ("1d", "3d", "5d", "10d", "1m")
    for period in periods:
        b, _ = fetch_30m_bars(conid, period=period)
        if b and b[0]["open_ts"] <= anchor_ts:
            return b
    raise RuntimeError(
        "line anchor %s is older than the longest fetchable 30m history "
        "(1m); cannot count bars, refusing to evaluate"
        % dt.datetime.fromtimestamp(
            anchor_ts, tz=dt.timezone.utc).strftime("%Y-%m-%d %H:%M"))


def covering_1d(conid, anchor_ts, bars=None):
    """Daily bars whose earliest open is at or before `anchor_ts`.

    Same contract as covering_1h. The gateway caps 1d history at
    ~300 rows (~14 months, period 2y), so an older anchor is
    uncountable and the checker errors loudly rather than counting
    from a truncated history.
    """
    if bars and bars[0]["open_ts"] <= anchor_ts:
        return bars
    periods = ("1y", "2y") if bars else ("1y", "2y")
    for period in periods:
        b, _, _ = fetch_1d_bars(conid, period=period)
        if b and b[0]["open_ts"] <= anchor_ts:
            return b
    raise RuntimeError(
        "line anchor %s is older than the longest fetchable 1d history "
        "(2y, ~300 bars); cannot count bars, refusing to evaluate"
        % dt.datetime.fromtimestamp(
            anchor_ts, tz=dt.timezone.utc).strftime("%Y-%m-%d %H:%M"))


# Nominal bar-to-bar spacing in seconds, for the interpolation
# fraction when the next line bar has not been fetched yet. Owned by
# the Level abstraction; this name is the same object for callers.
LINE_TF_SECONDS = level_lib.LINE_TF_SECONDS


def line_value_at(line_cfg, line_bars, line_tf, t):
    """Line value at instant t (a datetime), interpolating along the
    ray. Used for decoupled setups (line timeframe != trigger
    timeframe). line_bars is the list of line-timeframe bars (dicts
    with open_ts), oldest first, covering the anchor. Returns the
    interpolated line value at t.

    The ray is a straight line in log-price vs bar index: the value
    at t is anchor2_price * exp(slope * N) where N is the fractional
    line-bar index at t (whole bars from the anchor to the bar
    containing t, plus the fraction of that bar elapsed at t). This
    is a straight ray, not a step function; it matches how
    TradingView draws the ray. For a coupled setup (line timeframe
    == trigger timeframe) the existing whole-bar counting is used
    instead, so this helper is only called when the timeframes
    differ.
    """
    return level_lib.TrendLineLevel.interpolated(
        line_cfg, line_tf).value_at({"instant": t}, line_bars)


def fetch_line_bars(conid, line_tf, anchor_ts):
    """Bars on the LINE timeframe covering the anchor, for a
    decoupled setup (line timeframe != trigger timeframe). Returns
    the list of bar dicts (open_ts, open, high, low, close), oldest
    first. For 4h, the buckets are aggregated from the covering 1h
    bars and converted to bar dicts."""
    if line_tf == "30m":
        return covering_30m(conid, anchor_ts)
    if line_tf == "1h":
        return covering_1h(conid, anchor_ts)
    if line_tf == "1d":
        return covering_1d(conid, anchor_ts)
    # 4h: aggregate the covering 1h bars into buckets, then convert
    # to bar dicts (open_ts, open, high, low, close) for the
    # interpolation helper.
    bars_1h = covering_1h(conid, anchor_ts)
    buckets = aggregate_4h(bars_1h)
    return [{
        "open_ts": int(bk["start_et"].astimezone(dt.timezone.utc).timestamp()),
        "open": bk["open"], "high": bk["high"], "low": bk["low"],
        "close": bk["close"],
    } for bk in buckets]


# 4h bucket boundaries in ET, anchored to the 6pm session start, and the
# bucket helpers: owned by the instrument's ET session grid (Dec 10).
FOUR_H_HOURS_ET = instrument.FOUR_H_HOURS_ET
four_h_bucket_start = instrument.four_h_bucket_start
four_h_expected_bars = instrument.four_h_expected_bars


def aggregate_4h(bars_1h):
    """Aggregate 1h bars into 4h buckets with OHLC.

    Returns a list of dicts sorted by bucket start (ET): open (first
    1h open), high (max), low (min), close (last 1h close), count,
    start_et. Only buckets with at least one 1h bar are returned.
    """
    buckets = {}
    for b in bars_1h:
        bar_et = dt.datetime.fromtimestamp(b["open_ts"], tz=dt.timezone.utc).astimezone(ET)
        start = four_h_bucket_start(bar_et)
        cur = buckets.get(start)
        if cur is None:
            buckets[start] = {"open": b["open"], "high": b["high"],
                              "low": b["low"], "close": b["close"],
                              "count": 1, "start_et": start}
        else:
            cur["high"] = max(cur["high"], b["high"])
            cur["low"] = min(cur["low"], b["low"])
            cur["close"] = b["close"]
            cur["count"] += 1
    return [buckets[s] for s in sorted(buckets)]


def pt_window(open_utc, interval_secs):
    """(window_local, label) for a bar, in the user's PT clock."""
    start_pt = open_utc.astimezone(PT)
    end_pt = (open_utc + dt.timedelta(seconds=interval_secs)).astimezone(PT)
    start_s = start_pt.strftime("%a %-I:%M %p")
    end_s = end_pt.strftime("%-I:%M %p")
    window = "%s - %s PT" % (start_s, end_s)
    label = end_pt.strftime("%-I %p PT bar")
    return window, label


def _short_time(t):
    """Clock time with ':00' dropped and no space before AM/PM
    ('4PM', '10:30PM'). Used by the 1w window (Nov 28)."""
    if t.minute == 0:
        return t.strftime("%-I%p")
    return t.strftime("%-I:%M%p")


def format_report_window(open_utc, close_utc, timeframe):
    """PT window string for the monitor report's Crypto Bar line.

    The 3-letter day abbreviations are omitted (Nov 28) to keep
    the line short: the bar just closed, so the end is the close
    instant and the start is the interval before it. Same-day bars
    show just the times ("1:30 PM - 2:00 PM"); multi-day bars show
    both times ("3:00 PM - 2:00 PM"). 1w is a special case (Nov 28): numeric dates, the time once (the close time), ':00' dropped,
    no spaces around the dash or before AM/PM. Same month:
    "11/23-27, 2PM". Different month: "11/30-12/4, 2PM". (For a CME 1w
    the open time differs from the close time, 3 PM vs 2 PM PT, and the
    open time is dropped; the close time is the one that matters.) No
    " PT" suffix here; the monitor appends it."""
    o = open_utc.astimezone(PT)
    c = close_utc.astimezone(PT)
    if timeframe == "1w":
        open_s = o.strftime("%m/%d")
        if o.month == c.month and o.year == c.year:
            close_s = c.strftime("%d")
        else:
            close_s = c.strftime("%m/%d")
        return "%s-%s, %s" % (open_s, close_s, _short_time(c))
    if o.date() == c.date():
        return "%s - %s" % (o.strftime("%-I:%M %p"),
                            c.strftime("%-I:%M %p"))
    return "%s - %s" % (o.strftime("%-I:%M %p"),
                        c.strftime("%-I:%M %p"))


def resolve_report_bar_mes(close_utc):
    """Most significant timeframe whose bar closes at close_utc (MES,
    ET session grid). Returns (timeframe, open_utc, close_utc).

    Hierarchy 1w > 1d > 4h > 1h > 30m. 1w closes Friday 17:00 ET,
    1d closes 17:00 ET, 4h closes 22:00/02:00/06:00/10:00/14:00/17:00
    ET, 1h on the hour, 30m otherwise. The 1d bar opens the previous
    day 18:00 ET; the 1w bar opens Monday 18:00 ET; the 4h window is
    the bucket ending at the close (the 14:00 ET bucket holds 3 bars,
    14:00-17:00 ET)."""
    return _GRID.report_bar_for_close(close_utc)


def bar_identity_1h(bar, timeframe="1h"):
    window, label = pt_window(
        dt.datetime.fromtimestamp(bar["open_ts"], tz=dt.timezone.utc), 3600)
    return {
        "timeframe": timeframe,
        "open_utc": dt.datetime.fromtimestamp(
            bar["open_ts"], tz=dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "window_local": window,
        "label": label,
        "grid": _GRID.grid_label(),
        "source_bars": 1,
        "expected_bars": 1,
        "complete": True,
    }


def bar_identity_30m(bar):
    window, label = pt_window(
        dt.datetime.fromtimestamp(bar["open_ts"], tz=dt.timezone.utc), 1800)
    return {
        "timeframe": "30m",
        "open_utc": dt.datetime.fromtimestamp(
            bar["open_ts"], tz=dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "window_local": window,
        "label": label,
        "grid": _GRID.grid_label("30m"),
        "source_bars": 1,
        "expected_bars": 1,
        "complete": True,
    }


def bar_identity_4h(bucket, now):
    """Bar identity for a 4h bucket. complete means the bucket holds
    its expected 1h bars and its window has fully elapsed; a short
    bucket whose window has elapsed is truncated (complete false)."""
    start_utc = bucket["start_et"].astimezone(dt.timezone.utc)
    window, label = pt_window(start_utc, 4 * 3600)
    expected = four_h_expected_bars(bucket["start_et"])
    end_et = bucket["start_et"] + dt.timedelta(hours=4)
    window_elapsed = end_et <= now.astimezone(ET)
    complete = bucket["count"] == expected and window_elapsed
    return {
        "timeframe": "4h",
        "open_utc": start_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "window_local": window,
        "label": label,
        "grid": _GRID.grid_label(),
        "source_bars": bucket["count"],
        "expected_bars": expected,
        "complete": complete,
    }


def bar_identity_1d(bar):
    """Bar identity for a daily bar. The bar opens 18:00 ET; its
    close is the settlement (4:00 PM ET for MES), and the session
    ends 17:00 ET. The window is the session (23h)."""
    open_utc = dt.datetime.fromtimestamp(bar["open_ts"], tz=dt.timezone.utc)
    window, label = pt_window(open_utc, 23 * 3600)
    return {
        "timeframe": "1d",
        "open_utc": open_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "window_local": window,
        "label": label,
        "grid": _GRID.grid_label(),
        "source_bars": 1,
        "expected_bars": 1,
        "complete": True,
    }


def watermark_status(setup, timeframe, newest_open_utc):
    """Compare the newest closed bar's open to the stored watermark."""
    stored = (setup.get("watermarks") or {}).get(timeframe)
    newest = newest_open_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "timeframe": timeframe,
        "newest_open_utc": newest,
        "stored": stored,
        "status": "same" if stored == newest else "new",
    }


def trigger_already_evaluated(setup, timeframe, newest_open_utc):
    """True when the stored trigger watermark already sits on the
    newest closed bar (entry placed, or an edit seeded it past
    that bar, Batch C item 8): the trigger must not fire or
    past-target on it again. Mirrors the Bitunix checker."""
    return watermark_status(
        setup, timeframe, newest_open_utc)["status"] == "same"


def creation_bar_ibkr(setup, bars, bar_secs):
    """The bar most recent when the setup was created (option a, Nov 26).

    Same gap as the Bitunix checker: a setup created after its trigger
    bar closed is never evaluated on that bar. On the first run for a
    setup (no watermark for the trigger timeframe), find the bar whose
    close is the last one at or before the setup's `created` time, from
    the already-fetched bars (oldest first for IBKR). Returns
    (bar_open_dt, bar_close) or None when there is no gap to cover."""
    if (setup.get("watermarks") or {}).get(
            (setup.get("timeframe") or "1h").lower()):
        return None
    created = setup.get("created")
    if not created:
        return None
    try:
        created_dt = dt.datetime.fromisoformat(created.replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    if created_dt.tzinfo is None:
        created_dt = created_dt.replace(tzinfo=dt.timezone.utc)
    # Oldest first: scan from the end (newest) back to the first bar
    # whose close is at or before creation.
    for b in reversed(bars):
        b_open = dt.datetime.fromtimestamp(b["open_ts"], tz=dt.timezone.utc)
        if b_open + dt.timedelta(seconds=bar_secs) <= created_dt:
            return (b_open, b["close"])
    return None


CATEGORIES = ("thesis", "reps")
REVIEW_DIRECTIONS = ("right", "wrong")
REVIEW_EXITS = ("too_tight", "right", "too_wide")
IMAGE_ROLES = ("creation", "entry", "close", "review")


def validate_category_review(setup):
    """Validate the category/review fields (Dec 3): `category` is
    "thesis" or "reps" when present; `review` (closed setups only) is
    an object with direction right|wrong, exit too_tight|right|
    too_wide, and an optional string note. Missing fields are fine:
    old files are uncategorized and unreviewed, no error. Returns the
    error string, or None when valid."""
    cat = setup.get("category")
    if cat is not None and cat not in CATEGORIES:
        return "category must be thesis or reps, not %r" % (cat,)
    review = setup.get("review")
    if review is None:
        return None
    if not isinstance(review, dict):
        return "review must be an object, not %r" % (review,)
    direction = review.get("direction")
    if direction not in REVIEW_DIRECTIONS:
        return "review.direction must be right or wrong, not %r" % (direction,)
    exit_tag = review.get("exit")
    if exit_tag not in REVIEW_EXITS:
        return "review.exit must be too_tight, right, or too_wide, not %r" % (exit_tag,)
    note = review.get("note")
    if note is not None and not isinstance(note, str):
        return "review.note must be a string, not %r" % (note,)
    return None


def validate_images(setup):
    """Validate the images field (Dec 3): a list of entries, each an
    object with `file` (the filename only, no directory part) and
    `role` one of creation|entry|close|review, plus an optional string
    `label` (the user's words for what the image shows, never invented)
    and an optional string `added_at` (full ISO-8601 timestamp).
    Missing field is fine: old files carry no images, no error. No
    file-exists check here: a missing file must not spam the monitor
    every 30 minutes. Returns the error string, or None when valid."""
    images = setup.get("images")
    if images is None:
        return None
    if not isinstance(images, list):
        return "images must be a list, not %r" % (images,)
    for entry in images:
        if not isinstance(entry, dict):
            return "images entries must be objects, not %r" % (entry,)
        name = entry.get("file")
        if not isinstance(name, str) or not name:
            return "images[].file must be a non-empty string, not %r" % (name,)
        if "/" in name or "\\" in name or name in (".", ".."):
            return "images[].file must be a filename only, not %r" % (name,)
        role = entry.get("role")
        if role not in IMAGE_ROLES:
            return ("images[].role must be creation, entry, close, or "
                    "review, not %r" % (role,))
        label = entry.get("label")
        if label is not None and not isinstance(label, str):
            return "images[].label must be a string, not %r" % (label,)
        added_at = entry.get("added_at")
        if added_at is not None and not isinstance(added_at, str):
            return "images[].added_at must be a string, not %r" % (added_at,)
    return None


def err(reason, **extra):
    out = {"status": "error", "reason": reason}
    out.update(extra)
    print(json.dumps(out))
    sys.exit(1)


def _reject_json_constant(name):
    raise ValueError("invalid JSON constant %s in setup file" % name)


def load_setup_file(path):
    """Load a setup file, rejecting NaN/Infinity literals at parse
    (audit item 6). Raises ValueError on bad JSON or a non-object."""
    with open(path, "r", encoding="utf-8") as f:
        setup = json.load(f, parse_constant=_reject_json_constant)
    if not isinstance(setup, dict):
        raise ValueError("setup file is not a JSON object")
    return setup


def checked_direction(setup):
    """The setup direction, lowercase; anything not long/short is an
    error, never a default side (audit item 6). Returns None when
    invalid, for callers that report via err()."""
    direction = setup.get("direction")
    if isinstance(direction, str) \
            and direction.lower() in ("long", "short"):
        return direction.lower()
    return None


def extract_anchors(line_cfg):
    """Anchor dict from a line config: anchor1/anchor2 keys, or an
    `anchors` dict/list. Returns {name: anchor}."""
    anchors = {}
    for key in ("anchor1", "anchor2"):
        if key in line_cfg:
            anchors[key] = line_cfg[key]
    if line_cfg.get("anchors"):
        extra = line_cfg["anchors"]
        if isinstance(extra, dict):
            anchors.update(extra)
        else:
            for i, a in enumerate(extra):
                anchors["anchor%d" % (i + 1)] = a
    return anchors


def anchor_check(setup):
    """Verify the pairing: chart_feed matches the bar source, and each
    anchor price matches an exact OHLC value on its own bar, to the
    cent. Verifies the entry line (`setup["line"]`) and, when the exit
    is a line, the exit line (`setup["exit"]["line"]`) on the EXIT
    timeframe, which may differ from the trigger timeframe. Each
    anchor result carries a `line` label ("entry" or "exit"). Prints
    the result JSON; exit 0 on ok, 1 on refusal."""
    symbol = setup.get("symbol")
    setup_id = setup.get("id")
    if not isinstance(symbol, str) or not symbol:
        out = {"status": "anchor_refused", "setup": setup_id,
               "reason": "symbol is required, got %r" % (symbol,)}
        print(json.dumps(out))
        return 1
    bad = validate_category_review(setup)
    if bad is not None:
        out = {"status": "anchor_refused", "setup": setup_id,
               "reason": bad}
        print(json.dumps(out))
        return 1
    bad = validate_images(setup)
    if bad is not None:
        out = {"status": "anchor_refused", "setup": setup_id,
               "reason": bad}
        print(json.dumps(out))
        return 1
    line = setup.get("line")
    exit_cfg = setup.get("exit") or {}
    exit_line = exit_cfg.get("line")
    # Entry-type dispatch: at most one of line, limit_price,
    # trigger_price. More than one is an error naming the fields.
    # The line + limit_price pair keeps its existing message.
    _present = [n for n, v in (("line", line),
                               ("limit_price", setup.get("limit_price")),
                               ("trigger_price", setup.get("trigger_price")))
                if v is not None]
    if len(_present) > 1:
        if set(_present) == {"line", "limit_price"}:
            reason = "setup has both line and limit_price; never both"
        else:
            reason = ("setup has multiple entry types; only one of line, "
                      "limit_price, trigger_price (%s)" % ", ".join(_present))
        out = {"status": "anchor_refused", "setup": setup_id,
               "reason": reason}
        print(json.dumps(out))
        return 1
    if line is None and exit_line is None:
        if setup.get("limit_price") is not None:
            reason = "limit entry, no line, no anchors, nothing to verify"
        elif setup.get("trigger_price") is not None:
            reason = "Price entry, no line, no anchors"
        else:
            reason = "no line; market-entry setup, nothing to verify"
        out = {"status": "anchor_ok", "setup": setup_id,
               "reason": reason}
        print(json.dumps(out))
        return 0
    expected_feed = CHART_FEED_FOR_SYMBOL.get(symbol)
    chart_feed = setup.get("chart_feed")
    if expected_feed is None:
        out = {"status": "anchor_refused", "setup": setup_id,
               "reason": "unknown chart_feed for symbol %s; cannot verify pairing" % symbol}
        print(json.dumps(out))
        return 1
    if chart_feed != expected_feed:
        out = {"status": "anchor_refused", "setup": setup_id,
               "reason": "chart_feed mismatch: setup says %s, bar source is %s"
                         % (chart_feed, expected_feed),
               "chart_feed": chart_feed, "expected_feed": expected_feed}
        print(json.dumps(out))
        return 1
    trigger_tf = (setup.get("timeframe") or "1h").lower()
    # The entry line lives on the LINE timeframe (decoupled, Nov 25);
    # when line_timeframe is absent it defaults to the trigger
    # timeframe (the coupled behavior, unchanged).
    line_tf = (setup.get("line_timeframe") or trigger_tf).lower()
    exit_tf = (exit_cfg.get("timeframe") or trigger_tf).lower()
    # 1d line rule (Nov 25): a 1d trigger needs a line on 4h or
    # higher. A 1d close breaking a 1h or 30m line is noise.
    if trigger_tf == "1d" and line is not None and line_tf in ("30m", "1h"):
        out = {"status": "anchor_refused", "setup": setup_id,
               "reason": "1d trigger requires a line on 4h or higher, not %s" % line_tf}
        print(json.dumps(out))
        return 1
    timeframes = set()
    if line is not None:
        timeframes.add(line_tf)
    if exit_line is not None:
        timeframes.add(exit_tf)
    for tf in sorted(timeframes):
        if tf not in TRIGGER_TIMEFRAMES:
            out = {"status": "anchor_refused", "setup": setup_id,
                   "reason": "anchor check supports %s, not %s" % (
                       ", ".join(TRIGGER_TIMEFRAMES), tf)}
            print(json.dumps(out))
            return 1
    try:
        conid, _mult = resolve_front_month(symbol)
    except Exception as e:
        out = {"status": "anchor_refused", "setup": setup_id,
               "reason": "cannot resolve front-month conid for %s: %s" % (symbol, e)}
        print(json.dumps(out))
        return 1
    try:
        bars_1h, _now = fetch_1h_bars(conid, period="10d")
    except Exception as e:
        out = {"status": "anchor_refused", "setup": setup_id,
               "reason": "ibkr gateway history unreachable: %s" % e}
        print(json.dumps(out))
        return 1
    if not bars_1h:
        out = {"status": "anchor_refused", "setup": setup_id,
               "reason": "no closed 1h bars in gateway history"}
        print(json.dumps(out))
        return 1
    buckets_4h = aggregate_4h(bars_1h) if "4h" in timeframes else None
    bars_30m = None
    if "30m" in timeframes:
        try:
            bars_30m, _np30 = fetch_30m_bars(conid, period="5d")
        except Exception as e:
            out = {"status": "anchor_refused", "setup": setup_id,
                   "reason": "ibkr gateway 30m history unreachable: %s" % e}
            print(json.dumps(out))
            return 1
        if not bars_30m:
            out = {"status": "anchor_refused", "setup": setup_id,
                   "reason": "no closed 30m bars in gateway history"}
            print(json.dumps(out))
            return 1
    bars_1d = None
    if "1d" in timeframes:
        try:
            bars_1d, _np1d, _fb1d = fetch_1d_bars(conid, period="2y")
        except Exception as e:
            out = {"status": "anchor_refused", "setup": setup_id,
                   "reason": "ibkr gateway 1d history unreachable: %s" % e}
            print(json.dumps(out))
            return 1
        if not bars_1d:
            out = {"status": "anchor_refused", "setup": setup_id,
                   "reason": "no closed 1d bars in gateway history"}
            print(json.dumps(out))
            return 1

    def find_bar(tf, a_time):
        """(bar dict, bar_open) for the bar at `a_time` on timeframe
        `tf`, or (None, None)."""
        if tf == "30m":
            for b in bars_30m:
                if b["open_ts"] == int(a_time.timestamp()):
                    return ({"open": b["open"], "high": b["high"],
                             "low": b["low"], "close": b["close"]}, a_time)
            return (None, None)
        if tf == "1h":
            for b in bars_1h:
                if b["open_ts"] == int(a_time.timestamp()):
                    return ({"open": b["open"], "high": b["high"],
                             "low": b["low"], "close": b["close"]}, a_time)
            return (None, None)
        if tf == "1d":
            for b in bars_1d:
                if b["open_ts"] == int(a_time.timestamp()):
                    return ({"open": b["open"], "high": b["high"],
                             "low": b["low"], "close": b["close"]}, a_time)
            return (None, None)
        a_et = a_time.astimezone(ET)
        start = four_h_bucket_start(a_et)
        for bk in buckets_4h:
            if bk["start_et"] == start:
                return ({"open": bk["open"], "high": bk["high"],
                         "low": bk["low"], "close": bk["close"]},
                        start.astimezone(dt.timezone.utc))
        return (None, None)

    def check_line(line_cfg, tf, label):
        """Check one line's anchors on timeframe `tf`. Returns
        (results, refused)."""
        results = []
        refused = False
        anchors = extract_anchors(line_cfg)
        if len(anchors) != 2:
            # Batch E item 14: exactly two anchors define a line.
            return ([{"line": label, "anchor": None, "price": None,
                      "matched_field": None,
                      "reason": "%s line must carry exactly two "
                                "anchors, got %d"
                                % (label, len(anchors))}], True)
        for name, a in sorted(anchors.items()):
            price = float(a["price"])
            a_time = dt.datetime.strptime(a["time_utc"], "%Y-%m-%d %H:%M")
            a_time = a_time.replace(tzinfo=dt.timezone.utc)
            bar, bar_open = find_bar(tf, a_time)
            if bar is None:
                results.append({"line": label, "anchor": name, "price": price,
                                "bar_open_utc": a_time.strftime("%Y-%m-%dT%H:%M:%SZ"),
                                "matched_field": None,
                                "reason": "anchor bar not in gateway history"})
                refused = True
                continue
            matched = None
            for field in ("open", "high", "low", "close"):
                if round(bar[field], 2) == round(price, 2):
                    matched = field
                    break
            if matched is None:
                refused = True
            results.append({
                "line": label, "anchor": name, "price": price,
                "bar_open_utc": bar_open.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "matched_field": matched,
                "bar": bar,
            })
        return results, refused

    all_results = []
    refused = False
    failed_lines = []
    if line is not None:
        r, f = check_line(line, line_tf, "entry")
        all_results.extend(r)
        if f:
            refused = True
            failed_lines.append("entry")
    if exit_line is not None:
        r, f = check_line(exit_line, exit_tf, "exit")
        all_results.extend(r)
        if f:
            refused = True
            failed_lines.append("exit")
    out = {"status": "anchor_ok" if not refused else "anchor_refused",
           "setup": setup_id, "chart_feed": chart_feed,
           "anchors": all_results}
    if refused:
        out["reason"] = "%s line: one or more anchors do not match an exact OHLC value on their bar to the cent" % " and ".join(failed_lines)
    print(json.dumps(out))
    return 0 if not refused else 1


def main():
    args = sys.argv[1:]
    if args and args[0] == "--anchor-check":
        if len(args) != 2:
            err("usage: check_setup.py --anchor-check <setup.json>")
        try:
            setup = load_setup_file(args[1])
        except (OSError, ValueError) as e:
            err("setup file unreadable: %s" % e)
        sys.exit(anchor_check(setup))
    if len(args) != 1:
        err("usage: check_setup.py <setup.json> [--anchor-check <setup.json>]")
    try:
        setup = load_setup_file(args[0])
    except (OSError, ValueError) as e:
        err("setup file unreadable: %s" % e)
    symbol = setup.get("symbol")
    if not isinstance(symbol, str) or not symbol:
        err("symbol is required, got %r" % (symbol,),
            setup=setup.get("id"))
    direction = checked_direction(setup)
    if direction is None:
        err("direction must be long|short, got %r"
            % (setup.get("direction"),), setup=setup.get("id"))
    # Missing target key is normal no-TP, not a crash (audit item 6).
    target = setup.get("target")
    if target is not None and (
            not isinstance(target, (int, float))
            or isinstance(target, bool)
            or not math.isfinite(target) or target <= 0):
        err("target must be a finite positive number, got %r"
            % (target,), setup=setup.get("id"))

    bad = validate_category_review(setup)
    if bad is not None:
        err(bad, setup=setup.get("id"))

    bad = validate_images(setup)
    if bad is not None:
        err(bad, setup=setup.get("id"))

    timeframe = (setup.get("timeframe") or "1h").lower()
    # The entry line lives on the LINE timeframe (decoupled, Nov 25);
    # when line_timeframe is absent it defaults to the trigger
    # timeframe (the coupled behavior, unchanged).
    line_tf = (setup.get("line_timeframe") or timeframe).lower()
    exit_cfg = setup.get("exit") or {}
    exit_tf = (exit_cfg.get("timeframe") or timeframe).lower()

    # --- Entry-type dispatch: at most one of line, limit_price,
    # trigger_price. More than one is an error naming the fields.
    # The line + limit_price pair keeps its existing message.
    line = setup.get("line")
    limit_price = setup.get("limit_price")
    trigger_price = setup.get("trigger_price")
    _present = [n for n, v in (("line", line),
                               ("limit_price", limit_price),
                               ("trigger_price", trigger_price))
                if v is not None]
    if len(_present) > 1:
        if set(_present) == {"line", "limit_price"}:
            err("setup has both line and limit_price; never both",
                setup=setup.get("id"))
        err("setup has multiple entry types; only one of line, "
            "limit_price, trigger_price (%s)" % ", ".join(_present),
            setup=setup.get("id"))
    # 1d line rule (Nov 25): a 1d trigger needs a line on 4h or
    # higher. A 1d close breaking a 1h or 30m line is noise; refuse
    # at setup creation, do not evaluate. Does not apply to a price
    # entry (there is no line).
    if timeframe == "1d" and line is not None and line_tf in ("30m", "1h"):
        err("1d trigger requires a line on 4h or higher, not %s" % line_tf,
            setup=setup.get("id"))
    if line is not None and line_tf not in TRIGGER_TIMEFRAMES:
        err("line timeframe %s not supported yet (%s)" % (
            line_tf, ", ".join(TRIGGER_TIMEFRAMES)),
            setup=setup.get("id"))
    if trigger_price is not None and timeframe not in TRIGGER_TIMEFRAMES:
        err("trigger timeframe %s not supported yet (%s)" % (
            timeframe, ", ".join(TRIGGER_TIMEFRAMES)),
            setup=setup.get("id"))

    try:
        conid, multiplier = resolve_front_month(symbol)
    except Exception as e:
        err("cannot resolve front-month conid for %s: %s" % (symbol, e),
            setup=setup.get("id"))

    try:
        bars_1h, now_price = fetch_1h_bars(conid)
    except Exception as e:
        err("ibkr gateway history unreachable: %s" % e, setup=setup.get("id"))

    if not bars_1h:
        err("no closed 1h bars in gateway history", setup=setup.get("id"))

    now = dt.datetime.now(dt.timezone.utc)
    out = {
        "setup": setup.get("id"),
        "now_price": now_price,
        "data_source": "ibkr_gateway",
        "conid": conid,
        "multiplier": multiplier,
        "timeframe": timeframe,
    }
    # Close instants for the report Bar line: the exit bar's close
    # (preferred) or the trigger bar's close (no exit). Resolved to
    # the most significant timeframe at the end of main().
    trigger_close_dt = None
    exit_close_dt = None

    # --- Trigger evaluation (line, on the trigger timeframe) ---
    # Generic within TRIGGER_TIMEFRAMES: each branch only fetches its
    # bars and finds the last closed bar; the line math and status are
    # shared below. To add a timeframe, add it to TRIGGER_TIMEFRAMES /
    # TRIGGER_BAR_SECONDS and a branch here that sets closed_bar,
    # last_closed_start, bar_id, and recent_bars.
    if line is not None:
        a2 = line["anchor2"]
        a2_time = dt.datetime.strptime(a2["time_utc"], "%Y-%m-%d %H:%M")
        a2_time = a2_time.replace(tzinfo=dt.timezone.utc).timestamp()
        slope = line["log_slope_per_bar"]
        # The trend-line level source; this checker supplies the CME
        # bar-index counting (bars that printed), the level the math.
        # Coupled setups count whole bars (the forming bar adds one
        # index step, below); decoupled setups interpolate.
        if line_tf == timeframe:
            line_level = level_lib.TrendLineLevel.counted(
                line,
                count_4h_between if timeframe == "4h"
                else count_bars_between,
                current_index_offset=1)
        else:
            line_level = level_lib.TrendLineLevel.interpolated(
                line, line_tf)
        if timeframe not in TRIGGER_TIMEFRAMES:
            err("trigger timeframe %s not supported yet (%s)" % (
                timeframe, ", ".join(TRIGGER_TIMEFRAMES)),
                setup=setup.get("id"))
        if timeframe == "30m":
            try:
                bars_tf, _np = fetch_30m_bars(conid)
            except Exception as e:
                err("ibkr gateway 30m history unreachable: %s" % e,
                    setup=setup.get("id"))
            if not bars_tf:
                err("no closed 30m bars in gateway history",
                    setup=setup.get("id"))
            closed_bar = bars_tf[-1]
            last_closed_start = dt.datetime.fromtimestamp(
                closed_bar["open_ts"], tz=dt.timezone.utc)
            bar_id = bar_identity_30m(closed_bar)
            recent_bars = [{"open_utc": dt.datetime.fromtimestamp(
                b["open_ts"], tz=dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "close": b["close"]} for b in bars_tf[-3:]]
            cur_open = _GRID.current_bar_open(now, "30m")
            trigger_close_dt = _GRID.bar_close(last_closed_start, "30m")
        elif timeframe == "1h":
            # Last closed 1h bar, taken from the data (not computed by
            # clock): the 17:00-18:00 ET halt leaves a gap, so a
            # clock-computed open may not exist in the history (e.g.
            # during the 18:00 ET hour the last closed bar is the
            # 16:00 ET bar, not a 17:00 ET bar). bars_1h is
            # closed-only, oldest first, so the last element is the
            # most recent closed bar.
            closed_bar = bars_1h[-1]
            last_closed_start = dt.datetime.fromtimestamp(
                closed_bar["open_ts"], tz=dt.timezone.utc)
            last_closed_ts = int(last_closed_start.timestamp())
            bar_id = bar_identity_1h(closed_bar, "1h")
            recent_bars = [{"open_utc": dt.datetime.fromtimestamp(
                b["open_ts"], tz=dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "close": b["close"]} for b in bars_1h[-3:]]
            cur_open = _GRID.current_bar_open(now, "1h")
            trigger_close_dt = _GRID.bar_close(last_closed_start, "1h")
        elif timeframe == "1d":
            # Native daily bars (bar=1d). The close is the settlement
            # (MES 4:00 PM ET), the session ends 17:00 ET. The last
            # closed bar is the most recent one whose session ended.
            # Settlement exception (gated, pending the Nov 30 test):
            # if the gate is active and now is between the settlement
            # (16:00 ET) and the session end (17:00 ET), evaluate the
            # FORMING daily bar, whose close is the settlement, while
            # the market is still open. The gate is off, so this path
            # is not used yet.
            try:
                bars_1d, _np1d, forming_1d = fetch_1d_bars(conid, period="1y")
            except Exception as e:
                err("ibkr gateway 1d history unreachable: %s" % e,
                    setup=setup.get("id"))
            if not bars_1d:
                err("no closed 1d bars in gateway history",
                    setup=setup.get("id"))
            evaluated_on_settlement = False
            now_et = now.astimezone(ET)
            if (SETTLEMENT_EXCEPTION_ACTIVE and forming_1d is not None
                    and now.astimezone(ET).hour
                    == _settlement_instrument(symbol).settlement_hour_et()):
                # Between the 16:00 ET settlement and the 17:00 ET
                # session end: use the forming bar's settlement close.
                closed_bar = forming_1d
                evaluated_on_settlement = True
            else:
                closed_bar = bars_1d[-1]
            last_closed_start = dt.datetime.fromtimestamp(
                closed_bar["open_ts"], tz=dt.timezone.utc)
            bar_id = bar_identity_1d(closed_bar)
            recent_bars = [{"open_utc": dt.datetime.fromtimestamp(
                b["open_ts"], tz=dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "close": b["close"]} for b in bars_1d[-3:]]
            # The forming daily bar opens at 18:00 ET the next day
            # (24h after the last closed bar's open).
            cur_open = last_closed_start + dt.timedelta(days=1)
            # The bar closes at the session end: 17:00 ET the day
            # after it opens (23h after the open). When evaluated on
            # the settlement, the close instant is the settlement
            # time (16:00 ET) instead.
            if evaluated_on_settlement:
                trigger_close_dt = _settlement_instrument(
                    symbol).settlement_after_open(last_closed_start)
            else:
                trigger_close_dt = _GRID.session_close_after_open(
                    last_closed_start)
            out["evaluated_on_settlement"] = evaluated_on_settlement
        else:  # 4h
            bars_4h = aggregate_4h(bars_1h)
            closed_4h = [(s, bk) for (s, bk) in
                         [(bk["start_et"], bk) for bk in bars_4h]
                         if s + dt.timedelta(hours=4) <= now.astimezone(ET)]
            if not closed_4h:
                err("no closed 4h bar in gateway history (trigger)",
                    setup=setup.get("id"))
            bucket_start, bucket = closed_4h[-1]
            last_closed_start = bucket_start.astimezone(dt.timezone.utc)
            closed_bar = {"open_ts": int(last_closed_start.timestamp()),
                          "close": bucket["close"]}
            bar_id = bar_identity_4h(bucket, now)
            recent_bars = [{"open_utc": bk["start_et"].astimezone(
                dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "close": bk["close"]} for bk in bars_4h[-3:]]
            cur_open = _GRID.current_bar_open(now, "4h")
            # Bucket close is the close of its last 1h bar (the 14:00
            # ET bucket holds 3 bars, so it closes 17:00 ET, not 18:00).
            trigger_close_dt = last_closed_start + dt.timedelta(
                hours=bucket["count"])
        close = closed_bar["close"]
        last_closed_ts = int(last_closed_start.timestamp())
        # Line value by BAR INDEX, not timestamp hours. Count the bars
        # that actually printed between the anchor and the target bar;
        # the halt, weekends and holidays contribute nothing. The
        # counting list must cover the anchor (escalate the fetch when
        # it does not); reusing the already-fetched bars when they do.
        if line_tf == timeframe:
            # Coupled: the line and the trigger share a timeframe.
            # Whole-bar counting on that timeframe (unchanged).
            if timeframe == "30m":
                count_list = covering_30m(conid, a2_time, bars_tf)
            elif timeframe == "1h":
                count_list = covering_1h(conid, a2_time, bars_1h)
            elif timeframe == "1d":
                count_list = covering_1d(conid, a2_time, bars_1d)
            else:  # 4h: count 4h buckets, not 1h bars (slope is per 4h bar).
                count_list_1h = covering_1h(conid, a2_time, bars_1h)
                count_list = aggregate_4h(count_list_1h)
            # The forming value adds 1 for the forming bar itself (it
            # is a bar, just incomplete), via the level's current-bar
            # convention. During the halt hour the forming bar does
            # not exist, so forming_line may be one slope step low then;
            # it is informational only.
            line_value = line_level.value_at(closed_bar, count_list)
            forming_line = line_level.current_value(
                {"open_utc": cur_open}, count_list)
        else:
            # Decoupled: the line lives on line_tf, the trigger fires
            # on timeframe closes. Interpolate the level at the
            # trigger bar's close instant (and at now for the forming
            # line). The line-timeframe bars cover the anchor.
            line_bars = fetch_line_bars(conid, line_tf, a2_time)
            line_value = line_level.value_at(
                {"instant": trigger_close_dt, "close": close}, line_bars)
            forming_line = line_level.current_value(
                {"instant": now}, line_bars)
        gap = close - line_value
        out["closed_bar_utc"] = last_closed_start.strftime("%Y-%m-%d %H:%M")
        out["close"] = close
        out["line"] = round(line_value, 1)
        out["gap"] = round(gap, 1)
        out["target"] = target
        out["forming_bar_line"] = round(forming_line, 1)
        out["bar"] = bar_id
        out["bars"] = recent_bars
        out["watermark"] = {
            "trigger": watermark_status(setup, timeframe, last_closed_start),
        }
        if direction == "short":
            if target is not None and close < line_value and close <= target:
                status = "past_target"
            elif close < line_value:
                status = "trigger"
            else:
                status = "no_trigger"
        else:
            if target is not None and close > line_value and close >= target:
                status = "past_target"
            elif close > line_value:
                status = "trigger"
            else:
                status = "no_trigger"
        if trigger_already_evaluated(setup, timeframe,
                                     last_closed_start):
            status = "no_trigger"
        out["status"] = status
        # Market-close flag (Nov 25, skill §4 entry flow step 3):
        # if the triggering bar's close coincides with the market
        # close (the session end), the monitor must NOT auto-enter; it
        # notifies for manual entry instead. The settlement exception
        # clears this flag for a 1d futures trigger evaluated on the
        # settlement close while the market is open, but the gate is
        # off (pending the Nov 30 test), so a session-end trigger is
        # always flagged for now.
        if status == "trigger" and trigger_close_dt is not None:
            close_et = trigger_close_dt.astimezone(ET)
            is_session_end = close_et.hour == 17 and close_et.minute == 0
            out["market_close_trigger"] = bool(is_session_end)
        else:
            out["market_close_trigger"] = False
    elif trigger_price is not None:
        # Close-based price entry (Nov 25): enter long on a bar close
        # above trigger_price, short on a close below it. Evaluates
        # only the newest closed bar on the trigger timeframe (same
        # as the line trigger; it does NOT walk missed bars for an
        # entry). Past-target and the market-close rule apply, same
        # as for a line trigger. The 1d line rule does NOT apply
        # (there is no line).
        trigger_bars = bars_1h
        if timeframe == "30m":
            buckets, _ = fetch_30m_bars(conid)
            if not buckets:
                err("no 30m buckets available", setup=setup.get("id"))
            trigger_bars = buckets
            closed_bar = buckets[-1]
            last_closed_start = dt.datetime.fromtimestamp(
                closed_bar["open_ts"], tz=dt.timezone.utc)
            bar_id = bar_identity_30m(closed_bar)
            recent_bars = [{"open_utc": dt.datetime.fromtimestamp(
                b["open_ts"], tz=dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "close": b["close"]} for b in buckets[-3:]]
            cur_open = now.replace(minute=0, second=0, microsecond=0)
            trigger_close_dt = last_closed_start + dt.timedelta(minutes=30)
            evaluated_on_settlement = False
        elif timeframe == "1h":
            closed_bar = bars_1h[-1]
            last_closed_start = dt.datetime.fromtimestamp(
                closed_bar["open_ts"], tz=dt.timezone.utc)
            bar_id = bar_identity_1h(closed_bar, "1h")
            recent_bars = [{"open_utc": dt.datetime.fromtimestamp(
                b["open_ts"], tz=dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "close": b["close"]} for b in bars_1h[-3:]]
            cur_open = _GRID.current_bar_open(now, "1h")
            trigger_close_dt = _GRID.bar_close(last_closed_start, "1h")
            evaluated_on_settlement = False
        elif timeframe == "4h":
            bars_4h = aggregate_4h(bars_1h)
            trigger_bars = bars_4h
            closed_4h = [(s, bk) for (s, bk) in
                         [(bk["start_et"], bk) for bk in bars_4h]
                         if s + dt.timedelta(hours=4) <= now.astimezone(ET)]
            if not closed_4h:
                err("no closed 4h bar in gateway history (trigger)",
                    setup=setup.get("id"))
            bucket_start, bucket = closed_4h[-1]
            last_closed_start = bucket_start.astimezone(dt.timezone.utc)
            closed_bar = {"open_ts": int(last_closed_start.timestamp()),
                          "close": bucket["close"]}
            bar_id = bar_identity_4h(bucket, now)
            recent_bars = [{"open_utc": bk["start_et"].astimezone(
                dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "close": bk["close"]} for bk in bars_4h[-3:]]
            cur_open = _GRID.current_bar_open(now, "4h")
            trigger_close_dt = last_closed_start + dt.timedelta(
                hours=bucket["count"])
            evaluated_on_settlement = False
        elif timeframe == "1d":
            bars_1d, _, forming_1d = fetch_1d_bars(conid, period="1y")
            trigger_bars = bars_1d
            if not bars_1d:
                err("no 1d bars available", setup=setup.get("id"))
            evaluated_on_settlement = False
            if (SETTLEMENT_EXCEPTION_ACTIVE and forming_1d is not None
                    and now.astimezone(ET).hour
                    == _settlement_instrument(symbol).settlement_hour_et()):
                closed_bar = forming_1d
                last_closed_start = dt.datetime.fromtimestamp(
                    closed_bar["open_ts"], tz=dt.timezone.utc)
                bar_id = bar_identity_1d(closed_bar)
                recent_bars = [{"open_utc": dt.datetime.fromtimestamp(
                    b["open_ts"], tz=dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "close": b["close"]} for b in bars_1d[-3:]]
                cur_open = now.replace(minute=0, second=0, microsecond=0)
                trigger_close_dt = _settlement_instrument(
                    symbol).settlement_after_open(last_closed_start)
                evaluated_on_settlement = True
            else:
                closed_bar = bars_1d[-1]
                last_closed_start = dt.datetime.fromtimestamp(
                    closed_bar["open_ts"], tz=dt.timezone.utc)
                bar_id = bar_identity_1d(closed_bar)
                recent_bars = [{"open_utc": dt.datetime.fromtimestamp(
                    b["open_ts"], tz=dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "close": b["close"]} for b in bars_1d[-3:]]
                cur_open = now.replace(minute=0, second=0, microsecond=0)
                trigger_close_dt = _GRID.session_close_after_open(
                    last_closed_start)
            out["evaluated_on_settlement"] = evaluated_on_settlement
        else:
            err("trigger timeframe %s not supported yet" % timeframe,
                setup=setup.get("id"))
        close = closed_bar["close"]
        price_level = level_lib.FixedPriceLevel(trigger_price)
        # Creation-time bar (option a, Nov 26): on the first run, the
        # trigger may have fired on the bar most recent at setup
        # creation. 1h only here (bars_1h is always fetched); 30m/4h/1d
        # still evaluate only the newest bar (known gap, follow-up).
        # When the creation bar triggers, it becomes the trigger bar for
        # the output's close/closed_bar_utc (the monitor's placement
        # guard price), the report Bar line, and the market-close flag.
        # The watermark still uses the newest bar.
        eval_open, eval_close = last_closed_start, close
        if timeframe == "1h":
            _cb = creation_bar_ibkr(setup, bars_1h, 3600)
            if _cb is not None and _cb[0] != last_closed_start:
                _c_open, _c_close = _cb
                _c_level = price_level.value_at(
                    {"open_utc": _c_open, "close": _c_close}, trigger_bars)
                if direction == "short":
                    _st = ("past_target"
                           if target is not None and _c_close < _c_level and _c_close <= target
                           else "trigger" if _c_close < _c_level
                           else "no_trigger")
                else:
                    _st = ("past_target"
                           if target is not None and _c_close > _c_level and _c_close >= target
                           else "trigger" if _c_close > _c_level
                           else "no_trigger")
                if _st != "no_trigger":
                    eval_open, eval_close = _c_open, _c_close
                    trigger_close_dt = _c_open + dt.timedelta(hours=1)
        close = eval_close
        level_value = price_level.value_at(
            {"open_utc": eval_open, "close": close}, trigger_bars)
        out["closed_bar_utc"] = eval_open.strftime("%Y-%m-%d %H:%M")
        out["close"] = close
        out["trigger_price"] = trigger_price
        out["gap"] = round(close - level_value, 2)
        out["target"] = target
        out["bar"] = bar_id
        out["bars"] = recent_bars
        out["watermark"] = {
            "trigger": watermark_status(setup, timeframe, last_closed_start),
        }
        if direction == "short":
            if target is not None and close < level_value and close <= target:
                status = "past_target"
            elif close < level_value:
                status = "trigger"
            else:
                status = "no_trigger"
        else:
            if target is not None and close > level_value and close >= target:
                status = "past_target"
            elif close > level_value:
                status = "trigger"
            else:
                status = "no_trigger"
        if trigger_already_evaluated(setup, timeframe,
                                     last_closed_start):
            status = "no_trigger"
        out["status"] = status
        if status == "trigger" and trigger_close_dt is not None:
            close_et = trigger_close_dt.astimezone(ET)
            is_session_end = close_et.hour == 17 and close_et.minute == 0
            out["market_close_trigger"] = bool(is_session_end)
        else:
            out["market_close_trigger"] = False
        if evaluated_on_settlement:
            out["market_close_trigger"] = False
    else:
        # No line, no trigger_price: market-entry setup, or
        # limit-entry setup. No trigger to evaluate.
        out["status"] = "no_trigger"
        out["note"] = ("limit-price entry; no trigger to evaluate"
                       if limit_price is not None
                       else "no line; market-entry setup")

    # --- Exit evaluation (price level or line, on the exit timeframe) ---
    # `exit` has EITHER a `price` (existing) OR a `line` (new). Never both.
    if exit_cfg.get("price") is not None and exit_cfg.get("line") is not None:
        err("exit has both price and line; never both", setup=setup.get("id"))
    if exit_cfg.get("price") is not None or exit_cfg.get("line") is not None:
        out["exit_timeframe"] = exit_tf
        # For a line exit, parse the anchor now so each branch can
        # fetch a bar history covering it (same bar-index counting as
        # the trigger). exit_bars / exit_is_4h are set per branch.
        exit_is_line = exit_cfg.get("line") is not None
        exit_a2_time = None
        if exit_is_line:
            exit_a2_time = dt.datetime.strptime(
                exit_cfg["line"]["anchor2"]["time_utc"], "%Y-%m-%d %H:%M")
            exit_a2_time = exit_a2_time.replace(
                tzinfo=dt.timezone.utc).timestamp()
        exit_bars = None
        exit_series = bars_1h
        exit_is_4h = False
        if exit_tf == "1h":
            # Last closed 1h bar, taken from the data (not computed by
            # clock): the 17:00-18:00 ET halt leaves a gap, so a
            # clock-computed open may not exist in the history.
            exit_bar = bars_1h[-1]
            last_closed_start = dt.datetime.fromtimestamp(
                exit_bar["open_ts"], tz=dt.timezone.utc)
            last_closed_ts = int(last_closed_start.timestamp())
            out["exit_bar_utc"] = last_closed_start.strftime("%Y-%m-%d %H:%M")
            out["exit_close"] = exit_bar["close"]
            out["exit_bar"] = bar_identity_1h(exit_bar, "1h")
            last_closed_open = last_closed_start
            exit_close_dt = last_closed_start + dt.timedelta(hours=1)
            if exit_is_line:
                exit_bars = covering_1h(conid, exit_a2_time, bars_1h)
            wm = watermark_status(setup, "1h", last_closed_start)
            missed = []
            if wm["stored"]:
                stored_dt = dt.datetime.fromisoformat(wm["stored"].replace("Z", "+00:00"))
                missed = [{"open_utc": dt.datetime.fromtimestamp(
                    b["open_ts"], tz=dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "close": b["close"]}
                    for b in bars_1h
                    if dt.datetime.fromtimestamp(b["open_ts"], tz=dt.timezone.utc) > stored_dt]
            else:
                missed = [{"open_utc": last_closed_start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                           "close": exit_bar["close"]}]
        elif exit_tf == "4h":
            bars_4h = aggregate_4h(bars_1h)
            exit_series = bars_4h
            # Last closed 4h bucket: the most recent bucket whose end
            # (start + 4h) is <= now. The forming bucket is excluded.
            closed_4h = [(s, c) for (s, c) in
                         [(bk["start_et"], bk) for bk in bars_4h]
                         if s + dt.timedelta(hours=4) <= now.astimezone(ET)]
            if not closed_4h:
                err("no closed 4h bar in gateway history (exit)",
                    setup=setup.get("id"))
            bucket_start, bucket = closed_4h[-1]
            exit_close = bucket["close"]
            out["exit_bar_et"] = bucket_start.strftime("%Y-%m-%d %H:%M %Z")
            out["exit_bar_utc"] = bucket_start.astimezone(dt.timezone.utc).strftime("%Y-%m-%d %H:%M")
            out["exit_close"] = exit_close
            out["exit_bar"] = bar_identity_4h(bucket, now)
            last_closed_open = bucket_start.astimezone(dt.timezone.utc)
            exit_close_dt = last_closed_open + dt.timedelta(
                hours=bucket["count"])
            if exit_is_line:
                exit_bars = aggregate_4h(
                    covering_1h(conid, exit_a2_time, bars_1h))
                exit_is_4h = True
            wm = watermark_status(setup, "4h", bucket_start.astimezone(dt.timezone.utc))
            missed = []
            if wm["stored"]:
                stored_dt = dt.datetime.fromisoformat(wm["stored"].replace("Z", "+00:00"))
                missed = [{"open_utc": bk["start_et"].astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                           "close": bk["close"]}
                          for bk in bars_4h
                          if bk["start_et"].astimezone(dt.timezone.utc) > stored_dt]
            else:
                missed = [{"open_utc": bucket_start.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                           "close": exit_close}]
        elif exit_tf == "30m":
            # Last closed 30m bar, taken from the data (not computed by
            # clock): the 17:00-18:00 ET halt leaves a 90-min gap, so a
            # clock-computed open may not exist in the history.
            try:
                bars_30m, _np30 = fetch_30m_bars(conid)
            except Exception as e:
                err("ibkr gateway 30m history unreachable: %s" % e,
                    setup=setup.get("id"))
            if not bars_30m:
                err("no closed 30m bars in gateway history (exit)",
                    setup=setup.get("id"))
            exit_series = bars_30m
            exit_bar = bars_30m[-1]
            last_closed_start = dt.datetime.fromtimestamp(
                exit_bar["open_ts"], tz=dt.timezone.utc)
            out["exit_bar_utc"] = last_closed_start.strftime("%Y-%m-%d %H:%M")
            out["exit_close"] = exit_bar["close"]
            out["exit_bar"] = bar_identity_30m(exit_bar)
            last_closed_open = last_closed_start
            exit_close_dt = last_closed_start + dt.timedelta(minutes=30)
            if exit_is_line:
                exit_bars = covering_30m(conid, exit_a2_time, bars_30m)
            wm = watermark_status(setup, "30m", last_closed_start)
            missed = []
            if wm["stored"]:
                stored_dt = dt.datetime.fromisoformat(wm["stored"].replace("Z", "+00:00"))
                missed = [{"open_utc": dt.datetime.fromtimestamp(
                    b["open_ts"], tz=dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "close": b["close"]}
                    for b in bars_30m
                    if dt.datetime.fromtimestamp(b["open_ts"], tz=dt.timezone.utc) > stored_dt]
            else:
                missed = [{"open_utc": last_closed_start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                           "close": exit_bar["close"]}]
        else:
            err("exit timeframe %s not supported yet (30m, 1h, 4h)" % exit_tf,
                setup=setup.get("id"))
        out.setdefault("watermark", {})["exit"] = wm
        out["missed_bars"] = missed
        # Exit fires only on a newly evaluated bar: walk the missed
        # bars in order. A bar that closed before the position existed
        # is never in missed (the watermark is seeded at entry), so it
        # cannot trigger the exit. An empty missed list means nothing
        # new to evaluate, so no exit.
        if exit_cfg.get("price") is not None:
            exit_level = level_lib.FixedPriceLevel(
                float(exit_cfg["price"]))
            level_bars = exit_series
        else:
            # Line exit: the same line math as the trigger, per bar of
            # the EXIT timeframe. Bar-index counting, same as the
            # trigger: count the bars that actually printed from the
            # anchor to each bar's open. Never timestamp hours.
            exit_line_cfg = exit_cfg["line"]
            a2 = exit_line_cfg["anchor2"]
            a2_time = dt.datetime.strptime(a2["time_utc"], "%Y-%m-%d %H:%M")
            a2_time = a2_time.replace(tzinfo=dt.timezone.utc).timestamp()
            slope = exit_line_cfg["log_slope_per_bar"]
            exit_level = level_lib.TrendLineLevel.counted(
                exit_line_cfg,
                count_4h_between if exit_is_4h else count_bars_between)
            level_bars = exit_bars

        def exit_hit_bar(b):
            lv = exit_level.value_at(b, level_bars)
            return b["close"] > lv if direction == "short" else b["close"] < lv

        out["exit_hit"] = any(exit_hit_bar(b) for b in missed)
        if exit_cfg.get("price") is not None:
            out["exit_price"] = exit_level.value_at(
                {"open_utc": last_closed_open, "close": out["exit_close"]},
                level_bars)
        else:
            out["exit_line"] = round(exit_level.value_at(
                {"open_utc": last_closed_open, "close": out["exit_close"]},
                level_bars), 1)

    # Report Bar line: the most significant timeframe whose bar closed
    # at the bar this block is about (the exit bar when there is one,
    # else the trigger bar). The monitor renders it as
    # "Bar: {timeframe}, {window} PT". The exit evaluation above is
    # untouched; only this label changes.
    report_dt = exit_close_dt if exit_close_dt is not None else trigger_close_dt
    if report_dt is None:
        # No exit bar and no trigger bar (a market-entry or limit-entry
        # setup with no exit): anchor on the newest closed 1h bar the
        # checker already fetched, so the in-progress block still gets a
        # Bar line (Bug 2, Nov 26). bars_1h is closed-only, oldest
        # first, so the last element is the most recent closed bar.
        # (The Bitunix checker sets trigger_close_dt unconditionally
        # from its newest closed bar, which is why its blocks always
        # had a Bar line.)
        newest = bars_1h[-1]
        newest_open = dt.datetime.fromtimestamp(
            newest["open_ts"], tz=dt.timezone.utc)
        report_dt = newest_open + dt.timedelta(hours=1)
    if report_dt is not None:
        r_tf, r_open, r_close = resolve_report_bar_mes(report_dt)
        out["report_bar"] = {
            "timeframe": r_tf,
            "window": format_report_window(r_open, r_close, r_tf),
        }

    print(json.dumps(out))


if __name__ == "__main__":
    main()
