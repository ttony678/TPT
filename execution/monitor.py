#!/usr/bin/env python3
"""Scripted trading monitor — the mechanical run of skill §4.

Implements the monitor loop from skill.md
§4 exactly as the skill defines it: connectivity first, the setup loop (checkers
as subprocesses), the full state machine and entry/exit flows, Format 1 report
rendering, main-chat one-liners, the 20:01 heartbeat, and run logging.

Deterministic: given the same setup files, the same bar data, and the same API
responses, it produces the same outputs. No LLM calls, no randomness. The only
time-dependent inputs are the explicit time-based rules (max_wait from `created`,
the 20:01 PT heartbeat, and the offline/expired/stale "since" times, which are carried
forward from the previous run's log).

The cron agent runs this script, reads the handoff file
($TPT_HOME/state/last-run.json), posts the report/notes/heartbeat, and handles only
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
  --setup-dir: scan setup files from DIR instead of $TPT_HOME/setups.
               DIR must contain `bitunix/` and `ibkr/` subdirs, or be a
               single venue's setups dir. (The old nested form,
               `<venue>/setups/` under DIR, is also accepted.)
  --out-dir: write last-run.json and the run log to DIR instead of
             $TPT_HOME/state.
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
         PATH instead of $TPT_HOME/config/bitunix-defaults.json (testing
         only). Lets a scenario test inheritance with a throwaway
         defaults file, or no defaults with a nonexistent path.

Components (Dec 10 monitor split; design-monitor-split-workflows.md): the
monitor decides, components execute. This file keeps only the run loop and
the per-setup dispatch (RunContext, run, main, discover_setups,
process_setup). The work lives in lib/:
  setup.py      Store + Setup: load/save/archive, schema helpers, watermarks
  checker.py    Checker runner: the checker subprocess, per-run cache, mock
  health.py     Health: venue status, connectivity check, Bitunix defaults
  entry.py      Entry: the strategy (which price, when to place or move)
  placement.py  Placement: guards, the order, failure counting, fills
  position.py   Position: in-trade lifecycle, close, reconciliation, expiry
  exit.py       Exit: the exit conditions (TP, SL, line exit, price exit)
  report.py     Reporter: the Format 1 report, Bar line, heartbeat
  runlock.py    Run lock: the flock serializing runs and place.py
  edit.py       Edit: setup-edit validation, pending_op repair
  setup_mirror.py  Setup mirror: canonical active-file hash, the
                refresh marker, and the handoff's setup_mirror
                verdict (the Chart Space Manage pane mirror is
                refreshed on change, never silently stale)
  instrument.py / broker.py / venue.py: unchanged
bin/place.py runs Placement at setup creation (W3).
"""

import argparse
import copy
import datetime as dt
import json
import os
import sys

# lib/ (derived from this file's own location: bin/ -> ../lib), the same
# modules the checkers and bin/place.py import.
sys.path.insert(0, os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib"))
import instrument  # noqa: E402
import broker  # noqa: E402
import entry  # noqa: E402
import placement  # noqa: E402  (lib/placement.py, cap counting)
import venue as venue_api  # noqa: E402  (lib/venue.py; aliased: `venue` is a common local name here)
import setup as store  # noqa: E402  (lib/setup.py, Store + Setup; aliased: `setup` is the setup dict)
import checker as checker_runner  # noqa: E402  (lib/checker.py; aliased: `checker` is a path)
import health  # noqa: E402  (lib/health.py)
import paths  # noqa: E402  (lib/paths.py, TPT_HOME resolver)
import position as position_mgr  # noqa: E402  (lib/position.py; aliased: `position` is a payload)
import report  # noqa: E402  (lib/report.py, the Reporter)
import runlock  # noqa: E402  (lib/runlock.py, the run lock)
import atomic  # noqa: E402  (lib/atomic.py, atomic state writes)
import edit as edit_ops  # noqa: E402  (lib/edit.py, pending_op repair)
import feed_retry  # noqa: E402  (lib/feed_retry.py, ADR-0036)
import setup_mirror  # noqa: E402  (lib/setup_mirror.py, mirror freshness)
from setup import PT, SetupError  # noqa: E402

# --- Paths -----------------------------------------------------------------

# Import-time snapshots for compatibility; runtime defaults resolve
# through lib/paths.py at call time, so the process environment
# (TPT_HOME) is the one source of truth (ADR-0025).
DEFAULT_HIDDEN = paths.state_dir()  # $TPT_HOME/state
# IBKR skip flag (Feature 2): when this file exists, the monitor skips all
# IBKR flows (no connectivity check, no setup evaluation, no orders). The
# Trader agent creates/deletes it on the user's word; the monitor only reads
# it, never creates or deletes it. A --ignore-ibkr-file path (testing only)
# overrides it.
IGNORE_IBKR_FLAG = paths.ignore_ibkr_flag()  # $TPT_HOME/config/ignore-ibkr
# Global Bitunix leverage/margin-mode defaults (Nov 26). Read once at
# startup, the same way the ignore-ibkr flag is read. The monitor only
# reads it; the Trader agent edits it on the user's word. A
# --bitunix-defaults-file path (testing only) overrides it.
BITUNIX_DEFAULTS_FILE = paths.bitunix_defaults_file()
BITUNIX_SETUPS = paths.setups_dir("bitunix")
IBKR_SETUPS = paths.setups_dir("ibkr")


# Run lock (Item 2): the lockfile a run holds for its whole duration,
# so two overlapping runs can never place the same setup's order twice.
# Creation-time placement (execution/place.py) takes the same lock.
# The mechanism lives in lib/runlock.py; an flock (not a pidfile), so
# the OS releases it if the process crashes.
LOCK_FILENAME = runlock.LOCK_FILENAME


# --- Testing mocks (flags only; never used in a live run) -------------------
# --mock-checker FILE: JSON mapping setup id -> canned checker output dict.
#   When loaded, the checker runner (lib/checker.py) returns the canned
#   output instead of running the real checker. Lets a dry-run scenario
#   force an exact checker result (trigger, past_target, exit_hit,
#   market_close_trigger) regardless of live bar data or wall-clock time.
# --mock-venue FILE: JSON mapping "METHOD path" -> canned venue response.
#   Exact match first, then longest-prefix match (for dynamic order ids).
#   When loaded, the run's venue client (lib/venue.py VenueClient) returns
#   the canned response instead of calling the venue. Lets a dry-run
#   scenario force an exact venue state (ledger flat with a filled TP, a
#   FILLED limit order, ...).
# Both mocks are per run (Dec 10): main() loads them and passes them to
# run(), which puts them on the RunContext (ctx.checker_mock,
# ctx.venue_mock). There is no module-level mock state.
load_mock = venue_api.load_mock


# --- Errors ----------------------------------------------------------------

class SystemicError(Exception):
    """A systemic error: stop the whole run. (A per-setup error is the
    Store's SetupError.)"""
    pass


# --- Run context -----------------------------------------------------------

class RunContext:
    """Everything one run accumulates."""

    def __init__(self, now, dry_run, checker_mock=None, venue_mock=None):
        self.now = now
        self.dry_run = dry_run
        # Per-run testing mocks (Dec 10; formerly module globals). The
        # venue mock lives on this run's VenueClient (the transports the
        # Brokers and the connection check use); checker_mock is read by
        # the checker runner (lib/checker.py) via run_checker_cached and
        # Placement's pairing check.
        self.checker_mock = checker_mock
        self.venue = venue_api.VenueClient(mock=venue_mock)
        self.venues = {}            # venue -> VenueStatus
        self.display_zone = PT      # anchor display zone (config in _run_inner)
        self.account_id = None      # IBKR account id (resolved once)
        self.exits = []             # closed-this-run entries (for the report)
        self.live = []              # in-progress entries (for the report)
        self.waiting = []           # waiting limit entries (for the report)
        self.skipped = []           # skipped-this-run entries (SKIP, §4)
        self.error_items = []       # error-this-run entries (ERROR, §4)
        # Feed-down reasons this run (ADR-0036): a needed bar feed
        # stale, or an open position's checker feed down. Non-empty
        # at run end schedules five-minute retries until the next
        # regular poll.
        self.feed_down_reasons = []
        self.main_notes = []        # main-chat one-liners
        self.catch_up = []          # missed-trigger outcomes (ADR-0044)
        self.errors = []            # {setup_id, what, detail}
        self.setups_changed = []    # {setup_id, old_status, new_status}
        self.dry_run_actions = []   # actions the script WOULD take (dry-run)
        self.log_lines = []         # run log lines
        self.in_trade_count = {"ibkr": 0, "bitunix": 0}
        # Setup ids holding a cap slot this run (audit item 10;
        # Batch C item 9: resting orders hold slots too). The
        # baseline pre-pass seeds it with every setup already
        # holding a slot; transitions claim exactly once.
        self.cap_counted_setup_ids = set()
        self.account_is_paper = None  # IBKR paper flag, once resolved
        self.checker_cache = {}     # setup path -> checker output (probe reuse)
        self.watching_count = 0
        self.in_trade_total = 0
        # (venue, symbol, direction, size, setup id) claims placed by
        # this run (Item 6): a same-direction setup processed later
        # in the same run sees the claim (size ignored by the
        # lockout) even before the first setup's file is saved.
        # Populated by Placement on a successful placement.
        self.placed_claims = set()
        # venue -> Broker (execution, Dec 10). Seeded from _BROKER_MOCK
        # (testing only: a fake Broker per venue for whole-run tests).
        self.brokers = dict(_BROKER_MOCK or {})

    @property
    def venue_mock(self):
        """This run's venue mock (testing only), held by self.venue."""
        return self.venue.mock

    @venue_mock.setter
    def venue_mock(self, mock):
        self.venue.mock = mock

    def ibkr_account(self):
        """The IBKR account id, resolved lazily once (the gateway call
        is only needed when an IBKR setup is actually processed), via
        the IBKR Broker's account_id."""
        if self.account_id is None:
            self.account_id = self.broker_for({"venue": "ibkr"}).account_id(self)
        return self.account_id

    def broker_for(self, setup):
        """The Broker that executes this setup's orders (Dec 10). One
        Broker per venue per run, cached in self.brokers. Tests inject a
        fake Broker by setting ctx.brokers[venue] before the flow runs."""
        vname = setup.get("venue")
        b = self.brokers.get(vname)
        if b is None:
            # Transports come from this run's VenueClient (lib/venue.py),
            # so the run's venue mock travels with the Broker. `ops` is
            # the Store (lib/setup.py): it supplies only the pure helpers
            # (direction_of, stop_of, SetupError, ...), never a transport.
            b = broker.broker_for(setup, ops=store,
                                  **self.venue.transports(vname))
            self.brokers[vname] = b
        return b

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


# --- Broker wiring (Dec 10) -------------------------------------------------
#
# Execution goes through lib/broker.py: the components (Placement,
# Position) take the setup's Broker from the run context
# (ctx.broker_for) and never call a venue transport directly. The
# Brokers get their transports from the run's lib/venue.py VenueClient.

# Testing only: venue -> Broker that every new RunContext starts with, so
# a test of monitor.run() can inject a fake Broker. None in production.
_BROKER_MOCK = None


# Feed-down ERROR reasons (ADR-0036): short, frozen wording. The
# retry clause is part of the reason so the report itself says the
# monitor comes back in five minutes, not at the next poll.
FEED_STALE_REASON = ("Bar feed stale, exit not checked; "
                     "retrying every 5m until the next poll")
FEED_DOWN_REASON = ("Feed down, exit not checked; "
                    "retrying every 5m until the next poll")


def _note_feed_down(ctx, sid, venue, detail):
    """Mark this run feed-down for the retry schedule (ADR-0036),
    once per setup."""
    if not any(r.get("setup_id") == sid
               for r in ctx.feed_down_reasons):
        ctx.feed_down_reasons.append(
            {"setup_id": sid, "venue": venue, "detail": detail})


# --- Setup processing ------------------------------------------------------

def _lifecycle_fill(ctx, setup):
    """Order-lifecycle fill detection only, no bar evaluation
    (Batch C items 7 and 10): a resting plain/line limit's fill is
    read from the venue order API, which blindness (stale bars) and
    an unalignable pending_op do not block. No placement, no move,
    no trigger evaluation. The checker runs lazily only on a fill,
    to seed the exit watermark; its failure degrades to the stored
    limit price inside check_order_fill (the checker-error fill
    backstop). Returns the setup's status after detection."""
    strategy = entry.entry_for(setup)
    if isinstance(strategy, entry.PlainLimitEntry) \
            and setup.get("order_id"):
        return strategy.detect_fill(ctx, setup, None)
    if isinstance(strategy, entry.LineLimitEntry) \
            and setup.get("order_id"):
        return placement.check_order_fill(
            ctx, setup, setup["order_id"], "line-limit",
            lambda: checker_runner.run_checker_cached(
                ctx, setup["id"]))
    return setup.get("status")


def process_setup(ctx, setup, path, blind=False, exit_blind=None):
    """Handle one setup file (§4 per-setup order): the dispatcher.
    Returns the new status. Raises SetupError for a per-setup error
    (the file is left unchanged). The monitor decides WHEN; the
    components do the work: Position expires a setup past max_wait
    (W7) and manages an in-trade one (W6, exits via Exit); Entry
    watches a waiting one and places through Placement (W2-W5).

    `blind` (Batch C item 10): the venue order API is reachable but
    the bars this setup's status needs are stale (ADR-0033): the
    exit's in trade, the trigger's while watching. Bar evaluation is
    skipped (no trigger, no exit, no placement or move priced off
    bars); order lifecycle still runs (expiry, pending_op repair,
    fill detection, and the TP/SL close check in trade).
    `exit_blind` is the exit feed of a watching setup with a fill on
    file, whose two feeds go stale independently; it defaults to
    `blind`.

    A setup reaching a terminal status frees its cap slot for a
    later setup in the same run (Batch C item 9: resting orders
    hold slots, so expiry/cancel frees one exactly like a close)."""
    counted_before = placement.cap_counted(setup)
    was_waiting = setup.get("status") in ("watching", "trigger_retry")
    new_status = _process_setup(
        ctx, setup, path, blind=blind,
        exit_blind=blind if exit_blind is None else exit_blind)
    if was_waiting and new_status == "in_trade" \
            and setup["venue"] == "bitunix" and store.partial_held(setup):
        new_status = _finish_partial_entry(ctx, setup)
    if new_status in ("expired", "trigger_failed",
                      "closed_past_target"):
        # Backstop for every no-entry outcome (ADR-0032).
        placement.refuse_archive_with_partial(
            setup, "as %s" % new_status)
    if new_status in store.TERMINAL_STATUSES:
        if not placement.release_cap_slot(ctx, setup) \
                and counted_before:
            # Counted by the baseline predicate but not seeded in
            # the per-run set (a direct process_setup call): free
            # the slot the old in-trade close path freed.
            venue = setup.get("venue")
            if venue in ctx.in_trade_count:
                ctx.in_trade_count[venue] = max(
                    0, ctx.in_trade_count[venue] - 1)
    return new_status


def _process_setup(ctx, setup, path, blind=False, exit_blind=False):
    sid = setup.get("id") or os.path.basename(path).replace(".json", "")
    setup["id"] = sid
    venue = setup.get("venue")
    if venue not in instrument.KNOWN_VENUES:
        raise SetupError("unrecognized venue: %r" % (venue,))
    status = setup.get("status")
    if status not in store.KNOWN_STATUSES:
        raise SetupError("unrecognized status: %r" % (status,))
    setup_was_waiting = status in ("watching", "trigger_retry")
    exit_feed_probed = store.partial_held(setup)
    expired = setup_was_waiting \
        and store.max_wait_expired(setup, ctx.now)
    # Unresolved placement intent first (ADR-0032), blind or not: its
    # order may be live, so neither expiry nor a bar verdict may act
    # before it is settled. A pending entry move settles its own intent
    # in repair below, which knows an adopted replacement already is
    # the move; settling it here would move that order again. Expiry
    # makes the move moot, so an expired watch settles here.
    op = setup.get("pending_op")
    repair_settles = not expired and isinstance(op, dict) \
        and op.get("kind") in ("move_limit", "replace_entry")
    if status in ("watching", "trigger_retry") and not repair_settles \
            and not (venue == "bitunix" and store.partial_held(setup)) \
            and placement.resolve_placement_intent(
                ctx, setup) == "in_trade":
        return "in_trade"
    # A fill already on file settles next, blind or not (ADR-0037,
    # ADR-0038): it is the whole trade, so the rest of the entry comes
    # off and it is in trade, or closed when its position is gone.
    # Nothing below may expire it, fill-check it, or place for it
    # first; a pending edit is then applied to the trade.
    if status in ("watching", "trigger_retry"):
        taken = position_mgr.take_recorded_partial(
            ctx, setup, exit_blind=exit_blind)
        if taken in store.TERMINAL_STATUSES:
            setup.pop("pending_op", None)
        if taken not in (None, "in_trade"):
            return taken
        if taken is not None:
            status = setup["status"] = taken
            expired = False
    # max_wait expiry (§4 step 2): watching or trigger_retry only. An in_trade
    # position past max_wait does not auto-close; max_wait ends the watch.
    # Expiry runs before pending_op repair: an expired watch cancels its
    # resting order, so a pending entry move is moot and is cleared.
    # Catch-up exception (ADR-0044): a line/price trigger setup past
    # max_wait is evaluated before expiring. A hit that closed inside
    # max_wait enters late (or closes past-target); anything else
    # expires with the missed trigger named. While blind, expiry is
    # deferred: no resting order exists to strand, and expiring blind
    # would seal a trigger that may have fired inside the window.
    if expired and store.entry_type(setup) in ("line", "price") \
            and setup.get("pending_op") is None:
        if blind:
            ctx.log("%s: past max_wait but blind; expiry deferred "
                    "until the feed returns (catch-up)" % sid)
            return _flag_ibkr_partial(
                ctx, setup, _lifecycle_fill(ctx, setup))
        checker_out = checker_runner.run_checker_cached(ctx, sid)
        outcome = entry.catch_up_expiry_outcome(setup, checker_out)
        if outcome in ("enter", "past_target"):
            new_status = entry.entry_for(setup).watch(
                ctx, setup, checker_out)
            return _flag_ibkr_partial(ctx, setup, new_status)
        reason = "Expired"
        if outcome == "incomplete_expire":
            reason = ("Expired; trigger evaluation incomplete and "
                      "coverage impossible, missed trigger "
                      "unprovable; not entered")
            ctx.log("%s: %s (%s)" % (
                sid, reason,
                checker_out.get("trigger_evaluation_incomplete")))
        text = entry.record_catch_up(ctx, setup, checker_out, outcome)
        if text:
            if outcome == "invalidated":
                invalidated = checker_out.get(
                    "invalidated_after_trigger") or {}
                reason = ("Expired; %s, invalidated by %s before "
                          "recovery; not entered"
                          % (text, invalidated.get("kind")))
            elif outcome == "after_deadline":
                reason = ("Expired; %s after max_wait; not entered"
                          % text)
        new_status = position_mgr.expire(ctx, setup, reason)
        if new_status in store.TERMINAL_STATUSES:
            setup.pop("pending_op", None)
        return new_status
    if expired:
        new_status = position_mgr.expire(ctx, setup)
        if new_status in store.TERMINAL_STATUSES:
            setup.pop("pending_op", None)
        return new_status
    # Write-ahead intent repair (Dec 11, edit CLI): a pending_op left
    # by an interrupted multi-step venue operation (TP/SL move, limit
    # move, resting-entry re-place) converges before normal
    # processing. Repair notes ride main_notes and the run log,
    # never the report format.
    #
    # Batch C item 7: unalignable intent flags NEEDS AGENT loudly
    # but does NOT abort the setup. Ambiguous TP/SL state must never
    # block the protection paths: exit evaluation and close
    # reconciliation still run this run for an in-trade setup, and
    # fill detection still runs for a resting order. What repair
    # failure does block is new entry action (placing or moving an
    # order while intent is unalignable).
    repair_failed = False
    if setup.get("pending_op") is not None:
        try:
            override = edit_ops.repair_pending_op(ctx, setup)
        except (SetupError, RuntimeError, OSError) as e:
            repair_failed = True
            ctx.error(sid, "pending_op repair failed",
                      "%s (NEEDS AGENT); protection paths still run"
                      % str(e)[:300])
            ctx.main_notes.append(
                "%s pending_op repair failed; NEEDS AGENT, "
                "protection paths still run" % sid)
            # Filled-first repair records the fill and marks the
            # setup in_trade before raising, so management below
            # sees the position it must protect.
            status = setup.get("status")
        else:
            if override is not None:
                return override
            status = setup.get("status")
    if status in store.TERMINAL_STATUSES:
        if repair_failed:
            setup.pop("pending_op", None)
        return status
    if status == "in_trade":
        # Taken above, or repair just found this fill. Its exit feed
        # was probed only if the fill was already on file; otherwise
        # its exit waits for the next run, like any other new fill.
        if setup_was_waiting:
            blind = exit_blind or not exit_feed_probed
        # Blind: no bar evaluation, only the order API's answer to
        # "did the TP/SL close it"; still open lists LIVE
        # (unverified) in the run loop.
        new_status = (position_mgr.check_close_blind(ctx, setup)
                      if blind else position_mgr.manage(ctx, setup))
        if new_status in store.TERMINAL_STATUSES:
            # The position is closed; any unalignable intent is
            # moot. Close classification already compared the fill
            # against the file levels that actually rested.
            setup.pop("pending_op", None)
        return new_status
    # watching / trigger_retry.
    if blind or repair_failed:
        # Order lifecycle only (Batch C items 7 and 10): expiry ran
        # above; fill detection runs here. No trigger evaluation,
        # no placement, no move.
        new_status = _lifecycle_fill(ctx, setup)
        if repair_failed:
            return new_status
        return _flag_ibkr_partial(ctx, setup, new_status)
    # Route through the Entry (Dec 10). Close triggers
    # (line/price/market) run the checker here, as before; limit
    # entries do not (the line limit runs it inside its Entry).
    strategy = entry.entry_for(setup)
    checker_out = None
    if isinstance(strategy, entry.TriggerEntry):
        checker_out = checker_runner.run_checker_cached(ctx, sid)
    new_status = strategy.watch(ctx, setup, checker_out)
    return _flag_ibkr_partial(ctx, setup, new_status)


def _flag_ibkr_partial(ctx, setup, status):
    """An IBKR partial stays `watching` (ADR-0038: its rest cannot be
    cancelled under full-size bracket legs, unproven live), so a
    configured exit is not managed: flag it every run."""
    if status == "watching" and setup["venue"] == "ibkr" \
            and setup.get("exit") and store.partial_held(setup):
        reason = ("Partial position exists (filled %s of %s) with "
                  "an exit configured; IBKR partial exit handling "
                  "is unproven, not exit-managing (NEEDS AGENT)"
                  % (setup.get("filled_qty"), setup.get("size")))
        report.collect_error(ctx, setup, reason)
        ctx.error(setup["id"], "partial position exit", reason)
    return status


def _finish_partial_entry(ctx, setup):
    """A Bitunix setup went in trade this run with less than its size
    (ADR-0038). Its position may have closed already: settle that in
    the same run. Still open: its TP/SL must cover what filled, not
    what was ordered. A TP/SL that cannot be put right is flagged and
    the trade carries on. A pending edit's own repair owns the TP/SL
    while it is unresolved."""
    settled = position_mgr.settle_gone_partial(ctx, setup)
    if settled is not None:
        setup.pop("pending_op", None)
        return settled
    if setup.get("pending_op") is None:
        try:
            edit_ops.follow_filled_qty(ctx, setup)
        except (SetupError, RuntimeError, OSError) as e:
            ctx.error(setup["id"], "TP/SL not confirmed for what filled",
                      "%s (NEEDS AGENT)" % str(e)[:300])
    return "in_trade"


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
        for venue in ("ibkr", "bitunix"):
            base = paths.setups_dir(venue)
            if os.path.isdir(base):
                out[venue] = sorted(
                    os.path.join(base, f) for f in os.listdir(base)
                    if f.endswith(".json"))
    return out


# Bounded wait for the run lock (Batch F item 21). Creation
# placement and setup edits hold the same lock across venue calls;
# a monitor run colliding with one used to skip silently, losing
# that half hour's exits. Now it waits: a normal holder finishes
# in seconds, and 120s covers slow venue calls while staying well
# inside the 30-minute bar. Past the bound the skip is loud
# (errors in the returned handoff), never silent.
LOCK_WAIT_SECONDS = 120.0


def _persist_checker_streak(ctx, path, before, setup, dry_run):
    """Persist a checker_error_streak change made before an
    exception stopped the setup (Batch H P2).

    The normal path persists every mutation via the snapshot
    comparison (Batch G), but the exception path `continue`s
    before saving, so a streak incremented in _checker_error
    and then lost to a fill-detection failure reset to the
    on-disk value every run and escalation at 3 never fired.
    Narrow on purpose: re-read the file and write back ONLY
    the streak, so no other partial mutation from the failed
    processing is persisted. Failure to persist is loud."""
    if dry_run:
        return
    streak = setup.get("checker_error_streak")
    if streak == before.get("checker_error_streak"):
        return
    sid = setup.get("id")
    try:
        on_disk = store.load_setup(path, validate=False)
        on_disk["checker_error_streak"] = streak
        store.save_setup(path, on_disk, dry_run)
    except (OSError, ValueError, SetupError) as e:
        ctx.error(sid, "checker streak not persisted",
                  "checker_error_streak %r could not be saved "
                  "(%s); escalation may reset (NEEDS AGENT)"
                  % (streak, e))


def _acquire_run_lock(hidden, dry_run=False, timeout=None):
    """Acquire the run lock on <hidden>/monitor.lock, waiting up to
    LOCK_WAIT_SECONDS. Returns the fd, or None when the lock is
    still held past the bound. Raises SystemicError when the
    lockfile cannot be created (fail closed: never run unlocked,
    so a second run can never place the same setup's order
    twice). The mechanism is lib/runlock.py, shared with
    creation-time placement and setup edits."""
    try:
        return runlock.acquire(
            hidden,
            timeout=LOCK_WAIT_SECONDS if timeout is None else timeout,
            filename=(runlock.DRY_LOCK_FILENAME if dry_run
                      else runlock.LOCK_FILENAME))
    except runlock.LockError as e:
        raise SystemicError(str(e))


def _release_run_lock(fd):
    """Release a run lock acquired by _acquire_run_lock."""
    runlock.release(fd)


def run(now, dry_run=False, setup_dir=None, out_dir=None, force_down=None,
        force_expired=None, ignore_ibkr_file=None,
        bitunix_defaults_file=None, checker_mock=None, venue_mock=None,
        lock_timeout=None, display_timezone_file=None,
        feed_retry_only=False):
    """One monitor run (see _run_inner). Serialized by an flock on
    <hidden>/monitor.lock, held for the whole run. A run colliding
    with another holder (a slow run, creation placement, an edit,
    a deploy pull) waits up to LOCK_WAIT_SECONDS, then returns a
    skipped handoff carrying an error (loud, never silent) and
    places nothing, writes no run log and no last-run.json (so it
    cannot clobber the running run's handoff). The OS
    releases the lock if the process crashes. Batch E item 12: a
    dry run takes its own lock (monitor-dry.lock) and writes its
    own handoff/log, so it can never make a live run skip or
    clobber the real handoff the outbox watcher publishes from."""
    hidden = out_dir or paths.state_dir()
    os.makedirs(hidden, exist_ok=True)
    lock_fd = _acquire_run_lock(hidden, dry_run=dry_run,
                                timeout=lock_timeout)
    if lock_fd is None:
        waited = LOCK_WAIT_SECONDS if lock_timeout is None \
            else lock_timeout
        reason = ("monitor lock still held after waiting %gs "
                  "(another run, placement, edit, or deploy is "
                  "hung); run skipped, exits evaluate next run "
                  "(NEEDS AGENT)" % waited)
        return {"run_time": now.astimezone(PT).isoformat(),
                "skipped": True, "reason": reason,
                # The setup files may be mid-mutation under the
                # lock holder, so the mirror hash is unknown and
                # a refresh is needed once the holder finishes:
                # labeled, never assumed fresh (ADR-0028).
                "setup_mirror": setup_mirror.unknown_info(
                    "monitor",
                    "run skipped (lock held); setup mirror hash "
                    "unknown until the lock holder finishes",
                    now=now),
                "errors": [{"setup_id": None,
                            "what": "run skipped: lock held",
                            "detail": reason}]}
    try:
        if feed_retry_only:
            # Five-minute feed retry (ADR-0036): run only while a
            # retry window is pending and due. Otherwise this is a
            # silent no-op: no handoff, log, or queue write, so the
            # feed publisher dedupes the previous handoff and
            # nothing repeats. The gate reads state under the run
            # lock, so it cannot race the run that wrote it.
            state = feed_retry.read_state(hidden)
            if not feed_retry.due(state, now):
                return {"run_time": now.astimezone(PT).isoformat(),
                        "skipped": True,
                        "reason": "no feed retry due",
                        "feed_retry": {"pending": state is not None},
                        "errors": []}
        return _run_inner(now, dry_run, setup_dir, out_dir, force_down,
                          force_expired, ignore_ibkr_file,
                          bitunix_defaults_file, checker_mock, venue_mock,
                          display_timezone_file=display_timezone_file)
    finally:
        _release_run_lock(lock_fd)


def _run_inner(now, dry_run=False, setup_dir=None, out_dir=None, force_down=None,
        force_expired=None, ignore_ibkr_file=None,
        bitunix_defaults_file=None, checker_mock=None, venue_mock=None,
        display_timezone_file=None):
    """One monitor run. Returns the handoff dict. Writes the run log and
    last-run.json to out_dir (default $TPT_HOME/state). ignore_ibkr_file
    is the path of the IBKR skip flag (testing only); the default is the
    real flag file ($TPT_HOME/config/ignore-ibkr). bitunix_defaults_file
    is the path of the Bitunix leverage defaults (testing only); the
    default is the real file ($TPT_HOME/config/bitunix-defaults.json).
    checker_mock / venue_mock are the --mock-checker / --mock-venue
    contents (testing only), carried on the RunContext."""
    hidden = out_dir or paths.state_dir()
    os.makedirs(hidden, exist_ok=True)
    ctx = RunContext(now, dry_run, checker_mock=checker_mock,
                     venue_mock=venue_mock)
    ctx.setup_paths = {}
    # IBKR skip flag (Feature 2): read once at startup. The monitor only
    # reads it; the Trader agent creates/deletes it on the user's word.
    flag_path = ignore_ibkr_file or paths.ignore_ibkr_flag()
    ctx.ibkr_paused = os.path.exists(flag_path)
    if ctx.ibkr_paused:
        ctx.log("IBKR paused (flag file %s exists)" % flag_path)
    # Bitunix leverage defaults (Nov 26): read once at startup, the
    # same way as the ignore flag. The monitor only reads it; the Trader
    # agent edits it on the user's word. Missing or unparseable -> {} (no
    # default; only set what the setup declares, as before).
    defaults_path = bitunix_defaults_file or paths.bitunix_defaults_file()
    ctx.bitunix_defaults = health.read_bitunix_defaults(defaults_path)
    if ctx.bitunix_defaults:
        ctx.log("Bitunix defaults: %s" % ctx.bitunix_defaults)
    # Display timezone (Dec 18, 2026): intraday anchor display
    # converts stored UTC through this zone. Beside the leverage
    # defaults in $TPT_HOME/config; missing is America/Los_Angeles.
    # An explicit out_dir (testing seam) keeps the old hermetic
    # behavior: the config is read from that dir, never live config.
    tz_path = display_timezone_file or (
        os.path.join(hidden, "display-timezone.json") if out_dir
        else paths.display_timezone_file())
    ctx.display_zone, _tz_error = health.read_display_timezone(tz_path)
    if _tz_error:
        ctx.log("NEEDS AGENT: " + _tz_error)
    run_start = dt.datetime.now(dt.timezone.utc)
    log_name = "run-%s%s.log" % (
        now.astimezone(PT).strftime("%Y-%m-%d-%H%M"),
        "-dry" if dry_run else "")
    log_path = os.path.join(hidden, log_name)

    setup_files = discover_setups(setup_dir)
    # File-truth pre-scan (Batch G item 23), before connectivity:
    # duplicate setup ids (same or different venue dirs, or an id
    # already archived in completed/) flag NEEDS AGENT and neither
    # file processes or places; a terminal setup still at the top
    # level is half-archived and self-heals into completed/,
    # never overwriting an existing completed file (both places
    # present flags loudly and leaves both untouched).
    all_paths = []
    for venue in ("ibkr", "bitunix"):
        for path in setup_files.get(venue) or []:
            all_paths.append((venue, path))
    all_paths.sort(key=lambda vp: os.path.basename(vp[1]))

    def _raw(path):
        try:
            return store.load_setup(path, validate=False)
        except (OSError, ValueError, SetupError):
            return None

    def _sid_of(path, raw):
        return (raw or {}).get("id") or os.path.basename(path)[:-5]

    _id_paths = {}
    for _venue, _path in all_paths:
        _id_paths.setdefault(_sid_of(_path, _raw(_path)),
                             []).append(_path)
    _completed_ids = set()
    for _venue, _path in all_paths:
        _cdir = os.path.join(os.path.dirname(_path), "completed")
        try:
            _names = sorted(os.listdir(_cdir))
        except OSError:
            continue
        for _name in _names:
            if _name.endswith(".json"):
                _cpath = os.path.join(_cdir, _name)
                _completed_ids.add(_sid_of(_cpath, _raw(_cpath)))
    blocked_paths = set()
    archived_paths = set()
    for venue, path in all_paths:
        raw = _raw(path)
        sid = _sid_of(path, raw)
        if len(_id_paths.get(sid) or []) > 1:
            ctx.error(sid, "duplicate setup id",
                      "setup id %s appears in %d active files "
                      "(%s); neither places until resolved "
                      "(NEEDS AGENT)"
                      % (sid, len(_id_paths[sid]),
                         ", ".join(os.path.basename(x)
                                   for x in _id_paths[sid])))
            blocked_paths.add(path)
            continue
        if raw is not None and raw.get("status") \
                in store.TERMINAL_STATUSES:
            dest = os.path.join(os.path.dirname(path), "completed",
                                os.path.basename(path))
            if os.path.exists(dest):
                ctx.error(sid, "half-archived setup",
                          "terminal setup %s exists both at %s and "
                          "%s; refusing to overwrite either "
                          "(NEEDS AGENT)" % (sid, path, dest))
                blocked_paths.add(path)
                continue
            if dry_run:
                ctx.would(sid, "move terminal setup to completed/ "
                          "as %s (archive reconciliation)"
                          % raw.get("status"))
                store.move_setup_images(path, raw, dry_run, ctx, sid)
            else:
                try:
                    moved = store.move_to_completed(path, dry_run)
                except (SetupError, OSError) as e:
                    ctx.error(sid, "archive reconciliation failed",
                              str(e)[:300])
                    blocked_paths.add(path)
                    continue
                ctx.log("%s: terminal setup archived to %s "
                        "(reconciliation)" % (sid, moved))
                store.move_setup_images(path, raw, dry_run, ctx, sid)
            archived_paths.add(path)
            blocked_paths.add(path)
            continue
        if sid in _completed_ids:
            ctx.error(sid, "duplicate setup id",
                      "setup id %s is already archived in "
                      "completed/ and active again at %s; not "
                      "placing until resolved (NEEDS AGENT)"
                      % (sid, path))
            blocked_paths.add(path)
    for venue, files in setup_files.items():
        for path in files:
            if path in blocked_paths:
                continue
            sid = _sid_of(path, _raw(path))
            ctx.setup_paths.setdefault(sid, path)
    active_setup_files = {
        venue: [p for p in files if p not in blocked_paths]
        for venue, files in setup_files.items()}

    # 1. Connectivity first.
    try:
        ctx.venues = health.check_connectivity(
            now, active_setup_files, force_down=force_down,
            force_expired=force_expired,
            checker_cache=ctx.checker_cache, ibkr_paused=ctx.ibkr_paused,
            venue_client=ctx.venue, checker_mock=ctx.checker_mock,
            state_dir=hidden)
    except Exception as e:  # systemic: both venues unreachable in a way the
        # connectivity check did not already handle
        raise SystemicError("connectivity check failed: %s" % e)
    for venue in ("ibkr", "bitunix"):
        vs = ctx.venues.get(venue)
        if vs is None:
            continue
        ctx.log("VenueStatus: %s %s%s" % (
            vs.name, health.STATUS_LABEL[vs.status],
            (" since %s" % vs.since.isoformat()) if vs.since else ""))
        ctx.log("Connectivity: %s %s (%s)" % (vs.name, vs.status, vs.detail))

    # 2. Setup loop, alphabetical by id across both venues
    # (all_paths from the file-truth pre-scan above).
    # Cap baseline: count setups already holding a cap slot at run
    # start, per venue (Batch C item 9: in trade, or a placed
    # resting entry order, or partial exposure). Entries and limit
    # placements this run claim slots exactly once
    # (placement.count_cap_transition), terminal transitions free
    # them, so a slot freed earlier in the loop is usable later.
    # Heartbeat baseline: count watching / in_trade setups at run start
    # (from the files' statuses, not from what this run evaluates — a setup
    # skipped because its venue is down/blind is still watching).
    for venue, path in all_paths:
        # A paused venue's setups are not counted: the heartbeat counts
        # Bitunix only while IBKR is paused (Feature 2), and a paused
        # venue's positions are the user's responsibility, not the monitor's.
        if venue == "ibkr" and ctx.ibkr_paused:
            continue
        if path in archived_paths:
            continue
        try:
            # Cap/heartbeat baseline is a state scan: an invalid
            # in-trade setup still holds its cap slot. Read raw;
            # the setup loop validates and flags it.
            raw = store.load_setup(path, validate=False)
        except (OSError, ValueError, SetupError):
            # Unparseable sibling (Batch G item 23): identity not
            # determinable, so it conservatively occupies a cap
            # slot on its venue instead of being skipped.
            ctx.in_trade_count[venue] += 1
            ctx.cap_counted_setup_ids.add(
                (venue, os.path.basename(path)[:-5]))
            continue
        st = raw.get("status")
        if placement.cap_counted(raw):
            ctx.in_trade_count[venue] += 1
            ctx.cap_counted_setup_ids.add(
                (venue, raw.get("id")
                 or os.path.basename(path)[:-5]))
        if st == "in_trade":
            ctx.in_trade_total += 1
        elif st in ("watching", "trigger_retry"):
            ctx.watching_count += 1
    # A venue that is down or blind shows only in the health line
    # (status + "since" time); the detail stays in the run log. A paused
    # venue shows "paused" in the health line (intentional, not a failure).
    for venue, path in all_paths:
        if path in blocked_paths:
            continue
        # Skip bar evaluation for a setup whose venue/timeframe is
        # down or blind: never treat "cannot fetch" as a close, a
        # trigger, or a no-trigger (§4 run order). Blindness is per
        # timeframe (audit item 12): a stale 30m feed blocks 30m
        # setups only, while fresh 1h setups on the same venue still
        # process. Offline/expired/paused block the whole venue. A
        # paused venue is skipped silently (its positions are the
        # user's, not the report's).
        #
        # Batch C item 10: blindness is stale BARS with a reachable
        # order API, so it skips bar evaluation only. A valid blind
        # setup still runs order lifecycle (max-wait expiry,
        # pending_op repair, fill detection) via process_setup
        # (blind=True). Reporting (ADR-0036): health line loud every
        # run; a position whose exit feed is stale renders in ERROR
        # (feed stale, exit not checked), never LIVE (unverified)
        # and never nowhere; still-watching setups stay omitted
        # unless a partial is held. Any blind blocked setup marks
        # the run feed-down, scheduling five-minute retries until
        # the next regular poll. Offline/expired in-trade setups
        # keep LIVE (unverified): the venue itself is unreachable,
        # a different fault with its own health line.
        #
        # By role (ADR-0033): only the bars the setup's status needs
        # can block it, so a stale trigger feed never stops an open
        # position's exit, and a partial's two feeds block separately.
        blind = exit_blind = False
        vs = ctx.venues.get(venue)
        if vs is not None and vs.status != "ok":
            try:
                _st = store.load_setup(path, validate=False)
            except (OSError, ValueError, SetupError):
                _st = {}
            blocked = {role: tf for role, tf
                       in store.needed_timeframes(_st)
                       if vs.blocks_timeframe(tf)}
            if blocked:
                stale_tf = ", ".join(
                    sorted({tf for tf in blocked.values() if tf})) \
                    or "unknown"
                # An invalid setup is flagged even while its venue is
                # blocked (audit item 6): blindness must not hide a
                # file that will never trade. Paused stays silent.
                _errors = []
                if vs.status in ("offline", "expired", "blind") and _st:
                    _errors = store.validate_setup(_st)
                    if _errors:
                        ctx.error(
                            _st.get("id")
                            or os.path.basename(path)[:-5],
                            "setup file unreadable",
                            str(store.SetupValidationError(_errors))[:300])
                if vs.status == "blind" and not _errors:
                    _note_feed_down(
                        ctx,
                        _st.get("id")
                        or os.path.basename(path)[:-5],
                        venue,
                        "bar feed stale (%s)" % stale_tf)
                if vs.status == "blind" and not _errors and _st.get(
                        "status") in ("watching", "trigger_retry",
                                      "in_trade"):
                    exit_blind = "exit" in blocked
                    blind = ("trigger" in blocked
                             or _st.get("status") == "in_trade")
                    ctx.log("%s: %s skipped (venue %s "
                            "blind; stale timeframe %s); order "
                            "lifecycle still runs"
                            % (os.path.basename(path),
                               "bar evaluation" if blind
                               else "partial exit evaluation",
                               venue, stale_tf))
                else:
                    if vs.status == "blind" and (
                            _st.get("status") == "in_trade"
                            or store.partial_held(_st)):
                        _st.setdefault(
                            "id", os.path.basename(path)[:-5])
                        report.collect_feed_error(
                            ctx, _st, venue, FEED_STALE_REASON)
                    elif vs.status in ("offline", "expired") \
                            and _st.get("status") == "in_trade":
                        report.collect_unverified_live(
                            ctx, _st, venue, path)
                    if vs.status == "blind" and vs.stale_timeframes:
                        ctx.log("%s: skipped (venue %s blind; stale "
                                "timeframe %s)"
                                % (os.path.basename(path), venue,
                                   stale_tf))
                    else:
                        ctx.log("%s: skipped (venue %s %s)"
                                % (os.path.basename(path), venue,
                                   vs.status))
                    continue
        try:
            setup = store.load_setup(path)
        except (OSError, ValueError, SetupError) as e:
            ctx.error(os.path.basename(path)[:-5], "setup file unreadable",
                      str(e)[:300])
            continue
        sid = setup.get("id") or os.path.basename(path)[:-5]
        setup["id"] = sid
        old_status = setup.get("status")
        # Snapshot for persistence (Batch G item 23): any mutation
        # process_setup made persists, same-status included
        # (order_id, entry_attempts, bracket legs), whether or not
        # the setup carries a watermarks key. The old save
        # condition enumerated keys and silently dropped the rest.
        before_setup = copy.deepcopy(setup)
        try:
            new_status = process_setup(ctx, setup, path, blind=blind,
                                       exit_blind=exit_blind)
        except (SetupError, instrument.InstrumentError) as e:
            # A setup no instrument resolves for (unknown venue,
            # non-CME IBKR symbol) stops that setup only, exactly as a
            # checker failure did before dispatch moved to the
            # instrument.
            ctx.error(sid, "setup stopped", str(e)[:300])
            # Feed down in trade (ADR-0036): a checker error on a
            # setup holding exposure lists it in ERROR instead of
            # dropping the position from the report, and schedules
            # five-minute retries. Other checker errors (a waiting
            # trigger, an invalid file) keep the old reporting.
            if "checker" in str(e).lower() and (
                    old_status == "in_trade"
                    or store.partial_held(before_setup)):
                report.collect_feed_error(
                    ctx, before_setup, venue, FEED_DOWN_REASON)
            _persist_checker_streak(ctx, path, before_setup, setup,
                                    dry_run)
            continue
        except (RuntimeError, OSError, ValueError, KeyError) as e:
            # Any unexpected API response or unrecognized state: stop the
            # setup, change nothing, flag it. Never guess.
            ctx.error(sid, "setup stopped (unexpected error)",
                      "%s: %s" % (type(e).__name__, str(e)[:300]))
            _persist_checker_streak(ctx, path, before_setup, setup,
                                    dry_run)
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
        # Report entries (the Reporter builds them): a setup still
        # watching goes in WAIT by entry type (a resting limit or line
        # limit @ its price, a price entry @ its trigger, a line entry
        # with its condition, unless it already has an ERROR item this
        # run); a setup that entered this run renders as a LIVE block on
        # the entry run (unrealized 0.0; the next run reads the real one).
        # A blind setup that is still watching stays omitted, as a
        # blocked watching setup always was. A blind in-trade
        # setup lists in ERROR (ADR-0036), including a fill found
        # by lifecycle detection while blind: its exit was not
        # checked either. Lifecycle transitions to terminal report
        # normally.
        try:
            live = any(e["setup_id"] == sid for e in ctx.live)
            if new_status == "watching" and not blind and not live:
                report.collect_waiting(ctx, setup, venue, path)
            # A fill already on file was taken as the trade and its
            # exit checked this run, on its own feed (ADR-0038).
            stale = exit_blind if store.partial_held(before_setup) \
                else blind
            if stale and new_status == "in_trade":
                report.collect_feed_error(
                    ctx, setup, venue, FEED_STALE_REASON)
            elif new_status == "in_trade" and old_status != "in_trade" \
                    and not live:
                report.collect_entered(ctx, setup, venue, path)
        except store.SetupError as e:
            # A collector refusing corrupt state must not kill
            # the run or skip persisting this setup's mutations.
            ctx.error(sid, "report entry failed", str(e)[:300])
        # Terminal: move the file to completed/ (after reporting).
        if new_status in store.TERMINAL_STATUSES and new_status != old_status:
            if dry_run:
                ctx.would(sid, "move setup to completed/ as %s" % new_status)
                store.move_setup_images(path, setup, dry_run, ctx, sid)
            else:
                # Save the new (terminal) status first: move_to_completed
                # only renames the file, so without this the completed file
                # keeps its old status (found Nov 25: the BTC long closed
                # as closed_other but its completed file still said
                # in_trade).
                store.save_setup(path, setup, dry_run)
                try:
                    dest = store.move_to_completed(path, dry_run)
                except (SetupError, OSError) as e:
                    # Never clobber an existing completed file
                    # (Batch G item 23): the terminal file stays
                    # at the top level, flagged, and the next
                    # run's archive reconciliation flags it again
                    # until resolved.
                    ctx.error(sid, "archive failed", str(e)[:300])
                else:
                    ctx.log("%s: moved to %s" % (sid, dest))
                    store.move_setup_images(path, setup, dry_run,
                                            ctx, sid)
        elif setup != before_setup:
            # Persist every mutation, same-status included
            # (Batch G item 23; see before_setup above).
            if not dry_run:
                store.save_setup(path, setup, dry_run)

    # 3. Report, heartbeat, handoff. The crypto spot-to-perp basis rides
    # in the run log now, not on a Bar line (the spot rule is settled).
    for path in sorted(ctx.checker_cache):
        basis = (ctx.checker_cache[path] or {}).get("basis")
        if basis is not None:
            ctx.log("spot→perp basis %s: %+.2f"
                    % (os.path.basename(path)[:-5], float(basis)))
    report_text = report.render_report(ctx)
    hb = report.heartbeat_line(ctx)
    # Setup mirror freshness (ADR-0028): hash the active setup
    # files as they stand AFTER this run's mutations/archival
    # (rediscovered, so entries/exits/archives this run are in
    # the hash), compare with the last recorded marker, and
    # record a changed hash so the change is announced once.
    # The cron agent refreshes the Chart Space mirror the same
    # turn when refresh_needed; a dry run announces in its own
    # handoff but writes no marker. The report text above is
    # untouched: this rides the handoff only, never the frozen
    # report format.
    _mirror_entries = []
    for _venue, _paths in discover_setups(setup_dir).items():
        for _path in _paths:
            try:
                with open(_path, "rb") as _f:
                    _raw = _f.read()
            except OSError:
                _raw = None
            _mirror_entries.append(
                (_venue, os.path.basename(_path), _raw))
    mirror_info = setup_mirror.refresh_info(
        "monitor", state_dir=hidden, entries=_mirror_entries,
        now=now, write_marker=not dry_run)
    # Feed-down retry window (ADR-0036): a live run that found a
    # needed feed stale or an open position's checker feed down
    # records the retry state the five-minute retry job gates on;
    # a recovered feed clears it. A dry run writes no state, like
    # the mirror marker. The verdict rides the handoff; the report
    # ERROR block already carries the retry wording.
    if dry_run:
        feed_retry_info = {"pending": bool(ctx.feed_down_reasons),
                           "dry_run": True,
                           "reasons": ctx.feed_down_reasons}
    else:
        feed_retry_info = feed_retry.update(
            hidden, now, ctx.feed_down_reasons)
    if feed_retry_info.get("pending"):
        ctx.log("Feed retry: pending, next retry %s, until %s"
                % (feed_retry_info.get("next_retry_at")
                   or "next poll",
                   feed_retry_info.get("deadline")))
    # No run-log line: the verdict (and any error) rides the
    # handoff's setup_mirror, and the report/log goldens stay
    # byte-identical.
    handoff = {
        "run_time": now.astimezone(PT).isoformat(),
        "report": report_text,
        "main_notes": ctx.main_notes,
        "catch_up": ctx.catch_up,
        "heartbeat": hb,
        "errors": ctx.errors,
        "log_path": log_path,
        "setups_changed": ctx.setups_changed,
        "setup_mirror": mirror_info,
        "feed_retry": feed_retry_info,
        "dry_run": dry_run,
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
    if report_text is None:
        ctx.log("Report: silent")
    wall = (dt.datetime.now(dt.timezone.utc) - run_start).total_seconds()
    ctx.log("Wall clock: %.1fs" % wall)
    # Atomic writes: a concurrent reader (the outbox watcher) sees the
    # old handoff or the new one, never torn JSON; a crash mid-write
    # leaves the previous run's files intact.
    atomic.atomic_write_text(log_path, "\n".join(ctx.log_lines) + "\n")
    atomic.atomic_write_json(
        os.path.join(hidden,
                     "last-run-dry.json" if dry_run else "last-run.json"),
        handoff)
    if not dry_run:
        # Per-run handoff queue (Batch F item 21): last-run.json is
        # a single slot the next run overwrites, so a watcher that
        # misses a run (downtime, a slow cron) lost that run's
        # entry/exit transitions silently. Each live run also
        # queues its handoff under handoffs/; the watcher drains
        # the queue in order and unlinks each file only after
        # processing it, so no transition is lost and reprocessing
        # is deduped by the outbox UNIQUE constraint.
        queue_dir = os.path.join(hidden, "handoffs")
        os.makedirs(queue_dir, exist_ok=True)
        stamp = now.astimezone(PT).strftime("%Y%m%d-%H%M%S")
        queue_path = os.path.join(
            queue_dir, "run-%s-%d.json" % (stamp, os.getpid()))
        n = 2
        while os.path.exists(queue_path):
            queue_path = os.path.join(
                queue_dir, "run-%s-%d-%d.json" % (stamp, os.getpid(), n))
            n += 1
        atomic.atomic_write_json(queue_path, handoff)
    handoff["wall_clock_secs"] = round(wall, 1)
    return handoff


def main():
    ap = argparse.ArgumentParser(description="Scripted trading monitor (§4).")
    ap.add_argument("--dry-run", action="store_true",
                    help="log actions instead of placing/cancelling orders "
                         "and modifying setup files")
    ap.add_argument("--feed-retry-only", action="store_true",
                    help="five-minute feed retry (ADR-0036): run only "
                         "while a feed-down retry window is pending "
                         "and due; otherwise exit skipped, writing "
                         "nothing")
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
    ap.add_argument("--display-timezone-file", default=None,
                    help="path of the display timezone config to read "
                         "instead of $TPT_HOME/config/display-timezone.json "
                         "(testing only)")
    args = ap.parse_args()
    now = store.parse_iso(args.now) if args.now else dt.datetime.now(dt.timezone.utc)
    checker_mock = load_mock(args.mock_checker) if args.mock_checker else None
    venue_mock = load_mock(args.mock_venue) if args.mock_venue else None
    try:
        handoff = run(now, dry_run=args.dry_run, setup_dir=args.setup_dir,
                      out_dir=args.out_dir, force_down=args.force_venue_down,
                      force_expired=args.force_venue_expired,
                      ignore_ibkr_file=args.ignore_ibkr_file,
                      bitunix_defaults_file=args.bitunix_defaults_file,
                      checker_mock=checker_mock, venue_mock=venue_mock,
                      display_timezone_file=args.display_timezone_file,
                      feed_retry_only=args.feed_retry_only)
    except SystemicError as e:
        print("SYSTEMIC ERROR: %s" % e, file=sys.stderr)
        return 2
    print(json.dumps(handoff, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
