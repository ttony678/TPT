#!/usr/bin/env python3
"""Shared test harness for the trading-core suite (Dec 9, 2026, item 10).

Every test file used to repeat the same setup: a sys.path insert, a
spec_from_file_location loader, a hardcoded checker path, a checker
runner that patched module attributes by hand with getattr/setattr,
and a fake ctx (FakeCtx, _StubCtx, SimpleNamespace, RecordingSigner).
The repeats drifted: some files loaded monitor via load_module (a
separate copy, so a mock set on one had no effect on the other), and
hand patching leaked state when a test errored before restoring.

- load_monitor(): the ONE copy of monitor (sys.path insert + import).
- load_checker(venue): the venue checker, loaded once per process
  under a fixed name ("bitunix_checker" / "ibkr_checker") and cached
  in sys.modules.
- run_checker(mod, setup, patches=None, expect_exit=None,
  anchor_check=False): run a checker's main() on a setup dict, with
  patches applied via mock.patch.object (restored even on error).
  expect_exit None means exit 0; 1 means an error exit (returns the
  error JSON); anchor_check accepts 0 or 1 (anchor_ok / refused).
- make_ctx(now=None, dry_run=True, **overrides): a real
  monitor.RunContext with bitunix_defaults={}, setup_paths={},
  ibkr_paused=False, and both venues ok (real health.VenueStatus
  objects).
- ctx_for(setup, broker, now, path="x.json", dry_run=False):
  make_ctx with the broker installed for the setup venue, its
  path registered, and an empty checker cache.
- health_checker_out(timeframe, closed_bar_utc, ...): a canned
  checker output for health/blindness tests.
- load_lib(name): a lib/ module (the monitor split's components:
  setup, checker, health, placement, exit, position, report, ...).
- RecordingSigner: one fake bitunix_signer. Records every call;
  returns canned account state for get_leverage_margin_mode, NEW_
  for an order detail until a cancel (then CANCELED, the
  cancel-verify read), and a canned order id for place_order (or
  raises place_error).

Run from the trading goal dir: python3 tests/test_<name>.py
"""
import contextlib
import datetime as dt
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest.mock as mock

HERE = os.path.dirname(os.path.abspath(__file__))
EXECUTION_DIR = os.path.dirname(HERE)
ROOT = os.path.dirname(EXECUTION_DIR)

def _checker_path(venue):
    """Path of the venue's checker script, derived from this file's
    location (never a hard-coded absolute path). The repo root is the
    parent of the monitor dir; the checker is
    <root>/<venue>/check_setup.py."""
    return os.path.join(ROOT, venue, "check_setup.py")


_CHECKER_PATHS = {venue: _checker_path(venue)
                  for venue in ("bitunix", "ibkr")}


def load_monitor():
    """The one copy of monitor (canonical name, sys.path insert)."""
    if "monitor" in sys.modules:
        return sys.modules["monitor"]
    sys.path.insert(0, EXECUTION_DIR)
    import monitor
    # Stale-probe retries (Dec 22, 2026) sleep 2/4/8/16/32s in
    # production; tests never wait out the real backoff. Health
    # tests patch _retry_sleep explicitly to record the delays.
    import health
    health._retry_sleep = lambda seconds: None
    return monitor


def load_checker(venue):
    """The venue checker, loaded once per process under a fixed name
    ("bitunix_checker" / "ibkr_checker") and cached in sys.modules."""
    name = "%s_checker" % venue
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(
        name, _CHECKER_PATHS[venue])
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def run_checker(mod, setup, patches=None, expect_exit=None,
                anchor_check=False, return_code=False):
    """Run a checker's main() on `setup` (a dict) with `patches`
    applied (a dict of module attribute name -> replacement) via
    mock.patch.object, so state cannot leak if the test errors.
    Returns the parsed JSON output, or (exit_code, parsed_json) when
    return_code is set. Raises AssertionError when main() exits with
    an unexpected code. expect_exit=1 returns the error JSON;
    anchor_check accepts exit 0 or 1 (anchor_ok / refused)."""
    with tempfile.NamedTemporaryFile("w", suffix=".json",
                                    delete=False) as f:
        json.dump(setup, f)
        path = f.name
    saved_argv = sys.argv
    try:
        with contextlib.ExitStack() as stack:
            for name, fn in (patches or {}).items():
                stack.enter_context(mock.patch.object(mod, name, fn))
            sys.argv = ["check_setup.py"]
            if anchor_check:
                sys.argv.append("--anchor-check")
            sys.argv.append(path)
            buf = io.StringIO()
            code = 0
            try:
                with contextlib.redirect_stdout(buf):
                    mod.main()
            except SystemExit as e:
                code = e.code
                if code != 0 and not (anchor_check and code == 1) \
                        and code != expect_exit:
                    raise AssertionError(
                        "checker exited (%s); output: %s"
                        % (code, buf.getvalue()))
            out = json.loads(buf.getvalue())
            return (code, out) if return_code else out
    finally:
        sys.argv = saved_argv
        os.unlink(path)


def make_ctx(now=None, dry_run=True, **overrides):
    """A real monitor.RunContext (a superset of the old SimpleNamespace
    fakes) with bitunix_defaults={}, setup_paths={}, ibkr_paused=False,
    and both venues ok. Extra attributes (waiting, live, exits, ...)
    are set from `overrides`."""
    monitor = load_monitor()
    ctx = monitor.RunContext(
        now or dt.datetime.now(dt.timezone.utc), dry_run)
    ctx.bitunix_defaults = {}
    ctx.setup_paths = {}
    ctx.ibkr_paused = False
    health = load_lib("health")
    ctx.venues = {"bitunix": health.VenueStatus("bitunix"),
                  "ibkr": health.VenueStatus("ibkr")}
    for key, value in overrides.items():
        setattr(ctx, key, value)
    return ctx


def ctx_for(setup, broker, now, path="x.json", dry_run=False, **kw):
    """make_ctx at `now` with `broker` installed for the setup's venue,
    the setup path registered, and an empty checker cache. The
    default path lives in its own temp dir (Batch G item 23): a
    bare "x.json" resolves into the cwd, where suite residue
    files are now conservatively treated as unreadable siblings
    by the lockout scan."""
    ctx = make_ctx(now=now, dry_run=dry_run, **kw)
    ctx.brokers[setup["venue"]] = broker
    if path == "x.json":
        path = os.path.join(tempfile.mkdtemp(prefix="ctx-for-"),
                            "x.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(setup, f)
    ctx.setup_paths = {setup["id"]: path}
    ctx.checker_cache = {}
    return ctx


def health_checker_out(timeframe, closed_bar_utc, now_price=100.0, **kw):
    """A canned checker output for health/blindness tests."""
    out = {
        "status": "no_trigger",
        "now_price": now_price,
        "now_price_asof": dt.datetime.now(dt.timezone.utc).strftime(
                        "%Y-%m-%dT%H:%M:%SZ"),
        "close": now_price,
        "timeframe": timeframe,
        "closed_bar_utc": closed_bar_utc,
        "watermark": {
            "trigger": {"stored": None,
                        "newest_open_utc": "2026-12-11T02:00:00Z"},
            "exit": {"stored": None,
                     "newest_open_utc": "2026-12-11T02:00:00Z"}},
        "report_bar": {"timeframe": timeframe,
                       "window": "6:00 PM - 7:00 PM"},
    }
    out.update(kw)
    return out


class RecordingSigner:
    """Fake bitunix_signer. Records every call as (method, path,
    params, data). Returns canned account state for
    get_leverage_margin_mode, NEW_ for an order detail until a cancel
    (then CANCELED, the cancel-verify read), and a canned order id
    for place_order (or raises place_error). `posts(endpoint)` filters
    the recorded POSTs, `index_of(method, fragment)` finds a call's
    position (for asserting call order)."""

    def __init__(self, account_state=None, place_error=None,
                 order_id="ord-2"):
        self.account_state = dict(account_state or {
            "marginMode": "CROSS", "leverage": 5})
        self.place_error = place_error
        self.order_id = order_id
        self.calls = []
        self.cancelled = False

    def __call__(self, method, path, params=None, data=None, timeout=30):
        self.calls.append((method, path, params, data))
        if "get_leverage_margin_mode" in path:
            return {"code": 0, "data": dict(self.account_state)}
        if "get_pending_positions" in path:
            return {"code": 0, "data": list(getattr(self, "positions", []))}
        if "change_margin_mode" in path:
            self.account_state["marginMode"] = (data or {}).get("marginMode")
            return {"code": 0, "data": {}}
        if "change_leverage" in path:
            self.account_state["leverage"] = (data or {}).get("leverage")
            return {"code": 0, "data": {}}
        if "get_order_detail" in path:
            status = "CANCELED" if self.cancelled else "NEW_"
            return {"code": 0, "data": {"status": status,
                                         "tradeQty": "0"}}
        if "cancel_orders" in path:
            self.cancelled = True
            return {"code": 0, "data": {}}
        if "place_order" in path:
            if self.place_error is not None:
                raise RuntimeError(self.place_error)
            return {"code": 0, "data": {"orderId": self.order_id}}
        return {"code": 0, "data": {}}

    def posts(self, endpoint):
        return [c for c in self.calls
                if c[0] == "POST" and endpoint in c[1]]

    def index_of(self, method, fragment):
        for i, (m, p, _params, _data) in enumerate(self.calls):
            if m == method and fragment in p:
                return i
        return -1


def load_lib(name):
    """A lib/ module (lib/ is on sys.path once monitor is loaded), e.g.
    load_lib("setup") for the Store + Setup, load_lib("report") for the
    Reporter (Dec 10 monitor split)."""
    load_monitor()
    import importlib
    return importlib.import_module(name)


# --- Broker fakes (Dec 10, Broker abstraction) -------------------------------

def load_broker_module():
    """lib/broker.py (the monitor puts lib/ on sys.path when loaded)."""
    load_monitor()
    import broker
    return broker


def bitunix_broker(signer):
    """A real BitunixBroker on a fake transport (e.g. a RecordingSigner):
    the venue logic runs for real, nothing leaves the process."""
    # The Brokers' `ops` is the Store (lib/setup.py) since the monitor
    # split (Dec 10); it was the monitor module before.
    return load_broker_module().BitunixBroker(load_lib("setup"),
                                              signer=signer)


def inject_broker(ctx, broker_obj, venue=None):
    """Put a (fake) Broker on the RunContext for its venue."""
    ctx.brokers[venue or broker_obj.venue] = broker_obj
    return broker_obj


class FakeBroker:
    """A recording fake Broker (the Broker interface, no transport).
    Every call is recorded in `calls` as (method_name, args...). Canned
    behaviour:
      positions_list    - what positions()/find_position_for_entry read
      order_details     - order_id -> detail dict (default {"status": "NEW_"})
      place_result      - what place_market/place_limit return
      place_error       - raise RuntimeError(place_error) on placement
      account_error     - raise SetupError(account_error) on ensure_account
      close_fill        - what read_close_fill returns
      history / pending - history_positions / pending_tpsl rows
      ledger_dict       - IBKR ledger
    Placement honours ctx.dry_run like the real Brokers (records a WOULD
    action and returns a placeholder, no 'exchange' call), and refuses an
    IBKR placement while ctx.ibkr_paused is set."""

    def __init__(self, venue="bitunix", positions=None, order_details=None,
                 place_result="fake-order", place_error=None,
                 account_error=None, close_fill=(100.0, None), history=None,
                 pending=None, ledger=None, account="FAKE-ACCT"):
        self.venue = venue
        self.positions_list = list(positions or [])
        self.order_details = dict(order_details or {})
        self.place_result = place_result
        self.place_error = place_error
        self.account_error = account_error
        self.close_fill = close_fill
        self.history = list(history or [])
        self.pending = list(pending or [])
        self.ledger_dict = dict(ledger or {})
        self.account = account
        self.calls = []
        self.client_ids = []
        self.client_orders = {}
        self._broker = load_broker_module()
        self._monitor = load_monitor()
        self._store = load_lib("setup")

    def names(self):
        return [c[0] for c in self.calls]

    def _place(self, name, ctx, setup, *extra):
        self.calls.append((name, setup.get("id")) + extra)
        if self.venue == "ibkr" and getattr(ctx, "ibkr_paused", False):
            raise self._broker.BrokerPausedError("IBKR is paused")
        # A simulated placement failure fires in dry-run too (the old
        # tests replaced place_bitunix_* wholesale, dry-run included).
        if self.place_error is not None:
            raise RuntimeError(self.place_error)
        if ctx.dry_run:
            ctx.would(setup["id"], "place %s (fake broker)" % name)
            return ("dry-run-entry", "dry-run-tp", "dry-run-stop") \
                if self.venue == "ibkr" else "dry-run-order"
        return self.place_result

    def place_market(self, ctx, setup, client_id=None):
        self.client_ids.append(client_id)
        return self._place("place_market", ctx, setup)

    def place_limit(self, ctx, setup, price, qty=None, client_id=None):
        self.client_ids.append(client_id)
        return self._place("place_limit", ctx, setup, price, qty)

    def order_by_client_id(self, symbol, client_id):
        self.calls.append(("order_by_client_id", symbol, client_id))
        row = self.client_orders.get(client_id)
        return dict(row) if isinstance(row, dict) else row

    def cancel_order(self, ctx, setup, order_id, reason):
        self.calls.append(("cancel_order", order_id, reason))
        if ctx.dry_run:
            ctx.would(setup["id"], "cancel order %s (%s)" % (order_id, reason))
            return None
        # The row keeps its fill, as the venue's does: only the status
        # changes. No fill on record reads as an explicit zero.
        filled = "filled" if self.venue == "ibkr" else "tradeQty"
        self.order_details[order_id] = {
            filled: "0", **self.order_details.get(order_id, {}),
            "status": "CANCELED"}
        return True

    def cancel_tpsl(self, ctx, setup):
        self.calls.append(("cancel_tpsl", setup.get("id")))

    def close_market(self, ctx, setup, position_id, qty):
        self.calls.append(("close_market", position_id, qty))
        if ctx.dry_run:
            return "dry-run-close"
        # The closed position leaves the venue, as a real close does;
        # the monitor re-reads positions after a close (ADR-0037).
        self.positions_list = [
            p for p in self.positions_list
            if not (isinstance(p, dict) and position_id is not None
                    and str(p.get("positionId")) == str(position_id))]
        return "fake-close"

    def positions(self, symbol=None, ctx=None):
        self.calls.append(("positions", symbol))
        Position = self._broker.Position
        rows = []
        for p in self.positions_list:
            if self.venue == "bitunix" and isinstance(p, dict) \
                    and symbol and not p.get("symbol"):
                # Venue position rows carry their symbol (Batch F
                # item 19 attribution requires it); fixtures that
                # omit it get the queried symbol, as the venue's
                # symbol-filtered read would return.
                p = dict(p, symbol=symbol)
            if self.venue == "ibkr" and isinstance(p, dict):
                # Scoped IBKR rows (Batch G item 22), filtered to
                # the queried symbol like the real Broker.
                ticker = p.get("ticker") or p.get("symbol") or symbol
                if symbol and str(ticker).upper() != str(symbol).upper():
                    continue
                rows.append(Position.from_ibkr_row(
                    dict(p, ticker=ticker), symbol=symbol))
            else:
                rows.append(Position.from_bitunix(p)
                            if self.venue == "bitunix" else p)
        return rows

    def missing_bracket_legs(self, setup):
        missing = []
        if setup.get("target") is not None \
                and not setup.get("tp_order_id"):
            missing.append("tp")
        stop = setup.get("stop")
        if stop not in (None, "none") \
                and not setup.get("stop_order_id"):
            missing.append("stop")
        return missing

    def adopt_bracket_legs(self, ctx, setup):
        self.calls.append(("adopt_bracket_legs", setup.get("id")))
        for leg, field in (("tp", "tp_order_id"),
                           ("stop", "stop_order_id")):
            oid = getattr(self, "bracket_legs", {}).get(leg)
            if oid and not setup.get(field):
                setup[field] = oid
        return not self.missing_bracket_legs(setup)

    def position_matches(self, setup, p, qty=None):
        return self._broker.BitunixBroker.position_matches(
            self._broker.BitunixBroker(self._store, signer=lambda *a, **k: {}),
            setup, p, qty=qty)

    def find_position_for_entry(self, setup, qty=None):
        self.calls.append(("find_position_for_entry", setup.get("id")))
        if self.venue != "bitunix":
            return None
        matches = [p for p in self.positions(setup.get("symbol"))
                   if self.position_matches(setup, p, qty=qty)]
        return matches[0] if len(matches) == 1 else None

    def order_detail(self, order_id):
        self.calls.append(("order_detail", order_id))
        return dict(self.order_details.get(order_id, {"status": "NEW_"}))

    def pending_orders(self, symbol=None):
        self.calls.append(("pending_orders", symbol))
        rows = list(getattr(self, "pending_entry_orders", []))
        if symbol:
            rows = [r for r in rows if r.get("symbol") == symbol]
        return rows

    def pending_tpsl(self, symbol):
        self.calls.append(("pending_tpsl", symbol))
        return list(self.pending)

    def history_positions(self, symbol, ctx=None, setup_id=None):
        self.calls.append(("history_positions", symbol))
        if ctx is not None:
            ctx.log("%s: history reconcile %s: %d rows returned, "
                    "reported total absent (pagination unverified)"
                    % (setup_id, symbol, len(self.history)))
        return list(self.history)

    def ledger(self, ctx):
        self.calls.append(("ledger",))
        return dict(self.ledger_dict)

    def read_close_fill(self, ctx, setup, close_order_id):
        self.calls.append(("read_close_fill", close_order_id))
        return self.close_fill

    def ensure_account(self, ctx, setup):
        self.calls.append(("ensure_account", setup.get("id")))
        if self.account_error is not None:
            raise self._store.SetupError(self.account_error)

    def account_id(self, ctx):
        self.calls.append(("account_id",))
        if self.venue != "ibkr":
            return None
        if ctx is not None:
            ctx.account_id = ctx.account_id or self.account
        return self.account
