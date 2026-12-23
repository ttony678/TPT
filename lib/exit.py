"""Exit (Dec 10, 2026, monitor split step 5).

The exit CONDITIONS of an in-trade setup, split out of the monitor's
in-trade flow (the user's decision Dec 10: Exit is its own component).
Position (lib/position.py) asks Exit whether an exit fired and which
leg, then acts on the answer (cancel, close, reconcile, archive). Exit
never places, cancels, or closes anything.

The legs:
- "exit": the close-based exit condition, a price exit ("exit":
  {"price": ...}) or a line exit ("exit": {"line": ...}). The checker
  evaluates it on the exit timeframe's closed bars (from the exit
  watermark) and reports `exit_hit`; Exit reads that verdict, it does
  not re-implement the checker's math.
- "tp" / "sl": the bracket legs resting on the exchange. On IBKR they
  are separate bracket orders (tp_order_id / stop_order_id), so a filled
  leg is read from its order status (evaluate_legs, the breakeven guard
  path). On Bitunix the TP/SL ride on the position; which one fired is
  read from the close fill by Position's close reconciliation.

Importers alias it (`import exit as exit_rules`): `exit` is a builtin.
"""

from broker import order_state  # lib/broker.py (the one status reading)


class ExitResult:
    """What Exit decided for one in-trade setup this run.

    hit:    True when an exit fired.
    leg:    "exit" (the close-based price/line exit), "tp", "sl", or None.
    status: the terminal status a hit maps to: "closed_exit" (exit leg),
            "closed_tp" (TP leg), "closed_other" (SL leg); None on no hit.
    kind:   for the exit leg, "price" or "line" (None when the setup has
            no exit condition).
    price:  the fill price of a filled TP/SL leg (None for the exit leg:
            Position reads the close fill after it closes).
    level:  the level that fired (the TP target, the stop, or the exit
            price; None for a line exit).
    """

    def __init__(self, hit, leg=None, status=None, kind=None, price=None,
                 level=None):
        self.hit = hit
        self.leg = leg
        self.status = status
        self.kind = kind
        self.price = price
        self.level = level

    def __bool__(self):
        return bool(self.hit)

    def __repr__(self):
        return ("ExitResult(hit=%r, leg=%r, status=%r, kind=%r, price=%r, "
                "level=%r)" % (self.hit, self.leg, self.status, self.kind,
                               self.price, self.level))


NO_EXIT = ExitResult(False)


def exit_kind(setup):
    """The setup's close-based exit condition: "price", "line", or None
    (no exit). A price exit wins when both are present, the same order
    the report's Exit line uses."""
    ex = setup.get("exit") or {}
    if ex.get("price") is not None:
        return "price"
    if ex.get("line") is not None:
        return "line"
    return None


def _log(ctx, line):
    # Production callers always pass the run context; direct unit
    # calls may pass None, and evaluation must not depend on logging.
    log = getattr(ctx, "log", None)
    if log is not None:
        log(line)


def evaluate_exit(ctx, setup, checker_out, position=None):
    """The close-based exit (price exit or line exit) for an in-trade
    setup: hit when the checker reported `exit_hit` for this run's
    evaluation. `position` is the live position (Bitunix) or None
    (IBKR); it is not needed for the verdict, which is the checker's,
    and is accepted so every caller asks the same question the same
    way. Returns an ExitResult (leg "exit", status "closed_exit" on a
    hit).

    Every evaluation logs its verdict (Dec 18, 2026): hit or no hit,
    the exit kind, and the checker close it judged, so the run log
    shows the exit was evaluated even when nothing closed."""
    kind = exit_kind(setup)
    level = (setup.get("exit") or {}).get("price") if kind == "price" else None
    close = checker_out.get("exit_close")
    if close is None:
        close = checker_out.get("close")
    hit = bool(checker_out.get("exit_hit"))
    _log(ctx, "%s: exit evaluation: %s (kind %s, level %s, "
            "checker close %s)"
            % (setup.get("id"), "HIT" if hit else "no hit",
               kind or "none", level, close))
    if not hit:
        return NO_EXIT
    return ExitResult(True, leg="exit", status="closed_exit", kind=kind,
                      level=level)


def evaluate_legs(ctx, setup, brk):
    """The IBKR bracket legs, read when the ledger is flat (the
    breakeven guard: an unrealized P&L of 0.0 alone does not prove the
    position closed). The TP leg first: tp_order_id filled -> "tp"
    (closed_tp) at its average price; then the stop: stop_order_id
    filled -> "sl" (closed_other) at its average price. Neither filled
    -> no hit (the caller treats the position as still open). Reads the
    order status through the Broker `brk`; never cancels or closes."""
    tp_id = setup.get("tp_order_id")
    if tp_id:
        st = brk.order_detail(tp_id)
        _log(ctx, "%s: exit evaluation: TP leg %s status %s"
                % (setup.get("id"), tp_id, st.get("status")))
        if order_state(st, "ibkr") == "filled":
            return ExitResult(True, leg="tp", status="closed_tp",
                              price=st.get("average_price"),
                              level=setup.get("target"))
    stop_id = setup.get("stop_order_id")
    if stop_id:
        st = brk.order_detail(stop_id)
        _log(ctx, "%s: exit evaluation: stop leg %s status %s"
                % (setup.get("id"), stop_id, st.get("status")))
        if order_state(st, "ibkr") == "filled":
            stop = setup.get("stop")
            return ExitResult(True, leg="sl", status="closed_other",
                              price=st.get("average_price"),
                              level=None if stop in (None, "none") else stop)
    if tp_id or stop_id:
        _log(ctx, "%s: exit evaluation: no bracket leg filled"
                % setup.get("id"))
    return NO_EXIT
