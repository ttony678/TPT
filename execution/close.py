#!/usr/bin/env python3
"""Close one live setup at market on the owner's word (Dec 20, 2026).

Market entry has a sanctioned create/place path; manual market exit
did not. Manual closes happened ad hoc (XRP Dec 10 and Dec 14, 2026;
LTC Dec 16; BTC Dec 20 closed 46500, +1.64 USDT, reconciled
closed_other), each time hand-driving broker calls under the lock.
This CLI is the one sanctioned path for closing ONE setup:

  python3 execution/close.py <setup file> [--reason "..."]
  python3 execution/close.py <setup file> --dry-run

It takes the monitor run lock before reading the setup and holds it
across validate, venue close, verify, writeback, and archive.
Bitunix only in v1: IBKR is paused/paper and its bracket close is
unproven live, so an IBKR setup refuses loudly instead of guessing.
The multi-position kill switch (close all / close <venue>, skill
section 8) stays separate and unbuilt; this CLI never closes more
than the one named setup, and never cancels symbol-wide.

Guards, all fail-closed before any venue write: setup validates,
status is in_trade (a watching partial refuses: the next monitor
run cancels the rest and takes it as the trade), a trade smaller
than the setup size has an entry order that is off the exchange and
filled exactly that (ADR-0038), no pending_op or placement
intent, recorded position_id, exactly one venue position with that
id matching symbol, side, and the setup's filled quantity, and the
pending TP/SL rows scoped to that position matching the declared
levels and quantity (unattributed rows refuse: they cannot be told
apart from this position's legs). The opposite hedge leg's rows are
never touched.

Sequence: persist close_intent kind "manual" (refuse if it cannot
persist), cancel the scoped TP/SL, market-close the exact quantity
bound to positionId, verify the position is gone, read fill and
venue realized from history, record closed_manual with the reason,
archive to completed/, and queue the outbox transition handoff so
the exit publishes like a monitor close. A failure after submission
(history lag, writeback) keeps the intent and reports
pending_reconciliation: re-running this CLI, or the next monitor
run, reconciles from history and records closed_manual; no second
close is ever submitted blind. Dry-run reads venue state and reports
the exact actions, sending and writing nothing.

Prints one JSON object, including setup_mirror {source_hash,
generated_at, trigger, refresh_needed, previous_source_hash,
marker_updated} (ADR-0028: the Chart Space Manage mirror refresh
verdict; marker recorded only on a real close mutation, never on
dry-run). Exit 0 closed (or would_close in dry-run),
1 refused, 2 error / pending_reconciliation.
"""

import argparse
import datetime as dt
import json
import math
import os
import sys

BIN_DIR = os.path.dirname(os.path.abspath(__file__))
if BIN_DIR not in sys.path:
    sys.path.insert(0, BIN_DIR)
import monitor  # noqa: E402  (RunContext; puts lib/ on sys.path)
import paths  # noqa: E402  (lib/paths.py, TPT_HOME resolver)
import atomic  # noqa: E402  (lib/atomic.py)
import placement  # noqa: E402  (lib/placement.py)
import position as position_mgr  # noqa: E402  (lib/position.py)
import runlock  # noqa: E402  (lib/runlock.py)
import setup as store  # noqa: E402  (lib/setup.py)
import setup_mirror  # noqa: E402  (lib/setup_mirror.py, mirror freshness)

LOCK_TIMEOUT_SECONDS = 120.0


def _num(value):
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _row_pid(row):
    if isinstance(row, dict):
        pid = row.get("positionId")
    else:
        pid = getattr(row, "position_id", None)
    return None if pid is None or pid == "" else str(pid)


def _queue_transition(lock_dir, setup, now, out_path=None):
    """Queue the in_trade -> closed_manual handoff the outbox watcher
    drains, so a CLI close publishes its exit like a monitor close.
    Deduped downstream by the outbox UNIQUE constraint."""
    queue_dir = os.path.join(lock_dir, "handoffs")
    os.makedirs(queue_dir, exist_ok=True)
    stamp = now.astimezone(store.PT).strftime("%Y%m%d-%H%M%S")
    queue_path = os.path.join(
        queue_dir, "run-%s-%d.json" % (stamp, os.getpid()))
    n = 2
    while os.path.exists(queue_path):
        queue_path = os.path.join(
            queue_dir, "run-%s-%d-%d.json" % (stamp, os.getpid(), n))
        n += 1
    _root = setup_mirror.setups_root_for(
        path=out_path, state_dir=lock_dir)
    _mirror = (setup_mirror.refresh_info(
        "close", setups_root=_root, state_dir=lock_dir, now=now)
        if _root is not None else setup_mirror.unknown_info(
            "close",
            "cannot derive setups root from %s; mirror hash "
            "unknown" % out_path, now=now))
    atomic.atomic_write_json(queue_path, {
        "run_time": now.astimezone(store.PT).isoformat(),
        "setup_mirror": _mirror,
        "report": None,
        "main_notes": ["%s closed (closed_manual)" % setup["id"]],
        "errors": [],
        "setups_changed": [{
            "setup_id": setup["id"],
            "old_status": "in_trade",
            "new_status": "closed_manual",
        }],
        "dry_run": False,
        "dry_run_actions": [],
        "venue_status": {},
        "source": "close_cli",
    })
    return queue_path


def close(path, reason=None, now=None, dry_run=False,
                brokers=None, lock_dir=None, lock_timeout=None):
    """Close one in-trade Bitunix setup at market. Returns
    (exit_code, result_dict). `brokers` (testing only) seeds
    ctx.brokers with fake Brokers, like edit_setup."""
    now = now or dt.datetime.now(dt.timezone.utc)
    reason = (reason or "").strip() or None
    out = {"setup_id": None, "path": path, "dry_run": dry_run,
           "result": None, "status": None, "position_id": None,
           "qty": None, "close_order_id": None, "close_price": None,
           "realized_pnl": None, "close_reason": None,
           "archived_to": None, "handoff_queued": None,
           "actions": [], "reason": None, "notes": [], "log": [],
           "setup_mirror": None}

    def finish(code, result, why=None, ctx=None):
        out["result"] = result
        if why is not None:
            out["reason"] = why
        if ctx is not None:
            out["log"] = list(ctx.log_lines)
        # Setup mirror freshness (ADR-0028): verdict over the
        # active setup files as they stand now (the closed setup
        # archived out of the active set). The marker records
        # only on a real mutation: closed, archived, a close
        # order submitted, or pending_reconciliation (the intent
        # persisted on the file). Dry-run/refusals mark nothing.
        mutated = (not dry_run) and bool(
            out["archived_to"] or out["close_order_id"]
            or result in ("closed", "pending_reconciliation"))
        root = setup_mirror.setups_root_for(
            path=path, state_dir=lock_dir)
        if root is None:
            out["setup_mirror"] = setup_mirror.unknown_info(
                "close",
                "cannot derive setups root from %s; mirror hash "
                "unknown, refresh the Chart Space mirror and "
                "verify by hash" % path, now=now)
        else:
            out["setup_mirror"] = setup_mirror.refresh_info(
                "close", setups_root=root,
                state_dir=os.path.join(os.path.dirname(root),
                                       "state"),
                now=now, write_marker=mutated)
        return code, out

    timeout = LOCK_TIMEOUT_SECONDS if lock_timeout is None else lock_timeout
    lock_dir = lock_dir or paths.state_dir()
    try:
        os.makedirs(lock_dir, exist_ok=True)
        lock_fd = runlock.acquire(lock_dir, timeout=timeout)
    except (runlock.LockError, OSError) as e:
        out["setup_id"] = os.path.basename(path)[:-5]
        return finish(2, "error",
                      "cannot acquire monitor lock in %s: %s; not "
                      "closing without the monitor lock" % (lock_dir, e))
    if lock_fd is None:
        out["setup_id"] = os.path.basename(path)[:-5]
        return finish(1, "refused",
                      "monitor lock still held after waiting %gs; "
                      "close not attempted, retry when the run "
                      "finishes" % timeout)
    try:
        return _close_locked(path, reason, now, dry_run, brokers,
                             lock_dir, out, finish)
    finally:
        runlock.release(lock_fd)


def _record_and_archive(ctx, setup, path, lock_dir, now, fill,
                        realized, close_reason, out):
    """Record closed_manual, save, archive, queue the transition.
    The venue close already happened; a failure here is reported
    with the close facts, never by re-closing."""
    position_mgr.close(ctx, setup, "closed_manual", fill, {},
                       realized=realized, reason=close_reason)
    setup["status"] = "closed_manual"
    out["status"] = "closed_manual"
    out["close_price"] = setup["close_price"]
    out["realized_pnl"] = setup["realized_pnl"]
    out["close_reason"] = setup["close_reason"]
    store.save_setup(path, setup, False)
    dest = store.move_to_completed(path, False)
    out["archived_to"] = dest
    store.move_setup_images(path, setup, False, ctx, setup["id"])
    out["handoff_queued"] = _queue_transition(
        lock_dir, setup, now, out_path=path)


def _close_locked(path, reason, now, dry_run, brokers, lock_dir,
                  out, finish):
    try:
        setup = store.load_setup(path, validate=False)
    except (OSError, ValueError, store.SetupError) as e:
        out["setup_id"] = os.path.basename(path)[:-5]
        return finish(2, "error",
                      "setup file unreadable: %s" % str(e)[:300])
    sid = setup.get("id") or os.path.basename(path)[:-5]
    setup["id"] = sid
    out["setup_id"] = sid
    out["status"] = setup.get("status")
    out["position_id"] = setup.get("position_id")
    errors = store.validate_setup(setup)
    if errors:
        return finish(1, "refused",
                      "setup fails validation (%s); close not "
                      "attempted (NEEDS AGENT)"
                      % "; ".join("%s: %s" % (e["field"], e["error"])
                                  for e in errors))
    if setup.get("venue") != "bitunix":
        return finish(1, "refused",
                      "manual close CLI is Bitunix-only in v1; %s "
                      "setup refused (IBKR paused/paper, bracket "
                      "close unproven live, NEEDS AGENT)"
                      % setup.get("venue"))
    if setup.get("status") != "in_trade":
        return finish(1, "refused",
                      "setup is %s, not in_trade; only a live "
                      "position closes here (the next monitor run takes "
                      "a watching partial as the trade)"
                      % setup.get("status"))
    if setup.get("pending_op") is not None \
            or setup.get("placement_intent") is not None:
        return finish(1, "refused",
                      "setup carries a pending_op/placement intent; "
                      "let the monitor converge it before a manual "
                      "close (NEEDS AGENT)")
    pid = setup.get("position_id")
    if not pid:
        return finish(1, "refused",
                      "no position_id recorded; cannot attribute a "
                      "venue position to this setup (NEEDS AGENT)")
    expected_qty = _num(setup.get("filled_qty") or setup.get("size"))
    if expected_qty is None or expected_qty <= 0:
        return finish(1, "refused",
                      "setup quantity %r is not a positive number; "
                      "close not attempted (NEEDS AGENT)"
                      % (setup.get("filled_qty") or setup.get("size"),))
    size = _num(setup.get("size"))
    if size is not None and expected_qty > size + 1e-9:
        return finish(1, "refused",
                      "filled_qty %s is more than size %s; close not "
                      "attempted (NEEDS AGENT)"
                      % (setup["filled_qty"], setup["size"]))

    ctx = monitor.RunContext(now, dry_run)
    ctx.brokers.update(brokers or {})
    ctx.setup_paths = {sid: path}
    ctx.ibkr_paused = os.path.exists(paths.ignore_ibkr_flag())
    ctx.bitunix_defaults = {}
    brk = ctx.broker_for(setup)
    intent = position_mgr.close_intent(setup)

    try:
        positions = brk.positions(setup["symbol"])
    except Exception as e:
        return finish(2, "error",
                      "could not read %s positions: %s; close not "
                      "attempted (NEEDS AGENT)"
                      % (setup["symbol"], str(e)[:300]), ctx)
    mine = [p for p in positions or [] if _row_pid(p) == str(pid)]
    if len(mine) > 1:
        return finish(1, "refused",
                      "%d venue positions carry positionId %s; "
                      "ambiguous, close not attempted (NEEDS AGENT)"
                      % (len(mine), pid), ctx)
    if not mine:
        if intent is not None and intent.get("kind") == "manual":
            return _reconcile_manual(ctx, setup, path, lock_dir, now,
                                     dry_run, brk, intent, out, finish)
        return finish(1, "refused",
                      "position %s not found on the venue; it may "
                      "already be closed, the monitor reconciles "
                      "from history next run (NEEDS AGENT if it "
                      "persists)" % pid, ctx)
    row = mine[0]
    row_symbol = row.get("symbol") if isinstance(row, dict) \
        else getattr(row, "symbol", None)
    if row_symbol != setup["symbol"]:
        return finish(1, "refused",
                      "venue position %s is %s, setup is %s; close "
                      "not attempted (NEEDS AGENT)"
                      % (pid, row_symbol, setup["symbol"]), ctx)
    raw_side = str(row.get("side") or "").upper() \
        if isinstance(row, dict) else ""
    side = getattr(row, "side", None) or {
        "BUY": "long", "SELL": "short"}.get(raw_side)
    if side != store.direction_of(setup):
        return finish(1, "refused",
                      "venue position %s side %r does not match "
                      "setup direction %s; close not attempted "
                      "(NEEDS AGENT)"
                      % (pid, side, store.direction_of(setup)), ctx)
    qty = _num(row.get("qty") if isinstance(row, dict)
               else getattr(row, "qty", None))
    if qty is None or qty <= 0 or abs(qty - expected_qty) > 1e-9:
        return finish(1, "refused",
                      "venue position %s qty %r does not match "
                      "setup quantity %s; close not attempted "
                      "(NEEDS AGENT)" % (pid, qty, expected_qty), ctx)
    out["qty"] = qty
    if size is not None and expected_qty < size - 1e-9:
        entry_error = _check_partial_entry(setup, brk, expected_qty, out)
        if entry_error:
            return finish(1, "refused", entry_error, ctx)

    try:
        pending = brk.pending_tpsl(setup["symbol"])
    except Exception as e:
        return finish(2, "error",
                      "could not read pending TP/SL for %s: %s; "
                      "close not attempted (NEEDS AGENT)"
                      % (setup["symbol"], str(e)[:300]), ctx)
    scoped, unattributed = [], []
    for leg in pending or []:
        if not isinstance(leg, dict) or not leg:
            return finish(1, "refused",
                          "pending TP/SL row %r is malformed; "
                          "bracket state ambiguous (NEEDS AGENT)"
                          % (leg,), ctx)
        leg_pid = _row_pid(leg)
        if leg_pid is None:
            unattributed.append(leg)
        elif leg_pid == str(pid):
            scoped.append(leg)
    if unattributed:
        return finish(1, "refused",
                      "%d pending TP/SL row(s) carry no positionId; "
                      "cannot tell this position's legs from "
                      "another's (NEEDS AGENT)" % len(unattributed),
                      ctx)
    leg_error = _check_scoped_legs(setup, scoped, qty,
                                   allow_missing=intent is not None)
    if leg_error:
        return finish(1, "refused", leg_error, ctx)
    leg_ids = [str(leg.get("id") or leg.get("orderId"))
               for leg in scoped]
    out["actions"] = (
        ["cancel TP/SL order %s (scoped to position %s)" % (oid, pid)
         for oid in leg_ids]
        + ["market close %s %s bound to positionId %s"
           % (qty, setup["symbol"], pid),
           "verify position %s gone, read fill/realized from history"
           % pid,
           "record closed_manual and archive to completed/"])
    if dry_run:
        out["notes"].append(
            "dry-run: venue state read, nothing sent or written")
        return finish(0, "would_close", None, ctx)

    try:
        close_oid = position_mgr._cancel_then_close(
            ctx, setup, brk, pid, qty, kind="manual", reason=reason)
    except Exception as e:
        kept = position_mgr.close_intent(setup)
        if kept is not None and kept.get("kind") == "manual":
            out["close_order_id"] = kept.get("order_id")
            return finish(2, "pending_reconciliation",
                          "%s; manual close intent kept on file, "
                          "re-run this CLI or let the monitor "
                          "reconcile from history, do not re-close "
                          "blind" % str(e)[:400], ctx)
        return finish(2, "error", str(e)[:500], ctx)
    out["close_order_id"] = str(close_oid)

    try:
        remaining = brk.positions(setup["symbol"])
    except Exception as e:
        return finish(2, "pending_reconciliation",
                      "close order %s submitted but the verify "
                      "read failed: %s; intent kept, reconcile "
                      "from history, do not re-close blind"
                      % (close_oid, str(e)[:300]), ctx)
    if any(_row_pid(p) == str(pid) for p in remaining or []):
        return finish(2, "pending_reconciliation",
                      "close order %s submitted but position %s "
                      "still reads open; intent kept, reconcile "
                      "from history, do not re-close blind "
                      "(NEEDS AGENT)" % (close_oid, pid), ctx)
    try:
        fill, realized = brk.read_close_fill(ctx, setup, close_oid)
    except Exception as e:
        return finish(2, "pending_reconciliation",
                      "position %s is gone but the fill read "
                      "failed: %s; intent kept, re-run this CLI "
                      "or let the monitor reconcile from history"
                      % (pid, str(e)[:400]), ctx)
    close_reason = "Manual close at %s (owner's word)%s" % (
        fill, ": " + reason if reason else "")
    try:
        _record_and_archive(ctx, setup, path, lock_dir, now, fill,
                            realized, close_reason, out)
    except Exception as e:
        return finish(2, "error",
                      "position closed at %s but recording/"
                      "archiving failed: %s; the terminal file "
                      "self-heals into completed/ next monitor "
                      "run (NEEDS AGENT)" % (fill, str(e)[:300]), ctx)
    return finish(0, "closed", None, ctx)


def _check_partial_entry(setup, brk, qty, out):
    """Why a trade smaller than the setup size may not close yet, or
    None. The rest of its entry must be off the exchange, or it could
    fill after the close, and the order must have filled what the
    trade holds (ADR-0038)."""
    oid = setup.get("order_id")
    if not oid:
        out["notes"].append(
            "filled %s of %s, no entry order recorded; the venue "
            "position matches" % (qty, setup["size"]))
        return None
    try:
        detail = brk.order_detail(oid)
        state = placement.require_order_state(setup, oid, detail)
    except (RuntimeError, store.SetupError) as e:
        return ("entry order %s could not be read: %s; close not "
                "attempted (NEEDS AGENT)" % (oid, str(e)[:300]))
    if state not in ("filled", "gone"):
        return ("entry order %s is still %s for the rest of %s; close "
                "not attempted (NEEDS AGENT)" % (oid, state, setup["size"]))
    filled = placement.total_filled_qty(setup, detail)
    if filled is None:
        out["notes"].append(
            "entry order %s no longer reports what it filled; the "
            "venue position matches the recorded %s" % (oid, qty))
    elif abs(filled - qty) > 1e-9:
        return ("entry order %s filled %s but the setup records %s; "
                "close not attempted (NEEDS AGENT)" % (oid, filled, qty))
    return None


def _check_scoped_legs(setup, scoped, qty, allow_missing=False):
    """The scoped TP/SL rows must be exactly the declared legs at
    the declared levels and quantity. A declared leg with no row is
    ambiguous (already stripped, or never rested) and refuses,
    unless a prior close intent is on file: that attempt may have
    stripped it, and the retry must not trap on its own progress."""
    target = _num(setup.get("target"))
    stop = _num(store.stop_of(setup))
    seen = set()
    for leg in scoped:
        oid = leg.get("id") or leg.get("orderId")
        if not oid:
            return ("scoped TP/SL row %r carries no order id; "
                    "bracket state ambiguous (NEEDS AGENT)" % (leg,))
        for kind, price_field, qty_field, declared in (
                ("tp", "tpPrice", "tpQty", target),
                ("sl", "slPrice", "slQty", stop)):
            if leg.get(price_field) is None:
                continue
            seen.add(kind)
            price = _num(leg.get(price_field))
            if declared is None or price is None \
                    or abs(price - declared) > 1e-9:
                return ("scoped %s leg rests at %r, setup declares "
                        "%r; bracket state ambiguous (NEEDS AGENT)"
                        % (kind.upper(), leg.get(price_field),
                           declared))
            leg_qty = _num(leg.get(qty_field))
            if leg_qty is not None and abs(leg_qty - qty) > 1e-9:
                return ("scoped %s leg qty %r does not match "
                        "position qty %s; bracket state ambiguous "
                        "(NEEDS AGENT)"
                        % (kind.upper(), leg.get(qty_field), qty))
    if not allow_missing:
        for kind, declared in (("tp", target), ("sl", stop)):
            if declared is not None and kind not in seen:
                return ("setup declares a %s at %s but no scoped "
                        "pending row rests for this position; "
                        "protection unknown (NEEDS AGENT)"
                        % (kind.upper(), declared))
    return None


def _reconcile_manual(ctx, setup, path, lock_dir, now, dry_run, brk,
                      intent, out, finish):
    """Recovery: a manual intent is on file and the position is
    gone. Record from history; never submit a second close."""
    pid = setup["position_id"]
    out["close_order_id"] = intent.get("order_id")
    out["qty"] = intent.get("qty")
    out["actions"] = [
        "position %s already gone; reconcile the manual close "
        "from history (no second close)" % pid,
        "record closed_manual and archive to completed/"]
    if dry_run:
        out["notes"].append(
            "dry-run: venue state read, nothing sent or written")
        return finish(0, "would_close", None, ctx)
    try:
        hist = brk.history_positions(setup["symbol"], ctx=ctx,
                                     setup_id=setup["id"])
    except Exception as e:
        return finish(2, "pending_reconciliation",
                      "manual close intent on file, position gone, "
                      "history read failed: %s; retry later, do "
                      "not re-close blind" % str(e)[:400], ctx)
    rec = store.find_by_position_id(hist, pid)
    if rec is None:
        return finish(2, "pending_reconciliation",
                      "manual close intent on file, position %s "
                      "gone but not in history yet (%d rows); "
                      "retry later, do not re-close blind"
                      % (pid, len(hist)), ctx)
    try:
        fill = store.require_positive_fill(rec.get("closePrice"),
                                           "history close")
        realized = round(store.require_finite_realized(
            rec.get("realizedPNL"), "history close"), 2)
    except store.SetupError as e:
        return finish(2, "pending_reconciliation", str(e), ctx)
    reason = intent.get("reason")
    close_reason = "Manual close at %s (manual close intent " \
        "reconciled from history)%s" % (
            fill, ": " + reason if reason else "")
    try:
        _record_and_archive(ctx, setup, path, lock_dir, now, fill,
                            realized, close_reason, out)
    except Exception as e:
        return finish(2, "error",
                      "position closed at %s but recording/"
                      "archiving failed: %s (NEEDS AGENT)"
                      % (fill, str(e)[:300]), ctx)
    return finish(0, "closed", None, ctx)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("setup_path")
    ap.add_argument("--reason", default=None,
                    help="the owner's stated reason, recorded in "
                         "the close reason")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--lock-dir", default=None,
                    help="directory holding the monitor run lock "
                         "(testing only; default $TPT_HOME/state)")
    ap.add_argument("--tpt-home", default=None,
                    help="TPT_HOME holding setups/ (testing only; "
                         "default env TPT_HOME, else ~/tpt_user_files)")
    ap.add_argument("--lock-timeout", type=float, default=None,
                    help="seconds to wait for the monitor run lock "
                         "(testing only; default %g)"
                         % LOCK_TIMEOUT_SECONDS)
    ap.add_argument("--now", default=None,
                    help="run as if the time were this ISO timestamp "
                         "(testing)")
    args = ap.parse_args(argv)
    def _guard_mirror():
        home = (os.path.abspath(os.path.expanduser(args.tpt_home))
                if args.tpt_home else paths.tpt_home())
        return setup_mirror.refresh_info(
            "close", setups_root=paths.setups_dir(home=home),
            state_dir=paths.state_dir(home=home))
    # Path restriction, mirroring the edit CLI: only the live
    # Bitunix setup file, never a backup, stray copy, or the
    # completed/ record (a duplicate invocation on the archived
    # file refuses here; nothing closes twice).
    home = (os.path.abspath(os.path.expanduser(args.tpt_home))
            if args.tpt_home else paths.tpt_home())
    target = os.path.realpath(args.setup_path)
    root = os.path.realpath(paths.setups_dir("bitunix", home=home))
    rel = os.path.relpath(target, root)
    parts = rel.split(os.sep)
    if not (len(parts) == 1 and parts[0].endswith(".json")):
        print(json.dumps({
            "setup_id": os.path.basename(target)[:-5],
            "path": args.setup_path, "result": "refused",
            "reason": "setup path %s is outside $TPT_HOME/setups/"
                      "bitunix/; the close CLI only closes the "
                      "live setup file, never a backup or the "
                      "completed/ record" % args.setup_path,
            "setup_mirror": _guard_mirror()},
            indent=2))
        return 1
    now = store.parse_iso(args.now) if args.now else None
    code, out = close(
        args.setup_path, reason=args.reason, now=now,
        dry_run=args.dry_run, lock_dir=args.lock_dir,
        lock_timeout=args.lock_timeout)
    print(json.dumps(out, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
