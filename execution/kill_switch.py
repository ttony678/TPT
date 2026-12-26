#!/usr/bin/env python3
"""Close-all kill switch on the owner's word (Dec 25, 2026; ADR-0043).

Manual only, no loss-based trigger (ADR-0003). This is the
multi-position counterpart of execution/close.py (one named setup,
ADR-0024): it cancels every resting entry, closes every open
position at market, and archives every active setup.

  python3 execution/kill_switch.py                 # dry-run listing
  python3 execution/kill_switch.py --confirm "CLOSE ALL"

Dry-run is the default: without the exact confirmation phrase it
reads venue state and lists every active setup, position, resting
entry, and TP/SL leg it would touch, sending and writing nothing.
A wrong phrase refuses. Bitunix only in v1: any active IBKR setup
refuses the whole run loudly before any write (IBKR paused/paper,
bracket close unproven live, same stance as close.py).

Shape (validate everything, then execute, never retry blind):

  with monitor_lock():
      plans, refusals = validate_all()   # files + venue attribution
      if refusals: report refused, write nothing
      if dry_run: report the plan
      for watching/trigger_retry: cancel resting entry, verify no
          fill landed, archive discarded (kill-switch cancelled)
      for in_trade: close like close.py (manual intent, scoped
          TP/SL cancel, exact-qty market close, verify gone, fill
          from history, closed_manual, archive, outbox handoff);
          a manual intent with the position already gone
          reconciles from history, never a second close
      re-read venue: anything left is named, result partial

Fail-closed before any write: an unreadable/invalid setup file, a
duplicate id/position/order, a pending_op/placement intent, a
watching partial fill, or any venue row (position, resting entry,
TP/SL leg) that cannot be attributed to exactly one active setup
refuses the whole run. Resting entries are cancelled before
positions close, so nothing new can fill mid-run. A failure
partway is reported per setup and the rest still execute (the
point is to get flat); no failed or ambiguous step is retried
blind: re-running re-validates from venue state and reconciles a
kept manual intent from history.

Prints one JSON object. Exit 0 closed_all / would_close_all /
nothing_to_do, 1 refused, 2 partial / error.
"""

import argparse
import datetime as dt
import json
import os
import sys

BIN_DIR = os.path.dirname(os.path.abspath(__file__))
if BIN_DIR not in sys.path:
    sys.path.insert(0, BIN_DIR)
import monitor  # noqa: E402  (RunContext; puts lib/ on sys.path)
import paths  # noqa: E402  (lib/paths.py, TPT_HOME resolver)
import atomic  # noqa: E402  (lib/atomic.py)
import close as close_cli  # noqa: E402  (scoped-leg/partial guards)
import placement  # noqa: E402  (lib/placement.py)
import position as position_mgr  # noqa: E402  (lib/position.py)
import runlock  # noqa: E402  (lib/runlock.py)
import setup as store  # noqa: E402  (lib/setup.py)
import setup_mirror  # noqa: E402  (lib/setup_mirror.py)

LOCK_TIMEOUT_SECONDS = 120.0
CONFIRM_PHRASE = "CLOSE ALL"
ACTIVE_STATUSES = ("watching", "trigger_retry", "in_trade")


def _entry(setup, path):
    return {"setup_id": setup.get("id"), "path": path,
            "venue": setup.get("venue"), "symbol": setup.get("symbol"),
            "status_before": setup.get("status"), "action": None,
            "position": None, "resting_entry_order_id": None,
            "tpsl_order_ids": [], "result": None, "error": None,
            "archived_to": None, "close_price": None,
            "realized_pnl": None, "notes": []}


def kill_switch(home=None, confirm=None, dry_run=False, reason=None,
                now=None, brokers=None, lock_dir=None,
                lock_timeout=None):
    """Run (or dry-run) the close-all. Returns (exit_code, report).
    `brokers` (testing only) seeds ctx.brokers with fake Brokers."""
    now = now or dt.datetime.now(dt.timezone.utc)
    reason = (reason or "").strip() or None
    home = os.path.abspath(os.path.expanduser(home)) if home \
        else paths.tpt_home()
    wrong_phrase = confirm is not None and confirm != CONFIRM_PHRASE
    effective_dry = dry_run or confirm != CONFIRM_PHRASE
    out = {"result": None, "dry_run": effective_dry,
           "confirmation_required": CONFIRM_PHRASE,
           "confirmed": confirm == CONFIRM_PHRASE and not dry_run,
           "home": home, "setups": [], "terminal_skipped": [],
           "unattributed": [], "refusals": [], "errors": [],
           "summary": {}, "setup_mirror": None, "log": []}
    mutated = []

    def finish(code, result, ctx=None):
        out["result"] = result
        if ctx is not None:
            out["log"] = list(ctx.log_lines)
        counts = {}
        for e in out["setups"]:
            key = e["result"] or "planned"
            counts[key] = counts.get(key, 0) + 1
        out["summary"] = counts
        out["setup_mirror"] = setup_mirror.refresh_info(
            "kill_switch", setups_root=paths.setups_dir(home=home),
            state_dir=paths.state_dir(home=home), now=now,
            write_marker=bool(mutated) and not effective_dry)
        return code, out

    timeout = LOCK_TIMEOUT_SECONDS if lock_timeout is None \
        else lock_timeout
    lock_dir = lock_dir or paths.state_dir(home=home)
    try:
        os.makedirs(lock_dir, exist_ok=True)
        lock_fd = runlock.acquire(
            lock_dir, timeout=timeout,
            filename=(runlock.DRY_LOCK_FILENAME if effective_dry
                      else runlock.LOCK_FILENAME))
    except (runlock.LockError, OSError) as e:
        out["errors"].append(
            "cannot acquire monitor lock in %s: %s; not running "
            "without the monitor lock" % (lock_dir, e))
        return finish(2, "error")
    if lock_fd is None:
        out["refusals"].append(
            "monitor lock still held after waiting %gs; kill "
            "switch not attempted, retry when the run finishes"
            % timeout)
        return finish(1, "refused")
    try:
        return _locked(home, effective_dry, wrong_phrase, reason,
                       now, brokers, lock_dir, out, mutated, finish)
    finally:
        runlock.release(lock_fd)


def _discover(home, out):
    """Active setup plans + refusals from the files alone."""
    plans = []
    for venue in paths.VENUES:
        venue_dir = paths.setups_dir(venue, home=home)
        if not os.path.isdir(venue_dir):
            continue
        for name in sorted(os.listdir(venue_dir)):
            if not name.endswith(".json"):
                continue
            path = os.path.join(venue_dir, name)
            if not os.path.isfile(path):
                continue
            try:
                setup = store.load_setup(path, validate=False)
            except (OSError, ValueError, store.SetupError) as e:
                out["refusals"].append(
                    "%s unreadable: %s; cannot prove what it "
                    "holds, kill switch refused (NEEDS AGENT)"
                    % (path, str(e)[:300]))
                continue
            setup["id"] = setup.get("id") or name[:-5]
            entry = _entry(setup, path)
            errors = store.validate_setup(setup)
            if errors:
                out["refusals"].append(
                    "%s fails validation (%s); kill switch "
                    "refused (NEEDS AGENT)"
                    % (setup["id"], "; ".join(
                        "%s: %s" % (e["field"], e["error"])
                        for e in errors)))
                entry["result"] = "refused"
                out["setups"].append(entry)
                continue
            if setup.get("venue") != venue:
                out["refusals"].append(
                    "%s declares venue %r but lives in %s/; "
                    "ambiguous, kill switch refused (NEEDS AGENT)"
                    % (setup["id"], setup.get("venue"), venue))
                entry["result"] = "refused"
                out["setups"].append(entry)
                continue
            status = setup.get("status")
            if status in store.TERMINAL_STATUSES:
                out["terminal_skipped"].append(
                    {"setup_id": setup["id"], "status": status,
                     "path": path})
                continue
            if status not in ACTIVE_STATUSES:
                out["refusals"].append(
                    "%s has unknown status %r; kill switch "
                    "refused (NEEDS AGENT)" % (setup["id"], status))
                entry["result"] = "refused"
                out["setups"].append(entry)
                continue
            if venue != "bitunix":
                out["refusals"].append(
                    "%s is an active %s setup (%s); kill switch "
                    "is Bitunix-only in v1 (IBKR paused/paper, "
                    "bracket close unproven live) and refuses "
                    "the whole run rather than closing around "
                    "it (NEEDS AGENT)"
                    % (setup["id"], venue, status))
                entry["result"] = "refused"
                out["setups"].append(entry)
                continue
            dest = os.path.join(venue_dir, "completed", name)
            if os.path.exists(dest):
                out["refusals"].append(
                    "%s already has a completed record at %s; "
                    "archiving would collide, kill switch "
                    "refused (NEEDS AGENT)" % (setup["id"], dest))
                entry["result"] = "refused"
                out["setups"].append(entry)
                continue
            plans.append({"setup": setup, "path": path,
                          "entry": entry, "qty": None,
                          "intent": position_mgr.close_intent(setup)})
            out["setups"].append(entry)
    for field, label in (("id", "setup id"),
                         ("position_id", "position_id"),
                         ("order_id", "order_id")):
        seen = {}
        for plan in plans:
            value = plan["setup"].get(field)
            if not value:
                continue
            if str(value) in seen:
                out["refusals"].append(
                    "duplicate %s %s on %s and %s; attribution "
                    "ambiguous, kill switch refused (NEEDS AGENT)"
                    % (label, value, seen[str(value)],
                       plan["setup"]["id"]))
            seen[str(value)] = plan["setup"]["id"]
    return plans


def _validate_venue(ctx, brk, plans, out):
    """Attribute every venue row to exactly one plan, or refuse.
    Returns False when a venue read failed (error, no writes)."""
    by_pid = {str(p["setup"]["position_id"]): p for p in plans
              if p["setup"].get("position_id")}
    by_oid = {str(p["setup"]["order_id"]): p for p in plans
              if p["setup"].get("order_id")}
    try:
        positions = brk.positions()
        pending_orders = brk.pending_orders()
    except Exception as e:
        out["errors"].append(
            "could not read venue positions/resting orders: %s; "
            "kill switch not attempted (NEEDS AGENT)"
            % str(e)[:300])
        return False
    symbols = {p["setup"]["symbol"] for p in plans}
    for row in positions or []:
        if isinstance(row, dict) and row.get("symbol"):
            symbols.add(row["symbol"])
    for row in pending_orders or []:
        if isinstance(row, dict) and row.get("symbol"):
            symbols.add(row["symbol"])
    tpsl = []
    try:
        seen_legs = {}
        for symbol in sorted(symbols):
            for leg in brk.pending_tpsl(symbol) or []:
                leg_id = str(leg.get("id") or leg.get("orderId")) \
                    if isinstance(leg, dict) else None
                if leg_id and leg_id in seen_legs:
                    if seen_legs[leg_id] != leg:
                        out["refusals"].append(
                            "pending TP/SL row %s reads "
                            "differently per symbol; ambiguous, "
                            "kill switch refused (NEEDS AGENT)"
                            % leg_id)
                    continue
                if leg_id:
                    seen_legs[leg_id] = leg
                tpsl.append(leg)
    except Exception as e:
        out["errors"].append(
            "could not read pending TP/SL: %s; kill switch not "
            "attempted (NEEDS AGENT)" % str(e)[:300])
        return False

    def refuse(msg):
        out["refusals"].append(msg)

    # Positions: each must be one in_trade plan's exact position.
    seen_pids = set()
    for row in positions or []:
        pid = close_cli._row_pid(row)
        plan = by_pid.get(pid) if pid else None
        if plan is None or plan["setup"].get("status") != "in_trade":
            out["unattributed"].append(
                {"kind": "position", "position_id": pid,
                 "symbol": row.get("symbol")
                 if isinstance(row, dict) else None})
            refuse("venue position %s (%s) is not attributed to "
                   "an in_trade setup (a limit that filled "
                   "since the last monitor run reads this way: "
                   "run the monitor once, then retry); kill "
                   "switch refused, nothing closed around it "
                   "(NEEDS AGENT)"
                   % (pid, row.get("symbol")
                      if isinstance(row, dict) else "?"))
            continue
        if pid in seen_pids:
            refuse("two venue positions carry positionId %s; "
                   "ambiguous, kill switch refused (NEEDS AGENT)"
                   % pid)
            continue
        seen_pids.add(pid)
        setup, entry = plan["setup"], plan["entry"]
        row_symbol = row.get("symbol") if isinstance(row, dict) \
            else getattr(row, "symbol", None)
        raw_side = str(row.get("side") or "").upper() \
            if isinstance(row, dict) else ""
        side = getattr(row, "side", None) or {
            "BUY": "long", "SELL": "short"}.get(raw_side)
        qty = close_cli._num(row.get("qty")
                             if isinstance(row, dict)
                             else getattr(row, "qty", None))
        expected = close_cli._num(setup.get("filled_qty")
                                  or setup.get("size"))
        entry["position"] = {"position_id": pid,
                             "symbol": row_symbol, "side": side,
                             "qty": qty}
        if row_symbol != setup["symbol"]:
            refuse("%s venue position is %s, setup is %s; kill "
                   "switch refused (NEEDS AGENT)"
                   % (setup["id"], row_symbol, setup["symbol"]))
        if side != store.direction_of(setup):
            refuse("%s venue position side %r does not match "
                   "setup direction %s; kill switch refused "
                   "(NEEDS AGENT)"
                   % (setup["id"], side, store.direction_of(setup)))
        if qty is None or qty <= 0 or expected is None \
                or abs(qty - expected) > 1e-9:
            refuse("%s venue position qty %r does not match "
                   "setup quantity %r; kill switch refused "
                   "(NEEDS AGENT)"
                   % (setup["id"], qty, expected))
        else:
            plan["qty"] = qty
            size = close_cli._num(setup.get("size"))
            if size is not None and qty < size - 1e-9:
                err = close_cli._check_partial_entry(
                    setup, brk, qty, entry)
                if err:
                    refuse("%s: %s" % (setup["id"], err))

    # Resting entry orders: each must be one watching plan's.
    seen_oids = set()
    for row in pending_orders or []:
        if not isinstance(row, dict) or not row:
            refuse("resting order row %r is malformed; kill "
                   "switch refused (NEEDS AGENT)" % (row,))
            continue
        oid = row.get("orderId") or row.get("id")
        oid = str(oid) if oid else None
        plan = by_oid.get(oid) if oid else None
        if plan is None:
            out["unattributed"].append(
                {"kind": "resting_order", "order_id": oid,
                 "symbol": row.get("symbol")})
            refuse("resting order %s (%s) is not attributed to "
                   "an active setup; kill switch refused, "
                   "nothing cancelled around it (NEEDS AGENT)"
                   % (oid, row.get("symbol")))
            continue
        if oid in seen_oids:
            refuse("two resting order rows carry orderId %s; "
                   "ambiguous, kill switch refused (NEEDS AGENT)"
                   % oid)
            continue
        seen_oids.add(oid)
        setup, entry = plan["setup"], plan["entry"]
        entry["resting_entry_order_id"] = oid
        if row.get("symbol") != setup["symbol"]:
            refuse("%s resting order %s is %s, setup is %s; "
                   "kill switch refused (NEEDS AGENT)"
                   % (setup["id"], oid, row.get("symbol"),
                      setup["symbol"]))
        if setup.get("status") == "in_trade":
            refuse("%s is in_trade but entry order %s still "
                   "rests (partial remainder); let the monitor "
                   "converge it before a kill switch "
                   "(NEEDS AGENT)" % (setup["id"], oid))

    # TP/SL legs: each must scope to one in_trade plan, and each
    # in_trade plan's legs must match its declared bracket.
    legs_by_pid = {}
    for leg in tpsl:
        if not isinstance(leg, dict) or not leg:
            refuse("pending TP/SL row %r is malformed; kill "
                   "switch refused (NEEDS AGENT)" % (leg,))
            continue
        pid = close_cli._row_pid(leg)
        plan = by_pid.get(pid) if pid else None
        if plan is None or plan["setup"].get("status") != "in_trade":
            out["unattributed"].append(
                {"kind": "tpsl", "position_id": pid,
                 "order_id": leg.get("id") or leg.get("orderId")})
            refuse("pending TP/SL row %s carries positionId "
                   "%r, not an in_trade setup's; kill switch "
                   "refused (NEEDS AGENT)"
                   % (leg.get("id") or leg.get("orderId"), pid))
            continue
        legs_by_pid.setdefault(pid, []).append(leg)
        plan["entry"]["tpsl_order_ids"].append(
            str(leg.get("id") or leg.get("orderId")))

    for plan in plans:
        setup, entry = plan["setup"], plan["entry"]
        status = setup.get("status")
        if setup.get("pending_op") is not None \
                or setup.get("placement_intent") is not None:
            refuse("%s carries a pending_op/placement intent; "
                   "let the monitor converge it before a kill "
                   "switch (NEEDS AGENT)" % setup["id"])
        if status == "in_trade":
            entry["action"] = "close_position"
            pid = setup.get("position_id")
            if not pid:
                refuse("%s is in_trade with no position_id "
                       "recorded; cannot attribute a venue "
                       "position (NEEDS AGENT)" % setup["id"])
                continue
            if str(pid) not in seen_pids:
                if plan["intent"] is not None \
                        and plan["intent"].get("kind") == "manual":
                    entry["action"] = "reconcile_manual_close"
                    entry["notes"].append(
                        "position already gone with a manual "
                        "close intent on file; reconcile from "
                        "history, no second close")
                else:
                    refuse("%s position %s not found on the "
                           "venue; it may already be closed, "
                           "the monitor reconciles from history "
                           "next run (NEEDS AGENT if it persists)"
                           % (setup["id"], pid))
                continue
            size = close_cli._num(setup.get("size"))
            filled = close_cli._num(setup.get("filled_qty"))
            if size is not None and filled is not None \
                    and filled > size + 1e-9:
                refuse("%s filled_qty %s is more than size %s; "
                       "kill switch refused (NEEDS AGENT)"
                       % (setup["id"], setup["filled_qty"],
                          setup["size"]))
            legs = legs_by_pid.get(str(pid), [])
            if any(not (leg.get("id") or leg.get("orderId"))
                   for leg in legs):
                refuse("%s has a scoped TP/SL row with no order "
                       "id; it cannot be cancelled, kill switch "
                       "refused (NEEDS AGENT)" % setup["id"])
            # Deliberate difference from close.py: bracket drift
            # or a missing declared leg does not refuse the
            # switch. The legs are scoped to this positionId and
            # the owner wants flat; refusing would strand a
            # possibly naked position (e.g. after a definitive
            # close rejection stripped the legs and cleared the
            # intent) behind a guard meant for discretionary
            # single closes. Drift is noted in the report.
            err = close_cli._check_scoped_legs(
                setup, legs, plan["qty"] or 0,
                allow_missing=False)
            if err:
                entry["notes"].append(
                    "bracket state noted, closing anyway: %s"
                    % err)
        else:
            entry["action"] = "cancel_resting_and_archive"
            if setup.get("position_id") or placement.holds_fill(setup):
                refuse("%s is %s but holds a fill/position "
                       "(filled %r, position_id %r); the next "
                       "monitor run takes it as the trade, kill "
                       "switch refused (NEEDS AGENT)"
                       % (setup["id"], status,
                          setup.get("filled_qty"),
                          setup.get("position_id")))
                continue
            oid = setup.get("order_id")
            if oid and str(oid) not in seen_oids:
                # Recorded entry not resting: prove it is gone
                # with nothing filled before archiving over it.
                try:
                    detail = brk.order_detail(oid)
                    state = placement.require_order_state(
                        setup, oid, detail)
                    filled = placement.total_filled_qty(setup, detail)
                except Exception as e:
                    refuse("%s entry order %s could not be "
                           "read: %s; kill switch refused "
                           "(NEEDS AGENT)"
                           % (setup["id"], oid, str(e)[:300]))
                    continue
                if state != "gone" or filled is None or filled > 0:
                    refuse("%s entry order %s is %s with filled "
                           "%r, not resting and not provably "
                           "gone unfilled; kill switch refused "
                           "(NEEDS AGENT)"
                           % (setup["id"], oid, state, filled))
                else:
                    entry["notes"].append(
                        "entry order %s already gone, nothing "
                        "filled" % oid)
    return True


def _queue_cancel_handoff(lock_dir, setup, old_status, now, home):
    queue_dir = os.path.join(lock_dir, "handoffs")
    os.makedirs(queue_dir, exist_ok=True)
    stamp = now.astimezone(store.PT).strftime("%Y%m%d-%H%M%S")
    queue_path = os.path.join(
        queue_dir, "run-%s-%d-kill.json" % (stamp, os.getpid()))
    n = 2
    while os.path.exists(queue_path):
        queue_path = os.path.join(
            queue_dir, "run-%s-%d-kill-%d.json"
            % (stamp, os.getpid(), n))
        n += 1
    atomic.atomic_write_json(queue_path, {
        "run_time": now.astimezone(store.PT).isoformat(),
        "setup_mirror": setup_mirror.refresh_info(
            "kill_switch", setups_root=paths.setups_dir(home=home),
            state_dir=paths.state_dir(home=home), now=now),
        "report": None,
        "main_notes": ["%s cancelled (kill switch)" % setup["id"]],
        "errors": [],
        "setups_changed": [{
            "setup_id": setup["id"], "old_status": old_status,
            "new_status": "discarded"}],
        "dry_run": False, "dry_run_actions": [],
        "venue_status": {}, "source": "kill_switch"})
    return queue_path


def _execute_watching(ctx, brk, plan, lock_dir, now, reason,
                      mutated, home):
    setup, entry, path = plan["setup"], plan["entry"], plan["path"]
    oid = entry["resting_entry_order_id"]
    if oid:
        brk.cancel_order(ctx, setup, oid, "kill switch")
        mutated.append(setup["id"])
        # A fill can land between the validate read and the
        # cancel; archiving over it would strand a position.
        detail = brk.order_detail(oid)
        filled = placement.total_filled_qty(setup, detail)
        if filled is None or filled > 0:
            raise RuntimeError(
                "entry order %s cancelled but filled %r; a "
                "position may exist, setup NOT archived, let "
                "the monitor take it as the trade (NEEDS AGENT)"
                % (oid, filled))
    old_status = setup["status"]
    setup["status"] = "discarded"
    setup["close_reason"] = "Kill switch cancelled%s" % (
        ": " + reason if reason else "")
    store.save_setup(path, setup, False)
    mutated.append(setup["id"])
    entry["archived_to"] = store.move_to_completed(path, False)
    entry["result"] = "cancelled"
    try:
        store.move_setup_images(path, setup, False, ctx, setup["id"])
        _queue_cancel_handoff(lock_dir, setup, old_status, now,
                              home)
    except Exception as e:
        raise RuntimeError(
            "setup cancelled and archived to %s but the "
            "handoff/images step failed: %s; the cancellation "
            "may not publish without watcher backfill "
            "(NEEDS AGENT)" % (entry["archived_to"],
                               str(e)[:300]))


def _execute_in_trade(ctx, brk, plan, lock_dir, now, reason,
                      mutated):
    setup, entry, path = plan["setup"], plan["entry"], plan["path"]
    pid = setup["position_id"]
    ks_reason = "kill switch%s" % (": " + reason if reason else "")
    if entry["action"] == "reconcile_manual_close":
        try:
            hist = brk.history_positions(setup["symbol"], ctx=ctx,
                                         setup_id=setup["id"])
        except Exception as e:
            entry["result"] = "pending_reconciliation"
            raise RuntimeError(
                "manual close intent on file, position gone, "
                "history read failed: %s; retry later, do not "
                "re-close blind" % str(e)[:300])
        rec = store.find_by_position_id(hist, pid)
        if rec is None:
            entry["result"] = "pending_reconciliation"
            raise RuntimeError(
                "manual close intent on file, position %s gone "
                "but not in history yet (%d rows); retry later, "
                "do not re-close blind" % (pid, len(hist)))
        try:
            fill = store.require_positive_fill(
                rec.get("closePrice"), "history close")
            realized = round(store.require_finite_realized(
                rec.get("realizedPNL"), "history close"), 2)
        except store.SetupError as e:
            entry["result"] = "pending_reconciliation"
            raise RuntimeError(str(e))
        close_reason = ("Manual close at %s (kill switch "
                        "reconciled the manual intent from "
                        "history)" % fill)
    else:
        qty = plan["qty"]
        try:
            close_oid = position_mgr._cancel_then_close(
                ctx, setup, brk, pid, qty, kind="manual",
                reason=ks_reason)
        except Exception as e:
            mutated.append(setup["id"])
            kept = position_mgr.close_intent(setup)
            if kept is not None and kept.get("kind") == "manual":
                entry["result"] = "pending_reconciliation"
            raise RuntimeError(
                "%s; no blind retry, re-run the kill switch or "
                "let the monitor reconcile" % str(e)[:400])
        mutated.append(setup["id"])
        try:
            remaining = brk.positions(setup["symbol"])
        except Exception as e:
            entry["result"] = "pending_reconciliation"
            raise RuntimeError(
                "close order %s submitted but the verify read "
                "failed: %s; intent kept, reconcile from "
                "history, do not re-close blind"
                % (close_oid, str(e)[:300]))
        if any(close_cli._row_pid(p) == str(pid)
               for p in remaining or []):
            entry["result"] = "pending_reconciliation"
            raise RuntimeError(
                "close order %s submitted but position %s still "
                "reads open; intent kept, reconcile from "
                "history, do not re-close blind (NEEDS AGENT)"
                % (close_oid, pid))
        try:
            fill, realized = brk.read_close_fill(ctx, setup,
                                                 close_oid)
        except Exception as e:
            entry["result"] = "pending_reconciliation"
            raise RuntimeError(
                "position %s is gone but the fill read failed: "
                "%s; intent kept, re-run the kill switch or let "
                "the monitor reconcile from history"
                % (pid, str(e)[:300]))
        close_reason = "Manual close at %s (kill switch)%s" % (
            fill, ": " + reason if reason else "")
    holder = {"status": None, "close_price": None,
              "realized_pnl": None, "close_reason": None,
              "archived_to": None, "handoff_queued": None}
    entry["close_price"] = fill
    entry["realized_pnl"] = realized
    try:
        close_cli._record_and_archive(
            ctx, setup, path, lock_dir, now, fill, realized,
            close_reason, holder)
    except Exception as e:
        mutated.append(setup["id"])
        entry["archived_to"] = holder["archived_to"]
        entry["result"] = "closed_unrecorded"
        if holder["archived_to"]:
            aftermath = ("archived to %s but the handoff step "
                         "failed; the exit will not publish "
                         "without watcher backfill"
                         % holder["archived_to"])
        else:
            try:
                on_disk = store.load_setup(
                    path, validate=False).get("status")
            except Exception:
                on_disk = None
            if on_disk in store.TERMINAL_STATUSES:
                aftermath = ("terminal file still at the top "
                             "level; the monitor archives it "
                             "next run but queues no transition, "
                             "so the exit will not publish "
                             "without watcher backfill")
            else:
                aftermath = ("file still %s with the manual "
                             "intent; re-running the kill "
                             "switch or the monitor reconciles "
                             "it from history" % on_disk)
        raise RuntimeError(
            "position %s closed at %s but recording/archiving "
            "failed: %s; %s (NEEDS AGENT)"
            % (pid, fill, str(e)[:300], aftermath))
    mutated.append(setup["id"])
    entry["archived_to"] = holder["archived_to"]
    entry["result"] = "closed"


def _locked(home, effective_dry, wrong_phrase, reason, now,
            brokers, lock_dir, out, mutated, finish):
    plans = _discover(home, out)
    ctx = monitor.RunContext(now, effective_dry)
    ctx.brokers.update(brokers or {})
    ctx.setup_paths = {p["setup"]["id"]: p["path"] for p in plans}
    ctx.ibkr_paused = os.path.exists(
        paths.ignore_ibkr_flag(home=home))
    ctx.bitunix_defaults = {}
    try:
        brk = ctx.broker_for({"venue": "bitunix"})
    except Exception as e:
        out["errors"].append(
            "could not build the Bitunix broker: %s; kill "
            "switch not attempted (NEEDS AGENT)" % str(e)[:300])
        return finish(2, "error", ctx)
    if not _validate_venue(ctx, brk, plans, out):
        return finish(2, "error", ctx)
    if wrong_phrase:
        out["refusals"].append(
            "confirmation phrase must be exactly %r; nothing "
            "sent or written" % CONFIRM_PHRASE)
    if out["refusals"]:
        for plan in plans:
            if plan["entry"]["result"] is None:
                plan["entry"]["result"] = "blocked"
        return finish(1, "refused", ctx)
    if not plans:
        return finish(0, "nothing_to_do", ctx)
    if effective_dry:
        for plan in plans:
            plan["entry"]["result"] = "would_" + (
                "close" if plan["setup"]["status"] == "in_trade"
                else "cancel")
        return finish(0, "would_close_all", ctx)

    # Resting entries first: nothing new fills while positions
    # close. Each setup's failure is named and the rest still run.
    ordered = [p for p in plans
               if p["setup"]["status"] != "in_trade"] + \
              [p for p in plans
               if p["setup"]["status"] == "in_trade"]
    failures = 0
    for plan in ordered:
        entry = plan["entry"]
        try:
            if plan["setup"]["status"] == "in_trade":
                _execute_in_trade(ctx, brk, plan, lock_dir, now,
                                  reason, mutated)
            else:
                _execute_watching(ctx, brk, plan, lock_dir, now,
                                  reason, mutated, home)
        except Exception as e:
            failures += 1
            if entry["result"] is None:
                entry["result"] = "failed"
            entry["error"] = str(e)[:500]
            out["errors"].append("%s: %s" % (entry["setup_id"],
                                              entry["error"]))
    # Final venue proof: anything still open/resting is named.
    try:
        left_positions = brk.positions() or []
        left_orders = brk.pending_orders() or []
        left = ([("position", close_cli._row_pid(r))
                 for r in left_positions]
                + [("resting_order",
                    str(r.get("orderId") or r.get("id")))
                   for r in left_orders if isinstance(r, dict)])
        symbols = {p["setup"]["symbol"] for p in plans}
        for symbol in sorted(symbols):
            for leg in brk.pending_tpsl(symbol) or []:
                if isinstance(leg, dict):
                    item = ("tpsl", str(leg.get("id")
                                        or leg.get("orderId")))
                    if item not in left:
                        left.append(item)
        if left:
            failures += 1
            out["errors"].append(
                "venue still holds %s after the kill switch; "
                "not flat (NEEDS AGENT)"
                % ", ".join("%s %s" % kv for kv in left))
    except Exception as e:
        failures += 1
        out["errors"].append(
            "final venue verify read failed: %s; flatness "
            "unproven (NEEDS AGENT)" % str(e)[:300])
    if failures:
        return finish(2, "partial", ctx)
    return finish(0, "closed_all", ctx)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--confirm", default=None,
                    help="exact phrase %r to execute; without it "
                         "this is a dry-run listing"
                         % CONFIRM_PHRASE)
    ap.add_argument("--dry-run", action="store_true",
                    help="list only, even with --confirm")
    ap.add_argument("--reason", default=None,
                    help="the owner's stated reason, recorded on "
                         "each archived setup")
    ap.add_argument("--tpt-home", default=None,
                    help="TPT_HOME holding setups/ (testing "
                         "only; default env TPT_HOME, else "
                         "~/tpt_user_files)")
    ap.add_argument("--lock-dir", default=None,
                    help="directory holding the monitor run lock "
                         "(testing only; default $TPT_HOME/state)")
    ap.add_argument("--lock-timeout", type=float, default=None,
                    help="seconds to wait for the monitor run "
                         "lock (testing only; default %g)"
                         % LOCK_TIMEOUT_SECONDS)
    ap.add_argument("--now", default=None,
                    help="run as if the time were this ISO "
                         "timestamp (testing)")
    args = ap.parse_args(argv)
    now = store.parse_iso(args.now) if args.now else None
    code, out = kill_switch(
        home=args.tpt_home, confirm=args.confirm,
        dry_run=args.dry_run, reason=args.reason, now=now,
        lock_dir=args.lock_dir, lock_timeout=args.lock_timeout)
    print(json.dumps(out, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
