"""Checker runner (Dec 10, 2026, monitor split; pulled forward with
Health, which probes the bar feed through it).

Invoking a setup's checker as a subprocess and parsing its JSON, the
per-run cache (the connectivity probe's output is reused by the setup
loop), and the checker mock (testing only: canned output per setup id,
carried on the run context). Which checker runs is decided by the
setup's Instrument (instrument_for), not by its venue string, so a
venue hosting a second instrument class dispatches by instrument. The
checker is the source of truth for trigger/exit evaluation; nothing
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

TIMEFRAME_SECONDS = {
    "30m": 1800, "1h": 3600, "4h": 14400, "1d": 86400, "1w": 604800,
}


def run_checker(setup_path, anchor_check=False, checker_mock=None):
    """Run the setup's checker as a subprocess and parse its JSON output.
    The checker script comes from the setup's Instrument
    (instrument_for), never from the venue string. Returns the parsed
    dict. Raises InstrumentError (fail closed, before any subprocess)
    for a setup no instrument resolves for (unknown venue, unsupported
    bar_source, non-CME IBKR symbol), and SetupError on a non-zero
    exit (except an anchor refusal, returned as is), empty output, or
    unparseable output. The checker is the source of truth for trigger/exit evaluation; this script does not
    re-implement its math. When the run carries a checker mock
    (testing only; callers pass ctx.checker_mock), returns the canned
    output for this setup id instead; the instrument still resolves
    first, so a mock cannot mask an unresolvable setup."""
    # Resolve the instrument from the raw file: full schema
    # validation is load_setup's job on the trading path (the
    # monitor loop and place.py validate before processing), and
    # the checker subprocess validates direction/symbol/target
    # itself. A file that is not a JSON object still raises
    # SetupError here (Item 1), never an AttributeError.
    setup = load_setup(setup_path, validate=False)
    checker = type(instrument.instrument_for(setup)).checker_path()
    if checker_mock is not None:
        sid = setup.get("id") or os.path.basename(setup_path)[:-5]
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
        # An anchor refusal exits 1 too, but it is an answer, not a
        # failure (ADR-0035).
        reason = out[:300] if out else ("exit %d, no output" % p.returncode)
        try:
            d = json.loads(out)
            if anchor_check and d.get("status") == "anchor_refused":
                return d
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


def run_checker_cached(ctx, setup_id):
    """Run the checker for a setup, reusing the connectivity probe result
    when this run already computed it. The cache is keyed by setup
    path, as before: same setup, same cached result within a run."""
    path = ctx.setup_paths[setup_id]
    if path in ctx.checker_cache:
        return ctx.checker_cache[path]
    out = run_checker(path,
                      checker_mock=getattr(ctx, "checker_mock", None))
    ctx.checker_cache[path] = out
    return out


def newest_closed_bar(checker_out):
    """The newest closed bar's open time from a checker output, as an aware
    UTC datetime, or None if the output carries none.

    Candle contract (ADR-0031): `newest_closed_bar` is the identity,
    full stop. It wins over every legacy field, and the EVALUATED bar
    (`evaluated_bar`, legacy `closed_bar_utc`) is never read as the
    newest: it is the creation bar when that candidate triggered
    first and can be hours older than the newest fetched bar.
    Reading the eval bar as the newest made the health probe blind a
    fresh feed (Dec 22, 2026 00:17 PT: probe newest closed read
    00:00 UTC, 257 min old, after retries, though synthesis had the
    04:00 bar). Legacy outputs without the contract fields fall back
    to the bar identity (`bar.open_utc`, else `bars[0]`, else
    `closed_bar_utc`) exactly as before."""
    if not isinstance(checker_out, dict):
        return None
    newest = checker_out.get("newest_closed_bar")
    if isinstance(newest, dict) and newest.get("open_utc"):
        try:
            return parse_iso(newest["open_utc"])
        except ValueError:
            return None
    if "evaluated_bar" in checker_out:
        # Contract output with no newest closed bar (e.g. a
        # market/limit setup with nothing evaluated): there is no
        # newest identity to report; never substitute the evaluated
        # bar or its legacy alias.
        return None
    bar = checker_out.get("bar") or {}
    candidates = [bar.get("open_utc")]
    bars = checker_out.get("bars") or []
    if bars and isinstance(bars[0], dict):
        candidates.append(bars[0].get("open_utc"))
    for v in candidates:
        if v:
            try:
                return parse_iso(v)
            except ValueError:
                pass
    v = checker_out.get("closed_bar_utc")
    if v:
        try:
            d = dt.datetime.strptime(v, "%Y-%m-%d %H:%M")
            return d.replace(tzinfo=dt.timezone.utc)
        except ValueError:
            pass
    return None


def interval_seconds_for(checker_out):
    """The trigger timeframe's interval in seconds, from a checker output."""
    tf = (checker_out.get("timeframe") or "1h").lower()
    return TIMEFRAME_SECONDS.get(tf, 3600)

