"""Position (Dec 10, 2026, monitor split step 6).

The in-trade lifecycle, split out of bin/monitor.py (design §2, W6, W7):

- manage(ctx, setup): confirm the position is still open (IBKR ledger
  with the breakeven guard; Bitunix position by position_id, with the
  self-healing adoption), correct an unverified entry price, ask Exit
  (lib/exit.py) whether an exit fired, and close on a hit; otherwise
  advance the exit watermark and record the LIVE entry.
- close(...): record the close on the setup (close_price, realized_pnl,
  closed_at, close_reason) and the EXIT report entry.
- close reconciliation: a Bitunix position that is gone closed on the
  exchange; its fill price and realized P&L come from the exchange
  history, and TP vs SL is classified from the fill vs the levels with
  the 0.5% tolerance (classify_bitunix_close).
- expire(ctx, setup): max_wait expiry, cancelling a resting limit order.

Placement opens positions; Position closes them. They meet at the setup
dict: Placement writes order_id / entry_price / position_id; Position
reads them. The Broker comes from the run context (ctx.broker_for).
Archiving (moving the file to completed/) stays with the orchestrator
and the Store (W10).

Importers alias it (`import position as position_mgr`): `position` is
the local name for a live position payload.
"""

import copy
import math

import checker as checker_runner  # lib/checker.py (aliased: `checker` is a path)
import exit as exit_rules  # lib/exit.py (aliased: `exit` is a builtin)
import placement  # lib/placement.py (partial-fill helpers for expire)
import report  # lib/report.py
import setup as store  # lib/setup.py (aliased: `setup` is the setup dict)
from broker import order_state  # lib/broker.py (the one status reading)
from report import fmt_num
from setup import PT, SetupError

CLOSE_LEVEL_TOL = 0.005  # 0.5% slippage tolerance for fill-vs-level matching
# Identity tolerance for a pending TP order's price vs the setup target
# (audit item 15). This is deliberately far tighter than the 0.5%
# fill-classification tolerance: it absorbs decimal/binary
# representation noise only (about 1e-9 relative), not a different
# exchange tick or a genuinely different TP price.
TP_PRICE_REL_TOL = 1e-9


def tp_price_matches(tp_price, target):
    """True when a pending TP order's price is the setup's target.

    Missing values never match, as before. Present values compare
    with TP_PRICE_REL_TOL so representation noise such as target
    0.767 vs tpPrice "0.7670000001" still identifies the same TP,
    while a genuinely different price (even one tick away on the
    instruments traded here) does not. Unparseable present values
    raise, preserving the previous fail-closed behavior: an
    unreadable pending TP price is ambiguous state, not evidence
    that reconciliation may proceed."""
    if tp_price is None or target is None:
        return False
    return math.isclose(float(tp_price), float(target),
                        rel_tol=TP_PRICE_REL_TOL, abs_tol=0.0)


def close_intent(setup):
    """The setup's write-ahead close intent, or None. Only a
    well-formed exit or manual intent counts; anything else is
    ignored (and never attributes a close)."""
    intent = setup.get("close_intent")
    if isinstance(intent, dict) and intent.get("kind") in ("exit", "manual"):
        return intent
    return None


def _persist_close_intent(ctx, setup):
    """Persist the setup carrying (or clearing) close_intent.

    Best-effort with a loud log: an exit close is risk-reducing,
    so a bookkeeping write failure must never block it. The
    intent still rides the dict for this run's reconcile, and the
    checker exit_hit fallback covers the next run."""
    try:
        placement.persist_setup(ctx, setup)
    except Exception as e:
        ctx.log("%s: close intent persist FAILED (%s); intent "
                "kept in memory only, close proceeds"
                % (setup.get("id"), e))
        return False
    return True


def _begin_close_intent(ctx, setup, position_id, qty, kind="exit",
                        reason=None):
    """Persist close intent (exit or manual) before the cancel/close sequence
    (Bitunix only, never dry-run). ADR-0016 left closes without an
    intent because a lost-response close reconciles from history
    before any second close; Dec 18, 2026 proved the missing half
    is attribution, not duplicate protection: the 16:01 ETH exit
    close submitted, the history read missed, and the 16:31
    reconcile recorded closed_other because nothing on file said
    the monitor had fired the exit. The intent is that record.
    IBKR keeps its documented no-intent limitation (paused,
    paper)."""
    if ctx.dry_run or setup.get("venue") != "bitunix":
        return None
    try:
        submitted = ctx.now.astimezone(PT).isoformat()
    except Exception:
        submitted = str(getattr(ctx, "now", ""))
    intent = {"kind": kind,
              "position_id": (str(position_id)
                              if position_id is not None else None),
              "qty": qty,
              "submitted_at": submitted}
    if reason:
        intent["reason"] = reason
    setup["close_intent"] = intent
    persisted = _persist_close_intent(ctx, setup)
    if kind == "manual" and not persisted:
        # A manual close is the owner's discretionary action, not a
        # risk-reducing exit that must proceed: without the
        # write-ahead record a lost response could be re-submitted
        # blind, so refuse before any venue call.
        setup.pop("close_intent", None)
        raise SetupError(
            "manual close intent could not be persisted; close NOT "
            "attempted (NEEDS AGENT)")
    ctx.log("%s: %s close intent recorded (position %s, qty %s); "
            "cancelling TP/SL, then closing at market"
            % (setup.get("id"), kind, position_id, qty))
    return intent


def _clear_close_intent(ctx, setup, why):
    if setup.pop("close_intent", None) is not None:
        _persist_close_intent(ctx, setup)
        ctx.log("%s: close intent cleared (%s)"
                % (setup.get("id"), why))


def _cancel_then_close(ctx, setup, brk, position_id, qty,
                       remainder_cancelled=False, kind="exit",
                       reason=None):
    """Close sequence (exit or manual): cancel TP/SL, then close at market.

    The order is intentional and must not flip (IBKR TP/stop are
    not OCA-linked to a separate market close; closing first
    could let a leg fill and open the opposite position). The
    hazard is the window between: if the close fails after the
    cancel, the position sits UNPROTECTED, and the generic
    venue error never said so (Batch H P2). No auto-re-arm: a
    close that errored may still have filled (lost response),
    so re-placing TP/SL races a possibly-gone position, and
    IBKR cannot re-arm at all. Fail loud with the phase and
    the stripped levels named; the un-advanced exit watermark
    retries the close on the next evaluating run, and until
    then the position has no TP/SL (documented limitation).

    The close intent (Bitunix) is persisted before the cancel,
    gains the venue order id on submission, and is cleared only
    when the close is recorded (close()) or definitively did not
    happen (cancel failure, definitive venue rejection). An
    ambiguous submission failure keeps it, so the next run's
    history reconcile attributes the close to its kind."""
    # Partial-close guard (Dec 16 audit): a bracket-leg venue
    # close ignores qty and closes full size. Refuse before
    # cancelling TP/SL so protection stays in place.
    placement.require_close_qty_safe(setup, qty)
    prefix = ("remainder already cancelled; "
              if remainder_cancelled else "")
    intent = _begin_close_intent(ctx, setup, position_id, qty,
                                 kind=kind, reason=reason)
    try:
        brk.cancel_tpsl(ctx, setup)
    except Exception as e:
        if intent is not None:
            _clear_close_intent(
                ctx, setup, "TP/SL cancel failed, close not attempted")
        raise SetupError(
            "%s close; %sTP/SL cancel failed partway, some legs "
            "may already be stripped and the close was NOT "
            "attempted; position protection unknown (NEEDS "
            "AGENT): %s" % (kind, prefix, e))
    ctx.log("%s: TP/SL cancelled for %s close; submitting market "
            "close (position %s, qty %s)"
            % (setup.get("id"), kind, position_id, qty))
    try:
        close_oid = brk.close_market(ctx, setup, position_id, qty)
    except Exception as e:
        if intent is not None:
            if placement._placement_failure_definitive(e):
                _clear_close_intent(
                    ctx, setup,
                    "venue definitively rejected the close")
            else:
                ctx.log("%s: %s close submission outcome "
                        "ambiguous; close intent kept for history "
                        "reconcile" % (setup.get("id"), kind))
        raise SetupError(
            "%s close FAILED after TP/SL cancelled (%starget "
            "%s, stop %s stripped); position may be UNPROTECTED "
            "and the close is unconfirmed (it may still have "
            "filled); re-arm or close manually (NEEDS AGENT): %s"
            % (kind, prefix, fmt_num(setup.get("target")),
               fmt_num(store.stop_of(setup)), e))
    if intent is not None:
        intent["order_id"] = str(close_oid)
        _persist_close_intent(ctx, setup)
        ctx.log("%s: %s close submitted, venue order id %s; "
                "reading fill" % (setup.get("id"), kind, close_oid))
    return close_oid


def _exit_close_reason(setup, fill, source):
    ex = setup.get("exit") or {}
    if ex.get("line") is not None:
        what = "Exit line (%s)" % (ex.get("timeframe")
                                   or setup.get("timeframe"))
    elif ex.get("price") is not None:
        what = "Exit %s (%s)" % (fmt_num(ex.get("price")),
                                 ex.get("timeframe")
                                 or setup.get("timeframe"))
    else:
        what = "Exit"
    return "%s hit at %s (%s)" % (what, fmt_num(fill), source)


def classify_bitunix_close(setup, fill, checker_out=None):
    """What fired, from the exchange fill vs the TP/SL levels. Returns
    (new_status, reason). A TP/SL fill is a mark-price fill and can run
    away from spot, so the level that fired is the nearer one within
    tolerance; the fill must also be on the level's side (a TP fill is a
    win, an SL fill is a loss). This resolves the Nov 25 BTC tp61000
    question: a TP that filled on mark while the spot close never
    reached it now reads as a TP fill, because the fill is near the
    TP level.

    A fill at neither level is the exit close when the monitor's
    own close intent is on file (proof it submitted the exit
    close; Dec 18, 2026 ETH), else when the checker still reports
    the exit hit on a complete evaluation (the close landed after
    the exit bar and before this reconcile; the watermark never
    advanced past the hit). TP/SL proximity wins over both: a leg
    fill is the nearer explanation. Anything else is an unknown
    close, named as such."""
    direction = store.direction_of(setup)
    entry = setup.get("entry_price")
    target = setup.get("target")
    stop = store.stop_of(setup)
    try:
        fill_f = float(fill)
    except (TypeError, ValueError):
        return ("closed_other",
                "Position closed at %s (fill unreadable)" % fill)

    def dist(level):
        if level is None:
            return None
        try:
            return abs(fill_f - float(level)) / abs(float(level))
        except (TypeError, ValueError, ZeroDivisionError):
            return None

    def is_win():
        if entry is None:
            return None
        try:
            if direction == "long":
                return fill_f > float(entry)
            return fill_f < float(entry)
        except (TypeError, ValueError):
            return None

    intent = close_intent(setup)
    if intent is not None and intent.get("kind") == "manual":
        # Proof the close CLI submitted this close on the owner's
        # word; it wins over TP/SL proximity, which would otherwise
        # re-attribute a manual fill near a level to the leg.
        source = ("manual close intent reconciled from history"
                  + (", close order %s" % intent["order_id"]
                     if intent.get("order_id") else ""))
        reason = intent.get("reason")
        return ("closed_manual",
                "Manual close at %s (%s)%s"
                % (fmt_num(fill), source,
                   ": " + reason if reason else ""))
    d_tp = dist(target)
    d_sl = dist(stop)
    win = is_win()
    candidates = []
    if d_tp is not None and d_tp <= CLOSE_LEVEL_TOL:
        # A TP fill is a win.
        if win is not False:
            candidates.append(("tp", d_tp))
    if d_sl is not None and d_sl <= CLOSE_LEVEL_TOL:
        # An SL fill is a loss.
        if win is not True:
            candidates.append(("sl", d_sl))
    if candidates:
        kind, _d = min(candidates, key=lambda c: c[1])
        if kind == "tp":
            return ("closed_tp", "TP %s filled at %s"
                    % (fmt_num(target), fmt_num(fill)))
        return ("closed_other", "SL %s filled at %s"
                % (fmt_num(stop), fmt_num(fill)))
    if intent is not None:
        source = ("exit close intent reconciled from history"
                  + (", close order %s" % intent["order_id"]
                     if intent.get("order_id") else ""))
        return ("closed_exit",
                _exit_close_reason(setup, fill, source))
    checker_out = checker_out or {}
    if checker_out.get("exit_hit") \
            and not checker_out.get("exit_evaluation_incomplete"):
        return ("closed_exit", _exit_close_reason(
            setup, fill,
            "checker exit hit, close reconciled from history"))
    return ("closed_other",
            "Position closed at %s (not the TP or the SL)" % fmt_num(fill))


def _missing_bracket_legs(setup):
    missing = []
    if setup.get("target") is not None and not setup.get("tp_order_id"):
        missing.append("tp")
    if store.stop_of(setup) is not None \
            and not setup.get("stop_order_id"):
        missing.append("stop")
    return missing


def _adopt_missing_bracket_legs(ctx, setup, brk):
    """Adopt declared IBKR bracket legs with no recorded id
    (Batch G item 22); returns the legs still missing."""
    if not _missing_bracket_legs(setup):
        setup.pop("bracket_legs_missing", None)
        return []
    adopt = getattr(brk, "adopt_bracket_legs", None)
    if adopt is not None and not ctx.dry_run:
        try:
            adopt(ctx, setup)
        except Exception:
            pass
    missing = _missing_bracket_legs(setup)
    if missing:
        setup["bracket_legs_missing"] = missing
    else:
        setup.pop("bracket_legs_missing", None)
    return missing


def _ibkr_sibling_in_trade(ctx, setup):
    """Other IBKR setups in trade, from the run's setup paths.
    The ledger total is attributable to this setup by elimination
    only when there are none (Batch G item 22)."""
    paths = getattr(ctx, "setup_paths", None) or {}
    seen = set()
    count = 0
    for path in paths.values():
        if path in seen:
            continue
        seen.add(path)
        try:
            other = store.load_setup(path, validate=False)
        except Exception:
            continue
        if other.get("id") == setup.get("id") \
                and path == paths.get(setup.get("id")):
            continue
        if other.get("venue") == "ibkr" \
                and other.get("status") == "in_trade":
            count += 1
    return count


def manage(ctx, setup):
    """In-trade setup (§4 IBKR in_trade check, §5 exit): confirm the position
    is open, evaluate the exit, detect a TP fill. Returns the new status
    ('in_trade', 'closed_exit', 'closed_tp', or 'closed_other')."""
    venue = setup["venue"]
    sid = setup["id"]
    # Batch E item 17: position existence / close reconciliation
    # runs independent of checker success (mirroring Batch C
    # item 7). A TP that filled while the feed errors reconciles
    # this run; only exit EVALUATION needs the checker, and a
    # still-open position with a checker error flags NEEDS AGENT
    # after reconciliation has had its chance.
    checker_out = {}
    checker_error = None
    try:
        checker_out = checker_runner.run_checker_cached(ctx, sid)
    except Exception as e:  # checker failure; reconciliation proceeds
        checker_error = e
    brk = ctx.broker_for(setup)
    # 1. Is the position still open?
    if venue == "ibkr":
        ctx.ibkr_account()
        # Bracket legs first, scoped by their own order ids
        # (Batch G item 22): a filled TP/stop closes this setup
        # even when the venue-wide ledger is non-zero because
        # another position is open. Missing leg ids are adopted
        # by parentId or flagged, never orphaned silently.
        missing_legs = _adopt_missing_bracket_legs(ctx, setup, brk)
        if missing_legs:
            ctx.error(sid, "bracket leg missing",
                      "declared bracket leg(s) %s have no recorded "
                      "order id and could not be adopted; leg may "
                      "rest orphaned (NEEDS AGENT)"
                      % ", ".join(missing_legs))
        leg = exit_rules.evaluate_legs(ctx, setup, brk)
        if leg.hit:
            return close(ctx, setup, leg.status, leg.price, checker_out)
        ledger = brk.ledger(ctx)
        try:
            ledger_pnl = float(ledger.get("unrealizedpnl") or 0)
        except (TypeError, ValueError):
            raise SetupError("ledger returned an unrecognized unrealizedpnl: %r"
                             % (ledger.get("unrealizedpnl"),))
        # Scoped attribution: this account's position row for
        # this symbol/contract, checked against direction and
        # quantity. The ledger total alone attributes nothing
        # when another IBKR setup is in trade.
        try:
            scoped = brk.positions(setup["symbol"], ctx=ctx)
        except TypeError:
            scoped = brk.positions(setup["symbol"])
        except RuntimeError as e:
            raise SetupError(
                "could not read scoped IBKR positions for %s: %s; "
                "ledger total cannot be attributed (NEEDS AGENT)"
                % (setup["symbol"], e))
        pnl = ledger_pnl
        attribution_ambiguous = False
        if len(scoped) == 1:
            row = scoped[0]
            want_qty = setup.get("filled_qty") or setup.get("size")
            row_qty = getattr(row, "qty", None)
            if row_qty is None and isinstance(row, dict):
                try:
                    row_qty = abs(float(row.get(
                        "position", row.get("qty"))))
                except (TypeError, ValueError):
                    row_qty = None
            row_side = getattr(row, "side", None)
            qty_ok = True
            if want_qty is not None and row_qty is not None:
                try:
                    qty_ok = abs(float(row_qty)
                                 - float(want_qty)) <= 1e-9
                except (TypeError, ValueError):
                    qty_ok = False
            side_ok = row_side in (None, store.direction_of(setup))
            if qty_ok and side_ok:
                row_pnl = getattr(row, "unrealized", None)
                pnl = row_pnl if row_pnl is not None else ledger_pnl
            else:
                attribution_ambiguous = True
                pnl = None
                ctx.error(
                    sid, "IBKR position attribution",
                    "scoped %s position (side %s, qty %s) does not "
                    "match this setup (%s, qty %s); ledger total "
                    "not attributed, exit close blocked "
                    "(NEEDS AGENT)"
                    % (setup["symbol"], row_side, row_qty,
                       store.direction_of(setup), want_qty))
        elif len(scoped) > 1:
            attribution_ambiguous = True
            pnl = None
            ctx.error(sid, "IBKR position attribution",
                      "%d scoped %s positions; cannot attribute "
                      "one to this setup, exit close blocked "
                      "(NEEDS AGENT)" % (len(scoped), setup["symbol"]))
        elif ledger_pnl == 0:
            # Breakeven guard (§4): 0.0 alone does not prove flat,
            # and no exit leg filled above, so still open.
            ctx.log("%s: ledger flat (unrealizedpnl 0.0) but no exit filled; "
                    "treating as still open (breakeven guard)" % sid)
        elif _ibkr_sibling_in_trade(ctx, setup):
            attribution_ambiguous = True
            pnl = None
            ctx.error(sid, "IBKR position attribution",
                      "ledger unrealizedpnl %s is venue-wide and "
                      "another IBKR setup is in trade, with no "
                      "scoped %s position row; not attributed, "
                      "exit close blocked (NEEDS AGENT)"
                      % (ledger_pnl, setup["symbol"]))
        # Correct an unverified entry_price from the entry order's actual
        # fill (bug 1 follow-up): the entry recorded the guard price because
        # the order was not yet Filled when it was read at entry time.
        if setup.get("entry_price_unverified") and setup.get("order_id"):
            try:
                st = brk.order_detail(setup["order_id"])
            except RuntimeError:
                st = None
            if (isinstance(st, dict)
                    and order_state(st, venue) == "filled"
                    and st.get("average_price") is not None):
                setup["entry_price"] = float(st["average_price"])
                setup.pop("entry_price_unverified", None)
                ctx.log("%s: corrected entry_price to the fill %s"
                        % (sid, setup["entry_price"]))
        # Open: exit evaluation needs the checker.
        if checker_error is not None:
            raise SetupError("checker error: %s" % checker_error)
        return evaluate_exit_ibkr(ctx, setup, checker_out, pnl,
                                  attribution_ambiguous)
    # Bitunix: position gone = closed. Check the position first.
    mine = _find_open_bitunix_position(ctx, setup, brk)
    if mine is None:
        return reconcile_bitunix_close(ctx, setup, brk, checker_out)
    # Correct an unverified entry_price from the position's actual fill
    # (bug 1 follow-up): the entry recorded the guard price because the
    # fill could not be read at entry time; the position's avgOpenPrice is
    # the fill.
    if setup.get("entry_price_unverified") and mine.get("avgOpenPrice") is not None:
        setup["entry_price"] = float(mine["avgOpenPrice"])
        setup.pop("entry_price_unverified", None)
        ctx.log("%s: corrected entry_price to the fill %s"
                % (sid, setup["entry_price"]))
    if checker_error is not None:
        raise SetupError("checker error: %s" % checker_error)
    return evaluate_exit_bitunix(ctx, setup, checker_out, mine)


def _find_open_bitunix_position(ctx, setup, brk):
    """This setup's open position, or None when its position is gone (it
    closed; the caller reconciles by position_id). Raises when no
    position_id is recorded and none can be attributed."""
    sid = setup["id"]
    positions = brk.positions(setup["symbol"])
    mine = store.find_by_position_id(positions, setup.get("position_id"))
    ctx.log("%s: position check: %s (%d open %s positions, "
            "recorded position %s)"
            % (sid,
               "open" if mine is not None else "not found",
               len(positions), setup["symbol"],
               setup.get("position_id")))
    if mine is None and setup.get("position_id"):
        return None
    if mine is None:
        # Self-healing adoption (bug 2b): no position_id was recorded at
        # entry, but there may be exactly one open position for the symbol
        # whose side and qty match this setup — the entry the script placed
        # but never recorded. Adopt it (record its positionId) instead of
        # erroring. Zero or more than one match is ambiguous: keep the
        # error, do not guess.
        if not setup.get("position_id"):
            matches = [p for p in positions
                       if brk.position_matches(setup, p)]
            if len(matches) == 1 and matches[0].get("positionId") is not None:
                mine = matches[0]
                setup["position_id"] = str(mine["positionId"])
                ctx.log("%s: adopted open position %s (no position_id was "
                        "recorded at entry)" % (sid, mine["positionId"]))
        if mine is None:
            # It filled short, or closed before any run saw it: go by
            # what the entry order filled (ADR-0035).
            mine = placement.find_own_position(ctx, setup, brk, positions)
    return mine


def check_close_blind(ctx, setup):
    """In-trade setup whose exit bars are stale (ADR-0033): did its
    TP/SL already close it? Needs only the order API, which blindness
    does not take away. Gone -> the normal history reconcile, with no
    checker output, so a stale bar never attributes the close. Still
    open -> "in_trade", nothing evaluated and no watermark moved.

    A read that fails or cannot be reconciled flags NEEDS AGENT and
    leaves the setup as it was, still "in_trade" so the run loop lists
    it in ERROR (ADR-0036) instead of dropping an open position from
    the report. IBKR reads nothing: a filled leg is only one of its close
    signals and the path is unproven live (paused, paper)."""
    if setup["venue"] != "bitunix":
        return "in_trade"
    before = copy.deepcopy(setup)
    try:
        brk = ctx.broker_for(setup)
        if _find_open_bitunix_position(ctx, setup, brk) is not None:
            return "in_trade"
        return reconcile_bitunix_close(ctx, setup, brk, {})
    except (SetupError, RuntimeError, OSError, ValueError, KeyError) as e:
        setup.clear()
        setup.update(before)
        ctx.error(setup["id"], "close check failed while bars are stale",
                  "%s (NEEDS AGENT)" % str(e)[:300])
        return "in_trade"


def reconcile_bitunix_close(ctx, setup, brk, checker_out):
    """A Bitunix position that is gone closed on the exchange (its TP or
    SL fired, or it was closed by hand). The TP is bound to the
    position, so a closed position takes its TP order with it; a TP
    order STILL pending while the position is gone is contradictory
    (ambiguous state): stop and flag it, never guess. Otherwise the close
    price and realized P&L come from the exchange history (Nov 26 fix:
    never the spot close, which misreported four closes in a row), and
    the leg is classified from the fill (classify_bitunix_close).
    Returns the new status via close().

    Before any of that, the rest of our entry comes off and is read
    again (ADR-0037): nothing of ours may rest, and what our orders
    filled must equal what closed, or nothing is archived."""
    filled = _cancel_rest_of_entry(ctx, setup, brk)
    pending = brk.pending_tpsl(setup["symbol"])
    target = setup.get("target")
    # Scoped to this position (Batch F item 19): another leg's TP
    # at the same price is not this setup's ambiguity. An
    # unattributed row at the target still flags: it cannot be
    # told apart from this position's TP.
    def _tp_is_mine_or_unattributed(o):
        if not isinstance(o, dict):
            return False
        if o.get("symbol") is not None \
                and o.get("symbol") != setup["symbol"]:
            return False
        row_pid = o.get("positionId")
        if row_pid is not None and row_pid != "" \
                and str(row_pid) != str(setup.get("position_id")):
            return False
        return tp_price_matches(o.get("tpPrice"), target)
    tp_still_pending = any(_tp_is_mine_or_unattributed(o)
                           for o in pending)
    ctx.log("%s: close reconcile: position %s gone, %d pending "
            "TP/SL rows, TP still pending: %s, close intent: %s, "
            "checker exit_hit: %s"
            % (setup.get("id"), setup.get("position_id"),
               len(pending), tp_still_pending,
               bool(close_intent(setup)),
               bool((checker_out or {}).get("exit_hit"))))
    if tp_still_pending:
        raise SetupError(
            "position %s gone but its TP order is still pending; "
            "ambiguous close" % setup.get("position_id"))
    try:
        hist = brk.history_positions(setup["symbol"], ctx=ctx,
                                     setup_id=setup.get("id"))
    except RuntimeError as e:
        ctx.log("%s: history reconcile failed: %s"
                % (setup.get("id"), e))
        raise SetupError("could not read history positions for %s: %s; "
                         "close unreconciled, will retry next run"
                         % (setup["symbol"], e))
    rec = store.find_by_position_id(hist, setup.get("position_id"))
    if rec is None:
        ctx.log("%s: history reconcile: position %s not found in "
                "%d rows; close unreconciled, retry next run"
                % (setup.get("id"), setup.get("position_id"),
                   len(hist)))
        raise SetupError(
            "position %s gone but not in history (%d rows "
            "returned; a truncated page is possible, pagination "
            "unverified); cannot reconcile the close (will retry "
            "next run, NEEDS AGENT if it persists)"
            % (setup.get("position_id"), len(hist)))
    ctx.log("%s: history reconcile: position %s found in %d rows, "
            "closePrice %s, realizedPNL %s"
            % (setup.get("id"), setup.get("position_id"), len(hist),
               rec.get("closePrice"), rec.get("realizedPNL")))
    # Validate before classify/record (Batch H P2): a zero,
    # negative, or NaN closePrice/realizedPNL is not a close
    # record; raising keeps the setup in_trade for retry.
    fill = store.require_positive_fill(
        rec.get("closePrice"), "history close")
    realized = round(store.require_finite_realized(
        rec.get("realizedPNL"), "history close"), 2)
    _require_filled_is_closed(setup, filled, rec)
    new_status, reason = classify_bitunix_close(
        setup, fill, checker_out=checker_out)
    ctx.log("%s: close reconcile classified %s: %s"
            % (setup.get("id"), new_status, reason))
    return close(ctx, setup, new_status, fill, checker_out,
                 realized=realized, reason=reason)


def _recorded_qty(setup):
    """What the recorded position held as far as the file knows."""
    try:
        return float(setup.get("filled_qty") or setup.get("size"))
    except (TypeError, ValueError):
        raise SetupError("recorded quantity %r is unreadable; not "
                         "archiving (NEEDS AGENT)"
                         % (setup.get("filled_qty") or setup.get("size"),))


def _cancel_rest_of_entry(ctx, setup, brk):
    """The recorded position is gone. Cancel any of our entry still
    resting, read the order again, and return what it filled in
    total (ADR-0037). Only an entry recorded as partial can leave a
    rest; one that filled in one go returns its recorded quantity
    without a read, as before. Unreadable, unrecognized, or still
    live after the cancel raises NEEDS AGENT: no archive, and since
    the setup stops, no new entry either."""
    oid = setup.get("order_id")
    if not oid or not (store.partial_held(setup)
                       or placement.filled_qty_base(setup) > 0):
        return _recorded_qty(setup)
    sid = setup["id"]
    try:
        detail = brk.order_detail(oid)
        state = placement.require_order_state(setup, oid, detail)
        if state not in ("filled", "gone"):
            ctx.log("%s: position %s gone with entry order %s still %s; "
                    "cancelling the rest before anything is archived"
                    % (sid, setup.get("position_id"), oid, state))
            try:
                brk.cancel_order(ctx, setup, oid,
                                 "position gone; rest of the entry")
            except (RuntimeError, SetupError) as e:
                ctx.log("%s: cancel of %s failed: %s" % (sid, oid, e))
            if ctx.dry_run:
                return _recorded_qty(setup)
            detail = brk.order_detail(oid)
            state = placement.require_order_state(setup, oid, detail)
    except RuntimeError as e:
        raise SetupError(
            "position %s gone but entry order %s could not be read: "
            "%s; not archiving, no new entry (NEEDS AGENT)"
            % (setup.get("position_id"), oid, str(e)[:200]))
    if state not in ("filled", "gone"):
        raise SetupError(
            "position %s gone but entry order %s still rests (%s); "
            "not archiving, no new entry (NEEDS AGENT)"
            % (setup.get("position_id"), oid, state))
    filled = placement.total_filled_qty(setup, detail)
    if filled is None:
        raise SetupError(
            "position %s gone but what entry order %s filled is "
            "unreadable; not archiving (NEEDS AGENT)"
            % (setup.get("position_id"), oid))
    return round(filled, 9)


def _require_filled_is_closed(setup, filled, rec):
    """Filled must equal closed (ADR-0037). What the file recorded
    closes it; so does the history row's largest quantity when more
    of the entry filled into the same position before it closed.
    Anything else means some of ours may still be open: raise."""
    recorded = _recorded_qty(setup)
    if abs(filled - recorded) <= 1e-9:
        return
    try:
        closed = float(rec.get("maxQty"))
    except (TypeError, ValueError):
        closed = None
    if closed is not None and abs(filled - closed) <= 1e-9:
        setup["filled_qty"] = filled
        return
    raise SetupError(
        "position %s closed %s but our entry filled %s; some of it "
        "may still be open; not archiving, no new entry (NEEDS AGENT)"
        % (setup.get("position_id"),
           fmt_num(closed if closed is not None else recorded),
           fmt_num(filled)))


def settle_gone_partial(ctx, setup):
    """A waiting Bitunix setup holding a partial whose recorded
    position is gone (its TP/SL or a hand closed it). Settled before
    expiry, fill detection or any entry (ADR-0037): the close is
    reconciled and archived only when nothing of ours rests and
    filled equals closed, else NEEDS AGENT. None while the position
    is open, or when there is no recorded partial position."""
    if setup["venue"] != "bitunix" or not store.partial_held(setup) \
            or not setup.get("position_id"):
        return None
    brk = ctx.broker_for(setup)
    try:
        positions = brk.positions(setup["symbol"])
    except RuntimeError as e:
        raise SetupError("could not read %s positions for the partial: "
                         "%s; no entry, no archive (NEEDS AGENT)"
                         % (setup["symbol"], str(e)[:200]))
    if store.find_by_position_id(positions,
                                 setup["position_id"]) is not None:
        return None
    ctx.log("%s: partial position %s is gone; settling before any "
            "entry" % (setup["id"], setup["position_id"]))
    return reconcile_bitunix_close(ctx, setup, brk, {})


def _require_closed(ctx, setup, brk, position_id, close_oid):
    """After our market close, the position must be gone before the
    close is recorded (ADR-0037). A close that filled short leaves
    it open without its TP/SL: raise, so the exit retries next run."""
    if ctx.dry_run:
        return
    try:
        left = store.find_by_position_id(
            brk.positions(setup["symbol"]), position_id)
    except RuntimeError as e:
        raise SetupError(
            "close order %s sent but position %s could not be read "
            "again: %s; not archiving (NEEDS AGENT)"
            % (close_oid, position_id, str(e)[:200]))
    if left is not None:
        raise SetupError(
            "close order %s left position %s with %s open, TP/SL "
            "already cancelled; not archiving, the exit retries next "
            "run (NEEDS AGENT)" % (close_oid, position_id, left.get("qty")))


def evaluate_exit_ibkr(ctx, setup, checker_out, pnl,
                       attribution_ambiguous=False):
    """IBKR in-trade: ask Exit whether the exit fired (§4). On a hit,
    cancel the TP and close at market -> closed_exit. Otherwise advance
    the exit watermark and collect for the report. An incomplete
    exit walk flags NEEDS AGENT and never advances the watermark
    or closes on a partial window (Batch G item 22, mirroring
    Bitunix); ambiguous position attribution or a missing bracket
    leg blocks the close, never the evaluation."""
    sid = setup["id"]
    incomplete = checker_out.get("exit_evaluation_incomplete")
    if incomplete:
        raise SetupError(str(incomplete))
    if exit_rules.evaluate_exit(ctx, setup, checker_out).hit:
        if attribution_ambiguous:
            raise SetupError(
                "exit hit but IBKR position attribution is "
                "ambiguous; refusing to close a possibly wrong "
                "position (NEEDS AGENT)")
        ctx.ibkr_account()
        brk = ctx.broker_for(setup)
        missing = _adopt_missing_bracket_legs(ctx, setup, brk)
        if missing and not ctx.dry_run:
            raise SetupError(
                "exit hit but declared bracket leg(s) %s have no "
                "recorded order id and could not be adopted; "
                "refusing to close under a possible orphan leg "
                "(NEEDS AGENT)" % ", ".join(missing))
        close_oid = _cancel_then_close(ctx, setup, brk, None, None)
        if ctx.dry_run:
            # No real order was placed; the checker close is the dry-run
            # placeholder, not a fill. The fill read is skipped.
            close_price = checker_out.get("exit_close") or checker_out.get("close")
            ctx.log("%s: dry-run exit close; close price is the checker "
                    "close (placeholder, not a fill)" % sid)
        else:
            # The fill comes from the close order, not the checker close.
            close_price, _realized = brk.read_close_fill(ctx, setup, close_oid)
        return close(ctx, setup, "closed_exit", close_price, checker_out)
    # Still open: collect for the compact report. Advance the exit
    # watermark (Nov 27) so the missed-bars walk covers only bars
    # that closed after this evaluation; a later exit-level change is
    # then safe by construction.
    store.set_exit_watermark(setup, checker_out)
    report.collect_live(ctx, setup, "ibkr", checker_out, pnl)
    return "in_trade"


def evaluate_exit_bitunix(ctx, setup, checker_out, position):
    """Bitunix in-trade: ask Exit whether the exit fired (§5). On a hit,
    cancel pending TP/SL orders and close at market -> closed_exit.
    Otherwise advance the exit watermark and collect for the report."""
    sid = setup["id"]
    incomplete = checker_out.get("exit_evaluation_incomplete")
    if incomplete:
        # Audit item 9: the checker could not fetch back to the exit
        # watermark, so some bars were never evaluated. Flag NEEDS
        # AGENT and leave the watermark exactly where it is; never
        # advance past unevaluated bars or close on a partial walk.
        raise SetupError(str(incomplete))
    if close_intent(setup) is not None:
        # The position is confirmed open, so a leftover intent's
        # close did not close it (rejected, lost, or superseded by
        # an exit edit). Clear it before evaluation: a hit below
        # records a fresh intent, and a later manual close must
        # not inherit this one's attribution.
        _clear_close_intent(
            ctx, setup, "position still open on a later run")
    if exit_rules.evaluate_exit(ctx, setup, checker_out, position).hit:
        brk = ctx.broker_for(setup)
        # Record the position identity the exit cancel scopes by
        # (Batch A item 1) when adoption has not already.
        if not setup.get("position_id") and position.get("positionId"):
            setup["position_id"] = str(position["positionId"])
        qty = position.get("qty") or setup.get("size")
        close_oid = _cancel_then_close(
            ctx, setup, brk, position.get("positionId"), qty)
        if ctx.dry_run:
            # No real order was placed; the checker close is the dry-run
            # placeholder, not a fill. The fill read is skipped.
            close_price = checker_out.get("exit_close") or checker_out.get("close")
            ctx.log("%s: dry-run exit close; close price is the checker "
                    "close (placeholder, not a fill)" % sid)
            return close(ctx, setup, "closed_exit", close_price, checker_out)
        _require_closed(ctx, setup, brk, position.get("positionId"),
                        close_oid)
        # The fill comes from the close order / history, not the checker close.
        close_price, realized = brk.read_close_fill(ctx, setup, close_oid)
        return close(ctx, setup, "closed_exit", close_price, checker_out,
                     realized=realized)
    try:
        unreal = float(position.get("unrealizedPNL", position.get("unrealizedPnl")) or 0)
    except (TypeError, ValueError):
        unreal = 0
    # Still open: advance the exit watermark (Nov 27) so the
    # missed-bars walk covers only bars that closed after this
    # evaluation; a later exit-level change is then safe by construction.
    store.set_exit_watermark(setup, checker_out)
    report.collect_live(ctx, setup, "bitunix", checker_out, unreal,
                        position=position)
    return "in_trade"


def close(ctx, setup, new_status, close_price, checker_out,
          realized=None, reason=None):
    """Record a close: compute realized P&L, add the EXIT entry for the
    report, and return the new status (the caller moves the file).
    `realized` is the venue-reported realized (Bitunix history
    realizedPNL, net of fees/funding, live-verified Dec 13,
    2026); when provided it is used
    as-is, otherwise realized is computed from fill minus entry.
    `reason` is an explicit close reason (naming the level that
    fired and the fill); when omitted it is generated from the
    status as before.

    The funnel validates (Batch H P2): a non-dry-run close with
    a missing/non-positive/non-finite fill, or non-finite
    realized, raises SetupError and records nothing, instead of
    archiving a terminal record with close_price 0/None or a
    NaN realized rendered as scratch. Dry-run placeholders may
    legitimately be None and are never persisted."""
    sid = setup["id"]
    venue = setup["venue"]
    direction = store.direction_of(setup)
    entry = setup.get("entry_price")
    if not ctx.dry_run:
        # Validate without reassigning: callers pass fills as
        # venue strings ("7300.0") and the close reason renders
        # that representation; setup["close_price"] is floated
        # below either way.
        store.require_positive_fill(close_price)
        if realized is not None:
            store.require_finite_realized(realized)
    if realized is None:
        if entry is not None and close_price is not None:
            if venue == "ibkr":
                _conid, mult = ctx.broker_for(
                    {"venue": "ibkr"}).resolve_conid(ctx, setup["symbol"])
                qty = setup.get("size", 1)
                if direction == "long":
                    realized = (float(close_price) - float(entry)) * mult * qty
                else:
                    realized = (float(entry) - float(close_price)) * mult * qty
            else:
                qty = setup.get("size", 0)
                if direction == "long":
                    realized = (float(close_price) - float(entry)) * float(qty)
                else:
                    realized = (float(entry) - float(close_price)) * float(qty)
    if realized is not None and not ctx.dry_run:
        store.require_finite_realized(realized)
    # No W/L/S classification here: the letter is price-based
    # (Tony, Dec 13, 2026; entry vs exit, scratch within +/-0.10%),
    # derived at render time in lib/report.py from the recorded
    # entry/close prices. Net realized P&L below is recorded as its
    # own field and never decides the letter.
    realized_rounded = (round(realized, 2) + 0.0 if realized is not None
                        else None)  # +0.0 normalizes -0.00 to 0.00
    # Persist the closed fields in the setup dict (bug 4): the file is moved
    # to completed/ after this and the main loop saves the dict before
    # moving it, so the fields must be written here. Both venues, exactly
    # as the IBKR close path's completed files show (status, close_price,
    # realized_pnl, closed_at, close_reason). Without this the completed
    # file keeps its old in_trade status and no close record. close_price
    # is stored numeric: the gateway returns average_price as a string
    # ("7212.00"), and the completed files carry a number.
    setup["close_price"] = (float(close_price) if close_price is not None
                            else None)
    setup["realized_pnl"] = realized_rounded
    setup["closed_at"] = ctx.now.astimezone(PT).isoformat()
    if reason is None:
        if new_status == "closed_tp":
            reason = "TP %s filled at %s" % (fmt_num(setup.get("target")),
                                             fmt_num(close_price))
        elif new_status == "closed_manual":
            reason = "Manual close at %s (owner's word)" % fmt_num(
                close_price)
        elif new_status == "closed_exit":
            ex = setup.get("exit") or {}
            reason = "Exit %s (%s) hit at %s" % (fmt_num(ex.get("price")),
                                                 ex.get("timeframe"),
                                                 fmt_num(close_price))
        else:  # closed_other: the stop filled, or the position is gone without
            # the TP or the exit being hit.
            reason = ("Position closed at %s (not the TP or the exit)"
                      % fmt_num(close_price))
    setup["close_reason"] = reason
    # The close is recorded; the write-ahead intent has done its
    # job and never rides into completed/.
    setup.pop("close_intent", None)
    ctx.log("%s: close recorded %s at %s, realized %s: %s"
            % (sid, new_status, fmt_num(close_price),
               realized_rounded, reason))
    report.collect_exit(ctx, setup, close_price, realized_rounded,
                        checker_out, new_status)
    # No event line: the closed block carries Entry / Close / Realized.
    # The main-chat one-liner is kept.
    ctx.main_notes.append("%s closed (%s)" % (sid, new_status))
    return new_status


def manage_partial(ctx, setup):
    """Exit-manage a partial position while the remainder rests
    (Batch E item 16). The setup is still watching; filled_qty
    of it is a live position with TP/SL attached. On an exit
    hit: cancel the resting remainder first (so it cannot fill
    during the close), re-read the position (the remainder may
    have filled up to the cancel; ADR-0032), then cancel the
    TP/SL and close the quantity just read. No hit: advance the
    exit watermark and stay watching. Attribution failure or a
    checker error flags NEEDS AGENT and leaves the remainder
    resting; the TP/SL still protects the partial. IBKR partial
    bracket semantics are unproven live (paused/paper), so an
    IBKR partial with an exit flags NEEDS AGENT instead of
    guessing at leg handling."""
    sid = setup["id"]
    if setup["venue"] != "bitunix":
        reason = ("Partial position exists (filled %s of %s) with "
                  "an exit configured; IBKR partial exit handling "
                  "is unproven, not exit-managing (NEEDS AGENT)"
                  % (setup.get("filled_qty"), setup.get("size")))
        report.collect_error(ctx, setup, reason)
        ctx.error(sid, "partial position exit", reason)
        return "watching"
    try:
        checker_out = checker_runner.run_checker_cached(ctx, sid)
    except Exception as e:
        reason = ("Partial position exists (filled %s of %s); "
                  "feed down, exit not checked; retrying every "
                  "5m until the next poll")
        report.collect_feed_error(
            ctx, setup, setup["venue"],
            reason % (setup.get("filled_qty"), setup.get("size")))
        ctx.error(sid, "partial position exit",
                  "checker error, exit not evaluated: %s "
                  "(NEEDS AGENT)" % e)
        return "watching"
    if checker_out.get("exit_evaluation_incomplete"):
        raise SetupError(str(checker_out["exit_evaluation_incomplete"]))
    brk = ctx.broker_for(setup)
    positions = brk.positions(setup["symbol"])
    mine = store.find_by_position_id(positions,
                                     setup.get("position_id"))
    if mine is None:
        matches = [p for p in positions
                   if brk.position_matches(
                       setup, p, qty=setup.get("filled_qty"))]
        if len(matches) == 1:
            mine = matches[0]
            if mine.get("positionId") is not None:
                setup["position_id"] = str(mine["positionId"])
    if mine is None:
        reason = ("Partial position (filled %s of %s) cannot be "
                  "attributed; exit not evaluated (NEEDS AGENT)"
                  % (setup.get("filled_qty"), setup.get("size")))
        report.collect_error(ctx, setup, reason)
        ctx.error(sid, "partial position exit", reason)
        return "watching"
    if not exit_rules.evaluate_exit(ctx, setup, checker_out,
                                    mine).hit:
        if close_intent(setup) is not None:
            _clear_close_intent(
                ctx, setup,
                "partial position still open on a later run")
        store.set_exit_watermark(setup, checker_out)
        return "watching"
    # Exit fired on the partial: remainder off first, then the
    # TP/SL, then close the quantity the position holds now.
    oid = setup.get("order_id")
    if oid:
        _cancel_remainder(ctx, setup, brk, oid)
        if not ctx.dry_run:
            mine = _reread_partial(ctx, setup, brk, mine)
    qty = mine.get("qty") or setup.get("filled_qty")
    close_oid = _cancel_then_close(
        ctx, setup, brk, mine.get("positionId"), qty,
        remainder_cancelled=bool(oid))
    if ctx.dry_run:
        close_price = checker_out.get("exit_close") \
            or checker_out.get("close")
        return close(ctx, setup, "closed_exit", close_price,
                     checker_out)
    _require_closed(ctx, setup, brk, mine.get("positionId"), close_oid)
    close_price, realized = brk.read_close_fill(ctx, setup, close_oid)
    return close(ctx, setup, "closed_exit", close_price, checker_out,
                 realized=realized)


def _cancel_remainder(ctx, setup, brk, oid):
    """Take a partial's resting remainder off the exchange. Returns
    only when the order is filled or gone; one that filled under the
    cancel counts. Still live or unreadable raises before TP/SL is
    touched. Reads the order itself, not old_order_state, whose
    quantity reconciliation would wedge the exit close."""
    state = placement.require_order_state(
        setup, oid, brk.order_detail(oid))
    if state in ("filled", "gone"):
        return
    try:
        brk.cancel_order(ctx, setup, oid,
                         "exit hit on partial position; "
                         "cancelling remainder")
    except (RuntimeError, SetupError) as e:
        state = placement.require_order_state(
            setup, oid, brk.order_detail(oid))
        if state not in ("filled", "gone"):
            raise SetupError(
                "exit hit on a partial position but its remainder "
                "%s is still live (%s); not closing, TP/SL left in "
                "place (NEEDS AGENT)" % (oid, e))
        ctx.log("%s: remainder %s was already %s when cancelled"
                % (setup["id"], oid, state))


def _reread_partial(ctx, setup, brk, mine):
    """The partial's position after its remainder is off, with a
    usable quantity, or raise before TP/SL is touched."""
    try:
        row = store.find_by_position_id(
            brk.positions(setup["symbol"]), mine.get("positionId"))
        qty = float(row.get("qty")) if row is not None else 0.0
    except (RuntimeError, TypeError, ValueError) as e:
        raise SetupError(
            "exit hit on a partial position but its quantity could "
            "not be re-read after the remainder was cancelled: %s; "
            "not closing (NEEDS AGENT)" % e)
    if not (math.isfinite(qty) and qty > 0):
        raise SetupError(
            "exit hit on a partial position but position %s is gone "
            "after the remainder was cancelled; not closing (NEEDS "
            "AGENT)" % mine.get("positionId"))
    setup["filled_qty"] = qty
    return row


def expire(ctx, setup):
    """max_wait expiry (§4 step 2, W7) for a watching / trigger_retry
    setup: cancel a resting limit or line-limit order through the
    Broker, record the SKIP ("Expired"), and return "expired" (the
    orchestrator archives the setup). An in_trade position past max_wait
    does not auto-close; max_wait ends the watch.

    Fill detection comes first (Batch A item 3): expiry runs before
    the Entry watch, so an order that filled just before max_wait
    would otherwise be cancel-verified against a FILLED status every
    run and wedge in watching with an open unmanaged position. A
    filled order transitions to in_trade (fill recorded, exit
    watermark seeded) through the shared fill detection; a
    cancelled order with a partial fill does the same for the
    filled part (item 5).

    A PARTIAL position (Item 4) is never silently archived: when the
    resting order is partially filled, the remainder is cancelled so it cannot fill
    further, the partial fill is recorded on the setup, the setup is
    flagged NEEDS AGENT (report ERROR + handoff), and it stays
    watching. The partial position is NOT auto-closed (an automatic
    market close of a live position is a consequential action the user
    has not approved)."""
    sid = setup["id"]
    etype = store.entry_type(setup)
    # Batch D: a leftover placement intent with no recorded order
    # may be a live replacement (crash in cancel+place); expiry
    # must not archive under it. Reconcile by clientId first:
    # adopted, the normal expiry logic below runs on the adopted
    # order (cancel it, or in_trade when filled); not found, the
    # expiry proceeds; query failure raises NEEDS AGENT and
    # nothing expires. An adopted market/trigger order fill-checks
    # directly (it is a position, not a resting limit to cancel).
    if placement.placement_intent(setup) is not None \
            and not ctx.dry_run:
        adopted = placement.reconcile_placement_intent(ctx, setup)
        if adopted is not None \
                and getattr(adopted, "filled", False):
            # Filled adoption (order or position): in trade, the
            # fill is recorded; expiry never archives it.
            placement.count_cap_transition(ctx, setup)
            return "in_trade"
        if adopted is not None and etype not in ("limit",
                                                 "line_limit"):
            return placement.check_order_fill(
                ctx, setup, adopted, "limit",
                lambda: checker_runner.run_checker_cached(ctx, sid))
    if etype in ("limit", "line_limit") and setup.get("order_id"):
        brk = ctx.broker_for(setup)
        # Resolves the IBKR account id (as before, even in dry-run);
        # Bitunix has none and makes no call.
        brk.account_id(ctx)
        detail = brk.order_detail(setup["order_id"])
        state = placement.require_order_state(
            setup, setup["order_id"], detail)
        label = "line-limit" if etype == "line_limit" else "limit"
        if state == "filled":
            # The order filled before max_wait elapsed: the setup is
            # in trade, not expired. Shared fill detection records
            # the fill and seeds the exit watermark; the next run
            # manages the position and evaluates the exit.
            return placement.check_order_fill(
                ctx, setup, setup["order_id"], label,
                lambda: checker_runner.run_checker_cached(ctx, sid))
        if state == "gone":
            total = placement.total_filled_qty(setup, detail)
            if total is not None and total > 0:
                # Cancelled after a partial fill: the filled part
                # is a live position (Batch A item 5), not an
                # expiry. Shared fill detection attributes it or
                # flags NEEDS AGENT.
                return placement.check_order_fill(
                    ctx, setup, setup["order_id"], label,
                    lambda: checker_runner.run_checker_cached(ctx, sid))
        if placement.is_partial_fill(detail, setup) \
                or placement.filled_qty_base(setup) > 0:
            # A live partial position exists: cancel the remainder so
            # it cannot fill further, then flag it and keep the setup
            # visible. Do not archive, do not auto-close. A prior
            # partial (filled_qty_base) counts even when this order's
            # own fill is unreadable: known exposure never expires
            # silently.
            # Bracket-leg guard (Dec 16 audit): expiring a partial
            # bracket setup cancels the remainder and leaves
            # full-size legs overshooting the partial. Refuse
            # before cancelling anything; NEEDS AGENT decides.
            placement.require_bracket_safe_cancel(
                setup, "expire the resting limit", partial=True)
            placement.record_partial_fill(ctx, setup, detail)
            if placement.old_order_state(
                    ctx, setup, setup["order_id"]) == "live":
                brk.cancel_order(ctx, setup, setup["order_id"],
                                 "max_wait expiry (partial fill; "
                                 "remainder)")
            reason = ("Partial position exists (filled %s of %s); "
                      "not expiring (NEEDS AGENT)"
                      % (setup.get("filled_qty"), setup.get("size")))
            report.collect_error(ctx, setup, reason)
            ctx.error(sid, "partial position on expiry", reason)
            return "watching"
        # Bracket-leg guard (Dec 16 audit): cancelling only the
        # entry orphans declared/recorded TP/stop legs. Refuse
        # before the cancel; the order stays resting.
        placement.require_bracket_safe_cancel(
            setup, "expire the resting limit")
        if state != "gone":
            brk.cancel_order(ctx, setup, setup["order_id"],
                             "max_wait expiry")
            if placement.filled_after_cancel(
                    ctx, setup, setup["order_id"]) > 0:
                # Filled between the read above and the cancel: a
                # live position, not an expiry (ADR-0032).
                return placement.check_order_fill(
                    ctx, setup, setup["order_id"], label,
                    lambda: checker_runner.run_checker_cached(ctx, sid))
    elif placement.holds_fill(setup):
        # No order rests (a move's cancel worked, its re-place was
        # rejected) but the partial is still open: flagged every run
        # past max_wait, never archived (ADR-0032).
        reason = ("Partial position exists (filled %s of %s); "
                  "not expiring (NEEDS AGENT)"
                  % (setup.get("filled_qty"), setup.get("size")))
        report.collect_error(ctx, setup, reason)
        ctx.error(sid, "partial position on expiry", reason)
        return "watching"
    # SKIP with Reason "Expired": the setup reached a terminal
    # non-entry outcome. No Current is available here (the checker
    # has not run for this setup yet this run), so it is omitted.
    report.collect_skip(ctx, setup, "Expired")
    ctx.main_notes.append("%s expired" % sid)
    return "expired"
