"""Setup mirror freshness: canonical source hash + refresh marker.

The Chart Space runs on a separate host with its own filesystem
and DB (platform fact, Dec 20 2026): it cannot see
$TPT_HOME/setups, so the Manage pane reads setup rows the agent
mirrors into the Space DB (chart/app/space/scripts/
tpt_setups_rows.py -> importTptSetups). That mirror used to
refresh only when someone tapped Sync, so it could sit stale
silently while the pane labeled it with nothing but an import
time.

This module is the freshness contract that ends the silent
stale (ADR-0028):

- `source_hash` is a canonical sha256 over the ACTIVE setup
  files (top level of setups/<venue>/, terminal statuses
  excluded because the pane never shows them, unreadable files
  included because they change the unreadable count). Same
  files, same hash, on every path that computes it: monitor,
  create/edit/close CLIs, and the rows script all hash the
  exact raw bytes through here.
- Every rows payload carries generated_at / source_hash /
  trigger metadata, preserved through import and list, so the
  pane can label a mirror STALE (older than the client's
  threshold, or missing hash/generated_at from a pre-contract
  payload) instead of dressing it up as current.
- `refresh_info` compares the current hash against the last
  recorded marker ($TPT_HOME/state/setup-mirror.json) and
  reports refresh_needed. The marker records the last hash a
  refresh was ANNOUNCED for (monitor handoff, successful CLI
  mutation), which dedupes announcements; it is not proof the
  import landed. Proof is the agent verifying the imported
  hash matches, and the client's stale label is the backstop
  when an announcement is missed. Nothing here writes setup
  files, places orders, or talks to a venue: display only.
"""

import datetime as dt
import hashlib
import json
import os

import atomic
import paths

MARKER_FILENAME = "setup-mirror.json"

# Keep in step with lib/setup.py TERMINAL_STATUSES (a test pins
# the equality). Duplicated, like the rows script's copy, so
# this module stays importable without the store.
TERMINAL_STATUSES = {
    "closed_past_target", "closed_exit", "closed_tp",
    "closed_other", "closed_manual",
    "trigger_failed", "expired", "discarded",
}

# Triggers named in payloads/handoffs. Free-form at the edges
# (the rows script accepts any short token) so a future caller
# needs no schema change; these are the ones the system emits.
TRIGGERS = ("monitor", "create", "edit", "close", "manual",
            "auto", "files")


def _is_terminal(raw):
    """True when raw bytes parse to a setup dict in a terminal
    status (excluded from the hash: the pane never shows it, so
    its bytes changing must not churn refresh announcements).
    Unreadable/non-object files are NOT terminal: they are part
    of the mirrored truth (the unreadable count)."""
    if raw is None:
        return False
    try:
        parsed = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        return False
    return (isinstance(parsed, dict)
            and parsed.get("status") in TERMINAL_STATUSES)


def source_hash_entries(entries):
    """Canonical hash over (venue, filename, raw_bytes|None)
    entries. Sorted by (venue, filename) so discovery order
    never matters; each entry is length-framed so no two file
    sets can collide by concatenation. None (unreadable) hashes
    as a distinct marker, never as an empty file."""
    digest = hashlib.sha256()
    for venue, name, raw in sorted(entries,
                                   key=lambda e: (e[0], e[1])):
        if _is_terminal(raw):
            continue
        digest.update(venue.encode("utf-8"))
        digest.update(b"\x00")
        digest.update(name.encode("utf-8"))
        digest.update(b"\x00")
        if raw is None:
            digest.update(b"unreadable\x00")
        else:
            digest.update(str(len(raw)).encode("ascii"))
            digest.update(b"\x00")
            digest.update(raw)
        digest.update(b"\x00")
    return digest.hexdigest()


def read_entries(setups_root):
    """(venue, filename, raw_bytes|None) for every top-level
    setup file under setups_root/<venue>/. A missing root or
    venue dir is an empty set, not an error: a fresh home has
    no setups and its hash is the empty hash. completed/ is
    never read."""
    entries = []
    for venue in paths.VENUES:
        venue_dir = os.path.join(setups_root, venue)
        try:
            names = sorted(os.listdir(venue_dir))
        except OSError:
            continue
        for name in names:
            if not name.endswith(".json"):
                continue
            try:
                with open(os.path.join(venue_dir, name), "rb") as f:
                    raw = f.read()
            except OSError:
                raw = None
            entries.append((venue, name, raw))
    return entries


def source_hash(setups_root=None, home=None, entries=None):
    """Hash of the active setup files under setups_root (default
    $TPT_HOME/setups), or of explicit entries when the caller
    already read the bytes (the rows script hashes exactly what
    it formatted, so hash and rows can never describe different
    snapshots)."""
    if entries is None:
        root = setups_root or paths.setups_dir(home=home)
        entries = read_entries(root)
    return source_hash_entries(entries)


def payload_metadata(trigger, setups_root=None, home=None,
                     entries=None, now=None):
    """The freshness metadata every rows payload carries:
    generated_at (when the snapshot was taken, UTC ISO),
    source_hash (of the exact bytes formatted), trigger (what
    asked for the refresh)."""
    now = now or dt.datetime.now(dt.timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=dt.timezone.utc)
    return {
        "generated_at": now.astimezone(dt.timezone.utc).isoformat(),
        "source_hash": source_hash(setups_root=setups_root,
                                   home=home, entries=entries),
        "trigger": trigger,
    }


def marker_path(state_dir):
    return os.path.join(state_dir, MARKER_FILENAME)


def read_marker(state_dir):
    """The last recorded marker dict, or None when absent,
    unreadable, or malformed. A corrupt marker reads as no
    marker, so refresh_needed comes back True: loud, never a
    silent assume-fresh."""
    try:
        with open(marker_path(state_dir), encoding="utf-8") as f:
            marker = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(marker, dict) \
            or not isinstance(marker.get("source_hash"), str):
        return None
    return marker


def setups_root_for(path=None, state_dir=None):
    """Derive the setups root for a CLI that was handed one setup
    file and/or a state dir, without ever falling back to the
    live home (a test or a stray path must not read or mark the
    real setups):

    - <root>/<venue>/<id>.json and <root>/<venue>/completed/
      <id>.json derive <root> from the path (the production
      shapes; the edit CLI also decorates completed/ files);
    - a state dir named "state" derives its sibling setups/
      ($TPT_HOME/state beside $TPT_HOME/setups);
    - anything else derives None, and refresh_info reports the
      hash as unknown with refresh_needed True.
    """
    if path:
        parent = os.path.dirname(os.path.abspath(path))
        if os.path.basename(parent) in paths.VENUES:
            return os.path.dirname(parent)
        grand = os.path.dirname(parent)
        if os.path.basename(parent) == "completed" \
                and os.path.basename(grand) in paths.VENUES:
            return os.path.dirname(grand)
    if state_dir:
        state = os.path.abspath(state_dir)
        if os.path.basename(state) == "state":
            return os.path.join(os.path.dirname(state), "setups")
    return None


def refresh_info(trigger, setups_root=None, state_dir=None,
                 home=None, entries=None, now=None,
                 write_marker=False):
    """Freshness verdict for one trigger point.

    Returns {source_hash, generated_at, trigger, refresh_needed,
    previous_source_hash, marker_updated} plus "error" only when
    something failed. refresh_needed is True when the current
    hash differs from the last recorded marker (or there is no
    usable marker). With write_marker (a live monitor run, a
    successful CLI mutation; never a dry-run), a changed hash is
    recorded as the new marker so the same change is announced
    once. A marker write failure never fails the caller (the
    trade already happened): it lands in "error" with
    marker_updated False and refresh_needed still True, so the
    next trigger re-announces instead of going silent.
    """
    now = now or dt.datetime.now(dt.timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=dt.timezone.utc)
    generated_at = now.astimezone(dt.timezone.utc).isoformat()
    info = {
        "source_hash": None,
        "generated_at": generated_at,
        "trigger": trigger,
        "refresh_needed": True,
        "previous_source_hash": None,
        "marker_updated": False,
    }
    root = setups_root
    if root is None and entries is None:
        root = paths.setups_dir(home=home)
    marker_dir = state_dir
    if marker_dir is None:
        marker_dir = paths.state_dir(home=home)
    try:
        current = source_hash(setups_root=root, entries=entries)
    except Exception as e:  # never break a trade over a mirror
        info["error"] = ("setup mirror hash failed: %s"
                         % str(e)[:200])
        return info
    info["source_hash"] = current
    marker = read_marker(marker_dir)
    previous = marker.get("source_hash") if marker else None
    info["previous_source_hash"] = previous
    info["refresh_needed"] = previous != current
    if write_marker and info["refresh_needed"]:
        try:
            os.makedirs(marker_dir, exist_ok=True)
            atomic.atomic_write_json(marker_path(marker_dir), {
                "source_hash": current,
                "generated_at": generated_at,
                "trigger": trigger,
            })
            info["marker_updated"] = True
        except Exception as e:
            info["error"] = ("setup mirror marker write failed: %s"
                             % str(e)[:200])
    return info


def unknown_info(trigger, reason, now=None):
    """Refresh info when the setups root cannot be derived: hash
    unknown, refresh needed, reason named. Never a guessed hash
    and never a marker write against some other home."""
    now = now or dt.datetime.now(dt.timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=dt.timezone.utc)
    return {
        "source_hash": None,
        "generated_at": now.astimezone(dt.timezone.utc).isoformat(),
        "trigger": trigger,
        "refresh_needed": True,
        "previous_source_hash": None,
        "marker_updated": False,
        "error": reason,
    }
