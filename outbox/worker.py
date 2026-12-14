"""Outbox worker: read pending deliveries, send each via its publisher,
and record the delivery state.

The worker only sends to channels that have credentials (publishers
configured). When no publisher is configured it has nothing to send and
exits quietly; publishers stay OFF until credentials arrive. A delivery
already marked sent is never resent. A failed delivery stays failed
(error recorded); retry is from chat, never automatic and never from a
button in the app.

Claim-before-send: each delivery is claimed (pending -> sending) in
one UPDATE before its publisher is called, so two overlapping workers
(a run stretched past its 5-minute schedule by a hung publisher POST,
or a manual retry during a scheduled run) can never both send the
same delivery; the loser skips it. Settling (sent/failed) is guarded
by claim ownership, so a worker whose claim was recovered as stale
cannot overwrite the new owner's state. A claim older than
STALE_CLAIM_SECONDS (its worker crashed mid-send) is recovered to
pending at the start of a run: delivery is at-least-once, because a
crash after the POST lands but before mark-sent is indistinguishable
from a crash before it, and the channels offer no idempotency key.
A duplicate after such a crash is preferred over a lost message; any
send failure, publisher or not, settles failed and never resends.

The body is sent exactly as stored in the outbox. The worker never
reformats it and never adds size or P&L.

Run: python3 worker.py [--dry-run] [--limit N]
  --dry-run prints what would be sent without sending or updating.
"""

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from journal import lib
from outbox import config, db, publishers

# How old a 'sending' claim must be before another worker may recover
# and resend it. Must exceed the worst-case publisher send: both
# publishers POST with a 30s socket timeout, so a single send is
# bounded by a small multiple of 30s even across connect/read phases.
# 600s is 20x that timeout and twice the worker's 5-minute schedule,
# so a legitimately slow send is never stolen, while a crashed
# worker's delivery is recovered within about 10-15 minutes.
STALE_CLAIM_SECONDS = 600.0


def run(outbox_db, dry_run=False, limit=None, now=None,
        stale_after=STALE_CLAIM_SECONDS, channels=None):
    """Send pending deliveries. Returns (sent, failed) counts.
    `now` (epoch seconds) and `stale_after` are testing seams.
    `channels` restricts delivery to those channels (the monitor
    feed delivers telegram immediately without flushing discord);
    None sends every configured channel, as before."""
    conn = db.connect(outbox_db)
    pubs = publishers.configured_publishers()
    if not pubs:
        print("no publishers configured, nothing to send")
        return 0, 0
    injected_now = now
    now = time.time() if now is None else now
    if not dry_run:
        recovered = db.recover_stale_claims(conn, now, stale_after)
        if recovered:
            print("recovered %d stale claim(s)" % recovered)
    pending = db.pending_deliveries(conn)
    if channels is not None:
        pending = [r for r in pending if r["channel"] in channels]
    if limit is not None:
        pending = pending[:limit]
    sent, failed = 0, 0
    for row in pending:
        channel = row["channel"]
        pub = pubs.get(channel)
        if pub is None:
            print("SKIP delivery %s: no publisher for %s" % (row["delivery_id"], channel))
            continue
        body = row["body"]
        if dry_run:
            print("WOULD SEND #%s via %s: %s" % (
                row["id"], channel, body.splitlines()[0] if body else ""))
            sent += 1
            continue
        # Stamp the claim when it is taken, not at run start: a long
        # run sending many deliveries must not make a fresh claim
        # look stale to another worker.
        claim_at = injected_now if injected_now is not None else time.time()
        if not db.claim_delivery(conn, row["delivery_id"], claim_at):
            print("SKIP delivery %s: claimed by another worker"
                  % row["delivery_id"])
            continue
        try:
            pub.send(body)
        except publishers.PublisherError as e:
            settled = db.mark_failed(conn, row["delivery_id"], str(e),
                                     claimed_at=claim_at)
            print("FAILED #%s via %s: %s%s"
                  % (row["id"], channel, e,
                     "" if settled else " (claim lost; not settled)"))
            failed += 1
        except Exception as e:
            # Non-publisher failure: the POST may or may not have
            # landed. Settle failed (terminal) rather than leaving
            # the claim to stale-recover and resend a possible
            # duplicate (Batch F item 21).
            settled = db.mark_failed(
                conn, row["delivery_id"],
                "ambiguous send outcome: %r" % (e,),
                claimed_at=claim_at)
            print("FAILED #%s via %s: ambiguous send outcome %r%s"
                  % (row["id"], channel, e,
                     "" if settled else " (claim lost; not settled)"))
            failed += 1
        else:
            settled = db.mark_sent(conn, row["delivery_id"],
                                   lib.pt_now().isoformat(),
                                   claimed_at=claim_at)
            if settled:
                print("SENT #%s via %s" % (row["id"], channel))
                sent += 1
            else:
                print("SENT #%s via %s but claim was lost before "
                      "settling; another worker owns it now"
                      % (row["id"], channel))
                failed += 1
    return sent, failed


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--outbox-db", default=config.OUTBOX_DB)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--limit", type=int, default=None)
    args = ap.parse_args(argv)
    sent, failed = run(args.outbox_db, dry_run=args.dry_run, limit=args.limit)
    print("done: sent=%d failed=%d" % (sent, failed))
    return 0


if __name__ == "__main__":
    sys.exit(main())
