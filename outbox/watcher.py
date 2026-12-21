"""Watcher: after each monitor run, read the handoff and insert new
entry/exit rows into the outbox.

The monitor stays untouched. This script only reads the monitor's handoff
(last-run.json) and the setup files. It never places orders, never edits
a setup file, and never touches the monitor.

For each entry in the handoff's setups_changed:
- watching (or trigger_retry) -> in_trade: an "entry" message.
- in_trade -> closed_tp / closed_exit / closed_other: an "exit" message.
- anything else (expired, discarded, closed_past_target, trigger_retry):
  no message, no position was opened.

Dedup is in the outbox (UNIQUE setup_id + kind, INSERT OR IGNORE), so
re-running this script on the same handoff inserts nothing new. The
handoff itself is a queue, not a single slot (Batch F item 21): each
monitor run also writes handoffs/run-<...>.json beside last-run.json,
and the watcher drains the queue in order, unlinking each file only
after processing it. A watcher that misses runs therefore loses no
transition; --backfill remains the manual catch-up from setup files.

Run: python3 watcher.py [--dry-run] [--backfill]
  --dry-run prints what would be inserted without writing.
  --backfill scans all setup files (active + completed) and inserts any
    entry/exit message missing from the outbox, for the initial load and
    for catching up after downtime. It is the only mode that does not
    need a handoff.
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from journal import lib
from outbox import config, db

CLOSED_WITH_POSITION = lib.CLOSED_WITH_POSITION


def find_setup(setups_dir, setup_id):
    """Load a setup JSON by id, from the active dir then completed/.
    Falls back to the sibling venue dir (bitunix <-> ibkr) so an
    IBKR transition is not lost as "setup file not found"."""
    dirs = [setups_dir]
    parent, base = os.path.split(os.path.abspath(setups_dir))
    for venue in ("bitunix", "ibkr"):
        if base != venue:
            dirs.append(os.path.join(parent, venue))
    for setups_dir in dirs:
        found = _find_in(setups_dir, setup_id)
        if found is not None:
            return found
    return None


def _find_in(setups_dir, setup_id):
    for sub in ("", "completed"):
        path = os.path.join(setups_dir, sub, setup_id + ".json") if sub \
            else os.path.join(setups_dir, setup_id + ".json")
        if os.path.exists(path):
            with open(path) as f:
                return json.load(f)
    return None


def load_all_setups(setups_dir):
    """All setup dicts, active and completed, keyed by id."""
    out = {}
    for sub in ("", "completed"):
        d = os.path.join(setups_dir, sub) if sub else setups_dir
        if not os.path.isdir(d):
            continue
        for name in sorted(os.listdir(d)):
            if not name.endswith(".json"):
                continue
            path = os.path.join(d, name)
            try:
                with open(path) as f:
                    s = json.load(f)
            except (OSError, ValueError):
                continue
            out[s.get("id", name[:-5])] = s
    return out


def entry_message(setup, run_time):
    """Build the entry message fields for a setup that just entered."""
    return {
        "kind": "entry",
        "setup_id": setup["id"],
        "ticker": lib.base_symbol(setup.get("symbol")),
        "direction": (setup.get("direction") or "").lower(),
        "venue": (setup.get("venue") or "").lower(),
        "entry_price": setup.get("entry_price"),
        "close_price": None,
        "realized_pnl": None,
        "created_at": run_time,
        "reason": lib.entry_reason(setup),
        "body": lib.body_text(lib.build_entry_body(
            setup, lib.read_display_timezone(config.DISPLAY_TIMEZONE))),
    }


def exit_message(setup, run_time):
    """Build the exit message fields for a setup that just closed."""
    return {
        "kind": "exit",
        "setup_id": setup["id"],
        "ticker": lib.base_symbol(setup.get("symbol")),
        "direction": (setup.get("direction") or "").lower(),
        "venue": (setup.get("venue") or "").lower(),
        "entry_price": setup.get("entry_price"),
        "close_price": setup.get("close_price"),
        "realized_pnl": setup.get("realized_pnl"),
        "created_at": setup.get("closed_at") or run_time,
        "reason": lib.exit_reason(setup),
        "body": lib.body_text(lib.build_exit_body(
            setup, lib.read_display_timezone(config.DISPLAY_TIMEZONE))),
    }


def process_transition(conn, setup, old_status, new_status, run_time,
                       channels, dry_run=False):
    """Insert the message for one state transition, or None when the
    transition is not publishable or the row already exists."""
    msg = None
    if new_status == "in_trade" and old_status != "in_trade":
        msg = entry_message(setup, run_time)
    elif new_status in CLOSED_WITH_POSITION and old_status == "in_trade":
        msg = exit_message(setup, run_time)
    if msg is None:
        return None
    if dry_run:
        print("WOULD INSERT %s %s: %s" % (msg["kind"], msg["setup_id"], msg["reason"]))
        return "dry-run"
    return db.insert_message(conn, channels=channels, **msg)


def _process_handoff(handoff, outbox_db, setups_dir, channels,
                     dry_run=False):
    """Insert one handoff's transitions. Returns
    (inserted, skipped, missing): missing counts transitions whose
    setup file could not be found (the caller keeps the queue file
    for a later retry instead of dropping the transition)."""
    if handoff.get("dry_run"):
        print("SKIP: dry-run handoff; nothing published")
        return 0, len(handoff.get("setups_changed") or []), 0
    run_time = handoff.get("run_time")
    changed = handoff.get("setups_changed") or []
    conn = db.connect(outbox_db)
    inserted, skipped, missing = 0, 0, 0
    for ch in changed:
        setup_id = ch.get("setup_id")
        setup = find_setup(setups_dir, setup_id)
        if setup is None:
            print("SKIP %s: setup file not found" % setup_id)
            skipped += 1
            missing += 1
            continue
        res = process_transition(conn, setup, ch.get("old_status"),
                                 ch.get("new_status"), run_time, channels,
                                 dry_run=dry_run)
        if res is None:
            skipped += 1
        else:
            inserted += 1
            if res != "dry-run":
                print("INSERTED %s %s (id %s)"
                      % (ch.get("new_status"), setup_id, res))
    return inserted, skipped, missing


def run(handoff_path, outbox_db, setups_dir, channels, dry_run=False):
    """Drain the per-run handoff queue beside `handoff_path`
    (handoffs/run-*.json, oldest first), unlinking each file only
    after it is processed; with an empty queue, process the
    single handoff file as before. Returns (inserted, skipped).
    Batch E item 12: a dry-run handoff is never published, even if
    pointed at directly."""
    queue_dir = os.path.join(os.path.dirname(
        os.path.abspath(handoff_path)), "handoffs")
    queued = []
    if os.path.isdir(queue_dir):
        queued = [os.path.join(queue_dir, name)
                  for name in sorted(os.listdir(queue_dir))
                  if name.startswith("run-") and name.endswith(".json")]
    if not queued:
        with open(handoff_path) as f:
            handoff = json.load(f)
        inserted, skipped, _missing = _process_handoff(
            handoff, outbox_db, setups_dir, channels, dry_run=dry_run)
        return inserted, skipped
    inserted = skipped = 0
    for path in queued:
        try:
            with open(path) as f:
                handoff = json.load(f)
        except (OSError, ValueError) as e:
            # Keep the file: a transition in it must not be lost
            # silently. Later files still process.
            print("ERROR: unreadable queued handoff %s: %s; kept"
                  % (path, e))
            skipped += 1
            continue
        ins, sk, missing = _process_handoff(
            handoff, outbox_db, setups_dir, channels, dry_run=dry_run)
        inserted += ins
        skipped += sk
        if not dry_run and not missing:
            os.unlink(path)
    return inserted, skipped


def backfill(outbox_db, setups_dir, channels, dry_run=False):
    """Insert any missing entry/exit message for every setup file.

    A setup that entered has entry_price and status in_trade or a closed
    status; a setup that closed with a position has a closed_* status and
    close_price. Never-entered setups (expired, discarded, past target)
    get no message. Idempotent: existing rows are skipped.
    """
    conn = db.connect(outbox_db)
    setups = load_all_setups(setups_dir)
    inserted, skipped = 0, 0
    for setup_id, setup in sorted(setups.items()):
        status = setup.get("status")
        entered = setup.get("entry_price") is not None
        # Entry: the setup entered at some point (in trade now, or closed
        # with a position). The entry time is not recorded in the file, so
        # use the created time as the message time for backfilled rows.
        if entered and status != "watching":
            created = setup.get("created") or ""
            if not db.message_exists(conn, setup_id, "entry"):
                msg = entry_message(setup, created)
                if dry_run:
                    print("WOULD INSERT entry %s" % setup_id)
                else:
                    db.insert_message(conn, channels=channels, **msg)
                    print("INSERTED entry %s" % setup_id)
                inserted += 1
            else:
                skipped += 1
        # Exit: closed with a position.
        if status in CLOSED_WITH_POSITION:
            if not db.message_exists(conn, setup_id, "exit"):
                msg = exit_message(setup, setup.get("closed_at") or "")
                if dry_run:
                    print("WOULD INSERT exit %s" % setup_id)
                else:
                    db.insert_message(conn, channels=channels, **msg)
                    print("INSERTED exit %s" % setup_id)
                inserted += 1
            else:
                skipped += 1
    return inserted, skipped


def default_channels():
    """Channels that have publisher credentials. Delivery rows are created
    only for these, so a pending delivery always has a publisher that can
    send it. An explicit --channels flag (or TPT_CHANNELS) overrides this,
    for testing."""
    from outbox import publishers
    return publishers.configured_channels()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--handoff", default=config.HANDOFF_PATH)
    ap.add_argument("--outbox-db", default=config.OUTBOX_DB)
    ap.add_argument("--setups-dir", default=config.BITUNIX_SETUPS_DIR)
    ap.add_argument("--channels", default=None,
                    help="comma-separated channels for delivery rows; "
                         "default is the channels with credentials")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--backfill", action="store_true",
                    help="scan setup files instead of the handoff")
    args = ap.parse_args(argv)
    if args.channels is not None:
        channels = [c.strip() for c in args.channels.split(",") if c.strip()]
    elif config.CHANNELS:
        channels = config.CHANNELS
    else:
        channels = default_channels()
    if args.backfill:
        inserted, skipped = backfill(args.outbox_db, args.setups_dir,
                                     channels, dry_run=args.dry_run)
    else:
        inserted, skipped = run(args.handoff, args.outbox_db, args.setups_dir,
                                channels, dry_run=args.dry_run)
    print("done: inserted=%d skipped=%d channels=%s" % (
        inserted, skipped, ",".join(channels) or "(none)"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
