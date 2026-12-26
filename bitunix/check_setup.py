#!/usr/bin/env python3
"""Check a Bitunix (crypto) line setup against the latest closed candle.

STANDING RULE (Nov 25, 2026): crypto triggers and exits evaluate on
SPOT prices, the price the user charts on TradingView, NOT on the futures
price of the venue. The venue (Bitunix futures) is only used for
execution (entry/exit orders) and position/P&L, never for the trigger
decision. A futures-spot basis flipped a trigger once: the 08:00 UTC
Nov 25 bar closed 59400.0 on Bitunix futures (over the line at 59371.0)
while spot closed 59347.8 (under the line), so the monitor entered a
long the user's chart never confirmed.

PERP EXCEPTION (Dec 2, 2026): a setup may declare
"bar_source": "perp" (XAGUSDT, whose spot does not exist on Bitunix:
the spot kline and last-price endpoints both return
{"code": "2", "msg": "result.parameter.error"}). A perp setup evaluates
on the Bitunix futures klines from the fapi host
(https://fapi.bitunix.com), the chart the user watches (TradingView
XAGUSDT.P, chart_feed BITUNIX:XAGUSDT.P). Spot is the rule; perp only
for a setup that declares it, with the user's approval. The source is
never inferred from the symbol or the chart feed, and never silently
falls back from one source to the other.

Data source: Bitunix SPOT, host https://openapi.bitunix.com (no auth).
Yahoo Finance was retired Nov 25: it runs ~$85 below Bitunix spot
(mean -85.00 over six 4h closes, max -89.21), and within one bar the
drift varies by field (high -78.59, low -42.95), so no offset can
reconcile it. There is no fallback feed. If Bitunix spot is unreachable
or stale, the checker errors and the setup is not evaluated.

Spot API conventions (do NOT reuse futures conventions):
- interval is NUMERIC MINUTES: 30m=30, 1h=60, 4h=240, 1d=D, 1w=W.
- bar open time is `ts`, an ISO-8601 string, not `time` in ms.
- endTime is in SECONDS, not milliseconds.
- limit max is 500. Code is the STRING "0", not an integer.
- The endpoint returns CLOSED bars only (no forming bar), newest-first.
- Last price: GET /api/spot/v1/market/last_price, price as a bare
  string in `data`.

Fapi (perp) API conventions (Dec 2, verified live):
- host is https://fapi.bitunix.com (the spot host has no XAG data).
- interval is a STRING: 30m=30m, 1h=1h, 4h=4h, 1d=1d, 1w=1w. The
  spot numeric minutes (30/60/240/D/W) return empty data here, so the
  two mappings are kept separate, never shared.
- bar open time is `time`, the ms epoch of the bar open, not `ts`.
- endTime is in MILLISECONDS (an exclusive upper bound), not seconds.
- Code is the INTEGER 0, not the string "0".
- The endpoint returns CLOSED bars only (no forming bar), newest-first.
- Last price: GET /api/v1/futures/market/tickers returns ALL symbols
  (the symbol param is ignored); filter locally, price as a string
  in `lastPrice`.

Interval-aware: the setup declares its trigger timeframe (`timeframe`,
default "1h") and its exit timeframe (`exit.timeframe`, default =
trigger timeframe). The checker fetches the native spot interval each
part needs. Crypto trades 24/7 on a fixed UTC grid, so bar counts are
time / interval. An unsupported timeframe errors loudly; it is never
silently evaluated as 1h.

Bar identity: the output carries a `bar` object (timeframe, open_utc,
window_local in PT, label, grid, source_bars, expected_bars, complete)
so a grid mismatch is visible at a glance. Spot returns closed bars
only, so the newest closed bar is always complete (source 1 of 1).

Candle contract (ADR-0031): every bar in the output is named by role:
`evaluated_bar` (the bar the trigger verdict is about; the creation
bar when it triggered first), `newest_closed_bar` (newest closed bar
fetched, the health/watermark identity), `recent_closed_bars`
(newest 3 closed, oldest first), `exit_newest_bar`, `exit_hit_bar`
(first missed exit bar that hit, else null), and `now_price` with
`now_price_asof` (when it was read; null exactly when now_price is
null). Legacy `closed_bar_utc`/`close` (evaluated), `bar`/`bars`,
and `exit_bar_utc`/`exit_close` are derived from the role fields and
keep their historical shapes; consumers read roles, never positions.
Fetched bars pass instrument.normalize_crypto_bars (closed-only,
sorted newest-first, identical duplicates deduped, conflicting
duplicates/off-grid opens refused) before evaluation.

Watermark: the setup file may carry `watermarks` (per timeframe, the
open_utc of the last bar evaluated). The checker compares the newest
closed bar's open to the stored watermark and reports `new` or `same`
per timeframe, plus `missed_bars` for the exit timeframe (bars after
the stored watermark, oldest first, so an exit can walk them in
order). The monitor writes the new open back after evaluating. The
normal fetch is 10 bars; when a trigger or exit watermark (or the
creation bar on a first run) is farther behind, the fetch widens to
cover the gap (capped at the API's 500-bar limit). Entry evaluation
walks every unevaluated trigger bar oldest-first (ADR-0044): a
trigger that closed while the monitor was down or blind is reported
as `catch_up` with its hit bar and level, and fires late unless the
stop or exit was hit meanwhile. If the fetch cannot reach the first
unevaluated bar, the output carries `trigger_evaluation_incomplete`
or `exit_evaluation_incomplete` so the monitor flags NEEDS AGENT
instead of advancing past bars it never evaluated.

Anchor check: `check_setup.py --anchor-check <setup.json>` verifies
the pairing (spec core rules 1-2): the setup's `chart_feed` must be
the bar source for this class (BITUNIX:BTCUSDT for BTCUSDT), and each
anchor price must match an exact OHLC value on its own bar from that
feed, magnitude-aware (to the cent at/above $0.01, finer below it).
It verifies the entry line and, when the exit is a
line, the exit line on the EXIT timeframe. A mismatch refuses to arm.
Exit 0 on ok, 1 on refusal. The user places anchors with TradingView
magnets, so each anchor price is an exact OHLC value on its bar by
construction.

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

Line-limit entry (Dec 9, corrected): a setup with `line_limit` (a line
config, same shape as `line`) is a line-limit entry. There is no
close-based trigger to evaluate; the entry is a limit order sitting
inside the line's value at the current (forming) bar by
buffer_pct (default 0.3% stamped at creation, absent = 0 legacy;
short below, long above), so the
checker reports `no_trigger` and `line_limit_price` (the ray value at
the current bar's open, rounded magnitude-aware: 4 decimals at/above
$0.01, more below it so sub-cent prices keep precision), and still
evaluates
the exit. The monitor places the limit at that price and moves it
when a new bar opens (at most once per line-timeframe bar). `line`,
`limit_price`, `trigger_price`, and `line_limit` are never more than
one present; more than one is an error.

Usage: check_setup.py <setup.json>
       check_setup.py --anchor-check <setup.json>
Prints one JSON object: trigger / past_target / no_trigger, with the
last closed bar, its close, the line value at that bar, and the gap.
Public market data only; no credentials needed.
"""
import datetime as dt
import json
import math
import os
import sys
import urllib.request

# The repo's own lib/, always (never a copy outside the repo).
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "lib"))
import instrument  # noqa: E402  (shared Instrument abstraction, Dec 10)
import level as level_lib  # noqa: E402  (shared Level abstraction)
from checker_common import (  # noqa: E402,F401  (shared checker helpers)
    CATEGORIES, ENTRY_TYPE_FIELDS, IMAGE_ROLES, PT, REVIEW_DIRECTIONS,
    REVIEW_EXITS, _reject_json_constant, _short_time, bar_ref,
    candle_fields, catch_up_fields, checked_direction,
    err, evaluate_trigger_walk, extract_anchors, format_report_window,
    iso_z, load_setup_file, parse_instant,
    present_entry_types, pt_window, trigger_already_evaluated,
    validate_category_review, validate_images,
    validate_single_entry_type, watermark_status)

DEFAULT_BAR_LIMIT = 10
MAX_BAR_LIMIT = 500  # Bitunix bars API limit maximum (spot and perp)

# Spot/fapi hosts and interval maps live on the instrument (Dec 10);
# these names are the same objects, kept for callers and tests.
SPOT_HOST = instrument.SPOT_HOST
# Timeframe (lowercased) -> (spot interval param, seconds per bar).
INTERVALS = instrument.INTERVALS
FAPI_HOST = instrument.FAPI_HOST
# Timeframe (lowercased) -> fapi kline interval param (strings; the
# spot numeric minutes 30/60/240/D/W return empty data on the fapi host).
PERP_INTERVALS = instrument.PERP_INTERVALS

# chart_feed override for an exec symbol (the bar source for the class).
# The feed for a Bitunix spot symbol is always BITUNIX:{symbol}, so the
# checker derives it (chart_feed_for_symbol); this map is an override
# only, for the rare symbol whose feed breaks the pattern. It still holds
# the five traded symbols, unchanged (Nov 26).
CHART_FEED_FOR_SYMBOL = {
    "BTCUSDT": "BITUNIX:BTCUSDT",
    "ETHUSDT": "BITUNIX:ETHUSDT",
    "ADAUSDT": "BITUNIX:ADAUSDT",
    "XRPUSDT": "BITUNIX:XRPUSDT",
    "LTCUSDT": "BITUNIX:LTCUSDT",
}


def chart_feed_for_symbol(symbol, bar_source="spot"):
    """The chart feed (bar source) for a Bitunix symbol (Nov 26).

    Spot: the feed is always BITUNIX:{symbol}; the override map wins
    when an entry is present. Any new USDT ticker works with zero code
    changes: create the setup file and it arms.
    Perp (Dec 2): the feed is the TradingView perpetual symbol,
    BITUNIX:{symbol}.P (e.g. BITUNIX:XAGUSDT.P), the chart the user watches.
    """
    return instrument_for_source(symbol, bar_source).chart_feed(
        CHART_FEED_FOR_SYMBOL)


def get(url):
    return instrument.http_get_json(url)


def spot_bars(symbol, timeframe, limit=10, end_time_s=None):
    """Last closed spot bars at the native interval for `timeframe`.

    Returns a list of dicts with open_utc (datetime), open, high, low,
    close (floats), newest first. The spot endpoint returns closed
    bars only. The request/parse lives on the instrument module (Dec
    10); this checker's `get` is passed in, so it stays patchable.
    """
    return instrument.spot_bars(symbol, timeframe, limit=limit,
                                end_time_s=end_time_s, get=_get)


def spot_last_price(symbol):
    return instrument.spot_last_price(symbol, get=_get)


def perp_bars(symbol, timeframe, limit=10, end_time_s=None):
    """Last closed perp bars at the native interval for `timeframe`.

    Same bar shape as spot_bars (open_utc datetime, open/high/low/close
    floats), newest first. The fapi endpoint returns closed bars only,
    newest-first; `time` is the bar-open ms epoch and prices are strings.
    end_time_s is an exclusive upper bound in SECONDS (converted to ms
    for the endpoint), mirroring spot_bars' endTime. Owned by the
    instrument module (Dec 10).
    """
    return instrument.perp_bars(symbol, timeframe, limit=limit,
                                end_time_s=end_time_s, get=_get)


def perp_last_price(symbol):
    """Last perp price for `symbol`, from the fapi tickers endpoint.

    The endpoint returns ALL symbols (the symbol param is ignored), so
    filter locally; `lastPrice` is a string."""
    return instrument.perp_last_price(symbol, get=_get)


def quote_precision(symbol):
    """Venue price decimals for `symbol` (trading_pairs, cached in
    the instrument module). Raises when unreadable."""
    return instrument.quote_precision(symbol, get=_get)


def _get(url):
    """Late-bound `get` (resolved at call time, so a test that patches
    this module's `get` is honored by the instrument's fetches)."""
    return get(url)


class _CheckerFeed:
    """The instrument's data feed: this module's own fetch functions,
    looked up at call time (so tests patching spot_bars / perp_bars /
    spot_last_price / perp_last_price on this module still apply)."""
    @staticmethod
    def spot_bars(*a, **k):
        return spot_bars(*a, **k)

    @staticmethod
    def perp_bars(*a, **k):
        return perp_bars(*a, **k)

    @staticmethod
    def spot_last_price(symbol):
        return spot_last_price(symbol)

    @staticmethod
    def perp_last_price(symbol):
        return perp_last_price(symbol)

    @staticmethod
    def quote_precision(symbol):
        return quote_precision(symbol)


_FEED = _CheckerFeed

# The UTC grid (bar opens/closes, report-bar hierarchy, grid label) is
# symbol-independent: one CryptoInstrument answers it for every setup.
_GRID = instrument.CryptoInstrument("", "spot", feed=_FEED)


def instrument_for_source(symbol, bar_source):
    """The CryptoInstrument for a symbol and declared bar source (an
    undeclared/None source is spot, as before)."""
    src = "perp" if bar_source == "perp" else "spot"
    return instrument.CryptoInstrument(symbol, src, feed=_FEED)


def bar_source_for(setup):
    """The setup's declared bar source: "spot" (default) or "perp".

    Anything else errors loudly (a ValueError, via the instrument). The
    source is never inferred from the symbol or the chart feed."""
    return instrument.bar_source_for(setup)


def fetch_bars(symbol, timeframe, bar_source, limit=10, end_time_s=None):
    """Bars for the setup's declared bar source, in the spot_bars shape
    (open_utc datetime, OHLC floats), newest first. Never falls back
    from one source to the other. Routed through the instrument."""
    return instrument_for_source(symbol, bar_source).fetch_bars(
        timeframe, limit=limit, end_time_s=end_time_s)


def last_price_for_source(symbol, bar_source):
    """Last price from the setup's declared bar source (instrument)."""
    return instrument_for_source(symbol, bar_source).last_price()


def _utcnow():
    """Current UTC time. A named function (not dt.datetime.now inline)
    so tests can patch it to control 'now'."""
    return dt.datetime.now(dt.timezone.utc)


def current_bar_open(instant, timeframe):
    """The open of the bar containing `instant`, on the UTC grid for
    `timeframe` (the same grid the exchange's bars use).

    30m/1h/4h/1d bars open on epoch-aligned boundaries (1d at midnight
    UTC); 1w bars open Monday 00:00 UTC. The result is stable while a
    bar is forming and steps only when a new bar opens, so a
    line-limit's reported price changes at most once per line-timeframe
    bar.
    """
    return _GRID.current_bar_open(instant, timeframe)


# The parsed trend line lives on the instrument module (Dec 10), the one
# ray-math path shared with the IBKR checker. Same class, same math.
Line = instrument.Line


def line_value_at_instant(line_cfg, line_tf_secs, instant):
    """The ray value at an instant (an aware datetime).

    The slope is per bar of the LINE timeframe, so the instant indexes
    the ray in line bars: value = anchor2_price * exp(slope * N) where
    N is the (fractional) number of line bars from anchor2 to the
    instant. A line-limit entry evaluates it at the current bar's
    open; the trigger evaluates it at a bar close (there the instant
    is the bar close). Crypto trades 24/7, so timestamp math is exact
    here (no non-trading hours to skip). Delegates to the trend-line
    level source; kept as the named helper existing callers use."""
    return level_lib.TrendLineLevel.timestamp(
        line_cfg, line_tf_secs).value_at({"open_utc": instant})


def bar_identity(bar, timeframe, interval_secs):
    """The bar in the user's terms (spec 3.1): identity, PT window, grid,
    completeness. Both sources return closed bars only, so the newest
    closed bar is always complete: 1 of 1."""
    window, label = pt_window(bar["open_utc"], interval_secs)
    return {
        "timeframe": timeframe,
        "open_utc": bar["open_utc"].strftime("%Y-%m-%dT%H:%M:%SZ"),
        "window_local": window,
        "label": label,
        "grid": _GRID.grid_label(timeframe),
        "source_bars": 1,
        "expected_bars": 1,
        "complete": True,
    }


def resolve_report_bar_btc(close_utc):
    """Most significant timeframe whose bar closes at close_utc (BTC,
    UTC grid, no halts). Returns (timeframe, open_utc, close_utc).

    Hierarchy 1w > 1d > 4h > 1h > 30m. 1w closes Monday 00:00 UTC,
    1d closes 00:00 UTC, 4h closes 00:00/04:00/08:00/12:00/16:00/20:00
    UTC, 1h on the hour, 30m otherwise. Owned by the instrument."""
    return _GRID.report_bar_for_close(close_utc)


def creation_bar(setup, bars, tf_secs):
    """The bar most recent when the setup was created (option a, Nov 26).

    A setup can be created after its trigger bar closed (e.g. The user sees
    a 30m close above the trigger, then creates the setup). The trigger
    evaluation below only looks at the newest closed bar, so that bar is
    never evaluated and the setup never fires. On the first run for a
    setup (no watermark for the trigger timeframe), find the bar whose
    close is the last one at or before the setup's `created` time, from
    the already-fetched bars (newest first). Returns (bar_open, bar_close)
    or None when there is no watermark gap to cover (a watermark exists,
    no `created` time, the creation bar is the newest bar, or it is
    older than the fetched bars)."""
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
    for b in bars:
        b_open = b.get("open_utc")
        if b_open is None:
            continue
        if b_open + dt.timedelta(seconds=tf_secs) <= created_dt:
            return (b_open, b.get("close"))
    return None


def _creation_candidate_open(config, created_dt):
    """Open of the creation bar: the last bar closed at creation."""
    return current_bar_open(
        created_dt - dt.timedelta(seconds=config.tf_secs),
        config.timeframe)


def _trigger_walk_inputs(config, chronological_bars, level):
    """Candidates for the missed-trigger walk (ADR-0044).

    Returns (candidates, incomplete_reason, created_dt, impossible).
    Candidates
    are every closed bar after the stored trigger watermark, or from
    the creation bar on a first run, oldest first, each with its
    trigger level. Coverage must reach the first unevaluated bar:
    a truncated walk reports incomplete instead of silently skipping
    bars the watermark would then advance past. An in-trade setup
    evaluates only the newest bar (its entry already fired)."""
    newest = chronological_bars[-1]
    created_dt = parse_instant(config.setup.get("created"))
    status = config.setup.get("status")
    stored_raw = (config.setup.get("watermarks") or {}).get(
        config.timeframe)
    stored_dt = parse_instant(stored_raw) if stored_raw else None
    incomplete = None
    impossible = False
    if status == "in_trade":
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
        first_needed = stored_dt + dt.timedelta(seconds=config.tf_secs)
        chosen = [b for b in chronological_bars
                  if b["open_utc"] > stored_dt]
        if chronological_bars[0]["open_utc"] > first_needed:
            incomplete = (
                "trigger evaluation incomplete: trigger watermark %s "
                "is behind the oldest fetched %s bar %s; the fetch "
                "cannot reach the first unevaluated bar %s, so the "
                "trigger walk would skip bars (NEEDS AGENT)"
                % (stored_raw, config.timeframe,
                   chronological_bars[0]["open_utc"].strftime(
                       "%Y-%m-%dT%H:%M:%SZ"),
                   first_needed.strftime("%Y-%m-%dT%H:%M:%SZ")))
            impossible = _coverage_impossible(
                config, first_needed, newest)
    elif created_dt is not None:
        first_needed = _creation_candidate_open(config, created_dt)
        chosen = [b for b in chronological_bars
                  if b["open_utc"] >= first_needed] or [newest]
        if chronological_bars[0]["open_utc"] > first_needed:
            incomplete = (
                "trigger evaluation incomplete: creation bar %s is "
                "behind the oldest fetched %s bar %s; the fetch "
                "cannot reach the first unevaluated bar, so the "
                "trigger walk would skip bars (NEEDS AGENT)"
                % (first_needed.strftime("%Y-%m-%dT%H:%M:%SZ"),
                   config.timeframe,
                   chronological_bars[0]["open_utc"].strftime(
                       "%Y-%m-%dT%H:%M:%SZ")))
            impossible = _coverage_impossible(
                config, first_needed, newest)
    else:
        chosen = [newest]
    candidates = [{
        "open_utc": b["open_utc"],
        "close_utc": _GRID.bar_close(b["open_utc"], config.timeframe),
        "close": b["close"],
        "level": level.value_at(b, chronological_bars),
        "timeframe": config.timeframe,
    } for b in chosen]
    return candidates, incomplete, created_dt, impossible


def _coverage_impossible(config, first_needed, newest):
    """True when the unevaluated span exceeds the API's bar cap, so
    no fetch can ever reach the first unevaluated bar: past max_wait
    the setup expires loudly instead of wedging NEEDS AGENT forever
    (ADR-0044). A shorter span is a transient short fetch: retry."""
    span = int((newest["open_utc"] - first_needed).total_seconds()
               // config.tf_secs) + 1
    return span > MAX_BAR_LIMIT


def _run_trigger_walk(config, chronological_bars, level):
    """The walk verdict plus its output fields for one level source."""
    candidates, incomplete, created_dt, impossible = \
        _trigger_walk_inputs(config, chronological_bars, level)
    walk = evaluate_trigger_walk(
        config.direction, config.target, candidates,
        chronological_bars[-1]["open_utc"], created_dt=created_dt,
        stop=config.stop)
    if trigger_already_evaluated(
            config.setup, config.timeframe,
            chronological_bars[-1]["open_utc"]):
        # Already evaluated: silent no_trigger on the newest bar,
        # no hit to report (Batch C item 8, unchanged).
        walk = dict(walk, status="no_trigger",
                    evaluated=candidates[-1], hit=None, catch_up=False,
                    stale_hit=False,
                    invalidated=None)
    fields = catch_up_fields(config.timeframe, walk)
    if incomplete is not None:
        fields["trigger_evaluation_incomplete"] = incomplete
        if impossible:
            fields["trigger_coverage_impossible"] = True
    return walk, fields


def _trigger_fetch_limit(config, now):
    """Fetch width so the trigger walk can reach its first
    unevaluated bar: gap from the watermark (or creation bar) to
    now, capped at the API maximum. Normal setups keep 10."""
    if config.line is None and config.trigger_price is None:
        return DEFAULT_BAR_LIMIT
    if config.setup.get("status") == "in_trade":
        return DEFAULT_BAR_LIMIT
    stored_raw = (config.setup.get("watermarks") or {}).get(
        config.timeframe)
    anchor = parse_instant(stored_raw) if stored_raw else None
    if anchor is None and not stored_raw:
        created_dt = parse_instant(config.setup.get("created"))
        if created_dt is not None:
            anchor = _creation_candidate_open(config, created_dt)
    if anchor is None:
        return DEFAULT_BAR_LIMIT
    gap = int((now - anchor).total_seconds() // config.tf_secs) + 2
    return max(DEFAULT_BAR_LIMIT, min(MAX_BAR_LIMIT, gap))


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
    try:
        bar_source = bar_source_for(setup)
    except ValueError as e:
        out = {"status": "anchor_refused", "setup": setup_id,
               "reason": str(e)}
        print(json.dumps(out))
        return 1
    line = setup.get("line")
    line_limit = setup.get("line_limit")
    exit_cfg = setup.get("exit") or {}
    exit_line = exit_cfg.get("line")
    # Entry-type dispatch (shared, see present_entry_types /
    # validate_single_entry_type in checker_common): at most one
    # entry type. More
    # than one is an error naming the fields. The line + limit_price
    # pair keeps its existing message.
    err_reason = validate_single_entry_type(setup)
    if err_reason is not None:
        out = {"status": "anchor_refused", "setup": setup_id,
               "reason": err_reason}
        print(json.dumps(out))
        return 1
    if line is None and line_limit is None and exit_line is None:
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
    # The expected feed is derived from the symbol and the declared bar
    # source (BITUNIX:{symbol} for spot, BITUNIX:{symbol}.P for perp),
    # with the override map winning when an entry is present (Nov 26).
    # The feed is always derivable for a Bitunix symbol, so there is no
    # unknown-feed refusal; a setup whose chart_feed does not match the
    # derived feed still gets anchor_refused below.
    expected_feed = chart_feed_for_symbol(symbol, bar_source)
    chart_feed = setup.get("chart_feed")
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
    # higher. A 1d close breaking a 1h or 30m line is noise. It applies
    # only to a line trigger (`line`); a line-limit entry has no close
    # trigger, so the rule does not apply to `line_limit`.
    if trigger_tf == "1d" and line is not None and line_tf in ("30m", "1h"):
        out = {"status": "anchor_refused", "setup": setup_id,
               "reason": "1d trigger requires a line on 4h or higher, not %s" % line_tf}
        print(json.dumps(out))
        return 1
    # The entry line to verify: a line trigger's `line`, or a
    # line-limit entry's `line_limit` (same shape, same anchors).
    entry_line = line if line is not None else line_limit
    timeframes = set()
    if entry_line is not None:
        timeframes.add(line_tf)
    if exit_line is not None:
        timeframes.add(exit_tf)
    for tf in sorted(timeframes):
        if tf not in INTERVALS:
            out = {"status": "anchor_refused", "setup": setup_id,
                   "reason": "trigger timeframe %s not supported" % tf}
            print(json.dumps(out))
            return 1

    def check_line(line_cfg, tf, label):
        """Check one line's anchors on timeframe `tf`. Returns
        (results, refused)."""
        _interval, tf_secs = INTERVALS[tf]
        results = []
        refused = False
        anchors = extract_anchors(line_cfg)
        if len(anchors) != 2:
            # Batch E item 14: a line is defined by exactly two
            # anchors; zero or one voided the exact-OHLC check.
            return [], True, ("%s line must carry exactly two "
                              "anchors, got %d"
                              % (label, len(anchors)))
        for name, a in sorted(anchors.items()):
            price = float(a["price"])
            a_time = dt.datetime.strptime(a["time_utc"], "%Y-%m-%d %H:%M")
            a_time = a_time.replace(tzinfo=dt.timezone.utc)
            end_s = int((a_time + dt.timedelta(seconds=tf_secs)).timestamp())
            try:
                bars = fetch_bars(symbol, tf, bar_source, limit=5,
                                  end_time_s=end_s)
            except Exception as e:
                # No answer is not a refusal: a refusal uses the
                # trigger up, an error retries it (ADR-0035).
                err("bitunix %s unreachable: %s" % (bar_source, e),
                    setup=setup_id)
            bar = None
            for b in bars:
                if b["open_utc"] == a_time:
                    bar = b
                    break
            if bar is None:
                results.append({"line": label, "anchor": name, "price": price,
                                "bar_open_utc": a_time.strftime("%Y-%m-%dT%H:%M:%SZ"),
                                "matched_field": None,
                                "reason": "anchor bar not in %s history" % bar_source})
                refused = True
                continue
            matched = None
            for field in ("open", "high", "low", "close"):
                if instrument.prices_match(bar[field], price, 2):
                    matched = field
                    break
            if matched is None:
                refused = True
            results.append({
                "line": label, "anchor": name, "price": price,
                "bar_open_utc": a_time.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "matched_field": matched,
                "bar": {"open": bar["open"], "high": bar["high"],
                        "low": bar["low"], "close": bar["close"]},
            })
        return results, refused, None

    all_results = []
    refused = False
    failed_lines = []
    if entry_line is not None:
        r, f, e = check_line(entry_line, line_tf, "entry")
        if e:
            out = {"status": "anchor_refused", "setup": setup_id, "reason": e}
            print(json.dumps(out))
            return 1
        all_results.extend(r)
        if f:
            refused = True
            failed_lines.append("entry")
    if exit_line is not None:
        r, f, e = check_line(exit_line, exit_tf, "exit")
        if e:
            out = {"status": "anchor_refused", "setup": setup_id, "reason": e}
            print(json.dumps(out))
            return 1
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


class CheckerError(Exception):
    """A checker failure. Raised by validate / evaluate_entry /
    evaluate_exit instead of calling err() (which prints and exits),
    so the units are testable without a subprocess. main() turns it
    into the error JSON ({"status": "error", "reason": ...}) and
    exits 1, exactly as before."""
    def __init__(self, reason, setup_id=None):
        super().__init__(reason)
        self.reason = reason
        self.setup_id = setup_id


class Config:
    """A validated setup: the fields evaluation needs, derived once by
    validate(setup). Attributes: setup (raw dict), setup_id, symbol,
    target, direction, timeframe, tf_secs, line_tf, line_tf_secs, line,
    line_limit, limit_price, trigger_price, exit_cfg, exit_tf,
    bar_source, price_source."""
    pass


def validate(setup):
    """Validate a setup dict and derive the values evaluation needs.
    Returns a Config. Raises CheckerError on any refusal (bad
    category/review/images, bad bar source, multiple entry types,
    unsupported timeframe, 1d line rule). A missing `target` key is
    normal no-TP (target None, no past-target); a missing `symbol`
    or an unknown `direction` is a refusal, never a default
    (audit item 6)."""
    cfg = Config()
    cfg.setup = setup
    cfg.setup_id = setup.get("id")
    cfg.symbol = setup.get("symbol")
    if not isinstance(cfg.symbol, str) or not cfg.symbol:
        raise CheckerError("symbol is required, got %r" % (cfg.symbol,),
                           cfg.setup_id)
    cfg.target = setup.get("target")
    if cfg.target is not None and (
            not isinstance(cfg.target, (int, float))
            or isinstance(cfg.target, bool)
            or not math.isfinite(cfg.target) or cfg.target <= 0):
        raise CheckerError(
            "target must be a finite positive number, got %r"
            % (cfg.target,), cfg.setup_id)
    cfg.direction = checked_direction(setup)
    if cfg.direction is None:
        raise CheckerError("direction must be long|short, got %r"
                           % (setup.get("direction"),), cfg.setup_id)

    bad = validate_category_review(setup)
    if bad is not None:
        raise CheckerError(bad, cfg.setup_id)
    bad = validate_images(setup)
    if bad is not None:
        raise CheckerError(bad, cfg.setup_id)
    try:
        cfg.bar_source = bar_source_for(setup)
    except ValueError as e:
        raise CheckerError(str(e), cfg.setup_id)
    cfg.price_source = "bitunix_" + cfg.bar_source
    cfg.instrument = instrument.CryptoInstrument(
        cfg.symbol, cfg.bar_source, feed=_FEED)

    err_reason = validate_single_entry_type(setup)
    if err_reason is not None:
        raise CheckerError(err_reason, cfg.setup_id)

    cfg.line = setup.get("line")
    cfg.line_limit = setup.get("line_limit")
    cfg.limit_price = setup.get("limit_price")
    cfg.trigger_price = setup.get("trigger_price")
    stop = setup.get("stop")
    cfg.stop = None if stop in (None, "none") else stop
    if cfg.stop is not None and (
            not isinstance(cfg.stop, (int, float))
            or isinstance(cfg.stop, bool)
            or not math.isfinite(cfg.stop) or cfg.stop <= 0):
        raise CheckerError(
            "stop must be a finite positive number, got %r" % (stop,),
            cfg.setup_id)

    cfg.timeframe = (setup.get("timeframe") or "1h").lower()
    if cfg.timeframe not in INTERVALS:
        raise CheckerError(
            "trigger timeframe %s not supported (30m, 1h, 4h, 1d, 1w)"
            % cfg.timeframe, cfg.setup_id)
    _interval, cfg.tf_secs = INTERVALS[cfg.timeframe]
    # The entry line lives on the LINE timeframe (decoupled, Nov 25);
    # when line_timeframe is absent it defaults to the trigger
    # timeframe (the coupled behavior, unchanged).
    cfg.line_tf = (setup.get("line_timeframe") or cfg.timeframe).lower()
    if (cfg.line is not None or cfg.line_limit is not None) \
            and cfg.line_tf not in INTERVALS:
        raise CheckerError(
            "line timeframe %s not supported (30m, 1h, 4h, 1d, 1w)"
            % cfg.line_tf, cfg.setup_id)
    _line_interval, cfg.line_tf_secs = INTERVALS[cfg.line_tf]
    # 1d line rule (Nov 25): a 1d trigger needs a line on 4h or
    # higher. A 1d close breaking a 1h or 30m line is noise; refuse
    # at setup creation, do not evaluate. Line triggers only; a
    # line-limit entry has no close trigger, so the rule does not
    # apply to it.
    if cfg.timeframe == "1d" and cfg.line is not None \
            and cfg.line_tf in ("30m", "1h"):
        raise CheckerError(
            "1d trigger requires a line on 4h or higher, not %s"
            % cfg.line_tf, cfg.setup_id)

    cfg.exit_cfg = setup.get("exit") or {}
    cfg.exit_tf = (cfg.exit_cfg.get("timeframe") or cfg.timeframe).lower()
    if (cfg.exit_cfg.get("price") is not None
            or cfg.exit_cfg.get("line") is not None) \
            and cfg.exit_tf not in INTERVALS:
        raise CheckerError(
            "exit timeframe %s not supported (30m, 1h, 4h, 1d, 1w)"
            % cfg.exit_tf, cfg.setup_id)
    return cfg


def base_output(config, status, eval_open, eval_close, now_price, bars,
                now_price_asof=None):
    """The keys every entry output dict carries: status, setup,
    price_source, timeframe, the candle-contract role fields
    (evaluated_bar, newest_closed_bar, recent_closed_bars oldest-first
    closed-only, now_price + now_price_asof), the legacy fields
    derived from them (closed_bar_utc/close = evaluated bar, bar =
    newest identity, bars = newest 3 newest-first), and the trigger
    watermark. The entry branches add only their own keys
    (line_limit_price; trigger_price/gap/target; line/gap/
    forming_bar_line). `eval_open`/`eval_close` are the evaluated bar
    (the creation bar when it triggered, else the newest bar); the
    newest/recent roles and the watermark always use the newest
    closed bars. `bars` is closed-only newest-first (the caller ran
    _closed_contiguous_bars)."""
    last = bars[0]
    last_closed_start = last["open_utc"]
    recent = [(b["open_utc"], b["close"])
              for b in reversed(bars[:3])]
    out = {
        "status": status,
        "setup": config.setup_id,
        "price_source": config.price_source,
        "timeframe": config.timeframe,
        # Legacy, derived from the roles below.
        "closed_bar_utc": eval_open.strftime("%Y-%m-%d %H:%M"),
        "close": eval_close,
        "bar": bar_identity(last, config.timeframe, config.tf_secs),
        "bars": [{"open_utc": b["open_utc"].strftime("%Y-%m-%dT%H:%M:%SZ"),
                  "close": b["close"]} for b in bars[:3]],
        "watermark": {
            "trigger": watermark_status(config.setup, config.timeframe,
                                        last_closed_start),
        },
    }
    out.update(candle_fields(
        config.timeframe, (eval_open, eval_close),
        (last_closed_start, last["close"]), recent,
        now_price, now_price_asof))
    return out


def classify_close(direction, close, level, target):
    """trigger / past_target / no_trigger for one close vs a level.
    Long: a close above the level triggers; at or beyond the target
    it is past-target. Short: a close below the level triggers; at or
    below the target it is past-target. The level comes from a level
    source (fixed price or trend line today); the rule is the same
    either way, so the price and line trigger loops share it (via
    first_triggering_candidate). Unknown direction raises, never
    defaults to long (audit item 6)."""
    if direction not in ("long", "short"):
        raise ValueError("direction must be long|short, got %r"
                         % (direction,))
    if direction == "short":
        if close < level:
            if target is not None and close <= target:
                return "past_target"
            return "trigger"
        return "no_trigger"
    if close > level:
        if target is not None and close >= target:
            return "past_target"
        return "trigger"
    return "no_trigger"


def first_triggering_candidate(candidates, direction, target, level,
                               bars=()):
    """Walk the candidate bars in order (creation-time bar first, then
    the newest); the first that triggers wins. Past-target is judged
    only on the newest (trigger) close: a creation/prior bar already
    beyond the target does not close the setup when price has come
    back inside it (Dec 22, 2026 ETH: prior 4h close 1508.42 past the
    1480.45 target archived a setup whose trigger close was 1453.01
    and current 1453.35). A creation bar past the target falls
    through to the newest bar; the placement guard still closes the
    setup when the current price is genuinely past the target.
    `level` is the level source; `bars` is the fetched series, oldest
    first, for a source that needs bar history. Returns (status,
    eval_open, eval_close, level_value). When nothing triggers, the
    newest bar wins (the previous behavior: the output refers to the
    newest bar)."""
    # The newest close past the target is a mental winner even when
    # the creation bar triggered inside it; check it first.
    newest_open, newest_close = candidates[-1]
    newest_level = level.value_at(
        {"open_utc": newest_open, "close": newest_close}, bars)
    if classify_close(direction, newest_close, newest_level,
                      target) == "past_target":
        return "past_target", newest_open, newest_close, newest_level
    for cand_open, cand_close in candidates:
        level_value = level.value_at(
            {"open_utc": cand_open, "close": cand_close}, bars)
        status = classify_close(direction, cand_close, level_value, target)
        if status == "trigger":
            return status, cand_open, cand_close, level_value
    eval_open, eval_close = candidates[-1]
    return ("no_trigger", eval_open, eval_close,
            level.value_at({"open_utc": eval_open, "close": eval_close},
                           bars))


def _closed_contiguous_bars(bars, tf_secs, setup_id, now=None):
    """Closed bars only, contiguous, on-grid, newest-first (Batch G
    item 22; grid check ADR-0031). Line math counts bars, so a gap,
    duplicate, or out-of-order bar treated as consecutive silently
    shifts the line; that is a checker error (NEEDS AGENT), never an
    evaluation. A forming newest bar (its close is still in the
    future) is dropped, never evaluated as closed. (Fetched series
    are already normalized by instrument.normalize_crypto_bars; this
    is the checker-side guard for any other bar source.)"""
    bars = list(bars)
    if now is not None:
        while bars and bars[0]["open_utc"] + dt.timedelta(
                seconds=tf_secs) > now:
            bars.pop(0)
    if not bars:
        raise CheckerError("no closed bars returned", setup_id)
    # Grid check (ADR-0031): contiguous-but-shifted bars (00:07,
    # 04:07, ...) pass the step check below yet sit off the UTC
    # grid every line/watermark assumes. Refuse, never evaluate.
    tf_name = next((name for name, (_i, secs) in INTERVALS.items()
                    if secs == tf_secs), None)
    if tf_name is not None:
        for b in bars:
            if not instrument._crypto_grid_open(b["open_utc"], tf_name):
                raise CheckerError(
                    "bar open %s is off the %s UTC grid; refusing "
                    "to evaluate a shifted series"
                    % (b["open_utc"].strftime("%Y-%m-%dT%H:%M:%SZ"),
                       tf_name), setup_id)
    for newer, older in zip(bars, bars[1:]):
        step = (newer["open_utc"] - older["open_utc"]).total_seconds()
        if step != tf_secs:
            raise CheckerError(
                "bars are not contiguous: %s follows %s by %gs, "
                "expected %ds (gap, duplicate, or out-of-order "
                "bar; refusing to evaluate as consecutive)"
                % (newer["open_utc"].strftime("%Y-%m-%dT%H:%M:%SZ"),
                   older["open_utc"].strftime("%Y-%m-%dT%H:%M:%SZ"),
                   step, tf_secs), setup_id)
    return bars


def evaluate_entry(config, bars, now_price, now,
                   now_price_asof=None):
    """Evaluate the entry on the trigger bars (newest first). Returns
    (out, entry_ctx): `out` is the entry part of the checker output
    (status, close, line/gap or trigger_price/gap or line_limit_price,
    plus the shared keys from base_output); `entry_ctx` carries what
    evaluate_exit and the report bar need (trigger_close_dt, the newest
    bar's open and close). `now` is the current time (for the
    line-limit current bar and the decoupled forming line); it is a
    parameter, not a hidden clock read, so tests can control it.

    Entry types stay distinct (a limit snipes a price, a close trigger
    gets in quickly on a close); this unit evaluates the CURRENT
    single entry type only, so a future pipeline can extend it into
    sequential stages without rewriting the trigger math."""
    bars = _closed_contiguous_bars(bars, config.tf_secs,
                                   config.setup_id, now)
    last = bars[0]
    last_closed_start, close = last["open_utc"], last["close"]
    # Close instant for the report Bar line (the trigger bar's close;
    # the exit bar's close overrides it when there is an exit).
    trigger_close_dt = _GRID.bar_close(last_closed_start, config.timeframe)
    # Candidate bars (ADR-0044): every unevaluated closed bar
    # oldest-first, from the trigger watermark or the creation bar.
    # The first triggering bar wins; a hit older than the newest bar
    # is a missed trigger (catch_up) and fires late when still valid.
    entry_ctx = {"trigger_close_dt": trigger_close_dt,
                 "last_closed_start": last_closed_start, "close": close,
                 "catch_up": False, "stale_hit": False,
                 "trigger_hit_close_dt": None}
    # Level sources take the fetched series oldest first; the checker
    # fetches newest first.
    chronological_bars = list(reversed(bars))

    if config.line_limit is not None:
        # Line-limit entry (Dec 9, corrected): no close-based trigger
        # to evaluate; the entry is a limit order sitting exactly on
        # the line's value at the CURRENT BAR (the forming bar's open),
        # not at the instant "now". The value is stable while a bar is
        # forming and steps only when a new bar opens, so the monitor
        # adjusts the limit at most once per line-timeframe bar (4h =
        # every 8 polls). Rounded NEAREST to the symbol's venue
        # quotePrecision (Dec 15, 2026): a universal 4 decimals sent
        # 41.4198 for LTC (quotePrecision 2) and the venue rejected
        # it, code 10002. Nearest keeps the limit within half a tick
        # of the line either direction. Precision unreadable raises
        # (checker error, fail loud) rather than guessing. This is an
        # order price, not a display value. Only computed
        # (line-derived) prices round here, nearest. User-stated
        # plain limit / TP / SL prices tick-round favorable-side
        # in the create/edit CLIs (Dec 20, 2026), so the stored
        # setup already carries the placed price.
        bar_open = current_bar_open(now, config.line_tf)
        line_level = level_lib.TrendLineLevel.timestamp(
            config.line_limit, config.line_tf_secs)
        try:
            precision = config.instrument.quote_precision()
        except Exception as e:
            raise CheckerError(
                "cannot read quotePrecision for %s (%s); refusing "
                "to guess line-limit price precision"
                % (config.symbol, e), config.setup_id)
        line_value = line_level.current_value(
            {"open_utc": bar_open}, chronological_bars)
        # Buffer (Tony Dec 17, 2026): rest offset INSIDE the line
        # by buffer_pct (short below, long above), trading a
        # sliver of entry price for fill probability; exact line
        # misses wick rejections that stop just short. Absent
        # field = 0 (legacy exact-line, unaffected); create CLI
        # stamps the 0.3% default on new setups. Offset first,
        # then round nearest quotePrecision as before.
        buffer_pct = config.line_limit.get("buffer_pct")
        if buffer_pct is None:
            buffer_pct = 0.0
        if (not isinstance(buffer_pct, (int, float))
                or isinstance(buffer_pct, bool)
                or not math.isfinite(buffer_pct)
                or not 0 <= buffer_pct < 100):
            raise CheckerError(
                "line_limit.buffer_pct must be a finite percent "
                "in [0, 100), got %r" % (buffer_pct,),
                config.setup_id)
        sign = -1.0 if config.direction == "short" else 1.0
        ll_price = round(
            line_value * (1.0 + sign * buffer_pct / 100.0),
            precision)
        out = base_output(config, "no_trigger", last_closed_start, close,
                          now_price, bars,
                          now_price_asof=now_price_asof or now)
        out["note"] = "line-limit entry; no trigger to evaluate"
        out["line_limit_price"] = ll_price
        out["line_limit_line_value"] = line_value
        out["line_limit_buffer_pct"] = float(buffer_pct)
        # Near-miss grading (0.1% counterfactual): signed distance
        # percent from the newest CLOSED bar's extreme toward the
        # line to the line value at that bar's open. Positive =
        # stopped short of the line by that percent; negative =
        # crossed it. Short approaches from below (bar high),
        # long from above (bar low).
        closed_line_value = line_level.current_value(
            {"open_utc": last_closed_start}, chronological_bars)
        if closed_line_value:
            if config.direction == "short":
                extreme = last.get("high")
                gap = (closed_line_value - extreme) \
                    / closed_line_value * 100.0 \
                    if extreme is not None else None
            else:
                extreme = last.get("low")
                gap = (extreme - closed_line_value) \
                    / closed_line_value * 100.0 \
                    if extreme is not None else None
            if gap is not None and math.isfinite(gap):
                out["line_limit_near_miss_pct"] = gap
                out["line_limit_near_miss_bar"] = \
                    last_closed_start.strftime("%Y-%m-%dT%H:%M:%SZ")
        return out, entry_ctx

    if config.line is None and config.trigger_price is None:
        # A market-entry setup has no line, and a limit-entry setup has
        # no line either: there is no trigger to evaluate, but the exit
        # (if any) is still evaluated, so report no_trigger instead of
        # erroring. This mirrors the IBKR checker.
        note = ("limit-price entry; no trigger to evaluate"
                if config.limit_price is not None
                else "no line; market-entry setup")
        out = base_output(config, "no_trigger", last_closed_start, close,
                          now_price, bars,
                          now_price_asof=now_price_asof or now)
        out["note"] = note
        return out, entry_ctx

    if config.trigger_price is not None:
        # Close-based price entry (Nov 25): enter long on a bar close
        # above trigger_price, short on a close below it. Evaluates the
        # candidate bars in order (creation-time bar first when present,
        # then the newest bar). Past-target applies, same as a line
        # trigger. Crypto is 24/7, so the market-close rule never
        # applies.
        price_level = level_lib.FixedPriceLevel(config.trigger_price)
        walk, walk_fields = _run_trigger_walk(
            config, chronological_bars, price_level)
        status = walk["status"]
        eval_open = walk["evaluated"]["open_utc"]
        eval_close = walk["evaluated"]["close"]
        level_value = walk["evaluated"]["level"]
        gap = eval_close - level_value
        # The evaluated bar is the hit bar (the output's
        # close/closed_bar_utc); the local `close` /
        # `last_closed_start` stay on the newest bar: the exit
        # evaluation and the trigger watermark both use the newest
        # bar. The report Bar line stays on the newest bar for a
        # catch-up hit, so recovery does not drag it to the old bar.
        if not walk["stale_hit"]:
            entry_ctx["trigger_close_dt"] = _GRID.bar_close(
                eval_open, config.timeframe)
        entry_ctx["catch_up"] = walk["catch_up"]
        entry_ctx["stale_hit"] = walk["stale_hit"]
        if walk["hit"] is not None:
            entry_ctx["trigger_hit_close_dt"] = walk["hit"]["close_utc"]
        out = base_output(config, status, eval_open, eval_close,
                          now_price, bars,
                          now_price_asof=now_price_asof or now)
        out.update(walk_fields)
        out["trigger_price"] = config.trigger_price
        out["gap"] = gap
        out["target"] = config.target
        return out, entry_ctx

    # Line trigger: the trend-line level for a close-based trigger.
    # Coupled: the bar's open indexes the line. Decoupled: the bar's
    # close instant indexes it. The forming value keeps its existing
    # convention (forming bar open when coupled, right now when
    # decoupled) through current_value.
    if config.line_tf == config.timeframe:
        line_level = level_lib.TrendLineLevel.timestamp(
            config.line, config.tf_secs)
        forming_start = last_closed_start + dt.timedelta(
            seconds=config.tf_secs)
        forming_bar = {"open_utc": forming_start}
    else:
        line_level = level_lib.TrendLineLevel.timestamp(
            config.line, config.line_tf_secs,
            instant_offset_secs=config.tf_secs,
            current_instant_offset_secs=0)
        forming_bar = {"instant": now}
    forming_line = line_level.current_value(
        forming_bar, chronological_bars)

    # Walk the unevaluated bars oldest-first (ADR-0044); the first
    # triggering bar wins, otherwise the output refers to the newest.
    walk, walk_fields = _run_trigger_walk(
        config, chronological_bars, line_level)
    status = walk["status"]
    eval_open = walk["evaluated"]["open_utc"]
    eval_close = walk["evaluated"]["close"]
    line_value = walk["evaluated"]["level"]
    gap = eval_close - line_value
    if not walk["catch_up"]:
        entry_ctx["trigger_close_dt"] = _GRID.bar_close(
            eval_open, config.timeframe)
    entry_ctx["catch_up"] = walk["catch_up"]
    if walk["hit"] is not None:
        entry_ctx["trigger_hit_close_dt"] = walk["hit"]["close_utc"]
    out = base_output(config, status, eval_open, eval_close,
                      now_price, bars,
                      now_price_asof=now_price_asof or now)
    out.update(walk_fields)
    out["line"] = round(line_value, 1)
    out["gap"] = round(gap, 1)
    out["target"] = config.target
    out["forming_bar_line"] = round(forming_line, 1)
    return out, entry_ctx


def _fetch_exit_bars(config, limit):
    """Exit-timeframe bars at `limit`, with the checker's usual
    unreachable / empty refusals."""
    try:
        bars = fetch_bars(config.symbol, config.exit_tf,
                          config.bar_source, limit=limit)
    except Exception as e:
        raise CheckerError(
            "bitunix %s unreachable (exit): %s" % (config.bar_source, e),
            config.setup_id)
    if not bars:
        raise CheckerError(
            "no closed %s bars returned (exit)" % config.bar_source,
            config.setup_id)
    return bars


def _parse_exit_watermark(stored, setup_id):
    try:
        stored_dt = dt.datetime.fromisoformat(
            str(stored).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        raise CheckerError("exit watermark is unparseable: %r" % (stored,),
                           setup_id)
    if stored_dt.tzinfo is None:
        stored_dt = stored_dt.replace(tzinfo=dt.timezone.utc)
    return stored_dt


def evaluate_exit(config, bars, last_closed_start, close, now=None,
                  walk_after_close_dt=None):
    """Evaluate the exit (price level or line, on the exit timeframe).
    Returns (exit_fields, exit_close_dt): `exit_fields` is the exit
    part of the checker output (exit_timeframe, the contract roles
    exit_newest_bar / exit_hit_bar, legacy exit_bar_utc / exit_close,
    exit_price/exit_line, exit_hit, missed_bars, plus a
    "watermark" dict with only the exit entry, which main() merges
    into the trigger watermark); `exit_close_dt` is the exit bar's
    close instant for the report Bar line, or None when there is no
    exit. Raises CheckerError when the exit has both a price and a
    line, or when the exit bars cannot be fetched. A setup with no
    exit returns ({}, None). The exit timeframe's seconds are computed
    once here (exit_secs) and used for the exit bar's close, a hit
    bar's close, and the line exit's per-bar slope."""
    exit_cfg = config.exit_cfg
    if exit_cfg.get("price") is not None and exit_cfg.get("line") is not None:
        raise CheckerError("exit has both price and line; never both",
                           config.setup_id)
    if exit_cfg.get("price") is None and exit_cfg.get("line") is None:
        return {}, None
    exit_secs = INTERVALS[config.exit_tf][1]
    fields = {"exit_timeframe": config.exit_tf}
    if config.exit_tf == config.timeframe:
        exit_bars = _closed_contiguous_bars(bars, exit_secs,
                                            config.setup_id, now)
        exit_bar, exit_close = exit_bars[0]["open_utc"], exit_bars[0]["close"]
    else:
        exit_bars = _closed_contiguous_bars(
            _fetch_exit_bars(config, DEFAULT_BAR_LIMIT), exit_secs,
            config.setup_id, now)
        exit_bar, exit_close = exit_bars[0]["open_utc"], exit_bars[0]["close"]
    # Watermark for the exit timeframe, plus missed bars to walk.
    # Audit item 9: the normal 10-bar fetch silently truncated the
    # walk when the watermark was farther behind (a long blind
    # window), and the watermark then advanced past bars that were
    # never evaluated. When the gap exceeds the normal window,
    # refetch wide enough to include the watermark bar itself
    # (gap + 1 bars), capped at the API maximum. A catch-up entry
    # (ADR-0044) also walks exit bars closing at/after the missed
    # trigger bar, so an exit that already fired consumes the
    # would-have trade instead of being seeded past.
    stored = (config.setup.get("watermarks") or {}).get(config.exit_tf)
    stored_dt = (_parse_exit_watermark(stored, config.setup_id)
                 if stored else None)
    anchor_dt = stored_dt
    if walk_after_close_dt is not None:
        first_needed = current_bar_open(
            walk_after_close_dt - dt.timedelta(seconds=exit_secs),
            config.exit_tf)
        walk_anchor = first_needed - dt.timedelta(seconds=exit_secs)
        anchor_dt = (walk_anchor if anchor_dt is None
                     else min(anchor_dt, walk_anchor))
    if anchor_dt is not None:
        gap_bars = int((exit_bar - anchor_dt).total_seconds()
                       // exit_secs)
        if gap_bars > DEFAULT_BAR_LIMIT:
            fetch_limit = min(MAX_BAR_LIMIT, gap_bars + 1)
            initial_exit_bar = exit_bar
            exit_bars = _closed_contiguous_bars(
                _fetch_exit_bars(config, fetch_limit), exit_secs,
                config.setup_id, now)
            exit_bar = exit_bars[0]["open_utc"]
            exit_close = exit_bars[0]["close"]
            fields["exit_fetch_limit"] = fetch_limit
            # Recompute against the widened fetch's newest bar (a bar
            # may have closed between the two fetches), then verify
            # every unevaluated bar is actually present. A gap over
            # the API maximum cannot be covered by construction;
            # do not enumerate it.
            gap_bars = int((exit_bar - anchor_dt).total_seconds()
                           // exit_secs)
            covered = False
            if exit_bar >= initial_exit_bar and 0 < gap_bars <= MAX_BAR_LIMIT:
                fetched_opens = {b["open_utc"] for b in exit_bars}
                covered = all(
                    anchor_dt + dt.timedelta(seconds=exit_secs * i)
                    in fetched_opens
                    for i in range(1, gap_bars + 1))
            if not covered:
                fields["exit_evaluation_incomplete"] = (
                    "exit evaluation incomplete: exit walk anchor %s "
                    "is %d %s bars behind newest closed bar %s; the "
                    "%d-bar fetch cannot reach the first unevaluated "
                    "bar, so the exit walk would skip bars "
                    "(NEEDS AGENT)"
                    % (anchor_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
                       gap_bars, config.exit_tf,
                       exit_bar.strftime("%Y-%m-%dT%H:%M:%SZ"),
                       fetch_limit))
    if walk_after_close_dt is not None and \
            "exit_evaluation_incomplete" not in fields and \
            exit_bars[-1]["open_utc"] > first_needed:
        fields["exit_evaluation_incomplete"] = (
            "exit evaluation incomplete: oldest fetched %s bar %s "
            "does not reach the first exit bar closing at/after the "
            "missed trigger %s, so the exit walk would skip bars "
            "(NEEDS AGENT)"
            % (config.exit_tf,
               exit_bars[-1]["open_utc"].strftime("%Y-%m-%dT%H:%M:%SZ"),
               walk_after_close_dt.strftime("%Y-%m-%dT%H:%M:%SZ")))
    if stored_dt is not None and stored_dt > exit_bar:
        fields["exit_evaluation_incomplete"] = (
            "exit evaluation incomplete: exit watermark %s is "
            "ahead of newest closed bar %s; refusing to advance "
            "it backward or evaluate a partial window "
            "(NEEDS AGENT)"
            % (stored, exit_bar.strftime("%Y-%m-%dT%H:%M:%SZ")))
    fields["exit_bar_utc"] = exit_bar.strftime("%Y-%m-%d %H:%M")
    fields["exit_close"] = exit_close
    # Exit bar's close instant for the report Bar line.
    exit_close_dt = _GRID.bar_close(exit_bar, config.exit_tf)
    wm = watermark_status(config.setup, config.exit_tf, exit_bar)
    fields["watermark"] = {"exit": wm}
    # missed_bars keeps its legacy meaning (bars after the exit
    # watermark); a catch-up validity walk searches its own list
    # (exit bars closing at/after the missed trigger) for the hit.
    if walk_after_close_dt is not None:
        hit_candidates = [
            {"open_utc": b["open_utc"].strftime("%Y-%m-%dT%H:%M:%SZ"),
             "close": b["close"]}
            for b in reversed(exit_bars)
            if _GRID.bar_close(b["open_utc"], config.exit_tf)
            >= walk_after_close_dt]
    else:
        hit_candidates = None
    if stored_dt is not None:
        missed = [{"open_utc": b["open_utc"].strftime("%Y-%m-%dT%H:%M:%SZ"),
                   "close": b["close"]}
                  for b in reversed(exit_bars) if b["open_utc"] > stored_dt]
        fields["missed_bars"] = missed
    else:
        missed = [{"open_utc": exit_bar.strftime("%Y-%m-%dT%H:%M:%SZ"),
                   "close": exit_close}]
        fields["missed_bars"] = missed
    # The exit level source: fixed price or trend line today. The
    # fetched exit series is supplied oldest first, as level sources
    # expect; the checker fetches newest first.
    chronological_exit_bars = list(reversed(exit_bars))
    if exit_cfg.get("price") is not None:
        exit_level = level_lib.FixedPriceLevel(float(exit_cfg["price"]))
    else:
        exit_level = level_lib.TrendLineLevel.timestamp(
            exit_cfg["line"], exit_secs)

    def exit_hit_bar(b):
        # Walk the missed bars in order (Nov 25 fix): the exit fires
        # on the FIRST missed bar whose close is beyond the level for
        # that bar, not only on the last closed bar.
        lv = exit_level.value_at(b, chronological_exit_bars)
        return (b["close"] > lv if config.direction == "short"
                else b["close"] < lv)

    hit = next((b for b in (hit_candidates
                            if hit_candidates is not None else missed)
                if exit_hit_bar(b)), None)
    fields["exit_hit"] = hit is not None
    fields["exit_hit_level"] = (
        exit_level.value_at(hit, chronological_exit_bars)
        if hit is not None else None)
    # Candle contract (ADR-0031): newest and hit are distinct roles.
    # exit_newest_bar is always the newest closed exit bar (the
    # watermark identity); exit_hit_bar is the first missed bar that
    # hit, or None. Legacy exit_bar_utc/exit_close keep their
    # historical meaning below (hit bar for a price exit, newest bar
    # for a line exit); new consumers read the roles.
    fields["exit_newest_bar"] = bar_ref(config.exit_tf, exit_bar,
                                        exit_close)
    if hit is not None:
        hit_open = dt.datetime.fromisoformat(
            hit["open_utc"].replace("Z", "+00:00"))
        fields["exit_hit_bar"] = bar_ref(config.exit_tf, hit_open,
                                         hit["close"])
    else:
        fields["exit_hit_bar"] = None
    if exit_cfg.get("price") is not None:
        fields["exit_price"] = exit_level.value_at(
            {"open_utc": exit_bar, "close": exit_close},
            chronological_exit_bars)
        if hit is not None:
            # The first hit bar is the exit bar; report it (and its
            # close instant, for the report Bar line).
            hit_dt = dt.datetime.fromisoformat(
                hit["open_utc"].replace("Z", "+00:00"))
            fields["exit_bar_utc"] = hit_dt.strftime("%Y-%m-%d %H:%M")
            fields["exit_close"] = hit["close"]
            exit_close_dt = _GRID.bar_close(hit_dt, config.exit_tf)
    else:
        fields["exit_line"] = round(exit_level.value_at(
            {"open_utc": exit_bar, "close": exit_close},
            chronological_exit_bars), 1)
    return fields, exit_close_dt


def report_bar(report_dt):
    """The report_bar for the monitor's Bar line: the most significant
    timeframe whose bar closed at report_dt (the exit bar when there
    is one, else the trigger bar). Returns the {"timeframe", "window"}
    dict, or None when there is no bar to report."""
    if report_dt is None:
        return None
    r_tf, r_open, r_close = resolve_report_bar_btc(report_dt)
    return {"timeframe": r_tf,
            "window": format_report_window(r_open, r_close, r_tf)}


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
    # Thin wrapper: validate, fetch, evaluate entry, evaluate exit,
    # report bar. The units above do the work and raise CheckerError
    # on any refusal; main turns that into the error JSON and exits 1,
    # exactly as the old inline code did.
    try:
        config = validate(setup)
        fetch_limit = _trigger_fetch_limit(config, _utcnow())
        try:
            bars = fetch_bars(config.symbol, config.timeframe,
                              config.bar_source, limit=fetch_limit)
        except Exception as e:
            raise CheckerError(
                "bitunix %s unreachable: %s" % (config.bar_source, e),
                config.setup_id)
        if not bars:
            raise CheckerError(
                "no closed %s bars returned" % config.bar_source,
                config.setup_id)
        # now_price is display / placement-guard input, not a
        # gate on exit evaluation (Batch G item 22): its failure
        # reports now_price None and the close-based trigger and
        # exit still evaluate on closed bars. Placement re-reads
        # the current price before placing.
        now_price = None
        now_price_asof = None
        now_price_error = None
        try:
            now_price = last_price_for_source(config.symbol,
                                              config.bar_source)
            now_price_asof = _utcnow()
        except Exception as e:
            now_price_error = (
                "bitunix %s last_price unreachable: %s"
                % (config.bar_source, e))
        now = _utcnow()
        out, entry_ctx = evaluate_entry(
            config, bars, now_price, now,
            now_price_asof=now_price_asof)
        if now_price_error is not None:
            out["now_price_error"] = now_price_error
        walk_after = (entry_ctx["trigger_hit_close_dt"]
                      if entry_ctx["stale_hit"] else None)
        exit_fields, exit_close_dt = evaluate_exit(
            config, bars, entry_ctx["last_closed_start"],
            entry_ctx["close"], now=now,
            walk_after_close_dt=walk_after)
        # Merge the exit watermark into the trigger watermark
        # base_output already set; the other exit fields join the out
        # dict as-is.
        out["watermark"].update(exit_fields.pop("watermark", {}))
        out.update(exit_fields)
        if walk_after is not None and out.get("exit_hit") \
                and out.get("exit_hit_bar"):
            hit_open = parse_instant(out["exit_hit_bar"]["open_utc"])
            exit_invalidated = {
                "kind": "exit",
                "bar": out["exit_hit_bar"],
                "close_utc": iso_z(_GRID.bar_close(
                    hit_open, config.exit_tf)),
                "level": out.get("exit_hit_level"),
            }
            existing = out.get("invalidated_after_trigger")
            if existing is None or exit_invalidated["close_utc"] \
                    < existing["close_utc"]:
                out["invalidated_after_trigger"] = exit_invalidated
        # Report Bar line: the most significant timeframe whose bar
        # closed at the bar this block is about (the exit bar when
        # there is one, else the trigger bar).
        if entry_ctx["stale_hit"]:
            # Newest of trigger/exit close; never the stale hit bar
            # (a price-exit hit bar can be old).
            report_dt = max(
                [d for d in (entry_ctx["trigger_close_dt"],
                             exit_close_dt) if d is not None],
                default=None)
        else:
            report_dt = (exit_close_dt if exit_close_dt is not None
                         else entry_ctx["trigger_close_dt"])
        rb = report_bar(report_dt)
        if rb is not None:
            out["report_bar"] = rb
        print(json.dumps(out))
    except CheckerError as e:
        err(e.reason, setup=e.setup_id)

if __name__ == "__main__":
    main()
