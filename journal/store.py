"""Journal data store: load the synced setup files, the outbox mirror,
and the sync metadata. Read-only; nothing here writes.

A trade is one setup file. Test trades (margin under the threshold) are
hidden from Trades and excluded from Stats. Unentered setups show as
"Never entered". No IBKR in v1: only Bitunix setups are loaded.
"""

import glob
import json
import os

from journal import lib


def load_defaults(data_dir):
    """The Bitunix defaults (dict) and its mtime, from the synced copy.
    Returns (None, None) when the file is missing."""
    path = os.path.join(data_dir, "bitunix-defaults.json")
    return lib.load_bitunix_defaults(path)


def load_display_timezone(data_dir):
    """The display zone from the synced display-timezone.json
    (beside bitunix-defaults.json); default America/Los_Angeles."""
    return lib.read_display_timezone(
        os.path.join(data_dir, "display-timezone.json"))


def load_setups(setups_dir, defaults=None, defaults_mtime=None):
    """All Bitunix setup files (active + completed) as trade dicts,
    newest first. Each dict carries the setup's own fields plus computed
    ones: margin, is_test, outcome, base symbol, created/closed times.
    Test trades are included here with is_test=True; the render layer
    hides them (so the count of hidden tests is available)."""
    trades = []
    for sub in ("", "completed"):
        d = os.path.join(setups_dir, sub) if sub else setups_dir
        if not os.path.isdir(d):
            continue
        for path in sorted(glob.glob(os.path.join(d, "*.json"))):
            try:
                with open(path) as f:
                    s = json.load(f)
            except (OSError, ValueError):
                continue
            if (s.get("venue") or "").lower() != "bitunix":
                continue
            s = dict(s)
            s["_margin"] = lib.margin_usd(s, defaults, defaults_mtime)
            s["_is_test"] = lib.is_test_trade(s, defaults, defaults_mtime)
            # Price-based outcome (entry vs exit, scratch within
            # +/-0.10%); only a position that actually closed can
            # have one. Net realized P&L never classifies.
            s["_outcome"] = (
                lib.outcome(s.get("direction"), s.get("entry_price"),
                            s.get("close_price"))
                if s.get("status") in lib.CLOSED_WITH_POSITION else None)
            s["_base"] = lib.base_symbol(s.get("symbol"))
            s["_created_dt"] = lib.parse_iso(s.get("created"))
            s["_closed_dt"] = lib.parse_iso(s.get("closed_at"))
            s["_images"] = s.get("images") or []
            trades.append(s)
    trades.sort(key=lambda s: s.get("created") or "", reverse=True)
    return trades


def shown_trades(trades):
    """Trades to display: test trades hidden."""
    return [t for t in trades if not t["_is_test"]]


def load_messages(outbox_db, limit=200):
    """Messages newest first, each with its deliveries. Empty list when
    the outbox mirror does not exist yet (no sync yet)."""
    if not outbox_db or not os.path.exists(outbox_db):
        return []
    from outbox import db
    conn = db.connect_ro(outbox_db)
    try:
        # Entry/exit/digest only: monitor_report and heartbeat rows
        # are Telegram feed deliveries (48 a day), not journal
        # events; including them would flood the Message log.
        return db.list_messages(
            conn, limit=limit, kinds=("entry", "exit", "digest"))
    finally:
        conn.close()


def load_message(outbox_db, msg_id):
    """One message with its deliveries, or None."""
    if not outbox_db or not os.path.exists(outbox_db):
        return None
    from outbox import db
    conn = db.connect_ro(outbox_db)
    try:
        return db.get_message(conn, msg_id)
    finally:
        conn.close()


def load_synced(data_dir):
    """The sync metadata dict (synced_at, counts), or None when no sync
    has run yet."""
    path = os.path.join(data_dir, "synced.json")
    if not os.path.exists(path):
        return None
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def count_digest_holdings(body):
    """How many positions a digest body lists. The body is built by
    build_digest_body: after the headline, each holding is a block whose
    first line is "{BASE} {direction}" and whose second line starts with
    "Entry:". Returns 0 when the body is not a digest body."""
    if not body:
        return 0
    lines = body.splitlines()
    n = 0
    for i, line in enumerate(lines):
        if line.endswith(" long") or line.endswith(" short"):
            if i + 1 < len(lines) and lines[i + 1].startswith("Entry:"):
                n += 1
    return n
