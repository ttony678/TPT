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
($TPT_HOME/state/monitor.lock, lib/runlock.py) before it reads the setup,
with the same bounded wait as creation placement, and holds it
across the whole read-validate-execute-writeback sequence. No lock,
no edit: the result says so and nothing is touched. Dry-run takes
the lock too, validates, and reports what would change without
writing or calling the venue.

User-stated plain limit / TP / SL prices tick-round favorable-side
(Tony Dec 20, 2026; lib/instrument.py normalize_stated_prices):
buy-side floors, sell-side ceils, at most one tick, never worse
across the stated level. The edit validates as stated first (so a
classification/state refusal keeps its own reason and no tick
lookup runs for a refused edit), then normalizes the edited
fields and re-validates with the placed prices, so the stored
setup, the pending_op fragments, and the venue move all carry the
placed price and reconcile never drifts. The result reports every
move in price_adjustments and notes (stated -> placed); an unknown
or unreadable tick, or a move over one tick, refuses and asks,
nothing applied. Dry-run normalizes too (a public precision read,
no order call), so the preview shows the placed price apply would
store. Computed line-limit prices and close-based trigger/exit
levels are never tick-rounded here.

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

Chart images attach through repeatable --image <path> /
--image-label "<Tony's words>" / --image-role
creation|entry|close|review flag triples (order pairs them; all
three counts must match), in any status: documentation, never
trading terms, so waiting, in_trade, and terminal setups all
accept them (a completed/ setup's image lands in completed/ beside
its file). The shared ingest (lib/image_ingest.py, same code as
creation) validates source/extension/size/label/role and refuses
duplicates before any field edit or venue action; the copies are
made before the venue step and removed if the venue step or the
save fails, so an invocation is all-or-nothing for images plus
field edits. The one residual: a crash between copy and save can
orphan an image file that references nothing. --set/--unset
images refuses: the file never records a screenshot the CLI did
not copy, and image removal is not built. Decorating a completed
setup (review by --set, images by flag) goes through this CLI;
no direct-write exception remains for setup files or images.

Prints one JSON object: setup_id, result (edited | refused | error),
status, changes [{field, old, new}] (new is the placed price for a
tick-rounded stated price), price_adjustments [{field, stated,
placed, tick}], images (entries attached by
this invocation), reason, saved, pending_op,
notes (each adjustment also as a stated -> placed line),
main_notes, dry_run_actions, log, setup_mirror {source_hash,
generated_at, trigger, refresh_needed, previous_source_hash,
marker_updated} (ADR-0028: the Chart Space Manage mirror refresh
verdict; marker recorded only when this invocation saved, never
on dry-run). Exit code 0 when edited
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
import image_ingest  # noqa: E402  (lib/image_ingest.py, shared ingest)
import instrument  # noqa: E402  (lib/instrument.py)
import paths  # noqa: E402  (lib/paths.py, TPT_HOME resolver)
import runlock  # noqa: E402  (lib/runlock.py, the run lock)
import setup as store  # noqa: E402  (lib/setup.py; `setup` is the setup dict)
import setup_mirror  # noqa: E402  (lib/setup_mirror.py, mirror freshness)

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


def _position_current_price(ctx, setup):
    """Mark price of the setup's open position, or None when it
    cannot be read (fetch failure, position not found, no usable
    price). Bitunix rows carry no markPrice field live; Position
    derives mark from unrealizedPNL/avgOpenPrice/qty/side
    (lib/broker.py). The caller passes None through and
    validation refuses loudly; never an entry-price fallback."""
    try:
        broker = ctx.broker_for(setup)
        rows = broker.positions(setup.get("symbol"), ctx=ctx)
    except Exception:
        return None
    pid = setup.get("position_id")
    for row in rows or []:
        row_pid = getattr(row, "position_id", None)
        if row_pid is None and isinstance(row, dict):
            row_pid = row.get("positionId")
        if pid is not None and str(row_pid) != str(pid):
            continue
        price = getattr(row, "current_price", None)
        if price is None and isinstance(row, dict):
            # Raw-row fallback for IBKR-shaped rows only; Bitunix
            # live rows have no price field to fall back to.
            price = row.get("mktPrice")
        try:
            price = float(price)
        except (TypeError, ValueError):
            return None
        return price if price > 0 else None
    return None


def edit_setup(path, sets, unsets, now=None, dry_run=False,
               venue_mock=None, brokers=None, lock_dir=None,
               lock_timeout=None, images=None,
               quote_precision_fn=None):
    """Edit one setup. `sets` is [(dotted_path, value)], `unsets` is
    [dotted_path], `images` is [{"source", "label", "role"}] to
    attach (the CLI copies the bytes; any status, all-or-nothing
    with the field edits). Returns (exit_code, result_dict).
    `brokers` (testing only) seeds ctx.brokers with fake Brokers,
    like place_setup; `quote_precision_fn` (testing only) fakes
    the Bitunix tick source for stated-price rounding. The run
    lock is acquired before the setup
    file is read and held across the whole sequence; released on
    every path.
    """
    now = now or dt.datetime.now(dt.timezone.utc)
    out = {"setup_id": None, "path": path, "dry_run": dry_run,
           "result": None, "status": None, "changes": [],
           "price_adjustments": [], "images": [],
           "reason": None, "saved": False, "pending_op": None,
           "notes": [], "main_notes": [], "dry_run_actions": [],
           "log": [], "setup_mirror": None}

    def finish(code, result, reason=None, ctx=None):
        out["result"] = result
        if reason is not None:
            out["reason"] = reason
        if ctx is not None:
            out["main_notes"] = list(ctx.main_notes)
            out["dry_run_actions"] = list(ctx.dry_run_actions)
            out["log"] = list(ctx.log_lines)
        # Setup mirror freshness (ADR-0028): the verdict over the
        # active setup files as they stand now. The marker is
        # recorded only when this invocation actually saved
        # (a completed pending_op repair counts, even if the edit
        # then refused; a dry-run never marks). The root derives
        # from the setup path / state dir, never the live home,
        # so a stray path cannot mark the real setups.
        root = setup_mirror.setups_root_for(
            path=path, state_dir=lock_dir)
        if root is None:
            out["setup_mirror"] = setup_mirror.unknown_info(
                "edit",
                "cannot derive setups root from %s; mirror hash "
                "unknown, refresh the Chart Space mirror and "
                "verify by hash" % path, now=now)
        else:
            out["setup_mirror"] = setup_mirror.refresh_info(
                "edit", setups_root=root,
                state_dir=os.path.join(os.path.dirname(root),
                                       "state"),
                now=now,
                write_marker=bool(out["saved"]) and not dry_run)
        return code, out

    timeout = LOCK_TIMEOUT_SECONDS if lock_timeout is None else lock_timeout
    lock_dir = lock_dir or paths.state_dir()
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
        return _edit_setup_locked(path, sets, unsets, images, now,
                                  dry_run, venue_mock, brokers, out,
                                  finish, quote_precision_fn)
    finally:
        runlock.release(lock_fd)


def _edit_setup_locked(path, sets, unsets, images, now, dry_run,
                       venue_mock, brokers, out, finish,
                       quote_precision_fn=None):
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
    ctx.ibkr_paused = os.path.exists(paths.ignore_ibkr_flag())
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

    # Images validate before field edits are applied and before any
    # venue action: a bad image means no field edit and no venue
    # call in this invocation. Duplicates against the recorded
    # entries and destinations beside the file (plus the archive
    # counterpart, so archiving can never collide) refuse loudly;
    # nothing is overwritten or double-recorded.
    dest_dir = os.path.dirname(os.path.abspath(path))
    planned_images = []
    if images:
        existing = setup.get("images")
        if existing is None:
            existing = []
        if not isinstance(existing, list) or not all(
                isinstance(e, dict) for e in existing):
            out["pending_op"] = setup.get("pending_op")
            return finish(
                1, "refused",
                "existing images %r is malformed (not a list of "
                "entries); refusing to append to it (NEEDS AGENT)"
                % (setup.get("images"),), ctx)
        planned_images, image_errors = image_ingest.validate_images(
            images, sid, now, existing=existing,
            existing_dir=dest_dir)
        counterpart = (os.path.dirname(dest_dir)
                       if os.path.basename(dest_dir) == "completed"
                       else os.path.join(dest_dir, "completed"))
        dest_error = image_ingest.destination_error(
            planned_images, (dest_dir, counterpart))
        if dest_error is not None:
            image_errors = image_errors + [dest_error]
        if image_errors:
            out["pending_op"] = setup.get("pending_op")
            return finish(
                1, "refused",
                "invalid image(s); edit not applied, nothing "
                "copied: " + "; ".join(
                    "%s: %s" % (e["field"], e["error"])
                    for e in image_errors), ctx)
    # In-trade stop edits validate against the current price, not
    # entry (Dec 15, 2026: a profit-locking stop sits between the
    # two). Read the position row and derive its mark price
    # (live rows carry no markPrice field); any failure leaves
    # current_price None and apply_edits refuses
    # loudly, never falling back to entry. Dry-run makes no venue
    # calls, so an in-trade stop preview refuses the same way.
    current_price = None
    stop_set = [v for p, v in sets if p.split(".")[0] == "stop"]
    if stop_set and stop_set[0] is not None and not dry_run and (
            setup.get("status") == "in_trade"
            or edit_ops._partially_filled(setup)):
        current_price = _position_current_price(ctx, setup)
    try:
        if sets or unsets or not planned_images:
            new_setup, changes = edit_ops.apply_edits(
                setup, sets, unsets, current_price=current_price)
        else:
            # Image-only attach: no field edits to validate. Any
            # status accepts it (documentation, not trading terms);
            # terminal field restrictions still gate --set/--unset
            # above whenever they are present.
            new_setup, changes = copy.deepcopy(setup), []
    except edit_ops.EditRefused as e:
        out["pending_op"] = setup.get("pending_op")
        return finish(1, "refused", str(e), ctx)
    # Tick-round the edited stated prices (Dec 20, 2026), then
    # re-validate with the placed prices: apply_edits stays pure,
    # the second pass is the same validation the stated values
    # just passed, now against what will actually rest on the
    # venue (a placed SL rounding across entry/current refuses
    # here). Only fields this invocation sets are normalized; an
    # unedited legacy off-tick level is left for its own edit.
    stated_fields = [p for p, _v in sets
                     if p in instrument.STATED_PRICE_FIELDS]
    if stated_fields:
        probe = {"venue": setup.get("venue"),
                 "symbol": setup.get("symbol"),
                 "direction": setup.get("direction")}
        for field in stated_fields:
            probe[field] = new_setup.get(field)
        try:
            adjustments = instrument.normalize_stated_prices(
                probe, fields=stated_fields,
                quote_precision_fn=quote_precision_fn)
        except instrument.StatedPriceError as e:
            out["pending_op"] = setup.get("pending_op")
            return finish(1, "refused",
                          "%s; edit not applied" % e, ctx)
        if adjustments:
            out["price_adjustments"] = adjustments
            for adj in adjustments:
                out["notes"].append(
                    "%s stated %s -> placed %s (tick %s, "
                    "favorable-side rounding; stored setup "
                    "carries the placed price)"
                    % (adj["field"], adj["stated"], adj["placed"],
                       adj["tick"]))
            placed_sets = [
                (p, probe[p] if p in stated_fields else v)
                for p, v in sets]
            try:
                new_setup, changes = edit_ops.apply_edits(
                    setup, placed_sets, unsets,
                    current_price=current_price)
            except edit_ops.EditRefused as e:
                out["pending_op"] = setup.get("pending_op")
                return finish(1, "refused", str(e), ctx)
    if planned_images:
        old_images = copy.deepcopy(setup.get("images") or [])
        entries = [p["entry"] for p in planned_images]
        new_setup["images"] = old_images + entries
        changes.append({"field": "images",
                        "old": old_images or None,
                        "new": copy.deepcopy(new_setup["images"])})
        out["images"] = entries
    out["changes"] = changes
    copied = [False]

    def fail(code, result, reason):
        # All-or-nothing: a refused/failed invocation leaves no
        # image copies behind and records no image entries.
        if copied[0]:
            image_ingest.remove_copied(planned_images, dest_dir)
            copied[0] = False
        out["images"] = []
        return finish(code, result, reason, ctx)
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
        return fail(
            1, "refused",
            "edited setup would be invalid: %s; edit not applied"
            % "; ".join("%s: %s" % (e["field"], e["error"])
                        for e in post_errors))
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
        return fail(1, "refused", str(e))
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
            return fail(
                1, "refused",
                "dry-run cannot preview: an existing pending_op "
                "would be repaired first and may change the "
                "setup; run without --dry-run or let the monitor "
                "converge it, then preview")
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
                return fail(
                    1, "refused",
                    "setup is in_trade with no position_id "
                    "recorded; cannot attribute resting TP/SL "
                    "orders, edit not applied (NEEDS AGENT)")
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
        for planned in planned_images:
            out["notes"].append(
                "WOULD copy image %s -> %s"
                % (planned["source"], os.path.join(
                    dest_dir, planned["entry"]["file"])))
        out["notes"].append(
            "dry-run: nothing written, no venue order calls "
            "(stated prices still tick-round, so the preview "
            "shows the placed price)")
        return finish(0, "edited", None, ctx)

    # Copies land before any venue action or save, so a copy
    # failure is a clean refusal of the whole invocation; every
    # later failure path removes them via fail() / the OSError
    # handler below. A crash between copy and save orphans the
    # copies (they reference nothing; stated residual).
    if planned_images:
        try:
            image_ingest.copy_images(planned_images, dest_dir)
        except OSError as e:
            return fail(
                2, "error",
                "image copy failed: %s; edit not applied, no "
                "venue action taken, copies removed"
                % str(e)[:300])
        copied[0] = True

    try:
        # In-trade TP/SL move (Bitunix): write-ahead, execute, verify,
        # then apply every edit and clear the record in one atomic write.
        if tpsl_changed and venue == "bitunix" and (
                status == "in_trade" or (partial and not setup.get("order_id"))):
            if not setup.get("position_id"):
                return fail(
                    1, "refused",
                    "setup is in_trade with no position_id recorded; "
                    "cannot attribute resting TP/SL orders, edit not "
                    "applied (NEEDS AGENT)")
            desired = edit_ops.tpsl_levels(new_setup)
            # Combined edits (Batch F item 18): every non-TP/SL field
            # edited in this invocation rides the pending_op, so a
            # failed venue step preserves them for repair instead of
            # silently losing them. Absent-in-new_setup roots are
            # unsets. Watermarks ride too when seeding changed them,
            # so an exit edit in the same invocation still applies
            # only to post-edit bars after repair. Images never ride:
            # a failed venue step removes their copies, so repair must
            # not record entries for files that are gone; they append
            # only in the verified final save below.
            also, also_unset = {}, []
            for root in sorted(roots - {"target", "stop", "images"}):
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
                return fail(
                    2, "error",
                    "TP/SL move did not verify: %s; pending_op recorded, "
                    "monitor will converge it next run (NEEDS AGENT); "
                    "image copies removed, no image entries appended"
                    % str(e)[:300])
            if result == "position_gone":
                setup.pop("pending_op", None)
                store.save_setup(path, setup, dry_run)
                out["pending_op"] = None
                return fail(
                    1, "refused",
                    "position is gone on the venue; edit not applied, "
                    "monitor reconciles the close next run; image "
                    "copies removed, no image entries appended")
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

    except OSError as e:
        return fail(
            2, "error",
            "edit failed while saving: %s; image copies removed, "
            "no image entries appended%s"
            % (str(e)[:300],
               "; pending_op recorded, monitor will converge it "
               "next run (NEEDS AGENT)" if out.get("pending_op")
               else "; edit not applied"))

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
    ap.add_argument("--image", action="append", default=[],
                    metavar="PATH",
                    help="chart screenshot to copy next to the setup "
                         "file; repeat per image, paired in order "
                         "with --image-label and --image-role")
    ap.add_argument("--image-label", action="append", default=[],
                    metavar="LABEL",
                    help="Tony's words for the matching --image; "
                         "one per --image, same order, never "
                         "invented")
    ap.add_argument("--image-role", action="append", default=[],
                    metavar="ROLE",
                    help="role for the matching --image: creation, "
                         "entry, close, or review; one per "
                         "--image, same order")
    ap.add_argument("--dry-run", action="store_true",
                    help="validate and report; write nothing, call no venue")
    ap.add_argument("--now", default=None,
                    help="run as if the time were this ISO timestamp "
                         "(testing)")
    ap.add_argument("--mock-venue", default=None,
                    help="JSON file mapping 'METHOD path' -> canned venue "
                         "response (testing only)")
    ap.add_argument("--mock-quote-precision", action="append",
                    default=[], metavar="SYMBOL=DECIMALS",
                    help="canned Bitunix quotePrecision for stated-"
                         "price tick rounding, repeatable "
                         "(testing only)")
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
    args = ap.parse_args(argv)
    def _guard_mirror():
        home = (os.path.abspath(os.path.expanduser(args.tpt_home))
                if args.tpt_home else paths.tpt_home())
        return setup_mirror.refresh_info(
            "edit", setups_root=paths.setups_dir(home=home),
            state_dir=paths.state_dir(home=home))
    # Flag pairing is part of the contract: one label and one role
    # per image, in order. A mismatch refuses loudly; guessing
    # which label or role belongs to which screenshot would
    # mislabel Tony's record.
    if not (len(args.image) == len(args.image_label)
            == len(args.image_role)):
        print(json.dumps({
            "setup_id": os.path.basename(args.setup_path)[:-5],
            "path": args.setup_path, "result": "refused",
            "reason": "--image (%d), --image-label (%d), and "
                      "--image-role (%d) must pair up: one label "
                      "and one role per image, same order; "
                      "nothing applied"
                      % (len(args.image), len(args.image_label),
                         len(args.image_role)),
            "saved": False, "images": [],
            "setup_mirror": _guard_mirror()}, indent=2))
        return 1
    images = [{"source": source, "label": args.image_label[i],
               "role": args.image_role[i]}
              for i, source in enumerate(args.image)]
    # Path restriction (Batch F item 18): the CLI edits only live
    # setup files under $TPT_HOME/setups/<venue>/ (completed/ allowed
    # for terminal decoration: review/note by --set, images by
    # flag). A backup or stray copy elsewhere would diverge
    # silently from the file the monitor trades.
    home = (os.path.abspath(os.path.expanduser(args.tpt_home))
            if args.tpt_home else paths.tpt_home())
    target = os.path.realpath(args.setup_path)
    allowed = [os.path.realpath(paths.setups_dir(venue, home=home))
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
            "reason": "setup path %s is outside $TPT_HOME/setups/"
                      "<venue>/; the edit CLI only edits live setup "
                      "files (completed/ for decoration), never a "
                      "backup or stray copy" % args.setup_path,
            "saved": False,
            "setup_mirror": _guard_mirror()}, indent=2))
        return 1
    now = store.parse_iso(args.now) if args.now else None
    venue_mock = monitor.load_mock(args.mock_venue) if args.mock_venue else None
    try:
        quote_precision_fn = (
            instrument.mock_quote_precision_fn(
                args.mock_quote_precision)
            if args.mock_quote_precision else None)
    except ValueError as e:
        print(json.dumps({
            "setup_id": os.path.basename(args.setup_path)[:-5],
            "path": args.setup_path, "result": "refused",
            "reason": str(e), "saved": False, "images": [],
            "price_adjustments": [],
            "setup_mirror": _guard_mirror()}, indent=2))
        return 1
    code, out = edit_setup(
        args.setup_path, args.set, args.unset, now=now,
        dry_run=args.dry_run, venue_mock=venue_mock,
        lock_dir=args.lock_dir, lock_timeout=args.lock_timeout,
        images=images, quote_precision_fn=quote_precision_fn)
    print(json.dumps(out, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
