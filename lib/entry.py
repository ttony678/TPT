"""Entry abstraction (Dec 10): one way a setup gets into a position.

Each entry type is a class behind one interface (watch / place / adjust /
detect_fill). The monitor routes a watching/trigger_retry setup to
`entry_for(setup).watch(ctx, setup, checker_out)` instead of branching on
entry type. The strategies call the Broker (via the monitor's
broker_for_setup) and the monitor's shared helpers (run_entry_guards,
record_placement_failure, detect_limit_fill); they never call venue
helpers directly.

The shared helpers live in monitor.py; the monitor binds itself here at
import (`entry.bind(module)`), so there is no circular import and test
patches on monitor attributes still apply.

A future PIPELINE is a sequence of Entry stages; it is NOT built here.
"""

_m = None  # the monitor module, bound by monitor.py at import


def bind(monitor_module):
    global _m
    _m = monitor_module


class Entry:
    """One way a setup gets into a position. Composable: a future
    pipeline is a sequence of Entry stages, so nothing here assumes a
    setup has exactly one entry mechanism."""
    entry_type = None

    def watch(self, ctx, setup, checker_out=None):
        raise NotImplementedError

    def place(self, ctx, setup, checker_out=None):
        raise NotImplementedError

    def adjust(self, ctx, setup, checker_out):
        """No open order to adjust by default: returns None (no-op)."""
        return None

    def detect_fill(self, ctx, setup, checker_out):
        raise NotImplementedError


class TriggerEntry(Entry):
    """Close trigger ("line", "price"): a MARKET order on a close over a
    condition (get in quickly)."""
    entry_type = "trigger"

    def watch(self, ctx, setup, checker_out=None):
        sid = setup["id"]
        status = setup.get("status")
        cstatus = checker_out.get("status")
        if cstatus == "no_trigger":
            if status == "trigger_retry":
                # The trigger event passed: reset the retry count so the
                # next trigger starts fresh.
                setup["entry_attempts"] = 0
            return "watching"
        if cstatus == "past_target":
            _m.collect_skip(ctx, setup, "TP exceeded",
                            checker_out.get("now_price")
                            or checker_out.get("close"))
            ctx.main_notes.append("%s past target; closed" % sid)
            ctx.log("%s past target (checker); closed" % sid)
            return "closed_past_target"
        if cstatus == "trigger":
            return self.place(ctx, setup, checker_out)
        if cstatus == "error":
            raise _m.SetupError("checker error: %s"
                                % checker_out.get("reason", "?"))
        raise _m.SetupError("checker returned unrecognized status: %r"
                            % (cstatus,))

    def place(self, ctx, setup, checker_out=None):
        venue = setup["venue"]
        sid = setup["id"]
        guard_status, current = _m.run_entry_guards(
            ctx, setup, checker_out, check_market_close=True)
        if guard_status is not None:
            return guard_status
        # A limit entry must never reach the market path: stop loudly.
        etype = _m.entry_type(setup)
        if etype not in ("line", "price"):
            raise _m.SetupError("do_entry saw entry type %r; limit entries "
                                "route to the limit flows" % etype)
        try:
            entry_id, tp_id = _m.split_entry_result(
                _m.broker_for_setup(ctx, setup).place_market(ctx, setup))
        except (RuntimeError, _m.SetupError) as e:
            return _m.record_placement_failure(ctx, setup, e, "entry",
                                               "trigger_retry", current)
        setup["order_id"] = entry_id
        if tp_id:
            setup["tp_order_id"] = tp_id
        guard_price = checker_out.get("close") or checker_out.get("now_price")
        _m.record_entry_fill(ctx, setup, venue, entry_id, guard_price)
        setup["entry_attempts"] = 0
        seeded = _m.set_exit_watermark(setup, checker_out)
        _m.advance_watermark(setup, checker_out)
        if ctx.dry_run and seeded:
            ctx.would(sid, "seed the exit watermark to %s" % seeded)
        ctx.in_trade_count[venue] += 1
        ctx.main_notes.append("%s entered %s %s"
                              % (sid, setup.get("direction"),
                                 setup.get("symbol")))
        return "in_trade"

    def detect_fill(self, ctx, setup, checker_out):
        """Not used for a market entry: the fill is recorded from the
        position at placement time."""
        return None


def _detect_order_fill(ctx, setup, brk, oid, label, checker_fn):
    """Order-status fill detection shared by both limit strategies.
    `checker_fn` returns the checker output (lazily for the plain limit,
    which only runs the checker on a fill). Returns the new status."""
    venue = setup["venue"]
    sid = setup["id"]
    if venue == "ibkr":
        ctx.ibkr_account()
        st = brk.order_detail(oid)
        status = (st.get("status") or "").lower()
        if status == "filled":
            return _m.detect_limit_fill(ctx, setup, oid, checker_fn(), label)
        if status in ("cancelled", "canceled", "rejected"):
            _m.collect_skip(ctx, setup,
                            "Limit order %s on the exchange; no auto-retry"
                            % status)
            ctx.main_notes.append("%s %s order %s" % (sid, label, status))
            return "trigger_failed"
        return "watching"
    detail = brk.order_detail(oid)
    status = detail.get("status") or ""
    if status == "FILLED":
        return _m.detect_limit_fill(ctx, setup, oid, checker_fn(), label)
    if status == "CANCELED":
        _m.collect_skip(ctx, setup,
                        "Limit order cancelled on the exchange; no auto-retry")
        ctx.main_notes.append("%s %s order cancelled" % (sid, label))
        return "trigger_failed"
    return "watching"


class PlainLimitEntry(Entry):
    """Plain limit ("limit"): snipes a fixed `limit_price`; never moves."""
    entry_type = "limit"

    def watch(self, ctx, setup, checker_out=None):
        if not setup.get("order_id"):
            return self.place(ctx, setup, checker_out)
        return self.detect_fill(ctx, setup, checker_out)

    def place(self, ctx, setup, checker_out=None):
        sid = setup["id"]
        if checker_out is None:
            checker_out = _m.run_checker_cached(ctx, setup["venue"], sid)
        guard_status, _current = _m.run_entry_guards(ctx, setup, checker_out)
        if guard_status is not None:
            return guard_status
        try:
            entry_id, tp_id = _m.split_entry_result(
                _m.broker_for_setup(ctx, setup).place_limit(
                    ctx, setup, price=setup["limit_price"]))
        except (RuntimeError, _m.SetupError) as e:
            return _m.record_placement_failure(ctx, setup, e,
                                               "limit placement", "watching")
        setup["order_id"] = entry_id
        if tp_id:
            setup["tp_order_id"] = tp_id
        setup["entry_attempts"] = 0
        ctx.main_notes.append("%s limit order placed @ %s"
                              % (sid, setup["limit_price"]))
        return "watching"

    def detect_fill(self, ctx, setup, checker_out=None):
        brk = _m.broker_for_setup(ctx, setup)
        return _detect_order_fill(
            ctx, setup, brk, setup["order_id"], "limit",
            lambda: checker_out if checker_out is not None else
            _m.run_checker_cached(ctx, setup["venue"], setup["id"]))


class LineLimitEntry(Entry):
    """Line limit ("line_limit"): a limit on the line's value at the
    current (forming) bar, moved (cancel+replace) only on a new bar."""
    entry_type = "line_limit"

    def watch(self, ctx, setup, checker_out=None):
        if checker_out is None:
            checker_out = _m.run_checker_cached(ctx, setup["venue"],
                                                setup["id"])
        if checker_out.get("status") == "error":
            raise _m.SetupError("checker error: %s"
                                % checker_out.get("reason", "?"))
        if checker_out.get("line_limit_price") is None:
            raise _m.SetupError("checker gave no line_limit_price")
        if not setup.get("order_id"):
            return self.place(ctx, setup, checker_out)
        status = self.detect_fill(ctx, setup, checker_out)
        if status != "watching":
            return status
        # Still open: move the limit when the line moved.
        return self.adjust(ctx, setup, checker_out) or "watching"

    def place(self, ctx, setup, checker_out=None):
        sid = setup["id"]
        ll_price = checker_out["line_limit_price"]
        guard_status, _current = _m.run_entry_guards(ctx, setup, checker_out)
        if guard_status is not None:
            return guard_status
        try:
            entry_id, _tp = _m.split_entry_result(
                _m.broker_for_setup(ctx, setup).place_limit(
                    ctx, setup, price=ll_price))
        except (RuntimeError, _m.SetupError) as e:
            return _m.record_placement_failure(ctx, setup, e,
                                               "line-limit placement",
                                               "watching")
        setup["order_id"] = entry_id
        setup["line_limit_price"] = ll_price
        setup["entry_attempts"] = 0
        ctx.main_notes.append("%s line-limit order placed @ %s"
                              % (sid, ll_price))
        return "watching"

    def adjust(self, ctx, setup, checker_out):
        sid = setup["id"]
        oid = setup.get("order_id")
        ll_price = checker_out["line_limit_price"]
        stored_price = setup.get("line_limit_price")
        if stored_price is not None and round(stored_price, 4) == round(ll_price, 4):
            return "watching"
        brk = _m.broker_for_setup(ctx, setup)
        # Account state BEFORE touching the live order.
        brk.ensure_account(ctx, setup)
        brk.cancel_order(ctx, setup, oid,
                         "line moved; re-place at %s" % ll_price)
        try:
            entry_id, _tp = _m.split_entry_result(
                brk.place_limit(ctx, setup, price=ll_price))
        except (RuntimeError, _m.SetupError) as e:
            setup.pop("order_id", None)
            setup.pop("line_limit_price", None)
            return _m.record_placement_failure(ctx, setup, e,
                                               "line-limit re-place",
                                               "watching")
        setup["order_id"] = entry_id
        setup["line_limit_price"] = ll_price
        setup["entry_attempts"] = 0
        ctx.main_notes.append("%s line-limit moved to %s" % (sid, ll_price))
        return "watching"

    def detect_fill(self, ctx, setup, checker_out):
        brk = _m.broker_for_setup(ctx, setup)
        return _detect_order_fill(ctx, setup, brk, setup["order_id"],
                                  "line-limit", lambda: checker_out)


ENTRY_CLASSES = {
    "line": TriggerEntry,
    "price": TriggerEntry,
    # "market" keeps today's behavior: it routes through the checker to
    # the market path, where the guard raises SetupError.
    "market": TriggerEntry,
    "limit": PlainLimitEntry,
    "line_limit": LineLimitEntry,
}


def entry_for(setup):
    """Resolve a setup to its Entry strategy via the monitor's
    entry_type (single-entry validation stays in one place)."""
    etype = _m.entry_type(setup)
    cls = ENTRY_CLASSES.get(etype)
    if cls is None:
        raise _m.SetupError("unknown entry type: %r" % (etype,))
    e = cls()
    e.entry_type = etype
    return e
