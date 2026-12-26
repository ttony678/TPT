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
from zoneinfo import ZoneInfo

import atomic
import instrument

# Real Pacific time (Batch H P2): fixed PST (UTC-8) made the
# 20:01 heartbeat fire at 21:01 PDT, bar-window labels an hour
# off all summer, and naive timestamps parse an hour late in
# PDT. ZoneInfo matches the checkers' PT (lib/checker_common.py)
# and the cron's America/Los_Angeles anchor. Winter behavior is
# byte-identical (PST), so report goldens do not change.
PT = ZoneInfo("America/Los_Angeles")


# --- Errors ----------------------------------------------------------------

class SetupError(Exception):
    """A per-setup error: stop that setup, change nothing, flag NEEDS AGENT."""
    pass


class SetupValidationError(SetupError):
    """A setup file that fails schema validation at load (audit item 6).

    Carries `errors`: a list of {"field", "error"} dicts naming every
    invalid field, so a caller (the create/validate CLI) can
    show structured feedback instead of parsing the message. The
    message itself names the fields too, because the monitor report
    renders only the message."""
    def __init__(self, errors):
        self.errors = list(errors)
        super().__init__(
            "invalid setup: " + "; ".join(
                "%s: %s" % (e["field"], e["error"]) for e in self.errors))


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


def require_positive_fill(value, what="close"):
    """Refuse a non-positive or non-finite close fill (Batch H P2).

    Every fill source used to check only `is not None` + float()
    parse, so a history closePrice of 0/negative/NaN overrode a
    good avgPrice and was recorded, classified (NaN realized
    rendered as scratch), and archived as truth. A fill is a real
    price: finite and positive, or the close is NOT recorded and
    the setup flags NEEDS AGENT for reconciliation. Returns the
    fill as a float."""
    try:
        fill = float(value)
    except (TypeError, ValueError):
        raise SetupError(
            "%s fill %r is not a number; close NOT recorded "
            "(NEEDS AGENT)" % (what, value))
    if not math.isfinite(fill) or fill <= 0:
        raise SetupError(
            "%s fill %r is non-positive/non-finite; close NOT "
            "recorded (NEEDS AGENT)" % (what, value))
    return fill


def require_finite_realized(value, what="close"):
    """Refuse a non-finite realized P&L (Batch H P2): inf/NaN from
    the venue must never be recorded or classified. Zero is a
    legitimate scratch and passes."""
    try:
        realized = float(value)
    except (TypeError, ValueError):
        raise SetupError(
            "%s realized P&L %r is not a number; close NOT "
            "recorded (NEEDS AGENT)" % (what, value))
    if not math.isfinite(realized):
        raise SetupError(
            "%s realized P&L %r is non-finite; close NOT recorded "
            "(NEEDS AGENT)" % (what, value))
    return realized


# --- Statuses --------------------------------------------------------------

TERMINAL_STATUSES = {
    "closed_past_target", "closed_exit", "closed_tp", "closed_other",
    "closed_manual",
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


def max_wait_deadline(setup):
    """The instant max_wait runs out, measured from `created`."""
    created = parse_iso(setup.get("created"))
    if created is None:
        raise SetupError("setup has no parsable `created` timestamp")
    wait = parse_max_wait(setup.get("max_wait"), setup.get("timeframe"))
    return created + wait


def max_wait_expired(setup, now):
    """True if the setup is past max_wait, measured from `created` (§4 step 2)."""
    return now > max_wait_deadline(setup)


# --- Setup file IO ---------------------------------------------------------

def _reject_json_constant(name):
    """json parse_constant hook: NaN / Infinity / -Infinity are not
    JSON and never valid setup values (audit item 6: a NaN target
    passed classify and str(nan) was sent as tpPrice)."""
    raise ValueError("invalid JSON constant %s in setup file" % name)


def load_setup(path, validate=True):
    """Load a setup file as a dict, validating it against the schema
    (validate_setup) unless validate=False. A file that parses to
    JSON but is not an object (a list, a string, a number, null) is
    not a setup: raise SetupError instead of returning it, so a bad
    file is flagged and skipped by the run loop instead of crashing
    the whole run (Item 1). An invalid setup raises
    SetupValidationError naming every bad field; the run loop flags
    it NEEDS AGENT and never trades it (audit item 6). NaN/Infinity
    literals are rejected at parse. validate=False exists for the
    one caller that must read an invalid file in order to repair it
    (the edit CLI); every trading path validates."""
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f, parse_constant=_reject_json_constant)
    if not isinstance(data, dict):
        raise SetupError(
            "setup file %s is not a JSON object" % path)
    if validate:
        errors = validate_setup(data)
        if errors:
            raise SetupValidationError(errors)
    return data


def save_setup(path, setup, dry_run):
    """Write a setup file back, unless dry-run (dry-run never modifies a
    setup file)."""
    if dry_run:
        return
    atomic.atomic_write_json(path, setup)


def move_to_completed(path, dry_run):
    """Move a setup file to the venue's completed/ dir, unless dry-run.

    Never clobbers an existing completed file (Batch G item 23):
    os.rename would silently overwrite the archived record on
    POSIX. A destination that already exists is half-archived /
    duplicate-identity state: raise SetupError so the caller flags
    NEEDS AGENT and leaves both files exactly where they are."""
    if dry_run:
        return None
    dest_dir = os.path.join(os.path.dirname(path), "completed")
    os.makedirs(dest_dir, exist_ok=True)
    dest = os.path.join(dest_dir, os.path.basename(path))
    if os.path.exists(dest):
        raise SetupError(
            "completed file %s already exists; refusing to "
            "overwrite it archiving %s (NEEDS AGENT)" % (dest, path))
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
        dest = os.path.join(dest_dir, name)
        if os.path.exists(dest):
            ctx.error(sid, "image archive conflict",
                      "completed image %s already exists; refusing "
                      "to overwrite it, source left in place "
                      "(NEEDS AGENT)" % dest)
            continue
        os.rename(src, dest)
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


DIRECTIONS = ("long", "short")
VENUES = ("bitunix", "ibkr")
TIMEFRAMES = ("30m", "1h", "4h", "1d", "1w")
CATEGORIES = ("thesis", "reps")
# Origin (Tony Dec 18, 2026): who proposed the setup. "user" is
# the default and an absent field means user, so legacy setups
# are unaffected; "ai" marks a suggested trade being tried and
# is the only value display surfaces show ("From: AI").
ORIGINS = ("user", "ai")
DEFAULT_ORIGIN = "user"
INSTRUMENT_CLASSES = ("crypto", "cme_futures", "us_equity", "us_option")
# Instrument classes with a built checker/order flow today. The
# schema names us_equity/us_option so a future build has a place to
# land, but creation refuses them loudly instead of writing a setup
# no instrument can evaluate (skill scope: stocks/options not built).
SUPPORTED_INSTRUMENT_CLASSES = ("crypto", "cme_futures")
ANCHOR_CHECK_STATUSES = ("ok", "verified", "not_applicable")
# Line-limit buffer (Tony Dec 17, 2026): new line-limit setups rest
# offset inside the line by this percent (short below, long above),
# stamped into line_limit.buffer_pct by the create CLI. Absent field
# means 0 (legacy setups keep exact-line behavior, unaffected).
DEFAULT_LINE_LIMIT_BUFFER_PCT = 0.3


def line_limit_buffer_pct(setup):
    """Buffer percent for a line-limit setup; absent = 0 (legacy)."""
    cfg = setup.get("line_limit") if isinstance(setup, dict) else None
    if isinstance(cfg, dict) and _is_number(cfg.get("buffer_pct")):
        return float(cfg["buffer_pct"])
    return 0.0


def _is_number(value):
    return (isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value))


def validate_setup(setup):
    """Validate a setup dict against the schema (skill §1). Pure:
    returns a list of {"field", "error"} dicts, empty when valid,
    naming every invalid field (not just the first), so the
    create/validate CLI can reuse it for creation-time feedback and
    load_setup can fail closed with the full list.

    The setup file is the authorization (skill §7): a field the
    system cannot interpret must never be silently defaulted into a
    trade. Direction is the sharp case (audit item 6): the checkers
    treated anything not "short" as long while the broker treated
    anything not "long" as short, so direction "buy" fired long
    logic and placed a SELL. Missing target is normal no-TP and is
    valid; missing required fields are not."""
    errors = []

    def err(field, message):
        errors.append({"field": field, "error": message})

    def positive(field, value):
        if not _is_number(value) or value <= 0:
            err(field, "must be a finite positive number, got %r"
                % (value,))

    def validate_line(cfg, field):
        if not isinstance(cfg, dict):
            err(field, "must be an object, got %r" % (cfg,))
            return
        if cfg.get("kind") is not None and cfg["kind"] not in (
                "ray", "horizontal", "trendline"):
            err(field + ".kind",
                "must be ray|horizontal|trendline, got %r"
                % (cfg["kind"],))
        if cfg.get("scale") is not None and cfg["scale"] != "log":
            err(field + ".scale", "is always log, got %r"
                % (cfg["scale"],))
        # Anchor kind (Dec 18, 2026): which OHLC extreme the
        # anchors sit on, stored because slope cannot tell H+
        # from L+ or L- from H-. Absent is legacy (display
        # shows sign only, never a guessed letter); a present
        # value must be exact.
        if cfg.get("anchor_kind") is not None \
                and cfg["anchor_kind"] not in ("high", "low"):
            err(field + ".anchor_kind",
                "must be high|low, got %r" % (cfg["anchor_kind"],))
        for anchor in ("anchor1", "anchor2"):
            a = cfg.get(anchor)
            if not isinstance(a, dict):
                err("%s.%s" % (field, anchor),
                    "must be an object with price and time_utc")
                continue
            positive("%s.%s.price" % (field, anchor), a.get("price"))
            try:
                dt.datetime.strptime(str(a.get("time_utc")),
                                     "%Y-%m-%d %H:%M")
            except (ValueError, TypeError):
                err("%s.%s.time_utc" % (field, anchor),
                    "must be 'YYYY-MM-DD HH:MM', got %r"
                    % (a.get("time_utc"),))
        if not _is_number(cfg.get("log_slope_per_bar")):
            err(field + ".log_slope_per_bar",
                "must be a finite number, got %r"
                % (cfg.get("log_slope_per_bar"),))
        if cfg.get("buffer_pct") is not None:
            if field != "line_limit":
                err(field + ".buffer_pct",
                    "belongs to a line_limit entry only")
            elif not _is_number(cfg["buffer_pct"]) \
                    or not 0 <= cfg["buffer_pct"] < 100:
                err(field + ".buffer_pct",
                    "must be a finite percent in [0, 100), got %r"
                    % (cfg["buffer_pct"],))

    if not isinstance(setup, dict):
        return [{"field": "setup",
                 "error": "must be a JSON object, got %r" % (setup,)}]

    # Required identity fields (skill §1).
    for field in ("id", "symbol"):
        value = setup.get(field)
        if not isinstance(value, str) or not value:
            err(field, "is required and must be a non-empty string, "
                "got %r" % (value,))
    if setup.get("venue") not in VENUES:
        err("venue", "must be one of %s, got %r"
            % ("|".join(VENUES), setup.get("venue")))
    direction = setup.get("direction")
    if not isinstance(direction, str) \
            or direction.lower() not in DIRECTIONS:
        err("direction", "must be long|short, got %r" % (direction,))
    timeframe = setup.get("timeframe")
    if not isinstance(timeframe, str) \
            or timeframe.lower() not in TIMEFRAMES:
        err("timeframe", "must be one of %s, got %r"
            % ("|".join(TIMEFRAMES), timeframe))
    if setup.get("category") not in CATEGORIES:
        err("category", "must be thesis|reps, got %r"
            % (setup.get("category"),))
    # Origin (Dec 18, 2026): absent/null is the user default
    # (legacy files unaffected); a present value must be exact,
    # never case-folded or defaulted into an attribution.
    if setup.get("origin") is not None \
            and setup.get("origin") not in ORIGINS:
        err("origin", "must be user|ai, got %r"
            % (setup.get("origin"),))
    created = setup.get("created")
    if not isinstance(created, str) or "T" not in created:
        err("created", "is required and must be a full ISO-8601 "
            "timestamp, got %r" % (created,))
    else:
        try:
            parse_iso(created)
        except ValueError:
            err("created", "must be a full ISO-8601 timestamp, got %r"
                % (created,))

    # Pairing identity (skill §1). instrument_class, chart_feed, and
    # anchor_check are required at creation (the create CLI enforces
    # presence); at load they are validated when present, so a legacy
    # active file that predates a field is not retroactively bricked
    # mid-trade. A wrong value is never tolerated: it selects the bar
    # grid / pairing source the trade arms under. anchor_check has
    # two real shapes: the template string ("ok" / "not_applicable")
    # and the recorded object ({status, reason, checked_at}) the live
    # files carry; both validate, anything else fails closed.
    instrument_class = setup.get("instrument_class")
    if instrument_class is not None:
        if instrument_class not in INSTRUMENT_CLASSES:
            err("instrument_class", "must be one of %s, got %r"
                % ("|".join(INSTRUMENT_CLASSES), instrument_class))
        elif setup.get("venue") in VENUES and (
                (instrument_class == "crypto")
                != (setup.get("venue") == "bitunix")):
            err("instrument_class",
                "%r does not trade on venue %r (crypto is Bitunix; "
                "cme_futures/us_equity/us_option are IBKR)"
                % (instrument_class, setup.get("venue")))
    chart_symbol = setup.get("chart_symbol")
    if chart_symbol is not None and (
            not isinstance(chart_symbol, str) or not chart_symbol):
        err("chart_symbol",
            "must be a non-empty string or null, got %r"
            % (chart_symbol,))
    exit_cfg_raw = setup.get("exit")
    has_line = (
        setup.get("line") is not None
        or setup.get("line_limit") is not None
        or (isinstance(exit_cfg_raw, dict)
            and exit_cfg_raw.get("line") is not None))
    chart_feed = setup.get("chart_feed")
    if chart_feed is not None and (
            not isinstance(chart_feed, str) or not chart_feed):
        err("chart_feed",
            "must be a non-empty feed string or null, got %r"
            % (chart_feed,))
    elif has_line and not chart_feed:
        err("chart_feed",
            "is required when a line is present (entry or exit): "
            "the pairing check compares it to the bar source")
    anchor_check = setup.get("anchor_check")
    if anchor_check is not None:
        if isinstance(anchor_check, str):
            if anchor_check not in ANCHOR_CHECK_STATUSES:
                err("anchor_check", "must be one of %s, got %r"
                    % ("|".join(ANCHOR_CHECK_STATUSES), anchor_check))
        elif isinstance(anchor_check, dict):
            if anchor_check.get("status") not in ANCHOR_CHECK_STATUSES:
                err("anchor_check.status", "must be one of %s, got %r"
                    % ("|".join(ANCHOR_CHECK_STATUSES),
                       anchor_check.get("status")))
            if anchor_check.get("reason") is not None and not isinstance(
                    anchor_check["reason"], str):
                err("anchor_check.reason", "must be a string, got %r"
                    % (anchor_check["reason"],))
            checked_at = anchor_check.get("checked_at")
            if checked_at is not None:
                try:
                    if not isinstance(checked_at, str) \
                            or "T" not in checked_at:
                        raise ValueError(checked_at)
                    parse_iso(checked_at)
                except ValueError:
                    err("anchor_check.checked_at",
                        "must be a full ISO-8601 timestamp, got %r"
                        % (checked_at,))
            unknown = set(anchor_check) - {
                "status", "reason", "checked_at"}
            if unknown:
                err("anchor_check", "has unknown field(s): %s"
                    % ", ".join(sorted(unknown)))
        else:
            err("anchor_check",
                "must be a status string or an object with status, "
                "got %r" % (anchor_check,))
    bar_source = setup.get("bar_source")
    if bar_source is not None:
        if bar_source not in ("spot", "perp"):
            err("bar_source", "must be spot|perp, got %r"
                % (bar_source,))
        elif setup.get("venue") == "ibkr":
            err("bar_source",
                "is Bitunix only; setup venue is 'ibkr'")
    if setup.get("size_unit") is not None and (
            not isinstance(setup["size_unit"], str)
            or not setup["size_unit"]):
        err("size_unit", "must be a non-empty string, got %r"
            % (setup["size_unit"],))
    for field in ("note", "trigger"):
        if setup.get(field) is not None and not isinstance(
                setup[field], str):
            err(field, "must be a string or null, got %r"
                % (setup[field],))
    if setup.get("max_wait") is not None:
        try:
            parse_max_wait(setup["max_wait"], timeframe)
        except SetupError as e:
            err("max_wait", str(e))

    # Size and prices: finite positive numbers, never strings, never
    # NaN/Infinity (json parse rejects the literals; a computed
    # 1e999 still lands here as inf). Target/stop absent or null is
    # normal (no TP / no stop); present means a real price, so
    # stop: 0 is refused, never attached as slPrice "0".
    positive("size", setup.get("size"))
    if setup.get("target") is not None:
        positive("target", setup["target"])
    stop = setup.get("stop")
    if stop not in (None, "none"):
        positive("stop", stop)
    for field in ("limit_price", "trigger_price"):
        if setup.get(field) is not None:
            positive(field, setup[field])
    if setup.get("leverage") is not None:
        positive("leverage", setup["leverage"])
    margin_mode = setup.get("margin_mode")
    if margin_mode is not None and margin_mode not in (
            "CROSS", "ISOLATED"):
        err("margin_mode", "must be CROSS|ISOLATED, got %r"
            % (margin_mode,))

    # Exactly one entry type (market is the absence of all four);
    # line_limit is Bitunix only (entry_type's rule, checked here so
    # load fails closed with the rest).
    entry_err = validate_single_entry_type(setup)
    if entry_err is not None:
        err("entry_type", entry_err)
    if setup.get("line_limit") is not None \
            and setup.get("venue") != "bitunix":
        err("line_limit", "entry is Bitunix only; setup venue is %r"
            % (setup.get("venue"),))
    # Close-trigger timeframes are the instrument's capability
    # (SUPPORTED_TIMEFRAMES, ADR-0005), enforced at load, not only
    # in the creation flow (Batch G item 22): a hand-written or
    # legacy IBKR 4h/1d/1w line/price trigger flags NEEDS AGENT
    # and never trades, however it got there. Crypto supports
    # every timeframe; CME (and named-but-unbuilt IBKR classes)
    # support 30m/1h triggers only. The rule is the TRIGGER
    # timeframe only: a line timeframe above 1h with a 30m/1h
    # trigger is fine, and exit timeframes are not restricted
    # (an IBKR 1d exit is allowed; ADR-0005 is about entry
    # triggers). Market/limit entries have no close trigger. An
    # unknown/mismatched venue+class already errored above; the
    # capability lookup then has nothing to add.
    if isinstance(timeframe, str) \
            and timeframe.lower() in TIMEFRAMES \
            and (setup.get("line") is not None
                 or setup.get("trigger_price") is not None):
        try:
            supported = instrument.trigger_timeframes_for(setup)
        except instrument.InstrumentError:
            supported = None
        if supported is not None \
                and timeframe.lower() not in supported:
            err("timeframe",
                "above-1h close triggers are Bitunix-only "
                "(ADR-0005); %s trigger is outside the supported "
                "trigger timeframes %s for venue %r, use 30m or 1h"
                % (timeframe.lower(),
                   "/".join(sorted(supported)), setup.get("venue")))
    for field in ("line", "line_limit"):
        if setup.get(field) is not None:
            validate_line(setup[field], field)
    line_tf = setup.get("line_timeframe")
    if line_tf is not None and (
            not isinstance(line_tf, str)
            or line_tf.lower() not in TIMEFRAMES):
        err("line_timeframe", "must be one of %s, got %r"
            % ("|".join(TIMEFRAMES), line_tf))

    # Exit: optional, exactly one of price or line, never both.
    exit_cfg = setup.get("exit")
    if exit_cfg is not None:
        if not isinstance(exit_cfg, dict):
            err("exit", "must be an object or null, got %r"
                % (exit_cfg,))
        else:
            has_price = exit_cfg.get("price") is not None
            has_line = exit_cfg.get("line") is not None
            if has_price == has_line:
                err("exit", "must carry exactly one of price or line, "
                    "never both and never neither")
            if has_price:
                positive("exit.price", exit_cfg["price"])
            if has_line:
                validate_line(exit_cfg["line"], "exit.line")
            exit_tf = exit_cfg.get("timeframe")
            if exit_tf is not None and (
                    not isinstance(exit_tf, str)
                    or exit_tf.lower() not in TIMEFRAMES):
                err("exit.timeframe", "must be one of %s, got %r"
                    % ("|".join(TIMEFRAMES), exit_tf))
    return errors


def direction_of(setup):
    """The setup's direction, lowercase. Raises SetupError on anything
    that is not long/short (audit item 6): an unknown direction is an
    error, never a default side. load_setup validation catches it
    first; this is the defense-in-depth check for every caller that
    holds a setup dict from anywhere else."""
    direction = setup.get("direction")
    if not isinstance(direction, str) \
            or direction.lower() not in DIRECTIONS:
        raise SetupError("direction must be long|short, got %r"
                         % (direction,))
    return direction.lower()


def origin_of(setup):
    """The setup's origin: "ai" for a suggested trade, else
    "user". Absent/null is user (the Dec 18, 2026 default, so
    legacy files need no backfill). Any other value raises
    SetupError, never a silent attribution either way;
    load_setup validation catches it first, this is the
    defense-in-depth check for dicts from anywhere else."""
    origin = setup.get("origin")
    if origin is None:
        return DEFAULT_ORIGIN
    if origin not in ORIGINS:
        raise SetupError("origin must be user|ai, got %r" % (origin,))
    return origin


def stop_of(setup):
    """The setup's stop price, or None when there is none (stop is
    "none" by default, or absent). (Dec 9, item 12.)"""
    stop = setup.get("stop")
    return None if stop in (None, "none") else stop


def find_by_position_id(items, pid):
    """The first position in `items` whose positionId matches `pid`
    (compared as strings), or None. (Dec 9, item 12.) A missing pid
    never matches (Batch F item 19): str(None) == str(None) used to
    attribute a pid-less row to a setup with no recorded position."""
    if pid is None or pid == "":
        return None
    for p in items or []:
        row_pid = p.get("positionId") if isinstance(p, dict) else None
        if row_pid is None or row_pid == "":
            continue
        if str(row_pid) == str(pid):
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


def checked_direction(direction):
    if not isinstance(direction, str) \
            or direction.lower() not in DIRECTIONS:
        raise SetupError("direction must be long|short, got %r"
                         % (direction,))
    return direction.lower()


def closing_side(direction):
    """The closing side for a position: long closes SELL, short closes
    BUY. Unknown direction raises, never defaults (audit item 6)."""
    return "SELL" if checked_direction(direction) == "long" else "BUY"


def position_side(direction):
    """The position side: long is BUY, short is SELL. Bitunix CLOSE
    orders use the POSITION side (§5). Unknown direction raises,
    never defaults (audit item 6)."""
    return "BUY" if checked_direction(direction) == "long" else "SELL"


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
            acct_id = first.get("id")
            if not acct_id:
                # Never str(None) == "None" as an account id (Batch C
                # item 11): a list-form account with no id is no
                # account, and downstream calls would target a
                # literal "None" account.
                raise RuntimeError(
                    "accounts endpoint returned an account with no id")
            return str(acct_id), first.get("isPaper")
        return str(first), None
    raise RuntimeError("accounts endpoint returned no account")


# --- Watermarks ------------------------------------------------------------

def _normalize_watermark_stamp(raw):
    """A watermark stamp normalized to ISO-8601 UTC with Z. Accepts
    the checker's ISO-Z form and the legacy "YYYY-MM-DD HH:MM" UTC
    form (exit_bar_utc). Anything unparseable raises SetupError:
    a watermark that cannot be ordered cannot be advanced safely."""
    text = str(raw).strip()
    candidate = text if "T" in text else text.replace(" ", "T") + "Z"
    try:
        parsed = parse_iso(candidate)
    except (ValueError, TypeError):
        raise SetupError(
            "watermark stamp %r is unparseable; refusing to advance "
            "it (NEEDS AGENT)" % (raw,))
    if parsed is None:
        raise SetupError(
            "watermark stamp %r is unparseable; refusing to advance "
            "it (NEEDS AGENT)" % (raw,))
    return parsed.astimezone(dt.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


def _advance_watermark(setup, timeframe, stamp):
    """Store max(existing, stamp) under `timeframe` (ADR-0031:
    watermarks are monotonic; no setter ever moves one backward,
    whatever bar a stale or misroled checker output carried).
    Returns the stored stamp. An unparseable existing stamp or a
    non-object watermarks field raises SetupError (NEEDS AGENT)
    rather than overwriting state that cannot be ordered."""
    tf = str(timeframe).lower()
    normalized = _normalize_watermark_stamp(stamp)
    watermarks = setup.get("watermarks")
    if watermarks is None:
        watermarks = {}
        setup["watermarks"] = watermarks
    if not isinstance(watermarks, dict):
        raise SetupError(
            "watermarks is not an object (%r); refusing to advance "
            "the %s watermark (NEEDS AGENT)" % (watermarks, tf))
    existing = watermarks.get(tf)
    if existing:
        existing_normalized = _normalize_watermark_stamp(existing)
        if parse_iso(existing_normalized) >= parse_iso(normalized):
            watermarks[tf] = existing_normalized
            return existing_normalized
    watermarks[tf] = normalized
    return normalized


def set_exit_watermark(setup, checker_out):
    """Set the exit watermark to the open of the newest closed bar on
    the exit timeframe (§4 Watermark), monotonically: the stored
    value is max(existing, newest) and never regresses (ADR-0031).
    Returns the stored value, or None when the checker returned no
    exit watermark. One function for both uses (seeded once at
    entry/fill time, and advanced after every run where an in_trade
    setup's exit is evaluated and does NOT fire). The identity is
    the watermark block's newest_open_utc, else the contract
    exit_newest_bar, else legacy exit_bar_utc (which for a price
    exit is the HIT bar, never the watermark identity when a role
    field is present). Blind-window behavior is preserved: the
    watermark sits at the last bar the checker evaluated, so bars
    that closed while blind are still in the walk when it comes
    back (the checker widens the exit fetch past its normal 10 bars
    to cover the gap, capped at 500; an uncoverable gap flags NEEDS
    AGENT and never advances)."""
    wm = checker_out.get("watermark") or {}
    exit_wm = wm.get("exit") or {}
    # One timeframe key, the checker's own when it reports one
    # (Batch G item 22: checker and monitor defaults diverged,
    # 1h vs 30m, when timeframe was absent; both now default 1h
    # through exit_timeframe, and a reported key always wins).
    exit_tf = (exit_wm.get("timeframe")
               or exit_timeframe(setup)).lower()
    newest = exit_wm.get("newest_open_utc")
    if not newest:
        role = checker_out.get("exit_newest_bar") or {}
        newest = role.get("open_utc")
    if not newest:
        newest = checker_out.get("exit_bar_utc")
    if not newest:
        return None
    return _advance_watermark(setup, exit_tf, newest)


def advance_watermark(setup, checker_out):
    """Advance the trigger watermark to the newest closed bar the checker
    evaluated (§4 Watermark; Batch E item 15: every evaluated bar
    advances it, so a blocked trigger re-evaluates the newest bar
    next run instead of re-firing a stale creation bar).
    Monotonic (ADR-0031): max(existing, newest), never backward.
    Identity: the watermark block, else the contract
    newest_closed_bar. Returns the stored stamp or None."""
    wm = checker_out.get("watermark") or {}
    trig = wm.get("trigger") or {}
    newest = trig.get("newest_open_utc")
    if not newest:
        role = checker_out.get("newest_closed_bar") or {}
        newest = role.get("open_utc")
    tf = (trig.get("timeframe")
          or setup.get("timeframe") or "1h").lower()
    if newest:
        return _advance_watermark(setup, tf, newest)
    return None


def exit_timeframe(setup):
    """The exit timeframe key watermarks are stored under."""
    return ((setup.get("exit") or {}).get("timeframe")
            or setup.get("timeframe") or "1h").lower()


def exit_configured(setup):
    """True when the setup has a close-based exit (price or line): the
    only thing exit-timeframe bars are read for."""
    ex = setup.get("exit")
    return isinstance(ex, dict) and (
        ex.get("price") is not None or ex.get("line") is not None)


def partial_held(setup):
    """True when part of the entry filled: a live position exists
    while the setup still watches."""
    try:
        return float(setup.get("filled_qty") or 0) > 0
    except (TypeError, ValueError):
        return False


def needed_timeframes(setup):
    """The bars this setup needs this run, as ((role, timeframe), ...)
    (ADR-0033). Health probes exactly these and the run loop blocks
    on exactly these, so a feed the setup does not read can never
    hide one it does:

      watching / trigger_retry  -> trigger
      ... with a partial held   -> trigger + exit
      in_trade                  -> exit

    The "exit" role exists only with a close-based exit configured;
    an in-trade setup without one falls back to its trigger
    timeframe (nothing evaluates bars for it; that feed only decides
    whether it reports as verified). Raw setups are accepted: a
    missing timeframe is "", and a malformed exit is no exit."""
    trigger_tf = str(setup.get("timeframe") or "").strip().lower()
    trigger = ("trigger", trigger_tf)
    if not exit_configured(setup):
        return (trigger,)
    exit_role = ("exit", str(setup["exit"].get("timeframe")
                             or trigger_tf).strip().lower())
    if setup.get("status") == "in_trade":
        return (exit_role,)
    if partial_held(setup):
        return (trigger, exit_role)
    return (trigger,)


def exit_watermark(setup):
    """The stored exit watermark stamp, or None when unseeded."""
    wm = setup.get("watermarks")
    if not isinstance(wm, dict):
        return None
    return wm.get(exit_timeframe(setup))


def set_exit_watermark_stamp(setup, stamp):
    """Seed the exit watermark to an explicit bar-open stamp (ISO
    with Z), monotonically: max(existing, stamp), never backward
    (ADR-0031). Returns the stored value. Batch E item 16: fill
    seeding computes the stamp from the fill bound (venue fill
    time, else last unfilled check) so exit bars closing after the
    fill are walked and pre-entry bars are not, including when the
    checker errored and gave no watermark."""
    return _advance_watermark(setup, exit_timeframe(setup), stamp)

