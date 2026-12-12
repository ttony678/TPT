#!/usr/bin/env python3
"""Venue transports for the scripted trading monitor (Dec 10, 2026).

The raw venue API wrappers, split out of bin/monitor.py:

- bitunix_signer: the Bitunix signing helper on hobby-vm
  (/opt/bitunix/bitunix.py over SSH). (§5 Signing)
- ibkr_gateway / ibkr_gateway_post_with_reply: the IBKR Client Portal
  Gateway on hobby-vm (localhost:5000 over SSH), the latter confirming
  reply challenges. (§6)

They live on a VenueClient, one per monitor run (RunContext.venue). The
client carries that run's venue mock (testing only, --mock-venue): a
JSON mapping "METHOD path" -> canned response, exact match first, then
longest-prefix match (for dynamic order ids). When the mock has an entry
for a call, the client returns it instead of calling the venue. There is
no module-level mock: the mock travels with the run.

Only transport-level code lives here. Execution (orders, positions,
cancels) is lib/broker.py, which receives these transports from the
RunContext; the monitor itself calls a transport only for the run-start
connection check.
"""
import json
import os
import shlex
import subprocess

import atomic

SSH_CONFIG = os.path.expanduser("~/.ssh/config")
SSH_BASE = ["ssh", "-F", SSH_CONFIG, "-o", "ConnectTimeout=15", "hobby-vm"]
IBKR_GATEWAY = "https://localhost:5000/v1/portal"

MOCK_MISS = object()


def mock_lookup(mock, method, path):
    """The canned response for method+path in a venue mock, or MOCK_MISS.
    Exact match first, then the longest key that prefixes the call."""
    key = method + " " + path
    if key in mock:
        return mock[key]
    best, best_len = MOCK_MISS, -1
    for k, v in mock.items():
        if key.startswith(k) and len(k) > best_len:
            best, best_len = v, len(k)
    return best


def load_mock(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


# --- SSH -------------------------------------------------------------------

def ensure_ssh_config():
    """The agent runs as root, so ssh reads /root/.ssh/config, which VM
    replacements wipe. Restore it from the persistent copy if missing (§6)."""
    if not os.path.exists("/root/.ssh/config"):
        try:
            atomic.atomic_copy_file(SSH_CONFIG, "/root/.ssh/config")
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


# --- Per-run venue client --------------------------------------------------

class VenueClient:
    """The venue transports for one run. `mock` is that run's venue mock
    (None in production); it may be set after construction (the
    RunContext's venue_mock property writes through to it), and every
    call reads it at call time."""

    def __init__(self, mock=None, remote=None):
        self.mock = mock
        # SSH runner (injectable for tests; the default is the real SSH).
        self.remote = remote or run_ssh_remote

    def _mocked(self, method, path):
        if self.mock is None:
            return MOCK_MISS
        return mock_lookup(self.mock, method, path)

    def ibkr_gateway(self, method, path, data=None, timeout=30):
        """Call the IBKR Client Portal Gateway on hobby-vm (localhost:5000).
        Returns parsed JSON. Raises RuntimeError on SSH failure, empty body
        (session expired, 401), non-JSON, or a gateway error body. (§6)
        When this run carries a venue mock (testing only), returns the
        mocked response for this method+path instead of calling the
        gateway."""
        resp = self._mocked(method, path)
        if resp is not MOCK_MISS:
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
        out = self.remote(cmd, timeout=timeout)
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

    def ibkr_gateway_post_with_reply(self, path, data, timeout=30):
        """POST to the gateway, confirming any reply challenge (§6 step 4).
        Returns the final parsed response. Raises RuntimeError if a
        challenge cannot be confirmed or the final response is not
        understood. A challenge arrives as a dict or as a list containing a
        challenge dict (bug 3, Nov 25: the stop-order warning came back as
        a list, and the old handler only looked at dicts, so the bracket
        placement failed). After confirming, the reply response carries the
        original request's result (for an orders POST, the list of order
        confirmations)."""
        d = self.ibkr_gateway("POST", path, data, timeout=timeout)
        # A reply challenge carries id/message/messageId; confirm it, then
        # expect possible chained replies.
        for _ in range(5):
            reply_id = _reply_challenge_id(d)
            if reply_id is None:
                break
            d = self.ibkr_gateway("POST", "/iserver/reply/%s" % reply_id,
                                  {"confirmed": True}, timeout=timeout)
        return d

    def bitunix_signer(self, method, path, params=None, data=None, timeout=30):
        """Call the Bitunix signing helper on hobby-vm. Returns parsed JSON.
        Raises RuntimeError on SSH failure, a non-zero signer exit, or a
        non-JSON / error response. (§5 Signing)
        When this run carries a venue mock (testing only), returns the
        mocked response for this method+path instead of calling the
        signer."""
        resp = self._mocked(method, path)
        if resp is not MOCK_MISS:
            return resp
        parts = ["sudo -u apps /opt/bitunix/bitunix.py", method,
                 shlex.quote(path)]
        if params:
            parts.append("--params")
            for k, v in params.items():
                parts.append("%s=%s" % (k, shlex.quote(str(v))))
        if data is not None:
            parts.append("--data %s" % shlex.quote(json.dumps(data)))
        out = self.remote(" ".join(parts), timeout=timeout)
        if not out:
            raise RuntimeError("bitunix signer returned empty output")
        try:
            d = json.loads(out)
        except json.JSONDecodeError:
            raise RuntimeError("bitunix signer returned non-JSON: %s"
                               % out[:200])
        if isinstance(d, dict) and d.get("code") not in (None, 0, "0"):
            raise RuntimeError("bitunix error: %s" % json.dumps(d)[:300])
        return d

    def transports(self, venue):
        """The Broker transport kwargs for a venue (lib/broker.py
        broker_for(..., **transport)): BitunixBroker takes `signer`,
        IBKRBroker takes `gateway` and `post_with_reply`."""
        if venue == "bitunix":
            return {"signer": self.bitunix_signer}
        if venue == "ibkr":
            return {"gateway": self.ibkr_gateway,
                    "post_with_reply": self.ibkr_gateway_post_with_reply}
        return {}
