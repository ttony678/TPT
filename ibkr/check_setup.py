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

Candle contract (ADR-0031): every bar in the output is named by role:
`evaluated_bar`, `newest_closed_bar`, `recent_closed_bars` (newest 3
closed, oldest first; a forming/incomplete 4h bucket never enters
it), `exit_newest_bar`, `exit_hit_bar` (first missed exit bar that
hit, else null), and `now_price` with `now_price_asof`. Legacy
`closed_bar_utc`/`close` (evaluated), `bar`/`bars`, and
`exit_bar_utc`/`exit_close` are derived from the roles and keep
their historical shapes; consumers read roles, never positions.

Watermark: the setup file may carry `watermarks` (per timeframe, the
open_utc of the last bar evaluated). The checker compares the newest
closed bar's open to the stored watermark and reports `new` or `same`
per timeframe, plus `missed_bars` for the exit timeframe (bars after
the stored watermark, oldest first, so an exit can walk them in
order). The monitor writes the new open back after evaluating.
Entry evaluation walks every unevaluated trigger bar oldest-first
(ADR-0044): a trigger that closed while the monitor was down or
blind is reported as `catch_up` with its hit bar and level, and
fires late unless the stop or exit was hit meanwhile or the hit bar
closed at the session end (market-close manual entry still applies).
Coverage that cannot reach the first unevaluated bar reports
`trigger_evaluation_incomplete` instead of skipping bars.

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
import sys
from zoneinfo import ZoneInfo

# The repo's own lib/, always (never a copy outside the repo).
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "lib"))
import instrument  # noqa: E402  (shared Instrument abstraction, Dec 10)
import level as level_lib  # noqa: E402  (shared Level abstraction)
from checker_common import (  # noqa: E402,F401  (shared checker helpers)
    CATEGORIES, IMAGE_ROLES, PT, REVIEW_DIRECTIONS, REVIEW_EXITS,
    _reject_json_constant, _short_time, bar_ref, candle_fields,
    catch_up_fields, checked_direction, err, evaluate_trigger_walk,
    extract_anchors, format_report_window, iso_z, load_setup_file,
    parse_instant, pt_window,
    trigger_already_evaluated, validate_category_review,
    validate_images, watermark_status)

ET = ZoneInfo("America/New_York")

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


def _bucket_end_et(bucket):
    """When a 4h bucket's window ends: start + expected bars
    (the 14:00 ET bucket holds 3 bars and ends 17:00 ET)."""
    return bucket["start_et"] + dt.timedelta(
        hours=four_h_expected_bars(bucket["start_et"]))


def _bucket_complete(bucket, now):
    return (bucket["count"]
            == four_h_expected_bars(bucket["start_et"])
            and _bucket_end_et(bucket) <= now.astimezone(ET))


def _latest_complete_4h(bars_4h, now, setup_id, label):
    """Latest closed 4h bucket (Batch G item 22): its window has
    elapsed AND it holds every expected 1h bar. An elapsed but
    short bucket is truncated data, never a closed bar: checker
    error (NEEDS AGENT) rather than evaluating the partial close
    or silently falling back to the previous bucket."""
    elapsed = [bk for bk in bars_4h
               if _bucket_end_et(bk) <= now.astimezone(ET)]
    if not elapsed:
        err("no closed 4h bar in gateway history (%s)" % label,
            setup=setup_id)
    bucket = elapsed[-1]
    if not _bucket_complete(bucket, now):
        err("incomplete 4h bucket %s: %d of %d expected 1h bars "
            "after its window elapsed; refusing to evaluate it "
            "as closed (NEEDS AGENT)"
            % (bucket["start_et"].strftime("%Y-%m-%d %H:%M %Z"),
               bucket["count"],
               four_h_expected_bars(bucket["start_et"])),
            setup=setup_id)
    return bucket


def _require_increasing(bars, label, setup_id):
    """Fetched series must be oldest-first with no duplicates
    (Batch G item 22); line math counts bars, so a duplicate or
    out-of-order bar silently shifts the line. CME halt/weekend
    gaps are legitimate and not checked."""
    prev = None
    for b in bars:
        ts = b["open_ts"]
        if prev is not None and ts <= prev:
            err("%s bars are not strictly increasing (duplicate "
                "or out-of-order bar at %s); refusing to "
                "evaluate (NEEDS AGENT)"
                % (label, dt.datetime.fromtimestamp(
                    ts, tz=dt.timezone.utc).strftime(
                        "%Y-%m-%dT%H:%M:%SZ")), setup=setup_id)
        prev = ts
    return bars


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
    window_elapsed = _bucket_end_et(bucket) <= now.astimezone(ET)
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


def _normalized_trigger_series(timeframe, bars, now):
    """Closed trigger bars oldest-first as {open_utc, close_utc,
    close, raw}. 4h input is aggregated buckets (only complete
    elapsed buckets count); 1d close is the session end."""
    series = []
    if timeframe == "4h":
        for bk in bars:
            if not _bucket_complete(bk, now):
                if _bucket_end_et(bk) <= now.astimezone(ET):
                    # Elapsed but short: a data hole in the walk,
                    # never silently skipped (ADR-0044).
                    series.append({"incomplete_bucket": bk})
                continue
            open_utc = bk["start_et"].astimezone(dt.timezone.utc)
            series.append({
                "open_utc": open_utc,
                "close_utc": _bucket_end_et(bk).astimezone(
                    dt.timezone.utc),
                "close": bk["close"], "raw": bk,
                "timeframe": timeframe})
        return series
    secs = TRIGGER_BAR_SECONDS[timeframe]
    for b in bars:
        open_utc = dt.datetime.fromtimestamp(
            b["open_ts"], tz=dt.timezone.utc)
        close_utc = (_GRID.session_close_after_open(open_utc)
                     if timeframe == "1d"
                     else open_utc + dt.timedelta(seconds=secs))
        close_et = close_utc.astimezone(ET)
        series.append({"open_utc": open_utc, "close_utc": close_utc,
                       "close": b["close"], "raw": b,
                       "timeframe": timeframe,
                       "manual_only": close_et.hour == 17
                       and close_et.minute == 0})
    return series


def _run_ibkr_trigger_walk(setup, timeframe, series, level_fn,
                           direction, target, stop,
                           cover_exhausted=False):
    """Missed-trigger walk over a normalized series (ADR-0044).
    level_fn(candidate) gives the trigger level at that bar.
    Returns (walk, fields); coverage that cannot reach the first
    unevaluated bar is incomplete, never a truncated walk."""
    holes = [b for b in series if "incomplete_bucket" in b]
    series = [b for b in series if "incomplete_bucket" not in b]
    newest = series[-1]
    created_dt = parse_instant(setup.get("created"))
    stored_raw = (setup.get("watermarks") or {}).get(timeframe)
    stored_dt = parse_instant(stored_raw) if stored_raw else None
    incomplete = None
    impossible = False
    if setup.get("status") == "in_trade":
        chosen = [newest]
    elif stored_raw and stored_dt is None:
        chosen = [newest]
        incomplete = (
            "trigger evaluation incomplete: trigger watermark %r is "
            "unparseable; refusing to guess which bars were evaluated "
            "(NEEDS AGENT)" % (stored_raw,))
        impossible = True
    elif stored_dt is not None and stored_dt >= newest["open_utc"]:
        chosen = [newest]
    elif stored_dt is not None:
        chosen = [b for b in series if b["open_utc"] > stored_dt]
        if series[0]["open_utc"] > stored_dt:
            incomplete = (
                "trigger evaluation incomplete: trigger watermark %s "
                "is older than the oldest fetched %s bar %s; the "
                "trigger walk would skip bars (NEEDS AGENT)"
                % (stored_raw, timeframe,
                   series[0]["open_utc"].strftime(
                       "%Y-%m-%dT%H:%M:%SZ")))
            impossible = cover_exhausted
    elif created_dt is not None:
        creation_idx = None
        for i, b in enumerate(series):
            if b["close_utc"] <= created_dt:
                creation_idx = i
        if creation_idx is None:
            chosen = [newest]
            incomplete = (
                "trigger evaluation incomplete: creation bar at %s "
                "is older than the oldest fetched %s bar %s; the "
                "trigger walk would skip bars (NEEDS AGENT)"
                % (created_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
                   timeframe,
                   series[0]["open_utc"].strftime(
                       "%Y-%m-%dT%H:%M:%SZ")))
            impossible = cover_exhausted
        else:
            chosen = series[creation_idx:]
    else:
        chosen = [newest]
    candidates = [dict(b, level=level_fn(b)) for b in chosen]
    walk = evaluate_trigger_walk(
        direction, target, candidates, newest["open_utc"],
        created_dt=created_dt, stop=stop)
    if trigger_already_evaluated(setup, timeframe,
                                 newest["open_utc"]):
        walk = dict(walk, status="no_trigger",
                    evaluated=candidates[-1], hit=None, catch_up=False,
                    stale_hit=False,
                    invalidated=None)
    if holes and incomplete is None and \
            setup.get("status") != "in_trade":
        incomplete = (
            "trigger evaluation incomplete: an elapsed 4h bucket "
            "in the walk is short of its expected 1h bars; "
            "refusing to skip it (NEEDS AGENT)")
    fields = catch_up_fields(timeframe, walk)
    if incomplete is not None:
        fields["trigger_evaluation_incomplete"] = incomplete
        if impossible:
            fields["trigger_coverage_impossible"] = True
    return walk, fields


def _cover_trigger_series(conid, timeframe, bars, anchor_dt):
    """Widen a trigger series to reach anchor_dt (watermark or
    creation). Returns (bars, exhausted): bars unchanged when
    already covering or when the covering fetch fails (the walk
    then reports incomplete); exhausted is True only when the
    covering fetch proved the anchor older than the longest
    fetchable history, so past max_wait expiry is not wedged."""
    if anchor_dt is None or not bars:
        return bars, False
    if timeframe == "4h":
        first_ts = int(bars[0]["start_et"].timestamp()) \
            if "start_et" in bars[0] else bars[0]["open_ts"]
    else:
        first_ts = bars[0]["open_ts"]
    if first_ts <= anchor_dt.timestamp():
        return bars, False
    try:
        if timeframe == "30m":
            return covering_30m(conid, anchor_dt.timestamp(), bars), False
        if timeframe == "1d":
            return covering_1d(conid, anchor_dt.timestamp(), bars), False
        covered_1h = covering_1h(
            conid, anchor_dt.timestamp(),
            bars if timeframe == "1h" else None)
        return (aggregate_4h(covered_1h) if timeframe == "4h"
                else covered_1h), False
    except RuntimeError as e:
        return bars, "older than the longest fetchable" in str(e)
    except Exception:
        return bars, False


def anchor_check(setup):
    """Verify the pairing: chart_feed matches the bar source, and each
    anchor price matches an exact OHLC value on its own bar, to the
    cent. Verifies the entry line (`setup["line"]`) and, when the exit
    is a line, the exit line (`setup["exit"]["line"]`) on the EXIT
    timeframe, which may differ from the trigger timeframe. Each
    anchor result carries a `line` label ("entry" or "exit"). Prints
    the result JSON; exit 0 on ok, 1 on refusal, and 1 with status
    "error" when the anchor bars could not be read (ADR-0035)."""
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
        out = {"status": "error", "setup": setup_id,
               "reason": "cannot resolve front-month conid for %s: %s" % (symbol, e)}
        print(json.dumps(out))
        return 1
    try:
        bars_1h, _now = fetch_1h_bars(conid, period="10d")
    except Exception as e:
        out = {"status": "error", "setup": setup_id,
               "reason": "ibkr gateway history unreachable: %s" % e}
        print(json.dumps(out))
        return 1
    if not bars_1h:
        out = {"status": "error", "setup": setup_id,
               "reason": "no closed 1h bars in gateway history"}
        print(json.dumps(out))
        return 1
    buckets_4h = aggregate_4h(bars_1h) if "4h" in timeframes else None
    bars_30m = None
    if "30m" in timeframes:
        try:
            bars_30m, _np30 = fetch_30m_bars(conid, period="5d")
        except Exception as e:
            out = {"status": "error", "setup": setup_id,
                   "reason": "ibkr gateway 30m history unreachable: %s" % e}
            print(json.dumps(out))
            return 1
        if not bars_30m:
            out = {"status": "error", "setup": setup_id,
                   "reason": "no closed 30m bars in gateway history"}
            print(json.dumps(out))
            return 1
    bars_1d = None
    if "1d" in timeframes:
        try:
            bars_1d, _np1d, _fb1d = fetch_1d_bars(conid, period="2y")
        except Exception as e:
            out = {"status": "error", "setup": setup_id,
                   "reason": "ibkr gateway 1d history unreachable: %s" % e}
            print(json.dumps(out))
            return 1
        if not bars_1d:
            out = {"status": "error", "setup": setup_id,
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
                if bk["count"] != four_h_expected_bars(start):
                    # Partial bucket OHLC is not the anchor bar
                    # (Batch G item 22); refuse the pairing.
                    return (None, None)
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


def _apply_candle_contract(out, timeframe, evaluated, newest,
                           recent_bars):
    """Stamp the candle-contract role fields (ADR-0031) onto `out`.
    `evaluated`/`newest` are (open_utc, close) pairs or None;
    `recent_bars` is the legacy recent list (oldest first); the
    contract recent list keeps only bars at or before the newest
    closed bar, so a forming/incomplete 4h bucket in the legacy list
    never masquerades as closed. now_price/now_price_asof are
    already on `out` (set at fetch time)."""
    recent = []
    if newest is not None:
        for b in recent_bars or []:
            open_utc = dt.datetime.fromisoformat(
                b["open_utc"].replace("Z", "+00:00"))
            if open_utc <= newest[0]:
                recent.append((open_utc, b["close"]))
        recent = recent[-3:]
    fields = candle_fields(timeframe, evaluated, newest, recent,
                           out.get("now_price"), None)
    # candle_fields stamps asof from a datetime; here it was captured
    # at fetch time and is already on out. Keep it.
    fields["now_price_asof"] = out.get("now_price_asof")
    out.update(fields)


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
    stop = setup.get("stop")
    stop = None if stop in (None, "none") else stop
    if stop is not None and (
            not isinstance(stop, (int, float))
            or isinstance(stop, bool)
            or not math.isfinite(stop) or stop <= 0):
        err("stop must be a finite positive number, got %r" % (stop,),
            setup=setup.get("id"))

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
    _require_increasing(bars_1h, "1h", setup.get("id"))

    now = dt.datetime.now(dt.timezone.utc)
    out = {
        "setup": setup.get("id"),
        "now_price": now_price,
        # When now_price was read (the 1h history fetch just above);
        # null exactly when now_price is null (ADR-0031).
        "now_price_asof": iso_z(now) if now_price is not None else None,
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
    _trigger_anchor_dt = None
    if setup.get("status") != "in_trade":
        _trigger_anchor_dt = (
            parse_instant(
                (setup.get("watermarks") or {}).get(timeframe))
            or parse_instant(setup.get("created")))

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
            trigger_bars_raw = bars_tf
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
            trigger_bars_raw = bars_1h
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
            trigger_bars_raw = bars_1d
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
            trigger_bars_raw = bars_4h
            bucket = _latest_complete_4h(bars_4h, now,
                                         setup.get("id"), "trigger")
            bucket_start = bucket["start_et"]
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
        # Missed-trigger walk (ADR-0044): every unevaluated bar
        # oldest-first, line level at each bar. The gated settlement
        # path keeps its newest-only evaluation.
        eval_open, eval_close = last_closed_start, close
        walk = None
        if not locals().get("evaluated_on_settlement"):
            series_raw, cover_exhausted = _cover_trigger_series(
                conid, timeframe, trigger_bars_raw,
                _trigger_anchor_dt)
            series = [b for b in _normalized_trigger_series(
                timeframe, series_raw, now)
                if "incomplete_bucket" in b
                or b["open_utc"] <= last_closed_start]
            if line_tf == timeframe:
                def _level_fn(cand, _level=line_level,
                              _count=count_list):
                    return _level.value_at(
                        {"open_ts": int(cand["open_utc"].timestamp()),
                         "close": cand["close"]}, _count)
            else:
                def _level_fn(cand, _level=line_level,
                              _bars=line_bars):
                    return _level.value_at(
                        {"instant": cand["close_utc"],
                         "close": cand["close"]}, _bars)
            walk, walk_fields = _run_ibkr_trigger_walk(
                setup, timeframe, series, _level_fn, direction,
                target, stop, cover_exhausted=cover_exhausted)
            out.update(walk_fields)
            eval_open = walk["evaluated"]["open_utc"]
            eval_close = walk["evaluated"]["close"]
            line_value = walk["evaluated"]["level"]
            status = walk["status"]
            if walk["hit"] is not None and not walk["stale_hit"]:
                trigger_close_dt = walk["hit"]["close_utc"]
        else:
            if direction == "short":
                status = ("past_target"
                          if target is not None and close < line_value
                          and close <= target
                          else "trigger" if close < line_value
                          else "no_trigger")
            else:
                status = ("past_target"
                          if target is not None and close > line_value
                          and close >= target
                          else "trigger" if close > line_value
                          else "no_trigger")
            if trigger_already_evaluated(setup, timeframe,
                                         last_closed_start):
                status = "no_trigger"
        gap = eval_close - line_value
        out["closed_bar_utc"] = eval_open.strftime("%Y-%m-%d %H:%M")
        out["close"] = eval_close
        out["line"] = round(line_value, 1)
        out["gap"] = round(gap, 1)
        out["target"] = target
        out["forming_bar_line"] = round(forming_line, 1)
        out["bar"] = bar_id
        out["bars"] = recent_bars
        out["watermark"] = {
            "trigger": watermark_status(setup, timeframe, last_closed_start),
        }
        # Candle contract: evaluated is the hit bar; newest closed
        # differs only on the gated settlement path, where the
        # evaluated bar is the forming daily bar and the newest
        # CLOSED bar is the last session-ended daily bar.
        _newest_pair = (last_closed_start, close)
        if timeframe == "1d" and locals().get(
                "evaluated_on_settlement"):
            _nb = bars_1d[-1]
            _newest_pair = (
                dt.datetime.fromtimestamp(_nb["open_ts"],
                                          tz=dt.timezone.utc),
                _nb["close"])
        _apply_candle_contract(out, timeframe,
                               (eval_open, eval_close),
                               _newest_pair, recent_bars)
        out["status"] = status
        # Market-close flag (Nov 25, skill §4 entry flow step 3):
        # if the triggering bar's close coincides with the market
        # close (the session end), the monitor must NOT auto-enter; it
        # notifies for manual entry instead. The settlement exception
        # clears this flag for a 1d futures trigger evaluated on the
        # settlement close while the market is open, but the gate is
        # off (pending the Nov 30 test), so a session-end trigger is
        # always flagged for now.
        _hit_close_dt = (walk["hit"]["close_utc"]
                         if walk is not None and walk["hit"] is not None
                         else trigger_close_dt)
        if status == "trigger" and _hit_close_dt is not None:
            close_et = _hit_close_dt.astimezone(ET)
            is_session_end = close_et.hour == 17 and close_et.minute == 0
            out["market_close_trigger"] = bool(is_session_end)
        else:
            out["market_close_trigger"] = False
    elif trigger_price is not None:
        # Close-based price entry (Nov 25): enter long on a bar close
        # above trigger_price, short on a close below it. Walks every
        # unevaluated bar oldest-first (ADR-0044), same as the line
        # trigger. Past-target and the market-close rule apply. The
        # 1d line rule does NOT apply (there is no line).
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
            bucket = _latest_complete_4h(bars_4h, now,
                                         setup.get("id"), "trigger")
            bucket_start = bucket["start_et"]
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
        # Missed-trigger walk (ADR-0044): from the watermark or the
        # creation bar, oldest first. Past-target is judged only on
        # the newest close (Dec 22, 2026 ETH incident). The gated
        # settlement path keeps newest-only evaluation.
        eval_open, eval_close = last_closed_start, close
        walk = None
        if not evaluated_on_settlement:
            series_raw, cover_exhausted = _cover_trigger_series(
                conid, timeframe, trigger_bars, _trigger_anchor_dt)
            series = [b for b in _normalized_trigger_series(
                timeframe, series_raw, now)
                if "incomplete_bucket" in b
                or b["open_utc"] <= last_closed_start]
            walk, walk_fields = _run_ibkr_trigger_walk(
                setup, timeframe, series,
                lambda cand: float(trigger_price), direction, target,
                stop, cover_exhausted=cover_exhausted)
            out.update(walk_fields)
            eval_open = walk["evaluated"]["open_utc"]
            eval_close = walk["evaluated"]["close"]
            if walk["hit"] is not None and not walk["stale_hit"]:
                trigger_close_dt = walk["hit"]["close_utc"]
        _newest_pair = (last_closed_start, close)
        if timeframe == "1d" and evaluated_on_settlement:
            _nb = bars_1d[-1]
            _newest_pair = (
                dt.datetime.fromtimestamp(_nb["open_ts"],
                                          tz=dt.timezone.utc),
                _nb["close"])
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
        # Candle contract: evaluated may be the creation bar; newest
        # closed is always the last closed bar fetched.
        _apply_candle_contract(out, timeframe, (eval_open, eval_close),
                               _newest_pair, recent_bars)
        if walk is not None:
            status = walk["status"]
        elif direction == "short":
            status = ("past_target"
                      if target is not None and close < level_value
                      and close <= target
                      else "trigger" if close < level_value
                      else "no_trigger")
        else:
            status = ("past_target"
                      if target is not None and close > level_value
                      and close >= target
                      else "trigger" if close > level_value
                      else "no_trigger")
        if walk is None and trigger_already_evaluated(
                setup, timeframe, last_closed_start):
            status = "no_trigger"
        out["status"] = status
        _hit_close_dt = (walk["hit"]["close_utc"]
                         if walk is not None and walk["hit"] is not None
                         else trigger_close_dt)
        if status == "trigger" and _hit_close_dt is not None:
            close_et = _hit_close_dt.astimezone(ET)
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
        _apply_candle_contract(out, timeframe, None, None, [])

    # --- Exit evaluation (price level or line, on the exit timeframe) ---
    # `exit` has EITHER a `price` (existing) OR a `line` (new). Never both.
    # Exit timeframes are NOT restricted by ADR-0005 (that rule is
    # entry close triggers only): 30m/1h/4h/1d all evaluate; 1w is
    # not built and errors loudly. The exit walk must cover every
    # bar after the stored watermark (Batch G item 22): the series
    # is widened with the covering fetch when the watermark is
    # older than the normal window, and when coverage still cannot
    # be proven the output carries exit_evaluation_incomplete so
    # the monitor flags NEEDS AGENT and never advances the
    # watermark past skipped bars or closes on a partial window.
    if exit_cfg.get("price") is not None and exit_cfg.get("line") is not None:
        err("exit has both price and line; never both", setup=setup.get("id"))
    if exit_cfg.get("price") is not None or exit_cfg.get("line") is not None:
        out["exit_timeframe"] = exit_tf
        exit_is_line = exit_cfg.get("line") is not None
        exit_a2_time = None
        if exit_is_line:
            exit_a2_time = dt.datetime.strptime(
                exit_cfg["line"]["anchor2"]["time_utc"], "%Y-%m-%d %H:%M")
            exit_a2_time = exit_a2_time.replace(
                tzinfo=dt.timezone.utc).timestamp()
        stored_raw = (setup.get("watermarks") or {}).get(exit_tf)
        stored_dt = None
        exit_incomplete = None
        if stored_raw:
            try:
                stored_dt = dt.datetime.fromisoformat(
                    str(stored_raw).replace("Z", "+00:00"))
                if stored_dt.tzinfo is None:
                    stored_dt = stored_dt.replace(
                        tzinfo=dt.timezone.utc)
            except ValueError:
                exit_incomplete = (
                    "exit evaluation incomplete: unparseable exit "
                    "watermark %r; refusing to advance it "
                    "(NEEDS AGENT)" % (stored_raw,))
        exit_bars = None
        exit_series = bars_1h
        exit_is_4h = False
        series_opens = []
        newest_open = None

        catch_up_walk_after = (
            parse_instant(out.get("trigger_hit_close_utc"))
            if out.get("stale_hit") else None)
        cover_anchor_dt = stored_dt
        if catch_up_walk_after is not None:
            walk_anchor = catch_up_walk_after - dt.timedelta(hours=36)
            cover_anchor_dt = (walk_anchor if cover_anchor_dt is None
                               else min(cover_anchor_dt, walk_anchor))

        def _cover(series, cover_fn, label):
            """Widen `series` to reach the stored watermark (or the
            missed trigger, for catch-up exit validity); a fetch
            that cannot reach it marks the walk incomplete instead
            of silently truncating it."""
            nonlocal exit_incomplete
            if cover_anchor_dt is None or not series:
                return series
            first_ts = series[0]["open_ts"]
            if first_ts <= cover_anchor_dt.timestamp():
                return series
            try:
                return cover_fn(conid, cover_anchor_dt.timestamp(),
                                series)
            except Exception as e:
                exit_incomplete = (
                    "exit evaluation incomplete: exit watermark "
                    "%s is older than the fetched %s history and "
                    "the covering fetch failed (%s); refusing to "
                    "evaluate a partial window (NEEDS AGENT)"
                    % (stored_raw, label, e))
                return series

        if exit_tf in ("1h", "30m", "1d"):
            if exit_tf == "1h":
                base_bars = bars_1h
                cover_fn = covering_1h
                bar_secs = 3600
            elif exit_tf == "30m":
                try:
                    base_bars, _np30 = fetch_30m_bars(conid)
                except Exception as e:
                    err("ibkr gateway 30m history unreachable: %s" % e,
                        setup=setup.get("id"))
                cover_fn = covering_30m
                bar_secs = 1800
            else:
                try:
                    base_bars, _np1d, _forming = fetch_1d_bars(
                        conid, period="1y")
                except Exception as e:
                    err("ibkr gateway 1d history unreachable: %s" % e,
                        setup=setup.get("id"))
                cover_fn = covering_1d
                bar_secs = None
            if not base_bars:
                err("no closed %s bars in gateway history (exit)"
                    % exit_tf, setup=setup.get("id"))
            _require_increasing(base_bars, exit_tf, setup.get("id"))
            exit_series = base_bars
            series = base_bars
            if exit_is_line:
                series = cover_fn(conid, exit_a2_time, base_bars)
                exit_bars = series
            series = _cover(series, cover_fn, exit_tf)
            if exit_is_line:
                exit_bars = series
            _require_increasing(series, exit_tf, setup.get("id"))
            exit_bar = base_bars[-1]
            newest_open = dt.datetime.fromtimestamp(
                exit_bar["open_ts"], tz=dt.timezone.utc)
            out["exit_bar_utc"] = newest_open.strftime("%Y-%m-%d %H:%M")
            out["exit_close"] = exit_bar["close"]
            if exit_tf == "1h":
                out["exit_bar"] = bar_identity_1h(exit_bar, "1h")
                exit_close_dt = newest_open + dt.timedelta(hours=1)
            elif exit_tf == "30m":
                out["exit_bar"] = bar_identity_30m(exit_bar)
                exit_close_dt = newest_open + dt.timedelta(minutes=30)
            else:
                out["exit_bar"] = bar_identity_1d(exit_bar)
                exit_close_dt = _GRID.session_close_after_open(
                    newest_open)
            last_closed_open = newest_open
            series_opens = [dt.datetime.fromtimestamp(
                b["open_ts"], tz=dt.timezone.utc) for b in series]
            walk_series = series
            if stored_dt is not None:
                missed = [{"open_utc": o.strftime("%Y-%m-%dT%H:%M:%SZ"),
                           "close": b["close"]}
                          for b, o in zip(series, series_opens)
                          if stored_dt < o <= newest_open]
            else:
                missed = [{"open_utc": newest_open.strftime(
                               "%Y-%m-%dT%H:%M:%SZ"),
                           "close": exit_bar["close"]}]
        elif exit_tf == "4h":
            base_buckets = aggregate_4h(bars_1h)
            elapsed = [bk for bk in base_buckets
                       if _bucket_end_et(bk) <= now.astimezone(ET)]
            complete_elapsed = [bk for bk in elapsed
                                if _bucket_complete(bk, now)]
            if not complete_elapsed:
                err("no closed 4h bar in gateway history (exit)",
                    setup=setup.get("id"))
            bucket = complete_elapsed[-1]
            bucket_start = bucket["start_et"]
            newest_open = bucket_start.astimezone(dt.timezone.utc)
            if elapsed and elapsed[-1] is not bucket:
                bad = elapsed[-1]
                exit_incomplete = (
                    "exit evaluation incomplete: 4h bucket %s "
                    "holds %d of %d expected 1h bars after its "
                    "window elapsed; refusing to evaluate it as "
                    "closed or advance past it (NEEDS AGENT)"
                    % (bad["start_et"].strftime("%Y-%m-%d %H:%M %Z"),
                       bad["count"],
                       four_h_expected_bars(bad["start_et"])))
            series_1h = bars_1h
            if exit_is_line:
                series_1h = covering_1h(conid, exit_a2_time, bars_1h)
            series_1h = _cover(series_1h, covering_1h, "4h")
            _require_increasing(series_1h, "1h", setup.get("id"))
            buckets = aggregate_4h(series_1h)
            exit_series = buckets
            if exit_is_line:
                exit_bars = buckets
                exit_is_4h = True
            out["exit_bar_et"] = bucket_start.strftime(
                "%Y-%m-%d %H:%M %Z")
            out["exit_bar_utc"] = newest_open.strftime("%Y-%m-%d %H:%M")
            out["exit_close"] = bucket["close"]
            out["exit_bar"] = bar_identity_4h(bucket, now)
            last_closed_open = newest_open
            exit_close_dt = newest_open + dt.timedelta(
                hours=four_h_expected_bars(bucket_start))
            series_opens = [bk["start_et"].astimezone(dt.timezone.utc)
                            for bk in buckets]
            walk_series = buckets
            if stored_dt is not None:
                # Only complete elapsed buckets are evaluated;
                # the forming bucket never enters missed.
                missed = [{"open_utc": o.strftime("%Y-%m-%dT%H:%M:%SZ"),
                           "close": bk["close"]}
                          for bk, o in zip(buckets, series_opens)
                          if stored_dt < o <= newest_open
                          and _bucket_complete(bk, now)]
                for bk, o in zip(buckets, series_opens):
                    if stored_dt < o and _bucket_end_et(bk) \
                            <= now.astimezone(ET) \
                            and not _bucket_complete(bk, now):
                        exit_incomplete = exit_incomplete or (
                            "exit evaluation incomplete: 4h bucket "
                            "%s in the exit walk holds %d of %d "
                            "expected 1h bars; refusing to advance "
                            "past it (NEEDS AGENT)"
                            % (bk["start_et"].strftime(
                                   "%Y-%m-%d %H:%M %Z"), bk["count"],
                               four_h_expected_bars(bk["start_et"])))
            else:
                missed = [{"open_utc": newest_open.strftime(
                               "%Y-%m-%dT%H:%M:%SZ"),
                           "close": bucket["close"]}]
        else:
            err("exit timeframe %s not supported yet (30m, 1h, 4h, 1d)"
                % exit_tf, setup=setup.get("id"))
        # missed_bars keeps its legacy meaning (bars after the exit
        # watermark); a catch-up validity walk searches its own list
        # (exit bars closing at/after the missed trigger) for the hit.
        hit_candidates = None
        if catch_up_walk_after is not None:
            def _exit_close_dt(item, open_utc):
                if exit_tf == "4h":
                    return _bucket_end_et(item).astimezone(
                        dt.timezone.utc)
                if exit_tf == "1d":
                    return _GRID.session_close_after_open(open_utc)
                return open_utc + dt.timedelta(
                    seconds=TRIGGER_BAR_SECONDS[exit_tf])
            hit_candidates = [
                {"open_utc": o.strftime("%Y-%m-%dT%H:%M:%SZ"),
                 "close": item["close"]}
                for item, o in zip(walk_series, series_opens)
                if o <= newest_open
                and _exit_close_dt(item, o)
                >= catch_up_walk_after
                and (exit_tf != "4h"
                     or _bucket_complete(item, now))]
            if exit_tf == "4h":
                for item, o in zip(walk_series, series_opens):
                    if o <= newest_open \
                            and _exit_close_dt(item, o) \
                            >= catch_up_walk_after \
                            and _bucket_end_et(item) \
                            <= now.astimezone(ET) \
                            and not _bucket_complete(item, now):
                        exit_incomplete = exit_incomplete or (
                            "exit evaluation incomplete: 4h bucket "
                            "%s in the catch-up exit walk holds %d "
                            "of %d expected 1h bars; refusing to "
                            "skip it (NEEDS AGENT)"
                            % (item["start_et"].strftime(
                                   "%Y-%m-%d %H:%M %Z"), item["count"],
                               four_h_expected_bars(item["start_et"])))
            if series_opens and series_opens[0] \
                    > catch_up_walk_after:
                exit_incomplete = exit_incomplete or (
                    "exit evaluation incomplete: oldest fetched %s "
                    "bar %s does not reach the missed trigger %s; "
                    "refusing to evaluate a partial window "
                    "(NEEDS AGENT)"
                    % (exit_tf,
                       series_opens[0].strftime("%Y-%m-%dT%H:%M:%SZ"),
                       catch_up_walk_after.strftime(
                           "%Y-%m-%dT%H:%M:%SZ")))
        wm = watermark_status(setup, exit_tf, newest_open)
        if stored_dt is not None and exit_incomplete is None:
            if stored_dt > newest_open:
                exit_incomplete = (
                    "exit evaluation incomplete: exit watermark "
                    "%s is ahead of newest closed %s bar %s; "
                    "refusing to advance it backward "
                    "(NEEDS AGENT)"
                    % (stored_raw, exit_tf,
                       newest_open.strftime("%Y-%m-%dT%H:%M:%SZ")))
            elif stored_dt not in series_opens:
                exit_incomplete = (
                    "exit evaluation incomplete: exit watermark "
                    "%s is not in the fetched %s history; the "
                    "exit walk would skip bars (NEEDS AGENT)"
                    % (stored_raw, exit_tf))
        if exit_incomplete is not None:
            out["exit_evaluation_incomplete"] = exit_incomplete
        out.setdefault("watermark", {})["exit"] = wm
        out["missed_bars"] = missed
        if exit_cfg.get("price") is not None:
            exit_level = level_lib.FixedPriceLevel(
                float(exit_cfg["price"]))
            level_bars = exit_series
        else:
            exit_line_cfg = exit_cfg["line"]
            exit_level = level_lib.TrendLineLevel.counted(
                exit_line_cfg,
                count_4h_between if exit_is_4h else count_bars_between)
            level_bars = exit_bars

        def exit_hit_bar(b):
            lv = exit_level.value_at(b, level_bars)
            return b["close"] > lv if direction == "short" else b["close"] < lv

        _hit = next((b for b in (hit_candidates
                                 if hit_candidates is not None
                                 else missed)
                     if exit_hit_bar(b)), None)
        out["exit_hit"] = _hit is not None
        # Candle contract (ADR-0031): exit_newest_bar is the newest
        # closed exit bar (watermark identity; legacy exit_close is
        # its close); exit_hit_bar is the first missed bar that hit.
        out["exit_newest_bar"] = bar_ref(exit_tf, newest_open,
                                         out["exit_close"])
        out["exit_hit_bar"] = (
            bar_ref(exit_tf,
                    dt.datetime.fromisoformat(
                        _hit["open_utc"].replace("Z", "+00:00")),
                    _hit["close"])
            if _hit is not None else None)
        if exit_cfg.get("price") is not None:
            out["exit_price"] = exit_level.value_at(
                {"open_utc": last_closed_open, "close": out["exit_close"]},
                level_bars)
        else:
            out["exit_line"] = round(exit_level.value_at(
                {"open_utc": last_closed_open, "close": out["exit_close"]},
                level_bars), 1)
        out["exit_hit_level"] = (
            exit_level.value_at(_hit, level_bars)
            if _hit is not None else None)
        if catch_up_walk_after is not None and _hit is not None:
            hit_open = dt.datetime.fromisoformat(
                _hit["open_utc"].replace("Z", "+00:00"))
            if exit_tf == "4h":
                hit_close_dt = hit_open + dt.timedelta(
                    hours=four_h_expected_bars(
                        hit_open.astimezone(ET)))
            elif exit_tf == "1d":
                hit_close_dt = _GRID.session_close_after_open(hit_open)
            else:
                hit_close_dt = hit_open + dt.timedelta(
                    seconds=TRIGGER_BAR_SECONDS[exit_tf])
            exit_invalidated = {
                "kind": "exit", "bar": out["exit_hit_bar"],
                "close_utc": iso_z(hit_close_dt),
                "level": out["exit_hit_level"]}
            existing = out.get("invalidated_after_trigger")
            if existing is None or exit_invalidated["close_utc"] \
                    < existing["close_utc"]:
                out["invalidated_after_trigger"] = exit_invalidated

    # Report Bar line: the most significant timeframe whose bar closed
    # at the bar this block is about (the exit bar when there is one,
    # else the trigger bar). The monitor renders it as
    # "Bar: {timeframe}, {window} PT". The exit evaluation above is
    # untouched; only this label changes.
    if out.get("stale_hit"):
        # Newest of trigger/exit close; never the stale hit bar.
        report_dt = max(
            [d for d in (trigger_close_dt, exit_close_dt)
             if d is not None], default=None)
    else:
        report_dt = (exit_close_dt if exit_close_dt is not None
                     else trigger_close_dt)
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
