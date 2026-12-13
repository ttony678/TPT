#!/usr/bin/env python3
"""Edit a live setup through the one sanctioned mutation path
(Dec 11, 2026).

Tony's agent-boundary principle: agents read freely and write their
own artifacts, but mutations of shared runtime state or venue state
go through a CLI that locks, validates, executes, and reports. This
CLI is that path for setup edits. The Trade Assistant never writes a
live setup file directly; it runs:

  python3 execution/edit_setup.py <setup file> --set target=43250
  python3 execution/edit_setup.py <setup file> --set exit.price=50900
  python3 execution/edit_setup.py <setup file> --unset stop

Values parse as JSON (numbers, strings, null, objects), so nested
replacement works: --set exit={"price":50900,"timeframe":"1d"} and
--set exit.price=50900 are both valid. Field classification,
state rules, and shape validation live in lib/edit.py: monitor-owned
fields (status, order ids, watermarks, pending_op, ...) and identity
fields (id, symbol, venue, direction, timeframe, entry type, ...)
are refused with nothing applied.

Run lock: the edit takes the monitor's run lock
(data/state/monitor.lock, lib/runlock.py) before it reads the setup,
with the same bounded wait as creation placement, and holds it
across the whole read-validate-execute-writeback sequence. No lock,
no edit: the result says so and nothing is touched. Dry-run takes
the lock too, validates, and reports what would change without
writing or calling the venue.

Venue execution: target/stop edits move the resting orders, never
just the file.
  - in_trade (Bitunix): write-ahead pending_op in the setup file,
    cancel resting TP/SL, place new, verify by re-reading pending
    TPSL, then update the file and clear pending_op. A crash or a
    failed verification leaves pending_op for the monitor's next
    run to converge; success is never reported unverified.
  - waiting with a resting entry order: the order carries the old
    TP/SL attached, so the edit records a pending_op and the monitor
    re-places the entry at the same price with the new TP/SL (or
    reconciles the position if it filled first). A limit_price edit
    on a resting plain limit likewise records a pending_op move:
    "move my limit", executed by the monitor under the replacement
    guards on its next run.
  - waiting with no order: file-only, applied at entry.
  - IBKR with a resting order or open position: target/stop edits
    are refused (paused, paper, bracket moves unproven live).

An existing pending_op is repaired first (same convergence the
monitor runs), and the repair is persisted before the new edit is
validated, so a refused edit never loses a completed repair.

Prints one JSON object: setup_id, result (edited | refused | error),
status, changes [{field, old, new}], reason, saved, pending_op,
notes, main_notes, dry_run_actions, log. Exit code 0 when edited
(in dry-run: would edit), 1 when refused, 2 on an error.
"""

import argparse
import copy
import datetime as dt
import json
import os
import sys

BIN_DIR = os.path.dirname(os.path.abspath(__file__))
if BIN_DIR not in sys.path:
    sys.path.insert(0, BIN_DIR)
import monitor  # noqa: E402  (RunContext; puts lib/ on sys.path)
import edit as edit_ops  # noqa: E402  (lib/edit.py)
import instrument  # noqa: E402  (lib/instrument.py)
import runlock  # noqa: E402  (lib/runlock.py, the run lock)
import setup as store  # noqa: E402  (lib/setup.py; `setup` is the setup dict)

# Same bound and reasoning as creation placement (place.py): a monitor
# run normally takes seconds; 120s covers a slow run. Past the bound
# the edit declines rather than waiting longer with the user in chat.
LOCK_TIMEOUT_SECONDS = 120.0


def _fragment(setup):
    """The target/stop fragment of a setup dict for pending_op
    from/to: only present keys, so repair can distinguish "remove"
    from "set to null"."""
    return {f: copy.deepcopy(setup[f])
            for f in ("target", "stop") if f in setup}


def edit_setup(path, sets, unsets, now=None, dry_run=False,
               venue_mock=None, brokers=None, lock_dir=None,
               lock_timeout=None):
    """Edit one setup. `sets` is [(dotted_path, value)], `unsets` is
    [dotted_path]. Returns (exit_code, result_dict). `brokers`
    (testing only) seeds ctx.brokers with fake Brokers, like
    place_setup. The run lock is acquired before the setup file is
    read and held across the whole sequence; released on every path.
    """
    now = now or dt.datetime.now(dt.timezone.utc)
    out = {"setup_id": None, "path": path, "dry_run": dry_run,
           "result": None, "status": None, "changes": [],
           "reason": None, "saved": False, "pending_op": None,
           "notes": [], "main_notes": [], "dry_run_actions": [],
           "log": []}

    def finish(code, result, reason=None, ctx=None):
        out["result"] = result
        if reason is not None:
            out["reason"] = reason
        if ctx is not None:
            out["main_notes"] = list(ctx.main_notes)
            out["dry_run_actions"] = list(ctx.dry_run_actions)
            out["log"] = list(ctx.log_lines)
        return code, out

    timeout = LOCK_TIMEOUT_SECONDS if lock_timeout is None else lock_timeout
    lock_dir = lock_dir or monitor.DEFAULT_HIDDEN
    try:
        os.makedirs(lock_dir, exist_ok=True)
        lock_fd = runlock.acquire(
            lock_dir, timeout=timeout,
            filename=(runlock.DRY_LOCK_FILENAME if dry_run
                      else runlock.LOCK_FILENAME))
    except (runlock.LockError, OSError) as e:
        out["setup_id"] = os.path.basename(path)[:-5]
        return finish(2, "error",
                      "cannot acquire monitor lock in %s: %s; "
                      "not editing without the monitor lock"
                      % (lock_dir, e))
    if lock_fd is None:
        out["setup_id"] = os.path.basename(path)[:-5]
        return finish(1, "refused",
                      "monitor lock still held after waiting %gs; "
                      "edit not applied, retry when the run finishes"
                      % timeout)
    try:
        return _edit_setup_locked(path, sets, unsets, now, dry_run,
                                  venue_mock, brokers, out, finish)
    finally:
        runlock.release(lock_fd)


def _edit_setup_locked(path, sets, unsets, now, dry_run, venue_mock,
                       brokers, out, finish):
    """The edit itself. Runs only with the run lock held."""
    # Load unvalidated: this CLI is the repair path for a file that
    # fails schema validation (audit item 6). The edited result must
    # validate before anything is saved or executed (below), so an
    # invalid file can be fixed here but never traded or worsened.
    try:
        setup = store.load_setup(path, validate=False)
    except (OSError, ValueError, store.SetupError) as e:
        return finish(2, "error", "setup file unreadable: %s" % str(e)[:300])
    sid = setup.get("id") or os.path.basename(path)[:-5]
    setup["id"] = sid
    pre_errors = store.validate_setup(setup)
    out["setup_id"] = sid
    out["status"] = setup.get("status")
    if setup.get("venue") not in instrument.KNOWN_VENUES:
        return finish(2, "error",
                      "unrecognized venue: %r" % (setup.get("venue"),))
    if setup.get("status") not in store.KNOWN_STATUSES:
        return finish(2, "error",
                      "unrecognized status: %r" % (setup.get("status"),))

    ctx = monitor.RunContext(now, dry_run, venue_mock=venue_mock)
    ctx.brokers.update(brokers or {})
    ctx.setup_paths = {sid: path}
    ctx.ibkr_paused = os.path.exists(monitor.IGNORE_IBKR_FLAG)
    ctx.bitunix_defaults = {}

    # Repair an existing write-ahead record first, and persist the
    # repair before validating the new edit: a refused edit must
    # never lose a completed repair. An invalid setup is not
    # repaired (no venue execution on a file that fails validation,
    # matching the monitor, which flags it and never trades it);
    # fixing the file here unblocks repair on the next run/edit.
    if pre_errors and setup.get("pending_op") is not None:
        out["notes"].append(
            "setup fails validation (%s); pending_op repair deferred "
            "until the file is fixed"
            % "; ".join(e["field"] for e in pre_errors))
    if setup.get("pending_op") is not None and not dry_run \
            and not pre_errors:
        try:
            override = edit_ops.repair_pending_op(ctx, setup)
        except (store.SetupError, RuntimeError, OSError) as e:
            out["pending_op"] = setup.get("pending_op")
            return finish(
                2, "error",
                "existing pending_op could not be repaired: %s; edit "
                "not applied, monitor will retry (NEEDS AGENT)"
                % str(e)[:300], ctx)
        if override is not None and override != setup.get("status"):
            setup["status"] = override
        store.save_setup(path, setup, dry_run)
        out["saved"] = True
        out["status"] = setup.get("status")
        out["notes"].append("repaired existing pending_op first")

    try:
        new_setup, changes = edit_ops.apply_edits(setup, sets, unsets)
    except edit_ops.EditRefused as e:
        out["pending_op"] = setup.get("pending_op")
        return finish(1, "refused", str(e), ctx)
    out["changes"] = changes
    roots = {c["field"].split(".")[0] for c in changes}
    # The edited result must pass schema validation (audit item 6):
    # an edit may repair an invalid file, never leave one invalid
    # or make a valid one invalid. Terminal decoration (review,
    # images, note on a closed setup) is exempt: the record is
    # history, nothing trades on it, and legacy closed files may
    # predate required fields.
    post_errors = store.validate_setup(new_setup)
    terminal_decoration = (
        setup.get("status") in store.TERMINAL_STATUSES
        and roots <= edit_ops.TERMINAL_EDITABLE_FIELDS)
    if post_errors and not terminal_decoration:
        out["pending_op"] = setup.get("pending_op")
        return finish(
            1, "refused",
            "edited setup would be invalid: %s; edit not applied"
            % "; ".join("%s: %s" % (e["field"], e["error"])
                        for e in post_errors), ctx)
    if pre_errors and not post_errors:
        out["notes"].append("edit repaired an invalid setup file")
    # Batch C item 8: seed exit/trigger watermarks on the edited
    # setup so a new close-based level applies only to bars closing
    # after this edit, never to a bar that already closed. Seeded
    # on new_setup, so every save path below (TP/SL move, resting
    # pending_op, plain file edit) persists it with the level.
    try:
        out["notes"].extend(edit_ops.seed_edit_watermarks(
            setup, new_setup, roots, now))
    except edit_ops.EditRefused as e:
        out["pending_op"] = setup.get("pending_op")
        return finish(1, "refused", str(e), ctx)
    status = setup.get("status")
    venue = setup.get("venue")
    tpsl_changed = bool(roots & {"target", "stop"}) and (
        edit_ops.tpsl_levels(setup) != edit_ops.tpsl_levels(new_setup))
    limit_changed = "limit_price" in roots and (
        setup.get("limit_price") != new_setup.get("limit_price"))

    # A partially filled setup (watching, remainder resting or
    # gone) holds a live position whose TP/SL must move with the
    # edit, exactly like in_trade (Batch F item 18).
    partial = edit_ops._partially_filled(setup)
    if dry_run:
        # Preview must match apply, or refuse what it cannot
        # model (Batch H P2). An existing pending_op is repaired
        # before the edit on the real path, and the repair can
        # change status/levels or fail; a dry-run that skipped
        # it silently previewed an edit against state that will
        # not exist. Refuse the preview instead.
        if setup.get("pending_op") is not None and not pre_errors:
            out["pending_op"] = setup.get("pending_op")
            return finish(
                1, "refused",
                "dry-run cannot preview: an existing pending_op "
                "would be repaired first and may change the "
                "setup; run without --dry-run or let the monitor "
                "converge it, then preview", ctx)
        if setup.get("pending_op") is not None and pre_errors:
            out["notes"].append(
                "pending_op repair deferred until the file "
                "validates, as on the real path")
        # Mirror the real branches exactly: in-trade (or partial
        # with no resting remainder) TP/SL move executes now;
        # a resting order (partial included) records pending_op
        # for the monitor; neither is a plain file edit.
        if tpsl_changed and venue == "bitunix" and (
                status == "in_trade"
                or (partial and not setup.get("order_id"))):
            if not setup.get("position_id"):
                return finish(
                    1, "refused",
                    "setup is in_trade with no position_id "
                    "recorded; cannot attribute resting TP/SL "
                    "orders, edit not applied (NEEDS AGENT)", ctx)
            desired = edit_ops.tpsl_levels(new_setup)
            ctx.would(sid, "move TP/SL to target %s stop %s "
                           "(pending_op, cancel, place, verify; "
                           "refused if the position is gone)"
                      % desired)
        elif setup.get("order_id") and status in (
                "watching", "trigger_retry") and limit_changed:
            ctx.would(sid, "record pending_op move_limit to %s; "
                           "monitor moves the resting order next "
                           "run" % new_setup.get("limit_price"))
        elif setup.get("order_id") and status in (
                "watching", "trigger_retry") and tpsl_changed:
            ctx.would(sid, "record pending_op replace_entry; "
                           "monitor re-places the resting entry "
                           "order with the new TP/SL next run")
        out["notes"].append("dry-run: nothing written, no venue calls")
        return finish(0, "edited", None, ctx)

    # In-trade TP/SL move (Bitunix): write-ahead, execute, verify,
    # then apply every edit and clear the record in one atomic write.
    if tpsl_changed and venue == "bitunix" and (
            status == "in_trade" or (partial and not setup.get("order_id"))):
        if not setup.get("position_id"):
            return finish(
                1, "refused",
                "setup is in_trade with no position_id recorded; "
                "cannot attribute resting TP/SL orders, edit not "
                "applied (NEEDS AGENT)", ctx)
        desired = edit_ops.tpsl_levels(new_setup)
        # Combined edits (Batch F item 18): every non-TP/SL field
        # edited in this invocation rides the pending_op, so a
        # failed venue step preserves them for repair instead of
        # silently losing them. Absent-in-new_setup roots are
        # unsets. Watermarks ride too when seeding changed them,
        # so an exit edit in the same invocation still applies
        # only to post-edit bars after repair.
        also, also_unset = {}, []
        for root in sorted(roots - {"target", "stop"}):
            if root in new_setup:
                also[root] = copy.deepcopy(new_setup[root])
            else:
                also[root] = None
                also_unset.append(root)
        if new_setup.get("watermarks") != setup.get("watermarks"):
            also["watermarks"] = copy.deepcopy(
                new_setup.get("watermarks"))
        setup["pending_op"] = {
            "kind": "tpsl",
            "from": _fragment(setup),
            "to": _fragment(new_setup),
            "recorded_at": now.astimezone(store.PT).isoformat(),
        }
        if also:
            setup["pending_op"]["also"] = also
            if also_unset:
                setup["pending_op"]["also_unset"] = also_unset
        store.save_setup(path, setup, dry_run)
        out["saved"] = True
        out["pending_op"] = setup["pending_op"]
        try:
            result = edit_ops.reconcile_tpsl(ctx, setup, desired[0],
                                             desired[1])
        except (store.SetupError, RuntimeError, OSError) as e:
            return finish(
                2, "error",
                "TP/SL move did not verify: %s; pending_op recorded, "
                "monitor will converge it next run (NEEDS AGENT)"
                % str(e)[:300], ctx)
        if result == "position_gone":
            setup.pop("pending_op", None)
            store.save_setup(path, setup, dry_run)
            out["pending_op"] = None
            return finish(
                1, "refused",
                "position is gone on the venue; edit not applied, "
                "monitor reconciles the close next run", ctx)
        new_setup.pop("pending_op", None)
        store.save_setup(path, new_setup, dry_run)
        out["saved"] = True
        out["pending_op"] = None
        out["notes"].append(
            "TP/SL moved on the venue and verified by re-read "
            "(target %s, stop %s)" % desired)
        return finish(0, "edited", None, ctx)

    # Resting entry order: record write-ahead intent with the edit in
    # one atomic write; the monitor executes the move/re-place under
    # the replacement guards on its next run.
    if setup.get("order_id") and status in ("watching", "trigger_retry"):
        if limit_changed:
            new_setup["pending_op"] = {
                "kind": "move_limit",
                "from": setup.get("limit_price"),
                "to": new_setup.get("limit_price"),
                "recorded_at": now.astimezone(store.PT).isoformat(),
            }
            out["notes"].append(
                "limit_price edited; monitor moves the resting order "
                "to %s next run (move my limit)"
                % new_setup.get("limit_price"))
        elif tpsl_changed:
            new_setup["pending_op"] = {
                "kind": "replace_entry",
                "from": _fragment(setup),
                "to": _fragment(new_setup),
                "recorded_at": now.astimezone(store.PT).isoformat(),
            }
            out["notes"].append(
                "target/stop edited; monitor re-places the resting "
                "entry order with the new TP/SL next run")
    if "exit" in roots:
        out["notes"].append(
            "exit edit applies only to bars closing after the change "
            "(watermark semantics)")
    if roots & {"line", "trigger_price"} \
            and status in ("watching", "trigger_retry"):
        out["notes"].append(
            "trigger edit applies only to bars closing after the "
            "change (watermark semantics)")
    if roots & {"line", "line_limit"}:
        out["notes"].append(
            "line edit shape-validated only; the pairing guard "
            "re-verifies anchors at placement")
    store.save_setup(path, new_setup, dry_run)
    out["saved"] = True
    out["pending_op"] = new_setup.get("pending_op")
    return finish(0, "edited", None, ctx)


def _parse_set(text):
    if "=" not in text:
        raise argparse.ArgumentTypeError(
            "--set needs <dotted.path>=<json-value>, got %r" % text)
    path, raw = text.split("=", 1)
    path = path.strip()
    if not path:
        raise argparse.ArgumentTypeError("--set path is empty: %r" % text)
    try:
        value = json.loads(raw)
    except ValueError:
        # A bare word is a string value (e.g. --set category=thesis,
        # --set stop=none); anything JSON-shaped must parse as JSON.
        if raw[:1] in "{[\"0123456789-":
            raise argparse.ArgumentTypeError(
                "--set %s: value is not valid JSON: %r" % (path, raw))
        value = raw
    return path, value


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Edit a live setup through the sanctioned "
                    "mutation path (lock, validate, execute, report).")
    ap.add_argument("setup_path", help="the setup JSON file")
    ap.add_argument("--set", action="append", default=[], type=_parse_set,
                    metavar="PATH=JSON",
                    help="set a field, e.g. --set target=43250 or "
                         "--set exit.price=50900 (repeatable)")
    ap.add_argument("--unset", action="append", default=[],
                    metavar="PATH",
                    help="remove a field, e.g. --unset stop (repeatable)")
    ap.add_argument("--dry-run", action="store_true",
                    help="validate and report; write nothing, call no venue")
    ap.add_argument("--now", default=None,
                    help="run as if the time were this ISO timestamp "
                         "(testing)")
    ap.add_argument("--mock-venue", default=None,
                    help="JSON file mapping 'METHOD path' -> canned venue "
                         "response (testing only)")
    ap.add_argument("--lock-dir", default=None,
                    help="directory holding the monitor run lock "
                         "(testing only; default data/state)")
    ap.add_argument("--repo-root", default=None,
                    help="repo root holding data/setups (testing only)")
    ap.add_argument("--lock-timeout", type=float, default=None,
                    help="seconds to wait for the monitor run lock "
                         "(testing only; default %g)"
                         % LOCK_TIMEOUT_SECONDS)
    args = ap.parse_args(argv)
    # Path restriction (Batch F item 18): the CLI edits only live
    # setup files under data/setups/<venue>/ (completed/ allowed
    # for terminal decoration, which apply_edits restricts to
    # review/images/note). A backup or stray copy elsewhere would
    # diverge silently from the file the monitor trades.
    repo_root = args.repo_root or os.path.dirname(BIN_DIR)
    target = os.path.realpath(args.setup_path)
    allowed = [os.path.join(repo_root, "data", "setups", venue)
               for venue in ("bitunix", "ibkr")]
    def _under(path, root):
        rel = os.path.relpath(path, root)
        parts = rel.split(os.sep)
        return (len(parts) == 1 and parts[0].endswith(".json")) or (
            len(parts) == 2 and parts[0] == "completed"
            and parts[1].endswith(".json"))
    if not any(_under(target, root) for root in allowed):
        print(json.dumps({
            "setup_id": os.path.basename(target)[:-5],
            "path": args.setup_path, "result": "refused",
            "reason": "setup path %s is outside data/setups/"
                      "<venue>/; the edit CLI only edits live setup "
                      "files (completed/ for decoration), never a "
                      "backup or stray copy" % args.setup_path,
            "saved": False}, indent=2))
        return 1
    now = store.parse_iso(args.now) if args.now else None
    venue_mock = monitor.load_mock(args.mock_venue) if args.mock_venue else None
    code, out = edit_setup(
        args.setup_path, args.set, args.unset, now=now,
        dry_run=args.dry_run, venue_mock=venue_mock,
        lock_dir=args.lock_dir, lock_timeout=args.lock_timeout)
    print(json.dumps(out, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
