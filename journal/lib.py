"""Shared pure trade helpers for the journal and the outbox jobs.

This module has no I/O and no dependencies beyond the standard library.
It is the single implementation of the subtle rules, so the journal app
(on the journal host) and the outbox jobs (on the agent VM) never drift:

- effective leverage and margin, including the pre-default era (the
  account was 50x before the 5x global default was set on Nov 26, 2026)
- the test-trade rule (margin under the threshold is a test, hidden)
- the outcome rule (win / loss / scratch)
- the published message bodies (entry, exit, digest) and the log-card
  reason strings, matching the mockup's format

No em dashes anywhere in user-facing text.
"""

import json
import os
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

PT_ZONE = ZoneInfo("America/Los_Angeles")

# Test-trade threshold (USD margin). The five real trades compute to
# 19.61-20.00 margin (qty rounded to whole coins, so the notional is just
# under $1000); the permutation tests compute to $5 or less at their real
# leverage. $10 sits in the middle of that gap and implements the design
# doc's "at or around $20 margin" (a strict < $20 reading would hide the
# five, which is wrong). Named, not hardcoded in callers.
TEST_MARGIN_THRESHOLD_USD = 10.0

# The account's leverage before the global Bitunix default was set
# (Nov 26, 2026, bitunix-defaults.json). Documented in the xrp-long
# setup note: "the account's 50x default". Setups created before the
# defaults file existed, with no declared or recorded leverage, used it.
PRE_DEFAULT_LEVERAGE = 50

# Statuses that mean a position was actually opened and then closed.
CLOSED_WITH_POSITION = ("closed_tp", "closed_exit", "closed_other",
                        "closed_manual")
# Terminal statuses where no position was ever opened.
NEVER_ENTERED_STATUSES = ("expired", "discarded", "closed_past_target")


def base_symbol(symbol):
    """Short ticker for display and headlines: XAGUSDT -> XAG, BTCUSDT -> BTC.

    Strips a trailing USDT (or USD) and a trailing .P (perp) suffix.
    """
    if not symbol:
        return ""
    s = str(symbol)
    if s.endswith(".P"):
        s = s[:-2]
    if s.endswith("USDT"):
        s = s[:-4]
    elif s.endswith("USD"):
        s = s[:-3]
    return s


def format_price(price):
    """Format a price with trailing zeros stripped: 45.0 -> "45",
    0.8630 -> "0.863", 58156.7 -> "58156.7". Returns "" for None."""
    if price is None:
        return ""
    if isinstance(price, str):
        try:
            price = float(price)
        except ValueError:
            return price
    if price == int(price):
        return str(int(price))
    return ("%f" % price).rstrip("0").rstrip(".")


def money(n):
    """Signed dollars with two decimals: +67.81, -31.11, 0.00."""
    if n is None:
        return ""
    return ("+" if n > 0 else "-" if n < 0 else "") + "%.2f" % abs(n)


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

    NOTE: lib/report.py carries an identical copy for the monitor
    report. The trading core must not import the journal package
    (the journal/outbox layer is a removable add-on) and the
    journal is standalone, so the two copies are pinned by
    identical test vectors in journal/tests/test_lib.py and
    execution/tests/test_outcome_tag.py. Change both or neither.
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

def _parse_created(setup):
    """Parse a setup's created timestamp to an aware datetime, or None."""
    raw = setup.get("created")
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def effective_leverage(setup, defaults=None, defaults_mtime=None):
    """The leverage a setup's entry used.

    Order: the setup's declared leverage, then the position's recorded
    leverage (written by the monitor at entry), then the global default
    for setups created after the defaults file existed, then the
    account's pre-default leverage (50x) for setups created before it.
    Returns None when nothing determines it.
    """
    if setup.get("leverage") is not None:
        return setup["leverage"]
    if setup.get("position_leverage") is not None:
        return setup["position_leverage"]
    created = _parse_created(setup)
    if defaults is not None and defaults.get("leverage") is not None:
        if defaults_mtime is None or created is None or created >= defaults_mtime:
            return defaults["leverage"]
    if created is not None and defaults_mtime is not None and created < defaults_mtime:
        return PRE_DEFAULT_LEVERAGE
    if defaults is not None and defaults.get("leverage") is not None:
        return defaults["leverage"]
    return None


def entry_price_for_margin(setup):
    """The price the margin was computed at: the entry fill when the
    setup entered, else the trigger or limit price it was sized at."""
    if setup.get("entry_price") is not None:
        return setup["entry_price"]
    if setup.get("trigger_price") is not None:
        return setup["trigger_price"]
    if setup.get("limit_price") is not None:
        return setup["limit_price"]
    return None


def margin_usd(setup, defaults=None, defaults_mtime=None):
    """The margin (USD) a setup was sized with.

    Uses position_margin_usd when the setup records it (ground truth),
    else size x price / leverage. Price is the entry fill, else the
    trigger or limit price. Returns None when it cannot be determined.
    """
    if setup.get("position_margin_usd") is not None:
        try:
            return float(setup["position_margin_usd"])
        except (TypeError, ValueError):
            pass
    size = setup.get("size")
    price = entry_price_for_margin(setup)
    lev = effective_leverage(setup, defaults, defaults_mtime)
    if size is None or price is None or lev is None:
        return None
    try:
        return float(size) * float(price) / float(lev)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def is_test_trade(setup, defaults=None, defaults_mtime=None,
                  threshold=TEST_MARGIN_THRESHOLD_USD):
    """True when a setup is a test trade: its margin is under the
    threshold. Setups whose margin cannot be determined are NOT tests
    (fail open, so a real trade is never hidden by a data gap)."""
    m = margin_usd(setup, defaults, defaults_mtime)
    if m is None:
        return False
    return m < threshold


def is_open_setup(setup):
    """True when a setup currently holds a position."""
    return setup.get("status") == "in_trade"


def is_waiting_setup(setup):
    """True when a setup is waiting for its entry conditions."""
    return setup.get("status") in ("watching", "trigger_retry")


def _line_slope(line_cfg):
    """The line's slope sign source: stored log_slope_per_bar,
    anchor prices as fallback for a raw dict without one, None
    when neither reads. Display only.

    NOTE: lib/report.py carries an identical copy; pinned by
    identical vectors. Change both or neither."""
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
    """The trend word for a line: "uptrend" rising, "downtrend"
    falling, "the line" flat/unreadable (Dec 18, 2026).

    NOTE: lib/report.py carries an identical copy; pinned by
    identical vectors. Change both or neither."""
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
    never a letter guessed from slope. Flat shows the letter
    alone, or nothing when legacy.

    Daily/weekly lines: UTC bar dates, no zone suffix
    ("2026-12-05 -> 2026-12-17 L+"). Intraday lines: stored
    UTC converted to the display zone (config, default
    America/Los_Angeles), dateTHH (dateTHH:MM only when minutes are nonzero) with the derived zone
    suffix ("2026-12-05T04 -> 2026-12-05T20 H- PST").
    Returns None when either anchor time is
    missing/unparseable.

    NOTE: lib/report.py carries an identical copy; pinned by
    identical vectors in journal/tests/test_lib.py and
    execution/tests/test_anchor_nomenclature.py. Change both
    or neither.
    """
    if not isinstance(line_cfg, dict):
        return None
    times = []
    for key in ("anchor1", "anchor2"):
        a = line_cfg.get(key)
        raw = a.get("time_utc") if isinstance(a, dict) else None
        try:
            times.append(datetime.strptime(
                str(raw), "%Y-%m-%d %H:%M").replace(
                    tzinfo=timezone.utc))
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
    local = [t.astimezone(zone or PT_ZONE) for t in times]
    stamps = [t.strftime("%Y-%m-%dT%H" if t.minute == 0
                         else "%Y-%m-%dT%H:%M") for t in local]
    zones = [t.tzname() for t in local]
    zone_name = zones[0] if zones[0] == zones[1] else \
        "%s/%s" % tuple(zones)
    return "%s -> %s %s%s" % (stamps[0], stamps[1],
                              (tag + " ") if tag else "", zone_name)


def _with_anchors(text, line_cfg, timeframe, zone=None):
    pair = anchor_pair_text(line_cfg, timeframe, zone)
    return "%s (%s)" % (text, pair) if pair else text


def read_display_timezone(path):
    """The display timezone from the synced config
    (display-timezone.json beside bitunix-defaults.json,
    {"timezone": "<IANA name>"}). Missing/unparseable/unknown
    is America/Los_Angeles: display config never breaks the
    journal. One config change redisplays every anchor."""
    try:
        with open(path) as f:
            data = json.load(f)
        return ZoneInfo(data["timezone"])
    except Exception:
        return PT_ZONE


def line_limit_entry_text(setup):
    """Entry condition for a waiting line-limit setup (Tony,
    Dec 19, 2026): "{line timeframe} line-limit {trend}", trend
    word from the line slope; flat/unreadable reads
    "{timeframe} line-limit on the line".

    NOTE: lib/report.py carries an identical copy; pinned by
    identical vectors. Change both or neither."""
    tf = setup.get("line_timeframe") or setup.get("timeframe") or ""
    trend = line_trend_word(setup.get("line_limit"))
    if trend == "the line":
        return ("%s line-limit on the line" % tf if tf
                else "line-limit on the line")
    return ("%s line-limit %s" % (tf, trend) if tf
            else "line-limit %s" % trend)


def _published_anchor_line(label, line_cfg, timeframe, zone=None):
    """Indented anchor pair under a published condition label.

    The indent aligns the pair under the condition text
    ("Trigger: " is 9 chars, "Entry: " 7, "Exit: " 6), matching
    the monitor block. None when the pair cannot be read, so a
    published body never invents anchors."""
    pair = anchor_pair_text(line_cfg, timeframe, zone)
    if not pair:
        return None
    return " " * (len(label) + 2) + pair


def published_entry_condition_lines(setup, zone=None):
    """Entry-condition lines for a published body (Tony, Dec 20,
    2026, 10:35 PM PT): a line trigger and a line limit carry
    their anchor pair indented under Trigger/Entry, the same
    nomenclature as the monitor (daily UTC dates, intraday in
    the display zone, PT by default). Plain-limit, price-trigger,
    and market entries have no line, so no condition lines."""
    direction = (setup.get("direction") or "").lower()
    if setup.get("line_limit") is not None:
        lines = ["Entry: %s" % line_limit_entry_text(setup)]
        anchor = _published_anchor_line(
            "Entry", setup.get("line_limit"),
            setup.get("line_timeframe") or setup.get("timeframe"), zone)
        if anchor:
            lines.append(anchor)
        return lines
    if setup.get("line") is not None:
        word = "over" if direction == "long" else "under"
        tf = setup.get("timeframe") or ""
        trend = line_trend_word(setup.get("line"))
        text = ("%s close %s %s" % (tf, word, trend) if tf
                else "close %s %s" % (word, trend))
        lines = ["Trigger: %s" % text]
        anchor = _published_anchor_line(
            "Trigger", setup.get("line"),
            setup.get("line_timeframe") or tf,
            zone)
        if anchor:
            lines.append(anchor)
        return lines
    return []


def published_exit_condition_lines(setup, zone=None):
    """Exit-condition lines for a published body: "Exit: ..."
    plus the indented anchor pair for a line exit (Tony, Dec 20,
    2026, 10:35 PM PT). Empty when the setup has no exit."""
    ex = exit_description(setup)
    if not ex:
        return []
    lines = ["Exit: %s" % ex]
    exit_cfg = setup.get("exit") or {}
    if exit_cfg.get("line") is not None:
        anchor = _published_anchor_line(
            "Exit", exit_cfg.get("line"),
            exit_cfg.get("timeframe") or setup.get("timeframe"), zone)
        if anchor:
            lines.append(anchor)
    return lines


def waiting_entry_line(setup, zone=None):
    """The entry-condition line for a waiting setup, or None when the
    setup has no entry condition to show: a market entry (it places
    immediately, so there is no trigger), or a line limit whose price
    has not been placed yet (no stored line_limit_price).

    Line limit: "Entry: <line timeframe> line-limit <trend>",
    its anchor pair indented under Entry, above
    "Line limit: <stored line_limit_price>" (Tony, Dec 19,
    2026, matching the monitor waiting block; pair added to
    published bodies Dec 20, 2026, 10:35 PM PT). Plain
    limit: "Limit: <limit_price>". Price trigger: "Trigger: close
    above/below <trigger_price>" by direction. Line trigger: the
    computed succinct wording (Dec 18, 2026), "Trigger: 1d close
    under uptrend" / "1d close over downtrend", trend word from
    the line slope, a flat line reading "close over/under the
    line". The authored `trigger` text stays in the file as the
    human description the journal terms show; it no longer
    overrides the waiting line, matching the monitor report.
    A line trigger carries its anchor pair indented under
    Trigger (Dec 20, 2026, 10:35 PM PT).
    """
    if setup.get("line_limit") is not None:
        price = setup.get("line_limit_price")
        if price is None:
            return None
        return "\n".join(
            published_entry_condition_lines(setup, zone)
            + ["Line limit: %s" % format_price(price)])
    if setup.get("line") is not None:
        return "\n".join(published_entry_condition_lines(setup, zone))
    if setup.get("limit_price") is not None:
        return "Limit: %s" % format_price(setup["limit_price"])
    if setup.get("trigger_price") is not None:
        direction = (setup.get("direction") or "").lower()
        word = "above" if direction == "long" else "below"
        return ("Trigger: close %s %s"
                % (word, format_price(setup["trigger_price"])))
    return None


def never_entered(setup):
    """True when a setup never opened a position."""
    return setup.get("entry_price") is None


def exit_description(setup, include_anchors=False, zone=None):
    """Human-readable exit: "1d close over 45" (short) or
    "1d close below 0.9605" (long); a line exit names the trend
    from the exit line's slope (Dec 18, 2026), matching the
    monitor report: "1d close above downtrend" for a short over
    a falling line, "1d close below uptrend" for a long under a
    rising line, flat/unreadable keeping "the line". Returns ""
    when the setup has no exit. include_anchors appends the
    compact anchor pair in parentheses (journal Terms);
    published bodies use published_exit_condition_lines, which
    puts the pair on its own indented line under Exit (Dec 20,
    2026, 10:35 PM PT)."""
    ex = setup.get("exit")
    if not ex:
        return ""
    tf = ex.get("timeframe") or setup.get("timeframe") or ""
    direction = (setup.get("direction") or "").lower()
    if ex.get("line") is not None:
        word = "above" if direction == "short" else "below"
        trend = line_trend_word(ex.get("line"))
        text = ("%s close %s %s" % (tf, word, trend) if tf
                else "close %s %s" % (word, trend))
        if include_anchors:
            text = _with_anchors(text, ex.get("line"), tf, zone)
        return text
    price = ex.get("price")
    word = "over" if direction == "short" else "below"
    if tf:
        return "%s close %s %s" % (tf, word, format_price(price))
    return "close %s %s" % (word, format_price(price))


def entry_reason(setup):
    """The log-card Reason for an entry, derived from the setup's entry.

    Uses the setup's own trigger wording when it has one, else the entry
    type. A market entry (no entry type) is on the user's word.
    """
    direction = (setup.get("direction") or "").lower()
    if setup.get("trigger"):
        return str(setup["trigger"])
    if setup.get("line"):
        tf = setup.get("line_timeframe") or setup.get("timeframe") or ""
        word = "below" if direction == "short" else "above"
        return "%s close %s the line" % (tf, word) if tf else "close %s the line" % word
    if setup.get("trigger_price") is not None:
        tf = setup.get("timeframe") or ""
        word = "over" if direction == "long" else "below"
        return "%s close %s %s" % (tf, word, format_price(setup["trigger_price"])) if tf \
            else "close %s %s" % (word, format_price(setup["trigger_price"]))
    if setup.get("limit_price") is not None:
        return "Limit fill at %s" % format_price(setup["limit_price"])
    base = "Market %s on the user's word" % direction
    ex = exit_description(setup)
    if ex:
        # "1d close over 45" -> "1d close above 45 exits" in reason wording
        ex_word = ex.replace("over", "above")
        return "%s, %s exits" % (base, ex_word)
    return base


def exit_reason(setup):
    """The log-card Reason for an exit, from the close status."""
    status = setup.get("status")
    if status == "closed_tp":
        target = setup.get("target")
        return "TP hit - TP %s hit" % format_price(target) if target is not None \
            else "TP hit"
    if status == "closed_exit":
        ex = exit_description(setup)
        return "Exit condition - %s" % ex if ex else "Exit condition"
    if status == "closed_manual":
        cr = setup.get("close_reason")
        return "Manual close - %s" % cr if cr else "Manual close"
    if status == "closed_other":
        cr = setup.get("close_reason")
        return "Closed - %s" % cr if cr else "Closed"
    return "Closed"


def exit_reason_short(setup):
    """The short reason phrase in the published exit body."""
    status = setup.get("status")
    if status == "closed_tp":
        return "take profit hit"
    if status == "closed_exit":
        return "exit condition hit"
    if status == "closed_manual":
        return "manual close"
    return "closed"


def _origin_lines(setup):
    """The published origin line: "From: AI" under the headline for a
    suggested setup (origin "ai", Dec 18, 2026), nothing for the
    user's own (absent or "user"). Mirrors the monitor block and the
    journal chip; entry and exit bodies both carry it, so a published
    close is attributable the same way its entry was."""
    return ["From: AI"] if setup.get("origin") == "ai" else []


def build_entry_body(setup, zone=None):
    """Published entry text, as a list of lines (blank lines are "").

    No size and no P&L go out. The text carries the outcome, instrument,
    reason (via the entry/TP/exit lines), entry and target prices, and
    leverage only. No venue, size, or P&L line. A suggested
    setup carries "From: AI" under the headline. A line
    trigger / line limit and a line exit carry their anchor
    pair indented under Trigger/Entry/Exit (Dec 20, 2026,
    10:35 PM PT).
    """
    sym = base_symbol(setup.get("symbol"))
    direction = (setup.get("direction") or "").lower()
    lines = ["%s %s opened" % (sym, direction)] + _origin_lines(setup) + [""]
    lines += published_entry_condition_lines(setup, zone)
    lines.append("Entry: %s" % format_price(setup.get("entry_price")))
    if setup.get("target") is not None:
        lines.append("Target: %s" % format_price(setup.get("target")))
    lines += published_exit_condition_lines(setup, zone)
    lev = effective_leverage(setup)
    if lev is not None:
        lines.append("Leverage: %sx" % format_price(lev))
    return lines


def build_exit_body(setup, zone=None):
    """Published exit text, as a list of lines. No size and no realized
    P&L go out; the headline carries the outcome tag: the letter
    (W/L/S) plus the direction-adjusted percentage move, e.g.
    "BTC short closed (W +1.2%)". No venue, size, or P&L
    line. A line trigger / line limit and a line exit carry
    their anchor pair indented under Trigger/Entry/Exit
    (Dec 20, 2026, 10:35 PM PT)."""
    sym = base_symbol(setup.get("symbol"))
    direction = (setup.get("direction") or "").lower()
    tag = outcome_tag(direction, setup.get("entry_price"),
                      setup.get("close_price"))
    head = "%s %s closed" % (sym, direction)
    if tag:
        head += " (%s)" % tag
    lines = [head] + _origin_lines(setup) + [""]
    lines += published_entry_condition_lines(setup, zone)
    lines += ["Entry: %s" % format_price(setup.get("entry_price")),
              "Close: %s" % format_price(setup.get("close_price")),
              "Reason: %s" % exit_reason_short(setup)]
    lines += published_exit_condition_lines(setup, zone)
    return lines


def build_digest_body(holdings, waiting=None, zone=None):
    """Published 8pm holdings (and waiting) text, as a list of lines.

    holdings is a list of setup dicts currently in_trade; waiting is a
    list of setup dicts waiting for their entry conditions. Each may
    carry an optional "current_price" (attached by the digest job);
    when present it renders as a Current line under the entry
    condition, matching the monitor's live-block order (Entry, Current,
    Target, Exit). No unrealized P&L (the setup files do not record
    one). No venue, size, or P&L line. Line conditions carry
    their anchor pair indented under Trigger/Entry/Exit
    (Dec 20, 2026, 10:35 PM PT).

    The holdings section is omitted entirely when holdings is empty,
    so a waiting-only digest starts with "Waiting", never a misleading
    holdings header. The waiting section is omitted entirely when
    waiting is empty (today's holdings-only behavior).
    """
    lines = []
    if holdings:
        lines.append("Holding at 8:00 PM PT")
        lines.append("")
        for setup in holdings:
            sym = base_symbol(setup.get("symbol"))
            direction = (setup.get("direction") or "").lower()
            lines.append("%s %s" % (sym, direction))
            lines += published_entry_condition_lines(setup, zone)
            lines.append("Entry: %s" % format_price(setup.get("entry_price")))
            if setup.get("current_price") is not None:
                lines.append("Current: %s"
                             % format_price(setup.get("current_price")))
            if setup.get("target") is not None:
                lines.append("Target: %s" % format_price(setup.get("target")))
            lines += published_exit_condition_lines(setup, zone)
            lines.append("")
        lines.pop()
    if waiting:
        if lines:
            lines.append("")
        lines.append("Waiting")
        lines.append("")
        for setup in waiting:
            sym = base_symbol(setup.get("symbol"))
            direction = (setup.get("direction") or "").lower()
            lines.append("%s %s" % (sym, direction))
            cond = waiting_entry_line(setup, zone)
            if cond:
                lines.append(cond)
            if setup.get("current_price") is not None:
                lines.append("Current: %s"
                             % format_price(setup.get("current_price")))
            if setup.get("target") is not None:
                lines.append("Target: %s" % format_price(setup.get("target")))
            lines += published_exit_condition_lines(setup, zone)
            lines.append("")
        lines.pop()
    return lines


def body_text(lines):
    """Join body lines into the exact published text."""
    return "\n".join(lines)


def load_bitunix_defaults(path):
    """Read the global Bitunix defaults file. Returns (defaults dict or
    None, mtime as an aware datetime or None). Missing or unparseable
    means no default, matching the monitor's rule."""
    if not path or not os.path.exists(path):
        return None, None
    try:
        with open(path) as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return None, None
    except (OSError, ValueError):
        return None, None
    mtime = datetime.fromtimestamp(os.path.getmtime(path), tz=timezone.utc)
    return data, mtime


def pt_now():
    """Current time in America/Los_Angeles, as an aware datetime."""
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("America/Los_Angeles"))
    except Exception:
        # Fallback: fixed PST offset (the monitor's display uses fixed PST).
        from datetime import timedelta
        return datetime.now(timezone(timedelta(hours=-8)))


def format_pt(dt):
    """Format an aware datetime as PT, e.g. "Dec 3, 16:03 PT"."""
    if dt is None:
        return ""
    try:
        from zoneinfo import ZoneInfo
        pt = dt.astimezone(ZoneInfo("America/Los_Angeles"))
    except Exception:
        pt = dt
    return pt.strftime("%b %-d, %H:%M PT") if os.name != "nt" else pt.strftime("%b %d, %H:%M PT")


def parse_iso(raw):
    """Parse an ISO 8601 timestamp to an aware datetime, or None."""
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt
