#!/usr/bin/env python3
"""Instrument abstraction for the trading core (Dec 10, 2026).

An Instrument encapsulates everything the checkers and the monitor need
to know about a tradable market, so they ask the instrument instead of
branching on the venue string:

- venue / symbol / bar_source
- the bar grid (current_bar_open, bar_close) and the day close
- the session (is_in_session)
- bar fetching (fetch_bars, last_price) and symbol resolution
- tick size, supported close-trigger timeframes, units, labels
- the path of the instrument's checker script

Two concrete instruments:

- CryptoInstrument (venue "bitunix"): 24/7 on a fixed UTC grid
  (30m/1h/4h/1d epoch-aligned, 1d closes 00:00 UTC, 1w closes Monday
  00:00 UTC). Bars from Bitunix spot (default) or perp (a setup that
  declares bar_source "perp"); symbol resolves directly; units USDT.
- CMEInstrument (venue "ibkr", CME futures such as MES): ET session
  grid anchored to the 18:00 ET session start (4h buckets at 18/22/2/
  6/10/14 ET, aggregated from 1h bars because native bar=4h does not
  align); the 1d close is the SETTLEMENT (MES 16:00 ET), not the 17:00
  ET session end; 1w is not built; symbol resolves via
  resolve_front_month to (conid, multiplier); units paper.

Stocks are NOT built: dispatch is by instrument_class (legacy files
without one infer the class from venue), and instrument_for refuses
us_equity/us_option explicitly, mismatched venue+class pairs, and an
IBKR symbol that is not a known CME future rather than mis-resolving
any of them.

Execution (signer, gateway orders, positions, TP/SL) is NOT here: that
is the future Broker abstraction. A future pipeline of sequential entry
conditions also builds on this module; nothing here merges entry types.

Network I/O is injectable. The HTTP/gateway functions take the JSON
getter as a parameter, and each instrument takes a `feed` (any object
with the bar/price functions, e.g. a checker module) so a checker can
route its fetches through the instrument while its own module-level
functions stay patchable by tests. Standard library only.

Import: both checkers (run as standalone subprocesses) and the monitor
insert this directory into sys.path, derived from their own __file__,
then `import instrument`.
"""
import datetime as dt
import gzip
import json
import math
import os
import http.client
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_FLOOR
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
UTC = dt.timezone.utc

LIB_DIR = os.path.dirname(os.path.abspath(__file__))


class InstrumentError(ValueError):
    """An unresolvable setup: unknown venue, unsupported bar_source, or
    an IBKR symbol that is not a CME future. A ValueError, so callers
    that catch ValueError (the checkers' bar_source refusal) keep
    working; the monitor converts it to its SetupError."""


# --- Price rounding ----------------------------------------------------------

def price_decimals(price, base_decimals):
    """Decimals for rounding `price` (audit item 8).

    At or above $0.01 this is exactly `base_decimals`, preserving the
    historical behavior for every price the system trades today
    (line-limit prices at 4 decimals, anchors at 2). Below $0.01 it
    adds one decimal per order of magnitude:
    ``ceil(-log10(abs(price))) + base_decimals``. For example a
    line-limit price keeps 4 decimals at $0.01 and above, then 7 at
    $0.009, 8 at $0.00015/$0.000123, and 9 at $0.00005, so a sub-cent
    price keeps meaningful precision instead of collapsing to 0.0 or
    jumping by a large fraction of itself.
    """
    magnitude = abs(float(price))
    if magnitude == 0 or magnitude >= 0.01:
        return base_decimals
    return max(base_decimals + 1,
               math.ceil(-math.log10(magnitude)) + base_decimals)


def round_price(price, base_decimals):
    """Round `price` with the magnitude-aware rule in price_decimals."""
    return round(float(price), price_decimals(price, base_decimals))


def prices_match(a, b, base_decimals):
    """True when two prices agree at the precision appropriate to the
    smaller nonzero magnitude. Two prices at/above $0.01 use exactly
    `base_decimals` (the historical anchor comparison); a sub-cent
    price is compared with the extra decimals from price_decimals, so
    distinct sub-cent values no longer both round to 0.0 and match."""
    magnitudes = [abs(float(v)) for v in (a, b) if float(v) != 0]
    decimals = (price_decimals(min(magnitudes), base_decimals)
                if magnitudes else base_decimals)
    return round(float(a), decimals) == round(float(b), decimals)


# --- Checker paths ---------------------------------------------------------

def _checker_path(venue):
    """Path of the venue's checker script, derived from this file's
    location (never a hard-coded absolute path). The repo root is the
    parent of lib/; the checker is <root>/<venue>/check_setup.py."""
    return os.path.join(os.path.dirname(LIB_DIR), venue, "check_setup.py")


# --- Bitunix public market data (crypto) -----------------------------------

SPOT_HOST = "https://openapi.bitunix.com"
FAPI_HOST = "https://fapi.bitunix.com"

# Timeframe (lowercased) -> (spot interval param, seconds per bar).
INTERVALS = {
    "30m": ("30", 1800),
    "1h": ("60", 3600),
    "4h": ("240", 14400),
    "1d": ("D", 86400),
    "1w": ("W", 604800),
}

# Timeframe (lowercased) -> fapi kline interval param (strings; the spot
# numeric minutes return empty data on the fapi host).
PERP_INTERVALS = {
    "30m": "30m",
    "1h": "1h",
    "4h": "4h",
    "1d": "1d",
    "1w": "1w",
}

BAR_SOURCES = ("spot", "perp")


# One exponential-backoff policy shape (Tony Dec 22, 2026:
# reuse the existing retry policy, do not invent numbers).
# The health stale-probe retries the full ladder
# (lib/health.py STALE_PROBE_RETRY_DELAYS); a single fetch
# retries only the first three rungs, then the feed-down
# ERROR + 5m retry layer takes over unchanged.
BACKOFF_DELAYS = (2, 4, 8, 16, 32)
FETCH_RETRY_DELAYS = BACKOFF_DELAYS[:3]


def _fetch_retry_sleep(seconds):
    """Sleep between fetch retries; named so tests patch it."""
    time.sleep(seconds)


def _decode_json_body(body, encoding=None):
    if encoding and "gzip" in encoding.lower():
        body = gzip.decompress(body)
    return json.loads(body)


def _salvage_json(partial):
    """Complete JSON whose chunked terminator was lost (Dec 23,
    2026 probes: IncompleteRead partials were whole payloads).
    Try plain, then gzip; truncated payloads raise and retry.
    Downstream code/shape checks still gate salvaged data."""
    try:
        return json.loads(partial)
    except Exception:
        return _decode_json_body(partial, "gzip")


def _is_cloudflare_challenge(e):
    if e.code != 403:
        return False
    headers = e.headers or {}
    server = str(headers.get("Server", "")).lower()
    if "cloudflare" in server or headers.get("CF-RAY"):
        # Challenge pages are HTML; a JSON 403 is a real refusal.
        ctype = str(headers.get("Content-Type", "")).lower()
        if "html" in ctype:
            return True
    try:
        body = e.read() or b""
    except Exception:
        body = b""
    text = body[:8192].lower()
    return b"just a moment" in text or b"challenge-platform" in text


def http_get_json(url):
    # Bitunix spot host (Cloudflare, chunked) drops urllib's
    # identity-encoding fingerprint through rotating egress
    # (Dec 22-23, 2026: ~25% usable). gzip+Accept, salvage
    # complete JSON from IncompleteRead, retry Cloudflare
    # challenge 403 (new egress exit) on the shared rungs.
    # Other HTTP status and bad payload never retry.
    for attempt in range(1, len(FETCH_RETRY_DELAYS) + 2):
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0",
            "Accept": "application/json",
            "Accept-Encoding": "gzip"})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                headers = getattr(r, "headers", None) or {}
                return _decode_json_body(
                    r.read(), headers.get("Content-Encoding"))
        except http.client.IncompleteRead as e:
            try:
                return _salvage_json(e.partial)
            except Exception:
                err = e
            if attempt > len(FETCH_RETRY_DELAYS):
                raise RuntimeError(
                    "%s (after %d attempts)"
                    % (err, attempt)) from err
            _fetch_retry_sleep(FETCH_RETRY_DELAYS[attempt - 1])
        except urllib.error.HTTPError as e:
            if not _is_cloudflare_challenge(e):
                raise
            if attempt > len(FETCH_RETRY_DELAYS):
                raise RuntimeError(
                    "%s (after %d attempts)"
                    % (e, attempt)) from e
            _fetch_retry_sleep(FETCH_RETRY_DELAYS[attempt - 1])
        except (http.client.RemoteDisconnected,
                ConnectionResetError, urllib.error.URLError) as e:
            if attempt > len(FETCH_RETRY_DELAYS):
                raise RuntimeError(
                    "%s (after %d attempts)"
                    % (e, attempt)) from e
            _fetch_retry_sleep(FETCH_RETRY_DELAYS[attempt - 1])


def _crypto_grid_open(open_utc, timeframe):
    """True when `open_utc` sits exactly on the crypto UTC grid for
    `timeframe` (30m/1h/4h/1d epoch-aligned, 1w Monday 00:00 UTC)."""
    if open_utc.tzinfo is None:
        return False
    u = open_utc.astimezone(UTC)
    if u.second or u.microsecond:
        return False
    if timeframe == "1w":
        return u.weekday() == 0 and u.hour == 0 and u.minute == 0
    secs = INTERVALS[timeframe][1]
    return int(u.timestamp()) % secs == 0


def normalize_crypto_bars(bars, timeframe, now=None, source="crypto"):
    """Deterministic bar contract for Bitunix spot/perp series
    (ADR-0031): CLOSED bars only, newest first.

    The endpoints claim closed-only newest-first, but order and
    identity are load-bearing (line math counts bars; bars[0] is the
    newest closed bar), so nothing is trusted silently:
    - a forming bar (close still in the future) is dropped, never
      evaluated as closed (the CME fetch_* pattern);
    - rows are sorted newest-first, so an ascending payload
      normalizes instead of inverting newest/oldest;
    - duplicate opens dedupe only when OHLC is identical; a
      conflicting duplicate is silently-wrong data and raises;
    - an off-grid open raises (a shifted grid would shift every
      line/watermark derived from it);
    - non-finite or non-positive OHLC raises.
    Gaps are NOT refused here (bounded/historical fetches may span
    them); the checker's contiguity check refuses gaps where line
    math counts consecutive bars."""
    now = now or dt.datetime.now(UTC)
    secs = INTERVALS[timeframe][1]
    by_open = {}
    for b in bars or []:
        if not isinstance(b, dict) or b.get("open_utc") is None:
            raise RuntimeError(
                "%s %s bar has no open_utc: %r; refusing to guess "
                "its identity" % (source, timeframe, b))
        open_utc = b["open_utc"]
        if open_utc.tzinfo is None:
            raise RuntimeError(
                "%s %s bar open %r is naive; refusing to guess its "
                "timezone" % (source, timeframe, open_utc))
        open_utc = open_utc.astimezone(UTC)
        if not _crypto_grid_open(open_utc, timeframe):
            raise RuntimeError(
                "%s %s bar open %s is off the UTC grid; refusing "
                "to evaluate a shifted series"
                % (source, timeframe,
                   open_utc.strftime("%Y-%m-%dT%H:%M:%SZ")))
        try:
            ohlc = tuple(float(b[k]) for k in
                         ("open", "high", "low", "close"))
        except (KeyError, TypeError, ValueError):
            raise RuntimeError(
                "%s %s bar at %s has unusable OHLC: %r"
                % (source, timeframe,
                   open_utc.strftime("%Y-%m-%dT%H:%M:%SZ"), b))
        if not all(math.isfinite(v) and v > 0 for v in ohlc):
            raise RuntimeError(
                "%s %s bar at %s has non-finite/non-positive OHLC "
                "%r; refusing to evaluate it"
                % (source, timeframe,
                   open_utc.strftime("%Y-%m-%dT%H:%M:%SZ"), ohlc))
        if open_utc + dt.timedelta(seconds=secs) > now:
            continue  # forming: never a closed bar
        bar = {"open_utc": open_utc, "open": ohlc[0], "high": ohlc[1],
               "low": ohlc[2], "close": ohlc[3]}
        prev = by_open.get(open_utc)
        if prev is not None and prev != bar:
            raise RuntimeError(
                "%s %s duplicate bar at %s with conflicting OHLC "
                "(%r vs %r); refusing to pick one silently"
                % (source, timeframe,
                   open_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                   prev, bar))
        by_open[open_utc] = bar
    return [by_open[o] for o in sorted(by_open, reverse=True)]


def spot_bars(symbol, timeframe, limit=10, end_time_s=None,
              get=http_get_json, now=None):
    """Last closed spot bars (open_utc datetime, OHLC floats), newest
    first. Spot: numeric-minute interval, `ts` ISO open, endTime in
    seconds, code is the string "0". The parsed series passes
    normalize_crypto_bars (closed-only, sorted, deduped, grid-checked)
    before any caller sees it."""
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
    return normalize_crypto_bars(bars, timeframe, now=now,
                                 source="bitunix spot")


def spot_last_price(symbol, get=http_get_json):
    d = get("%s/api/spot/v1/market/last_price?symbol=%s" % (SPOT_HOST, symbol))
    if d.get("code") != "0":
        raise RuntimeError("spot last_price error: %s" % json.dumps(d)[:300])
    return float(d["data"])


def perp_bars(symbol, timeframe, limit=10, end_time_s=None,
              get=http_get_json, now=None):
    """Last closed perp bars, same shape as spot_bars, newest first.
    Fapi: string interval, `time` ms open, endTime in ms (converted
    from seconds), code is the integer 0. Normalized exactly like
    spot (normalize_crypto_bars)."""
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
        t = dt.datetime.fromtimestamp(int(b["time"]) / 1000, tz=UTC)
        bars.append({
            "open_utc": t,
            "open": float(b["open"]),
            "high": float(b["high"]),
            "low": float(b["low"]),
            "close": float(b["close"]),
        })
    return normalize_crypto_bars(bars, timeframe, now=now,
                                 source="bitunix perp")


_QUOTE_PRECISION_CACHE = {}


def quote_precision(symbol, get=http_get_json):
    """The symbol's quotePrecision (price decimals) from Bitunix
    trading_pairs, cached per process. Fail loud: an unreadable or
    missing precision raises, never a guessed default (Dec 15, 2026:
    a universal 4-decimal line-limit price, 41.4198, was rejected by
    the venue because LTCUSDT quotePrecision is 2; BTCUSDT is 1,
    XRPUSDT is 4)."""
    if symbol in _QUOTE_PRECISION_CACHE:
        return _QUOTE_PRECISION_CACHE[symbol]
    d = get("%s/api/v1/futures/market/trading_pairs?symbols=%s"
            % (FAPI_HOST, symbol))
    if str(d.get("code")) != "0":
        raise RuntimeError("trading_pairs error: %s"
                           % json.dumps(d)[:300])
    for row in d.get("data") or []:
        if isinstance(row, dict) and row.get("symbol") == symbol:
            try:
                precision = int(row["quotePrecision"])
            except (KeyError, TypeError, ValueError):
                break
            if precision < 0:
                break
            _QUOTE_PRECISION_CACHE[symbol] = precision
            return precision
    raise RuntimeError("trading_pairs: no quotePrecision for %s"
                       % symbol)


# --- User-stated price tick rounding (Dec 20, 2026) -------------------------
#
# Tony's rule, superseding "user-stated prices are exact levels and
# are not rounded": a user-stated plain limit / TP / SL price that
# sits off the venue tick grid rounds to the grid on the favorable
# side, at most one tick, never worse across the stated level.
# Buy-side prices floor, sell-side prices ceil:
#   plain limit  long=buy floor    short=sell ceil
#   TP           long=sell ceil    short=buy floor
#   SL           long=sell ceil    short=buy floor
# (Dec 19, 2026: a BTC long TP stated 47442.56, tick 0.1 at
# quotePrecision 1, places and stores 47442.6.) Computed line-limit
# prices are unchanged: nearest quotePrecision in the checker
# (PR #52). Close-based levels (trigger_price, exit.price, line
# anchors) are not order prices and are never tick-rounded.
#
# Normalization happens in the create/edit CLIs, so the stored
# setup equals the placed price and reconcile never drifts. There
# is deliberately no broker/monitor backstop for a legacy off-tick
# file: rounding at placement without rewriting the file would
# make the venue level disagree with the file every reconcile,
# pending_op fragment, placement guard, and close classification
# reads. A legacy off-tick level is fixed by editing it through
# the edit CLI, which normalizes and moves the resting order.

STATED_PRICE_FIELDS = ("limit_price", "target", "stop")


class StatedPriceError(ValueError):
    """A stated price cannot be tick-rounded safely: unknown tick,
    unreadable precision, a move over one tick, or a placed price
    that is not positive. `field` names the setup field at fault;
    callers refuse loudly and ask, never guess."""

    def __init__(self, field, message):
        super().__init__(message)
        self.field = field


def _price_decimal(field, value):
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise StatedPriceError(
            field, "%s stated price %r is not a number; refusing "
            "to tick-round it" % (field, value))
    if not number.is_finite() or number <= 0:
        raise StatedPriceError(
            field, "%s stated price %r is not a positive finite "
            "price; refusing to tick-round it" % (field, value))
    return number


def _format_decimal(number):
    """Plain decimal text without exponent or trailing zeros, for
    error messages (47442.6, 0.1, 0.25)."""
    return format(number.normalize(), "f")


def check_tick_move(field, stated, placed, tick):
    """The one-tick guard: a favorable grid move is mathematically
    under one tick on a true tick grid, so this is defensive. It
    exists so a wrong tick source or grid assumption fails loud,
    naming the stated price, the tick, and the would-be placed
    price, instead of silently moving Tony's level further."""
    stated_d = _price_decimal(field, stated)
    placed_d = Decimal(str(placed))
    tick_d = Decimal(str(tick))
    if abs(placed_d - stated_d) > tick_d:
        raise StatedPriceError(
            field,
            "%s stated %s would move to %s, more than one tick "
            "(%s); refusing, ask Tony for the intended price"
            % (field, _format_decimal(stated_d),
               _format_decimal(placed_d), _format_decimal(tick_d)))


def round_stated_price(field, stated, tick, side):
    """Round one stated order price to the tick grid on the
    favorable side: buy floors, sell ceils, so the placed price
    is never worse across the stated level. Returns a float.
    Decimal math throughout: 47442.56 at tick 0.1 is exactly
    47442.6, never a binary-float neighbour."""
    if side not in ("buy", "sell"):
        raise StatedPriceError(
            field, "%s tick-rounding side %r is not buy|sell; "
            "refusing to guess" % (field, side))
    stated_d = _price_decimal(field, stated)
    try:
        tick_d = Decimal(str(tick))
    except (InvalidOperation, ValueError):
        tick_d = Decimal(0)
    if not tick_d.is_finite() or tick_d <= 0:
        raise StatedPriceError(
            field, "tick %r for %s is not a positive number; "
            "refusing to guess the venue tick" % (tick, field))
    rounding = ROUND_FLOOR if side == "buy" else ROUND_CEILING
    units = stated_d / tick_d
    placed = (units.to_integral_value(rounding=rounding) * tick_d)
    check_tick_move(field, stated_d, placed, tick_d)
    if placed <= 0:
        raise StatedPriceError(
            field,
            "%s stated %s would place at %s on tick %s, not a "
            "positive price; refusing, ask Tony for the intended "
            "price" % (field, _format_decimal(stated_d),
                       _format_decimal(placed),
                       _format_decimal(tick_d)))
    return float(placed)


def stated_price_side(field, direction):
    """Which side of the market a stated price rests on: a plain
    limit opens (long buys, short sells); TP/SL close (long
    sells, short buys)."""
    long = direction == "long"
    if field == "limit_price":
        return "buy" if long else "sell"
    return "sell" if long else "buy"


def _stated_tick(setup, fields, quote_precision_fn=None):
    """The venue tick (Decimal) for the stated prices in `fields`,
    or None when no lookup is needed. Bitunix: tick is
    10^-quotePrecision (cached, fail-loud); an all-integral set of
    stated prices sits on every decimal tick grid
    (quotePrecision >= 0 is enforced by quote_precision), so it
    needs no lookup and never fails on a trading_pairs outage.
    IBKR: the known CME instrument tick; an unknown symbol fails
    loud rather than guessing (paused paths included: a file-only
    edit still stores the placed price)."""
    venue = setup.get("venue")
    symbol = setup.get("symbol")
    if venue == "bitunix":
        values = [_price_decimal(f, setup[f]) for f in fields]
        if all(v == v.to_integral_value() for v in values):
            return None
        fn = quote_precision_fn or quote_precision
        try:
            precision = fn(symbol)
        except Exception as e:
            raise StatedPriceError(
                fields[0],
                "cannot read quotePrecision for %s (%s); refusing "
                "to guess the tick for stated %s"
                % (symbol, e, "/".join(fields)))
        if not isinstance(precision, int) \
                or isinstance(precision, bool) or precision < 0:
            raise StatedPriceError(
                fields[0],
                "quotePrecision %r for %s is not a non-negative "
                "integer; refusing to guess the tick for stated %s"
                % (precision, symbol, "/".join(fields)))
        return Decimal(1).scaleb(-precision)
    if venue == "ibkr":
        spec = CME_FUTURES.get(symbol)
        if spec is None:
            raise StatedPriceError(
                fields[0],
                "no known tick for IBKR symbol %r; refusing to "
                "guess the tick for stated %s (known: %s)"
                % (symbol, "/".join(fields),
                   ", ".join(sorted(CME_FUTURES))))
        return Decimal(str(spec["tick_size"]))
    raise StatedPriceError(
        fields[0],
        "no known tick for venue %r; refusing to guess the tick "
        "for stated %s" % (venue, "/".join(fields)))


def normalize_stated_prices(setup, fields=None,
                            quote_precision_fn=None):
    """Tick-round the stated plain limit / TP / SL prices named
    in `fields` (default: every such field present in `setup`)
    in place, favorable side per field and direction. Only
    numeric positive values are touched; anything else is left
    for schema validation to name. Returns the adjustments
    [{field, stated, placed, tick}] for prices that moved, in
    field order; an on-tick price is stored exactly as stated.
    Raises StatedPriceError (nothing is mutated) when the tick
    is unknown/unreadable or a move would exceed one tick."""
    if fields is None:
        fields = [f for f in STATED_PRICE_FIELDS
                  if setup.get(f) is not None]
    fields = [f for f in fields
              if isinstance(setup.get(f), (int, float))
              and not isinstance(setup.get(f), bool)
              and math.isfinite(setup[f]) and setup[f] > 0]
    if not fields:
        return []
    direction = str(setup.get("direction") or "").lower()
    if direction not in ("long", "short"):
        raise StatedPriceError(
            fields[0],
            "direction %r is not long|short; refusing to guess "
            "the favorable side for stated %s"
            % (setup.get("direction"), "/".join(fields)))
    tick = _stated_tick(setup, fields, quote_precision_fn)
    if tick is None:
        return []
    # Compute every placed price before mutating any field, so a
    # refusal leaves the setup exactly as stated.
    placed = {}
    adjustments = []
    for field in fields:
        value = round_stated_price(
            field, setup[field], tick,
            stated_price_side(field, direction))
        placed[field] = value
        if value != float(setup[field]):
            adjustments.append({
                "field": field, "stated": setup[field],
                "placed": value, "tick": float(tick)})
    for field, value in placed.items():
        setup[field] = value
    return adjustments


def mock_quote_precision_fn(pairs):
    """Testing-only precision source for the create/edit CLIs'
    --mock-quote-precision SYMBOL=DECIMALS flags (repeatable):
    returns a quote_precision(symbol) callable over the given
    map, raising for an unlisted symbol exactly like the real
    fail-loud source. Tests never hit the network for a tick."""
    precisions = {}
    for pair in pairs or []:
        symbol, sep, decimals = str(pair).partition("=")
        if not sep or not symbol:
            raise ValueError(
                "--mock-quote-precision needs SYMBOL=DECIMALS, "
                "got %r" % (pair,))
        precisions[symbol] = int(decimals)

    def fn(symbol):
        if symbol not in precisions:
            raise RuntimeError(
                "trading_pairs: no quotePrecision for %s (mock)"
                % symbol)
        return precisions[symbol]

    return fn


def perp_last_price(symbol, get=http_get_json):
    """Last perp price from the fapi tickers endpoint (returns ALL
    symbols; filtered locally)."""
    d = get("%s/api/v1/futures/market/tickers" % FAPI_HOST)
    if d.get("code") != 0:
        raise RuntimeError("perp tickers error: %s" % json.dumps(d)[:300])
    for row in d.get("data") or []:
        if row.get("symbol") == symbol:
            return float(row["lastPrice"])
    raise RuntimeError("perp tickers: no row for %s" % symbol)


def bar_source_for(setup):
    """The setup's declared bar source: "spot" (default) or "perp".
    Anything else errors loudly; never inferred from the symbol."""
    src = setup.get("bar_source") or "spot"
    if src not in BAR_SOURCES:
        raise InstrumentError(
            "bar_source %r not supported (spot, perp)" % src)
    return src


class _DefaultCryptoFeed:
    """Live Bitunix public endpoints (used when no feed is injected)."""
    spot_bars = staticmethod(spot_bars)
    perp_bars = staticmethod(perp_bars)
    spot_last_price = staticmethod(spot_last_price)
    perp_last_price = staticmethod(perp_last_price)
    quote_precision = staticmethod(quote_precision)


# --- IBKR gateway market data (CME futures) --------------------------------

GATEWAY = "https://localhost:5000/v1/portal"


def gateway_get(path):
    """GET a gateway path over SSH to hobby-vm. Returns parsed JSON.
    Raises RuntimeError on SSH failure, non-JSON output, or a gateway
    error body (a 401 returns an empty body, reported as such)."""
    url = GATEWAY + path
    cmd = ["ssh", "-F", os.path.expanduser("~/.ssh/config"),
           "-o", "ConnectTimeout=15", "hobby-vm",
           "curl -sk '%s'" % url]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    except subprocess.TimeoutExpired:
        raise RuntimeError("ssh to hobby-vm timed out")
    if p.returncode != 0:
        raise RuntimeError("ssh to hobby-vm failed: %s" % (p.stderr or "").strip()[:200])
    out = (p.stdout or "").strip()
    if not out:
        raise RuntimeError("gateway returned empty body (session expired? re-auth required)")
    try:
        d = json.loads(out)
    except json.JSONDecodeError:
        raise RuntimeError("gateway returned non-JSON: %s" % out[:200])
    if isinstance(d, dict) and d.get("error"):
        raise RuntimeError("gateway error: %s" % d["error"])
    return d


def resolve_front_month(symbol, get=gateway_get, today=None):
    """Resolve `symbol` (e.g. MES) to (conid, multiplier) for the
    front-month CME future, via secdef. Picks the first listed month
    whose maturityDate is today or later."""
    search = get("/iserver/secdef/search?symbol=%s" % urllib.parse.quote(symbol))
    if not isinstance(search, list):
        raise RuntimeError("secdef/search returned unexpected shape")
    underlying = None
    months = None
    for entry in search:
        if (entry.get("symbol") or "").upper() != symbol.upper():
            continue
        for sec in entry.get("sections") or []:
            if sec.get("secType") == "FUT" and "CME" in (sec.get("exchange") or ""):
                underlying = entry.get("conid")
                months = (sec.get("months") or "").split(";")
                break
        if underlying:
            break
    if not underlying or not months:
        raise RuntimeError("no CME FUT found for symbol %s" % symbol)
    if today is None:
        today = dt.datetime.now(UTC).strftime("%Y%m%d")
    for month in months:
        month = month.strip()
        if not month:
            continue
        info = get(
            "/iserver/secdef/info?conid=%s&secType=FUT&month=%s&exchange=CME"
            % (underlying, month))
        if not isinstance(info, list) or not info:
            continue
        c = info[0]
        if not isinstance(c, dict):
            continue
        mat = str(c.get("maturityDate") or "")
        if mat and mat >= today:
            # The one conid/multiplier resolver (Batch G item 22):
            # the Broker delegates here instead of picking the
            # first listed month. Multiplier comes from contract
            # data or refuses; never a silent 5.0 / 0 default,
            # which would misstate every realized P&L.
            conid = c.get("conid")
            if conid is None or conid == "":
                raise RuntimeError(
                    "secdef/info returned no conid for %s %s"
                    % (symbol, month))
            try:
                multiplier = float(c.get("multiplier"))
            except (TypeError, ValueError):
                multiplier = 0.0
            if not math.isfinite(multiplier) or multiplier <= 0:
                raise RuntimeError(
                    "secdef/info returned no usable multiplier "
                    "for %s %s (got %r); refusing to assume one"
                    % (symbol, month, c.get("multiplier")))
            return int(conid), multiplier
    raise RuntimeError("no front-month future found for %s (months %s)" % (symbol, months))


def _history_rows(get, conid, period, bar):
    d = get("/iserver/marketdata/history?conid=%d&period=%s&bar=%s&outsideRth=true"
            % (conid, period, bar))
    rows = d.get("data") or []
    if not rows:
        raise RuntimeError("gateway history returned no bars")
    # Order is load-bearing (Batch G item 22): line math counts
    # bars in series order and "newest" is the last row. A
    # duplicate or out-of-order timestamp is never silently
    # treated as consecutive bars. (Gaps across the halt/weekend
    # are legitimate on CME and are not checked here.)
    stamps = []
    for b in rows:
        try:
            stamps.append(int(b["t"]))
        except (TypeError, ValueError, KeyError):
            raise RuntimeError(
                "gateway history bar has no usable timestamp: %r"
                % (b,))
    if any(b <= a for a, b in zip(stamps, stamps[1:])):
        raise RuntimeError(
            "gateway history bars are not strictly increasing "
            "(duplicate or out-of-order timestamps); refusing to "
            "evaluate them as consecutive bars")
    return rows


def _bar(t, b):
    return {"open_ts": int(t.timestamp()), "open": float(b["o"]),
            "high": float(b["h"]), "low": float(b["l"]),
            "close": float(b["c"])}


def fetch_1h_bars(conid, period="5d", get=gateway_get, now=None):
    """(bars, now_price): CLOSED 1h bars (open_ts, OHLC), oldest first;
    now_price is the forming bar's close or the last closed close."""
    rows = _history_rows(get, conid, period, "1h")
    now = now or dt.datetime.now(UTC)
    bars = []
    now_price = None
    for b in rows:
        t = dt.datetime.fromtimestamp(int(b["t"]) / 1000, tz=UTC)
        if t + dt.timedelta(hours=1) <= now:
            bars.append(_bar(t, b))
        else:
            now_price = float(b["c"])  # forming bar: current price
    if now_price is None and bars:
        now_price = bars[-1]["close"]
    return bars, now_price


def fetch_30m_bars(conid, period="1d", get=gateway_get, now=None):
    """(bars, now_price): closed clock-aligned 30m buckets aggregated
    from the gateway's fine bars (it ignores bar=30m), oldest first;
    now_price is the last fine bar's close."""
    rows = _history_rows(get, conid, period, "30m")
    now = now or dt.datetime.now(UTC)
    buckets = {}
    last_close = None
    for b in rows:
        t = dt.datetime.fromtimestamp(int(b["t"]) / 1000, tz=UTC)
        last_close = float(b["c"])
        bucket_start = t.replace(
            minute=(0 if t.minute < 30 else 30), second=0, microsecond=0)
        cur = buckets.get(bucket_start)
        if cur is None:
            buckets[bucket_start] = _bar(bucket_start, b)
        else:
            cur["high"] = max(cur["high"], float(b["h"]))
            cur["low"] = min(cur["low"], float(b["l"]))
            cur["close"] = float(b["c"])
    bars = [buckets[s] for s in sorted(buckets)
            if s + dt.timedelta(minutes=30) <= now]
    now_price = last_close
    if now_price is None and bars:
        now_price = bars[-1]["close"]
    return bars, now_price


def fetch_1d_bars(conid, period="1y", get=gateway_get, now=None):
    """(bars, now_price, forming_bar): CLOSED native daily bars (open
    18:00 ET, close = settlement), oldest first. A bar is closed once
    its session ended (17:00 ET the day after it opens)."""
    rows = _history_rows(get, conid, period, "1d")
    now = now or dt.datetime.now(UTC)
    bars = []
    now_price = None
    forming_bar = None
    for b in rows:
        t = dt.datetime.fromtimestamp(int(b["t"]) / 1000, tz=UTC)
        if now >= _session_end_after(t):
            bars.append(_bar(t, b))
        else:
            now_price = float(b["c"])  # forming bar: current price
            forming_bar = _bar(t, b)
    if now_price is None and bars:
        now_price = bars[-1]["close"]
    return bars, now_price, forming_bar


def _session_end_after(open_utc):
    """17:00 ET the day after a daily bar opens (its session end)."""
    open_et = open_utc.astimezone(ET)
    return dt.datetime.combine(
        open_et.date() + dt.timedelta(days=1), dt.time(17, 0),
        tzinfo=ET).astimezone(UTC)


class _DefaultCMEFeed:
    """Live IBKR gateway (used when no feed is injected)."""
    resolve_front_month = staticmethod(resolve_front_month)
    fetch_1h_bars = staticmethod(fetch_1h_bars)
    fetch_30m_bars = staticmethod(fetch_30m_bars)
    fetch_1d_bars = staticmethod(fetch_1d_bars)


# --- CME session grid ------------------------------------------------------

# 4h bucket boundaries in ET, anchored to the 18:00 ET session start.
FOUR_H_HOURS_ET = (18, 22, 2, 6, 10, 14)


def four_h_bucket_start(bar_start_et):
    """Start of the 4h bucket containing this ET instant. Buckets start
    18:00, 22:00, 02:00, 06:00, 10:00, 14:00 ET; 01:00 ET belongs to the
    previous day's 22:00 bucket."""
    h = bar_start_et.hour
    starts = sorted(FOUR_H_HOURS_ET)
    day = bar_start_et.date()
    for s in reversed(starts):
        if h >= s:
            return dt.datetime.combine(day, dt.time(s, 0), tzinfo=ET)
    return dt.datetime.combine(day - dt.timedelta(days=1), dt.time(22, 0), tzinfo=ET)


def four_h_expected_bars(bucket_start_et):
    """1h bars in a 4h bucket: 4, except the 14:00 ET bucket (14:00-
    17:00, ends at the halt) which holds 3."""
    return 3 if bucket_start_et.hour == 14 else 4


# CME futures this build supports, with their per-symbol facts. A
# symbol not listed here is not a (supported) CME future: the factory
# refuses it. Crude (NYMEX, settlement 14:30 ET) is NOT here: the
# checker's conid resolution is CME-only, so MCL is not usable yet.
CME_FUTURES = {
    "MES": {"settlement_et": dt.time(16, 0), "tick_size": 0.25,
            "chart_feed": "CME_MINI:MES1!"},
}


# --- Line math (shared) ----------------------------------------------------

class Line:
    """A parsed trend line: anchor2 price/time and log slope per bar.

    The single ray-math path for both checkers: value = anchor2_price *
    exp(slope * N), N the number of LINE bars from anchor2. The
    instrument's grid decides how N is counted: crypto (24/7, no gaps)
    counts by timestamp (`value_at`); CME counts the bars that actually
    printed, skipping the halt/weekends (the IBKR checker counts them
    and calls `value_at_bars`)."""
    @classmethod
    def from_cfg(cls, cfg):
        a2 = cfg["anchor2"]
        a2_time = dt.datetime.strptime(a2["time_utc"], "%Y-%m-%d %H:%M")
        a2_time = a2_time.replace(tzinfo=dt.timezone.utc)
        return cls(float(a2["price"]), a2_time, cfg["log_slope_per_bar"])

    def __init__(self, a2_price, a2_time, slope):
        self.a2_price = a2_price
        self.a2_time = a2_time
        self.slope = slope

    @property
    def a2_ts(self):
        return self.a2_time.timestamp()

    def value_at_bars(self, bars_n):
        """The ray value N (possibly fractional) line bars from anchor2."""
        return self.a2_price * math.exp(self.slope * bars_n)

    def value_at(self, tf_secs, instant):
        """Timestamp bar counting (exact on a gapless 24/7 grid)."""
        bars_n = (instant - self.a2_time).total_seconds() / tf_secs
        return self.value_at_bars(bars_n)


def count_bars_between(bars, anchor_ts, target_ts):
    """Number of bars with open_ts in (anchor_ts, target_ts]: the bars
    that actually printed (CME bar-index counting; the anchor bar is
    excluded, the target bar included)."""
    return sum(1 for b in bars if anchor_ts < b["open_ts"] <= target_ts)


def count_4h_between(bars_4h, anchor_ts, target_ts):
    """Number of 4h buckets with start in (anchor_ts, target_ts]."""
    n = 0
    for bk in bars_4h:
        s = bk["start_et"].astimezone(UTC).timestamp()
        if anchor_ts < s <= target_ts:
            n += 1
    return n


# --- Instruments -----------------------------------------------------------

class Instrument:
    """Base: the properties of a tradable market. Subclasses fill in
    the grid, session, data, and labels. Labels, units, timeframes and
    the checker path are classmethods on the class, so dispatch through
    instrument_for(setup) selects them by instrument, not venue."""
    venue = None
    instrument_class = None
    VENUE_LABEL = None
    REALIZED_UNIT = None
    SUPPORTED_TIMEFRAMES = frozenset()
    # Capability flags (Dec 16, 2026 abstraction hardening): shared
    # code asks the instrument instead of comparing venue strings at
    # the sites touched. hedge_mode: opposite-direction setups are
    # separate positions (Bitunix). bracket_legs: TP/stop are
    # separate child orders that cancelling the entry can orphan
    # (IBKR). trigger_timeframes is SUPPORTED_TIMEFRAMES, the
    # enforcement point for close-trigger refusal (ADR-0005).
    HEDGE_MODE = False
    BRACKET_LEGS = False

    def __init__(self, symbol, bar_source=None, feed=None):
        self.symbol = symbol
        self.bar_source = bar_source
        self.feed = feed

    def __repr__(self):
        return "%s(%r, bar_source=%r)" % (
            type(self).__name__, self.symbol, self.bar_source)

    # Properties shared by instances and the class.
    @classmethod
    def supported_timeframes(cls):
        return set(cls.SUPPORTED_TIMEFRAMES)

    @classmethod
    def trigger_timeframes(cls):
        """Close-trigger timeframes this instrument supports. The
        enforcement point for ADR-0005: validation and placement
        refuse a line/price trigger outside this set. Line and
        exit timeframes are decoupled and unrestricted here."""
        return frozenset(cls.SUPPORTED_TIMEFRAMES)

    @classmethod
    def hedge_mode(cls):
        return bool(cls.HEDGE_MODE)

    @classmethod
    def bracket_legs(cls):
        return bool(cls.BRACKET_LEGS)

    @classmethod
    def realized_unit(cls):
        return cls.REALIZED_UNIT

    @classmethod
    def venue_label(cls):
        return cls.VENUE_LABEL

    @classmethod
    def checker_path(cls):
        return _checker_path(cls.venue)

    def newest_closed_bar_open(self, instant, timeframe):
        """Open of the newest bar on this grid that has closed by
        `instant`. The forming bar's open is current_bar_open; when
        that bar has not closed yet, the newest closed bar is the
        one containing the instant just before it opened. Used to
        seed edit watermarks (Batch C item 8): an edited level
        applies only to bars closing after the edit, so the
        watermark sits on the last bar that closed before it."""
        current = self.current_bar_open(instant, timeframe)
        if self.bar_close(current, timeframe) <= instant:
            return current
        return self.current_bar_open(
            current - dt.timedelta(seconds=1), timeframe)


class CryptoInstrument(Instrument):
    """Bitunix crypto: 24/7 on a fixed UTC grid, bars from spot (default)
    or perp, symbol direct, units USDT."""
    venue = "bitunix"
    instrument_class = "crypto"
    HEDGE_MODE = True
    VENUE_LABEL = "Bitunix"
    REALIZED_UNIT = "USDT"
    SUPPORTED_TIMEFRAMES = frozenset(INTERVALS)
    GRID_LABEL = "crypto / UTC"

    def __init__(self, symbol, bar_source="spot", feed=None):
        if bar_source not in BAR_SOURCES:
            raise InstrumentError(
                "bar_source %r not supported (spot, perp)" % bar_source)
        super().__init__(symbol, bar_source, feed or _DefaultCryptoFeed)

    # --- Bar grid ---
    @staticmethod
    def interval_seconds(timeframe):
        return INTERVALS[timeframe][1]

    def current_bar_open(self, instant, timeframe):
        """Open of the bar containing `instant` on the UTC grid. 30m/1h/
        4h/1d epoch-aligned (1d at midnight UTC); 1w Monday 00:00 UTC.
        Stable while a bar forms; steps only when a new bar opens."""
        secs = INTERVALS[timeframe][1]
        if timeframe == "1w":
            d = instant.date()
            monday = d - dt.timedelta(days=d.weekday())
            return dt.datetime(monday.year, monday.month, monday.day, tzinfo=UTC)
        bar_open_s = int(instant.timestamp()) // secs * secs
        return dt.datetime.fromtimestamp(bar_open_s, tz=UTC)

    def bar_close(self, open_dt, timeframe):
        return open_dt + dt.timedelta(seconds=INTERVALS[timeframe][1])

    def day_close(self, date):
        """The 1d bar for `date` closes at the next UTC midnight."""
        return dt.datetime(date.year, date.month, date.day,
                           tzinfo=UTC) + dt.timedelta(days=1)

    def report_bar_for_close(self, close_utc):
        """Most significant timeframe whose bar closes at close_utc.
        Hierarchy 1w > 1d > 4h > 1h > 30m. Returns (tf, open, close)."""
        if close_utc.weekday() == 0 and close_utc.hour == 0 and close_utc.minute == 0:
            return "1w", close_utc - dt.timedelta(days=7), close_utc
        if close_utc.hour == 0 and close_utc.minute == 0:
            return "1d", close_utc - dt.timedelta(days=1), close_utc
        if close_utc.hour in (0, 4, 8, 12, 16, 20) and close_utc.minute == 0:
            return "4h", close_utc - dt.timedelta(hours=4), close_utc
        if close_utc.minute == 0:
            return "1h", close_utc - dt.timedelta(hours=1), close_utc
        return "30m", close_utc - dt.timedelta(minutes=30), close_utc

    def grid_label(self, timeframe=None):
        return self.GRID_LABEL

    # --- Session ---
    def is_in_session(self, instant):
        return True

    # --- Data ---
    def _fetch_native(self, timeframe, limit, end_time_s=None):
        if self.bar_source == "perp":
            return self.feed.perp_bars(self.symbol, timeframe, limit=limit,
                                       end_time_s=end_time_s)
        return self.feed.spot_bars(self.symbol, timeframe, limit=limit,
                                   end_time_s=end_time_s)

    def fetch_bars(self, timeframe, limit=10, end_time_s=None, now=None):
        """Closed bars (open_utc, OHLC), newest first, from the declared
        source. Never falls back from one source to the other. Whatever
        the feed returned passes normalize_crypto_bars first (ADR-0031:
        closed-only, sorted newest-first, identical duplicates deduped,
        conflicting duplicates and off-grid opens refused), so no
        caller ever sees a forming or silently misordered bar.

        Publish-lag synthesis (Dec 22, 2026): Bitunix spot history
        lagged the ETH 4h close by ~14 minutes (newest closed bar
        still 00:00 UTC at 08:13 UTC, after the stale-probe retries;
        the 04:00 bar appeared by 08:15), while the 30m spot bars
        covering that window were already complete -- the chart's
        04:00 candle was its live candle aggregated from those 30m
        bars. Aggregating the complete 30m sub-bars reproduces the
        published 4h bar exactly (verified live Dec 22: open/high/
        low/close identical). So when exactly the newest closed bar
        is missing from native history and every 30m sub-bar of its
        window is present and closed, prepend the aggregated bar.
        Same source, same symbol; incomplete coverage, a deeper gap,
        a bounded (end_time_s) fetch, or the 30m timeframe itself
        return native history untouched and the stale/blind path
        decides as before."""
        now = now or dt.datetime.now(UTC)
        bars = normalize_crypto_bars(
            self._fetch_native(timeframe, limit, end_time_s),
            timeframe, now=now, source="bitunix " + self.bar_source)
        if end_time_s is not None or timeframe == "30m" or not bars:
            return bars
        newest = bars[0]["open_utc"]
        interval = INTERVALS[timeframe][1]
        expected = self.newest_closed_bar_open(now, timeframe)
        if newest != expected - dt.timedelta(seconds=interval):
            return bars
        sub_secs = INTERVALS["30m"][1]
        count = interval // sub_secs
        try:
            subs = normalize_crypto_bars(
                self._fetch_native("30m", count + 2), "30m", now=now,
                source="bitunix " + self.bar_source)
        except Exception:
            return bars
        window = sorted(
            (b for b in subs if isinstance(b, dict)
             and expected <= b.get("open_utc", expected)
             < expected + dt.timedelta(seconds=interval)),
            key=lambda b: b["open_utc"])
        if [b["open_utc"] for b in window] != [
                expected + dt.timedelta(seconds=sub_secs * i)
                for i in range(count)]:
            return bars
        synth = {
            "open_utc": expected,
            "open": window[0]["open"],
            "high": max(b["high"] for b in window),
            "low": min(b["low"] for b in window),
            "close": window[-1]["close"],
        }
        return [synth] + list(bars)

    def last_price(self):
        if self.bar_source == "perp":
            return self.feed.perp_last_price(self.symbol)
        return self.feed.spot_last_price(self.symbol)

    def chart_feed(self, overrides=None):
        """The TradingView feed: BITUNIX:{symbol} (spot; an override map
        entry wins) or BITUNIX:{symbol}.P (perp)."""
        if self.bar_source == "perp":
            return "BITUNIX:%s.P" % self.symbol
        return (overrides or {}).get(self.symbol, "BITUNIX:%s" % self.symbol)

    def resolve_symbol(self):
        """The symbol itself (no lookup)."""
        return self.symbol

    def quote_precision(self):
        """Venue price decimals for this symbol (trading_pairs,
        cached). Raises when unreadable; callers rounding a computed
        order price must fail loud rather than guess."""
        fn = getattr(self.feed, "quote_precision", None)
        if fn is None:
            raise InstrumentError(
                "no quote_precision source for %s; refusing to guess "
                "price precision" % self.symbol)
        return fn(self.symbol)

    def tick_size(self):
        # Nominal only; the real tick is 10^-quote_precision per
        # symbol (BTC 0.1, LTC 0.01, XRP 0.0001). Kept for display
        # callers; computed order prices round nearest via
        # quote_precision, stated order prices favorable-side via
        # normalize_stated_prices.
        return 0.0001


class CMEInstrument(Instrument):
    """IBKR CME futures (e.g. MES): ET session grid anchored to 18:00
    ET, 1d close is the settlement, 1w not built, symbol resolves to
    (conid, multiplier), units paper."""
    venue = "ibkr"
    instrument_class = "cme_futures"
    BRACKET_LEGS = True
    VENUE_LABEL = "IBKR"
    REALIZED_UNIT = "paper"
    # Close triggers: 30m and 1h only (4h+ alignment unsolved; the setup
    # workflow refuses them). The grid itself builds 30m/1h/4h/1d.
    SUPPORTED_TIMEFRAMES = frozenset(("30m", "1h"))
    GRID_TIMEFRAMES = ("30m", "1h", "4h", "1d")
    GRID_LABEL = "cme_futures / 18:00 ET anchor"
    GRID_LABEL_30M = "cme_futures / 30m clock grid"

    def __init__(self, symbol, feed=None):
        if symbol not in CME_FUTURES:
            raise InstrumentError(
                "IBKR symbol %r is not a supported CME future (%s); "
                "stocks and other IBKR instruments are not built"
                % (symbol, ", ".join(sorted(CME_FUTURES))))
        super().__init__(symbol, None, feed or _DefaultCMEFeed)
        self.spec = CME_FUTURES[symbol]
        self._conid = None

    # --- Bar grid ---
    def current_bar_open(self, instant, timeframe):
        """Open of the bar containing `instant` on the ET session grid:
        30m/1h clock-aligned; 4h buckets at 18/22/2/6/10/14 ET; 1d at the
        18:00 ET session start. 1w is not built."""
        if timeframe == "30m":
            u = instant.astimezone(UTC)
            return u.replace(minute=(0 if u.minute < 30 else 30),
                             second=0, microsecond=0)
        if timeframe == "1h":
            return instant.astimezone(UTC).replace(
                minute=0, second=0, microsecond=0)
        if timeframe == "4h":
            return four_h_bucket_start(instant.astimezone(ET)).astimezone(UTC)
        if timeframe == "1d":
            et = instant.astimezone(ET)
            day = et.date() if et.hour >= 18 else et.date() - dt.timedelta(days=1)
            return dt.datetime.combine(day, dt.time(18, 0), tzinfo=ET).astimezone(UTC)
        raise InstrumentError("timeframe %s not built for CME" % timeframe)

    def bar_close(self, open_dt, timeframe):
        """Close of the bar opening at `open_dt`. The 14:00 ET 4h bucket
        closes at the 17:00 ET halt (3 bars); a 1d bar closes at the
        17:00 ET session end the next day."""
        if timeframe == "30m":
            return open_dt + dt.timedelta(minutes=30)
        if timeframe == "1h":
            return open_dt + dt.timedelta(hours=1)
        if timeframe == "4h":
            start_et = open_dt.astimezone(ET)
            return open_dt + dt.timedelta(hours=four_h_expected_bars(start_et))
        if timeframe == "1d":
            return _session_end_after(open_dt)
        raise InstrumentError("timeframe %s not built for CME" % timeframe)

    def day_close(self, date):
        """The settlement time on `date` (MES 16:00 ET), not the 17:00
        ET session end."""
        return dt.datetime.combine(date, self.spec["settlement_et"],
                                   tzinfo=ET).astimezone(UTC)

    # A daily bar opens 18:00 ET; the session ends 17:00 ET the next
    # day (23h later; no session spans a DST change, which happens on
    # the weekend).
    SESSION_HOURS = 23

    def session_close_after_open(self, open_dt):
        """The 17:00 ET session end of a daily bar opening at `open_dt`
        (18:00 ET), as the checker has always computed it: open + 23h."""
        return open_dt + dt.timedelta(hours=self.SESSION_HOURS)

    def settlement_after_open(self, open_dt):
        """The settlement instant of a daily bar opening at `open_dt`
        (18:00 ET): open + (settlement - 18:00 + 24h); MES 16:00 ET is
        open + 22h."""
        s = self.spec["settlement_et"]
        return open_dt + dt.timedelta(hours=s.hour - 18 + 24, minutes=s.minute)

    def settlement_hour_et(self):
        """The ET hour of the settlement (MES 16)."""
        return self.spec["settlement_et"].hour

    def report_bar_for_close(self, close_utc):
        """Most significant timeframe whose bar closes at close_utc on
        the ET session grid. Hierarchy 1w > 1d > 4h > 1h > 30m. 1w closes
        Friday 17:00 ET (window only), 1d 17:00 ET, 4h at 22/2/6/10/14/17
        ET. Returns (tf, open_utc, close_utc)."""
        close_et = close_utc.astimezone(ET)
        if close_et.weekday() == 4 and close_et.hour == 17 and close_et.minute == 0:
            open_et = (close_et - dt.timedelta(days=4)).replace(
                hour=18, minute=0, second=0, microsecond=0)
            return "1w", open_et.astimezone(UTC), close_utc
        if close_et.hour == 17 and close_et.minute == 0:
            open_et = (close_et - dt.timedelta(days=1)).replace(
                hour=18, minute=0, second=0, microsecond=0)
            return "1d", open_et.astimezone(UTC), close_utc
        if close_et.hour in (22, 2, 6, 10, 14, 17) and close_et.minute == 0:
            start_et = four_h_bucket_start(close_et - dt.timedelta(minutes=1))
            return "4h", start_et.astimezone(UTC), close_utc
        if close_et.minute == 0:
            return "1h", close_utc - dt.timedelta(hours=1), close_utc
        return "30m", close_utc - dt.timedelta(minutes=30), close_utc

    def grid_label(self, timeframe=None):
        return self.GRID_LABEL_30M if timeframe == "30m" else self.GRID_LABEL

    def is_session_end(self, instant):
        """True when `instant` is the 17:00 ET session end."""
        et = instant.astimezone(ET)
        return et.hour == 17 and et.minute == 0

    # --- Session ---
    def is_in_session(self, instant):
        """CME Globex (outsideRth, the full electronic session): Sunday
        18:00 ET to Friday 17:00 ET, with the daily 17:00-18:00 ET halt.
        Exchange holidays are not modeled."""
        et = instant.astimezone(ET)
        wd, h = et.weekday(), et.hour
        if wd == 5:                      # Saturday
            return False
        if wd == 6:                      # Sunday: opens 18:00
            return h >= 18
        if wd == 4 and h >= 17:          # Friday: closes 17:00
            return False
        return h != 17                   # daily halt 17:00-18:00

    # --- Data ---
    def resolve_symbol(self):
        """(conid, multiplier) for the front-month CME future."""
        return self.feed.resolve_front_month(self.symbol)

    def fetch_bars(self, timeframe, limit=None, end_time_s=None,
                   conid=None, period=None):
        """Gateway history in the checker's shape. 1h/30m return
        (bars, now_price); 1d returns (bars, now_price, forming_bar);
        bars are CLOSED, oldest first. `limit`/`end_time_s` are not
        used by the gateway (it takes a period)."""
        if conid is None:
            conid = self.resolve_symbol()[0]
        kw = {} if period is None else {"period": period}
        if timeframe == "1h":
            return self.feed.fetch_1h_bars(conid, **kw)
        if timeframe == "30m":
            return self.feed.fetch_30m_bars(conid, **kw)
        if timeframe == "1d":
            return self.feed.fetch_1d_bars(conid, **kw)
        raise InstrumentError(
            "timeframe %s has no native gateway fetch (4h is aggregated "
            "from 1h; 1w is not built)" % timeframe)

    def last_price(self, conid=None):
        """Gateway last: the forming 1h bar's close."""
        return self.fetch_bars("1h", conid=conid)[1]

    def chart_feed(self, overrides=None):
        return (overrides or {}).get(self.symbol, self.spec["chart_feed"])

    def tick_size(self):
        return self.spec["tick_size"]


# Dispatch registries (Dec 16, 2026): instrument_class selects the
# Instrument; venue is checked against the class, never the other
# way round. A venue may host several classes (IBKR: cme_futures
# built, us_equity/us_option named but refused until built), so
# class -> venue is many-to-one while class -> Instrument is the
# dispatch. Legacy setup files without instrument_class infer it
# from venue (the only classes that existed when they were written).
# Private: instrument_for(setup) is the one public dispatch point.
_CLASS_INSTRUMENTS = {
    "crypto": CryptoInstrument,
    "cme_futures": CMEInstrument,
}
_CLASS_VENUES = {
    "crypto": "bitunix",
    "cme_futures": "ibkr",
    "us_equity": "ibkr",
    "us_option": "ibkr",
}
_VENUE_DEFAULT_CLASS = {
    "bitunix": "crypto",
    "ibkr": "cme_futures",
}
# Venue -> built Instrument class, for display labels only.
_VENUE_INSTRUMENTS = {
    cls.venue: cls for cls in _CLASS_INSTRUMENTS.values()
}

# Venues a setup may declare, for venue validation only (the monitor
# and place.py refuse anything else before dispatch).
KNOWN_VENUES = frozenset(_VENUE_DEFAULT_CLASS)


def instrument_class_for(setup):
    """The setup's instrument_class, validated against its venue.

    Returns (class_name, Instrument subclass or None when the class
    is named but not built). Raises InstrumentError for an unknown
    venue, an unknown class, or a venue+class mismatch: a wrong
    class selects the wrong bar grid, so it never falls through to
    the venue's default. Absent class (legacy file) infers from
    venue. Symbol is not checked here, so validation can ask about
    capabilities (trigger timeframes) without constructing."""
    venue = setup.get("venue")
    if venue not in KNOWN_VENUES:
        raise InstrumentError("unrecognized venue: %r" % (venue,))
    class_name = setup.get("instrument_class")
    if class_name is None:
        class_name = _VENUE_DEFAULT_CLASS[venue]
    elif class_name not in _CLASS_VENUES:
        raise InstrumentError(
            "unrecognized instrument_class: %r" % (class_name,))
    elif _CLASS_VENUES[class_name] != venue:
        raise InstrumentError(
            "instrument_class %r does not trade on venue %r "
            "(crypto is Bitunix; cme_futures/us_equity/us_option "
            "are IBKR)" % (class_name, venue))
    return class_name, _CLASS_INSTRUMENTS.get(class_name)


def trigger_timeframes_for(setup):
    """Supported close-trigger timeframes for a setup, from its
    instrument's SUPPORTED_TIMEFRAMES (ADR-0005 enforcement point).
    A named-but-unbuilt class (us_equity/us_option) keeps the
    ADR-0005 ceiling (30m/1h) for validation wording; dispatch
    still refuses it outright, so this never arms anything."""
    _class_name, cls = instrument_class_for(setup)
    if cls is None:
        return frozenset(("30m", "1h"))
    return cls.trigger_timeframes()


def instrument_for(setup, feed=None):
    """Resolve a setup dict to its Instrument, dispatching on
    instrument_class (inferred from venue only for legacy files
    without one), then symbol and bar_source. The single dispatch
    point for instrument behavior (bar grid, checker path, labels,
    capabilities): callers resolve through here, never by venue
    string. Raises InstrumentError (a ValueError) for an unknown
    venue or class, a venue+class mismatch, a named-but-unbuilt
    class (us_equity/us_option, whatever the symbol: MES declared
    as equity refuses as equity, never dispatches to CME), an
    unsupported bar_source, or an IBKR symbol that is not a CME
    future."""
    class_name, cls = instrument_class_for(setup)
    if cls is None:
        raise InstrumentError(
            "instrument_class %r is not built (no checker, grid, "
            "or order flow); refusing rather than dispatching "
            "symbol %r to another instrument"
            % (class_name, setup.get("symbol")))
    symbol = setup.get("symbol")
    if cls is CryptoInstrument:
        return CryptoInstrument(symbol, bar_source_for(setup), feed=feed)
    if setup.get("bar_source") is not None:
        raise InstrumentError(
            "bar_source %r not supported for IBKR (Bitunix only)"
            % setup.get("bar_source"))
    return CMEInstrument(symbol, feed=feed)


# --- Label wrappers (Dec 10, moved from bin/monitor.py) ---------------------
# The Reporter labels report entries by the setup's venue string, so
# these two lookups legitimately key off venue; they are display only
# and select no behavior. Everything behavioral (checker path, bar
# grid, timeframes) dispatches through instrument_for(setup).

def _label_class(venue):
    """The Instrument class whose labels a venue string renders with.
    A venue other than "ibkr" resolves to the crypto (Bitunix)
    instrument, exactly as the old `"IBKR" if venue == "ibkr" else
    "Bitunix"` branches did; venue validation (the monitor's
    process_setup) refuses an unknown venue before this matters. Never
    raises, so report rendering cannot fail on a label."""
    return _VENUE_INSTRUMENTS.get(venue, CryptoInstrument)


def venue_label(venue):
    """'IBKR' or 'Bitunix' for the report, from the instrument."""
    return _label_class(venue).venue_label()


def realized_unit(venue):
    """'paper' (IBKR) or 'USDT' (Bitunix), from the instrument."""
    return _label_class(venue).realized_unit()
