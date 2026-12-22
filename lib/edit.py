"""Setup edits (Dec 11, 2026): the one path agents use to mutate a
live setup.

Tony's agent-boundary principle: agents read freely and write their
own artifacts, but mutations of shared runtime state or venue state
go through a CLI that locks, validates, executes, and reports. This
module is that CLI's core (execution/edit_setup.py is the thin
wrapper, mirroring place.py); the monitor imports it for pending_op
repair.

Field classification: every setup field is editable (user-owned),
monitor-owned (execution state the agent never writes), or identity
(changing it is a new setup, not an edit). Unknown fields are
refused. Refusals apply nothing (all-or-nothing per invocation).

Write-ahead intent (pending_op): a multi-step venue operation first
records its intent in the setup file itself (not SQLite: the trading
core must not depend on the publishing outbox), then executes and
verifies, then clears the record. A crash anywhere leaves the record
for the monitor's next run to converge (repair_pending_op, called
before normal processing):

  tpsl          target/stop changed while in_trade (Bitunix): cancel
                the resting TP/SL rows for the position, place the
                new ones, verify by re-reading pending TPSL.
  move_limit    limit_price changed while a plain limit rests: the
                monitor moves the order (cancel + re-place under the
                replacement guards) on its next run.
  replace_entry target/stop changed while an entry order rests: the
                resting order carries the old TP/SL attached, so the
                monitor re-places it at the same price with the new
                TP/SL; if it filled first, the position's TP/SL is
                reconciled instead.

Alignment: reconciliation for trading (the venue is queryable), the
outbox for publishing, write-ahead intent for multi-step venue ops.
Never report success on an unverified move.
"""

import copy
import datetime as dt
import math

import broker as broker_lib  # TP/SL trigger-type constants
import checker as checker_runner  # lib/checker.py (aliased: `checker` is a path)
import instrument  # lib/instrument.py (bar grids for watermark seeding)
import placement  # lib/placement.py (move_limit / replace_limit / fill)
import setup as store  # lib/setup.py (aliased: `setup` is the setup dict)
from setup import SetupError

# --- Field classification ----------------------------------------------------
#
# Every field in the setup schema (skill.md §1, the example setups, and
# the runtime fields the monitor writes back) is in exactly one class.

EDITABLE_FIELDS = {
    # The trade's terms the user owns.
    "target", "stop", "exit",
    "line", "line_limit", "trigger_price", "limit_price",
    "category", "origin", "note", "trigger", "images", "max_wait",
    # Pre-placement only (see PRE_PLACEMENT_ONLY_FIELDS).
    "size", "size_unit", "leverage", "margin_mode",
    # Closed setups only (see TERMINAL_EDITABLE_FIELDS).
    "review",
}

MONITOR_OWNED_FIELDS = {
    # Execution state: written by the monitor / placement / edit CLI
    # itself, never by the agent.
    "status", "watermarks",
    "entry_attempts", "last_entry_attempt", "last_entry_error",
    "checker_error_streak",
    "order_id", "tp_order_id", "stop_order_id",
    "position_id", "position_leverage", "position_margin_mode",
    "position_margin_usd", "line_limit_price", "filled_qty",
    "line_limit_near_miss_pct", "line_limit_near_miss_bar",
    "line_limit_fill_distance_pct", "line_limit_fill_line_value",
    "filled_qty_base",
    "entry_price", "entry_price_unverified",
    "close_price", "realized_pnl", "closed_at", "close_reason",
    "pending_op",
    # Batch D placement intent: write-ahead clientId record,
    # reconciled by placement paths only.
    "placement_intent", "placement_seq",
    # Exit-close intent: write-ahead record the monitor persists
    # before an exit close so a history reconcile attributes it.
    "close_intent",
    # Batch E item 16: last unfilled-order check (fill bound).
    "order_checked_at",
}

IDENTITY_FIELDS = {
    # Changing any of these is a new setup, not an edit. chart_feed /
    # bar_source / anchor_check are the pairing identity: changing
    # them invalidates the anchor verification the setup armed under.
    "id", "symbol", "venue", "direction", "timeframe", "created",
    "instrument_class", "chart_symbol", "chart_feed", "bar_source",
    "anchor_check", "line_timeframe",
}

# Fields that may be removed outright with --unset (removing anything
# else either switches the entry type or deletes a required field).
UNSETTABLE_FIELDS = {
    "target", "stop", "exit", "note", "trigger", "images",
    "max_wait", "leverage", "margin_mode", "review",
    # Unsetting origin restores the absent = user default.
    "origin",
}

# Editable only before an order exists: once an order rests (or a
# position is open) these describe what was actually placed, and
# editing the file would silently diverge from the venue.
PRE_PLACEMENT_ONLY_FIELDS = {"size", "size_unit", "leverage", "margin_mode"}

# On a terminal setup the record is history: only decoration fields
# may change, through this CLI (review/note/origin by --set, images
# by the --image flags; no direct-write exception remains,
# ADR-0017). Origin is attribution decoration with no venue side,
# so a closed suggested trade can still be tagged (Dec 18, 2026).
TERMINAL_EDITABLE_FIELDS = {"review", "images", "note", "origin"}

# Nested edits (dotted paths) are allowed only under these roots;
# everything else is replaced whole or not at all.
NESTED_ROOTS = {"exit", "line", "line_limit", "review"}

KNOWN_TIMEFRAMES = {"30m", "1h", "4h", "1d", "1w"}


class EditRefused(Exception):
    """The edit is refused: nothing was applied. The reason names the
    field and why."""


# --- Value validation --------------------------------------------------------

def _is_number(value):
    return (isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value))


def _positive(value, field):
    if not _is_number(value) or value <= 0:
        raise EditRefused("%s must be a positive number, got %r"
                          % (field, value))
    return value


def _validate_line(cfg, field):
    """Shape-check a trend-line object (the pairing guard still
    verifies anchors against bars at placement; the edit CLI never
    fetches bars). The stored log_slope_per_bar is what the checker
    evaluates, so a whole-line replacement must carry the slope
    recomputed from its anchors."""
    if not isinstance(cfg, dict):
        raise EditRefused("%s must be an object, got %r" % (field, cfg))
    if cfg.get("kind") is not None and cfg["kind"] not in (
            "ray", "horizontal", "trendline"):
        raise EditRefused("%s.kind must be ray|horizontal|trendline, got %r"
                          % (field, cfg["kind"]))
    if cfg.get("scale") is not None and cfg["scale"] != "log":
        raise EditRefused("%s.scale is always log, got %r"
                          % (field, cfg["scale"]))
    if cfg.get("anchor_kind") is not None \
            and cfg["anchor_kind"] not in ("high", "low"):
        raise EditRefused("%s.anchor_kind must be high|low, got %r"
                          % (field, cfg["anchor_kind"]))
    for anchor in ("anchor1", "anchor2"):
        a = cfg.get(anchor)
        if not isinstance(a, dict):
            raise EditRefused("%s.%s must be an object with price and "
                              "time_utc" % (field, anchor))
        _positive(a.get("price"), "%s.%s.price" % (field, anchor))
        try:
            dt.datetime.strptime(str(a.get("time_utc")), "%Y-%m-%d %H:%M")
        except (ValueError, TypeError):
            raise EditRefused(
                "%s.%s.time_utc must be 'YYYY-MM-DD HH:MM', got %r"
                % (field, anchor, a.get("time_utc")))
    if not _is_number(cfg.get("log_slope_per_bar")):
        raise EditRefused(
            "%s.log_slope_per_bar must be a number (recomputed from the "
            "anchors), got %r" % (field, cfg.get("log_slope_per_bar")))
    if cfg.get("buffer_pct") is not None:
        if field != "line_limit":
            raise EditRefused(
                "%s.buffer_pct belongs to a line_limit entry only" % field)
        if not _is_number(cfg["buffer_pct"]) \
                or not 0 <= cfg["buffer_pct"] < 100:
            raise EditRefused(
                "%s.buffer_pct must be a finite percent in [0, 100), "
                "got %r" % (field, cfg["buffer_pct"]))


def _validate_exit(value):
    if value is None:
        return
    if not isinstance(value, dict):
        raise EditRefused("exit must be an object or null, got %r" % (value,))
    has_price = value.get("price") is not None
    has_line = value.get("line") is not None
    if has_price == has_line:
        raise EditRefused(
            "exit must carry exactly one of price or line, never both "
            "and never neither")
    if has_price:
        _positive(value["price"], "exit.price")
    if has_line:
        _validate_line(value["line"], "exit.line")
    tf = value.get("timeframe")
    if tf is not None and str(tf).lower() not in KNOWN_TIMEFRAMES:
        raise EditRefused("exit.timeframe must be one of %s, got %r"
                          % ("/".join(sorted(KNOWN_TIMEFRAMES)), tf))
    unknown = set(value) - {"price", "line", "timeframe"}
    if unknown:
        raise EditRefused("exit has unknown field(s): %s"
                          % ", ".join(sorted(unknown)))


def _validate_images(value):
    if value is None:
        return
    if not isinstance(value, list):
        raise EditRefused("images must be a list, got %r" % (value,))
    for entry in value:
        if not isinstance(entry, dict):
            raise EditRefused("each images entry must be an object, got %r"
                              % (entry,))
        name = entry.get("file")
        if (not isinstance(name, str) or not name
                or "/" in name or "\\" in name or name in (".", "..")):
            raise EditRefused(
                "images entry file must be a plain filename, got %r" % (name,))
        if entry.get("role") is not None and entry["role"] not in (
                "creation", "entry", "close", "review"):
            raise EditRefused(
                "images entry role must be creation|entry|close|review, "
                "got %r" % (entry["role"],))


def _validate_review(value):
    if value is None:
        return
    if not isinstance(value, dict):
        raise EditRefused("review must be an object or null, got %r"
                          % (value,))
    unknown = set(value) - {"direction", "exit", "note"}
    if unknown:
        raise EditRefused("review has unknown field(s): %s"
                          % ", ".join(sorted(unknown)))
    if value.get("direction") is not None and value["direction"] not in (
            "right", "wrong"):
        raise EditRefused("review.direction must be right|wrong, got %r"
                          % (value["direction"],))
    if value.get("exit") is not None and value["exit"] not in (
            "too_tight", "right", "too_wide"):
        raise EditRefused(
            "review.exit must be too_tight|right|too_wide, got %r"
            % (value["exit"],))


def _validate_value(root, value, setup):
    """Shape-check one edited root field's new value."""
    if root == "target":
        if value is not None:
            _positive(value, "target")
    elif root == "stop":
        if value not in (None, "none"):
            _positive(value, "stop")
    elif root in ("limit_price", "trigger_price"):
        _positive(value, root)
    elif root in ("line", "line_limit"):
        _validate_line(value, root)
    elif root == "exit":
        _validate_exit(value)
    elif root == "category":
        if value not in ("thesis", "reps"):
            raise EditRefused("category must be thesis|reps, got %r"
                              % (value,))
    elif root == "origin":
        # Null is the absent = user default spelled out; any
        # other non-enum value refuses, never defaults.
        if value is not None and value not in store.ORIGINS:
            raise EditRefused("origin must be user|ai, got %r"
                              % (value,))
    elif root in ("note", "trigger"):
        if value is not None and not isinstance(value, str):
            raise EditRefused("%s must be a string or null, got %r"
                              % (root, value))
    elif root == "images":
        _validate_images(value)
    elif root == "review":
        _validate_review(value)
    elif root == "max_wait":
        if value is not None:
            try:
                store.parse_max_wait(value, setup.get("timeframe"))
            except SetupError as e:
                raise EditRefused(str(e))
    elif root == "size":
        _positive(value, "size")
    elif root == "size_unit":
        if not isinstance(value, str) or not value:
            raise EditRefused("size_unit must be a non-empty string, got %r"
                              % (value,))
    elif root == "leverage":
        if value is not None:
            _positive(value, "leverage")
    elif root == "margin_mode":
        if value is not None and value not in ("CROSS", "ISOLATED"):
            raise EditRefused("margin_mode must be CROSS|ISOLATED, got %r"
                              % (value,))


# --- Applying edits ----------------------------------------------------------

def _get_path(setup, parts):
    cur = setup
    for part in parts:
        if not isinstance(cur, dict) or part not in cur:
            return None, False
        cur = cur[part]
    return cur, True


def _set_path(setup, parts, value):
    cur = setup
    for part in parts[:-1]:
        nxt = cur.get(part)
        if not isinstance(nxt, dict):
            nxt = {}
            cur[part] = nxt
        cur = nxt
    cur[parts[-1]] = value


def _partially_filled(setup):
    """True when part of the entry has filled (Batch F item 18):
    filled_qty / filled_qty_base recorded by placement. A partial
    position is live exposure even while status is watching and
    no order rests, so edit guards must see it."""
    for field in ("filled_qty", "filled_qty_base"):
        try:
            if float(setup.get(field) or 0) > 0:
                return True
        except (TypeError, ValueError):
            return True  # unreadable fill state: fail closed
    return False


def apply_edits(setup, sets, unsets, current_price=None):
    """Validate and apply `sets` [(dotted_path, value)] and `unsets`
    [dotted_path] to a copy of `setup`. Returns (new_setup, changes)
    where changes is [{field, old, new}] (old/new None when the field
    was absent / is removed). Raises EditRefused with nothing applied
    on any refusal: classification, entry-type switching, state rules,
    or shape. Venue execution (TP/SL move, limit move) is the
    caller's job; this is the pure file-edit validation.

    `current_price` is the venue mark price of the open position,
    fetched by the caller; an in-trade stop edit validates against
    it (a profit-locking stop sits between price and entry) and
    refuses when it is missing rather than falling back to entry."""
    paths = [p for p, _v in sets] + list(unsets)
    if not paths:
        raise EditRefused("no edits given (pass at least one --set or "
                          "--unset)")
    if len(set(paths)) != len(paths):
        raise EditRefused("the same field is edited twice in one "
                          "invocation; combine the edits")
    status = setup.get("status")
    terminal = status in store.TERMINAL_STATUSES
    roots = []
    for path in paths:
        parts = path.split(".")
        root = parts[0]
        roots.append(root)
        if root in MONITOR_OWNED_FIELDS:
            raise EditRefused(
                "%s is monitor-owned execution state; the agent never "
                "writes it" % root)
        if root in IDENTITY_FIELDS:
            raise EditRefused(
                "%s is setup identity; changing it is a new setup, not "
                "an edit" % root)
        if root not in EDITABLE_FIELDS:
            raise EditRefused("%s is not a setup field the edit CLI "
                              "knows; refusing to write it" % root)
        if root == "images":
            # Images attach only through the --image flags, so the
            # CLI copies the bytes itself (ADR-0017); --set would
            # record a screenshot it did not copy and --unset would
            # remove the record (removal is a separate decision,
            # not built). The classification above stays so
            # pending_op `also` validation still knows the field.
            raise EditRefused(
                "images attach via --image/--image-label/"
                "--image-role flags so the CLI copies the bytes "
                "itself; --set/--unset images is refused (image "
                "removal is not built)")
        if len(parts) > 1 and root not in NESTED_ROOTS:
            raise EditRefused(
                "%s is edited whole, not by dotted path (%s)" % (root, path))
        # anchor_kind is display metadata with no venue side
        # (like origin): backfilling it is allowed on terminal
        # and in-trade setups, nested path only. Whole-line
        # replacement keeps every state restriction.
        anchor_kind_only = path in (
            "line.anchor_kind", "line_limit.anchor_kind",
            "exit.line.anchor_kind")
        if terminal and root not in TERMINAL_EDITABLE_FIELDS \
                and not anchor_kind_only:
            raise EditRefused(
                "setup is %s (terminal); only %s may change on a closed "
                "record" % (status, "/".join(sorted(TERMINAL_EDITABLE_FIELDS))))
        if root == "review" and not terminal:
            raise EditRefused(
                "review is written on closed setups only; this setup is %s"
                % status)
        if root in store.ENTRY_TYPE_FIELDS:
            # Entry-type switching is a new setup, not an edit: the
            # field being edited must be the entry type the setup
            # already has.
            if setup.get(root) is None:
                raise EditRefused(
                    "setup has no %s; adding one switches the entry "
                    "type, which is a new setup, not an edit" % root)
            if status == "in_trade" and not anchor_kind_only:
                raise EditRefused(
                    "%s cannot change while in_trade; the entry already "
                    "happened" % root)
        if root in PRE_PLACEMENT_ONLY_FIELDS and (
                status == "in_trade" or setup.get("order_id")
                or _partially_filled(setup)):
            raise EditRefused(
                "%s describes what was actually placed and cannot "
                "change once an order rests, a position is open, or "
                "part of the entry has filled; cancel/recreate the "
                "setup instead" % root)
        if root == "limit_price" and status == "in_trade":
            raise EditRefused(
                "limit_price cannot change while in_trade; the entry "
                "already filled")
    for path in unsets:
        root = path.split(".")[0]
        if len(path.split(".")) > 1 or root not in UNSETTABLE_FIELDS:
            raise EditRefused(
                "%s cannot be unset (unsetting switches the entry type "
                "or deletes a required field); set it to null where "
                "that is meaningful, or recreate the setup" % path)
    # IBKR target/stop: file-only while no order rests; refused once
    # an order or position exists. IBKR is paused, paper, and its
    # bracket/attach paths are unproven live, so there is no verified
    # way to move the resting legs; refusing preserves alignment.
    if setup.get("venue") == "ibkr" and (
            status == "in_trade" or setup.get("order_id")):
        for root in roots:
            if root == "limit_price":
                raise EditRefused(
                    "limit_price cannot change on an IBKR setup with "
                    "a resting order: moving it would cancel the "
                    "bracket entry and orphan its TP/stop legs "
                    "(paused, paper, unproven live); refusing "
                    "preserves file/venue alignment")
            if root in ("target", "stop"):
                raise EditRefused(
                    "%s cannot change on an IBKR setup with a resting "
                    "order or open position: IBKR is paused/paper and "
                    "moving its bracket legs is unproven live; "
                    "refusing preserves file/venue alignment" % root)

    new_setup = copy.deepcopy(setup)
    changes = []
    for path, value in sets:
        parts = path.split(".")
        old, _present = _get_path(new_setup, parts)
        _set_path(new_setup, parts, copy.deepcopy(value))
        changes.append({"field": path, "old": copy.deepcopy(old),
                        "new": copy.deepcopy(value)})
    for path in unsets:
        old, _present = _get_path(new_setup, [path])
        new_setup.pop(path, None)
        changes.append({"field": path, "old": copy.deepcopy(old),
                        "new": None})
    # time_pt is legacy/derived (Dec 18, 2026): an edited line
    # is rewritten without it; stored UTC plus the display
    # timezone config replace it. Unedited lines keep theirs.
    for root in set(roots):
        _cfg = new_setup.get(root)
        if root == "exit" and isinstance(_cfg, dict):
            _cfg = _cfg.get("line")
        if isinstance(_cfg, dict):
            for _anchor in ("anchor1", "anchor2"):
                if isinstance(_cfg.get(_anchor), dict):
                    _cfg[_anchor].pop("time_pt", None)
    # Whole-setup validation of every edited root (nested edits are
    # validated through their root's shape), plus the entry-type
    # invariant: an edit never changes which entry type the setup is.
    for root in sorted(set(roots)):
        _validate_value(root, new_setup.get(root), new_setup)
    try:
        old_type = store.entry_type(setup)
        new_type = store.entry_type(new_setup)
    except SetupError as e:
        raise EditRefused(str(e))
    if old_type != new_type:
        raise EditRefused(
            "edit would switch the entry type %s -> %s; that is a new "
            "setup, not an edit" % (old_type, new_type))
    _reconcile_line_slopes(setup, new_setup, sets, changes)
    if set(roots) & {"target", "stop", "limit_price",
                     "trigger_price"}:
        _validate_target_stop_side(setup, new_setup, set(roots),
                                   current_price)
    return new_setup, changes


def _validate_target_stop_side(setup, new_setup, roots=None,
                               current_price=None,
                               stop_prevalidated=False):
    """Refuse a wrong-side target/stop edit (Batch F item 18): a
    long's target sits above the reference price and its stop
    below; a short's the reverse. Reference is the entry price
    when filled, else the resting entry price when the setup
    carries one; with no reference (line/market entry) the
    target/stop ordering against each other is still checked.

    In trade (or partially filled) an edited stop is the exception
    (Dec 15, 2026): it validates against the current price, not
    entry, because a profit-locking stop sits between the two.
    Short stop above current, long stop below current, entry
    relation irrelevant. No current price refuses loudly; there
    is no entry fallback. An unedited stop is not revalidated
    in trade, so a target edit is never blocked by a resting
    profit-locking stop. `stop_prevalidated` is pending_op repair:
    the stop was validated against the then-current price when the
    edit was recorded, and repair must not wedge because price
    moved since."""
    direction = str(new_setup.get("direction") or "").lower()
    if direction not in ("long", "short"):
        return  # validation elsewhere names the bad direction
    target = new_setup.get("target")
    stop = store.stop_of(new_setup)
    ref = None
    for field in ("entry_price", "limit_price", "trigger_price",
                  "line_limit_price"):
        # An edited entry price is the reference the levels must
        # sit correctly against; otherwise the recorded entry.
        value = new_setup.get(field)
        if value is None:
            value = setup.get(field)
        if _is_number(value):
            ref = float(value)
            break
    def refuse(field, value, relation):
        raise EditRefused(
            "%s %s is on the wrong side for a %s (must be %s); "
            "edit not applied" % (field, value, direction, relation))
    if roots is None:
        roots = {"target", "stop"}
    in_trade = (setup.get("status") == "in_trade"
                or _partially_filled(setup))
    if in_trade:
        if target is not None and "target" in roots and ref is not None:
            if direction == "long" and not float(target) > ref:
                refuse("target", target, "above %s" % ref)
            if direction == "short" and not float(target) < ref:
                refuse("target", target, "below %s" % ref)
        if stop is not None and "stop" in roots \
                and not stop_prevalidated:
            if not _is_number(current_price) \
                    or float(current_price) <= 0:
                raise EditRefused(
                    "cannot validate an in-trade stop edit: current "
                    "price unavailable; refusing rather than "
                    "comparing against entry (edit not applied)")
            cur = float(current_price)
            if direction == "long" and not float(stop) < cur:
                refuse("stop", stop,
                       "below current price %s" % cur)
            if direction == "short" and not float(stop) > cur:
                refuse("stop", stop,
                       "above current price %s" % cur)
        return
    if ref is not None:
        if target is not None:
            if direction == "long" and not float(target) > ref:
                refuse("target", target, "above %s" % ref)
            if direction == "short" and not float(target) < ref:
                refuse("target", target, "below %s" % ref)
        if stop is not None:
            if direction == "long" and not float(stop) < ref:
                refuse("stop", stop, "below %s" % ref)
            if direction == "short" and not float(stop) > ref:
                refuse("stop", stop, "above %s" % ref)
    elif target is not None and stop is not None:
        if direction == "long" and not float(stop) < float(target):
            refuse("stop", stop, "below target %s" % target)
        if direction == "short" and not float(target) < float(stop):
            refuse("target", target, "below stop %s" % stop)


def _line_locations(setup_like):
    """(field, line_cfg, timeframe) for every trend line in a
    setup: entry line / line limit on the line timeframe, exit
    line on the exit timeframe."""
    out = []
    for root in ("line", "line_limit"):
        if isinstance(setup_like.get(root), dict):
            out.append((root, setup_like[root],
                        (setup_like.get("line_timeframe")
                         or setup_like.get("timeframe"))))
    exit_cfg = setup_like.get("exit") or {}
    if isinstance(exit_cfg.get("line"), dict):
        out.append(("exit.line", exit_cfg["line"],
                    (exit_cfg.get("timeframe")
                     or setup_like.get("timeframe"))))
    return out


def _reconcile_line_slopes(old_setup, new_setup, sets, changes):
    """Slope integrity on line edits (Batch E item 14).

    The checker evaluates the stored log_slope_per_bar, so an
    anchor edit that keeps the old slope silently trades a
    different line than the anchors describe. Bitunix bars are
    gapless 24/7, so the slope recomputes exactly from the
    anchors: ln(p2/p1) / bars_between. A nested anchor edit
    recomputes it (recorded as its own change); an explicitly
    supplied slope that disagrees with the anchors is refused.
    CME bars skip halts/weekends, so wall-time division would
    be wrong there: an IBKR anchor edit must carry the
    recomputed slope in the same invocation or it is refused."""
    set_paths = {path for path, _v in sets}
    old_lines = {f: cfg for f, cfg, _tf in _line_locations(old_setup)}
    for field, cfg, timeframe in _line_locations(new_setup):
        root = field.split(".")[0]
        if root not in {p.split(".")[0] for p in set_paths}:
            continue
        old_cfg = old_lines.get(field) or {}
        anchors_changed = any(
            old_cfg.get(a) != cfg.get(a)
            for a in ("anchor1", "anchor2"))
        slope_path = field + ".log_slope_per_bar"
        slope_explicit = slope_path in set_paths or field in set_paths
        if not anchors_changed and slope_path not in set_paths:
            continue
        if new_setup.get("venue") != "bitunix":
            if anchors_changed and not slope_explicit:
                raise EditRefused(
                    "%s anchors changed without log_slope_per_bar: "
                    "CME bar counts skip halts/weekends, so the "
                    "slope cannot be recomputed from wall time; "
                    "set %s (recomputed from the anchors) in the "
                    "same invocation" % (field, slope_path))
            continue
        secs = instrument.INTERVALS.get(
            str(timeframe or "").lower(), (None, None))[1]
        if not secs:
            raise EditRefused(
                "cannot recompute %s slope: unknown timeframe %r"
                % (field, timeframe))
        try:
            t1 = dt.datetime.strptime(
                str(cfg["anchor1"]["time_utc"]), "%Y-%m-%d %H:%M")
            t2 = dt.datetime.strptime(
                str(cfg["anchor2"]["time_utc"]), "%Y-%m-%d %H:%M")
            p1 = float(cfg["anchor1"]["price"])
            p2 = float(cfg["anchor2"]["price"])
        except (KeyError, TypeError, ValueError) as e:
            raise EditRefused(
                "cannot recompute %s slope from its anchors: %s"
                % (field, e))
        bars = (t2 - t1).total_seconds() / secs
        if bars <= 0 or abs(bars - round(bars)) > 1e-9:
            raise EditRefused(
                "%s anchors must sit a whole number of %s bars "
                "apart, got %s bars" % (field, timeframe, bars))
        recomputed = math.log(p2 / p1) / bars
        if slope_explicit and not math.isclose(
                float(cfg["log_slope_per_bar"]), recomputed,
                rel_tol=0.0, abs_tol=1e-7):
            raise EditRefused(
                "%s.log_slope_per_bar %r disagrees with its "
                "anchors (recomputed %r); refusing a stale slope"
                % (field, cfg["log_slope_per_bar"], recomputed))
        if cfg.get("log_slope_per_bar") != recomputed:
            changes.append({
                "field": slope_path,
                "old": copy.deepcopy(cfg.get("log_slope_per_bar")),
                "new": recomputed})
            cfg["log_slope_per_bar"] = recomputed


def seed_edit_watermarks(setup, new_setup, roots, now):
    """Seed watermarks so an edited close-based level applies only
    to bars closing after the edit (Batch C item 8).

    Exit edit on an in-trade setup (whole or nested, timeframe
    change included): the exit watermark for the NEW exit timeframe
    advances to the newest bar already closed at edit time. Without
    this, a missing watermark evaluates the newest closed bar
    against the new level, and a stale watermark after a timeframe
    change walks pre-edit bars against it; either can close the
    position on a bar that closed before the level existed.

    Trigger analogue, confirmed in the checkers: line/trigger_price
    edits on a watching setup likewise re-evaluated the
    already-closed newest bar. Seeding the trigger watermark to
    that bar, plus the checkers honoring a same-bar watermark as
    already evaluated, makes the edited trigger apply from the
    next bar close.

    Not seeded: exit edits while watching (fill seeding owns the
    exit watermark then, and the exit timeframe may equal the
    trigger timeframe, where seeding could suppress a legitimate
    trigger); exit removal (no level to protect); line_limit edits
    (a resting limit priced off the forming bar, moved by design).
    Watermarks only ever advance. Mutates new_setup; returns notes
    for the CLI output. Raises EditRefused when the bar grid cannot
    resolve: an unseeded level edit must not save silently."""
    notes = []
    status = setup.get("status")
    seeds = []  # (timeframe, label)
    if "exit" in roots and new_setup.get("exit") and (
            status == "in_trade" or _partially_filled(setup)):
        exit_cfg = new_setup["exit"]
        seeds.append(((exit_cfg.get("timeframe")
                       or new_setup.get("timeframe")), "exit"))
    if roots & {"line", "trigger_price"} \
            and status in ("watching", "trigger_retry"):
        seeds.append((new_setup.get("timeframe"), "trigger"))
    if not seeds:
        return notes
    try:
        inst = instrument.instrument_for(new_setup)
    except instrument.InstrumentError as e:
        raise EditRefused(
            "cannot seed the edit watermark (bar grid unresolved: "
            "%s); refusing the level edit rather than letting it "
            "fire on a pre-edit bar" % e)
    watermarks = new_setup.get("watermarks")
    if not isinstance(watermarks, dict):
        watermarks = {}
        new_setup["watermarks"] = watermarks
    for timeframe, label in seeds:
        if not timeframe:
            raise EditRefused(
                "cannot seed the %s watermark: no timeframe on the "
                "setup; refusing the level edit" % label)
        try:
            newest = inst.newest_closed_bar_open(now, timeframe)
        except Exception as e:
            raise EditRefused(
                "cannot seed the %s watermark for timeframe %s "
                "(%s); refusing the level edit rather than letting "
                "it fire on a pre-edit bar" % (label, timeframe, e))
        stamp = newest.astimezone(dt.timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ")
        # Monotonic (ADR-0031): max(existing, stamp). An existing
        # stamp that cannot be ordered refuses the edit loudly
        # instead of being silently overwritten.
        timeframe = str(timeframe).lower()
        stored = watermarks.get(timeframe)
        if stored:
            try:
                stored_dt = store.parse_iso(stored)
            except (ValueError, TypeError):
                raise EditRefused(
                    "cannot seed the %s watermark: stored watermark "
                    "%r is unparseable; refusing the level edit "
                    "rather than overwriting it" % (label, stored))
            if stored_dt >= newest:
                continue  # never move a watermark backward
        watermarks[timeframe] = stamp
        notes.append(
            "%s watermark seeded to %s (%s): the edited %s applies "
            "only to bars closing after this edit"
            % (label, stamp, timeframe, label))
    return notes


def tpsl_levels(setup_like):
    """(target, stop) venue levels from a setup dict or a pending_op
    from/to fragment: None means no TP / no stop rests."""
    target = setup_like.get("target")
    stop = store.stop_of(setup_like)
    return (float(target) if target is not None else None,
            float(stop) if stop is not None else None)


# --- TP/SL reconciliation (Bitunix) ------------------------------------------

def _levels_match(current, desired):
    for cur, want in zip(current, desired):
        if cur is None or want is None:
            if cur is not want:
                return False
        elif isinstance(cur, str) or isinstance(want, str):
            # Trigger types (tpStopType/slStopType): exact match. A
            # stale type is drift even at the right level (Dec 15,
            # 2026 TP-last/SL-mark), so a same-value edit re-places.
            if cur != want:
                return False
        elif not math.isclose(cur, want, rel_tol=1e-9, abs_tol=0.0):
            return False
    return True


def _resting_tpsl(brk, setup):
    """(rows, current_levels) for this setup's position. Rows are the
    pending TP/SL orders bound to the setup's positionId; rows for
    other positions (the opposite hedge leg) are never touched. A
    row with no positionId cannot be attributed: it is reported via
    the returned unattributed list so the caller can fail closed
    instead of placing a duplicate."""
    pid = setup.get("position_id")
    if not pid:
        raise SetupError(
            "setup is in_trade with no position_id recorded; cannot "
            "attribute resting TP/SL orders (NEEDS AGENT)")
    mine, unattributed = [], []
    for row in brk.pending_tpsl(setup["symbol"]):
        if not isinstance(row, dict) or not row:
            continue
        row_pid = row.get("positionId")
        if row_pid is None or row_pid == "":
            unattributed.append(row)
        elif str(row_pid) == str(pid):
            mine.append(row)
    tps = [(r["tpPrice"], r.get("tpQty"), r.get("tpStopType"))
           for r in mine if r.get("tpPrice") is not None]
    sls = [(r["slPrice"], r.get("slQty"), r.get("slStopType"))
           for r in mine if r.get("slPrice") is not None]
    if len(tps) > 1 or len(sls) > 1:
        raise SetupError(
            "multiple resting TP/SL orders for position %s; ambiguous "
            "state (NEEDS AGENT)" % pid)
    try:
        # (tp price, sl price, tp qty, sl qty): verify checks the
        # quantities too (Batch F item 18), a right price on the
        # wrong quantity is not aligned. Missing qty reads None
        # and never matches a desired quantity.
        current = (float(tps[0][0]) if tps else None,
                   float(sls[0][0]) if sls else None,
                   float(tps[0][1]) if tps and tps[0][1] is not None
                   else None,
                   float(sls[0][1]) if sls and sls[0][1] is not None
                   else None,
                   tps[0][2] if tps else None,
                   sls[0][2] if sls else None)
    except (TypeError, ValueError) as e:
        raise SetupError("resting TP/SL price/qty unreadable: %s "
                         "(NEEDS AGENT)" % e)
    return mine, unattributed, current


def reconcile_tpsl(ctx, setup, target, stop):
    """Converge the resting TP/SL for the setup's Bitunix position to
    (target, stop), verifying by re-reading pending TPSL. Returns
    "aligned", "position_gone", or "would_align" (dry-run). Raises
    SetupError when alignment cannot be confirmed; the caller leaves
    pending_op in place so the next run retries. Cancel + place, per
    the write-ahead design: the pending_op record covers the window
    between the two."""
    brk = ctx.broker_for(setup)
    positions = brk.positions(setup["symbol"])
    mine_pos = store.find_by_position_id(positions,
                                         setup.get("position_id"))
    if mine_pos is None:
        return "position_gone"
    rows, unattributed, current = _resting_tpsl(brk, setup)
    # Unattributed rows fail closed ALWAYS (Batch F item 18),
    # including when the attributed levels already match and
    # including remove-all: a pid-less row may be this position's
    # TP/SL, so "aligned" cannot be concluded while it rests.
    if unattributed:
        raise SetupError(
            "pending TP/SL order(s) with no positionId cannot be "
            "attributed; refusing to conclude alignment or place a "
            "possible duplicate (NEEDS AGENT)")
    qty = mine_pos.get("qty") or setup.get("size")
    try:
        qty_f = float(qty) if qty is not None else None
    except (TypeError, ValueError):
        qty_f = None
    desired = (target, stop,
               qty_f if target is not None else None,
               qty_f if stop is not None else None,
               broker_lib.TP_STOP_TYPE if target is not None else None,
               broker_lib.SL_STOP_TYPE if stop is not None else None)
    if _levels_match(current, desired):
        return "aligned"
    if ctx.dry_run:
        ctx.would(setup["id"],
                  "move TP/SL to target %s stop %s (cancel %d resting, "
                  "place new, verify)" % (target, stop, len(rows)))
        return "would_align"
    for row in rows:
        oid = row.get("id") or row.get("orderId")
        if not oid:
            raise SetupError(
                "resting TP/SL row has no id; cannot cancel it "
                "(NEEDS AGENT)")
        brk.cancel_tpsl_order(ctx, setup, oid)
    if target is not None or stop is not None:
        brk.place_tpsl(ctx, setup, target, stop, qty)
    _rows, after_unattributed, after = _resting_tpsl(brk, setup)
    if after_unattributed:
        raise SetupError(
            "TP/SL move did not verify: unattributed TP/SL row(s) "
            "appeared (NEEDS AGENT)")
    if not _levels_match(after, desired):
        raise SetupError(
            "TP/SL move did not verify: resting %s, wanted %s "
            "(NEEDS AGENT)" % (after, desired))
    return "aligned"


def follow_filled_qty(ctx, setup):
    """TP/SL of a trade smaller than its setup size (ADR-0038). The
    entry order carried it, so it may be sized to the order: re-place
    it at the position's quantity. A row with no quantity covers the
    whole position and stays. A declared leg that does not rest, or
    cannot be told apart, raises for the caller to flag."""
    target, stop = tpsl_levels(setup)
    if target is None and stop is None:
        return
    position = store.find_by_position_id(
        ctx.broker_for(setup).positions(setup["symbol"]),
        setup.get("position_id"))
    try:
        held = float(position.get("qty"))
    except (AttributeError, TypeError, ValueError):
        raise SetupError("position quantity unreadable")
    if abs(held - float(setup["filled_qty"])) > 1e-9:
        return  # already flagged when the fill was taken
    _rows, unattributed, current = _resting_tpsl(
        ctx.broker_for(setup), setup)
    if unattributed:
        raise SetupError("pending TP/SL order(s) with no positionId "
                         "cannot be attributed")
    missing = [name for name, want, have in (
        ("TP", target, current[0]), ("stop", stop, current[1]))
        if want is not None and have is None]
    if missing:
        raise SetupError("no %s rests for position %s"
                         % (" and no ".join(missing),
                            setup.get("position_id")))
    if any(q is not None and abs(q - held) > 1e-9 for q in current[2:4]) \
            or not _levels_match(current[:2], (target, stop)):
        reconcile_tpsl(ctx, setup, target, stop)


# --- pending_op repair (monitor, before normal processing) -------------------

def _apply_fragment(setup, fragment):
    for field in ("target", "stop"):
        if field in fragment:
            setup[field] = copy.deepcopy(fragment[field])
        else:
            setup.pop(field, None)


def _repair_tpsl(ctx, setup, op):
    sid = setup["id"]
    if setup.get("venue") != "bitunix":
        raise SetupError(
            "pending_op tpsl on a %s setup; only Bitunix TP/SL moves "
            "are built (NEEDS AGENT)" % setup.get("venue"))
    desired = tpsl_levels(op.get("to") or {})
    result = reconcile_tpsl(ctx, setup, desired[0], desired[1])
    if result == "would_align":
        return None  # dry-run: leave pending_op, manage proceeds
    if result != "position_gone":
        _apply_fragment(setup, op.get("to") or {})
        # Combined edits (Batch F item 18): non-TP/SL fields edited
        # in the same invocation ride the pending_op as `also`
        # (field -> new value, absent key = unset) so a failed
        # venue step never silently loses them; they apply only
        # once the TP/SL move verifies, all-or-nothing.
        for field, value in (op.get("also") or {}).items():
            if value is None and field in (op.get("also_unset") or []):
                setup.pop(field, None)
            else:
                setup[field] = copy.deepcopy(value)
    # Position gone: the intended levels are NOT applied. Close
    # classification compares the fill against the file's target/stop,
    # and the levels resting when the position closed are the honest
    # comparison; the edit never took effect.
    setup.pop("pending_op", None)
    if result == "position_gone":
        ctx.log("%s: pending TP/SL edit cleared; position is gone, "
                "close reconciliation proceeds" % sid)
        ctx.main_notes.append(
            "%s pending TP/SL edit cleared (position gone)" % sid)
    else:
        ctx.log("%s: pending TP/SL edit confirmed on the venue "
                "(target %s, stop %s)" % (sid, desired[0], desired[1]))
        ctx.main_notes.append(
            "%s TP/SL edit confirmed (target %s, stop %s)"
            % (sid, desired[0], desired[1]))
    return None


def _repair_entry_move(ctx, setup, op):
    """move_limit / replace_entry: the resting entry order must be
    re-placed (new limit price, or same price with new TP/SL
    attached). Returns a status override for process_setup, or None
    to continue normal processing."""
    sid = setup["id"]
    status = setup.get("status")
    if status in store.TERMINAL_STATUSES:
        setup.pop("pending_op", None)
        ctx.log("%s: pending entry move cleared; setup is %s"
                % (sid, status))
        return status
    if status == "in_trade":
        # Filled before the move: the position carries the old TP/SL.
        # Converge it to the file's target/stop, then manage normally.
        if setup.get("venue") == "bitunix":
            desired = tpsl_levels(setup)
            result = reconcile_tpsl(ctx, setup, desired[0], desired[1])
            if result == "would_align":
                return None
        setup.pop("pending_op", None)
        ctx.log("%s: pending entry move cleared; order filled first, "
                "TP/SL reconciled to the file" % sid)
        ctx.main_notes.append(
            "%s filled before its limit move; TP/SL reconciled" % sid)
        return None
    if ctx.dry_run:
        ctx.would(sid, "repair pending %s (re-place resting entry "
                       "order)" % op.get("kind"))
        return "watching"
    if setup.get("venue") == "ibkr":
        # Batch F item 18: an IBKR entry move cancels the bracket
        # entry and orphans its TP/stop legs; the edit CLI refuses
        # creating one, and a legacy/hand-written record fails
        # closed here instead of executing.
        raise SetupError(
            "pending %s on an IBKR setup; bracket-leg moves are "
            "unproven live, refusing (NEEDS AGENT)" % op.get("kind"))
    if op.get("kind") == "move_limit":
        price = op.get("to")
        label, stored_field = "limit", None
    else:  # replace_entry: same price, new TP/SL attached
        if setup.get("limit_price") is not None:
            price = setup.get("limit_price")
            label, stored_field = "limit", None
        else:
            # Line-limit: re-price from the line NOW, never the
            # stale stored price (Batch F item 18). The checker
            # output carries the current bar's line value; without
            # it the repair waits flagged instead of re-placing
            # at a price the line has moved away from.
            label, stored_field = "line-limit", "line_limit_price"
            checker_out = checker_runner.run_checker_cached(ctx, sid)
            price = (checker_out or {}).get("line_limit_price")
            if price is None:
                raise SetupError(
                    "pending replace_entry on a line-limit setup "
                    "with no fresh line value from the checker; "
                    "not re-placing at the stale stored price "
                    "(NEEDS AGENT)")
    # Batch D: reconcile a leftover placement intent before the
    # fill check on the recorded order id. The crash window this
    # closes: replacement placed, order_id never persisted, file
    # holds the old cancelled id; concluding cancelled here would
    # archive the setup under a live replacement. An adopted
    # replacement satisfies the pending move; an adopted entry
    # order becomes the recorded order and repair proceeds.
    intent = placement.placement_intent(setup)
    if intent is not None:
        intent_kind = intent.get("kind")
        adopted = placement.reconcile_placement_intent(ctx, setup)
        if adopted is not None \
                and intent_kind in ("move_limit", "replace_limit"):
            if getattr(adopted, "position", False):
                fill_status = "in_trade"
            else:
                fill_status = placement.check_order_fill(
                    ctx, setup, adopted, label,
                    lambda: checker_runner.run_checker_cached(
                        ctx, sid))
            if fill_status == "watching":
                if stored_field and intent.get("price") is not None:
                    setup[stored_field] = intent["price"]
                setup.pop("pending_op", None)
                ctx.log("%s: pending entry move done; replacement "
                        "order %s adopted by clientId" % (sid, adopted))
                return "watching"
            if fill_status == "in_trade" \
                    and setup.get("venue") == "bitunix":
                desired = tpsl_levels(setup)
                try:
                    reconcile_tpsl(ctx, setup, desired[0], desired[1])
                except (SetupError, RuntimeError, OSError):
                    setup["status"] = "in_trade"
                    raise
            setup.pop("pending_op", None)
            return fill_status
    oid = setup.get("order_id")
    if oid:
        fill_status = placement.check_order_fill(
            ctx, setup, oid, label,
            lambda: checker_runner.run_checker_cached(ctx, sid))
        if fill_status != "watching":
            # Filled or cancelled on the exchange: the move is moot.
            # A fill still needs its TP/SL converged (handled by the
            # in_trade branch next run via a fresh pending_op? No:
            # converge now, the position exists).
            if fill_status == "in_trade" \
                    and setup.get("venue") == "bitunix":
                desired = tpsl_levels(setup)
                try:
                    reconcile_tpsl(ctx, setup, desired[0], desired[1])
                except (SetupError, RuntimeError, OSError):
                    # Persist the fill record before raising (Batch C
                    # item 7): the setup IS in trade now, and the
                    # monitor manages/exit-evaluates it this run
                    # instead of re-detecting the fill and re-raising
                    # every run. pending_op stays for the next
                    # repair attempt.
                    setup["status"] = "in_trade"
                    raise
            setup.pop("pending_op", None)
            ctx.log("%s: pending entry move cleared; order %s"
                    % (sid, fill_status))
            return fill_status
        result = placement.move_limit(
            ctx, setup, price, label=label,
            stored_price_field=stored_field)
    elif setup.get("limit_price") is not None:
        # The old order is already gone (a previous move cancelled it
        # and the re-place failed): the plain-limit replacement path
        # places at the file's limit_price under its guards.
        result = placement.replace_limit(ctx, setup, None)
    else:
        # Line-limit with no resting order: move_limit's
        # from-scratch path places at the fresh line price under
        # the replacement guards. (replace_limit reads
        # setup["limit_price"] and KeyErrored here, Batch F
        # item 18.)
        result = placement.move_limit(
            ctx, setup, price, label=label,
            stored_price_field=stored_field)
    if result.status == "watching" and setup.get("order_id"):
        setup.pop("pending_op", None)
        ctx.log("%s: pending entry move done; order %s resting at %s"
                % (sid, setup["order_id"], price))
        return "watching"
    if result.status in store.TERMINAL_STATUSES \
            or result.status == "in_trade":
        if result.status == "in_trade" \
                and setup.get("venue") == "bitunix" \
                and setup.get("position_id"):
            # Filled during the move: the position carries the old
            # TP/SL, so converge it to the file's levels before
            # clearing, exactly like the filled-first branch above.
            # Failure raises with pending_op in place for the next
            # run (Dec 13, 2026), in trade so its exit is checked.
            desired = tpsl_levels(setup)
            try:
                reconcile_tpsl(ctx, setup, desired[0], desired[1])
            except (SetupError, RuntimeError, OSError):
                setup["status"] = "in_trade"
                raise
        setup.pop("pending_op", None)
        return result.status
    # Retryable failure counted by Placement; pending_op stays so the
    # next run retries the move (entry_attempts bounds it).
    ctx.log("%s: pending entry move not done yet (%s); will retry "
            "next run" % (sid, result.status))
    return result.status


def validate_pending_op(op, setup=None):
    """Validate a pending_op payload's shape (Batch H P2).

    Only `kind` used to be checked; the payload was trusted, so
    a malformed record (hand-written, torn, or from a future
    schema) could crash repair with a bare TypeError/KeyError,
    silently drop fields (`also` not a dict iterated as keys),
    or converge the venue to garbage levels (tpsl `to` target
    "abc" / -5 / NaN). The record is write-ahead intent for a
    venue operation: anything this code did not write exactly
    is ambiguous state. Raise SetupError naming the bad field;
    the caller leaves pending_op in place and flags NEEDS
    AGENT. Returns op unchanged when valid."""
    def bad(field, why):
        raise SetupError(
            "malformed pending_op: %s %s; record left in place "
            "(NEEDS AGENT)" % (field, why))

    if not isinstance(op, dict):
        bad("pending_op", "must be an object, got %r" % (op,))
    kind = op.get("kind")
    if kind not in ("tpsl", "move_limit", "replace_entry"):
        bad("kind", "unrecognized %r" % (kind,))
    allowed = {"kind", "from", "to", "recorded_at"}
    if kind == "tpsl":
        allowed |= {"also", "also_unset"}
    unknown = set(op) - allowed
    if unknown:
        bad(", ".join(sorted(unknown)), "unknown field(s)")
    if "recorded_at" in op and not isinstance(op["recorded_at"], str):
        bad("recorded_at", "must be a string, got %r"
            % (op["recorded_at"],))

    def fragment(field, required):
        frag = op.get(field)
        if frag is None:
            if required:
                bad(field, "is required")
            return
        if not isinstance(frag, dict):
            bad(field, "must be an object, got %r" % (frag,))
        extra = set(frag) - {"target", "stop"}
        if extra:
            bad("%s.%s" % (field, ", ".join(sorted(extra))),
                "unknown field(s)")
        target = frag.get("target")
        if target is not None and not (_is_number(target)
                                       and target > 0):
            bad(field + ".target",
                "must be a finite positive number or null, got %r"
                % (target,))
        stop = frag.get("stop")
        if stop not in (None, "none") and not (
                _is_number(stop) and stop > 0):
            bad(field + ".stop",
                "must be a finite positive number, null, or "
                "'none', got %r" % (stop,))

    if kind in ("tpsl", "replace_entry"):
        fragment("to", required=True)
        fragment("from", required=False)
    else:  # move_limit: from/to are limit prices
        to = op.get("to")
        if not (_is_number(to) and to > 0):
            bad("to", "must be a finite positive limit price, "
                "got %r" % (to,))
        frm = op.get("from")
        if frm is not None and not (_is_number(frm) and frm > 0):
            bad("from", "must be a finite positive limit price "
                "or null, got %r" % (frm,))
    also = op.get("also")
    if also is not None:
        if not isinstance(also, dict):
            bad("also", "must be an object, got %r" % (also,))
        # Combined-edit fields the edit CLI writes: editable
        # roots other than target/stop, plus seeded watermarks.
        # Anything else (identity, monitor-owned, unknown) in a
        # record repair would apply blindly is refused.
        permitted = (EDITABLE_FIELDS - {"target", "stop"}) \
            | {"watermarks"}
        extra = set(also) - permitted
        if extra:
            bad("also.%s" % ", ".join(sorted(extra)),
                "field(s) repair must never apply")
    also_unset = op.get("also_unset")
    if also_unset is not None:
        if not isinstance(also_unset, list) or not all(
                isinstance(f, str) for f in also_unset):
            bad("also_unset", "must be a list of field names, "
                "got %r" % (also_unset,))
        extra = set(also_unset) - UNSETTABLE_FIELDS
        if extra:
            bad("also_unset", "field(s) %s are not unsettable"
                % ", ".join(sorted(extra)))
        if not set(also_unset) <= set(also or {}):
            bad("also_unset", "names field(s) absent from also")
    if also:
        # Values are applied verbatim by repair, so shape-check
        # each one exactly as the edit CLI would have.
        for key, value in also.items():
            if key == "watermarks":
                if value is not None and (
                        not isinstance(value, dict) or any(
                            not isinstance(v, str)
                            for v in value.values())):
                    bad("also.watermarks",
                        "must map timeframes to stamps, got %r"
                        % (value,))
            else:
                try:
                    _validate_value(key, value, setup or {})
                except EditRefused as e:
                    bad("also." + key, str(e))
    if setup is not None:
        # The record must describe THIS file's state: a tpsl
        # whose `from` is not the file's current levels, a
        # replace_entry whose `to` is not already in the file,
        # or a move_limit to a price the file does not carry
        # is ambiguous intent, never converged blindly.
        def norm(frag):
            # Producer fragments omit absent levels; stop "none"
            # and a missing stop are the same state.
            return {k: v for k, v in (frag or {}).items()
                    if v is not None
                    and not (k == "stop" and v == "none")}
        fragment = norm({k: setup[k] for k in ("target", "stop")
                         if k in setup})
        if kind == "tpsl" and op.get("from") is not None \
                and norm(op["from"]) != fragment:
            bad("from", "%r does not match the file's target/stop %r"
                % (op["from"], fragment))
        if kind == "replace_entry" and norm(op["to"]) != fragment:
            bad("to", "%r does not match the file's target/stop %r"
                % (op["to"], fragment))
        if kind == "move_limit" \
                and op["to"] != setup.get("limit_price"):
            bad("to", "%r does not match the file's limit_price %r"
                % (op["to"], setup.get("limit_price")))
        candidate = dict(setup)
        if kind in ("tpsl", "replace_entry"):
            for key in ("target", "stop"):
                if key in op["to"]:
                    if op["to"][key] is None:
                        candidate.pop(key, None)
                    else:
                        candidate[key] = op["to"][key]
        for key, value in (also or {}).items():
            candidate[key] = value
        for key in also_unset or []:
            candidate.pop(key, None)
        candidate.pop("pending_op", None)
        # Only errors the record itself introduces refuse it;
        # a setup already invalid for other fields is flagged
        # by load validation, and repair must not wedge on it.
        def err_set(d):
            return {(e.get("field"), e.get("error"))
                    for e in store.validate_setup(d)}
        new_errors = err_set(candidate) - err_set(
            {k: v for k, v in setup.items()
             if k != "pending_op"})
        if new_errors:
            bad("pending_op", "applying it would leave an invalid "
                "setup: %s" % "; ".join(
                    "%s: %s" % e for e in sorted(
                        new_errors, key=lambda e: str(e[0]))))
        if store.present_entry_types(candidate) != \
                store.present_entry_types(setup):
            bad("pending_op", "applying it would switch the entry type")
        try:
            _validate_target_stop_side(
                setup, candidate, stop_prevalidated=True)
        except EditRefused as e:
            bad("pending_op", str(e))
    return op


def repair_pending_op(ctx, setup):
    """Converge a setup's pending_op write-ahead record before normal
    processing. Returns a status override when normal processing
    should be skipped this run (entry move handled), else None.
    Raises SetupError (NEEDS AGENT, pending_op left in place) when
    alignment cannot be confirmed. Repair notes ride the existing
    main_notes handoff channel and the run log; the report format
    does not change."""
    op = setup.get("pending_op")
    if op is None:
        return None
    validate_pending_op(op, setup)
    if op["kind"] == "tpsl":
        return _repair_tpsl(ctx, setup, op)
    return _repair_entry_move(ctx, setup, op)
