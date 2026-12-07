"""Journal web app: a read-only mirror, served over HTTP with only the
standard library.

Routes:
  /            -> /trades
  /trades[?filter=...&view=compact]   Trades tab
  /trade/<id>                          Trade detail page
  /messages                            Messages tab (the log only)
  /message/<id>                        Message detail
  /stats                               Stats tab
  /images/<file>                       a chart image from the synced setups

Reads only: the synced setup files, the outbox mirror .db (opened
read-only per request, so a replaced mirror file is picked up on the
next request), the Bitunix defaults, and synced.json. No write
endpoints, no edit controls, no retry buttons, no secrets. Every page
shows the "synced at" time in PT.

Run: python3 -m journal.app [--data-dir DIR] [--host H] [--port P]
  from the repo root, or: python3 journal/app.py (same flags).
"""

import argparse
import mimetypes
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from journal import config, lib, render, store

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp"}


class Journal:
    """Per-request data access. Fresh reads every request, so a new sync
    is visible without restarting the server."""

    def __init__(self, data_dir, scratch_band):
        self.data_dir = data_dir
        self.setups_dir = os.path.join(data_dir, "setups")
        self.outbox_db = os.path.join(data_dir, "outbox.db")
        self.scratch_band = scratch_band

    def load(self):
        defaults, defaults_mtime = store.load_defaults(self.data_dir)
        trades = store.load_setups(self.setups_dir, defaults, defaults_mtime,
                                   scratch_band=self.scratch_band)
        messages = store.load_messages(self.outbox_db)
        synced = store.load_synced(self.data_dir)
        return {
            "defaults": defaults,
            "defaults_mtime": defaults_mtime,
            "trades": trades,
            "messages": messages,
            "synced": synced,
        }

    def trade(self, trade_id):
        data = self.load()
        for t in data["trades"]:
            if t["id"] == trade_id:
                return t, data
        return None, data

    def message(self, msg_id):
        data = self.load()
        m = store.load_message(self.outbox_db, msg_id)
        return m, data

    def image_path(self, filename):
        """Resolve an image filename to a path inside the setups dir.
        Rejects anything that is not a plain image filename in the synced
        setups tree (no traversal, no absolute paths)."""
        if not filename or "/" in filename or "\\" in filename:
            return None
        if filename.startswith("."):
            return None
        if os.path.splitext(filename)[1].lower() not in IMAGE_EXTS:
            return None
        for sub in ("", "completed"):
            d = os.path.join(self.setups_dir, sub) if sub else self.setups_dir
            path = os.path.join(d, filename)
            if os.path.isfile(path):
                return path
        return None


def make_handler(journal):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

        def _send(self, status, body, content_type="text/html; charset=utf-8"):
            data = body if isinstance(body, bytes) else body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)

        def _page(self, title, active, body, status=200):
            data = self.server.journal.load()
            html = render.page(title, active,
                               render.sync_html(data["synced"], config.STALE_MINUTES),
                               body)
            self._send(status, html)

        def do_GET(self):
            self._handle()

        def do_HEAD(self):
            self._handle()

        def _handle(self):
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)
            j = self.server.journal
            if path in ("/", "/trades"):
                data = j.load()
                filt = (qs.get("filter") or ["all"])[0]
                compact = (qs.get("view") or [""])[0] == "compact"
                hidden = sum(1 for t in data["trades"] if t.get("_is_test"))
                self._page("Trading journal - Trades", "trades",
                           render.view_trades(data["trades"], filt, compact, hidden))
                return
            if path.startswith("/trade/"):
                trade_id = unquote(path[len("/trade/"):])
                t, data = j.trade(trade_id)
                if t is None:
                    self._page("Trading journal - Not found", "trades",
                               '<div class="empty">No trade with id %s.</div>'
                               % render.esc(trade_id), status=404)
                    return
                shown = store.shown_trades(data["trades"])
                self._page("Trading journal - %s" % t["id"], "trades",
                           render.view_detail(t, shown, data["defaults"],
                                              data["defaults_mtime"]))
                return
            if path == "/messages":
                data = j.load()
                self._page("Trading journal - Messages", "messages",
                           render.view_messages(data["messages"]))
                return
            if path.startswith("/message/"):
                try:
                    msg_id = int(unquote(path[len("/message/"):]))
                except ValueError:
                    self._page("Trading journal - Not found", "messages",
                               '<div class="empty">No such message.</div>', status=404)
                    return
                m, _data = j.message(msg_id)
                if m is None:
                    self._page("Trading journal - Not found", "messages",
                               '<div class="empty">No message #%d.</div>' % msg_id,
                               status=404)
                    return
                self._page("Trading journal - Message #%d" % msg_id, "messages",
                           render.view_msg_detail(m))
                return
            if path == "/stats":
                data = j.load()
                self._page("Trading journal - Stats", "stats",
                           render.view_stats(data["trades"], j.scratch_band))
                return
            if path.startswith("/images/"):
                filename = unquote(path[len("/images/"):])
                fpath = j.image_path(filename)
                if fpath is None:
                    self._send(404, "not found", "text/plain")
                    return
                ctype, _ = mimetypes.guess_type(fpath)
                with open(fpath, "rb") as f:
                    self._send(200, f.read(), ctype or "application/octet-stream")
                return
            self._page("Trading journal - Not found", "trades",
                       '<div class="empty">No such page.</div>', status=404)

    return Handler


def serve(data_dir=None, host=None, port=None, scratch_band=None):
    data_dir = data_dir or config.DATA_DIR
    host = host if host is not None else config.HOST
    port = port if port is not None else config.PORT
    scratch_band = scratch_band if scratch_band is not None else config.SCRATCH_BAND_USD
    journal = Journal(data_dir, scratch_band)
    handler = make_handler(journal)
    server = ThreadingHTTPServer((host, port), handler)
    server.journal = journal
    print("journal serving %s on http://%s:%d (read-only)" % (data_dir, host, port))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return server


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--data-dir", default=None)
    ap.add_argument("--host", default=None)
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--scratch-band", type=float, default=None)
    args = ap.parse_args(argv)
    serve(data_dir=args.data_dir, host=args.host, port=args.port,
          scratch_band=args.scratch_band)
    return 0


if __name__ == "__main__":
    sys.exit(main())
