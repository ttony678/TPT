"""Checker runner (Dec 10, 2026, monitor split; pulled forward with
Health, which probes the bar feed through it).

Invoking a venue checker (custom.<venue>/bin/check_setup.py) as a
subprocess and parsing its JSON, the per-run cache (the connectivity
probe's output is reused by the setup loop), and the checker mock
(testing only: canned output per setup id, carried on the run context).
The checker is the source of truth for trigger/exit evaluation; nothing
here re-implements its math. Split out of bin/monitor.py.

Importers alias it (`import checker as checker_runner`): `checker` is
the local name for a checker script path.
"""

import datetime as dt
import json
import os
import subprocess

import instrument
from setup import SetupError, load_setup, parse_iso

# Checker paths come from the instrument (derived from lib/'s location,
# the same live-layout paths as before); kept as names for callers.
IBKR_CHECKER = instrument.CMEInstrument.checker_path()
BITUNIX_CHECKER = instrument.CryptoInstrument.checker_path()

TIMEFRAME_SECONDS = {
    "30m": 1800, "1h": 3600, "4h": 14400, "1d": 86400, "1w": 604800,
}


def run_checker(venue, setup_path, anchor_check=False, checker_mock=None):
    """Run the venue's checker as a subprocess and parse its JSON output.
    Returns the parsed dict. Raises SetupError on a non-zero exit, empty
    output, or unparseable output. The checker is the source of truth for
    trigger/exit evaluation; this script does not re-implement its math.
    When the run carries a checker mock (testing only; callers pass
    ctx.checker_mock), returns the canned output for this setup id
    instead."""
    if checker_mock is not None:
        # load_setup validates: a file that is not a JSON object
        # raises SetupError (Item 1), never an AttributeError.
        sid = load_setup(setup_path).get("id") or os.path.basename(
            setup_path)[:-5]
        # An anchor-check run looks up "<id>:anchor-check" first, then the
        # plain id (a mock may not distinguish the two runs).
        key = sid + ":anchor-check" if anchor_check else sid
        if key in checker_mock:
            out = checker_mock[key]
            if isinstance(out, dict) and out.get("status") == "error":
                raise SetupError("checker failed: %s"
                                 % out.get("reason", "?"))
            return out
        if not anchor_check and sid in checker_mock:
            out = checker_mock[sid]
            if isinstance(out, dict) and out.get("status") == "error":
                raise SetupError("checker failed: %s"
                                 % out.get("reason", "?"))
            return out
        # No canned output for this setup: fall through to the real checker.
    checker = instrument.checker_for(venue)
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


def run_checker_cached(ctx, venue, setup_id):
    """Run the checker for a setup, reusing the connectivity probe result
    when this run already computed it."""
    path = ctx.setup_paths[setup_id]
    if path in ctx.checker_cache:
        return ctx.checker_cache[path]
    out = run_checker(venue, path,
                      checker_mock=getattr(ctx, "checker_mock", None))
    ctx.checker_cache[path] = out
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

