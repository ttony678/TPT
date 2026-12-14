"""Tests for outbox/feed.py: the Telegram monitor-report feed.

Run: python3 outbox/tests/test_feed.py (from the repo root).
No network, no credentials: a fake Telegram publisher is injected
the same way test_outbox.py injects its fake Discord publisher.
"""

import datetime as dt
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from journal import store as journal_store
from outbox import db, feed, publishers

PASS = 0
FAIL = 0


def check(name, got, want):
    global PASS, FAIL
    if got == want:
        PASS += 1
        print("ok: %s" % name)
    else:
        FAIL += 1
        print("FAIL: %s: got %r, want %r" % (name, got, want))


RUN_TIME = "2026-12-13T23:31:18-08:00"
NOW = dt.datetime(2026, 12, 13, 23, 32, tzinfo=dt.timezone(
    dt.timedelta(hours=-8)))
REPORT = ("IBKR paused · Bitunix ok\n\n**LIVE:** BTC short\n\n"
          "Crypto Bar: 30m, 11:00 PM - 11:30 PM PT\n\n"
          "**BTC short — Bitunix, 50x**\nEntry: 47011.4")


def handoff(**over):
    h = {
        "run_time": RUN_TIME,
        "report": REPORT,
        "main_notes": [],
        "heartbeat": None,
        "errors": [],
        "log_path": "/tmp/run.log",
        "setups_changed": [],
        "dry_run": False,
        "dry_run_actions": [],
        "venue_status": {
            "ibkr": {"status": "paused", "since": None},
            "bitunix": {"status": "ok", "since": None},
        },
    }
    h.update(over)
    return h


class FakeTelegram(publishers.Publisher):
    channel = "telegram"
    sent_bodies = []

    def send(self, body):
        FakeTelegram.sent_bodies.append(body)


def main():
    tmp = tempfile.mkdtemp(prefix="tpt-feed-test-")
    orig = publishers.configured_publishers
    publishers.configured_publishers = lambda: {"telegram": FakeTelegram()}
    try:
        def write_handoff(h, name="last-run.json"):
            path = os.path.join(tmp, name)
            with open(path, "w") as f:
                json.dump(h, f)
            return path

        def fresh_db(name):
            return os.path.join(tmp, name)

        # --- report: verbatim body, telegram-only, sent at once ---
        FakeTelegram.sent_bodies = []
        hp = write_handoff(handoff())
        out = fresh_db("report.db")
        check("report inserted/sent", feed.run(hp, out, now=NOW),
              (1, 1, 0))
        check("report body verbatim incl bold markers",
              FakeTelegram.sent_bodies, [REPORT])
        msgs = db.list_messages(db.connect(out))
        check("report kind", [m["kind"] for m in msgs],
              ["monitor_report"])
        check("report telegram-only delivery",
              [(d["channel"], d["status"]) for d in msgs[0]["deliveries"]],
              [("telegram", "sent")])
        check("report dedupe setup_id", msgs[0]["setup_id"],
              "monitor:" + RUN_TIME)

        # --- dedupe: re-running the same handoff inserts/sends nil ---
        check("re-run deduped", feed.run(hp, out, now=NOW), (0, 0, 0))
        check("re-run sent nothing more", len(FakeTelegram.sent_bodies), 1)
        check("re-run one row",
              len(db.list_messages(db.connect(out))), 1)

        # --- silence: report null, no heartbeat, venues ok/paused ---
        FakeTelegram.sent_bodies = []
        hp = write_handoff(handoff(report=None))
        out = fresh_db("silent.db")
        check("silent run", feed.run(hp, out, now=NOW), (0, 0, 0))
        check("silent sent nothing", FakeTelegram.sent_bodies, [])
        check("silent no rows",
              db.list_messages(db.connect(out)), [])

        # --- silence: paused health-line-only report, idle ---
        hp = write_handoff(handoff(report="IBKR paused · Bitunix ok"))
        out = fresh_db("paused.db")
        check("paused-only silent", feed.run(hp, out, now=NOW), (0, 0, 0))
        check("paused-only no rows",
              db.list_messages(db.connect(out)), [])

        # --- venue fault speaks even health-line-only ---
        FakeTelegram.sent_bodies = []
        hp = write_handoff(handoff(
            report="IBKR offline · Bitunix ok",
            venue_status={
                "ibkr": {"status": "offline", "since": None},
                "bitunix": {"status": "ok", "since": None}}))
        out = fresh_db("fault.db")
        check("venue fault speaks", feed.run(hp, out, now=NOW), (1, 1, 0))
        check("venue fault body verbatim", FakeTelegram.sent_bodies,
              ["IBKR offline · Bitunix ok"])

        # --- heartbeat on a silent run ---
        FakeTelegram.sent_bodies = []
        hb = "Heartbeat: alive, 0 watching, 0 in trade, nothing to report"
        hp = write_handoff(handoff(
            run_time="2026-12-13T20:01:05-08:00", report=None,
            heartbeat=hb))
        out = fresh_db("hb-silent.db")
        now = dt.datetime(2026, 12, 13, 20, 2, tzinfo=NOW.tzinfo)
        check("heartbeat silent run", feed.run(hp, out, now=now),
              (1, 1, 0))
        check("heartbeat body verbatim", FakeTelegram.sent_bodies, [hb])
        check("heartbeat kind",
              [m["kind"] for m in db.list_messages(db.connect(out))],
              ["heartbeat"])

        # --- heartbeat alongside a report: two messages, report first ---
        FakeTelegram.sent_bodies = []
        hb2 = "Heartbeat: alive, 1 watching, 2 in trade, IBKR paused"
        hp = write_handoff(handoff(
            run_time="2026-12-13T20:01:05-08:00", heartbeat=hb2))
        out = fresh_db("hb-report.db")
        check("heartbeat with report", feed.run(hp, out, now=now),
              (2, 2, 0))
        check("report sent before heartbeat",
              FakeTelegram.sent_bodies, [REPORT, hb2])
        check("both telegram-only",
              sorted(d["channel"] for m in db.list_messages(
                  db.connect(out)) for d in m["deliveries"]),
              ["telegram", "telegram"])

        # --- errors always speak, even with no report ---
        FakeTelegram.sent_bodies = []
        hp = write_handoff(handoff(report=None, errors=[
            {"setup_id": "btc-short-x", "what": "checker error",
             "detail": "NEEDS AGENT: boom"}]))
        out = fresh_db("errors.db")
        check("errors speak", feed.run(hp, out, now=NOW), (1, 1, 0))
        check("error body names setup and detail",
              "btc-short-x" in FakeTelegram.sent_bodies[0]
              and "NEEDS AGENT: boom" in FakeTelegram.sent_bodies[0],
              True)

        # --- skipped-run shape: no report field at all ---
        FakeTelegram.sent_bodies = []
        hp = write_handoff({
            "run_time": RUN_TIME, "skipped": True,
            "reason": "monitor lock still held (NEEDS AGENT)",
            "errors": [{"setup_id": None,
                        "what": "run skipped: lock held",
                        "detail": "monitor lock still held (NEEDS AGENT)"}]})
        out = fresh_db("skipped.db")
        check("skipped run speaks", feed.run(hp, out, now=NOW), (1, 1, 0))
        check("skipped body carries reason",
              "run skipped: lock held" in FakeTelegram.sent_bodies[0],
              True)

        # --- malformed / stale / dry-run handoffs fail loudly ---
        def expect_feed_error(name, path, now=NOW):
            try:
                feed.run(path, fresh_db(name + ".db"), now=now)
            except feed.FeedError:
                check(name, True, True)
            else:
                check(name, False, True)

        expect_feed_error("missing handoff fails loud",
                          os.path.join(tmp, "nope.json"))
        bad = os.path.join(tmp, "bad.json")
        with open(bad, "w") as f:
            f.write("{not json")
        expect_feed_error("malformed JSON fails loud", bad)
        expect_feed_error("dry-run handoff refused",
                          write_handoff(handoff(dry_run=True), "dry.json"))
        expect_feed_error("missing run_time fails loud",
                          write_handoff(handoff(run_time=None), "nort.json"))
        stale_now = NOW + dt.timedelta(minutes=21)
        expect_feed_error("stale handoff fails loud",
                          write_handoff(handoff(), "stale.json"),
                          now=stale_now)
        expect_feed_error("non-string report fails loud",
                          write_handoff(handoff(report=42), "rep.json"))
        # main() maps FeedError to a nonzero exit.
        check("main nonzero on missing handoff",
              feed.main(["--handoff", os.path.join(tmp, "nope.json"),
                         "--outbox-db", fresh_db("main.db")]), 1)

        # --- no Telegram credentials: refuse before enqueueing ---
        publishers.configured_publishers = lambda: {}
        out = fresh_db("nocreds.db")
        try:
            feed.run(write_handoff(handoff(), "nc.json"), out, now=NOW)
            check("no creds refuses", False, True)
        except feed.FeedError:
            check("no creds refuses", True, True)
        check("no creds leaves no rows",
              db.list_messages(db.connect(out)), [])
        publishers.configured_publishers = lambda: {
            "telegram": FakeTelegram()}

        # --- immediate delivery is telegram-only: a pending discord
        # delivery is left for the scheduled worker ---
        FakeTelegram.sent_bodies = []
        out = fresh_db("mixed.db")
        conn = db.connect(out)
        db.insert_message(
            conn, kind="entry", setup_id="s1", ticker="BTC",
            direction="long", venue="bitunix", entry_price=1.0,
            close_price=None, realized_pnl=None, created_at=RUN_TIME,
            reason="r", body="BTC long opened", channels=["discord"])
        conn.close()
        hp = write_handoff(handoff(), "mixed.json")
        check("feed sends its telegram row", feed.run(hp, out, now=NOW),
              (1, 1, 0))
        pend = db.pending_deliveries(db.connect(out))
        check("discord delivery untouched",
              [(p["channel"], p["kind"]) for p in pend],
              [("discord", "entry")])

        # --- journal Message log excludes feed rows ---
        check("journal log excludes monitor rows",
              [m["kind"] for m in journal_store.load_messages(out)],
              ["entry"])
        check("journal log keeps entry rows",
              [m["kind"] for m in journal_store.load_messages(
                  _entry_db(tmp))], ["entry"])

        # --- dry-run inserts and sends nothing ---
        FakeTelegram.sent_bodies = []
        out = fresh_db("dryrun.db")
        check("dry-run counts", feed.run(hp, out, now=NOW, dry_run=True),
              (0, 0, 0))
        check("dry-run no rows", db.list_messages(db.connect(out)), [])
        check("dry-run sent nothing", FakeTelegram.sent_bodies, [])
    finally:
        publishers.configured_publishers = orig
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n%d passed, %d failed" % (PASS, FAIL))
    return 1 if FAIL else 0


def _entry_db(tmp):
    path = os.path.join(tmp, "journal-entry.db")
    conn = db.connect(path)
    db.insert_message(
        conn, kind="entry", setup_id="s2", ticker="BTC",
        direction="long", venue="bitunix", entry_price=1.0,
        close_price=None, realized_pnl=None, created_at=RUN_TIME,
        reason="r", body="BTC long opened", channels=["telegram"])
    db.insert_message(
        conn, kind="monitor_report", setup_id="monitor:" + RUN_TIME,
        ticker=None, direction=None, venue=None, entry_price=None,
        close_price=None, realized_pnl=None, created_at=RUN_TIME,
        reason="r", body=REPORT, channels=["telegram"])
    conn.close()
    return path


if __name__ == "__main__":
    sys.exit(main())
