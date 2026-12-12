"""Store + Setup (Dec 10, 2026, monitor split step 1).

The setup file and its schema helpers, split out of bin/monitor.py:
persistence (load_setup, save_setup, move_to_completed,
move_setup_images), the schema reads (entry_type,
validate_single_entry_type, direction_of, stop_of, sides, ticker_for),
max_wait (parse_max_wait, max_wait_expired), the watermarks
(set_exit_watermark, advance_watermark), and the per-setup error
(SetupError).

Pure helpers plus file IO; no venue calls. This module is also the
`ops` the Brokers (lib/broker.py) receive for their pure helpers
(direction_of, stop_of, closing_side, position_side,
find_by_position_id, ibkr_account_from_response, SetupError).

Importers alias it (`import setup as store`): `setup` is the common
local name for a setup dict.
"""

import datetime as dt
import json
import math
import os
import re

PT = dt.timezone(dt.timedelta(hours=-8), "PST")  # America/Los_Angeles, standard
# Note: PT here is PST (UTC-8). Runs in Nov–Mar are PST; the skill's times are
# stated in PT and the cron is anchored to America/Los_Angeles. For the
# heartbeat and the DOWN "since" display, PST is correct in winter.


# --- Errors ----------------------------------------------------------------

class SetupError(Exception):
    """A per-setup error: stop that setup, change nothing, flag NEEDS AGENT."""
    pass


def require_positive_limit_price(price):
    """Refuse a non-positive or non-finite limit price (audit item 8).

    A computed line-limit price can round to 0.0 for a sub-cent coin
    (and a stored limit_price can simply be wrong); placing either
    would send a 0.0/negative order to the exchange. Raise SetupError
    instead: the monitor stops that setup, changes nothing (in
    particular a resting order is not cancelled), and flags it
    NEEDS AGENT. Returns the price as a float when it is usable."""
    try:
        value = float(price)
    except (TypeError, ValueError):
        raise SetupError(
            "refusing to place a limit at a non-numeric price %r "
            "(NEEDS AGENT)" % (price,))
    if not math.isfinite(value) or value <= 0:
        raise SetupError(
            "refusing to place a limit at a non-positive price %r "
            "(NEEDS AGENT)" % (price,))
    return value


# --- Statuses --------------------------------------------------------------

TERMINAL_STATUSES = {
    "closed_past_target", "closed_exit", "closed_tp", "closed_other",
    "trigger_failed", "expired", "discarded",
}


KNOWN_STATUSES = TERMINAL_STATUSES | {"watching", "trigger_retry", "in_trade"}


# max_wait defaults by timeframe (§1 table): 1W -> 2 months, 1D -> 2 weeks,
# 4H/1H/30m -> 2 days. A month is 30 days here (deterministic).
MAX_WAIT_DEFAULTS = {
    "1w": dt.timedelta(days=60),
    "1d": dt.timedelta(days=14),
    "4h": dt.timedelta(days=2),
    "1h": dt.timedelta(days=2),
    "30m": dt.timedelta(days=2),
}


# --- Time helpers ----------------------------------------------------------

def parse_iso(s):
    """Parse an ISO-8601 timestamp into an aware datetime."""
    if s is None:
        return None
    s = str(s).strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    d = dt.datetime.fromisoformat(s)
    if d.tzinfo is None:
        d = d.replace(tzinfo=PT)
    return d


def fmt_pt_time(d):
    """Format an aware datetime as a PT time, e.g. '4:21 PM'."""
    d = d.astimezone(PT)
    return d.strftime("%-I:%M %p")


def fmt_pt_datetime(d):
    """Format an aware datetime as 'Wed 3:00 PM - 4:00 PM PT' style date."""
    return d.astimezone(PT).strftime("%a %-I:%M %p PT")


def parse_max_wait(value, timeframe):
    """Parse a max_wait string ('2 days', '2 weeks', '2 months') or fall back
    to the timeframe default (§1 table). Returns a timedelta."""
    if value:
        m = re.match(r"^\s*(\d+)\s*(day|days|week|weeks|month|months)\s*$",
                     str(value))
        if m:
            n = int(m.group(1))
            unit = m.group(2)
            if unit.startswith("day"):
                return dt.timedelta(days=n)
            if unit.startswith("week"):
                return dt.timedelta(weeks=n)
            if unit.startswith("month"):
                return dt.timedelta(days=30 * n)
        raise SetupError("unrecognized max_wait value: %r" % (value,))
    tf = (timeframe or "1h").lower()
    if tf not in MAX_WAIT_DEFAULTS:
        raise SetupError("unrecognized timeframe for max_wait default: %r"
                         % (timeframe,))
    return MAX_WAIT_DEFAULTS[tf]


def max_wait_expired(setup, now):
    """True if the setup is past max_wait, measured from `created` (§4 step 2)."""
    created = parse_iso(setup.get("created"))
    if created is None:
        raise SetupError("setup has no parsable `created` timestamp")
    wait = parse_max_wait(setup.get("max_wait"), setup.get("timeframe"))
    return now > created + wait


# --- Setup file IO ---------------------------------------------------------

def load_setup(path):
    """Load a setup file as a dict. A file that parses to JSON but is
    not an object (a list, a string, a number, null) is not a setup:
    raise SetupError instead of returning it, so a bad file is flagged
    and skipped by the run loop instead of crashing the whole run
    (Item 1)."""
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise SetupError(
            "setup file %s is not a JSON object" % path)
    return data


def save_setup(path, setup, dry_run):
    """Write a setup file back, unless dry-run (dry-run never modifies a
    setup file)."""
    if dry_run:
        return
    with open(path, "w", encoding="utf-8") as f:
        json.dump(setup, f, indent=2)
        f.write("\n")


def move_to_completed(path, dry_run):
    """Move a setup file to the venue's completed/ dir, unless dry-run."""
    if dry_run:
        return None
    dest_dir = os.path.join(os.path.dirname(path), "completed")
    os.makedirs(dest_dir, exist_ok=True)
    dest = os.path.join(dest_dir, os.path.basename(path))
    os.rename(path, dest)
    return dest


def move_setup_images(path, setup, dry_run, ctx, sid):
    """Move the images listed in setup["images"] next to the setup file
    into the venue's completed/ dir, alongside the JSON, so the trade
    record stays self-contained (Dec 3). Each entry's `file` is a
    filename only, resolved next to the setup file. A listed image
    that is missing at archive time is noted in the run log and
    skipped; the archive never fails or blocks the close over it. A
    `file` with a directory part is never followed: it is logged and
    skipped. In dry-run nothing moves; the moves are recorded as
    would-actions instead."""
    for entry in setup.get("images") or []:
        name = entry.get("file") if isinstance(entry, dict) else None
        if not isinstance(name, str) or not name:
            ctx.log("%s: image entry with no file, not moved" % sid)
            continue
        if "/" in name or "\\" in name or name in (".", ".."):
            ctx.log("%s: image %s is not a plain filename, not moved"
                    % (sid, name))
            continue
        src = os.path.join(os.path.dirname(path), name)
        if dry_run:
            if os.path.exists(src):
                ctx.would(sid, "move image %s to completed/" % name)
            else:
                ctx.log("%s: image %s missing, not moved" % (sid, name))
            continue
        if not os.path.exists(src):
            ctx.log("%s: image %s missing, not moved" % (sid, name))
            continue
        dest_dir = os.path.join(os.path.dirname(path), "completed")
        os.makedirs(dest_dir, exist_ok=True)
        os.rename(src, os.path.join(dest_dir, name))
        ctx.log("%s: moved image %s to completed/" % (sid, name))


# --- Schema helpers --------------------------------------------------------

# Entry-type fields, in the order the error message names them (skill §1
# dispatch). Same list as the Bitunix checker's ENTRY_TYPE_FIELDS, and
# pinned to it by the truth-table test (tests/test_entry_dispatch.py):
# a fifth entry type must be added in both places, or the test fails.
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


def direction_of(setup):
    """The setup's direction, lowercase, defaulting to long (Dec 9,
    item 12)."""
    return (setup.get("direction") or "long").lower()


def stop_of(setup):
    """The setup's stop price, or None when there is none (stop is
    "none" by default, or absent). (Dec 9, item 12.)"""
    stop = setup.get("stop")
    return None if stop in (None, "none") else stop


def find_by_position_id(items, pid):
    """The first position in `items` whose positionId matches `pid`
    (compared as strings), or None. (Dec 9, item 12.)"""
    for p in items or []:
        if str(p.get("positionId")) == str(pid):
            return p
    return None


def entry_type(setup):
    """The setup's entry type from which fields are present (§1 dispatch).

    A line-limit entry is Bitunix only: an IBKR (or venue-less)
    line-limit setup is refused here, at validation, with a clear
    message — not mid-flow in the line-limit Entry. The entry
    types are mutually exclusive in the current single-stage schema;
    see validate_single_entry_type for the pipeline note."""
    present = present_entry_types(setup)
    err_reason = validate_single_entry_type(setup)
    if err_reason is not None:
        raise SetupError(err_reason)
    if "line_limit" in present:
        if setup.get("venue") != "bitunix":
            raise SetupError(
                "line_limit entry is Bitunix only; setup venue is %s"
                % setup.get("venue"))
        return "line_limit"
    if "line" in present:
        return "line"
    if "limit_price" in present:
        return "limit"
    if "trigger_price" in present:
        return "price"
    return "market"


def closing_side(direction):
    """The closing side for a position: long closes SELL, short closes BUY."""
    return "SELL" if (direction or "long").lower() == "long" else "BUY"


def position_side(direction):
    """The position side: long is BUY, short is SELL. Bitunix CLOSE orders
    use the POSITION side (§5)."""
    return "BUY" if (direction or "long").lower() == "long" else "SELL"


def ticker_for(setup):
    """The ticker for the report state lines: MES for futures, BTC for crypto."""
    symbol = setup.get("symbol", "")
    if symbol.upper().startswith("BTC"):
        return "BTC"
    return symbol.upper()


def ibkr_account_from_response(resp):
    """Extract (account_id, is_paper) from the /iserver/accounts response.
    The gateway returns a dict {"accounts": ["DUA190049"], "isPaper": true,
    "selectedAccount": "DUA190049", ...} (verified Nov 25); accept a bare
    list of accounts too. Raises RuntimeError if no account is present."""
    if isinstance(resp, dict):
        accounts = resp.get("accounts") or []
        if accounts:
            return str(accounts[0]), resp.get("isPaper")
        selected = resp.get("selectedAccount")
        if selected:
            return str(selected), resp.get("isPaper")
        raise RuntimeError("accounts endpoint returned no account")
    if isinstance(resp, list) and resp:
        first = resp[0]
        if isinstance(first, dict):
            return str(first.get("id")), first.get("isPaper")
        return str(first), None
    raise RuntimeError("accounts endpoint returned no account")


# --- Watermarks ------------------------------------------------------------

def set_exit_watermark(setup, checker_out):
    """Set the exit watermark to the open of the last closed bar on the
    exit timeframe (§4 Watermark). Returns the new value, or None when
    the checker returned no exit watermark. One function for both uses
    (the old seed_exit_watermark and advance_exit_watermark had
    byte-identical bodies): seeded once at entry/fill time, and
    advanced after every run where an in_trade setup's exit is
    evaluated and does NOT fire — see the comment at those call sites
    for why the advance matters (Nov 27: raising an exit level without
    re-seeding would have closed three positions on the next run, so
    the watermark must already sit past the bars the new level would
    have fired on). The checker reports the exit bar's open in
    exit_bar_utc, or the newest closed bar on the exit timeframe in
    the watermark block. The value is normalized to the checker's
    watermark format (ISO with Z). The monitor persists the change via
    the save_setup branch (watermarks is not None). Blind-window
    behavior is preserved: the watermark sits at the last bar the
    checker evaluated, so bars that closed while blind are still in
    the walk when it comes back (the checker widens the exit fetch
    past its normal 10 bars to cover the gap, capped at 500; an
    uncoverable gap flags NEEDS AGENT and never advances)."""
    exit_tf = ((setup.get("exit") or {}).get("timeframe")
               or setup.get("timeframe") or "30m").lower()
    # The checker reports the exit bar's open in exit_bar_utc, or the
    # newest closed bar on the exit timeframe in the watermark block.
    wm = checker_out.get("watermark") or {}
    exit_wm = wm.get("exit") or {}
    newest = exit_wm.get("newest_open_utc")
    if not newest:
        newest = checker_out.get("exit_bar_utc")
    if not newest:
        return None
    # Normalize to the checker's watermark format (ISO with Z).
    if "T" not in newest:
        newest = newest.replace(" ", "T") + "Z"
    setup.setdefault("watermarks", {})[exit_tf] = newest
    return newest


def advance_watermark(setup, checker_out):
    """Advance the trigger watermark to the newest closed bar the checker
    evaluated (§4 Watermark)."""
    wm = checker_out.get("watermark") or {}
    trig = wm.get("trigger") or {}
    newest = trig.get("newest_open_utc")
    tf = (setup.get("timeframe") or "1h").lower()
    if newest:
        setup.setdefault("watermarks", {})[tf] = newest

