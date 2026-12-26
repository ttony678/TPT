"""Entry abstraction (Dec 10): one way a setup gets into a position.

Each entry type is a class behind one interface (watch / place / adjust /
detect_fill / replace). The monitor routes a watching/trigger_retry setup to
`entry_for(setup).watch(ctx, setup, checker_out)` instead of branching on
entry type. Replacement (Dec 10) is polymorphic: a plain limit re-places
after the order is gone; a line limit moves on a new bar; trigger
entries have no replacement. All of them are one path in Placement
(ensure_order, ADR-0040), where the guards that differ are a table.

Entry keeps the STRATEGY: which price to place at (a market order on a
fired close trigger, the fixed `limit_price`, the checker's
`line_limit_price`), when to place or move, and what counts as a fill.
The guarded execution (entry guards, account state, the Broker call,
recording the order, failure counting, fill detection) is Placement
(lib/placement.py, the Dec 10 monitor split); Entry calls it and never
touches the Broker directly. The strategies import their collaborators
(placement, the checker runner, the Reporter, the Store) as modules, so
test patches on those modules' attributes apply here too.

A future PIPELINE is a sequence of Entry stages; it is NOT built here.
"""

import checker as checker_runner  # lib/checker.py (aliased: `checker` is a path)
import instrument  # lib/instrument.py (InstrumentError)
import placement  # lib/placement.py
import report  # lib/report.py
import setup as store  # lib/setup.py (aliased: `setup` is the setup dict)
from setup import SetupError


class Entry:
    """One way a setup gets into a position. Composable: a future
    pipeline is a sequence of Entry stages, so nothing here assumes a
    setup has exactly one entry mechanism."""
    entry_type = None

    def _invalidated(self, ctx, setup, checker_out, invalidated):
        """A stale hit whose would-have trade already stopped/exited
        before recovery: do not enter a consumed setup. The trigger
        event is evaluated, so the watermark advances and the setup
        keeps watching for a future trigger."""
        sid = setup["id"]
        bar = invalidated.get("bar") or {}
        missed = checker_out.get("catch_up")
        reason = (
            "%s trigger invalidated by %s: %s; %s bar "
            "closed %s at %s (level %s); not entered"
            % ("Missed" if missed else "Stale",
               invalidated.get("kind"),
               report.hit_text(checker_out),
               bar.get("timeframe"), invalidated.get("close_utc"),
               bar.get("close"), invalidated.get("level")))
        report.collect_skip(ctx, setup, reason,
                            checker_out.get("now_price"))
        record_catch_up(ctx, setup, checker_out, "invalidated")
        ctx.main_notes.append(
            "%s %s trigger invalidated by %s; not entered"
            % (sid, "missed" if missed else "stale",
               invalidated.get("kind")))
        setup["entry_attempts"] = 0
        store.advance_watermark(setup, checker_out)
        return "watching"

    def watch(self, ctx, setup, checker_out=None):
        raise NotImplementedError

    def place(self, ctx, setup, checker_out=None):
        raise NotImplementedError

    def adjust(self, ctx, setup, checker_out):
        """No open order to adjust by default: returns None (no-op)."""
        return None

    def detect_fill(self, ctx, setup, checker_out):
        raise NotImplementedError

    def replace(self, ctx, setup, checker_out=None):
        """Replace this entry's resting order (Dec 10, polymorphic
        replacement). Each limit entry type defines its own
        replacement, with its own guard set; trigger entries have no
        replacement (they place once when the trigger fires)."""
        raise NotImplementedError(
            "entry type %r has no replacement" % (self.entry_type,))


def record_catch_up(ctx, setup, checker_out, outcome):
    """Record a missed-trigger outcome on the run (ADR-0044): the
    handoff `catch_up` list and the run log name the hit bar and
    level; the report carries it via the LIVE Catch-up line or the
    SKIP/ERROR reason. Returns the naming text or None."""
    text = report.catch_up_text(checker_out)
    if text is None:
        return None
    entries = getattr(ctx, "catch_up", None)
    if entries is None:
        entries = ctx.catch_up = []
    entry = {"setup_id": setup["id"], "outcome": outcome,
             "trigger_hit_bar": checker_out.get("trigger_hit_bar"),
             "trigger_hit_close_utc":
                 checker_out.get("trigger_hit_close_utc"),
             "trigger_level": checker_out.get("trigger_level"),
             "unevaluated_bars": checker_out.get("unevaluated_bars")}
    if entry not in entries:
        entries.append(entry)
    ctx.log("%s: catch-up %s: %s" % (setup["id"], outcome, text))
    return text


def catch_up_expiry_outcome(setup, checker_out):
    """Past max_wait, does a trigger event still count (ADR-0044)?
    Trigger-time validity: a hit that closed at/before the deadline
    enters late on the first evaluating run; past-target at/before
    the deadline is the mental winner; an invalidated in-window hit
    and any after-deadline hit expire with the missed trigger named.
    Raises SetupError when evaluation is incomplete, so expiry is
    deferred rather than sealing an unproven walk, unless coverage
    is impossible by construction (span beyond the fetch cap, or an
    unparseable watermark): then it expires loudly instead of
    wedging NEEDS AGENT forever on a dead setup."""
    incomplete = checker_out.get("trigger_evaluation_incomplete")
    if incomplete:
        if checker_out.get("trigger_coverage_impossible"):
            return "incomplete_expire"
        raise SetupError(incomplete)
    if checker_out.get("stale_hit") and checker_out.get(
            "exit_evaluation_incomplete"):
        raise SetupError(checker_out["exit_evaluation_incomplete"])
    hit_close = checker_out.get("trigger_hit_close_utc")
    if not hit_close:
        return "expire"
    hit_dt = store.parse_iso(hit_close)
    if hit_dt > store.max_wait_deadline(setup):
        return "after_deadline"
    if checker_out.get("stale_hit") and checker_out.get(
            "invalidated_after_trigger"):
        # Stopped/exited out before recovery: never a mental winner.
        return "invalidated"
    if checker_out.get("status") == "past_target":
        return "past_target"
    if checker_out.get("status") == "trigger":
        return "enter"
    return "expire"


class TriggerEntry(Entry):
    """Close trigger ("line", "price"): a MARKET order on a close over a
    condition (get in quickly)."""
    entry_type = "trigger"

    def watch(self, ctx, setup, checker_out=None):
        sid = setup["id"]
        status = setup.get("status")
        cstatus = checker_out.get("status")
        # Incomplete walk: never advance the watermark past bars
        # that were not evaluated (ADR-0044, exit-walk twin).
        if store.entry_type(setup) in ("line", "price"):
            incomplete = checker_out.get(
                "trigger_evaluation_incomplete")
            if incomplete:
                raise SetupError(incomplete)
            if checker_out.get("stale_hit") and checker_out.get(
                    "exit_evaluation_incomplete"):
                raise SetupError(
                    checker_out["exit_evaluation_incomplete"])
        # Per-action run logging (Dec 18, 2026): every trigger
        # evaluation records its verdict and the close/level it
        # judged, hit or not.
        ctx.log("%s: trigger evaluation: %s (type %s, close %s, "
                "line %s, trigger_price %s, now_price %s)"
                % (sid, cstatus, store.entry_type(setup),
                   checker_out.get("close"), checker_out.get("line"),
                   setup.get("trigger_price"),
                   checker_out.get("now_price")))
        if store.entry_type(setup) == "market" \
                and cstatus in ("no_trigger", "trigger"):
            # Market entry (Batch G item 23): no trigger condition
            # to wait for, so the monitor places deterministically
            # on the first run that can evaluate it, through the
            # same guards as a fired trigger (idempotency, pairing
            # for a line exit, placement guard, lockout, cap,
            # account state). A setup created while the monitor
            # was blind/down, or whose creation placement was
            # skipped, no longer waits forever for a trigger that
            # does not exist; max_wait expiry still runs first in
            # process_setup, and blindness still defers placement.
            return self.place(ctx, setup, checker_out)
        if cstatus == "no_trigger":
            if status == "trigger_retry":
                # The trigger event passed: reset the retry count so the
                # next trigger starts fresh.
                setup["entry_attempts"] = 0
            # Batch E item 15: the bar was evaluated, so the
            # trigger watermark advances. The creation bar is a
            # first-run candidate only; without this it stayed
            # live indefinitely and could fire days later.
            if store.entry_type(setup) in ("line", "price"):
                store.advance_watermark(setup, checker_out)
            return "watching"
        if cstatus == "past_target":
            invalidated = checker_out.get("invalidated_after_trigger")
            if checker_out.get("stale_hit") and invalidated:
                return self._invalidated(ctx, setup, checker_out,
                                         invalidated)
            report.collect_skip(ctx, setup, "TP exceeded",
                                checker_out.get("now_price")
                                or checker_out.get("close"))
            text = record_catch_up(ctx, setup, checker_out,
                                   "past_target")
            if text:
                report.annotate_catch_up(
                    ctx, setup, checker_out,
                    "past target; closed (mental winner)")
                ctx.main_notes.append(
                    "%s past target; closed (mental winner); %s"
                    % (sid, text))
            else:
                ctx.main_notes.append("%s past target; closed" % sid)
            ctx.log("%s past target (checker); closed" % sid)
            return "closed_past_target"
        if cstatus == "trigger":
            invalidated = checker_out.get("invalidated_after_trigger")
            if checker_out.get("stale_hit") and invalidated:
                return self._invalidated(ctx, setup, checker_out,
                                         invalidated)
            return self.place(ctx, setup, checker_out)
        if cstatus == "error":
            raise SetupError("checker error: %s"
                             % checker_out.get("reason", "?"))
        raise SetupError("checker returned unrecognized status: %r"
                         % (cstatus,))

    def place(self, ctx, setup, checker_out=None):
        """A MARKET order through Placement (guards, account state,
        place_market, the fill read); then seed the exit watermark,
        advance the trigger watermark, count the cap slot."""
        sid = setup["id"]
        result = placement.place(ctx, setup, checker_out)
        if not result.placed:
            # Batch E item 15: a guard refusal (pairing, cap,
            # lockout, market-close) evaluated this bar; advance
            # the trigger watermark so the next run re-evaluates
            # the NEWEST bar instead of re-firing a stale
            # creation bar once the guard clears. The refusal
            # still consumes no entry attempt. A genuine
            # placement failure (trigger_retry) does NOT advance:
            # retrying the same trigger event is deliberate, and
            # the 3-attempt cap bounds it.
            if result.status == "watching":
                store.advance_watermark(setup, checker_out)
                text = record_catch_up(ctx, setup, checker_out,
                                       "guard_refused")
                if text:
                    report.annotate_catch_up(
                        ctx, setup, checker_out,
                        "not entered (guard refusal); trigger consumed")
                    ctx.main_notes.append(
                        "%s missed trigger consumed by guard refusal; %s"
                        % (sid, text))
            elif result.status in ("trigger_retry", "trigger_failed"):
                text = record_catch_up(ctx, setup, checker_out,
                                       "placement_failed")
                if text:
                    report.annotate_catch_up(
                        ctx, setup, checker_out,
                        "entry failed; %s"
                        % ("will retry the same missed trigger"
                           if result.status == "trigger_retry"
                           else "retries exhausted"))
            elif result.status == "closed_past_target":
                text = record_catch_up(ctx, setup, checker_out,
                                       "past_target")
                if text:
                    report.annotate_catch_up(
                        ctx, setup, checker_out,
                        "past target at placement; closed "
                        "(mental winner)")
            return result.status
        if result.adopted:
            # A late fill (ADR-0033): the adoption seeded the exit
            # watermark from the fill time. Neither setter runs: the
            # exit one would skip every exit bar that closed between
            # the fill and now, and the trigger one writes the same
            # key when both share a timeframe. In trade, nothing
            # reads the trigger watermark again.
            seeded = None
        else:
            seeded = store.set_exit_watermark(setup, checker_out)
            store.advance_watermark(setup, checker_out)
        if ctx.dry_run and seeded:
            ctx.would(sid, "seed the exit watermark to %s" % seeded)
        placement.count_in_trade_transition(ctx, setup)
        text = record_catch_up(ctx, setup, checker_out, "entered_late")
        if text:
            ctx.main_notes.append(
                "%s entered late %s %s; %s"
                % (sid, setup.get("direction"), setup.get("symbol"),
                   text))
        else:
            ctx.main_notes.append("%s entered %s %s"
                                  % (sid, setup.get("direction"),
                                     setup.get("symbol")))
        return result.status

    def detect_fill(self, ctx, setup, checker_out):
        """Not used for a market entry: the fill is recorded from the
        position at placement time."""
        return None


class PlainLimitEntry(Entry):
    """Plain limit ("limit"): snipes a fixed `limit_price`; never moves."""
    entry_type = "limit"

    def watch(self, ctx, setup, checker_out=None):
        ctx.log("%s: entry evaluation: plain limit %s, order %s"
                % (setup["id"], setup.get("limit_price"),
                   setup.get("order_id") or "not placed yet"))
        if not setup.get("order_id"):
            return self.place(ctx, setup, checker_out)
        return self.detect_fill(ctx, setup, checker_out)

    def place(self, ctx, setup, checker_out=None):
        """A LIMIT at the setup's fixed limit_price. Its first order
        is place.py's, at creation, so in the monitor this is always
        a re-place."""
        return self.replace(ctx, setup, checker_out)

    def replace(self, ctx, setup, checker_out=None):
        """The plain-limit replacement: re-place after the order is
        gone, through Placement."""
        return placement.replace_limit(ctx, setup, checker_out).status

    def detect_fill(self, ctx, setup, checker_out=None):
        """Order status through Placement; the checker runs only on a
        fill (lazily)."""
        return placement.check_order_fill(
            ctx, setup, setup["order_id"], "limit",
            lambda: checker_out if checker_out is not None else
            checker_runner.run_checker_cached(ctx, setup["id"]))


class LineLimitEntry(Entry):
    """Line limit ("line_limit"): a limit on the line's value at the
    current (forming) bar, moved (cancel+replace) only on a new bar."""
    entry_type = "line_limit"

    def watch(self, ctx, setup, checker_out=None):
        if checker_out is None:
            try:
                checker_out = checker_runner.run_checker_cached(
                    ctx, setup["id"])
            except (SetupError, instrument.InstrumentError) as e:
                # The checker runner raises on a checker failure
                # (non-zero exit / error JSON); normalize it to the
                # error dict so the handling below is the one path.
                checker_out = {"status": "error", "reason": str(e)}
        if not isinstance(checker_out, dict) or \
                checker_out.get("status") == "error":
            reason = (checker_out.get("reason", "?")
                      if isinstance(checker_out, dict) else "?")
            return self._checker_error(ctx, setup, reason)
        if checker_out.get("line_limit_price") is None:
            return self._checker_error(
                ctx, setup, "checker gave no line_limit_price")
        ctx.log("%s: entry evaluation: line limit %s (line value "
                "%s), order %s"
                % (setup["id"], checker_out.get("line_limit_price"),
                   checker_out.get("line_limit_line_value"),
                   setup.get("order_id") or "not placed yet"))
        # A good checker run resets the consecutive-error streak
        # (audit item 13). Keep the key at 0 so the run loop saves
        # the reset even when the status does not change.
        if setup.get("checker_error_streak"):
            setup["checker_error_streak"] = 0
        if not setup.get("order_id"):
            return self.place(ctx, setup, checker_out)
        status = self.detect_fill(ctx, setup, checker_out)
        if status == "in_trade":
            self._record_fill_distance(setup, checker_out)
            return status
        if status != "watching":
            return status
        self._record_near_miss(setup, checker_out)
        # Still open: move the limit when the line moved.
        return self.adjust(ctx, setup, checker_out) or "watching"

    @staticmethod
    def _record_near_miss(setup, checker_out):
        """Grading record (buffer hypothesis): keep the smallest
        signed near-miss distance percent seen while resting
        unfilled, with its bar. Positive = stopped short of the
        line; a 0.1% counterfactual fills iff this is <= 0.1
        (and the order was resting that bar)."""
        gap = checker_out.get("line_limit_near_miss_pct")
        if not isinstance(gap, (int, float)) or isinstance(gap, bool):
            return
        current = setup.get("line_limit_near_miss_pct")
        if not isinstance(current, (int, float)) or gap < current:
            setup["line_limit_near_miss_pct"] = float(gap)
            setup["line_limit_near_miss_bar"] = \
                checker_out.get("line_limit_near_miss_bar")

    @staticmethod
    def _record_fill_distance(setup, checker_out):
        """Grading record: signed distance percent from fill price
        to the line value at detection (short: fill below line is
        positive distance given up; long: fill above line)."""
        line_value = checker_out.get("line_limit_line_value")
        fill = setup.get("entry_price")
        if not line_value or not isinstance(fill, (int, float)):
            return
        if str(setup.get("direction", "")).lower() == "short":
            distance = (line_value - fill) / line_value * 100.0
        else:
            distance = (fill - line_value) / line_value * 100.0
        setup["line_limit_fill_distance_pct"] = float(distance)
        setup["line_limit_fill_line_value"] = float(line_value)

    def _checker_error(self, ctx, setup, reason):
        """A checker error on a line-limit run (audit item 13).

        The move (or first placement) genuinely needs the line
        value, so it is skipped. Fill detection does not: with an
        order resting, read its status from the exchange so a fill
        is picked up on this run instead of being blinded by the
        checker. Consecutive errors count on the setup
        (`checker_error_streak`, persisted by the run loop); the
        first runs report an ERROR item, and at the retry threshold
        (MAX_ENTRY_ATTEMPTS, the same 3 as placement failures) it
        escalates to NEEDS AGENT instead of repeating forever. A
        good checker run resets the streak in watch()."""
        sid = setup["id"]
        try:
            streak = int(setup.get("checker_error_streak") or 0) + 1
        except (TypeError, ValueError):
            streak = 1
        setup["checker_error_streak"] = streak
        if setup.get("order_id"):
            status = self.detect_fill(
                ctx, setup,
                {"status": "error", "reason": reason,
                 "close": setup.get("line_limit_price")})
            if status != "watching":
                return status
            action = "line limit not moved"
        else:
            action = "line limit not placed"
        limit = placement.MAX_ENTRY_ATTEMPTS
        message = ("Checker error (attempt %d of %d): %s; %s"
                   % (streak, limit, reason, action))
        report.collect_error(ctx, setup, message,
                             setup.get("line_limit_price"))
        ctx.main_notes.append("%s checker error (attempt %d of %d); %s"
                              % (sid, streak, limit, action))
        ctx.log("%s: %s" % (sid, message))
        if streak >= limit:
            ctx.error(sid, "checker error streak",
                      "%s (NEEDS AGENT)" % message)
        return "watching"

    def place(self, ctx, setup, checker_out=None):
        """A LIMIT at the line's value for the forming bar (the
        checker's line_limit_price), through Placement."""
        return placement.place(ctx, setup, checker_out,
                               price=checker_out["line_limit_price"]).status

    def adjust(self, ctx, setup, checker_out):
        """Move the limit when the line's value moved (a new bar).
        Placement keeps an order that already rests at it."""
        return self.replace(ctx, setup, checker_out)

    def replace(self, ctx, setup, checker_out):
        """The line-limit replacement (the bar-roll move): cancel +
        re-place at the checker's new line value, through Placement."""
        return placement.move_limit(
            ctx, setup, checker_out["line_limit_price"],
            checker_out=checker_out).status

    def detect_fill(self, ctx, setup, checker_out):
        return placement.check_order_fill(ctx, setup, setup["order_id"],
                                          "line-limit", checker_out)


ENTRY_CLASSES = {
    "line": TriggerEntry,
    "price": TriggerEntry,
    # "market": no trigger condition; TriggerEntry places it
    # deterministically on the first evaluating monitor run
    # (Batch G item 23), through the same guards as a trigger.
    "market": TriggerEntry,
    "limit": PlainLimitEntry,
    "line_limit": LineLimitEntry,
}


def entry_for(setup):
    """Resolve a setup to its Entry strategy via the Store's
    entry_type (single-entry validation stays in one place)."""
    etype = store.entry_type(setup)
    cls = ENTRY_CLASSES.get(etype)
    if cls is None:
        raise SetupError("unknown entry type: %r" % (etype,))
    e = cls()
    e.entry_type = etype
    return e
