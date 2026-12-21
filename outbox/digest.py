"""Digest job: at 20:00 PT, insert a holdings-and-waiting row into the
outbox, when at least one position is actually open or at least one
setup is waiting for its entry conditions.

This is not the 20:01 monitor heartbeat; the heartbeat goes to
Telegram through outbox/feed.py. The digest lists the holding positions (entry, current
price, target, and exit per position) and then the waiting setups
(entry condition, current price, target, and exit per setup). The
current price is fetched live from the setup's declared bar source
(spot by default, perp when the setup declares it); a price outage
never blocks the digest, the Current line is simply omitted for that
setup. No unrealized P&L: the setup files do not record one.

Holdings are the active setup files with status in_trade; waiting
setups are the active setup files with status watching or
trigger_retry. The digest time is the run time (20:00 PT); the body
headline is fixed at "8:00 PM PT". Idempotent: a digest for today's
PT date is inserted at most once (re-runs skip).

Run: python3 digest.py [--dry-run] [--at ISO] [--now]
  --at takes an ISO timestamp to use as the digest time (for testing).
  --now uses the current time (default is also now; the cron runs it
  at 20:00 PT).
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bitunix import check_setup
from journal import lib
from outbox import config, db
from outbox.watcher import load_all_setups


def fetch_current_price(setup):
    """Live price for a holding, from its declared bar source.

    Best-effort: returns None on any fetch failure so a price outage
    never blocks the digest; the Current line is simply omitted.
    """
    try:
        return check_setup.last_price_for_source(
            setup.get("symbol"), check_setup.bar_source_for(setup))
    except Exception as e:
        print("current price unavailable for %s: %s"
              % (setup.get("symbol"), e))
        return None


def open_holdings(setups_dir):
    """Active setups currently holding a position, newest first."""
    setups = load_all_setups(setups_dir)
    holdings = [s for s in setups.values() if lib.is_open_setup(s)]
    holdings.sort(key=lambda s: s.get("created") or "", reverse=True)
    return holdings


def open_waiting(setups_dir):
    """Active setups waiting for their entry conditions, newest first."""
    setups = load_all_setups(setups_dir)
    waiting = [s for s in setups.values() if lib.is_waiting_setup(s)]
    waiting.sort(key=lambda s: s.get("created") or "", reverse=True)
    return waiting


def _attach_prices(setups, price_fn):
    """Attach the live price to in-memory copies only; the setup files
    are never written. A setup without a price keeps its block without
    a Current line. Any price failure is fail-open: it must never block
    the digest."""
    priced = []
    for s in setups:
        s2 = dict(s)
        try:
            p = price_fn(s2)
        except Exception as e:
            print("current price unavailable for %s: %s"
                  % (s2.get("symbol"), e))
            p = None
        if p is not None:
            s2["current_price"] = p
        priced.append(s2)
    return priced


def run(outbox_db, setups_dir, channels, digest_time, dry_run=False,
        price_fn=None):
    """Insert today's digest when positions are open or setups are
    waiting. Returns True when a digest row was inserted (or would be,
    in dry-run).

    price_fn(setup) returns the live price or None; it defaults to the
    real fetch. Tests pass a stub so no network is touched.
    """
    if price_fn is None:
        price_fn = fetch_current_price
    holdings = open_holdings(setups_dir)
    waiting = open_waiting(setups_dir)
    if not holdings and not waiting:
        print("no open positions and nothing waiting, no digest")
        return False
    pt_date = digest_time.strftime("%Y-%m-%d")
    conn = db.connect(outbox_db)
    if db.digest_exists_for_date(conn, pt_date):
        print("digest already exists for %s, skipping" % pt_date)
        return False
    created_at = digest_time.isoformat()
    priced_holdings = _attach_prices(holdings, price_fn)
    priced_waiting = _attach_prices(waiting, price_fn)
    body = lib.body_text(
        lib.build_digest_body(
            priced_holdings, priced_waiting,
            lib.read_display_timezone(config.DISPLAY_TIMEZONE)))
    names = ", ".join("%s %s" % (lib.base_symbol(s.get("symbol")),
                                 (s.get("direction") or "").lower())
                      for s in holdings + waiting)
    if holdings and waiting:
        reason = "8pm holdings and waiting"
    elif waiting:
        reason = "8pm waiting"
    else:
        reason = "8pm holdings"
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
        "reason": reason,
        "body": body,
    }
    if dry_run:
        print("WOULD INSERT digest %s: %s" % (pt_date, names))
        print(body)
        return True
    msg_id = db.insert_message(conn, channels=channels, **msg)
    if msg_id is None:
        # Lost the dedup race to an overlapping digest run; the
        # digest exists exactly once, which is the invariant.
        print("digest already exists for %s, skipping" % pt_date)
        return False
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
