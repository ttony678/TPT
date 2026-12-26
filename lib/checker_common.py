#!/usr/bin/env python3
"""Shared checker helpers for the Bitunix and IBKR checkers.

Both checkers run as standalone subprocesses and insert lib/ into
sys.path (derived from their own __file__) before importing this
module, exactly as they already do for instrument.py and level.py.
Only venue-neutral logic lives here: PT window formatting, watermark
comparison, the candle contract (explicit bar roles, ADR-0031),
category/review/image validation, setup-file loading,
direction checking, entry-type dispatch, and anchor extraction.
Venue-specific bar fetching, grids, anchor checking, and main() stay
in each checker.

Entry-type dispatch deliberately remains a second copy of the rule in
lib/setup.py: the checker subprocess and the monitor must not share
that implementation, and the truth-table test pins the two to
identical behavior. Standard library only.
"""
import datetime as dt
import json
import sys
from zoneinfo import ZoneInfo

PT = ZoneInfo("America/Los_Angeles")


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
    suffix here; the monitor appends it. (For a CME 1w the open
    time differs from the close time and is dropped; the close
    time is the one that matters.)"""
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


# --- Candle contract (ADR-0031) ---------------------------------------------
# Checker output names every bar by ROLE, never by position in a list:
#   evaluated_bar      the bar the trigger verdict is about (the
#                      creation bar when it triggered first, else the
#                      newest closed bar)
#   newest_closed_bar  the newest CLOSED bar fetched on the trigger
#                      timeframe (health/watermark identity)
#   recent_closed_bars newest 3 closed bars, OLDEST first, closed only
#   exit_newest_bar    newest closed bar on the exit timeframe
#   exit_hit_bar       first missed exit bar that hit, or None
#   now_price          current price; now_price_asof when it was read
# Legacy fields (closed_bar_utc/close = evaluated bar, bar = newest
# identity, bars, exit_bar_utc/exit_close) are derived from these and
# keep their historical shapes for compatibility; new consumers read
# the role fields. Conflating the roles caused the Dec 22, 2026 ETH
# wrong-candle bugs (health read the evaluated bar as newest;
# past-target judged a prior close).

def iso_z(instant):
    """Aware datetime -> ISO-8601 UTC stamp with Z (second precision,
    microseconds kept when present so now_price_asof stays exact)."""
    u = instant.astimezone(dt.timezone.utc)
    if u.microsecond:
        return u.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    return u.strftime("%Y-%m-%dT%H:%M:%SZ")


def bar_ref(timeframe, open_utc, close):
    """One contract bar reference: {timeframe, open_utc, close}."""
    return {"timeframe": timeframe, "open_utc": iso_z(open_utc),
            "close": close}


def candle_fields(timeframe, evaluated, newest, recent, now_price,
                  now_price_asof):
    """The trigger-side contract fields. `evaluated`/`newest` are
    (open_utc, close) pairs (evaluated may be None when nothing was
    evaluated); `recent` is (open_utc, close) pairs oldest-first,
    closed only. now_price_asof is a datetime or None (None exactly
    when now_price is None: an unread price has no read time)."""
    return {
        "evaluated_bar": (bar_ref(timeframe, evaluated[0], evaluated[1])
                          if evaluated is not None else None),
        "newest_closed_bar": (bar_ref(timeframe, newest[0], newest[1])
                              if newest is not None else None),
        "recent_closed_bars": [bar_ref(timeframe, o, c)
                               for o, c in recent],
        "now_price": now_price,
        "now_price_asof": (iso_z(now_price_asof)
                           if now_price is not None
                           and now_price_asof is not None else None),
    }


def watermark_status(setup, timeframe, newest_open_utc):
    """Compare the newest closed bar's open to the stored watermark.

    Returns {"timeframe", "newest_open_utc", "stored", "status"} where
    status is "new" (evaluate, write back) or "same" (already
    evaluated, silent). A newest bar OLDER than the watermark is
    "same" too (ADR-0033): a lagging feed serves bars this setup has
    already passed. No stored watermark means "new"; an unparseable
    one is compared literally, and the watermark setters refuse it.
    """
    stored = (setup.get("watermarks") or {}).get(timeframe)
    newest = newest_open_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "timeframe": timeframe,
        "newest_open_utc": newest,
        "stored": stored,
        "status": ("same" if _at_or_before(newest, stored)
                   else "new"),
    }


def _at_or_before(newest, stored):
    """newest <= stored as instants; equality only when `stored` does
    not parse."""
    if not stored:
        return False
    try:
        stored_dt = dt.datetime.fromisoformat(
            str(stored).replace("Z", "+00:00"))
    except ValueError:
        return stored == newest
    if stored_dt.tzinfo is None:
        stored_dt = stored_dt.replace(tzinfo=dt.timezone.utc)
    return dt.datetime.fromisoformat(
        newest.replace("Z", "+00:00")) <= stored_dt


def trigger_already_evaluated(setup, timeframe, newest_open_utc):
    """True when the stored trigger watermark already sits on or past
    the newest closed bar (entry placed, or an edit seeded it past
    that bar, Batch C item 8): the trigger must not fire or
    past-target on it again."""
    return watermark_status(
        setup, timeframe, newest_open_utc)["status"] == "same"


# --- Missed-trigger catch-up (ADR-0044) ------------------------------------
# Entry evaluation walks every unevaluated closed bar oldest-first,
# the trigger-side twin of the exit walk. Candidates are dicts with
# open_utc / close_utc (aware datetimes), close, and level (the
# trigger level at that bar: fixed price, or the line's value there).

def parse_instant(value):
    """ISO-8601 stamp -> aware datetime, or None when unparseable.
    A naive stamp is read as UTC (watermarks are written in UTC)."""
    if not value:
        return None
    try:
        parsed = dt.datetime.fromisoformat(
            str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed


def classify_trigger_close(direction, close, level, target):
    """trigger / past_target / no_trigger for one close vs a level.
    Long triggers above the level, short below; at or beyond the
    target is past-target. Unknown direction raises, never defaults."""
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


def stop_crossed(direction, close, stop):
    """True when a close is at or beyond the stop (the would-have
    position would already be stopped out). No stop, never crossed."""
    if stop is None:
        return False
    return close <= stop if direction == "long" else close >= stop


def evaluate_trigger_walk(direction, target, candidates, newest_open_utc,
                          created_dt=None, stop=None):
    """Walk unevaluated trigger candidates oldest-first.

    Returns a dict: status, evaluated (the candidate the verdict is
    about), hit (the triggering candidate that counts, or None),
    catch_up (the hit closed before the newest bar and at/after
    creation, so a run should have seen it: the monitor was down or
    blind), stale_hit (the hit is older than the newest bar, creation
    bar included: validity checks apply either way), and invalidated
    (first candidate at/after the hit whose close crossed the stop,
    stale hits only, else None).

    Past-target is judged on the newest close only (Dec 22, 2026 ETH
    rule): an earlier bar beyond the target falls through when price
    came back inside it. A hit older than the newest bar still fires
    even when the newest close retraced back across the level, the
    creation-bar precedent, unless the stop was crossed meanwhile;
    the placement guard re-judges target and stop on fresh price.
    A hit invalidated by the stop does not consume a later fresh
    trigger: the walk resumes after the invalidation bar. A
    manual_only hit (IBKR session end) likewise yields to a later
    ordinary trigger. Past-target never overrides an invalidation:
    a stopped-out would-have trade is consumed, not a mental winner."""
    newest = candidates[-1]

    def triggers_from(start):
        return [cand for cand in candidates[start:]
                if classify_trigger_close(
                    direction, cand["close"], cand["level"],
                    target) == "trigger"]

    hit = None
    invalidated = None
    search_from = 0
    while True:
        triggers = triggers_from(search_from)
        if not triggers:
            hit, invalidated = None, None
            break
        hit = triggers[0]
        if hit.get("manual_only"):
            ordinary = [c for c in triggers if not c.get("manual_only")]
            if ordinary:
                hit = ordinary[0]
        invalidated = None
        if stop is not None and hit["open_utc"] < newest_open_utc:
            for cand in candidates:
                if cand["open_utc"] >= hit["open_utc"] and stop_crossed(
                        direction, cand["close"], stop):
                    invalidated = {"kind": "stop", "candidate": cand,
                                   "level": stop}
                    break
        if invalidated is None:
            break
        resume = candidates.index(invalidated["candidate"]) + 1
        if not triggers_from(resume):
            break
        search_from = resume
    stale_hit = bool(hit is not None
                     and hit["open_utc"] < newest_open_utc)
    catch_up = bool(
        stale_hit
        and (created_dt is None or hit["close_utc"] >= created_dt))
    if invalidated is None and classify_trigger_close(
            direction, newest["close"], newest["level"],
            target) == "past_target":
        status, evaluated = "past_target", newest
    elif hit is not None:
        status, evaluated = "trigger", hit
    else:
        status, evaluated = "no_trigger", newest
    return {"status": status, "evaluated": evaluated, "hit": hit,
            "catch_up": catch_up, "stale_hit": stale_hit,
            "invalidated": invalidated,
            "unevaluated_bars": len(candidates)}


def catch_up_fields(timeframe, walk):
    """Checker-output fields for a trigger walk (additive contract):
    trigger_hit_bar / trigger_hit_close_utc / trigger_level name the
    first triggering bar, catch_up marks a missed trigger, and
    invalidated_after_trigger names a stop/exit hit that consumed
    the would-have trade before recovery. All inert (None/False)
    when nothing triggered."""
    hit = walk["hit"]
    invalidated = walk["invalidated"]
    return {
        "trigger_hit_bar": (bar_ref(timeframe, hit["open_utc"],
                                    hit["close"])
                            if hit is not None else None),
        "trigger_hit_close_utc": (iso_z(hit["close_utc"])
                                  if hit is not None else None),
        "trigger_level": hit["level"] if hit is not None else None,
        "catch_up": walk["catch_up"],
        "stale_hit": walk["stale_hit"],
        "unevaluated_bars": walk["unevaluated_bars"],
        "invalidated_after_trigger": (
            {"kind": invalidated["kind"],
             "bar": bar_ref(invalidated["candidate"].get(
                                "timeframe", timeframe),
                            invalidated["candidate"]["open_utc"],
                            invalidated["candidate"]["close"]),
             "close_utc": iso_z(invalidated["candidate"]["close_utc"]),
             "level": invalidated["level"]}
            if invalidated is not None else None),
    }


CATEGORIES = ("thesis", "reps")
ORIGINS = ("user", "ai")
REVIEW_DIRECTIONS = ("right", "wrong")
REVIEW_EXITS = ("too_tight", "right", "too_wide")
IMAGE_ROLES = ("creation", "entry", "close", "review")


def validate_category_review(setup):
    """Validate the category/review/origin fields (Dec 3; origin
    Dec 18, 2026): `category` is "thesis" or "reps" when present;
    `origin` is "user" or "ai" when present (absent means user);
    `review` (closed setups only) is an object with direction
    right|wrong, exit too_tight|right|too_wide, and an optional
    string note. Missing fields are fine: old files are
    uncategorized, unreviewed, and user-origin, no error. Returns
    the error string, or None when valid."""
    cat = setup.get("category")
    if cat is not None and cat not in CATEGORIES:
        return "category must be thesis or reps, not %r" % (cat,)
    origin = setup.get("origin")
    if origin is not None and origin not in ORIGINS:
        return "origin must be user or ai, not %r" % (origin,)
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


# Entry-type fields, in the order the error message names them (skill
# dispatch). The field order is part of the message: the legacy line +
# limit_price pair keeps its own message, and any other multiple lists
# the present fields in this order. lib/setup.py has the same list on
# purpose (see the module docstring); a truth-table test pins both to
# the same behavior, so a fifth entry type must be added in both places.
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
