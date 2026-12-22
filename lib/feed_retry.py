"""Feed-down retry state (ADR-0036).

The regular monitor poll runs at :01 and :31 PT. When a run finds a
needed bar feed stale (blind) or an open position's checker feed down,
the run records a retry window in ``$TPT_HOME/state/feed-retry.json``:
a retry-only invocation every five minutes re-runs the full monitor
until the feed recovers or the next regular poll arrives, whichever
comes first. The regular poll always owns its own minute; a retry
never runs at :01/:31 and never extends past that poll.

State is written only by a live monitor run, under the monitor run
lock, so a retry invocation reading it under the same lock can never
race the run that wrote it. A missing or unreadable state file reads
as no retry pending: the next regular poll still runs, so a lost
state file degrades to the old 30-minute cadence, never to a guess.
"""

import datetime as dt
import json
import os

import atomic  # lib/atomic.py
from setup import PT, parse_iso

STATE_FILENAME = "feed-retry.json"
RETRY_INTERVAL = dt.timedelta(minutes=5)
POLL_MINUTES = (1, 31)


def is_poll_time(now):
    """True in a regular poll minute (:01/:31 PT)."""
    return now.astimezone(PT).minute in POLL_MINUTES


def next_poll(now):
    """The next regular poll instant strictly after `now`."""
    local = now.astimezone(PT).replace(second=0, microsecond=0)
    for _ in range(3):
        for minute in POLL_MINUTES:
            candidate = local.replace(minute=minute)
            if candidate > now.astimezone(PT):
                return candidate
        local = (local + dt.timedelta(hours=1)).replace(minute=0)
    raise AssertionError("no poll found")  # pragma: no cover


def state_path(state_dir):
    return os.path.join(state_dir, STATE_FILENAME)


def read_state(state_dir):
    """The pending retry state, or None. Unreadable or malformed
    state is no retry pending (the regular poll is the backstop)."""
    try:
        with open(state_path(state_dir), encoding="utf-8") as f:
            state = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(state, dict):
        return None
    try:
        state["_next_retry_at"] = parse_iso(state["next_retry_at"])
        state["_deadline"] = parse_iso(state["deadline"])
    except (KeyError, TypeError, ValueError):
        return None
    if state["_next_retry_at"] is None or state["_deadline"] is None:
        return None
    return state


def due(state, now):
    """True when a retry-only invocation at `now` should run: a retry
    is pending, its five minutes are up, the next regular poll has
    not arrived, and this is not the poll minute itself."""
    if state is None or is_poll_time(now):
        return False
    return state["_next_retry_at"] <= now < state["_deadline"]


def update(state_dir, now, reasons):
    """Record this run's feed-down verdict and return the handoff
    summary. `reasons` is a list of dicts (setup_id, venue, detail);
    empty means the feed recovered (or never went down), which
    clears any pending retry. A still-down feed keeps the original
    deadline: retries stop at the next regular poll no matter how
    many retry runs saw the outage."""
    if not reasons:
        try:
            os.unlink(state_path(state_dir))
        except OSError:
            pass
        return {"pending": False}
    existing = read_state(state_dir)
    if existing is not None and now < existing["_deadline"]:
        deadline = existing["_deadline"]
        first_seen = existing.get("first_seen_at") \
            or now.astimezone(PT).isoformat()
    else:
        deadline = next_poll(now)
        first_seen = now.astimezone(PT).isoformat()
    next_retry = now + RETRY_INTERVAL
    state = {
        "version": 1,
        "first_seen_at": first_seen,
        "next_retry_at": next_retry.astimezone(PT).isoformat(),
        "deadline": deadline.astimezone(PT).isoformat(),
        "reasons": reasons,
    }
    atomic.atomic_write_json(state_path(state_dir), state)
    return {
        "pending": True,
        "next_retry_at": state["next_retry_at"]
        if next_retry < deadline else None,
        "deadline": state["deadline"],
        "reasons": reasons,
    }
