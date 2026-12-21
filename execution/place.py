#!/usr/bin/env python3
"""Place a limit setup's order at creation (W3, Dec 10, 2026).

A thin CLI over lib/placement.py, mirroring the checker pattern: the
creation flow (Trade Assistant) runs it as a subprocess right after it
writes a limit or line-limit setup file, so the order goes in at
creation instead of on the next monitor run. It runs the exact same
guarded placement the monitor runs (lib/placement.py place: idempotency,
pairing, placement guard, same-direction lockout (adds not supported
yet), position cap, account state with the 5x Cross default, the Broker
call, recording the order id and price, failure counting).

Price source:
  plain limit ("limit_price"): the setup's limit_price.
  line limit ("line_limit"):   the checker's line_limit_price (the
                               checker runs once, here).
The checker runs for both (the guards need the current price, and the
pairing check needs the anchor check), exactly as on a monitor run.

Only a `watching` limit / line-limit setup with no order yet is placed.
Anything else is refused without touching the file: a trigger entry
(line / price / market) places when its trigger fires (the monitor), a
setup with an order already is the monitor's to watch, and IBKR stays
paused while the ignore-ibkr flag exists.

The setup file is written back only when the placement left the setup
`watching` (the order was placed, or a retryable failure was counted),
exactly as the monitor would persist it. A guard that ends the setup
(past target) or an error leaves the file untouched; the monitor's next
run handles it as it always has. Nothing else is written: no run log,
no handoff.

Run lock: placement takes the monitor's run lock
($TPT_HOME/state/monitor.lock, lib/runlock.py) before it reads the setup,
and holds it across the whole read-place-writeback sequence, so it can
never interleave with a monitor run. A monitor run normally takes
seconds, so placement waits for the lock up to a bounded timeout
(LOCK_TIMEOUT_SECONDS) instead of failing instantly. If the timeout
expires, or the lockfile cannot be created, nothing is placed and the
setup file is untouched: the JSON result says so, and the monitor's
next run retries the setup under the plain-limit replacement guards,
as it does for any limit setup with no order_id. Placement never runs
unlocked. Dry-run takes the lock too, matching the monitor.

Usage:
  place.py SETUP_PATH [--dry-run] [--now ISO] [--mock-checker FILE]
           [--mock-venue FILE] [--ignore-ibkr-file PATH]
           [--bitunix-defaults-file PATH] [--lock-dir DIR]
           [--lock-timeout SECONDS]
  --dry-run: place nothing and do not modify the setup file; the
             actions it WOULD take are listed in dry_run_actions.
  --lock-dir / --lock-timeout: run-lock location and wait bound
             (testing only; defaults are $TPT_HOME/state and
             LOCK_TIMEOUT_SECONDS).
  The other flags are the monitor's testing flags (see bin/monitor.py).

Prints one JSON object: setup_id, result (placed | not_placed | refused |
error), status, order_id, price, current, reason, saved, main_notes,
dry_run_actions, log. Exit code 0 when placed (in dry-run: would place),
1 when not placed or refused, 2 on an error.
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
import checker as checker_runner  # noqa: E402  (lib/checker.py)
import health  # noqa: E402  (lib/health.py)
import instrument  # noqa: E402  (lib/instrument.py)
import paths  # noqa: E402  (lib/paths.py, TPT_HOME resolver)
import placement  # noqa: E402  (lib/placement.py)
import runlock  # noqa: E402  (lib/runlock.py, the run lock)
import setup as store  # noqa: E402  (lib/setup.py; `setup` is the setup dict)

CREATION_ENTRY_TYPES = ("limit", "line_limit")

# How long creation placement waits for the monitor run lock before
# declining to place. A monitor run normally takes seconds; 120s also
# covers a slow run (one checker subprocess alone may take up to its
# 120s timeout). Past the bound something is hung, and deferring to
# the monitor's retry path is safer than waiting longer with the user
# in chat. Tests pass a short bound via lock_timeout/--lock-timeout.
LOCK_TIMEOUT_SECONDS = 120.0


def _count_cap_slots(setup_path):
    """Cap slots held next to this setup (the venue's setups dir,
    top level only): in-trade setups plus resting entry orders
    (Batch C item 9), the position-cap baseline as the monitor
    counts it at run start."""
    d = os.path.dirname(os.path.abspath(setup_path))
    n = 0
    for name in sorted(os.listdir(d)):
        if not name.endswith(".json"):
            continue
        try:
            # Cap baseline state scan: read raw, as the monitor does.
            if placement.cap_counted(store.load_setup(
                    os.path.join(d, name), validate=False)):
                n += 1
        except (OSError, ValueError, store.SetupError):
            # Unparseable sibling conservatively occupies a slot
            # (Batch G item 23), as in the monitor baseline.
            n += 1
    return n


_count_in_trade = _count_cap_slots


def place_setup(path, now=None, dry_run=False, checker_mock=None,
                venue_mock=None, ignore_ibkr_file=None,
                bitunix_defaults_file=None, brokers=None,
                lock_dir=None, lock_timeout=None, lock_held=False):
    """Place one setup's limit order at creation. Returns (exit_code,
    result_dict). `brokers` (testing only) seeds ctx.brokers with fake
    Brokers, like the monitor's run-context injection. `lock_dir` /
    `lock_timeout` (testing only) override the run lock's location
    (default $TPT_HOME/state) and wait bound (default
    LOCK_TIMEOUT_SECONDS).

    The monitor run lock is acquired before the setup file is read and
    held across the whole read-place-writeback sequence; it is
    released on every exit path. On lock timeout or an uncreatable
    lockfile, nothing is placed, the setup file is untouched, and the
    result says placement was deferred to the monitor's retry path.
    Placement never runs unlocked, dry-run included. `lock_held`
    is for the create CLI only: it already holds the same run lock
    across validate/write/place, so placement must not re-acquire
    (flock is not re-entrant across fds and would time out against
    itself) or release the caller's lock."""
    now = now or dt.datetime.now(dt.timezone.utc)
    out = {"setup_id": None, "path": path, "dry_run": dry_run,
           "result": None, "status": None, "order_id": None, "price": None,
           "current": None, "reason": None, "saved": False,
           "main_notes": [], "dry_run_actions": [], "log": []}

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
    lock_dir = lock_dir or paths.state_dir()
    if lock_held:
        return _place_setup_locked(
            path, now, dry_run, checker_mock, venue_mock,
            ignore_ibkr_file, bitunix_defaults_file, brokers, out, finish)
    try:
        os.makedirs(lock_dir, exist_ok=True)
        lock_fd = runlock.acquire(
            lock_dir, timeout=timeout,
            filename=(runlock.DRY_LOCK_FILENAME if dry_run
                      else runlock.LOCK_FILENAME))
    except (runlock.LockError, OSError) as e:
        # Fail closed, exactly as the monitor does: no lock, no order.
        out["setup_id"] = os.path.basename(path)[:-5]
        return finish(2, "error",
                      "cannot acquire monitor lock in %s: %s; "
                      "not placing without the monitor lock"
                      % (lock_dir, e))
    if lock_fd is None:
        out["setup_id"] = os.path.basename(path)[:-5]
        return finish(1, "not_placed",
                      "monitor lock still held after waiting %gs; "
                      "placement deferred to the monitor's next run, "
                      "which retries a limit setup with no order_id"
                      % timeout)
    try:
        return _place_setup_locked(
            path, now, dry_run, checker_mock, venue_mock,
            ignore_ibkr_file, bitunix_defaults_file, brokers, out, finish)
    finally:
        runlock.release(lock_fd)


def _place_setup_locked(path, now, dry_run, checker_mock, venue_mock,
                        ignore_ibkr_file, bitunix_defaults_file, brokers,
                        out, finish):
    """The placement itself. Runs only with the run lock held (see
    place_setup); reads the setup, runs the guards, places, and
    writes back exactly as the monitor would persist it."""
    try:
        setup = store.load_setup(path)
    except (OSError, ValueError, store.SetupError) as e:
        return finish(2, "error", "setup file unreadable: %s" % str(e)[:300])
    sid = setup.get("id") or os.path.basename(path)[:-5]
    setup["id"] = sid
    out["setup_id"] = sid
    out["status"] = setup.get("status")
    venue = setup.get("venue")
    if venue not in instrument.KNOWN_VENUES:
        return finish(2, "error", "unrecognized venue: %r" % (venue,))
    try:
        etype = store.entry_type(setup)
    except store.SetupError as e:
        return finish(2, "error", str(e))
    if setup.get("status") != "watching":
        return finish(1, "refused", "status is %r; only a watching setup is "
                      "placed at creation" % (setup.get("status"),))
    if etype not in CREATION_ENTRY_TYPES:
        return finish(1, "refused", "entry type %r places in the "
                      "monitor (trigger entries when the trigger "
                      "fires; market entries on the first evaluating "
                      "run), not at creation" % (etype,))
    if setup.get("order_id"):
        return finish(1, "refused", "setup already has order %s; the monitor "
                      "watches it" % setup["order_id"])
    # Duplicate setup id (Batch G item 23): another active file in
    # either venue dir, or an archived completed/ file, carrying
    # this id means neither places until resolved.
    _own_dir = os.path.dirname(os.path.abspath(path))
    _dirs = [_own_dir]
    # Venue dirs sit at <root>/<venue>/setups (or <root>/<venue>);
    # scan both shapes from the parent and grandparent roots.
    for _base in (os.path.dirname(_own_dir),
                  os.path.dirname(os.path.dirname(_own_dir))):
        for _v in ("bitunix", "ibkr"):
            for _cand in (os.path.join(_base, _v),
                          os.path.join(_base, _v, "setups")):
                if os.path.isdir(_cand) and _cand not in _dirs:
                    _dirs.append(_cand)
    for _d in _dirs:
        for _sub in ("", "completed"):
            _scan = os.path.join(_d, _sub) if _sub else _d
            try:
                _names = sorted(os.listdir(_scan))
            except OSError:
                continue
            for _name in _names:
                if not _name.endswith(".json"):
                    continue
                _p = os.path.join(_scan, _name)
                if os.path.abspath(_p) == os.path.abspath(path):
                    continue
                try:
                    _other_id = store.load_setup(
                        _p, validate=False).get("id")
                except (OSError, ValueError, store.SetupError):
                    _other_id = _name[:-5]
                if _other_id == sid:
                    return finish(
                        1, "refused",
                        "duplicate setup id %s also in %s; neither "
                        "places until resolved (NEEDS AGENT)"
                        % (sid, _p))
    flag_path = ignore_ibkr_file or paths.ignore_ibkr_flag()
    ibkr_paused = os.path.exists(flag_path)
    if venue == "ibkr" and ibkr_paused:
        return finish(1, "refused", "IBKR is paused (ignore-ibkr flag set)")

    ctx = monitor.RunContext(now, dry_run, checker_mock=checker_mock,
                             venue_mock=venue_mock)
    ctx.brokers.update(brokers or {})
    ctx.setup_paths = {sid: path}
    ctx.ibkr_paused = ibkr_paused
    ctx.bitunix_defaults = health.read_bitunix_defaults(
        bitunix_defaults_file or paths.bitunix_defaults_file())
    ctx.venues = {v: health.VenueStatus(instrument.venue_label(v))
                  for v in ("ibkr", "bitunix")}
    ctx.in_trade_count[venue] = _count_cap_slots(path)
    try:
        checker_out = checker_runner.run_checker_cached(ctx, sid)
        if etype == "line_limit":
            if checker_out.get("status") == "error":
                raise store.SetupError("checker error: %s"
                                       % checker_out.get("reason", "?"))
            price = checker_out.get("line_limit_price")
            if price is None:
                raise store.SetupError("checker gave no line_limit_price")
        else:
            price = setup["limit_price"]
        result = placement.place(ctx, setup, checker_out, price=price)
    except store.SetupError as e:
        return finish(2, "error", str(e)[:300], ctx)
    except (RuntimeError, OSError, ValueError, KeyError) as e:
        return finish(2, "error", "%s: %s" % (type(e).__name__, str(e)[:300]),
                      ctx)
    out["status"] = result.status
    out["order_id"] = result.order_id
    out["price"] = result.price
    out["current"] = result.current
    if result.status == "watching":
        # Placed, or a retryable failure counted: persisted exactly as
        # the monitor persists a watching setup (never in dry-run).
        store.save_setup(path, setup, dry_run)
        out["saved"] = not dry_run
    if result.placed:
        return finish(0, "placed", None, ctx)
    items = list(ctx.skipped) + list(ctx.error_items)
    reason = items[0]["reason"] if items else None
    if reason is None and result.status == "in_trade":
        reason = "order/position already exists (idempotency)"
    return finish(1, "not_placed", reason, ctx)


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Place a limit setup's order at creation (W3).")
    ap.add_argument("setup_path", help="the setup JSON file")
    ap.add_argument("--dry-run", action="store_true",
                    help="place nothing and do not modify the setup file")
    ap.add_argument("--now", default=None,
                    help="run as if the time were this ISO timestamp (testing)")
    ap.add_argument("--mock-checker", default=None,
                    help="JSON file mapping setup id -> canned checker output "
                         "(testing only)")
    ap.add_argument("--mock-venue", default=None,
                    help="JSON file mapping 'METHOD path' -> canned venue "
                         "response (testing only)")
    ap.add_argument("--ignore-ibkr-file", default=None,
                    help="path of the IBKR skip flag file (testing only)")
    ap.add_argument("--bitunix-defaults-file", default=None,
                    help="path of the Bitunix leverage defaults file "
                         "(testing only)")
    ap.add_argument("--lock-dir", default=None,
                    help="directory holding the monitor run lock "
                         "(testing only; default $TPT_HOME/state)")
    ap.add_argument("--lock-timeout", type=float, default=None,
                    help="seconds to wait for the monitor run lock "
                         "(testing only; default %g)"
                         % LOCK_TIMEOUT_SECONDS)
    args = ap.parse_args(argv)
    now = store.parse_iso(args.now) if args.now else None
    checker_mock = (monitor.load_mock(args.mock_checker)
                    if args.mock_checker else None)
    venue_mock = monitor.load_mock(args.mock_venue) if args.mock_venue else None
    code, out = place_setup(
        args.setup_path, now=now, dry_run=args.dry_run,
        checker_mock=checker_mock, venue_mock=venue_mock,
        ignore_ibkr_file=args.ignore_ibkr_file,
        bitunix_defaults_file=args.bitunix_defaults_file,
        lock_dir=args.lock_dir, lock_timeout=args.lock_timeout)
    print(json.dumps(out, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
