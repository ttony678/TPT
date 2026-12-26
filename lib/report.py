"""Reporter (Dec 10, 2026, monitor split step 2).

All report rendering, split out of bin/monitor.py: the Format 1 report
(render_report: health line, compact state lines, the Crypto Bar line,
detail blocks), one detail block (render_block), the Bar line
(run_bar_line, format_bar_window, the per-grid bar resolution), the
20:01 heartbeat (heartbeat_line), the text helpers (trigger_text,
exit_text, skip_trigger_text, fmt_num), and the collectors that add a
setup's report entry to the run (collect_error, collect_skip, and the
LIVE / EXIT / WAIT entry builders).

Pure extraction: the report format is frozen (the user's rule), so the same
run entries render the exact same string the monitor rendered before the
split. tests/test_report_goldens.py pins it byte for byte against the
pre-split output.
"""

import datetime as dt
import os
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

import setup as store  # lib/setup.py (aliased: `setup` is the setup dict)
from instrument import (CMEInstrument, CryptoInstrument,
                        realized_unit, venue_label)
from setup import PT

HEARTBEAT_HOUR_PT = 20               # §4 Daily heartbeat: the 20:01 PT run
HEARTBEAT_MINUTE_PT = 1


# --- Text helpers ----------------------------------------------------------

def fmt_num(x):
    if x is None:
        return "?"
    if isinstance(x, float) and x == int(x):
        return str(int(x))
    return str(x)


def catch_up_text(checker_out):
    """One-line naming of a missed trigger (ADR-0044): timeframe,
    bar close in PT, close, and trigger level. None when the checker
    output carries no catch-up hit."""
    if not checker_out or not checker_out.get("catch_up"):
        return None
    return hit_text(checker_out)


def hit_text(checker_out):
    """hit naming for any stale hit, creation bar included."""
    if not checker_out or not checker_out.get("trigger_hit_bar"):
        return None
    hit = checker_out.get("trigger_hit_bar") or {}
    close_utc = checker_out.get("trigger_hit_close_utc")
    when = close_utc or hit.get("open_utc") or "?"
    try:
        when = store.parse_iso(when).astimezone(PT).strftime(
            "%b %-d %-I:%M %p PT")
    except (ValueError, TypeError, AttributeError):
        pass
    return ("missed %s trigger closed %s at %s (level %s)"
            % (hit.get("timeframe") or checker_out.get("timeframe"),
               when, fmt_num(hit.get("close")),
               fmt_num(checker_out.get("trigger_level"))))


def annotate_catch_up(ctx, setup, checker_out, outcome):
    """Append the missed-trigger naming to this setup's SKIP/ERROR
    reason from this run (guard refusal, past target, expiry), so a
    consumed catch-up trigger is never silent. Returns the text."""
    text = catch_up_text(checker_out)
    if text is None:
        return None
    suffix = "; %s, %s" % (text, outcome)
    for entries in (ctx.skipped, ctx.error_items):
        for entry in reversed(entries):
            if entry.get("setup_id") == setup["id"] \
                    and suffix not in entry.get("reason", ""):
                entry["reason"] = entry.get("reason", "") + suffix
                return text
    return text


def signed_distance(current, level):
    """Signed distance from current price to a level (§4 Details): positive =
    the level is above the current price, negative = below it."""
    return level - current


def fmt_distance(distance):
    """Signed-distance parenthetical. One decimal is the frozen
    format and stays for every distance it can represent; only
    a distance that would round to a misleading (+0.0)/(-0.0)
    (sub-$0.05, XRP-class TP gaps) keeps significant digits
    instead (Batch H P2). Golden-pinned distances are
    unchanged."""
    if abs(distance) >= 0.05:
        return "%+.1f" % distance
    return "%+.6g" % distance


# Scratch band for the price-based outcome rule (Tony, Dec 13, 2026):
# a direction-adjusted price move within +/-0.10% (inclusive) is a
# scratch; beyond it, entry vs exit decides W/L regardless of fees
# or net realized P&L, which stay separate fields.
SCRATCH_BAND_PCT = Decimal("0.10")


def _pct_value(direction, entry_price, close_price):
    """Direction-adjusted price move entry -> close as a Decimal
    percentage, or None when it cannot be known from the recorded
    prices: missing, non-numeric, non-finite, or non-positive entry
    or close price, or an unknown direction. Decimal arithmetic on
    the recorded values keeps the +/-0.10% scratch boundary exact
    (100 -> 100.1 is exactly +0.10%, a scratch, never float noise
    just past the band)."""
    d = (direction or "").lower() if isinstance(direction, str) else ""
    if d not in ("long", "short"):
        return None
    if isinstance(entry_price, bool) or isinstance(close_price, bool):
        return None
    try:
        entry = Decimal(str(entry_price))
        close = Decimal(str(close_price))
    except InvalidOperation:
        return None
    if not (entry.is_finite() and close.is_finite()):
        return None
    if entry <= 0 or close <= 0:
        return None
    pct = (close - entry) / entry * 100
    return -pct if d == "short" else pct


def outcome(direction, entry_price, close_price):
    """win / loss / scratch / None (move cannot be known).

    Price-based only (Tony, Dec 13, 2026): direction-adjusted move
    above +0.10% is a win, below -0.10% a loss, within the inclusive
    +/-0.10% band a scratch. Fees and net realized P&L never decide
    the letter; missing/invalid prices give None, never a silent
    fallback to net classification.
    """
    pct = _pct_value(direction, entry_price, close_price)
    if pct is None:
        return None
    if pct > SCRATCH_BAND_PCT:
        return "win"
    if pct < -SCRATCH_BAND_PCT:
        return "loss"
    return "scratch"


def outcome_letter(direction, entry_price, close_price):
    """Headline letter: W win, L loss, S scratch, "" when unknown."""
    o = outcome(direction, entry_price, close_price)
    return {"win": "W", "loss": "L", "scratch": "S"}.get(o, "")


def pct_move(direction, entry_price, close_price):
    """Direction-adjusted price move entry -> close, as a signed
    percentage string: "+1.2%", "-0.34%", "+12%", "+0.056%", "0.0%".
    A short exiting lower is positive. This is the raw price move,
    never the leveraged/margin return.

    Two significant digits (standard half-up rounding, trailing zeros
    kept: 1.0%, 0.10%); 10% and up carry no decimals. Exactly zero
    renders unsigned "0.0%", never "+0.0%" or "-0.0%".

    Returns None when the move cannot be known from the recorded
    prices (see _pct_value); a percentage is never invented.

    NOTE: journal/lib.py carries an identical copy for the published
    messages and journal headlines. The trading core must not import
    the journal package (the journal/outbox layer is a removable
    add-on) and the journal is standalone, so the two copies are
    pinned by identical test vectors in
    execution/tests/test_outcome_tag.py and journal/tests/test_lib.py.
    Change both or neither.
    """
    dec = _pct_value(direction, entry_price, close_price)
    if dec is None:
        return None
    if dec == 0:
        return "0.0%"
    # Quantize to two significant digits; rounding can bump the
    # magnitude (9.96 -> 10.0), so re-quantize at the new magnitude
    # (10.0 -> 10) to keep exactly two significant digits.
    rounded = dec.quantize(Decimal(1).scaleb(dec.adjusted() - 1),
                           rounding=ROUND_HALF_UP)
    if rounded.adjusted() != dec.adjusted():
        rounded = rounded.quantize(
            Decimal(1).scaleb(rounded.adjusted() - 1),
            rounding=ROUND_HALF_UP)
    sign = "+" if rounded > 0 else "-"
    return "%s%s%%" % (sign, format(abs(rounded), "f"))


def outcome_tag(direction, entry_price, close_price):
    """The closed-trade tag inside the parentheses: "W +1.2%",
    "L -1.0%", "S +0.056%". Letter and percent both derive from the
    same price move, so they can disagree in sign only inside the
    scratch band; (L +x) and (W -x) are impossible. "" when the
    move cannot be known: no letter, never a net-based fallback."""
    letter = outcome_letter(direction, entry_price, close_price)
    if not letter:
        return ""
    return "%s %s" % (letter, pct_move(direction, entry_price,
                                       close_price))

def _direction_label(setup):
    """Report direction label: LONG/SHORT, or '?' when missing or
    invalid. Never invent a side (Batch H P2: collectors
    defaulted a missing direction to long, and direction:null
    crashed collect_live on None.upper())."""
    raw = setup.get("direction")
    if isinstance(raw, str) and raw.lower() in ("long", "short"):
        return raw.upper()
    return "?"


def _ctx_zone(ctx):
    return getattr(ctx, "display_zone", None) or PT


def _safe_trigger_anchors(ctx, setup):
    try:
        return trigger_anchor_pair(setup, _ctx_zone(ctx))
    except store.SetupError:
        return None


def _safe_trigger_text(setup):
    """skip_trigger_text, or '?' when it cannot be derived
    (invalid direction/entry fields): collecting a report
    entry must never crash the run or invent trigger wording."""
    try:
        return skip_trigger_text(setup)
    except store.SetupError:
        return "?"


def trigger_text(setup):
    """The Trigger line for a waiting price-entry block (§4 Details):
    '{timeframe} close {above/below} {trigger_price}' (mirrors exit_text)."""
    direction = store.direction_of(setup)
    word = "above" if direction == "long" else "below"
    if not setup.get("timeframe") \
            or setup.get("trigger_price") is None:
        # "? close above ?" masks corrupt state; raise and let
        # the collector/monitor flag it (Batch H).
        raise store.SetupError(
            "trigger text needs timeframe and trigger_price, got "
            "%r / %r" % (setup.get("timeframe"),
                         setup.get("trigger_price")))
    return "%s close %s %s" % (setup["timeframe"], word,
                               fmt_num(setup["trigger_price"]))


def exit_text(setup):
    """The Exit line for a waiting block (§4 Details). A missing
    exit timeframe means the setup timeframe (exit_timeframe's
    rule), never a rendered '?' that hides which bars fire it.
    A line exit names the trend from the exit line's slope
    (Dec 18, 2026): "1d close above downtrend" for a short over
    a falling line, "1d close below uptrend" for a long under a
    rising line; a flat or unreadable slope keeps "the line"."""
    ex = setup.get("exit") or {}
    if ex.get("price") is not None:
        direction = store.direction_of(setup)
        word = "below" if direction == "long" else "above"
        return "%s close %s %s" % (store.exit_timeframe(setup),
                                   word, ex["price"])
    if ex.get("line") is not None:
        direction = store.direction_of(setup)
        word = "below" if direction == "long" else "above"
        return "%s close %s %s" % (
            store.exit_timeframe(setup), word,
            line_trend_word(ex.get("line")))
    return None


def _line_slope(line_cfg):
    """The line's slope sign source: stored log_slope_per_bar,
    anchor prices as fallback for a raw dict without one, None
    when neither reads. Display only."""
    if not isinstance(line_cfg, dict):
        return None
    raw = line_cfg.get("log_slope_per_bar")
    if isinstance(raw, (int, float)) and not isinstance(raw, bool) \
            and raw == raw:
        return float(raw)
    a1 = line_cfg.get("anchor1")
    a2 = line_cfg.get("anchor2")
    a1 = a1.get("price") if isinstance(a1, dict) else None
    a2 = a2.get("price") if isinstance(a2, dict) else None
    if isinstance(a1, (int, float)) and isinstance(a2, (int, float)) \
            and not isinstance(a1, bool) \
            and not isinstance(a2, bool):
        return float(a2) - float(a1)
    return None


def line_trend_word(line_cfg):
    """The trend word for a line: "uptrend" when the line rises,
    "downtrend" when it falls, "the line" when it is flat (slope
    exactly 0, e.g. a horizontal line) or its slope cannot be
    read (Dec 18, 2026, Tony's succinct trigger wording).

    NOTE: journal/lib.py carries an identical copy for the
    digest waiting line. The trading core must not import the
    journal package and the journal is standalone, so the two
    copies are pinned by identical test vectors in
    execution/tests/test_origin_trigger_wording.py and
    journal/tests/test_lib.py. Change both or neither."""
    slope = _line_slope(line_cfg)
    if slope is None or slope == 0:
        return "the line"
    return "uptrend" if slope > 0 else "downtrend"


def anchor_pair_text(line_cfg, timeframe, zone=None):
    """Compact anchor-pair nomenclature (Tony, Dec 18, 2026).

    Letter + sign: H- downtrend on highs, L+ uptrend on lows,
    H+ uptrend on highs, L- downtrend on lows. The letter is
    the stored anchor_kind (high/low); the sign is the slope.
    A legacy line without anchor_kind shows the sign only,
    never a letter guessed from slope (slope inference is
    exactly wrong for H+/L-). Flat shows the letter alone, or
    nothing when legacy.

    Daily/weekly lines: UTC bar dates, no zone suffix
    ("2026-12-05 -> 2026-12-17 L+"). Intraday lines: stored
    UTC converted to the display zone (config, default
    America/Los_Angeles), dateTHH (dateTHH:MM only when minutes are nonzero) with the derived zone
    suffix ("2026-12-05T04 -> 2026-12-05T20 H- PST", PDT in
    daylight time, "PST/PDT" across the boundary). Stored
    time_utc is unchanged; display only. Returns None when
    either anchor time is missing/unparseable, so display
    never invents a pair.

    NOTE: journal/lib.py carries an identical copy; pinned by
    identical vectors in execution/tests/test_anchor_nomenclature.py
    and journal/tests/test_lib.py. Change both or neither.
    """
    if not isinstance(line_cfg, dict):
        return None
    times = []
    for key in ("anchor1", "anchor2"):
        a = line_cfg.get(key)
        raw = a.get("time_utc") if isinstance(a, dict) else None
        try:
            times.append(dt.datetime.strptime(
                str(raw), "%Y-%m-%d %H:%M").replace(
                    tzinfo=dt.timezone.utc))
        except (ValueError, TypeError):
            return None
    letter = {"high": "H", "low": "L"}.get(line_cfg.get("anchor_kind"))
    slope = _line_slope(line_cfg)
    sign = "+" if slope and slope > 0 else "-" if slope and slope < 0 \
        else ""
    tag = (letter or "") + sign
    if timeframe in ("1d", "1w"):
        stamps = [t.strftime("%Y-%m-%d") for t in times]
        return "%s -> %s%s" % (stamps[0], stamps[1],
                               (" " + tag) if tag else "")
    local = [t.astimezone(zone or PT) for t in times]
    stamps = [t.strftime("%Y-%m-%dT%H" if t.minute == 0
                         else "%Y-%m-%dT%H:%M") for t in local]
    zones = [t.tzname() for t in local]
    zone_name = zones[0] if zones[0] == zones[1] else \
        "%s/%s" % tuple(zones)
    return "%s -> %s %s%s" % (stamps[0], stamps[1],
                              (tag + " ") if tag else "", zone_name)


def trigger_anchor_pair(setup, zone=None):
    """The anchor pair for the entry line (line trigger or line
    limit), rendered as the indented line under Trigger, or
    None when the entry has no line / no readable anchors."""
    etype = store.entry_type(setup)
    if etype == "line":
        cfg = setup.get("line")
    elif etype == "line_limit":
        cfg = setup.get("line_limit")
    else:
        return None
    return anchor_pair_text(
        cfg, setup.get("line_timeframe") or setup.get("timeframe"),
        zone)


def line_limit_entry_text(setup):
    """Entry condition for a waiting line-limit setup (Tony,
    Dec 19, 2026): "{line timeframe} line-limit {trend}", trend
    word from the line slope; a flat/unreadable line reads
    "{timeframe} line-limit on the line". The anchor pair
    renders indented under it, above the Limit line.

    NOTE: journal/lib.py carries an identical copy for the
    digest waiting line and journal Terms; pinned by identical
    vectors. Change both or neither."""
    tf = setup.get("line_timeframe") or setup.get("timeframe")
    if not tf:
        raise store.SetupError("line-limit entry text needs a timeframe")
    trend = line_trend_word(setup.get("line_limit"))
    if trend == "the line":
        return "%s line-limit on the line" % tf
    return "%s line-limit %s" % (tf, trend)


def exit_anchor_pair(setup, zone=None):
    """The anchor pair for a line exit, rendered as the
    indented line under Exit, or None."""
    ex = setup.get("exit") or {}
    if ex.get("line") is None:
        return None
    return anchor_pair_text(ex.get("line"),
                            store.exit_timeframe(setup), zone)


def skip_trigger_text(setup):
    """The Trigger line for a SKIP block (§4 SKIP): the setup's trigger
    wording. Price entries reuse trigger_text; line entries read
    '{timeframe} close {over/under} {uptrend/downtrend}' (Dec 18,
    2026: Tony's succinct wording, trend word from the line slope;
    a flat line reads 'close {over/under} the line'); a market
    entry (no trigger condition) reads 'Market entry'. The exit
    line uses the same trend word with its own direction word
    (exit_text): 'close {above/below} {uptrend/downtrend}'."""
    etype = store.entry_type(setup)
    if etype == "price":
        return trigger_text(setup)
    if etype == "line":
        direction = store.direction_of(setup)
        word = "over" if direction == "long" else "under"
        if not setup.get("timeframe"):
            raise store.SetupError("trigger text needs a timeframe")
        return "%s close %s %s" % (
            setup["timeframe"], word,
            line_trend_word(setup.get("line")))
    if etype == "line_limit":
        if not setup.get("timeframe"):
            raise store.SetupError("trigger text needs a timeframe")
        return "%s limit on the line" % setup["timeframe"]
    return "Market entry"


def thesis_exit_too_tight(direction, exit_price, invalidation_level):
    """The thesis-exit guard (Dec 3, §9): a thesis exit is too tight
    when it fires before price reaches the structural invalidation
    level the user named for the trade. A long exit fires on a close below
    the level, so an exit above the invalidation is tighter; a short
    exit fires on a close above the level, so an exit below the
    invalidation is tighter. An exit at or beyond the invalidation
    level is not too tight. The guard compares against levels the user
    names (an FVG top, a large-bodied-bar open, a wick-rejection
    cluster); it never invents a level from a formula. Returns True
    when the exit is tighter than the invalidation."""
    direction = store.checked_direction(direction)
    if direction == "long":
        return float(exit_price) > float(invalidation_level)
    return float(exit_price) < float(invalidation_level)


# --- Bar line ----------------------------------------------------------------

_BAR_RANK = {"30m": 1, "1h": 2, "4h": 3, "1d": 4, "1w": 5}


_WEEKDAYS = {"Mon": 0, "Tue": 1, "Wed": 2, "Thu": 3, "Fri": 4, "Sat": 5, "Sun": 6}


_MONTHS = {"Jan": 1, "Feb": 2, "Mar": 3, "Apr": 4, "May": 5, "Jun": 6,
           "Jul": 7, "Aug": 8, "Sep": 9, "Oct": 10, "Nov": 11, "Dec": 12}


def parse_window_end(window, now_pt):
    """The end of a report_bar window string as an aware PT datetime.

    Window forms: '8:00 AM - 8:30 AM' (same day, times only),
    '4:00 PM - 4:00 PM' (multi-day, times only; the end is the most
    recent matching time at or before now_pt), '11/22-29, 4PM'
    (1w, numeric dates, no spaces around the dash or before AM/PM;
    the end is Nov 29 4PM), '11/29-12/6, 4PM' (1w spanning months).
    The end is the bar's close time. The day is resolved against
    now_pt (the run time): the end is the most recent matching
    day/time at or before now_pt, or the explicit date for a 1w
    window. Returns None when the window is unparseable. (The
    3-letter day abbreviations were dropped Nov 28, the user's word, and
    1w went numeric with the time once, ':00' dropped, and the spaces
    around the dash and before AM/PM dropped, Nov 28, the user's word.)"""
    if not window:
        return None
    # New 1w form (no spaces around the dash or before AM/PM):
    # '11/22-29, 4PM' or '11/29-12/6, 4PM'.
    w1 = re.match(r"^(\d{1,2})/(\d{1,2})-(\d{1,2}(?:/\d{1,2})?), "
                  r"(\d{1,2})(?::(\d{2}))? ?(AM|PM)$", window.strip())
    if w1:
        open_month = int(w1.group(1))
        open_day = int(w1.group(2))
        close_s = w1.group(3)
        hh = int(w1.group(4))
        mm = int(w1.group(5)) if w1.group(5) is not None else 0
        ampm = w1.group(6)
        if ampm == "PM" and hh != 12:
            hh += 12
        if ampm == "AM" and hh == 12:
            hh = 0
        if "/" in close_s:
            cm, cd = close_s.split("/", 1)
            month, day = int(cm), int(cd)
        else:
            day = int(close_s)
            month = open_month
            if day < open_day:
                month += 1
                if month > 12:
                    month = 1
        try:
            end_dt = dt.datetime(now_pt.year, month, day, hh, mm, tzinfo=PT)
        except ValueError:
            return None
        if end_dt > now_pt:
            try:
                end_dt = dt.datetime(now_pt.year - 1, month, day, hh, mm, tzinfo=PT)
            except ValueError:
                return None
        return end_dt
    if " - " not in window:
        return None
    start_s, end_s = window.rsplit(" - ", 1)
    end_s = end_s.strip()
    start_s = start_s.strip()
    # The time is the tail of the end side; minutes are optional and
    # the space before AM/PM is optional ('4PM' for 1w, '4:00 PM'
    # otherwise).
    tm = re.search(r"(\d{1,2})(?::(\d{2}))? ?(AM|PM)$", end_s)
    if not tm:
        return None
    hh = int(tm.group(1))
    mm = int(tm.group(2)) if tm.group(2) is not None else 0
    ampm = tm.group(3)
    if ampm == "PM" and hh != 12:
        hh += 12
    if ampm == "AM" and hh == 12:
        hh = 0
    # The date part is whatever precedes the time (trailing comma off).
    date_s = end_s[:tm.start()].strip().rstrip(",").strip()

    def explicit_date(month, day):
        # A date in now_pt's year, stepping back a year if it is in
        # the future.
        try:
            end_dt = dt.datetime(now_pt.year, month, day, hh, mm, tzinfo=PT)
        except ValueError:
            return None
        if end_dt > now_pt:
            try:
                end_dt = dt.datetime(now_pt.year - 1, month, day, hh, mm, tzinfo=PT)
            except ValueError:
                return None
        return end_dt

    if not date_s:
        # Time only (same-day or multi-day): the most recent matching
        # time at or before now_pt.
        base = now_pt.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if base > now_pt:
            base -= dt.timedelta(days=1)
        return base
    # Numeric month/day ('12/6', 1w spanning months).
    dm = re.match(r"^(\d{1,2})/(\d{1,2})$", date_s)
    if dm:
        return explicit_date(int(dm.group(1)), int(dm.group(2)))
    # Month abbreviation + day ('Nov 29', old 1w form).
    mmatch = re.match(r"^(\w{3}) (\d{1,2})$", date_s)
    if mmatch:
        month = _MONTHS.get(mmatch.group(1))
        if month is None:
            return None
        return explicit_date(month, int(mmatch.group(2)))
    # Bare day ('29', 1w same month): the month comes from the start
    # side ('11/22' or 'Nov 22').
    if re.match(r"^\d{1,2}$", date_s):
        day = int(date_s)
        sm = re.match(r"^(\d{1,2})/(\d{1,2})", start_s)
        if sm:
            month = int(sm.group(1))
            open_day = int(sm.group(2))
        else:
            sm = re.match(r"^(\w{3}) (\d{1,2})", start_s)
            if not sm:
                return None
            month = _MONTHS.get(sm.group(1))
            if month is None:
                return None
            open_day = int(sm.group(2))
        if day < open_day:
            # The close is in the next month.
            month += 1
            if month > 12:
                month = 1
        return explicit_date(month, day)
    # Weekday ('Fri', old form): the most recent matching weekday/time
    # at or before now_pt.
    wd = _WEEKDAYS.get(date_s)
    if wd is None:
        return None
    base = now_pt.replace(hour=hh, minute=mm, second=0, microsecond=0)
    days_back = (base.weekday() - wd) % 7
    cand = base - dt.timedelta(days=days_back)
    if cand > now_pt:
        cand -= dt.timedelta(days=7)
    return cand


def _short_time(t):
    """Clock time with ':00' dropped and no space before AM/PM
    ('4PM', '10:30PM'). Used by the 1w window (Nov 28)."""
    if t.minute == 0:
        return t.strftime("%-I%p")
    return t.strftime("%-I:%M%p")


def format_bar_window(open_utc, close_utc, timeframe):
    """PT window string for the monitor report's Crypto Bar line. Mirrors
    the checkers' format_report_window. The 3-letter day abbreviations
    are omitted (Nov 28) to keep the line short: the bar just
    closed, so the end is the close instant and the start is the
    interval before it. Bars show just the times, same-day or
    multi-day ("1:30 PM - 2:00 PM", "4:00 PM - 4:00 PM"): there is
    no day distinction in the output (the same-day branch and the
    multi-day branch were identical, so there is one return).
    1w is a special case (Nov 28): numeric dates, the time once
    (the close time), ':00' dropped, no spaces around the dash or
    before AM/PM. Same month: "11/22-29, 4PM". Different month:
    "11/29-12/6, 4PM". (For a CME 1w the open time differs from the
    close time, 3 PM vs 2 PM PT, and the open time is dropped; the
    close time is the one that matters.) No " PT" suffix here;
    run_bar_line appends it. PT is ZoneInfo America/Los_Angeles
    (Batch H), the same as the checkers, so PDT windows read
    correct Pacific time; the format still differs from
    checker_common's (day abbreviations dropped here), so the
    two formatters stay separate on format, not timezone."""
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


# Bar grids are owned by the instrument (lib/instrument.py); the
# report delegates instead of re-implementing the crypto UTC grid
# and the CME ET session grid. The resolver names stay module
# attributes so tests can patch them to force the fallback path.
_CRYPTO_GRID = CryptoInstrument("", "spot")
_CME_GRID = CMEInstrument("MES")
_resolve_bar_btc = _CRYPTO_GRID.report_bar_for_close
_resolve_bar_mes = _CME_GRID.report_bar_for_close


def _venue_for_path(path):
    """The venue a setup file path belongs to ("bitunix" or "ibkr"), or
    None when it cannot be determined. The path is under
    bitunix/setups, ibkr/setups, or a test dir's
    bitunix/setups / ibkr/setups (or bitunix/ / ibkr/) subdir."""
    for part in str(path).replace(os.sep, "/").split("/"):
        if part == "bitunix" or part.endswith(".bitunix"):
            return "bitunix"
        if part == "ibkr" or part.endswith(".ibkr"):
            return "ibkr"
    return None


def run_bar_line(ctx):
    """The Crypto Bar section (§4): one line for the whole run, `Crypto
    Bar: {timeframe}, {window} PT`, the crypto candle that just closed at
    this run's close instant.

    Computed from the run time and the bar grids, not from any setup's
    timeframe (Nov 27). The run's close instant is the minute just
    before the run (:00 for a :01 run, :30 for a :31 run): the run time
    floored to the previous :00/:30 boundary. The most significant
    timeframe whose bar closed at that instant wins, across the grids of
    the venues that have setups evaluated in this run (hierarchy 1w >
    1d > 4h > 1h > 30m). A grid is only consulted when its venue has at
    least one setup in the run's checker cache (Nov 27): a paused
    venue's grid never wins. At the 23:01 run the only setup was the
    crypto LTC long, so only the crypto grid counted and the Bar line
    read 1h (10-11 PM PT), not the CME 4h bar (7-11 PM PT) that closed
    at 02:00 ET. A stale report_bar from a longer-timeframe setup can no
    longer win: at the 22:01 run the LTC 4h setup's last closed bar was
    4-8 PM, but the candle that just closed at 10 PM was the 1h bar, so
    the Bar line reads 1h. If no bar closed at the run's close instant
    on any consulted grid (should not happen for a :01/:31 run, since a
    30m bar always closes), fall back to picking among the checkers'
    report_bars as before, rather than emitting a wrong Bar line.
    Returns the line, or None when no setup reports a bar and no grid
    bar resolved. The crypto spot-to-perp basis no longer rides on the
    Bar line; it goes to the run log (the spot rule is settled)."""
    now_pt = ctx.now.astimezone(PT)
    # The run's close instant: the minute just before the run.
    close_instant = None
    try:
        now_utc = ctx.now.astimezone(dt.timezone.utc)
        close_instant = now_utc.replace(second=0, microsecond=0)
        if close_instant.minute < 30:
            close_instant = close_instant.replace(minute=0)
        else:
            close_instant = close_instant.replace(minute=30)
    except Exception:
        close_instant = None
    if close_instant is not None:
        # Only the grids for venues with setups evaluated in this run
        # count (Nov 27). The checker cache is keyed by setup file
        # path, so the venue comes from the path.
        venues = set()
        for path in ctx.checker_cache:
            venue = _venue_for_path(path)
            if venue is not None:
                venues.add(venue)
        resolvers = []
        if "bitunix" in venues:
            resolvers.append(_resolve_bar_btc)
        if "ibkr" in venues:
            resolvers.append(_resolve_bar_mes)
        best = None
        best_rank = 0
        for resolve in resolvers:
            try:
                tf, open_utc, close_utc = resolve(close_instant)
            except Exception:
                continue
            rank = _BAR_RANK.get(tf, 0)
            if rank > best_rank:
                best = (tf, open_utc, close_utc)
                best_rank = rank
        if best is not None:
            tf, open_utc, close_utc = best
            window = format_bar_window(open_utc, close_utc, tf)
            return "Crypto Bar: %s, %s PT" % (tf, window)
    # Fallback (should not happen for a :01/:31 run): pick among the
    # checkers' report_bars, latest window end first, then most
    # significant timeframe.
    best = None
    best_end = dt.datetime.min.replace(tzinfo=PT)
    best_rank = 0
    for path in sorted(ctx.checker_cache):
        rb = (ctx.checker_cache[path] or {}).get("report_bar") or {}
        tf = rb.get("timeframe")
        window = rb.get("window")
        if not tf or not window:
            continue
        end = parse_window_end(window, now_pt)
        if end is None:
            end = dt.datetime.min.replace(tzinfo=PT)
        rank = _BAR_RANK.get(tf, 0)
        if end > best_end or (end == best_end and rank > best_rank):
            best = (tf, window)
            best_end = end
            best_rank = rank
    if best is None:
        return None
    return "Crypto Bar: %s, %s PT" % best


# --- Rendering ---------------------------------------------------------------

def render_block(entry, kind):
    """One friendly detail block (§4 Details). kind: 'exit', 'live', 'wait', 'skip'."""
    venue = entry["venue"]
    ticker = entry["ticker"]
    direction = entry["direction"].lower()
    lines = []
    if kind == "exit":
        _tag = outcome_tag(direction, entry.get("entry"),
                           entry.get("close"))
        marker = " (%s)" % _tag if _tag else ""
        lines.append("**%s %s closed%s — %s**"
                     % (ticker, direction, marker, venue))
        lines.append("Entry: %s" % fmt_num(entry.get("entry")))
        lines.append("Close: %s" % fmt_num(entry.get("close")))
        if entry.get("realized") is not None:
            lines.append("Realized: %+.2f %s"
                         % (entry["realized"], entry.get("realized_unit", "")))
    elif kind == "live":
        # Header carries the position's actual leverage (Nov 26
        # 20:31, leverage only): "**{ticker} {direction} — {venue},
        # {lev}x**", e.g. "**XRPUSDT long — Bitunix, 50x**". The value
        # comes from the live position payload (get_pending_positions),
        # never the setup's declared leverage and never the global
        # default. The margin mode is read from the position payload
        # where needed but is NOT shown in the header. When the leverage
        # is not known, the suffix is omitted and the plain header
        # renders, never a guessed value.
        _lev = entry.get("leverage")
        if _lev is not None:
            lines.append("**%s %s — %s, %sx**"
                         % (ticker, direction, venue, fmt_num(_lev)))
        else:
            lines.append("**%s %s — %s**" % (ticker, direction, venue))
        lines.append("Entry: %s" % fmt_num(entry.get("entry")))
        if entry.get("catch_up"):
            # ADR-0044: only a catch-up entry carries this line;
            # ordinary LIVE blocks render byte-identical.
            lines.append("Catch-up: %s; entered late"
                         % entry["catch_up"])
        now = entry.get("now_price")
        if now is not None:
            lines.append("Current: %s" % fmt_num(now))
        if entry.get("tp") is not None and now is not None:
            lines.append("TP: %s (%s)"
                         % (fmt_num(entry["tp"]),
                            fmt_distance(signed_distance(now, entry["tp"]))))
        elif entry.get("tp") is not None:
            lines.append("TP: %s" % fmt_num(entry["tp"]))
        if entry.get("sl") is not None and now is not None:
            lines.append("SL: %s (%s)"
                         % (fmt_num(entry["sl"]),
                            fmt_distance(signed_distance(now, entry["sl"]))))
        elif entry.get("sl") is not None:
            lines.append("SL: %s" % fmt_num(entry["sl"]))
        # Exit line (Nov 26): the close-based exit condition, the
        # same wording the waiting blocks use (exit_text). Omitted when
        # the setup has no exit. Plain condition, never with a
        # signed-distance parenthetical.
        if entry.get("exit") is not None:
            lines.append("Exit: %s" % entry["exit"])
            if entry.get("exit_anchors"):
                lines.append("      " + entry["exit_anchors"])
        if entry.get("unrealized") is not None:
            lines.append("Unrealized: %+.2f (%s)"
                         % (entry["unrealized"], entry.get("unrealized_unit", "")))
        if entry.get("unverified"):
            lines.append("Unverified this run")
    elif kind == "skip":
        # SKIP block (§4 SKIP): Trigger/Target/Current/Reason only. No
        # TP signed-distance, no Exit, no Status line (it is not a
        # waiting block). Target omitted when there is none; Current
        # omitted when no live price was read.
        lines.append("**%s %s — %s**" % (ticker, direction, venue))
        lines.append("Trigger: %s" % entry.get("trigger"))
        if entry.get("trigger_anchors"):
            lines.append("         " + entry["trigger_anchors"])
        if entry.get("target") is not None:
            lines.append("Target: %s" % fmt_num(entry["target"]))
        if entry.get("current") is not None:
            lines.append("Current: %s" % fmt_num(entry["current"]))
        lines.append("Reason: %s" % entry.get("reason"))
    elif kind == "error" and entry.get("feed_down"):
        # Feed-down ERROR block (ADR-0036, owner's pick Dec 22,
        # 2026): an open position whose exit feed is stale or down
        # renders in ERROR, not LIVE (unverified) and never nowhere.
        # The position's own terms carry over (Entry/TP/SL/Exit, no
        # Current or Unrealized: nothing was read this run), then
        # the Reason. The header carries leverage like a live block
        # when it was recorded at entry.
        _lev = entry.get("leverage")
        if _lev is not None:
            lines.append("**%s %s — %s, %sx (error)**"
                         % (ticker, direction, venue, fmt_num(_lev)))
        else:
            lines.append("**%s %s — %s (error)**"
                         % (ticker, direction, venue))
        lines.append("Entry: %s" % fmt_num(entry.get("entry")))
        if entry.get("tp") is not None:
            lines.append("TP: %s" % fmt_num(entry["tp"]))
        if entry.get("sl") is not None:
            lines.append("SL: %s" % fmt_num(entry["sl"]))
        if entry.get("exit") is not None:
            lines.append("Exit: %s" % entry["exit"])
            if entry.get("exit_anchors"):
                lines.append("      " + entry["exit_anchors"])
        lines.append("Reason: %s" % entry.get("reason"))
    elif kind == "error":
        # ERROR block (§4 ERROR): Trigger/Target/Current/Reason, like a
        # skip block, but the header carries (error) so it reads as a
        # failure needing attention, not a skipped trigger.
        lines.append("**%s %s — %s (error)**" % (ticker, direction, venue))
        lines.append("Trigger: %s" % entry.get("trigger"))
        if entry.get("trigger_anchors"):
            lines.append("         " + entry["trigger_anchors"])
        if entry.get("target") is not None:
            lines.append("Target: %s" % fmt_num(entry["target"]))
        if entry.get("current") is not None:
            lines.append("Current: %s" % fmt_num(entry["current"]))
        lines.append("Reason: %s" % entry.get("reason"))
    else:  # wait
        lines.append("**%s %s — %s (waiting)**" % (ticker, direction, venue))
        if entry.get("wait_kind") in ("price", "line"):
            lines.append("Trigger: %s" % entry.get("trigger"))
            if entry.get("trigger_anchors"):
                lines.append("         " + entry["trigger_anchors"])
        elif entry.get("wait_kind") == "line_limit":
            # Waiting line limit (Tony, Dec 19, 2026): the Entry
            # line names the line (timeframe, line-limit, trend
            # by slope) above the Limit price, anchors indented
            # under it aligned with the condition text (7
            # spaces; Telegram renders any indent as the
            # constant 2 em tab, hanging long pairs before the
            # arrow). Plain limits and triggers are unchanged.
            lines.append("Entry: %s" % entry.get("entry_text"))
            if entry.get("entry_anchors"):
                lines.append("       " + entry["entry_anchors"])
            lines.append("Limit: %s" % fmt_num(entry.get("limit")))
        else:
            lines.append("Limit: %s" % fmt_num(entry.get("limit")))
        # Current price, right under the trigger/limit (Nov 26):
        # the same Current line live blocks carry, so a waiting trade
        # shows where the price is now relative to its trigger. Omitted
        # when the checker did not return a live price. Plain level,
        # never with a signed-distance parenthetical (live-only rule).
        now = entry.get("now_price")
        if now is not None:
            lines.append("Current: %s" % fmt_num(now))
        # TP is the plain level only (Nov 26): the signed-distance
        # parenthetical appears only in live (in-trade) blocks. There is
        # no SL line in a waiting block; if one is ever added it follows
        # the same rule (plain level, no distance).
        if entry.get("tp") is not None:
            lines.append("TP: %s" % fmt_num(entry["tp"]))
        if entry.get("exit") is not None:
            lines.append("Exit: %s" % entry["exit"])
            if entry.get("exit_anchors"):
                lines.append("      " + entry["exit_anchors"])
    # Origin (Dec 18, 2026): a suggested (AI) setup carries a
    # "From: AI" line right under its block header, every block
    # kind; a user setup (origin absent/user) shows nothing, so
    # existing blocks render byte-identical.
    if entry.get("origin") == "ai":
        lines.insert(1, "From: AI")
    return "\n".join(lines)


def render_report(ctx):
    """Render the Format 1 report (§4). Returns the report string, or None
    for silence (nothing closed, nothing live, nothing waiting, nothing
    skipped, nothing in error, both venues ok). The Bar line alone never
    makes a report: a bar closing with no trigger is deliberately silent.
    Structure: health line / compact state lines (EXIT/LIVE/WAIT/SKIP/
    ERROR) / Bar (one line for the whole run) / position blocks. No Events
    section: expiry and terminal failures render in SKIP, retryable
    failures and attention items render in ERROR. Sections are joined with
    a blank line; an empty section is omitted entirely (no blank line left
    behind)."""
    ibkr = ctx.venues.get("ibkr")
    bitunix = ctx.venues.get("bitunix")
    both_ok = (ibkr is None or ibkr.status == "ok") and (
        bitunix is None or bitunix.status == "ok")
    sections = []
    if not both_ok:
        sections.append("IBKR %s · Bitunix %s" % (
            ibkr.label() if ibkr else "ok",
            bitunix.label() if bitunix else "ok"))
    state_lines = []
    if ctx.exits:
        def _exit_item(e):
            _tag = outcome_tag(e["direction"], e.get("entry"),
                               e.get("close"))
            marker = " (%s)" % _tag if _tag else ""
            return "%s %s%s" % (e["ticker"], e["direction"].lower(), marker)
        state_lines.append("**EXIT:** " + ", ".join(
            _exit_item(e) for e in ctx.exits))
    if ctx.live:
        state_lines.append("**LIVE:** " + ", ".join(
            "%s %s%s" % (p["ticker"], p["direction"].lower(),
                         " (unverified)" if p.get("unverified") else "")
            for p in ctx.live))
    if ctx.waiting:
        # A line setup has no single price, so its WAIT item carries
        # the trigger text instead of @price (Nov 28): 'BTC short
        # — 4h close under uptrend' (succinct wording Dec 18,
        # 2026). Price and limit entries keep @price as before.
        def _wait_item(w):
            if w.get("wait_kind") == "line":
                return "%s %s — %s" % (w["ticker"],
                                       w["direction"].lower(), w["trigger"])
            # @price raw as before; a missing limit renders @?,
            # never @None (Batch H P2).
            limit = w.get("limit")
            return "%s %s @%s" % (w["ticker"], w["direction"].lower(),
                                  "?" if limit is None else limit)
        state_lines.append("**WAIT:** " + ", ".join(_wait_item(w)
                                                    for w in ctx.waiting))
    if ctx.skipped:
        state_lines.append("**SKIP:** " + ", ".join(
            "%s %s" % (s["ticker"], s["direction"].lower())
            for s in ctx.skipped))
    if ctx.error_items:
        state_lines.append("**ERROR:** " + ", ".join(
            "%s %s" % (e["ticker"], e["direction"].lower())
            for e in ctx.error_items))
    if state_lines:
        sections.append("\n".join(state_lines))
    if not sections:
        return None
    bar = run_bar_line(ctx)
    if bar:
        sections.append(bar)
    blocks = []
    for e in ctx.exits:
        blocks.append(render_block(e, "exit"))
    for p in ctx.live:
        blocks.append(render_block(p, "live"))
    for w in ctx.waiting:
        blocks.append(render_block(w, "wait"))
    for s in ctx.skipped:
        blocks.append(render_block(s, "skip"))
    for e in ctx.error_items:
        blocks.append(render_block(e, "error"))
    if blocks:
        sections.append("\n\n".join(blocks))
    return "\n\n".join(sections)


def heartbeat_line(ctx):
    """The daily heartbeat (§4): at the 20:01 PT run, one line to the Trader
    chat even if the run would otherwise be silent. Returns the line, or
    None if this is not the 20:01 run. When IBKR is paused (Feature 2), the
    counts reflect Bitunix only and the line notes IBKR is paused."""
    now_pt = ctx.now.astimezone(PT)
    if now_pt.hour != HEARTBEAT_HOUR_PT or now_pt.minute != HEARTBEAT_MINUTE_PT:
        return None
    n = ctx.watching_count
    m = ctx.in_trade_total
    paused = ", IBKR paused" if getattr(ctx, "ibkr_paused", False) else ""
    if n == 0 and m == 0:
        return ("Heartbeat: alive, 0 watching, 0 in trade, nothing to report"
                + paused)
    return "Heartbeat: alive, %d watching, %d in trade%s" % (n, m, paused)


# --- Report entries (collected through the run) ------------------------------

def collect_error(ctx, setup, reason, current=None):
    """Record an ERROR item for the report (§4 ERROR). A setup that failed
    this run in a way that needs attention but is not a skip: a retryable
    entry failure, a pairing refusal, or a market-close trigger needing
    manual entry. This is a report-time category only: the setup status
    is unchanged (a retryable failure stays trigger_retry; a pairing
    refusal or market-close stay watching). The fuller text stays in the
    run log; the report carries the short Reason label. An ERROR item is
    never also in WAIT: a retryable failure is trigger_retry (not
    watching), a retryable limit placement has no order yet (the limit
    WAIT branch requires one), and a pairing refusal or market-close
    trigger skips the line WAIT append (the append checks ctx.error_items
    first)."""
    venue = setup["venue"]
    ctx.error_items.append({
        "ticker": store.ticker_for(setup),
        "direction": _direction_label(setup),
        "venue": venue_label(venue),
        "setup_id": setup["id"],
        "trigger": _safe_trigger_text(setup),
        "trigger_anchors": _safe_trigger_anchors(ctx, setup),
        "target": setup.get("target"),
        "current": current,
        "reason": reason,
        "origin": setup.get("origin"),
    })


def collect_feed_error(ctx, setup, venue, reason):
    """Record a feed-down ERROR item for a setup holding exposure
    (in trade, or a partial held) whose exit feed is stale or down
    this run (ADR-0036). It replaces the LIVE (unverified) entry for
    blindness and the missing entry for a checker feed error: the
    position is listed, loudly, with its terms and the reason its
    exit was not checked. Recording one also marks the run feed-down
    so the monitor schedules five-minute retries until the next
    regular poll. Deduped by setup id: one block per position."""
    sid = setup.get("id")
    reasons = getattr(ctx, "feed_down_reasons", None)
    if reasons is not None and not any(
            r.get("setup_id") == sid for r in reasons):
        reasons.append({"setup_id": sid, "venue": venue,
                        "detail": reason})
    if any(e.get("setup_id") == sid for e in ctx.error_items):
        return
    try:
        exit_line = exit_text(setup)
    except store.SetupError:
        exit_line = None
    ctx.error_items.append({
        "ticker": store.ticker_for(setup),
        "direction": _direction_label(setup),
        "venue": venue_label(venue),
        "setup_id": sid,
        "feed_down": True,
        "entry": setup.get("entry_price"),
        "tp": setup.get("target"),
        "sl": store.stop_of(setup),
        "exit": exit_line,
        "exit_anchors": exit_anchor_pair(setup, _ctx_zone(ctx))
        if exit_line else None,
        "leverage": setup.get("position_leverage"),
        "reason": reason,
        "origin": setup.get("origin"),
    })


def collect_skip(ctx, setup, reason, current=None):
    """Record a SKIP item for the report (§4 SKIP). A setup that met its
    trigger this run but was not entered because a guard failed, or that
    reached a terminal non-entry outcome (expiry, a limit order cancelled
    on the exchange). This is a report-time category only: the guard logic
    and the setup status are unchanged (a past-target setup is still
    terminal closed_past_target; a cap-skipped setup still stays watching;
    an expired setup is still terminal expired). The fuller text stays in
    the run log; the report carries the short Reason label."""
    venue = setup["venue"]
    ctx.skipped.append({
        "ticker": store.ticker_for(setup),
        "direction": _direction_label(setup),
        "venue": venue_label(venue),
        "setup_id": setup["id"],
        "trigger": _safe_trigger_text(setup),
        "trigger_anchors": _safe_trigger_anchors(ctx, setup),
        "target": setup.get("target"),
        "current": current,
        "reason": reason,
        "origin": setup.get("origin"),
    })



# LIVE / EXIT / WAIT entry builders (Dec 10, monitor split step 8). The
# dicts are the exact entries the monitor appended inline before the
# split; render_block / render_report read them unchanged.

def collect_live(ctx, setup, venue, checker_out, unrealized, position=None):
    """Record a LIVE entry for an in-trade setup evaluated this run
    (still open after the exit check). `position` is the Bitunix live
    position payload (its actual leverage/margin mode, Nov 26, feed the
    live-block header) or None for IBKR. Unverified when the venue is
    not ok this run."""
    entry = {
        "ticker": store.ticker_for(setup),
        "direction": _direction_label(setup),
        "venue": venue_label(venue), "setup_id": setup["id"],
        "entry": setup.get("entry_price"), "tp": setup.get("target"),
        "sl": store.stop_of(setup),
        "exit": exit_text(setup),
        "exit_anchors": exit_anchor_pair(setup, _ctx_zone(ctx)),
        "unrealized": unrealized, "unrealized_unit": realized_unit(venue),
        "now_price": checker_out.get("now_price"),
        "report_bar": checker_out.get("report_bar"),
    }
    if position is not None:
        entry["basis"] = checker_out.get("basis")
    venue_status = ctx.venues[venue]
    # Blindness is per timeframe (audit item 12): a live setup on a
    # fresh timeframe is verified even when another timeframe on the
    # same venue probed stale. The timeframe that counts is the one
    # this setup's status needs (ADR-0033): the exit's when in trade.
    entry["unverified"] = any(
        venue_status.blocks_timeframe(timeframe)
        for _role, timeframe in store.needed_timeframes(setup))
    if position is not None:
        # The position's actual leverage/margin mode (Nov 26): from
        # the live position payload, for the live-block header.
        entry["leverage"] = position.get("leverage")
        entry["margin_mode"] = position.get("marginMode")
    entry["category"] = setup.get("category")
    entry["origin"] = setup.get("origin")
    ctx.live.append(entry)


def collect_exit(ctx, setup, close_price, realized, checker_out,
                 new_status):
    """Record an EXIT entry (a setup closed this run) for the report."""
    venue = setup["venue"]
    ctx.exits.append({
        "ticker": store.ticker_for(setup),
        "direction": store.direction_of(setup).upper(),
        "venue": venue_label(venue),
        "setup_id": setup["id"], "entry": setup.get("entry_price"),
        "close": close_price,
        "realized": realized,
        "realized_unit": realized_unit(venue),
        "report_bar": checker_out.get("report_bar"),
        "basis": checker_out.get("basis"),
        "status": new_status,
        "review": setup.get("review"),
        "origin": setup.get("origin"),
    })


def collect_unverified_live(ctx, st, venue, path):
    """Record an unverified LIVE entry for an in-trade setup on a venue
    that is offline / expired this run (Bug 3, Nov 26; blindness
    renders in ERROR instead, ADR-0036): the
    position exists, it just cannot be verified. `st` is the setup dict
    as read from `path` (raw: it may fail validation, e.g. an invalid
    direction; rendering must not crash or invent a side)."""
    try:
        exit_line = exit_text(st)
    except store.SetupError:
        exit_line = None
    ctx.live.append({
        "ticker": store.ticker_for(st),
        "direction": _direction_label(st),
        "venue": venue_label(venue),
        "setup_id": st.get("id") or os.path.basename(path)[:-5],
        "entry": st.get("entry_price"),
        "tp": st.get("target"),
        "sl": store.stop_of(st),
        "unrealized": None, "unrealized_unit":
            realized_unit(venue),
        "exit": exit_line,
        "exit_anchors": exit_anchor_pair(st, _ctx_zone(ctx))
        if exit_line else None,
        "now_price": None, "report_bar": None,
        "unverified": True,
        # The position's actual leverage/margin mode (the user
        # Nov 26), recorded at entry time; absent for
        # positions entered before this build, so the
        # header renders plain, never a guessed value.
        "leverage": st.get("position_leverage"),
        "margin_mode": st.get("position_margin_mode"),
        "category": st.get("category"),
        "origin": st.get("origin"),
    })


def collect_waiting(ctx, setup, venue, path):
    """Record the WAIT entry for a setup that is `watching` after this
    run, by entry type: a resting limit or line limit (@ its limit /
    stored line_limit_price), a price entry (@ its trigger_price, with
    the trigger text), or a line entry (the line condition, no @price;
    skipped when the setup already has an ERROR item this run, the
    ERROR-never-also-in-WAIT invariant). A market entry, or a limit
    with no order yet, has no WAIT entry."""
    sid = setup["id"]
    etype = store.entry_type(setup)
    # A partial whose exit feed is down already has its feed-down
    # ERROR block (ADR-0036); it is never also in WAIT.
    if any(e.get("setup_id") == sid and e.get("feed_down")
           for e in ctx.error_items):
        return
    if etype in ("line", "line_limit") and any(
            e.get("setup_id") == sid for e in ctx.error_items):
        # ERROR-never-also-in-WAIT for line entries (a line limit
        # with a checker error reports ERROR, not WAIT). Other
        # entry types keep their existing rendering: extending
        # the invariant to price/limit changes the golden-pinned
        # report (a market-close manual-entry setup renders in
        # both WAIT and ERROR), and the report format changes
        # only on the owner's word (Batch H: stopped, flagged).
        return
    now_price = (ctx.checker_cache.get(path) or {}).get("now_price")
    base = {
        "ticker": store.ticker_for(setup),
        "direction": _direction_label(setup),
        "venue": venue_label(venue),
        "setup_id": sid,
    }
    if etype == "limit" and setup.get("order_id"):
        entry = dict(base, limit=setup.get("limit_price"))
    elif etype == "line_limit" and setup.get("order_id"):
        # Entry line above Limit (Tony, Dec 19, 2026), stored
        # line_limit_price as the @price / Limit value (Dec 9).
        entry = dict(base, limit=setup.get("line_limit_price"),
                     wait_kind="line_limit",
                     entry_text=line_limit_entry_text(setup),
                     entry_anchors=trigger_anchor_pair(
                         setup, _ctx_zone(ctx)))
    elif etype == "price":
        entry = dict(base, limit=setup.get("trigger_price"),
                     wait_kind="price", trigger=trigger_text(setup))
    elif etype == "line":
        # The waiting trigger wording is computed (Dec 18, 2026:
        # "1d close under uptrend"), never the authored `trigger`
        # text, which stays in the file as the human description
        # the journal terms show. SKIP/ERROR already computed
        # theirs; WAIT now matches, so a verbose authored string
        # cannot keep the old wording alive.
        entry = dict(base, wait_kind="line",
                     trigger=skip_trigger_text(setup),
                     trigger_anchors=trigger_anchor_pair(
                         setup, _ctx_zone(ctx)))
    else:
        return
    if entry.get("wait_kind") != "line" \
            and entry.get("limit") is None:
        # Resting order with no recorded price is corrupt
        # runtime state: flag it, never render "@None".
        collect_error(ctx, setup,
                      "resting order with no recorded limit price "
                      "(NEEDS AGENT)", now_price)
        return
    entry.update({
        "tp": setup.get("target"),
        "exit": exit_text(setup),
        "exit_anchors": exit_anchor_pair(setup, _ctx_zone(ctx)),
        "now_price": now_price,
        "category": setup.get("category"),
        "origin": setup.get("origin"),
    })
    ctx.waiting.append(entry)


def collect_entered(ctx, setup, venue, path):
    """Record the LIVE entry for a setup that entered this run (it
    renders as a LIVE block on the entry run, not just from the next
    run). The position just filled, so unrealized is 0.0; the next run
    reads the real unrealized. The header carries the position's actual
    leverage (recorded by Placement's record_fill); when not known
    (dry-run, or the fill could not be read) the plain header renders."""
    ctx.live.append({
        "ticker": store.ticker_for(setup),
        "direction": _direction_label(setup),
        "venue": venue_label(venue),
        "setup_id": setup["id"],
        "entry": setup.get("entry_price"),
        "tp": setup.get("target"),
        "sl": store.stop_of(setup),
        "exit": exit_text(setup),
        "exit_anchors": exit_anchor_pair(setup, _ctx_zone(ctx)),
        "unrealized": 0.0,
        "unrealized_unit": realized_unit(venue),
        "now_price": (ctx.checker_cache.get(path) or {}).get("now_price"),
        "catch_up": catch_up_text(ctx.checker_cache.get(path)),
        "unverified": False,
        "leverage": setup.get("position_leverage"),
        "margin_mode": setup.get("position_margin_mode"),
        "category": setup.get("category"),
        "origin": setup.get("origin"),
    })
