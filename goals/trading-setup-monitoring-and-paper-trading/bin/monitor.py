#!/usr/bin/env python3
"""Scripted trading monitor — the mechanical run of skill §4.

Implements the monitor loop from ~/workspace/custom-skills/local-trading/SKILL.md
§4 exactly as the skill defines it: connectivity first, the setup loop (checkers
as subprocesses), the full state machine and entry/exit flows, Format 1 report
rendering, main-chat one-liners, the 20:01 heartbeat, and run logging.

Deterministic: given the same setup files, the same bar data, and the same API
responses, it produces the same outputs. No LLM calls, no randomness. The only
time-dependent inputs are the explicit time-based rules (max_wait from `created`,
the 20:01 PT heartbeat, and the offline/expired/stale "since" times, which are carried
forward from the previous run's log).

The cron agent runs this script, reads the handoff file
(hidden_files/last-run.json), posts the report/notes/heartbeat, and handles only
what the script flags. The agent does not re-decide the script's decisions.

Error rule (the most important part): on ANY checker error, unexpected API
response, or unrecognized state, the script STOPS that setup (leaves its file
unchanged, places or cancels no order for it), records the error with a
"NEEDS AGENT" marker in the log and the handoff, and continues with the other
setups. It never guesses, never places or cancels an order on ambiguous state,
and never treats an error as a trigger, a close, or a no-trigger.

Usage:
  monitor.py [--dry-run] [--setup-dir DIR] [--out-dir DIR]
             [--force-venue-down ibkr|bitunix]
             [--force-venue-expired ibkr|bitunix] [--now ISO]
  --dry-run: do everything except place/cancel orders and modify setup files.
             Each action the script WOULD take is logged and recorded in the
             handoff file as a `dry_run_actions` list.
  --setup-dir: scan setup files from DIR instead of the live setups dirs.
               DIR must contain `bitunix/` and `ibkr/` subdirs (each with
               `setups/` inside), or be a single venue's setups dir.
  --out-dir: write last-run.json and the run log to DIR instead of hidden_files.
  --force-venue-down: simulate a venue being unreachable (testing only).
  --force-venue-expired: simulate a venue answering 401, session expired
             (testing only).
  --now: run as if the current time were ISO (testing only; PT assumed if no
         offset is given).
  --mock-checker FILE: JSON mapping setup id -> canned checker output dict.
         When loaded, the script uses the canned output for that setup
         instead of running the real checker (testing only). Lets a dry-run
         scenario force an exact checker result (trigger, past_target,
         exit_hit, market_close_trigger) regardless of live bar data.
  --mock-venue FILE: JSON mapping "METHOD path" -> canned venue response.
         Exact match first, then longest-prefix match. When loaded, the
         venue clients return the canned response instead of calling the
         gateway/signer (testing only). Lets a dry-run scenario force an
         exact venue state (ledger flat with a filled TP, a FILLED limit
         order, a live position).
  --ignore-ibkr-file PATH: read the IBKR skip flag from PATH instead of the
         real flag file (testing only). Lets a scenario test the paused
         state with a throwaway flag file.
  --bitunix-defaults-file PATH: read the Bitunix leverage defaults from
         PATH instead of hidden_files/bitunix-defaults.json (testing
         only). Lets a scenario test inheritance with a throwaway
         defaults file, or no defaults with a nonexistent path.
"""

import argparse
import datetime as dt
import json
import os
import re
import shlex
import subprocess
import sys
import time
import urllib.parse
from zoneinfo import ZoneInfo

# --- Paths -----------------------------------------------------------------

HOME = os.path.expanduser("~")
GOAL_DIR = os.path.join(
    HOME, "workspace/goals/trading-setup-monitoring-and-paper-trading")
DEFAULT_HIDDEN = os.path.join(GOAL_DIR, "hidden_files")
# IBKR skip flag (Feature 2): when this file exists, the monitor skips all
# IBKR flows (no connectivity check, no setup evaluation, no orders). The
# Trader agent creates/deletes it on the user's word; the monitor only reads
# it, never creates or deletes it. A --ignore-ibkr-file path (testing only)
# overrides it.
IGNORE_IBKR_FLAG = os.path.join(DEFAULT_HIDDEN, "ignore-ibkr")
# Global Bitunix leverage/margin-mode defaults (Nov 26). Read once at
# startup, the same way the ignore-ibkr flag is read. The monitor only
# reads it; the Trader agent edits it on the user's word. A
# --bitunix-defaults-file path (testing only) overrides it.
BITUNIX_DEFAULTS_FILE = os.path.join(DEFAULT_HIDDEN, "bitunix-defaults.json")
BITUNIX_SETUPS = os.path.join(
    HOME, "workspace/custom-connectors/custom.bitunix/setups")
IBKR_SETUPS = os.path.join(
    HOME, "workspace/custom-connectors/custom.ibkr/setups")
IBKR_CHECKER = os.path.join(
    HOME, "workspace/custom-connectors/custom.ibkr/bin/check_setup.py")
BITUNIX_CHECKER = os.path.join(
    HOME, "workspace/custom-connectors/custom.bitunix/bin/check_setup.py")

# --- Constants (skill §4, §7; do not change without changing the skill) ---

MAX_POSITIONS_PER_VENUE = 10         # §7 invariant 6, §4 entry flow step 5
MAX_ENTRY_ATTEMPTS = 3               # §4 Retry: 3 attempts per trigger event
HEARTBEAT_HOUR_PT = 20               # §4 Daily heartbeat: the 20:01 PT run
HEARTBEAT_MINUTE_PT = 1
PT = dt.timezone(dt.timedelta(hours=-8), "PST")  # America/Los_Angeles, standard
# Note: PT here is PST (UTC-8). Runs in Nov–Mar are PST; the skill's times are
# stated in PT and the cron is anchored to America/Los_Angeles. For the
# heartbeat and the DOWN "since" display, PST is correct in winter.
ET = ZoneInfo("America/New_York")  # CME session grid (IBKR checker)
SETTLEMENT_EXCEPTION_ACTIVE = False  # §4 step 3, §6: gated, pending Nov 30 test

TERMINAL_STATUSES = {
    "closed_past_target", "closed_exit", "closed_tp", "closed_other",
    "trigger_failed", "expired", "discarded",
}
KNOWN_STATUSES = TERMINAL_STATUSES | {"watching", "trigger_retry", "in_trade"}

# max_wait defaults by timeframe (§1 table): 1W -> 2 months, 1D -> 2 weeks,
# 4H/1H/30m -> 2 days. A month is 30 days here (deterministic).
MAX_WAIT_DEFAULTS = {
    "1w": dt.timedelta(days=60),
    "1d": dt.timedelta(days=14),
    "4h": dt.timedelta(days=2),
    "1h": dt.timedelta(days=2),
    "30m": dt.timedelta(days=2),
}
TIMEFRAME_SECONDS = {
    "30m": 1800, "1h": 3600, "4h": 14400, "1d": 86400, "1w": 604800,
}


# --- Testing mocks (flags only; never used in a live run) -------------------
# --mock-checker FILE: JSON mapping setup id -> canned checker output dict.
#   When loaded, run_checker returns the canned output instead of running
#   the real checker. Lets a dry-run scenario force an exact checker result
#   (trigger, past_target, exit_hit, market_close_trigger) regardless of
#   live bar data or wall-clock time.
# --mock-venue FILE: JSON mapping "METHOD path" -> canned venue response.
#   Exact match first, then longest-prefix match (for dynamic order ids).
#   When loaded, ibkr_gateway / bitunix_signer return the canned response
#   instead of calling the venue. Lets a dry-run scenario force an exact
#   venue state (ledger flat with a filled TP, a FILLED limit order, ...).
_MOCK_MISS = object()
_CHECKER_MOCK = None
_VENUE_MOCK = None


def _mock_lookup(mock, method, path):
    key = method + " " + path
    if key in mock:
        return mock[key]
    best, best_len = _MOCK_MISS, -1
    for k, v in mock.items():
        if key.startswith(k) and len(k) > best_len:
            best, best_len = v, len(k)
    return best


def load_mock(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


# --- Errors ----------------------------------------------------------------

class SetupError(Exception):
    """A per-setup error: stop that setup, change nothing, flag NEEDS AGENT."""
    pass


class SystemicError(Exception):
    """A systemic error: stop the whole run."""
    pass


# --- Time helpers ----------------------------------------------------------

def parse_iso(s):
    """Parse an ISO-8601 timestamp into an aware datetime."""
    if s is None:
        return None
    s = str(s).strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    d = dt.datetime.fromisoformat(s)
    if d.tzinfo is None:
        d = d.replace(tzinfo=PT)
    return d


def fmt_pt_time(d):
    """Format an aware datetime as a PT time, e.g. '4:21 PM'."""
    d = d.astimezone(PT)
    return d.strftime("%-I:%M %p")


def fmt_pt_datetime(d):
    """Format an aware datetime as 'Wed 3:00 PM - 4:00 PM PT' style date."""
    return d.astimezone(PT).strftime("%a %-I:%M %p PT")


def parse_max_wait(value, timeframe):
    """Parse a max_wait string ('2 days', '2 weeks', '2 months') or fall back
    to the timeframe default (§1 table). Returns a timedelta."""
    if value:
        m = re.match(r"^\s*(\d+)\s*(day|days|week|weeks|month|months)\s*$",
                     str(value))
        if m:
            n = int(m.group(1))
            unit = m.group(2)
            if unit.startswith("day"):
                return dt.timedelta(days=n)
            if unit.startswith("week"):
                return dt.timedelta(weeks=n)
            if unit.startswith("month"):
                return dt.timedelta(days=30 * n)
        raise SetupError("unrecognized max_wait value: %r" % (value,))
    tf = (timeframe or "1h").lower()
    if tf not in MAX_WAIT_DEFAULTS:
        raise SetupError("unrecognized timeframe for max_wait default: %r"
                         % (timeframe,))
    return MAX_WAIT_DEFAULTS[tf]


def max_wait_expired(setup, now):
    """True if the setup is past max_wait, measured from `created` (§4 step 2)."""
    created = parse_iso(setup.get("created"))
    if created is None:
        raise SetupError("setup has no parsable `created` timestamp")
    wait = parse_max_wait(setup.get("max_wait"), setup.get("timeframe"))
    return now > created + wait


# --- SSH / venue clients ---------------------------------------------------

SSH_CONFIG = "/home/hatch/.ssh/config"
SSH_BASE = ["ssh", "-F", SSH_CONFIG, "-o", "ConnectTimeout=15", "hobby-vm"]
IBKR_GATEWAY = "https://localhost:5000/v1/portal"


def ensure_ssh_config():
    """The agent runs as root, so ssh reads /root/.ssh/config, which VM
    replacements wipe. Restore it from the persistent copy if missing (§6)."""
    if not os.path.exists("/root/.ssh/config"):
        try:
            import shutil
            shutil.copy(SSH_CONFIG, "/root/.ssh/config")
        except OSError:
            pass


def run_ssh_remote(command, timeout=30):
    """Run a shell command on hobby-vm over SSH. Returns stdout text.
    Raises RuntimeError on SSH failure or a non-zero exit."""
    ensure_ssh_config()
    cmd = SSH_BASE + [command]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise RuntimeError("ssh to hobby-vm timed out")
    if p.returncode != 0:
        raise RuntimeError("ssh to hobby-vm failed: %s"
                           % (p.stderr or "").strip()[:200])
    return (p.stdout or "").strip()


def ibkr_gateway(method, path, data=None, timeout=30):
    """Call the IBKR Client Portal Gateway on hobby-vm (localhost:5000).
    Returns parsed JSON. Raises RuntimeError on SSH failure, empty body
    (session expired, 401), non-JSON, or a gateway error body. (§6)
    When a venue mock is loaded (testing only), returns the mocked response
    for this method+path instead of calling the gateway."""
    if _VENUE_MOCK is not None:
        resp = _mock_lookup(_VENUE_MOCK, method, path)
        if resp is not _MOCK_MISS:
            return resp
    url = IBKR_GATEWAY + path
    if method == "GET":
        cmd = "curl -sk '%s'" % url
    elif method == "POST":
        body = json.dumps(data or {})
        cmd = ("curl -sk -X POST -H 'Content-Type: application/json' "
               "-d %s '%s'" % (shlex.quote(body), url))
    elif method == "DELETE":
        cmd = "curl -sk -X DELETE '%s'" % url
    else:
        raise ValueError("unsupported gateway method %r" % (method,))
    out = run_ssh_remote(cmd, timeout=timeout)
    if not out:
        raise RuntimeError(
            "gateway returned empty body (session expired? re-auth required)")
    try:
        d = json.loads(out)
    except json.JSONDecodeError:
        raise RuntimeError("gateway returned non-JSON: %s" % out[:200])
    if isinstance(d, dict) and d.get("error"):
        raise RuntimeError("gateway error: %s" % d["error"])
    return d


def _reply_challenge_id(d):
    """If d looks like an IBKR reply challenge, return its reply id; else
    None. Dict form: {"id": str, "message": ...} or {"messageId": str}.
    List form (observed Nov 25: the stop-order warning for a bracket with a
    stop came back as a list containing one challenge dict): scan the
    elements for one with id + message/messageIds. An order confirmation
    carries order_id/orderId, so an element with one is not a challenge."""
    if isinstance(d, dict):
        if isinstance(d.get("id"), str) and d.get("message"):
            return d["id"]
        if isinstance(d.get("messageId"), str):
            return d["messageId"]
        return None
    if isinstance(d, list):
        for el in d:
            if not isinstance(el, dict):
                continue
            if el.get("order_id") is not None or el.get("orderId") is not None:
                continue
            if isinstance(el.get("id"), str) and (el.get("message")
                                                  or el.get("messageIds")):
                return el["id"]
            if isinstance(el.get("messageId"), str):
                return el["messageId"]
        return None
    return None


def ibkr_gateway_post_with_reply(path, data, timeout=30):
    """POST to the gateway, confirming any reply challenge (§6 step 4).
    Returns the final parsed response. Raises RuntimeError if a challenge
    cannot be confirmed or the final response is not understood. A challenge
    arrives as a dict or as a list containing a challenge dict (bug 3, Nov
    25: the stop-order warning came back as a list, and the old handler only
    looked at dicts, so the bracket placement failed). After confirming, the
    reply response carries the original request's result (for an orders
    POST, the list of order confirmations)."""
    d = ibkr_gateway("POST", path, data, timeout=timeout)
    # A reply challenge carries id/message/messageId; confirm it, then
    # expect possible chained replies.
    for _ in range(5):
        reply_id = _reply_challenge_id(d)
        if reply_id is None:
            break
        d = ibkr_gateway("POST", "/iserver/reply/%s" % reply_id,
                         {"confirmed": True}, timeout=timeout)
    return d


def _reread_ibkr_bracket(conid, entry_order_type, entry_side):
    """Re-read the live orders (GET /iserver/account/orders) and match the
    bracket just placed, for when the reply response did not carry the order
    ids (bug 3 fallback). The entry is the live order with this conid, order
    type and side, most recently placed (highest orderId); the TP is its
    child (parentId == entry orderId, orderType Limit). Returns
    (entry_order_id, tp_order_id) or (None, None)."""
    try:
        d = ibkr_gateway("GET", "/iserver/account/orders")
    except RuntimeError:
        return None, None
    orders = d.get("orders") if isinstance(d, dict) else None
    if not isinstance(orders, list):
        return None, None
    want_type = "Market" if entry_order_type == "MKT" else "Limit"
    live = [o for o in orders
            if isinstance(o, dict)
            and o.get("conid") == conid
            and (o.get("orderType") or "") == want_type
            and (o.get("side") or "").upper() == entry_side
            and (o.get("status") or "") not in ("Inactive", "Cancelled",
                                                "Canceled")]
    if not live:
        return None, None
    entry = max(live, key=lambda o: o.get("orderId") or 0)
    entry_id = entry.get("orderId")
    tp_id = None
    for o in orders:
        if (isinstance(o, dict) and o.get("parentId") == entry_id
                and (o.get("orderType") or "") == "Limit"):
            tp_id = o.get("orderId")
            break
    return (str(entry_id) if entry_id is not None else None,
            str(tp_id) if tp_id is not None else None)


def bitunix_signer(method, path, params=None, data=None, timeout=30):
    """Call the Bitunix signing helper on hobby-vm. Returns parsed JSON.
    Raises RuntimeError on SSH failure, a non-zero signer exit, or a
    non-JSON / error response. (§5 Signing)
    When a venue mock is loaded (testing only), returns the mocked response
    for this method+path instead of calling the signer."""
    if _VENUE_MOCK is not None:
        resp = _mock_lookup(_VENUE_MOCK, method, path)
        if resp is not _MOCK_MISS:
            return resp
    parts = ["sudo -u apps /opt/bitunix/bitunix.py", method, shlex.quote(path)]
    if params:
        parts.append("--params")
        for k, v in params.items():
            parts.append("%s=%s" % (k, shlex.quote(str(v))))
    if data is not None:
        parts.append("--data %s" % shlex.quote(json.dumps(data)))
    out = run_ssh_remote(" ".join(parts), timeout=timeout)
    if not out:
        raise RuntimeError("bitunix signer returned empty output")
    try:
        d = json.loads(out)
    except json.JSONDecodeError:
        raise RuntimeError("bitunix signer returned non-JSON: %s" % out[:200])
    if isinstance(d, dict) and d.get("code") not in (None, 0, "0"):
        raise RuntimeError("bitunix error: %s" % json.dumps(d)[:300])
    return d


# --- Checker runner --------------------------------------------------------

def run_checker(venue, setup_path, anchor_check=False):
    """Run the venue's checker as a subprocess and parse its JSON output.
    Returns the parsed dict. Raises SetupError on a non-zero exit, empty
    output, or unparseable output. The checker is the source of truth for
    trigger/exit evaluation; this script does not re-implement its math.
    When a checker mock is loaded (testing only), returns the canned output
    for this setup id instead."""
    if _CHECKER_MOCK is not None:
        with open(setup_path, "r", encoding="utf-8") as f:
            sid = json.load(f).get("id") or os.path.basename(setup_path)[:-5]
        # An anchor-check run looks up "<id>:anchor-check" first, then the
        # plain id (a mock may not distinguish the two runs).
        key = sid + ":anchor-check" if anchor_check else sid
        if key in _CHECKER_MOCK:
            out = _CHECKER_MOCK[key]
            if isinstance(out, dict) and out.get("status") == "error":
                raise SetupError("checker failed: %s"
                                 % out.get("reason", "?"))
            return out
        if not anchor_check and sid in _CHECKER_MOCK:
            out = _CHECKER_MOCK[sid]
            if isinstance(out, dict) and out.get("status") == "error":
                raise SetupError("checker failed: %s"
                                 % out.get("reason", "?"))
            return out
        # No canned output for this setup: fall through to the real checker.
    checker = IBKR_CHECKER if venue == "ibkr" else BITUNIX_CHECKER
    cmd = ["python3", checker]
    if anchor_check:
        cmd.append("--anchor-check")
    cmd.append(setup_path)
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        raise SetupError("checker timed out after 120s: %s" % checker)
    out = (p.stdout or "").strip()
    if p.returncode != 0:
        # The checker prints {"status": "error", "reason": ...} on failure.
        reason = out[:300] if out else ("exit %d, no output" % p.returncode)
        try:
            d = json.loads(out)
            reason = d.get("reason") or d.get("message") or reason
        except (ValueError, AttributeError):
            pass
        raise SetupError("checker failed: %s" % reason)
    if not out:
        raise SetupError("checker returned empty output")
    try:
        return json.loads(out)
    except json.JSONDecodeError:
        raise SetupError("checker returned unparseable output: %s" % out[:200])


# --- Connectivity ----------------------------------------------------------

# Venue status enum (§4 health line, Nov 26): the internal status is
# ok | paused | offline | expired | blind; the health line shows the enum
# word ok / paused / offline / expired / stale. The reverse map also accepts
# the old words (crashed, DOWN, blind) so a pre-rename run log still parses
# back. An old "crashed"/"DOWN" line cannot say which kind of down it was
# (the split came later), so it maps to "offline", the generic unreachable
# case; a venue that was actually expired gets a fresh "since" on the first
# run after the split.
STATUS_LABEL = {"ok": "ok", "paused": "paused", "offline": "offline",
                "expired": "expired", "blind": "stale"}
LABEL_STATUS = {"ok": "ok", "paused": "paused", "offline": "offline",
                "expired": "expired", "stale": "blind", "blind": "blind",
                "crashed": "offline", "down": "offline"}


class VenueStatus:
    """Per-venue connectivity state for this run."""

    def __init__(self, name):
        self.name = name
        self.status = "ok"          # ok | paused | offline | expired | blind (internal)
        self.since = None           # datetime the venue was first observed down/blind
        self.detail = ""

    def label(self):
        """The status string for the health line (§4 Format 1): the enum
        word, with the since-time / duration suffix. `offline since 4:21 PM`
        tells the user how long it has been unreachable; `expired since 4:21 PM`
        how long the session has been dead; `stale 45m` how stale the feed
        is."""
        if self.status == "ok":
            return "ok"
        if self.status == "offline":
            return "offline since %s" % fmt_pt_time(self.since)
        if self.status == "expired":
            return "expired since %s" % fmt_pt_time(self.since)
        if self.status == "paused":
            return "paused"
        # blind (stale): duration from the existing blindness tracking
        mins = int((dt.datetime.now(dt.timezone.utc) - self.since).total_seconds() // 60)
        if mins < 60:
            return "stale %dm" % mins
        return "stale %dh%dm" % (mins // 60, mins % 60)


def classify_down_error(e):
    """Classify a connectivity RuntimeError as 'expired' (HTTP 401, session
    expired) or 'offline' (everything else). The IBKR gateway returns an
    empty body when the session is expired (401); that is the only 401 signal
    the monitor can see, and it is the documented behaviour of ibkr_gateway
    ("empty body (session expired, 401)"). A connection-level failure
    (timeout, refused, DNS, no response), an SSH failure, and any other HTTP
    error (a 500 returns non-JSON or a gateway error body) are all 'offline':
    the API is not usable. Only the 401 gets its own word (Nov 26).
    Known limitation: the Bitunix signer does not surface the HTTP status
    (an HTTP error prints the body to stdout and exits 1, so the monitor
    sees only a generic signer failure), so a Bitunix 401 reads as 'offline'.
    The IBKR session expiry is the case that matters (daily re-auth); a
    Bitunix 401 would mean a revoked/invalid API key, not a session."""
    if str(e).startswith("gateway returned empty body"):
        return "expired"
    return "offline"


def read_bitunix_defaults(path):
    """Read the global Bitunix leverage/margin-mode defaults (Nov 26).

    The file is `hidden_files/bitunix-defaults.json`, e.g.
    `{"leverage": 5, "margin_mode": "CROSS"}`. Returns a dict with the
    keys present (missing keys simply do not default that field). A
    missing file, an unparseable file, or a non-dict JSON value returns
    `{}`: the monitor then behaves exactly as before (no default; only
    set what the setup declares). The monitor never creates, deletes,
    or writes this file.
    """
    try:
        with open(path) as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    out = {}
    if "leverage" in data:
        out["leverage"] = data["leverage"]
    if "margin_mode" in data:
        out["margin_mode"] = data["margin_mode"]
    return out


def read_previous_venue_status(hidden_dir):
    """Read the previous run's venue statuses (and their 'since' times) from
    the previous run's log. The log carries a machine-readable line:
    `VenueStatus: IBKR expired since 2026-11-25T16:21:00-08:00` (the enum
    word, lowercase). The parser also accepts the pre-split words (crashed,
    DOWN, blind) and any case, so a venue that went down before the rename
    keeps its original "since" time across the transition. Returns a dict
    {venue: (status, since_datetime)} with the INTERNAL status
    (ok | paused | offline | expired | blind)."""
    prev = {}
    try:
        logs = sorted(
            f for f in os.listdir(hidden_dir)
            if f.startswith("run-") and f.endswith(".log"))
    except OSError:
        return prev
    if not logs:
        return prev
    try:
        with open(os.path.join(hidden_dir, logs[-1]), "r", encoding="utf-8") as f:
            for line in f:
                m = re.match(
                    r"VenueStatus: (IBKR|Bitunix) "
                    r"(ok|paused|offline|expired|stale|crashed|down|blind)"
                    r"(?: since (\S+))?", line.strip(), re.IGNORECASE)
                if m:
                    since = parse_iso(m.group(3)) if m.group(3) else None
                    prev[m.group(1).lower()] = (
                        LABEL_STATUS[m.group(2).lower()], since)
    except OSError:
        pass
    return prev


def check_connectivity(now, setup_files, force_down=None, force_expired=None,
                       checker_cache=None, ibkr_paused=False):
    """Connectivity first (§4 run order). Returns {venue: VenueStatus}.
    (1) Bitunix signer responds. (2) IBKR GET /iserver/accounts returns the
    account. (3) Bar feed fresh per class: the newest closed bar is no more
    than one interval old, probed by running the checker on the first setup
    of each venue (the checker is read-only; the probe result is cached and
    reused in the setup loop). A venue with no setups has no bar feed to
    check and is ok on bars. When ibkr_paused is True (the ignore-ibkr flag
    file exists), IBKR is skipped entirely: no accounts call, no bar probe,
    status 'paused' (intentional, not a failure). A venue that cannot be
    reached is 'offline'; a venue that answers with a 401 (session expired)
    is 'expired' (classify_down_error); any other HTTP error is 'offline'.
    force_down / force_expired simulate those two cases (testing only)."""
    prev = read_previous_venue_status(DEFAULT_HIDDEN)
    out = {}
    for venue, display in (("ibkr", "IBKR"), ("bitunix", "Bitunix")):
        vs = VenueStatus(display)
        if venue == "ibkr" and ibkr_paused:
            vs.status = "paused"
            vs.detail = "skipped by flag (ignore-ibkr)"
        elif force_down == venue:
            vs.status = "offline"
            vs.detail = "forced offline (test flag --force-venue-down %s)" % venue
        elif force_expired == venue:
            vs.status = "expired"
            vs.detail = "forced expired (test flag --force-venue-expired %s)" % venue
        else:
            try:
                if venue == "ibkr":
                    accounts = ibkr_gateway("GET", "/iserver/accounts")
                    acct_id, is_paper = ibkr_account_from_response(accounts)
                    vs.detail = "account %s, paper=%s" % (acct_id, is_paper)
                else:
                    bitunix_signer(
                        "GET", "/api/v1/futures/account",
                        params={"marginCoin": "USDT"})
                    vs.detail = "signer responds"
            except RuntimeError as e:
                # Split the down cases (Nov 26): a 401 (session
                # expired) is 'expired'; a connection failure or any other
                # HTTP error is 'offline'.
                vs.status = classify_down_error(e)
                vs.detail = str(e)[:200]
        # Bar feed freshness (only if the API is reachable and setups exist).
        if vs.status == "ok":
            files = setup_files.get(venue) or []
            if files:
                first = files[0]
                try:
                    probe = run_checker(venue, first)
                    checker_cache[first] = probe
                    newest = newest_closed_bar(probe)
                    if newest is not None:
                        interval = interval_seconds_for(probe)
                        # Age is measured from the bar's CLOSE (open + one
                        # interval), not its open: a bar that opened 44 min
                        # ago closed 14 min ago on a 30m grid, and is fresh.
                        closed_at = newest + dt.timedelta(seconds=interval)
                        age = (now - closed_at).total_seconds()
                        if age > interval:
                            vs.status = "blind"
                            vs.detail = ("bar feed stale: newest closed bar "
                                         "%s is %d min old"
                                         % (newest.strftime("%H:%M UTC"),
                                            int(age // 60)))
                except SetupError as e:
                    # A checker error on the probe is a per-setup error, not
                    # a venue-down signal. Leave the venue ok; the setup loop
                    # will flag the errored setup. Do not treat it as blind.
                    vs.detail += " (probe checker error on %s: %s)" % (
                        os.path.basename(first), str(e)[:120])
        # Carry the "since" time forward from the previous run; if newly
        # offline/expired/blind, the "since" time is this run's start time.
        # The carry-forward only matches the SAME internal status: an
        # offline venue that becomes expired (or vice versa) gets a fresh
        # "since", because the failure kind changed.
        if vs.status != "ok":
            prev_status, prev_since = prev.get(venue, (None, None))
            if prev_status == vs.status and prev_since is not None:
                vs.since = prev_since
            else:
                vs.since = now
        out[venue] = vs
    return out


def newest_closed_bar(checker_out):
    """The newest closed bar's open time from a checker output, as an aware
    UTC datetime, or None if the output carries none."""
    for key in ("closed_bar_utc",):
        v = checker_out.get(key)
        if v:
            try:
                d = dt.datetime.strptime(v, "%Y-%m-%d %H:%M")
                return d.replace(tzinfo=dt.timezone.utc)
            except ValueError:
                pass
    bar = checker_out.get("bar") or {}
    v = bar.get("open_utc")
    if v:
        try:
            return parse_iso(v)
        except ValueError:
            pass
    return None


def interval_seconds_for(checker_out):
    """The trigger timeframe's interval in seconds, from a checker output."""
    tf = (checker_out.get("timeframe") or "1h").lower()
    return TIMEFRAME_SECONDS.get(tf, 3600)


# --- Setup file IO ---------------------------------------------------------

def load_setup(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_setup(path, setup, dry_run):
    """Write a setup file back, unless dry-run (dry-run never modifies a
    setup file)."""
    if dry_run:
        return
    with open(path, "w", encoding="utf-8") as f:
        json.dump(setup, f, indent=2)
        f.write("\n")


def move_to_completed(path, dry_run):
    """Move a setup file to the venue's completed/ dir, unless dry-run."""
    if dry_run:
        return None
    dest_dir = os.path.join(os.path.dirname(path), "completed")
    os.makedirs(dest_dir, exist_ok=True)
    dest = os.path.join(dest_dir, os.path.basename(path))
    os.rename(path, dest)
    return dest


def move_setup_images(path, setup, dry_run, ctx, sid):
    """Move the images listed in setup["images"] next to the setup file
    into the venue's completed/ dir, alongside the JSON, so the trade
    record stays self-contained (Dec 3). Each entry's `file` is a
    filename only, resolved next to the setup file. A listed image
    that is missing at archive time is noted in the run log and
    skipped; the archive never fails or blocks the close over it. A
    `file` with a directory part is never followed: it is logged and
    skipped. In dry-run nothing moves; the moves are recorded as
    would-actions instead."""
    for entry in setup.get("images") or []:
        name = entry.get("file") if isinstance(entry, dict) else None
        if not isinstance(name, str) or not name:
            ctx.log("%s: image entry with no file, not moved" % sid)
            continue
        if "/" in name or "\\" in name or name in (".", ".."):
            ctx.log("%s: image %s is not a plain filename, not moved"
                    % (sid, name))
            continue
        src = os.path.join(os.path.dirname(path), name)
        if dry_run:
            if os.path.exists(src):
                ctx.would(sid, "move image %s to completed/" % name)
            else:
                ctx.log("%s: image %s missing, not moved" % (sid, name))
            continue
        if not os.path.exists(src):
            ctx.log("%s: image %s missing, not moved" % (sid, name))
            continue
        dest_dir = os.path.join(os.path.dirname(path), "completed")
        os.makedirs(dest_dir, exist_ok=True)
        os.rename(src, os.path.join(dest_dir, name))
        ctx.log("%s: moved image %s to completed/" % (sid, name))


def entry_type(setup):
    """The setup's entry type from which fields are present (§1 dispatch)."""
    present = [n for n, v in (
        ("line", setup.get("line")),
        ("limit_price", setup.get("limit_price")),
        ("trigger_price", setup.get("trigger_price"))) if v is not None]
    if len(present) > 1:
        raise SetupError(
            "setup has multiple entry types; only one of line, limit_price, "
            "trigger_price (%s present)" % ", ".join(present))
    if "line" in present:
        return "line"
    if "limit_price" in present:
        return "limit"
    if "trigger_price" in present:
        return "price"
    return "market"


def closing_side(direction):
    """The closing side for a position: long closes SELL, short closes BUY."""
    return "SELL" if (direction or "long").lower() == "long" else "BUY"


def position_side(direction):
    """The position side: long is BUY, short is SELL. Bitunix CLOSE orders
    use the POSITION side (§5)."""
    return "BUY" if (direction or "long").lower() == "long" else "SELL"


def signed_distance(current, level):
    """Signed distance from current price to a level (§4 Details): positive =
    the level is above the current price, negative = below it."""
    return level - current


# --- Venue position / order reads ------------------------------------------

def ibkr_account_from_response(resp):
    """Extract (account_id, is_paper) from the /iserver/accounts response.
    The gateway returns a dict {"accounts": ["DUA190049"], "isPaper": true,
    "selectedAccount": "DUA190049", ...} (verified Nov 25); accept a bare
    list of accounts too. Raises RuntimeError if no account is present."""
    if isinstance(resp, dict):
        accounts = resp.get("accounts") or []
        if accounts:
            return str(accounts[0]), resp.get("isPaper")
        selected = resp.get("selectedAccount")
        if selected:
            return str(selected), resp.get("isPaper")
        raise RuntimeError("accounts endpoint returned no account")
    if isinstance(resp, list) and resp:
        first = resp[0]
        if isinstance(first, dict):
            return str(first.get("id")), first.get("isPaper")
        return str(first), None
    raise RuntimeError("accounts endpoint returned no account")


def ibkr_account_id():
    accounts = ibkr_gateway("GET", "/iserver/accounts")
    acct_id, _is_paper = ibkr_account_from_response(accounts)
    return acct_id


def ibkr_ledger(account_id):
    """The ledger is the source of truth for closes (§6). Returns the ledger
    dict. A non-zero unrealizedpnl confirms a position is open."""
    return ibkr_gateway("GET", "/portfolio/%s/ledger" % account_id)


def ibkr_order_status(order_id):
    """GET /iserver/account/order/status/{order_id}. The gateway returns the
    status as `order_status` (e.g. 'Filled', 'Cancelled'), not `status` —
    normalize it to `status` so every caller reads one key. (Bug 1, Nov 26:
    the TP-fill check, the limit-fill check, the idempotency check, and the
    entry-price correction all read `status`, got None, and silently missed
    filled/live orders — the MES short's filled TP was treated as still
    open by the breakeven guard.)"""
    d = ibkr_gateway("GET", "/iserver/account/order/status/%s" % order_id)
    if (isinstance(d, dict) and d.get("status") is None
            and d.get("order_status") is not None):
        d = dict(d)
        d["status"] = d["order_status"]
    return d


def ibkr_open_orders_count(account_id):
    """Count of open positions on the venue (for the 10-per-venue cap). Uses
    the ledger's unrealizedpnl per position is not available, so count via
    the positions snapshot is stale; instead count live orders + ledger.
    For the cap, count positions with a non-zero unrealizedpnl is not
    per-position in the ledger, so use the open-orders endpoint count of
    distinct symbols with a live position is not available either. The
    practical cap count: number of setups currently in_trade on this venue
    (the script tracks it in the run context)."""
    return None  # cap counting is done from setup statuses, see RunContext


def bitunix_positions(symbol=None):
    """Pending positions. Returns a list of position dicts."""
    params = {}
    if symbol:
        params["symbol"] = symbol
    d = bitunix_signer("GET", "/api/v1/futures/position/get_pending_positions",
                       params=params)
    data = d.get("data") if isinstance(d, dict) else None
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        return [data]
    return []


def bitunix_order_detail(order_id):
    d = bitunix_signer("GET", "/api/v1/futures/trade/get_order_detail",
                       params={"orderId": order_id})
    data = d.get("data") if isinstance(d, dict) else None
    if isinstance(data, dict):
        return data
    raise RuntimeError("get_order_detail returned unexpected shape: %s"
                       % json.dumps(d)[:200])


def bitunix_pending_tpsl(symbol):
    d = bitunix_signer("GET", "/api/v1/futures/tpsl/get_pending_orders",
                       params={"symbol": symbol})
    data = d.get("data") if isinstance(d, dict) else None
    if isinstance(data, list):
        return data
    return []


def bitunix_history_positions(symbol):
    """Closed positions for a symbol (the reconcile source). Returns a
    list of position dicts, each with positionId, closePrice, realizedPNL
    (net, includes fee and funding)."""
    d = bitunix_signer("GET",
                       "/api/v1/futures/position/get_history_positions",
                       params={"symbol": symbol})
    data = d.get("data") if isinstance(d, dict) else None
    if isinstance(data, dict):
        lst = data.get("positionList")
        if isinstance(lst, list):
            return lst
    return []


CLOSE_LEVEL_TOL = 0.005  # 0.5% slippage tolerance for fill-vs-level matching


def classify_bitunix_close(setup, fill):
    """What fired, from the exchange fill vs the TP/SL levels. Returns
    (new_status, reason). A TP/SL fill is a mark-price fill and can run
    away from spot, so the level that fired is the nearer one within
    tolerance; the fill must also be on the level's side (a TP fill is a
    win, an SL fill is a loss). Anything else is an unknown close, named
    as such. This resolves the Nov 25 BTC tp61000 question: a TP that
    filled on mark while the spot close never reached it now reads as a
    TP fill, because the fill is near the TP level."""
    direction = (setup.get("direction") or "long").lower()
    entry = setup.get("entry_price")
    target = setup.get("target")
    stop = setup.get("stop")
    stop = None if stop in (None, "none") else stop
    try:
        fill_f = float(fill)
    except (TypeError, ValueError):
        return ("closed_other",
                "Position closed at %s (fill unreadable)" % fill)

    def dist(level):
        if level is None:
            return None
        try:
            return abs(fill_f - float(level)) / abs(float(level))
        except (TypeError, ValueError, ZeroDivisionError):
            return None

    def is_win():
        if entry is None:
            return None
        try:
            if direction == "long":
                return fill_f > float(entry)
            return fill_f < float(entry)
        except (TypeError, ValueError):
            return None

    d_tp = dist(target)
    d_sl = dist(stop)
    win = is_win()
    candidates = []
    if d_tp is not None and d_tp <= CLOSE_LEVEL_TOL:
        # A TP fill is a win.
        if win is not False:
            candidates.append(("tp", d_tp))
    if d_sl is not None and d_sl <= CLOSE_LEVEL_TOL:
        # An SL fill is a loss.
        if win is not True:
            candidates.append(("sl", d_sl))
    if candidates:
        kind, _d = min(candidates, key=lambda c: c[1])
        if kind == "tp":
            return ("closed_tp", "TP %s filled at %s"
                    % (fmt_num(target), fmt_num(fill)))
        return ("closed_other", "SL %s filled at %s"
                % (fmt_num(stop), fmt_num(fill)))
    return ("closed_other",
            "Position closed at %s (not the TP or the SL)" % fmt_num(fill))


# --- Run context -----------------------------------------------------------

class RunContext:
    """Everything one run accumulates."""

    def __init__(self, now, dry_run):
        self.now = now
        self.dry_run = dry_run
        self.venues = {}            # venue -> VenueStatus
        self.account_id = None      # IBKR account id (resolved once)
        self.exits = []             # closed-this-run entries (for the report)
        self.live = []              # in-progress entries (for the report)
        self.waiting = []           # waiting limit entries (for the report)
        self.skipped = []           # skipped-this-run entries (SKIP, §4)
        self.error_items = []       # error-this-run entries (ERROR, §4)
        self.main_notes = []        # main-chat one-liners
        self.errors = []            # {setup_id, what, detail}
        self.setups_changed = []    # {setup_id, old_status, new_status}
        self.dry_run_actions = []   # actions the script WOULD take (dry-run)
        self.log_lines = []         # run log lines
        self.in_trade_count = {"ibkr": 0, "bitunix": 0}
        self.checker_cache = {}     # setup path -> checker output (probe reuse)
        self.watching_count = 0
        self.in_trade_total = 0

    def log(self, line):
        self.log_lines.append(line)

    def error(self, setup_id, what, detail):
        """Record a per-setup error with a NEEDS AGENT marker (log + handoff).
        The setup's file is left unchanged; no order is placed or cancelled
        for it."""
        entry = {"setup_id": setup_id, "what": what, "detail": detail}
        self.errors.append(entry)
        self.log("NEEDS AGENT [%s] %s: %s" % (setup_id, what, detail))

    def would(self, setup_id, action):
        """Record an action the script WOULD take in dry-run mode."""
        line = "WOULD %s [%s]" % (action, setup_id)
        self.dry_run_actions.append({"setup_id": setup_id, "action": action})
        self.log(line)

    def changed(self, setup_id, old_status, new_status):
        self.setups_changed.append({
            "setup_id": setup_id,
            "old_status": old_status,
            "new_status": new_status})


# --- Order placement (the code check 5 reviews against the skill) ----------

def place_ibkr_bracket(ctx, setup, account_id, entry_order_type, entry_price):
    """IBKR bracket entry (§6 Bracket): one POST to
    /iserver/account/{accountId}/orders with {"orders": [entry, TP, stop]}.
    Entry is MKT tif DAY (market) or LMT tif GTC at limit_price (limit).
    TP is LMT (closing side, price = target, tif GTC, parentId = entry cOID).
    Stop is STP (closing side, price = stop in the `price` field, tif GTC,
    parentId = entry cOID), included only if the setup has a stop. No
    ocaGroup/ocaType; the bracket's parentId linkage creates the OCA group.
    Returns (entry_order_id, tp_order_id) as reported by the gateway.
    In dry-run, logs the WOULD action and returns placeholder ids."""
    symbol = setup["symbol"]
    direction = (setup.get("direction") or "long").lower()
    size = setup.get("size", 1)
    conid, _mult = resolve_ibkr_conid(ctx, symbol)
    coid = "%s-e%d" % (setup["id"], setup.get("entry_attempts", 0) + 1)
    entry_side = "BUY" if direction == "long" else "SELL"
    close_side = closing_side(direction)
    orders = []
    entry = {"conid": conid, "orderType": entry_order_type,
             "side": entry_side, "tif": "DAY" if entry_order_type == "MKT" else "GTC",
             "quantity": size, "cOID": coid}
    if entry_order_type == "LMT":
        entry["price"] = entry_price
    orders.append(entry)
    tp_order = None
    if setup.get("target") is not None:
        tp_order = {"conid": conid, "orderType": "LMT", "side": close_side,
                    "price": setup["target"], "tif": "GTC", "quantity": size,
                    "parentId": coid}
        orders.append(tp_order)
    stop_order = None
    stop = setup.get("stop")
    if stop not in (None, "none"):
        stop_order = {"conid": conid, "orderType": "STP", "side": close_side,
                      "price": stop, "tif": "GTC", "quantity": size,
                      "parentId": coid}
        orders.append(stop_order)
    payload = {"orders": orders}
    desc = ("place bracket: %s %s %s %s, TP %s, stop %s (conid %s, cOID %s)"
            % (entry_order_type, entry_side, size, symbol,
               setup.get("target"), stop, conid, coid))
    if ctx.dry_run:
        ctx.would(setup["id"], desc)
        return ("dry-run-entry", "dry-run-tp")
    resp = ibkr_gateway_post_with_reply(
        "/iserver/account/%s/orders" % account_id, payload)
    # The gateway returns a list of order confirmations, or a dict with
    # order_id / orderId. Accept either shape; anything else is an error.
    entry_id, tp_id = None, None
    if isinstance(resp, list):
        for o in resp:
            oid = o.get("order_id") or o.get("orderId")
            if o.get("orderType") == entry_order_type and entry_id is None:
                entry_id = oid
            if o.get("orderType") == "LMT" and o.get("parentId") == coid:
                tp_id = oid
    elif isinstance(resp, dict):
        entry_id = resp.get("order_id") or resp.get("orderId")
    if not entry_id:
        # The reply response did not carry the order ids (bug 3 fallback):
        # re-read the live orders and match the bracket just placed.
        entry_id, tp_id = _reread_ibkr_bracket(conid, entry_order_type,
                                               entry_side)
    if not entry_id:
        raise RuntimeError("bracket POST returned no entry order id: %s"
                           % json.dumps(resp)[:300])
    return (str(entry_id), str(tp_id) if tp_id else None)


def resolve_ibkr_conid(ctx, symbol):
    """Resolve a symbol to (conid, multiplier) for the front-month future,
    via secdef (§6 step 2). Cached on the context."""
    cache = getattr(ctx, "_conid_cache", None)
    if cache is None:
        cache = ctx._conid_cache = {}
    if symbol in cache:
        return cache[symbol]
    search = ibkr_gateway("GET", "/iserver/secdef/search?symbol=%s"
                          % urllib.parse.quote(symbol))
    if not isinstance(search, list):
        raise RuntimeError("secdef/search returned unexpected shape")
    underlying, months = None, None
    for entry in search:
        if (entry.get("symbol") or "").upper() != symbol.upper():
            continue
        for sec in entry.get("sections") or []:
            if sec.get("secType") == "FUT" and "CME" in (sec.get("exchange") or ""):
                underlying = entry.get("conid")
                months = (sec.get("months") or "").split(";")
                break
        if underlying:
            break
    if not underlying or not months:
        raise RuntimeError("no CME FUT found for symbol %s" % symbol)
    # secdef lists months in order, front month first; take the first one.
    front = None
    for month in months:
        month = month.strip()
        if month:
            front = month
            break
    if not front:
        raise RuntimeError("no front month found for symbol %s" % symbol)
    info = ibkr_gateway(
        "GET", "/iserver/secdef/info?conid=%s&secType=FUT&month=%s&exchange=CME"
        % (underlying, front))
    if not isinstance(info, list) or not info:
        raise RuntimeError("secdef/info returned no contract for %s %s"
                           % (symbol, front))
    conid = info[0].get("conid")
    mult = info[0].get("multiplier")
    if not conid:
        raise RuntimeError("secdef/info returned no conid for %s %s"
                           % (symbol, front))
    cache[symbol] = (conid, float(mult) if mult else 5.0)
    return cache[symbol]


def place_bitunix_market(ctx, setup):
    """Bitunix market entry (§5): POST /api/v1/futures/trade/place_order with
    side = direction, tradeSide OPEN, orderType MARKET, qty = size, and the
    TP attached via tpPrice/tpStopType MARK_PRICE/tpOrderType MARKET (only if
    the setup has a target) and the stop via slPrice/slStopType/slOrderType
    (only if the setup has a stop). Returns the order id."""
    symbol = setup["symbol"]
    direction = (setup.get("direction") or "long").lower()
    data = {"symbol": symbol,
            "side": "BUY" if direction == "long" else "SELL",
            "tradeSide": "OPEN", "orderType": "MARKET",
            "qty": str(setup.get("size"))}
    if setup.get("target") is not None:
        data["tpPrice"] = str(setup["target"])
        data["tpStopType"] = "MARK_PRICE"
        data["tpOrderType"] = "MARKET"
    stop = setup.get("stop")
    if stop not in (None, "none"):
        data["slPrice"] = str(stop)
        data["slStopType"] = "MARK_PRICE"
        data["slOrderType"] = "MARKET"
    desc = ("place market order: %s %s %s, TP %s, stop %s"
            % (data["side"], setup.get("size"), symbol,
               setup.get("target"), stop))
    if ctx.dry_run:
        ctx.would(setup["id"], desc)
        return "dry-run-order"
    resp = bitunix_signer("POST", "/api/v1/futures/trade/place_order", data=data)
    data_out = resp.get("data") if isinstance(resp, dict) else None
    oid = (data_out or {}).get("orderId") if isinstance(data_out, dict) else None
    if not oid:
        raise RuntimeError("place_order returned no orderId: %s"
                           % json.dumps(resp)[:300])
    return str(oid)


def place_bitunix_limit(ctx, setup):
    """Bitunix limit entry (§5): POST /api/v1/futures/trade/place_order with
    orderType LIMIT, price = limit_price, effect GTC, TP via the tpPrice
    fields (only if the setup has a target), stop via slPrice fields (only
    if the setup has a stop). Returns the order id."""
    symbol = setup["symbol"]
    direction = (setup.get("direction") or "long").lower()
    data = {"symbol": symbol,
            "side": "BUY" if direction == "long" else "SELL",
            "tradeSide": "OPEN", "orderType": "LIMIT",
            "price": str(setup["limit_price"]), "qty": str(setup.get("size")),
            "effect": "GTC"}
    if setup.get("target") is not None:
        data["tpPrice"] = str(setup["target"])
        data["tpStopType"] = "MARK_PRICE"
        data["tpOrderType"] = "MARKET"
    stop = setup.get("stop")
    if stop not in (None, "none"):
        data["slPrice"] = str(stop)
        data["slStopType"] = "MARK_PRICE"
        data["slOrderType"] = "MARKET"
    desc = ("place limit order: %s %s %s @ %s GTC, TP %s, stop %s"
            % (data["side"], setup.get("size"), symbol,
               setup["limit_price"], setup.get("target"), stop))
    if ctx.dry_run:
        ctx.would(setup["id"], desc)
        return "dry-run-order"
    resp = bitunix_signer("POST", "/api/v1/futures/trade/place_order", data=data)
    data_out = resp.get("data") if isinstance(resp, dict) else None
    oid = (data_out or {}).get("orderId") if isinstance(data_out, dict) else None
    if not oid:
        raise RuntimeError("place_order returned no orderId: %s"
                           % json.dumps(resp)[:300])
    return str(oid)


def close_ibkr_market(ctx, setup, account_id):
    """IBKR market close on exit (§4, §6): a market order on the closing
    side for the position qty. Returns the close order id."""
    symbol = setup["symbol"]
    direction = (setup.get("direction") or "long").lower()
    size = setup.get("size", 1)
    conid, _mult = resolve_ibkr_conid(ctx, symbol)
    coid = "%s-close" % setup["id"]
    order = {"conid": conid, "orderType": "MKT",
             "side": closing_side(direction), "tif": "DAY",
             "quantity": size, "cOID": coid}
    desc = ("close position: market %s %s %s (conid %s)"
            % (closing_side(direction), size, symbol, conid))
    if ctx.dry_run:
        ctx.would(setup["id"], desc)
        return "dry-run-close"
    resp = ibkr_gateway_post_with_reply(
        "/iserver/account/%s/orders" % account_id, {"orders": [order]})
    oid = None
    if isinstance(resp, list):
        for o in resp:
            oid = o.get("order_id") or o.get("orderId") or oid
    elif isinstance(resp, dict):
        oid = resp.get("order_id") or resp.get("orderId")
    if not oid:
        raise RuntimeError("close order returned no order id: %s"
                           % json.dumps(resp)[:300])
    return str(oid)


def close_bitunix_market(ctx, setup, position_id, qty):
    """Bitunix market close on exit (§5): POST place_order with side = the
    POSITION side, tradeSide CLOSE, orderType MARKET, qty, positionId.
    Returns the close order id."""
    symbol = setup["symbol"]
    direction = (setup.get("direction") or "long").lower()
    data = {"symbol": symbol, "side": position_side(direction),
            "tradeSide": "CLOSE", "orderType": "MARKET",
            "qty": str(qty), "positionId": str(position_id)}
    desc = ("close position: market close %s %s (position side %s, "
            "positionId %s)" % (qty, symbol, data["side"], position_id))
    if ctx.dry_run:
        ctx.would(setup["id"], desc)
        return "dry-run-close"
    resp = bitunix_signer("POST", "/api/v1/futures/trade/place_order", data=data)
    data_out = resp.get("data") if isinstance(resp, dict) else None
    oid = (data_out or {}).get("orderId") if isinstance(data_out, dict) else None
    if not oid:
        raise RuntimeError("close order returned no orderId: %s"
                           % json.dumps(resp)[:300])
    return str(oid)


def cancel_ibkr_order(ctx, setup, account_id, order_id, reason):
    """Cancel an IBKR order: DELETE /iserver/account/{accountId}/order/{orderId}
    (§6 fill detection). Verify by re-reading the order status."""
    desc = "cancel order %s (%s)" % (order_id, reason)
    if ctx.dry_run:
        ctx.would(setup["id"], desc)
        return
    ibkr_gateway("DELETE", "/iserver/account/%s/order/%s" % (account_id, order_id))
    st = ibkr_order_status(order_id)
    status = (st.get("status") or st.get("order_status") or "").lower()
    if status not in ("cancelled", "canceled", "cancelled."):
        raise RuntimeError("cancel did not take: order %s status %s"
                           % (order_id, st.get("status")))


def cancel_bitunix_order(ctx, setup, order_id, reason):
    """Cancel a Bitunix order: POST /api/v1/futures/trade/cancel_orders
    (§5). Verify by re-reading the order detail (status must be CANCELED)."""
    desc = "cancel order %s (%s)" % (order_id, reason)
    if ctx.dry_run:
        ctx.would(setup["id"], desc)
        return
    bitunix_signer("POST", "/api/v1/futures/trade/cancel_orders",
                   data={"symbol": setup["symbol"],
                         "orderList": [{"orderId": str(order_id)}]})
    detail = bitunix_order_detail(order_id)
    if (detail.get("status") or "") != "CANCELED":
        raise RuntimeError("cancel did not take: order %s status %s"
                           % (order_id, detail.get("status")))


def cancel_ibkr_tp(ctx, setup, account_id):
    """Cancel the TP order on an exit (§4 exit flow). The TP is a standalone
    order (bracket child); cancel it before closing at market so it cannot
    open the opposite position. No-op if there is no TP order id."""
    tp_id = setup.get("tp_order_id")
    if not tp_id:
        return
    cancel_ibkr_order(ctx, setup, account_id, tp_id, "TP cancel on exit")


def cancel_bitunix_tpsl(ctx, setup):
    """Cancel the pending TP/SL order on a Bitunix exit (§5). The TP is bound
    to the position, so this is a safety net and is expected to be a no-op
    once the position closes; the script still calls it first."""
    symbol = setup["symbol"]
    pending = bitunix_pending_tpsl(symbol)
    for o in pending:
        oid = o.get("orderId")
        if oid:
            cancel_bitunix_order(ctx, setup, oid, "TP/SL cancel on exit")


# --- Setup processing ------------------------------------------------------

def seed_exit_watermark(setup, checker_out):
    """Seed the exit watermark to the open of the last closed bar on the exit
    timeframe at entry/fill time (§4 Watermark). Returns the seeded value."""
    exit_tf = ((setup.get("exit") or {}).get("timeframe")
               or setup.get("timeframe") or "30m").lower()
    # The checker reports the exit bar's open in exit_bar_utc, or the
    # newest closed bar on the exit timeframe in the watermark block.
    wm = checker_out.get("watermark") or {}
    exit_wm = wm.get("exit") or {}
    newest = exit_wm.get("newest_open_utc")
    if not newest:
        newest = checker_out.get("exit_bar_utc")
    if not newest:
        return None
    # Normalize to the checker's watermark format (ISO with Z).
    if "T" not in newest:
        newest = newest.replace(" ", "T") + "Z"
    setup.setdefault("watermarks", {})[exit_tf] = newest
    return newest


def advance_exit_watermark(setup, checker_out):
    """Advance the exit watermark to the open of the last closed bar on the
    exit timeframe (Nov 27). Mirrors seed_exit_watermark, which does
    this once at entry; this runs after every run where an in_trade setup's
    exit is evaluated and does NOT fire, so the missed-bars walk covers
    only bars that closed after the last evaluation. After this, changing
    an exit level is safe by construction: a raised level is never
    evaluated against an old post-entry bar, because the watermark has
    already advanced past it. Only advances when the checker actually
    returned an exit watermark; returns the new value, or None. The
    monitor persists the change via the save_setup branch (watermarks is
    not None). Blind-window behavior is preserved: the watermark sits at
    the last bar the checker evaluated, so bars that closed while blind
    are still in the walk when it comes back (bounded by the checker's
    10-bar fetch)."""
    exit_tf = ((setup.get("exit") or {}).get("timeframe")
               or setup.get("timeframe") or "30m").lower()
    wm = checker_out.get("watermark") or {}
    exit_wm = wm.get("exit") or {}
    newest = exit_wm.get("newest_open_utc")
    if not newest:
        newest = checker_out.get("exit_bar_utc")
    if not newest:
        return None
    if "T" not in newest:
        newest = newest.replace(" ", "T") + "Z"
    setup.setdefault("watermarks", {})[exit_tf] = newest
    return newest


def advance_watermark(setup, checker_out):
    """Advance the trigger watermark to the newest closed bar the checker
    evaluated (§4 Watermark)."""
    wm = checker_out.get("watermark") or {}
    trig = wm.get("trigger") or {}
    newest = trig.get("newest_open_utc")
    tf = (setup.get("timeframe") or "1h").lower()
    if newest:
        setup.setdefault("watermarks", {})[tf] = newest


def placement_guard_passes(setup, checker_out):
    """Placement guard (§4 step 4, §2): re-read current price immediately
    before placing; if it has reached the target, treat as past_target.
    Returns (passes, current_price)."""
    current = checker_out.get("now_price")
    if current is None:
        current = checker_out.get("close")
    if current is None:
        raise SetupError("checker gave no current price for the placement guard")
    target = setup.get("target")
    if target is None:
        return True, current
    direction = (setup.get("direction") or "long").lower()
    if direction == "long" and current >= target:
        return False, current
    if direction == "short" and current <= target:
        return False, current
    return True, current


def check_idempotency(ctx, setup):
    """Idempotency first (§4 entry flow step 1): check whether THIS setup
    already has an order or position. The setup's own order_id / position_id
    are the identifiers. A venue-wide signal (the IBKR ledger's total
    unrealizedpnl, or another setup's position on the same symbol) does NOT
    establish that THIS setup placed an order — it only shows the venue has
    a position, which may belong to a different setup. Treating a venue-wide
    signal as this setup's duplicate would wrongly block every fresh trigger
    while any position is open on the venue. If this setup's order or
    position already exists, treat entry as placed. Returns True if a
    duplicate exists."""
    venue = setup["venue"]
    oid = setup.get("order_id")
    pid = setup.get("position_id")
    if venue == "ibkr":
        if ctx.account_id is None:
            ctx.account_id = ibkr_account_id()
        if oid:
            st = ibkr_order_status(oid)
            status = (st.get("status") or "").lower()
            if status in ("submitted", "presubmitted", "filled",
                          "partiallyfilled"):
                return True
        # A position_id on IBKR cannot be attributed from the ledger (the
        # ledger gives a venue-wide total, not a per-setup position), so the
        # order_id is the identifier here.
        return False
    # Bitunix: the setup's own order, or its own position by position_id.
    if pid:
        for p in bitunix_positions(setup["symbol"]):
            if str(p.get("positionId")) == str(pid):
                return True
    if oid:
        detail = bitunix_order_detail(oid)
        if (detail.get("status") or "") in ("NEW_", "PART_FILLED", "FILLED"):
            return True
    return False


def pairing_check(ctx, setup, checker_out):
    """Pairing check (§4 entry flow step 2): chart_feed must match the
    class's bar source and anchor_check must match each anchor price to an
    exact OHLC value on its own bar, to the cent. Run via the checker's
    --anchor-check. For a price/market entry there is no line, so this is a
    no-op. Returns True if the pairing passes. Raises SetupError if the
    checker cannot evaluate it."""
    if entry_type(setup) in ("price", "market"):
        return True
    venue = setup["venue"]
    path = ctx.setup_paths[setup["id"]]
    out = run_checker(venue, path, anchor_check=True)
    status = out.get("status")
    if status == "anchor_ok":
        return True
    if status == "anchor_refused":
        return False
    raise SetupError("anchor check returned unrecognized status: %r" % (status,))


def _bitunix_position_matches(setup, p):
    """True if position dict p matches this setup (side + qty). A position
    with no `side` field is not filtered on side (match on qty only). Used
    both for the entry fill read and the in-trade self-healing adoption."""
    if not isinstance(p, dict):
        return False
    direction = (setup.get("direction") or "long").lower()
    want_side = "BUY" if direction == "long" else "SELL"
    pside = p.get("side")
    if pside is not None and (pside or "").upper() != want_side:
        return False
    size = setup.get("size")
    if size is not None and p.get("qty") is not None:
        try:
            if abs(float(p["qty"]) - float(size)) > 1e-9:
                return False
        except (TypeError, ValueError):
            return False
    return True


def _find_bitunix_position_for_entry(setup):
    """Find the position an entry order just opened: query
    get_pending_positions for the symbol and match by side + qty. Returns
    the position dict, or None if zero or more than one position matches
    (ambiguous: do not guess)."""
    try:
        positions = bitunix_positions(setup["symbol"])
    except RuntimeError:
        return None
    matches = [p for p in positions if _bitunix_position_matches(setup, p)]
    if len(matches) == 1:
        return matches[0]
    return None


def record_entry_fill(ctx, setup, venue, entry_id, guard_price):
    """Record the actual fill as entry_price (bug 1) and, for Bitunix, the
    positionId (bug 2a) and the position's actual leverage/margin mode
    (Nov 26, for the live-block header). Mutates the setup dict.
    Bitunix: read get_pending_positions for the symbol and match the position
    this order opened (side + qty); record its avgOpenPrice as entry_price,
    its positionId, and its leverage/marginMode under position_leverage /
    position_margin_mode (distinct from the setup's declared leverage /
    margin_mode and from the global default, so the header shows what the
    position actually is). IBKR: read the entry order status; if Filled, record
    its average_price. If the fill cannot be read, keep the guard price and
    set entry_price_unverified: true so a later run can correct it (the
    in-trade check does that correction). In dry-run, log the WOULD action
    and keep the guard price with the unverified marker (no real order
    exists to read)."""
    sid = setup["id"]
    setup["entry_price"] = guard_price
    if ctx.dry_run:
        if venue == "bitunix":
            ctx.would(sid, "read the fill (avgOpenPrice) and record it as "
                           "entry_price, and record the positionId")
        else:
            ctx.would(sid, "read the fill price (average_price) from the "
                           "entry order status and record it as entry_price")
        setup["entry_price_unverified"] = True
        return
    if venue == "bitunix":
        pos = _find_bitunix_position_for_entry(setup)
        if pos is not None:
            avg = pos.get("avgOpenPrice")
            if avg is not None:
                setup["entry_price"] = float(avg)
            pid = pos.get("positionId")
            if pid is not None:
                setup["position_id"] = str(pid)
            # The position's actual leverage/margin mode (Nov 26):
            # recorded under position_* keys (distinct from the setup's
            # declared leverage/margin_mode and from the global default),
            # so the entry-run and unverified live blocks can show the
            # header with the real values. Persisted in the setup file
            # like position_id.
            if pos.get("leverage") is not None:
                setup["position_leverage"] = pos.get("leverage")
            if pos.get("marginMode") is not None:
                setup["position_margin_mode"] = pos.get("marginMode")
            setup.pop("entry_price_unverified", None)
        else:
            setup["entry_price_unverified"] = True
            ctx.log("%s: could not read the fill position after entry; "
                    "entry_price is the guard price (unverified)" % sid)
    else:
        try:
            st = ibkr_order_status(entry_id)
        except RuntimeError as e:
            st = None
            ctx.log("%s: could not read the entry order status: %s" % (sid, e))
        if isinstance(st, dict) and (st.get("status") or "").lower() == "filled":
            avg = st.get("average_price")
            if avg is not None:
                setup["entry_price"] = float(avg)
                setup.pop("entry_price_unverified", None)
            else:
                setup["entry_price_unverified"] = True
        else:
            setup["entry_price_unverified"] = True
            ctx.log("%s: entry order not yet Filled; entry_price is the "
                    "guard price (unverified)" % sid)


def do_entry(ctx, setup, checker_out):
    """The entry flow (§4 Entry flow), on `trigger`. Returns the new status
    ('in_trade' on success, 'trigger_retry' on a retryable failure,
    'trigger_failed' after the 3rd failure, or 'watching' when the entry was
    skipped without consuming a retry attempt). Raises SetupError on an
    ambiguous state (the setup is left unchanged)."""
    venue = setup["venue"]
    sid = setup["id"]
    # 1. Idempotency first.
    if check_idempotency(ctx, setup):
        ctx.log("%s: order/position already exists (idempotency); treating "
                "entry as placed" % sid)
        return "in_trade"
    # 2. Pairing check (no-op for price/market entries).
    if not pairing_check(ctx, setup, checker_out):
        # ERROR, not an event line: the setup cannot arm (chart_feed/
        # anchor mismatch). It stays watching, but the WAIT append is
        # skipped for a setup with an ERROR item this run, so the ERROR
        # item is its only report presence.
        collect_error(ctx, setup,
                      "Pairing refused (chart_feed/anchor mismatch); "
                      "not arming",
                      checker_out.get("now_price"))
        ctx.main_notes.append("%s pairing refused; not arming" % sid)
        return "watching"
    # 3. Market-close trigger (IBKR only; settlement exception gated).
    if checker_out.get("market_close_trigger"):
        if checker_out.get("evaluated_on_settlement") and SETTLEMENT_EXCEPTION_ACTIVE:
            pass  # settlement exception: the market is still open, proceed
        else:
            # ERROR, not an event line: the setup triggered but the
            # market is closed, so it needs a manual entry. It stays
            # watching, but the WAIT append is skipped for a setup with
            # an ERROR item this run, so the ERROR item is its only
            # report presence.
            collect_error(ctx, setup,
                          "Triggered at market close; manual entry required",
                          checker_out.get("now_price"))
            ctx.main_notes.append("%s triggered at market close; manual entry"
                                  % sid)
            advance_watermark(setup, checker_out)
            return "watching"
    # 4. Placement guard.
    passes, current = placement_guard_passes(setup, checker_out)
    if not passes:
        # SKIP, not an event line: the past-target skip renders in the
        # SKIP section (Trigger/Target/Current/Reason), and the raw
        # "<id> past target at placement guard ..." line no longer
        # appears in the report. The main-chat one-liner is kept.
        collect_skip(ctx, setup, "TP exceeded", current)
        ctx.main_notes.append("%s past target; closed" % sid)
        ctx.log("%s past target at placement guard (now %s, target %s)"
                % (sid, current, setup.get("target")))
        return "closed_past_target"
    # 5. Position cap (10 per venue, count-based).
    if ctx.in_trade_count[venue] >= MAX_POSITIONS_PER_VENUE:
        # SKIP, not an event line: the cap skip renders in the SKIP
        # section each run it is skipped, until a slot frees. The
        # main-chat one-liner is kept.
        collect_skip(ctx, setup,
                     "At cap (%d/%d)" % (ctx.in_trade_count[venue],
                                         MAX_POSITIONS_PER_VENUE),
                     current)
        ctx.main_notes.append("%s entry skipped: %s at cap" % (sid, venue))
        ctx.log("%s entry skipped: %s at cap (%d/%d)"
                % (sid, venue, ctx.in_trade_count[venue],
                   MAX_POSITIONS_PER_VENUE))
        return "watching"
    # 6. Account state (Bitunix only: leverage/margin mode, set-if-differ).
    if venue == "bitunix":
        ensure_bitunix_account(ctx, setup)
    # 7. Place the order.
    etype = entry_type(setup)
    try:
        if venue == "ibkr":
            if ctx.account_id is None:
                ctx.account_id = ibkr_account_id()
            if etype == "limit":
                entry_id, tp_id = place_ibkr_bracket(
                    ctx, setup, ctx.account_id, "LMT", setup["limit_price"])
            else:
                entry_id, tp_id = place_ibkr_bracket(
                    ctx, setup, ctx.account_id, "MKT", None)
        else:
            if etype == "limit":
                entry_id = place_bitunix_limit(ctx, setup)
                tp_id = None
            else:
                entry_id = place_bitunix_market(ctx, setup)
                tp_id = None
    except (RuntimeError, SetupError) as e:
        # Placement failure: increment attempts, record the error, retry.
        attempts = setup.get("entry_attempts", 0) + 1
        setup["entry_attempts"] = attempts
        setup["last_entry_error"] = str(e)[:300]
        setup["last_entry_attempt"] = attempts
        next_step = ("retrying next run" if attempts < MAX_ENTRY_ATTEMPTS
                     else "giving up; re-arm to retry")
        ctx.main_notes.append("%s entry failed (attempt %d of %d)"
                              % (sid, attempts, MAX_ENTRY_ATTEMPTS))
        if attempts >= MAX_ENTRY_ATTEMPTS:
            # Terminal: SKIP only (Reason: the failure, short form). No
            # event line and no ERROR item: SKIP already carries it.
            collect_skip(ctx, setup,
                         "Entry failed: %s" % str(e)[:100], current)
            return "trigger_failed"
        # Retryable: ERROR. The setup is trigger_retry (not watching), so
        # it is in no state line; the ERROR item is its only presence.
        collect_error(ctx, setup,
                      "Entry failed (attempt %d of %d): %s, %s"
                      % (attempts, MAX_ENTRY_ATTEMPTS, str(e)[:100],
                         next_step),
                      current)
        return "trigger_retry"
    # 8. Success: record ids, the actual fill as entry_price, seed the exit
    # watermark, go in_trade.
    setup["order_id"] = entry_id
    if tp_id:
        setup["tp_order_id"] = tp_id
    guard_price = checker_out.get("close") or checker_out.get("now_price")
    record_entry_fill(ctx, setup, venue, entry_id, guard_price)
    setup["entry_attempts"] = 0
    seeded = seed_exit_watermark(setup, checker_out)
    advance_watermark(setup, checker_out)
    if ctx.dry_run and seeded:
        ctx.would(sid, "seed the exit watermark to %s" % seeded)
    ctx.in_trade_count[venue] += 1
    # No event line: an entry renders as a LIVE block on the entry run
    # (added by the main loop from the status change). The main-chat
    # one-liner is kept.
    ctx.main_notes.append("%s entered %s %s" % (sid, setup.get("direction"),
                                                setup.get("symbol")))
    return "in_trade"


def ensure_bitunix_account(ctx, setup):
    """Bitunix account state (§5, §4 step 6): read leverage and margin mode,
    set only the values that differ. The effective leverage is the setup's
    declared `leverage` when present, otherwise the global default from
    `hidden_files/bitunix-defaults.json` (Nov 26); the effective
    margin mode is the setup's declared `margin_mode` when present,
    otherwise the default. Setup-level always wins, per field. If neither
    the setup nor the defaults declare a value, nothing is set (the
    account keeps whatever it has). If a set fails because a position is
    open on the symbol, proceed with the account's current values and note
    the mismatch rather than failing the entry. Any other set failure is an
    entry failure. Applies at entry time only, for new positions; it never
    touches a live position's leverage for the default."""
    symbol = setup["symbol"]
    # Effective values: setup-declared wins per field, else the global
    # default. A missing/unparseable defaults file means no default.
    defaults = getattr(ctx, "bitunix_defaults", None) or {}
    want_lev = setup.get("leverage")
    if want_lev is None:
        want_lev = defaults.get("leverage")
    want_mode = setup.get("margin_mode")
    if want_mode is None:
        want_mode = defaults.get("margin_mode")
    try:
        cur = bitunix_signer(
            "GET", "/api/v1/futures/account/get_leverage_margin_mode",
            params={"symbol": symbol, "marginCoin": "USDT"})
    except RuntimeError as e:
        raise SetupError("could not read leverage/margin mode: %s" % e)
    data = cur.get("data") if isinstance(cur, dict) else None
    if not isinstance(data, dict):
        raise SetupError("leverage/margin mode returned unexpected shape")
    # Nothing to set unless the setup or the defaults declare a value.
    if want_lev is None and want_mode is None:
        return
    if want_mode is not None and data.get("marginMode") != want_mode:
        try:
            bitunix_signer("POST", "/api/v1/futures/account/change_margin_mode",
                           data={"marginMode": want_mode, "symbol": symbol,
                                 "marginCoin": "USDT"})
        except RuntimeError as e:
            if "position" in str(e).lower() or "order" in str(e).lower():
                ctx.log("%s: margin mode set failed (position/order open); "
                        "proceeding with current values" % setup["id"])
            else:
                raise SetupError("margin mode set failed: %s" % e)
    if want_lev is not None and data.get("leverage") != want_lev:
        try:
            bitunix_signer("POST", "/api/v1/futures/account/change_leverage",
                           data={"symbol": symbol, "leverage": want_lev,
                                 "marginCoin": "USDT"})
        except RuntimeError as e:
            if "position" in str(e).lower() or "order" in str(e).lower():
                ctx.log("%s: leverage set failed (position/order open); "
                        "proceeding with current values" % setup["id"])
            else:
                raise SetupError("leverage set failed: %s" % e)


def process_limit_watching(ctx, setup):
    """Limit-entry setup in `watching` (§4 Limit entry flow): check the order
    status each run. Filled -> in_trade (record fill price, seed watermark).
    Still open -> waiting (reported, never re-place). Cancelled/rejected ->
    trigger_failed, no auto-retry. No order_id -> place it (retry path, up to
    3 attempts). Returns the new status."""
    venue = setup["venue"]
    sid = setup["id"]
    oid = setup.get("order_id")
    if not oid:
        # Retry path: creation-time placement failed. Place it now.
        try:
            if venue == "ibkr":
                if ctx.account_id is None:
                    ctx.account_id = ibkr_account_id()
                entry_id, tp_id = place_ibkr_bracket(
                    ctx, setup, ctx.account_id, "LMT", setup["limit_price"])
            else:
                entry_id = place_bitunix_limit(ctx, setup)
                tp_id = None
        except (RuntimeError, SetupError) as e:
            attempts = setup.get("entry_attempts", 0) + 1
            setup["entry_attempts"] = attempts
            setup["last_entry_error"] = str(e)[:300]
            next_step = ("retrying next run" if attempts < MAX_ENTRY_ATTEMPTS
                         else "giving up; re-arm to retry")
            ctx.main_notes.append("%s limit placement failed (attempt %d of %d)"
                                  % (sid, attempts, MAX_ENTRY_ATTEMPTS))
            if attempts >= MAX_ENTRY_ATTEMPTS:
                # Terminal: SKIP (like a terminal market entry failure).
                collect_skip(ctx, setup,
                             "Entry failed: %s" % str(e)[:100])
                return "trigger_failed"
            # Retryable: ERROR. No order was placed, so the setup is not
            # in WAIT (the limit WAIT branch requires an order_id).
            collect_error(ctx, setup,
                          "Limit placement failed (attempt %d of %d): %s, %s"
                          % (attempts, MAX_ENTRY_ATTEMPTS, str(e)[:100],
                             next_step))
            return "watching"
        setup["order_id"] = entry_id
        if tp_id:
            setup["tp_order_id"] = tp_id
        setup["entry_attempts"] = 0
        # No event line: the setup renders as a WAIT block. The main-chat
        # one-liner is kept.
        ctx.main_notes.append("%s limit order placed @ %s"
                              % (sid, setup["limit_price"]))
        return "watching"
    # Fill detection.
    if venue == "ibkr":
        if ctx.account_id is None:
            ctx.account_id = ibkr_account_id()
        st = ibkr_order_status(oid)
        status = (st.get("status") or "").lower()
        if status == "filled":
            fill = st.get("average_price")
            if fill is None:
                raise SetupError("filled order %s has no average_price" % oid)
            setup["entry_price"] = fill
            setup["status"] = "in_trade"
            # Seed the exit watermark from the checker's exit bar.
            checker_out = run_checker_cached(ctx, venue, sid)
            seed_exit_watermark(setup, checker_out)
            ctx.in_trade_count[venue] += 1
            # No event line: the fill renders as a LIVE block on this run
            # (added by the main loop from the status change). The
            # main-chat one-liner is kept.
            ctx.main_notes.append("%s limit filled @ %s" % (sid, fill))
            return "in_trade"
        if status in ("cancelled", "canceled", "rejected"):
            # SKIP: the order is gone on the exchange, no auto-retry.
            collect_skip(ctx, setup,
                         "Limit order %s on the exchange; no auto-retry"
                         % status)
            ctx.main_notes.append("%s limit order %s" % (sid, status))
            return "trigger_failed"
        # Still open (Submitted, PreSubmitted, PartiallyFilled, ...): waiting.
        return "watching"
    # Bitunix.
    detail = bitunix_order_detail(oid)
    status = detail.get("status") or ""
    if status == "FILLED":
        positions = bitunix_positions(setup["symbol"])
        if not positions:
            raise SetupError("order %s FILLED but no position found" % oid)
        fill = positions[0].get("avgOpenPrice")
        if fill is None:
            raise SetupError("position has no avgOpenPrice for order %s" % oid)
        setup["entry_price"] = fill
        setup["position_id"] = positions[0].get("positionId")
        checker_out = run_checker_cached(ctx, venue, sid)
        seed_exit_watermark(setup, checker_out)
        ctx.in_trade_count[venue] += 1
        # No event line: the fill renders as a LIVE block on this run
        # (added by the main loop from the status change). The main-chat
        # one-liner is kept.
        ctx.main_notes.append("%s limit filled @ %s" % (sid, fill))
        return "in_trade"
    if status == "CANCELED":
        # SKIP: the order is gone on the exchange, no auto-retry.
        collect_skip(ctx, setup,
                     "Limit order cancelled on the exchange; no auto-retry")
        ctx.main_notes.append("%s limit order cancelled" % sid)
        return "trigger_failed"
    # NEW_ / PART_FILLED: still waiting.
    return "watching"


def run_checker_cached(ctx, venue, setup_id):
    """Run the checker for a setup, reusing the connectivity probe result
    when this run already computed it."""
    path = ctx.setup_paths[setup_id]
    if path in ctx.checker_cache:
        return ctx.checker_cache[path]
    out = run_checker(venue, path)
    ctx.checker_cache[path] = out
    return out


def process_in_trade(ctx, setup):
    """In-trade setup (§4 IBKR in_trade check, §5 exit): confirm the position
    is open, evaluate the exit, detect a TP fill. Returns the new status
    ('in_trade', 'closed_exit', 'closed_tp', or 'closed_other')."""
    venue = setup["venue"]
    sid = setup["id"]
    direction = (setup.get("direction") or "long").lower()
    checker_out = run_checker_cached(ctx, venue, sid)
    # 1. Is the position still open?
    if venue == "ibkr":
        if ctx.account_id is None:
            ctx.account_id = ibkr_account_id()
        ledger = ibkr_ledger(ctx.account_id)
        try:
            pnl = float(ledger.get("unrealizedpnl") or 0)
        except (TypeError, ValueError):
            raise SetupError("ledger returned an unrecognized unrealizedpnl: %r"
                             % (ledger.get("unrealizedpnl"),))
        if pnl == 0:
            # Breakeven guard (§4): 0.0 alone does not prove flat. Confirm an
            # exit order filled or the orders are gone before concluding flat.
            tp_id = setup.get("tp_order_id")
            tp_filled = False
            tp_price = None
            if tp_id:
                st = ibkr_order_status(tp_id)
                if (st.get("status") or "").lower() == "filled":
                    tp_filled = True
                    tp_price = st.get("average_price")
            if tp_filled:
                return close_setup(ctx, setup, "closed_tp", tp_price,
                                   checker_out)
            # Check the stop, if one was attached.
            stop_id = setup.get("stop_order_id")
            if stop_id:
                st = ibkr_order_status(stop_id)
                if (st.get("status") or "").lower() == "filled":
                    return close_setup(ctx, setup, "closed_other",
                                       st.get("average_price"), checker_out)
            # Neither exit filled: treat as still open (breakeven guard).
            ctx.log("%s: ledger flat (unrealizedpnl 0.0) but no exit filled; "
                    "treating as still open (breakeven guard)" % sid)
        # Correct an unverified entry_price from the entry order's actual
        # fill (bug 1 follow-up): the entry recorded the guard price because
        # the order was not yet Filled when it was read at entry time.
        if setup.get("entry_price_unverified") and setup.get("order_id"):
            try:
                st = ibkr_order_status(setup["order_id"])
            except RuntimeError:
                st = None
            if (isinstance(st, dict)
                    and (st.get("status") or "").lower() == "filled"
                    and st.get("average_price") is not None):
                setup["entry_price"] = float(st["average_price"])
                setup.pop("entry_price_unverified", None)
                ctx.log("%s: corrected entry_price to the fill %s"
                        % (sid, setup["entry_price"]))
        # Open: collect for the report and evaluate the exit.
        return evaluate_exit_ibkr(ctx, setup, checker_out, pnl)
    # Bitunix: position gone = closed. Check the position first.
    positions = bitunix_positions(setup["symbol"])
    mine = None
    for p in positions:
        if str(p.get("positionId")) == str(setup.get("position_id")):
            mine = p
            break
    if mine is None and setup.get("position_id"):
        # Position gone: it closed. The TP is bound to the position, so a
        # closed position takes its TP order with it. If the TP order is
        # STILL pending while the position is gone, that is contradictory
        # (ambiguous state) — stop and flag it, never guess.
        pending = bitunix_pending_tpsl(setup["symbol"])
        target = setup.get("target")
        tp_still_pending = any(
            o.get("tpPrice") is not None and target is not None
            and float(o.get("tpPrice")) == float(target)
            for o in pending)
        if tp_still_pending:
            raise SetupError(
                "position %s gone but its TP order is still pending; "
                "ambiguous close" % setup.get("position_id"))
        # Reconcile from history (Nov 26 fix): the close price and
        # realized P&L come from the exchange fill, never the spot close.
        # The spot close misreported four closes in a row (all SL fires).
        try:
            hist = bitunix_history_positions(setup["symbol"])
        except RuntimeError as e:
            raise SetupError("could not read history positions for %s: %s; "
                             "close unreconciled, will retry next run"
                             % (setup["symbol"], e))
        rec = None
        for p in hist:
            if str(p.get("positionId")) == str(setup.get("position_id")):
                rec = p
                break
        if rec is None:
            raise SetupError(
                "position %s gone but not in history; cannot reconcile "
                "the close (will retry next run)" % setup.get("position_id"))
        try:
            fill = float(rec["closePrice"])
            realized = round(float(rec["realizedPNL"]), 2)
        except (TypeError, ValueError, KeyError) as e:
            raise SetupError("history record for position %s has no "
                             "closePrice/realizedPNL: %s"
                             % (setup.get("position_id"), e))
        new_status, reason = classify_bitunix_close(setup, fill)
        return close_setup(ctx, setup, new_status, fill, checker_out,
                           realized=realized, reason=reason)
    if mine is None:
        # Self-healing adoption (bug 2b): no position_id was recorded at
        # entry, but there may be exactly one open position for the symbol
        # whose side and qty match this setup — the entry the script placed
        # but never recorded. Adopt it (record its positionId) instead of
        # erroring. Zero or more than one match is ambiguous: keep the
        # error, do not guess.
        if not setup.get("position_id"):
            matches = [p for p in positions
                       if _bitunix_position_matches(setup, p)]
            if len(matches) == 1 and matches[0].get("positionId") is not None:
                mine = matches[0]
                setup["position_id"] = str(mine["positionId"])
                ctx.log("%s: adopted open position %s (no position_id was "
                        "recorded at entry)" % (sid, mine["positionId"]))
        if mine is None:
            # No position_id recorded and no position found: ambiguous. Do
            # not guess; flag it.
            raise SetupError("no position found for %s and no position_id "
                             "recorded" % sid)
    # Correct an unverified entry_price from the position's actual fill
    # (bug 1 follow-up): the entry recorded the guard price because the
    # fill could not be read at entry time; the position's avgOpenPrice is
    # the fill.
    if setup.get("entry_price_unverified") and mine.get("avgOpenPrice") is not None:
        setup["entry_price"] = float(mine["avgOpenPrice"])
        setup.pop("entry_price_unverified", None)
        ctx.log("%s: corrected entry_price to the fill %s"
                % (sid, setup["entry_price"]))
    return evaluate_exit_bitunix(ctx, setup, checker_out, mine)


def read_bitunix_close_fill(ctx, setup, close_order_id):
    """The fill for a monitor-placed market close (Bitunix, Nov 26 fix):
    prefer the close order's avgPrice (fast), fall back to the history
    position for the net realizedPNL. Returns (fill, realized_or_None).
    Raises SetupError if neither is available — the position-gone path
    reconciles it from history on the next run. Never the spot close."""
    fill = None
    try:
        detail = bitunix_order_detail(close_order_id)
        if ((detail.get("status") or "") == "FILLED"
                and detail.get("avgPrice") is not None):
            fill = float(detail["avgPrice"])
    except (RuntimeError, ValueError, TypeError):
        fill = None
    realized = None
    if setup.get("position_id"):
        try:
            hist = bitunix_history_positions(setup["symbol"])
            for p in hist:
                if str(p.get("positionId")) == str(setup.get("position_id")):
                    if p.get("closePrice") is not None:
                        fill = float(p["closePrice"])
                    if p.get("realizedPNL") is not None:
                        realized = round(float(p["realizedPNL"]), 2)
                    break
        except (RuntimeError, ValueError, TypeError):
            pass
    if fill is None:
        raise SetupError("could not read the fill for close order %s; "
                         "will reconcile from history next run"
                         % close_order_id)
    return fill, realized


def read_ibkr_close_fill(ctx, close_order_id, attempts=3):
    """The fill for a monitor-placed market close (IBKR, Nov 26 fix): the
    close order's average_price, retried briefly for the fill to land.
    Raises SetupError if the order never reads FILLED — never the spot
    close."""
    last = None
    for _ in range(attempts):
        try:
            st = ibkr_order_status(close_order_id)
        except RuntimeError as e:
            last = str(e)
            time.sleep(1)
            continue
        if (st.get("status") or "").lower() == "filled":
            avg = st.get("average_price")
            if avg is not None:
                return float(avg)
            last = "FILLED but no average_price"
        else:
            last = "status %s" % (st.get("status") or st.get("order_status"))
        time.sleep(1)
    raise SetupError("could not read the fill for close order %s (%s); "
                     "will reconcile next run" % (close_order_id, last))


def evaluate_exit_ibkr(ctx, setup, checker_out, pnl):
    """IBKR in-trade: evaluate the exit (§4). On a hit, cancel the TP and
    close at market -> closed_exit. Otherwise collect for the report."""
    sid = setup["id"]
    if checker_out.get("exit_hit"):
        if ctx.account_id is None:
            ctx.account_id = ibkr_account_id()
        cancel_ibkr_tp(ctx, setup, ctx.account_id)
        close_oid = close_ibkr_market(ctx, setup, ctx.account_id)
        if ctx.dry_run:
            # No real order was placed; the checker close is the dry-run
            # placeholder, not a fill. The fill read is skipped.
            close_price = checker_out.get("exit_close") or checker_out.get("close")
            ctx.log("%s: dry-run exit close; close price is the checker "
                    "close (placeholder, not a fill)" % sid)
        else:
            # The fill comes from the close order, not the checker close.
            close_price = read_ibkr_close_fill(ctx, close_oid)
        return close_setup(ctx, setup, "closed_exit", close_price, checker_out)
    # Still open: collect for the compact report. Advance the exit
    # watermark (Nov 27) so the missed-bars walk covers only bars
    # that closed after this evaluation; a later exit-level change is
    # then safe by construction.
    advance_exit_watermark(setup, checker_out)
    ctx.live.append({
        "ticker": ticker_for(setup), "direction": setup.get("direction", "long").upper(),
        "venue": "IBKR", "setup_id": sid,
        "entry": setup.get("entry_price"), "tp": setup.get("target"),
        "sl": setup.get("stop") if setup.get("stop") not in (None, "none") else None,
        "exit": exit_text(setup),
        "unrealized": pnl, "unrealized_unit": "paper",
        "now_price": checker_out.get("now_price"),
        "report_bar": checker_out.get("report_bar"),
        "unverified": ctx.venues["ibkr"].status != "ok",
        "category": setup.get("category"),
    })
    return "in_trade"


def evaluate_exit_bitunix(ctx, setup, checker_out, position):
    """Bitunix in-trade: evaluate the exit (§5). On a hit, cancel pending
    TP/SL orders and close at market -> closed_exit. Otherwise collect for
    the report."""
    sid = setup["id"]
    if checker_out.get("exit_hit"):
        cancel_bitunix_tpsl(ctx, setup)
        qty = position.get("qty") or setup.get("size")
        close_oid = close_bitunix_market(ctx, setup, position.get("positionId"), qty)
        if ctx.dry_run:
            # No real order was placed; the checker close is the dry-run
            # placeholder, not a fill. The fill read is skipped.
            close_price = checker_out.get("exit_close") or checker_out.get("close")
            ctx.log("%s: dry-run exit close; close price is the checker "
                    "close (placeholder, not a fill)" % sid)
            return close_setup(ctx, setup, "closed_exit", close_price, checker_out)
        # The fill comes from the close order / history, not the checker close.
        close_price, realized = read_bitunix_close_fill(ctx, setup, close_oid)
        return close_setup(ctx, setup, "closed_exit", close_price, checker_out,
                           realized=realized)
    try:
        unreal = float(position.get("unrealizedPNL", position.get("unrealizedPnl")) or 0)
    except (TypeError, ValueError):
        unreal = 0
    # Still open: advance the exit watermark (Nov 27) so the
    # missed-bars walk covers only bars that closed after this
    # evaluation; a later exit-level change is then safe by construction.
    advance_exit_watermark(setup, checker_out)
    ctx.live.append({
        "ticker": ticker_for(setup), "direction": setup.get("direction", "long").upper(),
        "venue": "Bitunix", "setup_id": sid,
        "entry": setup.get("entry_price"), "tp": setup.get("target"),
        "sl": setup.get("stop") if setup.get("stop") not in (None, "none") else None,
        "exit": exit_text(setup),
        "unrealized": unreal, "unrealized_unit": "USDT",
        "now_price": checker_out.get("now_price"),
        "report_bar": checker_out.get("report_bar"),
        "basis": checker_out.get("basis"),
        "unverified": ctx.venues["bitunix"].status != "ok",
        # The position's actual leverage/margin mode (Nov 26): from
        # the live position payload, for the live-block header.
        "leverage": position.get("leverage"),
        "margin_mode": position.get("marginMode"),
        "category": setup.get("category"),
    })
    return "in_trade"


def close_setup(ctx, setup, new_status, close_price, checker_out,
                realized=None, reason=None):
    """Record a close: compute realized P&L, add the EXIT entry for the
    report, and return the new status (the caller moves the file).
    `realized` is the exchange net realized (Bitunix history realizedPNL,
    includes fee); when provided it is used as-is, otherwise realized is
    computed from fill minus entry. `reason` is an explicit close reason
    (naming the level that fired and the fill); when omitted it is
    generated from the status as before."""
    sid = setup["id"]
    venue = setup["venue"]
    direction = (setup.get("direction") or "long").lower()
    entry = setup.get("entry_price")
    if realized is None:
        if entry is not None and close_price is not None:
            if venue == "ibkr":
                _conid, mult = resolve_ibkr_conid(ctx, setup["symbol"])
                qty = setup.get("size", 1)
                if direction == "long":
                    realized = (float(close_price) - float(entry)) * mult * qty
                else:
                    realized = (float(entry) - float(close_price)) * mult * qty
            else:
                qty = setup.get("size", 0)
                if direction == "long":
                    realized = (float(close_price) - float(entry)) * float(qty)
                else:
                    realized = (float(entry) - float(close_price)) * float(qty)
    wl = "W" if (realized is not None and realized > 0) else "L"
    # Persist the closed fields in the setup dict (bug 4): the file is moved
    # to completed/ after this and the main loop saves the dict before
    # moving it, so the fields must be written here. Both venues, exactly
    # as the IBKR close path's completed files show (status, close_price,
    # realized_pnl, closed_at, close_reason). Without this the completed
    # file keeps its old in_trade status and no close record. close_price
    # is stored numeric: the gateway returns average_price as a string
    # ("7212.00"), and the completed files carry a number.
    setup["close_price"] = (float(close_price) if close_price is not None
                            else None)
    setup["realized_pnl"] = (round(realized, 2) if realized is not None
                             else None)
    setup["closed_at"] = ctx.now.astimezone(PT).isoformat()
    if reason is None:
        if new_status == "closed_tp":
            reason = "TP %s filled at %s" % (fmt_num(setup.get("target")),
                                             fmt_num(close_price))
        elif new_status == "closed_exit":
            ex = setup.get("exit") or {}
            reason = "Exit %s (%s) hit at %s" % (fmt_num(ex.get("price")),
                                                 ex.get("timeframe"),
                                                 fmt_num(close_price))
        else:  # closed_other: the stop filled, or the position is gone without
            # the TP or the exit being hit.
            reason = ("Position closed at %s (not the TP or the exit)"
                      % fmt_num(close_price))
    setup["close_reason"] = reason
    ctx.exits.append({
        "ticker": ticker_for(setup), "direction": direction.upper(),
        "venue": "IBKR" if venue == "ibkr" else "Bitunix",
        "setup_id": sid, "entry": entry, "close": close_price,
        "realized": realized, "wl": wl,
        "realized_unit": "paper" if venue == "ibkr" else "USDT",
        "report_bar": checker_out.get("report_bar"),
        "basis": checker_out.get("basis"),
        "status": new_status,
        "review": setup.get("review"),
    })
    # No event line: the closed block carries Entry / Close / Realized.
    # The main-chat one-liner is kept.
    ctx.main_notes.append("%s closed (%s)" % (sid, new_status))
    return new_status


def ticker_for(setup):
    """The ticker for the report state lines: MES for futures, BTC for crypto."""
    symbol = setup.get("symbol", "")
    if symbol.upper().startswith("BTC"):
        return "BTC"
    return symbol.upper()


def process_setup(ctx, setup, path):
    """Handle one setup file (§4 per-setup order). Returns the new status.
    Raises SetupError for a per-setup error (the file is left unchanged)."""
    sid = setup.get("id") or os.path.basename(path).replace(".json", "")
    setup["id"] = sid
    venue = setup.get("venue")
    if venue not in ("ibkr", "bitunix"):
        raise SetupError("unrecognized venue: %r" % (venue,))
    status = setup.get("status")
    if status not in KNOWN_STATUSES:
        raise SetupError("unrecognized status: %r" % (status,))
    if status in TERMINAL_STATUSES:
        return status
    # max_wait expiry (§4 step 2): watching or trigger_retry only. An in_trade
    # position past max_wait does not auto-close; max_wait ends the watch.
    if status in ("watching", "trigger_retry") and max_wait_expired(setup, ctx.now):
        etype = entry_type(setup)
        if etype == "limit" and setup.get("order_id"):
            if venue == "ibkr":
                if ctx.account_id is None:
                    ctx.account_id = ibkr_account_id()
                cancel_ibkr_order(ctx, setup, ctx.account_id,
                                  setup["order_id"], "max_wait expiry")
            else:
                cancel_bitunix_order(ctx, setup, setup["order_id"],
                                     "max_wait expiry")
        # SKIP with Reason "Expired": the setup reached a terminal
        # non-entry outcome. No Current is available here (the checker
        # has not run for this setup yet this run), so it is omitted.
        collect_skip(ctx, setup, "Expired")
        ctx.main_notes.append("%s expired" % sid)
        return "expired"
    if status == "in_trade":
        new_status = process_in_trade(ctx, setup)
        # A setup that closes this run frees its cap slot (the baseline
        # pre-pass already counted it); a setup that stays in trade keeps
        # its slot. Do not re-count here.
        if new_status != "in_trade":
            ctx.in_trade_count[venue] -= 1
        return new_status
    # watching / trigger_retry
    etype = entry_type(setup)
    if etype == "limit":
        return process_limit_watching(ctx, setup)
    # Line / price / market entry: run the checker.
    checker_out = run_checker_cached(ctx, venue, sid)
    cstatus = checker_out.get("status")
    if cstatus == "no_trigger":
        if status == "trigger_retry":
            setup["entry_attempts"] = 0
            return "watching"
        return "watching"
    if cstatus == "past_target":
        # SKIP, not an event line: the checker's past-target verdict is
        # a past-target skip (the trigger was met but the close is
        # already past the target). Same treatment as the placement-guard
        # past-target in do_entry. The main-chat one-liner is kept.
        collect_skip(ctx, setup, "TP exceeded",
                     checker_out.get("now_price") or checker_out.get("close"))
        ctx.main_notes.append("%s past target; closed" % sid)
        ctx.log("%s past target (checker); closed" % sid)
        return "closed_past_target"
    if cstatus == "trigger":
        return do_entry(ctx, setup, checker_out)
    if cstatus == "error":
        raise SetupError("checker error: %s" % checker_out.get("reason", "?"))
    raise SetupError("checker returned unrecognized status: %r" % (cstatus,))


# --- Report rendering (Format 1, §4) ----------------------------------------

def fmt_num(x):
    if x is None:
        return "?"
    if isinstance(x, float) and x == int(x):
        return str(int(x))
    return str(x)


_BAR_RANK = {"30m": 1, "1h": 2, "4h": 3, "1d": 4, "1w": 5}

_WEEKDAYS = {"Mon": 0, "Tue": 1, "Wed": 2, "Thu": 3, "Fri": 4, "Sat": 5, "Sun": 6}
_MONTHS = {"Jan": 1, "Feb": 2, "Mar": 3, "Apr": 4, "May": 5, "Jun": 6,
           "Jul": 7, "Aug": 8, "Sep": 9, "Oct": 10, "Nov": 11, "Dec": 12}


def parse_window_end(window, now_pt):
    """The end of a report_bar window string as an aware PT datetime.

    Window forms: '8:00 AM - 8:30 AM' (same day, times only),
    '4:00 PM - 4:00 PM' (multi-day, times only; the end is the most
    recent matching time at or before now_pt), '11/22-29, 4PM'
    (1w, numeric dates, no spaces around the dash or before AM/PM;
    the end is Nov 29 4PM), '11/29-12/6, 4PM' (1w spanning months).
    The end is the bar's close time. The day is resolved against
    now_pt (the run time): the end is the most recent matching
    day/time at or before now_pt, or the explicit date for a 1w
    window. Returns None when the window is unparseable. (The
    3-letter day abbreviations were dropped Nov 28, the user's word, and
    1w went numeric with the time once, ':00' dropped, and the spaces
    around the dash and before AM/PM dropped, Nov 28, the user's word.)"""
    if not window:
        return None
    # New 1w form (no spaces around the dash or before AM/PM):
    # '11/22-29, 4PM' or '11/29-12/6, 4PM'.
    w1 = re.match(r"^(\d{1,2})/(\d{1,2})-(\d{1,2}(?:/\d{1,2})?), "
                  r"(\d{1,2})(?::(\d{2}))? ?(AM|PM)$", window.strip())
    if w1:
        open_month = int(w1.group(1))
        open_day = int(w1.group(2))
        close_s = w1.group(3)
        hh = int(w1.group(4))
        mm = int(w1.group(5)) if w1.group(5) is not None else 0
        ampm = w1.group(6)
        if ampm == "PM" and hh != 12:
            hh += 12
        if ampm == "AM" and hh == 12:
            hh = 0
        if "/" in close_s:
            cm, cd = close_s.split("/", 1)
            month, day = int(cm), int(cd)
        else:
            day = int(close_s)
            month = open_month
            if day < open_day:
                month += 1
                if month > 12:
                    month = 1
        try:
            end_dt = dt.datetime(now_pt.year, month, day, hh, mm, tzinfo=PT)
        except ValueError:
            return None
        if end_dt > now_pt:
            try:
                end_dt = dt.datetime(now_pt.year - 1, month, day, hh, mm, tzinfo=PT)
            except ValueError:
                return None
        return end_dt
    if " - " not in window:
        return None
    start_s, end_s = window.rsplit(" - ", 1)
    end_s = end_s.strip()
    start_s = start_s.strip()
    # The time is the tail of the end side; minutes are optional and
    # the space before AM/PM is optional ('4PM' for 1w, '4:00 PM'
    # otherwise).
    tm = re.search(r"(\d{1,2})(?::(\d{2}))? ?(AM|PM)$", end_s)
    if not tm:
        return None
    hh = int(tm.group(1))
    mm = int(tm.group(2)) if tm.group(2) is not None else 0
    ampm = tm.group(3)
    if ampm == "PM" and hh != 12:
        hh += 12
    if ampm == "AM" and hh == 12:
        hh = 0
    # The date part is whatever precedes the time (trailing comma off).
    date_s = end_s[:tm.start()].strip().rstrip(",").strip()

    def explicit_date(month, day):
        # A date in now_pt's year, stepping back a year if it is in
        # the future.
        try:
            end_dt = dt.datetime(now_pt.year, month, day, hh, mm, tzinfo=PT)
        except ValueError:
            return None
        if end_dt > now_pt:
            try:
                end_dt = dt.datetime(now_pt.year - 1, month, day, hh, mm, tzinfo=PT)
            except ValueError:
                return None
        return end_dt

    if not date_s:
        # Time only (same-day or multi-day): the most recent matching
        # time at or before now_pt.
        base = now_pt.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if base > now_pt:
            base -= dt.timedelta(days=1)
        return base
    # Numeric month/day ('12/6', 1w spanning months).
    dm = re.match(r"^(\d{1,2})/(\d{1,2})$", date_s)
    if dm:
        return explicit_date(int(dm.group(1)), int(dm.group(2)))
    # Month abbreviation + day ('Nov 29', old 1w form).
    mmatch = re.match(r"^(\w{3}) (\d{1,2})$", date_s)
    if mmatch:
        month = _MONTHS.get(mmatch.group(1))
        if month is None:
            return None
        return explicit_date(month, int(mmatch.group(2)))
    # Bare day ('29', 1w same month): the month comes from the start
    # side ('11/22' or 'Nov 22').
    if re.match(r"^\d{1,2}$", date_s):
        day = int(date_s)
        sm = re.match(r"^(\d{1,2})/(\d{1,2})", start_s)
        if sm:
            month = int(sm.group(1))
            open_day = int(sm.group(2))
        else:
            sm = re.match(r"^(\w{3}) (\d{1,2})", start_s)
            if not sm:
                return None
            month = _MONTHS.get(sm.group(1))
            if month is None:
                return None
            open_day = int(sm.group(2))
        if day < open_day:
            # The close is in the next month.
            month += 1
            if month > 12:
                month = 1
        return explicit_date(month, day)
    # Weekday ('Fri', old form): the most recent matching weekday/time
    # at or before now_pt.
    wd = _WEEKDAYS.get(date_s)
    if wd is None:
        return None
    base = now_pt.replace(hour=hh, minute=mm, second=0, microsecond=0)
    days_back = (base.weekday() - wd) % 7
    cand = base - dt.timedelta(days=days_back)
    if cand > now_pt:
        cand -= dt.timedelta(days=7)
    return cand


FOUR_H_HOURS_ET = (18, 22, 2, 6, 10, 14)


def _four_h_bucket_start_et(bar_start_et):
    """Start of the CME 4h bucket containing this 1h bar (ET-aware).
    Mirrors the IBKR checker's four_h_bucket_start. Buckets start at
    18:00, 22:00, 02:00, 06:00, 10:00, 14:00 ET. A bar at 01:00 ET
    belongs to the 22:00 bucket of the previous day."""
    h = bar_start_et.hour
    starts = sorted(FOUR_H_HOURS_ET)
    day = bar_start_et.date()
    for s in reversed(starts):
        if h >= s:
            return dt.datetime.combine(day, dt.time(s, 0), tzinfo=ET)
    # Before 02:00 ET, the bucket started at 22:00 the previous day.
    return dt.datetime.combine(day - dt.timedelta(days=1), dt.time(22, 0), tzinfo=ET)


def _short_time(t):
    """Clock time with ':00' dropped and no space before AM/PM
    ('4PM', '10:30PM'). Used by the 1w window (Nov 28)."""
    if t.minute == 0:
        return t.strftime("%-I%p")
    return t.strftime("%-I:%M%p")


def format_bar_window(open_utc, close_utc, timeframe):
    """PT window string for the monitor report's Crypto Bar line. Mirrors
    the checkers' format_report_window. The 3-letter day abbreviations
    are omitted (Nov 28) to keep the line short: the bar just
    closed, so the end is the close instant and the start is the
    interval before it. Same-day bars show just the times ("1:30 PM -
    2:00 PM"); multi-day bars show both times ("4:00 PM - 4:00 PM").
    1w is a special case (Nov 28): numeric dates, the time once
    (the close time), ':00' dropped, no spaces around the dash or
    before AM/PM. Same month: "11/22-29, 4PM". Different month:
    "11/29-12/6, 4PM". (For a CME 1w the open time differs from the
    close time, 3 PM vs 2 PM PT, and the open time is dropped; the
    close time is the one that matters.) No " PT" suffix here;
    run_bar_line appends it."""
    o = open_utc.astimezone(PT)
    c = close_utc.astimezone(PT)
    if timeframe == "1w":
        open_s = o.strftime("%m/%d")
        if o.month == c.month and o.year == c.year:
            close_s = c.strftime("%d")
        else:
            close_s = c.strftime("%m/%d")
        return "%s-%s, %s" % (open_s, close_s, _short_time(c))
    if o.date() == c.date():
        return "%s - %s" % (o.strftime("%-I:%M %p"),
                            c.strftime("%-I:%M %p"))
    return "%s - %s" % (o.strftime("%-I:%M %p"),
                        c.strftime("%-I:%M %p"))


def _resolve_bar_btc(close_utc):
    """Most significant timeframe whose bar closes at close_utc (crypto,
    UTC grid, no halts). Mirrors the Bitunix checker's
    resolve_report_bar_btc. Returns (timeframe, open_utc, close_utc).
    Hierarchy 1w > 1d > 4h > 1h > 30m. 1w closes Monday 00:00 UTC,
    1d closes 00:00 UTC, 4h closes 00:00/04:00/08:00/12:00/16:00/20:00
    UTC, 1h on the hour, 30m otherwise."""
    if close_utc.weekday() == 0 and close_utc.hour == 0 and close_utc.minute == 0:
        return "1w", close_utc - dt.timedelta(days=7), close_utc
    if close_utc.hour == 0 and close_utc.minute == 0:
        return "1d", close_utc - dt.timedelta(days=1), close_utc
    if close_utc.hour in (0, 4, 8, 12, 16, 20) and close_utc.minute == 0:
        return "4h", close_utc - dt.timedelta(hours=4), close_utc
    if close_utc.minute == 0:
        return "1h", close_utc - dt.timedelta(hours=1), close_utc
    return "30m", close_utc - dt.timedelta(minutes=30), close_utc


def _resolve_bar_mes(close_utc):
    """Most significant timeframe whose bar closes at close_utc (MES,
    ET session grid). Mirrors the IBKR checker's resolve_report_bar_mes.
    Returns (timeframe, open_utc, close_utc). Hierarchy 1w > 1d > 4h >
    1h > 30m. 1w closes Friday 17:00 ET, 1d closes 17:00 ET, 4h closes
    22:00/02:00/06:00/10:00/14:00/17:00 ET, 1h on the hour, 30m
    otherwise. The 1d bar opens the previous day 18:00 ET; the 1w bar
    opens Monday 18:00 ET; the 4h window is the bucket ending at the
    close (the 14:00 ET bucket holds 3 bars, 14:00-17:00 ET)."""
    close_et = close_utc.astimezone(ET)
    if close_et.weekday() == 4 and close_et.hour == 17 and close_et.minute == 0:
        open_et = (close_et - dt.timedelta(days=4)).replace(
            hour=18, minute=0, second=0, microsecond=0)
        return "1w", open_et.astimezone(dt.timezone.utc), close_utc
    if close_et.hour == 17 and close_et.minute == 0:
        open_et = (close_et - dt.timedelta(days=1)).replace(
            hour=18, minute=0, second=0, microsecond=0)
        return "1d", open_et.astimezone(dt.timezone.utc), close_utc
    if close_et.hour in (22, 2, 6, 10, 14, 17) and close_et.minute == 0:
        start_et = _four_h_bucket_start_et(close_et - dt.timedelta(minutes=1))
        return "4h", start_et.astimezone(dt.timezone.utc), close_utc
    if close_et.minute == 0:
        return "1h", close_utc - dt.timedelta(hours=1), close_utc
    return "30m", close_utc - dt.timedelta(minutes=30), close_utc


def _venue_for_path(path):
    """The venue a setup file path belongs to ("bitunix" or "ibkr"), or
    None when it cannot be determined. The path is under
    custom.bitunix/setups, custom.ibkr/setups, or a test dir's
    bitunix/setups / ibkr/setups (or bitunix/ / ibkr/) subdir."""
    for part in str(path).replace(os.sep, "/").split("/"):
        if part == "bitunix" or part.endswith(".bitunix"):
            return "bitunix"
        if part == "ibkr" or part.endswith(".ibkr"):
            return "ibkr"
    return None


def run_bar_line(ctx):
    """The Crypto Bar section (§4): one line for the whole run, `Crypto
    Bar: {timeframe}, {window} PT`, the crypto candle that just closed at
    this run's close instant.

    Computed from the run time and the bar grids, not from any setup's
    timeframe (Nov 27). The run's close instant is the minute just
    before the run (:00 for a :01 run, :30 for a :31 run): the run time
    floored to the previous :00/:30 boundary. The most significant
    timeframe whose bar closed at that instant wins, across the grids of
    the venues that have setups evaluated in this run (hierarchy 1w >
    1d > 4h > 1h > 30m). A grid is only consulted when its venue has at
    least one setup in the run's checker cache (Nov 27): a paused
    venue's grid never wins. At the 23:01 run the only setup was the
    crypto LTC long, so only the crypto grid counted and the Bar line
    read 1h (10-11 PM PT), not the CME 4h bar (7-11 PM PT) that closed
    at 02:00 ET. A stale report_bar from a longer-timeframe setup can no
    longer win: at the 22:01 run the LTC 4h setup's last closed bar was
    4-8 PM, but the candle that just closed at 10 PM was the 1h bar, so
    the Bar line reads 1h. If no bar closed at the run's close instant
    on any consulted grid (should not happen for a :01/:31 run, since a
    30m bar always closes), fall back to picking among the checkers'
    report_bars as before, rather than emitting a wrong Bar line.
    Returns the line, or None when no setup reports a bar and no grid
    bar resolved. The crypto spot-to-perp basis no longer rides on the
    Bar line; it goes to the run log (the spot rule is settled)."""
    now_pt = ctx.now.astimezone(PT)
    # The run's close instant: the minute just before the run.
    close_instant = None
    try:
        now_utc = ctx.now.astimezone(dt.timezone.utc)
        close_instant = now_utc.replace(second=0, microsecond=0)
        if close_instant.minute < 30:
            close_instant = close_instant.replace(minute=0)
        else:
            close_instant = close_instant.replace(minute=30)
    except Exception:
        close_instant = None
    if close_instant is not None:
        # Only the grids for venues with setups evaluated in this run
        # count (Nov 27). The checker cache is keyed by setup file
        # path, so the venue comes from the path.
        venues = set()
        for path in ctx.checker_cache:
            venue = _venue_for_path(path)
            if venue is not None:
                venues.add(venue)
        resolvers = []
        if "bitunix" in venues:
            resolvers.append(_resolve_bar_btc)
        if "ibkr" in venues:
            resolvers.append(_resolve_bar_mes)
        best = None
        best_rank = 0
        for resolve in resolvers:
            try:
                tf, open_utc, close_utc = resolve(close_instant)
            except Exception:
                continue
            rank = _BAR_RANK.get(tf, 0)
            if rank > best_rank:
                best = (tf, open_utc, close_utc)
                best_rank = rank
        if best is not None:
            tf, open_utc, close_utc = best
            window = format_bar_window(open_utc, close_utc, tf)
            return "Crypto Bar: %s, %s PT" % (tf, window)
    # Fallback (should not happen for a :01/:31 run): pick among the
    # checkers' report_bars, latest window end first, then most
    # significant timeframe.
    best = None
    best_end = dt.datetime.min.replace(tzinfo=PT)
    best_rank = 0
    for path in sorted(ctx.checker_cache):
        rb = (ctx.checker_cache[path] or {}).get("report_bar") or {}
        tf = rb.get("timeframe")
        window = rb.get("window")
        if not tf or not window:
            continue
        end = parse_window_end(window, now_pt)
        if end is None:
            end = dt.datetime.min.replace(tzinfo=PT)
        rank = _BAR_RANK.get(tf, 0)
        if end > best_end or (end == best_end and rank > best_rank):
            best = (tf, window)
            best_end = end
            best_rank = rank
    if best is None:
        return None
    return "Crypto Bar: %s, %s PT" % best


def render_block(entry, kind):
    """One friendly detail block (§4 Details). kind: 'exit', 'live', 'wait', 'skip'."""
    venue = entry["venue"]
    ticker = entry["ticker"]
    direction = entry["direction"].lower()
    lines = []
    if kind == "exit":
        lines.append("**%s %s closed (%s) — %s**"
                     % (ticker, direction, entry["wl"], venue))
        lines.append("Entry: %s" % fmt_num(entry.get("entry")))
        lines.append("Close: %s" % fmt_num(entry.get("close")))
        if entry.get("realized") is not None:
            lines.append("Realized: %+.2f %s"
                         % (entry["realized"], entry.get("realized_unit", "")))
    elif kind == "live":
        # Header carries the position's actual leverage (Nov 26
        # 20:31, leverage only): "**{ticker} {direction} — {venue},
        # {lev}x**", e.g. "**XRPUSDT long — Bitunix, 50x**". The value
        # comes from the live position payload (get_pending_positions),
        # never the setup's declared leverage and never the global
        # default. The margin mode is read from the position payload
        # where needed but is NOT shown in the header. When the leverage
        # is not known, the suffix is omitted and the plain header
        # renders, never a guessed value.
        _lev = entry.get("leverage")
        if _lev is not None:
            lines.append("**%s %s — %s, %sx**"
                         % (ticker, direction, venue, fmt_num(_lev)))
        else:
            lines.append("**%s %s — %s**" % (ticker, direction, venue))
        lines.append("Entry: %s" % fmt_num(entry.get("entry")))
        now = entry.get("now_price")
        if now is not None:
            lines.append("Current: %s" % fmt_num(now))
        if entry.get("tp") is not None and now is not None:
            lines.append("TP: %s (%+.1f)"
                         % (fmt_num(entry["tp"]), signed_distance(now, entry["tp"])))
        elif entry.get("tp") is not None:
            lines.append("TP: %s" % fmt_num(entry["tp"]))
        if entry.get("sl") is not None and now is not None:
            lines.append("SL: %s (%+.1f)"
                         % (fmt_num(entry["sl"]), signed_distance(now, entry["sl"])))
        elif entry.get("sl") is not None:
            lines.append("SL: %s" % fmt_num(entry["sl"]))
        # Exit line (Nov 26): the close-based exit condition, the
        # same wording the waiting blocks use (exit_text). Omitted when
        # the setup has no exit. Plain condition, never with a
        # signed-distance parenthetical.
        if entry.get("exit") is not None:
            lines.append("Exit: %s" % entry["exit"])
        if entry.get("unrealized") is not None:
            lines.append("Unrealized: %+.2f (%s)"
                         % (entry["unrealized"], entry.get("unrealized_unit", "")))
        if entry.get("unverified"):
            lines.append("Unverified this run")
    elif kind == "skip":
        # SKIP block (§4 SKIP): Trigger/Target/Current/Reason only. No
        # TP signed-distance, no Exit, no Status line (it is not a
        # waiting block). Target omitted when there is none; Current
        # omitted when no live price was read.
        lines.append("**%s %s — %s**" % (ticker, direction, venue))
        lines.append("Trigger: %s" % entry.get("trigger"))
        if entry.get("target") is not None:
            lines.append("Target: %s" % fmt_num(entry["target"]))
        if entry.get("current") is not None:
            lines.append("Current: %s" % fmt_num(entry["current"]))
        lines.append("Reason: %s" % entry.get("reason"))
    elif kind == "error":
        # ERROR block (§4 ERROR): Trigger/Target/Current/Reason, like a
        # skip block, but the header carries (error) so it reads as a
        # failure needing attention, not a skipped trigger.
        lines.append("**%s %s — %s (error)**" % (ticker, direction, venue))
        lines.append("Trigger: %s" % entry.get("trigger"))
        if entry.get("target") is not None:
            lines.append("Target: %s" % fmt_num(entry["target"]))
        if entry.get("current") is not None:
            lines.append("Current: %s" % fmt_num(entry["current"]))
        lines.append("Reason: %s" % entry.get("reason"))
    else:  # wait
        lines.append("**%s %s — %s (waiting)**" % (ticker, direction, venue))
        if entry.get("wait_kind") in ("price", "line"):
            lines.append("Trigger: %s" % entry.get("trigger"))
        else:
            lines.append("Limit: %s" % fmt_num(entry.get("limit")))
        # Current price, right under the trigger/limit (Nov 26):
        # the same Current line live blocks carry, so a waiting trade
        # shows where the price is now relative to its trigger. Omitted
        # when the checker did not return a live price. Plain level,
        # never with a signed-distance parenthetical (live-only rule).
        now = entry.get("now_price")
        if now is not None:
            lines.append("Current: %s" % fmt_num(now))
        # TP is the plain level only (Nov 26): the signed-distance
        # parenthetical appears only in live (in-trade) blocks. There is
        # no SL line in a waiting block; if one is ever added it follows
        # the same rule (plain level, no distance).
        if entry.get("tp") is not None:
            lines.append("TP: %s" % fmt_num(entry["tp"]))
        if entry.get("exit") is not None:
            lines.append("Exit: %s" % entry["exit"])
    return "\n".join(lines)


def render_report(ctx):
    """Render the Format 1 report (§4). Returns the report string, or None
    for silence (nothing closed, nothing live, nothing waiting, nothing
    skipped, nothing in error, both venues ok). The Bar line alone never
    makes a report: a bar closing with no trigger is deliberately silent.
    Structure: health line / compact state lines (EXIT/LIVE/WAIT/SKIP/
    ERROR) / Bar (one line for the whole run) / position blocks. No Events
    section: expiry and terminal failures render in SKIP, retryable
    failures and attention items render in ERROR. Sections are joined with
    a blank line; an empty section is omitted entirely (no blank line left
    behind)."""
    ibkr = ctx.venues.get("ibkr")
    bitunix = ctx.venues.get("bitunix")
    both_ok = (ibkr is None or ibkr.status == "ok") and (
        bitunix is None or bitunix.status == "ok")
    sections = []
    if not both_ok:
        sections.append("IBKR %s · Bitunix %s" % (
            ibkr.label() if ibkr else "ok",
            bitunix.label() if bitunix else "ok"))
    state_lines = []
    if ctx.exits:
        state_lines.append("**EXIT:** " + ", ".join(
            "%s %s (%s)" % (e["ticker"], e["direction"].lower(), e["wl"])
            for e in ctx.exits))
    if ctx.live:
        state_lines.append("**LIVE:** " + ", ".join(
            "%s %s%s" % (p["ticker"], p["direction"].lower(),
                         " (unverified)" if p.get("unverified") else "")
            for p in ctx.live))
    if ctx.waiting:
        # A line setup has no single price, so its WAIT item carries
        # the trigger text instead of @price (Nov 28): 'BTC short
        # — 4h close below the line'. Price and limit entries keep
        # @price as before.
        def _wait_item(w):
            if w.get("wait_kind") == "line":
                return "%s %s — %s" % (w["ticker"],
                                       w["direction"].lower(), w["trigger"])
            return "%s %s @%s" % (w["ticker"], w["direction"].lower(),
                                  w["limit"])
        state_lines.append("**WAIT:** " + ", ".join(_wait_item(w)
                                                    for w in ctx.waiting))
    if ctx.skipped:
        state_lines.append("**SKIP:** " + ", ".join(
            "%s %s" % (s["ticker"], s["direction"].lower())
            for s in ctx.skipped))
    if ctx.error_items:
        state_lines.append("**ERROR:** " + ", ".join(
            "%s %s" % (e["ticker"], e["direction"].lower())
            for e in ctx.error_items))
    if state_lines:
        sections.append("\n".join(state_lines))
    if not sections:
        return None
    bar = run_bar_line(ctx)
    if bar:
        sections.append(bar)
    blocks = []
    for e in ctx.exits:
        blocks.append(render_block(e, "exit"))
    for p in ctx.live:
        blocks.append(render_block(p, "live"))
    for w in ctx.waiting:
        blocks.append(render_block(w, "wait"))
    for s in ctx.skipped:
        blocks.append(render_block(s, "skip"))
    for e in ctx.error_items:
        blocks.append(render_block(e, "error"))
    if blocks:
        sections.append("\n\n".join(blocks))
    return "\n\n".join(sections)


def heartbeat_line(ctx):
    """The daily heartbeat (§4): at the 20:01 PT run, one line to the Trader
    chat even if the run would otherwise be silent. Returns the line, or
    None if this is not the 20:01 run. When IBKR is paused (Feature 2), the
    counts reflect Bitunix only and the line notes IBKR is paused."""
    now_pt = ctx.now.astimezone(PT)
    if now_pt.hour != HEARTBEAT_HOUR_PT or now_pt.minute != HEARTBEAT_MINUTE_PT:
        return None
    n = ctx.watching_count
    m = ctx.in_trade_total
    paused = ", IBKR paused" if getattr(ctx, "ibkr_paused", False) else ""
    if n == 0 and m == 0:
        return ("Heartbeat: alive, 0 watching, 0 in trade, nothing to report"
                + paused)
    return "Heartbeat: alive, %d watching, %d in trade%s" % (n, m, paused)


# --- Main run ---------------------------------------------------------------

def discover_setups(setup_dir):
    """Discover setup files: {venue: [paths]} alphabetical by id, top level
    only, never completed/. setup_dir is either the goal's setups parent
    (with bitunix/ and ibkr/ subdirs) or a single venue's setups dir."""
    out = {"ibkr": [], "bitunix": []}
    if setup_dir:
        # A test dir may hold bitunix/ and ibkr/ subdirs, or be one venue.
        for venue in ("ibkr", "bitunix"):
            d = os.path.join(setup_dir, venue, "setups")
            if os.path.isdir(d):
                out[venue] = sorted(
                    os.path.join(d, f) for f in os.listdir(d)
                    if f.endswith(".json"))
                continue
            d2 = os.path.join(setup_dir, venue)
            if os.path.isdir(d2):
                out[venue] = sorted(
                    os.path.join(d2, f) for f in os.listdir(d2)
                    if f.endswith(".json"))
    else:
        for venue, base in (("ibkr", IBKR_SETUPS), ("bitunix", BITUNIX_SETUPS)):
            if os.path.isdir(base):
                out[venue] = sorted(
                    os.path.join(base, f) for f in os.listdir(base)
                    if f.endswith(".json"))
    return out


def run(now, dry_run=False, setup_dir=None, out_dir=None, force_down=None,
        force_expired=None, ignore_ibkr_file=None,
        bitunix_defaults_file=None):
    """One monitor run. Returns the handoff dict. Writes the run log and
    last-run.json to out_dir (default hidden_files). ignore_ibkr_file is the
    path of the IBKR skip flag (testing only); the default is the real flag
    file (hidden_files/ignore-ibkr). bitunix_defaults_file is the path of
    the Bitunix leverage defaults (testing only); the default is the real
    file (hidden_files/bitunix-defaults.json)."""
    hidden = out_dir or DEFAULT_HIDDEN
    os.makedirs(hidden, exist_ok=True)
    ctx = RunContext(now, dry_run)
    ctx.setup_paths = {}
    # IBKR skip flag (Feature 2): read once at startup. The monitor only
    # reads it; the Trader agent creates/deletes it on the user's word.
    flag_path = ignore_ibkr_file or IGNORE_IBKR_FLAG
    ctx.ibkr_paused = os.path.exists(flag_path)
    if ctx.ibkr_paused:
        ctx.log("IBKR paused (flag file %s exists)" % flag_path)
    # Bitunix leverage defaults (Nov 26): read once at startup, the
    # same way as the ignore flag. The monitor only reads it; the Trader
    # agent edits it on the user's word. Missing or unparseable -> {} (no
    # default; only set what the setup declares, as before).
    defaults_path = bitunix_defaults_file or BITUNIX_DEFAULTS_FILE
    ctx.bitunix_defaults = read_bitunix_defaults(defaults_path)
    if ctx.bitunix_defaults:
        ctx.log("Bitunix defaults: %s" % ctx.bitunix_defaults)
    run_start = dt.datetime.now(dt.timezone.utc)
    log_name = "run-%s.log" % now.astimezone(PT).strftime("%Y-%m-%d-%H%M")
    log_path = os.path.join(hidden, log_name)

    setup_files = discover_setups(setup_dir)
    for venue, files in setup_files.items():
        for path in files:
            try:
                sid = load_setup(path).get("id") or os.path.basename(path)[:-5]
            except (OSError, ValueError):
                sid = os.path.basename(path)[:-5]
            ctx.setup_paths[sid] = path

    # 1. Connectivity first.
    try:
        ctx.venues = check_connectivity(
            now, setup_files, force_down=force_down,
            force_expired=force_expired,
            checker_cache=ctx.checker_cache, ibkr_paused=ctx.ibkr_paused)
    except Exception as e:  # systemic: both venues unreachable in a way the
        # connectivity check did not already handle
        raise SystemicError("connectivity check failed: %s" % e)
    for venue in ("ibkr", "bitunix"):
        vs = ctx.venues.get(venue)
        if vs is None:
            continue
        ctx.log("VenueStatus: %s %s%s" % (
            vs.name, STATUS_LABEL[vs.status],
            (" since %s" % vs.since.isoformat()) if vs.since else ""))
        ctx.log("Connectivity: %s %s (%s)" % (vs.name, vs.status, vs.detail))

    # 2. Setup loop, alphabetical by id across both venues.
    all_paths = []
    for venue in ("ibkr", "bitunix"):
        for path in setup_files.get(venue) or []:
            all_paths.append((venue, path))
    all_paths.sort(key=lambda vp: os.path.basename(vp[1]))
    # Cap baseline: count positions already open at run start, per venue.
    # Entries this run increment the count, closes decrement it, so a slot
    # freed by a close earlier in the loop is usable by a later entry.
    # Heartbeat baseline: count watching / in_trade setups at run start
    # (from the files' statuses, not from what this run evaluates — a setup
    # skipped because its venue is down/blind is still watching).
    for venue, path in all_paths:
        # A paused venue's setups are not counted: the heartbeat counts
        # Bitunix only while IBKR is paused (Feature 2), and a paused
        # venue's positions are the user's responsibility, not the monitor's.
        if venue == "ibkr" and ctx.ibkr_paused:
            continue
        try:
            st = load_setup(path).get("status")
        except (OSError, ValueError):
            continue
        if st == "in_trade":
            ctx.in_trade_count[venue] += 1
            ctx.in_trade_total += 1
        elif st in ("watching", "trigger_retry"):
            ctx.watching_count += 1
    # A venue that is down or blind shows only in the health line
    # (status + "since" time); the detail stays in the run log. A paused
    # venue shows "paused" in the health line (intentional, not a failure).
    for venue, path in all_paths:
        # Skip a venue that is down or blind: never treat "cannot fetch" as
        # a close, a trigger, or a no-trigger (§4 run order). A paused
        # venue is skipped silently (its positions are the user's, not the
        # report's). An offline/expired/blind venue's IN-TRADE setups are still
        # listed as LIVE (unverified) — the position exists, it just
        # cannot be verified this run (Bug 3, Nov 26). Watching setups
        # on a down/blind venue stay omitted (they are not positions).
        vs = ctx.venues.get(venue)
        if vs is not None and vs.status != "ok":
            if vs.status in ("offline", "expired", "blind"):
                try:
                    _st = load_setup(path)
                except (OSError, ValueError):
                    _st = {}
                if _st.get("status") == "in_trade":
                    ctx.live.append({
                        "ticker": ticker_for(_st),
                        "direction": (_st.get("direction") or "long").upper(),
                        "venue": "IBKR" if venue == "ibkr" else "Bitunix",
                        "setup_id": _st.get("id") or os.path.basename(path)[:-5],
                        "entry": _st.get("entry_price"),
                        "tp": _st.get("target"),
                        "sl": (_st.get("stop")
                               if _st.get("stop") not in (None, "none") else None),
                        "unrealized": None, "unrealized_unit":
                            "paper" if venue == "ibkr" else "USDT",
                        "exit": exit_text(_st),
                        "now_price": None, "report_bar": None,
                        "unverified": True,
                        # The position's actual leverage/margin mode (the user
                        # Nov 26), recorded at entry time; absent for
                        # positions entered before this build, so the
                        # header renders plain, never a guessed value.
                        "leverage": _st.get("position_leverage"),
                        "margin_mode": _st.get("position_margin_mode"),
                        "category": _st.get("category"),
                    })
            ctx.log("%s: skipped (venue %s %s)"
                    % (os.path.basename(path), venue, vs.status))
            continue
        try:
            setup = load_setup(path)
        except (OSError, ValueError) as e:
            ctx.error(os.path.basename(path)[:-5], "setup file unreadable",
                      str(e)[:300])
            continue
        sid = setup.get("id") or os.path.basename(path)[:-5]
        setup["id"] = sid
        old_status = setup.get("status")
        try:
            new_status = process_setup(ctx, setup, path)
        except SetupError as e:
            ctx.error(sid, "setup stopped", str(e)[:300])
            continue
        except (RuntimeError, OSError, ValueError, KeyError) as e:
            # Any unexpected API response or unrecognized state: stop the
            # setup, change nothing, flag it. Never guess.
            ctx.error(sid, "setup stopped (unexpected error)",
                      "%s: %s" % (type(e).__name__, str(e)[:300]))
            continue
        # Record the outcome and persist the setup file (unless dry-run).
        if new_status != old_status:
            setup["status"] = new_status
            ctx.changed(sid, old_status, new_status)
            ctx.log("%s: %s -> %s" % (sid, old_status, new_status))
            if dry_run:
                ctx.would(sid, "set status %s -> %s" % (old_status, new_status))
            # Heartbeat counts follow the post-run statuses: move the setup
            # between the watching / in_trade buckets.
            if old_status in ("watching", "trigger_retry"):
                ctx.watching_count -= 1
            elif old_status == "in_trade":
                ctx.in_trade_total -= 1
            if new_status in ("watching", "trigger_retry"):
                ctx.watching_count += 1
            elif new_status == "in_trade":
                ctx.in_trade_total += 1
        # Waiting limit entries go in the WAIT state line.
        if new_status == "watching" and entry_type(setup) == "limit" \
                and setup.get("order_id"):
            ctx.waiting.append({
                "ticker": ticker_for(setup),
                "direction": (setup.get("direction") or "long").upper(),
                "venue": "IBKR" if venue == "ibkr" else "Bitunix",
                "setup_id": sid, "limit": setup.get("limit_price"),
                "tp": setup.get("target"),
                "exit": exit_text(setup),
                "now_price": (ctx.checker_cache.get(path) or {}).get("now_price"),
                "category": setup.get("category"),
            })
        # Waiting price entries go in the WAIT state line too (Feature 1):
        # a price-entry setup waiting for a trigger close, with the
        # trigger_price as the @PRICE. The detail block shows the trigger
        # condition instead of a limit price.
        if new_status == "watching" and entry_type(setup) == "price":
            ctx.waiting.append({
                "ticker": ticker_for(setup),
                "direction": (setup.get("direction") or "long").upper(),
                "venue": "IBKR" if venue == "ibkr" else "Bitunix",
                "setup_id": sid, "limit": setup.get("trigger_price"),
                "wait_kind": "price",
                "trigger": trigger_text(setup),
                "tp": setup.get("target"),
                "exit": exit_text(setup),
                "now_price": (ctx.checker_cache.get(path) or {}).get("now_price"),
                "category": setup.get("category"),
            })
        # Waiting line entries go in the WAIT state line too (the user
        # Nov 28): a line-trigger setup waiting for a trigger close,
        # with the line condition as the trigger. The detail block
        # shows the trigger condition instead of a limit price; there
        # is no @price (no single price for a line). A setup that
        # already has an ERROR item this run (pairing refusal or
        # market-close trigger) is skipped here, so the ERROR item is
        # its only report presence (the ERROR-never-also-in-WAIT
        # invariant).
        if new_status == "watching" and entry_type(setup) == "line" \
                and not any(e.get("setup_id") == sid
                            for e in ctx.error_items):
            ctx.waiting.append({
                "ticker": ticker_for(setup),
                "direction": (setup.get("direction") or "long").upper(),
                "venue": "IBKR" if venue == "ibkr" else "Bitunix",
                "setup_id": sid, "wait_kind": "line",
                "trigger": setup.get("trigger") or skip_trigger_text(setup),
                "tp": setup.get("target"),
                "exit": exit_text(setup),
                "now_price": (ctx.checker_cache.get(path) or {}).get("now_price"),
                "category": setup.get("category"),
            })
        # A setup that entered this run renders as a LIVE block on the
        # entry run (not just from the next run). The position just filled,
        # so unrealized is 0.0; the next run reads the real unrealized.
        # The header carries the position's actual leverage/margin mode
        # (Nov 26), recorded by record_entry_fill; when not known
        # (dry-run, or the fill could not be read) the plain header renders.
        if new_status == "in_trade" and old_status != "in_trade":
            ctx.live.append({
                "ticker": ticker_for(setup),
                "direction": (setup.get("direction") or "long").upper(),
                "venue": "IBKR" if venue == "ibkr" else "Bitunix",
                "setup_id": sid,
                "entry": setup.get("entry_price"),
                "tp": setup.get("target"),
                "sl": (setup.get("stop")
                       if setup.get("stop") not in (None, "none") else None),
                "exit": exit_text(setup),
                "unrealized": 0.0,
                "unrealized_unit": "paper" if venue == "ibkr" else "USDT",
                "now_price": (ctx.checker_cache.get(path) or {}).get("now_price"),
                "unverified": False,
                "leverage": setup.get("position_leverage"),
                "margin_mode": setup.get("position_margin_mode"),
                "category": setup.get("category"),
            })
        # Terminal: move the file to completed/ (after reporting).
        if new_status in TERMINAL_STATUSES and new_status != old_status:
            if dry_run:
                ctx.would(sid, "move setup to completed/ as %s" % new_status)
                move_setup_images(path, setup, dry_run, ctx, sid)
            else:
                # Save the new (terminal) status first: move_to_completed
                # only renames the file, so without this the completed file
                # keeps its old status (found Nov 25: the BTC long closed
                # as closed_other but its completed file still said
                # in_trade).
                save_setup(path, setup, dry_run)
                dest = move_to_completed(path, dry_run)
                ctx.log("%s: moved to %s" % (sid, dest))
                move_setup_images(path, setup, dry_run, ctx, sid)
        elif new_status != old_status or setup.get("watermarks") is not None:
            # Persist watermark/status changes (not in dry-run).
            if not dry_run:
                save_setup(path, setup, dry_run)

    # 3. Report, heartbeat, handoff. The crypto spot-to-perp basis rides
    # in the run log now, not on a Bar line (the spot rule is settled).
    for path in sorted(ctx.checker_cache):
        basis = (ctx.checker_cache[path] or {}).get("basis")
        if basis is not None:
            ctx.log("spot→perp basis %s: %+.2f"
                    % (os.path.basename(path)[:-5], float(basis)))
    report = render_report(ctx)
    hb = heartbeat_line(ctx)
    handoff = {
        "run_time": now.astimezone(PT).isoformat(),
        "report": report,
        "main_notes": ctx.main_notes,
        "heartbeat": hb,
        "errors": ctx.errors,
        "log_path": log_path,
        "setups_changed": ctx.setups_changed,
        "dry_run_actions": ctx.dry_run_actions,
        "venue_status": {
            v: {"status": vs.status,
                "since": vs.since.isoformat() if vs.since else None}
            for v, vs in ctx.venues.items()},
    }
    # 4. Run log (same fields as the current logs: run time, connectivity,
    # setups scanned, per-setup outcome, outcome summary).
    ctx.log("Run: %s" % now.astimezone(PT).strftime("%Y-%m-%d %H:%M %Z"))
    ctx.log("Setups scanned: %s" % ", ".join(
        "%s (%s)" % (os.path.basename(p), v) for v, p in all_paths) or "none")
    ctx.log("Outcome: %d closed, %d in trade, %d waiting, %d errors"
            % (len(ctx.exits), len(ctx.live), len(ctx.waiting), len(ctx.errors)))
    if report is None:
        ctx.log("Report: silent")
    with open(log_path, "w", encoding="utf-8") as f:
        f.write("\n".join(ctx.log_lines) + "\n")
    with open(os.path.join(hidden, "last-run.json"), "w", encoding="utf-8") as f:
        json.dump(handoff, f, indent=2)
        f.write("\n")
    wall = (dt.datetime.now(dt.timezone.utc) - run_start).total_seconds()
    ctx.log("Wall clock: %.1fs" % wall)
    with open(log_path, "a", encoding="utf-8") as f:
        f.write("Wall clock: %.1fs\n" % wall)
    handoff["wall_clock_secs"] = round(wall, 1)
    return handoff


def trigger_text(setup):
    """The Trigger line for a waiting price-entry block (§4 Details):
    '{timeframe} close {above/below} {trigger_price}' (mirrors exit_text)."""
    direction = (setup.get("direction") or "long").lower()
    word = "above" if direction == "long" else "below"
    return "%s close %s %s" % (setup.get("timeframe", "?"), word,
                               fmt_num(setup.get("trigger_price")))


def exit_text(setup):
    """The Exit line for a waiting block (§4 Details)."""
    ex = setup.get("exit") or {}
    if ex.get("price") is not None:
        direction = (setup.get("direction") or "long").lower()
        word = "below" if direction == "long" else "above"
        return "%s close %s %s" % (ex.get("timeframe", "?"), word, ex["price"])
    if ex.get("line") is not None:
        direction = (setup.get("direction") or "long").lower()
        word = "below" if direction == "long" else "above"
        return "%s close %s the line" % (ex.get("timeframe", "?"), word)
    return None


def skip_trigger_text(setup):
    """The Trigger line for a SKIP block (§4 SKIP): the setup's trigger
    wording. Price entries reuse trigger_text; line entries read
    '{timeframe} close {above/below} the line'; a market entry (no
    trigger condition) reads 'Market entry'."""
    etype = entry_type(setup)
    if etype == "price":
        return trigger_text(setup)
    if etype == "line":
        direction = (setup.get("direction") or "long").lower()
        word = "above" if direction == "long" else "below"
        return "%s close %s the line" % (setup.get("timeframe", "?"), word)
    return "Market entry"


def thesis_exit_too_tight(direction, exit_price, invalidation_level):
    """The thesis-exit guard (Dec 3, §9): a thesis exit is too tight
    when it fires before price reaches the structural invalidation
    level the user named for the trade. A long exit fires on a close below
    the level, so an exit above the invalidation is tighter; a short
    exit fires on a close above the level, so an exit below the
    invalidation is tighter. An exit at or beyond the invalidation
    level is not too tight. The guard compares against levels the user
    names (an FVG top, a large-bodied-bar open, a wick-rejection
    cluster); it never invents a level from a formula. Returns True
    when the exit is tighter than the invalidation."""
    direction = (direction or "long").lower()
    if direction == "long":
        return float(exit_price) > float(invalidation_level)
    return float(exit_price) < float(invalidation_level)


def collect_error(ctx, setup, reason, current=None):
    """Record an ERROR item for the report (§4 ERROR). A setup that failed
    this run in a way that needs attention but is not a skip: a retryable
    entry failure, a pairing refusal, or a market-close trigger needing
    manual entry. This is a report-time category only: the setup status
    is unchanged (a retryable failure stays trigger_retry; a pairing
    refusal or market-close stay watching). The fuller text stays in the
    run log; the report carries the short Reason label. An ERROR item is
    never also in WAIT: a retryable failure is trigger_retry (not
    watching), a retryable limit placement has no order yet (the limit
    WAIT branch requires one), and a pairing refusal or market-close
    trigger skips the line WAIT append (the append checks ctx.error_items
    first)."""
    venue = setup["venue"]
    ctx.error_items.append({
        "ticker": ticker_for(setup),
        "direction": (setup.get("direction") or "long").upper(),
        "venue": "IBKR" if venue == "ibkr" else "Bitunix",
        "setup_id": setup["id"],
        "trigger": skip_trigger_text(setup),
        "target": setup.get("target"),
        "current": current,
        "reason": reason,
    })


def collect_skip(ctx, setup, reason, current=None):
    """Record a SKIP item for the report (§4 SKIP). A setup that met its
    trigger this run but was not entered because a guard failed, or that
    reached a terminal non-entry outcome (expiry, a limit order cancelled
    on the exchange). This is a report-time category only: the guard logic
    and the setup status are unchanged (a past-target setup is still
    terminal closed_past_target; a cap-skipped setup still stays watching;
    an expired setup is still terminal expired). The fuller text stays in
    the run log; the report carries the short Reason label."""
    venue = setup["venue"]
    ctx.skipped.append({
        "ticker": ticker_for(setup),
        "direction": (setup.get("direction") or "long").upper(),
        "venue": "IBKR" if venue == "ibkr" else "Bitunix",
        "setup_id": setup["id"],
        "trigger": skip_trigger_text(setup),
        "target": setup.get("target"),
        "current": current,
        "reason": reason,
    })


def main():
    ap = argparse.ArgumentParser(description="Scripted trading monitor (§4).")
    ap.add_argument("--dry-run", action="store_true",
                    help="log actions instead of placing/cancelling orders "
                         "and modifying setup files")
    ap.add_argument("--setup-dir", default=None,
                    help="scan setups from DIR instead of the live dirs")
    ap.add_argument("--out-dir", default=None,
                    help="write last-run.json and the run log to DIR")
    ap.add_argument("--force-venue-down", choices=["ibkr", "bitunix"],
                    default=None, help="simulate a venue unreachable (testing)")
    ap.add_argument("--force-venue-expired", choices=["ibkr", "bitunix"],
                    default=None,
                    help="simulate a venue answering 401, session expired "
                         "(testing)")
    ap.add_argument("--now", default=None,
                    help="run as if the time were this ISO timestamp (testing)")
    ap.add_argument("--mock-checker", default=None,
                    help="JSON file mapping setup id -> canned checker output "
                         "(testing only; see the module docstring)")
    ap.add_argument("--mock-venue", default=None,
                    help="JSON file mapping 'METHOD path' -> canned venue "
                         "response (testing only; see the module docstring)")
    ap.add_argument("--ignore-ibkr-file", default=None,
                    help="path of the IBKR skip flag file to read instead of "
                         "the real flag file (testing only)")
    ap.add_argument("--bitunix-defaults-file", default=None,
                    help="path of the Bitunix leverage defaults file to read "
                         "instead of the real defaults file (testing only)")
    args = ap.parse_args()
    now = parse_iso(args.now) if args.now else dt.datetime.now(dt.timezone.utc)
    global _CHECKER_MOCK, _VENUE_MOCK
    if args.mock_checker:
        _CHECKER_MOCK = load_mock(args.mock_checker)
    if args.mock_venue:
        _VENUE_MOCK = load_mock(args.mock_venue)
    try:
        handoff = run(now, dry_run=args.dry_run, setup_dir=args.setup_dir,
                      out_dir=args.out_dir, force_down=args.force_venue_down,
                      force_expired=args.force_venue_expired,
                      ignore_ibkr_file=args.ignore_ibkr_file,
                      bitunix_defaults_file=args.bitunix_defaults_file)
    except SystemicError as e:
        print("SYSTEMIC ERROR: %s" % e, file=sys.stderr)
        return 2
    print(json.dumps(handoff, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
