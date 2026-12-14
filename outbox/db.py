"""Outbox SQLite database: schema and helpers.

One outbox lives on the agent VM only. Two tables:

- messages: one row per publishable event (entry, exit, 8pm digest,
  and the telegram-only monitor_report / heartbeat feed rows).
  The body is the exact published text, stored as sent. Size and realized
  P&L never go into the body, but realized_pnl is stored here for the
  journal's own use (Realized line, Stats).
- deliveries: one row per message per channel (discord, telegram).

Schema note: the design doc's schema appendix has no `reason` column,
but the Messages tab log card renders a Reason line on its own line, and
that reason is not derivable from the body (the body carries only a short
"Reason: ..." phrase for exits, and no reason at all for entries). So the
messages table carries a `reason` TEXT column, fixed at insert time, so
the journal renders what was published without re-deriving it from the
setup file. The design doc appendix should gain this column too.

Claim-before-send: the worker claims a delivery (pending -> sending,
claimed_at stamped) in one UPDATE before sending, so two overlapping
workers can never both send the same delivery. A claim older than the
worker's stale bound (a crashed worker) is recovered to pending.

Dedup: a setup enters once and exits once, so (setup_id, kind) is unique
for entry/exit rows (setup_id NOT NULL there). A digest has NULL setup_id
and is deduped by the digest job checking for today's digest before insert.
Inserts use INSERT OR IGNORE so a re-run never double-inserts.
"""

import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    setup_id TEXT,
    ticker TEXT,
    direction TEXT,
    venue TEXT,
    entry_price REAL,
    close_price REAL,
    realized_pnl REAL,
    created_at TEXT NOT NULL,
    reason TEXT,
    body TEXT NOT NULL,
    UNIQUE(setup_id, kind)
);

CREATE TABLE IF NOT EXISTS deliveries (
    id INTEGER PRIMARY KEY,
    message_id INTEGER NOT NULL REFERENCES messages(id),
    channel TEXT NOT NULL,
    status TEXT NOT NULL,
    sent_at TEXT,
    error TEXT,
    claimed_at REAL,
    UNIQUE(message_id, channel)
);

CREATE INDEX IF NOT EXISTS idx_messages_created ON messages(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_deliveries_status ON deliveries(status);
"""

CHANNELS = ("discord", "telegram")


def connect(path):
    """Open the outbox DB, creating it and the schema if needed.
    Migrates a pre-claim DB in place (adds deliveries.claimed_at);
    existing rows are unaffected."""
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    # Overlapping workers/watcher contend for the write lock; wait for
    # it briefly instead of failing with "database is locked".
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.executescript(SCHEMA)
    cols = [r[1] for r in conn.execute("PRAGMA table_info(deliveries)")]
    if "claimed_at" not in cols:
        conn.execute("ALTER TABLE deliveries ADD COLUMN claimed_at REAL")
    conn.commit()
    return conn


def connect_ro(path):
    """Open the outbox DB read-only (for the journal app)."""
    conn = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def insert_message(conn, kind, setup_id, ticker, direction, venue,
                   entry_price, close_price, realized_pnl, created_at,
                   reason, body, channels=()):
    """Insert a message row plus one pending delivery row per channel.

    Returns the message id, or None when the (setup_id, kind) row already
    exists (dedup: a re-run never double-inserts).

    NULL setup_id (Batch H P2): SQLite UNIQUE treats NULLs as
    distinct, so an entry/exit row with setup_id NULL would bypass
    dedup entirely and double-publish on every re-run. Only a
    digest may carry NULL setup_id, and a digest is deduped by PT
    date inside a BEGIN IMMEDIATE transaction, so two overlapping
    digest runs cannot both pass the exists-check and insert.
    Anything else fails loudly instead of inserting undedupable.
    """
    if kind == "digest":
        if setup_id is not None:
            raise ValueError(
                "digest message must carry setup_id None, got %r"
                % (setup_id,))
        conn.execute("BEGIN IMMEDIATE")
        try:
            if digest_exists_for_date(conn, str(created_at)[:10]):
                conn.commit()
                return None
            return _insert_message_row(
                conn, kind, setup_id, ticker, direction, venue,
                entry_price, close_price, realized_pnl, created_at,
                reason, body, channels)
        except Exception:
            conn.rollback()
            raise
    if not setup_id:
        raise ValueError(
            "%s message with setup_id %r would bypass (setup_id, "
            "kind) dedup; refusing to insert" % (kind, setup_id))
    return _insert_message_row(
        conn, kind, setup_id, ticker, direction, venue,
        entry_price, close_price, realized_pnl, created_at,
        reason, body, channels)


def _insert_message_row(conn, kind, setup_id, ticker, direction, venue,
                        entry_price, close_price, realized_pnl,
                        created_at, reason, body, channels):
    cur = conn.execute(
        "INSERT OR IGNORE INTO messages "
        "(kind, setup_id, ticker, direction, venue, entry_price, "
        " close_price, realized_pnl, created_at, reason, body) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (kind, setup_id, ticker, direction, venue, entry_price,
         close_price, realized_pnl, created_at, reason, body))
    if cur.rowcount == 0:
        conn.commit()
        return None
    msg_id = cur.lastrowid
    for ch in channels:
        conn.execute(
            "INSERT OR IGNORE INTO deliveries (message_id, channel, status) "
            "VALUES (?, ?, 'pending')", (msg_id, ch))
    conn.commit()
    return msg_id


def get_message(conn, msg_id):
    """One message row with its deliveries, or None."""
    row = conn.execute("SELECT * FROM messages WHERE id = ?", (msg_id,)).fetchone()
    if row is None:
        return None
    d = dict(row)
    d["deliveries"] = [dict(r) for r in conn.execute(
        "SELECT * FROM deliveries WHERE message_id = ? ORDER BY channel",
        (msg_id,))]
    return d


def list_messages(conn, limit=200, kinds=None):
    """All messages newest first, each with its deliveries.
    `kinds` restricts to those message kinds (the journal Message
    log shows entry/exit/digest; monitor_report and heartbeat rows
    are feed deliveries, not journal events, and at 48 a day they
    would push real entries out of the log window)."""
    if kinds:
        marks = ",".join("?" for _ in kinds)
        rows = conn.execute(
            "SELECT * FROM messages WHERE kind IN (%s) "
            "ORDER BY created_at DESC, id DESC LIMIT ?" % marks,
            tuple(kinds) + (limit,)).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM messages ORDER BY created_at DESC, id DESC "
            "LIMIT ?", (limit,)).fetchall()
    out = []
    for row in rows:
        d = dict(row)
        d["deliveries"] = [dict(r) for r in conn.execute(
            "SELECT * FROM deliveries WHERE message_id = ? ORDER BY channel",
            (d["id"],))]
        out.append(d)
    return out


def pending_deliveries(conn):
    """Pending deliveries with their message, oldest first."""
    rows = conn.execute(
        "SELECT d.id AS delivery_id, d.channel, m.* FROM deliveries d "
        "JOIN messages m ON m.id = d.message_id "
        "WHERE d.status = 'pending' ORDER BY m.created_at, m.id").fetchall()
    return [dict(r) for r in rows]


def claim_delivery(conn, delivery_id, claimed_at):
    """Claim one pending delivery for sending (pending -> sending) in
    a single UPDATE. Returns True when this caller won the claim;
    False when another worker already claimed, sent, or failed it.
    Only the winner may send."""
    cur = conn.execute(
        "UPDATE deliveries SET status = 'sending', claimed_at = ? "
        "WHERE id = ? AND status = 'pending'", (claimed_at, delivery_id))
    conn.commit()
    return cur.rowcount == 1


def recover_stale_claims(conn, now, stale_after):
    """Return deliveries stuck in 'sending' past the stale bound to
    'pending' (their worker crashed after claiming). A claim with no
    timestamp is treated as stale. Returns how many were recovered.
    Fresh claims are never touched."""
    cur = conn.execute(
        "UPDATE deliveries SET status = 'pending', claimed_at = NULL "
        "WHERE status = 'sending' "
        "AND (claimed_at IS NULL OR claimed_at <= ?)",
        (now - stale_after,))
    conn.commit()
    return cur.rowcount


def mark_sent(conn, delivery_id, sent_at, claimed_at=None):
    """Mark sent, guarded by claim ownership when claimed_at is
    given (Batch F item 21): only the worker still holding the
    claim may settle it. Returns True when the row was settled."""
    if claimed_at is None:
        cur = conn.execute(
            "UPDATE deliveries SET status = 'sent', sent_at = ?, "
            "error = NULL, claimed_at = NULL WHERE id = ?",
            (sent_at, delivery_id))
    else:
        cur = conn.execute(
            "UPDATE deliveries SET status = 'sent', sent_at = ?, "
            "error = NULL, claimed_at = NULL WHERE id = ? "
            "AND status = 'sending' AND claimed_at = ?",
            (sent_at, delivery_id, claimed_at))
    conn.commit()
    return cur.rowcount == 1


def mark_failed(conn, delivery_id, error, claimed_at=None):
    # 'failed' is terminal (retry is from chat, never automatic), so
    # a failed delivery is never claimable again. Guarded by claim
    # ownership like mark_sent; returns True when settled.
    if claimed_at is None:
        cur = conn.execute(
            "UPDATE deliveries SET status = 'failed', error = ?, "
            "claimed_at = NULL WHERE id = ?", (error, delivery_id))
    else:
        cur = conn.execute(
            "UPDATE deliveries SET status = 'failed', error = ?, "
            "claimed_at = NULL WHERE id = ? "
            "AND status = 'sending' AND claimed_at = ?",
            (error, delivery_id, claimed_at))
    conn.commit()
    return cur.rowcount == 1


def digest_exists_for_date(conn, pt_date):
    """True when a digest row already exists for the given PT date (YYYY-MM-DD)."""
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM messages WHERE kind = 'digest' "
        "AND substr(created_at, 1, 10) = ?", (pt_date,)).fetchone()
    return row["n"] > 0


def message_exists(conn, setup_id, kind):
    if not setup_id:
        raise ValueError("message_exists needs a setup_id; NULL "
                         "never matches in SQL and would silently "
                         "report no duplicate")
    """True when an entry/exit row already exists for this setup."""
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM messages WHERE setup_id = ? AND kind = ?",
        (setup_id, kind)).fetchone()
    return row["n"] > 0
