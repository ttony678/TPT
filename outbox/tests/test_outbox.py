"""Tests for the outbox jobs: db, watcher, digest, publishers, worker, sync.

Run: python3 tests/test_outbox.py (from the repo root). Uses temp dirs
and the real completed setup files (read-only) for the watcher backfill.
No network, no credentials, no writes to the live workspace.
"""

import json
import os
import shutil
import sqlite3
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from journal import lib
from outbox import config, db, digest as digest_mod, publishers, sync as sync_mod
from outbox import watcher, worker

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


REAL_COMPLETED = os.path.expanduser(
    "~/workspace/custom-connectors/custom.bitunix/setups/completed")


def make_setups_dir(tmp):
    """A setups dir with the real completed files (copied) plus one active
    in_trade setup, for the digest test."""
    setups = os.path.join(tmp, "setups")
    shutil.copytree(REAL_COMPLETED, os.path.join(setups, "completed"))
    os.makedirs(setups, exist_ok=True)
    active = {
        "id": "btc-long-test-99999999", "symbol": "BTCUSDT", "venue": "bitunix",
        "direction": "long", "timeframe": "1d", "status": "in_trade",
        "created": "2026-12-06T10:00:00-08:00", "entry_price": 90000.0,
        "size": 0.011, "leverage": 50, "target": 95000, "stop": "none",
        "exit": {"price": 85000, "timeframe": "1d"},
    }
    with open(os.path.join(setups, "btc-long-test-99999999.json"), "w") as f:
        json.dump(active, f)
    return setups


def main():
    tmp = tempfile.mkdtemp(prefix="tpt-outbox-test-")
    try:
        outbox_db = os.path.join(tmp, "outbox.db")
        setups = make_setups_dir(tmp)

        # --- db: insert, dedup, pending, mark ---
        conn = db.connect(outbox_db)
        mid = db.insert_message(conn, kind="entry", setup_id="x",
                                ticker="XAG", direction="short", venue="bitunix",
                                entry_price=44.57, close_price=None,
                                realized_pnl=None, created_at="2026-12-02T13:19:28-08:00",
                                reason="r", body="XAG short opened",
                                channels=["discord", "telegram"])
        check("db insert returns id", mid, 1)
        check("db dedup same setup+kind", db.insert_message(
            conn, kind="entry", setup_id="x", ticker="XAG", direction="short",
            venue="bitunix", entry_price=44.57, close_price=None,
            realized_pnl=None, created_at="2026-12-02T13:19:28-08:00",
            reason="r", body="XAG short opened", channels=["discord"]), None)
        check("db pending count", len(db.pending_deliveries(conn)), 2)
        pend = db.pending_deliveries(conn)
        db.mark_sent(conn, pend[0]["delivery_id"], "2026-12-02T13:20:00-08:00")
        check("db pending after sent", len(db.pending_deliveries(conn)), 1)
        db.mark_failed(conn, pend[1]["delivery_id"], "HTTP 429")
        m = db.get_message(conn, 1)
        check("db delivery statuses", sorted(d["status"] for d in m["deliveries"]),
              ["failed", "sent"])
        check("db digest none yet", db.digest_exists_for_date(conn, "2026-12-02"), False)

        # --- publishers: off without credentials ---
        check("no publishers without creds", publishers.configured_publishers(), {})
        check("no channels without creds", publishers.configured_channels(), [])

        # --- telegram HTML bold conversion (ADR-0020) ---
        th = publishers.telegram_html
        check("telegram bold pair", th("**LIVE:** BTC short"),
              "<b>LIVE:</b> BTC short")
        check("telegram two bold pairs",
              th("**EXIT:** x\n**LIVE:** y"),
              "<b>EXIT:</b> x\n<b>LIVE:</b> y")
        check("telegram escapes html chars", th("a & b <c> **A&B**"),
              "a &amp; b &lt;c&gt; <b>A&amp;B</b>")
        check("telegram unmatched marker literal", th("**LIVE: BTC"),
              "**LIVE: BTC")
        check("telegram empty markers literal", th("**** x"), "**** x")
        check("telegram no markers unchanged", th("plain & <text>"),
              "plain &amp; &lt;text&gt;")
        check("telegram nested markers valid html",
              th("**a **b** c**"), "<b>a </b>b<b> c</b>")
        # Anchor-pair indent (Dec 18, 2026): Telegram HTML collapses
        # leading indent, so any indented line becomes a constant
        # tab of 2 numeric em-space entities (&#8195;; named
        # entities are not supported by Telegram HTML), regardless
        # of source depth (owner Dec 18, 2026, 11:17 PM PT,
        # superseding the 3 em constant tab and proportional
        # scaling): 9 spaces -> 2 em, 6 -> 2 em, 1 -> 2 em. Inner spaces and wording stay
        # untouched.
        check("telegram trigger indent 9 spaces to 2 em",
              th("Trigger: 1d close under uptrend\n"
                 "         2026-12-05 -> 2026-12-17 L+"),
              "Trigger: 1d close under uptrend\n"
              + "&#8195;" * 2 + "2026-12-05 -&gt; 2026-12-17 L+")
        check("telegram exit indent 6 spaces to constant 2 em",
              th("Exit: 1d close above downtrend\n"
                 "      2026-10-04 -> 2026-12-16 H-"),
              "Exit: 1d close above downtrend\n"
              + "&#8195;" * 2 + "2026-10-04 -&gt; 2026-12-16 H-")
        # Hanging indent (owner Dec 18, 2026, 10:26 PM PT): an
        # indented anchor-pair line over 40 chars breaks before
        # the arrow, continuation at the same indent, so the
        # intraday pair never wraps mid-line in the bubble; the
        # continuation renders the same constant 2 em tab
        # (11:17 PM PT), Trigger and Exit alike. Daily pairs
        # stay one line; other long lines untouched.
        check("telegram intraday anchor hangs before arrow",
              th("Trigger: 4h close under uptrend\n"
                 "         2026-12-17T12 -> 2026-12-18T08 L+ PST"),
              "Trigger: 4h close under uptrend\n"
              + "&#8195;" * 2 + "2026-12-17T12\n"
              + "&#8195;" * 2 + "-&gt; 2026-12-18T08 L+ PST")
        check("telegram intraday exit anchor hangs, minutes kept",
              th("Exit: 4h close above downtrend\n"
                 "      2026-12-17T12:30 -> 2026-12-18T08:30 H- PST"),
              "Exit: 4h close above downtrend\n"
              + "&#8195;" * 2 + "2026-12-17T12:30\n"
              + "&#8195;" * 2 + "-&gt; 2026-12-18T08:30 H- PST")
        check("telegram legacy sign-only anchor hangs",
              th("         2026-12-17T12 -> 2026-12-18T08 + PST"),
              "&#8195;" * 2 + "2026-12-17T12\n"
              + "&#8195;" * 2 + "-&gt; 2026-12-18T08 + PST")
        check("telegram long non-anchor line untouched",
              th("         a very long indented note that is not "
                 "an anchor pair at all"),
              "&#8195;" * 2 + "a very long indented note that is "
              "not an anchor pair at all")
        check("telegram unindented anchor line untouched",
              th("2026-12-17T12 -> 2026-12-18T08 L+ PST"),
              "2026-12-17T12 -&gt; 2026-12-18T08 L+ PST")
        check("telegram indent before bold",
              th("  **LIVE:** x"), "&#8195;" * 2 + "<b>LIVE:</b> x")
        check("telegram single space indent to constant 2 em",
              th(" x"), "&#8195;" * 2 + "x")
        check("telegram deep indent to constant 2 em",
              th("                    x"), "&#8195;" * 2 + "x")
        check("telegram tab indent to constant 2 em",
              th("\tx"), "&#8195;" * 2 + "x")
        check("telegram inner spaces unchanged",
              th("a  b\nc   d"), "a  b\nc   d")

        # Discord anchor indent (Dec 20, 2026, 10:35 PM PT):
        # markdown collapses ordinary leading spaces, so any
        # indented line renders a constant tab of 2 em spaces
        # (U+2003), matching Telegram; wording/bold unchanged.
        # Intraday pairs hang before the arrow as on Telegram.
        dt = publishers.discord_text
        check("discord trigger indent survives as 2 em",
              dt("Trigger: 1d close under uptrend\n"
                 "         2026-12-05 -> 2026-12-17 L+"),
              "Trigger: 1d close under uptrend\n"
              + "\u2003" * 2 + "2026-12-05 -> 2026-12-17 L+")
        check("discord entry/exit indent constant 2 em",
              dt("Entry: 1d line-limit uptrend\n"
                 "       2026-12-05 -> 2026-12-18 L+\n"
                 "Exit: 1d close below uptrend\n"
                 "      2026-12-05 -> 2026-12-18 L+"),
              "Entry: 1d line-limit uptrend\n"
              + "\u2003" * 2 + "2026-12-05 -> 2026-12-18 L+\n"
              + "Exit: 1d close below uptrend\n"
              + "\u2003" * 2 + "2026-12-05 -> 2026-12-18 L+")
        check("discord intraday anchor hangs before arrow",
              dt("Trigger: 30m close over uptrend\n"
                 "         2026-12-18T13 -> 2026-12-18T14:30 L+ PST"),
              "Trigger: 30m close over uptrend\n"
              + "\u2003" * 2 + "2026-12-18T13\n"
              + "\u2003" * 2 + "-> 2026-12-18T14:30 L+ PST")
        check("discord bold and inner spaces unchanged",
              dt("**LIVE:** a  b\nplain"), "**LIVE:** a  b\nplain")
        check("discord long non-anchor line indent only",
              dt("         a very long indented note that is not "
                 "an anchor pair at all"),
              "\u2003" * 2 + "a very long indented note that is "
              "not an anchor pair at all")

        sent = []
        orig_post = publishers._post_json
        publishers._post_json = lambda url, payload: (
            sent.append((url, payload)) or {"ok": True})
        try:
            publishers.TelegramPublisher("tok", "-1").send("**LIVE:** x & y")
            publishers.DiscordPublisher("https://example.invalid/hook").send(
                "**LIVE:** x & y")
            publishers.DiscordPublisher("https://example.invalid/hook").send(
                "Exit: 1d close below uptrend\n"
                "      2026-12-05 -> 2026-12-18 L+")
        finally:
            publishers._post_json = orig_post
        check("telegram payload parse_mode", sent[0][1],
              {"chat_id": "-1", "text": "<b>LIVE:</b> x &amp; y",
               "parse_mode": "HTML"})
        check("discord payload unchanged", sent[1][1],
              {"content": "**LIVE:** x & y"})
        check("discord anchored payload indent survives", sent[2][1],
              {"content": "Exit: 1d close below uptrend\n"
                          + "\u2003" * 2
                          + "2026-12-05 -> 2026-12-18 L+"})

        # --- watcher backfill: real completed setups, no channels ---
        outbox2 = os.path.join(tmp, "outbox2.db")
        ins, sk = watcher.backfill(outbox2, setups, channels=[], dry_run=False)
        # 25 completed setups: 4 entered+closed with position (xag, xrp short,
        # btc short 1d, btc short 1128) give entry+exit; the rest that entered
        # (entry_price set) give an entry only; never-entered give none.
        # Count from the real files: entered = setups with entry_price.
        entered = 0
        closed = 0
        for name in os.listdir(os.path.join(setups, "completed")):
            if not name.endswith(".json"):
                continue
            with open(os.path.join(setups, "completed", name)) as f:
                s = json.load(f)
            if s.get("entry_price") is not None:
                entered += 1
            if s.get("status") in lib.CLOSED_WITH_POSITION:
                closed += 1
        # plus the one active in_trade setup (entered, not closed)
        entered += 1
        check("backfill inserted", ins, entered + closed)
        conn2 = db.connect(outbox2)
        msgs = db.list_messages(conn2, limit=500)
        check("backfill message count", len(msgs), entered + closed)
        by_kind = {}
        for m in msgs:
            by_kind[m["kind"]] = by_kind.get(m["kind"], 0) + 1
        check("backfill entries", by_kind.get("entry"), entered)
        check("backfill exits", by_kind.get("exit"), closed)
        # No delivery rows when no channels are configured.
        check("backfill no deliveries", sum(len(m["deliveries"]) for m in msgs), 0)
        # Idempotent: a second backfill inserts nothing.
        ins2, _ = watcher.backfill(outbox2, setups, channels=[], dry_run=False)
        check("backfill idempotent", ins2, 0)
        # The xag exit body has no P&L; the headline tag is (L -3.1%):
        # short 44.57 -> 45.96 is a -3.1% direction-adjusted move.
        xag_exit = [m for m in msgs if m["setup_id"] == "xag-short-20261202"
                    and m["kind"] == "exit"][0]
        check("xag exit body headline", xag_exit["body"].splitlines()[0],
              "XAG short closed (L -3.1%)")
        check("xag exit body no pnl", "31.11" not in xag_exit["body"], True)
        check("xag exit reason", xag_exit["reason"],
              "Exit condition - 1d close over 45")
        check("xag exit realized stored", xag_exit["realized_pnl"], -31.11)

        # --- watcher run: a fake handoff with one entry and one exit ---
        outbox3 = os.path.join(tmp, "outbox3.db")
        handoff = {
            "run_time": "2026-12-06T19:31:00-08:00",
            "setups_changed": [
                {"setup_id": "xag-short-20261202", "old_status": "watching",
                 "new_status": "in_trade"},
                {"setup_id": "xrp-short-1d-20261130", "old_status": "in_trade",
                 "new_status": "closed_tp"},
                {"setup_id": "ltc-long-entry4557-20261127", "old_status": "watching",
                 "new_status": "expired"},
            ],
        }
        hp = os.path.join(tmp, "last-run.json")
        with open(hp, "w") as f:
            json.dump(handoff, f)
        ins, sk = watcher.run(hp, outbox3, setups, channels=["discord"])
        check("watcher run inserted", ins, 2)
        check("watcher run skipped (expired)", sk, 1)
        conn3 = db.connect(outbox3)
        msgs3 = db.list_messages(conn3)
        check("watcher delivery rows", sum(len(m["deliveries"]) for m in msgs3), 2)
        # Re-run the same handoff: dedup, nothing new.
        ins, _ = watcher.run(hp, outbox3, setups, channels=["discord"])
        check("watcher run idempotent", ins, 0)

        # --- digest: holdings open -> insert; none open -> skip ---
        # price_fn stubbed to None so no network is touched here.
        outbox4 = os.path.join(tmp, "outbox4.db")
        t = lib.parse_iso("2026-12-06T20:00:00-08:00")
        check("digest inserted",
              digest_mod.run(outbox4, setups, [], t,
                             price_fn=lambda s: None), True)
        check("digest skipped second time",
              digest_mod.run(outbox4, setups, [], t,
                             price_fn=lambda s: None), False)
        conn4 = db.connect(outbox4)
        d = db.list_messages(conn4)[0]
        check("digest kind", d["kind"], "digest")
        check("digest body headline", d["body"].splitlines()[0], "Holding at 8:00 PM PT")
        check("digest body has holding", "BTC long" in d["body"], True)
        check("digest body no unrealized", "nrealized" not in d["body"].lower(), True)
        check("digest body no current without price",
              "Current:" not in d["body"], True)
        # A live price renders as a Current line under Entry.
        outbox4b = os.path.join(tmp, "outbox4b.db")
        check("digest inserted with price",
              digest_mod.run(outbox4b, setups, [], t,
                             price_fn=lambda s: 91234.5), True)
        d2 = db.list_messages(db.connect(outbox4b))[0]
        check("digest body has current", "Current: 91234.5" in d2["body"], True)
        check("digest current under entry",
              d2["body"].splitlines().index("Current: 91234.5")
              > d2["body"].splitlines().index("Entry: 90000"), True)
        # A price outage never blocks the digest: fail open, no line.
        outbox4c = os.path.join(tmp, "outbox4c.db")
        def _boom(s):
            raise RuntimeError("price feed down")
        check("digest inserted when price fails",
              digest_mod.run(outbox4c, setups, [], t, price_fn=_boom), True)
        d3 = db.list_messages(db.connect(outbox4c))[0]
        check("digest body no current when price fails",
              "Current:" not in d3["body"], True)
        # No holdings: an empty setups dir gives no digest.
        empty = os.path.join(tmp, "empty-setups")
        os.makedirs(empty)
        check("digest none when no holdings",
              digest_mod.run(os.path.join(tmp, "outbox5.db"), empty, [], t,
                             price_fn=lambda s: None), False)

        # --- digest waiting section (Dec 11): fires when setups are
        # waiting even with no holdings; reason reflects the content.
        def make_waiting_setups_dir(tmp):
            """A setups dir with one waiting setup of each entry type."""
            wdir = os.path.join(tmp, "waiting-setups")
            os.makedirs(wdir)
            waiting = [
                {"id": "w-limit", "symbol": "BTCUSDT", "direction": "long",
                 "timeframe": "4h", "status": "watching",
                 "limit_price": 40000, "target": 45000,
                 "exit": {"price": 38000, "timeframe": "1d"},
                 "created": "2026-12-05T10:00:00-08:00"},
                {"id": "w-line-limit", "symbol": "XRPUSDT",
                 "direction": "short", "timeframe": "30m",
                 "status": "watching",
                 "line_limit": {"anchor1": {"price": 0.8},
                                "anchor2": {"price": 0.795}},
                 "line_limit_price": 0.7832, "target": 0.767,
                 "created": "2026-12-06T10:00:00-08:00"},
                {"id": "w-price", "symbol": "ETHUSDT", "direction": "long",
                 "timeframe": "4h", "status": "watching",
                 "trigger_price": 3850, "target": 4100,
                 "exit": {"price": 3600, "timeframe": "1d"},
                 "created": "2026-12-04T10:00:00-08:00"},
                {"id": "w-market", "symbol": "BTCUSDT", "direction": "long",
                 "timeframe": "4h", "status": "watching",
                 "target": 45000, "exit": {"price": 42000, "timeframe": "1d"},
                 "created": "2026-12-03T10:00:00-08:00"},
            ]
            for s in waiting:
                with open(os.path.join(wdir, s["id"] + ".json"), "w") as f:
                    json.dump(s, f)
            return wdir

        wdir = make_waiting_setups_dir(tmp)
        outbox6w = os.path.join(tmp, "outbox6w.db")
        check("digest inserted when waiting only",
              digest_mod.run(outbox6w, wdir, [], t,
                             price_fn=lambda s: None), True)
        dw = db.list_messages(db.connect(outbox6w))[0]
        check("digest waiting reason", dw["reason"], "8pm waiting")
        check("digest waiting body starts with Waiting",
              dw["body"].splitlines()[0], "Waiting")
        check("digest waiting body no holdings header",
              "Holding at 8:00 PM PT" not in dw["body"], True)
        check("digest waiting body line limit",
              "Line limit: 0.7832" in dw["body"], True)
        check("digest waiting body limit",
              "Limit: 40000" in dw["body"], True)
        check("digest waiting body trigger",
              "Trigger: close above 3850" in dw["body"], True)
        check("digest waiting body market no condition",
              len([ln for ln in dw["body"].splitlines()
                   if ln.startswith(("Limit:", "Line limit:", "Trigger:"))]),
              3)
        # Waiting setups get a Current line from the live price, and a
        # price outage never blocks the digest (fail open, no line).
        outbox6wb = os.path.join(tmp, "outbox6wb.db")
        check("digest inserted waiting with price",
              digest_mod.run(outbox6wb, wdir, [], t,
                             price_fn=lambda s: 3821.5), True)
        dw2 = db.list_messages(db.connect(outbox6wb))[0]
        check("digest waiting body has current",
              "Current: 3821.5" in dw2["body"], True)
        outbox6wc = os.path.join(tmp, "outbox6wc.db")
        check("digest inserted waiting when price fails",
              digest_mod.run(outbox6wc, wdir, [], t, price_fn=_boom), True)
        dw3 = db.list_messages(db.connect(outbox6wc))[0]
        check("digest waiting body no current when price fails",
              "Current:" not in dw3["body"], True)
        # Holdings and waiting together: both sections, reason names both.
        # Copy the setups dir (one in_trade holding plus the completed
        # files) to a fresh dir and add the waiting files there, so the
        # shared setups dir stays untouched for the later sync test.
        both_dir = os.path.join(tmp, "both-setups")
        shutil.copytree(setups, both_dir)
        for name in os.listdir(wdir):
            shutil.copy(os.path.join(wdir, name), both_dir)
        outbox7w = os.path.join(tmp, "outbox7w.db")
        check("digest inserted holdings and waiting",
              digest_mod.run(outbox7w, both_dir, [], t,
                             price_fn=lambda s: None), True)
        d7 = db.list_messages(db.connect(outbox7w))[0]
        check("digest both reason", d7["reason"], "8pm holdings and waiting")
        check("digest both body holdings header",
              d7["body"].splitlines()[0], "Holding at 8:00 PM PT")
        check("digest both body waiting section",
              "Waiting" in d7["body"] and "Line limit: 0.7832" in d7["body"],
              True)
        check("digest holdings-only reason", d["reason"], "8pm holdings")
        # Closed setups only: nothing holding, nothing waiting, no digest.
        closed_only = os.path.join(tmp, "closed-only-setups")
        shutil.copytree(os.path.join(setups, "completed"), closed_only)
        check("digest none when only closed",
              digest_mod.run(os.path.join(tmp, "outbox8w.db"), closed_only,
                             [], t, price_fn=lambda s: None), False)

        # --- worker: no publishers -> nothing sent ---
        check("worker no publishers", worker.run(outbox3), (0, 0))

        # --- worker: with a fake publisher, sends pending and marks sent ---
        class FakePub(publishers.Publisher):
            channel = "discord"
            sent_bodies = []

            def send(self, body):
                FakePub.sent_bodies.append(body)

        orig = publishers.configured_publishers
        publishers.configured_publishers = lambda: {"discord": FakePub()}
        try:
            sent, failed = worker.run(outbox3)
            check("worker sent count", sent, 2)
            check("worker failed count", failed, 0)
            check("worker sent bodies", len(FakePub.sent_bodies), 2)
            check("worker no pending left",
                  len(db.pending_deliveries(db.connect(outbox3))), 0)
            # A second run sends nothing (already sent, never resent).
            sent, _ = worker.run(outbox3)
            check("worker never resends", sent, 0)
        finally:
            publishers.configured_publishers = orig

        # --- worker: a failing publisher marks failed ---
        class FailPub(publishers.Publisher):
            channel = "discord"

            def send(self, body):
                raise publishers.PublisherError("HTTP 429: slow down")

        outbox6 = os.path.join(tmp, "outbox6.db")
        c6 = db.connect(outbox6)
        db.insert_message(c6, kind="entry", setup_id="y", ticker="BTC",
                          direction="long", venue="bitunix", entry_price=90000.0,
                          close_price=None, realized_pnl=None,
                          created_at="2026-12-06T10:00:00-08:00",
                          reason="r", body="BTC long opened",
                          channels=["discord"])
        publishers.configured_publishers = lambda: {"discord": FailPub()}
        try:
            sent, failed = worker.run(outbox6)
            check("worker failed count", (sent, failed), (0, 1))
            m6 = db.list_messages(db.connect(outbox6))[0]
            check("worker failed status", m6["deliveries"][0]["status"], "failed")
            check("worker failed error", "429" in (m6["deliveries"][0]["error"] or ""), True)
        finally:
            publishers.configured_publishers = orig

        # --- worker claim-before-send: exactly one worker sends ---
        # Two connections racing the same delivery: one claim wins.
        outbox7 = os.path.join(tmp, "outbox7.db")
        c7a = db.connect(outbox7)
        db.insert_message(c7a, kind="entry", setup_id="z", ticker="BTC",
                          direction="long", venue="bitunix", entry_price=90000.0,
                          close_price=None, realized_pnl=None,
                          created_at="2026-12-06T10:00:00-08:00",
                          reason="r", body="BTC long opened",
                          channels=["discord"])
        did7 = db.pending_deliveries(c7a)[0]["delivery_id"]
        c7b = db.connect(outbox7)
        wins = [db.claim_delivery(c7a, did7, 1000.0),
                db.claim_delivery(c7b, did7, 1000.0)]
        check("claim exactly one winner", sorted(wins), [False, True])

        # A fresh claim is not stolen: the worker sends nothing.
        FakePub.sent_bodies = []
        publishers.configured_publishers = lambda: {"discord": FakePub()}
        try:
            sent, failed = worker.run(outbox7, now=1100.0)
            check("worker fresh claim not stolen", (sent, failed), (0, 0))
            check("worker fresh claim nothing sent",
                  len(FakePub.sent_bodies), 0)
            # A stale claim past the bound is recovered and sent.
            sent, failed = worker.run(
                outbox7, now=1000.0 + worker.STALE_CLAIM_SECONDS + 1)
            check("worker stale claim recovered", (sent, failed), (1, 0))
            check("worker stale claim sent once",
                  FakePub.sent_bodies, ["BTC long opened"])
            m7 = db.list_messages(db.connect(outbox7))[0]
            check("worker stale claim ends sent",
                  m7["deliveries"][0]["status"], "sent")
            # Dry-run claims and recovers nothing.
            check("worker dry-run after sent",
                  worker.run(outbox7, dry_run=True), (0, 0))
        finally:
            publishers.configured_publishers = orig

        # A failed delivery is terminal: never reclaimed or resent.
        publishers.configured_publishers = lambda: {"discord": FakePub()}
        try:
            check("worker failed stays failed", worker.run(outbox6), (0, 0))
        finally:
            publishers.configured_publishers = orig

        # Migration: a pre-claim DB gains claimed_at, rows intact.
        outbox8 = os.path.join(tmp, "outbox8.db")
        raw = sqlite3.connect(outbox8)
        raw.executescript(
            "CREATE TABLE messages (id INTEGER PRIMARY KEY, kind TEXT NOT NULL,"
            " setup_id TEXT, ticker TEXT, direction TEXT, venue TEXT,"
            " entry_price REAL, close_price REAL, realized_pnl REAL,"
            " created_at TEXT NOT NULL, reason TEXT, body TEXT NOT NULL,"
            " UNIQUE(setup_id, kind));"
            "CREATE TABLE deliveries (id INTEGER PRIMARY KEY,"
            " message_id INTEGER NOT NULL REFERENCES messages(id),"
            " channel TEXT NOT NULL, status TEXT NOT NULL, sent_at TEXT,"
            " error TEXT, UNIQUE(message_id, channel));"
            "INSERT INTO messages VALUES (1, 'entry', 'old', 'BTC', 'long',"
            " 'bitunix', 1.0, NULL, NULL, '2026-12-01T00:00:00-08:00',"
            " 'r', 'old body');"
            "INSERT INTO deliveries VALUES (1, 1, 'discord', 'pending',"
            " NULL, NULL);")
        raw.commit()
        raw.close()
        c8 = db.connect(outbox8)
        cols8 = [r[1] for r in c8.execute("PRAGMA table_info(deliveries)")]
        check("migration adds claimed_at", "claimed_at" in cols8, True)
        check("migration keeps pending row",
              len(db.pending_deliveries(c8)), 1)
        check("migration row claimable",
              db.claim_delivery(c8, 1, 2000.0), True)

        # --- sync: --dest to a local dir ---
        dest = os.path.join(tmp, "journal-data")
        meta = sync_mod.sync(setups, outbox2, host="no-such-host",
                             data_dir="/opt/journal/data", dest=dest)
        check("sync setups count", meta["setups"], 27)  # 26 completed + 1 active
        check("sync images count", meta["images"], 8)
        check("sync outbox copied", os.path.exists(os.path.join(dest, "outbox.db")), True)
        check("sync setups copied",
              os.path.exists(os.path.join(dest, "setups", "completed",
                                          "xag-short-20261202.json")), True)
        check("sync image copied",
              os.path.exists(os.path.join(dest, "setups", "completed",
                                          "xag-short-20261202-review-4h-fvg.jpg")), True)
        check("sync meta written", os.path.exists(os.path.join(dest, "synced.json")), True)
        # The synced outbox.db is a valid mirror (read-only open works).
        mirror = db.connect_ro(os.path.join(dest, "outbox.db"))
        check("sync mirror readable", len(db.list_messages(mirror, limit=500)),
              entered + closed)
        mirror.close()

        # --- sync: remote run issues the ownership fix for the journal app ---
        # rsync -a preserves root ownership, which the journal app (user
        # `apps`) cannot read; the sync must chown the data dir after
        # copying, or the journal 502s once a real outbox.db lands.
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            sync_mod.sync(setups, outbox2, host="no-such-host",
                          data_dir="/opt/journal/data", dry_run=True)
        check("sync chown for journal app",
              "chown -R apps:apps /opt/journal/data" in buf.getvalue(), True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n%d passed, %d failed" % (PASS, FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
