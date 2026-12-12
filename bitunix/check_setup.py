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

Watermark: the setup file may carry `watermarks` (per timeframe, the
open_utc of the last bar evaluated). The checker compares the newest
closed bar's open to the stored watermark and reports `new` or `same`
per timeframe, plus `missed_bars` for the exit timeframe (bars after
the stored watermark, oldest first, so an exit can walk them in
order). The monitor writes the new open back after evaluating. The
normal fetch is 10 bars; when the exit watermark is farther behind,
the exit fetch widens to cover the gap (capped at the API's 500-bar
limit). If even that cannot reach the first unevaluated bar, the
output carries `exit_evaluation_incomplete` so the in-trade path can
flag NEEDS AGENT instead of advancing past bars it never evaluated.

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
exactly on the line's value at the current (forming) bar, so the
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
from zoneinfo import ZoneInfo


def _instrument_lib_dir():
    """The shared lib/ dir holding instrument.py, derived from this
    file's own location (never a hard-coded absolute path). Live
    layout (clone): <root>/bitunix -> <root>/lib."""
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

PT = ZoneInfo("America/Los_Angeles")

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
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)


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


def pt_window(open_utc, interval_secs):
    """(window_local, label) for a bar, in the user's PT clock.

    window_local e.g. "Tue 10:00 AM - 11:00 PM PT"; label is the close
    time, e.g. "11 PM PT bar". Times are computed at render, never
    pasted, so DST shifts are handled by zoneinfo.
    """
    start_pt = open_utc.astimezone(PT)
    end_pt = (open_utc + dt.timedelta(seconds=interval_secs)).astimezone(PT)
    start_s = start_pt.strftime("%a %-I:%M %p")
    end_s = end_pt.strftime("%-I:%M %p")
    window = "%s - %s PT" % (start_s, end_s)
    label = end_pt.strftime("%-I %p PT bar")
    return window, label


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
    instant and the start is the interval before it. Bars show just
    the times, same-day or multi-day ("1:30 PM - 2:00 PM",
    "4:00 PM - 4:00 PM"): there is no day distinction in the output
    (the same-day branch and the multi-day branch were identical, so
    there is one return). 1w is a special case (Nov 28): numeric dates, the time once (the close time), ':00' dropped,
    no spaces around the dash or before AM/PM. Same month:
    "11/22-29, 4PM". Different month: "11/29-12/6, 4PM". No " PT"
    suffix here; the monitor appends it."""
    o = open_utc.astimezone(PT)
    c = close_utc.astimezone(PT)
    if timeframe == "1w":
        open_s = o.strftime("%m/%d")
        if o.month == c.month and o.year == c.year:
            close_s = c.strftime("%d")
        else:
            close_s = c.strftime("%m/%d")
        return "%s-%s, %s" % (open_s, close_s, _short_time(c))
    return "%s - %s" % (o.strftime("%-I:%M %p"),
                        c.strftime("%-I:%M %p"))


def resolve_report_bar_btc(close_utc):
    """Most significant timeframe whose bar closes at close_utc (BTC,
    UTC grid, no halts). Returns (timeframe, open_utc, close_utc).

    Hierarchy 1w > 1d > 4h > 1h > 30m. 1w closes Monday 00:00 UTC,
    1d closes 00:00 UTC, 4h closes 00:00/04:00/08:00/12:00/16:00/20:00
    UTC, 1h on the hour, 30m otherwise. Owned by the instrument."""
    return _GRID.report_bar_for_close(close_utc)


def watermark_status(setup, timeframe, newest_open_utc):
    """Compare the newest closed bar's open to the stored watermark.

    Returns {"timeframe", "newest_open_utc", "stored", "status"} where
    status is "new" (evaluate, write back) or "same" (already
    evaluated, silent). No stored watermark means "new".
    """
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
    newest closed bar: that bar was evaluated (entry placed, or an
    edit seeded the watermark past it, Batch C item 8), so the
    trigger must not fire or past-target on it again. The next bar
    close evaluates normally. Normal retries are unaffected: the
    watermark advances only on entry/market-close consumption or
    an edit seed, never on no_trigger or a guard refusal."""
    return watermark_status(
        setup, timeframe, newest_open_utc)["status"] == "same"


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
    invalid, for callers that report via err()/CheckerError."""
    direction = setup.get("direction")
    if isinstance(direction, str) \
            and direction.lower() in ("long", "short"):
        return direction.lower()
    return None


# Entry-type fields, in the order the error message names them (skill §1
# dispatch). The field order is part of the message: the legacy line +
# limit_price pair keeps its own message, and any other multiple lists
# the present fields in this order. The monitor has the same list
# (monitor.py ENTRY_TYPE_FIELDS); a truth-table test pins both to the
# same behavior, so a fifth entry type must be added in both places.
ENTRY_TYPE_FIELDS = ("line", "limit_price", "trigger_price", "line_limit")


def present_entry_types(setup):
    """The entry types present in the setup: which of the entry-type
    fields are set. Detection only — it does NOT validate. It is
    separate from validate_single_entry_type on purpose (see below)."""
    return [n for n in ENTRY_TYPE_FIELDS if setup.get(n) is not None]


def validate_single_entry_type(setup):
    """Single-stage schema rule (skill §1 dispatch): at most one entry
    type may be present in a setup. Returns the error string, or None
    when the setup has zero or one entry types.

    Detection (present_entry_types, which entry types are present) and
    this validation (at most one) are separate on purpose. The
    single-entry rule is a property of the CURRENT single-stage schema,
    not a permanent invariant: a future pipeline of sequential
    conditions in one setup (e.g. a close over a trend, then a line
    limit on the same line) can replace or extend this validation with
    a stages rule without rewriting the detection. The line +
    limit_price pair keeps its existing message."""
    present = present_entry_types(setup)
    if len(present) > 1:
        if set(present) == {"line", "limit_price"}:
            return "setup has both line and limit_price; never both"
        return ("setup has multiple entry types; only one of line, "
                "limit_price, trigger_price, line_limit (%s)"
                % ", ".join(present))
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
    # validate_single_entry_type above): at most one entry type. More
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
                return [], True, ("bitunix %s unreachable: %s" % (bar_source, e))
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


def base_output(config, status, eval_open, eval_close, now_price, bars):
    """The ~10 keys every entry output dict carries: status, setup,
    price_source, timeframe, closed_bar_utc, close, now_price, bar,
    bars (the newest 3), and the trigger watermark. The entry branches
    add only their own keys (line_limit_price; trigger_price/gap/
    target; line/gap/forming_bar_line). `eval_open`/`eval_close` are
    the evaluated bar (the creation bar when it triggered, else the
    newest bar); the bar identity and watermark always use the newest
    bar."""
    last = bars[0]
    last_closed_start = last["open_utc"]
    return {
        "status": status,
        "setup": config.setup_id,
        "price_source": config.price_source,
        "timeframe": config.timeframe,
        "closed_bar_utc": eval_open.strftime("%Y-%m-%d %H:%M"),
        "close": eval_close,
        "now_price": now_price,
        "bar": bar_identity(last, config.timeframe, config.tf_secs),
        "bars": [{"open_utc": b["open_utc"].strftime("%Y-%m-%dT%H:%M:%SZ"),
                  "close": b["close"]} for b in bars[:3]],
        "watermark": {
            "trigger": watermark_status(config.setup, config.timeframe,
                                        last_closed_start),
        },
    }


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
    the newest); the first that triggers (or is past-target) wins.
    `level` is the level source; `bars` is the fetched series, oldest
    first, for a source that needs bar history. Returns (status,
    eval_open, eval_close, level_value). When nothing triggers, the
    newest bar wins (the previous behavior: the output refers to the
    newest bar)."""
    for cand_open, cand_close in candidates:
        level_value = level.value_at(
            {"open_utc": cand_open, "close": cand_close}, bars)
        status = classify_close(direction, cand_close, level_value, target)
        if status != "no_trigger":
            return status, cand_open, cand_close, level_value
    eval_open, eval_close = candidates[-1]
    return ("no_trigger", eval_open, eval_close,
            level.value_at({"open_utc": eval_open, "close": eval_close},
                           bars))


def evaluate_entry(config, bars, now_price, now):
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
    last = bars[0]
    last_closed_start, close = last["open_utc"], last["close"]
    # Close instant for the report Bar line (the trigger bar's close;
    # the exit bar's close overrides it when there is an exit).
    trigger_close_dt = _GRID.bar_close(last_closed_start, config.timeframe)
    # Candidate bars (option a, Nov 26): the creation-time bar first
    # (when this is the first run and it differs from the newest bar),
    # then the newest bar. The trigger is evaluated on each in order;
    # the first one that triggers (or is past-target) wins.
    _cb = creation_bar(config.setup, bars, config.tf_secs)
    candidates = []
    if _cb is not None and _cb[0] != last_closed_start:
        candidates.append(_cb)
    candidates.append((last_closed_start, close))
    entry_ctx = {"trigger_close_dt": trigger_close_dt,
                 "last_closed_start": last_closed_start, "close": close}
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
        # every 8 polls). Rounded magnitude-aware (audit item 8): 4
        # decimals at/above $0.01 exactly as before, more below it so
        # a sub-cent line value keeps precision instead of collapsing
        # to 0.0. This is an order price, not a display value.
        bar_open = current_bar_open(now, config.line_tf)
        line_level = level_lib.TrendLineLevel.timestamp(
            config.line_limit, config.line_tf_secs)
        ll_price = instrument.round_price(
            line_level.current_value({"open_utc": bar_open},
                                     chronological_bars), 4)
        out = base_output(config, "no_trigger", last_closed_start, close,
                          now_price, bars)
        out["note"] = "line-limit entry; no trigger to evaluate"
        out["line_limit_price"] = ll_price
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
                          now_price, bars)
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
        status, eval_open, eval_close, level_value = \
            first_triggering_candidate(
                candidates, config.direction, config.target, price_level,
                chronological_bars)
        if trigger_already_evaluated(
                config.setup, config.timeframe, last_closed_start):
            status = "no_trigger"
            eval_open, eval_close = last_closed_start, close
            level_value = config.trigger_price
        gap = eval_close - level_value
        # The evaluated bar is the trigger bar for the report Bar line
        # (and for the output's close/closed_bar_utc, which the monitor
        # uses as the placement-guard price). The local `close` /
        # `last_closed_start` stay on the newest bar: the exit
        # evaluation and the trigger watermark both use the newest bar,
        # so a creation-bar trigger does not shift them.
        entry_ctx["trigger_close_dt"] = _GRID.bar_close(
            eval_open, config.timeframe)
        out = base_output(config, status, eval_open, eval_close,
                          now_price, bars)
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

    # Evaluate the candidate bars in order (creation-time bar first
    # when present, then the newest bar). The first one that triggers
    # (or is past-target) wins; otherwise the output refers to the
    # newest bar.
    status, eval_open, eval_close, line_value = first_triggering_candidate(
        candidates, config.direction, config.target, line_level,
        chronological_bars)
    if trigger_already_evaluated(
            config.setup, config.timeframe, last_closed_start):
        status = "no_trigger"
        eval_open, eval_close = last_closed_start, close
        line_value = line_level.value_at(
            {"open_utc": eval_open, "close": eval_close},
            chronological_bars)
    gap = eval_close - line_value
    entry_ctx["trigger_close_dt"] = _GRID.bar_close(
        eval_open, config.timeframe)
    out = base_output(config, status, eval_open, eval_close,
                      now_price, bars)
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


def evaluate_exit(config, bars, last_closed_start, close):
    """Evaluate the exit (price level or line, on the exit timeframe).
    Returns (exit_fields, exit_close_dt): `exit_fields` is the exit
    part of the checker output (exit_timeframe, exit_bar_utc,
    exit_close, exit_price/exit_line, exit_hit, missed_bars, plus a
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
        exit_close = close
        exit_bar = last_closed_start
        exit_bars = bars
    else:
        exit_bars = _fetch_exit_bars(config, DEFAULT_BAR_LIMIT)
        exit_bar, exit_close = exit_bars[0]["open_utc"], exit_bars[0]["close"]
    # Watermark for the exit timeframe, plus missed bars to walk.
    # Audit item 9: the normal 10-bar fetch silently truncated the
    # walk when the watermark was farther behind (a long blind
    # window), and the watermark then advanced past bars that were
    # never evaluated. When the gap exceeds the normal window,
    # refetch wide enough to include the watermark bar itself
    # (gap + 1 bars), capped at the API maximum. Entry evaluation
    # above is untouched: triggers still evaluate the newest bar
    # (plus the creation bar) by design.
    stored = (config.setup.get("watermarks") or {}).get(config.exit_tf)
    stored_dt = (_parse_exit_watermark(stored, config.setup_id)
                 if stored else None)
    if stored_dt is not None:
        gap_bars = int((exit_bar - stored_dt).total_seconds()
                       // exit_secs)
        if gap_bars > DEFAULT_BAR_LIMIT:
            fetch_limit = min(MAX_BAR_LIMIT, gap_bars + 1)
            initial_exit_bar = exit_bar
            exit_bars = _fetch_exit_bars(config, fetch_limit)
            exit_bar = exit_bars[0]["open_utc"]
            exit_close = exit_bars[0]["close"]
            fields["exit_fetch_limit"] = fetch_limit
            # Recompute against the widened fetch's newest bar (a bar
            # may have closed between the two fetches), then verify
            # every unevaluated bar is actually present. A gap over
            # the API maximum cannot be covered by construction;
            # do not enumerate it.
            gap_bars = int((exit_bar - stored_dt).total_seconds()
                           // exit_secs)
            covered = False
            if exit_bar >= initial_exit_bar and 0 < gap_bars <= MAX_BAR_LIMIT:
                fetched_opens = {b["open_utc"] for b in exit_bars}
                covered = all(
                    stored_dt + dt.timedelta(seconds=exit_secs * i)
                    in fetched_opens
                    for i in range(1, gap_bars + 1))
            if not covered:
                fields["exit_evaluation_incomplete"] = (
                    "exit evaluation incomplete: exit watermark %s is "
                    "%d %s bars behind newest closed bar %s; the "
                    "%d-bar fetch cannot reach the first unevaluated "
                    "bar, so the exit walk would skip bars "
                    "(NEEDS AGENT)"
                    % (stored, gap_bars, config.exit_tf,
                       exit_bar.strftime("%Y-%m-%dT%H:%M:%SZ"),
                       fetch_limit))
    fields["exit_bar_utc"] = exit_bar.strftime("%Y-%m-%d %H:%M")
    fields["exit_close"] = exit_close
    # Exit bar's close instant for the report Bar line.
    exit_close_dt = _GRID.bar_close(exit_bar, config.exit_tf)
    wm = watermark_status(config.setup, config.exit_tf, exit_bar)
    fields["watermark"] = {"exit": wm}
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

    hit = next((b for b in missed if exit_hit_bar(b)), None)
    fields["exit_hit"] = hit is not None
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
        try:
            bars = fetch_bars(config.symbol, config.timeframe,
                              config.bar_source, limit=DEFAULT_BAR_LIMIT)
        except Exception as e:
            raise CheckerError(
                "bitunix %s unreachable: %s" % (config.bar_source, e),
                config.setup_id)
        if not bars:
            raise CheckerError(
                "no closed %s bars returned" % config.bar_source,
                config.setup_id)
        try:
            now_price = last_price_for_source(config.symbol,
                                              config.bar_source)
        except Exception as e:
            raise CheckerError(
                "bitunix %s last_price unreachable: %s"
                % (config.bar_source, e), config.setup_id)
        out, entry_ctx = evaluate_entry(config, bars, now_price, _utcnow())
        exit_fields, exit_close_dt = evaluate_exit(
            config, bars, entry_ctx["last_closed_start"],
            entry_ctx["close"])
        # Merge the exit watermark into the trigger watermark
        # base_output already set; the other exit fields join the out
        # dict as-is.
        out["watermark"].update(exit_fields.pop("watermark", {}))
        out.update(exit_fields)
        # Report Bar line: the most significant timeframe whose bar
        # closed at the bar this block is about (the exit bar when
        # there is one, else the trigger bar).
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
