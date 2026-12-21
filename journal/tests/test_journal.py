"""Tests for the journal app: render the real setup files and a real
backfilled outbox through the actual HTTP server, and check the pages.

Run: python3 tests/test_journal.py (from the repo root). Builds a test
data dir with the sync job (local --dest), backfills the outbox from the
real completed setups, starts the app on a scratch port, and fetches
each route. No network beyond localhost, no writes to the live workspace.
"""

import json
import os
import shutil
import sys
import tempfile
import threading
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from journal import app as app_mod
from journal import lib
from lib import paths
from outbox import db, sync as sync_mod, watcher

PASS = 0
FAIL = 0


def check(name, got, want=True):
    global PASS, FAIL
    ok = (got == want) if not isinstance(want, bool) else bool(got) == want
    if ok:
        PASS += 1
        print("ok: %s" % name)
    else:
        FAIL += 1
        print("FAIL: %s: got %r, want %r" % (name, got, want))


def fetch(port, path):
    url = "http://127.0.0.1:%d%s" % (port, path)
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def main():
    tmp = tempfile.mkdtemp(prefix="tpt-journal-test-")
    try:
        # Build a data dir the way the sync job does, from the real
        # setups: $TPT_HOME once migrated (ADR-0025), the legacy
        # live layout until the cutover lands.
        setups_src = paths.setups_dir("bitunix")
        if not os.path.isdir(os.path.join(setups_src, "completed")):
            setups_src = os.path.expanduser(
                "~/workspace/custom-connectors/custom.bitunix/setups")
        defaults_src = paths.bitunix_defaults_file()
        if not os.path.exists(defaults_src):
            defaults_src = os.path.expanduser(
                "~/workspace/goals/trading-setup-monitoring-and-paper-trading/"
                "hidden_files/bitunix-defaults.json")
        data_dir = os.path.join(tmp, "data")
        sync_mod.sync(setups_src, os.path.join(tmp, "no-outbox.db"),
                      host="no-such-host", data_dir="/opt/journal/data",
                      dest=data_dir, defaults_file=defaults_src)
        # Backfill an outbox from the real completed setups, then sync it in.
        outbox_db = os.path.join(tmp, "outbox.db")
        watcher.backfill(outbox_db, setups_src, channels=[], dry_run=False)
        shutil.copyfile(outbox_db, os.path.join(data_dir, "outbox.db"))
        # Re-write synced.json so the header shows a fresh sync.
        with open(os.path.join(data_dir, "synced.json")) as f:
            meta = json.load(f)
        meta["synced_at"] = lib.pt_now().isoformat()
        with open(os.path.join(data_dir, "synced.json"), "w") as f:
            json.dump(meta, f)

        # Start the app on a scratch port.
        from http.server import ThreadingHTTPServer
        journal = app_mod.Journal(data_dir)
        handler = app_mod.make_handler(journal)
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        server.journal = journal
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            st, trades = fetch(port, "/trades")
            check("trades 200", st, 200)
            for tid in ("xag-short-20261202", "xrp-short-1d-20261130",
                        "btc-short-1d-20261130", "btc-short-20261128",
                        "ltc-long-entry4557-20261127"):
                check("trades shows %s" % tid, tid in trades)
            check("trades hides a test", "xrp-long-tp098-20261126" not in trades)
            check("trades hides btc test", "btc-long-limit60600-20261126" not in trades)
            check("trades shows XAG pnl", "-31.11" in trades)
            check("trades shows XRP pnl", "+67.81" in trades)
            check("trades shows Never entered", "Never entered" in trades)
            check("trades shows hidden count", "20 test setup(s) hidden" in trades)
            check("trades no schema", "Outbox schema" not in trades)
            check("trades synced at", "Synced at:" in trades)

            st, detail = fetch(port, "/trade/xag-short-20261202")
            check("detail 200", st, 200)
            check("detail pnl", "-31.11" in detail)
            check("detail review note", "4h FVG I expected to hold" in detail)
            check("detail review chips", "direction wrong" in detail and "exit right" in detail)
            check("detail entry price", "44.57" in detail)
            check("detail exit price", "45.96" in detail)
            check("detail image", "xag-short-20261202-review-4h-fvg.jpg" in detail)
            check("detail image tag", "/images/xag-short-20261202-review-4h-fvg.jpg" in detail)
            check("detail terms trigger", "Market entry" in detail)
            check("detail no schema", "Outbox schema" not in detail)

            st, detail2 = fetch(port, "/trade/ltc-long-entry4557-20261127")
            check("ltc detail 200", st, 200)
            check("ltc never entered", "Never entered" in detail2)
            check("ltc no pnl", "Realized P" not in detail2 or "none" in detail2)

            st, msgs = fetch(port, "/messages")
            check("messages 200", st, 200)
            check("messages shows XAG exit", "XAG short closed (L -3.1%)" in msgs)
            check("messages shows XRP exit", "XRP short closed (W +6.9%)" in msgs)
            check("messages reason line", "Exit condition" in msgs)
            check("messages realized line", "Realized" in msgs and "-$31.11" in msgs)
            check("messages published text", "Entry: 44.57" in msgs)
            check("messages no schema", "Outbox schema" not in msgs)
            check("messages no field list", "messages record" not in msgs)
            check("messages no templates section", "What gets published" not in msgs)

            # The backfilled outbox: find the xag exit message id and open it.
            conn = db.connect_ro(os.path.join(data_dir, "outbox.db"))
            rows = db.list_messages(conn, limit=100)
            conn.close()
            xag_exit = [m for m in rows if m["setup_id"] == "xag-short-20261202"
                        and m["kind"] == "exit"][0]
            st, md = fetch(port, "/message/%d" % xag_exit["id"])
            check("msg detail 200", st, 200)
            check("msg detail body", "XAG short closed (L -3.1%)" in md)
            check("msg detail delivery", "Delivery" in md)
            check("msg detail no schema", "Outbox schema" not in md)

            st, stats = fetch(port, "/stats")
            check("stats 200", st, 200)
            check("stats total pnl", "-8.87" in stats)
            check("stats win rate", "25% (1 of 4)" in stats)
            check("stats uncategorized", "Uncategorized" in stats)
            check("stats scratch band", "0.10%" in stats)
            check("stats review breakdown", "Review breakdown" in stats)

            st, img = fetch(port, "/images/xag-short-20261202-review-4h-fvg.jpg")
            check("image 200", st, 200)
            check("image non-empty", len(img) > 1000)
            st, nf = fetch(port, "/images/../secret.txt")
            check("image traversal blocked", st, 404)
            st, nf2 = fetch(port, "/trade/no-such-trade")
            check("unknown trade 404", st, 404)
        finally:
            server.shutdown()
            server.server_close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n%d passed, %d failed" % (PASS, FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
