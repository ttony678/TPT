"""Monitor feed: publish the 30-minute monitor report to Telegram.

Run right after each monitor run. Reads the handoff
($TPT_HOME/state/last-run.json), applies the runbook's silence / report /
heartbeat rules, enqueues the report body verbatim as a telegram-only
outbox message, and delivers pending telegram deliveries immediately
through the worker (claim-before-send, at-least-once) instead of
waiting for the 5-minute worker schedule. Discord never receives
monitor reports; entry/exit/digest publishing is unchanged.

The monitor already decided: `report` is None for a silent run and
`heartbeat` is the 20:01 PT line or None. This script never
re-renders or reformats either body (the report format is frozen;
the publisher renders its bold markers as HTML bold at send time).
Two runbook rules the handoff alone does not encode are applied
here, fail-loud rather than silent:

- A health-line-only report with every venue ok or paused and no
  errors is silence (the paused-venue idle case renders exactly
  that one line). A venue fault (offline/expired/stale) speaks.
- Errors always speak: a handoff with errors but no speakable
  report (including the skipped-run shape, which carries no report
  field) enqueues an error message built from the error records.

Dedup: setup_id is "monitor:<run_time>", so UNIQUE(setup_id, kind)
makes re-running on the same handoff insert nothing. A missing,
malformed, dry-run, or stale handoff exits nonzero with the reason
on stderr; an error report is never silently skipped. Without
Telegram credentials the feed refuses loudly instead of queueing
deliveries that would flood out stale once credentials arrive.

The trading core does not depend on this script: monitor.py is
unchanged and never reads the outbox. If the feed fails, trading
already happened; the failure surfaces to the cron agent, which
escalates in chat per monitor-runbook.md.

Run: python3 outbox/feed.py [--dry-run] [--handoff PATH]
     [--outbox-db PATH] [--now ISO]
Credentials come from the environment (TPT_TELEGRAM_BOT_TOKEN +
TPT_TELEGRAM_CHAT_ID), sourced from the credentials file outside
the repo by the invoking job, same as the other outbox jobs.
"""

import argparse
import datetime as dt
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from journal import lib
from outbox import config, db, publishers, worker

# The feed runs right after the monitor; a handoff older than this
# is not the run that just finished (the next run is 30 minutes
# out), so publishing it would post a stale report as current.
STALE_AFTER_SECONDS = 20 * 60
# Clock skew tolerance for a handoff stamped slightly ahead.
FUTURE_TOLERANCE_SECONDS = 5 * 60

OK_STATUSES = ("ok", "paused")


class FeedError(Exception):
    """The handoff cannot be published; fail loudly, never skip."""


def load_handoff(path, now):
    """Read and validate the handoff. Returns the dict, or raises
    FeedError naming the problem. `now` is an aware datetime."""
    try:
        with open(path) as f:
            handoff = json.load(f)
    except OSError as e:
        raise FeedError("handoff unreadable: %s: %s" % (path, e))
    except ValueError as e:
        raise FeedError("handoff is not valid JSON: %s: %s" % (path, e))
    if not isinstance(handoff, dict):
        raise FeedError("handoff is not a JSON object: %s" % path)
    if handoff.get("dry_run"):
        raise FeedError("dry-run handoff; refusing to publish a "
                        "simulated report")
    run_time = lib.parse_iso(handoff.get("run_time") or "")
    if run_time is None or run_time.tzinfo is None:
        raise FeedError("handoff run_time missing or unparseable: %r"
                        % (handoff.get("run_time"),))
    age = (now - run_time).total_seconds()
    if age > STALE_AFTER_SECONDS:
        raise FeedError(
            "stale handoff: run_time %s is %.0f minutes old; the "
            "monitor run it describes is not the one that just "
            "finished" % (handoff["run_time"], age / 60))
    if age < -FUTURE_TOLERANCE_SECONDS:
        raise FeedError("handoff run_time %s is in the future"
                        % handoff["run_time"])
    for field in ("report", "heartbeat"):
        value = handoff.get(field)
        if value is not None and not (isinstance(value, str)
                                      and value.strip()):
            raise FeedError("handoff %s is neither null nor a "
                            "non-empty string: %r" % (field, value))
    errors = handoff.get("errors") or []
    if not isinstance(errors, list):
        raise FeedError("handoff errors is not a list: %r" % (errors,))
    venues = handoff.get("venue_status") or {}
    if not isinstance(venues, dict):
        raise FeedError("handoff venue_status is not an object: %r"
                        % (venues,))
    return handoff


def _error_body(errors):
    lines = ["Monitor errors (NEEDS AGENT):"]
    for e in errors:
        if isinstance(e, dict):
            who = e.get("setup_id") or "monitor"
            what = e.get("what") or "error"
            detail = e.get("detail") or ""
            lines.append("- %s: %s%s" % (
                who, what, (": " + str(detail)) if detail else ""))
        else:
            lines.append("- %s" % (e,))
    return "\n".join(lines)


def decide(handoff):
    """The runbook decision as (kind, body) messages to enqueue, in
    order: the report (or the error message standing in for it),
    then the heartbeat as its own message. Empty means silence."""
    errors = handoff.get("errors") or []
    venues = handoff.get("venue_status") or {}
    fault = any(
        not isinstance(v, dict) or v.get("status") not in OK_STATUSES
        for v in venues.values())
    report = handoff.get("report")
    # Health-line-only: render_report emits a single line only when
    # the health section is the whole report (state lines carry
    # markdown bold, blocks and the Bar line add sections). With no
    # fault and no errors that is the paused/idle case: silence.
    health_only = bool(report) and "\n" not in report.strip()
    messages = []
    if report and not (health_only and not fault and not errors):
        messages.append(("monitor_report", report))
    elif errors:
        messages.append(("monitor_report", _error_body(errors)))
    elif fault:
        # A venue fault with no report at all is a handoff shape the
        # monitor never produces; speak rather than stay silent.
        bad = ", ".join(
            "%s=%s" % (name, (v or {}).get("status")
                       if isinstance(v, dict) else v)
            for name, v in sorted(venues.items())
            if not isinstance(v, dict)
            or v.get("status") not in OK_STATUSES)
        messages.append(("monitor_report",
                         "Monitor venue fault (NEEDS AGENT): " + bad))
    heartbeat = handoff.get("heartbeat")
    if heartbeat:
        messages.append(("heartbeat", heartbeat))
    return messages


def run(handoff_path, outbox_db, now=None, dry_run=False):
    """Publish one handoff. Returns (inserted, sent, failed).
    Raises FeedError on an unpublishable handoff or missing
    Telegram credentials (checked before anything is enqueued, so
    a refused run leaves no pending rows behind)."""
    now = now or lib.pt_now()
    handoff = load_handoff(handoff_path, now)
    messages = decide(handoff)
    if not messages:
        print("silent run; nothing to publish")
        return 0, 0, 0
    if dry_run:
        for kind, body in messages:
            print("WOULD PUBLISH %s via telegram:\n%s" % (kind, body))
        return 0, 0, 0
    if "telegram" not in publishers.configured_channels():
        raise FeedError(
            "Telegram credentials are not configured "
            "(TPT_TELEGRAM_BOT_TOKEN + TPT_TELEGRAM_CHAT_ID); "
            "refusing to queue a monitor report that cannot send")
    conn = db.connect(outbox_db)
    inserted = 0
    for kind, body in messages:
        msg_id = db.insert_message(
            conn, kind=kind,
            setup_id="monitor:%s" % handoff["run_time"],
            ticker=None, direction=None, venue=None,
            entry_price=None, close_price=None, realized_pnl=None,
            created_at=handoff["run_time"],
            reason="30m monitor report" if kind == "monitor_report"
                   else "20:01 heartbeat",
            body=body, channels=["telegram"])
        if msg_id is None:
            print("SKIP %s: already published for run %s"
                  % (kind, handoff["run_time"]))
        else:
            print("INSERTED %s (id %s)" % (kind, msg_id))
            inserted += 1
    conn.close()
    # Deliver now, telegram only: a 30-minute feed waiting on the
    # 5-minute worker is fine, but immediate delivery keeps the
    # report in step with the run and surfaces a send failure to
    # the invoking agent while the run is still current. The
    # worker's claim-before-send makes this race-safe against the
    # scheduled worker.
    sent, failed = worker.run(outbox_db, channels=["telegram"])
    return inserted, sent, failed


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--handoff", default=config.HANDOFF_PATH)
    ap.add_argument("--outbox-db", default=config.OUTBOX_DB)
    ap.add_argument("--now", default=None,
                    help="ISO timestamp to use as now (testing)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    now = None
    if args.now:
        now = lib.parse_iso(args.now)
        if now is None or now.tzinfo is None:
            print("ERROR: bad --now timestamp: %s" % args.now,
                  file=sys.stderr)
            return 2
    try:
        inserted, sent, failed = run(
            args.handoff, args.outbox_db, now=now,
            dry_run=args.dry_run)
    except FeedError as e:
        print("ERROR: %s" % e, file=sys.stderr)
        return 1
    print("done: inserted=%d sent=%d failed=%d"
          % (inserted, sent, failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
