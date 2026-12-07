"""Digest job: at 20:00 PT, insert a holdings row into the outbox, but
only when at least one position is actually open.

This is not the 20:01 monitor heartbeat; the heartbeat stays in the
monitor chat. The digest lists the holding positions only, with entry,
target, and exit per position. No current price and no unrealized P&L:
the setup files do not record one.

Holdings are the active setup files with status in_trade. The digest
time is the run time (20:00 PT); the body headline is fixed at
"8:00 PM PT". Idempotent: a digest for today's PT date is inserted at
most once (re-runs skip).

Run: python3 digest.py [--dry-run] [--at ISO] [--now]
  --at takes an ISO timestamp to use as the digest time (for testing).
  --now uses the current time (default is also now; the cron runs it
  at 20:00 PT).
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from journal import lib
from outbox import config, db
from outbox.watcher import load_all_setups


def open_holdings(setups_dir):
    """Active setups currently holding a position, newest first."""
    setups = load_all_setups(setups_dir)
    holdings = [s for s in setups.values() if lib.is_open_setup(s)]
    holdings.sort(key=lambda s: s.get("created") or "", reverse=True)
    return holdings


def run(outbox_db, setups_dir, channels, digest_time, dry_run=False):
    """Insert today's digest when positions are open. Returns True when a
    digest row was inserted (or would be, in dry-run)."""
    holdings = open_holdings(setups_dir)
    if not holdings:
        print("no open positions, no digest")
        return False
    pt_date = digest_time.strftime("%Y-%m-%d")
    conn = db.connect(outbox_db)
    if db.digest_exists_for_date(conn, pt_date):
        print("digest already exists for %s, skipping" % pt_date)
        return False
    created_at = digest_time.isoformat()
    body = lib.body_text(lib.build_digest_body(holdings))
    names = ", ".join("%s %s" % (lib.base_symbol(s.get("symbol")),
                                 (s.get("direction") or "").lower())
                      for s in holdings)
    msg = {
        "kind": "digest",
        "setup_id": None,
        "ticker": None,
        "direction": None,
        "venue": None,
        "entry_price": None,
        "close_price": None,
        "realized_pnl": None,
        "created_at": created_at,
        "reason": "8pm holdings",
        "body": body,
    }
    if dry_run:
        print("WOULD INSERT digest %s: %s" % (pt_date, names))
        print(body)
        return True
    msg_id = db.insert_message(conn, channels=channels, **msg)
    print("INSERTED digest %s (id %s): %s" % (pt_date, msg_id, names))
    return True


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--outbox-db", default=config.OUTBOX_DB)
    ap.add_argument("--setups-dir", default=config.BITUNIX_SETUPS_DIR)
    ap.add_argument("--channels", default=None,
                    help="comma-separated channels for delivery rows; "
                         "default is the channels with credentials")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--at", default=None,
                    help="ISO timestamp to use as the digest time")
    args = ap.parse_args(argv)
    if args.channels is not None:
        channels = [c.strip() for c in args.channels.split(",") if c.strip()]
    elif config.CHANNELS:
        channels = config.CHANNELS
    else:
        from outbox import publishers
        channels = publishers.configured_channels()
    if args.at:
        digest_time = lib.parse_iso(args.at)
        if digest_time is None:
            print("bad --at timestamp: %s" % args.at)
            return 2
    else:
        digest_time = lib.pt_now()
    run(args.outbox_db, args.setups_dir, channels, digest_time,
        dry_run=args.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
