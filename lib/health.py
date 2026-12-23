"""Health (Dec 10, 2026, monitor split step 3).

Venue health at run start, split out of bin/monitor.py: the venue status
enum (VenueStatus: ok | paused | offline | expired | blind, shown as
ok / paused / offline / expired / stale), the connectivity check
(check_connectivity: Bitunix signer, IBKR accounts, bar-feed freshness
via a checker probe), the down-error classifier (classify_down_error),
the previous run's statuses for the "since" carry-forward
(read_previous_venue_status), and the global Bitunix leverage defaults
(read_bitunix_defaults).

A health check, not execution: it calls the run's venue transports
directly, never a Broker. IBKR stays paused through the ignore flag;
nothing here re-enables it.
"""

import datetime as dt
import json
import os
import re
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import checker as checker_runner  # lib/checker.py
import instrument as instrument_api  # lib/instrument.py
import paths  # lib/paths.py (TPT_HOME resolver)
import setup as store  # lib/setup.py (aliased: `setup` is the setup dict)
import venue as venue_api  # lib/venue.py
from instrument import InstrumentError, venue_label
from setup import SetupError, fmt_pt_time, parse_iso

# --- Paths -----------------------------------------------------------------

# The repo root, derived from this file's location (lib/ lives at the
# repo root). Code paths derive from it; USER files never do: they
# resolve through lib/paths.py under TPT_HOME (ADR-0025), outside the
# repo. DEFAULT_HIDDEN is an import-time snapshot of the state dir
# for compatibility (tests patch it); runtime callers resolve
# paths.state_dir() at call time.
ROOT = paths.repo_root()
DEFAULT_HIDDEN = paths.state_dir()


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
        # Timeframes whose bar feed probed stale (audit item 12).
        # Empty for a non-blind venue and for a legacy/all-timeframe
        # blind state; when non-empty, only setups on these
        # timeframes are blocked by blindness.
        self.stale_timeframes = set()

    def blocks_timeframe(self, timeframe):
        """True when this venue state blocks a setup on `timeframe`.

        Offline/expired/paused block every setup. Blindness with a
        known stale-timeframe set blocks only those timeframes, so a
        stale 30m feed does not stop fresh 1h setups. Blindness with
        no timeframe detail blocks all, preserving the old
        all-or-nothing behavior for states that carry no probe
        detail."""
        if self.status == "ok":
            return False
        if self.status == "blind" and self.stale_timeframes:
            return str(timeframe or "").strip().lower() \
                in self.stale_timeframes
        return True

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

    The file is `$TPT_HOME/config/bitunix-defaults.json`, e.g.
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


DISPLAY_TIMEZONE_DEFAULT = "America/Los_Angeles"


def read_display_timezone(path):
    """Read the display timezone config (Dec 18, 2026).

    `$TPT_HOME/config/display-timezone.json`, beside the Bitunix
    leverage defaults, e.g. {"timezone": "America/Los_Angeles"}.
    Stored anchor times are UTC; intraday anchors convert to
    this zone at display time and the suffix (PST/PDT/...) is
    derived from the zone, never hardcoded. One config change
    redisplays every anchor.

    Returns (zone, error): a missing file is the default zone
    with no error (today's behavior); an unparseable file or
    unknown IANA name is the default zone plus an error string
    for the run log. Display config never blocks trading.
    """
    try:
        with open(path) as f:
            data = json.load(f)
    except FileNotFoundError:
        return ZoneInfo(DISPLAY_TIMEZONE_DEFAULT), None
    except (OSError, ValueError) as e:
        return (ZoneInfo(DISPLAY_TIMEZONE_DEFAULT),
                "display timezone config unreadable (%s); "
                "using %s" % (e, DISPLAY_TIMEZONE_DEFAULT))
    name = data.get("timezone") if isinstance(data, dict) else None
    if not isinstance(name, str) or not name:
        return (ZoneInfo(DISPLAY_TIMEZONE_DEFAULT),
                "display timezone config needs {\"timezone\": "
                "\"<IANA name>\"}; using %s"
                % DISPLAY_TIMEZONE_DEFAULT)
    try:
        return ZoneInfo(name), None
    except (ZoneInfoNotFoundError, ValueError) as e:
        return (ZoneInfo(DISPLAY_TIMEZONE_DEFAULT),
                "display timezone %r unknown (%s); using %s"
                % (name, e, DISPLAY_TIMEZONE_DEFAULT))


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


# Bitunix bar-publish lag at a close boundary (Dec 22, 2026): the
# 00:01 PT run probed ETH 4h and the spot kline endpoint had not yet
# published the bar that closed at 08:00 UTC, so the newest closed
# bar read 00:00 UTC (241 min old) and every 4h setup skipped the
# run blind, though the bar appeared moments later. A stale Bitunix
# probe therefore re-runs the checker fetch with exponential backoff
# before the timeframe is marked blind: delays double from 2s, five
# retries, 62s of sleep total per stale timeframe, bounded. A fresh
# retry replaces the cached probe and the venue stays ok; still
# stale after the last retry marks blind exactly as before.
# Same ladder the fetch retry draws its first rungs from
# (lib/instrument.py BACKOFF_DELAYS): one policy shape.
STALE_PROBE_RETRY_DELAYS = instrument_api.BACKOFF_DELAYS


def _retry_sleep(seconds):
    """Sleep between stale-probe retries. A named function so tests
    patch it instead of waiting out the real backoff."""
    time.sleep(seconds)


def _synthesis_probe_bars(path, timeframe):
    """Closed bars for the probe setup straight from its Instrument
    (lib/instrument.py fetch_bars): the same source and the same
    publish-lag synthesis the checker evaluates on, read directly
    by the health probe. A named function so tests patch it with a
    fake feed instead of the network."""
    setup = store.load_setup(path, validate=False)
    inst = instrument_api.instrument_for(setup)
    return inst.fetch_bars(timeframe, limit=10)


def _synthesis_fresh(now, timeframe, path, interval):
    """True when a direct instrument fetch (synthesis included)
    shows a fresh newest closed bar for the probe setup. Any error
    reads not-fresh: synthesis never un-blinds on a guess."""
    try:
        bars = _synthesis_probe_bars(path, timeframe)
    except Exception:
        return False
    if not bars or not isinstance(bars[0], dict):
        return False
    newest = bars[0].get("open_utc")
    if newest is None:
        return False
    age = (now - (newest + dt.timedelta(seconds=interval))
           ).total_seconds()
    return age <= interval


def _exit_newest_bar(probe, same_series):
    """The newest closed bar of the EXIT series in a checker output, or
    None when the output does not say. When the exit shares the
    trigger timeframe both roles read one series, so the trigger-side
    identity answers. The hit bar (legacy exit_bar_utc) never does."""
    ref = probe.get("exit_newest_bar") if isinstance(probe, dict) else None
    if isinstance(ref, dict) and ref.get("open_utc"):
        try:
            return parse_iso(ref["open_utc"])
        except ValueError:
            return None
    return checker_runner.newest_closed_bar(probe) if same_series else None


def _probe_staleness(now, timeframe, probe, role="trigger",
                     same_series=True):
    """(newest_closed_open, age_seconds, interval_seconds) for a
    checker probe, or None when the probe carries no closed bar for
    `role` ("trigger" or "exit", ADR-0033).
    Age is measured from the bar's CLOSE (open + one interval), not
    its open: a bar that opened 44 min ago closed 14 min ago on a
    30m grid, and is fresh."""
    newest = (_exit_newest_bar(probe, same_series) if role == "exit"
              else checker_runner.newest_closed_bar(probe))
    if newest is None:
        return None
    interval = checker_runner.TIMEFRAME_SECONDS.get(
        timeframe, checker_runner.interval_seconds_for(probe))
    closed_at = newest + dt.timedelta(seconds=interval)
    return newest, (now - closed_at).total_seconds(), interval


def _newest_in_session(now, timeframe, path, newest):
    """True when `newest` is the last bar the instrument's session has
    closed: a CME daily bar from Friday is still the newest on Monday,
    though more than one interval old (ADR-0033). Holidays are not on
    the session grid, so they still read as stale."""
    try:
        inst = instrument_api.instrument_for(
            store.load_setup(path, validate=False))
        expected = inst.newest_closed_bar_open(now, timeframe)
        for _ in range(120):  # a weekend of 30m bars is 98
            if inst.is_in_session(expected):
                break
            expected = inst.newest_closed_bar_open(
                expected, timeframe)
        return newest >= expected
    except (OSError, ValueError, KeyError, SetupError, InstrumentError):
        return False


def check_connectivity(now, setup_files, force_down=None, force_expired=None,
                       checker_cache=None, ibkr_paused=False,
                       venue_client=None, checker_mock=None,
                       state_dir=None):
    """Connectivity first (§4 run order). Returns {venue: VenueStatus}.
    (1) Bitunix signer responds. (2) IBKR GET /iserver/accounts returns the
    account. (3) Bar feed fresh per timeframe: the newest closed bar is no
    more than one interval old, probed by running the checker on one setup
    per distinct (role, timeframe) the venue's setups need (ADR-0033,
    store.needed_timeframes: the trigger series for an entry still
    waiting, the exit series for a held position; the checker is read-only;
    each probe result is cached and reused in the setup loop). A stale
    timeframe marks the venue blind for that timeframe only
    (`stale_timeframes`), so fresh timeframes still trade. A venue with no
    active setups has no bar feed to check and is ok on bars. When
    ibkr_paused is True (the ignore-ibkr flag
    file exists), IBKR is skipped entirely: no accounts call, no bar probe,
    status 'paused' (intentional, not a failure). A venue that cannot be
    reached is 'offline'; a venue that answers with a 401 (session expired)
    is 'expired' (classify_down_error); any other HTTP error is 'offline'.
    force_down / force_expired simulate those two cases (testing only).
    This is a health check, not execution: it calls the run's venue
    transports (venue_client, a lib/venue.py VenueClient; default a fresh
    unmocked one) directly, not through a Broker. checker_mock is the
    run's checker mock (testing only)."""
    client = venue_client or venue_api.VenueClient()
    # Previous statuses come from the run logs in the state dir the
    # caller writes to (the monitor passes its out/state dir), so a
    # test run never reads live history. Direct callers fall back to
    # the resolved TPT_HOME state dir.
    prev = read_previous_venue_status(state_dir or DEFAULT_HIDDEN)
    out = {}
    for venue, display in ((v, venue_label(v)) for v in ("ibkr", "bitunix")):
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
                    accounts = client.ibkr_gateway("GET", "/iserver/accounts")
                    acct_id, is_paper = store.ibkr_account_from_response(accounts)
                    vs.detail = "account %s, paper=%s" % (acct_id, is_paper)
                    if is_paper is not True:
                        # Paper-only enforcement (Batch C item 11):
                        # a live-account gateway login blocks the
                        # whole venue loudly (health line + log),
                        # never a quiet detail string. Broker
                        # ensure_account refuses independently.
                        vs.status = "offline"
                        vs.detail = (
                            "IBKR account %s is NOT a paper account "
                            "(isPaper=%r); IBKR is paper-only until "
                            "proven, venue blocked (NEEDS AGENT)"
                            % (acct_id, is_paper))
                else:
                    client.bitunix_signer(
                        "GET", "/api/v1/futures/account",
                        params={"marginCoin": "USDT"})
                    vs.detail = "signer responds"
            except RuntimeError as e:
                # Split the down cases (Nov 26): a 401 (session
                # expired) is 'expired'; a connection failure or any other
                # HTTP error is 'offline'.
                vs.status = classify_down_error(e)
                vs.detail = str(e)[:200]
        # Bar feed freshness (only if the API is reachable and setups
        # exist). Probe one setup per distinct (role, timeframe) the
        # setups need (audit item 12; by role since ADR-0033):
        # probing only the first setup let a fresh 1h feed mask a
        # stale 30m feed, and probing only trigger timeframes let a
        # stale exit feed pass as fresh. Bad files (not a JSON
        # object, Item 1) are skipped, not probed, so one cannot fail
        # the freshness check for the whole venue. Cost is bounded at
        # one checker probe per distinct (role, timeframe) per venue
        # (one run serves every role of its setup), plus the bounded
        # stale-probe retries on Bitunix, once per timeframe. Every
        # probe result is cached for the setup loop.
        if vs.status == "ok":
            files = setup_files.get(venue) or []
            # (role, timeframe) -> (first loadable setup path,
            # whether its two roles share one bar series)
            probes = {}
            for path in files:
                try:
                    # State scan only (which timeframes to probe):
                    # read raw, validation is the setup loop's job.
                    setup = store.load_setup(path, validate=False)
                except (OSError, ValueError, SetupError):
                    continue
                if setup.get("status") in store.TERMINAL_STATUSES:
                    continue
                trigger_tf = str(
                    setup.get("timeframe") or "").strip().lower()
                for role, timeframe in store.needed_timeframes(setup):
                    probes.setdefault((role, timeframe),
                                      (path, timeframe == trigger_tf))
            if checker_cache is None:
                checker_cache = {}
            stale_details = []
            for (role, timeframe), (path, same_series) in probes.items():
                if timeframe in vs.stale_timeframes:
                    # Already blind through the other role; a second
                    # backoff would learn nothing.
                    continue
                try:
                    probe = checker_cache.get(path)
                    if probe is None:
                        probe = checker_runner.run_checker(
                            path, checker_mock=checker_mock)
                        checker_cache[path] = probe
                    staleness = _probe_staleness(
                        now, timeframe, probe, role, same_series)
                    if staleness is None:
                        if role == "exit" and "evaluated_bar" in probe:
                            # A contract output (ADR-0031; both
                            # checkers always emit one) that names
                            # no exit bar: never call that feed
                            # fresh.
                            vs.stale_timeframes.add(timeframe)
                            stale_details.append(
                                "%s exit bar freshness cannot be "
                                "determined on %s"
                                % (timeframe or "unknown timeframe",
                                   os.path.basename(path)))
                        continue
                    newest, age, interval = staleness
                    # Dec 22, 2026: a stale Bitunix probe at a close
                    # boundary is usually bar-publish lag, not a dead
                    # feed. Re-run the checker fetch with exponential
                    # backoff (bounded, STALE_PROBE_RETRY_DELAYS)
                    # before marking the timeframe blind. A fresh
                    # retry replaces the cached probe so the setup
                    # loop evaluates the bar that just published. A
                    # retry that errors keeps the stale verdict: an
                    # error never un-blinds a timeframe.
                    retries = 0
                    synth_recovered = False
                    if venue == "bitunix":
                        for delay in STALE_PROBE_RETRY_DELAYS:
                            if age <= interval:
                                break
                            _retry_sleep(delay)
                            retries += 1
                            try:
                                probe = checker_runner.run_checker(
                                    path, checker_mock=checker_mock)
                            except (SetupError, InstrumentError) as e:
                                vs.detail += (
                                    " (stale-probe retry checker error "
                                    "on %s: %s)"
                                    % (os.path.basename(path),
                                       str(e)[:120]))
                                break
                            checker_cache[path] = probe
                            staleness = _probe_staleness(
                                now, timeframe, probe, role, same_series)
                            if staleness is None:
                                break
                            newest, age, interval = staleness
                    # Dec 22, 2026 00:17 PT: still blind after the
                    # retries (newest closed read 00:00 UTC, 257 min
                    # old) though fetch_bars synthesis had the
                    # 04:00 bar from complete 30m sub-bars; the
                    # probe verdict never saw it. Before blinding,
                    # the probe reads the same synthesis/source
                    # directly through the setup's Instrument. A
                    # fresh synthesized bar re-runs the checker once
                    # so the cached probe the loop evaluates carries
                    # the fresh bar too; the timeframe un-blinds
                    # only when that refreshed probe is fresh, so
                    # evaluation never runs on stale bars the probe
                    # merely believes are fresh.
                    if venue == "bitunix" and age > interval \
                            and _synthesis_fresh(now, timeframe, path,
                                                 interval):
                        try:
                            probe = checker_runner.run_checker(
                                path, checker_mock=checker_mock)
                        except (SetupError, InstrumentError):
                            probe = None
                        if probe is not None:
                            checker_cache[path] = probe
                            staleness = _probe_staleness(
                                now, timeframe, probe, role, same_series)
                            if staleness is not None:
                                newest, age, interval = staleness
                                if age <= interval:
                                    synth_recovered = True
                                    vs.detail += (
                                        " (%s bar feed recovered via "
                                        "synthesized closed bar)"
                                        % (timeframe
                                           or "unknown timeframe"))
                    if age > interval and not (
                            venue == "ibkr" and role == "exit"
                            and _newest_in_session(
                                now, timeframe, path, newest)):
                        vs.stale_timeframes.add(timeframe)
                        stale_details.append(
                            "%s newest closed bar %s is %d min old%s"
                            % (timeframe or "unknown timeframe",
                               newest.strftime("%H:%M UTC"),
                               int(age // 60),
                               (" after %d retries" % retries)
                               if retries else ""))
                    elif retries and not synth_recovered:
                        vs.detail += (
                            " (%s bar feed recovered after %d "
                            "stale-probe %s)"
                            % (timeframe or "unknown timeframe", retries,
                               "retry" if retries == 1 else "retries"))
                except (SetupError, InstrumentError) as e:
                    # A checker error on a probe is a per-setup error,
                    # not a venue-down signal. It does not mark that
                    # timeframe blind; the setup loop will flag the
                    # errored setup. Other timeframes still probe.
                    vs.detail += " (probe checker error on %s: %s)" % (
                        os.path.basename(path), str(e)[:120])
            if vs.stale_timeframes:
                vs.status = "blind"
                detail = "bar feed stale: " + "; ".join(stale_details)
                if " (" in vs.detail:
                    detail += vs.detail[vs.detail.index(" ("):]
                vs.detail = detail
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

