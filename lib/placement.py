"""Placement (Dec 10, 2026, monitor split step 4).

The guarded single-order execution, the one new component of the monitor
split (design-monitor-split-workflows.md §4). Placement owns:

- the entry guards (run_entry_guards): idempotency, pairing, the
  market-close trigger (market entries only), the placement guard, the
  position cap, and the account state (Broker.ensure_account: the
  setup's declared leverage/margin mode or the 5x Cross default);
- the replacements (Dec 10, polymorphic replacement): each limit
  entry type's own re-place guard set (move_limit for the line-limit
  bar-roll move, replace_limit for the plain-limit re-place), with
  the TP guard measured on the limit price, not the current price;
- the Broker call (place_market / place_limit) and recording the order
  id and price on the setup (place, move_limit, replace_limit);
- the placement-failure path (record_placement_failure: retry counting,
  3 failures -> trigger_failed);
- fill detection (check_order_fill: the order status via the Broker;
  detect_fill: a confirmed fill; record_fill: the fill price, the
  positionId matched by side + qty, the actual leverage/margin mode).

Entry (lib/entry.py) keeps the strategy (which price, when to place or
move) and calls Placement; it never touches the Broker directly. The
creation flow places through the same code via bin/place.py (W3).

Placement takes the Broker from the run context (ctx.broker_for), never
from a module global, so tests inject a fake Broker through the context.
Dry-run places nothing: the Broker records what it would have done.
"""

import datetime as dt
import math
import os
import re

import broker as broker_mod  # lib/broker.py (duplicate-clientId signal)
import checker as checker_runner  # lib/checker.py (aliased: `checker` is a path)
import instrument  # lib/instrument.py (InstrumentError from checker dispatch)
import report  # lib/report.py (SKIP/ERROR items for guard refusals, failures)
import setup as store  # lib/setup.py (aliased: `setup` is the setup dict)
from setup import SetupError

# --- Constants (skill §4, §7; do not change without changing the skill) ---

MAX_POSITIONS_PER_VENUE = 10         # §7 invariant 6, §4 entry flow step 5
MAX_ENTRY_ATTEMPTS = 3               # §4 Retry: 3 attempts per trigger event
SETTLEMENT_EXCEPTION_ACTIVE = False  # §4 step 3, §6: Nov 30 test proved forming bar tracks live last, not settlement; gate stays off


def _created_before(other_created, other_id, own_created, own_id):
    """True when the other setup was created before this one (tie-break
    for two unplaced duplicates: the earlier-created setup claims the
    slot). Falls back to the lower id when either timestamp is missing
    or unparseable, so the order is deterministic either way."""
    try:
        oc = store.parse_iso(other_created) if other_created else None
        mc = store.parse_iso(own_created) if own_created else None
    except (ValueError, TypeError):
        oc = mc = None
    if oc is not None and mc is not None and oc != mc:
        return oc < mc
    return str(other_id or "") < str(own_id or "")


def cap_counted(setup):
    """True when a setup file holds a cap slot at run start (Batch C
    item 9): in trade, or watching/trigger-retry with a placed
    resting entry order (order_id recorded), or with known partial
    exposure (filled_qty > 0, the remainder may still rest). A
    resting order fills into a position without any further guard,
    so it must hold its slot from placement, not from fill."""
    status = setup.get("status")
    if status == "in_trade":
        return True
    if status in store.TERMINAL_STATUSES:
        return False
    # Watching/trigger-retry, and conservatively any unknown or
    # missing status (Batch G item 23): a sibling that fails
    # validation still occupies its slot when its exposure is
    # determinable (a resting order, a position, a partial fill).
    if setup.get("order_id") or setup.get("position_id"):
        return True
    try:
        return float(setup.get("filled_qty") or 0) > 0
    except (TypeError, ValueError):
        return False


def _cap_key(setup):
    return (setup.get("venue"), setup.get("id") or id(setup))


def _cap_counted_ids(ctx):
    counted = getattr(ctx, "cap_counted_setup_ids", None)
    if counted is None:
        counted = set()
        try:
            ctx.cap_counted_setup_ids = counted
        except Exception:
            counted = set()
    return counted


def count_cap_transition(ctx, setup):
    """Count one setup's claim on a venue cap slot, exactly once for
    this run (audit item 10; Batch C item 9 extends the claim to
    resting orders).

    The monitor baselines `ctx.in_trade_count` from setup files that
    already hold a slot at run start (cap_counted: in_trade, or a
    resting entry order, or partial exposure) and seeds
    cap_counted_setup_ids with them, so a baseline setup transitioning
    resting -> in_trade during the run is not counted again. A setup
    still carrying in_trade status is likewise already counted. Any
    other setup claiming a slot during the run (market entry, limit
    placement, fill detection, idempotency hit) increments here. The
    per-run set also makes repeated transition reports for the same
    setup harmless (for example, fill detection followed by the
    move_limit filled-order backstop). Returns True when this call
    performed the increment."""
    if setup.get("status") == "in_trade":
        return False
    counted = _cap_counted_ids(ctx)
    key = _cap_key(setup)
    if key in counted:
        return False
    counted.add(key)
    ctx.in_trade_count[setup["venue"]] += 1
    return True


# Historical name (PR #16): the transition counted is now any cap
# claim, resting orders included.
count_in_trade_transition = count_cap_transition


def release_cap_slot(ctx, setup):
    """Free a setup's cap slot when it reaches a terminal status
    during the run (close, expiry, cancel), so a later setup in the
    same run can use it. Only a setup this run counted (baseline or
    transition) releases; anything else is a no-op. Returns True
    when a slot was freed."""
    counted = _cap_counted_ids(ctx)
    key = _cap_key(setup)
    if key not in counted:
        return False
    counted.discard(key)
    venue = setup.get("venue")
    if venue in ctx.in_trade_count:
        ctx.in_trade_count[venue] = max(
            0, ctx.in_trade_count[venue] - 1)
    return True


def _record_placed_claim(ctx, setup):
    """Record this run's placement claim on (venue, symbol, direction,
    size, id), so a same-direction setup processed later in the same
    run sees it even before the first setup's file is saved. The size
    stays in the tuple for shape compatibility; the lockout check
    ignores it. Defensive: a context without the attribute
    (unit-test fakes) gets one."""
    try:
        direction = store.direction_of(setup)
    except (KeyError, ValueError, TypeError, SetupError):
        return
    claims = getattr(ctx, "placed_claims", None)
    if claims is None:
        try:
            ctx.placed_claims = set()
            claims = ctx.placed_claims
        except Exception:
            return
    claims.add((setup.get("venue"), setup.get("symbol"), direction,
                setup.get("size"), setup.get("id")))


def find_duplicate_setup(ctx, setup):
    """The live setup already claiming this setup's (venue, symbol,
    direction) slot, or None (Item 6, widened Dec 11, 2026).

    Same-direction adds (averaging down / adding on) are explicitly
    not supported yet, until a tranche design lands. On Bitunix,
    same-direction orders on one symbol merge into a single position
    (hedge mode), and get_order_detail carries no positionId
    (official docs), so two setup files would claim one exchange
    position with conflicting TP/exit ownership and wrong P&L
    attribution. The guard therefore refuses a second same-direction
    setup on the same venue and symbol regardless of size, before it
    places, so the broken state can never arise. Opposite direction
    on the same symbol is a separate hedge-mode position and stays
    allowed.

    A sibling setup claims the slot when it is watching,
    trigger_retry, or in_trade with the same venue, symbol, and
    direction (size is ignored), and either it already placed
    (order_id / position_id set) or it was created first (the
    earlier-created setup claims the slot; the later one waits until
    the first resolves). Same-run placements are covered by
    ctx.placed_claims (the claim tuple still carries qty; the check
    ignores it). The setup never claims against itself: its own
    same-run claim and its own file are excluded, so replace_limit
    re-placing its own order and the line-limit move keep working.
    A second file with the same
    id, and an unparseable sibling, both block placement (Batch G
    item 23); a setup whose own path is unknown cannot be checked
    against sibling files and is allowed (the check is a guard, not
    a gate), though same-run claims still apply."""
    sid = setup.get("id")
    venue = setup.get("venue")
    symbol = setup.get("symbol")
    try:
        direction = store.direction_of(setup)
    except (KeyError, ValueError, TypeError, SetupError):
        return None
    # 1. Same-run placements (the run loop may not have saved the
    #    first setup's file yet). Qty is ignored: any size locks out.
    for (v, s, d, _q, oid) in getattr(ctx, "placed_claims", set()) or set():
        if oid != sid and v == venue and s == symbol and d == direction:
            return oid
    # 2. Sibling setup files in the same venue dir.
    paths = getattr(ctx, "setup_paths", None) or {}
    own_path = paths.get(sid) if isinstance(paths, dict) else None
    if not own_path or not os.path.isfile(own_path):
        # No real own file: the sibling dir cannot be identified
        # (a guard, not a gate; same-run claims above still apply).
        return None
    own_dir = os.path.dirname(os.path.abspath(own_path))
    try:
        names = sorted(os.listdir(own_dir))
    except OSError:
        return None
    own_created = setup.get("created")
    for name in names:
        if not name.endswith(".json"):
            continue
        path = os.path.join(own_dir, name)
        if os.path.abspath(path) == os.path.abspath(own_path):
            continue
        try:
            # Sibling state scan: an invalid sibling that holds a
            # position still claims its slot; read raw (the sibling
            # itself is flagged by the setup loop, never traded).
            other = store.load_setup(path, validate=False)
        except (OSError, ValueError, SetupError):
            # Unparseable sibling (Batch G item 23): its identity
            # is not determinable, so it conservatively blocks
            # this placement instead of being skipped. The run
            # loop flags the file itself NEEDS AGENT; resolving
            # or removing it unblocks entry.
            return name[:-5]
        if other.get("id") == sid:
            # A second file carrying this setup's id is duplicate
            # identity, not itself (Batch G item 23): neither
            # file may place until resolved.
            return sid
        # Identity determinable in part still claims
        # conservatively: a missing/invalid venue, symbol, or
        # direction cannot prove this sibling is a different
        # slot, so it is treated as possibly this slot. A known
        # different venue/symbol/direction, or a known terminal
        # status, frees it.
        if other.get("venue") not in (None, venue):
            continue
        if other.get("symbol") not in (None, symbol):
            continue
        if other.get("status") in store.TERMINAL_STATUSES:
            continue
        try:
            other_direction = store.direction_of(other)
        except (KeyError, ValueError, TypeError, SetupError):
            other_direction = None
        if other_direction not in (None, direction):
            continue
        if other.get("order_id") or other.get("position_id"):
            return other.get("id") or name[:-5]
        if other.get("status") not in ("watching", "trigger_retry",
                                       "in_trade"):
            # Unknown status with no order: possibly live.
            return other.get("id") or name[:-5]
        if other_direction is None or other.get("symbol") is None \
                or other.get("venue") is None:
            return other.get("id") or name[:-5]
        if _created_before(other.get("created"), other.get("id"),
                           own_created, sid):
            return other.get("id") or name[:-5]
    return None


def same_direction_skip_reason(dup, setup=None):
    """The SKIP reason for the same-direction lockout: plain that
    adds are not supported yet, naming the live claimant. A dup
    equal to the setup's own id is duplicate identity instead."""
    if setup is not None and dup == setup.get("id"):
        return ("Duplicate setup id %s in another file; neither "
                "places until resolved" % dup)
    return "Same-direction setup %s live; adds not supported yet" % dup


def _refuse_same_direction(ctx, setup, dup, current):
    """Report a same-direction lockout refusal exactly as the old
    duplicate refusal was reported (SKIP item, main-chat note, log
    line); only the matching rule and the reason text changed. The
    setup stays watching, so it can place once the claimant
    resolves (closes, expires, or fails) -- like a cap skip."""
    sid = setup["id"]
    reason = same_direction_skip_reason(dup, setup)
    report.collect_skip(ctx, setup, reason, current)
    if dup == sid:
        ctx.main_notes.append(
            "%s duplicate setup id in another file; neither "
            "places until resolved (NEEDS AGENT)" % sid)
        ctx.error(sid, "duplicate setup id",
                  "setup id %s appears in another active file; "
                  "neither places until resolved (NEEDS AGENT)"
                  % sid)
    else:
        ctx.main_notes.append(
            "%s same-direction setup %s live; adds not supported "
            "yet; not placing" % (sid, dup))
    try:
        direction = store.direction_of(setup)
    except (KeyError, ValueError, TypeError, SetupError):
        direction = "?"
    ctx.log("%s blocked by same-direction setup %s (same %s %s %s); "
            "adds not supported yet; not placing"
            % (sid, dup, setup.get("venue"), setup.get("symbol"),
               direction))


def broker_for_setup(ctx, setup):
    """The setup's Broker from the run context (tests inject a fake one
    via ctx.brokers)."""
    return ctx.broker_for(setup)


# --- Bracket-leg hazard guards (Dec 16, 2026 abstraction audit) -----
# IBKR TP/stop are separate bracket child orders. Cancelling only
# the entry (move_limit, expire) can orphan them; a partial fill
# leaves full-size legs that overshoot; IBKR close_market ignores
# qty and closes full size. Edit refusals shielded these paths,
# but the paths themselves did not. These guards refuse loudly
# BEFORE anything is cancelled, keyed on the instrument's
# bracket_legs capability, not the venue string.

def _bracket_legs_capability(setup):
    try:
        class_name, cls = instrument.instrument_class_for(setup)
    except instrument.InstrumentError as e:
        raise SetupError("%s (NEEDS AGENT)" % e)
    if cls is None:
        raise SetupError(
            "instrument_class %r is not built; refusing "
            "(NEEDS AGENT)" % class_name)
    return cls.bracket_legs()


def bracket_legs_declared(setup):
    """True when TP/stop bracket legs exist or are declared: a
    recorded leg id, or a target/stop the entry bracket carries."""
    return bool(setup.get("tp_order_id")
                or setup.get("stop_order_id")
                or setup.get("target") is not None
                or store.stop_of(setup) is not None)


def require_bracket_safe_cancel(setup, action, partial=False):
    """Refuse an entry-cancel action (move/expire) that would
    orphan bracket legs or strand a partial under full-size legs.
    No-op for non-bracket instruments (Bitunix TP/SL ride the
    position) and for bracket setups with no legs and no partial.
    Raises before any cancel; the resting order stays untouched."""
    if not _bracket_legs_capability(setup):
        return
    if partial:
        raise SetupError(
            "refusing to %s: partial fill on a bracket-leg "
            "setup; cancelling the entry would strand the "
            "partial under full-size TP/stop legs (unproven "
            "live, NEEDS AGENT)" % action)
    if bracket_legs_declared(setup):
        raise SetupError(
            "refusing to %s: bracket TP/stop legs are declared "
            "or recorded; cancelling only the entry would "
            "orphan them (unproven live, NEEDS AGENT)" % action)


def require_close_qty_safe(setup, qty):
    """Refuse a partial-quantity close on a bracket-leg setup:
    IBKR close_market ignores qty and closes the full setup
    size, overshooting a partial. Full-size closes pass; the
    guard runs before TP/SL are cancelled, so a refusal leaves
    protection in place."""
    if qty is None or not _bracket_legs_capability(setup):
        return
    try:
        qty_f = float(qty)
        size_f = float(setup.get("size"))
    except (TypeError, ValueError):
        raise SetupError(
            "refusing close: quantity %r or size %r unreadable "
            "on a bracket-leg setup (NEEDS AGENT)"
            % (qty, setup.get("size")))
    if qty_f != size_f:
        raise SetupError(
            "refusing partial close of %s of %s on a bracket-leg "
            "setup: the venue close ignores qty and would close "
            "full size (NEEDS AGENT)" % (qty, setup.get("size")))


# --- Placement intent (Batch D: ambiguous-placement idempotency) -----------
# A sibling of pending_op, not a pending_op kind: pending_op is
# edit-intent converged by repair before normal processing, while a
# placement intent is reconciled inside the placement paths
# themselves (place / move_limit / replace_limit / fill detection /
# expiry / entry-move repair), exactly where a retry would otherwise
# place a second order. Lifecycle:
#
#   begin:    persist {kind, client_id, price, qty} atomically in
#             the setup file BEFORE the venue call (Bitunix only;
#             dry-run persists and sends nothing)
#   success:  record order_id, clear the intent
#   duplicate (venue error 30042): defense in depth only. Live
#             evidence Dec 13, 2026 (LTC test step 3): post-fill
#             the venue does NOT deduplicate clientId; re-placing
#             identical terms created a real second order. The
#             resting case is untested. Nothing may rely on a
#             duplicate rejection; if one ever fires, query and
#             adopt, or wedge -- never re-place fresh.
#   definitive rejection (venue error code, not 30042): no order
#             was created; clear the intent, count the failure
#   ambiguous failure (timeout, lost response, crash): the intent
#             stays; the next attempt reconciles by clientId
#             before placing anything, and exhaustion never
#             archives the setup while the intent is unresolved
#   reconcile: query-before-retry is the ONLY guard against a
#             double order. Found resting -> adopt order_id;
#             found filled -> adopt and record the fill; order
#             definitively absent from BOTH pending and detail
#             reads -> position check (an attributable position
#             adopts or wedges), then place with the same
#             clientId; any query failure, empty-but-unproven
#             shape, or ambiguous attribution -> NEEDS AGENT,
#             intent stays, nothing placed. A wedged setup is
#             acceptable; a double order is not.
#
# client_id is deterministic: sanitized setup id + a persisted
# monotonic placement_seq, within the venue's reported 64-char cap.
# The seq never resets, so a later placement never reuses an earlier
# order's clientId. Both fields are monitor-owned (edit CLI refuses
# them). IBKR has no equivalent assumed: its placement ambiguity
# stays fail-stop (paused, paper).

CLIENT_ID_MAX = 64


def make_client_id(setup_id, seq):
    """Deterministic clientId for one placement intent: the setup
    id sanitized to [A-Za-z0-9-] plus the placement sequence,
    truncated from the left of the id part so the sequence suffix
    always survives within the 64-char cap."""
    suffix = "-%d" % seq
    base = re.sub(r"[^A-Za-z0-9-]", "-", str(setup_id or "setup"))
    base = base.strip("-") or "setup"
    return base[:CLIENT_ID_MAX - len(suffix)] + suffix


def persist_setup(ctx, setup):
    """Atomically persist the setup dict mid-flow (the write-ahead
    half of placement intent and of Position's close intent).
    Production callers (monitor, place.py, edit repair) always
    register the setup's path on ctx.setup_paths; a direct
    unit-test call without a path logs instead of writing, so the
    intent still rides the dict."""
    if ctx.dry_run:
        return
    paths = getattr(ctx, "setup_paths", None) or {}
    path = paths.get(setup.get("id")) if isinstance(paths, dict) else None
    if path:
        store.save_setup(path, setup, False)
    else:
        ctx.log("%s: no setup path registered; write-ahead intent "
                "not persisted" % setup.get("id"))


_persist_setup = persist_setup


def placement_intent(setup):
    """The setup's placement intent dict, or None."""
    intent = setup.get("placement_intent")
    if isinstance(intent, dict) and intent.get("client_id"):
        return intent
    return None


def begin_placement_intent(ctx, setup, kind, price=None, qty=None):
    """Record write-ahead placement intent and persist it before
    the venue call. Returns the intent dict, or None when no
    intent applies (dry-run, or a venue without clientId
    idempotency: IBKR). An existing intent is reused as-is: a
    retry of the same placement keeps the same clientId, which is
    the whole point (terms refresh to the current attempt)."""
    if ctx.dry_run or setup.get("venue") != "bitunix":
        return None
    existing = placement_intent(setup)
    if existing is not None:
        # Same clientId, refreshed terms: every flow reconciles
        # before re-placing, so a not-found intent's terms may
        # move with the line; if the order somehow does exist,
        # adoption verifies against these terms and a mismatch
        # fails stop instead of adopting the wrong order.
        existing["kind"] = kind
        existing["price"] = price
        existing["qty"] = qty if qty is not None else setup.get("size")
        existing["submitted_at"] = _utc_iso(ctx.now)
        _persist_setup(ctx, setup)
        return existing
    try:
        seq = int(setup.get("placement_seq") or 0) + 1
    except (TypeError, ValueError):
        seq = 1
    setup["placement_seq"] = seq
    intent = {"kind": kind,
              "client_id": make_client_id(setup.get("id"), seq),
              "price": price,
              "qty": qty if qty is not None else setup.get("size"),
              "submitted_at": _utc_iso(ctx.now)}
    setup["placement_intent"] = intent
    _persist_setup(ctx, setup)
    return intent


def _utc_iso(when):
    return when.astimezone(dt.timezone.utc).isoformat()


def _intent_submitted_at(intent):
    """When the intent's order was sent, or None on an intent written
    before the field existed. Its fill is never earlier, so this
    bounds the exit walk when the venue gives no fill time
    (ADR-0033)."""
    return _parse_venue_time(intent.get("submitted_at"))


def _clear_placement_intent(setup):
    setup.pop("placement_intent", None)


def _adopted_row_matches(setup, intent, row):
    """True when a venue row found by clientId matches the intent
    terms on every field the row actually carries. A mismatch is
    ambiguous attribution: never adopt another order."""
    if row.get("clientId") is not None \
            and str(row["clientId"]) != str(intent["client_id"]):
        return False
    if row.get("symbol") is not None \
            and row["symbol"] != setup.get("symbol"):
        return False
    side = row.get("side")
    if side:
        try:
            want = "BUY" if store.direction_of(setup) == "long" \
                else "SELL"
        except SetupError:
            return False
        if str(side).upper() != want:
            return False
    for field, want in (("qty", intent.get("qty")),
                        ("price", intent.get("price"))):
        if want is not None and row.get(field) is not None:
            try:
                if abs(float(row[field]) - float(want)) > 1e-9:
                    return False
            except (TypeError, ValueError):
                return False
    return True


def reconcile_placement_intent(ctx, setup):
    """Converge a leftover placement intent against the venue
    before any new placement (Batch D, hardened Dec 13 after the
    LTC test proved the venue does not deduplicate clientId
    post-fill). Query-before-retry is the only guard against a
    double order, so re-placing requires definitive not-found
    from BOTH the pending-orders query and order detail by
    clientId (order_by_client_id enforces that), plus a position
    check for a fill neither read can see.

    Returns an AdoptedIntent (the adopted order_id as a str, with
    .filled set when the order already filled and the fill was
    recorded here; .position set when a position was adopted
    with no order id), or None when the venue definitively has
    no order and no attributable position (safe to place with
    the same clientId). Raises SetupError (NEEDS AGENT, intent
    left in place, nothing placed) on any query failure or
    ambiguous attribution. No intent / dry-run / non-Bitunix:
    None."""
    intent = placement_intent(setup)
    if intent is None or ctx.dry_run \
            or setup.get("venue") != "bitunix":
        return None
    brk = broker_for_setup(ctx, setup)
    finder = getattr(brk, "order_by_client_id", None)
    if finder is None:
        raise SetupError(
            "placement intent %s cannot be reconciled: broker has "
            "no order_by_client_id (NEEDS AGENT)"
            % intent["client_id"])
    # The recorded order first. A replacement is placed only after the
    # recorded order's cancel is verified, so one that filled or still
    # rests proves the intent's order was never placed; its own fill
    # must not be mistaken for the replacement's (ADR-0032).
    recorded, detail = setup.get("order_id"), None
    recorded_state = "gone"
    if recorded:
        detail = brk.order_detail(recorded)
        recorded_state = require_order_state(setup, recorded, detail)
    if recorded_state == "filled":
        _clear_placement_intent(setup)
        _record_adopted_fill(
            ctx, setup,
            {"price": setup.get("limit_price")
             or setup.get("line_limit_price"),
             "submitted_at": intent.get("submitted_at")}, detail)
        ctx.log("%s: recorded order %s filled; placement intent %s was "
                "never placed, cleared"
                % (setup["id"], recorded, intent["client_id"]))
        return AdoptedIntent(str(recorded), filled=True)
    try:
        row = finder(setup["symbol"], intent["client_id"])
    except SetupError:
        raise
    except broker_mod.OrderUnknownError as e:
        if recorded_state not in ("resting", "partial"):
            raise SetupError(
                "could not reconcile placement intent %s: %s; not "
                "placing (NEEDS AGENT)"
                % (intent["client_id"], str(e)[:200]))
        # The recorded order still rests, so no replacement was sent.
        row = None
    except RuntimeError as e:
        raise SetupError(
            "could not reconcile placement intent %s: %s; not "
            "placing (NEEDS AGENT)"
            % (intent["client_id"], str(e)[:200]))
    if row is None and recorded_state in ("resting", "partial"):
        return None
    if row is None:
        return _adopt_intent_position(ctx, setup, intent, brk)
    oid = row.get("orderId") or row.get("id")
    if not oid or not _adopted_row_matches(setup, intent, row):
        raise SetupError(
            "placement intent %s matched an unattributable order "
            "%r; not placing (NEEDS AGENT)"
            % (intent["client_id"], row))
    state = require_order_state(setup, oid, row)
    if intent.get("kind") == "market" and state != "filled":
        return _reconcile_unfilled_market(
            ctx, setup, intent, row, str(oid), state)
    setup["order_id"] = str(oid)
    _clear_placement_intent(setup)
    filled = _record_adopted_fill(ctx, setup, intent, row)
    ctx.log("%s: adopted order %s by clientId %s (placement "
            "intent reconciled%s)"
            % (setup["id"], oid, intent["client_id"],
               ", already filled" if filled else ""))
    return AdoptedIntent(str(oid), filled=filled)


def _reconcile_unfilled_market(ctx, setup, intent, row, oid, state):
    """A market intent whose order exists but is not FILLED
    (ADR-0032). Entry has no path that watches a resting market
    order, so one still working stops NEEDS AGENT with the intent
    kept. Gone with nothing filled is the same as no order: the
    intent clears here, so a later entry takes a fresh clientId.
    Gone after a partial fill is a live position: attributed and
    recorded in trade, or NEEDS AGENT. Raises before any mutation."""
    filled = order_filled_qty(row, setup["venue"])
    if state != "gone" or filled is None:
        raise SetupError(
            "market entry order %s (clientId %s) reads %r, filled "
            "%s; neither in trade nor gone (NEEDS AGENT)"
            % (oid, intent["client_id"], row.get("status"), filled))
    if filled <= 0:
        _clear_placement_intent(setup)
        ctx.log("%s: market entry order %s is gone unfilled; intent "
                "%s cleared" % (setup["id"], oid, intent["client_id"]))
        return None
    brk = broker_for_setup(ctx, setup)
    if brk.find_position_for_entry(setup, qty=filled) is None:
        raise SetupError(
            "market entry order %s is gone after filling %s of %s, "
            "but no matching position could be attributed (NEEDS "
            "AGENT)" % (oid, filled, setup.get("size")))
    setup["order_id"] = oid
    _clear_placement_intent(setup)
    detect_fill(ctx, setup, oid, {}, "market", filled_qty=filled,
                fill_time=order_fill_time(row),
                sent_at=_intent_submitted_at(intent))
    return AdoptedIntent(oid, filled=True)


def resolve_placement_intent(ctx, setup):
    """Settle a leftover placement intent before anything else looks
    at a waiting setup (ADR-0032): expiry, a no-trigger bar, or a
    past-target verdict must never act on a setup whose order may be
    live. Needs the order API only, so it also runs blind.

    Returns "in_trade" when the order filled (fill recorded, exit
    watermark at the fill-time seed), else None to continue: a
    resting order is recorded, a definitively absent one clears the
    intent. An unclear answer raises NEEDS AGENT with the intent
    kept."""
    intent = placement_intent(setup)
    if intent is None or ctx.dry_run \
            or setup.get("venue") != "bitunix":
        return None
    sid = setup["id"]
    adopted = reconcile_placement_intent(ctx, setup)
    if adopted is None:
        _clear_placement_intent(setup)
        ctx.log("%s: placement intent %s has no order or position; "
                "cleared" % (sid, intent["client_id"]))
        return None
    _record_placed_claim(ctx, setup)
    setup["entry_attempts"] = 0
    count_cap_transition(ctx, setup)
    if getattr(adopted, "filled", False):
        if store.exit_configured(setup) \
                and store.exit_watermark(setup) is None:
            # No bound at all (already flagged NEEDS AGENT): start the
            # exit walk now, since an unseeded one reads the newest
            # closed bar, which may predate the entry.
            seed_exit_watermark_for_fill(ctx, setup, sent_at=ctx.now)
        ctx.main_notes.append(
            "%s entry fill found by clientId @ %s"
            % (sid, setup.get("entry_price")))
        return "in_trade"
    if store.entry_type(setup) == "line_limit" \
            and intent.get("price") is not None:
        setup["line_limit_price"] = intent["price"]
    ctx.main_notes.append(
        "%s order %s adopted by clientId (placement intent "
        "reconciled)" % (sid, adopted))
    return None


class AdoptedIntent(str):
    """The adopted order_id from reconcile_placement_intent, as a
    plain str for existing callers, carrying what was adopted:
    filled (the fill is already recorded; transition in_trade,
    never treat as resting) and position (a position adopted
    with no order id; the value is the positionId and must not
    be recorded as order_id or fill-checked as an order)."""

    def __new__(cls, value, filled=False, position=False):
        obj = super().__new__(cls, value)
        obj.filled = filled
        obj.position = position
        return obj


def _record_adopted_fill(ctx, setup, intent, row):
    """Record the fill state of an adopted order. Returns True
    when fully filled: fill price, positionId, accumulated
    filled_qty, and exit watermark seeded from the fill bound,
    exactly like detect_fill, so callers transition in_trade
    instead of treating a filled order as resting. A partial
    fill records the partial position (exit-managed while the
    remainder rests) and returns False."""
    total = total_filled_qty(setup, row)
    want = intent.get("qty")
    if want is None:
        want = setup.get("size")
    fully = broker_mod.order_state(row, setup["venue"]) == "filled"
    if not fully and total is not None and want is not None:
        try:
            fully = total - filled_qty_base(setup) \
                >= float(want) - 1e-9
        except (TypeError, ValueError):
            fully = False
    if fully:
        if total is not None:
            setup["filled_qty"] = total
        guard_price = intent.get("price")
        if guard_price is None:
            guard_price = setup.get("limit_price") \
                or setup.get("line_limit_price")
        record_fill(ctx, setup, setup["venue"],
                    setup.get("order_id"), guard_price,
                    read_in_dry_run=True,
                    filled_qty=total if total else want)
        seeded = seed_exit_watermark_for_fill(
            ctx, setup, None, fill_time=order_fill_time(row),
            sent_at=_intent_submitted_at(intent))
        if seeded is None and (setup.get("exit") or {}):
            ctx.error(setup["id"], "exit watermark unseeded",
                      "adopted filled order with no exit watermark "
                      "seed; exit walk is unbounded (NEEDS AGENT)")
        return True
    if total is not None and total > filled_qty_base(setup):
        _record_partial_position(
            ctx, setup, row,
            sent_at=_intent_submitted_at(intent))
    return False


def _adopt_intent_position(ctx, setup, intent, brk):
    """Position check after definitive order not-found: a fill
    neither query can see (eventual consistency, a detail
    not-found false negative) still opened a position, and
    re-placing would double it -- the venue does not
    deduplicate. Exactness criteria for adoption, all required:
    symbol, side, and qty exactly the intent's, a positionId,
    and avgOpenPrice exactly the intent price when the intent
    has one (a limit fills at its price; a market intent has no
    price, so qty+side+uniqueness is the whole attribution).
    Unique exact candidate with no recorded position_id: adopt
    it (fill recorded, watermark seeded). Anything else that
    could be this intent's fill -- multiple exact candidates, a
    same-qty position at a different price, a known partial
    position grown past its recorded base -- wedges NEEDS
    AGENT with the intent in place. An unrelated same-side
    position of a different quantity is not this intent's fill
    (hedge mode keeps positions separate) and does not block.
    Returns AdoptedIntent(position=True) or None (safe to
    place)."""
    try:
        positions = brk.positions(setup["symbol"])
    except (RuntimeError, SetupError) as e:
        raise SetupError(
            "could not check positions for placement intent %s: "
            "%s; not placing (NEEDS AGENT)"
            % (intent["client_id"], str(e)[:200]))
    want_qty = intent.get("qty")
    if want_qty is None:
        want_qty = setup.get("size")
    want_side = "BUY" if store.direction_of(setup) == "long" \
        else "SELL"
    base = filled_qty_base(setup)
    exact, ambiguous = [], []
    for p in positions:
        if not isinstance(p, dict) or not p.get("positionId"):
            continue
        if p.get("symbol") != setup.get("symbol") \
                or str(p.get("side") or "").upper() != want_side:
            continue
        try:
            qty = float(p.get("qty"))
        except (TypeError, ValueError):
            ambiguous.append(p)
            continue
        if setup.get("position_id") and \
                str(p["positionId"]) == str(setup["position_id"]):
            # The known partial position. Unchanged at its base:
            # the remainder intent has not filled into it. Grown
            # past the base: the remainder may have filled and
            # blended, which cannot be attributed exactly.
            if qty > base + 1e-9:
                ambiguous.append(p)
            continue
        if want_qty is None or abs(qty - float(want_qty)) > 1e-9:
            continue
        price = intent.get("price")
        if price is not None:
            try:
                avg = float(p.get("avgOpenPrice"))
            except (TypeError, ValueError):
                ambiguous.append(p)
                continue
            if abs(avg - float(price)) > 1e-9:
                ambiguous.append(p)
                continue
        exact.append(p)
    if ambiguous or len(exact) > 1:
        raise SetupError(
            "placement intent %s: order not found by clientId "
            "but %d position(s) could be its fill and attribution "
            "is not exact; not placing (NEEDS AGENT)"
            % (intent["client_id"], len(ambiguous) + len(exact)))
    if not exact:
        return None
    if setup.get("position_id"):
        raise SetupError(
            "placement intent %s: exact position %s exists beside "
            "the recorded position %s; attribution ambiguous, "
            "not placing (NEEDS AGENT)"
            % (intent["client_id"], exact[0]["positionId"],
               setup["position_id"]))
    p = exact[0]
    setup["position_id"] = str(p["positionId"])
    if p.get("avgOpenPrice") is not None:
        setup["entry_price"] = float(p["avgOpenPrice"])
        setup.pop("entry_price_unverified", None)
    if p.get("leverage") is not None:
        setup["position_leverage"] = p.get("leverage")
    if p.get("marginMode") is not None:
        setup["position_margin_mode"] = p.get("marginMode")
    setup["filled_qty"] = base + float(want_qty)
    seeded = seed_exit_watermark_for_fill(
        ctx, setup, None, sent_at=_intent_submitted_at(intent))
    if seeded is None and (setup.get("exit") or {}):
        ctx.error(setup["id"], "exit watermark unseeded",
                  "adopted position with no exit watermark seed; "
                  "exit walk is unbounded (NEEDS AGENT)")
    _clear_placement_intent(setup)
    ctx.log("%s: adopted position %s for placement intent %s "
            "(order not found by clientId; position exact)"
            % (setup["id"], p["positionId"], intent["client_id"]))
    return AdoptedIntent(str(p["positionId"]), filled=True,
                         position=True)


def _placement_failure_definitive(err):
    """True when a placement failure definitively created no
    order: a local SetupError refusal, or a venue error response
    carrying a code other than duplicate-clientId. Timeouts, SSH
    failures, and non-JSON responses carry no code and are
    ambiguous: the order may exist, so the intent stays."""
    if isinstance(err, SetupError):
        return True
    code = broker_mod.venue_error_code(err)
    return code is not None \
        and code != broker_mod.DuplicateClientOrderError.code


# --- Guards ----------------------------------------------------------------

# Placement-guard freshness bound (ADR-0031): now_price must have
# been read within this many seconds of the guard. The checker is
# re-run fresh immediately before placing (never the probe cache),
# so a compliant read is seconds old; 300s absorbs a slow checker
# subprocess (120s timeout) plus pairing, and nothing older is a
# current price. A timestamp further than this in the future is
# equally untrustworthy (clock skew / fabricated output).
NOW_PRICE_MAX_AGE_SECS = 300


def _fresh_now_price(checker_out, now=None):
    """The placement guard's current price: checker_out's now_price,
    required fresh (ADR-0031). Missing, non-finite/non-positive,
    missing/unparseable now_price_asof, stale, or future-dated all
    refuse loudly (SetupError, NEEDS AGENT). The evaluated bar's
    close is NEVER a fallback: it is a past candle's close, and
    judging past-target on it is the Dec 22, 2026 wrong-candle bug
    class. `now` defaults to the wall clock (the guard instant)."""
    current = checker_out.get("now_price")
    if current is None:
        raise SetupError(
            "checker gave no now_price for the placement guard; "
            "refusing to place on the evaluated bar's close "
            "(NEEDS AGENT)")
    if (not isinstance(current, (int, float))
            or isinstance(current, bool)
            or not math.isfinite(current) or current <= 0):
        raise SetupError(
            "checker now_price %r is not a positive finite price; "
            "refusing to place (NEEDS AGENT)" % (current,))
    asof_raw = checker_out.get("now_price_asof")
    if not asof_raw:
        raise SetupError(
            "checker gave now_price without now_price_asof; its "
            "freshness cannot be proven, refusing to place "
            "(NEEDS AGENT)")
    try:
        asof = store.parse_iso(asof_raw)
    except (ValueError, TypeError):
        raise SetupError(
            "checker now_price_asof %r is unparseable; refusing "
            "to place (NEEDS AGENT)" % (asof_raw,))
    reference = now or dt.datetime.now(dt.timezone.utc)
    age = (reference - asof).total_seconds()
    if age > NOW_PRICE_MAX_AGE_SECS:
        raise SetupError(
            "checker now_price is stale (%ds old, asof %s, bound "
            "%ds); refusing to place on a stale current price "
            "(NEEDS AGENT)"
            % (int(age), asof_raw, NOW_PRICE_MAX_AGE_SECS))
    if age < -NOW_PRICE_MAX_AGE_SECS:
        raise SetupError(
            "checker now_price_asof %s is %ds in the future; "
            "refusing to place on an untrustworthy timestamp "
            "(NEEDS AGENT)" % (asof_raw, int(-age)))
    return float(current)


def placement_guard_passes(setup, checker_out, now=None):
    """Placement guard (§4 step 4, §2): re-read current price immediately
    before placing; if it has reached the target, treat as past_target.
    The price is the fresh now_price only (ADR-0031, _fresh_now_price);
    the evaluated close never substitutes. Returns (passes,
    current_price)."""
    current = _fresh_now_price(checker_out, now=now)
    target = setup.get("target")
    if target is None:
        return True, current
    direction = store.direction_of(setup)
    if direction == "long" and current >= target:
        return False, current
    if direction == "short" and current <= target:
        return False, current
    return True, current


def price_past_target(setup, price):
    """TP guard measured on a LIMIT price (a fill price), not the
    current price (Dec 10, polymorphic replacement). A limit fills at
    its price, so the price that matters is the price that would fill.
    Long: price >= target refuses. Short: price <= target refuses.
    No target -> never refuses. Returns True when the price is past
    the target. (Batch E item 13: EVERY limit placement measures
    this price, first placement included; only a market/trigger
    entry, which fills at the current price, measures current.)"""
    target = setup.get("target")
    if target is None:
        return False
    direction = store.direction_of(setup)
    if direction == "long":
        return price >= target
    return price <= target


def require_order_state(setup, oid, detail):
    """order_state of this setup's order, stopping loudly on a status
    we do not recognize."""
    state = broker_mod.order_state(detail, setup["venue"])
    if state == "unknown":
        raise SetupError(
            "order %s has unrecognized status %r; refusing to guess "
            "resting vs gone (NEEDS AGENT)"
            % (oid, detail.get("status")
               if isinstance(detail, dict) else detail))
    return state


def held_partial_qty(setup):
    """Filled quantity when the setup holds only part of its size,
    else None."""
    try:
        filled = float(setup.get("filled_qty") or 0)
        size = float(setup.get("size"))
    except (TypeError, ValueError):
        return None
    return filled if 0 < filled < size - 1e-9 else None


def holds_fill(setup):
    """True when any filled quantity is recorded, whatever the size;
    an unreadable one counts, since archiving on it could strand a
    position."""
    try:
        return float(setup.get("filled_qty") or 0) > 0
    except (TypeError, ValueError):
        return True


def refuse_archive_with_partial(setup, why):
    """Raise instead of archiving a setup that holds a fill."""
    if holds_fill(setup):
        raise SetupError(
            "partial position exists (filled %s of %s); not closing "
            "%s (NEEDS AGENT)"
            % (setup.get("filled_qty"), setup.get("size"), why))


def require_partial_position(ctx, setup):
    """Before sizing a remainder with no order resting, the venue
    position must still be exactly the recorded partial. Missing
    (its TP/SL or a hand closed it) or a different quantity means
    size - filled is the wrong order: NEEDS AGENT. A partial with
    no recorded positionId is attributed by exact quantity first.
    Bitunix only: IBKR refuses bracket partials elsewhere."""
    filled = held_partial_qty(setup)
    if filled is None or setup["venue"] != "bitunix":
        return
    brk = broker_for_setup(ctx, setup)
    matches = [p for p in brk.positions(setup["symbol"])
               if brk.position_matches(setup, p, qty=filled)]
    if len(matches) != 1:
        raise SetupError(
            "partial position (filled %s of %s, position %s) does not "
            "match exactly one venue position; not placing the "
            "remainder (NEEDS AGENT)"
            % (filled, setup.get("size"), setup.get("position_id")))
    setup["position_id"] = str(matches[0]["positionId"])


def filled_after_cancel(ctx, setup, oid):
    """Total filled once an order is cancelled: a fill can land
    between the last read and the cancel, and archiving on the
    earlier read would strand it. 0 when nothing filled."""
    if ctx.dry_run:
        return 0
    detail = broker_for_setup(ctx, setup).order_detail(oid)
    return total_filled_qty(setup, detail) or 0


def check_idempotency(ctx, setup):
    """Idempotency first (§4 entry flow step 1): check whether THIS setup
    already has an order or position. The setup's own order_id / position_id
    are the identifiers. A venue-wide signal (the IBKR ledger's total
    unrealizedpnl, or another setup's position on the same symbol) does NOT
    establish that THIS setup placed an order — it only shows the venue has
    a position, which may belong to a different setup. Treating a venue-wide
    signal as this setup's duplicate would wrongly block every fresh trigger
    while any position is open on the venue. If this setup's order or
    position already exists, treat entry as placed. Returns True if a
    duplicate exists.

    A partial position with no live order is not a completed entry
    (ADR-0032): its remainder is still to be placed, once the venue
    position reconciles with the recorded fill."""
    venue = setup["venue"]
    brk = broker_for_setup(ctx, setup)
    oid = setup.get("order_id")
    pid = setup.get("position_id")
    if venue == "ibkr":
        ctx.ibkr_account()
        if oid:
            if require_order_state(
                    setup, oid, brk.order_detail(oid)) != "gone":
                return True
        # A position_id on IBKR cannot be attributed from the ledger (the
        # ledger gives a venue-wide total, not a per-setup position), so the
        # order_id is the identifier here.
        return False
    # Bitunix: the setup's own order, or its own position by position_id.
    if oid and require_order_state(
            setup, oid, brk.order_detail(oid)) != "gone":
        return True
    if held_partial_qty(setup) is not None:
        require_partial_position(ctx, setup)
        return False
    return bool(pid) and store.find_by_position_id(
        brk.positions(setup["symbol"]), pid) is not None


def old_order_state(ctx, setup, oid):
    """State of the setup's own order before a replacement: "live"
    (resting on the exchange), "filled" (the order filled), or
    "gone" (cancelled, rejected, or otherwise not on the exchange).
    The replacement's idempotency is this read, not
    run_entry_guards' check: on a move the old order existing is
    expected, a filled one means the setup is in_trade, and a gone
    one means place from scratch. A read error propagates (fail
    closed): guessing "gone" on a transport failure would risk a
    second live order, and so does an unrecognized status. A partial
    fill is still live.

    The ORDER DETAIL decides, never position existence alone
    (Dec 13, 2026): a visible Bitunix position beside a live order
    is a partial fill whose remainder still rests, so it reads
    "live" and the caller moves the remainder and converges the
    filled part's TP/SL. Reading it "filled" abandoned the
    remainder under the old TP/SL and silently lost edited levels.
    A visible position whose quantity cannot be reconciled with
    the order accounting (filled_qty_base + tradeQty) is ambiguous
    and raises NEEDS AGENT instead of guessing a remainder. IBKR
    is unchanged: no position shortcut ever applied there, and a
    partiallyfilled bracket entry still reads "live" (edit repair
    refuses IBKR entry moves before reaching a move)."""
    venue = setup["venue"]
    brk = broker_for_setup(ctx, setup)
    detail = brk.order_detail(oid)
    state = require_order_state(setup, oid, detail)
    if state in ("filled", "gone"):
        # Gone, partial position or not: the caller sizes any
        # from-scratch placement to the remainder, and expiry has
        # nothing resting to cancel.
        return state
    pid = setup.get("position_id")
    if venue != "ibkr" and pid:
        position = store.find_by_position_id(
            brk.positions(setup["symbol"]), pid)
        if position is not None:
            _require_partial_quantity(setup, oid, detail, position)
    return "live"


def _require_partial_quantity(setup, oid, detail, position):
    """A visible position beside a live order must reconcile with
    the order accounting before any remainder is sized from it:
    total filled (filled_qty_base + this order's tradeQty) must be
    determinable, positive, no more than this order's qty on this
    order, and equal to the position's qty. Anything else is
    ambiguous (stale records, a fill between the two reads, a
    manual partial close) and wedges NEEDS AGENT; the caller
    leaves pending_op / the resting order exactly as they are."""
    total = total_filled_qty(setup, detail)
    current = order_filled_qty(detail, setup.get("venue"))
    try:
        order_qty = float(detail.get("qty"))
    except (TypeError, ValueError):
        order_qty = None
    try:
        position_qty = float(position.get("qty"))
    except (TypeError, ValueError):
        position_qty = None
    if total is None or total <= 0 or current is None \
            or current < 0 \
            or (order_qty is not None and current > order_qty + 1e-9) \
            or position_qty is None \
            or abs(position_qty - total) > 1e-9:
        raise SetupError(
            "cannot determine filled quantity for order %s: a "
            "position exists but tradeQty/filled_qty_base do not "
            "reconcile with it; refusing to guess the remainder "
            "(NEEDS AGENT)" % oid)


def order_filled_qty(detail, venue):
    """Filled quantity from an order-detail dict, or None when it
    cannot be determined. Bitunix get_order_detail returns `tradeQty`
    (the fill amount); IBKR returns `filled`. A missing or
    unparseable value is None: the caller must not guess a fill from
    it (fail closed, Item 3)."""
    if not isinstance(detail, dict):
        return None
    raw = detail.get("filled") if venue == "ibkr" else detail.get("tradeQty")
    if raw is None:
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def is_partial_fill(detail, setup):
    """True when the order detail shows a partial fill: the status is
    PART_FILLED / partiallyfilled, or the filled quantity is between
    0 and the setup size. A fully filled order is not partial, even
    when it was a remainder order whose tradeQty is below the setup
    size (Batch A item 3: expiry treated a filled remainder as
    partial and wedged on the cancel verification); an
    undeterminable quantity is not claimed partial either (the
    caller refuses to move on an undeterminable fill)."""
    if not isinstance(detail, dict):
        return False
    venue = setup.get("venue")
    state = broker_mod.order_state(detail, venue)
    if state == "filled":
        return False
    if state == "partial":
        return True
    filled = order_filled_qty(detail, venue)
    size = setup.get("size")
    if filled is None or size is None:
        return False
    try:
        return 0 < filled < float(size)
    except (TypeError, ValueError):
        return False


# --- Partial-fill accounting (Batch A item 4) -------------------------------
# `filled_qty` on the setup is the TOTAL filled across every order the
# setup has placed. `filled_qty_base` is the part of that total filled
# by prior orders (replaced or cancelled), excluding the current
# resting order, whose fill is read from its order detail. The split
# is what makes repeated partial fills accumulate instead of
# overwriting: total = base + current order's tradeQty, and the base
# advances to the total only when a new order replaces the old one
# (or the old one is gone), never while the same order rests, so
# re-reading the same order cannot double-count.

def filled_qty_base(setup):
    """Filled quantity from prior orders, excluding the current
    resting order. 0 when absent or unreadable."""
    try:
        return float(setup.get("filled_qty_base") or 0)
    except (TypeError, ValueError):
        return 0.0


def total_filled_qty(setup, detail):
    """Total filled across all of the setup's orders, given the
    current order's detail: filled_qty_base + this order's filled
    quantity. None when this order's filled quantity cannot be
    determined (the caller must not guess, fail closed)."""
    current = order_filled_qty(detail, setup.get("venue"))
    if current is None:
        return None
    return filled_qty_base(setup) + current


def record_partial_fill(ctx, setup, detail):
    """Record the total filled quantity on the setup from the current
    order's detail, accumulating across replaced orders (Batch A
    item 4). Returns the total, or None when it cannot be
    determined (filled_qty is left as it was)."""
    total = total_filled_qty(setup, detail)
    if total is None:
        return None
    setup["filled_qty"] = total
    ctx.log("%s: partially filled %s of %s"
            % (setup["id"], total, setup.get("size")))
    return total


def remaining_qty(setup):
    """Unfilled remainder to place when a partial position already
    exists: size - filled_qty (the accumulated total). None when
    nothing has filled yet (place the full setup size, as before)."""
    filled = setup.get("filled_qty")
    if not filled:
        return None
    try:
        filled = float(filled)
    except (TypeError, ValueError):
        return None
    if filled <= 0:
        return None
    # Rounded: 0.02 - 0.015 is 0.005000000000000001, which would go to
    # the venue as written.
    remainder = round(float(setup["size"]) - filled, 9)
    if remainder <= 0:
        raise SetupError(
            "setup %s already filled %s of %s; refusing to place "
            "more (NEEDS AGENT)" % (setup.get("id"), filled,
                                    setup.get("size")))
    return remainder


def _line_involved(setup):
    """True when any trend line participates in this setup: entry
    line, line limit, or a line exit (Batch E item 14)."""
    if setup.get("line") is not None \
            or setup.get("line_limit") is not None:
        return True
    return (setup.get("exit") or {}).get("line") is not None


def pairing_check(ctx, setup, checker_out=None):
    """Pairing check (§4 entry flow step 2): chart_feed must match the
    class's bar source and anchor_check must match each anchor price to an
    exact OHLC value on its own bar, to the cent. Run via the checker's
    --anchor-check. Batch E item 14: pairing runs wherever a line is
    involved, entry OR exit, on every placement path (first
    placement, plain-limit re-place, line-limit move); a price/market
    entry with a line exit pairs its exit line. No line anywhere is
    the only no-op. Returns True if the pairing passes. Raises
    SetupError if the checker cannot evaluate it (fail closed: an
    unverifiable line never arms)."""
    if not _line_involved(setup):
        return True
    path = (getattr(ctx, "setup_paths", None) or {}).get(setup["id"])
    if not path:
        raise SetupError(
            "pairing check for %s has no setup path; refusing to arm "
            "an unverified line (NEEDS AGENT)" % setup["id"])
    out = checker_runner.run_checker(path, anchor_check=True,
                      checker_mock=getattr(ctx, "checker_mock", None))
    status = out.get("status")
    if status == "anchor_refused" and out.get("reason"):
        ctx.log("%s: pairing refused: %s" % (setup["id"], out["reason"]))
    if status == "anchor_ok":
        return True
    if status == "anchor_refused":
        return False
    raise SetupError("anchor check returned unrecognized status: %r" % (status,))


def _pairing_refused(ctx, setup, current=None):
    """Record a pairing refusal the same way on every placement path:
    ERROR item + main-chat note, setup stays watching, no retry
    attempt consumed."""
    report.collect_error(ctx, setup,
                  "Pairing refused (chart_feed/anchor mismatch); "
                  "not arming", current)
    ctx.main_notes.append("%s pairing refused; not arming" % setup["id"])


def record_fill(ctx, setup, venue, entry_id, guard_price,
                      read_in_dry_run=False, filled_qty=None):
    """Record the actual fill as entry_price (bug 1) and, for Bitunix, the
    positionId (bug 2a) and the position's actual leverage/margin mode
    (Nov 26, for the live-block header). Mutates the setup dict.
    Bitunix: read get_pending_positions for the symbol and match the position
    this order opened (side + qty); record its avgOpenPrice as entry_price,
    its positionId, and its leverage/marginMode under position_leverage /
    position_margin_mode (distinct from the setup's declared leverage /
    margin_mode and from the global default, so the header shows what the
    position actually is). IBKR: read the entry order status; if Filled, record
    its average_price. If the fill cannot be read, keep the guard price and
    set entry_price_unverified: true so a later run can correct it (the
    in-trade check does that correction). In dry-run, log the WOULD action
    and keep the guard price with the unverified marker (no real order
    exists to read), unless `read_in_dry_run` is set: a limit fill's
    order was placed at creation (a real order id), so the fill IS
    readable in dry-run, and detect_fill passes True to keep
    reading it (a trigger entry's dry-run order id is fake, so
    the market placement leaves it False). `filled_qty` is the total
    filled quantity when the position is a partial fill smaller than
    the setup size (Batch A item 5): the Bitunix position is matched
    by side + that quantity, and an IBKR average_price is accepted
    from a cancelled partially-filled order."""
    sid = setup["id"]
    setup["entry_price"] = guard_price
    if ctx.dry_run and not read_in_dry_run:
        if venue == "bitunix":
            ctx.would(sid, "read the fill (avgOpenPrice) and record it as "
                           "entry_price, and record the positionId")
        else:
            ctx.would(sid, "read the fill price (average_price) from the "
                           "entry order status and record it as entry_price")
        setup["entry_price_unverified"] = True
        return
    brk = broker_for_setup(ctx, setup)
    if venue == "bitunix":
        pos = brk.find_position_for_entry(setup, qty=filled_qty)
        if pos is None and filled_qty is None and entry_id:
            # No position of the full size: the order may have filled
            # short, so match what it did fill (ADR-0035).
            try:
                filled = total_filled_qty(setup, brk.order_detail(entry_id))
            except RuntimeError as e:
                filled = None
                ctx.log("%s: could not read the entry order: %s" % (sid, e))
            if filled and filled < float(setup["size"]) - 1e-9:
                pos = brk.find_position_for_entry(setup, qty=filled)
                if pos is not None:
                    setup["filled_qty"] = filled
                    ctx.log("%s: entry filled %s of %s"
                            % (sid, filled, setup["size"]))
        if pos is not None:
            avg = pos.get("avgOpenPrice")
            if avg is not None:
                setup["entry_price"] = float(avg)
            pid = pos.get("positionId")
            if pid is not None:
                setup["position_id"] = str(pid)
            # The position's actual leverage/margin mode (Nov 26):
            # recorded under position_* keys (distinct from the setup's
            # declared leverage/margin_mode and from the global default),
            # so the entry-run and unverified live blocks can show the
            # header with the real values. Persisted in the setup file
            # like position_id.
            if pos.get("leverage") is not None:
                setup["position_leverage"] = pos.get("leverage")
            if pos.get("marginMode") is not None:
                setup["position_margin_mode"] = pos.get("marginMode")
            setup.pop("entry_price_unverified", None)
        else:
            setup["entry_price_unverified"] = True
            ctx.log("%s: could not read the fill position after entry; "
                    "entry_price is the guard price (unverified)" % sid)
    else:
        try:
            st = brk.order_detail(entry_id)
        except RuntimeError as e:
            st = None
            ctx.log("%s: could not read the entry order status: %s" % (sid, e))
        if isinstance(st, dict) and (
                broker_mod.order_state(st, venue) == "filled"
                or filled_qty is not None):
            avg = st.get("average_price")
            if avg is not None:
                setup["entry_price"] = float(avg)
                setup.pop("entry_price_unverified", None)
            else:
                setup["entry_price_unverified"] = True
        else:
            setup["entry_price_unverified"] = True
            ctx.log("%s: entry order not yet Filled; entry_price is the "
                    "guard price (unverified)" % sid)


def find_own_position(ctx, setup, brk, positions):
    """The open position of an in-trade Bitunix setup that has no
    position_id, found through what its own entry order filled
    (ADR-0035). Records the attribution. None when the position has
    already closed: position_id is then set from its history row, for
    the caller to reconcile. Raises before any mutation otherwise."""
    sid, oid = setup["id"], setup.get("order_id")
    if not oid:
        raise SetupError("no position found for %s and no position_id "
                         "recorded (NEEDS AGENT)" % sid)
    detail = brk.order_detail(oid)
    filled = total_filled_qty(setup, detail)
    if not filled:
        raise SetupError(
            "no position found for %s and no position_id recorded: its "
            "entry order %s reads %r and %s (NEEDS AGENT)"
            % (sid, oid, detail.get("status"),
               "its fill is unreadable" if filled is None
               else "filled nothing"))
    matches = [p for p in positions
               if brk.position_matches(setup, p, qty=filled)]
    if len(matches) > 1:
        raise SetupError(
            "%s has no position_id and %d open positions match its fill "
            "of %s; not guessing (NEEDS AGENT)"
            % (sid, len(matches), filled))
    row = matches[0] if matches else None
    if row is None:
        # A cancelled remainder's mtime is the cancel, not the fill; a
        # market order fills as it is created.
        filled_at = order_fill_time(detail)
        if filled_at is None and store.entry_type(setup) in (
                "line", "price", "market"):
            filled_at = _parse_venue_time(detail.get("ctime"))
        if filled_at is not None:
            row = brk.closed_position_for_fill(setup, filled, filled_at)
    if row is None:
        raise SetupError(
            "entry order %s filled %s but no open or closed position "
            "can be matched to it; will retry next run (NEEDS AGENT if "
            "it persists)" % (oid, filled))
    setup["position_id"] = str(row["positionId"])
    if filled < float(setup["size"]) - 1e-9:
        setup["filled_qty"] = filled
    if not matches and row.get("entryPrice") is not None:
        setup["entry_price"] = float(row["entryPrice"])
        setup.pop("entry_price_unverified", None)
    ctx.log("%s: attributed %s position %s from entry order %s, filled "
            "%s of %s" % (sid, "open" if matches else "closed",
                          setup["position_id"], oid, filled, setup["size"]))
    return row if matches else None


def _parse_venue_time(value):
    """A venue timestamp as aware UTC, or None. Accepts epoch
    milliseconds/seconds as numbers or numeric strings (Bitunix
    sends ctime/mtime as millisecond strings, live-verified
    Dec 13, 2026) and ISO strings. Opportunistic only: no caller
    depends on the venue sending one."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value.strip())
    if isinstance(value, (int, float)):
        secs = value / 1000.0 if value > 1e11 else float(value)
        try:
            return dt.datetime.fromtimestamp(secs, dt.timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    try:
        return store.parse_iso(str(value))
    except (ValueError, TypeError):
        return None


def order_fill_time(detail):
    """The fill time from an order detail, else None.

    Live-verified Dec 13, 2026 (LTC test step 5): Bitunix order
    detail carries only `ctime` (placement) and `mtime` (last
    modification); there is no dedicated fill-time field. For a
    filled limit, `mtime` was the fill moment (within 260ms of
    the position's ctime). `ctime` is placement, never fill, so
    it is not a candidate: seeding from it would walk pre-entry
    bars. A cancelled/rejected order's `mtime` is the cancel
    time, not the fill, so it is refused here and seeding falls
    back to the last-unfilled-check bound. A candidate earlier
    than the order's own creation is inconsistent and refused."""
    if not isinstance(detail, dict):
        return None
    if "gone" in (broker_mod.order_state(detail, "bitunix"),
                  broker_mod.order_state(detail, "ibkr")):
        return None
    created = None
    for key in ("ctime", "createTime"):
        created = _parse_venue_time(detail.get(key))
        if created is not None:
            break
    for key in ("mtime", "updateTime", "filled_at"):
        parsed = _parse_venue_time(detail.get(key))
        if parsed is None:
            continue
        if created is not None and parsed < created:
            return None
        return parsed
    return None


def _trigger_owns_exit_watermark(setup):
    """True when the stored exit watermark was written by the trigger
    side: a close-trigger/market entry sharing the exit's timeframe
    key. Limit entries never advance a trigger watermark."""
    return (store.entry_type(setup) in ("line", "price", "market")
            and store.exit_timeframe(setup)
            == (setup.get("timeframe") or "1h").lower())


def seed_exit_watermark_for_fill(ctx, setup, checker_out=None,
                                 fill_time=None, sent_at=None):
    """Seed the exit watermark for a fill (Batch E item 16).

    The seed sits on the newest exit bar that had closed by the
    fill bound, so the exit walk covers every bar closing after
    the fill and no pre-entry bar. The bound is the venue fill
    time when reported (`mtime`, live-verified Dec 13, 2026;
    see order_fill_time), else `order_checked_at` (the last run
    the order was seen unfilled, so the fill is after it) or
    `sent_at` (when an adopted order was submitted), whichever is
    later, else the detection-time checker output. A reported fill time is
    adopted only when consistent: not after detection (`ctx.now`)
    and not before the last unfilled check. An inconsistent one
    is discarded loudly in the log and the bound falls back, so
    a venue timestamp change can never seed the watermark past
    the fill (skipping exit bars) or before it (walking
    pre-entry bars). A checker-error fill therefore still seeds
    from the bound instead of seeding nothing. An existing seed
    (a partial fill seeded earlier) is kept: moving it forward
    at full-fill detection would skip exit bars crossed while
    the partial rested, and it never moves backward. One stored
    value is not a seed (ADR-0033): on a trigger entry whose exit
    shares the trigger timeframe it is the last bar the TRIGGER
    evaluated, before the fill, so the fill bound still moves it
    forward. Returns the stamp or None."""
    existing = store.exit_watermark(setup)
    if existing and not _trigger_owns_exit_watermark(setup):
        return existing
    checked = _parse_venue_time(setup.get("order_checked_at"))
    bound = fill_time
    now = getattr(ctx, "now", None)
    if bound is not None and now is not None \
            and bound > now:
        ctx.log("%s: venue fill time %s is after detection; "
                "discarding it and seeding from the last "
                "unfilled check" % (setup.get("id"), bound))
        bound = None
    if bound is not None and checked is not None \
            and bound < checked:
        ctx.log("%s: venue fill time %s is before the last "
                "unfilled check %s; discarding it and seeding "
                "from that check"
                % (setup.get("id"), bound, checked))
        bound = None
    if bound is None:
        bound = max((t for t in (checked, sent_at) if t is not None),
                    default=None)
    if bound is not None:
        try:
            inst = instrument.instrument_for(setup)
            newest = inst.newest_closed_bar_open(
                bound, store.exit_timeframe(setup))
        except Exception:
            newest = None
        if newest is not None:
            stamp = newest.astimezone(dt.timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%SZ")
            return store.set_exit_watermark_stamp(setup, stamp)
    if existing:
        return existing
    if isinstance(checker_out, dict) and checker_out:
        return store.set_exit_watermark(setup, checker_out)
    return None


def adopt_filled_position(ctx, setup, checker_out=None, label="limit",
                          filled_qty=None, fill_time=None):
    """Transition to in_trade for a position/order already filled
    (Batch E item 16): idempotency hits and move-filled backstops
    record the fill, position, and exit watermark exactly like
    detect_fill, instead of entering in_trade bare (a pre-entry
    bar could then fire the exit, or ambiguous adoption errored
    before exit evaluation). Counts the cap slot exactly once."""
    venue = setup["venue"]
    sid = setup["id"]
    guard_price = (setup.get("limit_price")
                   or setup.get("line_limit_price"))
    if guard_price is None and isinstance(checker_out, dict):
        guard_price = checker_out.get("close") \
            or checker_out.get("now_price")
    if filled_qty is not None:
        setup["filled_qty"] = filled_qty
    record_fill(ctx, setup, venue, setup.get("order_id"), guard_price,
                read_in_dry_run=True, filled_qty=filled_qty)
    seeded = seed_exit_watermark_for_fill(
        ctx, setup, checker_out, fill_time=fill_time)
    if seeded is None and (setup.get("exit") or {}):
        ctx.error(sid, "exit watermark unseeded",
                  "filled position adopted with no exit watermark "
                  "seed; exit walk is unbounded (NEEDS AGENT)")
    count_in_trade_transition(ctx, setup)
    ctx.main_notes.append("%s %s filled @ %s"
                          % (sid, label, setup.get("entry_price")))
    return "in_trade"


def detect_fill(ctx, setup, oid, checker_out, label, filled_qty=None,
                fill_time=None, sent_at=None):
    """Shared fill detection for limit and line-limit entries (Dec 9
    refactor, item 2). The caller has already confirmed the order
    status is FILLED (Bitunix) / filled (IBKR). Records the actual
    fill via record_fill, so a limit fill writes the same fields
    as a trigger entry: the position matched by side + qty (never
    positions[0]), its positionId, and its actual leverage/margin
    mode, so the LIVE header is the same however the trade was
    entered. A fill that cannot be read keeps the guard price
    (close, else now_price) with the entry_price_unverified marker
    instead of raising, matching record_fill. Then seeds the
    exit watermark, counts the cap slot, and returns "in_trade".
    `label` is the fill phrase for the main-chat note, e.g. "limit"
    or "line-limit". Does NOT set setup["status"] directly (the IBKR
    limit fill used to); the caller returns "in_trade" and the run
    loop persists it. Passes read_in_dry_run=True: a limit fill's
    order was placed at creation (a real order id), so the fill is
    readable in dry-run and the dry-run LIVE block keeps showing the
    actual fill price. `filled_qty` is the accumulated total when
    the fill is partial (Batch A item 5): recorded on the setup and
    used to attribute the position."""
    venue = setup["venue"]
    sid = setup["id"]
    guard_price = checker_out.get("close") or checker_out.get("now_price")
    if filled_qty is not None:
        setup["filled_qty"] = filled_qty
    record_fill(ctx, setup, venue, oid, guard_price,
                      read_in_dry_run=True, filled_qty=filled_qty)
    fill = setup.get("entry_price")
    # Batch E item 16: seed from the fill bound, not detection
    # time, so exit bars crossed while the fill was undetected
    # are walked; a checker-error fallback still seeds.
    seeded = seed_exit_watermark_for_fill(
        ctx, setup, checker_out, fill_time=fill_time, sent_at=sent_at)
    if seeded is None and (setup.get("exit") or {}):
        ctx.error(sid, "exit watermark unseeded",
                  "fill recorded with no exit watermark seed; exit "
                  "walk is unbounded (NEEDS AGENT)")
    count_in_trade_transition(ctx, setup)
    # No event line: the fill renders as a LIVE block on this run
    # (added by the main loop from the status change). The main-chat
    # one-liner is kept.
    ctx.main_notes.append("%s %s filled @ %s" % (sid, label, fill))
    return "in_trade"


def _fresh_current_price(ctx, setup, checker_out):
    """Re-read the current price immediately before placing (Batch
    E item 13): the checker output the guards were handed may be
    the health probe's cached run from minutes earlier. A fresh
    checker run (never the cache) is the price source; its
    now_price (with now_price_asof) wins, and a fresh output with
    no usable now_price refuses at the guard rather than falling
    back to the cache. Only a cached output is stale: an output
    that did not come from this run's checker cache (creation
    placement just ran the checker; unit fakes hand canned
    output) is already fresh. A fresh-run failure raises:
    never place on a stale price."""
    cache = getattr(ctx, "checker_cache", None) or {}
    if not any(cached is checker_out for cached in cache.values()):
        return checker_out
    path = (getattr(ctx, "setup_paths", None) or {}).get(setup["id"])
    if not path:
        return checker_out
    fresh = checker_runner.run_checker(
        path, checker_mock=getattr(ctx, "checker_mock", None))
    # The fresh output wins unconditionally (ADR-0031): if its
    # now_price is missing/stale the guard refuses loudly on it.
    # Falling back to the cached output (or its evaluated close)
    # would place on exactly the stale price this re-read exists
    # to avoid.
    return fresh


def run_entry_guards(ctx, setup, checker_out, check_market_close=False,
                     limit_price=None):
    """Shared entry guards (§4 entry flow steps 1, 2, 4, 5, 6), used by
    the market placement and both limit placement paths (Dec 9 refactor, item 1).
    Returns (early_status, current): the status to return early when a
    guard stops the entry ("in_trade" on idempotency, "watching" on a
    pairing refusal, cap, or market-close trigger, "closed_past_target"
    on the placement guard), or (None, current) when all guards pass
    and the caller should place the order. `current` is the
    placement-guard price (now_price, else close); it is None until
    the placement guard has run, and the caller passes it to
    record_placement_failure for the SKIP/ERROR items. The
    market-close guard runs only when `check_market_close` is set
    (the market placement; limit placements have no trigger event to be at market
    close). The account-state check (Bitunix only) runs last,
    immediately before placement, so a new position takes the setup's
    declared leverage/margin mode or the 5x Cross default. A guard
    failure here is the same in every flow; any intentional difference
    between flows is a parameter (check_market_close, the retry status
    passed to record_placement_failure), never a quiet divergence."""
    venue = setup["venue"]
    sid = setup["id"]
    # 0. Close-trigger timeframe capability (the instrument's
    # SUPPORTED_TIMEFRAMES, ADR-0005), enforced here as defense
    # in depth behind load validation (Batch G item 22): however
    # the file got here, it never trades. Exit timeframes are
    # not restricted. An unknown/mismatched venue+class or an
    # unbuilt class refuses here too, before any placement.
    if setup.get("line") is not None \
            or setup.get("trigger_price") is not None:
        try:
            supported = instrument.trigger_timeframes_for(setup)
            _class_name, inst_cls = instrument.instrument_class_for(
                setup)
        except instrument.InstrumentError as e:
            raise SetupError("%s (NEEDS AGENT)" % e)
        if inst_cls is None:
            raise SetupError(
                "instrument_class %r is not built; refusing to "
                "place (NEEDS AGENT)" % _class_name)
        if str(setup.get("timeframe") or "").lower() \
                not in supported:
            raise SetupError(
                "above-1h close trigger (%s) on %s refused: "
                "Bitunix-only (ADR-0005), supported trigger "
                "timeframes %s, use 30m or 1h (NEEDS AGENT)"
                % (setup.get("timeframe"), venue,
                   "/".join(sorted(supported))))
    # 1. Idempotency first.
    if check_idempotency(ctx, setup):
        ctx.log("%s: order/position already exists (idempotency); treating "
                "entry as placed" % sid)
        return "in_trade", None
    # 2. Pairing check (no-op only when no line is involved at
    # all; a line exit pairs even on a price/market entry).
    if not pairing_check(ctx, setup, checker_out):
        # ERROR, not an event line: the setup cannot arm (chart_feed/
        # anchor mismatch). It stays watching, but the WAIT append is
        # skipped for a setup with an ERROR item this run, so the ERROR
        # item is its only report presence.
        _pairing_refused(ctx, setup, checker_out.get("now_price"))
        return "watching", None
    # 3. Market-close trigger (IBKR only; settlement exception gated).
    #    Trigger entries only (the market placement); a limit placement has no
    #    trigger event to be at market close.
    if check_market_close and checker_out.get("market_close_trigger"):
        if checker_out.get("evaluated_on_settlement") and SETTLEMENT_EXCEPTION_ACTIVE:
            pass  # settlement exception: the market is still open, proceed
        else:
            # ERROR, not an event line: the setup triggered but the
            # market is closed, so it needs a manual entry. It stays
            # watching, but the WAIT append is skipped for a setup with
            # an ERROR item this run, so the ERROR item is its only
            # report presence.
            report.collect_error(ctx, setup,
                          "Triggered at market close; manual entry required",
                          checker_out.get("now_price"))
            ctx.main_notes.append("%s triggered at market close; manual entry"
                                  % sid)
            store.advance_watermark(setup, checker_out)
            return "watching", None
    # 4. Placement guard (Batch E item 13). A limit placement
    # measures the LIMIT price, exactly like the replacements: a
    # fill happens at that price, so a limit beyond the target
    # refuses even when current is below it, and a pullback limit
    # below the target places even when current is already past
    # it. A market placement measures the current price, re-read
    # fresh immediately before placing (never the health probe's
    # cached checker output).
    if limit_price is not None:
        passes = not price_past_target(setup, limit_price)
        current = limit_price
    else:
        passes, current = placement_guard_passes(
            setup, _fresh_current_price(ctx, setup, checker_out))
    if not passes:
        refuse_archive_with_partial(setup, "past-target")
        # SKIP, not an event line: the past-target skip renders in the
        # SKIP section (Trigger/Target/Current/Reason), and the raw
        # "<id> past target at placement guard ..." line no longer
        # appears in the report. The main-chat one-liner is kept.
        report.collect_skip(ctx, setup, "TP exceeded", current)
        ctx.main_notes.append("%s past target; closed" % sid)
        ctx.log("%s past target at placement guard (now %s, target %s)"
                % (sid, current, setup.get("target")))
        return "closed_past_target", current
    # 4b. Same-direction lockout (Item 6, widened): another live
    #    setup already claims this (venue, symbol, direction) slot,
    #    regardless of size. Adds are not supported yet. The setup
    #    stays watching, so it can place once the claimant resolves
    #    (closes, expires, or fails), like a cap skip.
    dup = find_duplicate_setup(ctx, setup)
    if dup is not None:
        _refuse_same_direction(ctx, setup, dup, current)
        return "watching", current
    # 5. Position cap (10 per venue, count-based; resting orders
    #    hold slots too, Batch C item 9). A setup that already
    #    holds its slot (resting order counted in the baseline, now
    #    re-placing) does not count against itself.
    held = ctx.in_trade_count[venue]
    if _cap_key(setup) in _cap_counted_ids(ctx):
        held -= 1
    if held >= MAX_POSITIONS_PER_VENUE:
        # SKIP, not an event line: the cap skip renders in the SKIP
        # section each run it is skipped, until a slot frees. The
        # main-chat one-liner is kept.
        report.collect_skip(ctx, setup,
                     "At cap (%d/%d)" % (held,
                                         MAX_POSITIONS_PER_VENUE),
                     current)
        ctx.main_notes.append("%s entry skipped: %s at cap" % (sid, venue))
        ctx.log("%s entry skipped: %s at cap (%d/%d)"
                % (sid, venue, held,
                   MAX_POSITIONS_PER_VENUE))
        return "watching", current
    # 6. Account state, through the Broker (Bitunix: leverage/margin
    #    mode, set-if-differ, 5x Cross default; IBKR: the paper-account
    #    readiness check, i.e. the account id, already resolved by the
    #    idempotency check, so no extra gateway call).
    broker_for_setup(ctx, setup).ensure_account(ctx, setup)
    return None, current


def record_placement_failure(ctx, setup, err, label, retry_status,
                             current=None, resting_order=False):
    """Shared placement-failure accounting (§4 Retry), used by the market placement
    and both limit placement paths (Dec 9 refactor, item 1). Increments
    entry_attempts, records last_entry_error and last_entry_attempt
    (the last was previously only set by the market placement; now uniform), and
    reports the failure: SKIP "Entry failed: ..." after the 3rd
    failure (returns "trigger_failed"), else an ERROR item (returns
    `retry_status`: "trigger_retry" for a trigger entry, "watching"
    for a limit placement, where no order was placed so the setup is
    not in WAIT). `label` is the failure phrase used in the main-chat
    note and the ERROR text, e.g. "entry", "limit placement",
    "line-limit placement" (capitalized for the ERROR text).
    `current` is the placement-guard price; the market placement passes it, the
    limit flows pass None (their SKIP/ERROR items carry no Current,
    as before). Returns the status the caller should return.

    Batch A item 5: exhaustion never archives a setup that still has
    live exposure. When `resting_order` is set (a cancel failed, so
    the old GTC order is still live) or a partial position exists
    (filled_qty > 0), the third failure flags NEEDS AGENT and keeps
    the setup in `retry_status` instead of returning the terminal
    "trigger_failed" that would archive it with an order resting or
    a position open and unmanaged. Attempts keep counting and the
    flag repeats each run until a human resolves it."""
    sid = setup["id"]
    attempts = setup.get("entry_attempts", 0) + 1
    setup["entry_attempts"] = attempts
    setup["last_entry_error"] = str(err)[:300]
    setup["last_entry_attempt"] = attempts
    try:
        partial = float(setup.get("filled_qty") or 0) > 0
    except (TypeError, ValueError):
        partial = False
    orphan_risk = resting_order or partial
    exhausted = attempts >= MAX_ENTRY_ATTEMPTS
    if exhausted and orphan_risk:
        next_step = ("NEEDS AGENT: %s; not archiving"
                     % ("a partial position exists"
                        if partial else
                        "an order is still live on the exchange"))
    elif exhausted:
        next_step = "giving up; re-arm to retry"
    else:
        next_step = "retrying next run"
    ctx.log("%s: %s submission failed (attempt %d of %d): %s; %s"
            % (sid, label, attempts, MAX_ENTRY_ATTEMPTS,
               str(err)[:300], next_step))
    ctx.main_notes.append("%s %s failed (attempt %d of %d)"
                          % (sid, label, attempts, MAX_ENTRY_ATTEMPTS))
    if exhausted and not orphan_risk:
        # Terminal: SKIP only (Reason: the failure, short form). No
        # event line and no ERROR item: SKIP already carries it.
        report.collect_skip(ctx, setup,
                     "Entry failed: %s" % str(err)[:100], current)
        return "trigger_failed"
    # Retryable (or exhausted with live exposure): ERROR. The ERROR
    # item is the setup's only report presence for this run (a
    # trigger_retry setup is in no state line; a limit placement has
    # no order yet, so it is not in WAIT).
    message = ("%s failed (attempt %d of %d): %s, %s"
               % (label.capitalize(), attempts, MAX_ENTRY_ATTEMPTS,
                  str(err)[:100], next_step))
    report.collect_error(ctx, setup, message, current)
    if exhausted and orphan_risk:
        ctx.error(sid, "%s failure" % label, message)
    return retry_status


def split_entry_result(result):
    """Normalize a Broker placement result to (entry_order_id,
    tp_order_id, stop_order_id). A Bitunix placement returns the order
    id (the TP/SL rides on the order, so both leg ids are None); an
    IBKR bracket returns the 3-tuple because the TP and stop are
    separate bracket children (audit item 7). A 2-tuple is tolerated
    (stop None) so older fakes keep working."""
    if isinstance(result, tuple):
        entry_id = result[0] if len(result) > 0 else None
        tp_id = result[1] if len(result) > 1 else None
        stop_id = result[2] if len(result) > 2 else None
        return entry_id, tp_id, stop_id
    return result, None, None



# --- Placing one order -----------------------------------------------------

class PlacementResult:
    """What one placement did.

    placed:      True when the order went in (in dry-run: the Broker
                 recorded what it would have placed).
    status:      the status the caller returns for the setup: "in_trade"
                 (market entry placed, or idempotency found this setup's
                 order/position), "watching" (limit placed, or a guard
                 kept it watching), "closed_past_target" (placement
                 guard), "trigger_retry" / "watching" (retryable
                 failure), "trigger_failed" (third failure).
    order_id:    the entry order id when placed.
    tp_order_id: the IBKR bracket TP id (market and plain limit only).
    price:       the limit price placed at (None for a market order).
    current:     the placement-guard price (None until that guard ran).
    stop_order_id: the IBKR bracket stop id (market and plain limit
                 only; audit item 7).
    adopted:     True when nothing was placed now: an earlier order's
                 fill was found and recorded, exit watermark included
                 (ADR-0033), so the caller must not re-seed it.
    """

    def __init__(self, placed, status, order_id=None, tp_order_id=None,
                 price=None, current=None, stop_order_id=None,
                 adopted=False):
        self.adopted = adopted
        self.placed = placed
        self.status = status
        self.order_id = order_id
        self.tp_order_id = tp_order_id
        self.price = price
        self.current = current
        self.stop_order_id = stop_order_id

    def as_dict(self):
        return {"placed": self.placed, "status": self.status,
                "order_id": self.order_id, "tp_order_id": self.tp_order_id,
                "stop_order_id": self.stop_order_id,
                "price": self.price, "current": self.current}

    def __repr__(self):
        return "PlacementResult(%r)" % (self.as_dict(),)


def _record_bracket_legs(ctx, setup, tp_id, stop_id):
    """Record IBKR bracket leg ids from a placement, adopting or
    flagging a declared leg the placement did not return (Batch G
    item 22). Stale ids from a replaced order are cleared first:
    a leg id must belong to the current entry order. A leg still
    missing after adoption flags NEEDS AGENT and is recorded in
    bracket_legs_missing; the entry itself is recorded, so no
    retry can place a second bracket under it."""
    if setup.get("venue") != "ibkr":
        if tp_id:
            setup["tp_order_id"] = tp_id
        if stop_id:
            setup["stop_order_id"] = stop_id
        return
    setup.pop("tp_order_id", None)
    setup.pop("stop_order_id", None)
    if tp_id:
        setup["tp_order_id"] = tp_id
    if stop_id:
        setup["stop_order_id"] = stop_id
    missing = []
    if setup.get("target") is not None and not tp_id:
        missing.append("tp")
    if store.stop_of(setup) is not None and not stop_id:
        missing.append("stop")
    if not missing or ctx.dry_run:
        if not missing:
            setup.pop("bracket_legs_missing", None)
        return
    brk = broker_for_setup(ctx, setup)
    adopt = getattr(brk, "adopt_bracket_legs", None)
    if adopt is not None:
        try:
            adopt(ctx, setup)
        except Exception:
            pass
    missing = []
    if setup.get("target") is not None \
            and not setup.get("tp_order_id"):
        missing.append("tp")
    if store.stop_of(setup) is not None \
            and not setup.get("stop_order_id"):
        missing.append("stop")
    if missing:
        setup["bracket_legs_missing"] = missing
        ctx.error(setup["id"], "bracket leg missing",
                  "declared bracket leg(s) %s placed with entry "
                  "order %s but no leg id could be adopted; leg "
                  "may rest orphaned (NEEDS AGENT)"
                  % (", ".join(missing), setup.get("order_id")))
    else:
        setup.pop("bracket_legs_missing", None)


def _count_fill_under_cancel(ctx, setup, oid, known):
    """Total filled now that `oid` is verified cancelled, where
    `known` is the total read before the cancel (None: unreadable).
    A fill in between is a live position: it is recorded and must
    match the venue position before a remainder is sized from it.
    Raises NEEDS AGENT when that cannot be established."""
    detail = broker_for_setup(ctx, setup).order_detail(oid)
    total = total_filled_qty(setup, detail)
    if total is None:
        if setup["venue"] != "bitunix":
            return known  # IBKR's filled field is unproven live
        raise SetupError(
            "cannot read the filled quantity of cancelled order %s; not "
            "placing its replacement (NEEDS AGENT)" % oid)
    if total > (known or 0) + 1e-9:
        ctx.log("%s: order %s filled %s more under the cancel"
                % (setup["id"], oid, round(total - (known or 0), 9)))
        setup["filled_qty"] = total
        if held_partial_qty(setup) is not None:
            require_partial_position(ctx, setup)
            _record_partial_position(ctx, setup, detail)
    return total


# submit_order's status when the venue has the order and the caller
# still has to record what it owns (stored price, fill, cap slot).
SUBMITTED = "submitted"


def submit_order(ctx, setup, kind, price=None, label="entry",
                 retry_status="watching", fail_current=None,
                 clear_on_failure=()):
    """Send one entry order and settle the venue's reply (ADR-0034).
    The only code that sends an entry order: place, move_limit and
    replace_limit each run their own guards, then call this.

    `price` None sends a MARKET order for the setup size; a price
    sends a LIMIT for what is not filled yet, and the recorded fill
    becomes the base the new order's fills add to. The caller must
    have reconciled any leftover intent and verified that nothing
    else rests: the venue does not deduplicate (ADR-0016).

      intent saved -> venue call
        accepted         -> order_id recorded, intent cleared
        duplicate        -> the existing order is adopted; not
                            findable: NEEDS AGENT, intent kept
        clear rejection  -> intent cleared, attempt counted
        anything unclear -> intent kept, attempt counted, never
                            archived

    `label`, `retry_status` and `fail_current` word a failure
    (record_placement_failure); `clear_on_failure` names fields that
    described an order no longer resting. Returns a PlacementResult:
    status SUBMITTED for the caller to finish, or a final one."""
    qty = None
    if price is not None:
        qty = remaining_qty(setup)
        if qty is not None:
            setup["filled_qty_base"] = float(setup["filled_qty"])
    # None in dry-run and on IBKR, which get no intent.
    intent = begin_placement_intent(ctx, setup, kind, price=price, qty=qty)
    client_id = intent["client_id"] if intent else None
    brk = broker_for_setup(ctx, setup)
    try:
        if price is None:
            sent = brk.place_market(ctx, setup, client_id=client_id)
        else:
            sent = brk.place_limit(ctx, setup, price=price, qty=qty,
                                   client_id=client_id)
        entry_id, tp_id, stop_id = split_entry_result(sent)
    except broker_mod.DuplicateClientOrderError:
        adopted = reconcile_placement_intent(ctx, setup)
        if adopted is None:
            raise SetupError(
                "duplicate clientId %s but no order found by "
                "clientId; not placing (NEEDS AGENT)" % client_id)
        if getattr(adopted, "filled", False):
            setup["entry_attempts"] = 0
            count_cap_transition(ctx, setup)
            return PlacementResult(
                True, "in_trade",
                None if getattr(adopted, "position", False)
                else adopted, adopted=True)
        entry_id, tp_id, stop_id = adopted, None, None
    except (RuntimeError, SetupError) as e:
        for field in clear_on_failure:
            setup.pop(field, None)
        if intent is not None and _placement_failure_definitive(e):
            _clear_placement_intent(setup)
            intent = None
        return PlacementResult(False, record_placement_failure(
            ctx, setup, e, label, retry_status, fail_current,
            resting_order=intent is not None))
    _clear_placement_intent(setup)
    setup["order_id"] = entry_id
    return PlacementResult(True, SUBMITTED, entry_id, tp_id, price=price,
                           stop_order_id=stop_id)


def place(ctx, setup, checker_out, price=None):
    """Place one entry order for the setup, guarded (§4 entry flow).

    `price` None places a MARKET order (a close trigger fired: line or
    price entry); a price places a LIMIT at that price (a plain limit's
    `limit_price`, or a line limit's checker `line_limit_price`). The
    caller (Entry, or bin/place.py at creation) chooses the price; this
    function never picks one.

    1. The entry guards (run_entry_guards) run first, every time. Any
       guard stop returns a result with placed=False and the status
       the guard decided; nothing is placed.
    2. The Broker comes from ctx (ctx.broker_for).
    3. submit_order. A limit entry reaching the market path raises
       SetupError loudly (the Dec 9 item-8 guard): a snipe never
       becomes a market order.
    4. On success: records order_id (and the IBKR bracket tp_order_id
       for market and plain-limit entries; line_limit_price for a line
       limit), records the fill for a market entry (record_fill), and
       resets entry_attempts.
    5. On a Broker failure: submit_order counts the attempt (the third
       failure is trigger_failed).

    A market entry's post-fill steps (watermarks, cap count, main-chat
    note) stay with the caller (TriggerEntry); a limit placement's
    main-chat note is added here. Returns a PlacementResult."""
    sid = setup["id"]
    venue = setup["venue"]
    market = price is None
    if not market:
        # Audit item 8: never place a 0.0/negative limit (a sub-cent
        # line value can round to 0.0). Refuse before any guard or
        # account-state side effect; SetupError flags NEEDS AGENT.
        store.require_positive_limit_price(price)
    # Batch D: a leftover placement intent (lost response or crash
    # after a previous placement) reconciles by clientId before
    # any guard or new placement. Found: the order already exists,
    # adopt it and place nothing. Not found: proceed, reusing the
    # same clientId below. Query failure raises NEEDS AGENT.
    intent = placement_intent(setup)
    if intent is not None and not ctx.dry_run:
        intent_kind, intent_price = intent.get("kind"), intent.get("price")
        adopted = reconcile_placement_intent(ctx, setup)
        if adopted is not None:
            _record_placed_claim(ctx, setup)
            setup["entry_attempts"] = 0
            if getattr(adopted, "filled", False) \
                    or intent_kind == "market":
                # Already filled (reconcile recorded the fill) or
                # a market order, which fills on placement: the
                # setup is in trade, never resting.
                # A partly filled market order recorded its fill
                # and seed too; only one with nothing filled yet
                # is seeded by the caller, like a fresh entry.
                fill_recorded = (getattr(adopted, "filled", False)
                                 or store.partial_held(setup))
                if not getattr(adopted, "filled", False):
                    guard_price = checker_out.get("close") \
                        or checker_out.get("now_price")
                    record_fill(ctx, setup, venue, adopted,
                                guard_price)
                count_cap_transition(ctx, setup)
                return PlacementResult(
                    True, "in_trade",
                    None if getattr(adopted, "position", False)
                    else adopted, adopted=fill_recorded)
            if store.entry_type(setup) == "line_limit" \
                    and intent_price is not None:
                setup["line_limit_price"] = intent_price
            count_cap_transition(ctx, setup)
            ctx.main_notes.append(
                "%s order %s adopted by clientId (placement intent "
                "reconciled)" % (sid, adopted))
            return PlacementResult(True, "watching", adopted,
                                   price=intent_price)
    guard_status, current = run_entry_guards(
        ctx, setup, checker_out, check_market_close=market,
        limit_price=None if market else price)
    if guard_status is not None:
        if guard_status == "in_trade":
            # Idempotency found this setup's existing order/position.
            # Batch E item 16: record the fill, position, and exit
            # watermark like a detected fill (and count the cap
            # slot, audit item 10) instead of entering in_trade bare.
            label = ("line-limit" if store.entry_type(setup)
                     == "line_limit" else "limit")
            adopt_filled_position(ctx, setup, checker_out, label)
        return PlacementResult(False, guard_status, current=current)
    etype = store.entry_type(setup)
    if market:
        # A limit entry must never reach the market path: stop loudly.
        # (The message keeps its pre-split wording, "do_entry", so the
        # NEEDS AGENT text in the run log and handoff is unchanged.)
        if etype not in ("line", "price", "market"):
            raise SetupError("do_entry saw entry type %r; limit entries "
                             "route to the limit flows" % etype)
        label, retry_status, fail_current = "entry", "trigger_retry", current
    elif etype == "line_limit":
        label, retry_status, fail_current = ("line-limit placement",
                                             "watching", None)
    else:
        label, retry_status, fail_current = ("limit placement", "watching",
                                             None)
    sent = submit_order(ctx, setup, "market" if market else etype,
                        price=price, label=label,
                        retry_status=retry_status,
                        fail_current=fail_current)
    if sent.status != SUBMITTED:
        if not sent.placed:
            sent.current = current
        return sent
    entry_id, tp_id, stop_id = (sent.order_id, sent.tp_order_id,
                                sent.stop_order_id)
    ctx.log("%s: entry order submitted and recorded, venue order "
            "id %s (%s)" % (sid, entry_id, label))
    # This run's placement claims the (venue, symbol, direction)
    # slot (Item 6): a same-direction setup processed later in this
    # run sees it even before this setup's file is saved.
    _record_placed_claim(ctx, setup)
    if etype == "line_limit":
        # The line limit's TP/SL ride on the order; its stored price
        # is the line value it was placed at (compared on the next bar).
        tp_id = None
        stop_id = None
        setup["line_limit_price"] = price
    else:
        _record_bracket_legs(ctx, setup, tp_id, stop_id)
        tp_id = setup.get("tp_order_id")
        stop_id = setup.get("stop_order_id")
    if market:
        guard_price = checker_out.get("close") or checker_out.get("now_price")
        record_fill(ctx, setup, venue, entry_id, guard_price)
        setup["entry_attempts"] = 0
        return PlacementResult(True, "in_trade", entry_id, tp_id,
                               current=current, stop_order_id=stop_id)
    setup["entry_attempts"] = 0
    # The resting order holds a cap slot from placement (Batch C
    # item 9): it fills into a position with no further guard.
    count_cap_transition(ctx, setup)
    if etype == "line_limit":
        ctx.main_notes.append("%s line-limit order placed @ %s" % (sid, price))
    else:
        ctx.main_notes.append("%s limit order placed @ %s" % (sid, price))
    return PlacementResult(True, "watching", entry_id, tp_id, price=price,
                           current=current, stop_order_id=stop_id)


def _close_past_target(ctx, setup, price):
    """Close the setup past-target (SKIP "TP exceeded"), measured on
    `price` (a limit price, not the current price). The caller cancels
    any resting order first, so nothing is left resting on a closed
    setup. Returns "closed_past_target"."""
    sid = setup["id"]
    report.collect_skip(ctx, setup, "TP exceeded", price)
    ctx.main_notes.append("%s past target; closed" % sid)
    ctx.log("%s past target at replacement guard (price %s, target %s)"
            % (sid, price, setup.get("target")))
    return "closed_past_target"


def move_limit(ctx, setup, price, label="line-limit",
               stored_price_field="line_limit_price", checker_out=None):
    """Move a resting limit order to `price` (W4, a new bar moved
    the line): the line-limit REPLACEMENT (Dec 10, polymorphic
    replacement). Its guard set is its own, not run_entry_guards':
    the TP guard measures the NEW limit price (a fill happens at the
    line value, not the current price); the old order existing is
    expected, so idempotency as written does not apply (its state is
    verified instead: a filled order means in_trade, a gone order
    means place from scratch); there is no cap check (a move opens
    no new position). Account state runs before touching the live
    order, as before. Cancel the old order (the Broker verifies the
    cancel and raises if it does not take), place the new one,
    record it. If the re-place fails after a successful cancel, the
    order id and stored price are cleared so the next run places
    from scratch, and the failure counts like any placement failure
    (record_placement_failure). A cancel failure keeps the old order
    recorded (it is still live) and counts the same way. The caller
    (LineLimitEntry.adjust) has already decided the price differs.
    Returns a PlacementResult (status "watching" on success,
    "in_trade" when the old order already filled,
    "closed_past_target" when the new price is past the target). A
    partially filled order moves at the UNFILLED REMAINDER only, so
    total exposure never exceeds the setup size (Item 3); the filled
    quantity accumulates across replaced orders (filled_qty_base +
    the current order's tradeQty, Batch A item 4), so repeated
    partial fills never re-place quantity already held. When the
    filled quantity cannot be determined, the move is refused
    (NEEDS AGENT), and when the new price is past the target with a
    partial position, the setup is not closed past-target (the
    partial would be orphaned) but flagged instead. A cancel
    failure that exhausts retries never archives the setup while
    the old order still rests (Batch A item 5).

    Generalized Dec 11 for the edit CLI's pending_op repair: a plain
    limit whose limit_price was edited (label="limit",
    stored_price_field=None) and a resting entry re-placed so its
    attached TP/SL matches an edited target/stop move through this
    same guarded replacement. Defaults preserve the line-limit
    behavior and wording exactly."""
    sid = setup["id"]
    # Audit item 8: refuse a non-positive new price before touching
    # anything; the resting order stays exactly as it is.
    store.require_positive_limit_price(price)
    # Bracket-leg guard (Dec 16 audit): moving a resting bracket
    # entry cancels only the entry and orphans its TP/stop legs;
    # a known partial would then re-place at remainder qty, which
    # the bracket broker refuses after the cancel. Refuse before
    # touching anything. The partial discovered from the order
    # detail below is guarded again before the cancel.
    if setup.get("order_id"):
        try:
            known_partial = bool(
                filled_qty_base(setup) > 0
                or float(setup.get("filled_qty") or 0) > 0)
        except (TypeError, ValueError):
            known_partial = True  # unreadable fill: fail closed
        require_bracket_safe_cancel(
            setup, "move the resting limit", partial=known_partial)
    # Batch D: a leftover replacement intent (crash or lost
    # response after the replacement was placed) reconciles before
    # anything concludes the old order is gone: a live replacement
    # is adopted, never orphaned under the old cancelled id. An
    # entry-kind intent adopted here is the resting order itself;
    # the move then proceeds against it. Not found: proceed,
    # reusing the same clientId for the re-place below.
    intent = placement_intent(setup)
    if intent is not None and not ctx.dry_run:
        intent_kind, intent_price = intent.get("kind"), intent.get("price")
        adopted = reconcile_placement_intent(ctx, setup)
        if adopted is not None \
                and getattr(adopted, "filled", False):
            # The replacement (or entry) filled fast: adopt as
            # in_trade, never place a second replacement.
            setup["entry_attempts"] = 0
            count_cap_transition(ctx, setup)
            return PlacementResult(
                True, "in_trade",
                None if getattr(adopted, "position", False)
                else adopted)
        if adopted is not None and intent_kind == "move_limit":
            if stored_price_field and intent_price is not None:
                setup[stored_price_field] = intent_price
            setup["entry_attempts"] = 0
            count_cap_transition(ctx, setup)
            ctx.main_notes.append(
                "%s %s replacement adopted by clientId @ %s"
                % (sid, label, intent_price))
            return PlacementResult(True, "watching", adopted,
                                   price=intent_price)
    oid = setup.get("order_id")
    brk = broker_for_setup(ctx, setup)
    # 1. Verify the old order's state before touching it. A filled
    #    order means the setup is in_trade (the fill itself is
    #    recorded by detect_fill, which runs before the move); a gone
    #    order means place from scratch, with no cancel.
    state = old_order_state(ctx, setup, oid) if oid else "gone"
    if state == "filled":
        # The order filled after fill detection (or this backstop was
        # reached directly). Batch E item 16: record fill, position,
        # and exit watermark like a detected fill (cap slot counted
        # exactly once inside).
        adopt_filled_position(ctx, setup, checker_out, label)
        return PlacementResult(False, "in_trade")
    # 1b. Pairing (Batch E item 14): a line edit since placement
    # re-pairs before the move; a refusal leaves the old order
    # resting untouched and stays watching. No line anywhere
    # (plain-limit edit repair) is a no-op.
    if not pairing_check(ctx, setup, checker_out):
        _pairing_refused(ctx, setup, price)
        return PlacementResult(False, "watching", current=price)
    # 2. Account state BEFORE touching the live order.
    brk.ensure_account(ctx, setup)
    # 3. Partial fill: size the re-place to the unfilled remainder,
    #    so total exposure never exceeds the setup size (Item 3).
    #    The filled quantity accumulates across replaced orders
    #    (Batch A item 4): filled_qty_base (prior orders) + this
    #    order's tradeQty. When it cannot be determined on a
    #    partially filled order, refuse to move and flag NEEDS
    #    AGENT (fail closed, never guess).
    qty = None  # full setup size
    partial = False
    total_filled = None
    if state == "live":
        detail = brk.order_detail(oid)
        total_filled = total_filled_qty(setup, detail)
        if total_filled is None:
            if is_partial_fill(detail, setup) \
                    or filled_qty_base(setup) > 0:
                raise SetupError(
                    "cannot determine filled quantity for order %s; "
                    "refusing to move the %s (NEEDS AGENT)"
                    % (oid, label))
        elif total_filled > 0:
            partial = True
    elif oid or setup.get("filled_qty"):
        # The old order is gone (cancelled externally, or cleared
        # after a failed re-place): any accumulated fill is live
        # exposure, so the from-scratch placement is still sized to
        # the remainder. Re-read the gone order for fills since the
        # last record when there is one to read.
        if oid:
            total_filled = total_filled_qty(
                setup, brk.order_detail(oid))
        if total_filled is None:
            try:
                total_filled = float(setup.get("filled_qty") or 0)
            except (TypeError, ValueError):
                total_filled = 0.0
        if total_filled > 0:
            partial = True
    if partial:
        size = setup.get("size")
        if size is None:
            raise SetupError(
                "cannot determine filled quantity for order %s; "
                "refusing to move the %s (NEEDS AGENT)" % (oid, label))
        setup["filled_qty"] = total_filled
        remainder = float(size) - total_filled
        if remainder <= 0:
            # Fully filled across orders: adopt like a detected
            # fill (Batch E item 16).
            adopt_filled_position(ctx, setup, checker_out, label,
                                  filled_qty=total_filled)
            return PlacementResult(False, "in_trade")
        qty = remainder
        if state == "gone":
            require_partial_position(ctx, setup)
        ctx.log("%s: partially filled %s of %s; moving remainder %s"
                % (sid, total_filled, size, remainder))
    if partial:
        # Bracket-leg guard, partial discovered from the detail:
        # refuse before the TP guard can cancel anything.
        require_bracket_safe_cancel(
            setup, "move the resting limit", partial=True)
    # 4. TP guard on the NEW limit price, not the current price. On
    #    refusal the old order is cancelled as part of closing, so
    #    no stale order is left resting.
    if price_past_target(setup, price):
        if partial:
            # A partial position exists: closing past-target would
            # archive the setup and orphan it (Item 4's invariant).
            # Leave the old order resting and flag it; a human
            # decides what to do with the partial position.
            refuse_archive_with_partial(setup, "past-target")
        if state == "live":
            try:
                brk.cancel_order(ctx, setup, oid, "past target; closing")
            except (RuntimeError, SetupError) as e:
                # The old order is still live: keep it recorded and
                # count the failure; the next run retries the close.
                # Exhaustion never archives it (Batch A item 5).
                status = record_placement_failure(
                    ctx, setup, e, label + " re-place", "watching",
                    resting_order=True)
                return PlacementResult(False, status)
            if filled_after_cancel(ctx, setup, oid) > 0:
                return PlacementResult(False, check_order_fill(
                    ctx, setup, oid, label, checker_out or {}))
        return PlacementResult(False, _close_past_target(ctx, setup, price),
                               current=price)
    # 5. Cancel the old order (verified by the Broker), then re-place
    #    at the new price, sized to the unfilled remainder when the
    #    old order was partially filled (qty None = full setup size).
    #    Batch D: the replacement's write-ahead intent (clientId)
    #    persists BEFORE the cancel, so a crash anywhere in
    #    cancel+place leaves a rediscoverable record; repair
    #    reconciles it before concluding cancelled/terminal.
    begin_placement_intent(ctx, setup, "move_limit", price=price, qty=qty)
    if state == "live":
        try:
            brk.cancel_order(ctx, setup, oid,
                             "line moved; re-place at %s" % price)
        except (RuntimeError, SetupError) as e:
            # The old order is still live: keep it recorded and count
            # the failure; the next run retries the move. Exhaustion
            # never archives it (Batch A item 5).
            status = record_placement_failure(
                ctx, setup, e, label + " re-place", "watching",
                resting_order=True)
            return PlacementResult(False, status)
        if not ctx.dry_run:
            # The fill read in step 3 may be stale: the order could
            # still fill until the cancel took (ADR-0034).
            try:
                total_filled = _count_fill_under_cancel(
                    ctx, setup, oid, total_filled)
            except (RuntimeError, SetupError):
                # Nothing was sent, so no intent may say otherwise.
                # order_id stays: the next run reads this order's fill.
                _clear_placement_intent(setup)
                _persist_setup(ctx, setup)
                raise
            if total_filled and total_filled >= float(setup["size"]) - 1e-9:
                _clear_placement_intent(setup)
                adopt_filled_position(ctx, setup, checker_out, label,
                                      filled_qty=total_filled)
                return PlacementResult(False, "in_trade")
    # The old order is off the exchange and its fill is counted in
    # filled_qty, which submit_order makes the base. Its id goes in the
    # same save: read again beside the new base, that fill would count
    # twice if the run died before the replacement was recorded.
    setup.pop("order_id", None)
    sent = submit_order(
        ctx, setup, "move_limit", price=price, label=label + " re-place",
        clear_on_failure=(stored_price_field,) if stored_price_field
        else ())
    if sent.status != SUBMITTED:
        return sent
    entry_id = sent.order_id
    ctx.log("%s: %s re-place submitted and recorded, venue order "
            "id %s @ %s" % (sid, label, entry_id, price))
    # Bracket leg ids (IBKR) are recorded, never discarded
    # (Batch F item 18); Bitunix returns None for both.
    _record_bracket_legs(ctx, setup, sent.tp_order_id,
                         sent.stop_order_id)
    if stored_price_field:
        setup[stored_price_field] = price
    setup["entry_attempts"] = 0
    # The replacement rests in the same cap slot (Batch C item 9);
    # exactly-once counting makes this a no-op when the old order
    # was already counted, and claims the slot when it was not.
    count_cap_transition(ctx, setup)
    ctx.main_notes.append("%s %s moved to %s" % (sid, label, price))
    return PlacementResult(True, "watching", entry_id, price=price)


def replace_limit(ctx, setup, checker_out):
    """Re-place a plain limit after the order is gone (the plain-limit
    REPLACEMENT, Dec 10, polymorphic replacement). The retry /
    re-place path for a `limit_price` setup with no live order
    (creation placement failed, or the order was cancelled/rejected
    and the setup is being re-armed from scratch). Its guard set is
    its own, not run_entry_guards': the TP guard measures the FIXED
    limit price (a fill happens at that price, not the current
    price); idempotency is adapted (refuse only when a live order is
    actually still resting); the same-direction lockout applies (but
    never against the setup itself); the position cap applies (a
    re-place is a new placement and needs a slot); account state
    runs before placing, as before. Place the limit, record the
    order id.
    `checker_out` is accepted for the Entry's uniform replace
    signature; the replacement does not read the current price.
    Returns a PlacementResult (status "watching" on success,
    "closed_past_target" when the fixed price is past the target)."""
    sid = setup["id"]
    venue = setup["venue"]
    if setup.get("limit_price") is None:
        # A line-limit setup reaching the plain-limit replacement
        # is a routing error, never a KeyError (Batch F item 18).
        raise SetupError(
            "replace_limit on a setup with no limit_price; "
            "line-limit replacements route through move_limit "
            "(NEEDS AGENT)")
    price = setup["limit_price"]
    # Audit item 8: a stored non-positive limit_price never places.
    store.require_positive_limit_price(price)
    # Batch D: reconcile a leftover placement intent before the
    # adapted idempotency check or any re-place: a lost-response
    # order is adopted, never duplicated. Not found: proceed,
    # reusing the same clientId below.
    intent = placement_intent(setup)
    if intent is not None and not ctx.dry_run:
        intent_price = intent.get("price")
        adopted = reconcile_placement_intent(ctx, setup)
        if adopted is not None:
            _record_placed_claim(ctx, setup)
            setup["entry_attempts"] = 0
            count_cap_transition(ctx, setup)
            if getattr(adopted, "filled", False):
                return PlacementResult(
                    True, "in_trade",
                    None if getattr(adopted, "position", False)
                    else adopted, price=intent_price, current=price)
            ctx.main_notes.append(
                "%s limit order %s adopted by clientId (placement "
                "intent reconciled)" % (sid, adopted))
            return PlacementResult(True, "watching", adopted,
                                   price=intent_price, current=price)
    brk = broker_for_setup(ctx, setup)
    # 1. Adapted idempotency: refuse only when a live order is
    #    actually still resting. (No order_id at all is the common
    #    case: creation placement failed, nothing to refuse on.)
    if check_idempotency(ctx, setup):
        ctx.log("%s: live order still resting; not re-placing" % sid)
        return PlacementResult(False, "watching")
    # 1b. Pairing (Batch E item 14): a creation-time pairing
    # refusal must not be placed by the next monitor run's
    # re-place. A plain limit with a line exit pairs the exit
    # line; no line anywhere is a no-op.
    if not pairing_check(ctx, setup, checker_out):
        _pairing_refused(ctx, setup, price)
        return PlacementResult(False, "watching", current=price)
    # 2. TP guard on the FIXED limit price, not the current price.
    if price_past_target(setup, price):
        refuse_archive_with_partial(setup, "past-target")
        return PlacementResult(False, _close_past_target(ctx, setup, price),
                               current=price)
    # 2b. Same-direction lockout (Item 6, widened): another live
    #     setup already claims this (venue, symbol, direction) slot,
    #     regardless of size. Adds are not supported yet. The setup
    #     stays watching, so it can place once the claimant resolves.
    #     The setup never claims against itself, so re-placing its
    #     own order is unaffected.
    dup = find_duplicate_setup(ctx, setup)
    if dup is not None:
        _refuse_same_direction(ctx, setup, dup, price)
        return PlacementResult(False, "watching", current=price)
    # 3. Position cap: a re-place is a new placement, needs a slot.
    #    A setup already holding its slot (counted resting order or
    #    partial exposure, Batch C item 9) does not count against
    #    itself.
    held = ctx.in_trade_count[venue]
    if _cap_key(setup) in _cap_counted_ids(ctx):
        held -= 1
    if held >= MAX_POSITIONS_PER_VENUE:
        report.collect_skip(ctx, setup,
                     "At cap (%d/%d)" % (held,
                                         MAX_POSITIONS_PER_VENUE),
                     price)
        ctx.main_notes.append("%s entry skipped: %s at cap" % (sid, venue))
        ctx.log("%s entry skipped: %s at cap (%d/%d)"
                % (sid, venue, held,
                   MAX_POSITIONS_PER_VENUE))
        return PlacementResult(False, "watching", current=price)
    # 4. Account state, then place (the unfilled remainder only).
    brk.ensure_account(ctx, setup)
    sent = submit_order(ctx, setup, "replace_limit", price=price,
                        label="limit placement")
    if sent.status != SUBMITTED:
        return sent
    entry_id, tp_id, stop_id = (sent.order_id, sent.tp_order_id,
                                sent.stop_order_id)
    ctx.log("%s: limit re-place submitted and recorded, venue "
            "order id %s @ %s" % (sid, entry_id, price))
    _record_bracket_legs(ctx, setup, tp_id, stop_id)
    tp_id = setup.get("tp_order_id")
    stop_id = setup.get("stop_order_id")
    # This run's placement claims the (venue, symbol, direction,
    # size) slot (Item 6).
    _record_placed_claim(ctx, setup)
    setup["entry_attempts"] = 0
    # The re-placed resting order holds its cap slot (Batch C
    # item 9), exactly once.
    count_cap_transition(ctx, setup)
    ctx.main_notes.append("%s limit order placed @ %s" % (sid, price))
    return PlacementResult(True, "watching", entry_id, tp_id, price=price,
                           current=price, stop_order_id=stop_id)


# --- Watching a resting order ----------------------------------------------

def _accumulated_total(setup, detail):
    """The accumulated filled total to record on a full fill, or
    None when there is no partial history to accumulate (the normal
    full fill records no filled_qty, as before). A partial recorded
    on this same order counts as history: without it the full fill
    kept the partial's quantity (ADR-0037)."""
    if filled_qty_base(setup) <= 0 and not store.partial_held(setup):
        return None
    return total_filled_qty(setup, detail)


def _cancelled_partial_status(ctx, setup, oid, label, checker_out_fn,
                              detail):
    """A cancelled/rejected limit order that partially filled
    (Batch A item 5): the filled part is a live position and must
    never be archived as trigger_failed unmanaged. Returns
    "in_trade" when the partial position is attributed and recorded
    (fill price, positionId, exit watermark, cap slot, via
    detect_fill), "watching" with a NEEDS AGENT flag when it cannot
    be attributed (the next run retries), or None when nothing
    filled and the caller takes the terminal path."""
    total = total_filled_qty(setup, detail)
    if total is None:
        # This order's fill is unreadable; a prior partial is still
        # known exposure and must not be archived either.
        total = filled_qty_base(setup)
    if total <= 0:
        return None
    sid = setup["id"]
    setup["filled_qty"] = total
    if setup["venue"] == "bitunix":
        brk = broker_for_setup(ctx, setup)
        if brk.find_position_for_entry(setup, qty=total) is None:
            reason = ("Limit order cancelled with a partial fill "
                      "(filled %s of %s) but no matching position "
                      "could be attributed; not archiving "
                      "(NEEDS AGENT)" % (total, setup.get("size")))
            report.collect_error(ctx, setup, reason)
            ctx.error(sid, "cancelled partial fill", reason)
            return "watching"
    ctx.log("%s: %s order cancelled after partial fill %s of %s; "
            "the partial position is in trade"
            % (sid, label, total, setup.get("size")))
    return detect_fill(ctx, setup, oid, checker_out_fn(), label,
                       filled_qty=total,
                       fill_time=order_fill_time(detail))


def _note_order_checked(ctx, setup):
    """Record when the resting order was last seen unfilled
    (Batch E item 16): the fill bound exit-watermark seeding
    uses when the venue reports no fill time. Dry-run persists
    nothing, so it records nothing."""
    if not ctx.dry_run:
        setup["order_checked_at"] = ctx.now.astimezone(
            dt.timezone.utc).isoformat()


def _record_partial_position(ctx, setup, detail, sent_at=None):
    """Record a partial fill as a live position (Batch E item
    16): accumulated quantity, fill price/positionId, and the
    exit watermark seeded from the fill bound, so the partial
    is exit-managed while the remainder rests instead of being
    invisible until full fill or expiry. Returns the total."""
    total = record_partial_fill(ctx, setup, detail)
    if total is None or total <= 0:
        return total
    if setup.get("entry_price") is None \
            or store.exit_watermark(setup) is None:
        guard_price = (setup.get("limit_price")
                       or setup.get("line_limit_price"))
        record_fill(ctx, setup, setup["venue"],
                    setup.get("order_id"), guard_price,
                    read_in_dry_run=True, filled_qty=total)
        seed_exit_watermark_for_fill(
            ctx, setup, None, fill_time=order_fill_time(detail),
            sent_at=sent_at)
    return total


def check_order_fill(ctx, setup, oid, label, checker_out):
    """Order-status fill detection for a resting limit (W5), shared by
    the plain limit and the line limit. Reads the order through the
    Broker: filled -> detect_fill (records the fill, returns
    "in_trade"); cancelled/rejected on the exchange -> SKIP and
    "trigger_failed" (no auto-retry), unless part of it filled
    (Batch A item 5): a cancelled partially-filled limit transitions
    the filled part to "in_trade" with attribution, or flags NEEDS
    AGENT and stays "watching" when the partial position cannot be
    attributed, never a silent archive; otherwise "watching".

    `checker_out` is the checker output, or a zero-argument callable
    returning it: the plain limit passes a callable so the checker only
    runs when the order actually filled (as before the split). Audit
    item 13: a checker error must not blind fill detection. The order
    status is read from the exchange first; only a confirmed fill
    needs checker output (guard price / exit watermark seed), and an
    error there degrades to the stored limit price as the guard price
    and seeds the exit watermark from the fill bound (Batch E item
    16), never to a missed fill. A partial fill records the partial
    position (fill, positionId, exit watermark) so it is
    exit-managed while the remainder rests."""
    venue = setup["venue"]
    sid = setup["id"]
    brk = broker_for_setup(ctx, setup)

    def _checker_out():
        try:
            out = checker_out() if callable(checker_out) else checker_out
        except (SetupError, instrument.InstrumentError) as e:
            ctx.log("%s: checker error during fill detection (%s); "
                    "recording the fill from the exchange" % (sid, e))
            out = None
        if not isinstance(out, dict) or out.get("status") == "error":
            fallback = None
            if isinstance(out, dict):
                fallback = out.get("close") or out.get("now_price")
            if fallback is None:
                fallback = (setup.get("limit_price")
                            or setup.get("line_limit_price"))
            return {"close": fallback} if fallback is not None else {}
        return out

    if venue == "ibkr":
        ctx.ibkr_account()
        st = brk.order_detail(oid)
        state = require_order_state(setup, oid, st)
        if state == "filled":
            return detect_fill(ctx, setup, oid, _checker_out(), label,
                               filled_qty=_accumulated_total(setup, st),
                               fill_time=order_fill_time(st))
        if state == "gone":
            status = str(st.get("status")
                         or st.get("order_status")).lower()
            partial_status = _cancelled_partial_status(
                ctx, setup, oid, label, _checker_out, st)
            if partial_status is not None:
                return partial_status
            report.collect_skip(ctx, setup,
                                "Limit order %s on the exchange; no auto-retry"
                                % status)
            ctx.main_notes.append("%s %s order %s" % (sid, label, status))
            return "trigger_failed"
        if state == "partial":
            # A partial fill is still watching, but the accumulated
            # fill is recorded on the setup so the position is
            # tracked, not invisible (Item 3, Batch A item 4).
            _record_partial_position(ctx, setup, st)
            _note_order_checked(ctx, setup)
            return "watching"
        _note_order_checked(ctx, setup)
        return "watching"
    detail = brk.order_detail(oid)
    state = require_order_state(setup, oid, detail)
    if state == "filled":
        # A filled recorded order with a leftover intent: the
        # intent's replacement was never placed (placement follows
        # the cancel, and a cancelled order cannot fill), so the
        # intent is stale and clears with the fill.
        _clear_placement_intent(setup)
        return detect_fill(ctx, setup, oid, _checker_out(), label,
                           filled_qty=_accumulated_total(setup, detail),
                           fill_time=order_fill_time(detail))
    if state == "gone":
        # Batch D: a leftover placement intent beside a cancelled
        # recorded order means a replacement may have been placed
        # but never recorded (crash in cancel+place). Reconcile by
        # clientId before concluding terminal: a live replacement
        # is adopted and fill-checked, never archived under. Not
        # found: the terminal path below is safe. Query failure
        # raises NEEDS AGENT.
        if placement_intent(setup) is not None and not ctx.dry_run:
            adopted = reconcile_placement_intent(ctx, setup)
            if adopted is not None:
                if getattr(adopted, "position", False):
                    # Position adopted with no order id: fill
                    # already recorded, nothing to fill-check.
                    count_cap_transition(ctx, setup)
                    return "in_trade"
                return check_order_fill(ctx, setup, adopted, label,
                                        checker_out)
        partial_status = _cancelled_partial_status(
            ctx, setup, oid, label, _checker_out, detail)
        if partial_status is not None:
            return partial_status
        word = ("rejected" if str(detail["status"]).upper()
                == "REJECTED" else "cancelled")
        report.collect_skip(ctx, setup,
                            "Limit order %s on the exchange; no auto-retry"
                            % word)
        ctx.main_notes.append("%s %s order %s" % (sid, label, word))
        return "trigger_failed"
    if state == "partial":
        # A partial fill is still watching, but the accumulated fill
        # is recorded on the setup so the position is tracked, not
        # invisible (Item 3, Batch A item 4). The move sizes its
        # re-place to the remainder.
        _record_partial_position(ctx, setup, detail)
        _note_order_checked(ctx, setup)
        return "watching"
    _note_order_checked(ctx, setup)
    return "watching"
