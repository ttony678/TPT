#!/usr/bin/env python3
"""Check a Bitunix (crypto) line setup against the latest closed candle.

STANDING RULE (the user, Nov 25, 2026): crypto triggers and exits evaluate on
SPOT prices, the price the user charts on TradingView, NOT on the futures
price of the venue. The venue (Bitunix futures) is only used for
execution (entry/exit orders) and position/P&L, never for the trigger
decision. A futures-spot basis flipped a trigger once: the 08:00 UTC
Nov 25 bar closed 59400.0 on Bitunix futures (over the line at 59371.0)
while spot closed 59347.8 (under the line), so the monitor entered a
long the user's chart never confirmed.

PERP EXCEPTION (the user, Dec 2, 2026): a setup may declare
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
order). The monitor writes the new open back after evaluating.

Anchor check: `check_setup.py --anchor-check <setup.json>` verifies
the pairing (spec core rules 1-2): the setup's `chart_feed` must be
the bar source for this class (BITUNIX:BTCUSDT for BTCUSDT), and each
anchor price must match an exact OHLC value on its own bar from that
feed, to the cent. It verifies the entry line and, when the exit is a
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

Usage: check_setup.py <setup.json>
       check_setup.py --anchor-check <setup.json>
Prints one JSON object: trigger / past_target / no_trigger, with the
last closed bar, its close, the line value at that bar, and the gap.
Public market data only; no credentials needed.
"""
import datetime as dt
import json
import math
import sys
import urllib.request
from zoneinfo import ZoneInfo

PT = ZoneInfo("America/Los_Angeles")

SPOT_HOST = "https://openapi.bitunix.com"

# Timeframe (lowercased) -> (spot interval param, seconds per bar).
INTERVALS = {
    "30m": ("30", 1800),
    "1h": ("60", 3600),
    "4h": ("240", 14400),
    "1d": ("D", 86400),
    "1w": ("W", 604800),
}

FAPI_HOST = "https://fapi.bitunix.com"

# Timeframe (lowercased) -> fapi kline interval param. Verified live
# Dec 2: the fapi endpoint takes string intervals ("30m"/"1h"/"4h"/
# "1d"/"1w"); the spot numeric minutes (30/60/240/D/W) return empty
# data there.
PERP_INTERVALS = {
    "30m": "30m",
    "1h": "1h",
    "4h": "4h",
    "1d": "1d",
    "1w": "1w",
}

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
    if bar_source == "perp":
        return "BITUNIX:%s.P" % symbol
    return CHART_FEED_FOR_SYMBOL.get(symbol, "BITUNIX:%s" % symbol)


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)


def spot_bars(symbol, timeframe, limit=10, end_time_s=None):
    """Last closed spot bars at the native interval for `timeframe`.

    Returns a list of dicts with open_utc (datetime), open, high, low,
    close (floats), newest first. The spot endpoint returns closed
    bars only.
    """
    interval, _secs = INTERVALS[timeframe]
    url = ("%s/api/spot/v1/market/kline/history?symbol=%s&interval=%s&limit=%d"
           % (SPOT_HOST, symbol, interval, limit))
    if end_time_s is not None:
        url += "&endTime=%d" % end_time_s
    d = get(url)
    if d.get("code") != "0":
        raise RuntimeError("spot kline error: %s" % json.dumps(d)[:300])
    rows = d.get("data") or []
    bars = []
    for b in rows:
        t = dt.datetime.fromisoformat(b["ts"].replace("Z", "+00:00"))
        bars.append({
            "open_utc": t,
            "open": float(b["open"]),
            "high": float(b["high"]),
            "low": float(b["low"]),
            "close": float(b["close"]),
        })
    return bars


def spot_last_price(symbol):
    d = get("%s/api/spot/v1/market/last_price?symbol=%s" % (SPOT_HOST, symbol))
    if d.get("code") != "0":
        raise RuntimeError("spot last_price error: %s" % json.dumps(d)[:300])
    return float(d["data"])


def perp_bars(symbol, timeframe, limit=10, end_time_s=None):
    """Last closed perp bars at the native interval for `timeframe`.

    Same bar shape as spot_bars (open_utc datetime, open/high/low/close
    floats), newest first. The fapi endpoint returns closed bars only,
    newest-first; `time` is the bar-open ms epoch and prices are strings.
    end_time_s is an exclusive upper bound in SECONDS (converted to ms
    for the endpoint), mirroring spot_bars' endTime.
    """
    interval = PERP_INTERVALS[timeframe]
    url = ("%s/api/v1/futures/market/kline?symbol=%s&interval=%s&limit=%d"
           % (FAPI_HOST, symbol, interval, limit))
    if end_time_s is not None:
        url += "&endTime=%d" % (end_time_s * 1000)
    d = get(url)
    if d.get("code") != 0:
        raise RuntimeError("perp kline error: %s" % json.dumps(d)[:300])
    rows = d.get("data") or []
    bars = []
    for b in rows:
        t = dt.datetime.fromtimestamp(int(b["time"]) / 1000,
                                      tz=dt.timezone.utc)
        bars.append({
            "open_utc": t,
            "open": float(b["open"]),
            "high": float(b["high"]),
            "low": float(b["low"]),
            "close": float(b["close"]),
        })
    return bars


def perp_last_price(symbol):
    """Last perp price for `symbol`, from the fapi tickers endpoint.

    The endpoint returns ALL symbols (the symbol param is ignored), so
    filter locally; `lastPrice` is a string."""
    d = get("%s/api/v1/futures/market/tickers" % FAPI_HOST)
    if d.get("code") != 0:
        raise RuntimeError("perp tickers error: %s" % json.dumps(d)[:300])
    for row in d.get("data") or []:
        if row.get("symbol") == symbol:
            return float(row["lastPrice"])
    raise RuntimeError("perp tickers: no row for %s" % symbol)


def bar_source_for(setup):
    """The setup's declared bar source: "spot" (default) or "perp".

    Anything else errors loudly. The source is never inferred from the
    symbol or the chart feed."""
    src = setup.get("bar_source") or "spot"
    if src not in ("spot", "perp"):
        raise ValueError("bar_source %r not supported (spot, perp)" % src)
    return src


def fetch_bars(symbol, timeframe, bar_source, limit=10, end_time_s=None):
    """Bars for the setup's declared bar source, in the spot_bars shape
    (open_utc datetime, OHLC floats), newest first. Never falls back
    from one source to the other."""
    if bar_source == "perp":
        return perp_bars(symbol, timeframe, limit=limit,
                         end_time_s=end_time_s)
    return spot_bars(symbol, timeframe, limit=limit, end_time_s=end_time_s)


def last_price_for_source(symbol, bar_source):
    """Last price from the setup's declared bar source."""
    if bar_source == "perp":
        return perp_last_price(symbol)
    return spot_last_price(symbol)


def pt_window(open_utc, interval_secs):
    """(window_local, label) for a bar, in the user's PT clock.

    window_local e.g. "Tue 10:00 - 11:00 PM PT"; label is the close
    time, e.g. "11 PM PT bar". Times are computed at render, never
    pasted, so DST shifts are handled by zoneinfo.
    """
    start_pt = open_utc.astimezone(PT)
    end_pt = (open_utc + dt.timedelta(seconds=interval_secs)).astimezone(PT)
    start_s = start_pt.strftime("%a %-I:%M %p").replace("AM", "AM").replace("PM", "PM")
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
        "grid": "crypto / UTC",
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
    instant and the start is the interval before it. Same-day bars
    show just the times ("1:30 PM - 2:00 PM"); multi-day bars show
    both times ("4:00 PM - 4:00 PM"). 1w is a special case (Nov
    28): numeric dates, the time once (the close time), ':00' dropped,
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
    if o.date() == c.date():
        return "%s - %s" % (o.strftime("%-I:%M %p"),
                            c.strftime("%-I:%M %p"))
    return "%s - %s" % (o.strftime("%-I:%M %p"),
                        c.strftime("%-I:%M %p"))


def resolve_report_bar_btc(close_utc):
    """Most significant timeframe whose bar closes at close_utc (BTC,
    UTC grid, no halts). Returns (timeframe, open_utc, close_utc).

    Hierarchy 1w > 1d > 4h > 1h > 30m. 1w closes Monday 00:00 UTC,
    1d closes 00:00 UTC, 4h closes 00:00/04:00/08:00/12:00/16:00/20:00
    UTC, 1h on the hour, 30m otherwise."""
    if close_utc.weekday() == 0 and close_utc.hour == 0 and close_utc.minute == 0:
        return "1w", close_utc - dt.timedelta(days=7), close_utc
    if close_utc.hour == 0 and close_utc.minute == 0:
        return "1d", close_utc - dt.timedelta(days=1), close_utc
    if close_utc.hour in (0, 4, 8, 12, 16, 20) and close_utc.minute == 0:
        return "4h", close_utc - dt.timedelta(hours=4), close_utc
    if close_utc.minute == 0:
        return "1h", close_utc - dt.timedelta(hours=1), close_utc
    return "30m", close_utc - dt.timedelta(minutes=30), close_utc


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
    symbol = setup["symbol"]
    setup_id = setup.get("id")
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
        for name, a in sorted(extract_anchors(line_cfg).items()):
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
                if round(bar[field], 2) == round(price, 2):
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
    if line is not None:
        r, f, e = check_line(line, line_tf, "entry")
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


def main():
    args = sys.argv[1:]
    if args and args[0] == "--anchor-check":
        if len(args) != 2:
            err("usage: check_setup.py --anchor-check <setup.json>")
        with open(args[1], "r", encoding="utf-8") as f:
            setup = json.load(f)
        sys.exit(anchor_check(setup))
    if len(args) != 1:
        err("usage: check_setup.py <setup.json> [--anchor-check <setup.json>]")
    with open(args[0], "r", encoding="utf-8") as f:
        setup = json.load(f)
    symbol = setup["symbol"]
    target = setup["target"]

    bad = validate_category_review(setup)
    if bad is not None:
        err(bad, setup=setup.get("id"))

    bad = validate_images(setup)
    if bad is not None:
        err(bad, setup=setup.get("id"))

    # Bar source (Dec 2): "spot" (default, unchanged) or "perp" for a
    # setup that declares it with the user's approval. Never inferred.
    try:
        bar_source = bar_source_for(setup)
    except ValueError as e:
        err(str(e), setup=setup.get("id"))
    price_source = "bitunix_" + bar_source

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

    timeframe = (setup.get("timeframe") or "1h").lower()
    if timeframe not in INTERVALS:
        err("trigger timeframe %s not supported (30m, 1h, 4h, 1d, 1w)" % timeframe,
            setup=setup.get("id"))
    _interval, tf_secs = INTERVALS[timeframe]
    # The entry line lives on the LINE timeframe (decoupled, Nov 25);
    # when line_timeframe is absent it defaults to the trigger
    # timeframe (the coupled behavior, unchanged).
    line_tf = (setup.get("line_timeframe") or timeframe).lower()
    if line is not None and line_tf not in INTERVALS:
        err("line timeframe %s not supported (30m, 1h, 4h, 1d, 1w)" % line_tf,
            setup=setup.get("id"))
    _line_interval, line_tf_secs = INTERVALS[line_tf]
    # 1d line rule (Nov 25): a 1d trigger needs a line on 4h or
    # higher. A 1d close breaking a 1h or 30m line is noise; refuse
    # at setup creation, do not evaluate.
    if timeframe == "1d" and line is not None and line_tf in ("30m", "1h"):
        err("1d trigger requires a line on 4h or higher, not %s" % line_tf,
            setup=setup.get("id"))

    exit_cfg = setup.get("exit") or {}
    exit_tf = (exit_cfg.get("timeframe") or timeframe).lower()
    if (exit_cfg.get("price") is not None or exit_cfg.get("line") is not None) \
            and exit_tf not in INTERVALS:
        err("exit timeframe %s not supported (30m, 1h, 4h, 1d, 1w)" % exit_tf,
            setup=setup.get("id"))

    # --- Trigger evaluation (line, on the trigger timeframe) ---
    # A market-entry setup has no line, and a limit-entry setup has
    # no line either: there is no trigger to evaluate, but the exit
    # (if any) is still evaluated below, so the checker fetches the
    # bars and reports no_trigger instead of erroring. This mirrors
    # the IBKR checker.
    try:
        bars = fetch_bars(symbol, timeframe, bar_source, limit=10)
    except Exception as e:
        err("bitunix %s unreachable: %s" % (bar_source, e), setup=setup.get("id"))
    if not bars:
        err("no closed %s bars returned" % bar_source, setup=setup.get("id"))
    last = bars[0]  # newest first = last closed bar
    last_closed_start, close = last["open_utc"], last["close"]
    # Close instant for the report Bar line (the trigger bar's close;
    # the exit bar's close overrides it below when there is an exit).
    trigger_close_dt = last_closed_start + dt.timedelta(seconds=tf_secs)
    exit_close_dt = None
    # Candidate bars for the trigger evaluation (option a, Nov 26): the
    # creation-time bar first (when this is the first run and it differs
    # from the newest bar), then the newest bar. The trigger is evaluated
    # on each in order; the first one that triggers (or is past-target)
    # wins. When there is no creation bar, this is just the newest bar
    # (the previous behavior, unchanged).
    _cb = creation_bar(setup, bars, tf_secs)
    candidates = []
    if _cb is not None and _cb[0] != last_closed_start:
        candidates.append(_cb)
    candidates.append((last_closed_start, close))

    try:
        now_price = last_price_for_source(symbol, bar_source)
    except Exception as e:
        err("bitunix %s last_price unreachable: %s" % (bar_source, e),
            setup=setup.get("id"))

    direction = (setup.get("direction") or "long").lower()
    if line is None and trigger_price is None:
        note = ("limit-price entry; no trigger to evaluate"
                if limit_price is not None
                else "no line; market-entry setup")
        out = {
            "status": "no_trigger",
            "note": note,
            "setup": setup.get("id"),
            "price_source": price_source,
            "timeframe": timeframe,
            "closed_bar_utc": last_closed_start.strftime("%Y-%m-%d %H:%M"),
            "close": close,
            "now_price": now_price,
            "bar": bar_identity(last, timeframe, tf_secs),
            "bars": [{"open_utc": b["open_utc"].strftime("%Y-%m-%dT%H:%M:%SZ"),
                      "close": b["close"]} for b in bars[:3]],
            "watermark": {
                "trigger": watermark_status(setup, timeframe, last_closed_start),
            },
        }
    elif trigger_price is not None:
        # Close-based price entry (Nov 25): enter long on a bar
        # close above trigger_price, short on a close below it.
        # Evaluates the candidate bars in order (creation-time bar first
        # when present, then the newest bar). Past-target applies, same
        # as a line trigger. Crypto is 24/7, so the market-close rule
        # never applies.
        status = "no_trigger"
        eval_open, eval_close = last_closed_start, close
        for cand_open, cand_close in candidates:
            gap = cand_close - trigger_price
            if direction == "short":
                if target is not None and cand_close < trigger_price and cand_close <= target:
                    status = "past_target"
                elif cand_close < trigger_price:
                    status = "trigger"
                else:
                    status = "no_trigger"
            else:
                if target is not None and cand_close > trigger_price and cand_close >= target:
                    status = "past_target"
                elif cand_close > trigger_price:
                    status = "trigger"
                else:
                    status = "no_trigger"
            if status != "no_trigger":
                eval_open, eval_close = cand_open, cand_close
                break
        else:
            # No candidate triggered; the output refers to the newest bar.
            eval_open, eval_close = last_closed_start, close
        gap = eval_close - trigger_price
        # The evaluated bar is the trigger bar for the report Bar line
        # (and for the output's close/closed_bar_utc, which the monitor
        # uses as the placement-guard price). The local `close` /
        # `last_closed_start` stay on the newest bar: the exit evaluation
        # below and the trigger watermark both use the newest bar, so a
        # creation-bar trigger does not shift them.
        trigger_close_dt = eval_open + dt.timedelta(seconds=tf_secs)
        out = {
            "status": status,
            "setup": setup.get("id"),
            "price_source": price_source,
            "timeframe": timeframe,
            "closed_bar_utc": eval_open.strftime("%Y-%m-%d %H:%M"),
            "close": eval_close,
            "trigger_price": trigger_price,
            "gap": gap,
            "target": target,
            "now_price": now_price,
            "bar": bar_identity(last, timeframe, tf_secs),
            "bars": [{"open_utc": b["open_utc"].strftime("%Y-%m-%dT%H:%M:%SZ"),
                      "close": b["close"]} for b in bars[:3]],
            "watermark": {
                "trigger": watermark_status(setup, timeframe, last_closed_start),
            },
        }
    else:
        a2 = line["anchor2"]
        a2_time = dt.datetime.strptime(a2["time_utc"], "%Y-%m-%d %H:%M")
        a2_time = a2_time.replace(tzinfo=dt.timezone.utc)
        slope = line["log_slope_per_bar"]

        def line_value_at(bar_open):
            """The ray value at a bar's close (the trigger level for a
            close-based line trigger). Coupled: the bar's open indexes
            the line. Decoupled: the bar's close instant indexes it."""
            if line_tf == timeframe:
                bars_n = (bar_open - a2_time).total_seconds() / tf_secs
                return float(a2["price"]) * math.exp(slope * bars_n)
            bar_close = bar_open + dt.timedelta(seconds=tf_secs)
            bars_n = (bar_close - a2_time).total_seconds() / line_tf_secs
            return float(a2["price"]) * math.exp(slope * bars_n)

        # Line value at the forming bar's open (last closed open + one
        # interval) / the ray value right now. Unchanged; the forming
        # bar is always the newest one, not the evaluated candidate.
        if line_tf == timeframe:
            forming_start = last_closed_start + dt.timedelta(seconds=tf_secs)
            forming_bars = (forming_start - a2_time).total_seconds() / tf_secs
            forming_line = float(a2["price"]) * math.exp(slope * forming_bars)
        else:
            now_dt = dt.datetime.now(dt.timezone.utc)
            forming_bars = (now_dt - a2_time).total_seconds() / line_tf_secs
            forming_line = float(a2["price"]) * math.exp(slope * forming_bars)

        # Evaluate the candidate bars in order (creation-time bar first
        # when present, then the newest bar). The first one that triggers
        # (or is past-target) wins; otherwise the output refers to the
        # newest bar. The local `close` / `last_closed_start` stay on
        # the newest bar (exit evaluation and trigger watermark below).
        status = "no_trigger"
        eval_open, eval_close = last_closed_start, close
        line_value = line_value_at(last_closed_start)
        for cand_open, cand_close in candidates:
            cand_line = line_value_at(cand_open)
            if direction == "short":
                if target is not None and cand_close < cand_line and cand_close <= target:
                    status = "past_target"
                elif cand_close < cand_line:
                    status = "trigger"
                else:
                    status = "no_trigger"
            else:
                if target is not None and cand_close > cand_line and cand_close >= target:
                    status = "past_target"
                elif cand_close > cand_line:
                    status = "trigger"
                else:
                    status = "no_trigger"
            if status != "no_trigger":
                eval_open, eval_close = cand_open, cand_close
                line_value = cand_line
                break
        gap = eval_close - line_value
        trigger_close_dt = eval_open + dt.timedelta(seconds=tf_secs)

        out = {
            "status": status,
            "setup": setup.get("id"),
            "price_source": price_source,
            "timeframe": timeframe,
            "closed_bar_utc": eval_open.strftime("%Y-%m-%d %H:%M"),
            "close": eval_close,
            "line": round(line_value, 1),
            "gap": round(gap, 1),
            "target": target,
            "now_price": now_price,
            "forming_bar_line": round(forming_line, 1),
            "bar": bar_identity(last, timeframe, tf_secs),
            "bars": [{"open_utc": b["open_utc"].strftime("%Y-%m-%dT%H:%M:%SZ"),
                      "close": b["close"]} for b in bars[:3]],
            "watermark": {
                "trigger": watermark_status(setup, timeframe, last_closed_start),
            },
        }

    # --- Exit evaluation (price level or line, on the exit timeframe) ---
    # `exit` has EITHER a `price` (existing) OR a `line` (new). Never both.
    if exit_cfg.get("price") is not None and exit_cfg.get("line") is not None:
        err("exit has both price and line; never both", setup=setup.get("id"))
    if exit_cfg.get("price") is not None or exit_cfg.get("line") is not None:
        out["exit_timeframe"] = exit_tf
        if exit_tf == timeframe:
            exit_close = close
            exit_bar = last_closed_start
            exit_bars = bars
        else:
            _e_interval, e_secs = INTERVALS[exit_tf]
            try:
                e_bars = fetch_bars(symbol, exit_tf, bar_source, limit=10)
            except Exception as e:
                err("bitunix %s unreachable (exit): %s" % (bar_source, e),
                    setup=setup.get("id"))
            if not e_bars:
                err("no closed %s bars returned (exit)" % bar_source,
                    setup=setup.get("id"))
            exit_bar, exit_close = e_bars[0]["open_utc"], e_bars[0]["close"]
            exit_bars = e_bars
        out["exit_bar_utc"] = exit_bar.strftime("%Y-%m-%d %H:%M")
        out["exit_close"] = exit_close
        # Exit bar's close instant for the report Bar line.
        _exit_secs = tf_secs if exit_tf == timeframe else INTERVALS[exit_tf][1]
        exit_close_dt = exit_bar + dt.timedelta(seconds=_exit_secs)
        # Watermark for the exit timeframe, plus missed bars to walk.
        wm = watermark_status(setup, exit_tf, exit_bar)
        out["watermark"]["exit"] = wm
        stored = wm["stored"]
        if stored:
            stored_dt = dt.datetime.fromisoformat(stored.replace("Z", "+00:00"))
            missed = [{"open_utc": b["open_utc"].strftime("%Y-%m-%dT%H:%M:%SZ"),
                       "close": b["close"]}
                      for b in reversed(exit_bars) if b["open_utc"] > stored_dt]
            out["missed_bars"] = missed
        else:
            missed = [{"open_utc": exit_bar.strftime("%Y-%m-%dT%H:%M:%SZ"),
                       "close": exit_close}]
            out["missed_bars"] = missed
        if exit_cfg.get("price") is not None:
            exit_price = float(exit_cfg["price"])
            out["exit_price"] = exit_price
            # Walk the missed bars in order (Nov 25 fix): the exit
            # fires on the FIRST missed bar whose close is beyond
            # the level, not only on the last closed bar. Before
            # this fix the price exit checked only the last bar.
            def price_hit(b):
                return (b["close"] > exit_price if direction == "short"
                        else b["close"] < exit_price)
            hit = next((b for b in missed if price_hit(b)), None)
            out["exit_hit"] = hit is not None
            if hit is not None:
                # The first hit bar is the exit bar; report it (and
                # its close instant, for the report Bar line).
                hit_dt = dt.datetime.fromisoformat(
                    hit["open_utc"].replace("Z", "+00:00"))
                out["exit_bar_utc"] = hit_dt.strftime("%Y-%m-%d %H:%M")
                out["exit_close"] = hit["close"]
                _hit_secs = (tf_secs if exit_tf == timeframe
                             else INTERVALS[exit_tf][1])
                exit_close_dt = hit_dt + dt.timedelta(seconds=_hit_secs)
        else:
            # Line exit: same line math as the trigger, per bar of the
            # EXIT timeframe. Walk the missed bars in order; long hits
            # on a close below the line, short on a close above it.
            exit_line_cfg = exit_cfg["line"]
            a2 = exit_line_cfg["anchor2"]
            a2_time = dt.datetime.strptime(a2["time_utc"], "%Y-%m-%d %H:%M")
            a2_time = a2_time.replace(tzinfo=dt.timezone.utc)
            slope = exit_line_cfg["log_slope_per_bar"]
            _e_interval, e_secs = INTERVALS[exit_tf]

            def exit_line_at(open_dt):
                bars_n = (open_dt - a2_time).total_seconds() / e_secs
                return float(a2["price"]) * math.exp(slope * bars_n)

            def line_hit(b):
                open_dt = dt.datetime.fromisoformat(
                    b["open_utc"].replace("Z", "+00:00"))
                lv = exit_line_at(open_dt)
                return b["close"] > lv if direction == "short" else b["close"] < lv

            out["exit_hit"] = any(line_hit(b) for b in missed)
            out["exit_line"] = round(exit_line_at(exit_bar), 1)

    # Report Bar line: the most significant timeframe whose bar closed
    # at the bar this block is about (the exit bar when there is one,
    # else the trigger bar). The monitor renders it as
    # "Bar: {timeframe}, {window} PT". The exit evaluation above is
    # untouched; only this label changes.
    report_dt = exit_close_dt if exit_close_dt is not None else trigger_close_dt
    if report_dt is not None:
        r_tf, r_open, r_close = resolve_report_bar_btc(report_dt)
        out["report_bar"] = {
            "timeframe": r_tf,
            "window": format_report_window(r_open, r_close, r_tf),
        }

    print(json.dumps(out))


if __name__ == "__main__":
    main()
